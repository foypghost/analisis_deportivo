"""Pantalla «🔔 Avisos»: eliges un partido y tocas lo que quieres vigilar (o lo escribes), y la app te avisa cuando pasa. El motor está en avisos.py."""
import re
import time
from html import escape as e

import streamlit as st

import alertas
import avisos
import football
import football_espn
from common import normalizar

_CSS = """<style>
.av-fila { display: flex; align-items: center; gap: .85rem; min-width: 0; padding: .1rem 0 1rem; }
.av-img { width: 46px; height: 46px; flex: none; border-radius: 50%; background: var(--pl-acc-sua, #EEF0FF) 50% 10% / cover no-repeat; }
.av-img.eq { border-radius: 12px; background-position: center; background-size: 34px; }
.av-emo { display: grid; place-items: center; font-size: 1.35rem; border-radius: 12px; }
.av-tx { min-width: 0; flex: 1; }
.av-tx b { display: block; font: 700 1rem/1.3 'Plus Jakarta Sans', 'Inter', sans-serif; color: var(--pl-ink, #0F172A); }
.av-est { display: flex; align-items: center; gap: .45rem; margin-top: .2rem; font-size: .84rem; line-height: 1.35; color: #475569; font-variant-numeric: tabular-nums; }
.av-est i { width: 8px; height: 8px; flex: none; border-radius: 50%; background: #94A3B8; }
.av-est.vivo { color: #B91C1C; font-weight: 600; } .av-est.vivo i { background: #DC2626; animation: av-late 1.6s ease-in-out infinite; }
.av-est.hoy i { background: #16A34A; }
/* la lista: una caja por partido, con el partido arriba una sola vez y sus avisos debajo */
.av-pa { display: flex; align-items: center; gap: .6rem; flex-wrap: wrap; padding: .1rem 0 .55rem; border-bottom: 1px solid var(--pl-linea, #E2E8F0); }
.av-pa .esc { width: 26px; height: 26px; flex: none; background: center / contain no-repeat; }
.av-pa b { font: 700 1rem/1.25 'Plus Jakarta Sans', 'Inter', sans-serif; color: var(--pl-ink, #0F172A); }
.av-pa strong { min-width: 3.2rem; padding: .1rem .5rem; border-radius: 8px; background: #F1F5F9; text-align: center; font: 800 1rem/1.4 'Inter', sans-serif;
  color: var(--pl-ink, #0F172A); font-variant-numeric: tabular-nums; }
.av-pa .ya { display: inline-flex; align-items: center; gap: .4rem; margin-left: auto; font-size: .84rem; font-weight: 600; color: #475569; }
.av-pa .ya i { width: 8px; height: 8px; border-radius: 50%; background: #94A3B8; }
.av-pa .ya.vivo { color: #B91C1C; } .av-pa .ya.vivo i { background: #DC2626; animation: av-late 1.6s ease-in-out infinite; }
.av-pa .ya.hoy i { background: #16A34A; }
.av-pa .solo { font: 700 1rem/1.25 'Plus Jakarta Sans', 'Inter', sans-serif; color: var(--pl-ink, #0F172A); }
.av-pa small { flex-basis: 100%; font-size: .8rem; color: #64748B; }
[class*="st-key-av_r_"] .av-fila { padding: .35rem 0; }
[class*="st-key-av_r_"] .av-img { width: 38px; height: 38px; } [class*="st-key-av_r_"] .av-img.eq { background-size: 28px; }
[class*="st-key-av_r_"] .av-emo { font-size: 1.15rem; }
[class*="st-key-av_r_"] .av-tx b { font-size: .95rem; }
/* la lista de partidos de «Con un toque»: una fila por partido, con los escudos en chico */
[data-testid="stMain"] .st-key-av_q_lista div[role="radiogroup"], .st-key-av_q_lista div[role="radiogroup"] {
  display: flex; flex-direction: column; flex-wrap: nowrap; gap: 0; width: 100%; padding: 0; background: transparent; border: 0; }
.st-key-av_q_lista, .st-key-av_q_lista [data-testid="stRadio"], .st-key-av_q_lista div[role="radiogroup"] > div { width: 100% !important; max-width: 100%; }
.st-key-av_q_lista div[role="radiogroup"] > div + div { border-top: 1px solid var(--pl-linea, #EEF2F7); }
.st-key-av_q_lista div[role="radiogroup"] label { display: flex; width: 100%; margin: 0; padding: .55rem .65rem; border: 0; border-radius: 10px;
  cursor: pointer; font-variant-numeric: tabular-nums; }
.st-key-av_q_lista div[role="radiogroup"] label:hover { background: #EEF0FF; }
.st-key-av_q_lista div[role="radiogroup"] label:focus-within { outline: 2px solid #6366F1; outline-offset: -2px; }
.st-key-av_q_lista label > div > div:not([data-testid="stMarkdownContainer"]) { display: none; }     /* sin el círculo: se toca la fila entera */
.st-key-av_q_lista img { margin: 0 .15rem; vertical-align: -.2em; }
.st-key-av_q_lista strong { padding: 0 .35rem; border-radius: 6px; background: #EEF0FF; color: var(--pl-ink, #0F172A); }
/* los picks del análisis que se pueden vigilar */
.av-pk { display: flex; gap: .6rem; align-items: baseline; padding: .35rem 0; border-top: 1px dashed #E2E8F0; font-size: .9rem; color: #334155; }
.av-pk:first-of-type { border-top: 0; } .av-pk b { color: var(--pl-ink, #0F172A); } .av-pk span { color: #64748B; font-size: .84rem; }
.av-ult { display: flex; gap: .8rem; padding: .6rem 0; border-top: 1px solid var(--pl-linea, #E2E8F0); }
.av-ult:first-child { border-top: 0; }
.av-ult time { flex: none; min-width: 2.9rem; font-size: .82rem; line-height: 1.6; color: #64748B; font-variant-numeric: tabular-nums; }
.av-ult b { display: block; font-size: .94rem; color: var(--pl-ink, #0F172A); } .av-ult span { font-size: .84rem; color: #475569; }
@media (max-width: 640px) {      /* en el celular, el interruptor y el de borrar van en una sola fila, a la derecha del aviso */
  [class*="st-key-av_r_"] [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; gap: .5rem; }
  [class*="st-key-av_r_"] [data-testid="stColumn"] { min-width: 0; width: auto; flex: none; }
  [class*="st-key-av_r_"] [data-testid="stColumn"]:first-child { flex: 1; }
  .av-pa .ya { margin-left: 0; flex-basis: 100%; }
}
@keyframes av-late { 50% { opacity: .35; } }
@media (prefers-reduced-motion: reduce) { .av-est.vivo i, .av-pa .ya.vivo i { animation: none; } }
</style>"""

_EJEMPLOS = ("**Ejemplos:** «córners totales» · «cada córner hasta 9» · «Courtois lleva 1 atajada, 2 atajadas» · «cada remate de Arturo Vidal» · «tarjetas de River» · "
             "«más de 8.5 córners totales del Chelsea» · «un arquero lleva 3 atajadas» · «Curry 20 puntos» · «cuando empiece el partido de la U»")


_LIGAS = {**{cod: n for n, (cod, _tipo) in football_espn.TODAS.items()}, **{cod: n for n, cod in football.LIGAS_VIVO.items()}, "nba": "NBA"}


def _opcion(c) -> str:
    """«Arturo Vidal · Colo Colo», «Monterrey · Liga MX», «Monterrey · femenino»."""
    if c["tipo"] == "jugador":
        return f"{c['nombre']} · {c['equipo']}" if c["equipo"] else c["nombre"]
    liga = c["liga"]
    return f"{c['nombre']} · {_LIGAS.get(liga) or ('femenino' if '.w' in liga else liga.split('.')[0].upper())}"


def _url(u) -> str:
    """Una dirección apta para ponerla en el CSS de la página ("" si no es segura)."""
    u = str(u or "")
    return u if u.startswith("https://") and not any(c in u for c in "\"'()<> \\") else ""


def _imagen(r) -> str:
    if _url(r["foto"]):
        return f'<span class="av-img{" eq" if "teamlogos" in r["foto"] else ""}" style="background-image:url({e(r["foto"], quote=True)})"></span>'
    emoji = avisos.MOMENTOS[r["stat"]][0] if r["stat"] in avisos.MOMENTOS else avisos.STATS[r["dep"]][r["stat"]][0]
    return f'<span class="av-img av-emo">{"🎯" if r.get("pick") else emoji}</span>'


def _tarjeta(r, estado=None, texto=None, corto=False) -> str:
    if estado is None:
        estado, texto = avisos.como_va(r)
    return (f'<div class="av-fila">{_imagen(r)}<div class="av-tx"><b>{e(avisos.describir(r, corto))}</b>'
            f'<div class="av-est {estado}"><i></i><span>{e(texto)}</span></div></div></div>')


def _crear(reglas, limpiar=()):
    """Botones «Crear aviso» y «Vigilar picks»: guarda y deja el cuadro listo para otro."""
    res = [avisos.crear(r) for r in reglas]
    mal = " ".join(dict.fromkeys(m for ok, m in res if not ok))
    hechos = sum(ok for ok, _m in res)
    if mal and hechos:
        mal = f"Creé {hechos} de {len(res)}. {mal}"
    st.session_state["av_msg"] = mal or f"Listo. {'Te avisaré' if len(res) == 1 else f'Creé {len(res)} avisos: te avisaré'} en cuanto pase."
    st.session_state["av_mal"] = bool(mal)
    if hechos:
        st.session_state["av_texto"] = ""
        for k in limpiar:
            st.session_state[k] = None


def _hora_partido(p) -> str:
    cuando = f"🔴 {p['minuto']}" if p["estado"] == "in" else avisos.hora(p["inicio"])
    return f"{cuando} · " + " – ".join(x["nombre"] for x in p["equipos"])


def _plural(dep, stat) -> str:
    return avisos.STATS[dep][stat][2]


def _fijas(clave, elegido, etiquetas: dict) -> dict:
    """Textos de un selector con datos en vivo. Streamlit recuerda lo elegido por su texto: si cambia (otro minuto, un córner más), lo
    borra. Así que lo elegido conserva el texto con que se eligió; el resto se actualiza."""
    ss = st.session_state
    antes = ss.get(clave) or {}
    if elegido in antes and elegido in etiquetas:
        etiquetas = {**etiquetas, elegido: antes[elegido]}
    ss[clave] = etiquetas
    return etiquetas


# ---------------------------------------------------------------- crear: con un toque
def _md(t) -> str:
    """Un texto tal cual dentro de una etiqueta con Markdown (los nombres traen «1.», «-», paréntesis…)."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|~<>])", r"\\\1", str(t))


def _escudo_md(eq) -> str:
    u = _url(eq.get("logo"))
    return f"![]({u})" if u else ""


def _opcion_partido(p) -> str:
    """Una fila de la lista de partidos, con los escudos en chico: «⚽ 🔴 45'+3' · [escudo] Al Fayha 0–1 Al Fateh [escudo]»."""
    a, b = p["equipos"]
    medio = "vs"
    if p["estado"] == "in":
        cuando = f"🔴 {p['minuto'] or 'En vivo'}"
        if a["marcador"] is not None and b["marcador"] is not None:
            medio = f"**{a['marcador']:.0f}–{b['marcador']:.0f}**"
    else:
        cuando = avisos.hora(p["inicio"])
    return f"{'⚽' if p['dep'] == 'f' else '🏀'} {_md(cuando)} · {_escudo_md(a)} {_md(a['nombre'])}  {medio}  {_md(b['nombre'])} {_escudo_md(b)}"


def _elegir_partido():
    st.session_state["av_q_pid"] = st.session_state.get("av_q_lista")


def _cambiar_partido():
    for k in ("av_q_pid", "av_q_lista"):
        st.session_state.pop(k, None)


def _partido_elegido(juegos):
    """El partido de «Con un toque»: una lista con buscador y los escudos en chico. Al tocar uno, la lista se cierra y el partido queda
    arriba con su marcador (y un botón para cambiarlo)."""
    ss = st.session_state
    por = {p["id"]: p for p in juegos}
    if ss.get("av_q_pid") in por:
        return por[ss["av_q_pid"]]
    if not juegos:
        st.caption("No quedan partidos hoy.")
        return None
    q = st.text_input("Buscar un equipo", key="av_q_buscar", placeholder="🔎 Busca un equipo", label_visibility="collapsed")
    t = normalizar(q)
    vistos = [p for p in juegos if t in normalizar(" ".join(e["nombre"] for e in p["equipos"]))]
    if not vistos:
        st.caption(f"Ningún partido de hoy con «{q}».")
        return None
    vivos = sum(p["estado"] == "in" for p in vistos)
    st.caption(" · ".join(x for x in (f"🔴 {vivos} en vivo" if vivos else "", f"{len(vistos) - vivos} más tarde" if len(vistos) > vivos else "") if x)
               + ". Toca uno para ver qué se puede vigilar y cómo va cada cosa.")
    with st.container(height=min(340, 46 * len(vistos) + 14), border=False):
        st.radio("Partido", [p["id"] for p in vistos], index=None, key="av_q_lista", format_func=lambda i: _opcion_partido(por[i]),
                 on_change=_elegir_partido, label_visibility="collapsed")
    return None


def _rapido():
    """Eliges un partido y aparece lo que se puede vigilar, con cómo va en vivo; tocas uno y listo. Si la cartelera de fútbol guardó los picks
    del análisis de ese partido, un botón los vigila todos: avisa a falta de 1 y cuando se ganan o se pierden."""
    try:
        juegos = [p for d in ("f", "n") for p in avisos.tablero(d) if p["estado"] != "post"]
    except Exception:  # noqa: BLE001
        st.warning("ESPN no respondió. Prueba otra vez en unos segundos.")
        return
    juegos.sort(key=lambda p: (p["estado"] != "in", p["inicio"]))
    p = _partido_elegido(juegos)
    if not p:
        return
    pid, dep = p["id"], p["dep"]
    try:
        foto = avisos.foto_partido(dep, pid)
    except Exception:  # noqa: BLE001
        foto = None
    vivo = bool(foto) and foto["estado"] != "pre"
    c1, c2 = st.columns([5, 1], vertical_alignment="center")
    c1.markdown(_cabecera({**p, **foto} if vivo else p), unsafe_allow_html=True)
    c2.button("Cambiar", key="av_q_cambiar", on_click=_cambiar_partido, help="Elegir otro partido", use_container_width=True)
    merc = avisos.mercados(foto) if foto else [{"stat": k, "valores": [None, None]} for k in avisos.MERCADOS[dep]]
    hay = [m for m in merc if not vivo or any(v is not None for v in m["valores"])]
    valores = {m["stat"]: m["valores"] for m in merc}
    equipos = (foto or p)["equipos"]

    def etiqueta(k):
        emo, plur = avisos.STATS[dep][k][0], _plural(dep, k)
        a, b = valores[k]
        return f"{emo} {plur.capitalize()}" + (f" · {a or 0}–{b or 0}" if vivo and (a is not None or b is not None) else "")
    opciones = [m["stat"] for m in hay]
    kq = f"av_q_m_{pid}"
    textos = _fijas(f"{kq}_txt", st.session_state.get(kq), {k: etiqueta(k) for k in opciones})
    stat = (st.pills("¿Qué quieres vigilar?", opciones, key=kq, format_func=textos.get) if hasattr(st, "pills")
            else st.radio("¿Qué quieres vigilar?", opciones, index=None, key=kq, format_func=textos.get, horizontal=True))
    faltan = [_plural(dep, m["stat"]) for m in merc if m not in hay]
    if faltan:
        st.caption("ESPN no publica en este partido: " + ", ".join(faltan) + ".")
    elif not vivo:
        st.caption("Aún no empieza: los números aparecen al empezar. Si la liga no publica alguno de estos datos, el aviso queda esperando.")
    if stat:
        sing = avisos.STATS[dep][stat][1]
        c1, c2 = st.columns(2)
        quien = c1.radio("¿De quién?", [None, 0, 1], key=f"av_q_q_{pid}",
                         format_func=lambda i: "Los dos (total del partido)" if i is None else equipos[i]["nombre"])
        cuando = c2.radio("¿Cuándo te aviso?", ["cada", "hasta", "marca"], key="av_q_c",
                          format_func={"cada": f"Cada {sing}", "hasta": f"Cada {sing} hasta un número", "marca": "Solo al llegar a un número"}.get)
        a, b = valores[stat]
        actual = int((a or 0) + (b or 0) if quien is None else (valores[stat][quien] or 0))
        parte = {"stat": stat, "cada": 1}
        if cuando == "marca":
            n = c2.number_input("Al llegar a", 1, 999, actual + 1, 1, key=f"av_q_n_{pid}_{stat}_{quien}",
                                help="Para una línea «Más de 8.5» pon 9: te aviso en cuanto llegue.")
            parte = {"stat": stat, "marcas": [int(n)]}
        elif cuando == "hasta":
            n = c2.number_input("Hasta llegar a", 1, 999, actual + 3, 1, key=f"av_q_h_{pid}_{stat}_{quien}",
                                help=f"Te aviso cada {sing} y, cuando el total llegue a este número, dejo de avisar.")
            parte = {"stat": stat, "cada": 1, "hasta": int(n)}
        if cuando != "cada" and vivo and n <= actual:
            st.warning(f"Ya van {actual} {_plural(dep, stat)}: elige un número mayor.")
            _picks(p)
            return
        cand = None
        if quien is not None:
            eq = equipos[quien]
            cand = {"tipo": "equipo", "id": eq["id"], "nombre": eq["nombre"], "dep": dep, "eid": eq["id"], "eids": [eq["id"]], "equipo": "", "foto": eq["logo"]}
        r, motivo = avisos.armar(f"{_plural(dep, stat)} " + ("del partido" if cand is None else f"de {cand['nombre']}"), parte, cand, p,
                                 "" if cand else "partido")
        if r:
            st.markdown(_tarjeta(r), unsafe_allow_html=True)
            if avisos.repetido(r):
                st.info("Ya tienes este aviso: está en «Tus avisos», abajo.", icon="✅")
            else:
                st.button("Crear aviso", type="primary", key="av_q_crear", on_click=_crear, args=([r], (kq,)))
        else:
            st.warning(motivo)
    _picks(p)


_FIN_PICK = {True: ("falta 1", "cumplido"), False: ("al límite", "perdido")}


def _picks(p):
    """Los picks del análisis de Fútbol → Próximos de este partido, con un botón que crea un aviso para cada uno."""
    picks = avisos.picks_guardados(p)
    if not picks:
        if p["dep"] == "f":
            st.caption("🎯 Este partido no tiene picks guardados del análisis (salen al verlo en Fútbol → Próximos).")
        return
    reglas, filas = [], []
    for pk in picks:
        r, _m = avisos.regla_pick(pk, p)
        if not r:
            continue
        cerca, fin = _FIN_PICK[pk["mas"]]
        marcas = r["marcas"]
        cuando = f"con {marcas[0]} ({fin})" if len(marcas) == 1 else f"con {marcas[0]} ({cerca}) y con {marcas[1]} ({fin})"
        ya = avisos.repetido(r)
        if not ya:
            reglas.append(r)
        filas.append(f'<div class="av-pk"><b>{e(avisos.describir(r, corto=True))}</b><span>{"✅ ya lo vigilas" if ya else f"te aviso {cuando}"}</span></div>')
    if not filas:
        return
    with st.container(border=True, key="av_q_picks"):
        st.markdown("**🎯 Picks del análisis de este partido**")
        st.markdown("".join(filas), unsafe_allow_html=True)
        if reglas:
            st.button("Vigilar este pick" if len(reglas) == 1 else f"Vigilar estos {len(reglas)} picks", type="primary", key="av_q_vig",
                      on_click=_crear, args=(reglas,))


# ---------------------------------------------------------------- crear: escribiendo
def _escribir():
    texto = st.text_input("¿De qué quieres que te avise?", key="av_texto", max_chars=120, placeholder="córners totales · Courtois lleva 2 atajadas")
    if not texto.strip():
        st.caption(_EJEMPLOS)
        return
    ent = avisos.entender(texto)
    if ent["error"]:
        st.warning(ent["error"])
        return
    cand = partido = None
    try:
        if ent["sujeto"]:
            cands = avisos.buscar(ent["sujeto"])
            if not cands:
                st.warning(f"No encontré a «{ent['sujeto']}» en ESPN. Revisa cómo se escribe, usa el nombre completo o elige el partido en «⚡ Con un toque».")
                return
            if len(cands) > 1:
                cand = st.selectbox("¿A quién te refieres?", cands, key=f"av_c_{ent['sujeto']}", format_func=_opcion)
            cand = avisos.completar(cand or cands[0])
        else:
            deps = [d for d in avisos.STATS if any(p["stat"] in avisos.STATS[d] or p["stat"] in avisos.MOMENTOS for p in ent["partes"])]
            por = {p["id"]: p for p in sorted((p for d in deps for p in avisos.tablero(d) if p["estado"] != "post"),
                                              key=lambda p: (p["estado"] != "in", p["inicio"]))}
            nombres = _fijas("av_p_txt", st.session_state.get("av_p"), {i: _hora_partido(p) for i, p in por.items()})
            partido = por.get(st.selectbox("¿En qué partido?", list(por), index=None, key="av_p", format_func=nombres.get,
                                           placeholder="Elige un partido de hoy" if por else "No quedan partidos hoy"))
            if not partido:
                st.caption("También puedes nombrar al jugador o al equipo en la frase.")
                return
    except Exception:  # noqa: BLE001
        st.warning("ESPN no respondió. Prueba otra vez en unos segundos.")
        return
    reglas = []
    for parte in ent["partes"]:
        r, motivo = avisos.armar(texto, parte, cand, partido, ent["rol"])
        if r:
            reglas.append(r)
            st.markdown(_tarjeta(r), unsafe_allow_html=True)
        else:
            st.warning(motivo)
    if reglas:
        st.button("Crear aviso" if len(reglas) == 1 else f"Crear {len(reglas)} avisos", type="primary", key="av_crear", on_click=_crear, args=(reglas,))


@st.fragment
def _componer():
    ss = st.session_state
    msg = ss.pop("av_msg", None)
    if msg:
        ss["av_ver"] = (msg, ss.pop("av_mal", False))
        st.rerun()                        # la lista de abajo también cambia
    with st.container(border=True):
        ver = ss.pop("av_ver", None)
        if ver:
            (st.warning if ver[1] else st.success)(ver[0])
        rapido, escrito = st.tabs(["⚡ Con un toque", "✍️ Escribiéndolo"])
        with rapido:
            _rapido()
        with escrito:
            _escribir()


# ---------------------------------------------------------------- la lista, por partido
def _cabecera(p) -> str:
    """El partido una sola vez, arriba de sus avisos: escudos, marcador (o «vs») y el minuto o la hora."""
    a, b = p["equipos"]

    def esc(x):
        u = _url(x.get("logo"))
        return f'<span class="esc" style="background-image:url({e(u, quote=True)})"></span>' if u else ""
    if p["estado"] == "in":
        cls, cuando = "vivo", p.get("minuto") or "En vivo"
        medio = "–" if a["marcador"] is None or b["marcador"] is None else f"{a['marcador']:.0f} – {b['marcador']:.0f}"
    else:
        cls, cuando, medio = "hoy", f"Hoy {avisos.hora(p['inicio'])}", "vs"
    return (f'<div class="av-pa">{esc(a)}<b>{e(a["nombre"])}</b><strong>{medio}</strong><b>{e(b["nombre"])}</b>{esc(b)}'
            f'<span class="ya {cls}"><i></i>{e(cuando)}</span></div>')


def _estado(r, p) -> tuple:
    """(estado, texto) corto de un aviso dentro de la caja de su partido (el partido ya está arriba)."""
    if r.get("terminado"):
        return "fin", "Terminado"
    if not r["activa"]:
        return "pausa", "En pausa"
    if not p:
        return "espera", "Se activa solo cuando juegue" if r["eids"] else "Partido terminado"
    if p["estado"] == "pre":
        return "hoy", "Listo para cuando empiece"
    return "vivo", avisos.cuenta(r, p) or "Vigilando"


def _borrar_varios(ids):
    for rid in ids:
        avisos.borrar(rid)


def _fila(r, p):
    with st.container(key=f"av_r_{r['id']}"):
        c1, c2, c3 = st.columns([8, 1, 1], vertical_alignment="center")
        c1.markdown(_tarjeta(r, *_estado(r, p), corto=bool(p)), unsafe_allow_html=True)
        if not r.get("terminado"):
            k = f"av_on_{r['id']}_{int(r['activa'])}"     # con el estado en la clave: si se pausa desde el aviso en pantalla, se ve aquí
            c2.toggle("Activo", r["activa"], key=k, label_visibility="collapsed", help="Activo o en pausa",
                      on_change=lambda rid=r["id"], k=k: avisos.cambiar(rid, st.session_state[k]))
        c3.button("", icon=":material/delete:", help="Borrar este aviso", key=f"av_x_{r['id']}", on_click=avisos.borrar, args=(r["id"],))


@st.fragment(run_every=20)
def _lista():
    reglas = avisos.datos()["reglas"]
    st.subheader("Tus avisos")
    if not reglas:
        st.caption("Aún no tienes avisos. Elige un partido arriba o escribe el primero.")
    grupos = {}                           # partido -> (partido, avisos); sin partido hoy: «espera»; de un partido que ya terminó: «fin»
    for r in reglas:
        p = None if r.get("terminado") else avisos.partido_de(r)
        k = p["id"] if p else "fin" if r.get("terminado") or r.get("evento") else "espera"
        grupos.setdefault(k, [p, []])[1].append(r)
    orden = sorted(grupos.items(), key=lambda kv: (kv[0] == "fin", kv[0] == "espera", kv[1][0] is not None and kv[1][0]["estado"] != "in",
                                                  kv[1][0]["inicio"] if kv[1][0] else 0))
    for k, (p, rs) in orden:
        with st.container(border=True, key=f"av_g_{k}"):
            if p:
                st.markdown(_cabecera(p), unsafe_allow_html=True)
            elif k == "espera":
                st.markdown('<div class="av-pa"><span class="solo">Sin partido ahora</span><small>Siguen a un equipo o a un jugador: se activan solos '
                            'cuando vuelva a jugar.</small></div>', unsafe_allow_html=True)
            else:
                c1, c2 = st.columns([3, 1], vertical_alignment="center")
                c1.markdown('<div class="av-pa"><span class="solo">Terminados</span></div>', unsafe_allow_html=True)
                c2.button("Borrar todos", key="av_x_fin", on_click=_borrar_varios, args=([r["id"] for r in rs],), use_container_width=True,
                          help="Borra los avisos de partidos que ya terminaron")
            for r in sorted(rs, key=lambda r: (not r["activa"], -r["creada"])):
                _fila(r, p)
    ultimos = avisos.datos()["ultimos"]
    if ultimos:
        st.subheader("Lo último que te avisé")
        st.markdown("".join(f'<div class="av-ult"><time>{avisos.hora(a["ts"])}</time><div><b>{e(a["titulo"])}</b><span>{e(a["texto"])}</span></div></div>'
                            for a in ultimos[:12]), unsafe_allow_html=True)


def _probar():
    st.session_state["av_prueba"] = avisos.probar_celular()


_FORMAS = {"sonido": "🔔 Solo un sonido", "voz": "🗣️ Sonido y una voz que te lo cuenta"}


def _ejemplo() -> dict:
    """Un aviso como los de verdad, para oír cómo suena (con la voz, si la elegiste)."""
    def eq(abrev, nombre, p, fav=False):
        return {"abrev": abrev, "nombre": nombre, "url": f"https://a.espncdn.com/i/teamlogos/nba/500/{abrev.lower()}.png", "color": "", "fav": fav, "p": p}
    return {"id": f"ejemplo:{int(time.time() * 1000)}", "ts": time.time(), "tipo": "aviso", "emoji": "🎯", "titulo": "🎯 Stephen Curry lleva 3 triples",
            "texto": "Warriors 56-50 Lakers · 3.er cuarto, 5:32", "v": 2, "kicker": "Stephen Curry", "titulo2": "3 triples",
            "equipos": [eq("GS", "Warriors", 56, True), eq("LAL", "Lakers", 50)], "reloj": "3.er cuarto, 5:32",
            "lineas": ["Es un ejemplo: así te llegará cada aviso."], "sonido": "alerta", "decir": "Stephen Curry, 3 triples"}


@st.fragment
def _como_suena():
    d = avisos.datos()
    st.subheader("Cómo suena cada aviso")
    with st.container(border=True):
        forma = st.radio("Cuando llega un aviso con ScoreLine abierta", list(_FORMAS), index=1 if d.get("voz") else 0, horizontal=True,
                         key="av_voz", format_func=_FORMAS.get, on_change=lambda: avisos.usar_voz(st.session_state["av_voz"] == "voz"))
        if forma == "voz":
            st.caption("Después del sonido, una voz en español dice el jugador y lo que lleva, por ejemplo: «Stephen Curry, 3 triples». "
                       "Solo lee los avisos de esta sección: las demás alertas de ScoreLine (lesiones, líneas, reglas…) suenan sin voz. "
                       "Usa las voces de tu navegador o de tu celular, y se oye aunque estés en otra pestaña. Con ScoreLine abierta en "
                       "varias pestañas, suena una sola vez.")
        if st.button("Probar cómo suena", key="av_oir"):
            alertas._enviar([_ejemplo()])
        st.caption("El botón 🔊 del panel flotante silencia el sonido y la voz. En el celular, ntfy suena con el tono del teléfono pero no lee "
                   "el aviso: la voz solo se oye con ScoreLine abierta.")


@st.fragment
def _celular():
    d = avisos.datos()
    st.subheader("En tu celular")
    with st.container(border=True):
        si = st.toggle("Recibir los avisos en el celular, aunque ScoreLine esté cerrada", d["celular"], key="av_cel",
                       on_change=lambda: avisos.usar_celular(st.session_state["av_cel"]))
        if not si:
            return
        st.markdown("1. Instala la app gratuita **ntfy**: [Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy) o "
                    "[iPhone](https://apps.apple.com/us/app/ntfy/id1625396347). No hace falta crear una cuenta.\n"
                    "2. En la app toca **+** y pega este canal:")
        st.code(d["canal"], language=None)
        st.button("Enviar un aviso de prueba", key="av_probar", on_click=_probar)
        res = st.session_state.pop("av_prueba", None)
        if res == "":
            st.success("Enviado. Debería sonar en tu celular en unos segundos.")
        elif res or avisos.envio["error"]:
            st.warning(f"No llegó: {res or avisos.envio['error']}.")
        st.caption("Cuando termina el último partido de fútbol del día, también te llega qué líneas van en racha y cuáles aciertan más.")
        st.caption("Entra a ScoreLine al menos una vez al día: si pasa 12 horas sin visitas, Streamlit la duerme y deja de vigilar los partidos.")


def render():
    st.markdown(_CSS, unsafe_allow_html=True)
    st.title("Avisos en vivo")
    st.caption("Elige un partido de fútbol o de la NBA y toca lo que quieres vigilar, o escríbelo: te aviso en cuanto pase.")
    _componer()
    _lista()
    _como_suena()
    _celular()
