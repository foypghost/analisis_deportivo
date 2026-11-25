"""Página de Inicio: resumen del día, accesos rápidos y estado de las conexiones."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import streamlit as st

import diagnostico
import football
import marca
import nba
import nba_panel
from common import _session
from secciones import FUTBOL, NBA, VIVO


def _ir(seccion_destino):
    """Cambia de sección desde un botón (se ejecuta antes de redibujar, por eso puede tocar el radio del menú)."""
    st.session_state[marca.CLAVE_SECCION] = seccion_destino


# Ligas de fútbol que se cuentan en el resumen de hoy.
LIGAS_RESUMEN = ("chi.1", "arg.1", "eng.1", "esp.1", "uefa.champions")


def _descargar_json(url):
    """Descarga un JSON; devuelve None si falla (el resumen debe seguir funcionando igual)."""
    try:
        r = _session.get(url, timeout=6)
        r.raise_for_status()
        return r.json()
    except Exception:  # noqa: BLE001
        return None


def _contar_partidos(datos):
    """Cuenta partidos (en vivo, por jugar, terminados) en una respuesta tipo ESPN. Sirve para NBA y fútbol."""
    vivo = pre = post = 0
    for ev in (datos or {}).get("events", []) or []:
        # Por si algún evento trae los partidos agrupados ("groupings"); normalmente vienen directos.
        comps = ev.get("competitions") or [c for g in ev.get("groupings", []) for c in g.get("competitions", [])]
        for c in comps:
            estado = ((c.get("status") or ev.get("status") or {}).get("type") or {}).get("state")
            if estado == "in":
                vivo += 1
            elif estado == "pre":
                pre += 1
            elif estado == "post":
                post += 1
    return vivo, pre, post


@st.cache_data(ttl=60, show_spinner=False)
def _resumen_dia():
    """Resumen de hoy por deporte: {deporte: {vivo, pre, post, ok, total}}. Se guarda 60 s y baja todo en paralelo."""
    pedidos = ([(NBA, nba.BASE + "/scoreboard")]
               + [(FUTBOL, football.ESPN.format(liga=liga)) for liga in LIGAS_RESUMEN])
    with ThreadPoolExecutor(max_workers=8) as pool:
        respuestas = list(pool.map(lambda p: _descargar_json(p[1]), pedidos))
    resumen = {d: {"vivo": 0, "pre": 0, "post": 0, "ok": 0, "total": 0} for d in (NBA, FUTBOL)}
    for (deporte, _), datos in zip(pedidos, respuestas):
        r = resumen[deporte]
        r["total"] += 1
        if datos is not None:
            r["ok"] += 1
            v, p, f = _contar_partidos(datos)
            r["vivo"] += v
            r["pre"] += p
            r["post"] += f
    return resumen


@st.fragment(run_every=60)
def _panel_hoy():
    """Resumen de hoy; se refresca solo cada minuto sin recargar la página."""
    cab, btn = st.columns([5, 1], vertical_alignment="center")
    cab.markdown('<div class="subtitulo-seccion" style="margin-top:.2rem">Hoy en el deporte</div>', unsafe_allow_html=True)
    if btn.button("🔄 Actualizar", use_container_width=True, key="refrescar_hoy"):
        _resumen_dia.clear()

    # Mientras se descargan los datos se ve un esqueleto animado en vez de una pantalla vacía.
    espacio = st.empty()
    espacio.markdown(_esqueleto_hoy(), unsafe_allow_html=True)
    resumen = _resumen_dia()
    espacio.empty()

    columnas = st.columns(2)
    for col, (clave, (deporte, r)) in zip(columnas, zip(("nba", "futbol"), resumen.items())):
        with col, st.container(border=True, key=f"hoy_{clave}"):
            st.markdown(f"**{deporte}**" + (' &nbsp;<span class="badge-vivo"><span class="punto-vivo"></span>EN VIVO</span>'
                                            if r["vivo"] else ""), unsafe_allow_html=True)
            if r["ok"] == 0:
                st.caption("⚠️ Sin datos: la fuente no respondió. Revisa **Diagnóstico**.")
                continue
            a, b, c = st.columns(3)
            a.metric("En vivo", r["vivo"])
            b.metric("Por jugar", r["pre"])
            c.metric("Terminados", r["post"])
            if r["ok"] < r["total"]:
                st.caption(f"Datos parciales: respondieron {r['ok']} de {r['total']} fuentes.")
    st.caption(f"Actualizado a las {datetime.now():%H:%M:%S} · se renueva cada 60 segundos.")


def _estado_conexiones():
    """Mensaje corto con el resultado de la última prueba de Diagnóstico (si ya se hizo)."""
    diag = st.session_state.get("diag")
    if not diag:
        st.info("🛠️ Aún no has probado las conexiones. Hazlo en **Diagnóstico** para saber si todas las fuentes responden.")
        return
    filas = diag["filas"]
    fallas = sum(1 for f in filas if f["Estado"].startswith("❌"))
    lentas = sum(1 for f in filas if f["Estado"].startswith("🟡"))
    hora = diag["hora"].strftime("%H:%M")
    if fallas:
        st.warning(f"🛠️ Última prueba ({hora}): {fallas} de {len(filas)} fuentes fallan. Mira **Diagnóstico** para ver cuáles.")
    elif lentas:
        st.info(f"🛠️ Última prueba ({hora}): todo responde, pero {lentas} fuente(s) van lentas.")
    else:
        st.success(f"🛠️ Última prueba ({hora}): las {len(filas)} fuentes responden bien.")


def _estadisticas_hero():
    """Fila de cifras del hero; cada número cuenta desde 0 al cargar (solo con CSS)."""
    n_fuentes = sum(len(v) for v in diagnostico.fuentes_de_datos().values())
    n_vistas = sum(len(v) for v in nba_panel.GRUPOS.values())
    datos = [(2, "deportes"), (n_vistas, "herramientas NBA"), (n_fuentes, "fuentes de datos")]
    celdas = "".join(f'<div><span class="contador" style="--num:{n}"></span><small>{t}</small></div>' for n, t in datos)
    return f'<div class="hero-stats">{celdas}</div>'


def _esqueleto_hoy():
    """Tres tarjetas grises animadas que se ven mientras llegan los datos del día."""
    return '<div class="esqueletos">' + '<div class="esqueleto"></div>' * 3 + '</div>'


def pagina_inicio():
    """Pantalla de bienvenida: resumen del día, accesos rápidos y estado de las conexiones."""
    st.markdown(
        '<div class="hero"><span class="hero-tag">Datos reales · Tiempo real</span>'
        '<div class="hero-titulo">Todo el deporte en un solo <b>tablero de análisis</b></div>'
        '<p>NBA y fútbol con marcadores en vivo, comparaciones cara a cara y estadísticas listas para analizar.</p>'
        + _estadisticas_hero() + '<div class="brillo"></div></div>',
        unsafe_allow_html=True)

    _panel_hoy()

    st.markdown('<div class="subtitulo-seccion">Ir a</div>', unsafe_allow_html=True)
    for col, destino in zip(st.columns(3), [VIVO, NBA, FUTBOL]):
        col.button(destino, key=f"ir_{destino}", on_click=_ir, args=(destino,), use_container_width=True)

    _estado_conexiones()
    st.caption("Los datos se guardan temporalmente para que la app sea rápida. "
               "Si algo se ve desactualizado, vacía el almacenamiento desde **Diagnóstico**.")
