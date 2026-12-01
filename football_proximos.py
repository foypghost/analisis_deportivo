"""Fútbol · Próximos partidos: la misma tarjeta que la NBA, con el análisis completo de cada partido.

Funciona con la liga que ya está cargada en football.py (`liga.t`) y con el calendario de ESPN. Este archivo trae el
calendario, el modelo de goles, las bajas, los picks de jugadores y la pantalla; el análisis y el diseño de la tarjeta
están en football_analisis.py (que reutiliza el estilo de nba_hoy.py).

Uso desde football.py:

    import football_proximos
    football_proximos.proximos(liga)

Pronóstico (modelo de Poisson, el estándar para goles de fútbol; detalle y pruebas en football_modelo.py):
  · Goles esperados de cada equipo: sus goles, tiros y tiros a puerta (a favor) cruzados con lo que concede el rival, en los
    últimos 20 partidos, con más peso a lo reciente y a la misma sede. Los tiros hacen de «xG» y corrigen rachas de suerte.
  · Bajas: leídas de la plantilla de ESPN. Con «Datos de jugadores» activo se descuenta lo que el ausente aportaba.
  · Si ESPN publica cuotas, el pronóstico se apoya sobre todo en ellas (85 %), que son lo más preciso que hay.
"""
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from html import escape as _e
import logging

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import football_analisis as fa
import football_lineas as fl
import football_modelo as fm
import football_registro as freg
from common import ZONA, get_json

ESPN_MARCADOR = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/scoreboard"
ESPN_PLANTILLA = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/teams/{id}/roster"

# --- Ajustes del modelo -------------------------------------------------------------------------------------------
_MIN_PARTIDOS = 5        # menos que esto: no se proyecta
_MAX_GOLES = 10          # tamaño de la tabla de marcadores
_LINEA_STD = 2.5         # total de goles de referencia cuando ESPN no trae línea
_MAX_BAJA = 0.25         # las bajas nunca quitan más de este % de los goles esperados
_ABSORBEN = 0.5          # de lo que aportaba un ausente, los compañeros cubren este %

log = logging.getLogger(__name__)

# --- Ajustes de los picks de jugadores ------------------------------------------------------------------------------
_N_PARTIDOS_J = 12       # partidos del equipo que se miran
_MIN_TITULAR = 5         # mínimo de partidos de titular en la ventana
_FRAC_TITULAR = 0.5      # y haber sido titular en al menos esta fracción de los partidos del equipo
_ACIERTO_LINEA = 0.8     # la línea elegida es la más alta que el jugador superó al menos esta fracción de las veces
_CONF_MIN = 0.70         # confianza mínima para mostrar un pick
_PICKS_EQUIPO = 5

# (clave en fl._cargar_jugadores, texto, líneas posibles de menor a mayor, para quién)
# Las líneas empiezan donde las casas las ofrecen con cuota real: tiros, faltas y faltas recibidas desde 2+ (1.5);
# «1+» pagaba ~1.08 o ni existe. Si un jugador no supera el 80 % en 2+, simplemente no sale como pick.
_STATS_PICK = [
    ("tiros", "tiros", (1.5, 2.5, 3.5), "campo"),
    ("tp", "tiros a puerta", (0.5, 1.5, 2.5), "campo"),
    ("goles", "goles", (0.5,), "campo"),
    ("asist", "asistencias", (0.5,), "campo"),
    ("faltas", "faltas", (1.5, 2.5, 3.5), "todos"),
    ("faltas_rec", "faltas recibidas", (1.5, 2.5), "campo"),
    ("amarillas", "tarjetas amarillas", (0.5,), "todos"),
    ("paradas", "paradas", (1.5, 2.5, 3.5, 4.5), "portero"),
]
# estadística del jugador -> (dato del equipo que la mueve, «ag» = lo que el rival concede / «for» = lo que el rival produce)
_DRIVER = {"tiros": ("tiros", "ag"), "tp": ("tp", "ag"), "goles": ("goles", "ag"), "asist": ("asist", "ag"),
           "paradas": ("tp", "for"), "faltas_rec": ("faltas", "for")}

_ESTADO_ES = {"out": "Baja", "doubtful": "Duda", "questionable": "Duda", "day-to-day": "Día a día", "suspen": "Suspendido"}
_GRAVEDAD = {"out": 0, "suspen": 0, "doubtful": 1, "questionable": 2, "day": 3}
_PROB_BAJA = {"out": 1.0, "suspen": 1.0, "doubtful": 0.85, "questionable": 0.5, "day": 0.3}


# ---------------------------------------------------------------------------
# Calendario (ESPN)
# ---------------------------------------------------------------------------
def _hoy():
    return pd.Timestamp.now(tz=ZONA).date()


def _num(x):
    try:
        v = float(x)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


def _equipo_espn(c):
    t = c.get("team") or {}
    logos = t.get("logos") or []
    return {"espn_id": str(t.get("id", "")), "abbr": t.get("abbreviation") or "", "logo": t.get("logo") or (logos[0].get("href", "") if logos else ""),
            "nombres": [t.get(k) for k in ("displayName", "shortDisplayName", "name", "location")]}


@st.cache_data(ttl=600, show_spinner=False)
def _calendario(liga_espn, dias):
    """Partidos de ESPN de los días dados (tupla de 'YYYYMMDD'), una consulta por día (ESPN rechaza los rangos con 400).

    Si falla un día se ignora; solo LANZA error si fallan todos, así no se guarda un resultado vacío en caché."""
    eventos, vistos, ultimo_error, ok = [], set(), None, 0

    def pedir(d):
        try:
            return get_json(ESPN_MARCADOR.format(liga=liga_espn), params={"dates": d}), None
        except Exception as e:  # noqa: BLE001
            return None, e
    with ThreadPoolExecutor(max(1, len(dias))) as ex:   # un día por hilo: tarda lo de uno solo, no la suma de todos
        respuestas = list(ex.map(pedir, dias))
    for js, err in respuestas:
        if err is not None:
            ultimo_error = err
            continue
        ok += 1
        eventos += [ev for ev in js.get("events") or [] if ev.get("id") not in vistos and not vistos.add(ev.get("id"))]
    if not ok:
        raise ultimo_error
    out = []
    for ev in eventos:
        comp = (ev.get("competitions") or [{}])[0]
        tipo = (comp.get("status") or ev.get("status") or {}).get("type") or {}
        comps = comp.get("competitors") or []
        loc = next((c for c in comps if c.get("homeAway") == "home"), None)
        vis = next((c for c in comps if c.get("homeAway") == "away"), None)
        if not loc or not vis:
            continue
        odds = (comp.get("odds") or [{}])[0] or {}
        out.append({"id": str(ev.get("id")), "fecha": ev.get("date"), "estado": tipo.get("state"), "local": _equipo_espn(loc),
                    "visita": _equipo_espn(vis), "linea_total": _num(odds.get("overUnder")), "linea_txt": str(odds.get("details") or ""),
                    "cuotas": fa.cuotas_espn(odds)})
    return out


def _asignar(partidos, nombres, liga_espn):
    """Añade a cada equipo del calendario su nombre en football-data (`fd`) y su id en la lista de Líneas (`id`)."""
    espn, vistos = [], set()
    for p in partidos:
        for lado in ("local", "visita"):
            e = p[lado]
            if e["espn_id"] not in vistos:
                vistos.add(e["espn_id"])
                espn.append(e)
    casado = fl._emparejar(nombres, espn)                      # {nombre football-data: equipo ESPN}
    inv = {e["espn_id"]: nombre for nombre, e in casado.items()}
    ids = {e["nombre"]: e for e in fl._equipos_liga(nombres, liga_espn)}
    for p in partidos:
        for lado in ("local", "visita"):
            e = p[lado]
            fd = inv.get(e["espn_id"])
            e["fd"] = fd
            e["id"] = ids[fd]["id"] if fd in ids else None
            e["color"] = ids[fd]["color"] if fd in ids else None
            e["nombre"] = fd or next((n for n in e["nombres"] if n), "?")
            e["abbr"] = e["abbr"] or e["nombre"][:3].upper()
    return partidos


# ---------------------------------------------------------------------------
# Modelo de goles (Poisson)
# ---------------------------------------------------------------------------
def _pmf(lam):
    p = [math.exp(-lam)]
    for i in range(1, _MAX_GOLES + 1):
        p.append(p[-1] * lam / i)
    return p


def _matriz(ll, lv):
    """m[i][j] = probabilidad de que el local marque i y la visita j."""
    pl, pv = _pmf(ll), _pmf(lv)
    m = [[a * b for b in pv] for a in pl]
    s = sum(map(sum, m))
    return [[x / s for x in fila] for fila in m]


def _pronostico_base(t, nom_l, nom_v):
    """Goles esperados del partido (football_modelo); None si falta información de alguno de los dos equipos."""
    g = fm.goles_esperados(t, nom_l, nom_v)
    if not g:
        return None
    return {"lam_l": g[0], "lam_v": g[1], "con_tiros": g[2]}


def _completar(pr, loss_l=0.0, loss_v=0.0):
    """Aplica las bajas (fracción de goles que pierde cada equipo) y calcula todas las probabilidades."""
    ll, lv = pr["lam_l"] * (1 - loss_l), pr["lam_v"] * (1 - loss_v)
    m = _matriz(ll, lv)
    n = len(m)
    p_l = sum(m[i][j] for i in range(n) for j in range(n) if i > j)
    p_v = sum(m[i][j] for i in range(n) for j in range(n) if i < j)
    (mi, mj) = max(((i, j) for i in range(n) for j in range(n)), key=lambda ij: m[ij[0]][ij[1]])
    btts = sum(m[i][j] for i in range(1, n) for j in range(1, n))
    return {**pr, "ll": ll, "lv": lv, "m": m, "p_l": p_l, "p_x": 1 - p_l - p_v, "p_v": p_v, "total": ll + lv, "margen": ll - lv,
            "marcador": (mi, mj, m[mi][mj]), "btts": btts, "loss_l": loss_l, "loss_v": loss_v}


# ---------------------------------------------------------------------------
# Bajas (ESPN) y su efecto
# ---------------------------------------------------------------------------
def _clave_estado(estado):
    e = str(estado or "").lower()
    return next((k for k in _GRAVEDAD if k in e), None)


@st.cache_data(ttl=1800, show_spinner=False)
def _bajas_espn(liga_espn, team_id):
    """Jugadores con lesión o sanción en la plantilla de ESPN: [{jid, Jugador, Estado, Lesión}]. Lanza error si ESPN no responde."""
    js = get_json(ESPN_PLANTILLA.format(liga=liga_espn, id=team_id))
    out = []
    for a in fl._atletas(js):
        for inj in a.get("injuries") or []:
            estado = inj.get("status") or (inj.get("type") or {}).get("description") or ""
            det = inj.get("details") or {}
            out.append({"jid": str(a.get("id")), "Jugador": a.get("displayName") or a.get("fullName") or "?", "Estado": str(estado),
                        "Lesión": str(inj.get("shortComment") or det.get("type") or "")})
            break
    return out


def _estado_es(estado):
    e = str(estado or "").lower()
    return next((v for k, v in _ESTADO_ES.items() if k in e), str(estado or ""))


def _prob_no_juega(b):
    k = _clave_estado(b.get("Estado"))
    return _PROB_BAJA.get(k, 0.5)


def _aporte(df, jid):
    """Parte de los goles del equipo en que participó ese jugador (gol = 1, asistencia = 0.5; el total del equipo suma 1.5 por gol)."""
    if df is None or not len(df):
        return 0.0
    d = df[df.propio]
    goles_eq = d.goles.sum()
    if goles_eq <= 0:
        return 0.0
    j = d[d.jid == str(jid)]
    return float((j.goles.sum() + 0.5 * j.asist.sum()) / (1.5 * goles_eq))


def _impacto_bajas(bajas, df):
    """(fracción de goles que pierde el equipo, detalle [(jugador, estado, goles que pierde, aporte)]) sobre los ausentes con peso."""
    perdido, detalle = 0.0, []
    for b in bajas or []:
        p = _prob_no_juega(b)
        ap = _aporte(df, b["jid"])
        perdido += _ABSORBEN * ap * p
        detalle.append({"nombre": b["Jugador"], "estado": b["Estado"], "p": p, "aporte": ap, "frac": _ABSORBEN * ap * p,
                        "grav": _GRAVEDAD.get(_clave_estado(b["Estado"]), 9)})
    if perdido > _MAX_BAJA:   # tope: se reparte entre los ausentes para que el detalle sume lo mismo que se descuenta
        for d in detalle:
            d["frac"] *= _MAX_BAJA / perdido
    detalle.sort(key=lambda x: (x["grav"], -x["aporte"], x["nombre"]))
    return min(perdido, _MAX_BAJA), detalle


# ---------------------------------------------------------------------------
# Picks de jugadores
# ---------------------------------------------------------------------------
def _factores_rival(df_a, df_r):
    """{estadística: factor} para los jugadores de A frente al rival R. 1.05 = el rival permite un 5 % más.

    Igual que en la NBA: se compara lo que R concede (o produce) con el promedio de los partidos de ambos, se toma el 60 % de la
    desviación y se limita a ±12 %, porque con ~12 partidos hay mucho ruido."""
    res = {}
    for stat, (col, lado) in _DRIVER.items():
        todos = [v for d in (df_a, df_r) for v in d.groupby(["evento", "propio"])[col].sum().tolist()]
        sel = df_r[~df_r.propio] if lado == "ag" else df_r[df_r.propio]
        x = sel.groupby("evento")[col].sum().tolist()
        if len(x) < 5 or not todos or sum(todos) <= 0:
            res[stat] = 1.0
            continue
        raw = (sum(x) / len(x)) / (sum(todos) / len(todos))
        res[stat] = max(0.88, min(1.12, 1 + 0.6 * (raw - 1)))
    return res


def _picks_equipo(df, bajas, fr):
    """(picks, notas). Para cada jugador habitual de titular y cada estadística busca la línea «Más de X.5» más alta que superó en al
    menos el 80 % de sus últimos partidos de titular. Confianza = acierto suavizado × probabilidad de jugar × ajuste por rival."""
    d = df[df.propio]
    eventos = sorted(d.evento.unique(), key=lambda e: d[d.evento == e].fecha.max())[-_N_PARTIDOS_J:]
    d = d[d.evento.isin(eventos)]
    ne = len(eventos)
    if ne < _MIN_PARTIDOS:
        return [], []
    prob_no = {str(b["jid"]): _prob_no_juega(b) for b in bajas or []}
    con_dato = {c for c, *_ in _STATS_PICK if d[c].sum() > 0}   # si ESPN no trae esa estadística, no se inventan picks
    cand = []
    for jid, g in d.groupby("jid"):
        tit = g[g.titular]
        if len(tit) < _MIN_TITULAR or len(tit) / ne < _FRAC_TITULAR or prob_no.get(jid, 0) >= 0.85:
            continue
        grupos = g.grupo.dropna()
        grupo = grupos.mode().iat[0] if len(grupos) else None
        p_juega = (1 - prob_no.get(jid, 0)) * (0.5 + 0.5 * len(tit) / ne)
        for clave, texto, lineas, quien in _STATS_PICK:
            if clave not in con_dato:
                continue
            if (quien == "portero" and grupo != "Portero") or (quien == "campo" and grupo == "Portero"):
                continue
            v = tit[clave].tolist()
            mejor = None
            for L in lineas:
                if sum(x > L for x in v) / len(v) >= _ACIERTO_LINEA:
                    mejor = L
            if mejor is None:
                continue
            k = sum(x > mejor for x in v)
            f = fr.get(clave, 1.0)
            conf = min(0.99, (k + 1) / (len(v) + 2) * p_juega * (1 + 0.5 * (f - 1)))
            if conf >= _CONF_MIN:
                cand.append({"nombre": tit.jugador.iloc[-1], "k": jid, "stat": clave, "texto": texto, "linea": mejor, "conf": conf,
                             "riesgo": jid in prob_no, "fr": f, "hit": f"{k}/{len(v)}"})
    cand.sort(key=lambda c: (-round(c["conf"], 2), -c["linea"]))
    picks, por_jugador = [], {}
    for c in cand:
        if por_jugador.get(c["k"], 0) >= 2:
            continue
        por_jugador[c["k"]] = por_jugador.get(c["k"], 0) + 1
        picks.append(c)
        if len(picks) == _PICKS_EQUIPO:
            break
    notas = []
    for b in bajas or []:
        ap, p = _aporte(df, b["jid"]), _prob_no_juega(b)
        if ap >= 0.12 and p >= 0.85:
            notas.append(f"⭐ Sin <b>{_e(b['Jugador'])}</b>: el equipo pierde parte de su gol (aportaba el {ap:.0%} de los goles y asistencias)")
        elif ap >= 0.12 and p >= 0.3:
            notas.append(f"⚠ <b>{_e(b['Jugador'])}</b> es duda: sus compañeros y el equipo bajan de confianza")
    return picks, notas[:2]


# ---------------------------------------------------------------------------
# Colores y fondo de cada tarjeta
# ---------------------------------------------------------------------------
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _color(eq):
    c = eq.get("color")
    return c if isinstance(c, str) and _HEX.match(c) else fl._color_eq(eq["nombre"])


def _rgba(hexa, alfa):
    r, g, b = (int(hexa[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alfa})"


def _logo_ok(url):
    url = str(url or "")
    return url if (url.startswith("https://") or url.startswith("data:image/svg+xml;base64,")) and not any(c in url for c in "\"'()<> \\") else ""


def _css_fondos(partidos):
    """Una regla por partido: franja con los colores de ambos equipos, velo suave en cada esquina y escudos translúcidos de fondo."""
    reglas = []
    for p in partidos:
        sel = f".st-key-fut_prox_fila_{p['id']}"
        cl, cv = _color(p["local"]), _color(p["visita"])
        fondo = (f"linear-gradient(90deg,{cl} 0%,{cl} 45%,{cv} 55%,{cv} 100%) top/100% 5px no-repeat,"
                 f"radial-gradient(560px 300px at 0% 0%,{_rgba(cl, .13)},transparent 70%),"
                 f"radial-gradient(560px 300px at 100% 0%,{_rgba(cv, .13)},transparent 70%)")
        reglas.append(f"{sel}{{position:relative;isolation:isolate;overflow:hidden !important;background:{fondo},#fff !important;"
                      f"border:1px solid #d9e0ec !important;border-left:1px solid #d9e0ec !important;"
                      f"box-shadow:0 1px 2px rgba(15,23,42,.05),0 16px 34px -18px rgba(15,23,42,.38) !important}}")
        for pseudo, lado, eq in (("before", "left", p["local"]), ("after", "right", p["visita"])):
            url = _logo_ok(eq.get("logo"))
            if url:
                reglas.append(f"{sel}::{pseudo}{{content:'';position:absolute;{lado}:-46px;top:-24px;width:230px;height:230px;"
                              f"background:url('{url}') center/contain no-repeat;opacity:.09;pointer-events:none;z-index:-1}}")
    return "".join(reglas)


def _linea_total(p):
    """Línea de total de goles de ESPN, o la estándar."""
    return float(p["linea_total"]) if p.get("linea_total") else _LINEA_STD


# ---------------------------------------------------------------------------
# Botón «Analizar» y pantalla
# ---------------------------------------------------------------------------
def _a_lineas(id_local, id_visita, linea):
    """Callback de «Analizar»: deja elegidos en «Líneas» el local (A), la visita (B), el mercado Total de goles y su línea.

    Corre antes de dibujar los widgets, por eso puede fijar sus valores. Las claves son las de football_lineas.render()."""
    ss = st.session_state
    ss["f_ir_a_lineas"] = True   # football.render() cambia a la pestaña «Líneas»
    ss["fe_a"], ss["fe_b"] = id_local, id_visita
    ss["ff_grupo_mercado"] = "⚽ Goles"
    ss["ff_mercado_⚽ Goles"] = "Total de goles del partido (más/menos)"
    if linea:
        ss[f"ff_l5_total_{id_local}_{id_visita}"] = min(max(math.floor(float(linea)) + 0.5, 0.5), 99.5)


def _calcular(t, p, liga_espn, con_picks):
    """Pronóstico y análisis completo de un partido (o None si no hay datos suficientes de alguno de los equipos)."""
    base = _pronostico_base(t, p["local"]["fd"], p["visita"]["fd"])
    if not base:
        return None
    bajas, dfs = {}, {}

    def cargar(lado):
        try:
            b = _bajas_espn(liga_espn, p[lado]["espn_id"])
        except Exception:  # noqa: BLE001
            b = None
        d = None
        if con_picks:
            try:
                d = fl._cargar_jugadores(liga_espn, p[lado]["espn_id"])[0]
            except Exception:  # noqa: BLE001
                d = None
        return b, d

    with _hilos(2) as ex:     # los dos equipos a la vez
        for lado, (b, d) in zip(("local", "visita"), ex.map(cargar, ("local", "visita"))):
            bajas[lado], dfs[lado] = b, d
    loss_l, det_l = _impacto_bajas(bajas["local"], dfs["local"])
    loss_v, det_v = _impacto_bajas(bajas["visita"], dfs["visita"])
    pr = _completar(base, loss_l, loss_v)
    pr["bajas_l"] = None if bajas["local"] is None else det_l
    pr["bajas_v"] = None if bajas["visita"] is None else det_v
    pr["con_picks"] = False
    if dfs["local"] is not None and dfs["visita"] is not None:
        fr_l = _factores_rival(dfs["local"], dfs["visita"])
        fr_v = _factores_rival(dfs["visita"], dfs["local"])
        pr["picks_l"], pr["notas_l"] = _picks_equipo(dfs["local"], bajas["local"], fr_l)
        pr["picks_v"], pr["notas_v"] = _picks_equipo(dfs["visita"], bajas["visita"], fr_v)
        pr["con_picks"] = True
    res = fa.preparar(t, p, pr, liga_espn, dfs, bajas, _prob_no_juega)
    if isinstance(res, dict):   # para el historial (football_registro): probabilidades del modelo y picks de jugadores
        res["reg"] = {k: pr.get(k) for k in ("p_l", "p_x", "p_v", "ll", "lv", "total", "margen", "marcador", "btts", "con_picks",
                                              "picks_l", "picks_v")}
    return res


def _hilos(n):
    """Grupo de hilos que heredan el contexto de Streamlit (para que las funciones con caché funcionen dentro)."""
    return ThreadPoolExecutor(n, initializer=fl._hilo_con_ctx())


class _Incompleto(Exception):
    """ESPN falló en parte: el resultado se muestra, pero no se guarda en caché (así se reintenta en el siguiente clic)."""

    def __init__(self, pr):
        super().__init__("análisis incompleto")
        self.pr = pr


@st.cache_data(ttl=600, show_spinner=False)
def _calcular_cache(_t, _p, liga_espn, con_picks, clave):
    """El análisis completo de cada partido se recuerda 10 minutos: volver a la pestaña o tocar un botón es inmediato."""
    pr = _calcular(_t, _p, liga_espn, con_picks)
    if pr and (pr["bajas_l"] is None or pr["bajas_v"] is None or (con_picks and not pr["con_picks"])):
        raise _Incompleto(pr)
    return pr


_VERSION_MODELO = 4     # súbelo al cambiar el modelo: así la caché no sirve resultados del modelo anterior


def _clave(t, p):
    return (_VERSION_MODELO, p["id"], p["fecha"], p["local"]["fd"], p["visita"]["fd"], p.get("linea_total"), str(p.get("cuotas")),
            len(t), str(t.Date.max()), float(t.GF.sum()))


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _comprobar_cache(_t, clave):
    """El acierto comprobado solo cambia cuando llegan partidos nuevos a la liga."""
    return fa.comprobar(_t, _pronostico_base, _completar)


def _guardar_hoy(liga, liga_espn):
    """Guarda en el historial los partidos de HOY que aún no están, incluidos los que ya empezaron o terminaron (la pantalla
    «Hoy» solo lista los que no han empezado). Quedan marcados como «tarde». Devuelve cuántos guardó."""
    dia = _hoy()
    crudo = _calendario(liga_espn, tuple(f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0, 1)))
    del_dia = [p for p in crudo if p["fecha"] and pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).date() == dia]
    faltan = freg.sin_registrar(liga_espn, del_dia)
    if not faltan:
        return 0
    t = liga.t
    ultima = t.loc[t.Date.idxmax(), "Temporada"]
    actuales = set(t.loc[t.Temporada == ultima, "Equipo"])
    nombres = tuple(sorted(actuales if len(actuales) >= 4 else t.Equipo.unique()))
    partidos = sorted(_asignar(faltan, nombres, liga_espn), key=lambda x: x["fecha"])
    picks = st.session_state.get("fut_prox_jug", True)
    try:
        comprobado = _comprobar_cache(t, (_VERSION_MODELO, st.session_state.get("f_liga"), len(t), str(t.Date.max()), float(t.GF.sum())))
    except Exception:  # noqa: BLE001
        comprobado = {}

    def uno(p):
        try:
            try:
                pr = _calcular_cache(t, p, liga_espn, picks, _clave(t, p))
            except _Incompleto as parcial:
                pr = parcial.pr
            if not pr:
                return p["id"], None, None
            pr = {**pr, "comprobado": comprobado}
            return p["id"], pr, fa.pronostico_html(p, pr)
        except Exception:  # noqa: BLE001
            log.exception("historial: no se pudo analizar el partido %s", p["id"])
            return p["id"], None, None
    analisis, vistas = {}, {}
    with _hilos(3) as ex:
        for gid, pr, html in ex.map(uno, partidos):
            analisis[gid] = pr
            if html:
                p = next(x for x in partidos if x["id"] == gid)
                hora = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M")
                vistas[gid] = {"cab": fa.cabecera(p, hora), "html": html}
    freg.registrar(liga_espn, st.session_state.get("f_liga"), partidos, analisis, vistas, dia, permitir_tarde=True)
    return len(partidos)


def _guardar_hoy_seguro(liga, liga_espn):
    """Envoltorio: nunca debe romper la pantalla."""
    try:
        with st.spinner("Guardando en el historial los partidos de hoy…"):
            _guardar_hoy(liga, liga_espn)
    except Exception:  # noqa: BLE001
        log.exception("no se pudieron guardar los partidos de hoy en el historial")


def _cuerpo(liga):
    st.subheader("📅 Próximos partidos")
    if liga.codigo == "INT":
        st.info("Los próximos partidos están disponibles para las ligas de clubes (no para selecciones).")
        return
    liga_espn = fl.ESPN_LIGA.get(st.session_state.get("f_liga"))
    if not liga_espn:
        st.info("Esta liga no tiene calendario en ESPN, así que no se pueden mostrar sus próximos partidos.")
        return
    cuando = st.radio("Día", ["Hoy", "Mañana", "📊 Historial"], horizontal=True, key="fut_prox_dia", label_visibility="collapsed")
    if cuando == "📊 Historial":
        _guardar_hoy_seguro(liga, liga_espn)    # los partidos de hoy que aún no estén guardados (también los ya empezados)
        try:
            freg.panel_historial()
        except Exception as e:  # noqa: BLE001
            log.exception("historial de fútbol")
            st.caption(f"No se pudo leer el historial: {type(e).__name__}: {e}")
        return
    dia = _hoy() + (timedelta(days=1) if cuando == "Mañana" else timedelta(0))
    picks = st.toggle("🧍 Datos de jugadores (picks, foco, bajas, emparejamientos y simulación)", value=True, key="fut_prox_jug",
                      help="Descarga las alineaciones de los últimos partidos de cada equipo (ESPN). La primera vez del día tarda; "
                           "después quedan guardadas una hora. Apágalo si solo quieres ver rápido el pronóstico y los picks del partido.")

    try:
        crudo = _calendario(liga_espn, tuple(f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0, 1)))
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo leer el calendario de ESPN: {e}")
        return
    partidos = [p for p in crudo if p["estado"] == "pre" and p["fecha"]
                and pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).date() == dia]
    if not partidos:
        if cuando == "Hoy":    # todos los de hoy ya empezaron o terminaron: igual se guardan en el historial
            _guardar_hoy_seguro(liga, liga_espn)
        st.info("No hay partidos por jugar ese día en esta liga.")
        return

    t = liga.t
    ultima = t.loc[t.Date.idxmax(), "Temporada"]
    actuales = set(t.loc[t.Temporada == ultima, "Equipo"])
    nombres = tuple(sorted(actuales if len(actuales) >= 4 else t.Equipo.unique()))
    partidos = sorted(_asignar(partidos, nombres, liga_espn), key=lambda x: x["fecha"])
    st.markdown(f"<style>{_css_fondos(partidos)}</style>", unsafe_allow_html=True)

    try:
        with st.spinner("Revisando partidos pasados…"):
            comprobado = _comprobar_cache(t, (_VERSION_MODELO, st.session_state.get("f_liga"), len(t), str(t.Date.max()),
                                              float(t.GF.sum())))
    except Exception:  # noqa: BLE001
        log.exception("no se pudo comprobar el acierto")
        comprobado = {}

    def uno(p):
        try:
            try:
                pr = _calcular_cache(t, p, liga_espn, picks, _clave(t, p))
            except _Incompleto as parcial:
                pr = parcial.pr
            if pr:
                pr = {**pr, "comprobado": comprobado}
            return p["id"], pr, (fa.pronostico_html(p, pr) if pr else None)
        except Exception:  # noqa: BLE001
            log.exception("no se pudo analizar el partido %s", p["id"])
            return p["id"], None, None

    barra = st.progress(0.0, text="Analizando partidos…" + (" (la primera vez descarga alineaciones y tarda)" if picks else ""))
    resultados, analisis = {}, {}
    with _hilos(3) as ex:     # varios partidos a la vez
        for i, (gid, pr, html) in enumerate(ex.map(uno, partidos), 1):
            resultados[gid] = html
            analisis[gid] = pr
            barra.progress(i / len(partidos), text=f"Analizando partidos… {i} de {len(partidos)}")
    barra.empty()

    vistas = {}     # la tarjeta tal como se ve, para guardarla en el historial
    for p in partidos:
        L, V = p["local"], p["visita"]
        hora = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M")
        cuerpo = resultados.get(p["id"]) or (
            '<div class="pr"><div class="pr-bajas">Sin datos suficientes para proyectar este partido '
            '(falta historial de alguno de los equipos en la liga cargada) o falló la descarga.</div></div>')
        if resultados.get(p["id"]):
            vistas[p["id"]] = {"cab": fa.cabecera(p, hora), "html": resultados[p["id"]]}
        with st.container(key=f"fut_prox_fila_{p['id']}"):
            st.markdown(f'<details class="gm"><summary>{fa.cabecera(p, hora)}</summary><div class="gm-b">{cuerpo}</div></details>',
                        unsafe_allow_html=True)
            analizable = bool(L["id"] and V["id"])
            st.button("🎯 Analizar en Líneas", key=f"fut_prox_lin_{p['id']}", type="primary", disabled=not analizable,
                      on_click=_a_lineas, args=(L["id"], V["id"], _linea_total(p)),
                      help="Carga estos dos equipos (A = local, B = visita) y la línea de total de goles en el análisis de abajo."
                           if analizable else "Este equipo no está en los datos de la liga cargada (por ejemplo, recién ascendido).")
    try:   # guarda pronósticos y simulaciones en el historial (carpeta .cache_picks_futbol); nunca debe romper la pantalla
        freg.registrar(liga_espn, st.session_state.get("f_liga"), partidos, analisis, vistas, dia)
    except Exception:  # noqa: BLE001
        log.exception("no se pudo registrar el historial de fútbol")
    if cuando == "Hoy":     # los de hoy que ya empezaron (no se listan arriba) también quedan en el historial
        _guardar_hoy_seguro(liga, liga_espn)
    st.caption("Probabilidades de un modelo con los partidos de la liga cargada, no una garantía. Las cuotas de la cabecera son de ESPN y "
               "solo aparecen si las publica. Las «cuotas estimadas» no son cuotas reales: compáralas con tu casa. "
               "Lesiones y alineaciones: ESPN.")


def proximos(liga):
    """Panel «Próximos partidos» (hoy o mañana) de la liga cargada. Va en la pestaña «Líneas», antes de football_lineas.render()."""
    st.markdown(f"<style>{fa.CSS}</style>", unsafe_allow_html=True)
    with st.container(key="fut_prox_panel"):
        try:
            _cuerpo(liga)
        except Exception as e:  # noqa: BLE001  (un fallo aquí no debe tumbar el resto de la página)
            st.error(f"No se pudieron mostrar los próximos partidos: {e}")


# ===========================================================================
# CARTELERA DE TODAS LAS LIGAS
# Un solo panel con los partidos de hoy o mañana de todas las ligas (y copas), con la simulación de cada uno a la vista.
# El análisis completo (bajas, picks de jugadores, mercado) se calcula solo al abrir un partido, para que la pantalla cargue rápido.
# ===========================================================================
# Competiciones que solo tienen calendario (no hay historial cargado para simularlas)
EXTRA_COMPETICIONES = {
    "Champions League": "uefa.champions", "Europa League": "uefa.europa", "Conference League": "uefa.europa.conf",
    "Copa Libertadores": "conmebol.libertadores", "Copa Sudamericana": "conmebol.sudamericana",
    "Primera División (Chile)": "chi.1", "Concacaf Champions Cup": "concacaf.champions",
}

_CSS_CARTELERA = """
/* ---- encabezado de la pantalla ---- */
.cr-head{display:flex;align-items:center;gap:12px;margin:2px 0 10px}
.cr-head-ic{display:grid;place-items:center;width:42px;height:42px;border-radius:13px;font-size:1.25rem;flex:none;
  background:linear-gradient(135deg,#eef2ff,#e0e7ff);border:1px solid #c7d2fe;box-shadow:0 8px 18px -12px rgba(79,70,229,.6)}
.cr-head h2{margin:0;padding:0;font-size:1.45rem;line-height:1.15;font-weight:800;letter-spacing:-.015em;color:#0f172a}
.cr-head p{margin:2px 0 0;font-size:.82rem;color:#64748b;font-weight:500}
.cr-fecha{display:flex;align-items:center;flex-wrap:wrap;gap:6px 10px;margin:6px 0 12px;font-size:.84rem;color:#475569;font-weight:600}
.cr-fecha b{color:#0f172a;font-weight:800}
.cr-fecha i{width:4px;height:4px;border-radius:50%;background:#cbd5e1;display:inline-block}
/* ---- resumen «de un vistazo» y tablas de líneas ---- */
.cr-res{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px;margin:2px 0 20px}
.cr-dato{position:relative;overflow:hidden;display:flex;flex-direction:column;justify-content:space-between;gap:7px;min-width:0;min-height:112px;
  background:#fff;border:1px solid #e2e8f4;border-radius:16px;padding:13px 15px 12px 18px;
  box-shadow:0 1px 2px rgba(15,23,42,.04),0 14px 28px -22px rgba(30,41,90,.5);transition:transform .18s,box-shadow .18s,border-color .18s}
.cr-dato::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--c,#6366f1)}
.cr-dato:hover{transform:translateY(-1px);border-color:#c7d2fe;box-shadow:0 1px 2px rgba(15,23,42,.04),0 18px 30px -20px rgba(79,70,229,.45)}
.cr-dato small{display:flex;align-items:center;gap:7px;font-size:.64rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase;color:#64748b}
.cr-dato small em,.cr-th em{font-style:normal;font-size:.95rem;letter-spacing:0}
.cr-num{font-size:2.1rem;line-height:1;font-weight:800;letter-spacing:-.03em;color:#0f172a}
.cr-dato .sub{display:block;font-size:.76rem;color:var(--c,#6366f1);font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cr-par{display:flex;align-items:center;gap:6px;min-width:0}
.cr-par b{font-size:.84rem;font-weight:800;color:#0f172a;white-space:nowrap}
.cr-par b.dim{color:#64748b;font-weight:700}
.cr-par i{font-style:normal;font-size:.62rem;font-weight:800;color:#cbd5e1;padding:0 1px}
.cr-esc{width:22px;height:22px;flex:none;object-fit:contain}
.cr-esc.ph{display:grid;place-items:center;border-radius:50%;background:#f1f5f9;border:1px solid #e2e8f0;color:#64748b;font-size:.5rem;font-weight:800}
.cr-dato .cr-par{gap:8px}
.cr-dato .cr-par b{font-size:1.12rem;letter-spacing:-.01em}
.cr-dato .cr-esc{width:32px;height:32px}.cr-dato .cr-esc.ph{font-size:.62rem}
.cr-dato .cr-par i{font-size:.7rem}
.cr-sec{display:flex;align-items:baseline;flex-wrap:wrap;gap:2px 12px;margin:4px 0 10px}
.cr-sec-t{font-size:1.05rem;font-weight:800;letter-spacing:-.01em;color:#0f172a}
.cr-sec-s{font-size:.8rem;color:#64748b;font-weight:500}
.cr-tabs{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px;margin:0 0 22px}
.cr-t{background:#fff;border:1px solid #e2e8f4;border-top:3px solid var(--c,#6366f1);border-radius:16px;padding:12px 14px 4px;min-width:0;
  box-shadow:0 1px 2px rgba(15,23,42,.04),0 14px 28px -22px rgba(30,41,90,.5)}
.cr-th{display:flex;align-items:center;gap:8px;padding-bottom:8px;font-size:.84rem;font-weight:800;color:#0f172a}
.cr-th span{margin-left:auto;font-size:.6rem;letter-spacing:.09em;text-transform:uppercase;color:#94a3b8;font-weight:800}
.cr-r{display:grid;grid-template-columns:20px minmax(0,1fr) auto 38px;align-items:center;gap:10px;padding:8px 0;border-top:1px solid #eef2f8}
.cr-n{display:grid;place-items:center;width:20px;height:20px;border-radius:7px;background:#f1f5f9;color:#64748b;font-size:.68rem;font-weight:800}
.cr-r.top .cr-n{background:var(--c,#6366f1);color:#fff}
.cr-v{display:flex;align-items:center;justify-content:flex-end;gap:8px}
.cr-v b{min-width:36px;text-align:right;font-size:.9rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums;white-space:nowrap}
.cr-b{flex:none;display:flex;width:42px;height:6px;border-radius:99px;background:#e8edf6;overflow:hidden}
.cr-b i{display:block;height:100%;background:var(--c,#6366f1)}
.cr-h{text-align:right;font-size:.7rem;font-weight:700;color:#94a3b8;font-variant-numeric:tabular-nums}
@media(max-width:420px){.cr-tabs{grid-template-columns:minmax(0,1fr)}.cr-r{gap:8px}.cr-b{width:30px}}
/* ---- barra de probabilidades ---- */
.pxr-bar{display:flex;height:8px;border-radius:99px;overflow:hidden;background:#e5e7eb}
.pxr-bar i{display:block;height:100%}.pxr-bar .l{background:#4f46e5}.pxr-bar .x{background:#cbd5e1}.pxr-bar .v{background:#f59e0b}
/* ---- fila de un partido (prefijo pxr- para no chocar con las clases pf-* del análisis) ---- */
[class*="st-key-fut_px_fila_"]{gap:.45rem !important;background:#fff;border:1px solid #e2e8f4;border-radius:18px;padding:14px 18px 16px;margin-bottom:2px;
  box-shadow:0 1px 2px rgba(15,23,42,.04),0 14px 30px -24px rgba(15,23,42,.5);transition:border-color .18s,box-shadow .18s}
[class*="st-key-fut_px_fila_"]:hover{border-color:#c7d2fe;box-shadow:0 1px 2px rgba(15,23,42,.04),0 18px 34px -22px rgba(79,70,229,.45)}
[class*="st-key-fut_px_fila_"]:has(.pxr.on){border-color:#818cf8;box-shadow:0 0 0 3px rgba(99,102,241,.12),0 18px 34px -22px rgba(79,70,229,.45)}
[data-testid="stMarkdownContainer"] .pxr,[data-testid="stMarkdownContainer"] .pxr-foot{margin-bottom:0 !important}
.pxr{display:flex;flex-wrap:wrap;align-items:center;gap:10px 26px}
.pxr-id{flex:1 1 260px;min-width:0;display:flex;align-items:center;gap:14px}
.pxr-hora{flex:none;min-width:58px;text-align:center;padding:8px 6px;border-radius:12px;background:#eef2ff;border:1px solid #e0e7ff;
  color:#4338ca;font-weight:800;font-size:.95rem;font-variant-numeric:tabular-nums;letter-spacing:.01em}
.pxr-eqs{min-width:0;display:flex;flex-direction:column;gap:6px}
.pxr-eq{display:flex;align-items:center;gap:9px;min-width:0}
.pxr-eq img,.pxr-ph{width:26px;height:26px;flex:none;object-fit:contain}
.pxr-ph{display:grid;place-items:center;border-radius:50%;background:#f1f5f9;border:1px solid #e2e8f0;color:#64748b;font-size:.55rem;font-weight:800}
.pxr-eq span:last-child{min-width:0;font-size:.97rem;font-weight:700;color:#0f172a;line-height:1.2;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pxr-p{flex:1 1 190px;min-width:170px;max-width:340px}
.pxr-pct{display:flex;justify-content:space-between;gap:6px;margin-top:5px;font-size:.74rem;font-weight:700;color:#64748b;white-space:nowrap}
.pxr-pct b{font-weight:800;color:#334155}.pxr-pct .top b{color:#0f172a}
.pxr-pct .m{color:#94a3b8}
.pxr-st{flex:0 0 auto;display:flex;gap:6px}
.pxr-st>div{padding:2px 16px 2px 14px;border-left:1px solid #e8edf6}.pxr-st>div:first-child{border-left:0;padding-left:0}
.pxr-st small{display:block;font-size:.62rem;font-weight:800;letter-spacing:.07em;text-transform:uppercase;color:#94a3b8;white-space:nowrap}
.pxr-st b{display:block;margin-top:2px;font-size:1.05rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums;white-space:nowrap}
.pxr-st b.hi{color:#4f46e5}
.pxr-sin{flex:1 1 220px;font-size:.8rem;color:#94a3b8;font-weight:600}
.pxr-foot{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;padding-top:10px;border-top:1px dashed #e8edf6}
.pxr-liga{font-size:.74rem;font-weight:700;color:#64748b;margin-right:4px}
.pxr-foot span.t{font-size:.68rem;font-weight:700;padding:2px 9px;border-radius:99px;background:#f1f5f9;color:#334155;border:1px solid #e2e8f0}
.pxr-foot .t.hot{background:#fff1f2;border-color:#fecdd3;color:#be123c}.pxr-foot .t.fav{background:#eef2ff;border-color:#c7d2fe;color:#3730a3}
.pxr-foot .t.eq{background:#f0fdf4;border-color:#bbf7d0;color:#166534}
/* ---- botones de la fila ---- */
[class*="st-key-fut_px_ab_"] button,[class*="st-key-fut_px_lin_"] button{min-height:42px;border-radius:12px;font-weight:700;font-size:.88rem;
  white-space:nowrap;transition:background .15s,border-color .15s,box-shadow .15s,transform .15s}
[class*="st-key-fut_px_ab_"] button p,[class*="st-key-fut_px_lin_"] button p{color:inherit !important;font-weight:700;font-size:.88rem !important;line-height:1.2 !important;margin:0 !important}
[class*="st-key-fut_px_ab_"] button{background:#fff;border:1px solid #d5dcea;color:#1e293b}
[class*="st-key-fut_px_ab_"] button:hover:not(:disabled){border-color:#6366f1;color:#4338ca;background:#f5f6ff}
[class*="st-key-fut_px_lin_"] button:not(:disabled){background:linear-gradient(135deg,#4f46e5,#6366f1);border:1px solid #4f46e5;color:#fff;
  box-shadow:0 10px 20px -12px rgba(79,70,229,.75)}
[class*="st-key-fut_px_lin_"] button:hover:not(:disabled){filter:brightness(1.07);transform:translateY(-1px)}
[class*="st-key-fut_px_ab_"] button:disabled,[class*="st-key-fut_px_lin_"] button:disabled{opacity:.5;cursor:not-allowed}
/* ---- filtros ---- */
[class*="st-key-fut_px_ligas"] label p,[class*="st-key-fut_px_eq1"] label p,[class*="st-key-fut_px_orden"] label p{font-size:.78rem;font-weight:700;color:#475569}
[class*="st-key-fut_px_ligas"] [data-baseweb="select"]>div,[class*="st-key-fut_px_eq1"] [data-baseweb="select"]>div,
[class*="st-key-fut_px_orden"] [data-baseweb="select"]>div{min-height:44px;border-radius:12px;background:#fff;border-color:#d5dcea;transition:border-color .15s,box-shadow .15s}
[class*="st-key-fut_px_ligas"] [data-baseweb="select"]>div:focus-within,[class*="st-key-fut_px_eq1"] [data-baseweb="select"]>div:focus-within,
[class*="st-key-fut_px_orden"] [data-baseweb="select"]>div:focus-within{border-color:#6366f1 !important;box-shadow:0 0 0 3px rgba(99,102,241,.18) !important}
/* el iframe del buscador mide 0: que no deje un hueco entre los filtros */
[data-testid="stElementContainer"]:has(iframe[height="0"]),.element-container:has(iframe[height="0"]){position:absolute;width:0;height:0;overflow:hidden;
  opacity:0;pointer-events:none}
@media(max-width:640px){.pxr{gap:10px 14px}.pxr-p{max-width:none}.pxr-st>div:first-child{border-left:0;padding-left:0}.cr-head h2{font-size:1.2rem}}
"""


@st.cache_data(ttl=900, show_spinner=False)
def _mapa_ids():
    """{(liga, nombre de equipo): id} de la lista de «Líneas», para que «Analizar» cargue exactamente a esos equipos."""
    import football as fb   # aquí dentro: football importa este módulo
    primera = next(iter(fb.LIGAS))
    todos, _ = fl._catalogo(fb.universos(primera, None), primera)
    return {(e["_u"], e["nombre"]): e["id"] for e in todos}


@st.cache_data(ttl=900, show_spinner=False)
def _sim_cache(_t, nom_l, nom_v, clave):
    """Resumen de la simulación de un partido (solo el modelo de goles; el análisis completo se abre aparte)."""
    base = _pronostico_base(_t, nom_l, nom_v)
    if not base:
        return None
    pr = _completar(base)
    m = pr["m"]
    n = len(m)
    top = sorted(((m[i][j], i, j) for i in range(n) for j in range(n)), reverse=True)[:3]
    return {"p_l": pr["p_l"], "p_x": pr["p_x"], "p_v": pr["p_v"], "ll": pr["ll"], "lv": pr["lv"], "total": pr["total"],
            "btts": pr["btts"], "o25": sum(m[i][j] for i in range(n) for j in range(n) if i + j >= 3), "top": top}


def _etiquetas(sim, ab_l, ab_v):
    """[(clase, texto)] con lo más llamativo del partido."""
    t = []
    if sim["total"] >= 3.0:
        t.append(("hot", "🔥 Muchos goles"))
    elif sim["total"] <= 2.1:
        t.append(("", "🧊 Pocos goles"))
    if abs(sim["p_l"] - sim["p_v"]) < 0.12:
        t.append(("eq", "⚖️ Parejo"))
    elif max(sim["p_l"], sim["p_v"]) >= 0.60:
        t.append(("fav", f"⭐ Favorito claro: {ab_l if sim['p_l'] > sim['p_v'] else ab_v}"))
    if sim["btts"] >= 0.60:
        t.append(("", "🤝 Ambos anotan"))
    if sim["o25"] >= 0.60:
        t.append(("", "📈 Más de 2.5 goles"))
    return t


def _escudo(e):
    """Escudo del equipo; si no hay (o la URL no es segura) un círculo con sus siglas."""
    url = _logo_ok(e.get("logo"))
    if url:
        return f'<img src="{_e(url)}" alt="">'
    return f'<span class="pxr-ph">{_e((e.get("abbr") or "?")[:3])}</span>'


def _fila_cartelera(p, hora, liga_n, sim, abierto=False):
    """Un partido como fila: hora, los dos equipos (uno sobre otro), probabilidades y tres datos clave."""
    L, V = p["local"], p["visita"]
    ident = (f'<div class="pxr-id"><div class="pxr-hora">{_e(hora)}</div><div class="pxr-eqs">'
             f'<div class="pxr-eq">{_escudo(L)}<span>{_e(L["nombre"])}</span></div>'
             f'<div class="pxr-eq">{_escudo(V)}<span>{_e(V["nombre"])}</span></div></div></div>')
    on = " on" if abierto else ""
    if not sim:
        return (f'<div class="pxr{on}">{ident}<div class="pxr-sin">Solo calendario: no hay historial suficiente para simular este partido.</div></div>')
    pl, px, pv = round(100 * sim["p_l"]), round(100 * sim["p_x"]), round(100 * sim["p_v"])
    pv = 100 - pl - px if pl + px + pv != 100 else pv
    ab_l, ab_v = _e(L["abbr"]), _e(V["abbr"])
    fav_l, fav_v = pl > pv and pl > px, pv > pl and pv > px
    barra = (f'<div class="pxr-p"><div class="pxr-bar"><i class="l" style="width:{pl}%"></i><i class="x" style="width:{px}%"></i>'
             f'<i class="v" style="width:{pv}%"></i></div><div class="pxr-pct">'
             f'<span class="{"top" if fav_l else ""}">{ab_l} <b>{pl}%</b></span><span class="m">Emp. {px}%</span>'
             f'<span class="{"top" if fav_v else ""}"><b>{pv}%</b> {ab_v}</span></div></div>')
    o25, btts = round(100 * sim["o25"]), round(100 * sim["btts"])
    goles = f"{sim['ll']:.1f} – {sim['lv']:.1f}"

    def d(rot, val, alto=False):
        clase = ' class="hi"' if alto else ""
        return f"<div><small>{rot}</small><b{clase}>{val}</b></div>"
    datos = ('<div class="pxr-st">' + d("Goles esperados", goles) + d("+2.5 goles", f"{o25}%", o25 >= 60)
             + d("Ambos anotan", f"{btts}%", btts >= 60) + "</div>")
    return f'<div class="pxr{on}">{ident}{barra}{datos}</div>'


def _pie_cartelera(p, liga_n, sim):
    """Competición y etiquetas del partido, a todo el ancho bajo la fila."""
    tags = ""
    if sim:
        tags = "".join(f'<span class="t {c}">{_e(x)}</span>'
                       for c, x in _etiquetas(sim, p["local"]["abbr"], p["visita"]["abbr"]))
    return f'<div class="pxr-foot"><span class="pxr-liga">{_e(liga_n)}</span>{tags}</div>'


_JS_BUSCADOR = r"""
<script>
(function () {
  var W = window.parent, D = W.document;
  if (W.__pxBuscador) return;            // una sola vez, aunque Streamlit repinte la página
  W.__pxBuscador = true;
  var norm = function (t) { return (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim(); };
  var MAX = 3;                           // sugerencias visibles
  var enEquipo = function (el) { return el && el.closest && el.closest('[class*="st-key-fut_px_eq"]'); };

  // 1) con cada letra se filtran las filas de partidos (sin esperar a Enter)
  D.addEventListener("input", function (e) {
    if (!enEquipo(e.target)) return;
    var q = norm(e.target.value);
    D.querySelectorAll('[class*="st-key-fut_px_fila_"]').forEach(function (f) {
      f.style.display = (!q || norm(f.innerText).indexOf(q) >= 0) ? "" : "none";
    });
  }, true);

  // 2) el desplegable muestra como máximo 3 equipos (y oculta «Select N matches»)
  var recortar = function () {
    if (!enEquipo(D.activeElement)) return;
    var items = D.querySelectorAll('ul[role="listbox"] li');
    var n = 0;
    items.forEach(function (li) {
      var t = li.innerText || "";
      var oculto = /^select\s+\d+|^seleccionar\s+\d+/i.test(t.trim()) || n >= MAX;
      if (!oculto) n++;
      li.style.display = oculto ? "none" : "";
    });
  };
  var pendiente = false;                 // las mutaciones llegan a ráfagas: se recorta una sola vez por fotograma
  var programar = function () {
    if (pendiente) return;
    pendiente = true;
    W.requestAnimationFrame(function () { pendiente = false; recortar(); });
  };
  new W.MutationObserver(programar).observe(D.body, {childList: true, subtree: true});
  D.addEventListener("input", function () { setTimeout(recortar, 0); }, true);

  // al elegir un equipo (o vaciar el campo) Streamlit vuelve a filtrar: se muestran las filas que él decida
  D.addEventListener("focusout", function (e) {
    if (!enEquipo(e.target)) return;
    D.querySelectorAll('[class*="st-key-fut_px_fila_"]').forEach(function (f) { f.style.display = ""; });
  }, true);
})();
</script>
"""


def _esc_cr(e):
    """Escudo del resumen; sin logo (o con URL no segura) un círculo con las siglas."""
    url = _logo_ok(e.get("logo"))
    if url:
        return f'<img class="cr-esc" src="{_e(url)}" alt="">'
    return f'<span class="cr-esc ph">{_e((e.get("abbr") or "?")[:3])}</span>'


def _par_html(L, V, fav=None):
    """Escudo + siglas de los dos equipos; el no favorito (fav = «l» o «v») va atenuado."""
    bl = ' class="dim"' if fav == "v" else ""
    bv = ' class="dim"' if fav == "l" else ""
    return f'{_esc_cr(L)}<b{bl}>{_e(L["abbr"])}</b><i>vs</i>{_esc_cr(V)}<b{bv}>{_e(V["abbr"])}</b>'


def _lado_fav(sim):
    return "l" if sim["p_l"] >= sim["p_v"] else "v"


def _barra1(pct):
    return f'<span class="cr-b"><i style="width:{max(0, min(100, pct))}%"></i></span>'


def _barra3(a, b, c):
    return (f'<span class="cr-b"><i style="width:{a}%;background:#4f46e5"></i><i style="width:{b}%;background:#cbd5e1"></i>'
            f'<i style="width:{c}%;background:#f59e0b"></i></span>')


def _resumen_html(filas, n_top=5):
    """Tarjetas «de un vistazo» y tablas Top con las líneas más claras del día, con los escudos de cada partido."""
    con = [f for f in filas if f["sim"]]
    pct = lambda x: round(100 * x)   # noqa: E731

    def tarjeta(ico, rot, color, cuerpo, sub):
        return (f'<div class="cr-dato" style="--c:{color}"><small><em>{ico}</em>{rot}</small>{cuerpo}'
                f'<span class="sub" title="{_e(sub)}">{_e(sub)}</span></div>')
    tarjetas = [tarjeta("📅", "Partidos", "#6366f1", f'<div class="cr-num">{len(filas)}</div>',
                        f'{len({f["liga"] for f in filas})} competiciones')]
    if con:
        goles = max(con, key=lambda f: f["sim"]["total"])
        parejo = min(con, key=lambda f: abs(f["sim"]["p_l"] - f["sim"]["p_v"]))
        fav = max(con, key=lambda f: max(f["sim"]["p_l"], f["sim"]["p_v"]))
        par = lambda f, lado=None: f'<div class="cr-par">{_par_html(f["p"]["local"], f["p"]["visita"], lado)}</div>'   # noqa: E731
        tarjetas += [
            tarjeta("🔥", "Más goles esperados", "#f97316", par(goles), f'{goles["sim"]["total"]:.1f} goles · {goles["liga"]}'),
            tarjeta("⚖️", "Más parejo", "#0ea5e9", par(parejo),
                    f'{pct(parejo["sim"]["p_l"])}% – {pct(parejo["sim"]["p_v"])}% · {parejo["liga"]}'),
            tarjeta("⭐", "Favorito más claro", "#f59e0b", par(fav, _lado_fav(fav["sim"])),
                    f'{pct(max(fav["sim"]["p_l"], fav["sim"]["p_v"]))}% de ganar · {fav["liga"]}')]
    out = f'<div class="cr-res">{"".join(tarjetas)}</div>'
    if not con:
        return out

    def fila(i, f, valor, barra, lado=None):
        p = f["p"]
        tip = f'{p["local"]["nombre"]} vs {p["visita"]["nombre"]} · {f["liga"]}'
        return (f'<div class="cr-r{" top" if i == 0 else ""}" title="{_e(tip)}"><span class="cr-n">{i + 1}</span>'
                f'<div class="cr-par">{_par_html(p["local"], p["visita"], lado)}</div>'
                f'<div class="cr-v"><b>{valor}</b>{barra}</div><span class="cr-h">{f["hora"].strftime("%H:%M")}</span></div>')

    def tabla(ico, titulo, color, orden, valor):
        filas_t = "".join(fila(i, f, *valor(f)) for i, f in enumerate(sorted(con, key=orden)[:n_top]))
        return (f'<div class="cr-t" style="--c:{color}"><div class="cr-th"><em>{ico}</em>{titulo}<span>Top {min(n_top, len(con))}</span></div>'
                f'{filas_t}</div>')

    def tres(f):
        s_ = f["sim"]
        a, b = pct(s_["p_l"]), pct(s_["p_x"])
        return a, b, max(0, 100 - a - b)
    tablas = [
        tabla("📈", "Más de 2.5 goles", "#4f46e5", lambda f: -f["sim"]["o25"],
              lambda f: (f'{pct(f["sim"]["o25"])}%', _barra1(pct(f["sim"]["o25"])))),
        tabla("🤝", "Ambos anotan", "#10b981", lambda f: -f["sim"]["btts"],
              lambda f: (f'{pct(f["sim"]["btts"])}%', _barra1(pct(f["sim"]["btts"])))),
        tabla("⭐", "Favoritos claros", "#f59e0b", lambda f: -max(f["sim"]["p_l"], f["sim"]["p_v"]),
              lambda f: (f'{pct(max(f["sim"]["p_l"], f["sim"]["p_v"]))}%', _barra1(pct(max(f["sim"]["p_l"], f["sim"]["p_v"]))),
                         _lado_fav(f["sim"]))),
        tabla("⚖️", "Partidos parejos", "#0ea5e9", lambda f: abs(f["sim"]["p_l"] - f["sim"]["p_v"]),
              lambda f: (f'{pct(f["sim"]["p_l"])}–{pct(f["sim"]["p_v"])}%', _barra3(*tres(f)))),
        tabla("🧊", "Menos de 2.5 goles", "#64748b", lambda f: f["sim"]["o25"],
              lambda f: (f'{100 - pct(f["sim"]["o25"])}%', _barra1(100 - pct(f["sim"]["o25"])))),
        tabla("🔥", "Más goles esperados", "#f97316", lambda f: -f["sim"]["total"],
              lambda f: (f'{f["sim"]["total"]:.1f}', _barra1(round(100 * min(f["sim"]["total"], 5) / 5)))),
    ]
    return (out + f'<div class="cr-sec"><div class="cr-sec-t">Líneas del día</div>'
            f'<div class="cr-sec-s">Los {n_top} partidos con más probabilidad en cada línea, según el modelo</div></div>'
            f'<div class="cr-tabs">{"".join(tablas)}</div>')


_DIAS_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MESES_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def _fecha_larga(d):
    """«Martes 1 de diciembre» (sin depender del idioma del servidor)."""
    return f"{_DIAS_ES[d.weekday()].capitalize()} {d.day} de {_MESES_ES[d.month - 1]}"


def _alternar_abierto(pid):
    ab = st.session_state.setdefault("fut_px_abiertos", set())
    ab.symmetric_difference_update({pid})


def _partidos_de_todas(dia):
    """[(nombre de liga, código ESPN, partido)] de todos los partidos por jugar de ese día, en todas las ligas y copas."""
    ligas = {**fl.ESPN_LIGA, **{k: v for k, v in EXTRA_COMPETICIONES.items() if v not in fl.ESPN_LIGA.values()}}
    dias = tuple(f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0, 1))

    def uno(item):
        nombre, espn = item
        try:
            crudo = _calendario(espn, dias)
        except Exception:  # noqa: BLE001
            return []
        return [(nombre, espn, p) for p in crudo if p["estado"] == "pre" and p["fecha"]
                and pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).date() == dia]
    with _hilos(12) as ex:
        return [x for lista in ex.map(uno, ligas.items()) for x in lista]


def _abrir_analisis(p, liga_n, espn, t, picks, dia):
    """Análisis completo de un partido (el mismo de «Próximos»): bajas, picks, cuotas, simulación."""
    st.markdown(f"<style>{_css_fondos([p])}</style>", unsafe_allow_html=True)
    hora = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M")
    with st.spinner("Analizando el partido…"):
        try:
            try:
                pr = _calcular_cache(t, p, espn, picks, _clave(t, p))
            except _Incompleto as parcial:
                pr = parcial.pr
            comprobado = _comprobar_cache(t, (_VERSION_MODELO, liga_n, len(t), str(t.Date.max()), float(t.GF.sum())))
            pr = {**pr, "comprobado": comprobado} if pr else None
            cuerpo = fa.pronostico_html(p, pr) if pr else None
        except Exception:  # noqa: BLE001
            log.exception("cartelera: no se pudo analizar %s", p["id"])
            cuerpo = None
    if not cuerpo:
        st.warning("No se pudo analizar este partido ahora (falta historial o falló la descarga de ESPN).")
        return
    with st.container(key=f"fut_prox_fila_{p['id']}"):
        st.markdown(f'<details class="gm" open><summary>{fa.cabecera(p, hora)}</summary><div class="gm-b">{cuerpo}</div></details>',
                    unsafe_allow_html=True)
    try:   # queda en el historial, como en la pantalla de una sola liga
        freg.registrar(espn, liga_n, [p], {p["id"]: pr}, {p["id"]: {"cab": fa.cabecera(p, hora), "html": cuerpo}}, dia)
    except Exception:  # noqa: BLE001
        log.exception("cartelera: no se pudo registrar en el historial")


def proximos_todas():
    """Cartelera de todas las ligas: quién juega hoy o mañana, con la simulación de cada partido a la vista."""
    import football as fb   # aquí dentro: football importa este módulo
    st.markdown(f"<style>{fa.CSS}{_CSS_CARTELERA}</style>", unsafe_allow_html=True)
    st.markdown('<div class="cr-head"><div class="cr-head-ic">📅</div><div><h2>Próximos partidos</h2>'
                '<p>Todas las ligas y copas · simulación de cada partido</p></div></div>', unsafe_allow_html=True)
    cuando = st.radio("Día", ["Hoy", "Mañana", "📊 Historial"], horizontal=True, key="fut_prox_dia", label_visibility="collapsed")
    if cuando == "📊 Historial":
        try:
            freg.panel_historial()
        except Exception as e:  # noqa: BLE001
            log.exception("historial de fútbol")
            st.caption(f"No se pudo leer el historial: {type(e).__name__}: {e}")
        return
    dia = _hoy() + (timedelta(days=1) if cuando == "Mañana" else timedelta(0))
    st.markdown(f'<div class="cr-fecha"><b>{_fecha_larga(dia)}</b><i></i><span>Horarios en hora local</span></div>', unsafe_allow_html=True)

    with st.spinner("Buscando los partidos de todas las ligas…"):
        crudos = _partidos_de_todas(dia)
    if not crudos:
        st.info("No hay partidos por jugar ese día en las ligas disponibles.")
        return

    # Datos de cada liga (solo las que tienen partidos): tabla de partidos para la simulación
    claves = sorted({n for n, _, _ in crudos if n in fl.ESPN_LIGA})
    with _hilos(6) as ex:
        ligas = dict(zip(claves, ex.map(fb._liga_defecto, claves)))
    ids = _mapa_ids()
    por_liga, filas = {}, []
    for n, espn, p in crudos:
        por_liga.setdefault((n, espn), []).append(p)
    for (n, espn), ps in por_liga.items():
        lg = ligas.get(n)
        if lg is not None:
            t = lg.t
            ultima = t.loc[t.Date.idxmax(), "Temporada"]
            actuales = set(t.loc[t.Temporada == ultima, "Equipo"])
            nombres = tuple(sorted(actuales if len(actuales) >= 4 else t.Equipo.unique()))
            ps = _asignar(ps, nombres, espn)
            for p in ps:
                for lado in ("local", "visita"):
                    p[lado]["id"] = ids.get((n, p[lado]["fd"])) if p[lado].get("fd") else None
            clave_t = (_VERSION_MODELO, n, len(t), str(t.Date.max()), float(t.GF.sum()))
        else:   # competición sin historial: solo calendario
            t, clave_t = None, None
            for p in ps:
                for lado in ("local", "visita"):
                    e = p[lado]
                    e["fd"], e["id"], e["color"] = None, None, None
                    e["nombre"] = next((x for x in e["nombres"] if x), "?")
                    e["abbr"] = e["abbr"] or e["nombre"][:3].upper()
        for p in ps:
            sim = _sim_cache(t, p["local"]["fd"], p["visita"]["fd"], (clave_t, p["local"]["fd"], p["visita"]["fd"])) \
                if t is not None and p["local"].get("fd") and p["visita"].get("fd") else None
            filas.append({"liga": n, "espn": espn, "t": t, "p": p, "sim": sim,
                          "hora": pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA)})

    # --- resumen "de un vistazo" y tablas con las líneas del día
    st.markdown(_resumen_html(filas), unsafe_allow_html=True)

    # --- filtros
    c1, c2, c3 = st.columns([3, 3, 2])
    ligas_hay = sorted({f["liga"] for f in filas})
    sel = c1.multiselect("Ligas", ligas_hay, key="fut_px_ligas", placeholder="Todas las ligas")
    # buscador con sugerencias al instante: al escribir cada letra el desplegable filtra los equipos de hoy (sin pulsar Enter)
    equipos = sorted({e["nombre"] for f in filas if not sel or f["liga"] in sel for e in (f["p"]["local"], f["p"]["visita"])},
                     key=fl.normalizar)
    q = c2.selectbox("Equipo", equipos, index=None, key="fut_px_eq1", placeholder="Buscar equipo…")   # un solo equipo
    components.html(_JS_BUSCADOR, height=0)
    orden = c3.selectbox("Ordenar por", ["Hora", "Más goles esperados", "Más parejos", "Favorito más claro"], key="fut_px_orden")
    picks = st.toggle("🧍 Incluir datos de jugadores en el análisis completo", value=True, key="fut_prox_jug",
                      help="Al abrir un partido, descarga las alineaciones recientes (ESPN) para picks, bajas y emparejamientos. "
                           "La primera vez tarda; luego queda guardado.")
    elegidos = {q} if q else set()
    vis = [f for f in filas if (not sel or f["liga"] in sel)
           and (not elegidos or {f["p"]["local"]["nombre"], f["p"]["visita"]["nombre"]} & elegidos)]
    claves_orden = {"Hora": lambda f: f["hora"],
                    "Más goles esperados": lambda f: -(f["sim"]["total"] if f["sim"] else -1),
                    "Más parejos": lambda f: abs(f["sim"]["p_l"] - f["sim"]["p_v"]) if f["sim"] else 9,
                    "Favorito más claro": lambda f: -(max(f["sim"]["p_l"], f["sim"]["p_v"]) if f["sim"] else -1)}
    vis.sort(key=claves_orden[orden])
    if not vis:
        st.info("Ningún partido coincide con esos filtros.")
        return

    # --- vista «Contenido»: una fila por partido; el análisis completo se abre debajo, a todo el ancho
    abiertos = st.session_state.setdefault("fut_px_abiertos", set())
    for f in vis:
        p = f["p"]
        abierto = p["id"] in abiertos
        with st.container(key=f"fut_px_fila_{p['id']}"):
            c_info, c_ab, c_lin = st.columns([8, 1.5, 1.6], vertical_alignment="center", gap="small")
            c_info.markdown(_fila_cartelera(p, f["hora"].strftime("%H:%M"), f["liga"], f["sim"], abierto), unsafe_allow_html=True)
            c_ab.button("▲ Cerrar" if abierto else "🔎 Análisis", key=f"fut_px_ab_{p['id']}",
                        on_click=_alternar_abierto, args=(p["id"],), use_container_width=True, disabled=f["t"] is None,
                        help=None if f["t"] is not None else "Esta competición solo tiene calendario: no hay historial para analizarla.")
            analizable = bool(p["local"]["id"] and p["visita"]["id"])
            c_lin.button("🎯 En Líneas", key=f"fut_px_lin_{p['id']}", type="primary", disabled=not analizable,
                         on_click=_a_lineas, args=(p["local"]["id"], p["visita"]["id"], _linea_total(p)), use_container_width=True,
                         help="Carga estos dos equipos y la línea de total de goles en «Líneas»." if analizable
                         else "Estos equipos no están en la lista de Líneas.")
            st.markdown(_pie_cartelera(p, f["liga"], f["sim"]), unsafe_allow_html=True)
        if p["id"] in abiertos and f["t"] is not None:
            _abrir_analisis(p, f["liga"], f["espn"], f["t"], picks, dia)
    st.caption("Probabilidades de un modelo de goles con los partidos recientes de cada liga: no son una garantía. "
               "Las competiciones sin historial (copas internacionales, Chile) solo muestran el calendario.")
