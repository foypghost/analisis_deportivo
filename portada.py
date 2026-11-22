"""Portada personalizada: tus equipos y jugadores favoritos con su próximo partido, forma reciente, línea del día y lesiones.

Uso (en la página de Inicio):
    portada.render()

Se refresca sola cada 60 s (solo esa zona, sin recargar la página). Las tarjetas usan la clase .tarjeta, así que heredan el
foco de luz y la inclinación 3D de movimiento.py. No hay tablas aquí: todo son tarjetas.
"""
from html import escape as e

import pandas as pd
import streamlit as st

import favoritos
import favoritos_datos as fd
from common import ZONA

_CSS = """
<style>
.pt-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; margin: .4rem 0 1.2rem; }
.pt-card { display: flex; flex-direction: column; gap: .7rem; padding: 1.05rem 1.1rem 1rem !important; }
.pt-top { display: flex; align-items: center; gap: .8rem; }
.pt-logo { width: 46px; height: 46px; object-fit: contain; flex: none; }
.pt-foto { width: 54px; height: 54px; border-radius: 50%; object-fit: cover; object-position: 50% 8%; flex: none;
  background: radial-gradient(circle at 50% 28%, #e0e7ff, #a5b4fc 60%, #6366f1); box-shadow: 0 0 0 2px #fff, 0 6px 14px -6px rgba(55, 48, 163, .55); }
.pt-id { min-width: 0; flex: 1; }
.pt-nom { font-family: 'Plus Jakarta Sans', 'Inter', sans-serif; font-weight: 700; font-size: 1.02rem; line-height: 1.15; color: var(--pl-ink, #0F172A);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pt-sub { font-size: .76rem; color: var(--pl-suave, #64748B); margin-top: .12rem; }
.pt-tag { flex: none; font-size: .68rem; font-weight: 700; letter-spacing: .04em; padding: .22rem .6rem; border-radius: 999px; white-space: nowrap;
  color: var(--pl-acc-osc, #3730A3); background: var(--pl-acc-sua, #EEF0FF); }
.pt-tag.ya { color: #fff; background: #E5334B; }
.pt-tag.pronto { color: #92400E; background: #FEF3C7; }
.pt-prox { font-size: .88rem; color: var(--pl-texto, #334155); }
.pt-prox b { color: var(--pl-ink, #0F172A); }
.pt-linea { display: flex; flex-wrap: wrap; gap: .4rem; }
.pt-linea span { font-size: .78rem; font-weight: 600; font-variant-numeric: tabular-nums; padding: .2rem .6rem; border-radius: 8px;
  background: #F1F4FA; color: var(--pl-texto, #334155); border: 1px solid var(--pl-linea, #E2E8F0); }
.pt-linea span i { font-style: normal; font-weight: 500; opacity: .7; margin-right: .3rem; }
.pt-forma { display: flex; align-items: center; gap: 5px; }
.pt-forma small { font-size: .68rem; letter-spacing: .08em; text-transform: uppercase; color: var(--pl-suave, #64748B); margin-right: .25rem; }
.pt-f { width: 24px; height: 24px; border-radius: 7px; display: grid; place-items: center; font-size: .72rem; font-weight: 800; color: #fff; cursor: default; }
.pt-f.g { background: #16A34A; } .pt-f.p { background: #DC2626; }
.pt-racha { margin-left: auto; font-size: .78rem; font-weight: 700; color: var(--pl-texto, #334155); }
.pt-stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
.pt-stats div { text-align: center; padding: .4rem .2rem; border-radius: 10px; background: #F6F8FC; border: 1px solid var(--pl-linea, #E2E8F0); }
.pt-stats b { display: block; font-family: 'Plus Jakarta Sans', 'Inter', sans-serif; font-size: 1.25rem; font-variant-numeric: tabular-nums; color: var(--pl-ink, #0F172A); }
.pt-stats span { font-size: .66rem; letter-spacing: .1em; color: var(--pl-suave, #64748B); }
.pt-spark { display: flex; align-items: flex-end; gap: 4px; height: 34px; }
.pt-spark i { flex: 1; border-radius: 4px 4px 2px 2px; background: linear-gradient(180deg, #818CF8, #4F46E5); min-height: 4px; }
.pt-chip { display: inline-flex; align-items: center; gap: .35rem; font-size: .76rem; font-weight: 700; padding: .22rem .65rem; border-radius: 999px; width: fit-content; }
.pt-chip.out { color: #B91C1C; background: #FEE2E2; } .pt-chip.dudoso { color: #C2410C; background: #FFEDD5; }
.pt-chip.duda { color: #A16207; background: #FEF9C3; } .pt-chip.probable { color: #15803D; background: #DCFCE7; }
.pt-chip.ok { color: #15803D; background: #ECFDF5; }
.pt-bajas { font-size: .78rem; color: var(--pl-texto, #334155); line-height: 1.5; }
.pt-bajas b { color: var(--pl-ink, #0F172A); }
.pt-vacio { text-align: center; padding: 1.6rem 1rem; border: 1px dashed var(--pl-borde, #D9DFEA); border-radius: 16px; background: #fff; color: var(--pl-suave, #64748B); margin: .4rem 0 1rem; }
.pt-vacio b { display: block; font-size: 1.05rem; color: var(--pl-ink, #0F172A); margin-bottom: .25rem; }
</style>
"""

_SEVERIDAD = {"out": 0, "dudoso": 1, "duda": 2, "probable": 3}
_ETQ_ESTADO = {"out": "Fuera", "dudoso": "Dudoso", "duda": "En duda", "probable": "Probable"}


# ---------------------------------------------------------------- piezas
def _etiqueta_partido(prox):
    """(texto del chip, clase) según cuánto falta."""
    texto, mins = fd.cuando(prox["fecha"])
    if prox.get("estado") == "in":
        return "🔴 En juego", "ya"
    if mins is None:
        return texto, ""
    return fd.cuenta_regresiva(mins), ("pronto" if 0 <= mins <= 120 else "")


def _html_proximo(cal):
    prox = cal.get("proximo")
    if not prox:
        return '<div class="pt-prox">📅 Sin próximo partido programado.</div>', "", ""
    texto, _ = fd.cuando(prox["fecha"])
    sede = "vs" if prox["local"] else "@"
    chip, clase = _etiqueta_partido(prox)
    html = f'<div class="pt-prox">📅 <b>{sede} {e(prox["rival"] or prox["rival_nombre"])}</b> · {e(texto)}</div>'
    return html, chip, clase


def _html_linea(prox):
    if not prox:
        return ""
    lin = fd.linea(prox["evento"], prox["fecha"])
    if not lin:
        return '<div class="pt-linea"><span><i>Línea</i>aún sin publicar</span></div>'
    partes = []
    if lin.get("txt"):
        partes.append(f'<span><i>Handicap</i>{e(str(lin["txt"]))}</span>')
    if lin.get("total") is not None:
        partes.append(f'<span><i>Total</i>{lin["total"]:g}</span>')
    return f'<div class="pt-linea">{"".join(partes)}</div>'


def _html_forma(cal):
    forma = cal.get("forma") or []
    if not forma:
        return ""
    chips = "".join(
        f'<span class="pt-f {"g" if g["res"] == "G" else "p"}" title="{"vs" if g["local"] else "@"} {e(g["rival"])} · {g["pf"]}-{g["pc"]}">{g["res"]}</span>'
        for g in forma)
    racha = f'<span class="pt-racha">Racha {e(cal["racha"])}</span>' if cal.get("racha") else ""
    return f'<div class="pt-forma"><small>Forma</small>{chips}{racha}</div>'


def _html_bajas_equipo(tid, les):
    if les is None:
        return '<div class="pt-bajas">🩹 Lesiones: no se pudieron leer ahora.</div>'
    mias = [x for x in les.values() if x["equipo_id"] == str(tid)]
    if not mias:
        return '<div class="pt-bajas">🩹 Sin lesionados reportados.</div>'
    mias.sort(key=lambda x: _SEVERIDAD.get(fd.nivel_lesion(x["estado"]), 9))
    vistos = ", ".join(f'{e(x["nombre"])} ({e(_ETQ_ESTADO[fd.nivel_lesion(x["estado"])])})' for x in mias[:3])
    mas = f" y {len(mias) - 3} más" if len(mias) > 3 else ""
    return f'<div class="pt-bajas">🩹 <b>{len(mias)} baja{"s" if len(mias) != 1 else ""}:</b> {vistos}{mas}</div>'


def _tarjeta_equipo(eq, cal, les):
    prox_html, chip, clase = _html_proximo(cal)
    tag = f'<span class="pt-tag {clase}">{e(chip)}</span>' if chip else ""
    return (f'<div class="tarjeta pt-card"><div class="pt-top"><img class="pt-logo" src="{e(fd.escudo(eq["abrev"]))}" alt="">'
            f'<div class="pt-id"><div class="pt-nom">{e(eq["nombre"])}</div><div class="pt-sub">Equipo favorito</div></div>{tag}</div>'
            f'{prox_html}{_html_linea(cal.get("proximo"))}{_html_forma(cal)}{_html_bajas_equipo(eq["id"], les)}</div>')


def _chip_lesion(pid, les):
    if les is None:
        return '<span class="pt-chip duda">🩹 Lesiones no disponibles</span>'
    x = les.get(str(pid))
    if not x:
        return '<span class="pt-chip ok">✅ Sin reporte de lesión</span>'
    n = fd.nivel_lesion(x["estado"])
    detalle = f' · {e(x["lesion"])}' if x.get("lesion") else ""
    vuelve = f' · vuelve ~{e(x["regreso"])}' if x.get("regreso") else ""
    return f'<span class="pt-chip {n}">🩹 {e(x["estado"])}{detalle}{vuelve}</span>'


def _tarjeta_jugador(pid, info, forma, cal, les):
    nombre = info["nombre"] if info else f"Jugador {pid}"
    sigla = info["equipo"] if info else ""
    prox_html, chip, clase = _html_proximo(cal)
    tag = f'<span class="pt-tag {clase}">{e(chip)}</span>' if chip else ""
    if forma:
        v = lambda x: "–" if x is None else f"{x:g}"   # noqa: E731
        tope = max(forma["serie"] + [1])
        barras = "".join(f'<i title="{p:g} pts" style="height:{max(8, round(100 * p / tope))}%"></i>' for p in forma["serie"])
        stats = (f'<div class="pt-stats"><div><b>{v(forma["pts"])}</b><span>PTS</span></div><div><b>{v(forma["reb"])}</b><span>REB</span></div>'
                 f'<div><b>{v(forma["ast"])}</b><span>AST</span></div></div><div class="pt-spark" title="Puntos de sus últimos {forma["n"]} partidos">{barras}</div>')
    else:
        stats = '<div class="pt-bajas">📈 Sin partidos recientes para mostrar.</div>'
    return (f'<div class="tarjeta pt-card"><div class="pt-top"><img class="pt-foto" src="{e(fd.foto(pid))}" alt="">'
            f'<div class="pt-id"><div class="pt-nom">{e(nombre)}</div><div class="pt-sub">{e(sigla)} · Jugador favorito · últimos 5</div></div>{tag}</div>'
            f'{_chip_lesion(pid, les)}{stats}{prox_html}{_html_linea(cal.get("proximo"))}</div>')


# ---------------------------------------------------------------- administrar
def _guardar_eq():
    favoritos.guardar_equipos(st.session_state.get("pt_eq", []))


def _guardar_jug():
    favoritos.guardar_jugadores(st.session_state.get("pt_jug", []))


def _administrar():
    eqs, jugs = favoritos.equipos(), favoritos.jugadores()
    st.session_state["pt_eq"], st.session_state["pt_jug"] = eqs, jugs     # reflejar cambios hechos en otras vistas (p. ej. Jugadores)
    mapa, info = fd.mapa_equipos(), fd.jugadores_info()
    op_eq = sorted(set(mapa) | set(eqs), key=lambda i: mapa.get(i, {}).get("nombre", i))
    op_j = sorted(set(info) | set(jugs), key=lambda i: info.get(i, {}).get("nombre", i))
    with st.expander("⚙️ Administrar favoritos", expanded=not (eqs or jugs)):
        st.multiselect("Equipos favoritos", op_eq, key="pt_eq", on_change=_guardar_eq,
                       format_func=lambda i: mapa.get(i, {}).get("nombre", f"Equipo {i}"), placeholder="Elige tus equipos…")
        if info:
            st.multiselect("Jugadores favoritos (los mismos de la vista Jugadores)", op_j, key="pt_jug", on_change=_guardar_jug,
                           format_func=lambda i: (f'{info[i]["nombre"]} ({info[i]["equipo"]})' if i in info else f"Jugador {i}"),
                           placeholder="Busca un jugador…")
        else:
            st.caption("La lista de jugadores no está disponible ahora; los favoritos de jugadores se conservan.")
        if st.session_state.get("jug_fav_error"):
            st.warning("No se pudo escribir el archivo de favoritos; se conservan solo mientras dure la sesión.")


# ---------------------------------------------------------------- portada
@st.fragment(run_every=60)
def _cuerpo():
    eqs, jugs = favoritos.equipos(), favoritos.jugadores()
    if not (eqs or jugs):
        st.markdown('<div class="pt-vacio"><b>Aún no tienes favoritos</b>Elige equipos o jugadores abajo y aquí verás su próximo partido, '
                    'su forma, la línea del día y sus lesiones.</div>', unsafe_allow_html=True)
        return
    mapa, info = fd.mapa_equipos(), fd.jugadores_info()
    with st.spinner("Cargando tus favoritos…"):
        fd.precargar(eqs, jugs)        # todo a la vez; lo de abajo ya sale de la caché
        les = fd.lesiones()
        tarjetas = []
        for tid in eqs:
            eq = mapa.get(tid)
            if eq:
                tarjetas.append(_tarjeta_equipo(eq, fd.calendario_seguro(tid), les))
        for pid in jugs:
            inf = info.get(pid)
            eq = fd.equipo_por_abrev(inf["equipo"]) if inf else None
            cal = fd.calendario_seguro(eq["id"]) if eq else {"proximo": None, "forma": [], "racha": ""}
            tarjetas.append(_tarjeta_jugador(pid, inf, fd.forma_jugador_segura(pid), cal, les))
    st.markdown(f'<div class="pt-grid">{"".join(tarjetas)}</div>', unsafe_allow_html=True)
    st.caption(f"Actualizado {pd.Timestamp.now(tz=ZONA):%H:%M:%S} · se refresca solo cada minuto · lesiones y líneas según ESPN")


def render():
    st.markdown(_CSS, unsafe_allow_html=True)
    st.markdown("### ⭐ Tu portada")
    _cuerpo()
    _administrar()
    st.divider()
