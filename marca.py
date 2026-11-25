"""Marca y panel lateral de ScoreLine.

  marca.sidebar()   tarjetón con el logo (reflejo en suelo + destello que cruza cada pocos segundos) y rótulo «Navegación».
  marca.estilo()    estilos elegantes del menú lateral; llamarlo DESPUÉS de pulido.aplicar y movimiento.aplicar
                    para que gane a las capas anteriores.

El logo es un SVG en línea (con el destello animado dentro del propio SVG), así no depende de imágenes ni de CSS externo.
"""
import streamlit as st

_SVG = '''<svg viewBox="0 0 264 124" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="ScoreLine" style="display:block;width:100%;height:auto;overflow:visible"> <defs> <linearGradient id="slBg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2B237F"/><stop offset=".55" stop-color="#17124F"/><stop offset="1" stop-color="#0C0A2D"/></linearGradient> <radialGradient id="slG1" cx="50" cy="46" r="95" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#8B5CF6" stop-opacity=".55"/><stop offset="1" stop-color="#8B5CF6" stop-opacity="0"/></radialGradient> <radialGradient id="slG2" cx="250" cy="96" r="110" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#D946EF" stop-opacity=".32"/><stop offset="1" stop-color="#D946EF" stop-opacity="0"/></radialGradient> <linearGradient id="slTile" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4A3FC4"/><stop offset="1" stop-color="#1A1458"/></linearGradient> <linearGradient id="slSym" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FFFFFF"/><stop offset="1" stop-color="#A99CF2"/></linearGradient> <linearGradient id="slTxt" gradientUnits="userSpaceOnUse" x1="92" y1="0" x2="252" y2="0"><stop offset="0" stop-color="#FFFFFF"/><stop offset=".55" stop-color="#CFC4FF"/><stop offset="1" stop-color="#F5A8FF"/></linearGradient> <linearGradient id="slGloss" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".42"/><stop offset="1" stop-color="#fff" stop-opacity=".02"/></linearGradient> <linearGradient id="slEdge" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".7"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient> <linearGradient id="slSheen" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".38"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient> <linearGradient id="slFade" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".26"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient> <clipPath id="slClip"><rect x="0" y="0" width="264" height="92" rx="18"/></clipPath> <mask id="slMask" maskUnits="userSpaceOnUse" x="0" y="94" width="264" height="30"><rect x="0" y="94" width="264" height="30" fill="url(#slFade)"/></mask> <path id="slSw" d="M318 425 L242 460 C222 469 216 486 226 494 C232 499 242 497 250 489 C240 488 238 478 250 471 Z"/> <g id="slCard"> <rect width="264" height="92" rx="18" fill="url(#slBg)"/> <g clip-path="url(#slClip)"><rect width="264" height="92" fill="url(#slG1)"/><rect width="264" height="92" fill="url(#slG2)"/></g> <rect x=".5" y=".5" width="263" height="91" rx="17.5" fill="none" stroke="#fff" stroke-opacity=".14"/> <rect x="22" y=".8" width="220" height="1.2" fill="url(#slEdge)"/> <rect x="16" y="16" width="60" height="60" rx="16" fill="url(#slTile)" stroke="#fff" stroke-opacity=".22"/> <g transform="translate(46 47) scale(.34) translate(-268 -493)" fill="url(#slSym)"><use href="#slSw"/><use href="#slSw" transform="rotate(180 268 493)"/><circle cx="268" cy="493" r="13"/></g> <path d="M16 36 Q46 49 76 36 V32 A16 16 0 0 0 60 16 H32 A16 16 0 0 0 16 32 Z" fill="url(#slGloss)"/> <text x="92" y="50" font-family="'Plus Jakarta Sans','Inter','Segoe UI',Arial,sans-serif" font-size="29" font-weight="800" font-style="italic" letter-spacing="-.9" fill="url(#slTxt)">ScoreLine</text> <text x="93" y="69" font-family="'Inter','Segoe UI',Arial,sans-serif" font-size="8.6" font-weight="600" letter-spacing="2.1" fill="#A9A3E6">NBA · FÚTBOL · TENIS</text> </g> </defs> <use href="#slCard"/> <g clip-path="url(#slClip)"><g><animateTransform attributeName="transform" type="translate" values="-90 0;330 0;330 0" keyTimes="0;.28;1" dur="7s" begin="1s" repeatCount="indefinite"/> <rect x="0" y="-10" width="46" height="120" fill="url(#slSheen)" transform="skewX(-20)"/></g></g> <g mask="url(#slMask)"><g transform="translate(0 188) scale(1 -1)"><use href="#slCard"/></g></g> </svg>'''

_CSS = '''<style> /* ===== ScoreLine · panel lateral (va al final: gana a pulido.py y diseno.py) ===== */ section[data-testid="stSidebar"], [data-testid="stSidebar"] > div:first-child { background: radial-gradient(420px 260px at 10% -4%, rgba(139,92,246,.13), transparent 62%), linear-gradient(180deg, #FFFFFF 0%, #F7F8FE 55%, #EFF1FB 100%) !important; border-right: 1px solid #E3E7F3 !important; box-shadow: 8px 0 30px -22px rgba(30,20,90,.35) !important; } /* Sin espacio libre arriba: el encabezado (botón de colapsar) pasa a flotar sobre la esquina y ya no reserva altura */
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] { position: absolute !important; top: .55rem !important; right: .55rem !important; z-index: 20 !important;
  height: auto !important; min-height: 0 !important; padding: 0 !important; margin: 0 !important; width: auto !important; background: transparent !important; }
[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button, [data-testid="stSidebar"] [data-testid="stSidebarHeader"] button { color: rgba(255,255,255,.8) !important; background: rgba(255,255,255,.10) !important;
  border-radius: 9px !important; width: 1.9rem !important; height: 1.9rem !important; min-height: 0 !important; }
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] button:hover { background: rgba(255,255,255,.22) !important; }
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] svg, [data-testid="stSidebar"] [data-testid="stSidebarHeader"] button * { color: #fff !important; fill: currentColor; }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { padding-top: .8rem !important; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding-top: 0 !important; height: 100% !important; max-height: 100vh !important; overflow-y: auto !important; overflow-x: hidden !important; overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: #C9CFE6 transparent; }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { height: auto !important; max-height: none !important; overflow: visible !important; padding-bottom: 4rem !important; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"]::-webkit-scrollbar { width: 6px; } [data-testid="stSidebar"] [data-testid="stSidebarContent"]::-webkit-scrollbar-thumb { background: #CBD1E8; border-radius: 6px; }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > div:first-child, [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"] { padding-top: 0 !important; margin-top: 0 !important; }

.sl-sec { margin: .1rem .35rem .45rem; font-size: .66rem; font-weight: 700; letter-spacing: .18em; text-transform: uppercase; color: #8A93AB; display: flex; align-items: center; gap: .6rem; } .sl-sec::after { content: ""; flex: 1; height: 1px; background: linear-gradient(90deg, #DDE2F0, transparent); } /* Navegación: sin circulitos; todas las filas miden lo mismo y NO se mueven al seleccionar */
[data-testid="stSidebar"] [data-testid="stRadio"] label[data-baseweb="radio"] *:not(input):not(:has([data-testid="stMarkdownContainer"])):not([data-testid="stMarkdownContainer"]):not([data-testid="stMarkdownContainer"] *) { display: none !important; }
[data-testid="stSidebar"] [data-testid="stRadio"], [data-testid="stSidebar"] [data-testid="stRadio"] > div { width: 100% !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] { gap: 2px !important; width: 100% !important; display: flex !important; flex-direction: column !important; align-items: stretch !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label { position: relative !important; box-sizing: border-box !important; width: 100% !important;
  margin: 0 !important; left: 0 !important; transform: none !important; display: flex !important; align-items: center !important;
  border-radius: 12px !important; padding: .52rem 2rem .52rem 1rem !important; background: transparent !important; background-image: none !important;
  border: 1px solid transparent !important; box-shadow: none !important; overflow: hidden !important; cursor: pointer;
  transition: background-color .22s ease, box-shadow .22s ease, border-color .22s ease !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label p { font-size: .95rem !important; font-weight: 600 !important; color: #475069 !important; letter-spacing: 0 !important; margin: 0 !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label:hover { background-color: rgba(79,70,229,.075) !important; transform: none !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label:hover p { color: #2E2793 !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label::before { content: none !important; display: none !important; }

/* Seleccionada: píldora de color sólido con brillo, texto blanco y flecha */
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label:has(input:checked) {
  background-color: #4F46E5 !important; background-image: linear-gradient(120deg, #4338CA 0%, #6D4AF0 55%, #A14BE8 100%) !important;
  border-color: rgba(255,255,255,.18) !important; transform: none !important;
  box-shadow: 0 12px 24px -12px rgba(79,70,229,.85), inset 0 1px 0 rgba(255,255,255,.32) !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label:has(input:checked) * { color: #FFFFFF !important; font-weight: 700 !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label:has(input:checked)::after { content: "›" !important; display: block !important; position: absolute; right: 14px; top: 50%;
  transform: translateY(-54%) !important; font-size: 1.35rem; font-weight: 400; line-height: 1; color: rgba(255,255,255,.85); background: none !important; width: auto; height: auto; animation: none !important; }

/* Menú idéntico en TODAS las secciones: se anula cualquier caja, borde, fondo o filtro que otras capas pongan según el deporte */
[data-testid="stSidebar"] [data-testid="stRadio"], [data-testid="stSidebar"] [data-testid="stRadio"] > div, [data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"],
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has([data-testid="stRadio"]) {
  background: transparent !important; background-image: none !important; border: none !important; outline: none !important; box-shadow: none !important;
  border-radius: 0 !important; padding: 0 !important; margin-left: 0 !important; margin-right: 0 !important; filter: none !important; backdrop-filter: none !important; animation: none !important; transform: none !important; }
[data-testid="stSidebar"] [data-testid="stRadio"]::before, [data-testid="stSidebar"] [data-testid="stRadio"]::after,
[data-testid="stSidebar"] [data-testid="stRadio"] > div::before, [data-testid="stSidebar"] [data-testid="stRadio"] > div::after,
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"]::before, [data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"]::after { display: none !important; content: none !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label { filter: none !important; animation: none !important; }
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label:not(:has(input:checked)):not(:hover) { background: transparent !important; border-color: transparent !important; box-shadow: none !important; }

/* Descripción de la sección */ [data-testid="stSidebar"] [data-testid="stCaptionContainer"] { margin: .4rem .1rem .1rem; padding: .5rem .75rem; border-radius: 12px; background: rgba(255,255,255,.7); border: 1px solid #E6EAF4; } [data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { font-size: .76rem !important; line-height: 1.45; color: #6B7590 !important; } /* Separador y alertas */ [data-testid="stSidebar"] hr { border: none !important; height: 1px !important; margin: .7rem 0 !important; background: linear-gradient(90deg, transparent, #D5DBEC, transparent) !important; } [data-testid="stSidebar"] [data-testid="stExpander"] { border-radius: 14px !important; border: 1px solid #E3E7F3 !important; background: #fff !important; box-shadow: 0 1px 2px rgba(15,23,42,.04), 0 10px 22px -16px rgba(30,20,90,.35) !important; overflow: visible !important; } [data-testid="stSidebar"] [data-testid="stExpander"] summary { border-radius: 14px; padding: .7rem .9rem !important; font-weight: 600; color: #2B3350; } [data-testid="stSidebar"] [data-testid="stExpander"] summary:hover { background: #F6F7FD !important; } </style>'''


def sidebar():
    """Logo ScoreLine arriba del menú lateral."""
    st.sidebar.markdown(f'<div style="margin:0 0 .9rem">{_SVG}</div><div class="sl-sec">Navegación</div>', unsafe_allow_html=True)


def estilo():
    """Estilo del panel lateral (fondo, navegación, descripción, alertas)."""
    st.markdown(_CSS, unsafe_allow_html=True)
