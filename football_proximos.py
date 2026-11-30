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
_STATS_PICK = [
    ("tiros", "tiros", (0.5, 1.5, 2.5, 3.5), "campo"),
    ("tp", "tiros a puerta", (0.5, 1.5, 2.5), "campo"),
    ("goles", "goles", (0.5,), "campo"),
    ("asist", "asistencias", (0.5,), "campo"),
    ("faltas", "faltas", (0.5, 1.5, 2.5, 3.5), "todos"),
    ("faltas_rec", "faltas recibidas", (0.5, 1.5, 2.5), "campo"),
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


_VERSION_MODELO = 3     # súbelo al cambiar el modelo: así la caché no sirve resultados del modelo anterior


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
