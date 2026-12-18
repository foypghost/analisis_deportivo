"""Marca y panel lateral de ScoreLine (v3, oscuro).

  marca.sidebar()      tarjeta de marca (logo + nombre) y rótulo «Navegación», arriba del menú lateral.
  marca.navegacion()   menú: una fila por sección; las que llevan subsecciones se despliegan en forma de árbol.
  marca.estilo()       estilos del panel; llamarlo DESPUÉS de pulido.aplicar y movimiento.aplicar (gana a esas capas).

Diseño
  · El menú toma el color del deporte activo de `--pl-sport` (lo define pulido.aplicar: naranja en NBA, verde en fútbol,
    rojo en vivo, índigo en el resto). Si esa variable no existe, usa el índigo de siempre.
  · Las flechas y marcas se dibujan con CSS (no con caracteres de texto), así no dependen de la fuente ni de los
    estilos globales de los botones: diseno.py pone un destello ::after con left:0 en TODOS los botones, y eso era
    lo que mandaba la flecha «⌄» al borde izquierdo.
  · La tarjeta de marca es HTML + CSS (texto real, nítido y seleccionable) en vez de un SVG con el texto dentro y un
    «reflejo en suelo» que se veía cortado.
  · Se respeta prefers-reduced-motion.

API estable: sidebar(), estilo(), navegacion(secciones, submenus, saltos) y CLAVE_SECCION no cambian.
"""
import html
import json
import inspect

import streamlit as st
import streamlit.components.v1 as components

# Streamlit nuevo usa width="stretch"; el anterior, use_container_width=True. Se detecta una vez, sin avisos de obsolescencia.
_ANCHO = {"width": "stretch"} if "width" in inspect.signature(st.button).parameters else {"use_container_width": True}

# ---------------------------------------------------------------- marca
_MARCA = (
    '<div class="sl-brand" role="img" aria-label="ScoreLine">'
    '<span class="sl-mark"><svg viewBox="193 418 150 150" aria-hidden="true">'
    '<defs><linearGradient id="sl-sym" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#B7ABFF"/></linearGradient>'
    '<path id="sl-sw" d="M318 425 L242 460 C222 469 216 486 226 494 C232 499 242 497 250 489 C240 488 238 478 250 471 Z"/></defs>'
    '<g fill="url(#sl-sym)"><use href="#sl-sw"/><use href="#sl-sw" transform="rotate(180 268 493)"/><circle cx="268" cy="493" r="13"/></g></svg></span>'
    '<span class="sl-word"><b>ScoreLine</b><small>NBA · FÚTBOL · TENIS</small></span></div>'
    '<div class="sl-sec">Navegación</div>'
)

# Texto de los controles que Streamlit pinta con su color por defecto (oscuro): se aclara en todo el panel, incluido el cuerpo de las alertas.
_TXT_SEL = ('[data-testid="stWidgetLabel"] :is(p, span, label)', '[data-testid="stCheckbox"] :is(p, span, label)', '[data-testid="stToggle"] :is(p, span, label)',
            '[data-testid="stSliderThumbValue"]', '[data-testid="stTickBarMin"]', '[data-testid="stTickBarMax"]',
            '[data-testid="stMarkdown"] [data-testid="stMarkdownContainer"] :is(p, li, strong, em)')
_TXT = ", ".join(f"[data-testid=\"stSidebar\"] {s}" for s in _TXT_SEL)

# Selectores reutilizados (se sustituyen en _CSS): fila de cada sección (botón, o cabecera desplegable si lleva submenú) y botones de subsección.
_OFF = ':is([class*="st-key-navoff_"] button, [class*="st-key-navoffm_"] summary)'          # sección inactiva
_ON = ':is([class*="st-key-navon_"] button, [class*="st-key-navonm_"] summary)'             # sección activa
_SEC = ':is([class*="st-key-navoff_"] button, [class*="st-key-navoffm_"] summary, [class*="st-key-navon_"] button, [class*="st-key-navonm_"] summary)'
_EXP = '[data-testid="stExpander"]:not(.st-key-nav_root *)'                                  # desplegables que no son del menú (alertas)
_SUB = ':is([class*="st-key-suboff_"], [class*="st-key-subon_"])'

_CSS = """<style>
/* ===== ScoreLine · panel lateral v3 · oscuro (va al final: gana a diseno.py, estilos.py, efectos.py y pulido.py) ===== */
[data-testid="stSidebar"] {
  --sl-ac: var(--pl-sport, #4F46E5); --sl-ac-claro: var(--sl-ac);
  --sl-txt: #D3D8FA; --sl-txt2: #A9AFE0; --sl-suave: #8A90C6; --sl-linea: rgba(255,255,255,.12); --sl-riel: rgba(255,255,255,.17);
  --sl-sel: rgba(79,70,229,.26); --sl-anillo: rgba(129,120,255,.5); --sl-glow: rgba(79,70,229,.22); --sl-glow2: rgba(79,70,229,.46); --sl-hover: rgba(255,255,255,.07);
}
@supports (color: color-mix(in srgb, red, blue)) {
  [data-testid="stSidebar"] {
    --sl-sel: color-mix(in srgb, var(--sl-ac) 24%, transparent); --sl-anillo: color-mix(in srgb, var(--sl-ac) 52%, transparent);
    --sl-glow: color-mix(in srgb, var(--sl-ac) 20%, transparent); --sl-glow2: color-mix(in srgb, var(--sl-ac) 46%, transparent);
    --sl-ac-claro: color-mix(in srgb, var(--sl-ac) 66%, #fff);
  }
}

/* ---------- Panel: azul noche con resplandores del color del deporte ---------- */
section[data-testid="stSidebar"], [data-testid="stSidebar"] > div:first-child {
  background: radial-gradient(360px 260px at 100% 0%, var(--sl-glow), transparent 70%), radial-gradient(320px 240px at 0% 100%, var(--sl-glow), transparent 72%),
    linear-gradient(180deg, #14103F 0%, #0E0B33 55%, #080621 100%) !important;
  border-right: 1px solid rgba(255,255,255,.08) !important; box-shadow: 10px 0 36px -20px rgba(8,6,33,.7) !important; backdrop-filter: none !important; }
[data-testid="stSidebar"] ::selection { background: var(--sl-anillo); color: #fff; }

/* Sin hueco arriba: el botón de colapsar flota sobre la esquina de la tarjeta y ya no reserva altura */
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] { position: absolute !important; top: 1.05rem !important; right: 1.1rem !important; z-index: 20 !important;
  height: auto !important; min-height: 0 !important; width: auto !important; padding: 0 !important; margin: 0 !important; background: transparent !important; }
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] button { width: 1.8rem !important; height: 1.8rem !important; min-height: 0 !important; border: 0 !important; border-radius: 9px !important;
  background: rgba(255,255,255,.94) !important; color: #1B1560 !important; box-shadow: 0 2px 8px rgba(5,4,25,.45) !important; transition: transform .15s ease, background .15s ease !important; }
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] button:hover { background: #fff !important; transform: scale(1.06) !important; }
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] :is(svg, button *) { color: #1B1560 !important; fill: currentColor; }

/* Desplazamiento propio: barra fina y desvanecido abajo (se nota que hay más menú) */
[data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding-top: 0 !important; height: 100% !important; max-height: 100vh !important; overflow-x: hidden !important; overflow-y: auto !important;
  overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: rgba(255,255,255,.22) transparent;
  -webkit-mask-image: linear-gradient(#000 calc(100% - 26px), transparent); mask-image: linear-gradient(#000 calc(100% - 26px), transparent); }
[data-testid="stSidebar"] [data-testid="stSidebarContent"]::-webkit-scrollbar { width: 6px; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"]::-webkit-scrollbar-thumb { background: rgba(255,255,255,.2); border-radius: 6px; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"]::-webkit-scrollbar-thumb:hover { background: rgba(255,255,255,.32); }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { height: auto !important; max-height: none !important; overflow: visible !important; padding-top: .8rem !important; padding-bottom: 4.5rem !important; }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > div:first-child, [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"] { padding-top: 0 !important; margin-top: 0 !important; }

/* ---------- Tarjeta de marca ---------- */
@keyframes sl-brillo { 0%, 62% { transform: translateX(-140%) skewX(-18deg); } 100% { transform: translateX(430%) skewX(-18deg); } }
@keyframes sl-baja { from { opacity: 0; transform: translateY(-6px); } to { opacity: 1; transform: none; } }
.sl-brand { position: relative; display: flex; align-items: center; gap: .8rem; margin: 0 0 1.15rem; padding: .8rem 2.8rem .85rem .85rem; border-radius: 18px; overflow: hidden; isolation: isolate;
  background: radial-gradient(170px 96px at 100% 0, var(--sl-glow2), transparent 72%), linear-gradient(135deg, #2B2290 0%, #18125A 56%, #0E0B36 100%);
  box-shadow: 0 14px 30px -16px rgba(0,0,0,.8), inset 0 0 0 1px rgba(255,255,255,.14), inset 0 1px 0 rgba(255,255,255,.12); }
.sl-brand::before { content: ""; position: absolute; left: 16px; right: 16px; bottom: 0; height: 2px; border-radius: 2px; background: linear-gradient(90deg, transparent, var(--sl-ac), transparent); }
.sl-brand::after { content: ""; position: absolute; top: 0; bottom: 0; left: 0; width: 36%; pointer-events: none; z-index: 1;
  background: linear-gradient(100deg, transparent, rgba(255,255,255,.15), transparent); transform: translateX(-140%) skewX(-18deg); animation: sl-brillo 7s ease-in-out 1.2s infinite; }
.sl-mark { flex: none; width: 46px; height: 46px; display: grid; place-items: center; border-radius: 14px;
  background: linear-gradient(145deg, #5547D8, #1B1560); box-shadow: inset 0 0 0 1px rgba(255,255,255,.22), inset 0 1px 0 rgba(255,255,255,.3), 0 6px 14px -6px rgba(0,0,0,.6); }
.sl-mark svg { width: 27px; height: 27px; display: block; }
.sl-word { min-width: 0; }
.sl-word b { display: block; font: 800 italic 1.5rem/1 'Plus Jakarta Sans', 'Inter', 'Segoe UI', Arial, sans-serif; letter-spacing: -.04em;
  background: linear-gradient(90deg, #fff 0%, #D9D0FF 62%, #F7B8FF 100%); -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; }
.sl-word small { display: block; margin-top: .4rem; font: 600 .58rem/1 'Inter', 'Segoe UI', Arial, sans-serif; letter-spacing: .2em; color: #ABA5E8; white-space: nowrap; }

.sl-sec { margin: 0 .35rem .5rem; display: flex; align-items: center; gap: .6rem; font-size: .64rem; font-weight: 700; letter-spacing: .18em; text-transform: uppercase; color: var(--sl-suave); }
.sl-sec::after { content: ""; flex: 1; height: 1px; background: linear-gradient(90deg, rgba(255,255,255,.16), transparent); }

/* ---------- Secciones ---------- */
.st-key-nav_root, .st-key-nav_root > [data-testid="stVerticalBlock"] { gap: 2px !important; }
.st-key-nav_root [data-testid="stElementContainer"] { margin: 0 !important; }
[data-testid="stSidebar"] __SEC__ {
  position: relative !important; width: 100% !important; min-height: 2.5rem !important; justify-content: flex-start !important; text-align: left !important; overflow: hidden !important;
  padding: .45rem 2.1rem .45rem .95rem !important; border: 0 !important; border-radius: 12px !important; background: transparent !important; background-image: none !important;
  box-shadow: none !important; transform: none !important; filter: none !important; animation: none !important; transition: background-color .2s ease, box-shadow .2s ease !important; }
[data-testid="stSidebar"] __SEC__ :is(div, p) { justify-content: flex-start !important; text-align: left !important; margin: 0 !important; }
[data-testid="stSidebar"] __SEC__ p { font-size: .94rem !important; line-height: 1.25 !important; }
[data-testid="stSidebar"] __SEC__:active { transform: scale(.985) !important; }
/* Sin el destello ::after de diseno.py; las flechas se redefinen más abajo */
[data-testid="stSidebar"] __SEC__::after { content: none !important; display: none !important; }

[data-testid="stSidebar"] __OFF__ p { font-weight: 600 !important; color: var(--sl-txt) !important; }
[data-testid="stSidebar"] __OFF__:hover { background-color: var(--sl-hover) !important; }
[data-testid="stSidebar"] __OFF__:hover p { color: #fff !important; }

/* Sección activa: tono del deporte sobre el azul noche, aro fino y marca lateral */
[data-testid="stSidebar"] __ON__ { background-color: var(--sl-sel) !important; box-shadow: inset 0 0 0 1px var(--sl-anillo), 0 10px 22px -14px var(--sl-glow2) !important; }
[data-testid="stSidebar"] __ON__ p { font-weight: 700 !important; color: #fff !important; }
[data-testid="stSidebar"] __ON__::before { content: ""; position: absolute; left: 0; top: 24%; bottom: 24%; width: 3px; border-radius: 0 3px 3px 0; background: var(--sl-ac-claro); box-shadow: 0 0 10px var(--sl-ac); }

/* Secciones con submenú: la fila es la cabecera de un desplegable de Streamlit, sin su tarjeta ni su icono */
[data-testid="stSidebar"] .st-key-nav_root [data-testid="stExpander"], [data-testid="stSidebar"] .st-key-nav_root [data-testid="stExpander"] :is(details, [data-testid="stExpanderDetails"]) {
  margin: 0 !important; padding: 0 !important; border: 0 !important; background: transparent !important; box-shadow: none !important; }
[data-testid="stSidebar"] .st-key-nav_root summary :is(svg, summary > span > span) { display: none !important; }
/* Flecha dibujada con CSS: › cerrada y ⌄ desplegada */
[data-testid="stSidebar"] .st-key-nav_root summary::after {
  content: "" !important; display: block !important; position: absolute !important; left: auto !important; top: 50% !important; right: 17px !important; bottom: auto !important;
  width: 7px !important; height: 7px !important; margin: 0 !important; background: none !important; animation: none !important; border: solid var(--sl-suave) !important; border-width: 0 2px 2px 0 !important;
  transform: translateY(-50%) rotate(-45deg) !important; transition: transform .2s ease !important; }
[data-testid="stSidebar"] .st-key-nav_root details[open] > summary::after { transform: translateY(-75%) rotate(45deg) !important; }
[data-testid="stSidebar"] .st-key-nav_root summary:hover::after { border-color: #fff !important; }
[data-testid="stSidebar"] .st-key-nav_root [class*="st-key-navonm_"] summary::after { border-color: var(--sl-ac-claro) !important; }
[data-testid="stSidebar"] :is(__SEC__, __SUB__ button):focus-visible { outline: 2px solid var(--sl-ac-claro) !important; outline-offset: 1px; }

/* ---------- Subsecciones: árbol con riel y ramas ---------- */
[class*="st-key-submenu_"], [class*="st-key-submenu_"] > [data-testid="stVerticalBlock"] { gap: 1px !important; }
[class*="st-key-submenu_"] { animation: sl-baja .26s ease both; width: auto !important; margin: .1rem 0 .55rem 1.5rem !important; padding: .05rem 0 .05rem .95rem !important; border-left: 1.5px solid var(--sl-riel) !important; }
[class*="st-key-submenu_"] [data-testid="stElementContainer"] { position: relative; margin: 0 !important; }
[class*="st-key-submenu_"] :is([data-testid="stMarkdown"], [data-testid="stMarkdownContainer"]) { height: auto !important; min-height: 0 !important; margin: 0 !important; overflow: visible !important; }
[class*="st-key-submenu_"] [data-testid="stMarkdownContainer"] p { margin: 0 !important; }
.sl-subh { display: block; margin: 0; padding: .65rem 0 .25rem .15rem; font-size: .62rem; line-height: 1.4; font-weight: 700; letter-spacing: .16em; text-transform: uppercase; color: var(--sl-suave); }
[class*="st-key-suboff_"]::before, [class*="st-key-subon_"]::before { content: ""; position: absolute; left: -.95rem; top: 50%; width: .62rem; height: 1.5px; background: var(--sl-riel); pointer-events: none; }
[class*="st-key-subon_"]::before { background: var(--sl-ac-claro); width: .8rem; box-shadow: 0 0 8px var(--sl-ac); }

[data-testid="stSidebar"] __SUB__ button {
  position: relative !important; width: 100% !important; min-height: 2rem !important; justify-content: flex-start !important; text-align: left !important; overflow: hidden !important;
  padding: .32rem 1.7rem .32rem .7rem !important; border: 0 !important; border-radius: 9px !important; background: transparent !important; background-image: none !important;
  box-shadow: none !important; transform: none !important; animation: none !important; transition: background-color .2s ease !important; }
[data-testid="stSidebar"] __SUB__ button :is(div, p) { justify-content: flex-start !important; text-align: left !important; margin: 0 !important; }
[data-testid="stSidebar"] __SUB__ button p { font-size: .86rem !important; line-height: 1.25 !important; }
[data-testid="stSidebar"] __SUB__ button::after { content: none !important; display: none !important; }
[data-testid="stSidebar"] __SUB__ button:active { transform: scale(.985) !important; }
[data-testid="stSidebar"] [class*="st-key-suboff_"] button p { font-weight: 550 !important; color: var(--sl-txt2) !important; }
[data-testid="stSidebar"] [class*="st-key-suboff_"] button:hover { background-color: var(--sl-hover) !important; }
[data-testid="stSidebar"] [class*="st-key-suboff_"] button:hover p { color: #fff !important; }
[data-testid="stSidebar"] [class*="st-key-subon_"] button { background-color: var(--sl-sel) !important; }
[data-testid="stSidebar"] [class*="st-key-subon_"] button p { font-weight: 700 !important; color: #fff !important; }
[data-testid="stSidebar"] [class*="st-key-subon_"] button::before { content: ""; position: absolute; right: 12px; top: 50%; width: 6px; height: 6px; margin-top: -3px; border-radius: 50%; background: var(--sl-ac-claro); box-shadow: 0 0 0 3px var(--sl-anillo); }

/* ---------- Descripción de la sección y separador ---------- */
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] { margin: .45rem .1rem .1rem; padding: .55rem .8rem; border-radius: 12px; background: rgba(255,255,255,.05);
  border: 1px solid rgba(255,255,255,.1); border-left: 3px solid var(--sl-ac-claro); }
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { font-size: .76rem !important; line-height: 1.45; color: var(--sl-txt2) !important; }
[data-testid="stSidebar"] hr { border: none !important; height: 1px !important; margin: .7rem 0 !important; background: linear-gradient(90deg, transparent, rgba(255,255,255,.18), transparent) !important; }

/* ---------- Controles sueltos del panel (p. ej. «Actualización» en En vivo): texto claro sobre el fondo oscuro ---------- */
/* Gris casi neutro a propósito: pulido.py aplica hue-rotate a [data-baseweb="checkbox"] y un tono lavanda se volvería verdoso */
__TXT__ { color: #E6E8F1 !important; }
[data-testid="stSidebar"] [data-testid="stSliderThumbValue"] { color: #fff !important; }

/* ---------- Alertas (expander): tarjeta de vidrio oscuro; el cuerpo abierto (interruptores, sliders, subtítulos, lista de avisos) sigue el mismo tono ---------- */
[data-testid="stSidebar"] __EXP__ { border-radius: 14px !important; border: 1px solid rgba(255,255,255,.12) !important; background: rgba(255,255,255,.05) !important;
  overflow: hidden !important; box-shadow: none !important; transition: border-color .2s ease, background-color .2s ease; }
[data-testid="stSidebar"] __EXP__:hover { border-color: var(--sl-anillo) !important; background: rgba(255,255,255,.07) !important; box-shadow: none !important; }
/* Streamlit pinta un fondo blanco propio en el <details> interno (y a veces en el <summary>): se anula para que se vea el vidrio oscuro de la tarjeta */
[data-testid="stSidebar"] __EXP__ :is(details, summary) { background: transparent !important; background-image: none !important; border: 0 !important; box-shadow: none !important; }
[data-testid="stSidebar"] __EXP__ summary { border-radius: 14px; padding: .7rem .9rem !important; font-weight: 600; color: #E8EAFF !important; transition: background-color .2s ease; }
[data-testid="stSidebar"] __EXP__ summary:hover { background: rgba(255,255,255,.06) !important; }
[data-testid="stSidebar"] __EXP__ summary:focus-visible { outline: 2px solid var(--sl-ac-claro) !important; outline-offset: -2px; }
[data-testid="stSidebar"] __EXP__ summary :is(p, span, div) { color: inherit !important; background: transparent !important; }
[data-testid="stSidebar"] __EXP__ summary :is(svg, [data-testid="stExpanderToggleIcon"]) { color: var(--sl-txt2) !important; fill: currentColor; }
/* Cuerpo: sin tarjeta propia, separado de la cabecera por una línea fina y con los controles más juntos */
[data-testid="stSidebar"] __EXP__ :is([data-testid="stExpanderDetails"], details > div) { background: transparent !important; color: var(--sl-txt);
  margin: 0 !important; padding: .55rem .95rem 1rem !important; border-top: 1px solid rgba(255,255,255,.09) !important; }
[data-testid="stSidebar"] __EXP__ :is([data-testid="stExpanderDetails"], details > div) > [data-testid="stVerticalBlock"] { gap: .6rem !important; }
/* Subtítulos y notas (st.caption): aquí NO son tarjetas como la descripción de la sección, solo texto tenue */
[data-testid="stSidebar"] __EXP__ [data-testid="stCaptionContainer"] { margin: .5rem 0 0 !important; padding: 0 !important; background: none !important; border: 0 !important; border-radius: 0 !important; }
[data-testid="stSidebar"] __EXP__ [data-testid="stCaptionContainer"] p { font-size: .74rem !important; line-height: 1.45; letter-spacing: .01em; color: var(--sl-suave) !important; }
/* Lista «Últimos avisos» (HTML suelto): texto claro, hora en blanco */
[data-testid="stSidebar"] __EXP__ :is([data-testid="stExpanderDetails"], details > div) [data-testid="stMarkdownContainer"] :is(div, span, p, li, em) { color: var(--sl-txt) !important; }
[data-testid="stSidebar"] __EXP__ :is([data-testid="stExpanderDetails"], details > div) [data-testid="stMarkdownContainer"] :is(b, strong) { color: #fff !important; }
/* Iconos de ayuda (?) de los controles */
[data-testid="stSidebar"] [data-testid="stTooltipIcon"], [data-testid="stSidebar"] [data-testid="stTooltipIcon"] svg { color: var(--sl-suave) !important; }
[data-testid="stSidebar"] [data-testid="stTooltipIcon"]:hover, [data-testid="stSidebar"] [data-testid="stTooltipIcon"]:hover svg { color: #fff !important; }
/* Botones de dentro (p. ej. «Probar un aviso»): vidrio oscuro igual que el botón del navegador */
[data-testid="stSidebar"] __EXP__ .stButton > button { background: rgba(255,255,255,.08) !important; color: #E8EAFF !important; border: 1px solid rgba(255,255,255,.18) !important;
  border-radius: 10px !important; font-weight: 600; box-shadow: none !important; transition: background-color .2s ease, border-color .2s ease; }
[data-testid="stSidebar"] __EXP__ .stButton > button p { color: inherit !important; }
[data-testid="stSidebar"] __EXP__ .stButton > button:hover { background: rgba(255,255,255,.14) !important; border-color: var(--sl-anillo) !important; color: #fff !important; }
[data-testid="stSidebar"] __EXP__ .stButton > button:focus-visible { outline: 2px solid var(--sl-ac-claro) !important; outline-offset: 1px; }

@media (prefers-reduced-motion: reduce) { .sl-brand::after, [class*="st-key-submenu_"] { animation: none !important; } }
</style>"""


# El CSS final se arma una sola vez al importar el módulo: estilo() corre en CADA rerun de la app y solo debe inyectar el texto ya listo.
_CSS_FINAL = (_CSS.replace("__TXT__", _TXT).replace("__SEC__", _SEC).replace("__OFF__", _OFF)
              .replace("__ON__", _ON).replace("__SUB__", _SUB).replace("__EXP__", _EXP))


def sidebar():
    """Tarjeta de marca ScoreLine y rótulo «Navegación», arriba del menú lateral."""
    st.sidebar.markdown(_MARCA, unsafe_allow_html=True)


def estilo():
    """Estilo del panel lateral (fondo, marca, navegación, descripción, alertas)."""
    st.markdown(_CSS_FINAL, unsafe_allow_html=True)


# ---------------------------------------------------------------- navegación
# Las claves del menú son NUEVAS (sl_*): nunca fueron claves de un widget, así que Streamlit no las borra cuando deja de
# dibujar un widget (antes eran las de los radios y el menú «olvidaba» dónde estabas). Además se guarda una copia de respaldo.
CLAVE_SECCION = "sl_seccion"
_COPIA = "sl_nav_copia"


def _ir(nombre):
    st.session_state[CLAVE_SECCION] = nombre


def _elegir(prefijo, grupo, vista):
    st.session_state[f"{prefijo}_grupo"] = grupo
    st.session_state[f"{prefijo}_vista_{grupo}"] = vista


def _abrir(seccion, prefijo, grupo, vista):
    """Clic en una opción del submenú: abre su sección en esa vista."""
    _ir(seccion)
    _elegir(prefijo, grupo, vista)


def _actual(prefijo, vistas):
    """(grupo, vista) activos de una sección; si aún no se eligió nada (o ya no existe), la primera de cada una."""
    g = st.session_state.get(f"{prefijo}_grupo")
    if g not in vistas:
        g = next(iter(vistas))
    v = st.session_state.get(f"{prefijo}_vista_{g}")
    if v not in vistas[g]:
        v = next(iter(vistas[g]))
    return g, v


def _submenu(seccion, prefijo, vistas):
    g_act, v_act = _actual(prefijo, vistas) if st.session_state[CLAVE_SECCION] == seccion else (None, None)
    with st.container(key=f"submenu_{prefijo}"):
        for gi, (g, lista) in enumerate(vistas.items()):
            if len(vistas) > 1:
                st.markdown(f'<span class="sl-subh">{html.escape(g)}</span>', unsafe_allow_html=True)
            for vi, v in enumerate(lista):
                activo = g == g_act and v == v_act
                st.button(v, key=f"{'subon' if activo else 'suboff'}_{prefijo}_{gi}_{vi}", on_click=_abrir,
                          args=(seccion, prefijo, g, v), **_ANCHO)


def _claves(submenus):
    ks = [CLAVE_SECCION]
    for prefijo, vistas in submenus.values():
        ks.append(f"{prefijo}_grupo")
        ks += [f"{prefijo}_vista_{g}" for g in vistas]
    return ks


_URL_LISTA = "sl_url_lista"
_PROPIOS = ("liga", "jug", "lin", "fjug")   # los pone cada página (football_proximos.py, nba_jugadores.py, football_lineas.py, ficha_equipos.py) y valen mientras no cambies de página


def _restaurar_url(secciones, submenus, pestanas):
    """Primera ejecución de la sesión: recupera sección, grupo, vista y pestaña desde la URL (así F5 no te manda a Inicio)."""
    ss, qp = st.session_state, st.query_params
    sec = qp.get("s")
    if sec in secciones:
        ss[CLAVE_SECCION] = sec
    for prefijo, vistas in submenus.values():
        g = qp.get(f"{prefijo}_g")
        if g in vistas:
            ss[f"{prefijo}_grupo"] = g
            v = qp.get(f"{prefijo}_v")
            if v in vistas[g]:
                ss[f"{prefijo}_vista_{g}"] = v
    if sec in pestanas:
        _, clave, opciones = pestanas[sec]
        if qp.get("d") in opciones:
            ss[clave] = qp["d"]


def _guardar_url(actual, submenus, pestanas):
    """Deja en la URL solo la sección activa y, si los tiene, su grupo, vista y pestaña (la primera no se escribe)."""
    qp, v = st.query_params, None
    nuevo = {"s": actual}
    if actual in submenus:
        prefijo, vistas = submenus[actual]
        g, v = _actual(prefijo, vistas)
        nuevo[f"{prefijo}_g"], nuevo[f"{prefijo}_v"] = g, v
    if actual in pestanas:
        vista, clave, opciones = pestanas[actual]
        if v == vista and st.session_state.get(clave) in opciones[1:]:
            nuevo["d"] = st.session_state[clave]
    misma = {k: qp[k] for k in qp if k not in _PROPIOS} == nuevo
    for k in list(qp.keys()):
        if k not in nuevo and not (misma and k in _PROPIOS):
            del qp[k]
    for k, val in nuevo.items():
        if qp.get(k) != val:
            qp[k] = val


_JS_PESTANA = """<script>
(function () {
  const P = window.parent, D = P.document, M = __MAPA__;
  if (P.__slAbrir) { P.__slAbrir.M = M; return; }
  P.__slAbrir = { M: M };
  function llave(btn) {
    for (let el = btn; el && el !== D.body; el = el.parentElement) {
      for (const c of el.classList || []) {
        if (c.startsWith("st-key-") && P.__slAbrir.M[c.slice(7)]) return c.slice(7);
      }
    }
    return null;
  }
  function direccion(k) {
    const u = new P.URL(P.location.href); u.search = ""; u.hash = "";
    if (u.pathname.startsWith("/~/+")) u.pathname = "/";   // Streamlit Cloud: la dirección pública, no la del marco (ver conexion.py)
    for (const a in P.__slAbrir.M[k]) u.searchParams.set(a, P.__slAbrir.M[k][a]);
    return u.toString();
  }
  function manejar(e) {
    const btn = e.target.closest && e.target.closest("button"); if (!btn) return;
    const k = llave(btn); if (!k) return;
    const quiere = e.type === "click" ? (e.ctrlKey || e.metaKey || e.shiftKey) : e.button === 1;
    if (!quiere) return;
    e.preventDefault(); e.stopPropagation(); e.stopImmediatePropagation();
    if (e.type !== "mousedown") P.open(direccion(k), "_blank");
  }
  D.addEventListener("click", manejar, true);
  D.addEventListener("auxclick", manejar, true);
  D.addEventListener("mousedown", function (e) { if (e.button === 1) manejar(e); }, true);   // evita el cursor de autodesplazamiento
})();
</script>"""


def _abrir_en_pestana(secciones, submenus):
    """Ctrl+clic, Mayús+clic o clic con la rueda sobre una opción del menú la abre en otra pestaña, ya en esa vista (la URL guarda
    sección, grupo y vista: ver _restaurar_url). Los botones de Streamlit no son enlaces, así que esto lo hace un script que escucha
    los clics del menú; el clic normal sigue igual. Si el script no puede correr, el menú funciona como siempre."""
    mapa = {}
    for i, nombre in enumerate(secciones):
        if nombre not in submenus:
            mapa[f"navoff_{i}"] = mapa[f"navon_{i}"] = {"s": nombre}
    for nombre, (prefijo, vistas) in submenus.items():
        for gi, (g, lista) in enumerate(vistas.items()):
            for vi, v in enumerate(lista):
                for est in ("suboff", "subon"):
                    mapa[f"{est}_{prefijo}_{gi}_{vi}"] = {"s": nombre, f"{prefijo}_g": g, f"{prefijo}_v": v}
    try:
        components.html(_JS_PESTANA.replace("__MAPA__", json.dumps(mapa, ensure_ascii=False)), height=0)
    except Exception:  # noqa: BLE001 - es un extra del menú
        pass


def navegacion(secciones, submenus=None, saltos=None, pestanas=None):
    """Menú lateral: una fila por sección. Las que llevan subsecciones (grupos y vistas) solo se despliegan al apretarlas,
    sin salir de la página ni recargarla; lo que cambia de página es elegir una de sus opciones. Las demás se abren directo.

    secciones: {nombre: descripción} en el orden del menú.
    submenus:  {nombre de sección: (prefijo, {grupo: [vistas]})}; el prefijo es el de las claves de session_state
               («sl_nba» → sl_nba_grupo / sl_nba_vista_<grupo>), las mismas que lee el panel de cada deporte.
    saltos:    {bandera de session_state: (prefijo, grupo, vista)}; p. ej. el botón «Analizar» de Próximos
               levanta una bandera y el menú ya marca «Líneas» en esa misma ejecución.
    pestanas:  {nombre de sección: (vista que las tiene o None, clave del radio, [opciones])}; la elegida va en la URL (?d=).
    Devuelve la sección activa.

    Las claves indican el estado de cada fila (las usan el CSS y rueda.py): navoff_i / navon_i (botón, inactiva / activa)
    y navoffm_i / navonm_i (con submenú).
    """
    submenus, pestanas = submenus or {}, pestanas or {}
    ss = st.session_state
    claves = _claves(submenus)
    if not ss.get(_URL_LISTA):
        _restaurar_url(secciones, submenus, pestanas)
        ss[_URL_LISTA] = True
    copia = ss.setdefault(_COPIA, {})
    for k in claves:                       # si algo borró una clave, se recupera de la copia
        if k not in ss and k in copia:
            ss[k] = copia[k]
    if ss.get(CLAVE_SECCION) not in secciones:
        ss[CLAVE_SECCION] = next(iter(secciones))
    for bandera, (prefijo, grupo, vista) in (saltos or {}).items():
        if ss.get(bandera):
            _elegir(prefijo, grupo, vista)
    actual = ss[CLAVE_SECCION]
    with st.sidebar.container(key="nav_root"):
        for i, nombre in enumerate(secciones):
            estado = "navon" if nombre == actual else "navoff"
            if nombre in submenus:
                with st.container(key=f"{estado}m_{i}"), st.expander(nombre, expanded=nombre == actual):
                    _submenu(nombre, *submenus[nombre])
            else:
                st.button(nombre, key=f"{estado}_{i}", on_click=_ir, args=(nombre,), **_ANCHO)
    _abrir_en_pestana(secciones, submenus)
    copia.update({k: ss[k] for k in claves if k in ss})
    _guardar_url(actual, submenus, pestanas)
    return actual
