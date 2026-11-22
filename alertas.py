"""Alertas de tus favoritos: partido por empezar, cambio de estado de lesión y movimiento de línea.

Uso (en app.py, dentro del menú lateral):
    alertas.panel()

Cómo funciona
  · Un fragmento revisa los favoritos cada 60 s en TODAS las secciones (no hace falta estar en Inicio).
  · Qué cuenta como favorito: tus equipos, y los jugadores (y sus equipos para los avisos de partido y de línea).
  · Los avisos nuevos viajan al navegador, donde movimiento.py los muestra como aviso en pantalla + sonido + notificación del
    sistema (si diste permiso). El navegador recuerda cuáles ya mostró, así que nunca se repiten.
  · Lo que ya se «vio» (estado de lesiones, línea de referencia de cada partido) se guarda en alertas_estado.json. La primera
    vez solo se toma como punto de partida: no avisa de lo que ya estaba así.
  · Ajustes en alertas_config.json.
"""
import json
import os
import time

import streamlit as st
import streamlit.components.v1 as components

import favoritos
import favoritos_datos as fd

_CARPETA = os.path.dirname(os.path.abspath(__file__))
ARCHIVO_CONFIG = os.path.join(_CARPETA, "alertas_config.json")
ARCHIVO_ESTADO = os.path.join(_CARPETA, "alertas_estado.json")
CONFIG_BASE = {"partido": True, "lesion": True, "linea": True, "minutos": 30, "umbral": 1.0}
HORIZONTE_LINEA_MIN = 48 * 60          # solo se vigila la línea de partidos que empiezan en las próximas 48 h
MAX_HISTORIAL = 12


# ---------------------------------------------------------------- archivos
def _leer_json(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, type(defecto)) else defecto
    except (OSError, ValueError):
        return defecto


def _escribir_json(ruta, datos):
    try:
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
    except OSError:
        pass


def cargar_config() -> dict:
    cfg = {**CONFIG_BASE, **_leer_json(ARCHIVO_CONFIG, {})}
    cfg["minutos"] = int(min(180, max(5, cfg["minutos"])))
    cfg["umbral"] = float(min(10.0, max(0.5, cfg["umbral"])))
    return cfg


# ---------------------------------------------------------------- lógica (funciones puras: fáciles de probar)
def alerta(tipo, emoji, titulo, texto, ident) -> dict:
    return {"id": ident, "tipo": tipo, "emoji": emoji, "titulo": titulo, "texto": texto}


def cambio_lesion(prev, actual):
    """Texto del cambio de estado, o None si no hay cambio. '' = sin reporte."""
    if prev == actual:
        return None
    a = actual or "sin reporte"
    if not actual:
        return "ya no figura en el reporte de lesiones"
    if not prev:
        return f"ahora figura como {actual}"
    return f"{prev} → {a}"


def movimiento_linea(ref, actual, umbral):
    """Texto si la línea se movió >= umbral respecto de la de referencia (handicap del local o total); si no, None.
    `ref` y `actual` son dicts {spread, total}."""
    partes = []
    for clave, etiqueta in (("spread", "Handicap local"), ("total", "Total")):
        a, b = ref.get(clave), actual.get(clave)
        if a is not None and b is not None and abs(b - a) >= umbral:
            partes.append(f"{etiqueta} {a:+g} → {b:+g}" if clave == "spread" else f"{etiqueta} {a:g} → {b:g}")
    return " · ".join(partes) or None


def _objetivos():
    """Equipos a vigilar: favoritos directos + el equipo de cada jugador favorito. {id_equipo: [quién lo pidió]}."""
    mapa = fd.mapa_equipos()
    out = {}
    for tid in favoritos.equipos():
        if tid in mapa:
            out.setdefault(tid, []).append(mapa[tid]["nombre"])
    info = fd.jugadores_info()
    for pid in favoritos.jugadores():
        eq = fd.equipo_de_jugador(pid)
        if eq:
            out.setdefault(eq["id"], []).append(info.get(pid, {}).get("nombre", f"Jugador {pid}"))
    return out


def revisar(cfg, ahora=None) -> list[dict]:
    """Calcula los avisos NUEVOS y actualiza el estado en disco. No toca la interfaz."""
    ahora = ahora or int(time.time())
    estado = _leer_json(ARCHIVO_ESTADO, {})
    est_les, est_lin = estado.get("lesiones", {}), estado.get("lineas", {})
    avisos, mapa = [], fd.mapa_equipos()
    objetivos = _objetivos()
    fd.precargar(list(objetivos), favoritos.jugadores())   # pide todo a la vez; el resto sale de la caché

    # --- partido por empezar y movimiento de línea (por equipo; un partido entre dos favoritos avisa una sola vez)
    vistos_evento = set()
    for tid, quienes in objetivos.items():
        prox = fd.calendario_seguro(tid).get("proximo")
        if not prox or prox["evento"] in vistos_evento:
            continue
        vistos_evento.add(prox["evento"])
        _, mins = fd.cuando(prox["fecha"])
        if mins is None:
            continue
        eq = mapa.get(tid, {})
        local, visita = (eq.get("abrev", "?"), prox["rival"]) if prox["local"] else (prox["rival"], eq.get("abrev", "?"))
        duelo = f"{visita} @ {local}"
        lin = fd.linea(prox["evento"], prox["fecha"]) if -5 <= mins <= HORIZONTE_LINEA_MIN else None

        if cfg["partido"] and prox.get("estado") == "pre" and 0 <= mins <= cfg["minutos"]:
            extra = ""
            if lin:
                extra = " · " + " · ".join(x for x in (str(lin["txt"]) if lin.get("txt") else "",
                                                       f'total {lin["total"]:g}' if lin.get("total") is not None else "") if x)
            avisos.append(alerta("partido", "🏀", "Tu favorito juega pronto",
                                 f'{duelo} {fd.cuenta_regresiva(mins)} ({", ".join(dict.fromkeys(quienes))}){extra}',
                                 f'ini:{prox["evento"]}'))

        if cfg["linea"] and lin and prox.get("estado") == "pre":
            actual = {"spread": lin.get("spread_local"), "total": lin.get("total")}
            ref = est_lin.get(prox["evento"])
            if ref is None:
                est_lin[prox["evento"]] = actual                       # punto de partida: no avisa
            else:
                texto = movimiento_linea(ref, actual, cfg["umbral"])
                if texto:
                    avisos.append(alerta("linea", "📈", "Se movió la línea", f"{duelo}: {texto}", f'lin:{prox["evento"]}:{ahora}'))
                    est_lin[prox["evento"]] = actual                   # nueva referencia: el siguiente aviso mide desde aquí

    # --- lesiones de jugadores favoritos
    if cfg["lesion"] and favoritos.jugadores():
        les = fd.lesiones()
        if les is not None:                                            # None = no se pudo leer: no se compara (evita falsos «ya no figura»)
            info = fd.jugadores_info()
            for pid in favoritos.jugadores():
                actual = (les.get(pid) or {}).get("estado", "")
                if pid not in est_les:
                    est_les[pid] = actual                              # punto de partida
                    continue
                texto = cambio_lesion(est_les[pid], actual)
                if texto:
                    nombre = info.get(pid, {}).get("nombre", f"Jugador {pid}")
                    x = les.get(pid) or {}
                    det = " · ".join(v for v in (x.get("lesion"), f'regreso est. {x["regreso"]}' if x.get("regreso") else "") if v)
                    avisos.append(alerta("lesion", "🩹", "Cambió el estado de lesión", f'{nombre}: {texto}' + (f" ({det})" if det else ""),
                                         f"les:{pid}:{ahora}"))
                    est_les[pid] = actual

    # limpiar referencias de partidos que ya pasaron (el diccionario no crece sin límite)
    if len(est_lin) > 80:
        est_lin = dict(list(est_lin.items())[-60:])
    _escribir_json(ARCHIVO_ESTADO, {"lesiones": est_les, "lineas": est_lin})
    return avisos


# ---------------------------------------------------------------- entrega al navegador
def _enviar(avisos):
    """Pasa los avisos a movimiento.py (ya instalado en la página). Reintenta unos segundos si aún no está listo."""
    if not avisos:
        return
    carga = json.dumps(avisos, ensure_ascii=True).replace("</", "<\\/")
    components.html(
        "<script>(function(){var A=" + carga + ",n=0;(function t(){var p=window.parent&&window.parent.__pl;"
        "if(p&&p.alertas){p.alertas(A);return}if(n++<25)setTimeout(t,400)})()})()</script>", height=0)


_BOTON_NOTIF = """
<style>body{margin:0;font-family:Inter,system-ui,sans-serif}
button{width:100%;padding:.5rem .7rem;border-radius:10px;border:1px solid #D9DFEA;background:#fff;color:#0F172A;font-weight:600;font-size:.85rem;cursor:pointer}
button:hover{border-color:#4F46E5;color:#3730A3}</style>
<button id="b" type="button">🔔 Activar avisos del navegador</button>
<script>
(function(){var P=window.parent,b=document.getElementById('b');
function pintar(){var N=P&&P.Notification;
  if(!N){b.textContent='🔕 Este navegador no admite notificaciones';b.disabled=true;return}
  if(N.permission==='granted'){b.textContent='✅ Avisos del navegador activados';}
  else if(N.permission==='denied'){b.textContent='🚫 Bloqueados: actívalos en el candado de la barra de direcciones';b.disabled=true;}
  else{b.textContent='🔔 Activar avisos del navegador';}}
b.onclick=function(){var N=P.Notification;if(!N)return;
  (N.requestPermission()||Promise.resolve()).then(function(){pintar();
    if(N.permission==='granted'&&P.__pl&&P.__pl.alertas){P.__pl.alertas([{id:'prueba:'+Date.now(),emoji:'🔔',titulo:'Avisos activados',texto:'Así te llegarán las alertas de tus favoritos.',tipo:'prueba'}])}});};
pintar();})();
</script>
"""


def _guardar_config():
    cfg = {"partido": st.session_state.get("al_partido", True), "lesion": st.session_state.get("al_lesion", True),
           "linea": st.session_state.get("al_linea", True), "minutos": int(st.session_state.get("al_minutos", 30)),
           "umbral": float(st.session_state.get("al_umbral", 1.0))}
    _escribir_json(ARCHIVO_CONFIG, cfg)


def _probar():
    st.session_state["al_prueba"] = True


@st.fragment(run_every=60)
def _vigilar():
    cfg = cargar_config()
    hist = st.session_state.setdefault("al_hist", [])
    nuevos = []
    if st.session_state.pop("al_prueba", False):
        nuevos.append(alerta("prueba", "🔔", "Aviso de prueba", "Así se verá y sonará una alerta de tus favoritos.", f"prueba:{int(time.time() * 1000)}"))
    # La primera pasada de la sesión no revisa: así no frena el arranque de la página. Revisa desde el minuto siguiente.
    primera = not st.session_state.get("al_listo")
    st.session_state["al_listo"] = True
    if (cfg["partido"] or cfg["lesion"] or cfg["linea"]) and favoritos.hay_favoritos() and not primera:
        try:
            nuevos += revisar(cfg)
        except Exception:  # noqa: BLE001 - una falla de red no debe romper el menú
            pass
    if nuevos:
        _enviar(nuevos)
        hora = time.strftime("%H:%M")
        hist[:0] = [{**a, "hora": hora} for a in nuevos]
        del hist[MAX_HISTORIAL:]
    if hist:
        st.caption("Últimos avisos")
        for a in hist[:6]:
            st.markdown(f'<div style="font-size:.8rem;line-height:1.35;margin:.15rem 0">{a["emoji"]} <b>{a["hora"]}</b> · {_esc(a["texto"])}</div>',
                        unsafe_allow_html=True)
    elif favoritos.hay_favoritos():
        st.caption("Vigilando tus favoritos… aquí aparecerán los avisos.")
    else:
        st.caption("Agrega favoritos en Inicio para recibir avisos.")


def _esc(t):
    from html import escape
    return escape(str(t))


def panel():
    """Panel «🔔 Alertas» del menú lateral + vigilancia en segundo plano (cada 60 s)."""
    cfg = cargar_config()
    with st.sidebar.expander("🔔 Alertas de favoritos"):
        st.toggle("Partido por empezar", cfg["partido"], key="al_partido", on_change=_guardar_config)
        st.slider("Avisar con … min de anticipación", 10, 120, cfg["minutos"], step=5, key="al_minutos",
                  on_change=_guardar_config, disabled=not st.session_state.get("al_partido", cfg["partido"]))
        st.toggle("Cambio de estado de lesión", cfg["lesion"], key="al_lesion", on_change=_guardar_config)
        st.toggle("Movimiento de la línea", cfg["linea"], key="al_linea", on_change=_guardar_config)
        st.slider("Mover la línea al menos …", 0.5, 5.0, float(min(5.0, cfg["umbral"])), step=0.5, key="al_umbral", on_change=_guardar_config,
                  disabled=not st.session_state.get("al_linea", cfg["linea"]), help="Puntos de diferencia en el handicap o en el total.")
        components.html(_BOTON_NOTIF, height=44)
        st.button("Probar un aviso", on_click=_probar, use_container_width=True, key="al_probar")
        st.caption("El sonido se silencia con 🔊 en el panel flotante. Las notificaciones del sistema funcionan en el navegador de escritorio.")
        _vigilar()
