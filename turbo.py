"""Turbo: guarda en disco lo que se descarga y lo entrega al instante.

Se activa con `import turbo` al comienzo de app.py y vale para todo lo que se pide con `requests`.

  · Dato reciente              -> sale del disco, sin ir a internet.
  · Dato algo viejo            -> sale del disco AL INSTANTE y se renueva por detrás.
  · Marcadores y partidos en juego -> siempre se piden a la fuente (nunca se muestra un marcador viejo).
  · Si la fuente falla         -> se usa lo último guardado, si todavía sirve.

Para apagarlo: variable de entorno TURBO=0, o quita `import turbo` de app.py.
"""
import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from requests.adapters import HTTPAdapter

CARPETA = Path(__file__).resolve().parent / ".cache_turbo"
MIN, HORA, DIA = 60, 3600, 86400
MAX_ARCHIVO = 8 * 1024 * 1024
MAX_TOTAL = 300 * 1024 * 1024
DOMINIOS = ("espn.com", "espncdn.com", "flagcdn.com", "football-data.co.uk", "tennis-data.co.uk",
            "raw.githubusercontent.com", "stats.tennismylife.org")

_enviar_original = requests.Session.send
_renovando: set = set()
_candado = threading.Lock()
_fondo = ThreadPoolExecutor(6, thread_name_prefix="turbo")


class _Conexiones(HTTPAdapter):
    """Conexiones compartidas y reutilizadas: evita negociar HTTPS de nuevo en cada petición."""
    def close(self):   # requests.get() cierra su sesión al terminar; las conexiones deben sobrevivir
        pass


_conexiones = _Conexiones(pool_connections=20, pool_maxsize=32)
_adaptador_original = requests.Session.get_adapter


def _adaptador(self, url):
    propio = _adaptador_original(self, url)
    # solo se reemplaza el adaptador normal de requests; uno puesto a propósito se respeta
    if type(propio) is HTTPAdapter and propio.max_retries.total == 0 and url.lower().startswith("https://"):
        return _conexiones
    return propio


def _plazos(url):
    """(segundos fresco, segundos extra sirviendo lo viejo) o None si no se guarda."""
    p = urlsplit(url)
    host, ruta = p.hostname or "", p.path.lower()
    if not any(host == d or host.endswith("." + d) for d in DOMINIOS):
        return None
    if ruta.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg")) or "/combiner/" in ruta:
        return 7 * DIA, 30 * DIA
    if ruta.endswith((".csv", ".csv.gz", ".xlsx", ".xls")):
        return HORA, 2 * DIA
    if not host.endswith("espn.com"):
        return HORA, DIA
    if "odds" in ruta:
        return 2 * MIN, 10 * MIN
    if ruta.endswith(("/scoreboard", "/summary")):
        return 0, 0          # en vivo: solo se guarda si la respuesta dice que ya terminó (ver _terminado)
    if "injur" in ruta:
        return 5 * MIN, 30 * MIN
    return 15 * MIN, 12 * HORA


def _terminado(url, cuerpo):
    """True si ya no puede cambiar: partido finalizado, o jornada de hace más de 3 días con todo terminado."""
    p = urlsplit(url)
    ruta = p.path.lower()
    try:
        if ruta.endswith("/summary"):
            estado = json.loads(cuerpo)["header"]["competitions"][0]["status"]["type"]
            return bool(estado.get("completed"))
        if ruta.endswith("/scoreboard"):
            fechas = parse_qs(p.query).get("dates", [""])[0].split("-")[-1]
            limite = time.strftime("%Y%m%d", time.gmtime(time.time() - 3 * DIA))
            if len(fechas) != 8 or not fechas.isdigit() or fechas >= limite:
                return False
            partidos = json.loads(cuerpo)["events"]
            return bool(partidos) and all(e["status"]["type"].get("completed") for e in partidos)
    except Exception:  # noqa: BLE001
        pass
    return False


def _archivo(url):
    return CARPETA / hashlib.sha256(url.encode()).hexdigest()


def _leer(url):
    try:
        with open(_archivo(url), "rb") as f:
            meta = json.loads(f.readline())
            return meta, f.read()
    except Exception:  # noqa: BLE001
        return None


def _guardar(url, r):
    try:
        cuerpo = r.content
        if r.status_code != 200 or len(cuerpo) > MAX_ARCHIVO:
            return
        final = _terminado(url, cuerpo)
        if _plazos(url) == (0, 0) and not final:
            return
        meta = {"ts": time.time(), "final": final, "tipo": r.headers.get("Content-Type", ""), "cod": r.encoding}
        CARPETA.mkdir(exist_ok=True)
        tmp = _archivo(url).with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_bytes(json.dumps(meta).encode() + b"\n" + cuerpo)
        tmp.replace(_archivo(url))
    except Exception:  # noqa: BLE001 - la caché nunca debe romper la app
        pass


def _respuesta(peticion, meta, cuerpo):
    r = requests.Response()
    r.status_code, r.url, r.request = 200, peticion.url, peticion
    r._content, r._content_consumed, r.encoding = cuerpo, True, meta.get("cod")
    r.headers["Content-Type"] = meta.get("tipo", "")
    r.headers["X-Turbo"] = "cache"
    return r


def _renovar(sesion, peticion, kw):
    url = peticion.url
    with _candado:
        if url in _renovando:
            return
        _renovando.add(url)

    def tarea():
        try:
            _guardar(url, _enviar_original(sesion, peticion, **kw))
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _candado:
                _renovando.discard(url)
    _fondo.submit(tarea)


def _enviar(self, peticion, **kw):
    url = peticion.url
    plazos = _plazos(url) if peticion.method == "GET" and not kw.get("stream") else None
    if (plazos is None or "Authorization" in peticion.headers
            or peticion.headers.get("Cache-Control") == "no-cache"):
        return _enviar_original(self, peticion, **kw)
    fresco, extra = plazos
    hit = _leer(url)
    if hit:
        meta, cuerpo = hit
        if meta.get("final"):
            fresco, extra = 7 * DIA, 0
        edad = time.time() - meta["ts"]
        if edad < fresco:
            return _respuesta(peticion, meta, cuerpo)
        if edad < fresco + extra:
            _renovar(self, peticion, kw)
            return _respuesta(peticion, meta, cuerpo)
    r = _enviar_original(self, peticion, **kw)
    _guardar(url, r)
    return r


def _limpiar():
    """Al arrancar: borra lo de más de 30 días y, si aún pesa demasiado, lo más antiguo."""
    try:
        archivos = sorted(((f.stat().st_mtime, f.stat().st_size, f) for f in CARPETA.iterdir()), reverse=True)
        total = 0
        for fecha, peso, f in archivos:
            total += peso
            if total > MAX_TOTAL or time.time() - fecha > 30 * DIA:
                f.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


if os.environ.get("TURBO", "1") != "0" and not getattr(requests.Session, "_turbo", False):
    requests.Session._turbo = True
    requests.Session.send = _enviar
    requests.Session.get_adapter = _adaptador
    _fondo.submit(_limpiar)
