"""Conexión en el celular: que la página no quede rota al volver de otra aplicación.

Al minimizar el navegador del celular, el sistema corta la conexión de la página con el servidor y, al volver, Streamlit se reconecta.
En Streamlit Cloud la app vive en un marco con la dirección «…streamlit.app/~/+/», dentro de la página de Streamlit Cloud
(«…streamlit.app/»). Abierta sola en «/~/+/» (así abrían la pestaña nueva los botones «Ver»), la reconexión recibe un 404:
Streamlit muestra «Connection error · Connection failed with status 404», deja de intentar y la página queda muerta hasta
recargarla a mano.

El script, que corre en la página:
  · Si la app quedó abierta sola en «/~/+/», la pasa a la dirección pública («/?s=…»), con la misma sección.
  · Los enlaces que abren otra pestaña («Ver», «Abrir su ficha»…) llevan a la dirección pública y no a la interna.
  · Si aun así Streamlit pierde la conexión para siempre, recarga la página por la dirección pública en vez de dejar el error
    (a lo más una vez por minuto, para no recargar sin parar si el servidor no responde).

Uso (en app.py, después de rueda.activar):  conexion.activar()
"""
import streamlit as st

import movimiento

INTERNA = "/~/+"    # ruta del marco de la app en Streamlit Cloud
ESPERA_MS = 60000   # mínimo entre dos recargas o cambios de dirección automáticos en la misma pestaña

_JS = r"""
<script>
(() => {
  const W = window.parent;
  const codigo = '(' + instalar.toString() + ')();';
  if (W.__slConexionCodigo === codigo) return;   // ya instalado; si la app se actualizó con la página abierta, el nuevo reemplaza al anterior
  W.__slConexionCodigo = codigo;

  // El código se ejecuta en la página principal para que siga vivo aunque Streamlit borre el iframe o pierda la conexión.
  function instalar() {
    if (window.__slConexion) window.__slConexion.quitar();
    const INTERNA = '__INTERNA__', ESPERA = __ESPERA__;
    const nube = location.pathname.startsWith(INTERNA);

    // Dirección pública: «…/~/+/?s=…» → «…/?s=…». Las demás quedan igual.
    function publica(url) {
      let u;
      try { u = new URL(url, location.href); } catch (e) { return url; }
      if (u.origin !== location.origin || !u.pathname.startsWith(INTERNA)) return u.href;
      return u.origin + '/' + u.search + u.hash;
    }

    // A lo más un cambio automático de dirección por minuto en esta pestaña (si no se puede anotar, ninguno).
    function permitida(clave) {
      try {
        if (Date.now() - Number(sessionStorage.getItem(clave) || 0) < ESPERA) return false;
        sessionStorage.setItem(clave, String(Date.now()));
        return true;
      } catch (e) { return false; }
    }

    // 1. Abierta sola en «/~/+/»: a la dirección pública, que pasa por Streamlit Cloud y sí se reconecta.
    if (nube && window.top === window && permitida('sl_cx_publica')) {
      location.replace(publica(location.href));
      return;
    }

    const limpiar = [];
    const on = (t, ev, fn, o) => { t.addEventListener(ev, fn, o); limpiar.push(() => t.removeEventListener(ev, fn, o)); };

    // 2. Enlaces que abren otra pestaña: a la dirección pública (se cambia justo antes de abrirlos).
    if (nube) {
      const arreglar = (e) => {
        const a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
        if (!a) return;
        const destino = (a.getAttribute('target') || '').toLowerCase();
        const aparte = destino === '_blank' || destino === '_top' || e.button === 1 || e.ctrlKey || e.metaKey || e.shiftKey;
        if (!aparte) return;
        const nueva = publica(a.href);
        if (nueva !== a.href) a.setAttribute('href', nueva);
      };
      ['click', 'auxclick', 'contextmenu', 'mousedown'].forEach((ev) => on(document, ev, arreglar, true));
      on(document, 'touchstart', arreglar, { capture: true, passive: true });
    }

    // 3. Conexión perdida para siempre («Connection error»): recargar en vez de dejar la página muerta.
    function recargar() {
      if (!nube) { location.reload(); return; }
      const destino = publica(location.href);
      try { window.top.location.href = destino; } catch (e) { location.href = destino; }
    }
    function aviso() {
      if (document.getElementById('sl-reconectando')) return;
      const fondo = document.createElement('div'), texto = document.createElement('div');
      fondo.id = 'sl-reconectando';
      fondo.style.cssText = 'position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;'
        + 'background:rgba(11,16,38,.72);backdrop-filter:blur(3px)';
      texto.textContent = 'Reconectando…';
      texto.style.cssText = 'padding:12px 22px;border-radius:999px;color:#fff;font:600 15px/1.2 system-ui,sans-serif;'
        + 'background:linear-gradient(135deg,#4F46E5,#7C3AED);box-shadow:0 8px 24px rgba(0,0,0,.35)';
      fondo.appendChild(texto);
      document.body.appendChild(fondo);
    }
    const caida = () => [...document.querySelectorAll('[role="dialog"]')].some((d) => /Connection (error|failed)/i.test(d.textContent || ''));
    let tarea = 0;
    function revisar() {
      tarea = 0;
      if (document.hidden || !caida() || !permitida('sl_cx_recarga')) return;   // escondida: se revisa al volver
      aviso();
      setTimeout(recargar, 250);
    }
    const agendar = () => { if (!tarea) tarea = setTimeout(revisar, 400); };
    const mo = new MutationObserver(agendar);
    mo.observe(document.body, { childList: true, subtree: true });
    on(document, 'visibilitychange', () => { if (!document.hidden) agendar(); });
    on(window, 'online', agendar);

    window.__slConexion = { nube, publica,
      quitar() { limpiar.forEach((f) => f()); mo.disconnect(); clearTimeout(tarea); delete window.__slConexion; } };
  }

  const s = W.document.createElement('script');
  s.textContent = codigo;
  W.document.head.appendChild(s);
})();
</script>
"""


def codigo() -> str:
    """El <script> que se inyecta en la página."""
    return _JS.replace("__INTERNA__", INTERNA).replace("__ESPERA__", str(int(ESPERA_MS)))


def activar():
    """Instala el script (el propio script evita duplicarse en cada ejecución de Streamlit)."""
    with st.sidebar:
        movimiento.script(codigo())
