"""Marca de la app: logo ScoreLine en vector (símbolo + nombre con degradado) para el menú lateral.

Es un SVG en línea: no depende de imágenes externas ni de estilos que otras capas (pulido, diseno) puedan pisar.
Uso en app.py:   import marca  →  marca.sidebar()
"""
import streamlit as st

_SVG = '''<svg class="sl-svg" viewBox="0 0 250 60" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="ScoreLine"> <defs> <linearGradient id="slTile" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2A2370"/><stop offset="1" stop-color="#120F3D"/></linearGradient> <linearGradient id="slSym" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FFFFFF"/><stop offset="1" stop-color="#9A8CE8"/></linearGradient> <linearGradient id="slTxt" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#4F46E5"/><stop offset=".55" stop-color="#8B5CF6"/><stop offset="1" stop-color="#D946EF"/></linearGradient> <path id="slSw" d="M318 425 L242 460 C222 469 216 486 226 494 C232 499 242 497 250 489 C240 488 238 478 250 471 Z"/> </defs> <rect x="1" y="2" width="56" height="56" rx="15" fill="url(#slTile)"/> <rect x="1.5" y="2.5" width="55" height="55" rx="14.5" fill="none" stroke="#fff" stroke-opacity=".14"/> <g transform="translate(29 30) scale(.33) translate(-268 -493)" fill="url(#slSym)"> <use href="#slSw"/><use href="#slSw" transform="rotate(180 268 493)"/><circle cx="268" cy="493" r="13"/></g> <text x="72" y="31" font-family="'Plus Jakarta Sans','Inter','Segoe UI',Arial,sans-serif" font-size="27" font-weight="800" font-style="italic" letter-spacing="-.8" fill="url(#slTxt)">ScoreLine</text> <text x="73" y="49" font-family="'Inter','Segoe UI',Arial,sans-serif" font-size="9" font-weight="600" letter-spacing="1.9" fill="#64748B">NBA · FÚTBOL · TENIS</text> </svg>'''


def sidebar():
    """Dibuja el logo en la parte superior del menú lateral."""
    st.sidebar.markdown(f'<div style="margin:.1rem 0 1.1rem;max-width:250px">{_SVG}</div>', unsafe_allow_html=True)
