"""Análisis deportivo: NBA, fútbol y tenis con datos reales y marcadores en vivo.

Cómo ejecutarlo:  streamlit run app.py

Este archivo solo arma el menú y enruta a cada página:
  efectos.py     colores por deporte y animaciones
  secciones.py   nombres y descripciones del menú          inicio.py        página de Inicio
  nba_panel.py   sección NBA (grupos y vistas)             diagnostico.py   prueba de las fuentes de datos
  football.py    sección de fútbol                         diseno.py        estilos globales
  tenis_proximos.py  sección de tenis (líneas de jugadores y próximos partidos)
  banner_vs.py   banners VS para redes             fondos.py      fondos verticales (NBA, tenis, fútbol, hockey)
  pulido.py      identidad visual (navegación en tres niveles)
  portada.py     portada personalizada (favoritos)         alertas.py    avisos de favoritos
  favoritos.py / favoritos_datos.py   favoritos globales y sus datos
  movimiento.py  animaciones, interacciones, sonidos y celebración de goles
  rueda.py       clic con la ruedita en el menú, las pestañas y las ligas: abre en pestaña nueva
  avisos.py / avisos_pagina.py   avisos escritos por ti («Courtois lleva 2 atajadas»), también al celular
  turbo.py / memoria.py   descargas guardadas en disco · memoria bajo el límite de Streamlit Cloud
  conexion.py    que la página se reconecte sola al volver al navegador del celular
"""
import streamlit as st

import memoria  # noqa: F401  (que la app no pase del límite de memoria de Streamlit Cloud; antes que los demás módulos)
import turbo  # noqa: F401  (guarda en disco lo descargado; debe ir antes que los demás módulos)

# set_page_config debe ser lo PRIMERO que Streamlit ejecuta, por eso va antes de importar los módulos.
st.set_page_config(page_title="ScoreLine", page_icon="⚡", layout="wide")

import alertas  # noqa: E402
import avisos_pagina  # noqa: E402
import banner_vs  # noqa: E402
import conexion  # noqa: E402
import diagnostico  # noqa: E402
import diseno  # noqa: E402
import efectos  # noqa: E402
import estilos  # noqa: E402
import fondos  # noqa: E402
import iconos  # noqa: E402
import football  # noqa: E402
import football_proximos  # noqa: E402
import inicio  # noqa: E402
import marca  # noqa: E402
import movimiento  # noqa: E402
import nba  # noqa: E402
import nba_hoy  # noqa: E402
import nba_panel  # noqa: E402
import portada  # noqa: E402
import pulido  # noqa: E402
import rueda  # noqa: E402
import tenis_proximos  # noqa: E402
from secciones import DESCRIPCIONES, DIAGNOSTICO, FUTBOL, INICIO, NBA, VIVO  # noqa: E402

diseno.instalar_estilo_tablas()

# Sección de Tenis: se agrega aquí, justo después de Fútbol, sin tocar secciones.py.
TENIS = "🎾 Tenis"
AVISOS = "🔔 Avisos"
BANNERS = "🎬 Banners"
FONDOS = "🖼️ Fondos"
SECCIONES = {}
for _nombre, _desc in DESCRIPCIONES.items():
    SECCIONES[_nombre] = _desc
    if _nombre == FUTBOL:
        SECCIONES[TENIS] = "ATP y WTA: próximos partidos con pronóstico y picks, y líneas de jugadores."
        SECCIONES[AVISOS] = "Escribe de qué quieres que te avise durante un partido: atajadas, remates, tarjetas, goles, puntos…"
        SECCIONES[BANNERS] = "Genera banners VS de NBA, fútbol y tenis con logos y fotos oficiales para TikTok, Reels e Instagram."
        SECCIONES[FONDOS] = "Fondos verticales 736 × 1298 de NBA, tenis, fútbol y hockey con los colores de los equipos."


def pagina_inicio():
    """Inicio: primero la portada personalizada (favoritos) y debajo la página de siempre."""
    portada.render()
    inicio.pagina_inicio()


def pagina_vivo():
    """Marcadores en vivo de un deporte, con actualización automática."""
    st.markdown('<span class="badge-vivo"><span class="punto-vivo"></span>EN VIVO</span>', unsafe_allow_html=True)
    st.title("Centro en vivo")

    # Controles de actualización (en el menú lateral para no ocupar espacio en la página).
    st.sidebar.markdown("**Actualización**")
    auto = st.sidebar.toggle("Actualizar automáticamente", True,
                             help="Si lo apagas, los marcadores solo cambian cuando recargas la página.")
    segundos = st.sidebar.slider("Cada (segundos)", 10, 120, 30, step=5, disabled=not auto,
                                 help="Cada cuánto tiempo se vuelven a pedir los marcadores.")

    deporte = st.radio("Deporte", [NBA, FUTBOL], horizontal=True, label_visibility="collapsed", key="vivo_deporte")

    # Cada deporte tiene su propio panel en vivo, definido en su módulo.
    paneles = {NBA: nba.live_panel, FUTBOL: football.live_panel}
    panel = paneles[deporte]

    if auto:
        st.caption(f"🔄 Se actualiza solo cada {segundos} segundos.")
    else:
        st.caption("⏸️ Actualización automática apagada.")

    # st.fragment vuelve a ejecutar solo el panel, sin recargar toda la página ni perder los controles.
    st.fragment(panel, run_every=segundos if auto else None)()


# ---------------------------------------------------------------------------
# MENÚ LATERAL Y NAVEGACIÓN
# ---------------------------------------------------------------------------
marca.sidebar()   # logo y nombre «ScoreLine» (degradado) en el menú lateral
# Menú propio de ScoreLine: bajo NBA y Fútbol cuelgan sus subsecciones (antes eran selectores dentro de la página).
SUBMENUS = {NBA: ("sl_nba", nba_panel.VISTAS_MENU), FUTBOL: ("sl_f", football.GRUPOS_MENU),
            TENIS: ("sl_t", tenis_proximos.VISTAS_MENU)}
SALTOS = {"nba_ir_a_lineas": ("sl_nba", nba_panel.G_EQUIPOS, nba_panel.LINEAS),
          "f_ir_a_lineas": ("sl_f", football.G_EQUIPOS, football.LINEAS),
          "tn_ir_a_lineas": ("sl_t", tenis_proximos.GRUPO, tenis_proximos.LINEAS)}
# Pestañas dentro de una página: {sección: (vista que las tiene, clave del radio, opciones)}
PESTANAS = {VIVO: (None, "vivo_deporte", [NBA, FUTBOL]),
            NBA: (nba_panel.PROXIMOS, "nba_prox_dia", nba_hoy.DIAS),
            FUTBOL: (football.PROXIMOS, "fut_prox_dia", football_proximos.DIAS),
            TENIS: (tenis_proximos.PROXIMOS, "tn_prox_dia", tenis_proximos.DIAS)}
seccion = marca.navegacion(SECCIONES, SUBMENUS, SALTOS, PESTANAS)
rueda.activar(SECCIONES, SUBMENUS, PESTANAS)   # clic con la ruedita: abre lo apretado en una pestaña nueva
conexion.activar()   # al volver al navegador del celular: reconecta sola, sin quedarse en «Connection error»
st.sidebar.caption(SECCIONES[seccion])
st.sidebar.divider()
alertas.panel()   # alertas de favoritos: se vigilan cada 60 s en todas las secciones

# Tenis usa los colores de Fútbol (verde), porque diseno.py y efectos.py solo conocen las secciones de secciones.py.
estilo = {TENIS: FUTBOL, BANNERS: NBA, FONDOS: NBA, AVISOS: INICIO}.get(seccion, seccion)
diseno.aplicar_estilos(list(DESCRIPCIONES).index(estilo))
estilos.cargar("deporte")  # capa global «app deportiva» (css/deporte.css o la copia incluida en estilos.py)
efectos.aplicar(estilo)  # colores por deporte + animaciones
pulido.aplicar(estilo)   # identidad visual sobria y unificada (no toca las tablas)
movimiento.aplicar(estilo, list(SECCIONES).index(seccion))  # animaciones, interacciones y sonido
marca.estilo()  # panel lateral ScoreLine (va al último para ganar a las capas anteriores)
iconos.aplicar()  # los emojis de la página se ven como íconos de línea (el texto de Python no cambia)

# Cada sección apunta a la función que la dibuja.
PAGINAS = {
    INICIO: pagina_inicio,
    VIVO: pagina_vivo,
    NBA: nba_panel.render,
    FUTBOL: football.render,
    TENIS: tenis_proximos.render,
    AVISOS: avisos_pagina.render,
    BANNERS: banner_vs.pagina,
    FONDOS: fondos.pagina,
    DIAGNOSTICO: diagnostico.pagina_diagnostico,
}
PAGINAS[seccion]()
