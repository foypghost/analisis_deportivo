"""Tenis · sección del menú con sus dos vistas: «🎯 Líneas» (tennis_lineas.py) y «📅 Próximos», igual que la de la NBA.

«Próximos» lista los partidos ATP y WTA de hoy, mañana o en vivo. Cada uno se abre con su pronóstico, picks y análisis (tenis_analisis.py),
y el botón «Analizar en Líneas» lleva a los dos jugadores al análisis de líneas.
"""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import football_lineas as fl
import tenis_analisis as ta
import tenis_datos as td
import tenis_registro as reg
import tennis_lineas
from common import ZONA

log = logging.getLogger(__name__)
GRUPO, LINEAS, PROXIMOS = "🎾 ATP y WTA", "🎯 Líneas", "📅 Próximos"
VISTAS_MENU = {GRUPO: [LINEAS, PROXIMOS]}
DIAS = ["Hoy", "Mañana", "En vivo", "📊 Historial"]   # pestañas (app.py las pone en la URL)
_MAX_TARJETAS = 24        # con más partidos en el día se elige torneo: así la página abre rápido
_SIN_DATOS = '<div class="pr"><div class="pr-bajas">No se pudo analizar este partido ahora. Vuelve a intentarlo en unos minutos.</div></div>'


# ---------------------------------------------------------------------------
# Análisis
# ---------------------------------------------------------------------------
def _fotos(partidos):
    """{id: foto} de los jugadores que tienen foto en ESPN (el resto muestra su bandera)."""
    ids = sorted({p[x]["id"] for p in partidos for x in "ab" if p[x]["id"]})
    try:
        ok = fl._fotos_equipo(tuple((i, td.FOTO.format(i=i)) for i in ids))
    except Exception:  # noqa: BLE001
        return {}
    return {i: td.FOTO_CHICA.format(i=i) for i in ok}


@st.cache_data(ttl=1800, show_spinner=False, max_entries=300)
def _analizar(clave, _p, _d, _rk, _fotos):
    """(análisis, html) de un partido. `clave` cambia si cambian los datos, así que no se recalcula en cada clic."""
    pr = ta.preparar(_d, _p, _rk, _fotos)
    html = ta.pronostico_html(_p, pr)
    return {k: pr[k] for k in ("ab", "rank", "fotos", "p_a", "picks", "jug", "combi", "a", "b") if k in pr}, html


def _analisis(partidos, fotos):
    out = {}
    d = {t: td.datos(t) for t in {p["tour"] for p in partidos}}
    rk = {t: td.ranking_seguro(t) for t in d}
    for p in partidos:
        x = d[p["tour"]]
        try:
            out[p["id"]] = _analizar((p["tour"], p["id"], p["fecha"], p["a"]["id"], p["b"]["id"], len(x.t), str(x.t.f.iloc[-1]), len(fotos), len(rk[p["tour"]])),
                                     p, x, rk[p["tour"]], {i: fotos[i] for i in (p["a"]["id"], p["b"]["id"]) if i in fotos})
        except Exception:  # noqa: BLE001
            log.exception("tenis: no se pudo analizar %s", p["id"])
    return out


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def _a_lineas(tour, a, b):
    """Deja elegidos los dos jugadores en «Líneas» y salta allí."""
    ss = st.session_state
    ss["tl_circuito"] = "ATP (hombres)" if tour == "ATP" else "WTA (mujeres)"
    ss[f"tl_a_{tour}"], ss[f"tl_b_{tour}"] = a, b
    ss["tn_ir_a_lineas"] = True


def _en_lineas(d, k):
    """¿Aparece este jugador en «Líneas»? Allí solo están los que tienen 5 partidos o más en los torneos principales."""
    t = d.t[((d.t.w == k) | (d.t.l == k)) & (d.t.e == 0) & (d.t.c == 1) & ~d.t.n.isin(["C", "Q"]) & ~d.t.r.isin(["Q1", "Q2", "Q3", "Q4"])]
    return (t.f >= f"{datetime.now().year - 4}-01-01").sum() >= 5


def _hora(p):
    return f'{pd.Timestamp(p["fecha"]).tz_convert(ZONA):%H:%M}' if p["hora"] else "Por confirmar"


def _elegir_torneo(partidos):
    """Con muchos partidos se elige torneo y circuito; si no, se muestran todos."""
    grupos = {}
    for p in partidos:
        grupos.setdefault((p["torneo"], p["tour"]), []).append(p)
    if len(partidos) <= _MAX_TARJETAS:
        return partidos
    op = sorted(grupos, key=lambda g: (not grupos[g][0]["grande"], -len(grupos[g])))
    g = st.selectbox("Torneo", op, key="tn_prox_torneo", format_func=lambda g: f"{g[0]} · {g[1]} ({len(grupos[g])} partidos)")
    return grupos[g]


def _vacio(cuando, pendientes):
    if cuando == "En vivo":
        st.info("No hay partidos en juego ahora mismo.")
        return
    st.info(f"{'Hoy' if cuando == 'Hoy' else 'Mañana'} no hay partidos por jugar."
            + (f" Faltan {pendientes} por definir: salen aquí cuando se conozcan los dos jugadores." if pendientes else ""))
    try:
        hoy = datetime.now(ZoneInfo(ZONA)).date()
        prox = [x for x in td.proximos_torneos(f"{hoy:%Y-%m-%d}") if x[0] > hoy][:5]
    except Exception:  # noqa: BLE001
        prox = []
    if prox:
        st.markdown("**Próximos torneos**\n\n" + "\n".join(f"- {f:%d/%m}: {n} ({c})" for f, n, c in prox))


def _tarjeta(p, res, vivo):
    pr, html = res or (None, _SIN_DATOS)
    with st.container(key=f"ten_prox_fila_{p['tour']}_{p['id']}"):
        st.markdown(f'<details class="gm"><summary>{ta.cabecera(p, pr, "En juego" if vivo else _hora(p), vivo)}</summary><div class="gm-b">{html}</div></details>',
                    unsafe_allow_html=True)
        if not pr:
            return
        d = td.datos(p["tour"])
        ok = all(_en_lineas(d, pr[x]) for x in "ab")
        st.button("🎯 Analizar en Líneas", key=f"tn_prox_lin_{p['tour']}_{p['id']}", type="primary", disabled=not ok, on_click=_a_lineas,
                  args=(p["tour"], d.nombres.get(pr["a"]), d.nombres.get(pr["b"])),
                  help="Lleva a los dos jugadores al análisis de líneas." if ok else "«Líneas» solo tiene jugadores con 5 partidos o más en torneos principales.")


def _lista(cuando):
    vivo = cuando == "En vivo"
    hoy = datetime.now(ZoneInfo(ZONA)).date()
    dia = hoy + timedelta(days=cuando == "Mañana")
    with st.spinner("Cargando partidos…"):
        todos, fallos = td.calendario()
    if fallos:
        st.warning(f"ESPN no respondió para {' y '.join(fallos)}: pueden faltar partidos.")
    del_dia = [p for p in todos if p["fecha"] and (p["estado"] == "in" if vivo else p["estado"] == "pre" and td.dia_local(p) == dia)]
    partidos = sorted((p for p in del_dia if td.definido(p)), key=lambda p: (p["fecha"], p["id"]))
    if not partidos:
        _vacio(cuando, len(del_dia))
        return
    partidos = _elegir_torneo(partidos)
    with st.spinner("Analizando partidos…"):
        fotos = _fotos(partidos)
        res = _analisis(partidos, fotos)
    grupos = {}
    for p in partidos:
        grupos.setdefault((p["torneo"], p["tour"]), []).append(p)
    for (torneo, tour), ps in grupos.items():
        sup = td.datos(tour).superficie(ps[0]["ev"])[0]
        sede = ", ".join(x for x in (ps[0]["sede"], f"pista de {sup.lower()}" if sup and sup != "Dura" else "pista dura" if sup else "") if x)
        st.markdown(f'<div class="tn-cab"><b>{ta._e(torneo)}</b><span>{tour}</span><span>{ta._e(sede)}</span></div>', unsafe_allow_html=True)
        for p in ps:
            _tarjeta(p, res.get(p["id"]), vivo)
    if len(del_dia) > len([p for p in del_dia if td.definido(p)]):
        st.caption("Faltan partidos por definir: aparecen cuando se conozcan los dos jugadores.")
    try:
        reg.registrar([(p, res[p["id"]][0], ta.cabecera(p, res[p["id"]][0], _hora(p)), res[p["id"]][1]) for p in partidos if p["id"] in res])
    except Exception:  # noqa: BLE001
        log.exception("tenis: no se pudo guardar el historial")
    st.caption("Probabilidades de un modelo con los resultados de los jugadores, no una garantía. Las cuotas son estimadas porque ESPN no publica las de tenis: "
               "compáralas con tu casa. Lesiones de última hora no se tienen en cuenta.")


def proximos():
    st.markdown(f"<style>{ta.CSS}</style>", unsafe_allow_html=True)
    with st.container(key="ten_prox_panel"):
        st.subheader("📅 Próximos partidos")
        cuando = st.radio("Día", DIAS, horizontal=True, key="tn_prox_dia", label_visibility="collapsed")
        if cuando == "📊 Historial":
            reg.panel()
        elif cuando == "En vivo":
            st.fragment(_lista, run_every=60)(cuando)
        else:
            _lista(cuando)


def render():
    """La vista se elige en el menú lateral (marca.navegacion), que la guarda en session_state."""
    st.session_state.pop("tn_ir_a_lineas", None)      # lo pone el botón «Analizar en Líneas»
    if st.session_state.get(f"sl_t_vista_{GRUPO}") == PROXIMOS:
        proximos()
    else:
        tennis_lineas.render()
