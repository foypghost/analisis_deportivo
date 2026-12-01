"""Buscador de equipos: escribes y aparecen sugerencias con el escudo en pequeño.

Es un componente propio de Streamlit sin dependencias: el HTML va aquí mismo y se escribe solo en
componente_buscador/index.html.

Uso:  elegido = buscador.buscar_equipo("Equipo A", "fe_a", equipos, valor_actual, al_elegir)
"""
import os
import tempfile

import streamlit as st
import streamlit.components.v1 as components

_HTML = r'''<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: transparent; font-family: Inter, "Source Sans Pro", system-ui, sans-serif; color: #1f2433; }
  #raiz { padding: 3px 4px 6px; }
  #titulo { font-size: .95rem; font-weight: 700; margin: 0 0 6px; }
  #caja { display: flex; align-items: center; gap: 10px; height: 48px; padding: 0 10px 0 14px; background: #fff; border: 1px solid #dbe3f0; border-radius: 14px; }
  #caja:focus-within { border-color: #5b52e0; box-shadow: 0 0 0 3px rgba(91,82,224,.18); }
  img { width: 26px; height: 26px; object-fit: contain; flex: none; }
  #entrada { flex: 1; min-width: 0; border: 0; outline: 0; background: transparent; font: inherit; font-size: 1rem; color: inherit; }
  #quitar { flex: none; width: 30px; height: 30px; border: 0; border-radius: 9px; background: #f1f4fa; color: #4b5268; cursor: pointer; font-size: .9rem; }
  #quitar:hover { background: #e4e9f5; color: #111; }
  #lista { margin: 6px 0 0; padding: 5px; list-style: none; max-height: 262px; overflow-y: auto; background: #fff; border: 1px solid #dbe3f0; border-radius: 14px; }
  #lista li { display: flex; align-items: center; gap: 10px; height: 42px; padding: 0 10px; border-radius: 9px; cursor: pointer; font-size: .95rem; }
  #lista li.activa { background: #ecebfd; }
  #lista li small { margin-left: auto; color: #7a819a; font-weight: 700; font-size: .72rem; }
  #lista li.vacio { cursor: default; color: #7a819a; }
  [hidden] { display: none !important; }
</style>
</head>
<body>
<div id="raiz">
  <div id="titulo"></div>
  <div id="caja">
    <img id="escudo" alt="" hidden>
    <input id="entrada" type="text" autocomplete="off" spellcheck="false" role="combobox" aria-expanded="false" aria-controls="lista">
    <button id="quitar" type="button" title="Quitar equipo" aria-label="Quitar equipo" hidden>✕</button>
  </div>
  <ul id="lista" role="listbox" hidden></ul>
</div>
<script>
  function enviar(tipo, extra) {
    window.parent.postMessage(Object.assign({ isStreamlitMessage: true, type: tipo }, extra || {}), "*");
  }
  var $ = function (id) { return document.getElementById(id); };
  var entrada = $("entrada"), lista = $("lista"), escudo = $("escudo"), quitar = $("quitar");
  var equipos = [], elegido = null, bloqueado = null, opcional = false;
  var hallados = [], activa = 0, escribiendo = false, ultimaFirma = "";

  function alto() { enviar("streamlit:setFrameHeight", { height: Math.ceil($("raiz").getBoundingClientRect().height) }); }
  function plano(t) {
    return String(t).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }
  function equipoDe(id) { return equipos.filter(function (e) { return e.id === id; })[0]; }
  function poner(img, url) {
    img.hidden = !url;
    img.onerror = function () { img.hidden = true; };
    if (url && img.getAttribute("src") !== url) img.src = url;
  }

  // Cada palabra escrita debe ser el comienzo de alguna palabra del equipo. Menor puntaje = mejor.
  function puntaje(e, partes) {
    var nombre = plano(e.nombre).split(" "), abbr = plano(e.abbr);
    var extras = plano((e.alias || []).join(" ")).split(" ");
    var total = 0;
    for (var i = 0; i < partes.length; i++) {
      var p = partes[i];
      var empieza = function (w) { return w.indexOf(p) === 0; };
      if (abbr === p) total += 0;
      else if (nombre.some(empieza)) total += 1;
      else if (empieza(abbr)) total += 2;
      else if (extras.some(empieza)) total += 3;
      else return -1;
    }
    return total;
  }

  function cerrar() { lista.hidden = true; lista.textContent = ""; hallados = []; entrada.setAttribute("aria-expanded", "false"); alto(); }

  function sugerir(todos) {
    var partes = plano(entrada.value).split(" ").filter(Boolean);
    if (!partes.length && !todos) { cerrar(); return; }
    hallados = equipos.filter(function (e) { return e.id !== bloqueado; })
      .map(function (e) { return { e: e, p: puntaje(e, partes) }; })
      .filter(function (x) { return x.p >= 0; })
      .sort(function (a, b) { return a.p - b.p || a.e.nombre.localeCompare(b.e.nombre); })
      .map(function (x) { return x.e; });
    activa = 0;
    lista.textContent = "";
    hallados.forEach(function (e, i) {
      var li = document.createElement("li"), img = document.createElement("img");
      var n = document.createElement("span"), a = document.createElement("small");
      li.setAttribute("role", "option");
      img.alt = ""; poner(img, e.logo);
      n.textContent = e.nombre; a.textContent = e.abbr;
      li.append(img, n, a);
      li.addEventListener("mousemove", function () { if (activa !== i) { activa = i; marcar(false); } });
      li.addEventListener("click", function () { elegir(e.id); });
      lista.appendChild(li);
    });
    if (!hallados.length) {
      var li = document.createElement("li");
      li.className = "vacio"; li.textContent = "Sin resultados";
      lista.appendChild(li);
    }
    lista.hidden = false;
    lista.scrollTop = 0;
    entrada.setAttribute("aria-expanded", "true");
    marcar(false);
    alto();
  }

  function marcar(mover) {
    if (!hallados.length) return;
    Array.prototype.forEach.call(lista.children, function (li, i) {
      li.classList.toggle("activa", i === activa);
      li.setAttribute("aria-selected", i === activa ? "true" : "false");
    });
    if (mover) lista.children[activa].scrollIntoView({ block: "nearest" });
  }

  // Muestra el equipo elegido (o el campo vacío).
  function mostrar() {
    var e = equipoDe(elegido);
    entrada.value = e ? e.nombre : "";
    poner(escudo, e ? e.logo : "");
    quitar.hidden = !(opcional && e);
  }

  function mandar(id) {
    enviar("streamlit:setComponentValue", { value: { id: id, n: Date.now() + "-" + Math.random() }, dataType: "json" });
  }

  function elegir(id) {
    var cambia = id !== elegido;
    elegido = id;
    escribiendo = false;
    mostrar(); cerrar(); entrada.blur();
    if (cambia) mandar(id);
  }

  entrada.addEventListener("focus", function () {
    if (escribiendo) return;
    entrada.value = ""; poner(escudo, "");     // campo limpio para escribir de inmediato
  });
  entrada.addEventListener("input", function () { escribiendo = true; poner(escudo, ""); sugerir(false); });
  entrada.addEventListener("blur", function () { escribiendo = false; mostrar(); cerrar(); });
  entrada.addEventListener("keydown", function (ev) {
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      if (lista.hidden) { sugerir(true); return; }
      if (!hallados.length) return;
      activa = (activa + (ev.key === "ArrowDown" ? 1 : -1) + hallados.length) % hallados.length;
      marcar(true);
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      if (!lista.hidden && hallados.length) elegir(hallados[activa].id);
    } else if (ev.key === "Escape") {
      entrada.blur();
    }
  });
  // Así el campo no pierde el foco antes de que llegue el clic en una sugerencia o al usar la barra de la lista.
  lista.addEventListener("mousedown", function (ev) { ev.preventDefault(); });
  quitar.addEventListener("click", function () { elegir(null); });

  window.addEventListener("message", function (ev) {
    if (!ev.data || ev.data.type !== "streamlit:render") return;
    var a = ev.data.args;
    // Si nada cambió no se toca la pantalla (no interrumpe a quien está escribiendo).
    var firma = JSON.stringify([a.titulo, a.equipos, a.elegido, a.bloqueado, a.opcional]);
    if (firma !== ultimaFirma) {
      ultimaFirma = firma;
      equipos = a.equipos; elegido = a.elegido; bloqueado = a.bloqueado; opcional = a.opcional;
      $("titulo").textContent = a.titulo;
      entrada.setAttribute("aria-label", a.titulo);
      entrada.placeholder = "Escribe un equipo (ej.: lakers, cle, boston)";
      escribiendo = false;
      mostrar(); cerrar();
      if (document.activeElement === entrada) entrada.blur();
    }
    alto();
  });
  window.addEventListener("resize", alto);
  enviar("streamlit:componentReady", { apiVersion: 1 });
</script>
</body>
</html>
'''


def _ruta():
    """Escribe el HTML en componente_buscador/index.html (o en la carpeta temporal) y devuelve la carpeta."""
    base = os.path.dirname(os.path.abspath(__file__))
    for raiz in (base, tempfile.gettempdir()):
        carpeta = os.path.join(raiz, "componente_buscador")
        try:
            os.makedirs(carpeta, exist_ok=True)
            destino = os.path.join(carpeta, "index.html")
            try:
                with open(destino, encoding="utf-8") as f:
                    igual = f.read() == _HTML
            except OSError:
                igual = False
            if not igual:
                with open(destino, "w", encoding="utf-8") as f:
                    f.write(_HTML)
            return carpeta
        except OSError:
            continue
    raise OSError("No se pudo escribir componente_buscador/index.html")


_componente = components.declare_component("buscador_equipos", path=_ruta())


def buscar_equipo(titulo, clave, equipos, elegido, al_elegir, bloqueado=None, opcional=False, alias=None):
    """Dibuja un buscador. `equipos`: lista de {id, nombre, abbr, logo}. `alias`: {id: [otros nombres]}.

    Cuando se elige (o se quita) un equipo llama a al_elegir(clave, id o None) y vuelve a ejecutar la página.
    """
    alias = alias or {}
    datos = [{"id": e["id"], "nombre": e["nombre"], "abbr": e.get("abbr") or "", "logo": e.get("logo") or "",
              "alias": list(alias.get(e["id"], []))} for e in equipos]
    valor = _componente(key=f"{clave}_buscador", default=None, titulo=titulo, equipos=datos,
                        elegido=elegido, bloqueado=bloqueado, opcional=opcional)
    marca = f"{clave}_buscador_n"
    # Cada elección se aplica una sola vez: así un valor antiguo no pisa lo elegido por voz o desde «Próximos».
    if isinstance(valor, dict) and valor.get("n") != st.session_state.get(marca):
        st.session_state[marca] = valor.get("n")
        nuevo = valor.get("id")
        valido = (nuevo is None and opcional) or (nuevo != bloqueado and any(e["id"] == nuevo for e in equipos))
        if valido and nuevo != elegido:
            al_elegir(clave, nuevo)
            st.rerun()
