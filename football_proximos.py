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
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from html import escape as _e
import logging

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import football_analisis as fa
import football_espn
import football_lineas as fl
import football_modelo as fm
import football_registro as freg
import respaldo_github as rgh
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


# Cuotas y líneas de ANTES del partido, por id de ESPN. Cuando el partido empieza, ESPN puede cambiarlas (o quitarlas): el análisis
# de un partido en vivo usa estas, así es el mismo que se veía antes del pitazo.
_PREVIA: dict = {}


def _bajar_calendario(liga_espn, dias):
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
        st_ = comp.get("status") or ev.get("status") or {}
        p = {"id": str(ev.get("id")), "fecha": ev.get("date"), "estado": tipo.get("state"), "local": _equipo_espn(loc),
             "visita": _equipo_espn(vis), "linea_total": _num(odds.get("overUnder")), "linea_txt": str(odds.get("details") or ""),
             "cuotas": fa.cuotas_espn(odds),
             # marcador en vivo: goles, minuto («67'», «HT»…) y texto corto del estado
             "gl": _num(loc.get("score")), "gv": _num(vis.get("score")),
             "reloj": str(st_.get("displayClock") or ""), "detalle": str(tipo.get("shortDetail") or tipo.get("detail") or "")}
        if p["estado"] == "pre":
            _PREVIA[p["id"]] = {k: p[k] for k in ("linea_total", "linea_txt", "cuotas")}
        out.append(p)
    return out


_calendario = st.cache_data(ttl=600, show_spinner=False)(_bajar_calendario)
_calendario_vivo = st.cache_data(ttl=30, show_spinner=False)(_bajar_calendario)   # marcadores en vivo: cada 30 s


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
_fragmento = getattr(st, "fragment", None) or getattr(st, "experimental_fragment", None)
_HAY_FRAGMENTOS = _fragmento is not None
if not _HAY_FRAGMENTOS:
    _fragmento = lambda f: f   # noqa: E731


def _a_lineas(id_local, id_visita, linea):
    """Callback de «Analizar»: deja elegidos en «Líneas» el local (A), la visita (B), el mercado Total de goles y su línea.

    Corre antes de dibujar los widgets, por eso puede fijar sus valores. Las claves son las de football_lineas.render()."""
    ss = st.session_state
    ss["f_ir_a_lineas"] = True   # football.render() cambia a la pestaña «Líneas»
    ss["fut_px_ir_full"] = True  # la fila es un fragmento: pide recargar TODA la pantalla para que cambie de pestaña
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


_VERSION_MODELO = 6     # súbelo al cambiar el modelo: así la caché no sirve resultados del modelo anterior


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
# Competiciones que no son ligas. Las copas nacionales se simulan con COPA_LIGAS y los torneos internacionales con sus propios partidos
# (football_espn.TORNEOS_ESPN); las demás (supercopas, previas…) tienen muy pocos partidos y solo muestran el calendario
EXTRA_COMPETICIONES = {
    # internacionales de clubes
    "Champions League": "uefa.champions", "Europa League": "uefa.europa", "Conference League": "uefa.europa.conf",
    "Champions League (previa)": "uefa.champions_qual", "Europa League (previa)": "uefa.europa_qual",
    "Conference League (previa)": "uefa.europa.conf_qual", "Supercopa de Europa": "uefa.super_cup",
    "Copa Libertadores": "conmebol.libertadores", "Copa Sudamericana": "conmebol.sudamericana", "Recopa Sudamericana": "conmebol.recopa",
    "Concacaf Champions Cup": "concacaf.champions", "Leagues Cup": "concacaf.leagues.cup", "Campeones Cup": "campeones.cup",
    "Copa Centroamericana": "concacaf.central.american.cup",
    "AFC Champions League": "afc.champions", "AFC Champions League (previa)": "afc.champions_qual", "AFC Champions League Two": "afc.cup",
    "CAF Champions League": "caf.champions", "Copa Confederación CAF": "caf.confed",
    "Mundial de Clubes": "fifa.cwc", "Copa Intercontinental": "fifa.intercontinental_cup",
    # copas nacionales
    "Copa del Rey (España)": "esp.copa_del_rey", "Supercopa de España": "esp.super_cup",
    "Coppa Italia": "ita.coppa_italia", "Supercopa de Italia": "ita.super_cup",
    "DFB-Pokal (Alemania)": "ger.dfb_pokal", "Supercopa de Alemania": "ger.super_cup",
    "FA Cup (Inglaterra)": "eng.fa", "Carabao Cup (Inglaterra)": "eng.league_cup", "Community Shield": "eng.charity",
    "Coupe de France": "fra.coupe_de_france", "Trophée des Champions (Francia)": "fra.super_cup",
    "KNVB Beker (Países Bajos)": "ned.cup", "Supercopa de Países Bajos": "ned.supercup", "Taça de Portugal": "por.taca.portugal",
    "Scottish Cup": "sco.tennents", "Copa de la Liga (Escocia)": "sco.cis", "Challenge Cup (Escocia)": "sco.challenge",
    "EFL Trophy (Inglaterra)": "eng.trophy",
    "Copa do Brasil": "bra.copa_do_brazil", "Supercopa do Brasil": "bra.supercopa_do_brazil",
    "Campeonato Paulista": "bra.camp.paulista", "Campeonato Carioca": "bra.camp.carioca", "Campeonato Gaúcho": "bra.camp.gaucho",
    "Campeonato Mineiro": "bra.camp.mineiro",
    "Copa Argentina": "arg.copa", "Supercopa Argentina": "arg.supercopa", "Trofeo de Campeones (Argentina)": "arg.trofeo_de_la_campeones",
    "Copa Chile": "chi.copa_chi", "Supercopa de Chile": "chi.super_cup", "Copa Colombia": "col.copa", "Superliga (Colombia)": "col.superliga",
    "Copa de Bolivia": "bol.copa", "Supercopa de Paraguay": "par.1.supercopa", "Campeón de Campeones (México)": "mex.campeon",
    "King's Cup (Arabia Saudita)": "ksa.kings.cup", "US Open Cup": "usa.open",
}

# Copas nacionales que se pueden analizar con el historial de las ligas de ese país (los equipos de 1.ª y 2.ª están ahí;
# un equipo amateur o de una categoría sin datos solo muestra el calendario).
COPA_LIGAS = {
    "esp.copa_del_rey": ["La Liga (España)", "Segunda División (España)"], "esp.super_cup": ["La Liga (España)"],
    "ita.coppa_italia": ["Serie A (Italia)", "Serie B (Italia)"], "ita.super_cup": ["Serie A (Italia)"],
    "ger.dfb_pokal": ["Bundesliga (Alemania)", "2. Bundesliga (Alemania)", "3. Liga (Alemania, 3ª)"], "ger.super_cup": ["Bundesliga (Alemania)"],
    "eng.fa": ["Premier League (Inglaterra)", "Championship (Inglaterra, 2ª)", "League One (Inglaterra, 3ª)", "League Two (Inglaterra, 4ª)"],
    "eng.league_cup": ["Premier League (Inglaterra)", "Championship (Inglaterra, 2ª)", "League One (Inglaterra, 3ª)",
                       "League Two (Inglaterra, 4ª)"],
    "eng.charity": ["Premier League (Inglaterra)"],
    "fra.coupe_de_france": ["Ligue 1 (Francia)", "Ligue 2 (Francia)"], "fra.super_cup": ["Ligue 1 (Francia)"],
    "ned.cup": ["Eredivisie (Países Bajos)", "Eerste Divisie (Países Bajos, 2ª)"], "ned.supercup": ["Eredivisie (Países Bajos)"],
    "por.taca.portugal": ["Primeira Liga (Portugal)"],
    "sco.tennents": ["Premiership (Escocia)", "Championship (Escocia, 2ª)"], "sco.cis": ["Premiership (Escocia)", "Championship (Escocia, 2ª)"],
    "sco.challenge": ["Championship (Escocia, 2ª)"],
    "eng.trophy": ["League One (Inglaterra, 3ª)", "League Two (Inglaterra, 4ª)", "National League (Inglaterra, 5ª)"],
    "bra.copa_do_brazil": ["Brasileirão (Brasil)", "Serie B (Brasil)"], "bra.supercopa_do_brazil": ["Brasileirão (Brasil)"],
    "bra.camp.paulista": ["Brasileirão (Brasil)", "Serie B (Brasil)"], "bra.camp.carioca": ["Brasileirão (Brasil)", "Serie B (Brasil)"],
    "bra.camp.gaucho": ["Brasileirão (Brasil)", "Serie B (Brasil)"], "bra.camp.mineiro": ["Brasileirão (Brasil)", "Serie B (Brasil)"],
    "arg.copa": ["Liga Argentina", "Primera Nacional (Argentina, 2ª)"], "arg.supercopa": ["Liga Argentina"],
    "arg.trofeo_de_la_campeones": ["Liga Argentina"],
    "chi.copa_chi": ["Primera División (Chile)", "Primera B (Chile)"], "chi.super_cup": ["Primera División (Chile)"],
    "col.copa": ["Primera A (Colombia)"], "col.superliga": ["Primera A (Colombia)"], "bol.copa": ["División Profesional (Bolivia)"],
    "par.1.supercopa": ["Primera División (Paraguay)"], "mex.campeon": ["Liga MX (México)"],
    "ksa.kings.cup": ["Saudi Pro League (Arabia Saudita)"],
    "usa.open": ["MLS (EE.UU.)", "USL Championship (EE.UU.)", "USL League One (EE.UU.)"],
}

_CSS_CARTELERA = """
/* ---- encabezado de la pantalla ---- */
.cr-head{display:flex;align-items:center;gap:12px;margin:0 0 6px}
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
.cr-fav{display:inline-grid;place-items:center;width:16px;height:16px;margin-left:-2px;border-radius:50%;background:#fef3c7;
  color:#d97706;font-size:.62rem;line-height:1;flex:none;box-shadow:0 0 0 1px rgba(217,119,6,.25)}
.cr-dato .cr-fav{width:20px;height:20px;font-size:.74rem}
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
.cr-chip{font-size:.64rem;font-weight:800;letter-spacing:.01em;padding:2px 8px;border-radius:99px;background:#f8fafc;border:1px solid #e2e8f0;color:var(--c,#475569);white-space:nowrap}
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
/* en vivo */
.pxr-hora.vivo{display:flex;flex-direction:column;align-items:center;gap:4px;background:#fef2f2;border-color:#fecaca;color:#dc2626}
.pxr-hora.vivo i{width:8px;height:8px;border-radius:50%;background:#ef4444;box-shadow:0 0 0 0 rgba(239,68,68,.55);animation:pxr-vivo 1.6s infinite}
@keyframes pxr-vivo{0%{box-shadow:0 0 0 0 rgba(239,68,68,.55)}70%{box-shadow:0 0 0 7px rgba(239,68,68,0)}100%{box-shadow:0 0 0 0 rgba(239,68,68,0)}}
.pxr-eqs:has(.pxr-gol){min-width:220px}
.pxr-eq:has(.pxr-gol) > span{font-size:1rem;font-weight:800;color:#0f172a;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pxr-eq:has(.pxr-gol):not(.gana) > span{color:#334155}
.pxr-gol{margin-left:auto;min-width:26px;padding:1px 8px;border-radius:8px;background:#f1f5f9;color:#0f172a;font-size:1rem;font-weight:800;
  text-align:center;font-variant-numeric:tabular-nums}
.pxr-eq.gana .pxr-gol{background:#0f172a;color:#fff}
.cr-vivo{display:flex;align-items:center;flex-wrap:wrap;gap:8px 14px;margin:2px 0 12px;font-size:.8rem;color:#64748b}
.cr-vivo b{display:inline-flex;align-items:center;gap:7px;color:#dc2626;font-weight:800}
.cr-vivo b i{width:8px;height:8px;border-radius:50%;background:#ef4444;animation:pxr-vivo 1.6s infinite}
@media (prefers-reduced-motion:reduce){.pxr-hora.vivo i,.cr-vivo b i{animation:none}}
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
.pxr-foot{flex:0 0 100%;display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;padding-top:10px;border-top:1px dashed #e8edf6}
.pxr-liga{font-size:.74rem;font-weight:700;color:#64748b;margin-right:4px}
.pxr-foot span.t{font-size:.68rem;font-weight:700;padding:2px 9px;border-radius:99px;background:#f1f5f9;color:#334155;border:1px solid #e2e8f0}
.pxr-foot .t.hot{background:#fff1f2;border-color:#fecdd3;color:#be123c}.pxr-foot .t.fav{background:#eef2ff;border-color:#c7d2fe;color:#3730a3}
.pxr-foot .t.eq{background:#f0fdf4;border-color:#bbf7d0;color:#166534}
/* Streamlit resta 1rem al contenedor del texto: sin esto el pie se montaba sobre los datos */
[data-testid="stMarkdown"]:has(.pxr),[data-testid="stMarkdownContainer"]:has(> .pxr){margin-bottom:0 !important}
.pxr{padding-bottom:2px}
/* ---- análisis desplegado dentro de la misma tarjeta ---- */
[class*="st-key-fut_px_fila_"] [class*="st-key-fut_prox_fila_"]{background:none !important;border:0 !important;box-shadow:none !important;
  padding:0 !important;margin:0 !important;border-radius:0 !important;overflow:visible !important;min-height:0 !important;transform:none !important}
[class*="st-key-fut_px_fila_"] [class*="st-key-fut_prox_fila_"]::before,[class*="st-key-fut_px_fila_"] [class*="st-key-fut_prox_fila_"]::after{
  display:none !important;content:none !important}
.cr-ana{animation:cr-abrir .26s ease-out both}
@keyframes cr-abrir{from{opacity:0;transform:translateY(-8px)}to{opacity:1;transform:none}}
[class*="st-key-fut_px_fila_"] details.gm{border:0 !important;box-shadow:none !important;background:transparent !important;margin:0 !important;
  border-radius:0 !important;overflow:visible !important}
[class*="st-key-fut_px_fila_"] details.gm>summary{list-style:none;cursor:default;pointer-events:none;padding:0 0 12px !important;
  background:none !important;border:0 !important;min-height:0 !important}
[class*="st-key-fut_px_fila_"] details.gm>summary:empty{display:none}
[class*="st-key-fut_px_fila_"] details.gm>summary::-webkit-details-marker{display:none}
[class*="st-key-fut_px_fila_"] details.gm>summary::marker{content:""}
[class*="st-key-fut_px_fila_"] details.gm>summary::before,[class*="st-key-fut_px_fila_"] details.gm>summary::after{display:none !important;content:none !important}
[class*="st-key-fut_px_fila_"] details.gm>.gm-b{padding:14px 0 0 !important;border-top:1px dashed #e8edf6;background:transparent !important}
.cr-cuotas{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:2px 0 2px}
.cr-cuotas em{font-style:normal;font-size:.62rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase;color:#94a3b8;margin-right:2px}
.cr-cu{display:inline-flex;align-items:baseline;gap:6px;padding:5px 11px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0}
.cr-cu small{font-size:.66rem;font-weight:800;color:#64748b}
.cr-cu b{font-size:.92rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums}
.cr-cu.fav{background:#eef2ff;border-color:#c7d2fe}.cr-cu.fav b{color:#4338ca}
/* sin contorno de color del tema al hacer clic en los botones de la fila */
[class*="st-key-fut_px_ab_"] button:focus:not(:active),[class*="st-key-fut_px_ab_"] button:active{color:#1e293b !important;border-color:#d5dcea !important;background:#fff !important}
[class*="st-key-fut_px_ab_"] button:focus:not(:focus-visible),[class*="st-key-fut_px_lin_"] button:focus:not(:focus-visible){box-shadow:none !important;outline:none !important}
[class*="st-key-fut_px_ab_"] button:focus-visible,[class*="st-key-fut_px_lin_"] button:focus-visible{outline:none !important;border-color:#6366f1 !important;
  box-shadow:0 0 0 3px rgba(99,102,241,.3) !important}
[class*="st-key-fut_px_lin_"] button:focus:not(:active){color:#fff !important}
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
def _mapa_ids(cargadas=()):
    """{(liga, nombre de equipo): id} de la lista de «Líneas», para que «Analizar» cargue exactamente a esos equipos.
    `cargadas` solo distingue la caché: al llegar una liga nueva, la lista se vuelve a armar con sus equipos."""
    import football as fb   # aquí dentro: football importa este módulo
    primera = next(iter(fb.LIGAS))
    todos, _ = fl._catalogo(fb.universos(primera, None), primera)
    return {(e["_u"], e["nombre"]): e["id"] for e in todos}


@st.cache_data(ttl=900, show_spinner=False)
def _mapa_espn(cargadas=()):
    """{id de ESPN: id en la lista de «Líneas»}: sirve para llevar a Líneas los equipos de una copa o torneo internacional."""
    import football as fb   # aquí dentro: football importa este módulo
    primera = next(iter(fb.LIGAS))
    todos, _ = fl._catalogo(fb.universos(primera, None), primera)
    out = {}
    for e in todos:
        if e.get("espn_id") and not e.get("_nacional"):
            out.setdefault(str(e["espn_id"]), e["id"])
    return out


def _tabla_copa(ligas, espn):
    """(tabla combinada, nombres de los equipos actuales, {equipo: liga}) de las ligas del país de una copa; None si no hay datos."""
    partes, nombres, de_liga = [], set(), {}
    for nombre_liga in COPA_LIGAS.get(espn, []):
        lg = ligas.get(nombre_liga)
        if lg is None:
            continue
        t = lg.t
        ultima = t.loc[t.Date.idxmax(), "Temporada"]
        actuales = set(t.loc[t.Temporada == ultima, "Equipo"])
        actuales = actuales if len(actuales) >= 4 else set(t.Equipo.unique())
        nombres |= actuales
        for eq in actuales:
            de_liga.setdefault(eq, nombre_liga)
        partes.append(t)
    if not partes:
        return None
    t = pd.concat(partes, ignore_index=True).sort_values(["Equipo", "Date"]).reset_index(drop=True)
    return t, tuple(sorted(nombres)), de_liga, partes[-1]


# Equipo de copa sin datos (Primera RFEF, Tercera, National League…): casi siempre es de una categoría más baja que las cargadas.
# Se le arma un historial «de referencia» con los partidos de los equipos más flojos de la liga más baja que sí hay, rebajado
# una categoría. Es una estimación: la fila lo avisa.
_ATAQUE_INF, _DEFENSA_INF = 0.80, 1.25   # goles (y remates) a favor ×0,80 y en contra ×1,25 por bajar una categoría
_N_FLOJOS = 4


def _historial_inferior(t_baja, nombre):
    """Filas de referencia (formato de la tabla por equipo) para un equipo sin datos, con su nombre. None si no se puede."""
    if t_baja is None or t_baja.empty:
        return None
    ultima = t_baja.loc[t_baja.Date.idxmax(), "Temporada"]
    d = t_baja[t_baja.Temporada == ultima]
    ppp = d.groupby("Equipo")["Puntos"].mean()
    if len(ppp) < _N_FLOJOS + 2:
        return None
    flojos = ppp.nsmallest(_N_FLOJOS).index
    ref = (t_baja[t_baja.Equipo.isin(flojos)].sort_values("Date").groupby("Equipo").tail(10)
           .sort_values("Date").tail(20).copy())
    if len(ref) < 5:
        return None
    for c in ("GF", "GF1T", "Tiros", "TP"):
        if c in ref:
            ref[c] = ref[c] * _ATAQUE_INF
    for c in ("GC", "GC1T", "TirosRival", "TPRival"):
        if c in ref:
            ref[c] = ref[c] * _DEFENSA_INF
    ref["Total"], ref["Margen"] = ref.GF + ref.GC, ref.GF - ref.GC
    ref["Equipo"] = nombre
    ref["Rival"] = "(estimado)"   # esos partidos los jugaron otros clubes: con el rival real saldrían como «cara a cara» de este equipo
    return ref


@st.cache_data(ttl=900, show_spinner=False)
def _sim_cache(_t, nom_l, nom_v, clave, cuotas=None, linea_total=None):
    """Resumen de la simulación de un partido: el modelo de goles ajustado con las cuotas, igual que en el análisis completo (que
    además descuenta las bajas y se abre aparte). Sin cuotas, solo el modelo."""
    base = _pronostico_base(_t, nom_l, nom_v)
    if not base:
        return None
    pr = fa.anclar(_completar(base), {"cuotas": cuotas, "linea_total": linea_total})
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


def _fila_cartelera(p, hora, liga_n, sim, abierto=False, cargando=False):
    """Un partido como fila: hora, los dos equipos (uno sobre otro), probabilidades y tres datos clave."""
    L, V = p["local"], p["visita"]
    vivo = p.get("estado") == "in"
    if vivo:   # en vivo: minuto en rojo y el marcador al lado de cada equipo
        minuto = p.get("reloj") or p.get("detalle") or "En vivo"
        if p.get("detalle", "").upper() in ("HT", "HALFTIME", "MEDIO TIEMPO"):
            minuto = "ET"
        caja = f'<div class="pxr-hora vivo"><i></i>{_e(minuto)}</div>'
        gol = lambda g: f'<b class="pxr-gol">{"–" if g is None else int(g)}</b>'  # noqa: E731
        gl, gv = p.get("gl"), p.get("gv")
        ml = " gana" if gl is not None and gv is not None and gl > gv else ""
        mv = " gana" if gl is not None and gv is not None and gv > gl else ""
        ident = (f'<div class="pxr-id">{caja}<div class="pxr-eqs">'
                 f'<div class="pxr-eq{ml}">{_escudo(L)}<span>{_e(L["nombre"])}</span>{gol(gl)}</div>'
                 f'<div class="pxr-eq{mv}">{_escudo(V)}<span>{_e(V["nombre"])}</span>{gol(gv)}</div></div></div>')
    else:
        ident = (f'<div class="pxr-id"><div class="pxr-hora">{_e(hora)}</div><div class="pxr-eqs">'
                 f'<div class="pxr-eq">{_escudo(L)}<span>{_e(L["nombre"])}</span></div>'
                 f'<div class="pxr-eq">{_escudo(V)}<span>{_e(V["nombre"])}</span></div></div></div>')
    on = " on" if abierto else ""
    if not sim:
        motivo = ("Descargando el historial de esta liga. La simulación aparece sola en unos segundos." if cargando
                  else "Solo calendario: no hay historial suficiente para simular este partido.")
        return (f'<div class="pxr{on}">{ident}<div class="pxr-sin">{motivo}</div>'
                f'{_pie_cartelera(p, liga_n, sim)}</div>')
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
    return f'<div class="pxr{on}">{ident}{barra}{datos}{_pie_cartelera(p, liga_n, sim)}</div>'


def _pie_cartelera(p, liga_n, sim):
    """Competición y etiquetas del partido, a todo el ancho bajo la fila."""
    tags = ""
    if sim:
        tags = "".join(f'<span class="t {c}">{_e(x)}</span>'
                       for c, x in _etiquetas(sim, p["local"]["abbr"], p["visita"]["abbr"]))
        est = [p[lado]["nombre"] for lado in ("local", "visita") if p[lado].get("estimado")]
        if est:
            tags += (f'<span class="t" title="Sin historial propio: se estima como equipo de categoría inferior (los más flojos de la '
                     f'liga más baja cargada, rebajados una categoría). Tómalo como orientación.">⚠️ Estimado: {_e(", ".join(est))}</span>')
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
    """Escudo + siglas de los dos equipos; con fav = «l» o «v», el favorito lleva la marca ★ y el otro va atenuado."""
    bl = ' class="dim"' if fav == "v" else ""
    bv = ' class="dim"' if fav == "l" else ""
    ml = '<span class="cr-fav" title="Favorito">★</span>' if fav == "l" else ""
    mv = '<span class="cr-fav" title="Favorito">★</span>' if fav == "v" else ""
    return f'{_esc_cr(L)}<b{bl}>{_e(L["abbr"])}</b>{ml}<i>vs</i>{_esc_cr(V)}<b{bv}>{_e(V["abbr"])}</b>{mv}'


def _lado_fav(sim):
    return "l" if sim["p_l"] >= sim["p_v"] else "v"


def _barra1(pct):
    return f'<span class="cr-b"><i style="width:{max(0, min(100, pct))}%"></i></span>'


def _barra3(a, b, c):
    return (f'<span class="cr-b"><i style="width:{a}%;background:#4f46e5"></i><i style="width:{b}%;background:#cbd5e1"></i>'
            f'<i style="width:{c}%;background:#f59e0b"></i></span>')


def _fila_top(i, f, valor, barra, lado=None, extra=""):
    """Una fila de tabla Top: posición, escudos y siglas, valor con barra y hora."""
    p = f["p"]
    tip = f'{p["local"]["nombre"]} vs {p["visita"]["nombre"]} · {f["liga"]}' + (f" · {extra}" if extra else "")
    return (f'<div class="cr-r{" top" if i == 0 else ""}" title="{_e(tip)}"><span class="cr-n">{i + 1}</span>'
            f'<div class="cr-par">{_par_html(p["local"], p["visita"], lado)}</div>'
            f'<div class="cr-v"><b>{valor}</b>{barra}</div><span class="cr-h">{f["hora"].strftime("%H:%M")}</span></div>')


def _tabla_top(ico, titulo, color, items, n_top=5, chip=""):
    """Tarjeta con el Top de un mercado. items = [(partido, valor, barra, lado, nota)] ya ordenados de mayor a menor."""
    filas_t = "".join(_fila_top(i, *it) for i, it in enumerate(items[:n_top]))
    etq = f'<b class="cr-chip">{_e(chip)}</b>' if chip else ""
    return (f'<div class="cr-t" style="--c:{color}"><div class="cr-th"><em>{ico}</em>{_e(titulo)}{etq}<span>Top {min(n_top, len(items))}</span></div>'
            f'{filas_t}</div>')


def _resumen_html(filas, n_top=5, solo_tarjetas=False, solo_tablas=False):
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
                    f'Favorito: {fav["p"]["local" if _lado_fav(fav["sim"]) == "l" else "visita"]["nombre"]} · '
                    f'{pct(max(fav["sim"]["p_l"], fav["sim"]["p_v"]))}% de ganar')]
    out = f'<div class="cr-res">{"".join(tarjetas)}</div>'
    if solo_tarjetas or not con:
        return out

    def tabla(ico, titulo, color, orden, valor):
        items = []
        for f in sorted(con, key=orden)[:n_top]:
            v = valor(f)
            items.append((f, v[0], v[1], v[2] if len(v) > 2 else None, ""))
        return _tabla_top(ico, titulo, color, items, n_top)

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
    if solo_tablas:
        return f'<div class="cr-tabs">{"".join(tablas)}</div>'
    return (out + f'<div class="cr-sec"><div class="cr-sec-t">Líneas del día</div>'
            f'<div class="cr-sec-s">Los {n_top} partidos con más probabilidad en cada línea, según el modelo</div></div>'
            f'<div class="cr-tabs">{"".join(tablas)}</div>')


# ---------------------------------------------------------------------------
# Más mercados del día (remates, tarjetas, córners, tiempos, fueras de juego y minutos de gol)
# Probabilidad = misma mezcla que usa el análisis completo: historial reciente de cada equipo (lo reciente y la misma sede pesan más),
# racha de los últimos 5 y cruces entre ambos, suavizada hacia el 50 %. Cada mercado se compara en una línea de referencia fija.
# ---------------------------------------------------------------------------
def _atajadas(r):
    """Atajadas de los dos arqueros en un partido (aprox.): remates a puerta de ambos menos los goles. None si falta algún dato."""
    tp, tpr, gf, gc = (fa._val(r, c) for c in ("TP", "TPRival", "GF", "GC"))
    if None in (tp, tpr, gf, gc):
        return None
    return max(0.0, tp + tpr - gf - gc)


_CONTEO_DIA = {            # clave: (columnas local+rival, línea de referencia)
    "corners": (("Corners", "CornersRival"), 9.5),
    "tarjetas": (("Amarillas", "AmarillasRival"), 3.5),
    "tp": (("TP", "TPRival"), 8.5),
    "tiros": (("Tiros", "TirosRival"), 24.5),
    "atajadas": (_atajadas, 5.5),
    "faltas": (("Faltas", "FaltasRival"), 24.5),
}
_FJ_REF = ("FueraJuego", "FueraJuegoRival"), 4.5     # solo con datos de ESPN
_MIN_ESPN = 6              # partidos mínimos con el dato (ESPN trae 10 como máximo)
_MIN_TEMPRANO, _MIN_TARDIO = 30, 75    # «gol antes del minuto 30» y «gol desde el minuto 75»
_N_ESPN = 10


def _tot(r, cols):
    a, b = fa._val(r, cols[0]), fa._val(r, cols[1])
    return None if a is None or b is None else a + b


def _p_blend(h_l, h_v, h2h, cumple, minimo, p0=0.5):
    """Probabilidad de que se cumpla `cumple` en este partido, o None si algún equipo tiene menos de `minimo` partidos con el dato."""
    if min(len(h_l), len(h_v)) < minimo:
        return None
    num, den = p0 * fa._PRIOR_CONTEO, fa._PRIOR_CONTEO
    for h, casa in ((h_l, True), (h_v, False)):
        tasa, w, _, _ = fa._tasa(h, cumple, casa)
        num, den = num + tasa * w, den + w
        u = h[-5:]
        num, den = num + fa._PESO_RACHA * sum(map(cumple, u)), den + fa._PESO_RACHA * len(u)
    if len(h2h) >= fa._H2H_MIN:
        num, den = num + fa._PESO_H2H * sum(map(cumple, h2h)), den + fa._PESO_H2H * len(h2h)
    return num / den


def _conteo(h_l, h_v, h2h, cols, ref, minimo):
    """{mas, menos, tipico} de un total frente a la línea `ref`, o None sin datos. `cols` = (columna propia, columna del rival)
    o una función partido -> total."""
    total = cols if callable(cols) else (lambda r: _tot(r, cols))
    hl, hv, hh = ([r for r in h if total(r) is not None] for h in (h_l, h_v, h2h))
    p = _p_blend(hl, hv, hh, lambda r: total(r) > ref, minimo)
    if p is None:
        return None
    tot = sorted(total(r) for h in (hl, hv) for r in h)
    n = len(tot)
    return {"mas": p, "menos": 1 - p, "tipico": (tot[(n - 1) // 2] + tot[n // 2]) / 2}


def _goles_t(r):
    """(goles 1.er tiempo, goles 2.º tiempo) de un partido, o None si falta el marcador del descanso."""
    g1 = None if fa._val(r, "GF1T") is None or fa._val(r, "GC1T") is None else fa._val(r, "GF1T") + fa._val(r, "GC1T")
    gf, gc = fa._val(r, "GF"), fa._val(r, "GC")
    if g1 is None or gf is None or gc is None:
        return None
    return g1, gf + gc - g1


@st.cache_data(ttl=900, show_spinner=False)
def _mercados_cache(_t, nom_l, nom_v, clave):
    """Probabilidades de los mercados del día para un partido, solo con la tabla de la liga (sin descargar nada más)."""
    try:
        h_l, h_v = fa.filas_equipo(_t, nom_l), fa.filas_equipo(_t, nom_v)
        h2h = fa.cara_a_cara(_t, nom_l, nom_v)
    except Exception:  # noqa: BLE001
        log.exception("mercados del día: no se pudo leer el historial de %s - %s", nom_l, nom_v)
        return {}
    out = {}
    for k, (cols, ref) in _CONTEO_DIA.items():
        c = _conteo(h_l, h_v, h2h, cols, ref, fa._MIN_CONTEO)
        if c:
            out[k] = c
    ok = lambda r: _goles_t(r) is not None   # noqa: E731
    hl, hv, hh = ([r for r in h if ok(r)] for h in (h_l, h_v, h2h))
    for k, (cumple, p0) in {"g1": (lambda r: _goles_t(r)[0] > 0, 0.70), "g2": (lambda r: _goles_t(r)[1] > 0, 0.78)}.items():
        p = _p_blend(hl, hv, hh, cumple, fa._MIN_CONTEO, p0)
        if p is not None:
            out[k] = {"mas": p, "menos": 1 - p}
    return out


@st.cache_data(ttl=600, show_spinner=False)
def _espn_extra(liga_espn, id_l, nom_l, id_v, nom_v):
    """Datos que solo trae ESPN: fueras de juego y minuto de los goles (últimos 10 partidos de cada equipo, todas las competiciones).
    {} si ESPN no responde. Es lo más lento de la pantalla, por eso solo se pide si la persona lo activa."""
    import football_recientes as fr
    out = {}
    try:
        dl, dv = fr.ultimos(id_l, nom_l, _N_ESPN, liga_espn), fr.ultimos(id_v, nom_v, _N_ESPN, liga_espn)
        if not dl.empty and not dv.empty:
            c = _conteo(dl.to_dict("records"), dv.to_dict("records"), [], _FJ_REF[0], _FJ_REF[1], _MIN_ESPN)
            if c:
                out["fj"] = c
        ml, mv = fr.minutos_goles(id_l, liga_espn, _N_ESPN), fr.minutos_goles(id_v, liga_espn, _N_ESPN)
        for k, pred, p0 in (("temprano", lambda m: m < _MIN_TEMPRANO, 0.55), ("tardio", lambda m: m >= _MIN_TARDIO, 0.45)):
            # una «fila» por partido: dict con la bandera «hubo gol en ese tramo»; _p_blend pondera lo reciente al final de la lista
            hs = [[{"Condicion": "", "x": any(pred(m) for m in g)} for g in lista] for lista in (ml, mv)]
            p = _p_blend(hs[0], hs[1], [], lambda r: r["x"], _MIN_ESPN, p0)
            if p is not None:
                out[k] = {"mas": p, "menos": 1 - p}
    except Exception:  # noqa: BLE001
        log.exception("mercados del día: ESPN no entregó datos de %s - %s", nom_l, nom_v)
    return out


def _mercados_html(filas, mas=True, n_top=5):
    """Tablas Top de los mercados que no son goles. `filas` ya trae f["m"] (liga) y, si se pidió, f["x"] (ESPN)."""
    pct = lambda x: round(100 * x)   # noqa: E731
    dirx = "Más de" if mas else "Menos de"
    tablas = []

    def agregar(ico, titulo, color, datos, chip, valor_nota=None):
        """datos = [(partido, probabilidad, nota)] de cualquier orden."""
        datos = sorted(datos, key=lambda d: -d[1])
        if not datos:
            return
        items = [(f, f"{pct(p)}%", _barra1(pct(p)), None, nota) for f, p, nota in datos]
        tablas.append(_tabla_top(ico, titulo, color, items, n_top, chip))

    def de(fuente, clave, siempre_mas=False):
        """[(partido, probabilidad, nota)]: «más de» o «menos de» según el selector (siempre «más» en los mercados de sí/no)."""
        out = []
        for f in filas:
            d = (f.get(fuente) or {}).get(clave)
            if d:
                out.append((f, d["mas"] if (siempre_mas or mas) else d["menos"], f'típico {d["tipico"]:.0f}' if "tipico" in d else ""))
        return out
    for clave, titulo, ico, color in (("corners", "Córners", "🚩", "#0d9488"), ("tarjetas", "Tarjetas amarillas", "🟨", "#ca8a04"),
                                      ("tp", "Remates al arco", "🎯", "#7c3aed"), ("atajadas", "Atajadas de los arqueros", "🧤", "#0f766e"),
                                      ("tiros", "Remates totales", "👟", "#db2777"), ("faltas", "Faltas", "🦵", "#b45309")):
        agregar(ico, titulo, color, de("m", clave), f"{dirx} {_CONTEO_DIA[clave][1]:g}")
    if any(f.get("x") for f in filas):
        agregar("⛔", "Fueras de juego", "#0284c7", de("x", "fj"), f"{dirx} {_FJ_REF[1]:g}")
    sn = "Sí" if mas else "No"   # en los mercados de sí/no, «Más de» = Sí y «Menos de» = No
    for clave, titulo, ico, color in (("g1", "¿Gol en el 1.er tiempo?", "1️⃣", "#16a34a"), ("g2", "¿Gol en el 2.º tiempo?", "2️⃣", "#8b5cf6")):
        agregar(ico, titulo, color, de("m", clave), sn)
    if any(f.get("x") for f in filas):
        agregar("⚡", f"¿Gol antes del min. {_MIN_TEMPRANO}?", "#e11d48", de("x", "temprano"), sn)
        agregar("⏳", f"¿Gol desde el min. {_MIN_TARDIO}?", "#9333ea", de("x", "tardio"), sn)
    return f'<div class="cr-tabs">{"".join(tablas)}</div>' if tablas else ""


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
    with _hilos(8) as ex:   # ~100 competiciones: sin ráfagas grandes (ESPN bloquea la IP unos minutos si se le pide demasiado)
        return [x for lista in ex.map(uno, ligas.items()) for x in lista]


def _partidos_en_vivo(dia):
    """[(liga, código ESPN, partido)] de los partidos que se están jugando AHORA. Para no pedirle todo a ESPN cada 30 s, primero se
    mira el calendario guardado (10 min) y solo se refrescan las competiciones con algún partido ya empezado o a punto de empezar."""
    ligas = {**fl.ESPN_LIGA, **{k: v for k, v in EXTRA_COMPETICIONES.items() if v not in fl.ESPN_LIGA.values()}}
    dias = tuple(f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0, 1))
    ahora = pd.Timestamp.now(tz="UTC")

    def candidata(item):
        _, espn = item
        try:
            crudo = _calendario(espn, dias)
        except Exception:  # noqa: BLE001
            return False
        for p in crudo:
            if p["estado"] == "in":
                return True
            if p["estado"] == "pre" and p["fecha"]:
                ini = pd.to_datetime(p["fecha"], utc=True)
                if ini - pd.Timedelta(minutes=10) <= ahora <= ini + pd.Timedelta(hours=3):
                    return True
        return False

    def uno(item):
        nombre, espn = item
        try:
            crudo = _calendario_vivo(espn, dias)
        except Exception:  # noqa: BLE001
            return []
        out = []
        for p in crudo:
            if p["estado"] != "in":
                continue
            p = dict(p)
            previa = _PREVIA.get(p["id"])
            if previa:   # mismas cuotas y líneas de antes del partido: el análisis no cambia al empezar
                p.update(previa)
            p["previa_ok"] = bool(previa)
            out.append((nombre, espn, p))
        return out
    with _hilos(8) as ex:
        marcadas = [it for it, ok in zip(ligas.items(), ex.map(candidata, ligas.items())) if ok]
    with _hilos(6) as ex:
        return [x for lista in ex.map(uno, marcadas) for x in lista]


def _cuotas_html(p):
    """Franja con las cuotas 1X2 (local, empate, visita) para la parte alta del análisis desplegado; '' si ESPN no las publica."""
    ml = (p.get("cuotas") or {}).get("ml") or {}
    cl, cv, ce = ml.get("local"), ml.get("visita"), ml.get("empate")
    if not (cl or cv or ce):
        return ""

    def c(rot, v, fav=False):
        return f'<span class="cr-cu{" fav" if fav else ""}"><small>{_e(rot)}</small><b>{v:.2f}</b></span>' if v else ""
    return ('<div class="cr-cuotas"><em>Cuotas</em>' + c(p["local"]["abbr"], cl, bool(cl and cv and cl < cv)) + c("Empate", ce)
            + c(p["visita"]["abbr"], cv, bool(cl and cv and cv < cl)) + "</div>")


def _abrir_analisis(p, liga_n, espn, t, picks, dia, espn_ana=None):
    """Análisis completo de un partido (el mismo de «Próximos»): bajas, picks, cuotas, simulación.
    Se dibuja DENTRO de la tarjeta de la fila (quien llama ya está en su contenedor): la tarjeta crece hacia abajo."""
    hora = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M")
    with st.spinner("Analizando el partido…"):
        try:
            try:
                pr = _calcular_cache(t, p, espn_ana or espn, picks, _clave(t, p))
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
    # el contenedor «fut_prox_fila_» conserva los estilos del análisis; el CSS de la cartelera le quita el aspecto de tarjeta propia
    with st.container(key=f"fut_prox_fila_{p['id']}"):
        st.markdown(f'<div class="cr-ana"><details class="gm" open><summary>{_cuotas_html(p)}</summary><div class="gm-b">{cuerpo}</div></details></div>',
                    unsafe_allow_html=True)
    if p.get("estado") == "in":   # en vivo: se muestra el análisis de antes del partido, pero no se registra como pronóstico nuevo
        return
    try:   # queda en el historial, como en la pantalla de una sola liga
        freg.registrar(espn, liga_n, [p], {p["id"]: pr}, {p["id"]: {"cab": fa.cabecera(p, hora), "html": cuerpo}}, dia)
    except Exception:  # noqa: BLE001
        log.exception("cartelera: no se pudo registrar en el historial")


def _esperar_historial(pend):
    """Mientras faltan ligas por descargar, mira cada 5 s si ya se intentaron todas y entonces vuelve a dibujar la pantalla."""
    if not _HAY_FRAGMENTOS:
        return
    import football as fb   # aquí dentro: football importa este módulo

    @_fragmento(run_every=5)
    def mirar():
        if not fb.espn_sin_probar(pend):
            st.rerun()
    mirar()


@_fragmento
def _fila_partido(f, picks, dia):
    """Una fila de la cartelera. Va en un fragmento: abrir o cerrar el análisis vuelve a dibujar SOLO esta tarjeta,
    no toda la pantalla (calendario, tablas, filtros y las demás filas se quedan como están)."""
    if _HAY_FRAGMENTOS and st.session_state.pop("fut_px_ir_full", False):
        st.rerun()   # «En Líneas»: aquí sí hace falta recargar todo para cambiar de pestaña
    p = f["p"]
    abierto = p["id"] in st.session_state.setdefault("fut_px_abiertos", set())
    with st.container(key=f"fut_px_fila_{p['id']}"):
        c_info, c_ab, c_lin = st.columns([8, 1.5, 1.6], vertical_alignment="center", gap="small")
        c_info.markdown(_fila_cartelera(p, f["hora"].strftime("%H:%M"), f["liga"], f["sim"], abierto, f["cargando"]), unsafe_allow_html=True)
        c_ab.button("▲ Cerrar" if abierto else "🔎 Análisis", key=f"fut_px_ab_{p['id']}",
                    on_click=_alternar_abierto, args=(p["id"],), use_container_width=True, disabled=f["t"] is None,
                    help=None if f["t"] is not None else "Esta competición solo tiene calendario: no hay historial para analizarla.")
        analizable = bool(p["local"]["id"] and p["visita"]["id"])
        c_lin.button("🎯 En Líneas", key=f"fut_px_lin_{p['id']}", type="primary", disabled=not analizable,
                     on_click=_a_lineas, args=(p["local"]["id"], p["visita"]["id"], _linea_total(p)), use_container_width=True,
                     help="Carga estos dos equipos y la línea de total de goles en «Líneas»." if analizable
                     else "Estos equipos no están en la lista de Líneas.")
        if abierto and f["t"] is not None:   # el análisis se despliega dentro de esta misma tarjeta, debajo de la fila
            _abrir_analisis(p, f["liga"], f["espn"], f["t"], picks, dia, f.get("espn_ana"))


# ---------------------------------------------------------------------------
# Secciones plegables: una franja-botón (título, descripción, resumen y flecha). Lo de dentro solo se calcula al abrirla,
# y como cada sección va en un fragmento, abrir o cerrar solo vuelve a dibujar esa sección.
# ---------------------------------------------------------------------------
_CSS_PLEGABLE = """
[class*="st-key-fut_pl_caja_"]{position:relative;gap:0 !important;margin:2px 0 12px}
.pl-h{display:flex;align-items:center;gap:14px;padding:14px 18px;border-radius:16px;background:#fff;border:1px solid #e2e8f4;
  box-shadow:0 1px 2px rgba(15,23,42,.04),0 14px 28px -24px rgba(30,41,90,.5);transition:border-color .18s,box-shadow .18s,background .18s}
.pl-ic{display:grid;place-items:center;flex:none;width:40px;height:40px;border-radius:12px;font-size:1.1rem;
  background:linear-gradient(135deg,#eef2ff,#e0e7ff);border:1px solid #c7d2fe}
.pl-tx{min-width:0;flex:1}
.pl-tx b{display:block;font-size:1rem;font-weight:800;letter-spacing:-.01em;color:#0f172a}
.pl-tx small{display:block;margin-top:2px;font-size:.78rem;font-weight:500;color:#64748b;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pl-chips{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.pl-chips span{padding:3px 10px;border-radius:99px;font-size:.7rem;font-weight:700;color:#475569;background:#f8fafc;border:1px solid #e2e8f0;
  white-space:nowrap}
.pl-flecha{display:flex;align-items:center;gap:6px;flex:none;padding:7px 14px;border-radius:10px;font-size:.78rem;font-weight:800;
  color:#4f46e5;background:#eef2ff;transition:background .18s,color .18s}
.pl-flecha i{display:inline-block;font-style:normal;transition:transform .25s}
.pl-h.on{border-color:#c7d2fe;border-bottom-left-radius:6px;border-bottom-right-radius:6px}
.pl-h.on .pl-flecha{background:#4f46e5;color:#fff}
.pl-h.on .pl-flecha i{transform:rotate(180deg)}
[class*="st-key-fut_pl_caja_"]:has(button:hover) .pl-h{border-color:#a5b4fc;box-shadow:0 1px 2px rgba(15,23,42,.04),0 18px 30px -20px rgba(79,70,229,.45)}
[class*="st-key-fut_pl_caja_"]:has(button:hover) .pl-h:not(.on) .pl-flecha{background:#e0e7ff}
/* el botón real ocupa toda la franja, invisible: toda la franja es clicable y accesible con el teclado */
[class*="st-key-fut_pl_btn_"]{position:absolute !important;inset:0;margin:0 !important;z-index:2}
[class*="st-key-fut_pl_btn_"] .stButton,[class*="st-key-fut_pl_btn_"] [data-testid="stButton"],
[class*="st-key-fut_pl_btn_"] button{width:100% !important;height:100% !important;min-height:0 !important}
[class*="st-key-fut_pl_btn_"] button{opacity:0;cursor:pointer;border:0 !important}
[class*="st-key-fut_pl_btn_"] button:focus-visible{opacity:1;background:transparent !important;outline:2px solid #6366f1 !important;
  outline-offset:2px;border-radius:16px !important;color:transparent !important}
[class*="st-key-fut_pl_cuerpo_"]{margin:-6px 0 14px;padding:16px 16px 6px;border:1px solid #c7d2fe;border-top:0;border-radius:0 0 16px 16px;
  background:rgba(248,250,255,.85)}
[class*="st-key-fut_pl_cuerpo_"] .cr-tabs{margin-bottom:10px}
@media(max-width:640px){.pl-chips{display:none}.pl-h{padding:12px 14px;gap:10px}}
"""


def _alternar_plegable(clave):
    st.session_state[clave] = not st.session_state.get(clave, False)


def _plegable(nombre, icono, titulo, sub, chips=()):
    """Franja-botón de una sección plegable. Devuelve True si está abierta."""
    clave = f"fut_pl_abierto_{nombre}"
    abierto = st.session_state.get(clave, False)
    st.markdown(f"<style>{_CSS_PLEGABLE}</style>", unsafe_allow_html=True)
    with st.container(key=f"fut_pl_caja_{nombre}"):
        st.markdown(
            f'<div class="pl-h{" on" if abierto else ""}"><div class="pl-ic">{icono}</div>'
            f'<div class="pl-tx"><b>{_e(titulo)}</b><small>{_e(sub)}</small></div>'
            f'<div class="pl-chips">{"".join(f"<span>{_e(c)}</span>" for c in chips)}</div>'
            f'<div class="pl-flecha">{"Ocultar" if abierto else "Ver"} <i>▾</i></div></div>', unsafe_allow_html=True)
        st.button(f"{'Ocultar' if abierto else 'Mostrar'} {titulo}", key=f"fut_pl_btn_{nombre}", on_click=_alternar_plegable,
                  args=(clave,), use_container_width=True)
    return abierto


@_fragmento
def _seccion_lineas(filas):
    """«Líneas del día» plegada: los Top de cada línea solo se arman al abrirla."""
    con = sum(1 for f in filas if f["sim"])
    if not con:
        return
    if not _plegable("lineas", "📊", "Líneas del día", "Los 5 partidos con más probabilidad en cada línea, según el modelo",
                     ("Más/Menos de 2.5", "Ambos anotan", "Favoritos", "Parejos", f"{con} partidos")):
        return
    with st.container(key="fut_pl_cuerpo_lineas"):
        st.markdown(_resumen_html(filas, solo_tablas=True), unsafe_allow_html=True)


@_fragmento
def _seccion_mercados(filas):
    """«Más mercados»: remates, tarjetas, córners, tiempos y (con ESPN) fueras de juego y minutos de gol. En un fragmento: cambiar
    «Más de / Menos de» o activar ESPN solo vuelve a dibujar esta sección."""
    if not _plegable("mercados", "🎯", "Más mercados", "Remates, tarjetas, córners, goles por tiempo y minutos de gol, según el historial "
                     "de cada equipo", ("Córners", "Tarjetas", "Remates", "Atajadas", "Goles por tiempo")):
        return   # cerrada: no se calcula nada (la pantalla carga más rápido)
    cuerpo = st.container(key="fut_pl_cuerpo_mercados")
    c_dir, c_espn = cuerpo.columns([3, 5], vertical_alignment="center")
    mas = c_dir.radio("Sentido de la línea", ["Más de · Sí", "Menos de · No"], horizontal=True, key="fut_px_dir2", label_visibility="collapsed",
                      help="«Más de» / «Menos de» se aplica a córners, tarjetas, remates y fueras de juego (cada uno con su línea de referencia). "
                           "En los mercados de gol por tiempo y minuto, «Sí» o «No» según el sentido elegido.").startswith("Más")
    espn_on = c_espn.toggle("Ampliar con ESPN: fueras de juego y minuto de los goles", value=False, key="fut_px_espn",
                            help="Descarga los últimos 10 partidos de cada equipo (todas las competiciones). La primera vez tarda; luego queda guardado.")
    for f in filas:
        f["m"], f["x"] = None, None
        p_ = f["p"]
        if f["t"] is not None and p_["local"].get("fd") and p_["visita"].get("fd"):
            fl_, fv_ = p_["local"]["fd"], p_["visita"]["fd"]
            f["m"] = _mercados_cache(f["t"], fl_, fv_, (f["clave_t"], fl_, fv_))
    if espn_on:
        def _ext(f):
            p_ = f["p"]
            if f["t"] is None or not (p_["local"].get("espn_id") and p_["visita"].get("espn_id")):
                return None
            return _espn_extra(f.get("espn_ana") or f["espn"], p_["local"]["espn_id"], p_["local"]["nombre"], p_["visita"]["espn_id"], p_["visita"]["nombre"])
        with cuerpo, st.spinner("Descargando las estadísticas de ESPN (la primera vez tarda)…"):
            with _hilos(6) as ex:
                for f, x in zip(filas, ex.map(_ext, filas)):
                    f["x"] = x or None
    html_m = _mercados_html(filas, mas)
    if html_m:
        cuerpo.markdown(html_m, unsafe_allow_html=True)
    else:
        cuerpo.caption("Todavía no hay historial suficiente para estos mercados.")


# ---------------------------------------------------------------------------
# Líneas guardadas para siempre (football_registro): los datos de cada partido con los que se arman «Líneas del día» y «Más mercados»,
# para volver a ver esas tablas tal cual cualquier día después.
# ---------------------------------------------------------------------------
_SIM_GUARDAR = ("p_l", "p_x", "p_v", "total", "o25", "btts", "ll", "lv")
_FIRMA_LINEAS: dict = {}   # dia -> firma de lo último guardado (si no cambió nada, no se vuelve a escribir el archivo)


def _equipo_snap(e):
    return {"abbr": e.get("abbr"), "nombre": e.get("nombre"), "logo": _logo_ok(e.get("logo")) or "", "estimado": bool(e.get("estimado"))}


def _guardar_lineas_dia(dia, filas):
    """Guarda (sumando a lo ya guardado del día) los datos de los partidos de la cartelera. Los mercados de cada partido se calculan
    una sola vez por partido y día aunque «Más mercados» esté cerrada."""
    dia_txt = f"{dia:%Y-%m-%d}"
    ya = freg.leer_lineas(dia_txt)
    snaps = {}
    for f in filas:
        p = f["p"]
        if not f["sim"] and f["t"] is None:
            continue
        m = f.get("m")
        if not m and not (ya.get(p["id"]) or {}).get("m") and f["t"] is not None and p["local"].get("fd") and p["visita"].get("fd"):
            m = _mercados_cache(f["t"], p["local"]["fd"], p["visita"]["fd"], (f["clave_t"], p["local"]["fd"], p["visita"]["fd"]))
        snaps[p["id"]] = {"liga": f["liga"], "espn": f["espn"], "hora": f["hora"].isoformat(),
                          "local": _equipo_snap(p["local"]), "visita": _equipo_snap(p["visita"]),
                          "sim": {k: f["sim"][k] for k in _SIM_GUARDAR if k in f["sim"]} if f["sim"] else None,
                          "m": m or None, "guardado": pd.Timestamp.now(tz=ZONA).isoformat()}
    if not snaps:
        return
    # en % enteros, como se ven: las cuotas se mueven todo el día y un cambio mínimo no merece otro guardado (ni otra subida a GitHub)
    firma = hash(str(sorted((k, str({c: round(x, 2) for c, x in (v["sim"] or {}).items()}), bool(v["m"])) for k, v in snaps.items())))
    if _FIRMA_LINEAS.get(dia_txt) == firma:
        return
    if freg.guardar_lineas(dia_txt, snaps):
        _FIRMA_LINEAS[dia_txt] = firma


def _desde_snap(pid, d):
    """Fila con la forma que esperan _resumen_html y _mercados_html, a partir de lo guardado."""
    return {"liga": d.get("liga", ""), "espn": d.get("espn", ""), "hora": pd.Timestamp(d["hora"]).tz_convert(ZONA),
            "p": {"id": pid, "local": d["local"], "visita": d["visita"]}, "sim": d.get("sim"), "m": d.get("m"), "x": None, "t": None}


# ---- copia legible automática (HTML + CSV) en la carpeta de exportación ----
_NOMBRE_MERCADO = {"corners": "córners", "tarjetas": "amarillas", "tp": "remates al arco", "tiros": "remates totales",
                   "atajadas": "atajadas", "faltas": "faltas"}
_EXPORTADO: dict = {}   # dia -> (firma, momento): no se reescribe si nada cambió (y como mucho cada 10 min)


def _lineas_csv(filas):
    pc = lambda x: None if x is None else round(100 * x)  # noqa: E731
    out = []
    for f in sorted(filas, key=lambda f: f["hora"]):
        s_, m = f["sim"] or {}, f["m"] or {}
        fila = {"Hora": f"{f['hora']:%H:%M}", "Competición": f["liga"], "Local": f["p"]["local"].get("nombre"),
                "Visita": f["p"]["visita"].get("nombre"), "% Local": pc(s_.get("p_l")), "% Empate": pc(s_.get("p_x")),
                "% Visita": pc(s_.get("p_v")), "Goles esperados": None if s_.get("total") is None else round(s_["total"], 2),
                "% Más de 2.5": pc(s_.get("o25")), "% Ambos anotan": pc(s_.get("btts"))}
        for k, (_c, ref) in _CONTEO_DIA.items():
            if k in m:
                fila[f"% Más de {ref:g} {_NOMBRE_MERCADO.get(k, k)}"] = pc(m[k].get("mas"))
        for k, txt in (("g1", "% Gol en el 1.er tiempo"), ("g2", "% Gol en el 2.º tiempo")):
            if k in m:
                fila[txt] = pc(m[k].get("mas"))
        out.append(fila)
    if not out:
        return None
    df = pd.DataFrame(out)
    for c in [c for c in df.columns if c.startswith("%")]:
        df[c] = df[c].astype("Int64")
    return df.to_csv(index=False, sep=";", decimal=",")


def _lineas_pagina(dia_txt, filas):
    """Página HTML independiente con las tablas del día (se abre con doble clic, sin la app)."""
    fecha = _fecha_larga(pd.Timestamp(dia_txt).date())
    cuerpo = ""
    if any(f["sim"] for f in filas):
        cuerpo += ('<div class="cr-sec"><div class="cr-sec-t">Líneas del día</div><div class="cr-sec-s">Los 5 partidos con más '
                   'probabilidad en cada línea, según el modelo</div></div>' + _resumen_html(filas, solo_tablas=True))
    for mas, txt in ((True, "Más de · Sí"), (False, "Menos de · No")):
        h = _mercados_html(filas, mas) if any(f["m"] for f in filas) else ""
        if h:
            cuerpo += f'<div class="cr-sec"><div class="cr-sec-t">Más mercados</div><div class="cr-sec-s">{txt}</div></div>{h}'
    return ('<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Líneas · {fecha}</title><style>body{{margin:0;padding:28px clamp(14px,4vw,48px);background:#f6f8fc;'
            'font-family:"Source Sans Pro",system-ui,-apple-system,"Segoe UI",sans-serif;color:#0f172a}'
            'h1{margin:0 0 4px;font-size:1.5rem;letter-spacing:-.02em}.meta{margin:0 0 22px;color:#64748b;font-size:.9rem}'
            f'{_CSS_CARTELERA}</style></head><body><h1>{_e(fecha)}</h1>'
            f'<p class="meta">{len(filas)} partido{"s" if len(filas) != 1 else ""} · {len({f["liga"] for f in filas})} '
            f'competici{"ones" if len({f["liga"] for f in filas}) != 1 else "ón"} · '
            f'exportado {pd.Timestamp.now(tz=ZONA):%d/%m/%Y %H:%M} · datos de antes de cada partido</p>{cuerpo}</body></html>')


def _exportar_dia(dia_txt, forzar=False):
    """Escribe lineas.html, lineas.csv y pronosticos.csv de ese día en la carpeta de exportación. True si escribió algo."""
    filas = [_desde_snap(pid, d) for pid, d in freg.leer_lineas(dia_txt).items() if d.get("hora") and d.get("local")]
    pron = freg.pronosticos_csv(dia_txt)
    if not filas and not pron:
        return False
    firma = hash((str(sorted((f["p"]["id"], str(f["sim"]), bool(f["m"])) for f in filas)), pron, str(freg.carpeta_exportacion())))
    previo = _EXPORTADO.get(dia_txt)
    if not forzar and previo and (previo[0] == firma or time.time() - previo[1] < 600):
        return False
    ok = freg.exportar(dia_txt, {"lineas.html": _lineas_pagina(dia_txt, filas) if filas else None,
                                 "lineas.csv": _lineas_csv(filas) if filas else None, "pronosticos.csv": pron})
    if ok:
        _EXPORTADO[dia_txt] = (firma, time.time())
    return ok


def _exportar_auto(dia):
    """Tras abrir la cartelera: el día que se ve y el anterior (así el CSV de pronósticos recoge los resultados de ayer)."""
    if not hasattr(freg, "exportar"):   # football_registro.py viejo: el aviso sale en el Historial
        return
    for d in (dia, dia - timedelta(days=1)):
        try:
            _exportar_dia(f"{d:%Y-%m-%d}")
        except Exception:  # noqa: BLE001
            log.exception("exportación automática %s", d)


def _panel_respaldo():
    """Estado del respaldo permanente en GitHub (imprescindible en Streamlit Cloud, que borra el disco al reiniciar)."""
    e = rgh.estado()
    en_nube = str(freg._DIR).startswith("/mount/src")
    if e["activo"]:
        url = f"https://github.com/{e['repo']}/tree/{e['rama']}/{e['carpeta']}"
        ult = time.strftime("%H:%M", time.localtime(e["ultimo_ok"])) if e["ultimo_ok"] else "aún nada"
        txt = (f"☁️ **Respaldo en GitHub activo** · rama `{e['rama']}` · último envío: {ult}"
               + (f" · {e['pendientes']} por enviar" if e["pendientes"] else "")
               + (f" · {e['restaurados']} archivos recuperados al arrancar" if e["restaurados"] else "")
               + f" · [ver en GitHub]({url}) · [copias HTML/CSV]({url}/exportados)")
        st.success(txt)
        if e["ultimo_error"]:
            st.warning(f"Último problema con GitHub: {e['ultimo_error']}. Se reintenta solo.")
        return
    if en_nube:
        st.error("⚠️ **Tu app está en Streamlit Cloud, que borra el historial cada vez que se reinicia.** Para que sea permanente, "
                 "activa el respaldo en GitHub (abre la guía de abajo).")
    with st.expander("☁️ Cómo activar el respaldo permanente en GitHub (5 minutos)", expanded=en_nube):
        st.markdown(
            "1. En GitHub ve a **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.\n"
            "2. En *Repository access* elige **Only select repositories** y marca el repositorio de esta app.\n"
            "3. En *Permissions → Repository permissions* pon **Contents: Read and write**. Genera el token y cópialo.\n"
            "4. En Streamlit Cloud abre tu app → **⋮ → Settings → Secrets** y pega (con tus datos):\n\n"
            "```toml\n[github_historial]\ntoken = \"github_pat_...\"\nrepo = \"tu_usuario/tu_repositorio\"\n```\n"
            "5. Guarda: la app se reinicia sola. Desde ese momento todo el historial se guarda también en la rama **historial** de "
            "tu repositorio (no reinicia la app) y vuelve solo después de cada reinicio.")


def _panel_carpeta():
    """Dónde se exportan las copias y cómo cambiarlo."""
    with st.expander(f"📁 Copias automáticas en carpeta · {freg.carpeta_exportacion()}"):
        st.caption("Cada día se escribe solo, en una subcarpeta por mes y por día: **lineas.html** (las tablas tal cual, se abre con doble "
                   "clic), **lineas.csv** y **pronosticos.csv** (se abren en Excel; el de pronósticos se completa con los resultados). "
                   "La carpeta es la del computador donde corre la app: puede ser Documentos o una carpeta de Google Drive / OneDrive.")
        c_r, c_g = st.columns([4, 1.2], vertical_alignment="bottom")
        ruta = c_r.text_input("Carpeta", value=str(freg.carpeta_exportacion()), key="fut_exp_ruta",
                              help="Ej.: C:\\Users\\tu_usuario\\Documents\\Historial fútbol  ·  Déjalo vacío para volver a la de por defecto.")
        if c_g.button("Guardar carpeta", key="fut_exp_guardar", use_container_width=True):
            ok, msg = freg.fijar_carpeta_exportacion(ruta)
            (st.success if ok else st.error)(msg)
            if ok:
                _EXPORTADO.clear()
        if st.button("⬇️ Exportar ahora todos los días guardados", key="fut_exp_todo"):
            dias = set(freg.dias_lineas())
            for e in freg.cargar().values():
                try:
                    dias.add(f"{pd.Timestamp(e.get('fecha')).tz_convert(ZONA):%Y-%m-%d}")
                except Exception:  # noqa: BLE001
                    pass
            with st.spinner(f"Exportando {len(dias)} días…"):
                n = sum(bool(_exportar_dia(d, forzar=True)) for d in sorted(dias))
            st.success(f"Listo: {n} días exportados en {freg.carpeta_exportacion()}")


def _historial_lineas():
    """«📋 Líneas guardadas»: las tablas de un día pasado, exactamente como se vieron (con los datos de ese momento)."""
    if not hasattr(freg, "dias_lineas"):
        st.warning("Esta vista necesita la versión nueva de **football_registro.py**. Reemplázalo y reinicia la app.")
        return
    dias = freg.dias_lineas()
    if not dias:
        st.info("Todavía no hay líneas guardadas. Se guardan solas cada vez que abres «Hoy» o «Mañana».")
        return
    fecha = lambda d: _fecha_larga(pd.Timestamp(d).date())  # noqa: E731
    c_d, c_c = st.columns([2, 3], vertical_alignment="bottom")
    dia_txt = c_d.selectbox("Día", dias, format_func=fecha, key="fut_hist_lin_dia")
    filas = [_desde_snap(pid, d) for pid, d in freg.leer_lineas(dia_txt).items() if d.get("hora") and d.get("local")]
    if not filas:
        st.info("Ese día no tiene partidos guardados.")
        return
    ligas = sorted({f["liga"] for f in filas})
    sel = c_c.multiselect("Competiciones", ligas, key=f"fut_hist_lin_comp_{dia_txt}", placeholder="Todas las competiciones")
    if sel:
        filas = [f for f in filas if f["liga"] in sel]
    filas.sort(key=lambda f: f["hora"])
    n_c = len({f["liga"] for f in filas})
    st.markdown(f'<div class="cr-fecha"><b>{fecha(dia_txt)}</b><i></i><span>{len(filas)} partido{"s" if len(filas) != 1 else ""} · '
                f'{n_c} competición{"es" if n_c != 1 else ""} · guardado tal como se vio antes de cada partido</span></div>',
                unsafe_allow_html=True)
    if any(f["sim"] for f in filas):
        st.markdown('<div class="cr-sec"><div class="cr-sec-t">Líneas del día</div><div class="cr-sec-s">Los 5 partidos con más '
                    'probabilidad en cada línea, según el modelo</div></div>', unsafe_allow_html=True)
        st.markdown(_resumen_html(filas, solo_tablas=True), unsafe_allow_html=True)
    if any(f["m"] for f in filas):
        c_t, c_r = st.columns([3, 2], vertical_alignment="center")
        c_t.markdown('<div class="cr-sec"><div class="cr-sec-t">Más mercados</div><div class="cr-sec-s">Remates, tarjetas, córners y goles '
                     'por tiempo</div></div>', unsafe_allow_html=True)
        mas = c_r.radio("Sentido", ["Más de · Sí", "Menos de · No"], horizontal=True, key="fut_hist_lin_dir",
                        label_visibility="collapsed").startswith("Más")
        html_m = _mercados_html(filas, mas)
        if html_m:
            st.markdown(html_m, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Panel «Competiciones de hoy»: qué ligas y copas se juegan, agrupadas, y un clic para ver solo esas
# ---------------------------------------------------------------------------
_PREFIJOS_INTER = ("uefa.", "conmebol.", "concacaf.", "afc.", "caf.", "fifa.", "campeones.")
_GRUPOS_COMP = (("ligas", "🏟️", "Ligas"), ("copas", "🏆", "Copas nacionales"), ("inter", "🌍", "Internacionales"))

_CSS_COMP = """
.st-key-fut_px_comp_card{margin:4px 0 16px;padding:18px 22px 16px;border-radius:18px;background:#fff;border:1px solid #e6eaf2;
  box-shadow:0 1px 2px rgba(15,23,42,.04),0 20px 40px -32px rgba(30,41,90,.55);gap:.35rem !important;position:relative;overflow:hidden}
.st-key-fut_px_comp_card::before{content:"";position:absolute;left:0;right:0;top:0;height:3px;
  background:linear-gradient(90deg,#6366f1,#8b5cf6 55%,#38bdf8)}
.cp-top{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px 24px;padding-bottom:14px;
  margin-bottom:10px;border-bottom:1px solid #f1f4f9}
.cp-top h3{margin:0;padding:0;font-size:1rem;font-weight:800;letter-spacing:-.01em;color:#0f172a}
.cp-top p{margin:3px 0 0;font-size:.76rem;color:#94a3b8;font-weight:500}
.cp-kpis{display:flex;align-items:center;gap:0}
.cp-kpi{display:flex;flex-direction:column;align-items:flex-end;padding:0 18px;border-left:1px solid #eef2f7}
.cp-kpi:first-child{border-left:0}
.cp-kpi:last-child{padding-right:0}
.cp-kpi small{font-size:.58rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:#94a3b8}
.cp-kpi b{font-size:1.25rem;line-height:1.2;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums}
.cp-g{display:flex;align-items:center;gap:8px;height:34px;font-size:.64rem;font-weight:800;letter-spacing:.1em;
  text-transform:uppercase;color:#64748b;white-space:nowrap}
.cp-g i{font-style:normal;font-size:.85rem;filter:grayscale(.15)}
.cp-g span{min-width:20px;padding:0 6px;border-radius:99px;background:#f1f5f9;color:#64748b;letter-spacing:0;font-size:.66rem;
  line-height:18px;text-align:center}
.st-key-fut_px_comp_card [data-testid="stHorizontalBlock"]{gap:.6rem !important;align-items:flex-start}
.cp-viendo{font-size:.78rem;color:#64748b}
.cp-viendo b{color:#4f46e5;font-weight:700}
/* chips */
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"]{gap:6px !important}
/* Streamlit reciente deja las píldoras en una sola fila con barra de desplazamiento: aquí bajan a la línea siguiente */
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] > div{flex-wrap:wrap !important;overflow:visible !important;gap:6px !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button{border-radius:999px !important;border:1px solid #e6eaf2 !important;
  background:#fafbfd !important;color:#1e293b !important;font-weight:600 !important;font-size:.8rem !important;padding:0 12px !important;
  min-height:32px !important;height:32px;box-shadow:none !important;outline:none !important;transition:background .15s,border-color .15s,box-shadow .15s}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button:hover{background:#fff !important;border-color:#c7d2fe !important;
  box-shadow:0 6px 14px -10px rgba(79,70,229,.6) !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button:focus,
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button:focus-visible{outline:none !important;box-shadow:0 0 0 3px rgba(99,102,241,.18) !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button p{color:inherit !important;font-size:inherit !important;margin:0 !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button [data-testid="stMarkdownColoredText"],
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button p span{color:#94a3b8 !important;font-weight:700;margin-left:2px}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[kind$="Active"],
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[data-testid$="Active"],
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[aria-checked="true"],
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[aria-pressed="true"],
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[data-selected="true"]{
  background:linear-gradient(135deg,#6366f1,#7c3aed) !important;color:#fff !important;border-color:transparent !important;
  box-shadow:0 6px 16px -8px rgba(99,102,241,.75) !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[kind$="Active"] p span,
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[data-testid$="Active"] p span,
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[aria-checked="true"] p span,
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[aria-pressed="true"] p span,
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[aria-pressed="true"] span span,
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[kind$="Active"] [data-testid="stMarkdownColoredText"]{color:#ddd6fe !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[aria-pressed="true"] p,
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[kind$="Active"] p{color:#fff !important;opacity:1 !important}
.st-key-fut_px_comp_card [data-testid="stHorizontalBlock"] + [data-testid="stHorizontalBlock"],
.st-key-fut_px_comp_card [data-testid="stLayoutWrapper"] + [data-testid="stLayoutWrapper"]{margin-top:4px}
/* bandera: rectángulo con esquinas suaves y un filete para que las blancas (Inglaterra, Japón…) no se pierdan */
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button img{height:.82rem !important;width:auto !important;max-height:none !important;
  margin:0 7px 0 0 !important;border-radius:2px;box-shadow:0 0 0 1px rgba(15,23,42,.12);vertical-align:-1px}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button [data-testid="stIconMaterial"]{margin-right:5px;color:#6366f1;font-size:1rem}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button[aria-pressed="true"] [data-testid="stIconMaterial"]{color:#fff}
/* ---- rejilla: columnas iguales, todo alineado (bandera y nombre a la izquierda, número a la derecha) ---- */
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"],
[class*="st-key-fut_px_comp_"] [data-testid="stElementContainer"]:has([data-testid="stButtonGroup"]){width:100% !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] > div{display:grid !important;width:100% !important;
  grid-template-columns:repeat(auto-fill,minmax(205px,1fr));gap:8px !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button{width:100% !important;justify-content:flex-start !important;
  border-radius:10px !important;height:36px !important;min-height:36px !important;padding:0 12px !important}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button > div,
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button span[data-has-shortcut],
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button [data-testid="stMarkdownContainer"]{width:100% !important;min-width:0}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button span[data-has-shortcut]{display:flex !important;align-items:center}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button p{display:flex !important;align-items:center;width:100%;
  white-space:nowrap;overflow:hidden;text-align:left}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button p > span{margin-left:auto !important;padding-left:10px;
  font-variant-numeric:tabular-nums}
[class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"] button img{flex:none}
/* rótulo del grupo alineado con la primera fila de la rejilla */
.cp-g{height:36px}
/* «Ver todas»: enlace discreto */
.st-key-fut_px_comp_limpiar button{border:0 !important;background:transparent !important;box-shadow:none !important;min-height:28px !important;
  padding:0 4px !important;color:#6366f1 !important;font-weight:700 !important;font-size:.78rem !important;justify-content:flex-end}
.st-key-fut_px_comp_limpiar button:hover{color:#4338ca !important;text-decoration:underline}
.st-key-fut_px_comp_limpiar button p,.st-key-fut_px_comp_limpiar button *{color:inherit !important;font-size:.78rem !important}
.st-key-fut_px_comp_limpiar{display:flex !important;justify-content:flex-end;width:100% !important}
.st-key-fut_px_comp_limpiar .stButton,.st-key-fut_px_comp_limpiar [data-testid="stButton"]{display:flex !important;justify-content:flex-end}
.st-key-fut_px_comp_limpiar button{width:auto !important}
.cp-pie{display:flex;align-items:center;min-height:30px}
.st-key-fut_px_comp_pie{margin-top:8px;padding-top:8px;border-top:1px solid #f1f4f9}
@media(max-width:640px){.cp-kpi{padding:0 10px}.cp-kpi b{font-size:1.05rem}}
"""


# Bandera de cada competición según el país de su código ESPN (imágenes de flagcdn.com: Windows no dibuja los emojis de bandera)
_PAIS_ISO = {
    "eng": "gb-eng", "sco": "gb-sct", "wal": "gb-wls", "nir": "gb-nir", "esp": "es", "ger": "de", "ita": "it", "fra": "fr", "ned": "nl",
    "por": "pt", "bel": "be", "tur": "tr", "gre": "gr", "aut": "at", "sui": "ch", "den": "dk", "nor": "no", "swe": "se", "fin": "fi",
    "pol": "pl", "rou": "ro", "rus": "ru", "irl": "ie", "isr": "il", "cro": "hr", "cze": "cz", "cyp": "cy", "srb": "rs", "ukr": "ua",
    "arg": "ar", "bra": "br", "chi": "cl", "col": "co", "per": "pe", "uru": "uy", "par": "py", "ecu": "ec", "bol": "bo", "ven": "ve",
    "mex": "mx", "usa": "us", "can": "ca", "crc": "cr", "hon": "hn", "gua": "gt", "slv": "sv", "pan": "pa", "jam": "jm",
    "ksa": "sa", "jpn": "jp", "kor": "kr", "chn": "cn", "aus": "au", "qat": "qa", "uae": "ae", "ind": "in", "egy": "eg", "mar": "ma",
    "rsa": "za", "uefa": "eu", "campeones": "us",
}
_ICONO_CONF = {"conmebol": ":material/public:", "concacaf": ":material/public:", "afc": ":material/public:", "caf": ":material/public:",
               "fifa": ":material/language:"}


def _bandera_md(espn):
    """Markdown de la bandera (imagen pequeña) o del icono de la competición; '' si no se conoce."""
    pref = str(espn or "").split(".")[0]
    iso = _PAIS_ISO.get(pref)
    if iso:
        return f"![{iso}](https://flagcdn.com/w40/{iso}.png) "
    return (_ICONO_CONF.get(pref, "") + " ") if pref in _ICONO_CONF else ""


def _nombre_corto(nombre):
    """Nombre sin el país (lo dice la bandera): «Primera Nacional (Argentina, 2ª)» -> «Primera Nacional · 2ª»."""
    def quitar(m):
        partes = [x.strip() for x in m.group(1).split(",")]
        return f" · {partes[-1]}" if len(partes) > 1 else ""
    return re.sub(r"\s*\(([^)]*)\)", quitar, str(nombre)).strip() or str(nombre)


def _grupo_comp(nombre, espn):
    if str(espn).startswith(_PREFIJOS_INTER):
        return "inter"
    return "ligas" if nombre in fl.ESPN_LIGA else "copas"


def _limpiar_comp(dia_txt):
    for g, _, _ in _GRUPOS_COMP:
        st.session_state[f"fut_px_comp_{g}_{dia_txt}"] = []


def _panel_competiciones(crudos, dia, vivo=False):
    """Tarjeta al inicio de la cartelera: cuántos partidos y competiciones hay ese día, y las competiciones agrupadas en chips
    (nombre · partidos · primera hora). Devuelve el conjunto de competiciones elegidas (vacío = todas)."""
    info = {}
    for n, espn, p in crudos:
        h = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA)
        d = info.setdefault(n, {"espn": espn, "n": 0, "h": h})
        d["n"] += 1
        d["h"] = min(d["h"], h)
    por_grupo = {g: [] for g, _, _ in _GRUPOS_COMP}
    for n, d in info.items():
        por_grupo[_grupo_comp(n, d["espn"])].append(n)
    for g in por_grupo:   # primero las que empiezan antes; a igual hora, las que tienen más partidos
        por_grupo[g].sort(key=lambda n: (info[n]["h"], -info[n]["n"], n))
    primera = min(d["h"] for d in info.values())
    kpi = lambda rot, val: f'<div class="cp-kpi"><small>{rot}</small><b>{val}</b></div>'  # noqa: E731
    st.markdown(f"<style>{_CSS_COMP}</style>", unsafe_allow_html=True)
    dia_txt = f"{dia:%Y%m%d}" + ("v" if vivo else "")   # «En vivo» guarda su propia selección
    con_md = hasattr(st, "pills")   # las píldoras aceptan Markdown: el número va en gris, más discreto que el nombre
    with st.container(key="fut_px_comp_card"):
        st.markdown(
            f'<div class="cp-top"><div><h3>{"En vivo ahora" if vivo else "Competiciones de hoy"}</h3>'
            '<p>Elige una o varias para ver solo esos partidos</p></div>'
            '<div class="cp-kpis">' + kpi("En juego" if vivo else "Partidos", len(crudos)) + kpi("Competiciones", len(info))
            + (kpi("Goles", int(sum((p.get("gl") or 0) + (p.get("gv") or 0) for _, _, p in crudos))) if vivo
               else kpi("Primer partido", primera.strftime("%H:%M"))) + "</div></div>", unsafe_allow_html=True)
        elegidas = set()
        for g, icono, titulo in _GRUPOS_COMP:
            nombres = por_grupo[g]
            if not nombres:
                continue
            key = f"fut_px_comp_{g}_{dia_txt}"
            previo = [x for x in (st.session_state.get(key) or []) if x in nombres]   # un partido que ya empezó puede quitar opciones
            st.session_state[key] = previo
            c_rot, c_chips = st.columns([1.35, 8.65])
            c_rot.markdown(f'<div class="cp-g"><i>{icono}</i>{titulo}<span>{len(nombres)}</span></div>', unsafe_allow_html=True)
            if con_md:
                v = c_chips.pills(titulo, nombres, selection_mode="multi", key=key, label_visibility="collapsed",
                                  format_func=lambda n: f"{_bandera_md(info[n]['espn'])}{_nombre_corto(n)} :gray[{info[n]['n']}]")
            else:   # Streamlit antiguo
                v = c_chips.multiselect(titulo, nombres, key=key, label_visibility="collapsed", placeholder="Todas",
                                        format_func=lambda n: f"{n} · {info[n]['n']}")
            elegidas |= set(v or [])
        if elegidas:
            n_sel = sum(info[n]["n"] for n in elegidas)
            c_t, c_b = st.container(key="fut_px_comp_pie").columns([6, 1.4], vertical_alignment="center")
            c_t.markdown(f'<div class="cp-pie"><span class="cp-viendo">Mostrando <b>{n_sel} partido{"s" if n_sel != 1 else ""}</b> · '
                         f'{len(elegidas)} competición{"es" if len(elegidas) != 1 else ""}</span></div>', unsafe_allow_html=True)
            c_b.button("Ver todas →", key="fut_px_comp_limpiar", on_click=_limpiar_comp, args=(dia_txt,), use_container_width=True)
    return elegidas


def proximos_todas():
    """Cartelera de todas las ligas: quién juega hoy o mañana, con la simulación de cada partido a la vista."""
    import football as fb   # aquí dentro: football importa este módulo
    st.markdown(f"<style>{fa.CSS}{_CSS_CARTELERA}</style>", unsafe_allow_html=True)
    # título y «Actualizar datos» en la misma fila (antes el botón ocupaba una fila propia y dejaba un hueco arriba)
    c_tit, c_act = st.columns([5, 1.35], vertical_alignment="center")
    c_tit.markdown('<div class="cr-head"><div class="cr-head-ic">📅</div><div><h2>Próximos partidos</h2>'
                   '<p>Todas las ligas y copas · simulación de cada partido</p></div></div>', unsafe_allow_html=True)
    c_act.button("🔄 Actualizar datos", on_click=fb._actualizar, use_container_width=True, key="f_actualizar",
                 help="Vuelve a descargar los partidos y marcadores. Los archivos de football-data.co.uk se guardan 1 hora.")
    if st.session_state.get("fut_prox_dia") not in ("Hoy", "🔴 En vivo", "Mañana", "📊 Historial"):
        st.session_state.pop("fut_prox_dia", None)
    cuando = st.radio("Día", ["Hoy", "🔴 En vivo", "Mañana", "📊 Historial"], horizontal=True, key="fut_prox_dia", label_visibility="collapsed")
    if cuando == "📊 Historial":
        vista = st.radio("Historial", ["🎯 Pronósticos por partido", "📋 Líneas guardadas"], horizontal=True, key="fut_hist_vista",
                         label_visibility="collapsed")
        faltan = [f for f in ("carpeta_exportacion", "fijar_carpeta_exportacion", "exportar", "pronosticos_csv",
                              "leer_lineas", "guardar_lineas", "dias_lineas") if not hasattr(freg, f)]
        if faltan:   # versión vieja de football_registro.py: se avisa en vez de esconder la sección
            st.warning("📁 Las copias automáticas en carpeta necesitan la versión nueva de **football_registro.py**. Reemplaza ese "
                       "archivo y reinicia la app (detenla y vuelve a lanzarla).")
        else:
            try:
                _panel_respaldo()
            except Exception as e:  # noqa: BLE001
                log.exception("estado del respaldo en GitHub")
                st.warning(f"No se pudo leer el estado del respaldo en GitHub: {type(e).__name__}: {e}")
            try:
                _panel_carpeta()
            except Exception as e:  # noqa: BLE001
                log.exception("panel de carpeta de exportación")
                st.warning(f"📁 No se pudo mostrar «Copias automáticas en carpeta»: {type(e).__name__}: {e}")
        try:
            if vista.startswith("📋"):
                _historial_lineas()
            else:
                freg.panel_historial()
        except Exception as e:  # noqa: BLE001
            log.exception("historial de fútbol")
            st.caption(f"No se pudo leer el historial: {type(e).__name__}: {e}")
        return
    dia = _hoy() + (timedelta(days=1) if cuando == "Mañana" else timedelta(0))
    en_vivo = cuando == "🔴 En vivo"
    if en_vivo:
        c_v, c_r = st.columns([5, 1.35], vertical_alignment="center")
        c_v.markdown(f'<div class="cr-vivo"><b><i></i>En vivo</b><span>Marcadores de ESPN (con 30 s de retraso como máximo) · '
                     f'actualizado {pd.Timestamp.now(tz=ZONA):%H:%M:%S}</span><span>El análisis es el de antes del partido.</span></div>',
                     unsafe_allow_html=True)
        c_r.button("↻ Actualizar marcadores", key="fut_px_vivo_ref", use_container_width=True)   # un clic = volver a dibujar
        with st.spinner("Buscando los partidos que se están jugando…"):
            crudos = _partidos_en_vivo(dia)
        if not crudos:
            st.info("No hay partidos en vivo en este momento. Mira «Hoy» para los próximos.")
            return
    else:
        st.markdown(f'<div class="cr-fecha"><b>{_fecha_larga(dia)}</b><i></i><span>Horarios en hora local</span></div>', unsafe_allow_html=True)
        with st.spinner("Buscando los partidos de todas las ligas…"):
            crudos = _partidos_de_todas(dia)
        if not crudos:
            st.info("No hay partidos por jugar ese día en las ligas disponibles.")
            return
    sel = _panel_competiciones(crudos, dia, vivo=en_vivo)
    if sel:   # solo se cargan y simulan las competiciones elegidas: además de ordenar, la pantalla va más rápido
        crudos = [x for x in crudos if x[0] in sel]

    # Datos de cada liga (solo las que tienen partidos): tabla de partidos para la simulación
    claves = {n for n, _, _ in crudos if n in fl.ESPN_LIGA or n in football_espn.TORNEOS_ESPN}
    claves |= {x for _, espn, _ in crudos for x in COPA_LIGAS.get(espn, [])}   # copas nacionales: las ligas de ese país
    claves = sorted(claves)
    nuevas = fb.espn_sin_probar(claves)   # antes de leer las ligas: la descarga sigue en segundo plano y puede acabar entre medias
    with _hilos(6) as ex:
        ligas = dict(zip(claves, ex.map(fb._liga_defecto, claves)))
    pend = [c for c in nuevas if ligas[c] is None]
    cargadas = tuple(c for c in claves if ligas[c] is not None)
    ids = _mapa_ids(cargadas)
    try:
        ids_espn = _mapa_espn(cargadas)
    except Exception:  # noqa: BLE001
        ids_espn = {}
    por_liga, filas = {}, []
    for n, espn, p in crudos:
        por_liga.setdefault((n, espn), []).append(p)
    for (n, espn), ps in por_liga.items():
        lg = ligas.get(n)
        copa = _tabla_copa(ligas, espn) if lg is None and espn in COPA_LIGAS else None
        espn_ana = espn   # código con el que se piden bajas, jugadores y últimos partidos
        if copa is not None:   # copa nacional: historial combinado de las ligas del país
            t, nombres, de_liga, t_baja = copa
            espn_ana = fl.ESPN_LIGA.get(COPA_LIGAS[espn][0], espn)
            ps = _asignar(ps, nombres, espn_ana)   # escudos con la liga principal del país (y su vecina)
            extra, hechos = [], set()
            for p in ps:
                for lado in ("local", "visita"):
                    fd = p[lado].get("fd")
                    p[lado]["id"] = ids.get((de_liga.get(fd), fd)) if fd else None
                    if not p[lado]["id"]:
                        p[lado]["id"] = ids_espn.get(str(p[lado].get("espn_id")))
                    if not fd:   # equipo de categoría inferior sin datos: historial estimado
                        nombre = p[lado]["nombre"]
                        ref = None if nombre in hechos else _historial_inferior(t_baja, nombre)
                        if ref is not None:
                            extra.append(ref)
                            hechos.add(nombre)
                        if nombre in hechos:
                            p[lado]["fd"], p[lado]["estimado"] = nombre, True
            if extra:
                t = pd.concat([t, *extra], ignore_index=True).sort_values(["Equipo", "Date"]).reset_index(drop=True)
            clave_t = (_VERSION_MODELO, n, len(t), str(t.Date.max()), float(t.GF.sum()))
        elif lg is not None:
            t = lg.t
            ultima = t.loc[t.Date.idxmax(), "Temporada"]
            actuales = set(t.loc[t.Temporada == ultima, "Equipo"])
            nombres = tuple(sorted(actuales if len(actuales) >= 4 else t.Equipo.unique()))
            ps = _asignar(ps, nombres, espn)
            for p in ps:
                for lado in ("local", "visita"):
                    p[lado]["id"] = (ids.get((n, p[lado]["fd"])) if p[lado].get("fd") else None) or ids_espn.get(str(p[lado].get("espn_id")))
            clave_t = (_VERSION_MODELO, n, len(t), str(t.Date.max()), float(t.GF.sum()))
        else:   # competición sin historial: solo calendario
            t, clave_t = None, None
            for p in ps:
                for lado in ("local", "visita"):
                    e = p[lado]
                    e["fd"], e["id"], e["color"] = None, None, None
                    e["nombre"] = next((x for x in e["nombres"] if x), "?")
                    e["abbr"] = e["abbr"] or e["nombre"][:3].upper()
                    e["id"] = ids_espn.get(str(e.get("espn_id")))   # si el club está en Líneas, «🎯 En Líneas» funciona igual
        for p in ps:
            previas = p if p.get("previa_ok", True) else {}   # en vivo sin las cuotas de antes del partido: solo el modelo
            sim = _sim_cache(t, p["local"]["fd"], p["visita"]["fd"], (clave_t, p["local"]["fd"], p["visita"]["fd"]),
                             previas.get("cuotas"), previas.get("linea_total")) \
                if t is not None and p["local"].get("fd") and p["visita"].get("fd") else None
            filas.append({"liga": n, "espn": espn, "espn_ana": espn_ana, "t": t, "clave_t": clave_t, "p": p, "sim": sim,
                          "cargando": n in pend or any(x in pend for x in COPA_LIGAS.get(espn, [])),
                          "hora": pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA)})

    # --- las líneas del día quedan guardadas para siempre (Historial → «📋 Líneas guardadas»); en vivo no se guarda nada
    if not en_vivo:
        try:
            _guardar_lineas_dia(dia, filas)
        except Exception:  # noqa: BLE001
            log.exception("cartelera: no se pudieron guardar las líneas del día")
        _exportar_auto(dia)   # copia legible (HTML + CSV) en la carpeta elegida

    # --- resumen "de un vistazo" y tablas con las líneas del día
    st.markdown(_resumen_html(filas, solo_tarjetas=True), unsafe_allow_html=True)
    _seccion_lineas(filas)   # plegada: se abre con su franja

    _seccion_mercados(filas)

    # --- filtros
    c2, c3 = st.columns([3, 2])   # las competiciones se eligen en el panel del inicio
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

    # --- vista «Contenido»: una fila por partido; el análisis completo se abre dentro de la misma tarjeta
    for f in vis:
        _fila_partido(f, picks, dia)
    if pend:
        st.caption("⏳ Descargando el historial de " + ", ".join(pend) + " desde ESPN. Su simulación aparece sola en unos segundos.")
        _esperar_historial(pend)
    st.caption("Probabilidades de un modelo de goles con los partidos recientes de cada liga, ajustadas con las cuotas cuando ESPN las "
               "publica: no son una garantía. "
               "Las copas nacionales se simulan con el historial de las ligas de ese país. Las copas internacionales (Champions, "
               "Libertadores…), solo con los partidos de ese mismo torneo.")
