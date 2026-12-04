"""Pruebas de respaldo_github y del historial de la NBA con un GitHub de mentira, sin red.

Ejecutar:  python test_respaldo_github.py  (o con pytest)."""
import base64
import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path

import nba_hoy as H
import respaldo_github as R

_TMP = Path(tempfile.mkdtemp()) / "nba"      # la única carpeta que estas pruebas vacían; nunca el historial de verdad


class _Resp:
    def __init__(self, codigo, js=None):
        self.status_code, self._js = codigo, js

    def json(self):
        return self._js

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class _GitHub:
    """Una rama con archivos; `caido` simula que no responde."""
    def __init__(self):
        self.archivos, self.caido, self.bajadas = {}, False, 0

    @staticmethod
    def _sha(datos):
        return hashlib.sha1(datos).hexdigest()

    def get(self, url, **_):
        if self.caido:
            raise OSError("sin red")
        if "/git/trees/" in url:
            return _Resp(200, {"tree": [{"type": "blob", "path": k, "sha": self._sha(v)} for k, v in self.archivos.items()]})
        if "/git/blobs/" in url:
            self.bajadas += 1
            datos = next(v for v in self.archivos.values() if self._sha(v) == url.rsplit("/", 1)[1])
            return _Resp(200, {"content": base64.b64encode(datos).decode()})
        if "/contents/" in url:
            v = self.archivos.get(url.split("/contents/")[1])
            return _Resp(404) if v is None else _Resp(200, {"sha": self._sha(v)})
        return _Resp(200, {})

    def put(self, url, json=None, **_):
        ruta, previo = url.split("/contents/")[1], None
        previo = self.archivos.get(ruta)
        if previo is not None and json.get("sha") != self._sha(previo):
            return _Resp(409)
        self.archivos[ruta] = base64.b64decode(json["content"])
        return _Resp(201, {"content": {"sha": self._sha(self.archivos[ruta])}})


def _nuevo():
    gh = _GitHub()
    R.requests = gh
    R._cfg = lambda: {"token": "x", "repo": "a/b", "rama": "historial", "carpeta": "historial_futbol"}
    return gh


def _hasta(cond, s=15):
    fin = time.time() + s
    while not cond() and time.time() < fin:
        time.sleep(0.05)
    assert cond()


def _arranque(borrar=True):
    """La app se reinicia: el disco queda vacío y el respaldo empieza de cero."""
    H._DIR_REGISTRO, H._DIR_VISTAS = _TMP, _TMP / "vistas"
    H._RUTA_REGISTRO, H._RUTA_REGISTRO_BAK = _TMP / "picks.json", _TMP / "picks.bak.json"
    if borrar:
        shutil.rmtree(_TMP, ignore_errors=True)
    H._NUBE = R.Respaldo("historial_nba", aparte=("vistas/",), cada=900)


def _partido(**k):
    return {"fecha": "20261203", "ab_l": "MIA", "ab_v": "WSH", "picks": [], "cerrado": False, **k}


def _json(gh, ruta):
    return json.loads(gh.archivos[ruta]) if ruta in gh.archivos else {}


def test_el_historial_vuelve_tras_reiniciar():
    gh = _nuevo()
    _arranque()
    assert H._cargar_registro() == {}
    assert H._guardar_registro({"1": _partido(vista={"cab": "MIA-WSH", "pron": "tarjeta", "css": ""})})
    _hasta(lambda: "historial_nba/picks.json" in gh.archivos and "historial_nba/vistas/1.json" in gh.archivos)
    _arranque()
    gh.bajadas = 0
    reg = H._cargar_registro()
    assert list(reg) == ["1"] and reg["1"]["vista"] is True
    assert gh.bajadas == 1                                          # las tarjetas no se descargan hasta que se abren
    assert H._leer_vista("1", reg["1"])["pron"] == "tarjeta" and gh.bajadas == 2


def test_no_se_pisa_lo_que_ya_habia():
    gh = _nuevo()
    gh.archivos["historial_nba/picks.json"] = json.dumps({"1": _partido(final=[100, 90], cerrado=True)}).encode()
    _arranque()
    H._DIR_REGISTRO.mkdir(parents=True, exist_ok=True)
    H._RUTA_REGISTRO.write_text(json.dumps({"1": _partido(), "2": _partido()}), encoding="utf-8")       # lo que había en el disco
    reg = H._cargar_registro()
    assert set(reg) == {"1", "2"} and reg["1"]["final"] == [100, 90]
    _hasta(lambda: set(_json(gh, "historial_nba/picks.json")) == {"1", "2"})
    H._guardar_registro({"3": _partido()})                          # otra pestaña que no sabía de los demás
    assert set(H._cargar_registro()) == {"1", "2", "3"}


def test_lo_del_disco_sube_la_primera_vez():
    gh = _nuevo()
    _arranque()
    H._DIR_REGISTRO.mkdir(parents=True, exist_ok=True)
    H._RUTA_REGISTRO.write_text(json.dumps({"7": _partido(vista={"pron": "vieja"})}), encoding="utf-8")
    H._cargar_registro()
    _hasta(lambda: _json(gh, "historial_nba/picks.json").get("7", {}).get("vista") is True and "historial_nba/vistas/7.json" in gh.archivos)


def test_sin_red_no_se_sube_nada():
    gh = _nuevo()
    gh.archivos["historial_nba/picks.json"] = json.dumps({"1": _partido()}).encode()
    gh.caido = True
    _arranque()
    assert H._cargar_registro() == {}
    H._guardar_registro({"2": _partido()})
    time.sleep(0.5)
    assert set(_json(gh, "historial_nba/picks.json")) == {"1"}      # hasta traer lo que hay, no se toca
    gh.caido, H._NUBE._fallo = False, 0
    assert set(H._cargar_registro()) == {"1", "2"}


def test_los_abiertos_en_vivo_no_pisan_ni_cuentan():
    antes, vivo = _partido(), _partido(vivo=True, final=[1, 2], cerrado=True)
    assert H._fusionar_registro({"1": vivo}, {"1": antes})[0]["1"] is antes         # vale el guardado antes de empezar
    assert H._fusionar_registro({"1": antes}, {"1": vivo})[0]["1"] is antes
    assert list(H._para_medir({"1": antes, "2": vivo})) == ["1"]
    gh = _nuevo()
    gh.archivos["historial_nba/picks.json"] = json.dumps({"1": antes}).encode()
    gh.caido = True
    _arranque()
    juegos = [{"id": 1}, {"id": 2}]
    assert H._sin_guardar(juegos) == []                             # sin saber qué había en GitHub no se guarda nada en vivo
    gh.caido, H._NUBE._fallo = False, 0
    assert H._sin_guardar(juegos) == [{"id": 2}]


def test_futbol_sigue_igual():
    gh, base = _nuevo(), Path(tempfile.mkdtemp())
    gh.archivos["historial_futbol/vistas/a.json"] = b"{}"
    fut = R.Respaldo()
    assert fut.restaurar(base) == 1 and (base / "vistas/a.json").exists()
    (base / "picks.json").write_text("{}")
    fut.encolar(base / "picks.json", base)
    _hasta(lambda: gh.archivos.get("historial_futbol/picks.json") == b"{}")
    assert R.estado()["carpeta"] == "historial_futbol" and R.activo()


def test_las_tarjetas_no_se_suben_a_cada_cambio():
    r = R.Respaldo("x", aparte=("vistas/",), cada=900)
    r._pendientes, r._subido = {"vistas/1.json": 1, "vistas/2.json": 2, "picks.json": 3}, {"vistas/1.json": time.time(), "picks.json": time.time()}
    assert set(r._lote()) == {"vistas/2.json", "picks.json"} and set(r._pendientes) == {"vistas/1.json"}


if __name__ == "__main__":
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_"):
            f()
            print("ok", nombre)
