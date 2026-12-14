"""Íconos de línea en lugar de emojis, en toda la página.

    iconos.aplicar()        en cada ejecución (app.py), después de movimiento.aplicar

Cómo funciona: el código sigue escribiendo emojis («🎯 Líneas», «📅 Próximos»…). Un script en el navegador los cambia al
dibujarse por un ícono de línea de «Material Symbols Rounded», la fuente de íconos que Streamlit ya carga. El color es un
índigo que se mezcla con el del texto: lavanda sobre los paneles azules, índigo más fuerte sobre fondo claro.
Así no cambia ningún texto de Python, y siguen igual:
  · las URLs (?sl_f_v=📅 Próximos);
  · las claves y opciones de los botones;
  · lo guardado en el Historial;
  · las pruebas.

Solo tienen color propio los emojis cuyo color ES el dato:
  · tarjetas 🟨 🟥 🟩;
  · puntos de estado 🔴 🟡 🟢 ⚪;
  · acierto ✅ y fallo ❌.

El ícono va en una etiqueta propia (<sl-i>), así los estilos de la app para <span> no lo achican ni lo pintan.
Para no romper React (Streamlit), el script no saca de la página los textos que React conoce:
  · deja en el texto original la parte de antes del primer emoji;
  · pone detrás de él el ícono y el resto;
  · si React cambia o quita ese texto, el script borra lo que agregó y vuelve a empezar.

También cambia los emojis de los marcos de la misma página (components.html / st.iframe, p. ej. el botón de
notificaciones): les pasa la fuente de íconos con su dirección completa.

Tablas: diseno.py ya dibuja casi todas las de st.dataframe como HTML, y ahí el script cambia los emojis como en el
resto. Las que quedan en la cuadrícula de Streamlit (muy grandes o con selección de filas) van en un <canvas>, donde no
caben íconos: diseno.py las pasa antes por tabla_plana() → texto_plano(): emojis fuera, puntos de color → «●», ✅ → «✓»,
❌ → «✗». Solo cambia lo que se muestra: el DataFrame original no se toca.
"""
from __future__ import annotations

import json
import re
import zlib

import streamlit as st

# emoji (sin el selector U+FE0F) → (ícono de Material Symbols, tono)
#   tono "" = índigo de la página · "ve" verde · "ro" rojo · "am" amarillo · "ne" color del texto
#   "_punto" y "_tarjeta" no son de la fuente: los dibuja el CSS (un punto y una tarjeta de color)
MAPA: dict[str, tuple[str, str]] = {
    # resultado y estado
    "✅": ("check_circle", "ve"), "❌": ("cancel", "ro"),
    "🔴": ("_punto", "ro"), "🟡": ("_punto", "am"), "🟢": ("_punto", "ve"), "🟠": ("_punto", "am"), "🔵": ("_punto", ""),
    "⚪": ("_punto", "ne"),
    "🟨": ("_tarjeta", "am"), "🟥": ("_tarjeta", "ro"), "🟩": ("_tarjeta", "ve"),
    "⚠": ("warning", ""), "🚫": ("block", ""), "⛔": ("block", ""), "🛑": ("sports", ""),
    "❓": ("help", ""), "❔": ("help", ""), "ℹ": ("info", ""), "💡": ("lightbulb", ""),
    # deportes
    "⚽": ("sports_soccer", ""), "🏀": ("sports_basketball", ""), "🎾": ("sports_tennis", ""), "🏒": ("sports_hockey", ""),
    "🥅": ("grid_on", ""), "🏁": ("sports_score", ""), "🏆": ("emoji_events", ""), "🏟": ("stadium", ""),
    "🥇": ("counter_1", ""), "🥈": ("counter_2", ""), "🥉": ("counter_3", ""), "👑": ("crown", ""),
    "🆚": ("compare_arrows", ""), "⚔": ("swords", ""), "🛡": ("shield", ""), "🧱": ("lock", ""),
    "👟": ("steps", ""), "🦶": ("footprint", ""), "🦵": ("directions_walk", ""), "🧤": ("back_hand", ""),
    "🖐": ("front_hand", ""), "🥷": ("sports_kabaddi", ""), "💪": ("fitness_center", ""), "💨": ("air", ""),
    "🅰": ("share", ""), "🤝": ("handshake", ""), "🎯": ("target", ""), "📐": ("rounded_corner", ""), "📏": ("straighten", ""),
    "🃏": ("style", ""),
    # salud
    "🩹": ("healing", ""), "🤕": ("personal_injury", ""), "🚑": ("ambulance", ""), "🏥": ("local_hospital", ""),
    "🩺": ("stethoscope", ""), "😴": ("bedtime", ""),
    # datos y tendencia
    "📊": ("bar_chart", ""), "📈": ("trending_up", ""), "📉": ("trending_down", ""), "🎲": ("casino", ""),
    "🧮": ("calculate", ""), "🧪": ("science", ""), "🔮": ("insights", ""), "🧠": ("psychology", ""),
    "🤖": ("smart_toy", ""), "⚖": ("balance", ""), "💰": ("payments", ""), "🎫": ("confirmation_number", ""),
    "🔥": ("local_fire_department", ""), "🧊": ("ac_unit", ""), "⚡": ("bolt", ""), "✨": ("auto_awesome", ""),
    "⭐": ("star", ""), "🎉": ("celebration", ""), "🌊": ("waves", ""), "☁": ("cloud", ""),
    # tiempo
    "📅": ("calendar_month", ""), "🗓": ("calendar_month", ""), "⏱": ("timer", ""), "🕐": ("schedule", ""),
    "⏰": ("alarm", ""), "⏳": ("hourglass_empty", ""), "⌛": ("hourglass_empty", ""),
    "⏸": ("pause", ""), "⏹": ("stop", ""), "⏭": ("skip_next", ""), "↩": ("undo", ""),
    "🔄": ("sync", ""), "🔁": ("sync_alt", ""), "♻": ("recycling", ""),
    # lugares y personas
    "🏠": ("home", ""), "✈": ("flight", ""), "🌍": ("public", ""), "🌎": ("public", ""), "🌏": ("public", ""),
    "🧭": ("explore", ""), "🚩": ("flag", ""), "🏳": ("flag", ""), "👤": ("person", ""), "🧍": ("accessibility_new", ""),
    "👥": ("groups", ""), "👁": ("visibility", ""),
    # herramientas y archivos
    "🔔": ("notifications", ""), "🔕": ("notifications_off", ""), "🔊": ("volume_up", ""), "🔇": ("volume_off", ""),
    "🎤": ("mic", ""), "🎙": ("mic", ""), "🗣": ("record_voice_over", ""), "📡": ("sensors", ""), "📺": ("live_tv", ""),
    "📸": ("photo_camera", ""), "📷": ("photo_camera", ""), "🎬": ("movie", ""), "🖼": ("image", ""),
    "📋": ("assignment", ""), "📁": ("folder", ""), "📦": ("inventory_2", ""), "📭": ("inbox", ""), "📌": ("push_pin", ""),
    "💾": ("save", ""), "🗑": ("delete", ""), "🔗": ("link", ""), "🔑": ("key", ""), "🔎": ("search", ""), "🔍": ("search", ""),
    "🛠": ("build", ""), "🔧": ("build", ""), "⚙": ("settings", ""), "🧹": ("cleaning_services", ""), "✍": ("edit", ""),
    "💬": ("chat", ""), "❤": ("favorite", ""),
    "⬇": ("download", ""), "⬆": ("arrow_upward", ""), "➕": ("add", ""), "➖": ("remove", ""),
}

# Los que tienen color: en una tabla (texto plano) quedan como símbolo de texto en vez de desaparecer
_PLANO = {"✅": "✓", "❌": "✗", "🔴": "●", "🟡": "●", "🟢": "●", "🟠": "●", "🔵": "●", "⚪": "○",
          "🟨": "▮", "🟥": "▮", "🟩": "▮", "🥇": "1.º", "🥈": "2.º", "🥉": "3.º"}

_RE = re.compile("(?:" + "|".join(re.escape(k) for k in sorted(MAPA, key=len, reverse=True)) + ")\ufe0f?")


def texto_plano(s):
    """Para lo que no admite íconos (celdas de st.dataframe): «🔴 En vivo» → «● En vivo», «🎯 Líneas» → «Líneas»."""
    if not isinstance(s, str) or not _RE.search(s):
        return s

    def cambio(m):
        e = m.group().replace("\ufe0f", "")
        return _PLANO[e] if e in _PLANO else ""
    t = _RE.sub(cambio, s)
    return re.sub(r"^\s+|(?<=\s)\s+", "", t) if t != s else t


_CSS = """
.sl-ic{display:inline-block;box-sizing:content-box;width:1em;height:1em;overflow:hidden;line-height:1;vertical-align:-.17em;
  margin:0 .06em;text-align:center;font-family:"Material Symbols Rounded" !important;font-size:1.14em;font-weight:400 !important;
  font-style:normal !important;letter-spacing:normal !important;text-transform:none !important;text-decoration:none !important;
  white-space:nowrap;word-wrap:normal;direction:ltr;font-feature-settings:"liga" !important;-webkit-font-smoothing:antialiased;
  font-variation-settings:"FILL" 0,"wght" 300,"GRAD" 0,"opsz" 20;-webkit-user-select:none;user-select:none;pointer-events:none;
  color:#8b93f6;color:color-mix(in oklab,currentColor 30%,#818cf8)}
.sl-ic.ve{color:#22c55e}.sl-ic.ro{color:#ef4444}.sl-ic.am{color:#eab308}.sl-ic.ne{color:inherit}
.sl-ic.sl-pt{width:.56em;height:.56em;font-size:1em;border-radius:50%;background:currentColor;vertical-align:.04em;margin:0 .14em}
.sl-ic.sl-pt.ne{background:transparent;box-shadow:inset 0 0 0 1.5px currentColor}
.sl-ic.sl-tj{width:.5em;height:.7em;font-size:1em;border-radius:.1em;vertical-align:-.06em;margin:0 .16em;
  background:color-mix(in srgb,currentColor 42%,transparent);box-shadow:inset 0 0 0 1.5px currentColor;transform:rotate(7deg)}
"""

_JS = r"""
<script>
(function () {
  const P = window.parent, D = P && P.document, V = __V__;
  if (!P || !D || !D.body) return;
  if (P.__slic && P.__slic.v === V) return;                      // ya instalado: no se duplica en cada ejecución
  if (P.__slic && P.__slic.destroy) { try { P.__slic.destroy(); } catch (e) {} }

  const MAPA = __MAPA__;
  const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const ALT = '(?:' + Object.keys(MAPA).sort((a, b) => b.length - a.length).map(esc).join('|') + ')';
  const RE = new RegExp(ALT + '\\uFE0F?', 'gu'), HAY = new RegExp(ALT, 'u'), QUITA = new RegExp(ALT + '\\uFE0F?\\s?', 'gu');
  const NO = /^(SCRIPT|STYLE|TEXTAREA|INPUT|SELECT|OPTION|TITLE|NOSCRIPT|CODE|PRE|CANVAS)$/, SVG = 'http://www.w3.org/2000/svg';

  const css = D.createElement('style'); css.id = 'sl-ic-css'; css.textContent = __CSS__; D.head.appendChild(css);

  // texto de React → lo que dejamos en él / su valor original / lo que pusimos detrás
  const puesto = new WeakMap(), orig = new WeakMap(), extras = new WeakMap(), vivos = new Set();

  function fuera(el) {
    for (let p = el; p && p.nodeType === 1; p = p.parentElement) {
      if (NO.test(p.tagName) || p.tagName === 'SL-I' || p.namespaceURI === SVG || p.isContentEditable) return true;
    }
    return false;
  }
  function icono(e) {
    const d = MAPA[e], s = D.createElement('sl-i');   // etiqueta propia: las reglas de la app para <span> no la tocan
    s.className = 'sl-ic' + (d[0] === '_punto' ? ' sl-pt' : d[0] === '_tarjeta' ? ' sl-tj' : '') + (d[1] ? ' ' + d[1] : '');
    s.setAttribute('aria-hidden', 'true');
    if (d[0][0] !== '_') s.textContent = d[0];
    return s;
  }
  function soltar(t) {
    const xs = extras.get(t); if (xs) xs.forEach(n => n.remove());
    extras.delete(t); puesto.delete(t); orig.delete(t); vivos.delete(t);
  }
  function tratar(t) {
    let v = t.nodeValue;
    if (puesto.has(t)) {
      if (v === puesto.get(t)) {                                   // es lo que dejamos: ¿siguen los íconos justo detrás?
        const xs = extras.get(t);
        if (xs && xs.length && t.nextSibling === xs[0]) return;
        v = orig.get(t);                                           // React lo movió: se rehace desde el original
      }
      soltar(t);                                                   // React escribió otro texto: fuera lo de antes
    }
    if (!v || !HAY.test(v)) return;
    const par = t.parentNode; if (!par || fuera(par)) return;
    RE.lastIndex = 0;
    const nodos = []; let m, i = 0, antes = null;
    while ((m = RE.exec(v))) {
      const txt = v.slice(i, m.index);
      if (antes === null) antes = txt; else if (txt) nodos.push(D.createTextNode(txt));
      nodos.push(icono(m[0].replace('\ufe0f', '')));
      i = m.index + m[0].length;
    }
    if (antes === null) return;
    if (i < v.length) nodos.push(D.createTextNode(v.slice(i)));
    orig.set(t, v); puesto.set(t, antes); extras.set(t, nodos); vivos.add(t);
    t.nodeValue = antes; t.after(...nodos);
  }
  function atributos(el) {                                         // los globitos del navegador no muestran íconos: sin emoji
    for (const a of ['title', 'placeholder']) {
      const v = el.getAttribute(a);
      if (v && HAY.test(v)) el.setAttribute(a, v.replace(QUITA, '').trim());
    }
  }
  function recorrer(r) {
    if (r.nodeType === 3) { tratar(r); return; }
    if (r.nodeType !== 1) return;
    if (r.tagName === 'IFRAME') { marco(r); return; }
    if (fuera(r)) return;
    atributos(r);
    const w = r.ownerDocument.createTreeWalker(r, NodeFilter.SHOW_TEXT, { acceptNode: n => (HAY.test(n.nodeValue) ? 1 : 3) });
    const lista = []; while (w.nextNode()) lista.push(w.currentNode);
    lista.forEach(tratar);
    r.querySelectorAll('[title],[placeholder]').forEach(atributos);
    r.querySelectorAll('iframe').forEach(marco);
  }

  const obs = [], quitar = [];
  function vigilar(doc) {
    const mo = new MutationObserver(recs => {
      for (const r of recs) {
        if (r.type === 'childList') {
          r.removedNodes.forEach(n => { if (n.nodeType === 3 && vivos.has(n) && !n.isConnected) soltar(n); });
          r.addedNodes.forEach(n => { if (n.isConnected) recorrer(n); });
        } else if (r.type === 'characterData') { if (r.target.isConnected) tratar(r.target); }
        else if (r.target.nodeType === 1) atributos(r.target);
      }
      mo.takeRecords();                                            // lo que cambiamos nosotros no se vuelve a mirar
      if (vivos.size > 4000) vivos.forEach(t => { if (!t.isConnected) soltar(t); });
    });
    mo.observe(doc.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['title', 'placeholder'] });
    obs.push(mo);
  }

  // Marcos de la misma página (components.html / st.iframe): no tienen la fuente de íconos; se la pasamos con su dirección completa
  let fuente = null;
  function urlFuente() {
    if (fuente !== null) return fuente;
    fuente = '';
    for (const h of D.styleSheets) {
      let rs; try { rs = h.cssRules; } catch (e) { continue; }
      for (const r of rs) {
        if (r.type === 5 && /Material Symbols Rounded/.test(r.style.getPropertyValue('font-family'))) {
          const m = /url\(["']?([^"')]+)/.exec(r.style.getPropertyValue('src'));
          if (m) { fuente = new URL(m[1], h.href || D.baseURI).href; return fuente; }
        }
      }
    }
    return fuente;
  }
  function marco(f) {
    if (f.__slic || (f.getAttribute('srcdoc') || '').startsWith('<!--pl-oculto-->')) return;   // los marcos de scripts no se ven
    f.__slic = 1;
    const ir = () => {                                             // al cargar (cada vez que Streamlit cambia su contenido)
      let d; try { d = f.contentDocument; } catch (e) { return; }  // de otro sitio (p. ej. un video): no se puede tocar
      if (!d || !d.body || d.__slic) return;
      d.__slic = 1;
      const u = urlFuente(), st = d.createElement('style');
      st.textContent = (u ? '@font-face{font-family:"Material Symbols Rounded";font-style:normal;font-weight:400;font-display:block;src:url("' + u + '") format("woff2")}' : '') + __CSS__;
      d.head.appendChild(st); quitar.push(st);
      recorrer(d.body); vigilar(d);
    };
    f.addEventListener('load', ir); quitar.push({ remove() { f.removeEventListener('load', ir); delete f.__slic; } });
    ir();
  }

  recorrer(D.body);
  vigilar(D);

  P.__slic = { v: V, destroy() {
    obs.forEach(o => o.disconnect());
    vivos.forEach(t => { const o = orig.get(t); soltar(t); if (o !== undefined) t.nodeValue = o; });
    quitar.forEach(n => n.remove()); css.remove(); delete P.__slic;
  } };
})();
</script>
"""


def _script() -> str:
    mapa = json.dumps({k: list(v) for k, v in MAPA.items()})
    css = json.dumps(" ".join(_CSS.split()))
    js = _JS.replace("__MAPA__", mapa).replace("__CSS__", css)
    return js.replace("__V__", str(zlib.crc32(js.encode("utf-8"))))


_SCRIPT = _script()


def tabla_plana(data, kwargs):
    """Copia de un DataFrame con texto_plano() en sus textos y en los nombres de columna (y en column_config /
    column_order, para que sigan apuntando a las mismas columnas). Lo que no es un DataFrame pasa igual."""
    import pandas as pd
    if not isinstance(data, pd.DataFrame):
        return data, kwargs
    tiene = lambda v: isinstance(v, str) and _RE.search(v) is not None
    cols = [c for c in data.columns
            if (pd.api.types.is_object_dtype(data[c]) or pd.api.types.is_string_dtype(data[c])) and data[c].map(tiene).any()]
    nombres = any(tiene(c) for c in data.columns)
    if not cols and not nombres:
        return data, kwargs
    df = data.copy()
    for c in cols:
        df[c] = df[c].map(texto_plano)
    if nombres:
        df.columns = [texto_plano(c) for c in df.columns]
        kwargs = dict(kwargs)
        if isinstance(kwargs.get("column_config"), dict):
            kwargs["column_config"] = {texto_plano(k): v for k, v in kwargs["column_config"].items()}
        if kwargs.get("column_order") is not None:
            kwargs["column_order"] = [texto_plano(c) for c in kwargs["column_order"]]
    return df, kwargs


def aplicar():
    """Instala el cambio de emojis por íconos (el script evita duplicarse en cada ejecución)."""
    import movimiento
    movimiento.script(_SCRIPT)
