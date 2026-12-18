"""Vista «Hoy»: los partidos del día con Elo, línea de mercado y lesionados en una sola pantalla.

Junta lo que antes estaba repartido en Ranking y Elo, Líneas y Lesiones. Si la liga no se pudo cargar
(liga=None) la vista sigue funcionando, solo sin Elo.
"""
import json
import logging
import math
import statistics
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from html import escape as _e
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

import estilos
import nba
import nba_combi
import nba_cuotas
import nba_extra
import nba_guia as ng
import nba_modelo_jug as mj
import nba_profundo as npf
import nba_sim_jugadores as sj
import respaldo_github as rgh
from common import ZONA, normalizar
from secciones import NBA

log = logging.getLogger(__name__)

_ET = "America/New_York"  # ESPN agrupa los partidos por día en hora del Este
_GRAVEDAD = {"out": 0, "doubtful": 1, "questionable": 2, "day-to-day": 3}
_MAX_BAJAS = 4


def _hoy_et() -> date:
    return pd.Timestamp.now(tz=_ET).date()


def _lesiones_por_equipo():
    """{nombre de equipo: [lesionados]}; {} si no hay ninguno; None si no se pudo leer."""
    try:
        df = nba_extra.lesiones()
    except Exception:  # noqa: BLE001
        return None
    if df is None or df.empty:
        return {}
    return {n: g.to_dict("records") for n, g in df.groupby("Equipo")}


def _elo_y_puesto(liga):
    """(Elo por id de equipo, puesto por id) o ({}, {}) sin liga."""
    if not liga:
        return {}, {}
    rat = liga[2]
    puesto = {tid: i + 1 for i, tid in enumerate(sorted(rat, key=rat.get, reverse=True))}
    return rat, puesto




def _insignia(eq) -> tuple[str, int]:
    """Círculo con la abreviatura; el color sale de la abreviatura (siempre el mismo para cada equipo)."""
    ab = eq["abrev"] or eq["nombre"][:3].upper()
    h = zlib.crc32(ab.encode()) % 360
    fondo = f"linear-gradient(135deg,hsl({h},72%,52%),hsl({(h + 35) % 360},72%,34%))"
    return f'<div class="hoy-ins" style="background:{fondo}">{_e(ab)}</div>', h


def _equipo_html(eq, rat, puesto) -> str:
    ins, _ = _insignia(eq)
    meta = ""
    if eq.get("record"):
        meta += f"<span>{_e(eq['record'])}</span>"
    if eq["id"] in rat:
        meta += f'<span class="hoy-elo">Elo {rat[eq["id"]]:.0f} · #{puesto[eq["id"]]}</span>'
    return f'<div class="hoy-eq">{ins}<div class="hoy-nom">{_e(eq["nombre"])}</div><div class="hoy-meta">{meta}</div></div>'


def _centro_html(j) -> str:
    L, V = j["local"], j["visita"]
    if j["estado"] == "pre":
        hora = pd.to_datetime(j["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M") if j["fecha"] else "—"
        return f'<div class="hoy-centro"><div class="hoy-hora">{hora}</div><div class="hoy-sub">hora local</div></div>'
    pv, pl = V["puntos"], L["puntos"]
    cv = ' class="gana"' if pv >= pl else ""
    cl = ' class="gana"' if pl >= pv else ""
    sub = _e(j["detalle"]) if j["estado"] == "in" and j["detalle"] else ""
    return (f'<div class="hoy-centro"><div class="hoy-marc"><span{cv}>{pv:.0f}</span><span class="sep">–</span>'
            f'<span{cl}>{pl:.0f}</span></div><div class="hoy-sub">{sub}</div></div>')


def _pastilla(j) -> str:
    if j["estado"] == "in":
        return '<span class="hoy-pill vivo"><span class="hoy-dot"></span>EN VIVO</span>'
    return '<span class="hoy-pill">FINAL</span>' if j["estado"] == "post" else '<span class="hoy-pill">POR JUGAR</span>'


def _linea_html(j) -> str:
    partes = []
    if j.get("linea_txt"):
        partes.append(f"<span>🎯 {_e(str(j['linea_txt']))}</span>")
    if j.get("linea_total"):
        partes.append(f"<span>Total {j['linea_total']:.1f}</span>")
    return f'<div class="hoy-linea">{"".join(partes)}</div>' if partes else ""


def _prob_html(j, rat) -> str:
    """Barra de probabilidad Elo (visita a la izquierda, local a la derecha)."""
    L, V = j["local"], j["visita"]
    if L["id"] not in rat or V["id"] not in rat:
        return ""
    p_loc, margen = nba.prob_elo(rat, L["id"], V["id"], a_local=True)
    p_vis = 1 - p_loc
    hv = _insignia(V)[1]
    hl = _insignia(L)[1]
    abv, abl = _e(V["abrev"] or V["nombre"]), _e(L["abrev"] or L["nombre"])
    fav = abl if p_loc >= 0.5 else abv
    return (f'<div class="hoy-prob"><div class="hoy-prob-cab"><span>{abv} {p_vis:.0%}</span>'
            f'<span class="mid">Elo · favorito {fav} por {abs(margen):.1f}</span><span>{p_loc:.0%} {abl}</span></div>'
            f'<div class="hoy-barra"><div class="v" style="width:{p_vis * 100:.1f}%;background:hsl({hv},72%,48%)"></div>'
            f'<div class="l" style="background:hsl({hl},72%,48%)"></div></div></div>')


def _chips_bajas(bajas) -> str:
    if bajas is None:
        return '<span class="hoy-nd">sin datos ahora</span>'
    if not bajas:
        return '<span class="hoy-ok">✔ sin bajas reportadas</span>'
    orden = sorted(bajas, key=lambda b: (_GRAVEDAD.get(str(b.get("Estado")).lower(), 9), str(b.get("Jugador"))))
    chips = []
    for b in orden[:_MAX_BAJAS]:
        g = _GRAVEDAD.get(str(b.get("Estado")).lower(), 9)
        clase = {0: "out", 1: "dud", 2: "qst"}.get(g, "")
        chips.append(f'<span class="hoy-chip {clase}" title="{_e(str(b.get("Lesión") or ""))}">'
                     f'{_e(str(b.get("Jugador")))} · {_e(str(b.get("Estado")))}</span>')
    if len(orden) > _MAX_BAJAS:
        chips.append(f'<span class="hoy-chip">+{len(orden) - _MAX_BAJAS} más</span>')
    return "".join(chips)


def _tarjeta(j, rat, puesto, lesiones, nombres, idx=0, nuevo=False):
    L, V = j["local"], j["visita"]

    def bajas(eq):
        nom = nombres.get(eq["id"], eq["nombre"])
        return None if lesiones is None else lesiones.get(nom, [])

    clases = "hoy-card" + (" vivo" if j["estado"] == "in" else "") + (" nuevo" if nuevo else "")
    # --hv / --hl: tono de color de visita y local; el CSS los usa para el brillo y los acentos de cada equipo.
    estilo = f' style="--hv:{_insignia(V)[1]};--hl:{_insignia(L)[1]}' + (f';animation-delay:{idx * 70}ms' if nuevo else "") + '"'
    html = (f'<div class="{clases}"{estilo}>'
            f'<div class="hoy-top">{_pastilla(j)}{_linea_html(j)}</div>'
            f'<div class="hoy-main">{_equipo_html(V, rat, puesto)}{_centro_html(j)}{_equipo_html(L, rat, puesto)}</div>'
            f'{_prob_html(j, rat)}'
            f'<div class="hoy-bajas"><div><b>{_e(V["abrev"] or V["nombre"])} · LESIONADOS</b>{_chips_bajas(bajas(V))}</div>'
            f'<div><b>{_e(L["abrev"] or L["nombre"])} · LESIONADOS</b>{_chips_bajas(bajas(L))}</div></div>'
            f'</div>')
    st.markdown(html, unsafe_allow_html=True)


INTERVALO_S = 30   # cada cuánto se refrescan las tarjetas mientras hay partidos en juego
MIN_ANTES, MIN_DESPUES = 10, 15  # se vigila desde 10 min antes del salto inicial (y hasta 15 min después si ESPN tarda)


def _hay_actividad(juegos) -> bool:
    """¿Hay algún partido en vivo o a punto de empezar? Solo entonces conviene refrescar solo."""
    ahora = pd.Timestamp.now(tz="UTC")
    for j in juegos:
        if j["estado"] == "in":
            return True
        if j["estado"] == "pre" and j["fecha"]:
            mins = (pd.to_datetime(j["fecha"], utc=True) - ahora).total_seconds() / 60
            if -MIN_DESPUES <= mins <= MIN_ANTES:
                return True
    return False


def _cuerpo(fecha, rat, puesto, lesiones, nombres, vigilando):
    """Marcadores y tarjetas. Va dentro de un fragmento: se puede repetir solo, sin recargar el resto de la página.

    Solo vuelve a pedir el marcador; Elo, lesiones y nombres vienen de la ejecución completa anterior.
    """
    try:
        juegos = nba.scoreboard(fecha)
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo leer el calendario de ESPN: {e}")
        return
    if not juegos:
        st.info("No hay partidos programados ese día.")
        return

    vivos = sum(j["estado"] == "in" for j in juegos)
    ahora = pd.Timestamp.now(tz=ZONA).strftime("%H:%M:%S")
    st.caption(f"{len(juegos)} partidos" + (f" · {vivos} en vivo" if vivos else "")
               + f" · actualizado {ahora}"
               + (f" · se refresca solo cada {INTERVALO_S} s" if vigilando else "")
               + " · lesiones y líneas según ESPN, ordenadas por gravedad")
    orden = {"in": 0, "pre": 1, "post": 2}  # en vivo primero, luego por jugar, luego terminados
    vistos = st.session_state.setdefault("nba_hoy_vistos", set())  # la animación de entrada se ve una sola vez
    for idx, j in enumerate(sorted(juegos, key=lambda x: (orden.get(x["estado"], 3), x["fecha"] or ""))):
        _tarjeta(j, rat, puesto, lesiones, nombres, idx, nuevo=j["id"] not in vistos)
        vistos.add(j["id"])

    # Si ya no queda nada en juego, hace falta una ejecución completa para apagar el temporizador del fragmento.
    if vigilando and not _hay_actividad(juegos):
        st.rerun()


def render(liga=None):
    estilos.cargar("hoy")
    st.session_state["nba_hoy_vistos"] = set()  # ejecución completa: las tarjetas vuelven a entrar animadas
    c1, c2 = st.columns([2, 5], vertical_alignment="bottom")
    dia = c1.date_input("Día", value=_hoy_et(), key="nba_hoy_dia", format="DD/MM/YYYY")
    auto = c2.toggle(f"Actualizar solo (cada {INTERVALO_S} s) cuando haya partidos en vivo", value=True,
                     key="nba_hoy_auto")
    fecha = f"{dia:%Y%m%d}"
    if liga is None:
        st.warning("Sin datos de la liga: se muestran los partidos sin Elo.")

    rat, puesto = _elo_y_puesto(liga)
    lesiones = _lesiones_por_equipo()
    nombres = nba.equipos().set_index("id")["Equipo"].to_dict()

    try:
        vigilando = auto and _hay_actividad(nba.scoreboard(fecha))
    except Exception:  # noqa: BLE001
        vigilando = False  # el error real lo muestra _cuerpo
    # run_every se fija al crear el fragmento: por eso se decide aquí, en cada ejecución completa.
    fragmento = st.fragment(run_every=INTERVALO_S if vigilando else None)(_cuerpo)
    fragmento(fecha, rat, puesto, lesiones, nombres, vigilando)


def _a_lineas(local_id, visita_id, total):
    """Callback de «Analizar»: deja elegidos en «Líneas» el local (A), la visita (B), el mercado Total y la línea de ESPN.

    Corre antes de dibujar los widgets, por eso puede fijar sus valores. Las claves son las de ficha_equipos.render().
    """
    ss = st.session_state
    ss["nba_ir_a_lineas"] = True                    # nba_panel lleva a la vista «Líneas», donde está el análisis
    ss["fe_a"], ss["fe_b"] = str(local_id), str(visita_id)
    ss.pop("fe_voz_msg", None)                      # el aviso de la voz ya no describe lo elegido
    ss["fe_grupo_mercado"] = "🏀 Puntos"
    ss["fe_mercado_🏀 Puntos"] = "Total de puntos (over/under)"
    if total:
        t = float(total)
        t = t if t % 1 else t + 0.5                 # la línea siempre termina en .5
        ss[f"fe_l5_total_{local_id}_{visita_id}"] = min(max(t, 0.5), 399.5)


_CSS_PROX = """@import url('https://fonts.googleapis.com/css2?family=Oswald:wght@400;500;600&display=swap');
/* La barra superior fija de Streamlit (invisible) tapaba lo que pasa por debajo al hacer scroll: no dejaba ver la manito ni
   hacer clic en los desplegables. Se vuelve «transparente» al mouse y solo sus botones (menú ⋮) siguen siendo clicables. */
[data-testid="stHeader"]{pointer-events:none !important}
[data-testid="stHeader"] [data-testid="stToolbar"],[data-testid="stHeader"] button,[data-testid="stHeader"] a,
[data-testid="stHeader"] [role="button"]{pointer-events:auto !important}
[data-testid="stExpander"] summary{cursor:pointer !important}
/* Sin marco de enfoque alrededor de toda la pantalla (aparecía al usar el teclado, p. ej. la tecla R). */
html:focus-visible,body:focus-visible,.stApp:focus-visible,[data-testid="stApp"]:focus-visible,[data-testid="stAppViewContainer"]:focus-visible,
[data-testid="stMain"]:focus-visible,[data-testid="stMainBlockContainer"]:focus-visible,[data-testid="stVerticalBlock"]:focus-visible,
section.main:focus-visible,.main:focus-visible,.block-container:focus-visible,[tabindex="-1"]:focus-visible{outline:none !important}
/* Marcos o capas de decoración que cubren toda la pantalla no deben interceptar el mouse (no se veía la manito ni se podía hacer clic). */
.stApp::before,.stApp::after,body::before,body::after,html::before,html::after,
[data-testid="stAppViewContainer"]::before,[data-testid="stAppViewContainer"]::after,
[data-testid="stMain"]::before,[data-testid="stMain"]::after,[data-testid="stDecoration"]{pointer-events:none !important}
/* Barra de scroll siempre visible: la de «overlay» del navegador (transparente) se esconde al acercar el mouse y solo se podía bajar con la rueda. */
html,body,[data-testid="stMain"],[data-testid="stAppViewContainer"],section.main{scrollbar-width:auto !important;scrollbar-color:#6366f1 #e2e8f0 !important}
/* La franja inferior fija de Streamlit (invisible, para el chat) cubre el borde de abajo y tapaba la flecha «bajar» de la barra de scroll;
   igual que la barra superior, se vuelve transparente al mouse. */
[data-testid="stBottom"],[data-testid="stBottomBlockContainer"],[data-testid="stStatusWidget"]{pointer-events:none !important}
[data-testid="stBottom"] button,[data-testid="stBottom"] input,[data-testid="stBottom"] textarea,[data-testid="stBottom"] a,
[data-testid="stBottom"] [role="button"]{pointer-events:auto !important}
::-webkit-scrollbar{width:12px !important;height:12px !important}
::-webkit-scrollbar-track{background:#e2e8f0 !important}
::-webkit-scrollbar-thumb{background:#6366f1 !important;border-radius:8px;border:2px solid #e2e8f0}
::-webkit-scrollbar-thumb:hover{background:#4f46e5 !important}
/* Selector Hoy / Mañana / En vivo / Historial: control segmentado, sin círculos de radio */
.st-key-nba_prox_dia [role="radiogroup"]{display:inline-flex !important;flex-wrap:nowrap !important;gap:4px !important;padding:5px !important;
  background:linear-gradient(180deg,#e6eaf3,#eef1f7) !important;border:1px solid #d5dcea !important;border-radius:16px !important;
  box-shadow:inset 0 1px 3px rgba(15,23,42,.08),0 1px 0 #fff !important}
.st-key-nba_prox_dia label{position:relative;margin:0 !important;padding:9px 22px !important;border-radius:12px !important;cursor:pointer;
  background:transparent !important;border:1px solid transparent !important;box-shadow:none !important;
  transition:background .2s,color .2s,box-shadow .2s,transform .2s}
.st-key-nba_prox_dia label > div:not([data-testid="stMarkdownContainer"]):not(:has([data-testid="stMarkdownContainer"])){display:none !important}
.st-key-nba_prox_dia label [data-testid="stMarkdownContainer"]{margin:0 !important}
.st-key-nba_prox_dia label p{margin:0 !important;font-size:.86rem !important;font-weight:600 !important;letter-spacing:.015em;color:#64748b !important;
  display:flex;align-items:center;white-space:nowrap;transition:color .2s}
.st-key-nba_prox_dia label:hover{background:rgba(255,255,255,.85) !important}
.st-key-nba_prox_dia label:hover p{color:#312e81 !important}
.st-key-nba_prox_dia label:has(input:checked){background:linear-gradient(135deg,#4f46e5,#4338ca) !important;border-color:#4338ca !important;
  box-shadow:0 2px 4px rgba(67,56,202,.25),0 10px 20px -8px rgba(67,56,202,.7),inset 0 1px 0 rgba(255,255,255,.22) !important;transform:none}
.st-key-nba_prox_dia label:has(input:checked) p{color:#fff !important;font-weight:700 !important}
.st-key-nba_prox_dia label:nth-child(3) p::before{content:"";flex:none;width:7px;height:7px;margin-right:8px;border-radius:50%;background:#ef4444;
  box-shadow:0 0 0 0 rgba(239,68,68,.55);animation:px-vivo 1.8s infinite}
@keyframes px-vivo{0%{box-shadow:0 0 0 0 rgba(239,68,68,.55)}70%{box-shadow:0 0 0 7px rgba(239,68,68,0)}100%{box-shadow:0 0 0 0 rgba(239,68,68,0)}}
@media (max-width:560px){.st-key-nba_prox_dia [role="radiogroup"]{max-width:100%;overflow-x:auto}.st-key-nba_prox_dia label{padding:8px 14px !important}}
.st-key-nba_prox_panel{background:#f1f5f9;border:1px solid #e2e8f0;border-radius:18px;padding:18px 18px 12px;
  box-shadow:0 8px 24px -12px rgba(15,23,42,.18)}
[class*="st-key-nba_prox_fila_"]{box-sizing:border-box;display:flex;flex-direction:column;justify-content:center;gap:0 !important;
  height:auto !important;min-height:68px;overflow:visible;background:#fff;border:1px solid #e2e8f0;border-left:4px solid #6366f1;
  border-radius:18px;padding:16px 22px !important;box-shadow:0 1px 2px rgba(15,23,42,.04),0 12px 28px -16px rgba(15,23,42,.28);
  transition:box-shadow .25s,transform .25s,border-color .25s}
[class*="st-key-nba_prox_fila_"] > div,[class*="st-key-nba_prox_fila_"] [data-testid="stElementContainer"]{height:auto !important;min-height:0}
[class*="st-key-nba_prox_fila_"]:hover{border-color:#a5b4fc !important;
  box-shadow:0 0 0 3px rgba(99,102,241,.10),0 2px 4px rgba(15,23,42,.06),0 22px 40px -18px rgba(67,56,202,.45) !important}
[class*="st-key-nba_prox_fila_"] [data-testid="stHorizontalBlock"]{gap:.5rem;align-items:center}
[class*="st-key-nba_prox_fila_"] [data-testid="stMarkdownContainer"] p{margin:0}
[class*="st-key-nba_prox_fila_"] [data-testid="stMarkdownContainer"],[class*="st-key-nba_prox_fila_"] [data-testid="stMarkdown"]{margin:0 !important;padding:0 !important}
[class*="st-key-nba_prox_fila_"] [data-testid="stElementContainer"],[class*="st-key-nba_prox_fila_"] [data-testid="stHorizontalBlock"]{margin:0 !important}
[class*="st-key-nba_prox_fila_"] [data-testid="stVerticalBlock"]{gap:0 !important}
[class*="st-key-nba_prox_fila_"] button{min-height:1.9rem !important;padding:0 .5rem !important;font-size:.78rem !important;
  border-radius:9px !important;box-shadow:none !important}
.px{display:flex;align-items:center;gap:14px;min-height:58px;color:#1e1b4b}
.px-hora{flex:none;text-align:center;padding:7px 13px;margin-right:auto;border-radius:12px;background:linear-gradient(180deg,#f5f7ff,#e8ecff);
  border:1px solid #dde3ff;color:#3730a3;font-weight:800;font-size:.9rem;letter-spacing:.02em;font-variant-numeric:tabular-nums;
  box-shadow:0 1px 2px rgba(67,56,202,.10)}
.px-eq{display:flex;align-items:center;gap:12px;flex:none;min-width:0}
.px-lg,.px-ab{flex:none;width:52px;height:52px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  box-shadow:0 0 0 1px rgba(15,23,42,.06),0 6px 14px -6px rgba(15,23,42,.30)}
.px-lg{background:radial-gradient(circle at 30% 25%,#fff,#f1f4f9)}
.px-lg img{width:34px !important;height:34px !important;object-fit:contain;border-radius:0 !important;margin:0 !important}
.px-ab{background:#e0e7ff;font-size:.68rem;font-weight:800;color:#3730a3}
.px-eq span{display:flex;flex-direction:column;line-height:1.2;min-width:0}
.px-eq b{font-size:1.08rem;font-weight:800;letter-spacing:.03em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.px-eq small{font-size:.6rem;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:#7c8798}
.px-eq.loc b{color:#312e81}
.px.pm{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:22px;min-height:72px}
.px.pm .px-eq{gap:14px}
.px.pm .px-eq.loc{justify-self:end;flex-direction:row-reverse;text-align:right}
.px.pm .px-eq.vis{justify-self:start}
.px.pm .px-eq.loc span{align-items:flex-end}
.px.pm .px-lg,.px.pm .px-ab{width:60px;height:60px}
.px.pm .px-lg img{width:40px !important;height:40px !important}
.px.pm .px-eq b{font-size:1.2rem}
.px.pm .px-eq.vis b{color:#312e81}
.px-cen{display:flex;flex-direction:column;align-items:center;gap:6px}
/* fila de partido desplegable: el enfrentamiento es el botón; el pronóstico y el análisis se abren debajo */
.gm>summary{position:relative;display:block;list-style:none;cursor:pointer;user-select:none;padding:0 46px;border-radius:14px;transition:background .15s}
.gm>summary::-webkit-details-marker{display:none}
.gm>summary:focus-visible{outline:2px solid #6366f1;outline-offset:4px}
.gm .px-lg,.gm .px-ab{transition:transform .3s cubic-bezier(.2,.8,.2,1),box-shadow .3s}
.gm>summary:hover .px-lg,.gm>summary:hover .px-ab{transform:scale(1.08);box-shadow:0 8px 20px -8px rgba(67,56,202,.45)}
.gm .px-cq{transition:transform .25s,box-shadow .25s}
.gm>summary:hover .px-cq{transform:translateY(-2px);box-shadow:0 3px 6px rgba(67,56,202,.28),0 14px 26px -10px rgba(67,56,202,.75)}
.gm .px-hora{transition:background .2s,border-color .2s}
.gm>summary:hover .px-hora{background:linear-gradient(180deg,#eef0ff,#dfe5ff);border-color:#c7d2fe}
.gm>summary:hover::after{background:#6366f1 url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='%23ffffff' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M6 9l6 6 6-6'/%3E%3C/svg%3E") center/14px no-repeat;
  border-color:#6366f1;box-shadow:0 6px 14px -4px rgba(99,102,241,.6)}
.gm>summary::after{content:"";position:absolute;right:6px;top:50%;width:30px;height:30px;margin-top:-15px;border-radius:50%;
  background:#fff url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='%236366f1' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M6 9l6 6 6-6'/%3E%3C/svg%3E") center/14px no-repeat;
  border:1px solid #dbe3f5;box-shadow:0 1px 3px rgba(49,46,129,.12);transition:transform .2s,background-color .2s,box-shadow .2s,border-color .2s}
.gm[open]>summary::after{transform:rotate(180deg)}
.gm[open]>summary{margin-bottom:10px;padding-bottom:10px;border-bottom:1px dashed #dbe3f0;border-radius:14px 14px 0 0}
@media (max-width:560px){.gm>summary{padding:0 36px}.gm>summary::after{right:0;width:26px;height:26px;margin-top:-13px}}
.px-cu{flex:none;display:flex;align-items:center}
.px.pm .px-eq.loc .px-cu{margin-right:14px}
.px.pm .px-eq.vis .px-cu{margin-left:14px}
.px-cq{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;min-width:68px;padding:8px 14px 9px;
  border-radius:16px;background:linear-gradient(135deg,#4f46e5,#4338ca);border:1px solid #4338ca;line-height:1;
  box-shadow:0 2px 4px rgba(67,56,202,.25),0 10px 22px -10px rgba(67,56,202,.65)}
.px-cq small{margin:0;font-size:.54rem;font-weight:700;letter-spacing:.2em;text-transform:uppercase;color:#c7d2fe;padding-left:.2em}
.px-cq strong{font-size:1.18rem;font-weight:800;letter-spacing:.01em;color:#fff;font-variant-numeric:tabular-nums}
@media (max-width:560px){.px.pm{gap:8px}.px.pm .px-eq{gap:8px}.px-cu{margin:0 !important}.px-cq{min-width:0;padding:6px 9px;border-radius:12px}.px-cq small{display:none}.px-cq strong{font-size:.95rem}}
.px.pm .px-at{margin:0}
.px.pm .px-hora{margin:0;padding:3px 12px;font-size:.76rem;border-radius:99px}
.px-at{flex:none;margin:0 6px;padding:2px 9px;border-radius:99px;border:1px solid #e2e8f0;background:rgba(255,255,255,.85);
  color:#94a3b8;font-weight:700;font-size:.66rem;letter-spacing:.12em;text-transform:uppercase}
.px-lin{flex:none;margin-left:auto;display:flex;flex-wrap:wrap;justify-content:flex-end;align-items:stretch;gap:8px;max-width:560px;
  padding-left:18px;border-left:1px solid #e2e8f0;text-align:left;font-size:.74rem;line-height:1.3;color:#4b5563}
.px-lin > span:not(.px-k){flex-basis:100%;text-align:right;font-size:.72rem;color:#4b5563}
.px-lin > span:not(.px-k) b{color:#111827}.px-lin > span:not(.px-k) em{font-style:normal;color:#6b7280}
.px-k{display:flex;flex-direction:column;gap:2px;min-width:118px;padding:8px 12px 9px;border-radius:12px;background:#f8fafc;
  border:1px solid #e2e8f0;border-left:3px solid #94a3b8;line-height:1.25}
.px-k.alta{border-left-color:#22c55e;background:#f4fdf8}.px-k.media{border-left-color:#f59e0b;background:#fffbeb}
.px-k.baja{border-left-color:#ef4444;background:#fef6f6}.px-k.gan{border-left-color:#6366f1;background:#f5f6ff}
.px-k.alerta{border-left-color:#ef4444;background:#fef2f2}
.px-k small{font-size:.54rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:#64748b}
.px-k b{font-size:1rem;font-weight:800;color:#0f172a;white-space:nowrap;font-variant-numeric:tabular-nums}
.px-k b.px-mas{color:#047857}.px-k b.px-menos{color:#b91c1c}
.px-k b.gb{display:flex;gap:12px;font-size:.92rem}.px-k b.gb u{text-decoration:none;color:#4338ca}
.px-k em{font-style:normal;font-size:.64rem;color:#64748b;white-space:nowrap}
.px-k em strong{color:#334155;font-weight:800}
.pr{margin-top:12px;padding:12px 0 2px;border-top:1px dashed #dbe2ee}
.pr-marc{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:14px}
.pr-eq{display:flex;align-items:baseline;gap:10px;color:#64748b}
.pr-eq.der{justify-content:flex-end}
.pr-eq b{font-size:.78rem;letter-spacing:.06em}
.pr-sg{display:flex;flex-direction:column;align-items:flex-start;gap:3px}
.pr-eq.der .pr-sg{align-items:flex-end}
.pr-ml{display:inline-flex;align-items:stretch;border-radius:99px;overflow:hidden;background:#fff;border:1px solid #c7d2fe;box-shadow:0 1px 3px rgba(67,56,202,.14);line-height:1;white-space:nowrap}
.pr-ml small{display:flex;align-items:center;padding:5px 8px 5px 11px;font-size:.58rem;font-weight:700;letter-spacing:.16em;text-transform:uppercase;color:#6366f1;background:#eef2ff}
.pr-ml strong{display:flex;align-items:center;padding:5px 12px 5px 9px;font-size:.92rem;font-weight:800;letter-spacing:.01em;color:#312e81;font-variant-numeric:tabular-nums}
.pr-eq.gana .pr-ml{border-color:#4338ca;box-shadow:0 2px 6px rgba(67,56,202,.28)}
.pr-eq.gana .pr-ml small{background:#4338ca;color:#e0e7ff}
.pr-pts{font-size:1.7rem;font-weight:800;line-height:1;color:#64748b;font-variant-numeric:tabular-nums}
.pr-eq.gana,.pr-eq.gana b,.pr-eq.gana .pr-pts{color:#312e81}
.pr-mid{text-align:center;font-size:.68rem;letter-spacing:.05em;text-transform:uppercase;color:#64748b;line-height:1.35}
.pr-mid strong{display:block;font-size:.84rem;letter-spacing:0;text-transform:none;color:#111827}
.pr-bar{display:flex;height:6px;margin:9px 0 8px;border-radius:99px;overflow:hidden;background:#e2e8f0}
.pr-bar i{display:block;height:100%;background:linear-gradient(90deg,#6366f1,#818cf8)}
.pr-bar i.v{background:#94a3b8}
.pr-chips{display:flex;flex-wrap:wrap;gap:6px}
.pr-chip{padding:3px 10px;border-radius:99px;font-size:.7rem;font-weight:600;background:#f1f5f9;color:#334155;border:1px solid #e2e8f0}
.pr-chip.ok{background:#ecfdf5;color:#047857;border-color:#a7f3d0}
.pr-chip.no{background:#fef2f2;color:#b91c1c;border-color:#fecaca}
.pr-chip.med{background:#fffbeb;color:#b45309;border-color:#fde68a}
.pr-bajas{margin-top:8px;padding-bottom:2px;font-size:.7rem;line-height:1.5;color:#64748b}
.pr-bajas b{color:#334155}
.pr-bajas em{font-style:normal;color:#94a3b8}
.pr-bajas img.pr-esc{display:inline-block !important;width:16px !important;height:16px !important;min-width:0 !important;max-width:16px !important;max-height:16px !important;margin:0 4px 0 0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain;vertical-align:-3px}
.pr-bj{display:inline-block;margin-right:2px;padding:0 6px;border-radius:6px;font-size:.62rem;font-weight:800;letter-spacing:.03em}
.pr-bj.out{background:#fee2e2;color:#b91c1c}
.pr-bj.dtd{background:#fef3c7;color:#b45309}
.pk{margin-top:12px;padding-top:10px;border-top:1px dashed #dbe2ee}
.pk-cols{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media (max-width:900px){.pk-cols{grid-template-columns:1fr}}
.pk-tit{font-size:.66rem;font-weight:800;letter-spacing:.07em;text-transform:uppercase;color:#475569;margin-bottom:6px}
.pk-lista{display:flex;flex-direction:column;gap:5px}
.pk-it{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:5px 10px;border-radius:10px;font-size:.74rem;
  background:#f8fafc;border:1px solid #e2e8f0;color:#334155}
.pk-it b{color:#111827}
.pk-it .pk-p{flex:none;font-weight:800;font-variant-numeric:tabular-nums}
.pk-it .pk-rc{flex:none;display:flex;flex-direction:column;align-items:center;gap:4px}
.pk-it .pk-cu{display:inline-flex;align-items:baseline;gap:4px;padding:2px 9px 3px;border-radius:99px;background:linear-gradient(135deg,#4f46e5,#4338ca);color:#fff;font-size:.58rem;font-weight:700;letter-spacing:.04em;text-transform:uppercase;line-height:1.3;white-space:nowrap;box-shadow:0 4px 8px -5px rgba(67,56,202,.7)}
.pk-it .pk-cu b{color:#fff;font-size:.74rem;letter-spacing:0;font-variant-numeric:tabular-nums}
.pk-it .pk-cu.est{background:#e2e8f0;color:#64748b;box-shadow:none}.pk-it .pk-cu.est b{color:#334155}
.pk-it.alto{background:#ecfdf5;border-color:#a7f3d0}.pk-it.alto .pk-p{color:#047857}
.pk-it.med{background:#fffbeb;border-color:#fde68a}.pk-it.med .pk-p{color:#b45309}
.pk-it.riesgo{background:#fef2f2;border-color:#fecaca}.pk-it.riesgo .pk-p{color:#b91c1c}
.pk-it em{font-style:normal;color:#64748b;font-size:.68rem}
.pk-as{display:block;margin-top:3px;font-size:.68rem;line-height:1.4;color:#334155}
.esc-b{padding:8px 4px;font-size:.74rem;line-height:1.5;color:#334155}
.esc-b h5{margin:8px 0 2px;font-size:.68rem;letter-spacing:.05em;text-transform:uppercase;color:#475569}
.esc-b ul{margin:0;padding-left:18px}
.esc-g{display:grid;grid-template-columns:repeat(auto-fit,minmax(92px,1fr));gap:6px}
.esc-g div{background:#fff7ed;border:1px solid #fed7aa;border-radius:10px;padding:6px 8px;text-align:center}
.esc-g b{display:block;font-size:1rem;color:#9a3412}.esc-g span{font-size:.64rem;color:#7c2d12}
.esc-n{margin-top:8px;font-size:.66rem;color:#64748b}
.pk-ana{display:block;margin-top:5px}
.pk-ana>summary{cursor:pointer;font-size:.7rem;font-weight:700;color:#4338ca;list-style:none}
.pk-ana>summary::-webkit-details-marker{display:none}
.pk-ana .an{margin-top:5px;padding:8px 10px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;font-size:.7rem;line-height:1.5;color:#334155}
.pk-ana .an h5{margin:6px 0 2px;font-size:.68rem;letter-spacing:.05em;text-transform:uppercase;color:#475569}
.pk-ana .an h5:first-child{margin-top:0}
.pk-ana .an ul{margin:0;padding-left:16px}
.pk-ana .an li.no{color:#92400e}
.pk-ana .gr{display:inline-block;padding:0 7px;border-radius:999px;font-weight:800;font-size:.66rem;margin-left:4px}
.pk-ana .gr.Fuerte{background:#d1fae5;color:#065f46}.pk-ana .gr.Medio{background:#fef3c7;color:#92400e}.pk-ana .gr.Arriesgado{background:#fee2e2;color:#991b1b}
.pk-ana .cu{margin-top:6px;padding:6px 8px;border-radius:8px;background:#eef2ff;color:#312e81}
.pk-as.ok{color:#047857}.pk-as.reservas{color:#92400e}.pk-as.poco{color:#b91c1c;font-weight:600}
.pk-nota{margin-top:6px;font-size:.7rem;line-height:1.45;color:#92400e;background:#fffbeb;border:1px solid #fde68a;border-radius:10px;padding:5px 10px}
.pk-nota b{color:#78350f}
.pk-vacio{font-size:.7rem;color:#94a3b8}
.hx-g{margin-top:10px;padding:10px 12px;border:1px solid #e2e8f0;border-radius:14px;background:#fff}
.hx-h{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.hx-f{font-size:.72rem;font-weight:800;letter-spacing:.05em;text-transform:uppercase;color:#475569}
.hx-f small{display:block;font-weight:600;letter-spacing:0;text-transform:none;color:#94a3b8;font-size:.66rem}
.hx-m{display:grid;grid-template-columns:1fr 22px 1fr;align-items:center;justify-items:center;width:100%;max-width:340px;margin:0 auto}
.hx-m>.hx-e:first-child{justify-self:end}.hx-m>.hx-e:last-child{justify-self:start}
.hx-e{display:flex;align-items:center;gap:7px;font-size:.8rem;color:#475569;font-weight:700}
.hx-e b{font-size:1.15rem;font-variant-numeric:tabular-nums;color:#64748b}
.hx-e.gana b,.hx-e.gana{color:#111827}
.hx-lg{flex:none;width:34px;height:34px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  background:radial-gradient(circle at 30% 25%,#fff,#f1f4f9);border:1px solid #e2e8f0;font-size:.62rem;font-weight:800;color:#475569}
.hx-lg img{width:24px !important;height:24px !important;object-fit:contain;margin:0 !important;border-radius:0 !important}
.hx-sc{margin-bottom:10px;border-radius:14px;border:1px solid #0f172a;overflow:hidden;box-shadow:0 2px 8px rgba(15,23,42,.18)}
.hx-sr{display:grid;grid-template-columns:116px 1fr 168px;align-items:center;gap:10px;padding:10px 14px}
.hx-sr>.hx-ch{justify-self:end}
.hx-et{font-size:.62rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase}
.hx-sr.res{background:linear-gradient(135deg,#0f172a,#1e293b);color:#fff}
.hx-sr.res .hx-et{color:#94a3b8}
.hx-sr.res .hx-e,.hx-sr.res .hx-e b{color:#fff}
.hx-sr.res .hx-e:not(.gana),.hx-sr.res .hx-e:not(.gana) b{color:#cbd5e1}
.hx-sr.res .hx-g{margin-top:22px !important;padding:14px 16px !important;border:1.5px solid #cbd5e1 !important;box-shadow:0 2px 10px rgba(15,23,42,.08)}
.hx-g .hx-h{padding-bottom:10px;margin-bottom:12px;border-bottom:1.5px solid #e2e8f0}
.hx-g .hx-v{padding:2px 0 14px;margin-bottom:14px;border-bottom:1.5px solid #e2e8f0}
.hx-g .pk-cols>div{padding:10px 12px 12px;border:1px solid #cbd5e1;border-radius:14px;background:#fbfcfe}
.hx-g .pk-tit.hx-t,.hx-g .pk-cols>div>.pk-tit{padding-bottom:8px;margin-bottom:10px;border-bottom:1px solid #e2e8f0}
.hx-v{gap:10px !important}
.hx-vc{flex:1 1 190px;display:flex;align-items:center;gap:12px;padding:10px 14px;border-radius:14px;border:1.5px solid;border-left-width:5px}
.hx-vc.ok{background:#ecfdf5;border-color:#34d399}.hx-vc.no{background:#fef2f2;border-color:#f87171}.hx-vc.med{background:#fffbeb;border-color:#fbbf24}
.hx-vi{flex:none;width:34px;height:34px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:1.15rem;font-weight:900;color:#fff}
.hx-vc.ok .hx-vi{background:#059669}.hx-vc.no .hx-vi{background:#dc2626}.hx-vc.med .hx-vi{background:#d97706}
.hx-vt{display:flex;flex-direction:column;line-height:1.25;min-width:0}
.hx-vt small{font-size:.64rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase;color:#64748b}
.hx-vt b{font-size:1.08rem;font-weight:800;color:#0f172a;display:flex;align-items:center;gap:7px}
.hx-vt em{font-style:normal;font-size:.76rem;font-weight:700}
.hx-vc.ok .hx-vt em{color:#047857}.hx-vc.no .hx-vt em{color:#b91c1c}.hx-vc.med .hx-vt em{color:#b45309}
.hx-ex{display:flex;flex-direction:column;align-items:flex-end;line-height:1.2;padding:6px 14px;border-radius:12px;border:1.5px solid}
.hx-ex small{font-size:.6rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase;opacity:.85}
.hx-ex b{font-size:1rem;font-weight:800}
.hx-ex.no{background:#fef2f2;border-color:#f87171;color:#b91c1c}.hx-ex.ok{background:#ecfdf5;border-color:#34d399;color:#047857}
.hx-sep{color:#475569}
.hx-sr.res .pr-chip{background:rgba(255,255,255,.1);color:#e2e8f0;border-color:rgba(255,255,255,.2)}
.hx-sr.sim{background:#eef2ff;border-bottom:2px dashed #a5b4fc}
.hx-sr.sim .hx-et{color:#4f46e5}
.hx-sr.sim .hx-e,.hx-sr.sim .hx-e b{color:#4338ca;font-weight:600}
.hx-sr.sim .hx-e b{font-style:italic}
.hx-sr.sim .hx-sep{color:#a5b4fc}
.hx-sc,.hx-sc .hx-e,.hx-sc .hx-et{font-family:'Oswald','Bebas Neue','Barlow Condensed','Roboto Condensed','Arial Narrow',sans-serif !important}
.hx-sc .hx-e{letter-spacing:.04em}
.hx-sr .hx-e b{font-size:1.45rem;font-weight:600;letter-spacing:.02em;min-width:3.4ch;text-align:center}
.hx-sr .hx-e{min-width:0}
.hx-m>.hx-e{width:100%}
.hx-m>.hx-e:first-child{justify-content:flex-end}.hx-m>.hx-e:last-child{justify-content:flex-start}
.hx-sr .pr-chip{font-size:.68rem;white-space:nowrap}
@media (max-width:700px){.hx-sr{grid-template-columns:1fr;justify-items:center;gap:6px}.hx-sr>.hx-ch{justify-self:center}.hx-et{justify-self:start}}
.pk-tit.hx-t{display:flex !important;flex-direction:row !important;align-items:center;gap:7px}
.pk-tit.hx-t .hx-lg{width:28px !important;height:28px !important;font-size:.52rem}
.pk-fc{flex:none;position:relative;width:30px;height:30px;border-radius:50%;overflow:hidden;background:#e2e8f0;border:1px solid #cbd5e1;
  display:flex;align-items:center;justify-content:center;font-size:.55rem;font-weight:800;color:#64748b}
.pk-it .pk-q{display:flex !important;flex-direction:row !important;align-items:center;gap:8px;min-width:0}
.hx-sep{color:#cbd5e1;font-weight:700}
.hx-v{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}
.hx-v .pr-chip{font-size:.7rem}
.hx-r{margin-left:auto;font-size:.7rem;font-weight:700;color:#64748b}
.pk-it.hit{background:#ecfdf5;border-color:#86efac}
.pk-it.fail{background:#fef2f2;border-color:#fca5a5}
.pk-it.dnp{background:#f1f5f9;border-color:#e2e8f0;opacity:.75}
.pk-it .pk-r{flex:none;display:flex;align-items:center;gap:8px}
.pk-it .pk-m{font-weight:800;font-size:.68rem;white-space:nowrap}
.pk-it.hit .pk-m{color:#047857}.pk-it.fail .pk-m{color:#b91c1c}.pk-it.dnp .pk-m{color:#64748b}
.pk-it.hit .pk-p,.pk-it.fail .pk-p,.pk-it.dnp .pk-p{color:#64748b;font-weight:700}
.pk-nota.pal{margin-top:10px;color:#991b1b;background:#fef2f2;border-color:#fecaca}
.sp{margin-top:6px;border:1px solid #fecaca;border-radius:10px;background:#fff;padding:6px 10px}
.sp summary{cursor:pointer;font-size:.74rem;font-weight:800;color:#991b1b}
.sp-n{margin:8px 0 10px;font-size:.74rem;line-height:1.55;color:#334155}
.sp-n b{color:#0f172a}
.sp-f{margin-top:10px;font-size:.66rem;line-height:1.45;color:#64748b}
.sp-t{width:100%;border-collapse:collapse;font-size:.7rem;font-variant-numeric:tabular-nums}
.sp-t th{font-size:.6rem;font-weight:800;letter-spacing:.05em;text-transform:uppercase;color:#64748b;text-align:center;padding:2px 4px}
.sp-t td{text-align:center;padding:3px 4px;border-top:1px solid #eef2f7;color:#334155}
.sp-t td.n{text-align:left;font-weight:700;color:#0f172a;white-space:nowrap}
.sp-t .ok{color:#047857;font-weight:700}.sp-t .mal{color:#b91c1c;font-weight:700}
.pk-nota.cor{color:#1e3a8a;background:#eff6ff;border-color:#bfdbfe}
.pk-it .pk-cor{margin-left:4px;font-size:.7rem}
/* Contexto del partido: panel gris azulado + tarjetas blancas con borde y sombra, así cada bloque se distingue del fondo y de los demás */
.cx{margin-top:14px;padding:12px 14px 14px;border-radius:16px;background:#eaeff6;border:1px solid #d3dbe8}
.cx-tit{display:flex;align-items:center;gap:6px;font-size:.7rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#1e293b;margin-bottom:10px}
.cx-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:stretch}
@media (max-width:1100px){.cx-grid{grid-template-columns:repeat(auto-fit,minmax(250px,1fr))}}
.cx-b{padding:11px 14px 12px;border-radius:12px;background:#fff;border:1px solid #cbd5e1;border-top:3px solid #6366f1;
  box-shadow:0 1px 2px rgba(15,23,42,.06),0 6px 14px -8px rgba(15,23,42,.22);font-size:.74rem;line-height:1.55;color:#334155}
.cx-b.ancho{grid-column:1 / -1}
.plg{border:1px solid #cbd5e1;border-radius:14px;background:#fff;overflow:hidden;margin-top:10px}
.cxp>.plg:first-child{margin-top:0}
.plg>summary{display:flex;align-items:center;justify-content:space-between;gap:10px;cursor:pointer;list-style:none;user-select:none;padding:11px 16px;font-size:.72rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#1e293b;background:linear-gradient(180deg,#fff,#f3f6fb);transition:background .15s}
.plg>summary:hover{background:#eef2ff;color:#3730a3}
.plg>summary::-webkit-details-marker{display:none}
.plg>summary::after{content:"";flex:none;width:7px;height:7px;margin:-3px 4px 0 0;border-right:2px solid #6366f1;border-bottom:2px solid #6366f1;transform:rotate(45deg);transition:transform .2s}
.plg[open]>summary{border-bottom:1px solid #e2e8f0;color:#3730a3}
.plg[open]>summary::after{transform:rotate(-135deg);margin-top:3px}
.plg>.cx-b{margin:0;border:0;border-radius:0}
.plg>.cx-grid{padding:12px;background:#eaeff6}
.plg.sim{margin-top:12px}
.plg.sim>.sj-body{padding:14px}
.cxp>.plg.sim{margin-top:10px}
.plg.pks>.pk{padding:14px}
.cxp>.plg.pks{margin-top:10px}
.cx-h{font-size:.66rem;font-weight:800;letter-spacing:.07em;text-transform:uppercase;color:#3730a3;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid #e2e8f0}
.cx-b b{color:#0f172a}
.cx-b em{font-style:normal;color:#64748b}
.cx-f{display:flex;flex-wrap:wrap;align-items:center;gap:5px 6px;margin:3px 0}
.cx-pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:.66rem;font-weight:700;background:#eef2f7;color:#334155;border:1px solid #cbd5e1}
.cx-pill.mal{background:#fee2e2;color:#991b1b;border-color:#fca5a5}
.cx-pill.bien{background:#dcfce7;color:#166534;border-color:#86efac}
/* Cara a cara */
.h2 .h2-sub{margin-left:6px;font-size:.58rem;font-weight:700;letter-spacing:.04em;text-transform:none;color:#94a3b8}
.h2-marc{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:8px;margin:4px 0 10px}
.h2-eq{display:flex;flex-direction:column;align-items:center;gap:3px;font-size:.7rem;font-weight:800;letter-spacing:.06em;color:#475569}
.h2-num{display:flex;align-items:center;gap:10px}
.h2-num b{font-size:2.1rem;font-weight:800;line-height:1;letter-spacing:-.03em}
.h2-num b.l{color:#4f46e5}.h2-num b.v{color:#64748b}
.h2-num i{font-style:normal;color:#cbd5e1;font-size:1.1rem}
.cx-b .h2-lg{display:inline-flex !important;flex:none !important;align-items:center;justify-content:center;overflow:hidden !important;position:relative}
.cx-b .h2-lg.s{width:20px !important;height:20px !important;min-width:20px !important}
.cx-b .h2-lg.g{width:30px !important;height:30px !important;min-width:30px !important}
.cx-b .h2-lg img{display:block !important;width:100% !important;height:100% !important;max-width:100% !important;max-height:100% !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain !important;position:static !important;transform:none !important;filter:none}
.cx-b .h2-sin{border-radius:50%;background:#eef2f7;color:#64748b;font-size:.46rem;font-weight:800}
.cx-b .h2-lg.g.h2-sin{font-size:.58rem}
.h2-bar{display:flex;height:6px;border-radius:99px;overflow:hidden;background:#e2e8f0;margin-bottom:9px}
.h2-bar i{display:block}.h2-bar .l{background:#6366f1}.h2-bar .v{background:#94a3b8}
.h2-chips{display:flex;flex-wrap:wrap;gap:4px 6px;margin-bottom:4px}
.h2-chips span{padding:2px 9px;border-radius:99px;font-size:.62rem;font-weight:600;background:#f1f5f9;color:#64748b}
.h2-chips span b{color:#334155}
.h2-temp{display:flex;align-items:center;gap:8px;margin:10px 0 3px;font-size:.58rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase;color:#94a3b8}
.h2-temp::after{content:"";flex:1;height:1px;background:#e2e8f0}
.h2-fila{display:grid;grid-template-columns:2.6rem minmax(0,1fr) 2.2rem;align-items:center;gap:8px;padding:6px 0 6px 9px;border-top:1px solid #eef2f7;border-left:3px solid #cbd5e1}
.h2-fila.l{border-left-color:#6366f1}.h2-fila.v{border-left-color:#94a3b8}
.h2-fecha{font-size:.68rem;font-weight:700;color:#475569;white-space:nowrap}
.h2-m{display:flex;align-items:center;justify-content:center;gap:7px;min-width:0;font-variant-numeric:tabular-nums}
.h2-m>i{font-style:normal;color:#cbd5e1}
.h2-lado{display:flex;align-items:center;gap:5px;min-width:0}
.h2-lado.izq{justify-content:flex-end}.h2-lado.der{justify-content:flex-start}
.h2-lado em{font-style:normal;font-size:.64rem;font-weight:700;letter-spacing:.04em;color:#94a3b8}
.h2-lado b{min-width:1.7rem;font-size:.95rem;font-weight:800;color:#94a3b8}
.h2-lado.izq b{text-align:right}.h2-lado.der b{text-align:left}
.h2-lado.g b{color:#0f172a}.h2-lado.g em{color:#334155}
.h2-lado.p .h2-lg{opacity:.5}
.h2-tot{font-size:.7rem;font-weight:700;color:#64748b;text-align:right;line-height:1.1}
.h2-tot small{display:block;font-size:.5rem;font-weight:600;color:#94a3b8}
/* Descanso y viaje */
.fv-eq{padding:9px 10px 10px;margin-bottom:8px;border-radius:11px;background:#f8fafc;border:1px solid #e8edf4}
.fv-id{display:flex;align-items:center;gap:7px;font-size:.74rem;font-weight:800;letter-spacing:.05em;color:#0f172a}
.fv-aj{margin-left:auto;padding:1px 9px;border-radius:99px;font-size:.58rem;font-weight:700;letter-spacing:.02em;background:#fef3c7;color:#92400e}
.fv-met{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin-top:8px}
.fv-m{padding:6px 4px 5px;border-radius:9px;background:#fff;border:1px solid #eaeff5;text-align:center;line-height:1.15}
.fv-m b{display:block;font-size:.8rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums}
.fv-m small{display:block;margin-top:3px;font-size:.5rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#94a3b8}
.fv-m.bien{background:#f6fef9;border-color:#bbf7d0}.fv-m.bien b{color:#15803d}
.fv-m.mal{background:#fffafa;border-color:#fecaca}.fv-m.mal b{color:#b91c1c}
.fv-m.med{background:#fffdf5;border-color:#fde68a}.fv-m.med b{color:#b45309}
.fv-tags{display:flex;flex-wrap:wrap;gap:4px;margin-top:7px}
.fv-nd{margin-top:6px}
.fv-lec{display:flex;align-items:center;gap:10px;padding:9px 11px;border-radius:11px;background:#f5f7ff;border:1px solid #e3e8fb;font-size:.7rem;line-height:1.5;color:#475569}
.fv-lec b{color:#1e293b}
.fv-bal{font-size:1rem;line-height:1}
.fv-ref{margin-top:8px;display:grid;gap:4px;font-size:.66rem;color:#334155}
.fv-rf{padding:4px 8px;border-radius:10px;background:#f1f5f9;border:1px solid #cbd5e1}
.fv-rf .cx-pill{font-size:.6rem;padding:1px 8px}
.fv-rf.on{background:#fff7ed;border-color:#fdba74}
.fv-rf-a{display:flex;align-items:center;gap:6px;flex-wrap:nowrap;white-space:nowrap}
.fv-rf-a>span:nth-child(2){min-width:0;overflow:hidden;text-overflow:ellipsis;color:#334155;font-weight:600}
.fv-rf-q{display:flex;gap:4px;margin:0 0 0 auto;flex:none}
.fv-q{display:inline-flex;align-items:center;gap:4px;padding:1px 8px 1px 4px;border-radius:99px;background:#fff;border:1px solid #fdba74;font-size:.64rem;font-weight:800;letter-spacing:.04em;color:#0f172a}
.fv-q em{font-style:normal;font-weight:700;letter-spacing:0;color:#b45309}
.fv-q.no{padding:1px 8px;font-weight:700;letter-spacing:0;color:#475569;background:#e2e8f0;border:1px solid #cbd5e1}
.fv-ref-t{font-size:.56rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#64748b}
.fv-ref-n{margin-top:2px;padding-top:6px;border-top:1px dashed #cbd5e1;color:#64748b}
.dl-cab{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:8px;margin:2px 0 8px;font-size:.7rem;font-weight:800;letter-spacing:.06em;color:#475569}
.dl-cab>span{display:flex;align-items:center;gap:6px}.dl-cab>span:last-child{justify-content:flex-end}
.dl-cab>span:nth-child(2){font-size:.56rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#94a3b8}
.dl-f{padding:6px 0;border-top:1px solid #eef2f7}
.dl-n{text-align:center;font-size:.64rem;font-weight:700;color:#64748b;margin-bottom:3px}
.dl-v{display:grid;grid-template-columns:3rem 1fr 3rem;align-items:center;gap:8px}
.dl-v b{font-size:.86rem;font-weight:700;color:#94a3b8;font-variant-numeric:tabular-nums}
.dl-v b:first-child{text-align:right}.dl-v b.g{color:#15803d;font-weight:800}
.dl-b{display:flex;height:6px;border-radius:99px;overflow:hidden;background:#e2e8f0;gap:2px}
.dl-b i{display:block;height:100%;background:#cbd5e1}.dl-b i.g{background:#22c55e}
.pp-sec{padding:10px 10px 11px;margin-bottom:8px;border-radius:12px;background:#f8fafc;border:1px solid #e8edf4}
.pp-eq{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px}
.pp-cab{display:flex;align-items:center;gap:7px;font-size:.78rem;font-weight:800;letter-spacing:.06em;color:#0f172a}
.pp-pc{font-size:.64rem;color:#64748b;text-align:right;line-height:1.25}.pp-pc b{font-size:.84rem;color:#4338ca}
.pp-bar{height:5px;border-radius:99px;background:#e2e8f0;overflow:hidden}.pp-bar i{display:block;height:100%;background:linear-gradient(90deg,#6366f1,#818cf8)}
.pp-js{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin:10px 0 8px}
.pp-j{display:flex;flex-direction:column;align-items:center;gap:3px;min-width:0;text-align:center}
.pp-j b{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:.7rem;font-weight:800;color:#0f172a}
.pp-j span{font-size:.64rem;font-weight:600;color:#64748b;font-variant-numeric:tabular-nums}
.pp-t{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:5px}
.pp-t div{padding:5px 2px 4px;border-radius:9px;background:#fff;border:1px solid #eaeff5;text-align:center;line-height:1.15}
.pp-t b{display:block;font-size:.76rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums}
.pp-t small{display:block;margin-top:2px;font-size:.5rem;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:#94a3b8}
.h2x{margin-top:6px}
.h2x-s{display:grid;grid-template-columns:1fr 1fr;gap:6px}
.h2x-s div{padding:6px 4px;border-radius:9px;background:#f8fafc;border:1px solid #e8edf4;text-align:center;line-height:1.15}
.h2x-s b{display:block;font-size:.95rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums}
.h2x-s em{display:block;margin-top:2px;font-style:normal;font-size:.58rem;color:#94a3b8}
.h2x-s small{display:block;margin-bottom:2px;font-size:.54rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#94a3b8}
.pr-t.lg-ok{border:1px solid #a7f3d0 !important;border-left:4px solid #10b981 !important;background:linear-gradient(180deg,#ecfdf5,#fff 62%) !important;box-shadow:0 10px 24px -14px rgba(16,185,129,.65) !important}
.pr-t.lg-no{border:1px solid #fecaca !important;border-left:4px solid #ef4444 !important;background:linear-gradient(180deg,#fef2f2,#fff 62%) !important;box-shadow:0 10px 24px -14px rgba(239,68,68,.6) !important}
.pr-t em .mj-f.lg-ok,.pr-t em .mj-f.lg-no{padding:9px 10px;margin:7px 0;border-radius:14px;background:#fff;border:1px solid #e2e8f0;border-left-width:4px;box-shadow:0 6px 14px -10px rgba(15,23,42,.4)}
.pr-t em .mj-f.lg-ok{border-color:#a7f3d0;border-left-color:#10b981}
.pr-t em .mj-f.lg-no{border-color:#fecaca;border-left-color:#ef4444}
.rs-hero{display:flex;flex-direction:column;align-items:center;gap:4px;padding:20px 16px 16px;border-radius:18px;background:linear-gradient(180deg,#f8fafc,#fff);border:1px solid #e2e8f0;text-align:center;box-shadow:0 14px 30px -20px rgba(15,23,42,.45)}
.rs-hero.ok{background:linear-gradient(180deg,#ecfdf5,#fff 75%);border-color:#a7f3d0}.rs-hero.no{background:linear-gradient(180deg,#fef2f2,#fff 75%);border-color:#fecaca}
.rs-t{font-size:.62rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:#64748b}
.rs-big{font-size:2.3rem;font-weight:800;letter-spacing:-.02em;line-height:1.1;color:#0f172a;font-variant-numeric:tabular-nums}
.rs-hero.ok .rs-big{color:#047857}.rs-hero.no .rs-big{color:#b91c1c}
.rs-sub{font-size:.78rem;color:#64748b}
.rs-chips{display:flex;flex-wrap:wrap;justify-content:center;gap:6px;margin-top:8px}
.rs-chip{padding:4px 12px;border-radius:99px;background:#f1f5f9;color:#475569;font-size:.7rem;font-weight:700}
.rs-v{display:flex;flex-direction:column;gap:3px;margin:12px 0;padding:12px 14px;border-radius:14px;background:#f8fafc;border:1px solid #e2e8f0;border-left:4px solid #94a3b8}
.rs-v.ok{background:#ecfdf5;border-color:#a7f3d0;border-left-color:#10b981}.rs-v.no{background:#fef2f2;border-color:#fecaca;border-left-color:#ef4444}
.rs-vt{font-size:.9rem;font-weight:800;color:#0f172a}.rs-vx{font-size:.76rem;line-height:1.4;color:#64748b}
.rs-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px}
.rs-m{display:flex;flex-direction:column;align-items:center;gap:2px;padding:11px 8px;border-radius:14px;background:#fff;border:1px solid #e2e8f0;border-top:3px solid #cbd5e1;text-align:center;box-shadow:0 8px 18px -14px rgba(15,23,42,.4)}
.rs-m.ok{border-top-color:#10b981}.rs-m.no{border-top-color:#ef4444}
.rs-mn{font-size:.6rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#64748b}
.rs-mv{font-size:1.05rem;font-weight:800;font-variant-numeric:tabular-nums;color:#0f172a}
.rs-m.ok .rs-mv{color:#047857}.rs-m.no .rs-mv{color:#b91c1c}
.rs-ms{font-size:.68rem;color:#94a3b8}
.rs-nota{margin-top:12px;font-size:.66rem;line-height:1.45;color:#94a3b8;text-align:center}
.lg-strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;margin:4px 0 12px}
.lg-box{position:relative;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;padding:16px 14px 13px;border-radius:16px;background:linear-gradient(180deg,#fff,#f8fafc);border:1px solid #e2e8f0;text-align:center;line-height:1.2;overflow:hidden;box-shadow:0 10px 24px -16px rgba(15,23,42,.35)}
.lg-box::before{content:"";position:absolute;left:0;right:0;top:0;height:4px;background:#cbd5e1}
.lg-box.lg-ok{background:linear-gradient(180deg,#ecfdf5,#fff 72%);border-color:#a7f3d0}
.lg-box.lg-no{background:linear-gradient(180deg,#fef2f2,#fff 72%);border-color:#fecaca}
.lg-box.lg-ok::before{background:linear-gradient(90deg,#10b981,#34d399)}
.lg-box.lg-no::before{background:linear-gradient(90deg,#ef4444,#f87171)}
.lg-bt{font-size:.6rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:#64748b}
.lg-bv{font-size:1.65rem;font-weight:800;letter-spacing:-.01em;color:#0f172a;font-variant-numeric:tabular-nums;line-height:1.1}
.lg-box.lg-ok .lg-bv.g{color:#047857}.lg-box.lg-no .lg-bv.g{color:#b91c1c}
.lg-bs{font-size:.7rem;color:#64748b}
.lg-bv{display:flex;align-items:center;justify-content:center;gap:9px}
.lg-esc{position:relative;display:block;flex:none;width:28px;height:28px;overflow:hidden}
.lg-esc img{position:absolute;left:0;top:0;width:28px !important;height:28px !important;min-width:0 !important;max-width:28px !important;max-height:28px !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain}
.lg-chips{display:flex;flex-wrap:wrap;justify-content:center;gap:6px;margin-top:7px}
.lg-chips .lg-chip{margin-top:0}
.lg-box .lg-chip.cu,.lg-box.lg-ok .lg-chip.cu,.lg-box.lg-no .lg-chip.cu{background:linear-gradient(135deg,#4f46e5,#4338ca);color:#fff;box-shadow:0 5px 10px -6px rgba(67,56,202,.7)}
.lg-chip.cu b{margin-left:3px;font-weight:800;font-variant-numeric:tabular-nums}
.lg-box .lg-gan{display:flex;align-items:baseline;justify-content:center;gap:8px;width:80%;margin-top:9px;padding-top:9px;border-top:1px dashed #dbe3ee}
.lg-box .lg-gk{font-size:.58rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:#94a3b8}
.lg-box .lg-gv{font-size:1rem;font-weight:800;font-variant-numeric:tabular-nums}
.lg-box.lg-ok .lg-gv{color:#047857}.lg-box.lg-no .lg-gv{color:#b91c1c}
.lg-chip{margin-top:7px;padding:4px 12px;border-radius:99px;font-size:.66rem;font-weight:700;background:#f1f5f9;color:#475569}
.lg-box.lg-ok .lg-chip{background:#d1fae5;color:#047857}.lg-box.lg-no .lg-chip{background:#fee2e2;color:#b91c1c}
.pr-t .lg-res{display:flex;flex-direction:column;align-items:center;gap:7px;margin-top:14px;padding:12px 10px 10px;border-radius:14px;background:rgba(255,255,255,.88);border:1px solid #e2e8f0;box-shadow:0 8px 18px -14px rgba(15,23,42,.45);text-align:center;line-height:1.3}
.pr-t .lg-badge{display:inline-block;padding:5px 14px;border-radius:99px;font-size:.76rem;font-weight:800;line-height:1.2}
.pr-t .lg-res.lg-ok .lg-badge{background:#d1fae5;color:#047857}
.pr-t .lg-res.lg-no .lg-badge{background:#fee2e2;color:#b91c1c}
.pr-t .lg-note{font-size:.7rem;font-weight:600;color:#64748b}
.pr-t .lg-gan{display:flex;align-items:baseline;justify-content:center;flex-wrap:wrap;gap:2px 8px;width:100%;margin-top:2px;padding-top:9px;border-top:1px dashed #dbe3ee}
.pr-t .lg-gk{font-size:.58rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:#94a3b8}
.pr-t .lg-gv{font-size:1.02rem;font-weight:800;font-variant-numeric:tabular-nums}
.pr-t .lg-res.lg-ok .lg-gv{color:#047857}.pr-t .lg-res.lg-no .lg-gv{color:#b91c1c}
.pr-t.lg-ok,.pr-t.lg-no{position:relative}
.lg-cu{position:absolute;top:10px;right:10px;display:inline-flex;flex-direction:column;align-items:center;gap:2px;padding:4px 9px 5px;border-radius:10px;background:linear-gradient(135deg,#4f46e5,#4338ca);color:#fff;line-height:1;box-shadow:0 6px 12px -6px rgba(67,56,202,.7)}
.lg-cuk{font-size:.5rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;opacity:.8}
.lg-cuv{font-size:.86rem;font-weight:800;font-variant-numeric:tabular-nums}
.pr-t em .lg-cu.sm{position:static;flex-direction:row;align-items:baseline;gap:5px;padding:3px 9px;border-radius:99px;box-shadow:none}
.pr-t em .lg-cu.sm .lg-cuv{font-size:.74rem}
.pr-t em .lg-hzf{display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%}
.pr-t em .lg-hz{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;margin-top:7px;line-height:1.3;word-spacing:0;letter-spacing:0}
.pr-t em .lg-hzt{display:inline-block;padding:3px 10px;border-radius:99px;font-size:.68rem;font-weight:800;white-space:nowrap}
.pr-t em .lg-hz.lg-ok .lg-hzt{background:#d1fae5;color:#047857}
.pr-t em .lg-hz.lg-no .lg-hzt{background:#fee2e2;color:#b91c1c}
.pr-t em .lg-hz.lg-dnp .lg-hzt{background:#f1f5f9;color:#64748b}
.pr-t em .lg-hzg{font-size:.74rem;font-weight:800;white-space:nowrap;font-variant-numeric:tabular-nums}
.pr-t em .lg-hz.lg-ok .lg-hzg{color:#047857}.pr-t em .lg-hz.lg-no .lg-hzg{color:#b91c1c}
.pr-t em .lg-hzc{margin-left:4px;font-size:.62rem;font-weight:600;color:#94a3b8}
.pr-tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;margin-top:2px}
.pr-t{padding:9px 12px 10px;border-radius:12px;background:#f8fafc;border:1px solid #e2e8f0;border-left:4px solid #cbd5e1;line-height:1.2}
.pr-t.ok{background:#f2fdf7;border-color:#bbf7d0;border-left-color:#22c55e}.pr-t.med{background:#fffbeb;border-color:#fde68a;border-left-color:#f59e0b}
.pr-t small{display:block;font-size:.58rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#64748b}
.pr-t b{display:block;margin:3px 0 2px;font-size:1.05rem;font-weight:800;color:#0f172a}
.pr-t.ok b{color:#047857}.pr-t.med b{color:#b45309}
.pr-t em{display:block;font-style:normal;font-size:.66rem;line-height:1.8;word-spacing:.14em;letter-spacing:.01em;color:#64748b}
.pr-t em .pr-cu{display:block;margin-top:6px;font-weight:700;color:#334155}
.pr-t{text-align:center}
.pr-t em .pr-hh{text-align:center}
.pr-t em .pr-hf i{text-align:left}
.pr-t em .pr-hcw{display:block;margin:7px 0 0;text-align:center;line-height:1}
.pr-t em .pr-hp{display:flex;flex-wrap:wrap;justify-content:center;align-items:baseline;column-gap:7px;row-gap:5px;margin-top:8px;line-height:1.1;word-spacing:0;letter-spacing:0}
.pr-t em .pr-hp strong{flex:none;font-size:1.45rem;font-weight:800;line-height:1;color:#b45309;font-variant-numeric:tabular-nums;white-space:nowrap}
.pr-t em .pr-hp .pr-hp-t{flex:none;font-size:.68rem;font-weight:600;line-height:1;color:#64748b;white-space:nowrap}
.pr-t em .pr-hbar{display:block;height:5px;margin:7px 0 9px;border-radius:99px;overflow:hidden;background:#fde9b8}
.pr-t em .pr-hbar i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,#fbbf24,#d97706)}
.pr-t em .pr-hfs{display:block;padding-top:7px;border-top:1px dashed #f3d9a0}
.pr-t em .pr-hf{display:flex;justify-content:space-between;align-items:baseline;gap:10px;line-height:1.75;word-spacing:0;letter-spacing:0}
.pr-t em .pr-hf i{font-style:normal;font-weight:600;color:#64748b}
.pr-t em .pr-hf span{font-weight:800;color:#1e293b;font-variant-numeric:tabular-nums;text-align:right}
.pr-t em .pr-hc{display:inline-block;white-space:nowrap;padding:2px 8px;border-radius:99px;font-size:.58rem;font-weight:800;letter-spacing:.06em;text-transform:uppercase;line-height:1.4;word-spacing:0}
.pr-t em .pr-hc.alta{background:#dcfce7;color:#166534}.pr-t em .pr-hc.media{background:#fef3c7;color:#92400e}.pr-t em .pr-hc.baja{background:#fee2e2;color:#991b1b}
.pr-t em .pr-hh{display:block;margin:10px 0 2px;font-size:.58rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#a8a29e;word-spacing:0}
.pr-t em .pr-hfs.sin{border-top:0;padding-top:0}
.pr-t em .pr-hdx{display:block;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
.pr-t em .pr-hdx>summary{cursor:pointer;list-style:none;-webkit-tap-highlight-color:transparent}
.pr-t em .pr-hdx>summary::-webkit-details-marker{display:none}
.pr-t em .pr-hdx>summary i::before{content:"\\25B8";display:inline-block;width:11px;margin-right:2px;font-size:.62rem;color:#d97706;transition:transform .15s}
.pr-t em .pr-hdx[open]>summary i::before{transform:rotate(90deg)}
.pr-t em .pr-hdx>summary:hover i{color:#334155}
.pr-t em .pr-hdd{display:block;margin:1px 0 4px 11px;padding:2px 0 2px 8px;border-left:2px solid #fcd9a0}
.pr-t em .pr-hf.pr-hs{line-height:1.55;font-size:.62rem}
.pr-t em .pr-hf.pr-hs i{display:flex;align-items:center;gap:4px;min-width:0;font-weight:500}
.pr-t em .pr-hf.pr-hs>span{font-weight:700;color:#b91c1c;white-space:nowrap}
.pr-t em .pr-hf.pr-hs i span{font-weight:500;color:#64748b;text-align:left}
.pr-t em .pr-hf.pr-hs i .pr-vs{font-size:.56rem;text-transform:uppercase;letter-spacing:.04em;color:#a8a29e}
.pr-t em .pr-hf.pr-hs i .pr-rv{font-weight:800;color:#1e293b}
.pr-t em .pr-hf.pr-hs i .pr-fd{margin-left:2px;font-variant-numeric:tabular-nums;white-space:nowrap}
.pr-t em .pr-hf.pr-hs i{flex-wrap:nowrap;white-space:nowrap}
.pr-t em .pr-hf.pr-hs.ok>span{color:#15803d}
.pr-t em .pr-hesc{position:relative;display:block;flex:none;width:16px;height:16px;overflow:hidden}
.pr-t em .pr-hesc img{position:absolute;left:0;top:0;width:16px !important;height:16px !important;min-width:0 !important;max-width:16px !important;max-height:16px !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain}
.pr-t em .mj-g{display:block;margin-top:6px;text-align:left;word-spacing:0;letter-spacing:0;line-height:1.25}
.pr-t em .mj-c{display:block;margin-top:8px}
.pr-t em .mj-h{display:flex;align-items:center;justify-content:center;gap:6px;margin-bottom:4px;padding-bottom:6px;border-bottom:1px dashed #f3d9a0;font-size:.7rem;font-weight:800;letter-spacing:.08em;color:#0f172a}
.pr-t em .mj-lg{position:relative;display:block;flex:none;width:18px;height:18px;overflow:hidden}
.pr-t em .mj-lg img{position:absolute;left:0;top:0;width:18px !important;height:18px !important;min-width:0 !important;max-width:18px !important;max-height:18px !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain}
.pr-t em .mj-f{display:flex;align-items:center;gap:8px;padding:4px 0;border-bottom:1px solid rgba(245,158,11,.12)}
.pr-t em .mj-c .mj-f:last-child{border-bottom:0}
.pr-t em .mj-d{display:block;border-bottom:1px solid rgba(245,158,11,.12)}
.pr-t em .mj-c .mj-d:last-child{border-bottom:0}
.pr-t em .mj-d>.mj-f{border-bottom:0}
.pr-t em .mj-d>summary{display:block;list-style:none;cursor:pointer;border-radius:8px}
.pr-t em .mj-d>summary::-webkit-details-marker{display:none}
.pr-t em .mj-d>summary:hover{background:rgba(245,158,11,.08)}
.pr-t em .mj-cv{margin-left:4px;font-size:.7rem;color:#d97706;transition:transform .15s;display:inline-block}
.pr-t em .mj-d[open] .mj-cv{transform:rotate(180deg)}
.pr-t em .mj-hint{display:block;text-align:center;font-size:.62rem;opacity:.65;padding:0 0 4px}
.pr-t em .mj-dd{display:block;margin:2px 0 8px 34px;padding:8px 10px;border-radius:10px;background:#fff;border:1px solid #fde68a;max-height:260px;overflow:auto;text-align:left;word-spacing:0;letter-spacing:0}
.pr-t em .mj-gt{display:block;font-size:.66rem;font-weight:800;margin:4px 0 2px}
.pr-t em .mj-gt.ok{color:#15803d}
.pr-t em .mj-gt.no{color:#b91c1c}
.pr-t em .mj-rw{display:flex;align-items:center;gap:6px;font-size:.68rem;padding:2px 4px;border-radius:6px;line-height:1.3}
.pr-t em .mj-rw.hoy{background:#fef3c7;font-weight:700}
.pr-t em .mj-hesc{position:relative;display:block;flex:none;width:16px;height:16px;overflow:hidden}
.pr-t em .mj-hesc img{position:absolute;left:0;top:0;width:16px !important;height:16px !important;min-width:0 !important;max-width:16px !important;max-height:16px !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain}
.pr-t em .mj-rv{font-weight:700}
.pr-t em .mj-rf{opacity:.65}
.pr-t em .mj-rr{margin-left:auto;font-weight:700}
.pr-t em .mj-rr.ok{color:#15803d}
.pr-t em .mj-rr.no{color:#b91c1c}
.pr-t em .mj-fc{position:relative;display:block;flex:none;width:26px;height:26px;overflow:hidden;border-radius:50%;background:linear-gradient(160deg,#f1f5f9,#e2e8f0);box-shadow:0 0 0 1.5px #fff,0 0 0 2.5px #e2e8f0;font-size:.52rem;font-weight:800;color:#64748b;line-height:26px;text-align:center}
.pr-t em .mj-fc img{position:absolute;left:0;top:1px;width:26px !important;height:26px !important;min-width:0 !important;max-width:none !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:cover;object-position:top center}
.pr-t em .mj-t{flex:1;min-width:0;display:block}
.pr-t em .mj-n{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:.72rem;font-weight:800;color:#1e293b}
.pr-t em .mj-s{display:flex;align-items:center;gap:5px;margin-top:2px;font-size:.62rem;font-weight:600;color:#78716c;white-space:nowrap}
.pr-t em .mj-ls{position:relative;display:block;flex:none;width:14px;height:14px;overflow:hidden}
.pr-t em .mj-ls img{position:absolute;left:0;top:0;width:14px !important;height:14px !important;min-width:0 !important;max-width:14px !important;max-height:14px !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain}
.pr-t em .mj-ab{font-style:normal;font-size:.56rem;font-weight:800;letter-spacing:.05em;color:#64748b}
.pr-t em .mj-p{flex:none;min-width:38px;padding:2px 0;border-radius:99px;text-align:center;font-size:.68rem;font-weight:800;font-variant-numeric:tabular-nums}
.pr-t em .mj-pv{display:flex;flex:none;flex-direction:column;gap:6px}
.pr-t em .mj-ver{display:flex;align-items:center;justify-content:center;min-height:26px;border:1px solid #e8c88a;border-radius:8px;background:#fff;font-size:.68rem;font-weight:700;line-height:1;color:#92400e;text-decoration:none}
.pr-t em .mj-ver:hover{background:#92400e;border-color:#92400e;color:#fff}
.pr-t em .mj-ver:focus-visible{outline:2px solid #92400e;outline-offset:2px}
@media (pointer:coarse){.pr-t em .mj-ver{min-height:34px}}
.pr-t em .mj-p.baja{background:#fee2e2;color:#991b1b}
.pr-t em .mj-p.alto{background:#dcfce7;color:#166534}.pr-t em .mj-p.med{background:#fef3c7;color:#92400e}
.pr-t em .mj-v{display:block;padding:8px 0;text-align:center;font-size:.66rem;color:#94a3b8}
.pr-t em .pr-hx{display:block;text-align:center;margin:-2px 0 8px;font-size:.68rem;font-weight:600;line-height:1.35;word-spacing:0;color:#78716c}
.pr-t em .pr-hn{display:block;margin-top:8px;padding:6px 9px;border-radius:8px;background:rgba(245,158,11,.12);font-weight:700;line-height:1.4;word-spacing:0;color:#92400e}
.pr-t img.pr-esc{display:inline-block !important;width:16px !important;height:16px !important;min-width:0 !important;max-width:16px !important;max-height:16px !important;margin:0 6px 0 0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain;vertical-align:-3px}
.bz-g{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:10px;margin-top:10px}
.bz{padding:9px 12px 8px;border-radius:12px;background:#fff;border:1px solid #e2e8f0}
.bz-h{display:flex;align-items:center;gap:7px;margin-bottom:6px;padding-bottom:6px;border-bottom:1px solid #eef2f7;font-size:.74rem;font-weight:800;letter-spacing:.05em;color:#0f172a}
.bz-h img.pr-esc{margin:0 !important}
.bz-r{display:flex;align-items:center;gap:9px;padding:4px 0}
.bz-n{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:.76rem;font-weight:700;color:#1e293b}
.bz-p{flex:none;min-width:3.6rem;text-align:right;font-size:.74rem;font-weight:800;color:#b91c1c;font-variant-numeric:tabular-nums}
.bz-v{font-size:.72rem;color:#94a3b8;padding:4px 0}.bz-v.ok{color:#047857;font-weight:600}
/* Ritmo esperado */
.rt-top{display:flex;align-items:center;justify-content:space-between;gap:8px}
.rt-num b{font-size:1.9rem;font-weight:800;line-height:1;letter-spacing:-.03em;color:#0f172a}
.rt-num small{display:block;margin-top:2px;font-size:.58rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#94a3b8}
.rt-ap{display:block;margin-top:5px;font-size:.66rem;color:#64748b}.rt-ap b{color:#334155}
.rt-esc{margin:12px 2px 4px}
.rt-pista{position:relative;display:flex;height:8px;border-radius:99px;background:#e2e8f0;overflow:visible}
.rt-pista .z{display:block;height:100%}
.rt-pista .z.l{width:33.3%;background:#fde7c8;border-radius:99px 0 0 99px}.rt-pista .z.n{width:25%;background:#e2e8f0}
.rt-pista .z.r{flex:1;background:#d5f0e0;border-radius:0 99px 99px 0}
.rt-pista .liga{position:absolute;top:-3px;width:1px;height:14px;background:#94a3b8;transform:translateX(-50%)}
.rt-pista .punto{position:absolute;top:50%;width:16px;height:16px;border-radius:50%;background:#6366f1;border:3px solid #fff;box-shadow:0 1px 4px rgba(15,23,42,.35);transform:translate(-50%,-50%)}
.rt-pista .punto.bien{background:#16a34a}.rt-pista .punto.mal{background:#d97706}
.rt-eje{display:flex;justify-content:space-between;margin-top:6px;font-size:.54rem;font-weight:700;letter-spacing:.07em;text-transform:uppercase;color:#94a3b8}
.rt-eqs{margin-top:10px;display:grid;gap:5px}
.rt-eq{display:grid;grid-template-columns:20px 2.4rem 2.6rem 1fr;align-items:center;gap:7px;padding:5px 8px;border-radius:9px;background:#f8fafc;border:1px solid #eef2f7}
.rt-eq b{font-size:.72rem;font-weight:800;letter-spacing:.05em;color:#0f172a}
.rt-eq .rt-v{font-size:.82rem;font-weight:800;color:#334155;font-variant-numeric:tabular-nums}
.rt-eq em{font-style:normal;font-size:.62rem;font-weight:600;color:#94a3b8;text-align:right}
.rt-eq em.bien{color:#15803d}.rt-eq em.mal{color:#b45309}
.rt-txt{margin-top:10px;padding:8px 10px;border-radius:9px;background:#f5f7ff;border:1px solid #e3e8fb;font-size:.7rem;line-height:1.5;color:#475569}
.rt-txt b{color:#1e293b}
.rt-ajs{display:flex;flex-wrap:wrap;align-items:center;gap:5px 6px;margin-top:8px;font-size:.62rem;color:#94a3b8}
.rt-aj{display:inline-flex;align-items:center;gap:5px;padding:2px 9px 2px 5px;border-radius:99px;background:#f1f5f9;font-size:.64rem;font-weight:700;color:#334155}
.rt-nota{margin-top:8px;padding-top:6px;border-top:1px dashed #e2e8f0;font-size:.56rem;color:#94a3b8;text-align:center}
/* Cuartos proyectados */
.cq-tit{display:flex;align-items:center;gap:7px;margin:2px 0 7px}
.cq-tit em{font-style:normal;font-size:.6rem;color:#94a3b8}
.cq-pill{padding:2px 10px;border-radius:99px;font-size:.6rem;font-weight:800;letter-spacing:.05em;text-transform:uppercase;background:#eef2ff;color:#4338ca}
.cq-pill.alt{background:#fef3c7;color:#92400e}
.cq-t{display:grid;grid-template-columns:3.9rem repeat(4,minmax(0,1fr)) 2.6rem;align-items:center;border:1px solid #e3e8f0;border-radius:11px;overflow:hidden;background:#fff}
.cq-t>span{padding:6px 2px;text-align:center;font-size:.78rem;color:#64748b;font-variant-numeric:tabular-nums;border-top:1px solid #eef2f7}
.cq-t>span.h{padding:5px 2px;border-top:0;background:#f8fafc;font-size:.56rem;font-weight:800;letter-spacing:.06em;text-transform:uppercase;color:#94a3b8}
.cq-t>span:nth-child(-n+6){border-top:0}
.cq-t>span.eq{display:flex;align-items:center;gap:5px;padding:6px 6px;text-align:left}
.cq-t>span.eq b{font-size:.68rem;font-weight:800;letter-spacing:.05em;color:#0f172a}
.cq-t>span.w{font-weight:800;color:#0f172a;background:#f1f4ff}
.cq-t>span.t{font-weight:800;color:#312e81;background:#eef2ff}
.cq-t>span.h.t{background:#e0e7ff;color:#4338ca}
.cq-t.alt>span.w{background:#fff8e6}
.cq-t.alt>span.t{background:#fff3d6;color:#92400e}
.cq-t.alt>span.h.t{background:#fde9b6;color:#92400e}
.cq-pie{margin:6px 2px 4px;font-size:.68rem;color:#475569}
.cq-pie em{font-style:normal;color:#94a3b8}
.cq-nota{margin:6px 2px 2px;font-size:.6rem;line-height:1.45;color:#94a3b8}
.cq .cq-tit.x{margin-top:12px}
.cq-tit+.cq-t{margin-top:0}
.cq .cq-pie+.cq-tit,.cq div+.cq-tit{margin-top:12px}
.h2-mas{margin-top:4px;font-size:.62rem;color:#94a3b8;text-align:right}
.h2-nota{margin-top:8px;padding-top:6px;border-top:1px dashed #e2e8f0;font-size:.58rem;color:#94a3b8;text-align:center}
.cx-pill.med{background:#fef3c7;color:#92400e;border-color:#fcd34d}
.cx-q{display:grid;grid-template-columns:38px repeat(5,1fr);gap:0;text-align:center;font-variant-numeric:tabular-nums;margin:2px 0 8px;
  border:1px solid #e2e8f0;border-radius:10px;overflow:hidden}
.cx-q span{padding:5px 0;border-bottom:1px solid #e8edf4;color:#334155}
.cx-q span:nth-last-child(-n+6){border-bottom:0}
.cx-q span:first-child,.cx-q .l{text-align:left;padding-left:9px;font-weight:800;color:#0f172a}
.cx-q span:nth-child(-n+6){background:#eef2f7}
.cx-q .h{font-size:.62rem;font-weight:800;color:#475569;letter-spacing:.06em}
.cx-q .t{font-weight:800;color:#3730a3;background:#eef2ff}
.cx-q span:nth-child(6){background:#e0e7ff;color:#3730a3}
/* Análisis profundo: forma, jugadores en foco, bajas y regresos, emparejamientos */
.pf-eq{font-size:.7rem;font-weight:800;color:#0f172a;margin:6px 0 2px;letter-spacing:.04em}
.pf-eq:first-of-type{margin-top:0}
.pf-2.fc{grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:8px 32px}
.fc-eq{display:flex;align-items:center;gap:8px;font-size:.8rem;font-weight:800;letter-spacing:.06em;color:#0f172a;margin:0 0 8px}
.fc-w{border-bottom:1px solid #f1f5f9}.fc-w:last-child{border-bottom:0}
.fc-r{display:grid;grid-template-columns:minmax(0,1fr) 66px 44px 64px 38px;gap:0 10px;align-items:center;padding:7px 2px;font-size:.78rem}
.fc-sub{padding:3px 2px 7px;font-size:.72rem}
.fc-sub .fc-j{position:relative;padding-left:28px;gap:8px}
.fc-sub .fc-j::before{content:"";position:absolute;left:14px;top:-14px;width:11px;height:26px;border-left:1.5px solid #cbd5e1;border-bottom:1.5px solid #cbd5e1;border-bottom-left-radius:8px}
.fc-sub .fc-t b{font-size:.76rem}
.fc-sub .fc-t small{font-size:.62rem}

.fc-r.fuera{opacity:.55}
.fc-h{padding:0 2px 6px;border-bottom:1px solid #e2e8f0 !important;font-size:.58rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#94a3b8}
.fc-h span:not(:first-child){text-align:right}
.fc-j{display:flex;align-items:center;gap:10px;min-width:0}
.fc-t{display:flex;flex-direction:column;gap:2px;min-width:0}
.fc-t b{display:block;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fc-t small{display:flex;align-items:center;gap:6px;font-size:.66rem;color:#64748b;white-space:nowrap}
.fc-t small .cx-pill{margin:0}
.fc-t small .pf-up,.fc-t small .pf-dn{font-size:.62rem;margin-left:3px}
.fc-p{text-align:right;font-weight:800;font-size:.95rem;color:#0f172a;font-variant-numeric:tabular-nums}
.fc-a{text-align:right;color:#94a3b8;font-variant-numeric:tabular-nums}
.fc-c{justify-self:end;min-width:50px;text-align:center;padding:2px 7px;border-radius:999px;font-size:.68rem;font-weight:800;font-variant-numeric:tabular-nums}
.fc-c.up{background:#dcfce7;color:#047857}.fc-c.dn{background:#fee2e2;color:#b91c1c}
.fc-s{display:flex;justify-content:flex-end}
.fc-s .pf-sp{margin:0}
.fc-nota{margin-top:10px;padding-top:8px;border-top:1px solid #f1f5f9}
@media (max-width:640px){.fc-r{grid-template-columns:minmax(0,1fr) 62px 42px 58px}.fc-s,.fc-sp-h{display:none}}
.vs-cap{font-size:.62rem;line-height:1.35;color:#64748b}
.vs-n{margin-top:6px;font-size:.62rem;color:#94a3b8;line-height:1.4}
.vs-why{margin-top:10px;padding:12px 14px;border-radius:12px;background:#f8fafc;border:1px solid #e2e8f0;font-size:.74rem;line-height:1.55;color:#475569}
.vs-why p{margin:6px 0 0}
.vs-wt{font-size:.62rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#3730a3}
.vs-wt.sub{margin-top:12px;color:#64748b}
.vs-why ul{list-style:none;margin:6px 0 0;padding:0}
.vs-why li{display:grid;grid-template-columns:20px 1fr auto;gap:8px;align-items:start;padding:6px 0;border-top:1px solid #eef2f7}
.vs-why li b{color:#047857;font-variant-numeric:tabular-nums;white-space:nowrap}
.vs-ojo{padding-top:8px;border-top:1px solid #eef2f7;color:#64748b}
.bx-c{padding:2px 0}
.bx-eq{padding-bottom:10px;margin-bottom:2px;border-bottom:1px solid #e2e8f0}
.bx-t{display:flex;align-items:center;gap:8px;margin:18px 0 2px;font-size:.74rem;font-weight:700;color:#334155}
.bx-t::after{content:"";flex:1;height:1px;background:#e2e8f0}
.bx-t span{order:2;min-width:18px;padding:0 6px;border-radius:999px;background:#eef2ff;color:#3730a3;font-size:.64rem;font-weight:800;text-align:center;line-height:18px}
.bx-w{padding:4px 0 10px;border-bottom:1px solid #f1f5f9}.bx-w:last-of-type{border-bottom:0}
.bx-r{display:flex;align-items:center;gap:11px;padding:8px 2px 4px}
.bx-n{display:flex;flex-direction:column;gap:2px;min-width:0;flex:1}
.bx-n b{font-size:.84rem;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bx-n small{font-size:.68rem;color:#94a3b8;line-height:1.3}
.bx-i{padding:2px 9px;border-radius:999px;font-size:.64rem;font-weight:700;white-space:nowrap}
.bx-i.mal{background:#fee2e2;color:#b91c1c}.bx-i.ok{background:#dcfce7;color:#047857}
.bx-cu{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:0 2px 0 41px}
.bx-cu:empty{display:none}
.bx-sts{display:flex;gap:18px}
.bx-s{display:flex;align-items:baseline;gap:6px}
.bx-s b{font-size:.98rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.bx-s small{font-size:.64rem;color:#94a3b8}
.bx-im{margin:4px 2px 0 41px;font-size:.68rem;line-height:1.45;color:#64748b}
.bx-im b{color:#0f172a}
.bx-det b.bx-g{color:#047857}.bx-det b.bx-p{color:#b91c1c}
.bx-det{display:block;font-size:.62rem;color:#94a3b8;font-variant-numeric:tabular-nums}
.bx-mn{margin:2px 2px 0 41px}
.bx-mt{height:5px;border-radius:999px;background:#eef2f7;overflow:hidden}
.bx-mt span{display:block;height:100%;border-radius:999px}
.bx-mt span.ok{background:#34d399}.bx-mt span.lim{background:#f59e0b}
.bx-ml{display:flex;justify-content:space-between;gap:8px;margin-top:5px;font-size:.64rem;color:#94a3b8;font-variant-numeric:tabular-nums}
.bx-ml b{color:#334155;font-weight:700}
.bx-ml .bx-pc{color:#64748b;font-weight:600}
.bx-abs{display:flex;flex-wrap:wrap;align-items:center;gap:5px 12px;margin:7px 2px 0 41px;padding:6px 10px;border-radius:10px;background:#f8fafc;font-size:.68rem;color:#475569}
.bx-ar{color:#94a3b8;font-size:.82rem;line-height:1}
.bx-abl{font-size:.62rem;color:#94a3b8}
.bx-ab{display:inline-flex;align-items:center;gap:6px;font-weight:600}.bx-ab b{color:#047857;font-variant-numeric:tabular-nums}
.bx-ab i{font-style:normal;font-weight:500;color:#94a3b8;font-size:.62rem}
.bx-lgs{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.bx-lg{display:inline-flex;align-items:center;gap:7px;padding:3px 11px 3px 4px;border-radius:999px;background:#f8fafc;border:1px solid #e2e8f0;font-size:.7rem;font-weight:600;color:#475569}
.bx-guia{display:grid;gap:7px;margin-top:16px;padding:12px 14px;border-radius:12px;background:#f8fafc;border:1px solid #e2e8f0;font-size:.68rem;line-height:1.5;color:#64748b}
.bx-guia b{color:#334155}
.bx-guia .mal{color:#b91c1c;font-weight:700}.bx-guia .ok{color:#047857;font-weight:700}
.em-cab{display:flex;justify-content:space-between;margin:0 0 4px;padding:0 2px 8px;border-bottom:1px solid #e2e8f0}
.em-cab span{display:inline-flex;align-items:center;gap:8px;font-size:.8rem;font-weight:800;letter-spacing:.06em;color:#0f172a}
.em-f{display:grid;grid-template-columns:minmax(0,1fr) 84px minmax(0,1fr);gap:0 10px;align-items:center;padding:11px 2px;border-bottom:1px solid #f1f5f9}
.em-f:last-of-type{border-bottom:0}
.em-j{display:flex;align-items:center;gap:10px;min-width:0}.em-j.der{flex-direction:row-reverse;text-align:right}
.em-n{display:flex;flex-direction:column;gap:3px;min-width:0}
.em-n b{font-size:.82rem;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.em-n small{display:flex;align-items:center;gap:6px;font-size:.68rem;color:#64748b}.em-j.der .em-n small{justify-content:flex-end}
.em-n small .pf-pos{margin:0}
.em-t{align-self:flex-start;padding:1px 8px;border-radius:999px;font-size:.62rem;font-weight:700;white-space:nowrap}
.em-j.der .em-t,.em-j.der .em-s{align-self:flex-end}
.em-s{font-size:.64rem;color:#64748b;line-height:1.3}
.em-t.ok{background:#dcfce7;color:#047857}.em-t.mal{background:#fee2e2;color:#b91c1c}
.em-c{display:flex;flex-direction:column;align-items:center;gap:5px}
.em-vs{display:flex;align-items:center;justify-content:center;width:34px;height:34px;border-radius:50%;background:linear-gradient(135deg,#eef2ff,#e0e7ff);border:1px solid #c7d2fe;box-shadow:0 1px 3px rgba(79,70,229,.15);font-size:.68rem;font-weight:800;letter-spacing:.04em;color:#4338ca}
.em-h{display:inline-flex;align-items:center;gap:4px;padding:2px 7px;border-radius:999px;background:#fef3c7;color:#b45309;font-size:.62rem;font-weight:800;white-space:nowrap}
.em-h .h2-lg.s{width:14px !important;height:14px !important;min-width:14px !important}
@media (max-width:640px){.em-f{grid-template-columns:1fr;gap:8px}.em-c{flex-direction:row;justify-content:center}.em-j.der{flex-direction:row;text-align:left}.em-j.der .em-n small{justify-content:flex-start}.em-j.der .em-t,.em-j.der .em-s{align-self:flex-start}}
.vs-r{padding:10px 0;border-bottom:1px solid #f1f5f9}
.vs-r:last-of-type{border-bottom:0}
.vs-t{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;font-size:.62rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#64748b}
.vs-c{padding:2px 9px;border-radius:999px;font-size:.64rem;letter-spacing:.02em;text-transform:none}
.vs-c.ok{background:#dcfce7;color:#047857}.vs-c.med{background:#fef3c7;color:#b45309}
.vs-g{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.vs-g>div{padding:8px 10px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;display:flex;flex-direction:column;gap:3px}
.vs-g>div:last-child{background:#eef2ff;border-color:#c7d2fe}
.vs-g small{font-size:.58rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#94a3b8}
.vs-e{display:inline-flex;align-items:center;gap:6px;margin-right:6px}
.vs-v{font-size:.95rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums}
.vs-l{margin-top:8px;padding:9px 12px;border-radius:10px;background:#f8fafc;font-size:.74rem;line-height:1.5;color:#475569}
.pf-r{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1.3fr) auto;gap:2px 10px;align-items:center;padding:4px 0;border-bottom:1px dashed #e2e8f0}
.pf-r:last-child{border-bottom:0}
.pf-n{font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pf-sp{display:inline-flex;align-items:flex-end;gap:2px;height:16px;margin-left:6px;vertical-align:middle}
.pf-sp i{display:block;width:5px;border-radius:2px 2px 0 0;background:#a5b4fc;min-height:2px}
.pf-sp i:last-child{background:#6366f1}
.pf-up{color:#047857;font-weight:700}.pf-dn{color:#b91c1c;font-weight:700}
.pf-2{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:4px 22px}
.pf-b{padding:5px 0 6px;border-bottom:1px dashed #e2e8f0}
.pf-b:last-child{border-bottom:0}
.pf-s{font-size:.7rem;color:#475569;line-height:1.5}
.pf-m{padding:6px 0;border-bottom:1px dashed #e2e8f0}
.pf-m:last-of-type{border-bottom:0}
.pf-par{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);gap:4px 10px;align-items:center}
.pf-par .d{text-align:right}
.pf-vs{font-size:.62rem;font-weight:800;color:#94a3b8;letter-spacing:.08em}
.pf-pos{display:inline-block;min-width:26px;text-align:center;padding:0 5px;margin-right:5px;border-radius:6px;font-size:.62rem;font-weight:800;background:#e0e7ff;color:#3730a3}
.pf-chips{display:flex;flex-wrap:wrap;gap:4px 6px;margin-top:3px}
.ok{color:#047857;font-weight:700}.mal{color:#b91c1c;font-weight:700}
.hp-tit{font-size:.7rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#475569;margin:14px 0 4px}
.hp-ok{color:#047857;font-weight:700}.hp-no{color:#b91c1c;font-weight:700}
.pr-t .pr-hfs .pr-hf.cr{margin:3px -8px;padding:5px 8px;border-radius:8px;background:#e0e7ff}
.pr-t .pr-hfs .pr-hf.cr i,.pr-t .pr-hfs .pr-hf.cr span{color:#3730a3;font-weight:800}
.cu-r{font-weight:800;color:#3730a3;font-variant-numeric:tabular-nums}
.pk-casa{display:block;margin-top:3px;font-size:.66rem;color:#4338ca}
.gu-f{display:grid;grid-template-columns:150px minmax(0,1fr) auto;gap:4px 14px;align-items:center;padding:9px 0;border-top:1px solid #eef2f7;font-size:.76rem;line-height:1.45;color:#334155}
.cx-h+.gu-f{border-top:0}
.gu-f>b{font-size:.74rem;font-weight:800;color:#0f172a}
.gu-v{display:inline-flex;align-items:center;gap:6px;padding:3px 10px 3px 5px;border-radius:99px;background:#dcfce7;font-size:.68rem;font-weight:800;color:#166534;white-space:nowrap}
.gu-v.no{padding:3px 10px;background:#eef2f7;color:#475569;font-weight:700}
.gu-t{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
.gu-t td,.gu-t th{padding:7px 4px;border:0;border-top:1px solid #eef2f7;text-align:center;font-size:.84rem;font-weight:700;color:#475569;background:none}
.gu-t tr:first-child th{border-top:0;font-size:.7rem;font-weight:800;color:#0f172a}
.gu-t td:first-child{text-align:left;font-size:.7rem;font-weight:600;color:#475569}
.gu-t td.g{color:#15803d;font-weight:800}
.gu-c{margin-top:10px;font-size:.72rem;line-height:1.55;color:#475569}
.gu{padding:4px 12px 14px;background:#eaeff6}
.gu-s{margin:14px 2px 8px;font-size:.92rem;font-weight:800;color:#0f172a}
.gu-g{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:12px}
.gu-t td.s{padding-top:12px;font-size:.68rem;font-weight:800;color:#3730a3}
.gu-g .cx-b:not(:only-child) .gu-f{grid-template-columns:minmax(0,1fr) auto}
.gu-g .cx-b:not(:only-child) .gu-f>span:nth-child(2){grid-column:1 / -1;grid-row:2}
.gu-o{margin:0;padding:0 0 0 16px;font-size:.76rem;line-height:1.5;color:#334155}
.gu-o li{margin:0 0 8px;font-size:inherit}
.gu-fin{font-size:.84rem;line-height:1.6;color:#1e293b}
@media (max-width:640px){.gu-f{grid-template-columns:minmax(0,1fr) auto}.gu-f>span:nth-child(2){grid-column:1 / -1;grid-row:2}}
.cb{display:flex;flex-wrap:wrap;align-items:center;gap:10px 18px;margin-top:8px;padding:12px 16px;border-radius:12px;background:#f5f7ff;border:1px solid #c7d2fe;border-left:4px solid #4f46e5;line-height:1.35}
.cb-h{flex:1 1 170px;display:block;font-size:.86rem;font-weight:800;color:#1e1b4b}
.cb-h small{display:block;margin-top:1px;font-size:.68rem;font-weight:600;color:#64748b}
.cb-j{flex:1 1 200px;display:flex;align-items:center;gap:9px;padding:8px 12px;border-radius:10px;background:#fff;border:1px solid #e0e7ff}
.cb-e{position:relative;display:block;flex:none;width:22px;height:22px;overflow:hidden;font-size:.6rem;font-weight:800;line-height:22px;text-align:center;color:#64748b}
.cb-e img{position:absolute;left:0;top:0;width:22px !important;height:22px !important;max-width:22px !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain}
.cb-n{flex:1;min-width:0;display:block;font-size:.72rem;font-weight:600;color:#475569}
.cb-n strong{display:block;font-size:.84rem;font-weight:800;color:#0f172a}
.cb-c{font-size:.78rem;font-weight:700;color:#4338ca;font-variant-numeric:tabular-nums}
.cb-q{display:block;text-align:center;font-size:.66rem;font-weight:600;color:#64748b}
.cb-q strong{display:block;font-size:1.4rem;font-weight:800;line-height:1.1;color:#3730a3;font-variant-numeric:tabular-nums}
.cb-x{flex:1 0 100%;display:block;font-size:.68rem;line-height:1.5;color:#64748b}
@media (max-width:640px){.cb-q{flex:1 0 100%}}
.cb-r{font-weight:800}.cb-r.ok{color:#047857}.cb-r.no{color:#b91c1c}
.cb.lg-ok{background:#f2fdf7;border-color:#a7f3d0;border-left-color:#10b981}.cb.lg-no{background:#fff7f7;border-color:#fecaca;border-left-color:#ef4444}
/* «Líneas en racha»: jugadores que vienen cumpliendo su línea (en tres columnas; dos en pantallas medianas y una en el móvil) */
.rc{margin-top:8px;padding:14px 16px 12px;border-radius:14px;background:#fffbeb;border:1px solid #fde68a;border-left:4px solid #f59e0b}
.rc-h{display:block;text-align:center;font-size:.6rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#64748b}
.rc-h strong{display:block;margin-top:3px;font-size:1.15rem;letter-spacing:0;text-transform:none;color:#b45309}
.rc-g{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px 26px;margin-top:12px}
@media (max-width:900px){.rc-g{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:560px){.rc-g{grid-template-columns:minmax(0,1fr)}}
.rc-f{display:flex;align-items:flex-start;gap:9px;min-width:0}
.rc-fc{position:relative;display:block;flex:none;width:34px;height:34px;overflow:hidden;border-radius:50%;background:linear-gradient(160deg,#f1f5f9,#e2e8f0);font-size:.6rem;font-weight:800;line-height:34px;text-align:center;color:#64748b}
.rc-fc img{position:absolute;left:0;top:1px;width:34px !important;height:34px !important;min-width:0 !important;max-width:none !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:cover;object-position:top center}
.rc-t{flex:1;min-width:0;display:block}
.rc-n{display:block;font-size:.84rem;font-weight:800;color:#0f172a}
.rc-s{display:flex;align-items:center;gap:5px;font-size:.72rem;font-weight:700;color:#475569}
.rc-s img{width:16px !important;height:16px !important;min-width:0 !important;max-width:16px !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain}
.rc-s i{font-style:normal;font-size:.62rem;font-weight:800;color:#64748b}
.rc-x{display:block;margin-top:1px;font-size:.68rem;line-height:1.35;color:#64748b}
.rc-pv{flex:none;display:block;text-align:center}
.rc-p{display:block;padding:2px 9px;border-radius:999px;font-size:.72rem;font-weight:800;background:#fef3c7;color:#92400e}
.rc-p.alto{background:#dcfce7;color:#166534}
.rc-ver{display:block;margin-top:6px;padding:5px 14px;border-radius:8px;border:1px solid #fcd9a0;background:#fff;font-size:.72rem;font-weight:700;color:#b45309 !important;text-decoration:none !important}
.rc-v{display:block;margin-top:10px;text-align:center;font-size:.72rem;color:#64748b}
.rc-mas{display:block;margin-top:12px}
.rc-mas summary{cursor:pointer;text-align:center;font-size:.76rem;font-weight:700;color:#b45309;list-style:none}
.rc-mas summary::-webkit-details-marker{display:none}
.rc-mas[open] summary{margin-bottom:2px}

"""


# --- Pronóstico: puntos de cada equipo según su rendimiento reciente y sus bajas ---------------------------------
_VENTANA = 20            # últimos partidos de cada equipo (y de cada jugador)
_DECAY_EQUIPO = 0.95     # cada partido anterior pesa un 5 % menos (antes 10 %: una mala racha corta movía demasiado)
_VERSION_MODELO = 3      # se guarda con cada pronóstico: el sesgo y el error se miden solo con la misma versión
_VENTAJA_LOCAL = 1.2     # puntos que se suman al local y se restan a la visita (≈ 2.4 de diferencia)
_SD_MARGEN = 14.0        # cuánto se aleja el margen real de la línea (medido en 1.179 partidos; con 12 se prometía de más)
_SD_TOTAL = 18.0         # desviación típica del total de puntos de un partido (para la probabilidad de Más/Menos)
_PROB_BAJA = {"out": 1.0, "doubtful": 0.85, "questionable": 0.5, "day-to-day": 0.3}   # probabilidad de no jugar


def _pond(serie, clave):
    """Promedio donde el partido más reciente pesa 1 y cada anterior un poco menos (_DECAY_EQUIPO); None si no hay dato."""
    n = len(serie)
    pares = [(g[clave], _DECAY_EQUIPO ** (n - 1 - i)) for i, g in enumerate(serie) if g.get(clave) is not None]
    return sum(v * w for v, w in pares) / sum(w for _, w in pares) if pares else None


def _jugadores_ventana(serie, team_id, cajas=None):
    """{nombre normalizado: {nombre, ppg, mpg, pres}} con lo que hizo cada jugador del equipo en la ventana.

    pres = fracción de los partidos de la ventana en que jugó (si faltó mucho, el promedio del equipo ya refleja su ausencia).
    """
    if cajas is None:
        cajas = _cajas(serie)
    tid, acum, validas = str(team_id), {}, 0
    for g, c in zip(serie, cajas):
        jug = [x for x in (c or {}).get("jugadores", []) if x.get("team_id") == tid and (x.get("MIN") or 0) > 0]
        if len(jug) < 5:        # box score incompleto: no se cuenta
            continue
        idx, validas = validas, validas + 1
        pf, pc = g.get("pf"), g.get("pc")
        mg = abs(pf - pc) if pf is not None and pc is not None else None   # diferencia final de ese partido
        for x in jug:
            a = acum.setdefault(normalizar(x.get("Jugador", "")),
                                {"nombre": x.get("Jugador", ""), "id": str(x.get("id") or ""), "pts": 0.0, "min": 0.0, "pj": 0, "juegos": []})
            a["pts"] += x.get("PTS") or 0
            a["min"] += x.get("MIN") or 0
            a["pj"] += 1
            # PTS/REB/AST/3PM de ese partido; ev = número de partido (para saber cuándo faltó un compañero), mg = diferencia final
            a["juegos"].append({**{s: _valor(x, s) for s in _CLAVES}, "ev": idx, "mg": mg, "loc": g.get("sede") == "home",
                                  "evt": str(g.get("evento")), "MIN": x.get("MIN")})
    return {k: {"nombre": a["nombre"], "id": a["id"], "ppg": a["pts"] / a["pj"], "mpg": a["min"] / a["pj"], "pres": a["pj"] / validas,
                "juegos": a["juegos"], "n": validas}
            for k, a in acum.items() if validas and a["pj"]}


def _cajas(serie):
    """Box scores (en paralelo) de los partidos de una serie; None donde ESPN no entrega uno."""
    import ficha_equipos as fe
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(lambda g: fe._caja(g["evento"]), serie))


# --- Ajuste por rival: cuánto concede cada equipo de puntos, rebotes, asistencias y triples -------------------------
_EQ_KEY = {"REB": "reb", "AST": "ast", "3PM": "tpm"}      # claves del box score de equipo (PTS sale del marcador)


def _perfil_equipo(serie, cajas, team_id):
    """{'for': {stat: [por partido]}, 'ag': {stat: [por partido]}}: lo que el equipo hizo y lo que permitió a sus rivales."""
    tid = str(team_id)
    out = {"for": {s: [] for s in _CLAVES}, "ag": {s: [] for s in _CLAVES}}
    for g, c in zip(serie, cajas):
        eq = (c or {}).get("equipos") or {}
        own, riv = eq.get(tid), next((v for k, v in eq.items() if k != tid), None)
        if g.get("pf") is not None and g.get("pc") is not None:
            out["for"]["PTS"].append(g["pf"])
            out["ag"]["PTS"].append(g["pc"])
        if own and riv:
            for s, k in _EQ_KEY.items():
                if own.get(k) is not None and riv.get(k) is not None:
                    out["for"][s].append(own[k])
                    out["ag"][s].append(riv[k])
    return out


def _factores_rival(perfil_rival, perfiles):
    """{stat: factor} para los jugadores que enfrentan a ese rival.

    factor = lo que el rival concede / promedio de todos los partidos mirados (de ambos equipos). Se suaviza (solo se
    toma el 60 % de la desviación) y se limita a ±12 %, porque con 15 partidos hay mucho ruido."""
    res = {}
    for s in _CLAVES:
        todos = [v for p in perfiles for lado in ("for", "ag") for v in p[lado][s]]
        ag = perfil_rival["ag"][s]
        if len(ag) < 5 or not todos or sum(todos) <= 0:
            res[s] = 1.0
            continue
        raw = (sum(ag) / len(ag)) / (sum(todos) / len(todos))
        res[s] = max(0.88, min(1.12, 1 + 0.6 * (raw - 1)))
    return res


# --- Contexto del partido: descanso y viaje, ritmo, cuartos, línea contra el historial y cara a cara ------------------
_AJ_B2B, _AJ_3EN4, _AJ_VIAJE = -1.3, -0.7, -0.5   # puntos que se restan al equipo (back-to-back, 3 en 4 noches, viaje largo)
_KM_VIAJE_LARGO = 2000                              # desde aquí un viaje con poco descanso pesa
_RITMO_LIGA = 99.5       # posesiones por 48 min de un partido «normal»; solo sirve para poner la etiqueta rápido / lento
# Sede de cada equipo: (latitud, longitud, huso horario respecto del Este: 0 = ET, -1 = CT, -2 = MT, -3 = PT)
_SEDES = {
    "ATL": (33.76, -84.40, 0), "BOS": (42.37, -71.06, 0), "BKN": (40.68, -73.98, 0), "CHA": (35.23, -80.84, 0),
    "CHI": (41.88, -87.67, -1), "CLE": (41.50, -81.69, 0), "DAL": (32.79, -96.81, -1), "DEN": (39.75, -105.01, -2),
    "DET": (42.34, -83.06, 0), "GS": (37.77, -122.39, -3), "HOU": (29.75, -95.36, -1), "IND": (39.76, -86.16, 0),
    "LAC": (34.04, -118.27, -3), "LAL": (34.04, -118.27, -3), "MEM": (35.14, -90.05, -1), "MIA": (25.78, -80.19, 0),
    "MIL": (43.05, -87.92, -1), "MIN": (44.98, -93.28, -1), "NO": (29.95, -90.08, -1), "NY": (40.75, -73.99, 0),
    "OKC": (35.46, -97.52, -1), "ORL": (28.54, -81.38, 0), "PHI": (39.90, -75.17, 0), "PHX": (33.45, -112.07, -2),
    "POR": (45.53, -122.67, -3), "SAC": (38.58, -121.50, -3), "SA": (29.43, -98.44, -1), "TOR": (43.64, -79.38, 0),
    "UTAH": (40.77, -111.90, -2), "WSH": (38.90, -77.02, 0),
}


def _sede(ab):
    return _SEDES.get(_ALIAS_ABREV.get(str(ab).upper(), str(ab).upper()))


def _viaje(desde, hasta):
    """(km, horas de huso) entre dos sedes; (0, 0) si alguna no se conoce."""
    a, b = _sede(desde), _sede(hasta)
    if not a or not b:
        return 0.0, 0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h)), b[2] - a[2]


def _fatiga(completos, dia, es_local, abrev, rival_abrev):
    """Descanso, carga de partidos y viaje del equipo para el partido del día `dia`; None si no hay historial.

    completos = partidos terminados del equipo (de ficha_equipos._partidos). aj = puntos que se restan por cansancio."""
    import ficha_equipos as fe
    prev = sorted(((fe._fecha_et(g["fecha"]), g) for g in completos), key=lambda x: (x[0] is None, x[0]))
    prev = [(f, g) for f, g in prev if f and f < dia]
    if not prev:
        return None
    f_ult, g_ult = prev[-1]
    desc = (dia - f_ult).days - 1
    desc = desc if 0 <= desc <= 10 else None
    g7 = sum(1 for f, _ in prev if 0 < (dia - f).days <= 7)
    g4 = sum(1 for f, _ in prev if 0 < (dia - f).days <= 3)     # partidos en las 3 noches anteriores
    ult = abrev if g_ult.get("sede") == "home" else g_ult.get("rival", "")
    km, dh = _viaje(ult, abrev if es_local else rival_abrev)
    fuera = 0
    for _, g in reversed(prev):
        if g.get("sede") == "home":
            break
        fuera += 1
    b2b, tres4 = desc == 0, g4 >= 2
    aj = (_AJ_B2B if b2b else 0.0) + (_AJ_3EN4 if tres4 else 0.0)
    if km >= _KM_VIAJE_LARGO and desc is not None and desc <= 1:
        aj += _AJ_VIAJE
    return {"desc": desc, "g7": g7, "g4": g4, "b2b": b2b, "tres4": tres4, "km": km, "dh": dh, "desde": ult, "gira": fuera,
            "aj": aj}


def _ritmo_esperado(sl, sv):
    """Ritmo del partido (promedio de los dos equipos) y cuánto cambia lo que cada equipo suele hacer; None sin datos."""
    a, b = _pond(sl, "ritmo"), _pond(sv, "ritmo")
    if a is None or b is None:
        return None
    pos = (a + b) / 2
    med = lambda s: (lambda v: sum(v) / len(v))([g["ritmo"] for g in s if g.get("ritmo") is not None])
    f = lambda m: max(0.93, min(1.07, (pos / m) ** 0.8))       # los conteos suben algo menos que las posesiones
    cat = "rápido" if pos >= _RITMO_LIGA + 1.5 else "lento" if pos <= _RITMO_LIGA - 1.5 else "normal"
    return {"pos": pos, "cat": cat, "f_l": f(med(sl)), "f_v": f(med(sv)), "m_l": med(sl), "m_v": med(sv)}


def _correlados(picks, ab):
    """Avisos de picks de un equipo que dependen de lo mismo y se caen juntos. Marca esos picks con c['corr'] = True."""
    motivo = {"AST": "que el equipo juegue fluido y le entren los tiros", "REB": "que haya muchos tiros fallados y buen ritmo",
              "3PM": "que el equipo tire de tres con buen acierto", "PTS": "el ritmo del partido y que no sea paliza"}
    notas, por_stat, por_jug = [], {}, {}
    for c in picks or []:
        por_stat.setdefault(c["stat"], []).append(c)
        por_jug.setdefault(c["nombre"], []).append(c)
    for s, lst in por_stat.items():          # misma estadística: dependen del mismo guion del partido
        if len(lst) >= 2:
            for c in lst:
                c["corr"] = True
            apellidos = ", ".join(dict.fromkeys(c["nombre"].split()[-1] for c in lst))
            notas.append(f"🔗 {len(lst)} picks de {_NOM_STAT[s]} de {_e(ab)} ({_e(apellidos)}) dependen de lo mismo: "
                         f"{motivo[s]}. Si eso falla, caen juntos: no los trates como independientes.")
    repetidos = [n for n, lst in por_jug.items() if len(lst) >= 2]     # mismo jugador: dependen de sus minutos
    for n in repetidos:
        for c in por_jug[n]:
            c["corr"] = True
    if repetidos:
        notas.append(f'🔗 {_e(" y ".join(repetidos))} {"aparece" if len(repetidos) == 1 else "aparecen"} 2 veces: '
                     f'ambos picks dependen de que juegue sus minutos de siempre.')
    return notas[:2]


def _prom(v, minimo=5):
    return sum(v) / len(v) if len(v) >= minimo else None


def _cuartos_proy(sl, sv, pts_l, pts_v):
    """Puntos proyectados por cuarto (ataque propio y lo que concede el rival en ese cuarto) y rasgos de cada equipo."""
    col = lambda serie, k: [g[k] for g in serie if g.get(k) is not None]
    ql, qv = [], []
    for k in (1, 2, 3, 4):
        a, b = _prom(col(sl, f"pq{k}")), _prom(col(sv, f"r_q{k}"))
        c, d = _prom(col(sv, f"pq{k}")), _prom(col(sl, f"r_q{k}"))
        if None in (a, b, c, d):
            return None
        ql.append((a + b) / 2)
        qv.append((c + d) / 2)
    sl_, sv_ = sum(ql), sum(qv)
    if sl_ <= 0 or sv_ <= 0:
        return None
    wl, wv = [x / sl_ for x in ql], [x / sv_ for x in qv]                      # forma de los cuartos (suma 1)
    rasgos = lambda s: {"g1": _prom(col(s, "gq1")), "g4": _prom(col(s, "gq4")),
                        "mejora": (lambda a, b: None if a is None or b is None else b - a)(_prom(col(s, "gh1")), _prom(col(s, "gh2")))}
    return _cuartos_enteros({"wl": wl, "wv": wv, "rl": rasgos(sl), "rv": rasgos(sv)}, pts_l, pts_v)


def _repartir_entero(pesos, total):
    """Reparte `total` (entero) entre los cuartos según `pesos` sin perder ni sobrar un punto (mayor resto)."""
    total = int(round(total))
    cuota = [w * total for w in pesos]
    base = [math.floor(x) for x in cuota]
    for i in sorted(range(len(cuota)), key=lambda i: -(cuota[i] - base[i]))[:total - sum(base)]:
        base[i] += 1
    return base


def _cuartos_enteros(cq, pts_l, pts_v):
    """Cuartos en puntos enteros que suman EXACTAMENTE el marcador que se muestra (el mismo redondeo que la tarjeta).

    Se llama con el marcador final (ya anclado al mercado), para que los cuartos, las mitades y el marcador nunca se contradigan."""
    if not cq:
        return cq
    wl = cq.get("wl") or [x / max(sum(cq["ql"]), 1e-9) for x in cq["ql"]]      # pronósticos viejos en caché no traen los pesos
    wv = cq.get("wv") or [x / max(sum(cq["qv"]), 1e-9) for x in cq["qv"]]
    return {**cq, "wl": wl, "wv": wv, "ql": _repartir_entero(wl, round(pts_l)), "qv": _repartir_entero(wv, round(pts_v))}


_TOPE_AJ_TOTAL = 5.0     # los ajustes de «partido de más / menos puntos» no mueven el total más de esto


def _ajuste_total(sl, sv, hist_l, hist_v, aj_l, aj_v):
    """(puntos extra al total, motivos en texto, residuos reales de totales).

    · cansancio: el equipo cansado ataca peor, pero también defiende peor: el rival se lleva un poco de esos puntos.
    La racha de los últimos 5 y las veces que pasaron la línea ya no mueven el total: lo reciente ya pesa más en el promedio
    y la línea del mercado ya conoce esas rachas, así que se contaban dos veces.
    Los residuos son «total de cada partido − promedio de su equipo»: la forma real (con sus partidos de 250) de cómo varía el total."""
    extra, motivos, res = 0.0, [], []
    for serie in (sl, sv):
        tots = [g["pf"] + g["pc"] for g in serie if g.get("pf") is not None and g.get("pc") is not None]
        if len(tots) >= 8:
            m = sum(tots) / len(tots)
            res += [x - m for x in tots]
    x = 0.4 * (max(0.0, -aj_l) + max(0.0, -aj_v))
    if x >= 0.3:
        extra += x
        motivos.append(f'el equipo cansado también defiende peor ({x:+.1f} al total)')
    return max(-_TOPE_AJ_TOTAL, min(_TOPE_AJ_TOTAL, extra)), motivos, [round(r, 1) for r in res]


def _escenario_total(t, m, res, lt, seed):
    """Distribución realista del total y de los partidos que se disparan o se apagan.

    Se toma el total proyectado y se le suma la variación REAL de los totales de los dos equipos (remuestreo de sus últimos
    partidos), no una campana simétrica: así los partidos de 250 puntos tienen la probabilidad que de verdad tienen."""
    if not res or len(res) < 12:
        return None
    rng = np.random.default_rng(zlib.crc32(str(seed).encode()))
    r = np.array(res, dtype=float)
    r = r - np.median(r)     # el total proyectado queda al medio (50/50); con la media, la cola alta inflaba el «Menos»
    sd = float(r.std()) or 1.0
    r = r * (min(max(sd, 16.0), 20.0) / sd)              # dispersión creíble de un total NBA, conservando la forma
    sims = t + rng.choice(r, 20000) + rng.normal(0, 3.0, 20000)
    q = lambda x: float(np.percentile(sims, x))
    alto, bajo = sims[sims >= q(75)].mean(), sims[sims <= q(25)].mean()
    out = {"p10": q(10), "p50": q(50), "p90": q(90), "p240": float((sims >= 240).mean()), "p250": float((sims >= 250).mean()),
           "p210": float((sims <= 210).mean()), "alto": float(alto), "bajo": float(bajo), "m": m, "lt": lt,
           "p_mas": None, "p_mas10": None, "p_menos10": None}
    if lt:
        out.update(p_mas=float((sims > lt).mean()), p_mas10=float((sims >= lt + 10).mean()), p_menos10=float((sims <= lt - 10).mean()))
    return out


def _historial_linea(serie, cajas, team_id, n=10):
    """Cuántas veces cubrió el hándicap y fue Más/Menos en sus últimos n partidos con línea guardada."""
    tid, ats, ou = str(team_id), [], []
    pares = [(g, c) for g, c in zip(serie, cajas) if c][-n:]
    for g, c in pares:
        esp = c.get("spread_local")
        es_local = c.get("home_id") == tid if c.get("home_id") else g.get("sede") == "home"
        esp_eq = None if esp is None else (esp if es_local else -esp)
        a, o = nba_extra.veredicto_linea(g["pf"] - g["pc"], esp_eq, g["pf"], g["pc"], c.get("total"))
        if a in ("Cubre", "No cubre"):
            ats.append(a == "Cubre")
        if o in ("Over", "Under"):
            ou.append(o == "Over")
    return {"ats": (sum(ats), len(ats)), "over": (sum(ou), len(ou))}


def _cara_a_cara(completos_local, visita_id, dia):
    """Partidos de esta temporada entre los dos equipos, desde la mirada del local: [{fecha, sede, pl, pv}]."""
    import ficha_equipos as fe
    inicio = date(dia.year if dia.month >= 9 else dia.year - 1, 9, 1)
    out = []
    for g in completos_local:
        f = fe._fecha_et(g["fecha"])
        if g.get("rival_id") == str(visita_id) and f and inicio <= f < dia:
            out.append({"fecha": f.isoformat(), "sede": g.get("sede"), "pl": g["pf"], "pv": g["pc"]})
    return sorted(out, key=lambda x: x["fecha"])


_TEMP_H2H = 3   # temporadas hacia atrás (la actual incluida) que mira el cara a cara


def _enfrentamientos(local_id, visita_id, dia, actual):
    """Enfrentamientos oficiales (temporada regular y playoffs; sin pretemporada) entre los dos equipos en las últimas
    _TEMP_H2H temporadas, del más reciente al más antiguo y desde la mirada del local: [{fecha, sede, pl, pv}].
    None si ESPN no responde (para que la tarjeta use el cara a cara de la temporada)."""
    import ficha_equipos as fe
    try:
        juegos = fe._partidos(local_id, tuple(actual - k for k in range(_TEMP_H2H)))
    except Exception:  # noqa: BLE001
        return None
    out, vistos = [], set()
    for g in juegos:
        f = fe._fecha_et(g["fecha"])
        if g.get("rival_id") == str(visita_id) and f and f < dia and g.get("evento") not in vistos:
            vistos.add(g.get("evento"))
            out.append({"fecha": f.isoformat(), "sede": g.get("sede"), "pl": g["pf"], "pv": g["pc"], "evento": g.get("evento")})
    return sorted(out, key=lambda x: x["fecha"], reverse=True)


def _prob_paliza(margen):
    """Probabilidad de que el partido se decida por _MARGEN_PALIZA puntos o más (con el margen proyectado)."""
    cdf = lambda x: 0.5 * (1 + math.erf(x / _SD_MARGEN / math.sqrt(2)))
    return max(0.0, min(1.0, 1 - (cdf(_MARGEN_PALIZA - margen) - cdf(-_MARGEN_PALIZA - margen))))


# --- Picks de jugadores: puntos, rebotes, asistencias y triples ---------------------------------------------------
# Las claves del box score pueden llamarse distinto según la fuente: se prueban varias. Si el valor viene como «3-8»
# (anotados-intentados) se toma el primer número.
_CLAVES = {"PTS": ("PTS",), "REB": ("REB", "TRB", "Reb"), "AST": ("AST", "Ast"),
           "3PM": ("3PM", "FG3M", "3P", "3PT", "3PTM", "TRIPLES")}
_NOM_STAT = {"PTS": "pts", "REB": "reb", "AST": "ast", "3PM": "triples"}
_LINEA_MIN = {"PTS": 9.5, "REB": 3.5, "AST": 2.5, "3PM": 1.5}   # líneas más bajas que esto no aportan nada
_ABSORBE = 0.75          # de lo que produce un ausente, los compañeros absorben este %
_ESTRELLA_PPG = 15.0     # desde aquí un jugador cuenta como «estrella» del equipo
_PICKS_EQUIPO = 5        # picks que se muestran por equipo
_CONF_MAX = 0.92         # ningún pick de jugador puede prometer más: el azar del baloncesto no da para un 98 %
_MIN_PARTIDOS = 8        # historial mínimo del jugador para poder hacerle un pick
_MPG_PICK = 18.0         # minutos mínimos por partido para hacerle un pick
_MARGEN_PALIZA = 15      # un partido decidido por tantos puntos o más es «paliza»: los titulares juegan menos
_AVISO_PALIZA = 0.30     # desde esta probabilidad de paliza se muestra el aviso en la tarjeta


def _valor(x, stat):
    """Valor de una estadística en el box score de un jugador; None si no viene."""
    for k in _CLAVES[stat]:
        v = x.get(k)
        if v is None:
            continue
        if isinstance(v, str):
            v = v.split("-")[0]
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def _prob_no_juega(bajas):
    """{nombre normalizado: probabilidad de no jugar} según el estado reportado."""
    out = {}
    for b in bajas or []:
        e = str(b.get("Estado") or "").lower()
        out[normalizar(str(b.get("Jugador", "")))] = 1.0 if "out" in e else next(
            (v for k, v in _PROB_BAJA.items() if k in e), 0.5)
    return out


def _media_stat(d, s, solo=None):
    """Promedio de una estadística de un jugador (solo = conjunto de partidos a considerar; None = todos)."""
    v = [g[s] for g in d["juegos"] if g.get(s) is not None and (solo is None or g["ev"] in solo)]
    return sum(v) / len(v) if v else None


# --- A quién asiste cada jugador (para juzgar si un pick de asistencias es fiable) ---------------------------------
# Una asistencia solo existe si el receptor encesta: si el compañero al que más pasa no juega, las asistencias del
# pasador caen. Los pares «pasador → receptor» salen de las jugadas de cada partido (ESPN) y se guardan en disco.
_ASIST_MIN = 15                # asistencias mínimas en la ventana para opinar sobre sus receptores
_REC_SHARE_MIN = 0.10          # un receptor cuenta desde este % de las asistencias del pasador
_REC_PERDIDA_RESERVA, _REC_PERDIDA_POCO = 0.12, 0.30
_RUTA_JUGADAS = Path(__file__).parent / ".cache_picks" / "jugadas.json"
_JUGADAS_DISCO = None          # {evento: nba_guia.resumir_jugadas}, cargado una vez


def _jugadas_disco():
    global _JUGADAS_DISCO
    if _JUGADAS_DISCO is None:
        try:
            _JUGADAS_DISCO = json.loads(_RUTA_JUGADAS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _JUGADAS_DISCO = {}
    return _JUGADAS_DISCO


def _guardar_jugadas_disco():
    try:
        _RUTA_JUGADAS.parent.mkdir(exist_ok=True)
        tmp = _RUTA_JUGADAS.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(_jugadas_disco()), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _RUTA_JUGADAS)
    except OSError:
        pass


def _jugadas_evento(evento):
    """Resumen de las jugadas de un partido terminado (asistencias, tiros por zona y quiénes lo cerraron); None si ESPN no las trae."""
    ev = str(evento)
    cache = _jugadas_disco()
    if ev in cache:
        return cache[ev]
    try:
        plays = (nba.resumen(ev) or {}).get("plays") or []
    except Exception:  # noqa: BLE001
        return None
    if not plays:
        return None                      # no se guarda: puede ser un fallo momentáneo
    cache[ev] = ng.resumir_jugadas(plays)
    return cache[ev]


def _jugadas(serie):
    """Resumen de las jugadas de cada partido de una serie (en paralelo); None donde no hay."""
    with ThreadPoolExecutor(max_workers=8) as pool:
        out = list(pool.map(lambda g: _jugadas_evento(g.get("evento")), serie))
    _guardar_jugadas_disco()
    return out


def _receptores(jugadas, team_id, cajas):
    """{pasador (nombre normalizado): {tot, rec: {receptor normalizado: n}, nombres}} sobre la ventana; {} sin datos."""
    tid = str(team_id)
    out, con_datos = {}, 0
    for jg, c in zip(jugadas, cajas):
        pares = (jg or {}).get("a")
        jug = [x for x in (c or {}).get("jugadores", []) if x.get("team_id") == tid and (x.get("MIN") or 0) > 0]
        if pares is None or len(jug) < 5:
            continue
        con_datos += 1
        nom = {str(x.get("id")): x.get("Jugador", "") for x in jug}
        for pid, recs in pares.items():
            if pid not in nom:
                continue
            a = out.setdefault(normalizar(nom[pid]), {"tot": 0, "rec": {}, "nombres": {}})
            for rid, n in recs.items():
                if rid in nom:
                    kr = normalizar(nom[rid])
                    a["rec"][kr] = a["rec"].get(kr, 0) + n
                    a["nombres"][kr] = nom[rid]
                    a["tot"] += n
    return out if con_datos >= 5 else {}


def _analisis_asist(k, d, rec, prob_no, activos, jug):
    """Juzga si las asistencias de un jugador son fiables según quiénes son sus receptores y si juegan.

    Devuelve None sin datos; si no, {factor, nivel (ok/reservas/poco), txt}. `factor` multiplica sus asistencias:
    dato real (partidos de la ventana sin el receptor) si hay 3+, y si no una estimación (la mitad de lo que
    iba al ausente se pierde, porque parte de esos pases termina en otro compañero)."""
    r = (rec or {}).get(k)
    if not r or r["tot"] < _ASIST_MIN:
        return None
    todos = sorted(r["rec"].items(), key=lambda x: -x[1])
    top = [(kr, n / r["tot"]) for kr, n in todos if n / r["tot"] >= _REC_SHARE_MIN][:3]
    if not top:
        return None
    ape = lambda kr: (r["nombres"].get(kr) or kr).split()[-1]
    est, pre = {}, top
    top = []
    for kr, sh in pre:
        p = prob_no.get(kr, 0.0)
        if kr not in activos and p < 0.85:
            p = 0.85                     # ya no juega con el equipo o casi no juega: no se puede contar con él
            est[kr] = "no está en la rotación"
        top.append((kr, sh, p))
    perdido = sum(sh * p for _, sh, p in top)
    factor = max(0.7, 1 - 0.5 * perdido)
    real_txt = None
    ausentes = [(sh * p, kr, sh, p) for kr, sh, p in top if p >= 0.3]
    if ausentes:
        _, kr, sh, p = max(ausentes)
        rd = jug.get(kr)
        if rd:
            sin = set(range(rd["n"])) - {g["ev"] for g in rd["juegos"]}
            a_sin = [g["AST"] for g in d["juegos"] if g["ev"] in sin and g.get("AST") is not None]
            a_con = [g["AST"] for g in d["juegos"] if g["ev"] not in sin and g.get("AST") is not None]
            if len(a_sin) >= 3 and len(a_con) >= 3:
                m_sin, m_con = sum(a_sin) / len(a_sin), sum(a_con) / len(a_con)
                ratio = max(0.7, min(1.2, m_sin / max(m_con, 0.1)))
                w = min(1.0, (len(a_sin) - 1) / 5)
                resto = max(0.7, 1 - 0.5 * (perdido - sh * p))
                factor = w * (1 + p * (ratio - 1)) * resto + (1 - w) * factor
                real_txt = (f"sin {ape(kr)} promedia {m_sin:.1f} ast ({len(a_sin)} partidos) vs {m_con:.1f} con él "
                            f"(comprobado)")
    conc = top[0][1] >= 0.40 and top[0][2] > 0
    if perdido >= _REC_PERDIDA_POCO:
        nivel = "poco"
    elif perdido >= _REC_PERDIDA_RESERVA or conc:
        nivel = "reservas"
    else:
        nivel = "ok"
    def parte(kr, sh, p):
        e = est.get(kr) or ("baja" if p >= 0.85 else "duda" if p > 0 else "")
        return f"{ape(kr)} {sh:.0%}" + (f" ({e})" if e else "")
    txt = "Asiste sobre todo a " + ", ".join(parte(*t) for t in top)
    if nivel == "ok":
        txt += " · todos juegan"
    else:
        txt += f" · ~{perdido:.0%} de sus asistencias van a alguien que podría no jugar" + (f"; {real_txt}" if real_txt else "")
    return {"factor": factor, "nivel": nivel, "txt": txt, "perdido": perdido,
            "ausentes": [(ape(kr), sh, p) for kr, sh, p in top if p >= 0.3]}


def _picks_equipo(jug, bajas, vj, p_pal=0.0, rec=None):
    """(candidatos, notas) de un equipo: un candidato por jugador y estadística; `_cerrar_picks` les pone línea y probabilidad.

    `vj` = nba_modelo_jug.variables: lo que se espera de cada jugador sale de ahí (minutos recientes, compañeros que faltan o
    vuelven, tiros, rival y cara a cara). Las notas dicen a quién le quedan los puntos de cada estrella ausente."""
    prob_no = _prob_no_juega(bajas)
    activos = {k: d for k, d in jug.items() if prob_no.get(k, 0) < 0.85 and d["mpg"] >= 12 and d["pres"] >= 0.5}

    # producción que se pierde por ausencias, repartida entre los que sí juegan según sus minutos
    quien = {k: {s: {} for s in _CLAVES} for k in activos}     # quién se lleva qué de cada ausente: {k: {stat: {ausente: valor}}}
    top_pts = set(sorted(jug, key=lambda x: -jug[x]["ppg"])[:3])      # los 3 máximos anotadores del equipo
    notas_est = []
    for ks, p in prob_no.items():
        sd = jug.get(ks)
        if not sd:
            continue
        if (sd["ppg"] >= _ESTRELLA_PPG or ks in top_pts) and p >= 0.3:
            notas_est.append((sd["nombre"], p, ks))
        mins = sum(d["mpg"] for k, d in activos.items() if k != ks) or 1.0
        sin = set(range(sd["n"])) - {g["ev"] for g in sd["juegos"]}          # partidos de la ventana en que faltó
        for k, d in activos.items():
            if k == ks:
                continue
            for s in _CLAVES:
                m = _media_stat(d, s) or 0.0
                valor = _ABSORBE * (_media_stat(sd, s) or 0.0) * sd["pres"] * d["mpg"] / mins   # supuesto
                n_sin = sum(1 for g in d["juegos"] if g["ev"] in sin and g.get(s) is not None)
                con = _media_stat(d, s, set(range(sd["n"])) - sin)
                if n_sin >= 3 and con is not None:
                    real = max(-0.25 * m, min(0.6 * m, _media_stat(d, s, sin) - con))   # dato real, acotado
                    w = min(1.0, (n_sin - 1) / 5)                                      # más partidos sin él, más peso
                    valor = w * real + (1 - w) * valor
                quien[k][s][ks] = quien[k][s].get(ks, 0.0) + p * valor

    cand = []
    for k, d in activos.items():
        v = vj.get(k)
        if not v or d["mpg"] < _MPG_PICK:
            continue
        mins_j = [g["MIN"] for g in d["juegos"] if g.get("MIN")]
        cv_min = statistics.pstdev(mins_j) / max(statistics.mean(mins_j), 1.0) if len(mins_j) >= _MIN_PARTIDOS else None
        for s in _CLAVES:
            reg = [g for g in d["juegos"] if g.get(s) is not None]
            if len(reg) < _MIN_PARTIDOS:
                continue
            vals = [g[s] for g in reg]
            faltan = [jug[ks]["nombre"].split()[-1] for ks, x in sorted(quien[k][s].items(), key=lambda kv: -abs(kv[1]))
                      if abs(x) >= 0.2][:2]
            cand.append({"nombre": d["nombre"], "k": k, "jid": d["id"], "stat": s, "riesgo": prob_no.get(k, 0) > 0, "faltan": faltan,
                         "asist": _analisis_asist(k, d, rec, prob_no, activos, jug) if s == "AST" else None,
                         "m": {"med": {s: v["med"][s]}, "x": {s: v["x"][s]}, "pf": v["pf"]},       # para nba_modelo_jug
                         "ana": {"n": len(vals), "vals": vals,      # todos sus partidos de la ventana, del más antiguo al más reciente
                                 "evts": [g.get("evt") for g in reg],   # id del partido de cada valor (para saber el rival)
                                 "mpg": d["mpg"], "cv_min": cv_min, "titular": d["mpg"] >= 26,
                                 "p_juega": 1 - prob_no.get(k, 0), "p_pal": p_pal}})

    # nota de cada estrella / máximo anotador ausente y de quién se queda con sus puntos (por nombre)
    notas = []
    for nombre, p, ks in sorted(notas_est, key=lambda x: (-x[1], -jug[x[2]]["ppg"])):
        ppg = jug[ks]["ppg"]
        ben = sorted(((k, quien[k]["PTS"].get(ks, 0.0) / p) for k in activos), key=lambda kv: -kv[1])[:3]
        partes = []
        for k, pts in ben:
            if pts < 0.8:
                continue
            suben = [f"+{pts:.1f} pts"] + [f"+{v:.1f} {_NOM_STAT[s]}" for s in ("REB", "AST")
                                           if (v := quien[k][s].get(ks, 0.0) / p) >= 0.8]
            partes.append(f"<b>{_e(activos[k]['nombre'])}</b> ({', '.join(suben)})")
        if p >= 0.85:
            notas.append(f"⭐ Sin <b>{_e(nombre)}</b> ({ppg:.1f} pts de promedio){': sube ' if partes else ''}{', '.join(partes)}")
        else:
            notas.append(f"⚠ <b>{_e(nombre)}</b> ({ppg:.1f} pts de promedio) es duda: sus picks bajan de confianza"
                         + (f". Si no juega, suben {', '.join(partes)}" if partes else ""))
    return cand, notas


def _signo(d):
    """+1.2 / −0.8, con un signo menos de verdad."""
    return f"{d:+.1f}".replace("-", "−")


def _razones_pick(c, pts_casas, casa=0.0):
    """[(texto, cuánto cambia su cifra)]: por qué hoy se espera más o menos que su promedio, de lo que más pesa a lo que menos."""
    s, nom = c["stat"], _NOM_STAT[c["stat"]]
    txt = {"bajas": ("faltan compañeros" + (f' ({", ".join(c["faltan"])})' if c["faltan"] else ""), "vuelven compañeros a la rotación"),
           "minutos": ("juega más minutos últimamente", "juega menos minutos últimamente"),
           "forma": ("su juego reciente apunta a más", "su juego reciente apunta a menos"),
           "rival": (f"el rival concede muchos {nom}" if s != "AST" else "el rival concede muchas asistencias",
                     f"el rival concede pocos {nom}" if s != "AST" else "el rival concede pocas asistencias"),
           "equipo": ("se esperan más puntos de su equipo", "se esperan menos puntos de su equipo"),
           "h2h": ("le va bien contra este rival", "le va mal contra este rival"),
           "casa": ("las casas esperan más", "las casas esperan menos")}
    efectos = list(mj.efectos(c["m"], s, pts_casas).items()) + [("casa", casa)]
    res = [(txt[g][0 if d > 0 else 1], d) for g, d in efectos
           if abs(d) >= max(0.1, 0.02 * c["prom"])]
    return sorted(res, key=lambda x: -abs(x[1]))


_COMISION_JUG = 1.10          # margen de la casa en las líneas de jugador más fáciles que la principal (medido con cuotas reales)
# los picks de jugadores pagan al menos esto, ≈1.50 (pedido el 5 dic 2026). Antes era 1.36, lo más bajo que ofrece la casa:
# acertaba el 65 % a 1.41; con 1.48 acierta el 61 % a 1.53 (110 partidos de 2026 con líneas reales)
_CUOTA_MIN_JUG = 1.48
_PESO_CASA_JUG = 0.7          # cuánto pesa lo que espera la casa de un jugador frente a lo nuestro (medido en 8.800 líneas)
_CASA_COMPLETA = 8            # con tantos jugadores con línea, la casa ya publicó esa estadística: quien no está no se puede jugar


def _mu_casa(real, s):
    """Lo que espera la casa de un jugador según la línea y las cuotas que publica."""
    p = (1 / real["mas"]) / (1 / real["mas"] + 1 / real["menos"])          # sin el margen de la casa
    return mj.segun_linea(s, real["linea"], p)


def _cuota_linea(mu, s, linea):
    """Lo que pagaría la casa por superar `linea` si espera `mu` del jugador."""
    return max(1.01, 1 / (_COMISION_JUG * mj.prob_sobre(mu, s, linea)))


def _linea_minima(principal):
    """La línea más fácil que puede ofrecer la casa a un jugador según su línea principal: 18.5 puntos → 16.5, 6.5 rebotes → 5.5."""
    return principal - max(1, math.floor(0.16 * principal))


def _cerrar_picks(cands, pts_casas=None, props=None):
    """Los mejores picks de un equipo, ya con lo que se espera de cada jugador hoy, su línea, su probabilidad y las razones.

    `pts_casas` = puntos que las casas esperan de su equipo (total y hándicap); None sin línea. La línea es la más fácil que
    ofrece la casa: desde _linea_minima, la primera que paga al menos _CUOTA_MIN_JUG.

    `props` = líneas de jugadores de la casa (nba_cuotas.jugadores). Dan la cuota y pesan _PESO_CASA_JUG en lo que se espera del
    jugador: en 190 partidos con esas líneas, la mezcla se equivocó menos que nosotros solos en las cuatro estadísticas."""
    casa, out, props = _lineas_casa(), [], props or {}
    publicadas = {s: sum(s in d for d in props.values()) for s in mj.ESTAD}
    for c in cands or []:
        s, lc = c["stat"], casa.get(normalizar(c["nombre"])) or {}
        real = (props.get(c.get("jid")) or {}).get(s)
        if not real and (s not in lc if lc else publicadas[s] >= _CASA_COMPLETA):
            continue                        # la casa no ofrece esa estadística para este jugador
        mu = mod = mj.esperado(c["m"], s, pts_casas)
        paga = _mu_casa(real, s) if real else mu           # de aquí sale la cuota
        if real:
            mu = mod ** (1 - _PESO_CASA_JUG) * paga ** _PESO_CASA_JUG
        principal = real["linea"] if real else math.floor(0.95 * mu) + 0.5
        anotada = lc.get(s, 0)              # de lineas_casa.json o The Odds API; si pasa de la principal de hoy, es de otro día
        linea = max(_LINEA_MIN[s], _linea_minima(principal), anotada if not real or anotada <= principal else 0)

        def cuota(x):
            return real["mas"] if real and real["linea"] == x else _cuota_linea(paga, s, x)
        while cuota(linea) < _CUOTA_MIN_JUG:
            linea += 1
        conf = min(mj.prob_sobre(mu, s, linea) * c["ana"]["p_juega"], _CONF_MAX)
        if conf < _MJ_MIN:
            continue
        c = dict(c, prom=mu, linea=linea, conf=conf, ana=dict(c["ana"], mu=mu, sd=mj.desviacion(mu, s)),
                 casa=real, cuota_est=cuota(linea),
                 **({"linea_real": True, "cuota_casa": real["mas"]} if real and real["linea"] == linea else
                    {"linea_real": True, "cuota_casa": lc.get("$" + s)} if anotada == linea else {"linea_est": True}))
        c["razones"] = _razones_pick(c, pts_casas, mu - mod)
        c["etq"] = [f"{t}: {_signo(d)} {_NOM_STAT[s]}" for t, d in c["razones"][:3]]
        out.append(c)
    picks, por_jugador = [], {}
    for c in sorted(out, key=lambda c: -c["conf"]):
        if por_jugador.get(c["nombre"], 0) < 2 and len(picks) < _PICKS_EQUIPO:
            por_jugador[c["nombre"]] = por_jugador.get(c["nombre"], 0) + 1
            picks.append(c)
    return picks


_MENOS_VALOR_MIN = 0.04       # «Menos de»: ganancia esperada mínima (4 %) con la cuota REAL de la casa
_MENOS_MAX = 3                # cuántos «Menos de» se muestran por equipo


def _picks_menos(cands, pts_casas=None, props=None):
    """«Menos de» de jugadores con valor: solo con línea y cuota REAL de la casa (la del «menos»), y solo si probabilidad × cuota − 1
    llega a _MENOS_VALOR_MIN. La probabilidad es condicional a que juegue (si no juega, la casa anula la apuesta). No se ofrece si es
    duda o si el factor que más pesa hoy empuja hacia arriba. Un pick por jugador, de más a menos valor."""
    props, out = props or {}, []
    for c in cands or []:
        s = c["stat"]
        real = (props.get(c.get("jid")) or {}).get(s)
        if not real or not real.get("menos") or c.get("riesgo") or c["ana"]["p_juega"] < 0.9:
            continue
        mod = mj.esperado(c["m"], s, pts_casas)
        mu = mod ** (1 - _PESO_CASA_JUG) * _mu_casa(real, s) ** _PESO_CASA_JUG
        conf = min(1 - mj.prob_sobre(mu, s, real["linea"]), _CONF_MAX)
        if conf < 0.5 or conf * real["menos"] - 1 < _MENOS_VALOR_MIN:
            continue
        pick = dict(c, prom=mu, linea=real["linea"], conf=conf, cuota_casa=real["menos"], casa=real, lado="menos", linea_real=True)
        rz = _razones_pick(pick, pts_casas, mu - mod)
        if rz and rz[0][1] > max(0.3, 0.05 * mu):
            continue
        pick["razones"] = rz
        out.append(pick)
    por_jugador = {}
    for c in sorted(out, key=lambda c: -(c["conf"] * c["cuota_casa"])):
        por_jugador.setdefault(c["nombre"], c)
    return list(por_jugador.values())[:_MENOS_MAX]


def _impacto_bajas(bajas, jug):
    """(puntos que pierde el equipo, puntos que gana el rival por perder defensores, detalle [(jugador, estado, puntos)]).

    Un jugador ausente no se lleva todos sus puntos: sus compañeros absorben parte (aquí se pierde el 25 % de su promedio).
    Se escala por la probabilidad de que no juegue y por la fracción de partidos en que sí jugó en la ventana.
    """
    perdidos, defensa, detalle = 0.0, 0.0, []
    for b in bajas or []:
        d = jug.get(normalizar(str(b.get("Jugador", ""))))
        if not d:
            continue
        estado = str(b.get("Estado") or "")
        e = estado.lower()
        prob = 1.0 if "out" in e else next((v for k, v in _PROB_BAJA.items() if k in e), 0.5)
        peso = prob * d["pres"]
        pts = 0.25 * d["ppg"] * peso
        perdidos += pts
        if d["mpg"] >= 20:
            defensa += 0.035 * d["mpg"] * peso
        if pts >= 0.4:
            detalle.append((d["nombre"], estado, pts))
    detalle.sort(key=lambda x: -x[2])
    return min(perdidos, 14.0), min(defensa, 4.0), detalle[:3]


@st.cache_data(ttl=3600, show_spinner=False)
def _posiciones_liga() -> dict:
    """{id de jugador: {pos, alt}} de los planteles de toda la liga (para los emparejamientos); {} si ESPN no responde.

    Son ~30 consultas en paralelo, cacheadas una hora. Si alguna falla se ignora: los emparejamientos solo se publican cuando se
    conoce la posición de casi todos los jugadores (ver nba_profundo.COBERTURA_POSICIONES)."""
    try:
        import ficha_equipos as fe
        ids = [str(e["id"]) for e in fe._equipos()]
    except Exception:  # noqa: BLE001
        log.warning("posiciones: no se pudo leer la lista de equipos", exc_info=True)
        return {}

    def plantel(tid):
        try:
            js = fe._json(f"{nba.BASE}/teams/{tid}/roster") or {}
        except Exception:  # noqa: BLE001
            return []
        crudos = js.get("athletes") or []
        if crudos and isinstance(crudos[0], dict) and "items" in crudos[0]:
            crudos = [a for g in crudos for a in g.get("items", [])]
        return crudos

    out = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for crudos in pool.map(plantel, ids):
            for a in crudos:
                pos = (a.get("position") or {}).get("abbreviation")
                if a.get("id") and pos:
                    alt = a.get("height")
                    out[str(a["id"])] = {"pos": str(pos), "alt": round(alt * 2.54) if isinstance(alt, (int, float)) else None}
    return out


def _prof_seguro(*args):
    """Análisis profundo sin que un fallo tire abajo el pronóstico: si algo sale mal se registra y el bloque no se muestra."""
    try:
        return npf.analizar(*args)
    except Exception:  # noqa: BLE001
        log.exception("análisis profundo del partido falló")
        return None


def _puestos_liga() -> dict:
    """{nombre del equipo: {puesto en su conferencia, g, p}}; {} si ESPN no responde."""
    try:
        t = nba_extra.posiciones()
        n = {c: pd.to_numeric(t[c], errors="coerce") for c in ("playoffSeed", "wins", "losses")}
        return {e: {"puesto": int(a), "g": int(b), "p": int(c), "conf": "Este" if "east" in str(k).lower() else "Oeste"}
                for e, k, a, b, c in zip(t["Equipo"], t["Conferencia"], n["playoffSeed"], n["wins"], n["losses"])
                if a == a and b == b and c == c}
    except Exception:  # noqa: BLE001
        log.warning("guía del partido: sin posiciones", exc_info=True)
        return {}


def _guia_seguro(local, visita, nombres, dia):
    """Los números de la guía del partido (nba_guia); None si algo falla: es información y no puede tirar abajo el pronóstico."""
    try:
        puestos = _puestos_liga()
        pos = [puestos.get(nombres.get(str(x[3]))) for x in (local, visita)]
        pj = [p["g"] + p["p"] for p in pos if p]
        return {"l": ng.equipo(*local), "v": ng.equipo(*visita), "pos": pos, "momento": ng.momento(dia, min(pj) if pj else None),
                "objetivo": [ng.objetivo(p and p["puesto"], dia) for p in pos]}
    except Exception:  # noqa: BLE001
        log.exception("guía del partido")
        return None


@st.cache_data(ttl=1800, show_spinner=False)
def _pronostico(local_id, visita_id, dia_iso=None):
    """Puntos proyectados de cada equipo = ritmo esperado × (ataque propio + defensa rival) / 2, con ventaja de local,
    bajas y cansancio. También arma el contexto del partido (descanso y viaje, ritmo, cuartos, línea contra el historial
    y cara a cara) y los picks de jugadores. `dia_iso` = día del partido (AAAA-MM-DD, hora del Este); por defecto, hoy."""
    import ficha_equipos as fe
    # v4: la guía trae más datos por equipo. Si cambia lo que se guarda aquí, cambia este texto: así no se reutilizan 30 min los pronósticos viejos
    dia = date.fromisoformat(dia_iso) if dia_iso else _hoy_et()
    actual = fe._temporada_actual()
    temps = (actual, actual - 1)
    sl = fe._serie_equipo(local_id, temps, _VENTANA)
    sv = fe._serie_equipo(visita_id, temps, _VENTANA)
    if len(sl) < 5 or len(sv) < 5:
        return None
    eqs = fe._equipos()
    nombres = {e["id"]: e["nombre"] for e in eqs}
    abrevs = {e["id"]: e.get("abbr", "") for e in eqs}
    ab_l, ab_v = abrevs.get(str(local_id), ""), abrevs.get(str(visita_id), "")
    ritmo = [x for x in (_pond(sl, "ritmo"), _pond(sv, "ritmo")) if x is not None]
    a_l, d_l, a_v, d_v = _pond(sl, "ortg"), _pond(sl, "drtg"), _pond(sv, "ortg"), _pond(sv, "drtg")
    if len(ritmo) == 2 and None not in (a_l, d_l, a_v, d_v):
        pos = sum(ritmo) / 2
        base_l, base_v = (a_l + d_v) / 2 * pos / 100, (a_v + d_l) / 2 * pos / 100
    else:   # sin box scores completos: puntos anotados y recibidos
        base_l = (_pond(sl, "pf") + _pond(sv, "pc")) / 2
        base_v = (_pond(sv, "pf") + _pond(sl, "pc")) / 2
    base_l, base_v = base_l + _VENTAJA_LOCAL, base_v - _VENTAJA_LOCAL

    bajas_l = fe._bajas_hoy(local_id, nombres.get(str(local_id), ""))
    bajas_v = fe._bajas_hoy(visita_id, nombres.get(str(visita_id), ""))
    caj_l, caj_v = _cajas(sl), _cajas(sv)
    jug_l, jug_v = _jugadores_ventana(sl, local_id, caj_l), _jugadores_ventana(sv, visita_id, caj_v)
    perd_l, def_l, det_l = _impacto_bajas(bajas_l, jug_l)
    perd_v, def_v, det_v = _impacto_bajas(bajas_v, jug_v)
    # cansancio: back-to-back, 3 partidos en 4 noches y viajes largos restan puntos a quien los sufre
    comp_l, comp_v = fe._partidos(local_id, temps), fe._partidos(visita_id, temps)
    fat_l = _fatiga(comp_l, dia, True, ab_l, ab_v)
    fat_v = _fatiga(comp_v, dia, False, ab_v, ab_l)
    aj_l, aj_v = (fat_l or {}).get("aj", 0.0), (fat_v or {}).get("aj", 0.0)

    hist_l, hist_v = _historial_linea(sl, caj_l, local_id), _historial_linea(sv, caj_v, visita_id)
    aj_tot, motivos_tot, res_tot = _ajuste_total(sl, sv, hist_l, hist_v, aj_l, aj_v)
    pts_l = base_l - perd_l + def_v + aj_l + aj_tot / 2      # lo que pierde el rival en defensa lo gana este equipo
    pts_v = base_v - perd_v + def_l + aj_v + aj_tot / 2
    margen = pts_l - pts_v

    # picks de jugadores (nba_modelo_jug) y factores de rival, ritmo y cansancio para la simulación
    perf_l, perf_v = _perfil_equipo(sl, caj_l, local_id), _perfil_equipo(sv, caj_v, visita_id)
    fr_l = _factores_rival(perf_v, (perf_l, perf_v))     # los jugadores locales enfrentan la defensa de la visita
    fr_v = _factores_rival(perf_l, (perf_l, perf_v))
    p_pal = _prob_paliza(margen)
    rit = _ritmo_esperado(sl, sv)
    ff_l, ff_v = max(0.94, 1 + aj_l / 100), max(0.94, 1 + aj_v / 100)
    jgs_l, jgs_v = _jugadas(sl), _jugadas(sv)
    rec_l, rec_v = _receptores(jgs_l, local_id, caj_l), _receptores(jgs_v, visita_id, caj_v)
    h2h_hist = _enfrentamientos(local_id, visita_id, dia, actual)
    h2h_jug = _h2h_jugadores(fe, h2h_hist, local_id, visita_id)
    mp_l, mp_v = mj.perfil(sl, caj_l, local_id), mj.perfil(sv, caj_v, visita_id)
    # sin parte de lesiones no se sabe quién vuelve: se toma por disponible solo a quien jugó hace poco
    vj_l = mj.variables(caj_l, local_id, _prob_no_juega(bajas_l), _fotos_plantel(local_id) if bajas_l is not None else {}, mp_l, mp_v, h2h_jug["l"])
    vj_v = mj.variables(caj_v, visita_id, _prob_no_juega(bajas_v), _fotos_plantel(visita_id) if bajas_v is not None else {}, mp_v, mp_l, h2h_jug["v"])
    cand_l, notas_l = _picks_equipo(jug_l, bajas_l, vj_l, p_pal, rec_l)
    cand_v, notas_v = _picks_equipo(jug_v, bajas_v, vj_v, p_pal, rec_v)

    mh_l = _hist_margenes(fe, local_id, temps, sl, caj_l)
    mh_v = _hist_margenes(fe, visita_id, temps, sv, caj_v)

    return {"pts_l": pts_l, "pts_v": pts_v, "margen": margen, "total": pts_l + pts_v,
            "mh_l": mh_l, "mh_v": mh_v,       # márgenes recientes: historial del hándicap, forma y sorpresas
            "p_local": 0.5 * (1 + math.erf(margen / _SD_MARGEN / math.sqrt(2))),
            "bajas_l": None if bajas_l is None else det_l, "bajas_v": None if bajas_v is None else det_v,
            "perd_l": perd_l, "perd_v": perd_v, "p_pal": p_pal,
            "jug_l": _resumen_plantel(jug_l), "jug_v": _resumen_plantel(jug_v),       # para simular la paliza
            "sj_l": sj.plantel(sl, local_id, caj_l), "sj_v": sj.plantel(sv, visita_id, caj_v),   # simulación de jugadores
            "fr_l": fr_l, "fr_v": fr_v, "ff_l": ff_l, "ff_v": ff_v,
            "raw_bajas_l": bajas_l or [], "raw_bajas_v": bajas_v or [],
            "cand_l": cand_l, "cand_v": cand_v, "notas_l": notas_l, "notas_v": notas_v,      # los picks salen de aquí en _con_mercado
            "ab_l": ab_l, "ab_v": ab_v, "fat_l": fat_l, "fat_v": fat_v, "ritmo": rit,
            "cuartos": _cuartos_proy(sl, sv, pts_l, pts_v),
            "duelo": _duelo(sl, sv), "perfil_l": _perfil(sl, jug_l), "perfil_v": _perfil(sv, jug_v),
            "hist_l": hist_l, "hist_v": hist_v, "aj_tot": aj_tot, "motivos_tot": motivos_tot, "res_tot": res_tot,
            "h2h": _cara_a_cara(comp_l, visita_id, dia),
            "h2h_hist": h2h_hist, "h2h_jug": h2h_jug,
            "ev_l": _mapa_eventos(fe, comp_l), "ev_v": _mapa_eventos(fe, comp_v),
            "guia": _guia_seguro((sl, caj_l, jgs_l, local_id), (sv, caj_v, jgs_v, visita_id), nombres, dia),
            "prof": _prof_seguro(sl, sv, caj_l, caj_v, bajas_l, bajas_v, local_id, visita_id, _posiciones_liga())}


# --- Simulación de la paliza ---------------------------------------------------------------------------------------
# Se simulan miles de partidos cuarto a cuarto (con el marcador y los cuartos proyectados, que ya incluyen ritmo, bajas y
# cansancio) y se separan los que acaban en paliza de los que no. En cada uno se reparten los minutos por tramos de 6:
# si la ventaja es grande para el tiempo que queda, se sientan los titulares y entran los del fondo del banquillo (el que
# gana antes, sobre todo sus estrellas; el que pierde aguanta un poco más). Los puntos del equipo se reparten según el
# ritmo de anotación de cada jugador × sus minutos, y las bajas se sortean según su estado (duda, probable...).
_SIM_N = 30000           # partidos simulados
_SIM_MAX = 5000          # máximo que se analiza de cada tipo (paliza / partido parejo)
_FRAC_TIT = np.array([0.150, 0.115, 0.070, 0.115, 0.150, 0.120, 0.095, 0.185])   # reparto de los minutos de un titular por tramo
_FRAC_BAN = np.array([0.090, 0.130, 0.180, 0.130, 0.100, 0.140, 0.130, 0.100])   # ídem para un suplente
_UMBRAL_PULL = np.array([60., 55., 50., 45., 36., 28., 21., 15.])   # ventaja a partir de la cual se «tira la toalla» en cada tramo
_MIN_TRAMO = 6.0
_TRAMOS_TXT = ("al empezar el 1.º cuarto", "a mitad del 1.º cuarto", "al empezar el 2.º cuarto", "a mitad del 2.º cuarto",
               "al empezar el 3.º cuarto", "a mitad del 3.º cuarto", "al empezar el 4.º cuarto", "a mitad del 4.º cuarto")


def _prob_paliza_lado(margen):
    """(prob. de que el local gane por 15+, prob. de que gane la visita por 15+) con el margen proyectado."""
    return (1 - _phi((_MARGEN_PALIZA - margen) / _SD_MARGEN), _phi((-_MARGEN_PALIZA - margen) / _SD_MARGEN))


def _resumen_plantel(jug):
    """Lo mínimo de cada jugador para simular (así el pronóstico guardado en caché pesa poco)."""
    return {k: {"nombre": d["nombre"], "ppg": d["ppg"], "mpg": d["mpg"], "pres": d["pres"],
                "REB": _media_stat(d, "REB") or 0.0, "AST": _media_stat(d, "AST") or 0.0,
                "3PM": _media_stat(d, "3PM") or 0.0}
            for k, d in jug.items()}


def _plantel_sim(jug, bajas):
    """[(clave, datos, prob. de no jugar)] de los 14 jugadores con más minutos que de verdad están disponibles."""
    p_no = _prob_no_juega(bajas)
    items = [(k, d, p_no.get(k, 0.0)) for k, d in jug.items() if d["pres"] >= 0.4 and d["mpg"] >= 4 and p_no.get(k, 0.0) < 1.0]
    items.sort(key=lambda x: -x[1]["mpg"])
    return items[:14]


def _minutos_sim(mpg, juega, ventaja):
    """Minutos de cada jugador en cada tramo: (n, jugadores, 8) y el «nivel de basura» g (0 = partido vivo, 1 = decidido).

    mpg: (P,) minutos habituales · juega: (n, P) 1 si el jugador está disponible · ventaja: (n, 8) del equipo al empezar
    cada tramo (positiva = va ganando)."""
    tit = mpg >= 26
    base = np.where(tit[:, None], _FRAC_TIT[None, :], _FRAC_BAN[None, :]) * mpg[:, None]            # (P, 8)
    arriba = ventaja > 0
    desp = np.where(arriba[:, None, :], np.where(mpg >= 34, -2.0, 0.0)[None, :, None], 3.0)           # (n, P, 8)
    g = 1 / (1 + np.exp(-(np.abs(ventaja)[:, None, :] - (_UMBRAL_PULL[None, None, :] + desp)) / 3.0))
    f_tit = 1 - np.where(arriba[:, None, :], 0.93, 0.85) * g          # titulares: casi desaparecen
    f_med = 1 - 0.55 * g                                              # rotación media: juega bastante menos
    f_fon = 1 + 2.2 * g                                               # fondo de banquillo: sube mucho
    f = np.where(tit[None, :, None], f_tit, np.where((mpg >= 18)[None, :, None], f_med, f_fon))
    m = base[None, :, :] * f * juega[:, :, None]
    for _ in range(4):               # en cada tramo hay 5 jugadores × 6 min = 30 min; nadie pasa de 6 en un tramo
        m = np.minimum(m * (30.0 / np.maximum(m.sum(axis=1, keepdims=True), 1e-9)), _MIN_TRAMO)
    return m, g


def _equipo_sim(plantel, idx, ventaja, pts_eq, rng):
    """Simula a un equipo en los partidos `idx`: minutos, puntos y demás estadísticas de cada jugador."""
    n, P = len(idx), len(plantel)
    mpg = np.array([x[1]["mpg"] for x in plantel])
    p_no = np.array([x[2] for x in plantel])
    juega = (rng.random((n, P)) >= p_no[None, :]).astype(float)
    mins, g = _minutos_sim(mpg, juega, ventaja[idx])
    tot = mins.sum(axis=2)                                             # (n, P)
    ppm = np.array([x[1]["ppg"] / max(x[1]["mpg"], 1.0) for x in plantel])
    w = ppm[None, :] * tot * rng.lognormal(-0.045, 0.30, (n, P))       # el que tiene la noche buena se lleva más tiros
    pts = pts_eq[idx, None] * w / np.maximum(w.sum(axis=1, keepdims=True), 1e-9)
    est = {"PTS": pts}
    for s in ("REB", "AST", "3PM"):
        mu = np.array([x[1][s] / max(x[1]["mpg"], 1.0) for x in plantel])
        est[s] = rng.poisson(mu[None, :] * tot).astype(float)
    return {"min": tot, "est": est, "g": g, "juega": juega}


def _sim_paliza(pr, rl, rv, semilla=""):
    """Simula el partido miles de veces y devuelve cómo sería la paliza más probable frente a un partido parejo.

    Devuelve None si faltan datos de los planteles o si la paliza es tan improbable que no hay muestra."""
    jl, jv = pr.get("jug_l"), pr.get("jug_v")
    if not jl or not jv:
        return None
    m, tot = pr["margen"], pr["total"]
    p_l, p_v = _prob_paliza_lado(m)
    lado_l = p_l >= p_v
    sg = 1.0 if lado_l else -1.0
    rng = np.random.default_rng(zlib.crc32(f"{rl}{rv}{semilla}".encode()))

    cq = pr.get("cuartos")
    if cq:
        T, D = np.array(cq["ql"]) + np.array(cq["qv"]), np.array(cq["ql"]) - np.array(cq["qv"])
    else:
        T, D = np.full(4, tot / 4), np.full(4, m / 4)
    T = T * tot / T.sum()
    D = D + (m - D.sum()) / 4                              # los cuartos suman el margen final proyectado
    d = D[None, :] + rng.normal(0, _SD_MARGEN / 2, (_SIM_N, 4))        # margen (local − visita) de cada cuarto
    t = T[None, :] + rng.normal(0, _SD_TOTAL / 2, (_SIM_N, 4))         # puntos totales de cada cuarto
    M, TOT = d.sum(axis=1), t.sum(axis=1)
    blow = np.where(sg * M >= _MARGEN_PALIZA)[0][:_SIM_MAX]
    comp = np.where(np.abs(M) < _MARGEN_PALIZA)[0][:_SIM_MAX]
    if len(blow) < 300 or len(comp) < 300:
        return None

    C = np.cumsum(d, axis=1)                                           # ventaja del local al final de cada cuarto
    ini = np.concatenate([np.zeros((_SIM_N, 1)), C[:, :3]], axis=1)    # ... y al empezar cada cuarto
    lead = np.empty((_SIM_N, 8))
    lead[:, 0::2], lead[:, 1::2] = ini, ini + 0.5 * d                  # al empezar cada tramo de 6 minutos
    pts_l_s, pts_v_s = (TOT + M) / 2, (TOT - M) / 2

    pl_, pv_ = _plantel_sim(jl, pr.get("raw_bajas_l")), _plantel_sim(jv, pr.get("raw_bajas_v"))
    if len(pl_) < 8 or len(pv_) < 8:
        return None
    res = {}
    for nombre, idx in (("blow", blow), ("comp", comp)):
        res[nombre] = {"l": _equipo_sim(pl_, idx, lead, pts_l_s, rng), "v": _equipo_sim(pv_, idx, -lead, pts_v_s, rng)}

    gan = "l" if lado_l else "v"                                       # el equipo que gana la paliza
    plan = {"l": pl_, "v": pv_}
    ab = {"l": rl, "v": rv}
    # cuándo se sientan los titulares del que gana
    tit = np.array([x[1]["mpg"] >= 26 for x in plan[gan]])
    gs = res["blow"][gan]["g"][:, tit, :].mean(axis=1) if tit.any() else res["blow"][gan]["g"].mean(axis=1)
    se_sientan = gs > 0.5
    primero = np.where(se_sientan.any(axis=1), se_sientan.argmax(axis=1), -1)
    hay = primero >= 0
    out = {"lado": ab[gan], "otro": ab["v" if gan == "l" else "l"], "gana_l": lado_l, "p_lado": max(p_l, p_v),
           "p_otro": min(p_l, p_v), "n_pal": int(len(blow)),
           "marcador": (float((pts_l_s if lado_l else pts_v_s)[blow].mean()), float((pts_v_s if lado_l else pts_l_s)[blow].mean())),
           "ventaja_q": [float((sg * C[blow, q]).mean()) for q in range(4)],
           "p_sientan": float(hay.mean()),
           "tramo_sientan": int(np.median(primero[hay])) if hay.any() else None,
           "p_sientan_q4": float((gs[:, 6] > 0.5).mean()),
           "equipos": {}, "picks": []}

    for e in ("l", "v"):
        filas = []
        for i, (k, dd, pno) in enumerate(plan[e][:9]):
            fila = {"nombre": dd["nombre"], "mpg": dd["mpg"], "p_no": pno, "tit": dd["mpg"] >= 26}
            for tag, nom in (("c", "comp"), ("p", "blow")):
                r = res[nom][e]
                disp = r["juega"][:, i] > 0                               # solo cuentan las simulaciones en que juega
                fila["min_" + tag] = float(r["min"][disp, i].mean()) if disp.any() else 0.0
                fila["pts_" + tag] = float(r["est"]["PTS"][disp, i].mean()) if disp.any() else 0.0
            filas.append(fila)
        out["equipos"][ab[e]] = filas
        key = "picks_l" if e == "l" else "picks_v"
        idx_k = {x[0]: i for i, x in enumerate(plan[e])}
        for c in pr.get(key) or []:
            i = idx_k.get(c["k"])
            if i is None:
                continue
            pc = float((res["comp"][e]["est"][c["stat"]][:, i] > c["linea"]).mean())
            pb = float((res["blow"][e]["est"][c["stat"]][:, i] > c["linea"]).mean())
            out["picks"].append({"ab": ab[e], "nombre": c["nombre"], "stat": c["stat"], "linea": c["linea"],
                                 "conf": c["conf"], "p_comp": pc, "p_pal": pb})
    return out


def _html_paliza(rl, rv, pr) -> str:
    """Aviso de paliza (qué equipo la ganaría) y, desplegable, la simulación de cómo sería."""
    p_pal = pr.get("p_pal") or 0
    if p_pal < _AVISO_PALIZA:
        return ""
    p_l, p_v = pr.get("p_pal_l"), pr.get("p_pal_v")
    if p_l is None:
        p_l, p_v = _prob_paliza_lado(pr["margen"])
    (ag, pg), (ao, po) = ((rl, p_l), (rv, p_v)) if p_l >= p_v else ((rv, p_v), (rl, p_l))
    aviso = (f'<div class="pk-nota pal">⚠ Riesgo de paliza ({p_pal:.0%} de que se decida por {_MARGEN_PALIZA}+): la ganaría '
             f'<b>{_e(ag)}</b> ({pg:.0%}; que la gane {_e(ao)}: {po:.0%}). Los titulares podrían jugar menos y los picks '
             f'ya bajaron de confianza.')
    sim = pr.get("sim_pal")
    if not sim:
        return aviso + '</div>'
    gm, pm = sim["marcador"]
    vq = sim["ventaja_q"]
    if sim["tramo_sientan"] is not None and sim["p_sientan"] >= 0.5:
        sale = (f'Los titulares de <b>{_e(sim["lado"])}</b> se sientan <b>{_TRAMOS_TXT[sim["tramo_sientan"]]}</b> '
                f'(pasa en el {sim["p_sientan"]:.0%} de las palizas simuladas; el {sim["p_sientan_q4"]:.0%} ya no vuelve en el 4.º).')
    else:
        sale = f'Aun así, los titulares de <b>{_e(sim["lado"])}</b> suelen jugar casi todo el partido en la mayoría de las simulaciones.'
    narr = (f'Si ocurre, lo más típico es <b>{_e(sim["lado"])} {gm:.0f}–{pm:.0f} {_e(sim["otro"])}</b> '
            f'(+{gm - pm:.0f}). Ventaja de {_e(sim["lado"])} al final de cada cuarto: '
            + ", ".join(f"{v:+.0f}" for v in vq).replace("-", "−") + f'. {sale}')

    def delta(a, b, dec=1):
        d = b - a
        cl = "ok" if d >= 0.5 else "mal" if d <= -0.5 else ""
        return f'<span class="{cl}">{d:+.{dec}f}</span>'.replace("-", "−")

    tablas = []
    for ab, filas in sim["equipos"].items():
        trs = "".join(
            f'<tr><td class="n">{_e(f["nombre"])}{" ⚠" if f["p_no"] > 0 else ""}</td>'
            f'<td>{f["min_c"]:.0f}</td><td>{f["min_p"]:.0f}</td><td>{delta(f["min_c"], f["min_p"], 0)}</td>'
            f'<td>{f["pts_c"]:.1f}</td><td>{f["pts_p"]:.1f}</td><td>{delta(f["pts_c"], f["pts_p"])}</td></tr>'
            for f in filas)
        tablas.append(f'<div><div class="pk-tit">{_e(ab)} · minutos y puntos</div><table class="sp-t"><thead><tr><th></th>'
                      f'<th colspan="3">Min</th><th colspan="3">Pts</th></tr><tr><th></th><th>parejo</th><th>paliza</th><th>Δ</th>'
                      f'<th>parejo</th><th>paliza</th><th>Δ</th></tr></thead><tbody>{trs}</tbody></table></div>')
    picks = ""
    if sim["picks"]:
        its = "".join(
            f'<div class="pk-it {"alto" if p["p_pal"] >= 0.8 else "med" if p["p_pal"] >= 0.65 else "riesgo"}"><span><b>{_e(p["nombre"])}</b> '
            f'({_e(p["ab"])}) · Más de {p["linea"]:.1f} {_NOM_STAT[p["stat"]]}</span>'
            f'<span class="pk-p">{p["p_comp"]:.0%} → {p["p_pal"]:.0%}</span></div>' for p in sim["picks"])
        picks = (f'<div class="pk-tit" style="margin-top:12px">🎯 Tus picks: partido parejo → paliza (simulado)</div>'
                 f'<div class="pk-lista">{its}</div>')
    cuerpo = (f'<div class="sp-n">{narr}</div><div class="pk-cols">{"".join(tablas)}</div>{picks}'
              f'<div class="sp-f">Simulación de {sim["n_pal"]:,} palizas de {_e(sim["lado"])} frente a {sim["n_pal"]:,} partidos que '
              f'no se deciden por {_MARGEN_PALIZA}+. Usa los cuartos proyectados, las bajas (según su estado), la rotación habitual '
              f'de cada jugador y un corte de «partido decidido» que depende del tiempo que queda. Es una estimación, no una certeza.</div>')
    return (aviso + '</div>' + f'<details class="sp"><summary>🌊 Ver simulación de la paliza de {_e(sim["lado"])}</summary>'
            f'{cuerpo}</details>')


# --- Anclar el pronóstico al mercado y no olvidar a los underdogs ---------------------------------------------------
# El mercado ya sabe de alineaciones, lesiones y descanso, y suele acertar más que un modelo de 15 partidos. Por eso el margen
# final mezcla ambos, y del desvío del modelo en el total solo se conserva una parte (_ENCOGE_TOTAL).
_PESO_MERCADO = 0.85         # cuánto pesa el hándicap del mercado en el margen final (con 0.65 acertaba menos)
_ENCOGE_TOTAL = 0.10         # del desvío «modelo − línea» del total, se conserva este % (medido: casi no aporta)
_TOT_HAND, _TOT_B2B = 0.13, 0.85   # puntos que se suman al total por punto de hándicap sobre 6.5 y por equipo sin descanso: la
                                   # línea se queda corta en esos partidos (mitad de lo medido en dos temporadas, por prudencia)
_P_SORPRESA_ALERTA = 0.38    # desde esta probabilidad de que gane el underdog, se muestra la alerta
_SESGO_MIN_PARTIDOS = 10     # con tantos partidos resueltos en el historial se aprende el sesgo real del modelo


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _sesgo_total(difs):
    """Cuánto se aleja el total del modelo de la línea de forma sistemática (puntos; negativo = proyecta de menos).

    El modelo resta bajas y cansancio pero la línea ya los incluye, así que tiende a proyectar por debajo y a decir
    siempre «Menos». Si el historial de picks tiene 10+ partidos resueltos, se usa el sesgo real contra los totales
    jugados. Si no, el de la jornada (mediana de «modelo − línea» de 4+ partidos), aplicado al 80 %."""
    reg = _cargar_registro()
    res = [sum(r["final"]) - r["total_modelo"] for r in _para_medir(reg).values()
           if r.get("final") and r.get("total_modelo") is not None and r.get("v_modelo") == _VERSION_MODELO]
    if len(res) >= _SESGO_MIN_PARTIDOS:
        n = len(res)
        return -(sum(res) / n) * n / (n + 10)          # modelo − real, encogido con pocos partidos
    if len(difs) >= 4:
        s = sorted(difs)
        med = s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2
        return 0.8 * med
    return 0.0


def _con_mercado(pr, j, sesgo=0.0):
    """Igual que antes, pero guardado 10 min por partido: antes las simulaciones se rehacían en cada recarga de la página."""
    try:
        clave = (str(j.get("id")), str(j["local"]["id"]), str(j["visita"]["id"]), str(j.get("linea_txt") or ""),
                 str(j.get("linea_total") or ""), round(float(sesgo), 3), round(float(pr["margen"]), 4), round(float(pr["total"]), 4),
                 zlib.crc32(json.dumps([_lineas_casa(), j.get("props")], sort_keys=True).encode()), "v7-casa")      # otras líneas de la casa, otros picks
    except Exception:  # noqa: BLE001 — sin clave fiable se calcula como siempre
        return _con_mercado_calc(pr, j, sesgo)
    try:
        return _con_mercado_cache(pr, j, sesgo, clave)
    except Exception:  # noqa: BLE001 — si el resultado no se pudo guardar, se calcula directo
        log.exception("caché de _con_mercado")
        return _con_mercado_calc(pr, j, sesgo)


@st.cache_data(ttl=600, show_spinner=False)
def _con_mercado_cache(_pr, _j, _sesgo, clave):
    return _con_mercado_calc(_pr, _j, _sesgo)


def _con_mercado_calc(pr, j, sesgo=0.0):
    """Copia del pronóstico anclada a la línea: margen mezclado con el hándicap, total corregido por sesgo y encogido.

    Guarda lo del modelo puro (margen_modelo, total_modelo) y calcula el favorito, el underdog y la probabilidad
    de que gane el underdog. Sin línea de mercado se queda con lo del modelo."""
    p = dict(pr)
    L, V = j["local"], j["visita"]
    rl, rv = L["abrev"] or L["nombre"][:3].upper(), V["abrev"] or V["nombre"][:3].upper()
    mod_m, mod_t = pr["margen"], pr["total"]
    m, mkt = mod_m, None
    mh = _RE_HANDICAP.match(str(j.get("linea_txt") or "").strip())
    if mh and mh.group(1) in (rl, rv):
        v = float(mh.group(2))
        mkt = -v if mh.group(1) == rl else v           # margen esperado del local según el mercado
        m = (1 - _PESO_MERCADO) * mod_m + _PESO_MERCADO * mkt
    t = mod_t
    try:
        lt = float(j.get("linea_total") or 0)
    except (TypeError, ValueError):
        lt = 0.0
    if lt > 0:
        b2b = sum(bool((pr.get(k) or {}).get("b2b")) for k in ("fat_l", "fat_v"))
        t = lt + _ENCOGE_TOTAL * (mod_t - sesgo - lt) + _TOT_HAND * (abs(6.5 if mkt is None else mkt) - 6.5) + _TOT_B2B * (b2b - 0.35)
    fav_local = (mkt > 0) if mkt else (m >= 0)          # sin línea (o línea parejo) el favorito es el que da el modelo
    fm = m if fav_local else -m                         # margen proyectado del favorito
    p.update(margen_modelo=mod_m, total_modelo=mod_t, margen=m, total=t, pts_l=(t + m) / 2, pts_v=(t - m) / 2,
             p_local=_phi(m / _SD_MARGEN), p_pal=_prob_paliza(m), mkt_margen=mkt, fav_local=fav_local,
             fav_ab=rl if fav_local else rv, dog_ab=rv if fav_local else rl, p_sorpresa=_phi(-fm / _SD_MARGEN))
    # marcador en puntos enteros que cuadra con el total mostrado: local + visita = total redondeado (sin sumar 215 si el total dice 214)
    pl_i = round((t + m) / 2)
    p["pts_l"], p["pts_v"] = float(pl_i), float(round(t) - pl_i)
    p["cuartos"] = _cuartos_enteros(pr.get("cuartos"), p["pts_l"], p["pts_v"])     # cuartos que suman el marcador final mostrado
    p["p_pal_l"], p["p_pal_v"] = _prob_paliza_lado(m)      # quién ganaría la paliza: local o visita
    p["esc"] = _escenario_total(t, m, pr.get("res_tot"), lt if lt > 0 else None, j.get("id"))
    casas = ((lt + mkt) / 2, (lt - mkt) / 2) if lt > 0 and mkt is not None else (None, None)     # puntos de cada equipo según las casas
    p["picks_l"], p["picks_v"] = (_cerrar_picks(pr.get(k), pts, j.get("props")) for k, pts in zip(("cand_l", "cand_v"), casas))
    p["corr_l"], p["corr_v"] = _correlados(p["picks_l"], rl), _correlados(p["picks_v"], rv)
    try:      # todas las líneas en racha, sin filtrar por cuota ni %
        p["rachas_l"], p["rachas_v"] = (_rachas_equipo(pr.get(k), pts, j.get("props")) for k, pts in zip(("cand_l", "cand_v"), casas))
    except Exception:  # noqa: BLE001 — las rachas son un extra: sin ellas la tarjeta sale igual
        log.exception("no se pudieron calcular las líneas en racha")
        p["rachas_l"], p["rachas_v"] = [], []
    try:
        p["menos_l"], p["menos_v"] = (_picks_menos(pr.get(k), pts, j.get("props")) for k, pts in zip(("cand_l", "cand_v"), casas))
    except Exception:  # noqa: BLE001 — los «Menos de» son un extra: sin ellos la tarjeta sale igual
        log.exception("no se pudieron calcular los «Menos de» de jugadores")
        p["menos_l"], p["menos_v"] = [], []
    p["sim_pal"] = None
    if p["p_pal"] >= _AVISO_PALIZA:
        try:
            p["sim_pal"] = _sim_paliza(p, rl, rv, str(j.get("id") or ""))
        except Exception:  # noqa: BLE001 — la simulación es un extra: si falla, el aviso se muestra igual
            p["sim_pal"] = None
    try:    # simulación de jugadores y rotaciones (con el marcador final, ya anclado al mercado)
        p["sim_jug"] = sj.simular(p, rl, rv, str(j.get("id") or ""), j.get("id"))
    except Exception:  # noqa: BLE001 — otro extra: si falla, el resto de la tarjeta sigue igual
        p["sim_jug"] = None
    _anotar_simulacion(p, rl, rv)
    return p


def _anotar_simulacion(p, rl, rv):
    """Anota en cada pick lo que le da la simulación de este partido (p_sim).

    Es información: medido en 8.400 picks, bajar el % al de la simulación no acertaba más y dejaba fuera picks buenos."""
    for key, ab in (("picks_l", rl), ("picks_v", rv)):
        eq = ((p.get("sim_jug") or {}).get("equipos") or {}).get(ab) or {}
        psim = {(f["k"], c["stat"]): c["p"] for f in eq.get("filas", []) for c in f["picks"]}
        for c in p.get(key) or []:
            c["p_sim"] = psim.get((c["k"], c["stat"]))


def _lectura_handicap(pr, j):
    """Qué lado del hándicap conviene (favorito o underdog) y con qué probabilidad; None si no hay línea o está parejo."""
    L, V = j["local"], j["visita"]
    rl, rv = L["abrev"] or L["nombre"][:3].upper(), V["abrev"] or V["nombre"][:3].upper()
    m = _RE_HANDICAP.match(str(j.get("linea_txt") or "").strip())
    if not m or m.group(1) not in (rl, rv) or float(m.group(2)) == 0:
        return None
    ab, v = m.group(1), float(m.group(2))
    otro = rv if ab == rl else rl
    borde = (pr["margen"] if ab == rl else -pr["margen"]) + v        # >0: el equipo de la línea cubre
    p_ab = _phi(borde / _SD_MARGEN)
    pick, pick_v, p_lado = (ab, v, p_ab) if borde >= 0 else (otro, -v, 1 - p_ab)
    fav = ab if v < 0 else otro
    return {"ab": ab, "v": v, "borde": borde, "pick": pick, "pick_v": pick_v, "p": p_lado, "fav": fav,
            "dog": otro if v < 0 else ab, "dog_pick": pick != fav}


def _elegir_total(pr, linea):
    """Elige siempre un lado del total: (¿Más?, diferencia con la línea, probabilidad del lado elegido, ¿ajustado?)."""
    dif = pr["total"] - float(linea)
    p_mas = 0.5 * (1 + math.erf(dif / _SD_TOTAL / math.sqrt(2)))
    esc = pr.get("esc")
    if esc and esc.get("p_mas") is not None and abs((esc.get("lt") or 0) - float(linea)) < 1e-6:
        p_mas = esc["p_mas"]          # distribución real de totales (con cola derecha), no una campana simétrica
    mas = p_mas >= 0.5
    return mas, dif, (p_mas if mas else 1 - p_mas), abs(dif) < 2.5


_MARGEN_VALOR = 0.06     # una cuota solo tiene valor si supera la justa en este % (cubre el error del modelo)


_CUOTA_MIN, _CUOTA_MAX = 1.25, 1.90     # rango de cuota de los picks: en 917 partidos, con 1.35 acertaba el 72 %, con 1.25 el 79 % y con 1.20 el 81 %
_COMISION = 1.047                        # margen habitual de la casa (dos lados a 1.91)


def _cuota_estimada(p_mercado):
    return 1 / (max(p_mercado, 0.01) * _COMISION)


_HIST_N = 20                      # partidos que se miran hacia atrás (historial del hándicap y sorpresas)
_HIST_MIN = 8                     # con menos partidos que esto el historial no cuenta
_HIST_PRIOR = 20                  # «partidos de modelo» que pesan frente al historial (el modelo ya usa los últimos 15)
_HIST_DECAY = 0.94                # cada partido anterior pesa un 6 % menos
_HIST_TOPE = 0.10                 # lo máximo que el historial puede alejar la probabilidad de la del modelo
_HIST_SEDE = 1.4                  # los partidos en la misma sede de hoy (casa/visita) pesan un 40 % más
_FORMA_N = 5                      # «rendimiento actual»: últimos partidos
_FORMA_PESO, _FORMA_TOPE = 0.12, 2.0   # puntos de margen por cada punto de racha sobre su promedio (tope ±2.0)
_SORP_MIN = 5                     # partidos mínimos como favorito / no favorito para hablar de sorpresas


def _hist_margenes(fe, team_id, temps, serie, cajas, n=_HIST_N):
    """Últimos n partidos del equipo, del más antiguo al más reciente: [{m: margen, casa: ¿local?, fav: ¿era favorito?}].

    `fav` sale de la línea guardada del partido (None si no hay). Reutiliza los box scores ya descargados de la serie.
    Si algo falla devuelve [] y el pick se calcula solo con el modelo."""
    try:
        try:
            s = fe._serie_equipo(team_id, temps, n)
        except Exception:  # noqa: BLE001
            s = serie
        if len(s) < len(serie):
            s = serie
        tid = str(team_id)
        por_ev = {g["evento"]: c for g, c in zip(serie, cajas)}

        def caja(g):
            if g["evento"] in por_ev:
                return por_ev[g["evento"]]
            try:
                return fe._caja(g["evento"])
            except Exception:  # noqa: BLE001
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            cs = list(pool.map(caja, s))
        try:        # fecha y rival de cada partido (por si la serie no los trae)
            info = {x.get("evento"): x for x in fe._partidos(team_id, temps)}
        except Exception:  # noqa: BLE001
            info = {}
        out = []
        for g, c in zip(s, cs):
            if g.get("pf") is None or g.get("pc") is None:
                continue
            fav = None
            esp = (c or {}).get("spread_local")
            if esp is not None:
                es_local = c.get("home_id") == tid if c.get("home_id") else g.get("sede") == "home"
                e = esp if es_local else -esp
                fav = True if e > 0 else False if e < 0 else None
            gx = info.get(g.get("evento")) or {}
            try:
                f_ = fe._fecha_et(g.get("fecha") or gx.get("fecha"))
                f_ = f_.isoformat() if f_ else None
            except Exception:  # noqa: BLE001
                f_ = None
            out.append({"m": g["pf"] - g["pc"], "casa": g.get("sede") == "home", "fav": fav, "fecha": f_,
                        "rival": g.get("rival") or gx.get("rival") or "",
                        "rival_id": str(g.get("rival_id") or gx.get("rival_id") or "")})
        return out
    except Exception:  # noqa: BLE001
        log.exception("historial de márgenes falló")
        return []


def _cuando(fecha):
    """«8 nov 2026» a partir de una fecha ISO; «—» si no hay."""
    try:
        d = date.fromisoformat(str(fecha)[:10])
        return f"{d.day} {_MESES[d.month - 1]} {d.year}"
    except Exception:  # noqa: BLE001
        return "—"


def _res_margen(m):
    return f"perdió por {abs(m):.0f}" if m < 0 else f"ganó por {m:.0f}" if m > 0 else "empate"


def _detalle_hist(hist, falla):
    """[(fecha, resultado, rival, id del rival, ¿en casa?)] de los partidos de `hist` (del más antiguo al más reciente)
    en que `falla(g)` es cierto, del más reciente al más antiguo. Es lo que se despliega al abrir una fila del pick."""
    return [(_cuando(g.get("fecha")) if g.get("fecha") else "", _res_margen(g["m"]), g.get("rival") or "",
             g.get("rival_id") or "", bool(g.get("casa")))
            for g in reversed(hist or []) if falla(g)]


def _tasa(hist, h, signo, casa_hoy):
    """(tasa ponderada, peso total, veces, partidos): en cuántos partidos `signo·margen + h > 0` (cubre la línea h).

    Los partidos recientes pesan más y los de la misma sede de hoy un poco más todavía."""
    n = len(hist)
    sw = sk = 0.0
    k = 0
    for i, g in enumerate(hist):
        w = _HIST_DECAY ** (n - 1 - i) * (_HIST_SEDE if g["casa"] == casa_hoy else 1.0)
        ok = signo * g["m"] + h > 0
        sw += w
        sk += w * ok
        k += ok
    return (sk / sw if sw else None), sw, k, n


def _forma(hist):
    """Rendimiento actual: récord y margen medio de los últimos _FORMA_N partidos frente a su promedio de _HIST_N."""
    if len(hist) < _HIST_MIN:
        return None
    rec = hist[-_FORMA_N:]
    return {"g": sum(1 for x in rec if x["m"] > 0), "p": sum(1 for x in rec if x["m"] < 0),
            "rec": sum(x["m"] for x in rec) / len(rec), "base": sum(x["m"] for x in hist) / len(hist), "n": len(rec)}


def _ajuste_forma(fx, fy):
    """Puntos de margen a favor del equipo X por llevar mejor racha que el rival Y (respecto a lo que cada uno suele hacer).

    Es pequeño a propósito: el modelo ya usa los últimos 15 partidos y las casas ya cotizan la racha."""
    if not fx or not fy:
        return 0.0
    d = _FORMA_PESO * ((fx["rec"] - fx["base"]) - (fy["rec"] - fy["base"]))
    return max(-_FORMA_TOPE, min(_FORMA_TOPE, d))


def _sorpresas(hist):
    """((perdió como favorito, partidos como favorito), (ganó sin ser favorito, partidos sin serlo)) con la línea de cada día."""
    fav = [x for x in hist if x["fav"] is True]
    dog = [x for x in hist if x["fav"] is False]
    return (sum(1 for x in fav if x["m"] < 0), len(fav)), (sum(1 for x in dog if x["m"] > 0), len(dog))


def _medio(x):
    """Valor absoluto de `x` llevado al .5 más cercano (7.9 → 7.5, 8.1 → 8.5): un hándicap siempre termina en .5, sin empate posible."""
    return math.floor(abs(x)) + 0.5


def _sd_handicap(pr):
    """Desviación del margen para NUESTRA probabilidad: la base (_SD_MARGEN) más la incertidumbre de los jugadores dudosos.

    Un jugador «questionable» o «day-to-day» juega o no juega: si es una estrella, el partido puede ser muy distinto según
    lo que pase. Se suma su varianza (puntos que vale si falta, al cuadrado, por p·(1-p)). Los «out» confirmados no suman
    porque ya están descontados del margen."""
    var = _SD_MARGEN ** 2
    for clave in ("bajas_l", "bajas_v"):
        for _, est, pts in pr.get(clave) or []:
            e = str(est).lower()
            q = 1.0 if "out" in e else next((v for k, v in _PROB_BAJA.items() if k in e), 0.5)
            if 0 < q < 1:
                var += (pts / q) ** 2 * q * (1 - q)
    return math.sqrt(var)


def _prob_historial(pr, lec, rl, rv, ab, h, p_mod, fx, fy):
    """Historial real de la línea `h` para el equipo `ab`, y la probabilidad que saldría de mezclarlo con la del modelo.

    Esa mezcla no es el % del pick: medido en 917 partidos acertaba menos que el modelo solo. Sirve de información y para
    descartar al favorito cuando historial y modelo no coinciden.

    - cuántas veces `ab` cubrió esa línea y cuántas veces su rival dejó cubrirla (últimos _HIST_N, recientes pesan más),
      cada tasa encogida hacia el modelo con _HIST_PRIOR partidos para que 15 partidos no manden solos;
    - sorpresas: si el favorito suele caerse o el no favorito suele ganar, se mueve un poco la probabilidad (tope ±3 %).
    Devuelve (probabilidad, filas para la tarjeta, etiqueta de confianza)."""
    es_loc = ab == rl
    rival = rv if es_loc else rl
    hx, hy = (pr.get("mh_l") or [], pr.get("mh_v") or []) if es_loc else (pr.get("mh_v") or [], pr.get("mh_l") or [])
    tx, wx, kx, nx = _tasa(hx, h, 1, es_loc)
    ty, wy, ky, ny = _tasa(hy, h, -1, not es_loc)
    partes, filas = [], []
    if tx is not None and nx >= _HIST_MIN:
        partes.append((wx * tx + _HIST_PRIOR * p_mod) / (wx + _HIST_PRIOR))
        filas.append((f"{ab} cubrió {h:+g}", f"{kx} de {nx}", _detalle_hist(hx, lambda g: not (g["m"] + h > 0))))
    if ty is not None and ny >= _HIST_MIN:
        partes.append((wy * ty + _HIST_PRIOR * p_mod) / (wy + _HIST_PRIOR))
        filas.append((f"{rival} dejó cubrir", f"{ky} de {ny}", _detalle_hist(hy, lambda g: not (-g["m"] + h > 0))))
    p = sum(partes) / len(partes) if partes else p_mod
    # enfrentamientos oficiales directos (últimas temporadas): ¿se habría dado esta línea?
    h2h = pr.get("h2h_hist")
    if h2h is None:
        h2h = pr.get("h2h") or []
    if h2h:
        mx = [(x["pl"] - x["pv"]) if es_loc else (x["pv"] - x["pl"]) for x in h2h]
        fallos = [(x, m) for x, m in zip(h2h, mx) if m + h <= 0]      # del más reciente al más antiguo
        det = [(_cuando(x.get("fecha")), _res_margen(m), rival, "", (x.get("sede") == "home") == es_loc) for x, m in fallos]
        filas.append((f"Cara a cara · {ab} {h:+g}", f"{sum(1 for m in mx if m + h > 0)} de {len(mx)}", det))
        if len(fallos) > 1:
            peor = min(m for _, m in fallos)
            filas.append(("Mayor diferencia en contra", f"{abs(peor):.0f} pts" if peor < 0 else "—"))
    # sorpresas: el favorito de hoy (según las casas) y el no favorito de hoy
    fav_ab, dog_ab = lec["fav"], lec["dog"]
    h_fav = (pr.get("mh_l") if fav_ab == rl else pr.get("mh_v")) or []
    h_dog = (pr.get("mh_l") if dog_ab == rl else pr.get("mh_v")) or []
    (a, b), (c, d) = _sorpresas(h_fav)[0], _sorpresas(h_dog)[1]
    if b >= _SORP_MIN and d >= _SORP_MIN:
        s = 0.5 * ((a / b - 0.30) + (c / d - 0.30))             # >0: equipos propensos a la sorpresa
        adj = max(-0.03, min(0.03, 0.12 * s))
        p += -adj if ab == fav_ab else adj
        filas.append((f"{fav_ab} cayó de favorito", f"{a} de {b}", _detalle_hist(h_fav, lambda g: g["fav"] is True and g["m"] < 0)))
        filas.append((f"{dog_ab} ganó de no favorito", f"{c} de {d}", _detalle_hist(h_dog, lambda g: g["fav"] is False and g["m"] > 0)))
    disc = bool(partes) and abs(p - p_mod) > _HIST_TOPE        # historial y modelo dicen cosas muy distintas
    p = max(0.05, min(0.95, max(p_mod - _HIST_TOPE, min(p_mod + _HIST_TOPE, p))))   # el historial no mueve más de ±10 %
    if p_mod >= 0.76 and not disc:
        etq = ("Alta", "alta")
    elif p_mod >= 0.70:
        etq = ("Media", "media")
    else:
        etq = ("Baja", "baja")
    return p, filas, etq


# --- Pick de hándicap del FAVORITO: solo se ofrece si pasa una revisión a fondo ------------------------------------
_FAV_P_MIN = 0.72          # probabilidad mínima para ofrecer al favorito
_FAV_DISC_MAX = 0.08       # modelo e historial no pueden diferir más que esto en el favorito
_FAV_BAJA_PTS = 3.0        # una baja dudosa del favorito que reste esto o más (juega o no juega) lo descarta
_FAV_FORMA_MIN = -4.0      # si rinde 4+ pts de margen por debajo de su promedio en los últimos 5, se descarta


def _cands_handicap(pr, j, lec):
    """Un candidato por lado (local y visita): la línea con más ventaja cuya cuota estimada no baje de _CUOTA_MIN.

    La cuota se calcula desde la línea principal de las casas. La probabilidad parte de nuestro margen (bajas, descanso,
    viaje, ritmo, ventaja de local), mezclado con la línea de las casas y corregido por la racha de ambos equipos."""
    rl = j["local"]["abrev"] or j["local"]["nombre"][:3].upper()
    rv = j["visita"]["abrev"] or j["visita"]["nombre"][:3].upper()
    sd = _sd_handicap(pr)
    f_l, f_v = _forma(pr.get("mh_l") or []), _forma(pr.get("mh_v") or [])
    out = []
    for ab, margen in ((rl, pr["margen"]), (rv, -pr["margen"])):
        base = lec["v"] if ab == lec["ab"] else -lec["v"]       # hándicap principal de las casas para este lado
        fx, fy = (f_l, f_v) if ab == rl else (f_v, f_l)
        margen_f = margen + _ajuste_forma(fx, fy)               # racha actual de este equipo contra la del rival
        h = math.floor(base) + 12.5
        while h > base - 3:
            cuota = _cuota_estimada(_phi((h - base) / _SD_MARGEN))
            if cuota >= _CUOTA_MIN:
                if cuota <= _CUOTA_MAX:
                    p_mod = _phi((margen_f + h) / sd)
                    p_hist, filas, etq = _prob_historial(pr, lec, rl, rv, ab, h, p_mod, fx, fy)
                    h = math.floor(h) + 0.5                              # el hándicap siempre termina en .5
                    out.append({"ab": ab, "v": h, "p": p_mod, "cuota": cuota, "min": max(_CUOTA_MIN, 1 / p_mod),
                                "lado": "local" if ab == rl else "visita", "p_hist": p_hist, "filas": filas, "etq": etq,
                                "ajuste_forma": margen_f - margen, "fav": ab == lec["fav"]})
                break
            h -= 1
    return out


def _revision_favorito(pr, j, c):
    """Revisión a fondo del pick del favorito: lista de (qué se comprobó, ¿pasó?). Se ofrece solo si pasan TODAS."""
    rl = j["local"]["abrev"] or j["local"]["nombre"][:3].upper()
    es_loc = c["ab"] == rl
    mm = pr.get("margen_modelo", pr["margen"])                   # margen del modelo puro, sin mezclar con el mercado
    mm_lado = mm if es_loc else -mm
    bajas = pr.get("bajas_l" if es_loc else "bajas_v") or []
    graves = [n for n, est, pts in bajas if "out" not in str(est).lower() and pts >= _FAV_BAJA_PTS]
    f = _forma((pr.get("mh_l") if es_loc else pr.get("mh_v")) or [])
    dif_forma = (f["rec"] - f["base"]) if f else None
    return [
        (f"Probabilidad de al menos {_FAV_P_MIN:.0%}", c["p"] >= _FAV_P_MIN),
        ("El modelo puro (sin mercado) también lo cubre", mm_lado + c["v"] > 0),
        ("Modelo e historial coinciden", abs(c["p_hist"] - c["p"]) <= _FAV_DISC_MAX),
        ("Sin baja dudosa de peso en el favorito", not graves),
        ("Racha reciente estable", dif_forma is None or dif_forma >= _FAV_FORMA_MIN),
        ("Sorpresa del rival poco probable", (pr.get("p_sorpresa") or 0) < _P_SORPRESA_ALERTA),
    ]


def _picks_handicap(pr, j):
    """(pick principal, pick del favorito). El principal es el lado con más probabilidad (casi siempre el underdog con
    puntos de ventaja). El del favorito es None si no hay línea, si ya es el principal o si no pasa la revisión a fondo."""
    lec = _lectura_handicap(pr, j)
    if not lec:
        return None, None
    cands = _cands_handicap(pr, j, lec)
    mejor = max(cands, key=lambda c: c["p"], default=None)
    fav = next((c for c in cands if c["fav"]), None)
    if not fav or fav is mejor:
        return mejor, None
    pruebas = _revision_favorito(pr, j, fav)
    if not all(ok for _, ok in pruebas):
        return mejor, None
    fav = dict(fav, filas=list(fav["filas"]) + [("Revisión a fondo", f"{len(pruebas)} de {len(pruebas)} ✔")])
    return mejor, fav


def _alt_handicap(pr, j):
    """UN solo pick de hándicap: el lado (local o visita) y la línea con más probabilidad de cubrirse, con cuota ESTIMADA
    dentro del rango [_CUOTA_MIN, _CUOTA_MAX]; None sin línea."""
    return _picks_handicap(pr, j)[0]


def _alt_handicap_fav(pr, j):
    """Hándicap del favorito, solo si su probabilidad es buena y pasa la revisión a fondo; si no, None (no se ofrece)."""
    return _picks_handicap(pr, j)[1]


def _fav_descartado(pr, j):
    """(candidato del favorito, pruebas que no pasó) cuando el favorito se evaluó y NO se ofrece; None si se ofrece o no aplica."""
    lec = _lectura_handicap(pr, j)
    if not lec:
        return None
    cands = _cands_handicap(pr, j, lec)
    mejor = max(cands, key=lambda c: c["p"], default=None)
    fav = next((c for c in cands if c["fav"]), None)
    if not fav or fav is mejor:
        return None
    fallos = [t for t, ok in _revision_favorito(pr, j, fav) if not ok]
    return (fav, fallos) if fallos else None


_PESO_MODELO_TOTAL = 0.5    # la proyección del pick de total = 50 % modelo + 50 % línea de la casa (la casa suele acertar más)
_MAX_DESVIO_TOTAL = 6.0     # si el modelo se aleja más de esto de la línea, no se recomienda: ahí suele fallar el modelo


def _total_mezclado(pr, linea):
    """(proyección mezclada con la línea de la casa, desvío del modelo respecto a la línea)."""
    lt = float(linea)
    desv = pr["total"] - lt
    return lt + _PESO_MODELO_TOTAL * desv, desv


def _alt_total(pr, linea):
    """Total alternativo (Más o Menos) con cuota ESTIMADA dentro del rango. Usa la proyección mezclada con la línea de la
    casa y no da pick si el modelo se aleja demasiado de ella."""
    lt = float(linea)
    tot, desv = _total_mezclado(pr, lt)
    if abs(desv) > _MAX_DESVIO_TOTAL:
        return None
    mas = tot > lt
    signo = 1 if mas else -1
    x = math.floor(lt) + 0.5 - signo * 18          # parte en la línea más fácil y se acerca a la principal
    for _ in range(40):
        cuota = _cuota_estimada(_phi(signo * (lt - x) / _SD_TOTAL))
        if cuota >= _CUOTA_MIN:
            prob = _phi(signo * (tot - x) / _SD_TOTAL)
            return {"mas": mas, "v": x, "p": prob, "cuota": cuota, "min": max(_CUOTA_MIN, 1 / prob), "tot_mezcla": tot} if cuota <= _CUOTA_MAX else None
        x += signo
    return None


def _explica_linea(ab, v) -> str:
    """Cuándo se cumple el hándicap, en palabras: +13.5 → «pierde por 13 o menos (o gana)»; -5.5 → «gana por 6 o más»."""
    if abs(v) < 1:
        return f"Se cumple si {ab} gana"
    if v > 0:
        return f"Se cumple si {ab} gana o pierde por {math.floor(v):.0f} o menos"
    return f"Se cumple si {ab} gana por {math.ceil(-v):.0f} o más"


def _cuota_hand(j, lec, ab):
    """(«DraftKings: WSH +10.5», cuota) del hándicap que ofrece la casa a ese equipo; None si no publica la cuota."""
    cu = j.get("cuotas") or {}
    c = (cu.get("sp") or {}).get("local" if ab == (j["local"]["abrev"] or j["local"]["nombre"][:3].upper()) else "visita")
    return (f'{cu.get("prov")}: {ab} {lec["v"] if ab == lec["ab"] else -lec["v"]:+g}', c) if c else None


def _cuota_total(j, mas):
    """(«DraftKings: más de 230.5», cuota) del total que ofrece la casa; None si no publica la cuota."""
    cu = j.get("cuotas") or {}
    c = cu.get("over" if mas else "under")
    return (f'{cu.get("prov")}: {"más" if mas else "menos"} de {float(j["linea_total"]):g}', c) if c else None


# Ícono del mercado junto al resultado de cada partido del historial (fútbol): tarjetas, pelota, banderín de córner, diana y remate.
_SVG_ICO = '<svg class="pr-ico" viewBox="0 0 16 16" width="13" height="13" aria-hidden="true" focusable="false">{}</svg>'
_ICONO_HIST = {k: _SVG_ICO.format(v) for k, v in {
    "gol": '<circle cx="8" cy="8" r="6.9" fill="#fff" stroke="#1e293b" stroke-width="1"/>'
           '<path d="M8 4.7l3 2.2-1.15 3.55h-3.7L5 6.9z" fill="#1e293b"/>'
           '<path d="M8 4.7V1.2M11 6.9l3.3-1.1M9.85 10.45l2.05 2.85M6.15 10.45l-2.05 2.85M5 6.9L1.7 5.8" stroke="#1e293b" stroke-width="1"/>',
    "tarjeta": '<rect x="2.6" y="2.6" width="7.4" height="10.4" rx="1.3" fill="#ef4444" transform="rotate(-12 6.3 7.8)"/>'
               '<rect x="6" y="2.4" width="7.4" height="10.4" rx="1.3" fill="#facc15" transform="rotate(9 9.7 7.6)"/>',
    "corner": '<path d="M4.2 14.6V1.6" stroke="#e2e8f0" stroke-width="1.5" stroke-linecap="round"/>'
              '<path d="M4.9 2h8.4l-2.3 3.1 2.3 3.1H4.9z" fill="#fb923c"/>',
    "puerta": '<circle cx="8" cy="8" r="6.6" fill="#fff"/><circle cx="8" cy="8" r="4.6" fill="#ef4444"/>'
              '<circle cx="8" cy="8" r="2.6" fill="#fff"/><circle cx="8" cy="8" r="1.1" fill="#ef4444"/>',
    "remate": '<path d="M1.2 6.2h4M.8 9h3.6M1.6 11.8h3" stroke="#94a3b8" stroke-width="1.2" stroke-linecap="round"/>'
              '<circle cx="10.4" cy="8.6" r="4.9" fill="#fff" stroke="#1e293b" stroke-width="1"/>'
              '<path d="M10.4 6.2l2.1 1.5-.8 2.5H9.1l-.8-2.5z" fill="#1e293b"/>',
}.items()}


def _escudo_ok(url):
    """URL de escudo apta para un <img>: https o insignia SVG en base64, sin comillas ni paréntesis."""
    url = str(url or "")
    return (url.startswith("https://") or url.startswith("data:image/svg+xml;base64,")) and not any(ch in url for ch in "\"'()<> \\")


def _sub_pick(a, filas, conf=None, extra=None, titulo_extra="Historial y cara a cara", expl="", ids=None, logos=None, casa=None):
    """Cuerpo ordenado de un pick: probabilidad grande con etiqueta de confianza y barra, filas etiqueta/valor y cuotas.

    `casa` = (texto, cuota) de la línea que publica la casa; la del pick es otra línea, más fácil, y su cuota se estima desde esa."""
    p = max(0.0, min(1.0, a["p"]))
    def _item(d):
        """Un partido donde falló: [escudo] vs/@ RIVAL · fecha  →  [ícono] resultado.

        d = (fecha, resultado, rival, id del rival, ¿en casa?, ¿acertó?, escudo, ícono); los dos últimos son opcionales (los trae el
        fútbol): con escudo directo no hace falta el id, y sin escudo queda un hueco del mismo tamaño para que las filas sigan alineadas."""
        fecha, res = d[0], d[1]
        rv_ab = d[2] if len(d) > 2 else ""
        rid = (d[3] if len(d) > 3 and d[3] else (ids or {}).get(rv_ab))
        casa = d[4] if len(d) > 4 else None
        acierto = len(d) > 5 and d[5]
        logo = str(d[6]) if len(d) > 6 and d[6] else (str((logos or {}).get(str(rid), "")) if rid else "")
        esc_ = (f'<span class="pr-hesc"><img src="{_e(logo)}" alt="" loading="lazy"></span>' if _escudo_ok(logo)
                else '<span class="pr-hesc vacio"></span>' if len(d) > 6 else "")
        ico = _ICONO_HIST.get(d[7], "") if len(d) > 7 else ""
        quien = (f'<span class="pr-vs">{"vs" if casa else "@"}</span><span class="pr-rv" title="{_e(rv_ab)}">{_e(rv_ab)}</span>' if rv_ab else "")
        cuando = f'<span class="pr-fd">{_e(fecha)}</span>' if fecha else ""
        izq = esc_ + quien + cuando or '<span class="pr-fd">Partido</span>'
        if not ico:
            return f'<span class="pr-hf pr-hs{" ok" if acierto else ""}"><i>{izq}</i><span>{_e(res)}</span></span>'
        # con ícono: la cifra aparte de la palabra («14» · «córners»), para que en una tarjeta angosta quede solo ícono y cifra
        m = re.fullmatch(r"(\d+(?:-\d+)?) (.+)", str(res))
        valor = f"<b>{_e(m[1])}</b> <small>{_e(m[2])}</small>" if m else f"<b>{_e(res)}</b>"   # el espacio, por si falta el estilo
        return (f'<span class="pr-hf pr-hs pr-hi{" ok" if acierto else ""}"><i>{izq}</i>'
                f'<span title="{_e(res)}">{ico}{valor}</span></span>')

    def medida(v):
        """Las filas «12 de 20» llevan la proporción (--r) y su nivel para dibujar debajo una barra fina (el fútbol la usa; la NBA no
        tiene estilo para ella y se ve igual que antes). El texto no cambia. "" en las demás filas."""
        m = re.fullmatch(r"(\d+) de (\d+)", str(v))
        if not m or not int(m[2]):
            return ""
        r = min(1.0, int(m[1]) / int(m[2]))
        return f' pr-hr {"hi" if r >= 0.6 else "mid" if r >= 0.4 else "lo"}" style="--r:{r * 100:.0f}%'

    def fila(k, v, det=None):
        if not det:
            return f'<span class="pr-hf{medida(v)}"><i>{_e(k)}</i><span>{_e(str(v))}</span></span>'
        # fila desplegable: al abrirla se ven los partidos donde falló (fecha · rival y por cuántos puntos)
        items = "".join(_item(d) for d in det)
        return (f'<details class="pr-hdx"><summary class="pr-hf{medida(v)}"><i>{_e(k)}</i><span>{_e(str(v))}</span></summary>'
                f'<span class="pr-hdd">{items}</span></details>')
    linea = f' {a["ab"]} {a["v"]:+g}' if "ab" in a else f' {"más" if a["mas"] else "menos"} de {a["v"]:g}' if "mas" in a else ""      # «ambos anotan» no lleva número
    f = "".join(fila(*t) for t in list(filas) + [(f"Cuota estimada{linea}", f'{a["cuota"]:.2f}')])
    if casa:
        f = f'<span class="pr-hf cr"><i>{_e(casa[0])}</i><span>{casa[1]:.2f}</span></span>' + f
    ex = (f'<span class="pr-hh">{_e(titulo_extra)}</span><span class="pr-hfs sin">' + "".join(fila(*t) for t in extra) + "</span>"
          if extra else "")
    chip = f'<span class="pr-hc {conf[1]}">Confianza {_e(conf[0].lower())}</span>' if conf else ""
    return (f'<span class="pr-hp"><strong>{p:.0%}</strong><span class="pr-hp-t">de probabilidad</span></span>'
            f'{f"<span class=pr-hcw>{chip}</span>" if chip else ""}'
            f'<span class="pr-hbar"><i style="width:{p * 100:.0f}%"></i></span>'
            f'{f"<span class=pr-hx>{_e(expl)}</span>" if expl else ""}'
            f'<span class="pr-hfs">{f}</span>{ex}')


def _nota_alt(a):
    """Texto bajo el pick: probabilidad, cuota estimada y desde cuánto conviene tomarlo."""
    conviene = (f'tómalo solo si pagan entre {a["min"]:.2f} y {_CUOTA_MAX:.2f}' if a["min"] <= _CUOTA_MAX
                else "no compensa dentro de tu rango")
    return (f'{a["p"]:.0%} de probabilidad estimada<span class="pr-cu">💰 Cuota estimada {a["cuota"]:.2f}</span>'
            f'<span class="pr-cu">{conviene}</span>')


def _cuota_pick(conf):
    """(cuota justa, cuota mínima con valor) en formato decimal a partir de la probabilidad estimada."""
    p = max(min(conf, 0.99), 0.05)
    return 1 / p, (1 + _MARGEN_VALOR) / p


def _txt_cuota(cuota, p, que=""):
    """Una línea simple: lo que paga la casa y si la apuesta conviene (misma vara de 6 % que el evaluador de cuotas)."""
    if not cuota or not p:
        return ""
    ev = p * cuota - 1
    if ev >= _MARGEN_VALOR:
        veredicto = "✅ Buena apuesta"
    elif ev >= 0:
        veredicto = "➖ Apuesta justa"
    else:
        veredicto = "❌ No conviene"
    return f'<span class="pr-cu">💰 Paga {cuota:.2f} &nbsp;·&nbsp; {veredicto}</span>'


def _grado_pick(c):
    """Fuerte / Medio / Arriesgado según la probabilidad; con duda de jugar o pocos partidos nunca es «Fuerte»."""
    if c["conf"] >= 0.68 and not c.get("riesgo") and (c.get("ana") or {}).get("n", 0) >= 12:
        return "Fuerte"
    return "Medio" if c["conf"] >= 0.64 else "Arriesgado"


def _casa_jug(c, menos=False) -> str:
    """«DraftKings: 21+ paga 1.87»: la línea que publica la casa para ese jugador; '' si no hay."""
    k = c.get("casa")
    if not k:
        return ""
    return (f'{nba_cuotas.CASA_JUG}: {math.ceil(k["linea"])}+ paga <span class="cu-r">{k["mas"]:.2f}</span>'
            + (f' · menos de {k["linea"]:g} paga <span class="cu-r">{k["menos"]:.2f}</span>' if menos else ""))


def _html_analisis(c) -> str:
    """Desplegable con el razonamiento del pick: por qué la línea es viable, qué puede fallar y qué cuota la hace rentable."""
    a = c.get("ana")
    if not a:
        return ""
    nom, lin = _NOM_STAT[c["stat"]], c["linea"]
    vals, n = a["vals"], a["n"]
    pro = [f'Sin ajustes, superó {lin:.1f} {nom} en <b>{sum(v > lin for v in vals)} de sus últimos {n}</b> partidos; '
           f'últimos 5: {", ".join(f"{v:.0f}" for v in vals[-5:])} (su peor de los últimos 10: {min(vals[-10:]):.0f}).',
           f'Hoy se esperan <b>{a["mu"]:.1f}</b> {nom} contra la línea {lin:.1f} (su promedio es {sum(vals) / n:.1f}).']
    rol = "titular" if a["titular"] else "de rotación"
    est = ""
    if a.get("cv_min") is not None:
        est = ", minutos muy estables" if a["cv_min"] <= 0.15 else ", minutos bastante estables" if a["cv_min"] <= 0.25 else ", minutos algo variables"
    pro.append(f'Rol: {rol}, {a["mpg"]:.0f} min por partido{est}; probabilidad de jugar {a["p_juega"]:.0%}.')
    if c.get("razones"):
        pro.append("Qué cambia hoy: " + "; ".join(_e(f"{t} ({_signo(d)})") for t, d in c["razones"]) + ".")
    if c.get("casa"):
        p_casa = mj.prob_sobre(a["mu"], c["stat"], c["casa"]["linea"]) * a["p_juega"]
        pro.append(f'{_casa_jug(c, True)}. A esa línea de la casa le damos <b>{p_casa:.0%}</b>.')
    if c.get("p_sim") is not None:
        pro.append(f'La simulación de este partido (quinteto, minutos y bajas) da <b>{c["p_sim"]:.0%}</b> de superar la línea.')
    con = []
    if c.get("riesgo"):
        con.append("tiene duda de jugar: si no juega, el pick se pierde.")
    if a["p_pal"] >= 0.2:
        con.append(f'riesgo de paliza ({a["p_pal"]:.0%}): los titulares podrían descansar el 4.º cuarto.')
    if n < 12:
        con.append(f'muestra corta: solo {n} partidos.')
    if a["mu"] - lin < 0.5 * a["sd"]:
        con.append("margen justo sobre la línea: un partido algo flojo basta para perderla.")
    if a.get("cv_min") is not None and a["cv_min"] > 0.25:
        con.append("sus minutos varían entre partidos.")
    con.append("una lesión o falta temprana durante el partido no se puede prever.")
    justa, minima = _cuota_pick(c["conf"])
    g = _grado_pick(c)
    return (f'<details class="pk-ana"><summary>🧠 Análisis del pick <span class="gr {g}">{g}</span></summary><div class="an">'
            f'<h5>Por qué la línea es viable</h5><ul>{"".join(f"<li>{x}</li>" for x in pro)}</ul>'
            f'<h5>Qué puede salir mal</h5><ul>{"".join(f"<li class=no>{x}</li>" for x in con)}</ul>'
            f'<div class="cu">💰 Probabilidad estimada <b>{c["conf"]:.0%}</b> → cuota justa <b>{justa:.2f}</b>. '
            f'Solo tiene valor si la casa paga <b>{minima:.2f} o más</b> (+{_MARGEN_VALOR:.0%} sobre la justa); '
            f'si paga menos, no compensa aunque el pick sea probable.</div></div></details>')


def _html_escenario(rl, rv, pr) -> str:
    """Rango realista del total, probabilidad de partidos de muchos puntos y cómo sería uno (con los jugadores que más suben)."""
    e = pr.get("esc")
    if not e:
        return ""
    lt = e.get("lt")
    celdas = []
    if lt:
        celdas += [(f"Más de {lt:.1f}", e["p_mas"]), (f"{lt + 10:.0f}+ pts", e["p_mas10"]), (f"{lt - 10:.0f} o menos", e["p_menos10"])]
    celdas += [("240+ pts", e["p240"]), ("250+ pts", e["p250"]), ("210 o menos", e["p210"])]
    grid = "".join(f'<div><b>{v:.0%}</b><span>{_e(k)}</span></div>' for k, v in celdas)
    m = e["m"]
    sc = lambda tot: f'{_e(rl)} {(tot + m) / 2:.0f} – {(tot - m) / 2:.0f} {_e(rv)} ({tot:.0f})'
    mot = pr.get("motivos_tot") or []
    rit = pr.get("ritmo")
    if rit and rit["cat"] != "normal":
        mot = [f'ritmo {rit["cat"]}: {rit["pos"]:.1f} posesiones esperadas'] + mot
    h2h = pr.get("h2h") or []
    if h2h:
        mot.append("cara a cara este año: " + ", ".join(f'{g["pl"] + g["pv"]:.0f}' for g in h2h[-3:]) + " pts totales")
    # jugadores que más suben si el partido se dispara: lo que la simulación les da, escalado al total de ese escenario
    jug = ""
    sim = pr.get("sim_jug")
    if sim and e["p50"] > 0:
        k = e["alto"] / max(pr["total"], 1.0)
        partes = []
        for ab in (rl, rv):
            eq = (sim.get("equipos") or {}).get(ab)
            if not eq:
                continue
            top = sorted((f for f in eq["filas"] if f["p_juega"] >= 0.5), key=lambda f: -f["est"]["PTS"][0])[:3]
            partes.append(f'<b>{_e(ab)}</b>: ' + ", ".join(f'{_e(f["nombre"].split()[-1])} {f["est"]["PTS"][0] * k:.0f} pts' for f in top))
        if partes:
            jug = f'<h5>Anotadores si se dispara</h5><div>{" · ".join(partes)}</div>'
    cuerpo = (f'<div class="esc-g">{grid}</div>'
              f'<h5>Cómo sería</h5><ul><li>Se dispara (25 % de los casos más altos): <b>{sc(e["alto"])}</b></li>'
              f'<li>Se apaga (25 % de los más bajos): <b>{sc(e["bajo"])}</b></li>'
              f'<li>Lo más típico: total de {e["p50"]:.0f}</li></ul>'
              + (f'<h5>Qué empuja los puntos</h5><ul>{"".join(f"<li>{_e(x)}</li>" for x in mot)}</ul>' if mot else "")
              + jug +
              '<div class="esc-n">Las probabilidades salen de cómo variaron de verdad los totales de estos dos equipos, no de una campana '
              'simétrica: por eso un 130-125 tiene su sitio.</div>')
    return (f'<details class="sp esc"><summary>🔥 Escenarios de puntos · rango realista {e["p10"]:.0f}–{e["p90"]:.0f} '
            f'(80 % de los casos)</summary><div class="esc-b">{cuerpo}</div></details>')


def _html_picks(rl, rv, pr, ids=None, logos=None) -> str:
    """Dos columnas (local y visita) con los picks más seguros de puntos, rebotes, asistencias y triples."""
    ids, logos = ids or {}, logos or {}

    def col(ab, picks, notas, corr, menos=None):
        if picks:
            items = []
            for c in picks:
                clase = "riesgo" if c["riesgo"] else "alto" if c["conf"] >= 0.9 else "med"
                etq = c.get("etq") or []
                sube = f' <em>({_e(" · ".join(etq))})</em>' if etq else ""
                aviso = " ⚠" if c["riesgo"] else ""
                enlace = ' <span class="pk-cor" title="Depende de lo mismo que otro pick">🔗</span>' if c.get("corr") else ""
                a = c.get("asist")
                sub = (f'<span class="pk-as {a["nivel"]}">🅰 {_e(a["txt"])}'
                       + '</span>') if a else ""
                real = bool(c.get("cuota_casa"))
                cu = c["cuota_casa"] if real else c.get("cuota_est") or _cuota_estimada(c["conf"])
                nota = ("Línea y cuota reales de la casa" if real else "Cuota calculada desde la línea que publica la casa" if c.get("casa")
                        else "Línea y cuota estimadas (la casa aún no publica la línea de este jugador)")
                if c.get("casa") and not real:
                    sub += f'<span class="pk-casa">{_casa_jug(c, True)}</span>'
                ficha = f'<span class="pk-cu{"" if real else " est"}" title="{nota}">cuota <b>{"" if real else "~"}{cu:.2f}</b></span>'
                items.append(f'<div class="pk-it {clase}" title="{nota}"><span><b>{_e(c["nombre"])}</b>{aviso} · Más de {"~" if c.get("linea_est") else ""}{c["linea"]:.1f} '
                             f'{_NOM_STAT[c["stat"]]}{sube}{enlace}{sub}{_html_analisis(c)}</span>'
                             f'<span class="pk-rc"><span class="pk-p">{c["conf"]:.0%}</span>{ficha}</span></div>')
            cuerpo = f'<div class="pk-lista">{"".join(items)}</div>'
        else:
            cuerpo = '<div class="pk-vacio">Sin picks con suficiente confianza a la línea de la casa.</div>'
        if menos:
            filas_m = "".join(
                f'<div class="pk-it med" title="Cuota real de {nba_cuotas.CASA_JUG}. Valor esperado {c["conf"] * c["cuota_casa"] - 1:+.0%}">'
                f'<span><b>{_e(c["nombre"])}</b> · Menos de {c["linea"]:g} {_NOM_STAT[c["stat"]]}</span>'
                f'<span class="pk-rc"><span class="pk-p">{c["conf"]:.0%}</span>'
                f'<span class="pk-cu">cuota <b>{c["cuota_casa"]:.2f}</b></span></span></div>' for c in menos)
            cuerpo += f'<div class="pk-nota">📉 «Menos de» con valor (cuota real)</div><div class="pk-lista">{filas_m}</div>'
        cuerpo += "".join(f'<div class="pk-nota">{n}</div>' for n in notas)
        cuerpo += "".join(f'<div class="pk-nota cor">{n}</div>' for n in corr)
        esc = _escudo_hist(ab, ids.get(ab), logos) if logos else ""     # escudo al lado del nombre (el mismo del historial)
        return f'<div><div class="pk-tit hx-t">{esc}<span>🎯 {_e(ab)} · picks más seguros</span></div>{cuerpo}</div>'

    pal = _html_paliza(rl, rv, pr) + _html_escenario(rl, rv, pr)
    return (f'<div class="pk"><div class="pk-cols">'
            f'{col(rl, pr.get("picks_l"), pr.get("notas_l", []), pr.get("corr_l", []), pr.get("menos_l"))}'
            f'{col(rv, pr.get("picks_v"), pr.get("notas_v", []), pr.get("corr_v", []), pr.get("menos_v"))}'
            f'</div>{pal}</div>')


def _pill(txt, clase=""):
    return f'<span class="cx-pill {clase}">{_e(txt)}</span>'


def _html_fatiga(ab, f, aj, ids=None, logos=None) -> str:
    """Una tarjetita por equipo: escudo chico, tres datos (descanso, partidos en 7 días, viaje) y avisos si hay cansancio."""
    escudo = _img_escudo(ab, ids, logos)
    if not f:
        return (f'<div class="fv-eq"><div class="fv-id">{escudo}<span>{_e(ab)}</span></div>'
                '<div class="fv-nd"><em>sin datos de calendario</em></div></div>')
    d = f["desc"]
    ajuste = '<span class="fv-aj">' + f"ajuste {aj:+.1f} pts".replace("-", "−") + "</span>" if aj else ""
    mets = []
    if d is None:
        mets.append('<div class="fv-m"><b>—</b><small>descanso</small></div>')
    else:
        cl = "mal" if f["b2b"] else "bien" if d >= 2 else ""
        mets.append(f'<div class="fv-m {cl}"><b>{d} {"día" if d == 1 else "días"}</b><small>descanso</small></div>')
    mets.append(f'<div class="fv-m {"med" if f["g7"] >= 4 else ""}"><b>{f["g7"]}</b><small>partidos en 7 días</small></div>')
    if f["km"] >= 300:
        km = f'{f["km"]:,.0f}'.replace(",", ".")
        dh = f' · {f["dh"]:+d} h'.replace("-", "−") if f["dh"] else ""
        mets.append(f'<div class="fv-m {"med" if f["km"] >= _KM_VIAJE_LARGO else ""}"><b>{km} km</b><small>viaje{dh}</small></div>')
    else:
        mets.append('<div class="fv-m"><b>—</b><small>sin viaje largo</small></div>')
    tags = []
    if f["b2b"]:
        tags.append(_pill("Back-to-back", "mal"))
    if f["tres4"]:
        tags.append(_pill("3.º partido en 4 noches", "mal"))
    if f["gira"] >= 3:
        tags.append(_pill(f'{f["gira"]}.º partido de gira', "med"))
    return (f'<div class="fv-eq"><div class="fv-id">{escudo}<span>{_e(ab)}</span>{ajuste}</div>'
            f'<div class="fv-met">{"".join(mets)}</div>'
            + (f'<div class="fv-tags">{"".join(tags)}</div>' if tags else "") + '</div>')


_RT_MIN, _RT_MAX = 94.0, 106.0   # extremos de la escala del ritmo (posesiones por partido)
_RT_RAPIDO, _RT_LENTO = _RITMO_LIGA + 1.5, _RITMO_LIGA - 1.5


def _cat_ritmo(v):
    return "rápido" if v >= _RT_RAPIDO else "lento" if v <= _RT_LENTO else "normal"


def _html_ritmo(rit, rl, rv, ids=None, logos=None):
    """Tarjeta «Ritmo esperado»: posesiones del partido en una escala lento–normal–rápido, el ritmo habitual de cada equipo con su
    escudo, qué significa en juego (ataques rápidos o de media cancha, tiros, puntos) y el ajuste que recibe cada equipo."""
    pos, cat = rit["pos"], rit["cat"]
    pct = lambda v: max(2.0, min(98.0, (v - _RT_MIN) / (_RT_MAX - _RT_MIN) * 100))
    clase = {"rápido": "bien", "lento": "mal"}.get(cat, "")
    dif_total = (pos - _RITMO_LIGA) * 2 * 1.15          # ~1.15 puntos por posesión y dos equipos
    # Solo se muestra si el ritmo mueve el total al menos 3 puntos: con menos, es un dato casi irrelevante
    n_pts = round(abs(dif_total))
    aprox = (f'<span class="rt-ap">Unos <b>{n_pts} puntos {"más" if dif_total > 0 else "menos"}</b> en total que un partido de ritmo normal</span>'
             if abs(dif_total) >= 3 else "")
    top = (f'<div class="rt-top"><div class="rt-num"><b>{pos:.1f}</b><small>posesiones por equipo</small></div>'
           f'<span class="cx-pill {clase}">{cat.capitalize()}</span></div>{aprox}')
    escala = (f'<div class="rt-esc"><div class="rt-pista"><i class="z l"></i><i class="z n"></i><i class="z r"></i>'
              f'<i class="liga" style="left:{pct(_RITMO_LIGA):.1f}%"></i><i class="punto {clase}" style="left:{pct(pos):.1f}%"></i></div>'
              '<div class="rt-eje"><span>Lento</span><span>Normal</span><span>Rápido</span></div></div>')

    def fila(ab, m):
        c = _cat_ritmo(m)
        txt = {"rápido": "juega rápido", "lento": "juega lento", "normal": "ritmo normal"}[c]
        return (f'<div class="rt-eq">{_img_escudo(ab, ids, logos)}<b>{_e(ab)}</b><span class="rt-v">{m:.1f}</span>'
                f'<em class="{ {"rápido": "bien", "lento": "mal"}.get(c, "") }">{txt}</em></div>')
    equipos = fila(rl, rit["m_l"]) + fila(rv, rit["m_v"])

    if cat == "rápido":
        expl = ("Se esperan <b>muchas posesiones</b>: más contraataques y ataques rápidos, más tiros y más puntos por equipo. "
                "Suele favorecer los «más de» de puntos, triples, rebotes y asistencias.")
    elif cat == "lento":
        expl = ("Se esperan <b>pocas posesiones</b>: más ataques en media cancha y juego pausado, menos tiros y menos puntos. "
                "Suele favorecer los «menos de» y castiga las líneas altas.")
    else:
        expl = ("Ritmo <b>cercano al promedio de la liga</b>: no se espera un partido especialmente veloz ni lento, "
                "así que el ritmo no inclina las líneas hacia ningún lado.")
    if abs(rit["m_l"] - rit["m_v"]) >= 3:
        rapido, lento = (rl, rv) if rit["m_l"] > rit["m_v"] else (rv, rl)
        expl += (f' <b>{_e(rapido)}</b> prefiere correr y <b>{_e(lento)}</b> frenar el juego: lo normal es que se juegue en un punto medio, '
                 'y quien imponga su estilo gana ventaja.')

    ajustes = []
    for ab, f in ((rl, rit["f_l"]), (rv, rit["f_v"])):
        if abs(f - 1) >= 0.02:
            ajustes.append(f'<span class="rt-aj">{_img_escudo(ab, ids, logos)}{_e(ab)} ' + f'{f - 1:+.0%}'.replace("-", "−") + '</span>')
    aj = ('<div class="rt-ajs"><span>Ajuste en las cifras esperadas</span>' + "".join(ajustes) + '</div>' if ajustes
          else '<div class="rt-ajs"><span>Sin ajuste notable en las cifras esperadas</span></div>')
    return ('<div class="cx-b rt"><div class="cx-h">⏱ Ritmo esperado</div>' + top + escala
            + f'<div class="rt-eqs">{equipos}</div><div class="rt-txt">{expl}</div>{aj}'
            + '<div class="rt-nota">Posesión = cada vez que un equipo ataca. Promedio de la liga: '
              f'{_RITMO_LIGA:.1f} por 48 min.</div></div>')


_ESC_FAV = (3, 2, -2, -3)   # escenario «el favorito arranca fuerte»: puntos que gana el favorito en cada cuarto (y pierde el rival)


def _escenario_favorito(ql, qv):
    """Cuartos si el favorito arranca fuerte: domina los dos primeros cuartos y el rival acorta en la 2.ª mitad.

    En cada cuarto el favorito suma lo que el rival resta, así que el total del cuarto y el marcador final NO cambian: solo
    cambia quién domina y cuándo. Devuelve (ql2, qv2, favorito_es_local) o None si algún cuarto quedaría demasiado bajo."""
    fav_local = sum(ql) >= sum(qv)
    f, o = (ql, qv) if fav_local else (qv, ql)
    nf, no = [f[k] + d for k, d in enumerate(_ESC_FAV)], [o[k] - d for k, d in enumerate(_ESC_FAV)]
    if min(nf + no) < 10:
        return None
    return (nf, no, True) if fav_local else (no, nf, False)


def _tabla_cuartos(rl, rv, ql, qv, ids=None, logos=None, clase=""):
    """Tabla de cuartos: escudo chico y sigla de cada equipo, un número por cuarto (más fuerte quien gana ese cuarto) y el total."""
    def fila(ab, q, otro):
        celdas = "".join(f'<span class="{"w" if a > b else ""}">{a}</span>' for a, b in zip(q, otro))
        return f'<span class="eq">{_img_escudo(ab, ids, logos)}<b>{_e(ab)}</b></span>{celdas}<span class="t">{sum(q)}</span>'
    cab = '<span></span>' + "".join(f'<span class="h">{k}.º</span>' for k in range(1, 5)) + '<span class="h t">Total</span>'
    return f'<div class="cq-t {clase}">{cab}{fila(rl, ql, qv)}{fila(rv, qv, ql)}</div>'


def _pie_descanso(rl, rv, ql, qv):
    """«Al descanso: ORL +1 (55–54) · 109 pts entre ambos» a partir de los dos primeros cuartos."""
    a, b = sum(ql[:2]), sum(qv[:2])
    quien = f"{_e(rl)} +{a - b}" if a > b else f"{_e(rv)} +{b - a}" if b > a else "empatados"
    return f'<div class="cq-pie">Al descanso: <b>{quien}</b> <em>({a}–{b})</em> · {a + b} pts entre ambos</div>'


def _lectura_fatiga(rl, rv, fl, fv):
    """(equipo con ventaja de frescura o None, texto) comparando descanso, carga de 7 días, viaje y back-to-back; None sin datos."""
    if not fl or not fv:
        return None
    razon = {rl: [], rv: []}
    dl, dv = fl["desc"], fv["desc"]
    if dl is not None and dv is not None and dl != dv:
        n = abs(dl - dv)
        razon[rl if dl > dv else rv].append(f'descansó {n} día{"s" if n != 1 else ""} más')
    dg = fl["g7"] - fv["g7"]
    if dg:
        razon[rl if dg < 0 else rv].append(f'jugó {abs(dg)} partido{"s" if abs(dg) != 1 else ""} menos en 7 días')
    dk = fl["km"] - fv["km"]
    if abs(dk) >= 500:
        razon[rl if dk < 0 else rv].append(f'viajó {abs(dk):,.0f} km menos'.replace(",", "."))
    for ab, f, otro in ((rl, fl, rv), (rv, fv, rl)):
        if f["b2b"]:
            razon[otro].append(f'{ab} juega back-to-back')
        elif f["tres4"]:
            razon[otro].append(f'{ab} juega su 3.º partido en 4 noches')
    nl, nv = len(razon[rl]), len(razon[rv])
    if nl == nv == 0:
        return None, "Llegan en condiciones parecidas: el cansancio no inclina el partido hacia ningún lado."
    if nl == nv:
        return None, f'Ventajas repartidas. <b>{_e(rl)}</b>: {_e("; ".join(razon[rl]))}. <b>{_e(rv)}</b>: {_e("; ".join(razon[rv]))}.'
    fav = rl if nl > nv else rv
    return fav, f'<b>{_e(fav)}</b> llega más fresco: {_e("; ".join(razon[fav]))}.'


def _html_lectura_fatiga(rl, rv, fl, fv, ids=None, logos=None, hay_ajuste=False):
    """Cierre de «Descanso y viaje»: quién llega más fresco y cómo mide la app el cansancio (para no dejar la tarjeta vacía)."""
    lec = _lectura_fatiga(rl, rv, fl, fv)
    out = ""
    if lec:
        fav, texto = lec
        marca = _img_escudo(fav, ids, logos) if fav else '<span class="fv-bal">⚖️</span>'
        out += f'<div class="fv-lec">{marca}<div>{texto}</div></div>'
    def quienes(cond, pts):
        """Chips con el escudo de cada equipo al que le aplica hoy este ajuste; «ninguno» si no le toca a nadie."""
        eq = [ab for ab, f in ((rl, fl), (rv, fv)) if f and cond(f)]
        if not eq:
            return '<span class="fv-q no">Ninguno</span>', False
        chips = "".join(f'<span class="fv-q">{_img_escudo(ab, ids, logos)}{_e(ab)} <em>' + f'{pts:+.1f} pts'.replace("-", "−") + '</em></span>' for ab in eq)
        return chips, True

    filas = []
    for pill, txt, cond, pts in (
            (_pill("Back-to-back", "mal"), "2 noches seguidas", lambda f: f["b2b"], _AJ_B2B),
            (_pill("3 en 4 noches", "mal"), "3.º partido en 4 noches", lambda f: f["tres4"], _AJ_3EN4),
            (_pill("Viaje largo", "med"), f'{_KM_VIAJE_LARGO:,.0f}+ km, poco descanso'.replace(",", "."),
             lambda f: f["km"] >= _KM_VIAJE_LARGO and f["desc"] is not None and f["desc"] <= 1, _AJ_VIAJE)):
        quien, aplica = quienes(cond, pts)
        # si no le toca a nadie, la fila queda en una sola línea (atenuada); solo si aplica se agregan los equipos afectados
        # una sola línea: etiqueta + texto + a quién le toca hoy (equipos con escudo, o «Ninguno»)
        filas.append(f'<div class="fv-rf{" on" if aplica else ""}"><div class="fv-rf-a">{pill}<span>{txt}</span>'
                     f'<span class="fv-rf-q">{quien}</span></div></div>')
    out += ('<div class="fv-ref"><div class="fv-ref-t">Ajustes por cansancio · a quién le toca hoy</div>' + "".join(filas)
            + ('<div class="fv-ref-n">El marcador y los picks del equipo cansado ya incluyen este ajuste.</div>' if hay_ajuste else "")
            + '</div>')
    return out


_MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
_H2H_MAX = 5   # partidos que se listan; el resumen usa todos los encontrados


def _temporada_de(iso):
    """'2026-03-12' -> '2025-26' (las temporadas empiezan en septiembre)."""
    try:
        d = date.fromisoformat(iso)
    except Exception:  # noqa: BLE001
        return "—"
    ini = d.year if d.month >= 9 else d.year - 1
    return f"{ini}-{str(ini + 1)[2:]}"


def _img_escudo(ab, ids, logos, tam="s"):
    """Escudo del equipo (`ab` = abreviatura) dentro de una cajita de tamaño fijo (tam «s» = chico, «g» = algo mayor).

    La cajita fija el tamaño y recorta lo que sobre, así ninguna regla global de imágenes de la página puede agrandarlo.
    Sin URL segura se muestra la sigla en un círculo."""
    logo = str((logos or {}).get(str((ids or {}).get(ab)), ""))
    if logo.startswith("https://") and not any(c in logo for c in "\"'()<> \\"):
        return f'<span class="h2-lg {tam}"><img src="{_e(logo)}" alt=""></span>'
    return f'<span class="h2-lg h2-sin {tam}">{_e(ab[:3])}</span>'


def _html_h2h(h2h, rl, rv, ids=None, logos=None):
    """Tarjeta «Cara a cara»: victorias de cada equipo con sus escudos, barra de reparto, promedios y los últimos
    enfrentamientos por temporada. En cada partido el equipo de la IZQUIERDA es el local y el de la DERECHA la visita.
    `h2h` viene del más reciente al más antiguo, desde la mirada del local de hoy (rl) contra la visita de hoy (rv)."""
    cab = '<div class="cx-b h2"><div class="cx-h">⚔️ Cara a cara <span class="h2-sub">enfrentamientos oficiales</span></div>'
    if not h2h:
        return cab + f'<div><em>{_e(rl)} y {_e(rv)} no se han enfrentado en las últimas {_TEMP_H2H} temporadas.</em></div></div>'
    n = len(h2h)
    gl = sum(1 for x in h2h if x["pl"] > x["pv"])
    gv = n - gl
    tot = sum(x["pl"] + x["pv"] for x in h2h) / n
    marg = sum(x["pl"] - x["pv"] for x in h2h) / n
    marg_txt = (f'{_e(rl)} +{marg:.1f}' if marg > 0 else f'{_e(rv)} +{-marg:.1f}' if marg < 0 else "parejos")
    cab += (f'<div class="h2-marc"><div class="h2-eq">{_img_escudo(rl, ids, logos, "g")}<span>{_e(rl)}</span></div>'
            f'<div class="h2-num"><b class="l">{gl}</b><i>–</i><b class="v">{gv}</b></div>'
            f'<div class="h2-eq">{_img_escudo(rv, ids, logos, "g")}<span>{_e(rv)}</span></div></div>'
            f'<div class="h2-bar"><i class="l" style="width:{gl / n * 100:.0f}%"></i><i class="v" style="width:{gv / n * 100:.0f}%"></i></div>'
            f'<div class="h2-chips"><span>{n} partido{"s" if n != 1 else ""} · últimas {_TEMP_H2H} temporadas</span>'
            f'<span>Total promedio <b>{tot:.0f}</b></span><span>Margen medio <b>{marg_txt}</b></span></div>')
    filas, temp_ant = [], None
    for x in h2h[:_H2H_MAX]:
        t = _temporada_de(x["fecha"])
        if t != temp_ant:
            filas.append(f'<div class="h2-temp"><span>{t}</span></div>')
            temp_ant = t
        local_hoy_en_casa = x["sede"] == "home"                 # ¿jugó de local el equipo que hoy es local?
        izq, der = (rl, rv) if local_hoy_en_casa else (rv, rl)    # izquierda = local de ESE partido
        p_izq, p_der = (x["pl"], x["pv"]) if local_hoy_en_casa else (x["pv"], x["pl"])
        gana_izq = p_izq > p_der
        gana_rl = x["pl"] > x["pv"]
        try:
            d = date.fromisoformat(x["fecha"]); fecha = f"{d.day} {_MESES[d.month - 1]}"
        except Exception:  # noqa: BLE001
            fecha = x["fecha"]
        filas.append(
            f'<div class="h2-fila {"l" if gana_rl else "v"}"><span class="h2-fecha">{fecha}</span>'
            f'<span class="h2-m"><span class="h2-lado izq {"g" if gana_izq else "p"}">{_img_escudo(izq, ids, logos)}'
            f'<em>{_e(izq)}</em><b>{p_izq}</b></span><i>–</i>'
            f'<span class="h2-lado der {"p" if gana_izq else "g"}"><b>{p_der}</b><em>{_e(der)}</em>{_img_escudo(der, ids, logos)}</span></span>'
            f'<span class="h2-tot">{p_izq + p_der}<small>pts</small></span></div>')
    extra = f'<div class="h2-mas">y {n - _H2H_MAX} más en el resumen</div>' if n > _H2H_MAX else ""
    return (cab + "".join(filas) + extra + _html_h2h_extra(h2h, rl, rv)
            + '<div class="h2-nota">Izquierda: local del partido · derecha: visita</div></div>')


def _html_h2h_extra(h2h, rl, rv) -> str:
    """Resumen bajo la lista del cara a cara, en cuatro recuadros: ventaja de local, racha, mayor victoria y partido más reñido."""
    n = len(h2h)
    if n < 3:
        return ""

    def fecha(x):
        try:
            d = date.fromisoformat(x["fecha"])
            return f"{d.day} {_MESES[d.month - 1]} {str(d.year)[2:]}"
        except Exception:  # noqa: BLE001
            return x["fecha"]

    local_gana = sum((x["pl"] > x["pv"]) == (x["sede"] == "home") for x in h2h)
    quien = rl if h2h[0]["pl"] > h2h[0]["pv"] else rv
    k = 0
    for x in h2h:
        if (rl if x["pl"] > x["pv"] else rv) != quien:
            break
        k += 1
    grande = max(h2h, key=lambda x: abs(x["pl"] - x["pv"]))
    cerrado = min(h2h, key=lambda x: abs(x["pl"] - x["pv"]))
    nom = lambda x: rl if x["pl"] > x["pv"] else rv
    tiles = (
        f'<div><small>El local gana</small><b>{local_gana} de {n}</b><em>{local_gana / n:.0%} de los cruces</em></div>'
        f'<div><small>Racha actual</small><b>{_e(quien)} \u00d7{k}</b><em>{"victorias seguidas" if k > 1 else "última victoria"}</em></div>'
        f'<div><small>Mayor victoria</small><b>{_e(nom(grande))} +{abs(grande["pl"] - grande["pv"])}</b><em>{fecha(grande)}</em></div>'
        f'<div><small>Más reñido</small><b>{_e(nom(cerrado))} +{abs(cerrado["pl"] - cerrado["pv"])}</b><em>{fecha(cerrado)}</em></div>')
    return f'<div class="h2x"><div class="h2-temp"><span>Resumen del cruce</span></div><div class="h2x-s">{tiles}</div></div>'


def _fmt_fecha(iso):
    try:
        return date.fromisoformat(iso).strftime("%d/%m")
    except Exception:  # noqa: BLE001
        return iso


def _sg(x, dec=1) -> str:
    """Número con signo y el menos tipográfico (+3.2 / −1.5)."""
    return f"{x:+.{dec}f}".replace("-", "\u2212")


def _rec(b) -> str:
    return f'{b["g"]}-{b["p"]}'


def _html_forma(rl, rv, prof) -> str:
    """Forma actual: récord y diferencial de los últimos 5 frente a toda la ventana, racha y rendimiento en la sede de hoy."""
    filas = []
    for ab, lado in ((rl, "l"), (rv, "v")):
        f = (prof.get(lado) or {}).get("forma")
        if not f:
            filas.append(f'<div class="cx-f"><b>{_e(ab)}</b> <em>sin partidos suficientes</em></div>')
            continue
        u5, tot, sede = f["u5"], f["total"], f["sede"]
        pills = [_pill(f'Últ. 5: {_rec(u5)}', "bien" if u5["g"] >= 4 else "mal" if u5["g"] <= 1 else "")]
        if f["tendencia"] == "alza":
            pills.append(_pill("\u25B2 en alza", "bien"))
        elif f["tendencia"] == "baja":
            pills.append(_pill("\u25BC a la baja", "mal"))
        if f["racha"] and f["racha"]["n"] >= 2:
            r = f["racha"]
            texto = f'{r["n"]} {"victorias" if r["gano"] else "derrotas"} seguidas'
            pills.append(_pill(texto, "bien" if r["gano"] else "mal"))
        detalle = (f'Diferencial últ. 5: <b>{_sg(u5["dif"])}</b> pts por partido · en {tot["n"]}: {_rec(tot)} ({_sg(tot["dif"])})')
        if sede:
            lugar = "en casa" if f["es_local"] else "de visita"
            detalle += f' · {lugar}: {_rec(sede)} ({_sg(sede["dif"])})'
        eficiencia = ""
        if u5["ortg"] is not None and tot["ortg"] is not None:
            # en defensa menos es mejor: la flecha se invierte para que verde siempre signifique «mejor que su ventana»
            eficiencia = (f'<div class="pf-s">Por 100 posesiones · ataque <b>{u5["ortg"]:.1f}</b>{_flecha(u5["ortg"] - tot["ortg"], 2.0)}'
                          f' · defensa <b>{u5["drtg"]:.1f}</b>{_flecha(tot["drtg"] - u5["drtg"], 2.0)}</div>')
        filas.append(f'<div class="cx-f"><b>{_e(ab)}</b>{"".join(pills)}</div><div class="pf-s">{detalle}</div>{eficiencia}')
    return ('<div class="cx-b"><div class="cx-h">\U0001F4CA Forma actual</div>' + "".join(filas)
            + '<div class="pf-s"><em>Flechas verdes: mejor que su promedio de la ventana (en defensa, menos puntos permitidos).</em></div></div>')


def _spark(ult) -> str:
    """Mini barras con los puntos de sus últimos partidos (la última, más oscura)."""
    if not ult:
        return ""
    tope = max([p for p, _ in ult] + [1])
    barras = "".join(f'<i title="{p:.0f} pts" style="height:{max(12, round(100 * p / tope))}%"></i>' for p, _ in ult)
    return f'<span class="pf-sp" aria-hidden="true">{barras}</span>'


def _flecha(d, umbral, dec=1) -> str:
    if d is None or abs(d) < umbral:
        return ""
    clase, simbolo = ("pf-up", "\u25B2") if d > 0 else ("pf-dn", "\u25BC")
    return f' <span class="{clase}">{simbolo} {_sg(d, dec)}</span>'


def _html_foco(rl, rv, prof, ids=None, logos=None) -> str:
    """Los jugadores más usados, en tabla: rostro, nombre, puntos de los últimos 5 frente a su promedio, cambio y forma."""
    def cambio(d, umbral):
        if d is None or abs(d) < umbral:
            return '<span class="fc-c"></span>'
        return f'<span class="fc-c {"up" if d > 0 else "dn"}">{"\u25B2" if d > 0 else "\u25BC"} {_sg(abs(d))[1:]}</span>'

    cols = []
    for ab, lado in ((rl, "l"), (rv, "v")):
        lista = (prof.get(lado) or {}).get("foco")
        tid = (ids or {}).get(ab)
        fotos = _fotos_plantel(tid) if tid and lista else {}
        absorben = {normalizar(str(b.get("nombre", ""))): b.get("absorben") or []
                    for b in (prof.get(lado) or {}).get("bajas") or []}      # quién absorbe a cada lesionado
        filas = [f'<div class="fc-eq">{_img_escudo(ab, ids, logos, "s")}<span>{_e(ab)}</span></div>']
        if not lista:
            filas.append('<div class="pf-s"><em>sin partidos suficientes</em></div>')
        else:
            filas.append('<div class="fc-r fc-h"><span>Jugador</span><span>Prom. actual</span>'
                         '<span>Antes</span><span>Cambio</span><span class="fc-sp-h"></span></div>')
        for j in lista or []:
            est = str(j["estado"] or "")
            fuera = "out" in est.lower()
            pill = _pill("Fuera" if fuera else "Duda", "mal" if fuera else "med") if est else ""
            ult5 = f'{j["ppg5"]:.1f}' if j["g5"] else "—"
            mins = f'{(j["mpg5"] if j["g5"] else j["mpg"]):.0f}'
            dm = _flecha(j["d_min"], 3.0, 0) if j["g5"] else ""
            rep_html = ""
            if est:
                for k, a in enumerate((absorben.get(normalizar(j["nombre"])) or [])[:2]):
                    dp = (f'<span class="fc-c up">{_sg(a["d_pts"])} pts</span>' if a.get("d_pts") is not None
                          else '<span class="fc-c"></span>')
                    dmn = f' · {_sg(a["d_min"], 0)} min' if a.get("d_min") is not None else ""
                    rol = ("Lo reemplaza" if fuera else "Si no juega, lo reemplaza") if k == 0 else "También absorbe"
                    rep_html += (f'<div class="fc-r fc-sub"><span class="fc-j">'
                                 f'{_cara_mini(a["nombre"], fotos.get(normalizar(a["nombre"])))}'
                                 f'<span class="fc-t"><b title="{_e(a["nombre"])}">{_e(a["nombre"])}</b>'
                                 f'<small>{rol}{dmn}</small></span></span>'
                                 f'<span></span><span></span>{dp}<span class="fc-s"></span></div>')
            filas.append(f'<div class="fc-w"><div class="fc-r{" fuera" if fuera else ""}">'
                         f'<span class="fc-j">{_cara(j["nombre"], fotos.get(normalizar(j["nombre"])))}'
                         f'<span class="fc-t"><b title="{_e(j["nombre"])}">{_e(j["nombre"])}</b>'
                         f'<small>{pill}<span>{mins} min{dm}</span></small></span></span>'
                         f'<span class="fc-p">{ult5}</span><span class="fc-a">{j["ppg"]:.1f}</span>'
                         f'{cambio(j["d_pts"], 2.0)}<span class="fc-s">{_spark(j["ult"])}</span></div>{rep_html}</div>')
        cols.append(f'<div>{"".join(filas)}</div>')
    return ('<div class="cx-b ancho"><div class="cx-h">\U0001F525 Jugadores en foco</div>'
            f'<div class="pf-2 fc">{"".join(cols)}</div>'
            '<div class="pf-s fc-nota"><em>Prom. actual: puntos por partido en sus últimos 5. Antes: su promedio anterior. '
            '<span class="pf-up">Verde</span>: rinde por encima · <span class="pf-dn">rojo</span>: por debajo. '
            'Cambio: cuánto sube o baja ahora. Si un jugador está fuera o en duda, debajo aparece quién absorbe sus puntos y minutos. Las barras muestran sus últimos partidos (la más oscura es el más reciente).</em></div></div>')


def _clase_estado(estado) -> str:
    e = str(estado).lower()
    return "mal" if "out" in e or "doubtful" in e else "med" if e else ""


def _html_baja(b) -> str:
    estado = _pill(b["estado"], _clase_estado(b["estado"])) if b["estado"] else ""
    lesion = f' <em>{_e(b["lesion"])}</em>' if b["lesion"] else ""
    lineas = [f'<div>\U0001FA7A <b>{_e(b["nombre"])}</b> {estado}{lesion}</div>']
    info = []
    if b["larga"]:
        info.append("fuera de larga duración: no aparece en sus últimos partidos")
    else:
        info.append(f'{b["ppg"]:.1f} pts · {b["mpg"]:.0f} min')
        k = b["fuera_n"]
        info.append(f'lleva {k} partido{"s" if k != 1 else ""} sin jugar' if k else "jugó el último partido")
    if b["puede_volver"]:
        info.append("podría volver hoy: revisa sus minutos")
    if b["regreso"]:
        info.append(f'regreso estimado: {_e(b["regreso"])}')
    lineas.append(f'<div class="pf-s">{" · ".join(info)}</div>')
    con, sin = b["con"], b["sin"]
    if con and sin:
        cae = con["dif"] - sin["dif"]
        if sin["n"] < npf.MIN_MUESTRA_VEREDICTO:
            veredicto = f'<em>muestra pequeña ({sin["n"]} partidos sin él): sin conclusión</em>'
        else:
            veredicto = (f'<span class="pf-dn">cae {cae:.1f} pts de diferencia sin él</span>' if cae >= 3
                         else f'<span class="pf-up">rinde {abs(cae):.1f} pts mejor sin él</span>' if cae <= -3 else "casi no cambia sin él")
        lineas.append(f'<div class="pf-s">Sin él: <b>{_rec(sin)}</b> ({_sg(sin["dif"])}) en {sin["n"]} · con él: <b>{_rec(con)}</b> '
                      f'({_sg(con["dif"])}) en {con["n"]} · {veredicto}</div>')
    if b["absorben"]:
        quienes = ", ".join(f'{_e(a["nombre"])} {_sg(a["d_pts"])} pts ({_sg(a["d_min"], 0)} min)' for a in b["absorben"])
        lineas.append(f'<div class="pf-s">Lo absorben: {quienes}</div>')
    return f'<div class="pf-b">{"".join(lineas)}</div>'


def _html_regreso(r) -> str:
    hace = f'regresó hace {r["desde"]} partido{"s" if r["desde"] != 1 else ""}'
    pills = [_pill(hace, "med")]
    if r["limitado"]:
        pills.append(_pill("minutos limitados", "mal"))
    perdidos = f'al menos {r["perdidos"]}' if r["desde_antes_ventana"] else f'{r["perdidos"]}'
    mins = f'{r["min_desde"]:.0f} min desde que volvió'
    if r["min_antes"]:
        mins += f' (antes {r["min_antes"]:.0f})'
    lineas = [f'<div>\u21A9\uFE0F <b>{_e(r["nombre"])}</b> {"".join(pills)}</div>',
              f'<div class="pf-s">Se perdió {perdidos} partidos · {mins} · {r["ppg_desde"]:.1f} pts</div>']
    if r["equipo_sin"] and r["equipo_desde"]:
        lineas.append(f'<div class="pf-s">Equipo: {_rec(r["equipo_desde"])} ({_sg(r["equipo_desde"]["dif"])}) desde su vuelta · '
                      f'{_rec(r["equipo_sin"])} ({_sg(r["equipo_sin"]["dif"])}) sin él</div>')
    return f'<div class="pf-b">{"".join(lineas)}</div>'


_PARTES = {"lower back": ("zona lumbar", "f"), "ankle": ("tobillo", "m"), "knee": ("rodilla", "f"), "hamstring": ("isquiotibial", "m"),
           "quadriceps": ("cuádriceps", "m"), "quad": ("cuádriceps", "m"), "oblique": ("oblicuo", "m"), "hip": ("cadera", "f"),
           "back": ("espalda", "f"), "shoulder": ("hombro", "m"), "foot": ("pie", "m"), "wrist": ("muñeca", "f"),
           "calf": ("pantorrilla", "f"), "groin": ("ingle", "f"), "achilles": ("tendón de Aquiles", "m"), "thigh": ("muslo", "m"),
           "elbow": ("codo", "m"), "hand": ("mano", "f"), "finger": ("dedo", "m"), "toe": ("dedo del pie", "m"),
           "neck": ("cuello", "m"), "rib": ("costilla", "f"), "glute": ("glúteo", "m"), "adductor": ("aductor", "m"),
           "leg": ("pierna", "f"), "shin": ("espinilla", "f"), "heel": ("talón", "m"), "patellar": ("rótula", "f"),
           "patella": ("rótula", "f"), "abdomen": ("abdomen", "m"), "eye": ("ojo", "m"), "head": ("cabeza", "f"), "knee": ("rodilla", "f")}
_TIPOS = {"not specified": "sin especificar", "sprain": "esguince", "strain": "distensión", "surgery": "cirugía", "soreness": "molestia",
          "contusion": "contusión", "bruise": "contusión", "fracture": "fractura", "tendinitis": "tendinitis", "tendinopathy": "tendinopatía",
          "inflammation": "inflamación", "tear": "desgarro", "illness": "enfermedad", "concussion": "conmoción", "management": "manejo de carga",
          "rest": "descanso", "injury": "lesión", "personal": "motivos personales", "stress reaction": "reacción por estrés"}


def _lesion_es(txt) -> str:
    """Traduce el parte de lesión de ESPN («Right Ankle Sprain» → «Tobillo derecho · esguince»); si no lo entiende, lo deja igual."""
    t = " " + re.sub(r"[^a-z ]", " ", str(txt or "").lower()) + " "
    lado = "izq" if " left " in t else "der" if " right " in t else ""
    parte = next((k for k in sorted(_PARTES, key=len, reverse=True) if f" {k} " in t or f" {k}s " in t), None)
    tipo = next((k for k in sorted(_TIPOS, key=len, reverse=True) if f" {k} " in t or f" {k}s " in t), None)
    if not parte and not tipo:
        return str(txt or "")
    out = ""
    if parte:
        nom, gen = _PARTES[parte]
        adj = {"izq": "izquierdo", "der": "derecho"}.get(lado, "")
        if adj and gen == "f":
            adj = adj[:-1] + "a"
        out = (nom + (" " + adj if adj else "")).capitalize()
    if tipo:
        out = (out + " · " if out else "") + (_TIPOS[tipo] if out else _TIPOS[tipo].capitalize())
    return out


def _estado_es(estado) -> tuple:
    """(texto en español, clase de color) del estado de un lesionado."""
    e = str(estado or "").lower()
    if "out" in e:
        return "Fuera", "mal"
    if "doubtful" in e:
        return "Dudoso", "mal"
    if "questionable" in e:
        return "Duda", "med"
    if "day" in e:
        return "Día a día", "med"
    return str(estado or ""), "med"


def _html_bajas_regresos(rl, rv, prof, ids=None, logos=None) -> str:
    """Bajas y regresos: una columna por equipo. Cada jugador muestra sus minutos (sano / al volver) y, si hay muestra,
    cómo le va al equipo sin él (margen de puntos por partido) con la cifra explicada en palabras."""
    def dato(valor, etiqueta):
        return f'<span class="bx-s"><b>{valor}</b><small>{etiqueta}</small></span>'

    def fila_baja(b, fotos):
        txt, clase = _estado_es(b["estado"])
        con, sin = b["con"], b["sin"]
        muestra_ok = bool(con and sin and sin["n"] >= npf.MIN_MUESTRA_VEREDICTO)
        chip, impacto = "", ""
        if muestra_ok:
            cae = con["dif"] - sin["dif"]
            if cae >= 3:
                chip = (f'<span class="bx-i mal" title="El equipo rinde {cae:.1f} puntos peor por partido sin él">'
                        f'\u2212{cae:.1f} pts sin él</span>')
                lectura = f'sin él el equipo rinde <b>{cae:.1f} pts peor</b> por partido'
            elif cae <= -3:
                chip = (f'<span class="bx-i ok" title="El equipo rinde {abs(cae):.1f} puntos mejor por partido sin él">'
                        f'+{abs(cae):.1f} pts sin él</span>')
                lectura = f'sin él el equipo rinde <b>{abs(cae):.1f} pts mejor</b> por partido'
            else:
                lectura = "su ausencia casi no cambia el rendimiento del equipo"
            def _gp(x):
                return (f'gana por <b class="bx-g">{x:.1f}</b>' if x > 0 else
                        f'pierde por <b class="bx-p">{abs(x):.1f}</b>' if x < 0 else "empata (<b>0.0</b>)")
            impacto = (f'<div class="bx-im">{lectura}<span class="bx-det">sin él {_gp(sin["dif"])} de media '
                       f'({sin["n"]} PJ) \u00b7 con él {_gp(con["dif"])} ({con["n"]} PJ)</span></div>')
        elif con and sin:
            impacto = f'<div class="bx-im"><em>solo {sin["n"]} partidos sin él: muestra muy pequeña para concluir</em></div>'
        sub = _lesion_es(b["lesion"]) if b["lesion"] else ""
        datos = ""
        if not b["larga"]:
            mpg_t, ppg_t = f'{b["mpg"]:.0f}', f'{b["ppg"]:.1f}'
            datos = f'<div class="bx-sts">{dato(mpg_t, "min promedio sano")}{dato(ppg_t, "pts por partido")}</div>'
        abs_ = ""
        if b["absorben"]:
            quienes = "".join(f'<span class="bx-ab">{_cara_mini(a["nombre"], fotos.get(normalizar(a["nombre"])))}'
                              f'{_e(a["nombre"])} <b>{_sg(a["d_pts"])}</b>'
                              f'<i>{_sg(a["d_min"], 0)} min</i></span>' for a in b["absorben"][:2])
            abs_ = f'<div class="bx-abs"><span class="bx-ar">\u21B3</span><span class="bx-abl">lo absorben</span>{quienes}</div>'
        return (f'<div class="bx-w"><div class="bx-r">{_cara(b["nombre"], fotos.get(normalizar(b["nombre"])))}'
                f'<div class="bx-n"><b>{_e(b["nombre"])}</b><small>{_e(sub)}</small></div>{_pill(txt, clase)}</div>'
                f'<div class="bx-cu">{datos}{chip}</div>{impacto}{abs_}</div>')

    def fila_regreso(r, fotos):
        lim = '<span class="bx-i mal" title="Juega bastante menos que antes de lesionarse">minutos limitados</span>' if r["limitado"] else ""
        perdidos = f'al menos {r["perdidos"]}' if r["desde_antes_ventana"] else f'{r["perdidos"]}'
        sub = f'se perdió {perdidos} partidos \u00b7 promedia {r["ppg_desde"]:.1f} pts por partido desde que volvió'
        ahora, sano = r["min_desde"], r["min_antes"]
        if sano:
            pct = max(0, min(100, ahora / sano * 100))
            cls_b = "lim" if r["limitado"] else "ok"
            barra = (f'<div class="bx-mn"><div class="bx-mt"><span style="width:{pct:.0f}%" class="{cls_b}"></span></div>'
                     f'<div class="bx-ml"><span>ahora <b>{ahora:.0f} min</b></span>'
                     f'<span class="bx-pc">{pct:.0f} % de su carga</span>'
                     f'<span>sano <b>{sano:.0f} min</b></span></div></div>')
        else:
            ahora_t = f"{ahora:.0f}"
            barra = f'<div class="bx-sts">{dato(ahora_t, "min desde que volvió")}</div>'
        volvio = _pill("Volvió hace " + str(r["desde"]) + (" partido" if r["desde"] == 1 else " partidos"), "med")
        return (f'<div class="bx-w"><div class="bx-r">{_cara(r["nombre"], fotos.get(normalizar(r["nombre"])))}'
                f'<div class="bx-n"><b>{_e(r["nombre"])}</b><small>{_e(sub)}</small></div>{lim}{volvio}</div>'
                f'{barra}</div>')

    def titulo(txt, n):
        return f'<div class="bx-t">{txt}<span>{n}</span></div>'

    cols = []
    for ab, lado in ((rl, "l"), (rv, "v")):
        d = prof.get(lado) or {}
        tid = (ids or {}).get(ab)
        fotos = _fotos_plantel(tid) if tid else {}
        bajas, regresos = d.get("bajas") or [], d.get("regresos") or []
        largas = [b for b in bajas if b["larga"]]
        activas = [b for b in bajas if not b["larga"]]
        cuerpo = [f'<div class="fc-eq bx-eq">{_img_escudo(ab, ids, logos, "s")}<span>{_e(ab)}</span></div>']
        if d.get("bajas_conocidas") is False:
            cuerpo.append('<div class="pf-s"><em>ESPN no entregó el parte de lesiones ahora.</em></div>')
        if activas:
            cuerpo.append(titulo("Bajas", len(activas)) + "".join(fila_baja(b, fotos) for b in activas))
        if regresos:
            cuerpo.append(titulo("Regresos", len(regresos)) + "".join(fila_regreso(r, fotos) for r in regresos))
        if largas:
            quienes = "".join(f'<span class="bx-lg" title="{_e(_lesion_es(b["lesion"]))}">'
                              f'{_cara_mini(b["nombre"], fotos.get(normalizar(b["nombre"])))}{_e(b["nombre"])}</span>' for b in largas)
            cuerpo.append(titulo("Larga duración", len(largas)) + f'<div class="bx-lgs">{quienes}</div>')
        if not bajas and not regresos:
            cuerpo.append('<div class="pf-s"><em>Sin bajas ni regresos recientes.</em></div>')
        cols.append(f'<div class="bx-c">{"".join(cuerpo)}</div>')
    guia = ('<div class="bx-guia">'
            '<div><b>Minutos.</b> «Sano» es lo que promedia cuando juega sin molestias; «ahora», lo que promedia desde que regresó. '
            'La barra muestra qué parte de su carga normal ha recuperado.</div>'
            '<div><b>+X / \u2212X sin él.</b> Es el margen de puntos del equipo por partido (anotados menos recibidos) sin ese jugador, '
            'comparado con cuando juega. <span class="mal">Rojo</span>: el equipo empeora. <span class="ok">Verde</span>: mejora. '
            '«Gana por 3.0» = gana de media por 3 puntos; «pierde por 3.0», lo contrario. Ej.: «+16.6 pts sin él» = rinde 16.6 puntos mejor por partido sin él. Con pocos partidos sin él (PJ), puede ser casualidad.</div>'
            '<div><b>\u21B3 Lo absorben.</b> Compañeros que suben en puntos (y minutos) cuando él no juega.</div></div>')
    return ('<div class="cx-b ancho"><div class="cx-h">\U0001FA7A Bajas y regresos</div>'
            f'<div class="pf-2 fc">{"".join(cols)}</div>{guia}</div>')


def _chip_concede(ab_def, grupo, x, y, ab_otro) -> str:
    """«OKC concede 24.3 pts a Guardias (+2.1 vs MIA)»: verde si la defensa es permisiva para ese atacante."""
    if x is None:
        return ""
    d = None if y is None else x - y
    clase = "bien" if d is not None and d >= 2 else "mal" if d is not None and d <= -2 else ""
    extra = f' ({_sg(d)} vs {_e(ab_otro)})' if d is not None else ""
    return _pill(f'{ab_def} concede {x:.1f} pts a {grupo.lower()}{extra}', clase)


def _html_emparejamientos(rl, rv, prof, ids=None, logos=None) -> str:
    """Quinteto probable cara a cara por posición y altura: rostro, nombre, posición y una pista de cómo defiende el rival."""
    pares = prof.get("emparejamientos")
    if not pares:
        return ""
    conc = prof.get("concede") or {}
    cl, cv = conc.get("l") or {}, conc.get("v") or {}
    fotos = {}
    for ab in (rl, rv):
        if (ids or {}).get(ab):
            fotos.update(_fotos_plantel(ids[ab]))

    def pista(ab_def, grupo, x, y, ab_otro):
        """Etiqueta corta solo si la defensa rival se aparta claramente de la del otro equipo."""
        if x is None or y is None or abs(x - y) < 2:
            return ""
        d = x - y
        txt = f'{ab_def} concede {x:.1f} pts a {grupo.lower()} ({_sg(d)} vs {ab_otro})'
        return (f'<span class="em-t {"ok" if d > 0 else "mal"}" title="{_e(txt)}">'
                f'{"Defensa rival permisiva" if d > 0 else "Defensa rival cerrada"} {_sg(d)} pts</span>'
                f'<span class="em-s">{"Pueden hacerle más pts a esta defensa" if d > 0 else "Le costará hacerle pts a la defensa rival"}</span>')

    def lado(j, tag, der):
        alt = f'{j["alt"]} cm · ' if j.get("alt") else ""
        pts = j["ppg5"] if j.get("ppg5") is not None else j["ppg"]
        return (f'<div class="em-j{" der" if der else ""}">{_cara(j["nombre"], fotos.get(normalizar(j["nombre"])))}'
                f'<div class="em-n"><b>{_e(j["nombre"])}</b><small><span class="pf-pos">{_e(j["pos"])}</span>{alt}{pts:.1f} pts</small>{tag}</div></div>')

    filas = []
    for p in pares:
        a, b = p["l"], p["v"]
        centro = '<span class="em-vs">VS</span>'
        if p["dalt"] is not None and abs(p["dalt"]) >= 5:
            quien = rl if p["dalt"] > 0 else rv
            centro += f'<span class="em-h" title="{_e(quien)} es más alto en este cruce">{_img_escudo(quien, ids, logos, "s")}+{abs(p["dalt"])} cm</span>'
        ta = pista(rv, a["grupo"], cv.get(a["grupo"]), cl.get(a["grupo"]), rl)       # la defensa de la visita frente al atacante local
        tb = pista(rl, b["grupo"], cl.get(b["grupo"]), cv.get(b["grupo"]), rv)
        filas.append(f'<div class="em-f">{lado(a, ta, False)}<div class="em-c">{centro}</div>{lado(b, tb, True)}</div>')
    cab = (f'<div class="em-cab"><span>{_img_escudo(rl, ids, logos, "s")}{_e(rl)}</span><span>{_e(rv)}{_img_escudo(rv, ids, logos, "s")}</span></div>')
    return ('<div class="cx-b ancho"><div class="cx-h">\U0001F6E1\uFE0F Emparejamientos probables</div>' + cab + "".join(filas)
            + '<div class="pf-s fc-nota"><em>Quinteto probable cara a cara por posición y altura (orientativo). '
              'Las etiquetas indican, en puntos por partido, cuánto más (<span class="pf-up">verde, +</span>) o cuánto menos (<span class="pf-dn">rojo, −</span>) '
              'permite la defensa rival a esa posición, comparada con la defensa del otro equipo. Es una tendencia, no una garantía.</em></div></div>')


def _bloques_profundos(rl, rv, pr, ids=None, logos=None) -> list:
    """Bloques del análisis profundo para añadir al contexto del partido; lista vacía si no hubo datos."""
    prof = pr.get("prof")
    if not prof:
        return []
    bloques = [_html_foco(rl, rv, prof, ids, logos)]
    bloques.append(_html_bajas_regresos(rl, rv, prof, ids, logos))
    emp = _html_emparejamientos(rl, rv, prof, ids, logos)
    if emp:
        bloques.append(emp)
    return bloques


_DUELO_FILAS = (("Triples", "tri", True), ("Rebotes", "reb", True), ("Asistencias", "ast", True), ("Pérdidas", "to", False),
                ("Puntos en la pintura", "paint", True), ("Puntos de contraataque", "fast", True), ("Tiros libres anotados", "ftm", True))


def _duelo(sl, sv, filas_def=None):
    """Cifras esperadas de cada equipo cruzando su ataque con lo que concede el rival: [(nombre, esperado local, esperado visita, ¿más es mejor?)]."""
    filas = []
    a_l, d_l, a_v, d_v = _pond(sl, "ortg"), _pond(sl, "drtg"), _pond(sv, "ortg"), _pond(sv, "drtg")
    if filas_def is None and None not in (a_l, d_l, a_v, d_v):
        filas.append(("Puntos por 100 posesiones", (a_l + d_v) / 2, (a_v + d_l) / 2, True))
    for nombre, k, mejor in (filas_def or _DUELO_FILAS):
        x1, x2, y1, y2 = _pond(sl, k), _pond(sv, "r_" + k), _pond(sv, k), _pond(sl, "r_" + k)
        if None in (x1, x2, y1, y2):
            continue
        filas.append((nombre, (x1 + x2) / 2, (y1 + y2) / 2, mejor))
    return filas


def _html_duelo(rl, rv, filas, ids=None, logos=None, titulo="\u2694\uFE0F Duelo de estadísticas", sub="ataque propio + lo que concede el rival", nota="") -> str:
    """Tarjeta «Duelo de estadísticas»: para cada rubro, lo esperado de cada equipo y quién tiene la ventaja."""
    cab = f'<div class="cx-b dl"><div class="cx-h">{titulo} <span class="h2-sub">{sub}</span></div>'
    cab += (f'<div class="dl-cab"><span>{_img_escudo(rl, ids, logos)}<b>{_e(rl)}</b></span><span>esperado por partido</span>'
            f'<span><b>{_e(rv)}</b>{_img_escudo(rv, ids, logos)}</span></div>')
    gl = gv = 0
    cuerpo = []
    for nombre, a, b, mejor in filas:
        dif = (a - b) if mejor else (b - a)
        rel = abs(a - b) / max((a + b) / 2, 1e-9)
        win = "l" if dif > 0 else "v"
        marcada = rel >= 0.03
        if marcada:
            gl += win == "l"
            gv += win == "v"
        pa = 100 * a / (a + b) if a + b else 50
        cl = lambda lado: " g" if marcada and win == lado else ""
        cuerpo.append(f'<div class="dl-f"><div class="dl-n">{_e(nombre)}</div>'
                      f'<div class="dl-v"><b class="{cl("l").strip()}">{a:.1f}</b>'
                      f'<div class="dl-b"><i class="l{cl("l")}" style="width:{pa:.0f}%"></i><i class="v{cl("v")}" style="flex:1"></i></div>'
                      f'<b class="{cl("v").strip()}">{b:.1f}</b></div></div>')
    if gl == gv:
        lec = "Ventajas repartidas: ningún equipo domina el cruce." if gl else "Cruce muy parejo en todos los rubros."
    else:
        fav, n, tot = (rl, gl, gl + gv) if gl > gv else (rv, gv, gl + gv)
        lec = f"<b>{_e(fav)}</b> tiene ventaja en {n} de {tot} rubros con diferencia clara."
    return (cab + "".join(cuerpo) + f'<div class="fv-lec" style="margin-top:10px"><span class="fv-bal">\U0001F4A1</span><div>{lec}</div></div>'
            f'<div class="h2-nota">{nota}Verde = ventaja (en pérdidas y faltas, menos es mejor) · se marca si la diferencia es de 3 % o más</div></div>')



def _perfil(serie, jug):
    """Perfil del plantel y estabilidad de un equipo: dependencia de sus anotadores, peso de la banca y regularidad de sus marcadores."""
    rot = sorted(((d["ppg"], d["nombre"], d["mpg"]) for d in jug.values() if d["pres"] >= 0.4 and d["mpg"] >= 8), reverse=True)
    tot = sum(p for p, _, _ in rot)
    marg = [g["margen"] for g in serie if g.get("margen") is not None]
    if tot <= 0 or len(rot) < 6 or len(marg) < 8:
        return None
    top = rot[:3]
    return {"top": [(n, p) for p, n, _ in top], "top3": sum(p for p, _, _ in top) / tot,
            "banca": sum(p for p, _, m in rot if m < 24) / tot, "sd": statistics.pstdev(marg),
            "renidos": sum(abs(m) <= 5 for m in marg) / len(marg), "palizas": sum(abs(m) >= 15 for m in marg) / len(marg), "n": len(marg)}


def _html_por_que(pr, rl, rv, distinto) -> str:
    """Explica en palabras simples por qué nuestro pronóstico se separa de las casas, con lo que de verdad usó el modelo."""
    mod, mkt = pr.get("margen_modelo"), pr.get("mkt_margen")
    if mod is None or mkt is None:
        return '<div class="vs-l">Las casas y nuestro pronóstico ven el partido distinto.</div>'
    fin = pr["margen"]
    quien = lambda x: rl if x >= 0 else rv                                   # noqa: E731
    # piezas del margen del modelo, siempre desde el punto de vista del local (positivo = favorece al local)
    baj = (pr.get("perd_v") or 0) - (pr.get("perd_l") or 0)
    can = ((pr.get("fat_l") or {}).get("aj", 0.0)) - ((pr.get("fat_v") or {}).get("aj", 0.0))
    reci = mod - 2 * _VENTAJA_LOCAL - baj - can
    gana = rl if pr["p_local"] >= .5 else rv
    signo = 1 if gana == rl else -1
    motivos = []
    for v, ico, txt in ((reci, "\U0001F4C8", f"Por cómo vienen anotando y defendiendo en sus últimos partidos, {gana} está mejor"),
                        (baj, "\U0001FA7A", f'Las bajas le restan más puntos a {rv if gana == rl else rl} ({_sg(-(pr.get("perd_v") if gana == rl else pr.get("perd_l")) or 0)} frente a '
                                             f'{_sg(-(pr.get("perd_l") if gana == rl else pr.get("perd_v")) or 0)} de {gana})'),
                        (can, "\U0001F634", f"{rv if gana == rl else rl} llega más cansado (descanso o viaje)")):
        if v * signo >= 0.8:
            motivos.append((v * signo, ico, txt))
    motivos.sort(reverse=True)
    lis = "".join(f'<li><span>{ico}</span><span>{_e(txt)}</span><b>+{v:.1f}</b></li>' for v, ico, txt in motivos[:3])
    if not lis:
        lis = '<li><span>\U0001F4CA</span><span>El modelo ve una diferencia pequeña en varios detalles, ninguno decisivo por sí solo</span><b></b></li>'
    w = int(round(_PESO_MERCADO * 100))
    res = (f'Solo con el modelo: <b>{_e(quien(mod))} por {abs(mod):.1f}</b>. Las casas: <b>{_e(quien(mkt))} por {abs(mkt):.1f}</b>. '
           f'Mezclamos las dos ({100 - w} % modelo, {w} % casas) y queda <b>{_e(quien(fin))} por {abs(fin):.1f}</b>.')
    titulo = "¿Por qué no coinciden?" if distinto else "¿Por qué ven la ventaja distinta?"
    return (f'<div class="vs-why"><div class="vs-wt">{titulo}</div><p>{res}</p>'
            f'<div class="vs-wt sub">Lo que empuja al modelo hacia {_e(gana)} (puntos a su favor)</div><ul>{lis}</ul>'
            '<p class="vs-ojo">Ojo: las casas suelen saber lo último (lesiones de última hora, quién arranca, dónde está el dinero). '
            'Que el modelo piense distinto no significa que tenga razón.</p></div>')


def _html_vs_casas(j, pr, rl, rv, ids=None, logos=None) -> str:
    """Casas de apuestas frente a nuestro pronóstico: quién gana, por cuánto y el total. Vacío si no hay líneas."""
    def eq(ab):
        return f'<span class="vs-e">{_img_escudo(ab, ids, logos, "s")}<b>{_e(ab)}</b></span>'

    def fila(titulo, cas, nos, chip, tono):
        return (f'<div class="vs-r"><div class="vs-t"><span>{titulo}</span><span class="vs-c {tono}">{chip}</span></div>'
                f'<div class="vs-g"><div><small>{_e((j.get("cuotas") or {}).get("prov") or "Casas")}</small>{cas}</div><div><small>Nosotros</small>{nos}</div></div></div>')

    filas, distinto, dif_m = [], None, None
    cu = j.get("cuotas") or {}
    ml, sp = cu.get("ml") or {}, cu.get("sp") or {}

    def paga(*pares):
        """«paga MIA 1.21 · WSH 4.50»: cuotas reales de la casa; '' si falta alguna."""
        return f'<span class="vs-cap">paga {" · ".join(f"{_e(t)} <b>{c:.2f}</b>" for t, c in pares)}</span>' if all(c for _, c in pares) else ""
    if ml.get("local") and ml.get("visita"):
        il, iv = 1 / ml["local"], 1 / ml["visita"]
        p_cas_l = il / (il + iv)                       # probabilidad implícita sin el margen de la casa
        p_nos_l = pr["p_local"]
        w_cas, w_nos = (rl if p_cas_l >= .5 else rv), (rl if p_nos_l >= .5 else rv)
        distinto = w_cas != w_nos
        c = lambda w, p: f'{eq(w)}<span class="vs-v">{max(p, 1 - p):.0%}</span>'      # noqa: E731
        filas.append(fila("Quién gana", c(w_cas, p_cas_l) + paga((rl, ml["local"]), (rv, ml["visita"])), c(w_nos, p_nos_l),
                          "No coinciden" if distinto else "Coinciden", "med" if distinto else "ok"))
    m = _RE_HANDICAP.match(str(j.get("linea_txt") or "").strip())
    if m and m.group(1) in (rl, rv):
        v = float(m.group(2))
        mm = (-v if m.group(1) == rl else v)           # margen de las casas desde el punto de vista del local
        dif_m = abs(pr["margen"] - mm)
        def por(x, futuro):
            """Línea del favorito con signo (−): es lo que debe ganar para «cubrir», como en las casas de apuestas."""
            if abs(x) < .05:
                return '<span class="vs-v">parejo</span><span class="vs-cap">sin favorito</span>'
            cap = f'favorito: {"ganaría" if futuro else "debe ganar"} por {"" if futuro else "más de "}{abs(x):.1f}'
            return f'{eq(rl if x >= 0 else rv)}<span class="vs-v">\u2212{abs(x):.1f}</span><span class="vs-cap">{cap}</span>'
        filas.append(fila("Ventaja (hándicap)", por(mm, False) + paga((f"{rl} {-mm:+g}", sp.get("local")), (f"{rv} {mm:+g}", sp.get("visita"))), por(pr["margen"], True), f"{dif_m:.1f} pts de diferencia",
                          "med" if dif_m >= 3 else "ok"))
    lt = j.get("linea_total")
    if lt:
        d = pr["total"] - float(lt)
        filas.append(fila("Total de puntos", f'<span class="vs-v">{float(lt):.1f}</span>' + paga(("más", cu.get("over")), ("menos", cu.get("under"))),
                          f'<span class="vs-v">{pr["total"]:.1f}</span>', _sg(d) + " pts", "med" if abs(d) >= 3 else "ok"))
    if not filas:
        return ""
    hay_dif = bool(distinto) or (dif_m is not None and dif_m >= 3)
    lectura = ('<div class="vs-l">Nuestro pronóstico está cerca de las casas: no hay una diferencia grande que aprovechar.</div>'
               if not hay_dif else _html_por_que(pr, rl, rv, bool(distinto)))
    return ('<div class="cx-b"><div class="cx-h">\u2696\uFE0F Casas vs. nuestro pronóstico</div>'
            + "".join(filas) + '<div class="vs-n">\u2212 = favorito (debe ganar por más de esos puntos) · + = el otro equipo, que parte con esa ventaja</div>'
            + lectura + '</div>')


_RE_BLOQUE = re.compile(r'^<div class="(cx-b[^"]*)"><div class="cx-h">(.*?)</div>(.*)</div>$', re.S)


def _plegable(titulo, cuerpo, clase="") -> str:
    """Bloque cerrado que se abre al hacer clic en su título (ahorra espacio en la tarjeta)."""
    return f'<details class="plg {clase}"><summary>{titulo}</summary>{cuerpo}</details>'


def _plegar_bloque(html) -> str:
    """Convierte un bloque «cx-b» con su cabecera cx-h en un bloque plegable (el título pasa a ser el botón)."""
    m = _RE_BLOQUE.match(html.strip())
    if not m:
        return _plegable("Detalle", html)
    clases, titulo, cuerpo = m.groups()
    return _plegable(titulo, f'<div class="{clases}">{cuerpo}</div>')


def _plegar_picks(html) -> str:
    """Los picks más seguros (con el aviso de paliza y los escenarios) como un bloque más del recuadro de análisis."""
    return _plegable("🎯 Picks más seguros", html, "pks") if html else ""


def _plegar_sim(html) -> str:
    return _plegable("🎲 Simulación de jugadores y rotaciones", html, "sim") if html else ""


def _tabla_guia(rl, rv, filas, dec=1) -> str:
    """Tabla local / visita. `filas` = [(nombre, local, visita, ¿más es mejor? o None)]; una fila con solo el nombre es un subtítulo."""
    n, out = ng.redondo, [f"<tr><th></th><th>{_e(rl)}</th><th>{_e(rv)}</th></tr>"]
    for f in filas:
        if len(f) == 1:
            out.append(f'<tr><td class="s" colspan="3">{f[0]}</td></tr>')
        elif None not in f[1:3]:
            _, a, b, mas = f
            c = ["", ""] if mas is None or abs(a - b) < 0.5 else [" class=g", ""] if (a > b) == mas else ["", " class=g"]
            out.append(f"<tr><td>{f[0]}</td><td{c[0]}>{n(a, dec)}</td><td{c[1]}>{n(b, dec)}</td></tr>")
    return f'<table class="gu-t">{"".join(out)}</table>'


def _conclusion(rl, rv, pr, j) -> str:
    """Quién gana, por cuánto y el pick de equipo más probable."""
    gana_l = pr["margen"] >= 0
    txt = (f'Gana <b>{_e(rl if gana_l else rv)}</b> con un {max(pr["p_local"], 1 - pr["p_local"]):.0%} de probabilidad, por unos {max(abs(pr["pts_l"] - pr["pts_v"]), 1):.0f} puntos '
           f'y con cerca de {pr["pts_l"] + pr["pts_v"]:.0f} en total.')
    picks = [(a["p"], f'{_e(a["ab"])} {a["v"]:+g}'.replace("-", "−"), a["cuota"]) for a in _picks_handicap(pr, j) if a]
    at = _alt_total(pr, j["linea_total"]) if j.get("linea_total") else None
    if at:
        picks.append((at["p"], f'{"más" if at["mas"] else "menos"} de {at["v"]:g} puntos', at["cuota"]))
    if picks:
        p, que, cuota = max(picks)
        txt += f" El pick de equipo más probable es <b>{que}</b>: {p:.0%}, con una cuota de alrededor de {cuota:.2f}."
    return txt


def _html_guia(rl, rv, pr, ids=None, logos=None, j=None) -> str:
    """Análisis del partido en cinco partes: métricas avanzadas, táctica, contexto, plantilla y conclusión."""
    g = pr.get("guia")
    if not g:
        return ""
    L, V, n = g["l"], g["v"], ng.redondo
    lados = ((rl, L, "l"), (rv, V, "v"))
    partes = []

    def ventaja(dif, minimo, txt=""):
        """Escudo del equipo con ventaja (dif > 0 = local) si la diferencia es clara."""
        if dif is None or abs(dif) < minimo:
            return '<span class="gu-v no">Parejo</span>'
        ab = rl if dif > 0 else rv
        return f'<span class="gu-v">{_img_escudo(ab, ids, logos)}{_e(ab)}{txt}</span>'

    def fila(tema, texto, chip=""):
        return f'<div class="gu-f"><b>{tema}</b><span>{texto}</span>{chip}</div>'

    def tarjeta(titulo, cuerpo):
        return f'<div class="cx-b"><div class="cx-h">{titulo}</div>{cuerpo}</div>' if cuerpo else ""

    def seccion(titulo, tarjetas):
        if any(tarjetas):
            partes.append(f'<div class="gu-s">{len(partes) + 1}. {titulo}</div><div class="gu-g">{"".join(tarjetas)}</div>')

    def pares(claves, propio, permite):
        """Filas de una tabla con lo que hace cada equipo y, debajo, lo que permite a sus rivales."""
        hace = [(nom, L[propio].get(k), V[propio].get(k), mas) for k, nom, mas in claves]
        deja = [(nom, L[permite].get(k), V[permite].get(k), None if mas is None else not mas) for k, nom, mas in claves]
        return [("Lo que hace",)] + hace + [("Lo que hacen sus rivales",)] + deja if None not in (hace[0][1], hace[0][2]) else []

    # 1. métricas avanzadas
    eficiencia = [("Ritmo (posesiones)", L["ritmo"], V["ritmo"], None), ("Ataque (ORtg)", L["ortg"], V["ortg"], True),
                  ("Defensa (DRtg, menos es mejor)", L["drtg"], V["drtg"], False), ("Diferencia (Net rating)", L["net"], V["net"], True),
                  ("Acierto real de tiro (TS%)", L["f"].get("ts"), V["f"].get("ts"), True)]
    factores, zonas = pares(ng.FACTORES, "f", "fr"), pares([(k, nom, None) for k, nom, _ in ng.ZONAS], "s", "sr")
    seccion("Métricas avanzadas y eficiencia", [
        tarjeta("Ritmo y eficiencia", _tabla_guia(rl, rv, eficiencia) + '<div class="h2-nota">ORtg y DRtg: puntos por cada 100 posesiones · últimos 20 partidos, '
                'lo reciente pesa más</div>' if None not in (L["net"], V["net"]) else ""),
        tarjeta("Los cuatro factores", _tabla_guia(rl, rv, factores) if factores else ""),
        tarjeta("Desde dónde tiran (% de sus tiros)", _tabla_guia(rl, rv, zonas, 0) if zonas else "")])

    # 2. táctica y emparejamientos
    estilo = pares((("ast", "Canastas con pase previo (%)", None), ("tri", "Tiros que son triples (%)", None), ("paint", "Puntos en la pintura", True),
                    ("fb", "Puntos de contraataque", True)), "f", "fr")
    if estilo:
        estilo[5:5] = [("Robos", L["f"].get("stl"), V["f"].get("stl"), True), ("Tapones", L["f"].get("blk"), V["f"].get("blk"), True)]
    claves = []
    for d in ng.duelos_clave(L, V):
        ata, defi = (rl, rv) if d["lado"] == "l" else (rv, rl)
        claves.append(fila(_e(d["zona"]), f'<b>{_e(ata)}</b> anota {n(d["hace"])} puntos por partido desde ahí y <b>{_e(defi)}</b> '
                           + (f'solo permite {n(d["concede"])}' if d["choque"] else f'permite {n(d["concede"])}'),
                           '<span class="gu-v no">Choque</span>' if d["choque"] else ventaja(1 if d["lado"] == "l" else -1, 0)))
    alturas = [x for x in (pr.get("prof") or {}).get("emparejamientos") or [] if abs(x["dalt"] or 0) >= 8]
    if alturas:
        x = max(alturas, key=lambda x: abs(x["dalt"]))
        alto, bajo = (x["l"], x["v"]) if x["dalt"] > 0 else (x["v"], x["l"])
        claves.append(fila("Altura", f'<b>{_e(alto["nombre"])}</b> ({alto["alt"]} cm) frente a {_e(bajo["nombre"])} ({bajo["alt"]} cm)', ventaja(x["dalt"], 0)))
    for ab, e, lado in lados:
        c = e["cierre"]
        if c:
            fuera = {normalizar(str(b.get("Jugador", ""))) for b in pr.get("raw_bajas_" + lado) or [] if "out" in str(b.get("Estado")).lower()}
            js = ", ".join(_e(nom) if normalizar(nom) not in fuera else f'<span class="mal">{_e(nom)} (baja)</span>' for nom, _ in c["jug"][:5])
            claves.append(f'<div class="gu-c"><b>{_e(ab)}</b> cierra los partidos parejos con {js}</div>')
    cruces = ng.cruce(L, V, "z", "zr", [(k, nom, True) for k, nom, _ in ng.ZONAS])
    seccion("Táctica y emparejamientos", [
        tarjeta("Cómo juega cada uno", _tabla_guia(rl, rv, estilo) if estilo else ""),
        _html_duelo(rl, rv, cruces, ids, logos, "Puntos por zona", "", "Lo que anota cada uno más lo que concede el rival · ") if len(cruces) == len(ng.ZONAS) else "",
        tarjeta("Duelos clave", "".join(claves))])

    # 3. contexto
    ctx = []
    if pr.get("bajas_l") is not None and pr.get("bajas_v") is not None:
        def bajas(ab, det):
            t = ", ".join(f'{_e(nom)}{"" if "out" in str(est).lower() else " (duda)"}' for nom, est, _ in det)
            return f"<b>{_e(ab)}</b> {'sin ' + t if t else 'sin bajas de peso'}"
        notas = "".join(f"<br>{x}" for k in ("notas_l", "notas_v") for x in (pr.get(k) or [])[:2])
        ctx.append(fila("🏥 Bajas", f'{bajas(rl, pr["bajas_l"])} · {bajas(rv, pr["bajas_v"])}{notas}', ventaja((pr.get("perd_v") or 0) - (pr.get("perd_l") or 0), 1.5)))
    fl, fv = pr.get("fat_l"), pr.get("fat_v")
    if fl and fv:
        def carga(ab, f):
            t = ("jugó ayer" if f["b2b"] else f'{f["desc"]} {"día" if f["desc"] == 1 else "días"} de descanso' if f["desc"] is not None else "viene de un parón")
            viaje = f', viaje de {f["km"]:,.0f} km'.replace(",", ".").replace(". viaje", ", viaje") if f["km"] >= 300 else ""
            return (f'<b>{_e(ab)}</b> {t}, {f["g7"]} {"partido" if f["g7"] == 1 else "partidos"} en 7 días' + (f', {f["gira"]} seguidos fuera' if f["gira"] >= 3 else "") + viaje)
        ctx.append(fila("😴 Cansancio", f"{carga(rl, fl)} · {carga(rv, fv)}", ventaja(fl["aj"] - fv["aj"], 0.6)))
    ult = [[x["m"] for x in (pr.get(k) or [])[-10:]] for k in ("mh_l", "mh_v")]
    if min(map(len, ult)) == 10:
        media = [sum(v) / 10 for v in ult]
        ctx.append(fila("📈 Últimos 10", " · ".join(f'<b>{_e(ab)}</b> {sum(x > 0 for x in v)}-{sum(x < 0 for x in v)} ({_signo(m)} por partido), viene de {"ganar" if v[-1] > 0 else "perder"} por {abs(v[-1]):.0f}'
                                                   for ab, v, m in zip((rl, rv), ult, media)), ventaja(media[0] - media[1], 3)))
    etapa, que = g["momento"]
    pos = [f'<b>{_e(ab)}</b> {p["g"]}-{p["p"]}, {p["puesto"]}.º del {p["conf"]}' + (f" ({o})" if o else "") for ab, p, o in zip((rl, rv), g["pos"], g["objetivo"]) if p]
    ctx.append(fila("📅 Momento", f"{etapa}: {que}" + (". " + " · ".join(pos) if pos else "")))
    seccion("Contexto y calendario", [tarjeta("Descanso, bajas y momento", "".join(ctx))])

    # 4. plantilla
    pl = []
    pf = pr.get("perfil_l"), pr.get("perfil_v")
    if all(pf):
        pl.append(fila("⭐ Anotadores", " · ".join(f'<b>{_e(ab)}</b>: {", ".join(_e(nom) for nom, _ in x["top"])} hacen el {x["top3"]:.0%} de los puntos' for ab, x in zip((rl, rv), pf)),
                       '<span class="gu-v no">' + ("Parecido" if abs(pf[0]["top3"] - pf[1]["top3"]) < 0.04 else f'{_e(rl if pf[0]["top3"] > pf[1]["top3"] else rv)} depende más') + "</span>"))
    if None not in (L["banca"], V["banca"]):
        pl.append(fila("🔁 Banca", f'Los suplentes de <b>{_e(rl)}</b> anotan {n(L["banca"], 0)} y los de <b>{_e(rv)}</b> {n(V["banca"], 0)}', ventaja(L["banca"] - V["banca"], 4)))
    if all(pf):
        pl.append(fila("📏 Regularidad", "De un partido a otro, " + " y ".join(f'el margen de <b>{_e(ab)}</b> cambia unos {x["sd"]:.0f} puntos' for ab, x in zip((rl, rv), pf)),
                       ventaja(pf[1]["sd"] - pf[0]["sd"], 2)))
    seccion("Plantilla", [tarjeta("Profundidad y roles", "".join(pl))])

    # 5. conclusión
    nombres = {"efg": "Acierto de tiro", "tov": "Cuidado del balón", "orb": "Rebote ofensivo", "ftr": "Tiros libres", "bajas": "Bajas", "cansancio": "Cansancio", "local": "Jugar en casa"}
    que_es = {"efg": ("eFG esperado", "%"), "tov": ("Balones perdidos", "%"), "orb": ("Rebotes ofensivos", "%"), "ftr": ("Libres por cada 100 tiros", "")}
    otros = [("local", 2 * _VENTAJA_LOCAL), ("bajas", (pr.get("perd_v") or 0) - (pr.get("perd_l") or 0)), ("cansancio", (fl or {}).get("aj", 0.0) - (fv or {}).get("aj", 0.0))]
    dec = "".join(fila(f"{i}. {nombres[k]}", f'{que_es[k][0]}: <b>{_e(rl)}</b> {n(x)}{que_es[k][1]} y <b>{_e(rv)}</b> {n(y)}{que_es[k][1]}' if x is not None else
                       {"local": f"<b>{_e(rl)}</b> juega en su cancha", "bajas": f"A <b>{_e(rv if p > 0 else rl)}</b> le restan más puntos sus ausencias",
                        "cansancio": f"<b>{_e(rv if p > 0 else rl)}</b> llega con más carga"}[k], ventaja(p, 0, f" +{n(abs(p))} pts"))
                  for i, (k, p, x, y) in enumerate(ng.decisivos(L, V, otros), 1))
    aus = [[nom for nom, est, pts in pr.get(k) or [] if "out" in str(est).lower() and pts >= 3] for k in ("bajas_l", "bajas_v")]
    ojo = "".join(f"<li>{_e(x)}</li>" for x in ng.trampas((rl, rv), (L, V), [p and p["g"] + p["p"] for p in g["pos"]], aus, pr.get("p_pal") or 0.0))
    seccion("Conclusión", [tarjeta("Los 3 factores que más pesan", dec), tarjeta("Números que engañan", f'<ul class="gu-o">{ojo}</ul>' if ojo else ""),
                           tarjeta("Lectura final", f'<div class="gu-fin">{_conclusion(rl, rv, pr, j)}</div>' if j else "")])
    return _plegable("📋 Análisis del partido", f'<div class="gu">{"".join(partes)}</div>')


def _html_contexto(rl, rv, pr, ids=None, logos=None, j=None, extra="") -> str:
    """Bloque «Contexto del partido»: descanso y viaje, ritmo, cuartos, línea contra el historial y cara a cara."""
    bloques = []

    # 5. descanso, fatiga y viaje
    if pr.get("fat_l") or pr.get("fat_v"):
        cansado = any((pr.get(k) or {}).get("aj") for k in ("fat_l", "fat_v"))
        bloques.append('<div class="cx-b"><div class="cx-h">😴 Descanso y viaje</div>'
                       + _html_fatiga(rl, pr.get("fat_l"), (pr.get("fat_l") or {}).get("aj", 0), ids, logos)
                       + _html_fatiga(rv, pr.get("fat_v"), (pr.get("fat_v") or {}).get("aj", 0), ids, logos)
                       + _html_lectura_fatiga(rl, rv, pr.get("fat_l"), pr.get("fat_v"), ids, logos, cansado)
                       + '</div>')

    # 6. ritmo esperado
    rit = pr.get("ritmo")
    if rit:
        bloques.append(_html_ritmo(rit, rl, rv, ids, logos))

    # 8. cuartos
    cq = pr.get("cuartos")
    if cq:
        def fila(ab, q):
            return (f'<span class="l">{_e(ab)}</span>' + "".join(f"<span>{v:.0f}</span>" for v in q)
                    + f'<span class="t">{sum(q):.0f}</span>')
        mitad = sum(cq["ql"][:2]) + sum(cq["qv"][:2])

        def rasgo(ab, r):
            t = []
            if r.get("g1") is not None:
                if r["g1"] >= 1.5:
                    t.append(f'arranca fuerte ({r["g1"]:+.1f} en el 1.º)')
                elif r["g1"] <= -1.5:
                    t.append(f'arranca lento ({r["g1"]:+.1f} en el 1.º)')
            if r.get("mejora") is not None:
                if r["mejora"] >= 2:
                    t.append(f'remonta en la 2.ª mitad ({r["mejora"]:+.1f})')
                elif r["mejora"] <= -2:
                    t.append(f'se apaga en la 2.ª mitad ({r["mejora"]:+.1f})')
            return f'<div><b>{_e(ab)}</b> {_e(", ".join(t)).replace("-", "−")}</div>' if t else ""
        ql, qv = [int(x) for x in cq["ql"]], [int(x) for x in cq["qv"]]
        base = ('<div class="cq-tit"><span class="cq-pill">Escenario base</span><em>el desarrollo más probable</em></div>'
                + _tabla_cuartos(rl, rv, ql, qv, ids, logos) + _pie_descanso(rl, rv, ql, qv)
                + rasgo(rl, cq["rl"]) + rasgo(rv, cq["rv"]))
        esc = _escenario_favorito(ql, qv)
        alt = ""
        if esc:
            ql2, qv2, fav_local = esc
            fav = rl if fav_local else rv
            alt = (f'<div class="cq-tit"><span class="cq-pill alt">Si {_e(fav)} arranca fuerte</span></div>'
                   + _tabla_cuartos(rl, rv, ql2, qv2, ids, logos, "alt") + _pie_descanso(rl, rv, ql2, qv2)
                   + '<div class="cq-nota">Cada cuarto suma los mismos puntos y el marcador final no cambia: solo cambia quién '
                     'domina y cuándo. Sirve para pensar en las líneas de la 1.ª mitad.</div>')
        bloques.append('<div class="cx-b cq"><div class="cx-h">🕐 Cuartos proyectados</div>' + base + alt + '</div>')

    # 9. duelo de estadísticas: dónde está la ventaja del cruce
    if pr.get("duelo"):
        bloques.append(_html_duelo(rl, rv, pr["duelo"], ids, logos))

    # 12. cara a cara: enfrentamientos oficiales de las últimas temporadas
    hist = pr.get("h2h_hist")
    if hist is not None:
        bloques.append(_html_h2h(hist, rl, rv, ids, logos))
    elif pr.get("h2h") is not None:   # sin el historial largo: el cara a cara de la temporada, como antes
        h2h = pr["h2h"]
        if not h2h:
            cuerpo = '<div><em>Aún no se enfrentan esta temporada.</em></div>'
        else:
            gl = sum(1 for x in h2h if x["pl"] > x["pv"])
            filas = "".join(
                f'<div>{_fmt_fecha(x["fecha"])} · {"en casa" if x["sede"] == "home" else "de visita"}: '
                f'{_e(rl)} <span class="{"ok" if x["pl"] > x["pv"] else "mal"}">{x["pl"]}–{x["pv"]}</span> {_e(rv)}</div>'
                for x in h2h[-3:])
            tot = sum(x["pl"] + x["pv"] for x in h2h) / len(h2h)
            cuerpo = (f'<div><b>{_e(rl)} {gl}–{len(h2h) - gl} {_e(rv)}</b> esta temporada · total promedio <b>{tot:.0f}</b></div>'
                      + filas)
        bloques.append(f'<div class="cx-b"><div class="cx-h">⚔️ Cara a cara</div>{cuerpo}</div>')

    vs = _html_vs_casas(j, pr, rl, rv, ids, logos) if j else ""
    if vs:
        bloques.append(vs)

    try:
        guia = _html_guia(rl, rv, pr, ids, logos, j)
    except Exception:  # noqa: BLE001 — es información: si falla, el resto de la tarjeta sigue igual
        log.exception("análisis del partido")
        guia = ""
    partes = [guia] if guia else []
    if bloques:
        partes.append(_plegable("🧭 Contexto del partido", f'<div class="cx-grid">{"".join(bloques)}</div>'))
    partes += [_plegar_bloque(b) for b in _bloques_profundos(rl, rv, pr, ids, logos)]     # foco, bajas y regresos, emparejamientos
    if extra:
        partes.append(extra)       # la simulación de jugadores va al final, debajo de «Emparejamientos probables»
    if not partes:
        return ""
    return f'<div class="cx cxp">{"".join(partes)}</div>'


_RUTA_LINEAS_CASA = Path(__file__).parent / "lineas_casa.json"


_ODDS_BASE = "https://api.the-odds-api.com/v4/sports/basketball_nba"
_ODDS_MERCADOS = {"player_points": "PTS", "player_points_alternate": "PTS", "player_rebounds": "REB",
                  "player_rebounds_alternate": "REB", "player_assists": "AST", "player_assists_alternate": "AST",
                  "player_threes": "3PM", "player_threes_alternate": "3PM"}
_MJ_SOLO_REALES = False    # True: el ranking solo muestra picks con línea real (manual o de la API); sin estimadas


def _odds_key():
    """Clave de The Odds API: variable de entorno ODDS_API_KEY o st.secrets['ODDS_API_KEY']; '' si no hay."""
    k = os.environ.get("ODDS_API_KEY", "")
    if not k:
        try:
            k = str(st.secrets.get("ODDS_API_KEY", ""))
        except Exception:  # noqa: BLE001
            k = ""
    return k.strip()


def _odds_get(ruta, **params):
    url = f"{_ODDS_BASE}{ruta}?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=12) as r:
        return json.loads(r.read().decode("utf-8"))


@st.cache_data(ttl=900, show_spinner=False)
def _lineas_api(clave: str) -> dict:
    """{nombre normalizado: {estadística: línea más baja de «Más de» que ofrece alguna casa, "$estadística": su mejor cuota}} desde The Odds API.

    Mira los mercados normales y los alternativos (la escalera de líneas) de puntos, rebotes, asistencias y triples de
    los partidos de las próximas ~30 h. Cuesta ~8 créditos por partido cada 15 min. {} si no hay clave o falla."""
    if not clave:
        return {}
    try:
        eventos = _odds_get("/events", apiKey=clave)
        ahora = pd.Timestamp.now(tz="UTC")
        ids = [e["id"] for e in eventos
               if -6 <= (pd.to_datetime(e["commence_time"], utc=True) - ahora).total_seconds() / 3600 <= 30]

        def uno(eid):
            try:
                return _odds_get(f"/events/{eid}/odds", apiKey=clave, regions="us", oddsFormat="decimal",
                                 markets=",".join(_ODDS_MERCADOS))
            except Exception:  # noqa: BLE001
                log.exception("líneas de jugadores: falló un partido")
                return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            datos = list(pool.map(uno, ids))
    except Exception:  # noqa: BLE001
        log.exception("líneas de jugadores: no se pudo leer The Odds API")
        return {}
    out = {}
    for d in datos:
        for casa in (d or {}).get("bookmakers", []):
            for m in casa.get("markets", []):
                st_ = _ODDS_MERCADOS.get(m.get("key"))
                if not st_:
                    continue
                for o in m.get("outcomes", []):
                    if str(o.get("name")).lower() != "over" or o.get("point") is None or not o.get("description"):
                        continue
                    d_ = out.setdefault(normalizar(o["description"]), {})
                    pt, pre = float(o["point"]), o.get("price")
                    try:
                        pre = float(pre) if pre else None
                    except (TypeError, ValueError):
                        pre = None
                    if pt < d_.get(st_, 1e9):                      # línea más baja: se queda con su precio
                        d_[st_], d_["$" + st_] = pt, pre
                    elif pt == d_.get(st_) and pre and pre > (d_.get("$" + st_) or 0):
                        d_["$" + st_] = pre                          # misma línea en otra casa: el mejor precio
    return out


def _lineas_casa():
    """{nombre normalizado: {estadística: línea más baja que ofrece la casa}}.

    Primero lo que se anota a mano en lineas_casa.json (junto a este archivo; formato {"Tyler Herro": {"PTS": 18.5}},
    18.5 = «19 o más») y, para el resto, las líneas reales de The Odds API si hay clave. Lo manual manda."""
    try:
        datos = json.loads(_RUTA_LINEAS_CASA.read_text(encoding="utf-8")) if _RUTA_LINEAS_CASA.exists() else {}
        manual = {normalizar(n): {str(k).upper(): float(v) for k, v in d.items()} for n, d in datos.items()}
    except Exception:  # noqa: BLE001
        log.exception("no se pudo leer lineas_casa.json")
        manual = {}
    api = _lineas_api(_odds_key())
    out = {k: dict(v) for k, v in api.items()}
    for k, v in manual.items():
        out.setdefault(k, {}).update(v)
    return out


# --- Cara a cara y forma de cada jugador ----------------------------------------------------------------------------
_H2H_JUG_MAX = 8                     # partidos de cara a cara de cuyo box score se leen los jugadores


def _h2h_jugadores(fe, h2h, local_id, visita_id):
    """{'l': {jugador: [{stat: valor}]}, 'v': {...}}: lo que hizo cada jugador en los enfrentamientos oficiales recientes."""
    out = {"l": {}, "v": {}}
    lado = {str(local_id): "l", str(visita_id): "v"}
    eventos = [x["evento"] for x in (h2h or []) if x.get("evento")][:_H2H_JUG_MAX]
    if not eventos:
        return out
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            cajas = list(pool.map(fe._caja, eventos))
    except Exception:  # noqa: BLE001
        log.exception("cara a cara de jugadores falló")
        return out
    for c in cajas:
        for x in (c or {}).get("jugadores", []):
            ld = lado.get(str(x.get("team_id")))
            if not ld or not (x.get("MIN") or 0) > 0:
                continue
            out[ld].setdefault(normalizar(x.get("Jugador", "")), []).append({s: _valor(x, s) for s in _CLAVES})
    return out


def _forma_linea(c):
    """Cuántas veces el jugador superó la línea del pick en su ventana, en los últimos 5 y en cuántos seguidos (hasta hoy).
    None si el pick no trae sus partidos (por ejemplo, los guardados antes de esta versión)."""
    a = c.get("ana") or {}
    vals = a.get("vals") or []
    if not vals:
        return None
    ln, racha = c["linea"], 0
    for v in reversed(vals):
        if v > ln:
            racha += 1
        else:
            break
    u5 = vals[-5:]
    return {"n": len(vals), "hits": sum(v > ln for v in vals), "racha": racha, "n5": len(u5), "h5": sum(v > ln for v in u5)}


def _mejor_por_jugador(picks):
    """La estadística con mayor probabilidad de cada jugador (una por jugador), de más a menos segura.

    Con _MJ_SOLO_REALES solo cuentan los que tienen línea real de la casa."""
    mejor = {}
    for c in sorted(picks or [], key=lambda c: -c["conf"]):
        if c.get("linea_real") or not _MJ_SOLO_REALES:
            mejor.setdefault(c["nombre"], c)
    return list(mejor.values())


def _en_racha(c):
    """¿Superó la línea del pick en al menos _MJ_RACHA de sus últimos 5 partidos? El ranking lo pide además del %."""
    f = _forma_linea(c)
    return bool(f) and f["n5"] >= 5 and f["h5"] >= _MJ_RACHA


def _ranking_mj(picks):
    """Los picks de un equipo que pueden entrar en «Mejores picks de jugadores»: en racha, uno por jugador, de más a menos %."""
    return [c for c in _mejor_por_jugador([x for x in picks or [] if _en_racha(x)]) if c["conf"] >= _MJ_MIN]


_ETQ_STAT = {"PTS": "puntos", "REB": "rebotes", "AST": "asistencias", "3PM": "triples"}


def _cara_mj(nombre, url) -> str:
    """Rostro redondo pequeño (26 px) con aro; sin foto, las iniciales. El tamaño lo fija el CSS .mj-fc."""
    ini = "".join(w[0] for w in nombre.split()[:2]).upper()
    img = f'<img src="{_e(url)}" alt="" loading="lazy">' if url else ""
    return f'<span class="mj-fc">{_e(ini) if not url else ""}{img}</span>'


def _orden_mj(c):
    """Orden del ranking de jugadores: por % y, a igual %, primero el de la racha más larga."""
    return -round(c["conf"], 2), -((_forma_linea(c) or {}).get("racha", 0))


_MJ_MAX = 3        # cuántos jugadores muestra el ranking (un cuarto jugador bajaba la media)
_MJ_MIN = 0.58     # el ranking solo muestra picks de jugadores con al menos este % (ya con la línea de la casa)
# y solo los que superaron esa línea en 4 o 5 de sus últimos 5 partidos. En 110 partidos de 2026 con líneas reales, con cuota
# de 1.48 o más: 62.7 % de acierto (153 picks) frente a 60.6 % sin pedir racha. Las rachas más largas (5 de 5, 9 de 10) no
# acertaron más: la casa ya sube la línea al que viene en racha.
_MJ_RACHA = 4


def _mapa_eventos(fe, completos) -> dict:
    """{id de partido: fecha ISO, rival (sigla e id) y sede} de los partidos ya jugados de un equipo."""
    out = {}
    for g in completos or []:
        if not g.get("evento"):
            continue
        try:
            f = fe._fecha_et(g["fecha"])
            f = f.isoformat() if f else None
        except Exception:  # noqa: BLE001
            f = None
        out[str(g["evento"])] = {"fecha": f, "rival": g.get("rival") or "",
                                 "rival_id": str(g.get("rival_id") or ""), "sede": g.get("sede"),
                                 "pf": g.get("pf"), "pc": g.get("pc")}
    return out


def _hist_total(pr, alt, ab_l, ab_v, n=10):
    """Filas desplegables del pick total: en cuáles de los últimos `n` partidos de cada equipo (local y visita) se habría
    cumplido la línea y en cuáles no. Cada partido: (fecha, «SIGLA · total pts», rival, id del rival, ¿en casa?, ¿se dio?)."""
    try:
        linea, mas = float(alt["v"]), bool(alt["mas"])
    except (KeyError, TypeError, ValueError):
        return []
    items = []
    for ab, mapa in ((ab_l, pr.get("ev_l")), (ab_v, pr.get("ev_v"))):
        juegos = [d for d in (mapa or {}).values()
                  if d.get("fecha") and isinstance(d.get("pf"), (int, float)) and isinstance(d.get("pc"), (int, float))]
        for d in sorted(juegos, key=lambda d: d["fecha"], reverse=True)[:n]:
            tot = d["pf"] + d["pc"]
            ok = tot > linea if mas else tot < linea
            try:
                dt = date.fromisoformat(d["fecha"])
                fecha = f"{dt.day} {_MESES_ES[dt.month - 1]}"
            except Exception:  # noqa: BLE001
                fecha = ""
            items.append((d["fecha"], ok, (fecha, f"{ab} · {tot:g} pts", d["rival"], d["rival_id"], d.get("sede") == "home", ok)))
    if not items:
        return []
    items.sort(key=lambda x: x[0], reverse=True)
    si = [x[2] for x in items if x[1]]
    no = [x[2] for x in items if not x[1]]
    n_t = len(items)
    return [(f"✅ Se dio ({'más' if mas else 'menos'} de {linea:.1f})", f"{len(si)} de {n_t}", si or None),
            ("❌ No se dio", f"{len(no)} de {n_t}", no or None)]


_MESES_ES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def _desplegable_mj(c, info, logos, rival_hoy) -> str:
    """Mini menú de un pick: partidos de la ventana en que se cumplió la línea y en cuáles no, con el rival de cada uno."""
    ana = c.get("ana") or {}
    vals, evts = ana.get("vals") or [], ana.get("evts") or []
    if not vals or len(vals) != len(evts) or not info:
        return ""
    filas = {True: "", False: ""}
    cuenta = {True: 0, False: 0}
    for v, ev in reversed(list(zip(vals, evts))):          # del más reciente al más antiguo
        d = info.get(str(ev))
        if v is None or not d:
            continue
        ok = v > c["linea"]
        cuenta[ok] += 1
        logo = str(logos.get(d["rival_id"], ""))
        esc = (f'<span class="mj-hesc"><img src="{_e(logo)}" alt=""></span>'
               if logo.startswith("https://") and not any(ch in logo for ch in "\"'()<> \\") else '<span class="mj-hesc"></span>')
        try:
            dt = date.fromisoformat(d["fecha"]) if d.get("fecha") else None
        except Exception:  # noqa: BLE001
            dt = None
        fecha = f"{dt.day} {_MESES_ES[dt.month - 1]}" if dt else ""
        hoy = " hoy" if rival_hoy and d["rival_id"] == str(rival_hoy) else ""
        sede = "@" if d.get("sede") == "away" else "vs"
        val = f"{v:g}" if isinstance(v, (int, float)) else str(v)
        filas[ok] += (f'<span class="mj-rw{hoy}">{esc}<span class="mj-rv">{sede} {_e(d["rival"])}</span>'
                      f'<span class="mj-rf">{fecha}</span><span class="mj-rr {"ok" if ok else "no"}">{val}</span></span>')
    n = cuenta[True] + cuenta[False]
    if not n:
        return ""
    etq = f'{math.ceil(c["linea"]):.0f}+ {_ETQ_STAT.get(c["stat"].upper(), _NOM_STAT.get(c["stat"], c["stat"]))}'
    out = f'<span class="mj-dd"><span class="mj-gt" style="color:#0f172a">{_e(etq)} · últimos {n} partidos</span>'
    if cuenta[True]:
        out += f'<span class="mj-gt ok">✅ Se dio · {cuenta[True]} de {n}</span>{filas[True]}'
    if cuenta[False]:
        out += f'<span class="mj-gt no">❌ No se dio · {cuenta[False]} de {n}</span>{filas[False]}'
    return out + '</span>'


def _url_estadistica(c) -> str:
    """Dirección de la página de estadísticas con el jugador de este pick, su estadística y su línea ya puestos."""
    import nba_panel   # aquí dentro: nba_panel importa este módulo
    return "?" + urllib.parse.urlencode({"s": NBA, "sl_nba_g": nba_panel.G_JUGADORES, "sl_nba_v": nba_panel.JUG_STATS,
                            "jug": f'{c["jid"]}-{c["stat"]}-{math.ceil(c["linea"]) - 0.5}'})


def _url_lineas(j, que, mas, v):
    """Dirección de «Líneas» con los dos equipos de este partido, el mercado `que` (una clave de ficha_equipos.ENLACES) y la línea ya
    puestos. En el hándicap, `v` es el del local y `mas` = le dan puntos. None si algún dato no sirve para la dirección."""
    import ficha_equipos   # aquí dentro, como nba_panel: los dos cargan a la vez que este módulo
    import nba_panel
    lin = f'{j["local"]["id"]}-{j["visita"]["id"]}-{que}-{"mas" if mas else "menos"}-{math.floor(abs(float(v))) + 0.5:.1f}'
    if not ficha_equipos.RE_ENLACE.fullmatch(lin):
        return None
    return "?" + urllib.parse.urlencode({"s": NBA, "sl_nba_g": nba_panel.G_EQUIPOS, "sl_nba_v": nba_panel.LINEAS, "lin": lin})


def _html_recuadro(tono, rot, val, sub, ver=None) -> str:
    """Un recuadro del pronóstico. `ver` = dirección de «Líneas» con esta línea (_url_lineas): suma el botón «Ver» al lado de la línea.
    Va después de </b> para que _marcar_resultados siga leyendo el título y la línea de las tarjetas guardadas."""
    boton = (f'<a class="nb-ver" href="{_e(ver)}" target="_blank" title="Ver las estadísticas de esta línea" '
             f'aria-label="Ver las estadísticas de {_e(rot.lower())}">Ver</a>' if ver else "")
    return f'<div class="pr-t {tono}{" pr-nv" if ver else ""}"><small>{rot}</small><b>{val}</b>{boton}<em>{sub}</em></div>'


def _html_mejor_jugador(equipos, logos=None, pr=None) -> str:
    """Ranking de los mejores picks de jugadores del partido, de mayor a menor % de acierto (los dos equipos juntos).

    `equipos` = [(sigla, id del equipo, picks)]. Cada fila: rostro, nombre, estadística con el escudo de su equipo y %.
    Solo entran los que llegan a _MJ_MIN y vienen en racha con su línea (_ranking_mj)."""
    logos = logos or {}
    todos, lado_de = [], {}
    for lado, (ab, tid, picks) in zip(("l", "v"), equipos):
        logo = str(logos.get(str(tid), ""))
        esc = (f'<span class="mj-ls"><img src="{_e(logo)}" alt=""></span>'
               if logo.startswith("https://") and not any(c in logo for c in "\"'()<> \\") else f'<i class="mj-ab">{_e(ab)}</i>')
        fotos = _fotos_plantel(tid) if tid else {}
        for c in _ranking_mj(picks):
            todos.append((c, esc, fotos.get(normalizar(c["nombre"]))))
            lado_de[id(c)] = lado
    todos.sort(key=lambda x: _orden_mj(x[0]))
    buenos = todos[:_MJ_MAX]
    def detalle(c, lado):
        """(líneas cortas que se ven, texto completo para el tooltip): forma y racha con esta línea, cara a cara del
        jugador contra este rival y el factor de contexto que más movió el %."""
        rz, nom = c.get("razones") or [], _ETQ_STAT.get(c["stat"].upper(), c["stat"])
        nota = "Línea estimada (sin línea real cargada). " if c.get("linea_est") else "Línea real de la casa. " if c.get("linea_real") else ""
        completo = nota + f'Hoy se esperan {c["prom"]:.1f} {nom}. ' + " · ".join(f"{t} ({_signo(d)})" for t, d in rz)
        lineas = []
        cu = c.get("cuota_casa") or c.get("cuota_est")
        if cu:
            lineas.append(f'Cuota <span class="cu-r">{"" if c.get("cuota_casa") else "~"}{cu:.2f}</span>' + (f" · {_casa_jug(c)}" if c.get("casa") and not c.get("cuota_casa") else ""))
        # línea 1: constancia con esta línea (aciertos en la ventana + racha)
        rc = _forma_linea(c)
        if rc:
            tx = f'Cumplido en {rc["hits"]} de {rc["n"]}'
            if rc["racha"] > 5:
                tx += f' · racha de {rc["racha"]}'
            elif rc["n5"] >= 5:
                tx += f' · {rc["h5"]} de los últimos 5'
            lineas.append(tx)
        # línea 2: el dato de contexto más relevante (cara a cara con el rival; si no hay, lo que más cambia hoy su cifra)
        hj = [g[c["stat"]] for g in (((pr or {}).get("h2h_jug") or {}).get(lado) or {}).get(c.get("k"), []) if g.get(c["stat"]) is not None]
        if len(hj) >= 2:
            lineas.append(f'{sum(v > c["linea"] for v in hj)} de {len(hj)} ante este rival')
        else:
            lineas += [_e(t[0].upper() + t[1:]) for t, _ in rz[:1]]
        css = 'display:block;font-size:.66rem;opacity:.8;line-height:1.3;white-space:normal;margin-top:1px'
        return "".join(f'<span class="mj-x" style="{css}">{t}</span>' for t in lineas), completo

    filas = ""
    for c, esc, foto in buenos:
        lado = lado_de.get(id(c))
        corto, completo = detalle(c, lado)
        try:
            dd = _desplegable_mj(c, (pr or {}).get("ev_l" if lado == "l" else "ev_v"), logos,
                                 equipos[1][1] if lado == "l" else equipos[0][1])
        except Exception:  # noqa: BLE001 — el menú es un extra: si falla, la fila sigue igual
            dd = ""
        etq = _ETQ_STAT.get(c["stat"].upper(), _NOM_STAT.get(c["stat"], c["stat"]))
        fila = (
            f'<span class="mj-f" title="{_e(completo)}">{_cara_mj(c["nombre"], foto)}'
            f'<span class="mj-t"><span class="mj-n">{_e(c["nombre"])}</span>'
            f'<span class="mj-s">{esc}{"~" if c.get("linea_est") else ""}{math.ceil(c["linea"]):.0f}+ {etq}{"<span class=mj-cv>▾</span>" if dd else ""}</span>{corto}</span>'
            f'<span class="mj-pv"><span class="mj-p {"alto" if c["conf"] >= 0.9 else "med"}">{c["conf"]:.0%}</span>'
            f'<a class="mj-ver" href="{_e(_url_estadistica(c))}" target="_blank" title="Abrir sus {etq}" '
            f'aria-label="Ver los datos de {_e(c["nombre"])}: {etq}">Ver</a></span></span>')
        filas += f'<details class="mj-d"><summary>{fila}</summary>{dd}</details>' if dd else fila
    if filas and 'class="mj-d"' in filas:
        filas = '<span class="mj-hint">Toca un jugador para ver contra quién se dio su línea</span>' + filas
    if not filas:
        filas = (f'<span class="mj-v">Hoy ningún jugador llega al {_MJ_MIN:.0%} con cuota de {_CUOTA_MIN_JUG:.2f} o más y la línea '
                 f'superada en {_MJ_RACHA} de sus últimos 5 partidos</span>')
    return f'<span class="mj-g"><span class="mj-c">{filas}</span></span>'


def _combinada(j, pr):
    """La combinada del partido: el pick de hándicap y el de total, con líneas más fáciles (nba_combi.armar); None si falta alguno."""
    lec, lt = _lectura_handicap(pr, j), j.get("linea_total")
    h, t = _picks_handicap(pr, j)[0], _alt_total(pr, lt) if lt else None
    if not h or not t:
        return None
    local, signo, sd = h["lado"] == "local", 1 if t["mas"] else -1, _sd_handicap(pr)
    base = lec["v"] if h["ab"] == lec["ab"] else -lec["v"]
    margen = (pr["margen"] if local else -pr["margen"]) + h["ajuste_forma"]
    ventajas = [{"tipo": "hand", "ab": h["ab"], "tid": str(j["local" if local else "visita"]["id"]), "v": v, "p": _phi((margen + v) / sd),
                 "cuota": _cuota_estimada(_phi((v - base) / _SD_MARGEN))} for v in (h["v"] + i for i in range(15))]
    totales = [{"tipo": "total", "mas": t["mas"], "v": v, "p": _phi(signo * (t["tot_mezcla"] - v) / _SD_TOTAL),
                "cuota": _cuota_estimada(_phi(signo * (float(lt) - v) / _SD_TOTAL))} for v in (t["v"] - signo * i for i in range(15))]
    return nba_combi.armar(ventajas, totales)


def _pata_combinada(x):
    """(título, explicación, lo que pasó) de una línea de la combinada. Las guardadas antes eran de jugadores."""
    if "jug" in x:
        return x["jug"], f'{math.ceil(x["linea"])}+ {_ETQ_STAT[x["stat"]]}', "no jugó" if x.get("res") == "dnp" else f'hizo {x["real"] or 0:g}'
    if x["tipo"] == "total":
        return (f'{"Más" if x["mas"] else "Menos"} de {x["v"]:g} puntos',
                f'Entre los dos suman {math.ceil(x["v"]) if x["mas"] else math.floor(x["v"])} o {"más" if x["mas"] else "menos"}', f'sumaron {x["real"] or 0:g}')
    m = x["real"] or 0
    return f'{x["ab"]} {x["v"]:+g}', _explica_linea(x["ab"], x["v"]).removeprefix("Se cumple si "), f'{"ganó" if m > 0 else "perdió"} por {abs(m):g}'


def _html_combinada(co, logos=None) -> str:
    """Franja de la combinada del partido. Con los resultados puestos (líneas guardadas) marca qué se dio.

    Dentro solo lleva <span>: _marcar_resultados la cambia entera por la que ya tiene resultados."""
    if not co:
        return ('<div class="cb"><span class="cb-h">Combinada del partido<small>Hoy no hay: hace falta un pick de hándicap y otro de total.'
                '</small></span></div>')
    fin, patas = nba_combi.resultado(co), ""
    for x in co.get("patas") or co["jug"]:
        logo = str((logos or {}).get(str(x.get("tid")), ""))
        esc = (f'<img src="{_e(logo)}" alt="">' if logo.startswith("https://") and not any(ch in logo for ch in "\"'()<> \\") else
               _e(x.get("ab") or ("▲" if x["mas"] else "▼")))
        titulo, sub, paso = _pata_combinada(x)
        sub = _e(sub)
        if x.get("res"):
            sub += f' · <span class="cb-r {x["res"]}">{ {"ok": "✓ ", "no": "✕ "}.get(x["res"], "")}{paso}</span>'
        patas += (f'<span class="cb-j"><span class="cb-e">{esc}</span><span class="cb-n"><strong>{_e(titulo)}</strong>{sub}</span>'
                  f'<span class="cb-c">{x["cuota"]:.2f}</span></span>')
    if fin:
        ok, cuota = fin
        sub, clase, nota = ("Se dio" if ok else "Falló"), (" lg-ok" if ok else " lg-no"), ""
    else:
        cuota, clase, sub = co["cuota"], "", f'{co["p"]:.0%} de probabilidad'
        nota = ('<span class="cb-x">Cuota estimada con las líneas principales de las casas, que suelen pagar menos por combinar jugadas del '
                f'mismo partido: si pagan menos de {nba_combi.CUOTA_MIN:.2f}, mejor déjala.</span>')
    return (f'<div class="cb{clase}"><span class="cb-h">Combinada del partido<small>{sub}</small></span>{patas}'
            f'<span class="cb-q">Cuota<strong>{"" if fin else "~"}{cuota:.2f}</strong></span>{nota}</div>')


_RC_MIN_RACHA = 3      # partidos seguidos (desde el más reciente) cumpliendo una línea para que cuente como racha
_RC_MIN_PARTIDOS = 5   # y partidos mínimos en su historial
_RC_MAX = 9            # cuántas rachas se ven de entrada (tres filas de tres); el resto queda en «Ver las demás»


def _rachas_equipo(cands, pts_casas=None, props=None):
    """Las líneas en racha de un equipo que la casa de verdad publica (con su cuota real): por cada jugador y estadística, la línea
    más alta de las que ofrece la casa que lleva cumpliendo _RC_MIN_RACHA partidos seguidos o más. No mira cuán alta o baja es la
    cuota, pero no entra ninguna cuota estimada. El % se calcula igual que en _cerrar_picks.

    Devuelve [{**candidato, linea, conf, cuota, cuota_real, racha, hits, n}], de la racha más larga a la más corta."""
    casa, props, out = _lineas_casa(), props or {}, []
    for c in cands or []:
        s, a = c["stat"], c["ana"]
        vals = a.get("vals") or []
        if len(vals) < _RC_MIN_PARTIDOS or a.get("p_juega", 1) < 0.5:
            continue
        lc = casa.get(normalizar(c["nombre"])) or {}
        real = (props.get(c.get("jid")) or {}).get(s)
        ofrecidas = {}                                       # {línea: cuota de «más de»} que la casa publica de este jugador
        if real:
            ofrecidas[real["linea"]] = real["mas"]
        if lc.get(s) and lc.get("$" + s) and (not real or lc[s] <= real["linea"]):      # una guardada que pasa de la de hoy es de otro día
            ofrecidas.setdefault(lc[s], lc["$" + s])
        elegida = None
        for linea in sorted(ofrecidas, reverse=True):          # de la línea más alta a la más baja: la primera en racha
            r = 0
            for v in reversed(vals):
                if v > linea:
                    r += 1
                else:
                    break
            if r >= _RC_MIN_RACHA:
                elegida = (linea, ofrecidas[linea], r)
                break
        if elegida is None:
            continue
        linea, cuota, racha = elegida
        mod = mj.esperado(c["m"], s, pts_casas)
        mu = mod ** (1 - _PESO_CASA_JUG) * _mu_casa(real, s) ** _PESO_CASA_JUG if real else mod
        out.append(dict(c, linea=linea, conf=min(mj.prob_sobre(mu, s, linea) * a["p_juega"], _CONF_MAX), cuota=cuota, cuota_real=True,
                        racha=racha, hits=sum(v > linea for v in vals), n=len(vals)))
    out.sort(key=lambda c: (-c["racha"], -c["conf"]))
    return out


def _cara_rc(nombre, url) -> str:
    """Rostro redondo (34 px); sin foto, las iniciales."""
    ini = "".join(w[0] for w in nombre.split()[:2]).upper()
    img = f'<img src="{_e(url)}" alt="" loading="lazy">' if url else ""
    return f'<span class="rc-fc">{_e(ini) if not url else ""}{img}</span>'


def _html_rachas(equipos, logos=None, pr=None) -> str:
    """Panel «Líneas en racha»: todas las líneas de jugadores del partido que vienen cumpliéndose partido tras partido, de la racha
    más larga a la más corta, sin importar su cuota. `equipos` = [(sigla, id del equipo, _rachas_equipo)]. Cada fila: rostro,
    nombre, escudo + línea, racha y aciertos en su historial, cuota, % del modelo y «Ver». Las primeras _RC_MAX se ven de entrada."""
    logos = logos or {}
    todas = []
    for ab, tid, lista in equipos:
        logo = str(logos.get(str(tid), ""))
        esc = (f'<img src="{_e(logo)}" alt="">' if logo.startswith("https://") and not any(ch in logo for ch in "\"'()<> \\")
               else f'<i>{_e(ab)}</i>')
        fotos = _fotos_plantel(tid) if tid else {}
        todas += [(c, esc, fotos.get(normalizar(c["nombre"]))) for c in lista or []]
    todas.sort(key=lambda x: (-x[0]["racha"], -x[0]["conf"]))

    def fila(c, esc, foto):
        etq = _ETQ_STAT.get(c["stat"].upper(), _NOM_STAT.get(c["stat"], c["stat"]))
        cuota = f'<span class="rc-x">Cuota <span class="cu-r">{c["cuota"]:.2f}</span> en {_e(nba_cuotas.CASA_JUG)}</span>'
        return (f'<span class="rc-f">{_cara_rc(c["nombre"], foto)}'
                f'<span class="rc-t"><span class="rc-n">{_e(c["nombre"])}</span>'
                f'<span class="rc-s">{esc}{math.ceil(c["linea"]):.0f}+ {etq}</span>'
                f'<span class="rc-x">🔥 {c["racha"]} seguidos · cumplido en {c["hits"]} de {c["n"]}</span>{cuota}</span>'
                f'<span class="rc-pv"><span class="rc-p {"alto" if c["conf"] >= 0.66 else "med"}">{c["conf"]:.0%}</span>'
                f'<a class="rc-ver" href="{_e(_url_estadistica(c))}" target="_blank" title="Abrir sus {etq}" '
                f'aria-label="Ver los datos de {_e(c["nombre"])}: {etq}">Ver</a></span></span>')

    cab = '<span class="rc-h">Mejores picks de jugadores<strong>Líneas en racha</strong></span>'
    if not todas:
        return (f'<div class="rc">{cab}<span class="rc-v">Hoy ningún jugador de este partido lleva una línea de la casa {_RC_MIN_RACHA} o más '
                f'partidos seguidos.</span></div>')
    cuerpo = f'<span class="rc-g">{"".join(fila(*x) for x in todas[:_RC_MAX])}</span>'
    if len(todas) > _RC_MAX:
        cuerpo += (f'<details class="rc-mas"><summary>Ver las {len(todas) - _RC_MAX} restantes</summary>'
                   f'<span class="rc-g">{"".join(fila(*x) for x in todas[_RC_MAX:])}</span></details>')
    return f'<div class="rc">{cab}{cuerpo}</div>'


def _html_pron(j, pr, logos=None) -> str:
    """Bloque del pronóstico dentro de la tarjeta: marcador proyectado, ganador (aunque no sea el favorito) y lectura de las líneas."""
    L, V = j["local"], j["visita"]
    rl, rv = L["abrev"] or L["nombre"][:3].upper(), V["abrev"] or V["nombre"][:3].upper()
    ml = pr["margen"]
    gana_l = ml >= 0
    p_gan = pr["p_local"] if gana_l else 1 - pr["p_local"]
    pl, pv = round(pr["pts_l"]), round(pr["pts_v"])
    if pl == pv:                       # un empate no se muestra: el ganador proyectado se lleva el punto
        pl, pv = (pl + 1, pv) if gana_l else (pl, pv + 1)
    m = abs(ml)
    fuerza = "Muy parejo" if m < 2 else "Ligera ventaja" if m < 5 else "Ventaja clara" if m < 9 else "Amplia ventaja"
    def esc(ab):
        """Escudo chico (16 px) antes de la sigla; si no hay escudo válido, solo la sigla."""
        tid = L["id"] if ab == rl else V["id"] if ab == rv else None
        logo = str((logos or {}).get(str(tid), ""))
        img = ""
        if logo.startswith("https://") and not any(c in logo for c in "\"'()<> \\"):
            img = f'<img class="pr-esc" src="{_e(logo)}" alt="" width="16" height="16">'
        return f"{img}{_e(ab)}"

    cu = j.get("cuotas") or {}
    ml_c = (cu.get("ml") or {}).get("local"), (cu.get("ml") or {}).get("visita")

    def sigla(ab, cuota):
        """Iniciales del equipo y, debajo, la cuota de las casas para que gane (si hay)."""
        return f'<span class="pr-sg"><b>{_e(ab)}</b></span>'
    lec = _lectura_handicap(pr, j)
    # mismo formato que las casas: el ganador proyectado lleva el signo menos
    nuestro = f'{esc(rl if gana_l else rv)} -{_medio(m):.1f}' if round(m, 1) > 0 else "Parejo"
    casas = f' · casas: {_e(lec["ab"])} {lec["v"]:+g}' if lec else ""
    tiles = []
    ids_p = {rl: L["id"], rv: V["id"]}          # sigla → id, para los escudos del detalle desplegable

    def ver_h(ab, v):
        """«Ver» de un hándicap: en «Líneas» se escribe el del local y el de la visita es el opuesto."""
        h = v if ab == rl else -v
        return _url_lineas(j, "handicap", h > 0, h)

    alt = _alt_handicap(pr, j) if lec else None
    if alt:
        # un solo hándicap: el lado y la línea con más probabilidad (local o visita)
        tiles.append(("med", "Pick hándicap", f'{esc(alt["ab"])} {alt["v"]:+g}',
                      _sub_pick(alt, [], alt.get("etq"), alt.get("filas"), expl=_explica_linea(alt["ab"], alt["v"]), ids=ids_p, logos=logos,
                                casa=_cuota_hand(j, lec, alt["ab"])), ver_h(alt["ab"], alt["v"])))
    else:
        tiles.append(("", "Nuestro hándicap", nuestro, fuerza + casas,
                      ver_h(rl if gana_l else rv, -_medio(m)) if round(m, 1) > 0 else None))
    altf = _alt_handicap_fav(pr, j) if lec else None
    if altf:
        tiles.append(("med", "Pick favorito", f'{esc(altf["ab"])} {altf["v"]:+g}',
                      _sub_pick(altf, [], altf.get("etq"), altf.get("filas"), expl=_explica_linea(altf["ab"], altf["v"]), ids=ids_p, logos=logos,
                                casa=_cuota_hand(j, lec, altf["ab"])), ver_h(altf["ab"], altf["v"])))
    elif lec:
        desc = _fav_descartado(pr, j)
        if desc:
            cf, fallos = desc
            tiles.append(("", "Favorito sin pick", f'{esc(cf["ab"])} {cf["v"]:+g}',
                          f'{cf["p"]:.0%} de probabilidad · no se ofrece: ' + _e("; ".join(f.lower() for f in fallos)),
                          ver_h(cf["ab"], cf["v"])))
    lt = j.get("linea_total")
    if lt:
        alt = _alt_total(pr, lt)
        if not alt and abs(_total_mezclado(pr, lt)[1]) > _MAX_DESVIO_TOTAL:
            dv = pr["total"] - float(lt)
            tiles.append(("", "Total sin pick", f'Línea {float(lt):.1f}',
                          f'Proyectamos {pr["total"]:.0f}, {abs(dv):.0f} pts {"por encima" if dv > 0 else "por debajo"} de la línea. '
                          f'Cuando el modelo se aleja más de {_MAX_DESVIO_TOTAL:.0f} pts de la casa, suele fallar el modelo: no se recomienda.',
                          _url_lineas(j, "total", dv > 0, lt)))
        if alt:
            tiles.append(("med", "Pick total", f'{"▲ Más" if alt["mas"] else "▼ Menos"} {alt["v"]:.1f}',
                          _sub_pick(alt, [("Proyectado", f'{pr["total"]:.0f}'), ("Mezcla con línea", f'{alt["tot_mezcla"]:.0f}'), ("Línea casas", f'{float(lt):.1f}')]
                                    + _hist_total(pr, alt, rl, rv),
                                    expl=f'Se cumple si suman {math.ceil(alt["v"]) if alt["mas"] else math.floor(alt["v"]):.0f} '
                                         f'o {"más" if alt["mas"] else "menos"}', ids=ids_p, logos=logos, casa=_cuota_total(j, alt["mas"])),
                          _url_lineas(j, "total", alt["mas"], alt["v"])))
    tiles.append(("med", "Mejores picks de jugadores", "Cuota ~1.50+ y en racha",
                  _html_mejor_jugador([(rl, L["id"], pr.get("picks_l")), (rv, V["id"], pr.get("picks_v"))], logos, pr)))
    chips = [_html_recuadro(*t) for t in tiles]

    return (f'<div class="pr"><div class="pr-marc">'
            f'<div class="pr-eq{" gana" if gana_l else ""}">{sigla(rl, ml_c[0])}<span class="pr-pts">{pl}</span></div>'
            f'<div class="pr-mid">Pronóstico<strong>Gana {_e(rl if gana_l else rv)} · {p_gan:.0%}</strong>{fuerza}</div>'
            f'<div class="pr-eq der{"" if gana_l else " gana"}"><span class="pr-pts">{pv}</span>{sigla(rv, ml_c[1])}</div></div>'
            f'<div class="pr-bar"><i style="width:{pr["p_local"] * 100:.1f}%"></i><i class="v" style="flex:1"></i></div>'
            f'<div class="pr-tiles">{"".join(chips)}</div>'
            f'{_html_rachas([(rl, L["id"], pr.get("rachas_l")), (rv, V["id"], pr.get("rachas_v"))], logos, pr)}'
            f'{_html_contexto(rl, rv, pr, {rl: L["id"], rv: V["id"]}, logos, j, _plegar_sim(sj.html(rl, rv, pr, {rl: L["id"], rv: V["id"]}, logos)))}</div>')


def _pill_cuota(cuota, fav=False) -> str:
    """Ficha «CUOTA 1.65» de las casas para que gane el equipo ('fav' = la cuota más baja, el favorito); '' si no hay."""
    try:
        return (f'<div class="px-cq{" fav" if fav else ""}"><small>Cuota</small><strong>{float(cuota):.2f}</strong></div>'
                if cuota else "")
    except (TypeError, ValueError):
        return ""


def _eq_prox(eq, logos, rol, clase="", cuota=None, fav=False):
    """Escudo + sigla + «LOCAL»/«VISITA» de un equipo de la lista de próximos partidos."""
    ab = eq.get("abrev") or eq["nombre"][:3].upper()
    logo = str(logos.get(str(eq["id"]), ""))
    if logo.startswith("https://") and not any(c in logo for c in "\"'()<> "):
        img = f'<div class="px-lg"><img src="{_e(logo)}" alt=""></div>'
    else:
        img = f'<div class="px-ab">{_e(ab)}</div>'
    cu = f'<div class="px-cu">{_pill_cuota(cuota, fav)}</div>' if _pill_cuota(cuota, fav) else ""
    return f'<div class="px-eq {clase}">{img}<span><b title="{_e(eq["nombre"])}">{_e(ab)}</b><small>{rol}</small></span>{cu}</div>'


def _html_cab_prox(j, logos, pr, hora) -> str:
    """Fila de arriba de la tarjeta: solo el enfrentamiento, con escudos a cada lado, «vs» y la hora al centro."""
    L, V = j["local"], j["visita"]
    ml = ((j.get("cuotas") or {}).get("ml")) or {}
    cl, cv = ml.get("local"), ml.get("visita")
    try:
        fav_l, fav_v = (float(cl) < float(cv)), (float(cv) < float(cl))      # el favorito es quien paga menos
    except (TypeError, ValueError):
        fav_l = fav_v = False
    return (f'<div class="px pm">{_eq_prox(L, logos, "Local", "loc", cl, fav_l)}'
            f'<div class="px-cen"><span class="px-at">vs</span><span class="px-hora">{hora}</span></div>'
            f'{_eq_prox(V, logos, "Visita", "vis", cv, fav_v)}</div>')


def _tono_p(p) -> str:
    """Color del recuadro según la probabilidad del pick: verde (alta), ámbar (media) o rojo (baja)."""
    return "alta" if p >= 0.66 else "media" if p >= 0.60 else "baja"


def _linea_prox(j, pr=None) -> str:
    """Resumen de la fila en recuadros: pick de hándicap, pick de total y cuotas de ganador (con lo que proyecta el modelo)."""
    import re
    rl_, rv_ = j["local"]["abrev"] or "LOC", j["visita"]["abrev"] or "VIS"

    def k(tono, rot, val, *subs):
        return (f'<span class="px-k {tono}"><small>{rot}</small>{val}'
                + "".join(f"<em>{s}</em>" for s in subs if s) + "</span>")

    # línea de las casas, tal como la publican
    casas = ""
    txt = str(j.get("linea_txt") or "").strip()
    if txt:
        m = re.match(r"^(\S+)\s+([+-]?\d+(?:\.\d+)?)$", txt)
        if m and float(m.group(2)) != 0:
            casas = f"{_e(m.group(1))} {float(m.group(2)):+g}"
        elif (m and float(m.group(2)) == 0) or txt.upper() in ("EVEN", "PK", "PICK", "PICK'EM", "PICKEM"):
            casas = "Parejo"
        else:
            casas = _e(txt)
    cards = []
    lec = _lectura_handicap(pr, j) if pr else None
    alt = _alt_handicap(pr, j) if lec else None
    if alt:
        tono = (alt.get("etq") or (None, _tono_p(alt["p"])))[1]
        cards.append(k(tono, "Pick hándicap", f'<b>{_e(alt["ab"])} {alt["v"]:+g}</b>',
                       f'<strong>{alt["p"]:.0%}</strong> · cuota ~{alt["cuota"]:.2f}', f"Casas {casas}" if casas else ""))
    elif casas:
        cards.append(k("", "Hándicap casas", f"<b>{casas}</b>"))
    altf = _alt_handicap_fav(pr, j) if lec else None
    if altf:
        tonof = (altf.get("etq") or (None, _tono_p(altf["p"])))[1]
        cards.append(k(tonof, "Pick favorito", f'<b>{_e(altf["ab"])} {altf["v"]:+g}</b>',
                       f'<strong>{altf["p"]:.0%}</strong> · cuota ~{altf["cuota"]:.2f}', "Revisado a fondo ✔"))
    if j.get("linea_total"):
        t = float(j["linea_total"])
        at = _alt_total(pr, t) if pr else None
        if at:
            cls = "px-mas" if at["mas"] else "px-menos"
            cards.append(k(_tono_p(at["p"]), "Pick total",
                           f'<b class="{cls}">{"▲ Más" if at["mas"] else "▼ Menos"} {at["v"]:.1f}</b>',
                           f'<strong>{at["p"]:.0%}</strong> · cuota ~{at["cuota"]:.2f}',
                           f'Línea {t:.1f} · proy. {pr["total"]:.0f}'))
        else:
            cards.append(k("", "Total de puntos", f"<b>{t:.1f}</b>", "ambos equipos"))
    ml = (j.get("cuotas") or {}).get("ml") or {}
    if ml.get("local") and ml.get("visita"):
        modelo = ""
        if pr:
            gana_l = pr["margen"] >= 0
            p_gan = pr["p_local"] if gana_l else 1 - pr["p_local"]
            pl_, pv_ = round(pr["pts_l"]), round(pr["pts_v"])
            if pl_ == pv_:
                pl_, pv_ = (pl_ + 1, pv_) if gana_l else (pl_, pv_ + 1)
            modelo = f'Modelo: <strong>{_e(rl_ if gana_l else rv_)} {p_gan:.0%}</strong> · {pl_}-{pv_}'
        cards.append(k("gan", "Cuota ganador",
                       f'<b class="gb"><span>{_e(rl_)} <u>{ml["local"]:.2f}</u></span><span>{_e(rv_)} <u>{ml["visita"]:.2f}</u></span></b>',
                       modelo))
    if pr and (pr.get("p_sorpresa") or 0) >= _P_SORPRESA_ALERTA:
        cards.append(k("alerta", "⚠ Sorpresa posible", f'<b>{_e(pr["dog_ab"])} {pr["p_sorpresa"]:.0%}</b>', "contra las casas"))
    return "".join(cards) or "<span><em>sin línea aún</em></span>"


# --- Registro de picks: se guardan al verlos y se corrigen solos cuando el partido termina --------------------------
# Sirve para medir cuánto acierta de verdad cada nivel de confianza. Se guarda en .cache_picks/ (junto a este archivo): picks.json
# con todos los partidos y vistas/ con la tarjeta de cada uno. Nada se borra con el tiempo, y como Streamlit Cloud vacía el disco al
# reiniciar, todo se copia en GitHub igual que el de fútbol (respaldo_github). Se guarda la última versión vista ANTES del partido; si
# se abre por primera vez en juego, queda marcado con «vivo» y no cuenta en ninguna estadística (ver _para_medir).
_DIR_REGISTRO = Path(os.environ.get("NBA_PICKS_DIR") or Path(__file__).parent / ".cache_picks")   # NBA_PICKS_DIR: carpeta que sí persista
_RUTA_REGISTRO = _DIR_REGISTRO / "picks.json"
_RUTA_REGISTRO_BAK = _DIR_REGISTRO / "picks.bak.json"     # última copia buena, antes de cada guardado
_DIR_VISTAS = _DIR_REGISTRO / "vistas"                    # la tarjeta de cada partido tal como se vio
_NUBE = rgh.Respaldo("historial_nba", aparte=("vistas/",), cada=900)
_CANDADO_REGISTRO = threading.Lock()
_RE_HANDICAP = re.compile(r"^(\S+)\s+([+-]?\d+(?:\.\d+)?)$")
_CLAVE_RES_TS = "nba_pk_res_ts"
_ESPERA_RESOLVER_S = 90     # cada cuánto se buscan resultados nuevos (como máximo)


def _leer_json_dict(ruta):
    d = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(d, dict):
        raise ValueError("el historial no es un diccionario")
    return d


def _fusionar_nube(rel, datos) -> bool:
    """Junta el historial que había en GitHub con el que ya hay en el disco."""
    if rel == "picks.json":
        _guardar_registro(_fusionar_registro(_leer_json_dict(_RUTA_REGISTRO), json.loads(datos))[0])
    return rel == "picks.json"


def _traer_historial():
    """Al arrancar trae de GitHub el historial guardado. Solo hace algo la primera vez."""
    if not _NUBE.activo() or _NUBE.estado()["restaurado"]:
        return
    try:
        n = _NUBE.restaurar(_DIR_REGISTRO, _fusionar_nube)
        if not n and _NUBE.estado()["restaurado_ok"] and _RUTA_REGISTRO.exists():      # en GitHub aún no había nada: se sube lo del disco
            _guardar_registro(_leer_json_dict(_RUTA_REGISTRO))
    except Exception:  # noqa: BLE001
        log.exception("no se pudo traer el historial de GitHub")


def _guardar_vista(gid, vista) -> bool:
    """Guarda la tarjeta de un partido en su archivo (solo si cambió)."""
    ruta, txt = _DIR_VISTAS / f"{gid}.json", json.dumps(vista, ensure_ascii=False, default=_json_def)
    try:
        if not ruta.exists() or ruta.read_text(encoding="utf-8") != txt:
            _DIR_VISTAS.mkdir(parents=True, exist_ok=True)
            tmp = ruta.with_suffix(".tmp")
            tmp.write_text(txt, encoding="utf-8")
            os.replace(tmp, ruta)
            _NUBE.encolar(ruta, rel=f"vistas/{gid}.json")
        return True
    except Exception:  # noqa: BLE001
        log.exception("no se pudo guardar la tarjeta de %s", gid)
        return False


def _leer_vista(gid, r) -> dict:
    """La tarjeta guardada de un partido: {"cab", "pron", "css"}; {} si no tiene."""
    v = r.get("vista")
    if not v or isinstance(v, dict):           # los guardados antes la llevaban dentro
        return v or {}
    ruta = _DIR_VISTAS / f"{gid}.json"
    try:
        return json.loads(ruta.read_text(encoding="utf-8")) if _NUBE.traer(ruta, f"vistas/{gid}.json") else {}
    except Exception:  # noqa: BLE001
        log.exception("no se pudo leer la tarjeta de %s", gid)
        return {}


def _cargar_registro() -> dict:
    """El historial guardado. Si el archivo no existe, {} (o la última copia buena). Si existe pero no se puede leer,
    se aparta una copia del dañado y se usa la última copia buena: nunca se devuelve {} en silencio, porque el
    siguiente guardado pisaría todo el historial."""
    _traer_historial()
    if not _RUTA_REGISTRO.exists():
        try:
            return _leer_json_dict(_RUTA_REGISTRO_BAK) if _RUTA_REGISTRO_BAK.exists() else {}
        except Exception:  # noqa: BLE001
            return {}
    try:
        return _leer_json_dict(_RUTA_REGISTRO)
    except Exception as e:  # noqa: BLE001
        log.exception("no se pudo leer el historial de picks")
        try:
            import shutil
            dest = _RUTA_REGISTRO.with_name(f"picks.danado-{time.strftime('%Y%m%d-%H%M%S')}.json")
            shutil.copy2(_RUTA_REGISTRO, dest)
            aviso = f"el historial no se pudo leer ({type(e).__name__}); se apartó una copia en {dest.name}"
        except Exception:  # noqa: BLE001
            aviso = f"el historial no se pudo leer ({type(e).__name__})"
        try:
            st.session_state["nba_pk_err_guardar"] = aviso
        except Exception:  # noqa: BLE001
            pass
        try:
            return _leer_json_dict(_RUTA_REGISTRO_BAK)
        except Exception:  # noqa: BLE001
            return {}


def _guardar_registro(reg: dict) -> bool:
    try:
        with _CANDADO_REGISTRO:
            _DIR_REGISTRO.mkdir(parents=True, exist_ok=True)
            for gid, r in reg.items():
                if isinstance(r.get("vista"), dict) and _guardar_vista(gid, r["vista"]):
                    r["vista"] = True
            try:        # antes de pisar el archivo, se conserva la versión anterior si estaba sana
                previo = _RUTA_REGISTRO.read_bytes()
                reg = _fusionar_registro(reg, json.loads(previo))[0]       # lo que está en el disco y falta aquí no se pierde
                _RUTA_REGISTRO_BAK.write_bytes(previo)
            except Exception:  # noqa: BLE001
                pass
            tmp = _RUTA_REGISTRO.with_suffix(".tmp")
            tmp.write_text(json.dumps(reg, ensure_ascii=False, default=_json_def), encoding="utf-8")
            os.replace(tmp, _RUTA_REGISTRO)
        _NUBE.encolar(_RUTA_REGISTRO, rel="picks.json")
        return True
    except Exception as e:  # noqa: BLE001
        log.exception("no se pudo guardar el historial de picks")
        st.session_state["nba_pk_err_guardar"] = f"{type(e).__name__}: {e}"     # se muestra en el Historial
        return False


def _json_def(o):
    """Para guardar en JSON lo que venga de numpy (escalares y arreglos) sin que falle todo el guardado."""
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "item"):
        return o.item()
    return str(o)


def _registro_partido(j, pr, dia) -> dict:
    """Lo que se guarda de un partido: pronóstico, lectura de líneas y los picks de jugadores."""
    L, V = j["local"], j["visita"]
    rl, rv = L["abrev"] or L["nombre"][:3].upper(), V["abrev"] or V["nombre"][:3].upper()
    picks = [{"tid": str(eq["id"]), "jug": c["nombre"], "k": c["k"], "stat": c["stat"], "linea": c["linea"],
              "conf": round(c["conf"], 3), "res": None, "real": None,
              "ab": rl if eq is L else rv, "etq": list(c.get("etq") or []),
              "riesgo": bool(c.get("riesgo")), "corr": bool(c.get("corr"))}
             for eq, lista in ((L, pr.get("picks_l")), (V, pr.get("picks_v"))) for c in lista or []]
    # los «Mejores picks de jugadores» tal como se muestran (línea de la casa o estimada, % con contexto): se guardan
    # aparte para poder comprobarlos después contra el box score
    mejores = []
    try:
        for eq, ab, lista in ((L, rl, pr.get("picks_l")), (V, rv, pr.get("picks_v"))):
            for c in _ranking_mj(lista):
                mejores.append({"tid": str(eq["id"]), "ab": ab, "jug": c["nombre"], "k": c["k"], "stat": c["stat"],
                                "linea": c["linea"], "conf": round(c["conf"], 3),
                                "conf_base": round(c["conf"], 3), "esperado": round(c["prom"], 1),
                                "cuota": round(c.get("cuota_casa") or c.get("cuota_est") or 0, 2) or None,
                                "tipo_linea": "real" if c.get("linea_real") else "estimada" if c.get("linea_est") else "modelo",
                                "etq": [t for t, _ in c["razones"]][:4], "res": None, "real": None})
        mejores.sort(key=lambda m: -m["conf"])
    except Exception:  # noqa: BLE001
        log.exception("no se pudieron preparar los mejores picks para el historial")
        mejores = []
    menos = []
    try:
        menos = [{"tid": str(eq["id"]), "ab": ab, "jug": c["nombre"], "k": c["k"], "stat": c["stat"], "linea": c["linea"],
                  "conf": round(c["conf"], 3), "cuota": round(c["cuota_casa"], 2), "lado": "menos", "res": None, "real": None}
                 for eq, ab, lista in ((L, rl, pr.get("menos_l")), (V, rv, pr.get("menos_v"))) for c in lista or []]
    except Exception:  # noqa: BLE001
        log.exception("no se pudieron preparar los «Menos de» para el historial")
    lt = j.get("linea_total")
    fav = pr.get("fav_local")
    ah, af = _picks_handicap(pr, j)
    at = _alt_total(pr, lt) if lt else None
    ml = ((j.get("cuotas") or {}).get("ml")) or {}
    return {"alt_hand": ah and {"ab": ah["ab"], "v": ah["v"], "p": round(ah.get("p") or 0, 3), "cuota": round(ah.get("cuota") or 0, 2)},
            "alt_fav": af and {"ab": af["ab"], "v": af["v"], "p": round(af.get("p") or 0, 3), "cuota": round(af.get("cuota") or 0, 2)},
            "alt_total": at and {"mas": bool(at["mas"]), "v": at["v"], "p": round(at.get("p") or 0, 3), "cuota": round(at.get("cuota") or 0, 2)},
            "cuota_ml": {"l": ml.get("local"), "v": ml.get("visita")},       # cuotas de ganador del mercado, para medir el ROI del ganador
            "fecha": f"{dia:%Y%m%d}", "ab_l": rl, "ab_v": rv, "margen": round(pr["margen"], 2), "total": round(pr["total"], 1),
            "total_modelo": round(pr.get("total_modelo", pr["total"]), 1),     # sin corregir: sirve para aprender el sesgo
            "fav": None if fav is None else ("l" if fav else "v"), "p_sorpresa": round(pr.get("p_sorpresa") or 0, 3),
            "linea_total": float(lt) if lt else None, "linea_txt": str(j.get("linea_txt") or ""),
            "picks": picks, "mejores": mejores, "menos": menos, "combi": _combinada(j, pr), "cerrado": False, "v_modelo": _VERSION_MODELO}


def _para_medir(reg) -> dict:
    """Los partidos que cuentan para medir aciertos: los guardados antes de empezar. En juego las cuotas ya siguen al marcador."""
    return {g: r for g, r in reg.items() if not r.get("vivo")}


def _sin_guardar(juegos) -> list:
    """Los partidos en juego que todavía no están en el historial; [] mientras no se sepa qué había en GitHub."""
    reg = _cargar_registro()
    if _NUBE.activo() and not _NUBE.estado()["restaurado_ok"]:
        return []
    return [j for j in juegos if str(j["id"]) not in reg]


def _registrar(juegos, pron, dia, vistas=None, vivo=False):
    """Guarda (o actualiza, mientras el partido no termine) los picks de los partidos que se están mostrando.
    `vistas` = {id del partido: {"cab", "pron", "css"}}: el HTML de la tarjeta tal como se vio, para mostrarla igual en el Historial.
    `vivo` = se abrieron con el partido ya empezado.

    Cada partido se guarda por separado: si uno falla, los demás igual se guardan y el error queda anotado (se muestra
    arriba de las tarjetas y en el Historial) en vez de perderse en silencio. Devuelve True si todo salió bien."""
    reg, cambio, errores = _cargar_registro(), False, []
    for j in juegos:
        pr = pron.get(j["id"])
        gid = str(j["id"])
        if not pr or reg.get(gid, {}).get("cerrado") or reg.get(gid, {}).get("final"):
            continue
        try:
            nuevo = json.loads(json.dumps(_registro_partido(j, pr, dia), default=_json_def))   # mismo formato que el guardado
        except Exception as e:  # noqa: BLE001
            log.exception("historial: no se pudo preparar el partido %s", gid)
            errores.append(f"{j['local'].get('abrev')}-{j['visita'].get('abrev')}: {type(e).__name__}: {e}")
            continue
        if vivo:
            nuevo["vivo"] = True
        v = (vistas or {}).get(j["id"])
        nuevo["vista"] = bool(v and _guardar_vista(gid, v)) or reg.get(gid, {}).get("vista")      # sin tarjeta ahora, queda la que ya estaba
        if reg.get(gid) != nuevo:
            reg[gid], cambio = nuevo, True
    guardado = _guardar_registro(reg) if cambio else True
    if errores:
        st.session_state["nba_pk_err_guardar"] = "no se guardó " + " | ".join(errores[:3])
    return guardado and not errores


def _resolver_partido(gid, r, x) -> bool:
    """Completa el resultado de un partido terminado (x = el partido del marcador).
    True si algo cambió y hay que guardar. El marcador (ganador/total/hándicap) se anota en cuanto el partido termina;
    los picks de jugadores se resuelven cuando el box score ya está completo (si no, se reintenta la próxima vez)."""
    import ficha_equipos as fe
    pl, pv = x["local"]["puntos"], x["visita"]["puntos"]
    if pl is None or pv is None:
        return False
    cambio = False
    if not r.get("final"):
        r["final"] = [int(pl), int(pv)]
        for k, lado in (("id_l", "local"), ("id_v", "visita")):
            if x[lado].get("id") is not None:
                r[k] = str(x[lado]["id"])
        r["ok_gana"] = (pl > pv) == (r["margen"] >= 0)
        if r.get("fav"):
            r["sorpresa"] = (pl > pv) != (r["fav"] == "l")       # ganó el underdog
        lt = r.get("linea_total")
        if lt and pl + pv != lt:
            r["ok_total"] = ((pl + pv) > lt) == (r["total"] >= lt)
        m = _RE_HANDICAP.match(str(r.get("linea_txt") or "").strip())
        if m and m.group(1) in (r["ab_l"], r["ab_v"]) and float(m.group(2)) != 0:
            ab, v = m.group(1), float(m.group(2))
            real = ((pl - pv) if ab == r["ab_l"] else (pv - pl)) + v          # >0: ese equipo cubrió
            pred = (r["margen"] if ab == r["ab_l"] else -r["margen"]) + v
            if real != 0:
                r["ok_hand"] = (real > 0) == (pred > 0)
        ah, at = r.get("alt_hand"), r.get("alt_total")
        if ah:
            r["ok_alt_hand"] = ((pl - pv) if ah["ab"] == r["ab_l"] else (pv - pl)) + ah["v"] > 0
        af = r.get("alt_fav")
        if af:
            r["ok_alt_fav"] = ((pl - pv) if af["ab"] == r["ab_l"] else (pv - pl)) + af["v"] > 0
        if at:
            r["ok_alt_total"] = ((pl + pv) > at["v"]) == at["mas"]
        nba_combi.resolver(r.get("combi"), pl, pv, r["ab_l"])
        cambio = True
    caja = fe._caja(gid)     # el partido ya terminó: es seguro bajar y guardar su box score
    jugs = (caja or {}).get("jugadores") or []
    if not jugs:
        # _caja se traga los errores y devuelve None: se repite la llamada para mostrar el motivo real en el Historial
        try:
            c2 = nba_extra.box_compacto(gid)
            motivo = "ESPN no devolvió equipos/jugadores" if not (c2 and c2.get("equipos")) else "el box score no trae la lista de jugadores"
        except Exception as e:  # noqa: BLE001
            motivo = f"{type(e).__name__}: {e}"
        st.session_state.setdefault("nba_pk_err_res", []).append(f"box score del partido {gid} ({r['ab_l']}-{r['ab_v']}): {motivo}")
        return cambio            # box score todavía vacío: se reintenta, sin cerrar el partido
    por = {(str(jg.get("team_id")), normalizar(jg.get("Jugador", ""))): jg for jg in jugs}
    equipos_caja = {str(jg.get("team_id")) for jg in jugs}
    completo = True
    for p in list(r["picks"]) + list(r.get("mejores") or []) + list(r.get("menos") or []) + list((r.get("combi") or {}).get("jug") or []):
        if p.get("res") in ("ok", "no", "dnp"):
            continue
        if str(p["tid"]) not in equipos_caja:
            completo = False       # ese equipo aún no viene en el box score: no es "no jugó", es que falta el dato
            continue
        jg = por.get((str(p["tid"]), p["k"]))
        if not jg or not (jg.get("MIN") or 0) > 0:
            p["res"] = "dnp"                   # no jugó: el pick no cuenta
            cambio = True
            continue
        v = _valor(jg, p["stat"])
        if v is not None:
            p["real"], p["res"] = v, ("ok" if (v < p["linea"] if p.get("lado") == "menos" else v > p["linea"]) else "no")
            cambio = True
        else:
            completo = False
    if completo:
        r["cerrado"] = True
        cambio = True
    return cambio


def _resolver_registro(forzar: bool = False):
    """Busca los partidos guardados que ya terminaron y anota sus resultados (a lo más cada _ESPERA_RESOLVER_S)."""
    from datetime import datetime, timedelta
    ss = st.session_state
    if not forzar and time.time() - ss.get(_CLAVE_RES_TS, 0) < _ESPERA_RESOLVER_S:
        return
    ss[_CLAVE_RES_TS] = time.time()
    ss["nba_pk_err_res"] = []
    reg = _cargar_registro()
    pend = [g for g, r in reg.items() if not r.get("cerrado")]
    hoy, cambio = f"{_hoy_et():%Y%m%d}", False
    cache_sb = {}

    def marcador(fecha):
        if fecha not in cache_sb:
            try:
                cache_sb[fecha] = {str(x["id"]): x for x in nba.scoreboard(fecha)}
            except Exception as e:  # noqa: BLE001
                ss["nba_pk_err_res"].append(f"marcador {fecha}: {type(e).__name__}: {e}")
                cache_sb[fecha] = {}
        return cache_sb[fecha]

    estados = {}
    for gid in pend:
        r = reg[gid]
        if r["fecha"] > hoy:
            estados[gid] = "es de un día futuro (ET)"
            continue
        f0 = datetime.strptime(r["fecha"], "%Y%m%d")
        x = None
        for f in (r["fecha"], f"{f0 + timedelta(days=1):%Y%m%d}", f"{f0 - timedelta(days=1):%Y%m%d}"):   # por si ESPN lo pasó de día
            x = marcador(f).get(str(gid))
            if x:
                break
        if not x:
            estados[gid] = "no aparece en el marcador de ESPN (ni ese día ni los vecinos)"
            continue
        if x["estado"] != "post":
            estados[gid] = "todavía no empieza" if x["estado"] == "pre" else "en juego"
            continue
        estados[gid] = "terminado: esperando box score completo"
        try:
            cambio = _resolver_partido(gid, r, x) or cambio
            if r.get("cerrado"):
                estados[gid] = "resuelto"
        except Exception as e:  # noqa: BLE001
            ss["nba_pk_err_res"].append(f"partido {gid}: {type(e).__name__}: {e}")
    ss["nba_pk_estados"] = estados
    ss["nba_pk_hoy_et"] = hoy
    if cambio:
        _guardar_registro(reg)


_ALIAS_AB = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}
_DIAS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def _mapa_escudos():
    """({id: url del escudo}, {sigla ESPN: id}) para pintar los escudos del historial; vacíos si no se pueden leer."""
    try:
        import ficha_equipos
        eqs = ficha_equipos._equipos()
        return {e["id"]: e["logo"] for e in eqs}, {e["abbr"].upper(): e["id"] for e in eqs}
    except Exception:  # noqa: BLE001
        return {}, {}


@st.cache_data(ttl=3600, show_spinner=False)
def _fotos_plantel(tid) -> dict:
    """{nombre normalizado: url de la foto} de los jugadores del plantel de un equipo (vacío si ESPN no responde)."""
    try:
        import ficha_equipos
        js = ficha_equipos._json(f"{nba.BASE}/teams/{tid}/roster") or {}
        crudos = js.get("athletes") or []
        if crudos and isinstance(crudos[0], dict) and "items" in crudos[0]:
            crudos = [a for g in crudos for a in g.get("items", [])]
        out = {}
        for a in crudos:
            url = (a.get("headshot") or {}).get("href") or (
                f"https://a.espncdn.com/i/headshots/nba/players/full/{a['id']}.png" if a.get("id") else "")
            if url.startswith("https://") and not any(c in url for c in "\"'()<> \\"):
                out[normalizar(a.get("displayName") or a.get("fullName") or "")] = url
        return out
    except Exception:  # noqa: BLE001
        return {}


def _cara(nombre, url) -> str:
    ini = "".join(w[0] for w in nombre.split()[:2]).upper()
    img = (f'<img src="{_e(url)}" alt="" loading="lazy" style="position:absolute;left:0;top:2px;width:30px !important;'
           f'height:30px !important;max-width:none !important;object-fit:cover;object-position:top center;margin:0;border-radius:0">') if url else ""
    return (f'<span class="pk-fc" style="position:relative;display:inline-block;flex:none;width:30px;height:30px;min-width:30px;'
            f'border-radius:50%;overflow:hidden">{_e(ini) if not url else ""}{img}</span>')


def _cara_mini(nombre, url) -> str:
    """Rostro redondo de 22 px (para listas apretadas); sin foto, las iniciales."""
    ini = "".join(w[0] for w in nombre.split()[:2]).upper()
    img = (f'<img src="{_e(url)}" alt="" loading="lazy" style="position:absolute;left:0;top:1px;width:22px !important;'
           f'height:22px !important;max-width:none !important;object-fit:cover;object-position:top center;margin:0;border-radius:0">') if url else ""
    return (f'<span style="position:relative;display:inline-block;flex:none;width:22px;height:22px;min-width:22px;border-radius:50%;'
            f'overflow:hidden;background:#e2e8f0;border:1px solid #cbd5e1;font-size:.52rem;font-weight:800;color:#64748b;'
            f'line-height:20px;text-align:center">{_e(ini) if not url else ""}{img}</span>')


def _escudo_hist(ab, tid, logos) -> str:
    logo = str(logos.get(str(tid), ""))
    if logo.startswith("https://") and not any(c in logo for c in "\"'()<> \\"):
        return (f'<div class="hx-lg"><img src="{_e(logo)}" alt="" style="width:22px !important;height:22px !important;'
                f'max-width:none !important;margin:0;border-radius:0;object-fit:contain"></div>')
    return f'<div class="hx-lg">{_e(ab)}</div>'


def _veredictos(r):
    """Qué se pronosticó del partido y si se dio: [(clase, etiqueta, valor, detalle, equipo)] con clase ok / no / med (empate con la línea).

    «equipo» es la abreviatura del equipo del pick (para mostrar su escudo) o None si el veredicto no es de un equipo."""
    fin = r.get("final")
    if not fin:
        return []
    pl, pv = int(fin[0]), int(fin[1])
    ab_l, ab_v, m = r["ab_l"], r["ab_v"], r["margen"]
    out = []
    sl, sv = _simulacion(r)          # el ganador es el del marcador simulado (el mismo que muestra la fila «Simulación»)
    gana_l = sl > sv
    out.append(("ok" if (pl > pv) == gana_l else "no", "Ganador", ab_l if gana_l else ab_v,
                f'Ganó {ab_l if pl > pv else ab_v}', ab_l if gana_l else ab_v))
    h = _RE_HANDICAP.match(str(r.get("linea_txt") or "").strip())
    if h and h.group(1) in (ab_l, ab_v) and float(h.group(2)) != 0:
        ab, v = h.group(1), float(h.group(2))
        otro = ab_v if ab == ab_l else ab_l
        borde = (m if ab == ab_l else -m) + v
        pick, pv_ = (ab, v) if borde >= 0 else (otro, -v)
        real = ((pl - pv) if pick == ab_l else (pv - pl)) + pv_
        out.append(("med" if real == 0 else "ok" if real > 0 else "no", "Hándicap", f"{pick} {pv_:+g}".replace("-", "−"),
                    "", pick))
    lt = r.get("linea_total")
    if lt:
        mas, tot = r["total"] >= lt, pl + pv
        out.append(("med" if tot == lt else "ok" if (tot > lt) == mas else "no", "Total de puntos",
                    f'{"Más" if mas else "Menos"} {lt:.1f}', f"Simulado {sl + sv} pts · Real {tot} pts", None))
    return out


def _simulacion(r):
    """Marcador proyectado (local, visita) tal como se mostraba en el pronóstico."""
    m = r["margen"]
    tl, tv = round((r["total"] + m) / 2), round((r["total"] - m) / 2)
    if tl == tv:
        tl, tv = (tl + 1, tv) if m >= 0 else (tl, tv + 1)
    return tl, tv


def _marcador_hist(ab_l, id_l, pl, ab_v, id_v, pv, logos) -> str:
    return (f'<div class="hx-m"><div class="hx-e{" gana" if pl > pv else ""}">{_escudo_hist(ab_l, id_l, logos)}{_e(ab_l)}<b>{pl}</b></div>'
            f'<span class="hx-sep">–</span>'
            f'<div class="hx-e{" gana" if pv > pl else ""}"><b>{pv}</b>{_e(ab_v)}{_escudo_hist(ab_v, id_v, logos)}</div></div>')


def _completar_sim(reg, limite):
    """Partidos ya jugados que se guardaron SIN simulación de jugadores: la recalcula (una vez) para poder compararla con lo real.

    Usa los datos de hoy, no los exactos de antes del partido; por eso queda marcada como «recalculada» (sim_retro)."""
    hechos = sorted((g for g, r in reg.items() if r.get("cerrado")
                     and any(p.get("res") in ("ok", "no", "dnp") for p in r.get("picks", []))),
                    key=lambda g: reg[g]["fecha"], reverse=True)[:limite]
    cambio = False
    faltan = [g for g in hechos if not reg[g].get("sim") and not reg[g].get("sim_intento")]
    if not faltan:
        return
    with st.spinner("Recalculando la simulación de partidos que se guardaron sin ella…"):
        for g in faltan:
            r = reg[g]
            r["sim_intento"], cambio = True, True
            try:
                if not (r.get("id_l") and r.get("id_v")):
                    continue
                f = r["fecha"]
                j = {"id": g, "local": {"id": r["id_l"], "abrev": r["ab_l"], "nombre": r["ab_l"]},
                     "visita": {"id": r["id_v"], "abrev": r["ab_v"], "nombre": r["ab_v"]},
                     "linea_txt": r.get("linea_txt"), "linea_total": r.get("linea_total")}
                pr = _pronostico(str(r["id_l"]), str(r["id_v"]), f"{f[:4]}-{f[4:6]}-{f[6:8]}")
                if not pr:
                    continue
                pr = _con_mercado(pr, j, 0.0)
                if pr.get("sim_jug"):
                    r["sim"] = json.loads(json.dumps(pr["sim_jug"], default=_json_def))
                    r["sim_retro"] = True
            except Exception:  # noqa: BLE001 — es un extra: si falla, el partido se queda sin la tabla
                continue
    if cambio:
        _guardar_registro(reg)


def _html_comparacion(gid, r, id_l, id_v) -> str:
    """Tabla «simulado vs real» por jugador de un partido ya jugado: sirve para ver si el sistema acertó cada estadística."""
    import ficha_equipos as fe
    sim = r.get("sim")
    if not sim or not gid:
        return ""
    try:
        caja = fe._caja(str(gid))
    except Exception:  # noqa: BLE001
        caja = None
    if not caja:
        return ""
    por = {(str(jg.get("team_id")), normalizar(jg.get("Jugador", ""))): jg for jg in caja.get("jugadores", [])}
    cols = (("PTS", "PTS", 4.0), ("REB", "REB", 2.0), ("AST", "AST", 2.0), ("3PM", "3P", 1.0))
    th = "padding:6px 8px;text-align:center;font-size:.72rem;color:#475569;border-bottom:1px solid #e2e8f0;white-space:nowrap"
    cabeza = "".join('<th style="' + th + '">' + t + "</th>" for _, t, _ in cols)
    bloques, tot_ok, tot_n = [], 0, 0
    for ab, tid in ((r["ab_l"], id_l), (r["ab_v"], id_v)):
        eq = (sim.get("equipos") or {}).get(ab)
        if not eq:
            continue
        filas = []
        for f in eq.get("filas", []):
            jg = por.get((str(tid), f.get("k") or normalizar(f.get("nombre", ""))))
            if not jg or not (jg.get("MIN") or 0) > 0:
                continue                      # no jugó: no hay nada que comparar
            celdas = []
            for stat, tit, tol in cols:
                try:
                    est = f["est"][stat][0]
                except Exception:  # noqa: BLE001
                    est = None
                real = _valor(jg, stat)
                if est is None or real is None:
                    celdas.append(f'<td style="{th};border-bottom:1px solid #f1f5f9">—</td>')
                    continue
                bien = abs(real - est) <= tol
                tot_ok, tot_n = tot_ok + bien, tot_n + 1
                col, fondo = ("#166534", "#dcfce7") if bien else ("#991b1b", "#fee2e2")
                pk = [c for c in f.get("picks", []) if c.get("stat") == stat]
                marca = "".join(f'<div style="font-size:.66rem;color:#475569">Más de {c["linea"]:g}: '
                                f'{"✅" if real > c["linea"] else "❌"}</div>' for c in pk)
                celdas.append(f'<td style="padding:6px 8px;text-align:center;background:{fondo};border-bottom:1px solid #fff">'
                              f'<div style="font-weight:800;color:{col}">{real:g}</div>'
                              f'<div style="font-size:.68rem;color:#64748b">sim {est:.1f}</div>{marca}</td>')
            filas.append(f'<tr><td style="padding:6px 8px;font-weight:600;border-bottom:1px solid #f1f5f9;white-space:nowrap">'
                         f'{_e(f.get("nombre", ""))}</td>{"".join(celdas)}</tr>')
        if filas:
            bloques.append(f'<div style="margin-top:8px;font-weight:800;color:#334155">{_e(ab)}</div>'
                           f'<table style="width:100%;border-collapse:collapse;font-size:.82rem"><tr>'
                           f'<th style="{th};text-align:left">Jugador</th>{cabeza}</tr>'
                           f'{"".join(filas)}</table>')
    if not bloques:
        return ""
    resumen = f" · {tot_ok} de {tot_n} dentro del margen" if tot_n else ""
    return (f'<details open style="margin-top:10px;border:1px solid #c7d2fe;border-radius:12px;background:#fff;padding:8px 12px">'
            f'<summary style="cursor:pointer;font-weight:800;color:#4338ca">🎯 Simulado vs real por jugador{resumen}</summary>'
            f'<div style="font-size:.72rem;color:#64748b;margin:4px 0">Verde: el real quedó cerca de lo simulado '
            f'(±4 pts, ±2 reb, ±2 ast, ±1 triple). Rojo: se desvió. ✅/❌ = si se dio el pick.</div>'
            + ('<div style="font-size:.72rem;color:#b45309;margin:4px 0">⚠ Simulación recalculada hoy: este partido se guardó antes de '
               'que se guardara la simulación, así que usa datos de ahora y no los exactos de antes del partido.</div>' if r.get("sim_retro") else "")
            + f'{"".join(bloques)}</details>')


def _html_historial(reg, limite, con_sim=True) -> str:
    """Partidos ya resueltos: escudos, fecha, marcador, si se dieron hándicap/total/marcador y los picks de jugadores."""
    logos, abr_id = _mapa_escudos()
    juegos = [dict(r, _gid=g) for g, r in reg.items()
              if any(p.get("res") in ("ok", "no", "dnp") for p in list(r.get("picks", [])) + list(r.get("mejores") or []))]
    juegos.sort(key=lambda r: r["fecha"], reverse=True)

    def item(p, fotos):
        res = p.get("res")
        clase, marca = {"ok": ("hit", "✅ Acertado"), "no": ("fail", "❌ Fallado")}.get(res, ("dnp", "➖ No jugó"))
        etq = p.get("etq") or []
        sube = f' <em>({_e(" · ".join(etq))})</em>' if etq else ""
        aviso = " ⚠" if p.get("riesgo") else ""
        enlace = ' <span class="pk-cor" title="Depende de lo mismo que otro pick">🔗</span>' if p.get("corr") else ""
        real = f' · hizo {p["real"]:g}' if p.get("real") is not None else ""
        cara = _cara(p["jug"], fotos.get(p.get("k") or normalizar(p["jug"])))
        return (f'<div class="pk-it {clase}"><span class="pk-q">{cara}<span><b>{_e(p["jug"])}</b>{aviso} · Más de {p["linea"]:.1f} '
                f'{_NOM_STAT[p["stat"]]}{sube}{enlace}</span></span>'
                f'<span class="pk-r"><span class="pk-m">{marca}{real}</span><span class="pk-p">{p["conf"]:.0%}</span></span></div>')

    out = []
    for r in juegos[:limite]:
        ab_l, ab_v = r["ab_l"], r["ab_v"]
        id_l = r.get("id_l") or abr_id.get(_ALIAS_AB.get(ab_l, ab_l).upper()) or abr_id.get(ab_l.upper())
        id_v = r.get("id_v") or abr_id.get(_ALIAS_AB.get(ab_v, ab_v).upper()) or abr_id.get(ab_v.upper())
        ps = [p for p in r["picks"] if p.get("res") in ("ok", "no", "dnp")]

        def lado(p):
            if p.get("ab") in (ab_l, ab_v):
                return p["ab"]
            return ab_l if id_l and str(p.get("tid")) == str(id_l) else ab_v if id_v and str(p.get("tid")) == str(id_v) else None
        fotos = {}
        for i in {i for i in (id_l, id_v) if i}:
            fotos.update(_fotos_plantel(i))
        cols = []
        for ab, tid in ((ab_l, id_l), (ab_v, id_v)):
            mios = [p for p in ps if lado(p) == ab]
            if mios:
                cols.append((f'{_escudo_hist(ab, tid, logos)}<span>{_e(ab)} · picks</span>', mios))
        resto = [p for p in ps if lado(p) is None]
        if resto:
            cols.append((f"<span>🎯 {_e(ab_l)} / {_e(ab_v)} · picks</span>", resto))
        cuerpo = "".join(f'<div><div class="pk-tit hx-t">{t}</div><div class="pk-lista">'
                         f'{"".join(item(p, fotos) for p in sorted(l, key=lambda q: -q["conf"]))}</div></div>' for t, l in cols)
        fin = r.get("final")
        try:
            d = date(int(r["fecha"][:4]), int(r["fecha"][4:6]), int(r["fecha"][6:8]))
            fecha = f'{_DIAS[d.weekday()]} {d.day} {_MESES[d.month - 1]}<small>{d.year}</small>'
        except ValueError:
            fecha = _e(r["fecha"])
        if fin:
            pl, pv = int(fin[0]), int(fin[1])
            sl, sv = _simulacion(r)
            marc = (f'<div class="hx-sc"><div class="hx-sr sim"><span class="hx-et">🧪 Simulación</span>'
                    f'{_marcador_hist(ab_l, id_l, sl, ab_v, id_v, sv, logos)}<span class="hx-ch"></span></div>'
                    f'<div class="hx-sr res"><span class="hx-et">🏁 Resultado</span>'
                    f'{_marcador_hist(ab_l, id_l, pl, ab_v, id_v, pv, logos)}<span class="hx-ch pr-chip">Final</span></div></div>')
        else:
            marc = ""
        valid = [p for p in ps if p["res"] in ("ok", "no")]
        aciertos = sum(1 for p in valid if p["res"] == "ok")
        ids = {ab_l: id_l, ab_v: id_v}
        chips = "".join(f'<div class="hx-vc {c}"><span class="hx-vi">{"✓" if c == "ok" else "=" if c == "med" else "✕"}</span>'
                        f'<span class="hx-vt"><small>{_e(et)}</small>'
                        f'<b>{_escudo_hist(eq, ids.get(eq), logos) if eq else ""}{_e(val)}</b><em>{_e(det)}</em></span></div>'
                        for c, et, val, det, eq in _veredictos(r))
        out.append(f'<div class="hx-g"><div class="hx-h"><div class="hx-f">{fecha}</div>'
                   f'<div class="hx-r">Picks: {aciertos} de {len(valid)} se dieron</div></div>'
                   f'{marc}<div class="hx-v">{chips}</div><div class="pk-cols">{cuerpo}</div>'
                   + (_plegar_sim(sj.html(ab_l, ab_v, {"sim_jug": r["sim"]}, {ab_l: id_l, ab_v: id_v}, logos))
                      if (con_sim and r.get("sim")) else "") + '</div>')
    return "".join(out)


def _html_pendientes(reg, con_sim=True) -> str:
    """Partidos guardados que aún no terminan (por jugar o en juego): sus picks con la confianza prometida."""
    logos, abr_id = _mapa_escudos()
    out = []
    for r in sorted((r for r in reg.values() if not r.get("cerrado") and r.get("picks")), key=lambda r: r["fecha"]):
        ab_l, ab_v = r["ab_l"], r["ab_v"]
        id_l = r.get("id_l") or abr_id.get(_ALIAS_AB.get(ab_l, ab_l).upper()) or abr_id.get(ab_l.upper())
        id_v = r.get("id_v") or abr_id.get(_ALIAS_AB.get(ab_v, ab_v).upper()) or abr_id.get(ab_v.upper())
        cols = []
        for ab, tid in ((ab_l, id_l), (ab_v, id_v)):
            mios = sorted((p for p in r["picks"] if p.get("ab") == ab), key=lambda q: -q["conf"])
            if not mios:
                continue
            fotos = _fotos_plantel(tid) if tid else {}
            its = "".join(
                f'<div class="pk-it {"riesgo" if p.get("riesgo") else "alto" if p["conf"] >= 0.9 else "med"}"><span class="pk-q">'
                f'{_cara(p["jug"], fotos.get(p.get("k") or normalizar(p["jug"])))}<span><b>{_e(p["jug"])}</b>'
                f'{" ⚠" if p.get("riesgo") else ""} · Más de {p["linea"]:.1f} {_NOM_STAT[p["stat"]]}</span></span>'
                f'<span class="pk-p">{p["conf"]:.0%}</span></div>' for p in mios)
            cols.append(f'<div><div class="pk-tit hx-t">{_escudo_hist(ab, tid, logos)}<span>{_e(ab)} · picks</span></div>'
                        f'<div class="pk-lista">{its}</div></div>')
        try:
            d = date(int(r["fecha"][:4]), int(r["fecha"][4:6]), int(r["fecha"][6:8]))
            fecha = f'{_DIAS[d.weekday()]} {d.day} {_MESES[d.month - 1]}<small>{d.year}</small>'
        except ValueError:
            fecha = _e(r["fecha"])
        out.append(f'<div class="hx-g"><div class="hx-h"><div class="hx-f">{fecha}</div>'
                   f'<div class="hx-r">{_e(ab_l)} vs {_e(ab_v)} · pendiente</div></div>'
                   f'<div class="hx-m" style="margin-bottom:10px">'
                   f'<div class="hx-e">{_escudo_hist(ab_l, id_l, logos)}{_e(ab_l)}</div><span class="hx-sep">vs</span>'
                   f'<div class="hx-e">{_e(ab_v)}{_escudo_hist(ab_v, id_v, logos)}</div></div>'
                   + (_plegar_sim(sj.html(ab_l, ab_v, {"sim_jug": r["sim"]}, {ab_l: id_l, ab_v: id_v}, logos))
                      if (con_sim and r.get("sim")) else f'<div class="pk-cols">{"".join(cols)}</div>') + '</div>')
    return "".join(out)


def _filtrar_registro(reg, vista):
    """Partidos del registro según la vista elegida: Hoy, Mañana, En vivo o Todos."""
    from datetime import timedelta
    hoy = _hoy_et()
    if vista == "Hoy":
        return {g: r for g, r in reg.items() if r["fecha"] == f"{hoy:%Y%m%d}"}
    if vista == "Mañana":
        return {g: r for g, r in reg.items() if r["fecha"] == f"{hoy + timedelta(days=1):%Y%m%d}"}
    if vista == "En vivo":
        vivos = set()
        for d in (hoy - timedelta(days=1), hoy):
            try:
                vivos |= {str(x["id"]) for x in nba.scoreboard(f"{d:%Y%m%d}") if x["estado"] == "in"}
            except Exception:  # noqa: BLE001
                pass
        return {g: r for g, r in reg.items() if str(g) in vivos}
    return reg


def _html_mejores_res(r) -> str:
    """Los «Mejores picks de jugadores» de un partido tal como se vieron, con su resultado cuando ya se jugó."""
    ms = r.get("mejores") or []
    if not ms:
        return ""
    fotos = {}
    for tid in {m["tid"] for m in ms}:
        fotos.update(_fotos_plantel(tid))
    filas = ""
    for m in sorted(ms, key=lambda q: -q["conf"]):
        clase, marca = {"ok": ("hit", "✅ Acertado"), "no": ("fail", "❌ Fallado"),
                        "dnp": ("dnp", "➖ No jugó")}.get(m.get("res"), ("dnp", "⏳ Pendiente"))
        real = f' · hizo {m["real"]:g}' if m.get("real") is not None else ""
        est = "~" if m.get("tipo_linea") == "estimada" else ""
        etq = m.get("etq") or []
        sub = f' <em>({_e(" · ".join(etq[:2]))})</em>' if etq else ""
        cara = _cara(m["jug"], fotos.get(m.get("k") or normalizar(m["jug"])))
        filas += (f'<div class="pk-it {clase}"><span class="pk-q">{cara}<span><b>{_e(m["jug"])}</b> · {_e(m["ab"])} · '
                  f'{est}{math.ceil(m["linea"]):.0f}+ {_ETQ_STAT.get(m["stat"], m["stat"])}{sub}</span></span>'
                  f'<span class="pk-r"><span class="pk-m">{marca}{real}</span><span class="pk-p">{m["conf"]:.0%}</span></span></div>')
    valid = [m for m in ms if m.get("res") in ("ok", "no")]
    pie = f' · {sum(1 for m in valid if m["res"] == "ok")} de {len(valid)} se dieron' if valid else ""
    return (f'<div class="hx-g" style="margin-top:6px"><div class="pk-tit hx-t"><span>⭐ Mejores picks de jugadores{pie}</span></div>'
            f'<div class="pk-lista">{filas}</div></div>')


def _html_resultado_guardado(r, logos, abr_id) -> str:
    """Franja bajo la tarjeta guardada: marcador final y qué se dio (ganador, hándicap, total) cuando el partido ya terminó."""
    fin = r.get("final")
    if not fin:
        return '<div class="hx-r" style="margin:4px 0 0;text-align:center">⏳ Partido sin resultado todavía</div>'
    ab_l, ab_v = r["ab_l"], r["ab_v"]
    id_l = r.get("id_l") or abr_id.get(_ALIAS_AB.get(ab_l, ab_l).upper()) or abr_id.get(ab_l.upper())
    id_v = r.get("id_v") or abr_id.get(_ALIAS_AB.get(ab_v, ab_v).upper()) or abr_id.get(ab_v.upper())
    ids = {ab_l: id_l, ab_v: id_v}
    valid = [p for p in r.get("picks", []) if p.get("res") in ("ok", "no")]
    aciertos = sum(1 for p in valid if p["res"] == "ok")
    marc = (f'<div class="hx-sc"><div class="hx-sr res"><span class="hx-et">🏁 Resultado</span>'
            f'{_marcador_hist(ab_l, id_l, int(fin[0]), ab_v, id_v, int(fin[1]), logos)}<span class="hx-ch pr-chip">Final</span></div></div>')
    chips = "".join(f'<div class="hx-vc {c}"><span class="hx-vi">{"✓" if c == "ok" else "=" if c == "med" else "✕"}</span>'
                    f'<span class="hx-vt"><small>{_e(et)}</small>'
                    f'<b>{_escudo_hist(eq, ids.get(eq), logos) if eq else ""}{_e(val)}</b><em>{_e(det)}</em></span></div>'
                    for c, et, val, det, eq in _veredictos(r))
    pie = f'<div class="hx-r">Picks de jugadores: {aciertos} de {len(valid)} se dieron</div>' if valid else ""
    return f'<div class="hx-g" style="margin-top:6px">{marc}<div class="hx-v">{chips}</div>{pie}</div>'


def _con_tarjeta(reg) -> list:
    """[(id, partido)] de los que tienen su tarjeta guardada, terminados o no, del más nuevo al más antiguo."""
    return sorted(((g, r) for g, r in reg.items() if r.get("vista")), key=lambda kv: (kv[1]["fecha"], kv[0]), reverse=True)


def _abrir_tarjetas(juegos) -> list:
    """[(id, partido, tarjeta)]. Las que están solo en GitHub se bajan a la vez, para no esperar una por una."""
    with ThreadPoolExecutor(max_workers=8) as pool:
        return [(g, r, v) for (g, r), v in zip(juegos, pool.map(lambda x: _leer_vista(*x), juegos))]


def _elegir_visibles(juegos, clave) -> list:
    """Los 20 más nuevos, con un interruptor para ver el resto si hay más."""
    return juegos if len(juegos) <= 20 or st.toggle(f"Ver los {len(juegos)} partidos", key=clave) else juegos[:20]


def _mostrar_guardado(g, r, v, cuerpo, pie="", abierto=False):
    """Un partido guardado, con la misma fila que en «Hoy»: al tocarla se abre la tarjeta tal como se vio."""
    try:
        d = date(int(r["fecha"][:4]), int(r["fecha"][4:6]), int(r["fecha"][6:8]))
        dia = f"{_DIAS[d.weekday()]} {d.day} {_MESES[d.month - 1]} {d.year}"
    except ValueError:
        dia = r["fecha"]
    st.caption(dia + (" · 🔴 Guardado en vivo: no cuenta en el % de acierto ni en la rentabilidad" if r.get("vivo") else ""))
    st.markdown(f"<style>{v.get('css', '')}</style>", unsafe_allow_html=True)
    with st.container(key=f"nba_prox_fila_{g}"):
        st.markdown(f'<details class="gm"{" open" if abierto else ""}><summary>{v.get("cab", "")}</summary>'
                    f'<div class="gm-b">{cuerpo}</div></details>{pie}', unsafe_allow_html=True)


def _pronosticos_guardados(reg):
    """Todos los partidos guardados con su tarjeta, tal como se vio, y el resultado si ya terminaron."""
    juegos = _con_tarjeta(reg)
    if not juegos:
        return
    logos, abr_id = _mapa_escudos()
    faltan = sum(1 for _, r in juegos if not r.get("final"))
    st.markdown('<div class="hp-tit">📌 Partidos guardados</div>', unsafe_allow_html=True)
    st.caption(f"{len(juegos)} en total · {faltan} sin terminar. Toca un partido para ver su tarjeta tal como la viste.")
    for g, r, v in _abrir_tarjetas(_elegir_visibles(juegos, "nba_hist_ver_todas")):
        _mostrar_guardado(g, r, v, v.get("pron", ""), _html_resultado_guardado(r, logos, abr_id))


def _fusionar_registro(actual: dict, otro: dict) -> tuple[dict, int]:
    """Une dos historiales por partido. Si un partido está en los dos, queda el guardado antes de empezar y, entre iguales, el más
    avanzado (terminado antes que pendiente); en empate se conserva el actual. Devuelve (historial unido, partidos nuevos o mejorados)."""
    reg, n = dict(actual), 0
    for gid, r in otro.items():
        if not isinstance(r, dict) or "fecha" not in r or "ab_l" not in r or "ab_v" not in r:
            continue
        e = reg.get(gid)
        avance = lambda x: (not x.get("vivo"), bool(x.get("cerrado")), bool(x.get("final")), bool(x.get("vista")))     # noqa: E731
        if e is None or avance(r) > avance(e):
            reg[gid], n = r, n + 1
    return reg, n


def _txt_nube() -> str:
    """Dónde queda guardado el historial, en una frase; '' en el computador propio sin copia en GitHub."""
    e = _NUBE.estado()
    if e["activo"]:
        hora = f' Último envío: {pd.Timestamp(e["ultimo_ok"], unit="s", tz="UTC").tz_convert(ZONA):%H:%M}.' if e["ultimo_ok"] else ""
        return ("☁️ Los partidos se guardan solos y no se borran: hay una copia en GitHub." + hora
                + (f' ⚠ Último problema: {e["ultimo_error"]}. Se reintenta solo.' if e["ultimo_error"] else ""))
    if str(_RUTA_REGISTRO).startswith("/mount/"):
        return ("⚠ El historial se borrará cuando la app se reinicie: falta activar la copia en GitHub. "
                "Los pasos están en Fútbol, en su historial.")
    return ""


def _copia_seguridad_historial():
    """Descargar el historial como archivo y volver a subirlo (por ejemplo, para traer el picks.json de otro computador)."""
    with st.expander("💾 Copia de seguridad del historial (descargar / subir)"):
        st.caption("Descarga una copia para tenerla tú, o sube una para añadir sus partidos. También sirve para traer el picks.json de tu "
                   "computador.")
        subido = st.file_uploader("Subir historial (picks.json)", type="json", key="nba_hist_subir")
        if subido is not None:
            marca = f"{subido.name}-{subido.size}"
            if st.session_state.get("nba_hist_subido_ok") != marca:
                try:
                    datos = json.loads(subido.getvalue().decode("utf-8"))
                    if not isinstance(datos, dict):
                        raise ValueError("el archivo no es un historial de picks")
                    unido, n = _fusionar_registro(_cargar_registro(), datos)
                    if n and not _guardar_registro(unido):
                        raise OSError("no se pudo escribir el historial en el disco de la app")
                    st.session_state["nba_hist_subido_ok"] = marca
                    st.success(f"Listo: {n} partidos nuevos o actualizados ({len(datos)} en el archivo)." if n
                               else "Ese archivo no traía nada nuevo: ya estaba todo en el historial.")
                except Exception as e:  # noqa: BLE001
                    st.error(f"No se pudo importar: {e}")
            else:
                st.caption("Ese archivo ya se cargó.")
        actual = _cargar_registro()
        if actual:
            if not _NUBE.activo():              # sin copia en GitHub, el archivo lleva también las tarjetas
                actual = {g: dict(r, vista=_leer_vista(g, r) or None) for g, r in actual.items()}
            st.download_button(f"⬇ Descargar historial ({len(actual)} partidos)",
                               json.dumps(actual, ensure_ascii=False, default=_json_def).encode("utf-8"),
                               file_name="picks.json", mime="application/json", key="nba_hist_bajar")


def _error_puntos(reg):
    """(n, error medio de nuestro total, error medio de la línea, error medio de nuestro margen) con la versión actual; None sin datos."""
    filas = [r for r in reg.values() if r.get("v_modelo") == _VERSION_MODELO and r.get("final") and r.get("linea_total")]
    if not filas:
        return None
    n = len(filas)
    return (n, sum(abs(sum(r["final"]) - r["total"]) for r in filas) / n,
            sum(abs(sum(r["final"]) - r["linea_total"]) for r in filas) / n,
            sum(abs(r["final"][0] - r["final"][1] - r["margen"]) for r in filas) / n)


def _diagnostico_historial(reg):
    """Qué hay guardado de verdad: dónde está el archivo, cuándo se tocó por última vez y cuántos partidos hay por día."""
    with st.expander("🔎 Diagnóstico del historial"):
        try:
            est = _RUTA_REGISTRO.stat()
            st.caption(f"{_RUTA_REGISTRO} · {est.st_size / 1024:.0f} KB · última escritura "
                       f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(est.st_mtime))}")
        except OSError:
            st.caption(f"⚠ No existe el archivo {_RUTA_REGISTRO}: todavía no se ha guardado nada en este disco.")
        por = {}
        for r in reg.values():
            d = por.setdefault(str(r.get("fecha", "?")), {"Guardados": 0, "Con tarjeta": 0, "Terminados": 0, "Resueltos": 0, "Con mejores picks": 0})
            d["Guardados"] += 1
            d["Con tarjeta"] += bool(r.get("vista"))
            d["Terminados"] += bool(r.get("final"))
            d["Resueltos"] += bool(r.get("cerrado"))
            d["Con mejores picks"] += bool(r.get("mejores"))
        if por:
            filas = [{"Día": f"{f[:4]}-{f[4:6]}-{f[6:8]}" if len(f) == 8 else f, **v} for f, v in sorted(por.items(), reverse=True)]
            st.dataframe(pd.DataFrame(filas), hide_index=True, use_container_width=True)
            st.caption(f"Día más reciente guardado: {filas[0]['Día']} · hoy (hora del Este): {_hoy_et():%Y-%m-%d}. "
                       "Para que un partido cuente en el % de acierto, abre Hoy o Mañana antes de que empiece.")
        else:
            st.caption("El historial está vacío.")
        if st.session_state.get("nba_pk_err_guardar"):
            st.caption(f"⚠ Último error: {st.session_state['nba_pk_err_guardar']}")


def _panel_historial():
    """Desplegable con cuánto aciertan los picks y el pronóstico, comparado con la confianza que prometían."""
    _copia_seguridad_historial()      # primero: si se importa algo, todo lo de abajo ya lo ve
    _resolver_registro(forzar=bool(st.session_state.pop("nba_hist_forzar", False)))
    reg_total = _cargar_registro()
    reg_med = _para_medir(reg_total)
    _diagnostico_historial(reg_total)
    if _txt_nube():
        st.caption(_txt_nube())
    res_t = sum(1 for r in reg_med.values() for p in r.get("picks", []) if p.get("res") in ("ok", "no"))
    pen_t = sum(1 for r in reg_total.values() for p in r.get("picks", []) if p.get("res") is None)
    pend_j = sum(1 for r in reg_total.values() if not r.get("cerrado"))
    c_cap, c_btn = st.columns([5, 2], vertical_alignment="center")
    res_m = sum(1 for r in reg_med.values() for p in r.get("mejores", []) if p.get("res") in ("ok", "no"))
    c_cap.caption(f"{res_m} mejores picks y {res_t} picks del modelo resueltos" + (f" · {pend_j} partidos guardados sin cerrar ({pen_t} picks pendientes)" if pend_j else ""))
    c_btn.button("🔄 Buscar resultados", key="nba_hist_btn", use_container_width=True,
                 on_click=lambda: st.session_state.__setitem__("nba_hist_forzar", True))
    err = _error_puntos(reg_med)
    if err:
        n_e, e_tot, e_lin, e_mar = err
        k = st.columns(3)
        k[0].metric("Error medio · nuestro total", f"{e_tot:.1f} pts")
        k[1].metric("Error medio · línea de las casas", f"{e_lin:.1f} pts")
        k[2].metric("Error medio · nuestro margen", f"{e_mar:.1f} pts")
        st.caption(f"{n_e} partidos terminados con el modelo actual. Mientras menor, mejor."
                   + (" Con menos de 50 partidos todavía no se puede sacar una conclusión." if n_e < 50 else ""))
    _est = st.session_state.get("nba_pk_estados") or {}
    if pend_j:
        with st.expander(f"Partidos sin cerrar ({pend_j}) y por qué", expanded=True):
            st.caption(f"Hoy (hora del Este): {st.session_state.get('nba_pk_hoy_et', '—')}")
            for _g, _r in sorted(reg_total.items(), key=lambda kv: kv[1]["fecha"]):
                if not _r.get("cerrado"):
                    st.caption(f"{_r['fecha']} · {_r['ab_l']} vs {_r['ab_v']} · {_est.get(_g, 'aún no revisado: aprieta el botón')}")
    for _m in (st.session_state.get("nba_pk_err_res") or [])[:3]:
        st.caption(f"⚠ No se pudo resolver: {_m}")
    if st.session_state.get("nba_pk_err_guardar"):
        st.caption(f"⚠ No se pudo guardar el historial en {_RUTA_REGISTRO}: {st.session_state['nba_pk_err_guardar']}")
    if True:
        st.markdown(f"<style>{sj.CSS}</style>", unsafe_allow_html=True)
        vista = "Todos"
        _pronosticos_guardados(reg_total)
        reg = _filtrar_registro(reg_med, vista)
        if not reg_total:
            st.info({"Hoy": "No hay partidos guardados de hoy.", "Mañana": "No hay partidos guardados de mañana.",
                     "En vivo": "No hay partidos en vivo guardados ahora mismo."}.get(vista, "Todavía no hay partidos guardados."))
            return
        filas, juegos = [], {"ok_gana": [], "ok_total": [], "ok_hand": [], "ok_alt_hand": [], "ok_alt_fav": [], "ok_alt_total": []}
        for r in reg.values():
            for k in juegos:
                if k in r:
                    juegos[k].append(bool(r[k]))
            for p in r.get("picks", []):
                if p.get("res") in ("ok", "no"):
                    filas.append({"Fecha": r["fecha"], "Jugador": p["jug"], "stat": p["stat"], "conf": p["conf"],
                                  "Pick": f'Más de {p["linea"]:.1f} {_NOM_STAT[p["stat"]]}', "Real": p["real"], "ok": p["res"] == "ok"})
        n = len(filas)
        filas_m = [{"conf": p["conf"], "stat": p["stat"], "tipo": p.get("tipo_linea") or "modelo", "ok": p["res"] == "ok"}
                   for r in reg.values() for p in r.get("mejores", []) if p.get("res") in ("ok", "no")]
        if filas_m:
            dm = pd.DataFrame(filas_m)
            st.markdown('<div class="hp-tit">⭐ Mejores picks de jugadores (los del ranking)</div>', unsafe_allow_html=True)
            km = st.columns(3)
            km[0].metric("Resueltos", len(dm))
            km[1].metric("Acierto real", f"{dm.ok.mean():.0%}")
            km[2].metric("Confianza que prometían", f"{dm.conf.mean():.0%}")
            calm = []
            for lo, hi, nom in ((0.9, 1.01, "90–100 %"), (0.8, 0.9, "80–90 %"), (0.7, 0.8, "70–80 %"), (0.6, 0.7, "60–70 %")):
                sm = dm[(dm.conf >= lo) & (dm.conf < hi)]
                if len(sm):
                    calm.append({"Confianza": nom, "Picks": len(sm), "Prometida": f"{sm.conf.mean():.0%}", "Acierto real": f"{sm.ok.mean():.0%}"})
            st.dataframe(pd.DataFrame(calm), hide_index=True, use_container_width=True)
            if len(dm) < 50:
                st.caption("Con menos de 50 picks resueltos el porcentaje varía mucho: tómalo como una primera señal.")
        if not n and not filas_m and not any(juegos.values()):
            st.caption("Aún no hay resultados para medir. Cuando terminen los partidos guardados antes de empezar, aquí verás cuánto aciertan.")
            return
        if n:
            df = pd.DataFrame(filas)
            k = st.columns(3)
            k[0].metric("Picks resueltos", n)
            k[1].metric("Acierto real", f"{df.ok.mean():.0%}")
            k[2].metric("Confianza que prometían", f"{df.conf.mean():.0%}")
            if n < 50:
                st.caption("Con menos de 50 picks resueltos el porcentaje varía mucho: tómalo como una primera señal.")
            st.markdown('<div class="hp-tit">¿Acierta lo que promete?</div>', unsafe_allow_html=True)
            cal = []
            for lo, hi, nom in ((0.9, 1.01, "90–100 %"), (0.8, 0.9, "80–90 %"), (0.7, 0.8, "70–80 %")):
                s = df[(df.conf >= lo) & (df.conf < hi)]
                if len(s):
                    cal.append({"Confianza": nom, "Picks": len(s), "Prometida": f"{s.conf.mean():.0%}", "Acierto real": f"{s.ok.mean():.0%}"})
            st.dataframe(pd.DataFrame(cal), hide_index=True, use_container_width=True)
            st.markdown('<div class="hp-tit">Por estadística</div>', unsafe_allow_html=True)
            est = [{"Estadística": _NOM_STAT[s], "Picks": len(g), "Acierto real": f"{g.ok.mean():.0%}"} for s, g in df.groupby("stat")]
            st.dataframe(pd.DataFrame(est), hide_index=True, use_container_width=True)
        if any(juegos.values()):
            st.markdown('<div class="hp-tit">Pronóstico del partido</div>', unsafe_allow_html=True)
            nombres = {"ok_gana": "Ganador", "ok_hand": "Hándicap (cubre o no)", "ok_total": "Total de puntos (más / menos)",
                       "ok_alt_hand": "Pick hándicap alternativo", "ok_alt_fav": "Pick hándicap del favorito", "ok_alt_total": "Pick total alternativo"}
            tabla = [{"Mercado": nombres[k], "Partidos": len(v), "Aciertos": sum(v), "Acierto": f"{sum(v) / len(v):.0%}"}
                     for k, v in juegos.items() if v]
            st.dataframe(pd.DataFrame(tabla), hide_index=True, use_container_width=True)
            sor = [r for r in reg.values() if "sorpresa" in r]
            if sor:
                ganaron = sum(1 for r in sor if r["sorpresa"])
                alerta = [r for r in sor if (r.get("p_sorpresa") or 0) >= _P_SORPRESA_ALERTA]
                txt = f"Underdogs que ganaron: {ganaron} de {len(sor)} ({ganaron / len(sor):.0%})."
                if alerta:
                    acertadas = sum(1 for r in alerta if r["sorpresa"])
                    txt += f" Con alerta de sorpresa: {acertadas} de {len(alerta)}."
                st.caption(txt)
        st.caption(f"Se guarda en {_RUTA_REGISTRO.parent.name}/{_RUTA_REGISTRO.name}. No cuentan los picks de jugadores que no jugaron.")


# --- Colores de cada equipo para el fondo degradado de su tarjeta --------------------------------------------------
# (color del borde de la tarjeta, color hacia el centro). El local va a la izquierda y la visita a la derecha.
_COLORES = {
    "ATL": ("#E03A3E", "#C1D32F"), "BOS": ("#007A33", "#BA9653"), "BKN": ("#1F1F1F", "#8E959C"),
    "CHA": ("#1D1160", "#00A3B8"), "CHI": ("#CE1141", "#4A4A4A"), "CLE": ("#6A0F2E", "#C23A5E"),
    "DAL": ("#00538C", "#8FB3D1"), "DEN": ("#0E2240", "#FEC524"), "DET": ("#C8102E", "#1D42BA"),
    "GS": ("#1D428A", "#FFC72C"), "HOU": ("#CE1141", "#A7B1B7"), "IND": ("#002D62", "#FDBB30"),
    "LAC": ("#C8102E", "#1D428A"), "LAL": ("#552583", "#FDB927"), "MEM": ("#12173F", "#5D9BD6"),
    "MIA": ("#98002E", "#F9A01B"), "MIL": ("#00471B", "#C9BC8E"), "MIN": ("#0C2340", "#78BE20"),
    "NO": ("#0C2340", "#C8102E"), "NY": ("#006BB6", "#F58426"), "OKC": ("#007AC1", "#EF3B24"),
    "ORL": ("#0077C0", "#A7B1B7"), "PHI": ("#006BB6", "#ED174C"), "PHX": ("#1D1160", "#E56020"),
    "POR": ("#E03A3E", "#3A3A3A"), "SAC": ("#5A2D81", "#8A97A0"), "SA": ("#1A1A1A", "#9AA5AC"),
    "TOR": ("#CE1141", "#3A3A3A"), "UTAH": ("#002B5C", "#F9A01B"), "WSH": ("#002B5C", "#E31837"),
}
_ALIAS_ABREV = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}


def _colores_equipo(eq):
    """(borde, centro) en hexadecimal; si el equipo no está en la tabla, se deriva de su abreviatura."""
    ab = (eq.get("abrev") or eq["nombre"][:3]).upper()
    ab = _ALIAS_ABREV.get(ab, ab)
    if ab in _COLORES:
        return _COLORES[ab]
    h = zlib.crc32(ab.encode()) % 360
    return f"hsl({h},65%,32%)", f"hsl({h},70%,60%)"


_OPACIDAD_ESCUDO = 0.09   # transparencia de los escudos de fondo (0 = invisible, 1 = opaco)
_TAM_ESCUDO = 230         # tamaño (px) de cada escudo de fondo


def _rgba(color, alfa):
    """'#RRGGBB' o 'hsl(...)' -> mismo color con transparencia."""
    if color.startswith("#"):
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        return f"rgba({r},{g},{b},{alfa})"
    return color.replace("hsl(", "hsla(").rstrip(")") + f",{alfa})"


def _url_escudo(logos, eq):
    """URL del escudo si es https y segura para ir dentro de un CSS; si no, ''."""
    logo = str(logos.get(str(eq["id"]), ""))
    return logo if logo.startswith("https://") and not any(c in logo for c in "\"'()<> \\") else ""


def _css_fondos_juegos(juegos, logos) -> str:
    """Una regla por partido: panel blanco sólido (no deja ver el fondo de la página) con la identidad de cada equipo.

    - Franja fina arriba con los colores de ambos equipos (local a la izquierda, visita a la derecha).
    - Un velo muy suave del color de cada equipo en su esquina superior; el centro queda blanco.
    - Escudo grande y translúcido de cada equipo en su esquina, detrás del contenido (::before / ::after con z-index negativo).
    """
    reglas = []
    for j in juegos:
        sel = f".st-key-nba_prox_fila_{j['id']}"
        l_borde, l_centro = _colores_equipo(j["local"])
        v_borde, v_centro = _colores_equipo(j["visita"])
        fondo = (f"linear-gradient(90deg,{l_borde} 0%,{l_centro} 22%,{v_centro} 78%,{v_borde} 100%) top/100% 5px no-repeat,"
                 f"radial-gradient(560px 300px at 0% 0%,{_rgba(l_borde, .13)},transparent 70%),"
                 f"radial-gradient(560px 300px at 100% 0%,{_rgba(v_borde, .13)},transparent 70%)")
        reglas.append(
            f"{sel}{{position:relative;isolation:isolate;overflow:hidden !important;background:{fondo},#fff !important;"
            f"border:1px solid #d9e0ec !important;"
            f"box-shadow:0 1px 2px rgba(15,23,42,.05),0 16px 34px -18px rgba(15,23,42,.38) !important}}")
        for pseudo, lado, eq in (("before", "left", j["local"]), ("after", "right", j["visita"])):
            url = _url_escudo(logos, eq)
            if url:
                reglas.append(
                    f"{sel}::{pseudo}{{content:'';position:absolute;{lado}:-46px;top:-24px;"
                    f"width:{_TAM_ESCUDO}px;height:{_TAM_ESCUDO}px;background:url('{url}') center/contain no-repeat;"
                    f"opacity:{_OPACIDAD_ESCUDO};pointer-events:none;z-index:-1}}")
    return "".join(reglas)


_CSS_VIVO = """
.vv-est{flex:none;margin-right:auto;text-align:center;padding:7px 12px;border-radius:12px;background:#fef2f2;color:#b91c1c;font-weight:800;font-size:.72rem;
  letter-spacing:.08em;line-height:1.35}
.vv-est small{display:block;font-weight:600;letter-spacing:.02em;color:#7f1d1d;font-size:.72rem}
.vv-pts{font-family:'Oswald',sans-serif;font-size:1.9rem;font-weight:600;color:#1e1b4b;min-width:2.2ch;text-align:center}
.vv-pts.lider{color:#047857}
.vv-sep{color:#94a3b8;font-weight:600}
"""

# La fila de cada partido según el ancho que tiene (no el de la pantalla: con el menú abierto queda menos). Solo para la NBA: _CSS_PROX lo
# comparten el fútbol y el tenis.
_CSS_FILA = """
F [data-testid="stMarkdownContainer"]{container-type:inline-size}
F [class*="st-key-nba_box_btn_"]{align-self:center;margin-top:10px !important}
F [class*="st-key-nba_box_btn_"] [data-testid="stMarkdownContainer"]{container-type:normal}
F [class*="st-key-nba_box_btn_"] button{padding:0 1rem !important;color:#4338ca;background:#eef2ff;border:1px solid #c7d2fe}
F [class*="st-key-nba_box_btn_"] button:hover{color:#fff;background:#4f46e5;border-color:#4f46e5}
F .bxv{margin-top:12px}
/* botón «Ver» al lado de la línea de cada pick: abre sus estadísticas en «Líneas» (si no cabe, baja debajo, también centrado) */
.pr-t.pr-nv>b{display:inline-block;margin:3px 5px 2px;vertical-align:middle}
.pr-t.pr-nv>.nb-ver{display:inline-flex;align-items:center;justify-content:center;min-height:26px;margin:2px 5px;padding:0 13px;border:1px solid #cbd5e1;border-radius:8px;
  background:#fff;font-size:.7rem;font-weight:700;line-height:1;color:#334155;text-decoration:none;vertical-align:middle;transition:background .15s,color .15s}
.pr-t.pr-nv>.nb-ver:hover{background:#334155;border-color:#334155;color:#fff}
.pr-t.pr-nv.med>.nb-ver{border-color:#e8c88a;color:#92400e}
.pr-t.pr-nv.med>.nb-ver:hover{background:#92400e;border-color:#92400e;color:#fff}
.pr-t.pr-nv>.nb-ver:focus-visible{outline:2px solid #92400e;outline-offset:2px}
@media (pointer:coarse){.pr-t.pr-nv>.nb-ver{min-height:34px}}
@media (max-width:1100px){.st-key-nba_prox_dia [role="radiogroup"]{max-width:100%;overflow-x:auto}}
@container (max-width:1180px){
F .px:not(.pm){flex-wrap:wrap;justify-content:center}
F .vv-est{margin-right:24px}
F .px:not(.pm) .px-lin{flex:1 0 100%;justify-content:center;max-width:none;padding:12px 0 0;border-left:0;border-top:1px solid #e2e8f0}
F .px:not(.pm) .px-lin>span:not(.px-k){text-align:center}
}
@container (max-width:660px){
F .gm>summary{padding:0}
F .px .px-eq:is(.loc,.vis){flex-direction:column;justify-self:stretch;gap:6px;text-align:center}
F .px .px-eq:is(.loc,.vis) span{align-items:center}
F .px.pm{align-items:start;gap:8px}
F .px.pm .px-eq:is(.loc,.vis) .px-cu{margin:2px 0 0}
F .px-cen{padding-top:2px}
F .gm>summary::after{top:auto;right:auto;bottom:0;left:50%;margin:0 0 0 -13px}
F .gm[open]>summary{padding-bottom:14px}
F .gm[open]>summary::after{bottom:14px}
F .px:not(.pm){gap:10px 8px}
F .px:not(.pm) .px-eq{flex:1 1 0}
F .vv-est{flex:1 0 60%;margin:0 20%;box-sizing:border-box}
F .px:not(.pm) .px-k{flex:1 1 118px}
F .gm>summary:has(.vv-est)::after{top:8px;right:0;bottom:auto;left:auto;margin:0}
}
""".replace("F ", '[class*="st-key-nba_prox_fila_"] ')


def _proyeccion_vivo(j):
    """Puntos finales de ambos a ritmo actual, a partir del texto «5:32 - 3rd Quarter» de ESPN. None si es muy pronto o hay prórroga."""
    import re
    txt = str(j.get("detalle") or "")
    tot = (j["local"]["puntos"] or 0) + (j["visita"]["puntos"] or 0)
    if "OT" in txt.upper():
        return None
    m = re.search(r"(\d+):(\d+)(?:\.\d+)?\s*-\s*(\d)", txt)
    if m:
        q = int(m.group(3))
        trans = (q - 1) * 12 + 12 - (int(m.group(1)) + int(m.group(2)) / 60)
    elif re.search(r"half", txt, re.I):
        trans = 24.0
    else:
        m = re.search(r"end of (\d)", txt, re.I)
        trans = int(m.group(1)) * 12.0 if m else None
    if not trans or trans < 6:
        return None
    return tot / trans * 48.0


def _html_vivo(j, logos, pr=None) -> str:
    """Una fila de partido en juego: marcador en vivo + las mismas líneas y picks de los partidos por jugar."""
    L, V = j["local"], j["visita"]
    pl, pv = L["puntos"] or 0, V["puntos"] or 0
    en_juego = j["estado"] == "in"
    det = _e(str(j.get("detalle") or "en juego")) if en_juego else "FINAL"
    extra = []
    proy = _proyeccion_vivo(j) if en_juego else None
    if proy is not None and j.get("linea_total"):
        dif = proy - float(j["linea_total"])
        extra.append(f'<span>Ritmo actual <b class="{"px-mas" if dif > 0 else "px-menos"}">{proy:.0f}</b> pts entre ambos '
                     f'<em>({dif:+.1f} vs línea)</em></span>')
    elif proy is not None:
        extra.append(f"<span>Ritmo actual <b>{proy:.0f}</b> pts entre ambos</span>")
    margen = abs(pl - pv)
    ab = _e((L if pl > pv else V).get("abrev") or "")
    extra.append(f"<span>{'Empatado' if margen == 0 else f'Gana {ab} por {margen:.0f}'}</span>")
    return (f'<div class="px"><div class="vv-est">{"🔴 EN VIVO" if en_juego else "🏁"}<small>{det}</small></div>'
            f'{_eq_prox(L, logos, "Local", "loc")}<span class="vv-pts{" lider" if pl > pv else ""}">{pl:.0f}</span>'
            f'<span class="vv-sep">–</span><span class="vv-pts{" lider" if pv > pl else ""}">{pv:.0f}</span>'
            f'{_eq_prox(V, logos, "Visita", "vis")}<div class="px-lin">{_linea_prox(j, pr)}{"".join(extra)}</div></div>')


def _vivo_fila(gid, fecha, logos, pr, j0, cuerpo=None):
    """Marcador de un partido en juego. Va en un fragmento: se refresca solo sin recalcular pronósticos ni picks.
    Con `cuerpo` (el pronóstico ya armado) la fila se puede abrir, igual que en «Hoy»: el marcador va en el resumen
    y se actualiza solo; el análisis queda dentro del desplegable."""
    try:
        j = next((x for x in nba.scoreboard(fecha) if str(x["id"]) == str(gid)), j0)
    except Exception:  # noqa: BLE001
        j = j0
    if cuerpo is None:
        st.markdown(_html_vivo(j, logos, pr), unsafe_allow_html=True)
    else:
        _fila_desplegable(_html_vivo(j, logos, pr), cuerpo)
    # box del partido (marcador, cuartos, jugadores y estadísticas): solo se pide a ESPN si está abierto, y se refresca con la fila
    abierto = str(gid) in st.session_state.get("nba_box_abiertos", set())
    st.button("Cerrar box" if abierto else "📋 Box en vivo", key=f"nba_box_btn_{gid}", on_click=_alternar_box, args=(str(gid),),
              help="Marcador, cuartos, jugadores y estadísticas del partido, al día cada 30 segundos.")
    if abierto:
        import box_vivo
        box_vivo.nba(gid, key=f"nba_{gid}")


def _alternar_box(gid):
    st.session_state.setdefault("nba_box_abiertos", set()).symmetric_difference_update({gid})


_SIN_PRON = '<div class="pr"><div class="pr-bajas">Sin datos suficientes para proyectar este partido.</div></div>'


def _fila_desplegable(cab, cuerpo):
    """Un partido de la lista: la fila (el enfrentamiento o el marcador) y, al tocarla, su pronóstico y análisis debajo. Es un desplegable
    del navegador: se abre y se cierra al instante, sin esperar al servidor (14 dic 2026: con un botón que iba al servidor tardaba y a
    veces no se cerraba, porque compartía turno con los avisos que se revisan cada 10 y 30 s)."""
    st.markdown(f'<details class="gm"><summary>{cab}</summary><div class="gm-b">{cuerpo}</div></details>', unsafe_allow_html=True)


def _panel_cuotas(juegos, pron):
    """Tabla de todos los picks del día: escribes la cuota que ofrece la casa y calcula si hay valor y cuánto apostar."""
    filas = []
    for j in sorted(juegos, key=lambda x: x["fecha"] or ""):
        pr = pron.get(j["id"])
        if not pr:
            continue
        for lado, clave in (("local", "picks_l"), ("visita", "picks_v")):
            for c in pr.get(clave) or []:
                justa, minima = _cuota_pick(c["conf"])
                filas.append({"Partido": f'{j["local"]["abrev"]} vs {j["visita"]["abrev"]}', "Pick": f'{c["nombre"]} · Más de {c["linea"]:.1f} {_NOM_STAT[c["stat"]]}',
                              "Nivel": _grado_pick(c), "Prob.": c["conf"], "Cuota justa": round(justa, 2),
                              "Cuota mínima con valor": round(minima, 2), "Cuota ofrecida": None})
    if not filas:
        return
    with st.expander("💰 Evaluador de cuotas · escribe la cuota que te ofrece la casa"):
        st.caption("La probabilidad es una estimación, no una garantía. "
                   "Una cuota solo conviene si es mayor que la mínima con valor; si es menor, el pick puede salir y aun así no compensa a largo plazo.")
        df = pd.DataFrame(filas)
        ed = st.data_editor(df, hide_index=True, use_container_width=True, key="nba_cuotas_ed",
                            disabled=[c for c in df.columns if c != "Cuota ofrecida"],
                            column_config={"Prob.": st.column_config.NumberColumn(format="percent"),
                                           "Cuota ofrecida": st.column_config.NumberColumn(min_value=1.01, max_value=50.0, step=0.01, format="%.2f")})
        res = []
        for _, r in ed.dropna(subset=["Cuota ofrecida"]).iterrows():
            q, pb = float(r["Cuota ofrecida"]), float(r["Prob."])
            ev = pb * q - 1
            kelly = max(0.0, ev / (q - 1)) * 0.25
            res.append({"Pick": r["Pick"], "Cuota": q, "Valor esperado": ev,
                        "Apuesta sugerida (% del banco)": min(kelly, 0.02),
                        "Veredicto": "✅ Hay valor" if ev >= _MARGEN_VALOR else "➖ Marginal: no compensa el error del modelo" if ev >= 0 else "❌ Sin valor"})
        if res:
            st.dataframe(pd.DataFrame(res), hide_index=True, use_container_width=True,
                         column_config={"Valor esperado": st.column_config.NumberColumn(format="percent"),
                                        "Apuesta sugerida (% del banco)": st.column_config.NumberColumn(format="percent")})
            st.caption("Apuesta sugerida = ¼ de Kelly con tope de 2 % del banco. Con valor esperado negativo no se sugiere apostar.")


# ───────────────────────── 📁 Líneas guardadas ─────────────────────────
def _marcar_resultados(html, r, cab="", logos=None, abr_id=None, bets_out=None) -> str:
    """Tarjeta guardada + resultado real: rodea de verde (se dio) o rojo (falló) cada línea y añade quién ganó, el total
    de puntos, por cuánto se dio o falló cada línea, lo que hizo cada jugador y la ganancia según las cuotas."""
    pl, pv = r["final"]
    ab_l, ab_v = r["ab_l"], r["ab_v"]

    def txt(h):
        return re.sub(r"<[^>]+>", "", h).strip()

    def margen(ab):
        return (pl - pv) if ab == ab_l else (pv - pl)

    def u(x):
        return f"{x:+.2f}".replace("-", "−") + " u"

    apuestas = []        # (¿se dio?, cuota) de cada pick con cuota: 1 unidad por pick

    def pie_hand(v):
        m = _RE_HANDICAP.match(v)
        if not m or m.group(1) not in (ab_l, ab_v):
            return None
        ab, linea = m.group(1), float(m.group(2))
        mg = margen(ab)
        cubre = mg + linea
        if cubre == 0:
            return None
        quien = f"{ab} ganó por {mg:g}" if mg > 0 else f"{ab} perdió por {abs(mg):g}"
        return cubre > 0, f'{"Se dio" if cubre > 0 else "Falló"} por {abs(cubre):g} pts', quien

    def pie_total(v):
        m = re.search(r"(Más|Menos)\s+(\d+(?:\.\d+)?)", v)
        if not m:
            return None
        linea, tot = float(m.group(2)), pl + pv
        if tot == linea:
            return None
        ok = (tot > linea) == (m.group(1) == "Más")
        return ok, f'{"Se dio" if ok else "Falló"} por {abs(tot - linea):g} pts', f"Total real {tot} pts · línea {linea:g}"

    def tile(html, rot, fn, ok_guardado=None, apuesta=False, desde_prob=False):
        pat = re.compile(rf'(<div class="pr-t([^"]*)">)(<small>{re.escape(rot)}</small><b>(.*?)</b>.*?)</div>', re.S)

        def rep(m):
            res = fn(txt(m.group(4))) if fn else None
            if res is None and ok_guardado is None:
                return m.group(0)
            ok, badge, nota = res if res else (ok_guardado, None, None)
            c = "lg-ok" if ok else "lg-no"
            caja, chip = "", ""
            cu = None
            if apuesta:
                mc = re.search(r"Cuota estimada[^<]*(?:</i><span>|\s)\s*(\d+\.\d+)", m.group(3))
                cu = float(mc.group(1)) if mc else None
            elif desde_prob:      # no se ofrece con precio: se estima desde su probabilidad, como los picks de jugadores
                mp = re.search(r"<em>\s*(\d+)% de probabilidad", m.group(3))
                cu = _cuota_estimada(int(mp.group(1)) / 100) if mp else None
            if cu:       # la cuota va en una ficha propia, arriba a la derecha, sin tocar los textos
                chip = f'<span class="lg-cu"><span class="lg-cuk">Cuota</span><span class="lg-cuv">{cu:.2f}</span></span>'
            if badge:
                gan = ""
                if cu:       # pick con cuota: cuenta para la ganancia del partido
                    apuestas.append((ok, cu, rot))
                    gan = (f'<span class="lg-gan"><span class="lg-gk">Ganancia</span>'
                           f'<span class="lg-gv">{u((cu - 1) if ok else -1.0)}</span></span>')
                caja = (f'<span class="lg-res {c}"><span class="lg-badge">{"✓" if ok else "✕"} {_e(badge)}</span>'
                        f'<span class="lg-note">{_e(nota)}</span>{gan}</span>')
            return f'<div class="pr-t{m.group(2)} {c}">{chip}{m.group(3)}{caja}</div>'
        return pat.sub(rep, html, count=1)

    html = tile(html, "Pick hándicap", pie_hand, r.get("ok_alt_hand"), True)
    html = tile(html, "Pick favorito", pie_hand, r.get("ok_alt_fav"), True)
    html = tile(html, "Favorito sin pick", pie_hand, None, False, True)   # no se ofreció, pero cuenta como acertado o fallado y en el registro
    html = tile(html, "Pick total", pie_total, r.get("ok_alt_total"), True)
    html = tile(html, "Nuestro hándicap", None, r.get("ok_hand"))
    for m in r.get("menos") or []:      # «Menos de» de jugadores: cuota real de la casa
        if m.get("res") in ("ok", "no") and m.get("cuota"):
            apuestas.append((m["res"] == "ok", m["cuota"], "Menos de"))

    # jugadores: borde verde/rojo, lo que hizo y su ganancia
    res = {_e(m["jug"]): m for m in (r.get("mejores") or []) if m.get("res") in ("ok", "no", "dnp")}
    if res:
        partes = html.split('<span class="mj-f"')
        out = partes[0]
        for parte in partes[1:]:
            nm = re.search(r'<span class="mj-n">(.*?)</span>', parte)
            m = res.get(nm.group(1)) if nm else None
            if not m:
                out += '<span class="mj-f"' + parte
                continue
            if m["res"] == "dnp":
                pill, cls = '<span class="lg-hz lg-dnp"><span class="lg-hzt">No jugó</span></span>', ""
            else:
                ok = m["res"] == "ok"
                cu = m.get("cuota") or _cuota_estimada(m.get("conf") or 0.5)      # los guardados antes no traen cuota: precio típico para esa probabilidad
                apuestas.append((ok, cu, "Jugadores"))
                pill = (f'<span class="lg-hz {"lg-ok" if ok else "lg-no"}"><span class="lg-hzt">{"✓" if ok else "✕"} '
                        f'Hizo {m["real"]:g} {_e(_ETQ_STAT.get(m["stat"], m["stat"]))}</span>'
                        f'<span class="lg-hzf"><span class="lg-hzg">{u((cu - 1) if ok else -1.0)}</span>'
                        f'<span class="lg-cu sm"><span class="lg-cuk">Cuota</span><span class="lg-cuv">{cu:.2f}</span></span></span></span>')
                cls = f' {"lg-ok" if ok else "lg-no"}'
            # vale para «mj-pv» (el % y «Ver») y para «mj-p», que es lo que traen los análisis guardados antes
            parte = parte.replace('</span><span class="mj-p', pill + '</span><span class="mj-p', 1)
            out += f'<span class="mj-f{cls}"' + parte
        html = out

    # combinada del partido: la misma franja, ya con lo que pasó
    co = r.get("combi")
    fin = nba_combi.resultado(co)
    if fin:
        apuestas.append((*fin, "Combinada"))
    html = re.sub(r'<div class="cb">.*?</div>', lambda _: _html_combinada(co, logos) if co else "", html, flags=re.S)

    # cajas de arriba: quién ganó, total de puntos y ganancia de los picks
    def esc(ab):
        logo = str((logos or {}).get(str((abr_id or {}).get(ab)), ""))
        if logo.startswith("https://") and not any(ch in logo for ch in "\"'()<> \\"):
            return f'<span class="lg-esc"><img src="{_e(logo)}" alt=""></span>'
        return ""

    gan = ab_l if pl > pv else ab_v
    c = "lg-ok" if r.get("ok_gana") is True else "lg-no" if r.get("ok_gana") is False else ""
    pred = ab_l if (r.get("margen") or 0) >= 0 else ab_v          # el equipo que dimos como ganador
    chips = []
    if c:
        chips.append(f'<span class="lg-chip">{"✓" if c == "lg-ok" else "✕"} Pronóstico {_e(pred)} {"acertado" if c == "lg-ok" else "fallado"}</span>')
    chip = f'<span class="lg-chips">{"".join(chips)}</span>' if chips else ""
    gan_g = ""            # el ganador es solo informativo: no tiene cuota ni cuenta en la ganancia
    lt = r.get("linea_total")
    chip_t = f'<span class="lg-chips"><span class="lg-chip">Línea {lt:g} · salió {"Más" if pl + pv > lt else "Menos"}</span></span>' if lt and pl + pv != lt else ""
    cajas = [f'<div class="lg-box {c}"><span class="lg-bt">Ganador</span><span class="lg-bv">{esc(gan)}<span>{_e(gan)}</span></span>'
             f'<span class="lg-bs">Ganó por {abs(pl - pv)} · {_e(ab_l)} {pl} – {pv} {_e(ab_v)}</span>{chip}{gan_g}</div>',
             f'<div class="lg-box"><span class="lg-bt">Total de puntos</span><span class="lg-bv">{pl + pv}</span>'
             f'<span class="lg-bs">{_e(ab_l)} {pl} + {_e(ab_v)} {pv}</span>{chip_t}</div>']
    if apuestas:
        uni = sum((cu - 1) if ok else -1.0 for ok, cu, _ in apuestas)
        n_a, n_ok = len(apuestas), sum(1 for ok, *_ in apuestas if ok)
        cg = "lg-ok" if uni > 0.005 else "lg-no" if uni < -0.005 else ""
        tit = "Hubo ganancia" if cg == "lg-ok" else "No hubo ganancia" if cg == "lg-no" else "Sin ganancia ni pérdida"
        cajas.append(f'<div class="lg-box {cg}"><span class="lg-bt">{tit}</span><span class="lg-bv g">{u(uni)}</span>'
                     f'<span class="lg-bs">{n_ok} de {n_a} picks · 1 u por pick</span>'
                     f'<span class="lg-chip">ROI {f"{uni / n_a:+.0%}".replace("-", "−")}</span></div>')
    franja = f'<div class="lg-strip">{"".join(cajas)}</div>'
    if bets_out is not None:
        bets_out.extend(apuestas)
    return html.replace('<div class="pr-tiles">', franja + '<div class="pr-tiles">', 1)


_MERC_NOMBRE = {"Pick hándicap": "Hándicap", "Pick favorito": "Favorito (pick)", "Favorito sin pick": "Favorito sin pick",
                "Pick total": "Total de puntos", "Ganador": "Ganador", "Jugadores": "Jugadores", "Menos de": "Menos de (jugadores)", "Combinada": "Combinada"}


def _fmt_monto(x, signo=False) -> str:
    """$1,234 (sin decimales si es entero grande); con signo: +$12.00 / −$12.00."""
    dec = 0 if abs(x) >= 1000 else 2
    t = f"${abs(x):,.{dec}f}"
    return ("−" + t) if x < -0.005 else (("+" + t) if signo and x > 0.005 else t)


def _veredicto_rent(n, aciertos, esperado, roi):
    """(clase, titulo, texto): si seguir las líneas ha sido rentable, sin vender humo con pocos datos."""
    if n < 30:
        return "", "⏳ Aún no concluyente", f"Hay {n} picks resueltos; con menos de 30 el resultado puede ser pura suerte. Sigue guardando partidos."
    z = (aciertos / n - esperado) / math.sqrt(max(esperado * (1 - esperado), 1e-9) / n)
    if roi > 0 and z >= 1.64:
        return "ok", "✅ Sí es rentable seguir las líneas", f"Acierta bastante más de lo que exigen las cuotas (z = {z:.1f}); es poco probable que sea suerte."
    if roi > 0:
        return "ok", "🟡 Va ganando, aún sin demostrar", f"Hay ganancia, pero cabe dentro del azar (z = {z:.1f}). Hacen falta más partidos."
    if z <= -1.64:
        return "no", "❌ No es rentable seguir las líneas", f"Acierta menos de lo que exigen las cuotas (z = {z:.1f}): con estas cuotas se pierde dinero."
    return "no", "⚪ Sin ventaja clara", f"Está cerca del punto de equilibrio (z = {z:.1f}); no se distingue de apostar al azar."


def _cuerpo_rentabilidad(bets, n_juegos):
    """Suma de todas las líneas guardadas de los partidos ya jugados, apostando el mismo monto a cada una."""
    monto = st.number_input("Monto por pick", min_value=1.0, value=float(st.session_state.get("nba_lg_monto", 10.0)), step=1.0,
                            key="nba_lg_monto", help="Cuánto apostarías a cada línea. Todo se calcula con este monto.")
    if not bets:
        st.info("Todavía no hay líneas con cuota para sumar.")
        return
    n = len(bets)
    aciertos = sum(1 for ok, *_ in bets if ok)
    uni = sum((cu - 1) if ok else -1.0 for ok, cu, _ in bets)
    invertido, neto = n * monto, uni * monto
    retorno = invertido + neto
    esperado = sum(1 / cu for _, cu, _ in bets) / n
    roi = uni / n
    cls, titulo, texto = _veredicto_rent(n, aciertos, esperado, roi)
    cg = "ok" if neto > 0.005 else "no" if neto < -0.005 else ""
    tarjetas = []
    for k in ("Pick hándicap", "Pick favorito", "Favorito sin pick", "Pick total", "Jugadores", "Menos de", "Combinada"):
        bb = [b for b in bets if b[2] == k]
        if not bb:
            continue
        un = sum((cu - 1) if ok else -1.0 for ok, cu, _ in bb)
        ac = sum(1 for ok, *_ in bb if ok)
        c = "ok" if un > 0.005 else "no" if un < -0.005 else ""
        tarjetas.append(f'<div class="rs-m {c}"><span class="rs-mn">{_MERC_NOMBRE[k]}</span><span class="rs-mv">{_fmt_monto(un * monto, True)}</span>'
                        f'<span class="rs-ms">{ac} de {len(bb)} · {ac / len(bb):.0%}</span></div>')
    st.markdown(
        f'<div class="rs-hero {cg}"><span class="rs-t">Resultado final · {n_juegos} partidos</span>'
        f'<span class="rs-big">{_fmt_monto(neto, True)}</span>'
        f'<span class="rs-sub">Invertido {_fmt_monto(invertido)} → Retorno {_fmt_monto(retorno)}</span>'
        f'<span class="rs-chips"><span class="rs-chip">{aciertos} de {n} picks · {aciertos / n:.0%}</span>'
        f'<span class="rs-chip">ROI {f"{roi:+.1%}".replace("-", "−")}</span></span></div>'
        f'<div class="rs-v {cls}"><span class="rs-vt">{titulo}</span><span class="rs-vx">{texto}</span></div>'
        f'<div class="rs-grid">{"".join(tarjetas)}</div>'
        f'<div class="rs-nota">No incluye el ganador. Las cuotas de hándicap, total y favorito son las estimadas de cada tarjeta; las de '
        f'jugadores y favorito sin pick se estiman desde su probabilidad. No son precios reales de una casa: es una aproximación.</div>',
        unsafe_allow_html=True)


def _panel_lineas_guardadas():
    """Pestaña «Líneas guardadas»: las tarjetas tal como se vieron antes del partido; al terminar, cada línea queda
    rodeada de verde si se dio y de rojo si falló."""
    _resolver_registro(forzar=bool(st.session_state.pop("nba_lg_forzar", False)))
    reg = _cargar_registro()
    juegos = _con_tarjeta(reg)
    hechos = [(g, r) for g, r in juegos if r.get("final") and not r.get("vivo")]        # los que cuentan en la rentabilidad
    c_cap, c_rent, c_btn = st.columns([4, 2, 2], vertical_alignment="center")
    c_cap.caption("Aquí quedan los partidos que has visto. Al terminar: verde = se dio · rojo = falló.")
    abrir = c_rent.button("💰 Rentabilidad", key="nba_lg_rent", use_container_width=True)
    c_btn.button("🔄 Buscar resultados", key="nba_lg_btn", use_container_width=True,
                 on_click=lambda: st.session_state.__setitem__("nba_lg_forzar", True))
    if not juegos:
        st.info("Todavía no hay partidos guardados. Se guardan solos al abrir «Hoy», «Mañana» o «En vivo».")
        return
    logos, abr_id = _mapa_escudos()
    if abrir:
        bets = []
        for _, r, v in _abrir_tarjetas(hechos):         # todas las líneas de todos los partidos jugados
            _marcar_resultados(v.get("pron", ""), r, v.get("cab", ""), logos, abr_id, bets_out=bets)
        if hasattr(st, "dialog"):
            st.dialog("💰 ¿Es rentable seguir las líneas?")(_cuerpo_rentabilidad)(bets, len(hechos))
        else:
            with st.expander("💰 Rentabilidad", expanded=True):
                _cuerpo_rentabilidad(bets, len(hechos))
    for g, r, v in _abrir_tarjetas(_elegir_visibles(juegos, "nba_lg_todas")):
        if r.get("final"):
            _mostrar_guardado(g, r, v, _marcar_resultados(v.get("pron", ""), r, v.get("cab", ""), logos, abr_id), abierto=True)
        else:
            _mostrar_guardado(g, r, v, v.get("pron", ""), _html_resultado_guardado(r, logos, abr_id))


DIAS = ["Hoy", "Mañana", "En vivo", "📊 Historial", "📁 Líneas guardadas"]   # pestañas (app.py las pone en la URL)


def _proximos_cuerpo():
    from datetime import timedelta

    import ficha_equipos

    st.subheader("📅 Próximos partidos")
    cuando = st.radio("Día", DIAS, horizontal=True, key="nba_prox_dia",
                      label_visibility="collapsed")
    if cuando == "📊 Historial":
        try:
            _panel_historial()
        except Exception as e:  # noqa: BLE001
            st.caption(f"No se pudo leer el historial de picks: {e}")
        return
    if cuando == "📁 Líneas guardadas":
        try:
            _panel_lineas_guardadas()
        except Exception as e:  # noqa: BLE001
            log.exception("líneas guardadas")
            st.caption(f"No se pudieron leer las líneas guardadas: {type(e).__name__}: {e}")
        return
    en_vivo = cuando == "En vivo"
    dia = _hoy_et() + (timedelta(days=1) if cuando == "Mañana" else timedelta(0))
    mostrar = True      # el pronóstico por equipo (rendimiento reciente y bajas) va siempre; ya no hay interruptor
    try:
        juegos = [j for j in nba.scoreboard(f"{dia:%Y%m%d}") if j["estado"] == ("in" if en_vivo else "pre")]
        nombres = nba.equipos().set_index("id")["Equipo"].to_dict()
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo leer el calendario de ESPN: {e}")
        return
    try:
        logos = {e["id"]: e["logo"] for e in ficha_equipos._equipos()}
    except Exception:  # noqa: BLE001
        logos = {}
    if not juegos:
        st.info("No hay partidos en vivo ahora mismo." if en_vivo else "No hay partidos por jugar ese día.")
        return
    st.markdown(f"<style>{_css_fondos_juegos(juegos, logos)}</style>", unsafe_allow_html=True)

    cuotas = nba_cuotas.del_dia(f"{dia:%Y%m%d}")      # cuotas del mercado (ESPN); {} si no hay
    for j in juegos:
        j["cuotas"] = cuotas.get(str(j["id"]))
    with ThreadPoolExecutor(max_workers=4) as pool:      # líneas de jugadores de la casa; {} si aún no salen
        for j, props in zip(juegos, pool.map(lambda j: nba_cuotas.jugadores(str(j["id"])), juegos)):
            j["props"] = props

    pron, vistas = {}, {}
    if mostrar:
        with st.spinner("Calculando pronósticos…"):
            for j in juegos:
                try:
                    pron[j["id"]] = _pronostico(str(j["local"]["id"]), str(j["visita"]["id"]), f"{dia:%Y-%m-%d}")
                except Exception:  # noqa: BLE001
                    pron[j["id"]] = None
        # anclar al mercado: corrige el sesgo del modelo hacia el «Menos» y calcula favorito, underdog y sorpresa
        por_id = {j["id"]: j for j in juegos}
        try:
            difs = [p["total"] - float(por_id[g]["linea_total"]) for g, p in pron.items() if p and por_id[g].get("linea_total")]
            sesgo = _sesgo_total(difs)
        except Exception:  # noqa: BLE001
            sesgo = 0.0
        for g, p in list(pron.items()):
            if p:
                pron[g] = _con_mercado(p, por_id[g], sesgo)
        st.session_state.pop("nba_pk_err_guardar", None)      # solo se muestra un error de ESTA vez
        try:
            # en juego las líneas se mueven: se conserva la versión de antes del partido y solo se añade el que no estaba
            por_guardar, vistas = _sin_guardar(juegos) if en_vivo else juegos, {}
            for j in por_guardar:
                if pron.get(j["id"]):
                    try:
                        hora_j = pd.to_datetime(j["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M") if j["fecha"] else "—"
                        vistas[j["id"]] = {"cab": _html_cab_prox(j, logos, pron[j["id"]], hora_j),
                                           "pron": _html_pron(j, pron[j["id"]], logos),
                                           "css": _css_fondos_juegos([j], logos)}
                    except Exception:  # noqa: BLE001
                        log.exception("historial: no se pudo armar la tarjeta del partido %s", j["id"])   # se guardan los picks igual
            _registrar(por_guardar, pron, dia, vistas, vivo=en_vivo)      # guarda la tarjeta tal como se ve y los picks para medir después cuánto aciertan
        except Exception as e:  # noqa: BLE001
            log.exception("no se pudo registrar los pronósticos en el historial")
            st.session_state["nba_pk_err_guardar"] = f"al registrar: {type(e).__name__}: {e}"
        try:
            reg_ok = _cargar_registro()
            n_g = sum(1 for j in juegos if str(j["id"]) in reg_ok)
            aviso = f"💾 {n_g} de {len(juegos)} partidos guardados en el historial para revisar después"
            if _txt_nube().startswith("⚠"):
                aviso += f" · {_txt_nube()}"
            if st.session_state.get("nba_pk_err_guardar"):
                aviso += f" · ⚠ {st.session_state['nba_pk_err_guardar']}"
            st.caption(aviso)
        except Exception:  # noqa: BLE001
            pass

    for j in sorted(juegos, key=lambda x: x["fecha"] or ""):
        L, V = j["local"], j["visita"]
        hora = pd.to_datetime(j["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M") if j["fecha"] else "—"
        with st.container(key=f"nba_prox_fila_{j['id']}"):
            pr = pron.get(j["id"])
            # si el análisis ya se armó para guardarlo en el historial, se usa ese (es el mismo): no se arma dos veces
            hecho = (vistas.get(j["id"]) or {}).get("pron")
            cuerpo = hecho or (_html_pron(j, pr, logos) if pr else _SIN_PRON)
            if en_vivo:
                st.fragment(run_every=INTERVALO_S)(_vivo_fila)(j["id"], f"{dia:%Y%m%d}", logos, pr, j, cuerpo)
            elif mostrar:
                # fila cerrada: solo el enfrentamiento (con la hora y las cuotas); al tocarla se abre su pronóstico y análisis
                _fila_desplegable(_html_cab_prox(j, logos, pr, hora), cuerpo)
            else:
                st.markdown(_html_cab_prox(j, logos, pron.get(j["id"]), hora), unsafe_allow_html=True)


def proximos():
    """Partidos por jugar (hoy o mañana, hora del Este) para la pestaña «Líneas». No necesita la liga."""
    st.markdown(f"<style>{_CSS_PROX}{_CSS_VIVO}{_CSS_FILA}{sj.CSS}</style>", unsafe_allow_html=True)
    with st.container(key="nba_prox_panel"):
        _proximos_cuerpo()
