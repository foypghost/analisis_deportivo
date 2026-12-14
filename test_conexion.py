"""Pruebas de conexion.py: la página no queda muerta al volver al navegador del celular.

Las pruebas del script corren el JavaScript de verdad en Node con una página de mentira (si Node no está instalado, se saltan).
"""
import contextlib
import json
import os
import shutil
import subprocess
import time
import tomllib
import types

import conexion
import marca
import rueda

_AQUI = os.path.dirname(os.path.abspath(__file__))
_NUBE = "https://miapp.streamlit.app"

# Página de mentira: ejecuta el <script> de conexion.py como lo haría el navegador (primero en el iframe, que inyecta el código en la
# página principal, y después ese código) y cuenta qué hizo: cambiar de dirección, recargar, mostrar «Reconectando…».
_ARNES = r"""
const fs = require('fs');
const d = JSON.parse(fs.readFileSync(0, 'utf8'));
const res = { replace: null, reload: 0, topHref: null, aviso: false, publica: null };
const timers = [];
global.setTimeout = (f) => { timers.push(f); return timers.length; };
global.clearTimeout = () => {};
const store = Object.assign({}, d.store || {});
global.sessionStorage = { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } };
const u = new URL(d.url);
global.location = { href: u.href, origin: u.origin, pathname: u.pathname, search: u.search, hash: u.hash,
  replace: (x) => { res.replace = x; }, reload: () => { res.reload++; } };
const dialogos = d.dialogo ? [{ textContent: 'Connection error' + 'Connection failed with status 404.' }] : [];
const nodo = () => ({ style: {}, appendChild() {} });
global.document = { hidden: false, head: { appendChild() {} },
  body: { appendChild: (n) => { if (n.id === 'sl-reconectando') res.aviso = true; } },
  querySelectorAll: (s) => (s === '[role="dialog"]' ? dialogos : []), getElementById: () => null, createElement: nodo,
  addEventListener() {}, removeEventListener() {} };
let mutacion = null;
global.MutationObserver = class { constructor(f) { mutacion = f; } observe() {} disconnect() {} };
const pagina = { addEventListener() {}, removeEventListener() {} };
pagina.top = d.sola ? pagina : { location: { set href(x) { res.topHref = x; } } };
let codigo = null;
global.window = { parent: { document: { createElement: nodo, head: { appendChild: (s) => { codigo = s.textContent; } } } } };
(0, eval)(d.html.replace(/^\s*<script>/, '').replace(/<\/script>\s*$/, ''));
global.window = pagina;
(0, eval)(codigo);
if (mutacion) mutacion();
while (timers.length) timers.shift()();
if (pagina.__slConexion) res.publica = (d.probar || []).map(pagina.__slConexion.publica);
console.log(JSON.stringify(res));
"""


def _correr(url, sola=False, dialogo=False, probar=(), store=None):
    """Corre el script en la página de mentira. None si no hay Node."""
    node = shutil.which("node")
    if not node:
        return None
    datos = {"html": conexion.codigo(), "url": url, "sola": sola, "dialogo": dialogo, "probar": list(probar), "store": store or {}}
    r = subprocess.run([node, "-e", _ARNES], input=json.dumps(datos), capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_activar_pone_el_script_en_el_menu():
    puestos = []
    original_st, original_mov = conexion.st, conexion.movimiento
    conexion.st = types.SimpleNamespace(sidebar=contextlib.nullcontext())
    conexion.movimiento = types.SimpleNamespace(script=puestos.append)
    try:
        conexion.activar()
    finally:
        conexion.st, conexion.movimiento = original_st, original_mov
    assert puestos == [conexion.codigo()]


def test_el_script_no_deja_marcadores_sin_reemplazar():
    js = conexion.codigo()
    assert "__INTERNA__" not in js and "__ESPERA__" not in js
    assert js.strip().startswith("<script>") and js.strip().endswith("</script>")
    assert "'/~/+'" in js and "60000" in js


def test_dentro_de_streamlit_cloud_los_enlaces_van_a_la_direccion_publica():
    r = _correr(f"{_NUBE}/~/+/?s=A", probar=[f"{_NUBE}/~/+/?s=B&lin=1", "?s=C", f"{_NUBE}/~/+/", "https://www.espn.com/x?y=1"])
    if r is None:
        return
    assert r["replace"] is None and r["topHref"] is None and r["reload"] == 0   # dentro de la página de Streamlit Cloud: no se mueve
    assert r["publica"] == [f"{_NUBE}/?s=B&lin=1", f"{_NUBE}/?s=C", f"{_NUBE}/", "https://www.espn.com/x?y=1"]


def test_abierta_sola_en_la_direccion_interna_se_pasa_a_la_publica():
    r = _correr(f"{_NUBE}/~/+/?s=%E2%9A%BD+F%C3%BAtbol&lin=9", sola=True)
    if r is None:
        return
    assert r["replace"] == f"{_NUBE}/?s=%E2%9A%BD+F%C3%BAtbol&lin=9"


def test_abierta_sola_no_cambia_de_direccion_dos_veces_seguidas():
    """Si hace menos de un minuto ya se cambió (p. ej. Streamlit Cloud la devolvió a «/~/+/»), no se insiste: nada de bucles."""
    r = _correr(f"{_NUBE}/~/+/?s=A", sola=True, store={"sl_cx_publica": str(int(time.time() * 1000) - 5000)})
    if r is None:
        return
    assert r["replace"] is None


def test_conexion_perdida_en_la_nube_recarga_la_pagina_publica():
    r = _correr(f"{_NUBE}/~/+/?s=A&d=Ma%C3%B1ana", dialogo=True)
    if r is None:
        return
    assert r["aviso"] is True
    assert r["topHref"] == f"{_NUBE}/?s=A&d=Ma%C3%B1ana"


def test_conexion_perdida_no_recarga_dos_veces_en_un_minuto():
    r = _correr(f"{_NUBE}/~/+/?s=A", dialogo=True, store={"sl_cx_recarga": str(int(time.time() * 1000) - 10000)})
    if r is None:
        return
    assert r["topHref"] is None and r["reload"] == 0 and r["aviso"] is False


def test_en_el_pc_los_enlaces_no_cambian_y_si_se_pierde_la_conexion_recarga():
    r = _correr("http://localhost:8501/?s=A", probar=["?s=B", "http://localhost:8501/?s=C"])
    if r is None:
        return
    assert r["replace"] is None and r["reload"] == 0
    assert r["publica"] == ["http://localhost:8501/?s=B", "http://localhost:8501/?s=C"]
    r = _correr("http://localhost:8501/?s=A", dialogo=True)
    assert r["reload"] == 1 and r["topHref"] is None


def test_las_pestanas_nuevas_del_menu_usan_la_direccion_publica():
    assert 'if (u.pathname.startsWith("/~/+")) u.pathname = "/";' in marca._JS_PESTANA
    assert "if (url.pathname.startsWith('/~/+')) url.pathname = '/';" in rueda._JS


def test_el_servidor_guarda_la_sesion_10_minutos():
    with open(os.path.join(_AQUI, ".streamlit", "config.toml"), "rb") as f:
        cfg = tomllib.load(f)
    assert cfg["server"]["disconnectedSessionTTL"] == 600


def test_app_activa_la_conexion_despues_del_menu():
    with open(os.path.join(_AQUI, "app.py"), encoding="utf-8") as f:
        app = f.read()
    assert "import conexion" in app
    assert app.index("rueda.activar(") < app.index("conexion.activar()") < app.index("PAGINAS[seccion]()")
