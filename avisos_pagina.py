"""Pantalla «🔔 Avisos»: escribes qué quieres saber de un partido y la app te avisa cuando pasa. El motor está en avisos.py."""
import time
from html import escape as e

import streamlit as st

import alertas
import avisos
import football
import football_espn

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
.av-ult { display: flex; gap: .8rem; padding: .6rem 0; border-top: 1px solid var(--pl-linea, #E2E8F0); }
.av-ult:first-child { border-top: 0; }
.av-ult time { flex: none; min-width: 2.9rem; font-size: .82rem; line-height: 1.6; color: #64748B; font-variant-numeric: tabular-nums; }
.av-ult b { display: block; font-size: .94rem; color: var(--pl-ink, #0F172A); } .av-ult span { font-size: .84rem; color: #475569; }
@media (max-width: 640px) {      /* en el celular, el interruptor y el de borrar van en una sola fila, a la derecha del aviso */
  [class*="st-key-av_r_"] [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; gap: .5rem; }
  [class*="st-key-av_r_"] [data-testid="stColumn"] { min-width: 0; width: auto; flex: none; }
  [class*="st-key-av_r_"] [data-testid="stColumn"]:first-child { flex: 1; }
}
@keyframes av-late { 50% { opacity: .35; } }
@media (prefers-reduced-motion: reduce) { .av-est.vivo i { animation: none; } }
</style>"""

_EJEMPLOS = ("**Ejemplos:** «Courtois lleva 1 atajada, 2 atajadas» · «cada remate de Arturo Vidal» · «tarjetas de River» · «Colo Colo remate al arco» · "
             "«un arquero lleva 3 atajadas» · «Curry 20 puntos» · «cuando empiece el partido de la U»")


_LIGAS = {**{cod: n for n, (cod, _tipo) in football_espn.TODAS.items()}, **{cod: n for n, cod in football.LIGAS_VIVO.items()}, "nba": "NBA"}


def _opcion(c) -> str:
    """«Arturo Vidal · Colo Colo», «Monterrey · Liga MX», «Monterrey · femenino»."""
    if c["tipo"] == "jugador":
        return f"{c['nombre']} · {c['equipo']}" if c["equipo"] else c["nombre"]
    liga = c["liga"]
    return f"{c['nombre']} · {_LIGAS.get(liga) or ('femenino' if '.w' in liga else liga.split('.')[0].upper())}"


def _imagen(r) -> str:
    if r["foto"]:
        return f'<span class="av-img{" eq" if "teamlogos" in r["foto"] else ""}" style="background-image:url({e(r["foto"], quote=True)})"></span>'
    emoji = avisos.MOMENTOS[r["stat"]][0] if r["stat"] in avisos.MOMENTOS else avisos.STATS[r["dep"]][r["stat"]][0]
    return f'<span class="av-img av-emo">{emoji}</span>'


def _tarjeta(r) -> str:
    estado, texto = avisos.como_va(r)
    return (f'<div class="av-fila">{_imagen(r)}<div class="av-tx"><b>{e(avisos.describir(r))}</b>'
            f'<div class="av-est {estado}"><i></i><span>{e(texto)}</span></div></div></div>')


def _crear(reglas):
    """Botón «Crear aviso»: guarda y deja el cuadro listo para escribir otro."""
    res = [avisos.crear(r) for r in reglas]
    mal = " ".join(m for ok, m in res if not ok)
    st.session_state["av_msg"] = mal or f"Listo. {'Te avisaré' if len(res) == 1 else f'Creé {len(res)} avisos: te avisaré'} en cuanto pase."
    st.session_state["av_mal"] = bool(mal)
    if any(ok for ok, _m in res):
        st.session_state["av_texto"] = ""


def _hora_partido(p) -> str:
    cuando = f"🔴 {p['minuto']}" if p["estado"] == "in" else avisos.hora(p["inicio"])
    return f"{cuando} · " + " – ".join(x["nombre"] for x in p["equipos"])


@st.fragment
def _componer():
    ss = st.session_state
    msg = ss.pop("av_msg", None)
    if msg:
        ss["av_ver"] = (msg, ss.pop("av_mal", False))
        st.rerun()                        # la lista de abajo también cambia
    with st.container(border=True):
        texto = st.text_input("¿De qué quieres que te avise?", key="av_texto", max_chars=120, placeholder="Courtois lleva 2 atajadas")
        ver = ss.pop("av_ver", None)
        if ver and not texto:
            (st.warning if ver[1] else st.success)(ver[0])
        if not texto.strip():
            st.caption(_EJEMPLOS)
            return
        if ver:
            st.warning(ver[0])
        ent = avisos.entender(texto)
        if ent["error"]:
            st.warning(ent["error"])
            return
        cand = partido = None
        try:
            if ent["sujeto"]:
                cands = avisos.buscar(ent["sujeto"])
                if not cands:
                    st.warning(f"No encontré a «{ent['sujeto']}» en ESPN. Revisa cómo se escribe o usa el nombre completo.")
                    return
                if len(cands) > 1:
                    cand = st.selectbox("¿A quién te refieres?", cands, key=f"av_c_{ent['sujeto']}", format_func=_opcion)
                cand = avisos.completar(cand or cands[0])
            else:
                deps = [d for d in avisos.STATS if any(p["stat"] in avisos.STATS[d] or p["stat"] in avisos.MOMENTOS for p in ent["partes"])]
                juegos = [p for d in deps for p in avisos.tablero(d) if p["estado"] != "post"]
                partido = st.selectbox("¿En qué partido?", sorted(juegos, key=lambda p: (p["estado"] != "in", p["inicio"])), index=None, key="av_p",
                                       format_func=_hora_partido, placeholder="Elige un partido de hoy" if juegos else "No quedan partidos hoy")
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


@st.fragment(run_every=20)
def _lista():
    reglas = avisos.datos()["reglas"]
    st.subheader("Tus avisos")
    if not reglas:
        st.caption("Aún no tienes avisos. Escribe el primero arriba.")
    orden = {"vivo": 0, "hoy": 1, "espera": 2, "pausa": 3, "fin": 4}
    for r in sorted(reglas, key=lambda r: (orden[avisos.como_va(r)[0]], -r["creada"])):
        with st.container(border=True, key=f"av_r_{r['id']}"):
            c1, c2, c3 = st.columns([8, 1, 1], vertical_alignment="center")
            c1.markdown(_tarjeta(r), unsafe_allow_html=True)
            if not r.get("terminado"):
                k = f"av_on_{r['id']}"
                c2.toggle("Activo", r["activa"], key=k, label_visibility="collapsed", help="Activo o en pausa", on_change=lambda rid=r["id"], k=k: avisos.cambiar(rid, st.session_state[k]))
            c3.button("", icon=":material/delete:", help="Borrar este aviso", key=f"av_x_{r['id']}", on_click=avisos.borrar, args=(r["id"],))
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
    st.caption("Escribe qué quieres saber de un partido de fútbol o de la NBA y te aviso en cuanto pase.")
    _componer()
    _lista()
    _como_suena()
    _celular()
