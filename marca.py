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
[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button, [data-testid="stSidebar"] [data-testid="stSidebarHeader"] button { color: #475069 !important; background: rgba(79,70,229,.08) !important;
  border-radius: 9px !important; width: 1.9rem !important; height: 1.9rem !important; min-height: 0 !important; }
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] button:hover { background: rgba(79,70,229,.18) !important; }
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] svg, [data-testid="stSidebar"] [data-testid="stSidebarHeader"] button * { color: #475069 !important; fill: currentColor; }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { padding-top: .8rem !important; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding-top: 0 !important; height: 100% !important; max-height: 100vh !important; overflow-y: auto !important; overflow-x: hidden !important; overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: #C9CFE6 transparent; }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { height: auto !important; max-height: none !important; overflow: visible !important; padding-bottom: 4rem !important; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"]::-webkit-scrollbar { width: 6px; } [data-testid="stSidebar"] [data-testid="stSidebarContent"]::-webkit-scrollbar-thumb { background: #CBD1E8; border-radius: 6px; }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > div:first-child, [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"] { padding-top: 0 !important; margin-top: 0 !important; }

.sl-sec { margin: .1rem .35rem .45rem; font-size: .66rem; font-weight: 700; letter-spacing: .18em; text-transform: uppercase; color: #8A93AB; display: flex; align-items: center; gap: .6rem; } .sl-sec::after { content: ""; flex: 1; height: 1px; background: linear-gradient(90deg, #DDE2F0, transparent); } /* ===== Navegación: botones (sin círculos). Secciones arriba; las subsecciones cuelgan del deporte activo ===== */
.st-key-nav_root, .st-key-nav_root > [data-testid="stVerticalBlock"] { gap: 3px !important; }
.st-key-nav_root [data-testid="stElementContainer"] { margin: 0 !important; }
[data-testid="stSidebar"] :is([class*="st-key-navoff_"], [class*="st-key-navon_"]) button {
  position: relative !important; width: 100% !important; min-height: 0 !important; justify-content: flex-start !important; text-align: left !important;
  padding: .56rem 2rem .56rem 1rem !important; border-radius: 12px !important; border: 1px solid transparent !important; box-shadow: none !important;
  background: transparent !important; background-image: none !important; transform: none !important; filter: none !important; animation: none !important;
  transition: background-color .22s ease, box-shadow .22s ease !important; }
[data-testid="stSidebar"] :is([class*="st-key-navoff_"], [class*="st-key-navon_"]) button :is(div, p) { justify-content: flex-start !important; text-align: left !important; margin: 0 !important; }
[data-testid="stSidebar"] [class*="st-key-navoff_"] button p { font-size: .95rem !important; font-weight: 600 !important; color: #475069 !important; }
[data-testid="stSidebar"] [class*="st-key-navoff_"] button:hover { background-color: rgba(79,70,229,.075) !important; }
[data-testid="stSidebar"] [class*="st-key-navoff_"] button:hover p { color: #2E2793 !important; }
/* Sección activa: píldora de color con brillo, texto blanco y flecha */
[data-testid="stSidebar"] [class*="st-key-navon_"] button {
  background-color: #4F46E5 !important; background-image: linear-gradient(120deg, #4338CA 0%, #6D4AF0 55%, #A14BE8 100%) !important;
  border-color: rgba(255,255,255,.18) !important; box-shadow: 0 12px 24px -12px rgba(79,70,229,.85), inset 0 1px 0 rgba(255,255,255,.32) !important; }
[data-testid="stSidebar"] [class*="st-key-navon_"] button p { font-size: .95rem !important; font-weight: 700 !important; color: #fff !important; }
[data-testid="stSidebar"] [class*="st-key-navon_"] button::after { content: "⌄" !important; display: block !important; position: absolute; right: 15px; top: 50%; transform: translateY(-62%) !important;
  font-size: 1.1rem; line-height: 1; color: rgba(255,255,255,.85); background: none !important; width: auto; height: auto; animation: none !important; }

@keyframes sl-baja { from { opacity: 0; transform: translateY(-6px); } to { opacity: 1; transform: none; } }
[data-testid="stSidebar"] :is([class*="st-key-navoff_"], [class*="st-key-navon_"], [class*="st-key-suboff_"], [class*="st-key-subon_"]) button { overflow: hidden !important; }
[data-testid="stSidebar"] [class*="st-key-navoff_"] button:focus-visible, [data-testid="stSidebar"] [class*="st-key-suboff_"] button:focus-visible { outline: 2px solid rgba(79,70,229,.5) !important; outline-offset: 1px; }

/* Subsecciones: sangría con un riel lateral */
[class*="st-key-submenu_"], [class*="st-key-submenu_"] > [data-testid="stVerticalBlock"] { gap: 2px !important; }
[class*="st-key-submenu_"] { animation: sl-baja .28s ease both; margin: .15rem 0 .55rem 1.35rem !important; padding: .1rem 0 .1rem .65rem !important; border-left: 2px solid #DDE2F3 !important; width: auto !important; }
[class*="st-key-submenu_"] [data-testid="stElementContainer"] { margin: 0 !important; }
[class*="st-key-submenu_"] [data-testid="stMarkdown"], [class*="st-key-submenu_"] [data-testid="stMarkdownContainer"] { height: auto !important; min-height: 1.6rem !important; margin: 0 !important; overflow: visible !important; }
[class*="st-key-submenu_"] [data-testid="stMarkdownContainer"] p { margin: 0 !important; }
.sl-subh { font-size: .62rem; font-weight: 700; letter-spacing: .16em; text-transform: uppercase; color: #98A1B8; }
[data-testid="stSidebar"] :is([class*="st-key-suboff_"], [class*="st-key-subon_"]) button {
  position: relative !important; width: 100% !important; min-height: 0 !important; justify-content: flex-start !important; text-align: left !important;
  padding: .4rem .75rem !important; border-radius: 9px !important; border: none !important; box-shadow: none !important; background: transparent !important; background-image: none !important;
  transform: none !important; animation: none !important; transition: background-color .2s ease !important; }
[data-testid="stSidebar"] :is([class*="st-key-suboff_"], [class*="st-key-subon_"]) button :is(div, p) { justify-content: flex-start !important; text-align: left !important; margin: 0 !important; }
[data-testid="stSidebar"] [class*="st-key-suboff_"] button p { font-size: .87rem !important; font-weight: 550 !important; color: #5B6580 !important; }
[data-testid="stSidebar"] [class*="st-key-suboff_"] button:hover { background-color: rgba(79,70,229,.07) !important; }
[data-testid="stSidebar"] [class*="st-key-suboff_"] button:hover p { color: #2E2793 !important; }
[data-testid="stSidebar"] [class*="st-key-subon_"] button { background-color: rgba(79,70,229,.11) !important; box-shadow: inset 3px 0 0 #6D4AF0 !important; }
[data-testid="stSidebar"] [class*="st-key-subon_"] button p { font-size: .87rem !important; font-weight: 700 !important; color: #3730A3 !important; }
[data-testid="stSidebar"] [class*="st-key-subon_"] button::before { content: ""; position: absolute; right: 12px; top: 50%; width: 6px; height: 6px; margin-top: -3px; border-radius: 50%; background: #6D4AF0; box-shadow: 0 0 0 3px rgba(109,74,240,.2); }
[data-testid="stSidebar"] :is([class*="st-key-suboff_"], [class*="st-key-subon_"]) button::after { display: none !important; }

/* Descripción de la sección */ [data-testid="stSidebar"] [data-testid="stCaptionContainer"] { margin: .4rem .1rem .1rem; padding: .5rem .75rem; border-radius: 12px; background: rgba(255,255,255,.7); border: 1px solid #E6EAF4; } [data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { font-size: .76rem !important; line-height: 1.45; color: #6B7590 !important; } /* Separador y alertas */ [data-testid="stSidebar"] hr { border: none !important; height: 1px !important; margin: .7rem 0 !important; background: linear-gradient(90deg, transparent, #D5DBEC, transparent) !important; } [data-testid="stSidebar"] [data-testid="stExpander"] { border-radius: 14px !important; border: 1px solid #E3E7F3 !important; background: #fff !important; box-shadow: 0 1px 2px rgba(15,23,42,.04), 0 10px 22px -16px rgba(30,20,90,.35) !important; overflow: visible !important; } [data-testid="stSidebar"] [data-testid="stExpander"] summary { border-radius: 14px; padding: .7rem .9rem !important; font-weight: 600; color: #2B3350; } [data-testid="stSidebar"] [data-testid="stExpander"] summary:hover { background: #F6F7FD !important; } </style>'''


def sidebar():
    """Logo ScoreLine arriba del menú lateral."""
    st.sidebar.markdown(f'<div style="margin:0 0 .9rem">{_SVG}</div><div class="sl-sec">Navegación</div>', unsafe_allow_html=True)


def estilo():
    """Estilo del panel lateral (fondo, navegación, descripción, alertas)."""
    st.markdown(_CSS, unsafe_allow_html=True)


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


def _actual(prefijo, vistas):
    """(grupo, vista) activos de una sección; si aún no se eligió nada (o ya no existe), la primera de cada una."""
    g = st.session_state.get(f"{prefijo}_grupo")
    if g not in vistas:
        g = next(iter(vistas))
    v = st.session_state.get(f"{prefijo}_vista_{g}")
    if v not in vistas[g]:
        v = next(iter(vistas[g]))
    return g, v


def _submenu(prefijo, vistas):
    g_act, v_act = _actual(prefijo, vistas)
    with st.container(key=f"submenu_{prefijo}"):
        for gi, (g, lista) in enumerate(vistas.items()):
            if len(vistas) > 1:
                st.markdown(f'<div class="sl-subh" style="display:block;line-height:1.5;padding:.6rem 0 .3rem .2rem;margin:0">{g}</div>',
                            unsafe_allow_html=True)
            for vi, v in enumerate(lista):
                activo = g == g_act and v == v_act
                st.button(v, key=f"{'subon' if activo else 'suboff'}_{prefijo}_{gi}_{vi}", on_click=_elegir,
                          args=(prefijo, g, v), use_container_width=True)


def _claves(submenus):
    ks = [CLAVE_SECCION]
    for prefijo, vistas in submenus.values():
        ks.append(f"{prefijo}_grupo")
        ks += [f"{prefijo}_vista_{g}" for g in vistas]
    return ks


_URL_LISTA = "sl_url_lista"


def _restaurar_url(secciones, submenus):
    """Primera ejecución de la sesión: recupera sección, grupo y vista desde la URL (así F5 no te manda a Inicio)."""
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


def _guardar_url(actual, submenus):
    """Deja en la URL solo la sección activa y, si la tiene, su grupo y vista."""
    qp = st.query_params
    nuevo = {"s": actual}
    if actual in submenus:
        prefijo, vistas = submenus[actual]
        g, v = _actual(prefijo, vistas)
        nuevo[f"{prefijo}_g"], nuevo[f"{prefijo}_v"] = g, v
    for k in list(qp.keys()):
        if k not in nuevo:
            del qp[k]
    for k, val in nuevo.items():
        if qp.get(k) != val:
            qp[k] = val


def navegacion(secciones, submenus=None, saltos=None):
    """Menú lateral: una fila por sección y, bajo la sección activa, sus subsecciones (grupos y vistas).

    secciones: {nombre: descripción} en el orden del menú.
    submenus:  {nombre de sección: (prefijo, {grupo: [vistas]})}; el prefijo es el de las claves de session_state
               («sl_nba» → sl_nba_grupo / sl_nba_vista_<grupo>), las mismas que lee el panel de cada deporte.
    saltos:    {bandera de session_state: (prefijo, grupo, vista)}; p. ej. el botón «Analizar» de Próximos
               levanta una bandera y el menú ya marca «Líneas» en esa misma ejecución.
    Devuelve la sección activa.
    """
    submenus = submenus or {}
    ss = st.session_state
    claves = _claves(submenus)
    if not ss.get(_URL_LISTA):
        _restaurar_url(secciones, submenus)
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
            activo = nombre == actual
            st.button(nombre, key=f"{'navon' if activo else 'navoff'}_{i}", on_click=_ir, args=(nombre,),
                      use_container_width=True)
            if activo and nombre in submenus:
                _submenu(*submenus[nombre])
    copia.update({k: ss[k] for k in claves if k in ss})
    _guardar_url(actual, submenus)
    return actual
