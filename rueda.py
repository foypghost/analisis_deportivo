"""Clic con la ruedita en el menú lateral: abre esa sección o subsección en una pestaña nueva.

La pestaña nueva se abre con la misma dirección que usa marca.py (?s=sección y, si tiene, grupo y vista),
así que parte directamente en lo elegido. Cada botón se reconoce por la clase que le da su `key` en marca.py.

Uso (en app.py, justo después de marca.navegacion):  rueda.activar(SECCIONES, SUBMENUS)
"""
import json
from urllib.parse import urlencode

import streamlit as st  # noqa: F401
import streamlit.components.v1 as components

_JS = r"""
<script>
(() => {
  const W = window.parent;
  W.__slRutas = __RUTAS__;
  if (W.__slRueda) return;   // se instala una sola vez por pestaña

  // El código se ejecuta en la página principal para que siga vivo aunque Streamlit borre el iframe.
  function instalar() {
    window.__slRueda = true;

    // Dirección que corresponde al botón apretado, o null si no es del menú.
    function ruta(objetivo) {
      if (!objetivo.closest) objetivo = objetivo.parentElement;
      if (!objetivo || !objetivo.closest('button')) return null;
      const caja = objetivo.closest('[class*="st-key-nav"], [class*="st-key-sub"]');
      if (!caja) return null;
      for (const clase of caja.classList) {
        let m = clase.match(/^st-key-nav(?:off|offm|on|mon|moc)_(\d+)$/);
        if (m) return window.__slRutas['nav:' + m[1]] || null;
        m = clase.match(/^st-key-sub(?:on|off)_(.+)$/);
        if (m) return window.__slRutas['sub:' + m[1]] || null;
      }
      return null;
    }

    // Evita el «desplazamiento automático» que activa la ruedita.
    document.addEventListener('mousedown', (e) => {
      if (e.button === 1 && ruta(e.target)) e.preventDefault();
    }, true);

    document.addEventListener('auxclick', (e) => {
      if (e.button !== 1) return;
      const consulta = ruta(e.target);
      if (!consulta) return;
      e.preventDefault();
      e.stopPropagation();
      const url = new URL(window.location.href);
      url.search = consulta;
      url.hash = '';
      window.open(url.toString(), '_blank');
    }, true);
  }

  const s = W.document.createElement('script');
  s.textContent = '(' + instalar.toString() + ')();';
  W.document.head.appendChild(s);
})();
</script>
"""


def _rutas(secciones, submenus):
    """{identificador del botón: parámetros de la dirección}, con los mismos índices que usa marca.navegacion."""
    rutas = {}
    for i, nombre in enumerate(secciones):
        rutas[f"nav:{i}"] = urlencode({"s": nombre})
        if nombre not in submenus:
            continue
        prefijo, vistas = submenus[nombre]
        for gi, (grupo, lista) in enumerate(vistas.items()):
            for vi, vista in enumerate(lista):
                rutas[f"sub:{prefijo}_{gi}_{vi}"] = urlencode(
                    {"s": nombre, f"{prefijo}_g": grupo, f"{prefijo}_v": vista})
    return rutas


def activar(secciones, submenus=None):
    """Mismos `secciones` y `submenus` que recibe marca.navegacion."""
    codigo = _JS.replace("__RUTAS__", json.dumps(_rutas(secciones, submenus or {})))
    with st.sidebar:
        components.html(codigo, height=0)
