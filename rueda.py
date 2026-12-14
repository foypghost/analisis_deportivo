"""Clic con la ruedita: abre en una pestaña nueva del navegador lo que se apretó.

Sirve en el menú lateral, en las pestañas de cada página (Hoy, En vivo, Mañana…) y en las ligas de los próximos partidos de fútbol.
La pestaña nueva se abre con la misma dirección que usa marca.py (?s=sección y, si tiene, grupo, vista y pestaña),
así que parte directamente en lo elegido. Cada botón se reconoce por la clase que le da su `key`.

Uso (en app.py, justo después de marca.navegacion):  rueda.activar(SECCIONES, SUBMENUS, PESTANAS)
"""
import json
from urllib.parse import urlencode

import streamlit as st

import movimiento

_JS = r"""
<script>
(() => {
  const W = window.parent;
  W.__slRutas = __RUTAS__;
  const codigo = '(' + instalar.toString() + ')();';
  if (W.__slRuedaCodigo === codigo) return;   // ya instalado; si la app se actualizó con la página abierta, el nuevo reemplaza al anterior
  W.__slRuedaCodigo = codigo;

  // El código se ejecuta en la página principal para que siga vivo aunque Streamlit borre el iframe.
  function instalar() {
    if (window.__slRuedaQuitar) window.__slRuedaQuitar();

    const clave = (caja) => ((caja && [...caja.classList].find((c) => c.startsWith('st-key-'))) || '').slice(7);

    // Pestañas de una página: Hoy, En vivo, Mañana…
    function pestana(objetivo) {
      const opcion = objetivo.closest('[role="radiogroup"] label');
      if (!opcion) return null;
      const rutas = window.__slRutas['tab:' + clave(opcion.closest('[class*="st-key-"]'))];
      return rutas ? rutas[[...opcion.closest('[role="radiogroup"]').querySelectorAll('label')].indexOf(opcion)] || null : null;
    }

    // Una liga de los próximos partidos de fútbol: la misma página, solo con esa liga.
    function liga(objetivo) {
      const boton = objetivo.closest('[data-testid="stButtonGroup"] button');
      const caja = boton && boton.closest('[class*="st-key-fut_px_cols"]');
      const lista = caja && caja.querySelector('[data-ligas]');
      if (!lista) return null;
      const i = [...boton.closest('[data-testid="stButtonGroup"]').querySelectorAll('button')].indexOf(boton);
      const nombre = lista.dataset.ligas.split('|')[i];
      if (!nombre) return null;
      const consulta = new URLSearchParams(window.location.search);
      consulta.set('liga', nombre);
      return consulta.toString();
    }

    // Dirección que corresponde a lo apretado, o null si no es algo que se abra en otra pestaña.
    function ruta(objetivo) {
      if (!objetivo.closest) objetivo = objetivo.parentElement;
      if (!objetivo) return null;
      return pestana(objetivo) || liga(objetivo) || menu(objetivo);
    }

    function menu(objetivo) {
      if (!objetivo.closest('button, summary')) return null;
      const caja = objetivo.closest('[class*="st-key-nav"], [class*="st-key-sub"]');
      if (!caja) return null;
      for (const clase of caja.classList) {
        let m = clase.match(/^st-key-nav(?:off|on)m?_(\d+)$/);
        if (m) return window.__slRutas['nav:' + m[1]] || null;
        m = clase.match(/^st-key-sub(?:on|off)_(.+)$/);
        if (m) return window.__slRutas['sub:' + m[1]] || null;
      }
      return null;
    }

    // Evita el «desplazamiento automático» que activa la ruedita.
    const bajar = (e) => {
      if (e.button === 1 && ruta(e.target)) e.preventDefault();
    };

    const abrir = (e) => {
      if (e.button !== 1) return;
      const consulta = ruta(e.target);
      if (!consulta) return;
      e.preventDefault();
      e.stopPropagation();
      const url = new URL(window.location.href);
      url.search = consulta;
      url.hash = '';
      if (url.pathname.startsWith('/~/+')) url.pathname = '/';   // Streamlit Cloud: la dirección pública, no la del marco (ver conexion.py)
      window.open(url.toString(), '_blank');
    };

    // En window y no en document: así va antes que la primera versión, que no se puede quitar, y no se abren dos pestañas.
    window.addEventListener('mousedown', bajar, true);
    window.addEventListener('auxclick', abrir, true);
    window.__slRuedaQuitar = () => {
      window.removeEventListener('mousedown', bajar, true);
      window.removeEventListener('auxclick', abrir, true);
    };
  }

  const s = W.document.createElement('script');
  s.textContent = codigo;
  W.document.head.appendChild(s);
})();
</script>
"""


def _rutas(secciones, submenus, pestanas):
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
    for nombre, (vista, clave, opciones) in pestanas.items():
        base = {"s": nombre}
        if vista:
            prefijo, vistas = submenus[nombre]
            base.update({f"{prefijo}_g": next(g for g, lista in vistas.items() if vista in lista), f"{prefijo}_v": vista})
        rutas[f"tab:{clave}"] = [urlencode({**base, "d": x} if i else base) for i, x in enumerate(opciones)]   # la primera es la de siempre
    return rutas


def activar(secciones, submenus=None, pestanas=None):
    """Mismos `secciones`, `submenus` y `pestanas` que recibe marca.navegacion."""
    codigo = _JS.replace("__RUTAS__", json.dumps(_rutas(secciones, submenus or {}, pestanas or {})))
    with st.sidebar:
        movimiento.script(codigo)
