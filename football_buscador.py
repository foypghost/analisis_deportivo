"""Buscador de jugadores de fútbol: se escribe y los resultados aparecen debajo, uno por fila.

Cada fila muestra la cara, el nombre con su equipo, la posición y la liga con su bandera, en columnas alineadas.
Busca por nombre, apellido, equipo o liga, en cualquier orden y sin tildes («odegaard arsenal»).

Uso (en football_lineas._seccion_jugador):  jug = buscador(mundo)
"""
from html import escape as _e

import streamlit as st

import football_lineas as fl
import football_rostros as rostros
import movimiento
from football_proximos import _PAIS_ISO, _nombre_corto

_MAX = 8   # filas visibles

_CSS = """<style>
.st-key-ff_bj{gap:18px !important;margin:2px 0 18px;padding:24px 24px 24px;border-radius:20px;
  background:#0d3a2b url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 520 420' fill='none' stroke='%23fff' stroke-opacity='.055' stroke-width='2'%3E%3Cpath d='M260 0v420'/%3E%3Ccircle cx='260' cy='120' r='96'/%3E%3C/svg%3E") no-repeat right -120px top 0/520px 420px;
  box-shadow:0 26px 44px -34px rgba(6,38,27,.85)}
.st-key-ff_bj [data-testid="stMarkdownContainer"]{margin-bottom:0 !important}
.bj-t h2{margin:0;padding:0;font-size:1.55rem;line-height:1.15;font-weight:800;letter-spacing:-.005em !important;color:#fff}
.bj-t p{margin:6px 0 0 !important;font-size:.88rem;line-height:1.4;color:#a3c4b4}
/* ---- el campo y los resultados son una sola hoja blanca ---- */
.st-key-ff_bj_hoja{container-type:inline-size;gap:0 !important;overflow:hidden;border-radius:14px;background:#fff}
.st-key-ff_bj_hoja:focus-within{box-shadow:0 0 0 3px rgba(150,214,182,.55)}
.st-key-ff_jug_q :is([data-testid="stTextInputRootElement"],[data-baseweb="input"],[data-baseweb="base-input"]){height:56px !important;border:0 !important;border-radius:0 !important;
  background:transparent !important;box-shadow:none !important;outline:0 !important}
.st-key-ff_jug_q input{height:56px !important;padding:0 20px 0 54px !important;font-size:1.05rem !important;color:#14241c !important;-webkit-text-fill-color:#14241c;caret-color:#12684a;
  background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%2312684a' stroke-width='2' stroke-linecap='round'%3E%3Ccircle cx='11' cy='11' r='6.5'/%3E%3Cpath d='M16 16l4.5 4.5'/%3E%3C/svg%3E") no-repeat 20px 50%/22px !important}
.st-key-ff_jug_q input::placeholder{color:#6b7b72 !important;-webkit-text-fill-color:#6b7b72;opacity:1}
.st-key-ff_jug_q [data-testid="InputInstructions"]{display:none}
/* con el campo vacío no quedan resultados a la vista, aunque la página siga cargando al jugador elegido */
.st-key-ff_bj_hoja:has(input:placeholder-shown) :is([class*="st-key-ff_bj_r"],.bj-pie){display:none}
/* ---- un jugador por fila: toda la fila se puede apretar ---- */
[class*="st-key-ff_bj_r"]{position:relative;gap:0 !important;border-top:1px solid #e8eeea}
[class*="st-key-ff_bj_r"]:hover,[class*="st-key-ff_bj_r"]:has(button:focus-visible){background:#eef6f1}
[class*="st-key-ff_bj_r"]:has(button:focus-visible){box-shadow:inset 3px 0 0 #12684a}
.bj,.bj-pie{font-family:'Inter',system-ui,sans-serif}
.bj{display:grid;grid-template-columns:48px minmax(0,1fr) 130px 200px;align-items:center;gap:16px;padding:9px 20px;color:#5c6c63;font-size:.86rem;line-height:1.3}
.bj .ro{width:48px;height:48px}
.bj b{display:block;font-size:1rem;font-weight:600;color:#14241c;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bj small{display:flex;align-items:center;gap:7px;margin-top:2px;font-size:.84rem}.bj small img{flex:none;width:17px;height:17px;object-fit:contain}
.bj small span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bj-l{display:flex;align-items:center;gap:9px;min-width:0}.bj-l img{flex:none;width:20px;height:14px;object-fit:cover;border-radius:2px}
.bj-l span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
[class*="st-key-ff_bj_b"]{position:absolute !important;inset:0;width:100% !important;height:100% !important}
[class*="st-key-ff_bj_b"] :is(.stButton,button,[data-testid="stTooltipHoverTarget"]){width:100% !important;height:100% !important;min-height:0 !important}
[class*="st-key-ff_bj_b"] button{opacity:0 !important;cursor:pointer;transform:none !important}
.bj-pie{padding:13px 20px 14px;border-top:1px solid #e8eeea;font-size:.84rem;color:#5c6c63}
@container (max-width:660px){.bj{grid-template-columns:48px minmax(0,1fr) auto;gap:13px}.bj-l{display:none}}
@media(max-width:640px){.st-key-ff_bj{padding:20px 14px 14px;border-radius:16px;gap:14px !important}.bj-t h2{font-size:1.3rem}.bj,.bj-pie{padding-left:14px;padding-right:14px}
  .st-key-ff_jug_q input{padding-left:46px !important;background-position:14px 50% !important}}
/* ---- buscador y ficha en UNA sola tarjeta (football_lineas._seccion_jugador): el fondo índigo de la ficha (ficha_linea._CSS_CAJA),
   el buscador arriba en cristal oscuro y una raya fina que lo separa de los controles ---- */
.st-key-ff_jug_todo{container:ffjug/inline-size;position:relative;gap:0 !important;margin:2px 0 14px;padding:24px 26px 18px;overflow:hidden;border-radius:26px;
  border:1px solid rgba(165,180,252,.24);
  background:radial-gradient(760px 320px at 0% 0%,rgba(99,102,241,.40),transparent 62%),radial-gradient(700px 360px at 100% 100%,rgba(139,92,246,.32),transparent 62%),
    radial-gradient(520px 260px at 100% 0%,rgba(56,189,248,.12),transparent 65%),linear-gradient(160deg,#0f172a 0%,#1e1b4b 55%,#2b1d66 100%);
  box-shadow:0 26px 60px -20px rgba(30,27,75,.65),inset 0 2px 0 rgba(255,255,255,.07)}
.st-key-ff_jug_todo::before{content:"";position:absolute;left:0;right:0;top:0;height:3px;z-index:1;pointer-events:none;
  background:linear-gradient(90deg,#6366f1 0%,#8b5cf6 55%,#38bdf8 100%)}
.st-key-ff_jug_todo .st-key-ff_bj{gap:14px !important;margin:0;padding:0 0 22px;border-radius:0;border-bottom:1px solid rgba(255,255,255,.1);background:none;box-shadow:none}
.st-key-ff_jug_todo:not(:has([class*="_caja"],.fl-sk)) .st-key-ff_bj{padding-bottom:6px;border-bottom:0}
.st-key-ff_jug_todo .bj-t h2{font-size:1.45rem}
.st-key-ff_jug_todo .bj-t p{color:rgba(226,232,255,.62)}
.st-key-ff_jug_todo .st-key-ff_bj_hoja{border-radius:14px;background:rgba(255,255,255,.05);box-shadow:inset 0 0 0 1px rgba(255,255,255,.16);transition:box-shadow .2s ease}
.st-key-ff_jug_todo .st-key-ff_bj_hoja:hover{box-shadow:inset 0 0 0 1px rgba(165,180,252,.5)}
.st-key-ff_jug_todo .st-key-ff_bj_hoja:focus-within{box-shadow:inset 0 0 0 1px #a5b4fc,0 0 0 3px rgba(165,180,252,.28),0 0 18px rgba(139,92,246,.35)}
.st-key-ff_jug_todo .st-key-ff_jug_q input{height:52px !important;color:#eef0ff !important;-webkit-text-fill-color:#eef0ff;caret-color:#a5b4fc;
  background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23a5b4fc' stroke-width='2' stroke-linecap='round'%3E%3Ccircle cx='11' cy='11' r='6.5'/%3E%3Cpath d='M16 16l4.5 4.5'/%3E%3C/svg%3E") no-repeat 20px 50%/21px !important}
.st-key-ff_jug_todo .st-key-ff_jug_q :is([data-testid="stTextInputRootElement"],[data-baseweb="input"],[data-baseweb="base-input"]){height:52px !important}
.st-key-ff_jug_todo .st-key-ff_jug_q input::placeholder{color:rgba(226,232,255,.5) !important;-webkit-text-fill-color:rgba(226,232,255,.5)}
.st-key-ff_jug_todo [class*="st-key-ff_bj_r"]{border-top-color:rgba(255,255,255,.08)}
.st-key-ff_jug_todo [class*="st-key-ff_bj_r"]:hover,.st-key-ff_jug_todo [class*="st-key-ff_bj_r"]:has(button:focus-visible){background:rgba(255,255,255,.06)}
.st-key-ff_jug_todo [class*="st-key-ff_bj_r"]:has(button:focus-visible){box-shadow:inset 3px 0 0 #a5b4fc}
.st-key-ff_jug_todo .bj{color:rgba(226,232,255,.6)}
.st-key-ff_jug_todo .bj b{color:#fff}
.st-key-ff_jug_todo .bj .ro{background-color:#e3e6fb}
.st-key-ff_jug_todo .bj-pie{border-top-color:rgba(255,255,255,.08);color:rgba(226,232,255,.6)}
@media(max-width:640px){.st-key-ff_jug_todo{padding:20px 14px 14px;border-radius:18px}.st-key-ff_jug_todo .st-key-ff_bj{padding-bottom:18px}
  .st-key-ff_jug_todo .bj-t h2{font-size:1.25rem}.st-key-ff_jug_todo .st-key-ff_jug_q input{background-position:14px 50% !important}}
</style>"""

# Streamlit solo envía el texto al apretar Enter: esto lo aprieta solo al dejar de escribir. Con las flechas se recorren los resultados.
_JS = r"""
<script>
(() => {
  const W = window.parent, codigo = '(' + instalar.toString() + ')();';
  if (W.__bjCodigo === codigo) return;   // ya instalado
  W.__bjCodigo = codigo;

  // El código se ejecuta en la página principal para que siga vivo aunque Streamlit borre el iframe.
  function instalar() {
    if (window.__bjQuitar) window.__bjQuitar();
    let espera;
    const campo = () => document.querySelector('.st-key-ff_jug_q input');
    const escribir = (e) => {
      if (e.target !== campo() || e.isComposing) return;
      clearTimeout(espera);
      espera = setTimeout(() => ['keydown', 'keypress'].forEach((tipo) => e.target.dispatchEvent(
        new KeyboardEvent(tipo, {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, charCode: tipo === 'keypress' ? 13 : 0, bubbles: true, cancelable: true}))), 220);
    };
    const flechas = (e) => {
      if (!['ArrowDown', 'ArrowUp', 'Escape'].includes(e.key)) return;
      const lista = [campo(), ...document.querySelectorAll('[class*="st-key-ff_bj_b"] button')];
      const i = lista.indexOf(document.activeElement);
      if (i < 0 || !lista[0]) return;
      const nuevo = e.key === 'Escape' ? lista[0] : lista[i + (e.key === 'ArrowDown' ? 1 : -1)];
      if (!nuevo) return;
      e.preventDefault();
      nuevo.focus();
    };
    document.addEventListener('input', escribir, true);
    document.addEventListener('keydown', flechas, true);
    window.__bjQuitar = () => {
      document.removeEventListener('input', escribir, true);
      document.removeEventListener('keydown', flechas, true);
    };
  }

  const s = W.document.createElement('script');
  s.textContent = codigo;
  W.document.head.appendChild(s);
})();
</script>
"""


def buscar(mundo, texto):
    """Jugadores que calzan con lo escrito, del más al menos parecido: primero por nombre, después por equipo o liga.
    A igual parecido, primero las ligas principales (el orden de ESPN_LIGA)."""
    palabras = [f" {p}" for p in fl.texto_busqueda(texto).split()]
    if not palabras:
        return []
    orden = {liga: i for i, liga in enumerate(fl.ESPN_LIGA)}
    frase, out = "".join(palabras), []
    for j in mundo:
        nombre, resto = j["busca"]
        fuera = [p for p in palabras if p not in nombre]
        if fuera and any(p not in resto for p in fuera):
            continue
        nivel = 2 + len(fuera) if fuera else 0 if frase in nombre else 1
        out.append((nivel, orden.get(j["liga_n"], 999), nombre, j))
    out.sort(key=lambda x: x[:3])
    return [x[3] for x in out]


def _fila(j):
    escudo = f'<img src="{_e(j["logo"])}" alt="">' if j["logo"] else ""
    iso = _PAIS_ISO.get(j["liga"].split(".")[0])
    bandera = f'<img src="https://flagcdn.com/w40/{iso}.png" alt="">' if iso else ""
    return (f'<div class="bj">{rostros.circulo(j["foto"])}<div><b>{_e(j["nombre"])}</b><small>{escudo}<span>{_e(j["equipo"])}</span></small></div><span>{fl.posicion(j["pos"])}</span>'
            f'<div class="bj-l">{bandera}<span>{_e(_nombre_corto(j["liga_n"]) if iso else j["liga_n"])}</span></div></div>')


def elegir(j):
    """Deja a este jugador como el elegido y vacía el buscador."""
    st.session_state.update(ff_jug_sel=(j["jid"], j["team_id"]), ff_jug_q="", ff_jug_ir=True)


@st.fragment
def _panel(mundo):
    if st.session_state.pop("ff_jug_ir", False):
        st.rerun()   # se eligió un jugador: hay que repintar también lo que va debajo del buscador
    with st.container(key="ff_bj"):
        total, ligas = f"{len(mundo):,}".replace(",", "."), len({j["liga"] for j in mundo})
        st.markdown(f'<div class="bj-t"><h2>Estadísticas de un jugador</h2><p>Busca entre {total} jugadores de {ligas} ligas. '
                    f'Verás sus últimos {fl.MAX_PJ} partidos de liga.</p></div>', unsafe_allow_html=True)
        with st.container(key="ff_bj_hoja"):
            texto = st.text_input("Buscar jugador", key="ff_jug_q", placeholder="Nombre, apellido o equipo", label_visibility="collapsed")
            if not texto.strip():
                return
            hallados = buscar(mundo, texto)
            for n, j in enumerate(hallados[:_MAX]):
                with st.container(key=f"ff_bj_r{n}"):
                    st.markdown(_fila(j), unsafe_allow_html=True)
                    st.button(f"Ver a {j['nombre']}, {j['equipo']}", key=f"ff_bj_b{n}", on_click=elegir, args=(j,), use_container_width=True)
            if not hallados:
                st.markdown('<div class="bj-pie">Ningún jugador calza con eso. Prueba solo con el apellido.</div>', unsafe_allow_html=True)
            elif len(hallados) > _MAX:
                st.markdown(f'<div class="bj-pie">Hay {len(hallados) - _MAX} más. Agrega el apellido o el equipo para acotar.</div>', unsafe_allow_html=True)


def buscador(mundo):
    """Dibuja el buscador y devuelve el jugador elegido (None si todavía no hay)."""
    st.markdown(rostros.CSS + _CSS, unsafe_allow_html=True)
    movimiento.script(_JS)
    _panel(mundo)
    sel = st.session_state.get("ff_jug_sel")
    return next((j for j in mundo if (j["jid"], j["team_id"]) == sel), None)
