"""Capa de diseño «pulido»: una sola identidad, sobria y legible, aplicada encima de diseno.py, estilos.py y efectos.py.

Uso en app.py (siempre lo ÚLTIMO que se inyecta):
    pulido.aplicar(estilo)                 # estilo = la sección cuyo color de deporte se usa como detalle
    pulido.cabecera("NBA", "Equipos y jugadores")   # encabezado discreto de página (reemplaza la franja de balones)

Principios de diseño
  1. UN solo color de acción (índigo). El color del deporte aparece solo como detalle (punto del encabezado, marca activa del menú).
  2. Tres niveles de navegación, cada uno con su propio lenguaje visual, para que nunca se confundan:
       menú lateral  → lista con marca lateral
       grupo / vista → control segmentado (pista gris + píldora blanca)
       pestañas      → texto con subrayado
  3. Superficies blancas, bordes finos y sombras muy suaves. Nada se levanta ni brilla al pasar el mouse
     (si algo se levanta, con el mouse en su borde queda fuera, baja, vuelve a quedar dentro… y tiembla sin parar).
  4. Jerarquía tipográfica clara: títulos en minúscula/mayúscula normal, sin degradados ni mayúsculas gritadas.
  5. Se respeta prefers-reduced-motion (ya lo hace diseno.py).

IMPORTANTE: este módulo NO toca las tablas (.tabla, stDataFrame, stTable) ni redefine --indigo / --violeta, que las tablas usan.
Por eso usa sus propias variables --pl-*.
"""
import streamlit as st

try:
    import diseno
    _TEMA_INDIGO = diseno._tema_ya_es_indigo()
except Exception:  # noqa: BLE001
    _TEMA_INDIGO = False

try:
    from efectos import TEMAS
except Exception:  # noqa: BLE001
    TEMAS = {}

_CSS = """
<style>
:root {
  --pl-ink: #0F172A; --pl-texto: #334155; --pl-suave: #64748B;
  --pl-linea: #E2E8F0; --pl-borde: #D9DFEA; --pl-pista: #E8ECF4; --pl-fondo: #F5F7FB;
  --pl-acc: #4F46E5; --pl-acc-osc: #3730A3; --pl-acc-sua: #EEF0FF;
  --pl-sport: __SPORT__;
  --pl-sombra: 0 1px 2px rgba(15, 23, 42, .05), 0 6px 18px -8px rgba(15, 23, 42, .12);
}

/* ---------- Lienzo y ritmo ---------- */
html, body { background: var(--pl-fondo) !important; background-image: none !important; }
.stApp { background: transparent !important; background-image: none !important; }
.stApp::before { height: 2px !important; background: var(--pl-acc) !important; animation: none !important; opacity: .9; }
.block-container { max-width: 1240px; padding-top: 1.8rem !important; padding-bottom: 4rem; animation: none !important; }
[data-testid="stHorizontalBlock"] > div { animation: none !important; }   /* sin entradas escalonadas: nada parpadea al actualizar */
[data-testid="stCaptionContainer"] { opacity: 1; color: var(--pl-suave); }

/* ---------- Encabezado de página (reemplaza la franja de balones) ---------- */
.pl-cab { display: flex; align-items: center; gap: .55rem; margin: 0 0 .85rem; font-size: .72rem; font-weight: 700;
  letter-spacing: .14em; text-transform: uppercase; color: var(--pl-suave); }
.pl-punto { width: 8px; height: 8px; border-radius: 50%; background: var(--pl-sport); box-shadow: 0 0 0 4px color-mix(in srgb, var(--pl-sport) 18%, transparent); }
.pl-cab-d { font-weight: 500; letter-spacing: .02em; text-transform: none; font-size: .82rem; }
.pl-cab-d::before { content: "·"; margin-right: .55rem; opacity: .6; }

/* ---------- Títulos: sobrios, sin degradados ni mayúsculas ---------- */
[data-testid="stMain"] h1, [data-testid="stMain"] h2, [data-testid="stMain"] h3 {
  font-family: 'Plus Jakarta Sans', 'Inter', system-ui, sans-serif !important; text-transform: none !important;
  letter-spacing: -.022em !important; color: var(--pl-ink); background: none !important; -webkit-text-fill-color: currentColor !important;
  border: none !important; border-image: none !important; padding-left: 0 !important; animation: none !important; }
[data-testid="stMain"] h1 { font-size: 1.85rem !important; font-weight: 700 !important; line-height: 1.15 !important; }
[data-testid="stMain"] h1::after { display: none !important; }
[data-testid="stMain"] h2 { font-size: 1.3rem !important; font-weight: 700 !important; }
[data-testid="stMain"] h3 { font-size: 1.08rem !important; font-weight: 700 !important; }

/* ---------- Menú lateral ---------- */
[data-testid="stSidebar"] { background: #fff !important; background-image: none !important; border-right: 1px solid var(--pl-linea) !important; backdrop-filter: none !important; }
.marca-logo { background: var(--pl-ink) !important; box-shadow: none !important; animation: none !important; border-radius: 12px !important; }
.marca:hover .marca-logo { transform: none !important; }
.marca-nombre { color: var(--pl-ink); font-size: 1rem; }
.marca-sub { opacity: 1 !important; color: var(--pl-suave); letter-spacing: .1em !important; }
[data-testid="stSidebar"] div[role="radiogroup"] label { border-radius: 10px !important; padding: .55rem .8rem !important; font-weight: 500 !important;
  background: transparent !important; box-shadow: none !important; transform: none !important; }
[data-testid="stSidebar"] div[role="radiogroup"] label::before { display: none !important; }
[data-testid="stSidebar"] div[role="radiogroup"] label:hover { background: #F1F4FA !important; transform: none !important; }
[data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) { background: var(--pl-acc-sua) !important; box-shadow: inset 3px 0 0 var(--pl-sport) !important; }
[data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) * { color: var(--pl-acc-osc) !important; font-weight: 650; }

/* ---------- Radios: sin el circulito (se ven como botones) ---------- */
[data-testid="stRadio"] label[data-baseweb="radio"] > div:not(:has([data-testid="stMarkdownContainer"])) { display: none !important; }
/* Los radios sueltos de la página (p. ej. dentro de las tarjetas oscuras) usan el índigo sólido, sin degradado */
[data-testid="stMain"] div[role="radiogroup"] label:has(input:checked) { background: var(--pl-acc) !important; background-image: none !important; }

/* ---------- Navegación de página: control segmentado (grupo, vista, deporte en vivo) ---------- */
[data-testid="stMain"] :is(.st-key-nba_grupo, [class*="st-key-nba_vista_"], .st-key-vivo_deporte, .st-key-f_grupo, [class*="st-key-f_vista_"]) [role="radiogroup"] {
  background: var(--pl-pista) !important; border: none !important; border-radius: 12px !important; padding: 4px !important; gap: 2px !important; box-shadow: none !important; }
[data-testid="stMain"] :is(.st-key-nba_grupo, [class*="st-key-nba_vista_"], .st-key-vivo_deporte, .st-key-f_grupo, [class*="st-key-f_vista_"]) [role="radiogroup"] label {
  border-radius: 9px !important; padding: .42rem .95rem !important; background: transparent !important; box-shadow: none !important; transform: none !important; font-weight: 550; }
[data-testid="stMain"] :is(.st-key-nba_grupo, [class*="st-key-nba_vista_"], .st-key-vivo_deporte, .st-key-f_grupo, [class*="st-key-f_vista_"]) [role="radiogroup"] label:hover { background: rgba(255, 255, 255, .6) !important; }
[data-testid="stMain"] :is(.st-key-nba_grupo, [class*="st-key-nba_vista_"], .st-key-vivo_deporte, .st-key-f_grupo, [class*="st-key-f_vista_"]) [role="radiogroup"] label:has(input:checked) {
  background: #fff !important; box-shadow: 0 1px 2px rgba(15, 23, 42, .14), 0 0 0 1px rgba(15, 23, 42, .05) !important; }
[data-testid="stMain"] :is(.st-key-nba_grupo, [class*="st-key-nba_vista_"], .st-key-vivo_deporte, .st-key-f_grupo, [class*="st-key-f_vista_"]) [role="radiogroup"] label * { color: var(--pl-texto) !important; }
[data-testid="stMain"] :is(.st-key-nba_grupo, [class*="st-key-nba_vista_"], .st-key-vivo_deporte, .st-key-f_grupo, [class*="st-key-f_vista_"]) [role="radiogroup"] label:has(input:checked) * { color: var(--pl-ink) !important; font-weight: 650; }

/* ---------- Pestañas: texto con subrayado (otro nivel, otro lenguaje) ---------- */
[data-testid="stMain"] [data-baseweb="tab-list"] { background: transparent !important; border: none !important; border-bottom: 1px solid var(--pl-linea) !important;
  border-radius: 0 !important; padding: 0 !important; gap: 4px; width: 100%; box-shadow: none !important; }
[data-testid="stMain"] button[data-baseweb="tab"] { border-radius: 0 !important; background: transparent !important; box-shadow: none !important; padding: .65rem .95rem !important;
  color: var(--pl-suave); font-weight: 600; }
[data-testid="stMain"] button[data-baseweb="tab"] * { color: inherit !important; }
[data-testid="stMain"] button[data-baseweb="tab"]:hover { background: rgba(79, 70, 229, .05) !important; color: var(--pl-ink); }
[data-testid="stMain"] button[data-baseweb="tab"][aria-selected="true"] { color: var(--pl-acc-osc) !important; box-shadow: inset 0 -2px 0 var(--pl-acc) !important; }

/* ---------- Botones ---------- */
.stButton > button, .stDownloadButton > button { background: #fff !important; color: var(--pl-ink); border: 1px solid var(--pl-borde) !important; border-radius: 10px !important;
  font-weight: 600; box-shadow: 0 1px 1px rgba(15, 23, 42, .04); transform: none !important; }
.stButton > button:hover, .stDownloadButton > button:hover { background: #F8F9FD !important; border-color: var(--pl-acc) !important; color: var(--pl-acc-osc);
  box-shadow: 0 1px 2px rgba(15, 23, 42, .06) !important; transform: none !important; }
.stButton > button::after, .stDownloadButton > button::after { display: none !important; }   /* sin destello */
[data-testid="stBaseButton-primary"], button[kind="primary"] { background: var(--pl-acc) !important; color: #fff !important; border: 1px solid var(--pl-acc) !important; box-shadow: none !important; }
[data-testid="stBaseButton-primary"]:hover, button[kind="primary"]:hover { background: var(--pl-acc-osc) !important; border-color: var(--pl-acc-osc) !important; color: #fff !important;
  box-shadow: 0 4px 12px -4px rgba(55, 48, 163, .5) !important; transform: none !important; }

/* ---------- Entradas, etiquetas, interruptores ---------- */
[data-baseweb="select"] > div, [data-baseweb="input"], [data-baseweb="base-input"] { border-radius: 10px !important; border-color: var(--pl-borde) !important; }
[data-baseweb="select"] > div:hover, [data-baseweb="input"]:hover { border-color: #A5B0C8 !important; }
[data-baseweb="select"] > div:focus-within, [data-baseweb="input"]:focus-within, [data-baseweb="base-input"]:focus-within {
  border-color: var(--pl-acc) !important; box-shadow: 0 0 0 3px rgba(79, 70, 229, .16) !important; }
[data-testid="stWidgetLabel"] p, label[data-testid="stWidgetLabel"] { font-weight: 600; font-size: .86rem; }
/* El rojo por defecto de Streamlit en las etiquetas del multiselector pasa a índigo suave */
[data-baseweb="tag"] { background: var(--pl-acc-sua) !important; border-radius: 8px !important; border: 1px solid rgba(79, 70, 229, .22) !important; }
[data-baseweb="tag"] * { color: var(--pl-acc-osc) !important; }
[data-baseweb="slider"], [data-baseweb="checkbox"] { filter: __FILTRO__ !important; }

/* ---------- Tarjetas, métricas, avisos, desplegables ---------- */
[data-testid="stMetric"] { background: #fff !important; border: 1px solid var(--pl-linea) !important; border-radius: 14px !important; box-shadow: var(--pl-sombra) !important; transform: none !important; }
[data-testid="stMetric"]::before, [data-testid="stMetric"]::after { display: none !important; }
[data-testid="stMetric"]:hover { transform: none !important; box-shadow: var(--pl-sombra) !important; }
[data-testid="stMetric"]:hover [data-testid="stMetricValue"] { transform: none !important; }
[data-testid="stMetricValue"] { font-family: 'Plus Jakarta Sans', 'Inter', sans-serif !important; font-size: 1.9rem !important; font-weight: 700 !important; letter-spacing: -.02em !important; }
[data-testid="stMetricLabel"] { text-transform: none !important; letter-spacing: 0 !important; font-size: .8rem !important; color: var(--pl-suave); }
.tarjeta { background: #fff !important; border-color: var(--pl-linea) !important; box-shadow: var(--pl-sombra) !important; }
.tarjeta:hover { border-color: #C7CEE0 !important; }
.tarjeta::before { display: none !important; }
[data-testid="stExpander"] { border-radius: 12px !important; border: 1px solid var(--pl-linea) !important; background: #fff !important; }
[data-testid="stExpander"]:hover { box-shadow: none !important; }
[data-testid="stAlert"] { border-radius: 12px !important; backdrop-filter: none !important; }

/* ---------- Carga: indicador sobrio en vez del balón que bota ---------- */
[data-testid="stSpinnerIcon"] { display: block !important; }
[data-testid="stSpinner"]::before, [data-testid="stStatusWidget"]::before { content: none !important; }
</style>
"""


def aplicar(seccion=None):
    """Inyecta la capa de diseño. `seccion` solo decide el color de detalle (el del deporte)."""
    sport = TEMAS.get(seccion, {}).get("ac", "#4F46E5")
    filtro = "none" if _TEMA_INDIGO else "hue-rotate(244deg) saturate(.92)"
    st.markdown(_CSS.replace("__SPORT__", sport).replace("__FILTRO__", filtro), unsafe_allow_html=True)


def cabecera(titulo: str, detalle: str = ""):
    """Encabezado discreto de página: punto con el color del deporte + nombre en versalitas."""
    extra = f'<span class="pl-cab-d">{detalle}</span>' if detalle else ""
    st.markdown(f'<div class="pl-cab"><span class="pl-punto"></span><span>{titulo}</span>{extra}</div>', unsafe_allow_html=True)
