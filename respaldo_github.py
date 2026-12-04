"""Respaldo permanente del historial en GitHub (para Streamlit Community Cloud, que BORRA los archivos al reiniciar).

Cada archivo que guarda el historial (picks.json, lineas/AAAA-MM-DD.json, vistas/…, exportados/…) se sube también a una rama
aparte del repositorio (por defecto «historial»). Al arrancar, si la carpeta local está vacía, se descarga todo desde ahí.
Fútbol y NBA usan la misma rama, cada uno con su carpeta: un Respaldo por carpeta (el de fútbol son las funciones del módulo).
Se usa una rama distinta a la de la app a propósito: Streamlit Cloud reinicia la app con cada commit en SU rama, no en las demás.

Configuración (Streamlit Cloud → tu app → ⋮ → Settings → Secrets):

    [github_historial]
    token = "github_pat_..."            # token con permiso «Contents: Read and write» sobre el repositorio
    repo = "tu_usuario/analisis_deportivo"
    rama = "historial"                  # opcional
    carpeta = "historial_futbol"        # opcional: carpeta de fútbol dentro de la rama

Sin esa configuración no hace nada (la app funciona igual, pero el historial vive solo en el disco).
Los envíos van en un hilo aparte: guardar nunca hace esperar a la pantalla.
"""
import base64
import logging
import threading
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)
_API = "https://api.github.com"

_SUBIDA = threading.Lock()     # GitHub rechaza dos escrituras a la vez en la misma rama


def _cfg():
    try:
        import streamlit as st
        c = st.secrets.get("github_historial")
        if not c or not c.get("token") or not c.get("repo"):
            return None
        return {"token": str(c["token"]).strip(), "repo": str(c["repo"]).strip().strip("/"),
                "rama": str(c.get("rama") or "historial").strip(), "carpeta": str(c.get("carpeta") or "historial_futbol").strip("/")}
    except Exception:  # noqa: BLE001 - sin secrets (o fuera de Streamlit): respaldo apagado
        return None


def _h(c):
    return {"Authorization": f"Bearer {c['token']}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def _asegurar_rama(c):
    """Crea la rama del historial (desde la rama principal) si todavía no existe."""
    r = requests.get(f"{_API}/repos/{c['repo']}/git/ref/heads/{c['rama']}", headers=_h(c), timeout=20)
    if r.status_code == 200:
        return
    if r.status_code != 404:
        r.raise_for_status()
    info = requests.get(f"{_API}/repos/{c['repo']}", headers=_h(c), timeout=20)
    info.raise_for_status()
    base = info.json()["default_branch"]
    ref = requests.get(f"{_API}/repos/{c['repo']}/git/ref/heads/{base}", headers=_h(c), timeout=20)
    ref.raise_for_status()
    nueva = requests.post(f"{_API}/repos/{c['repo']}/git/refs", headers=_h(c), timeout=20,
                          json={"ref": f"refs/heads/{c['rama']}", "sha": ref.json()["object"]["sha"]})
    if nueva.status_code not in (201, 422):   # 422 = ya la creó otro hilo
        nueva.raise_for_status()


def _blob(c, sha) -> bytes:
    b = requests.get(f"{_API}/repos/{c['repo']}/git/blobs/{sha}", headers=_h(c), timeout=60)
    b.raise_for_status()
    return base64.b64decode(b.json()["content"])


def _escribir(destino: Path, datos: bytes):
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".nuevo")
    tmp.write_bytes(datos)
    tmp.replace(destino)           # de una vez: nadie llega a leer el archivo a medias


def _ruta_remota(c, rel):
    return f"{c['carpeta']}/{rel}".replace("\\", "/")


def _sha_de(c, rel):
    r = requests.get(f"{_API}/repos/{c['repo']}/contents/{_ruta_remota(c, rel)}", headers=_h(c), params={"ref": c["rama"]}, timeout=20)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json().get("sha")


class Respaldo:
    """La copia en GitHub de una carpeta del historial.

    carpeta  carpeta dentro de la rama (None = la de los secrets)
    aparte   comienzos de ruta que no se descargan al arrancar, solo al pedirlos con `traer` (las tarjetas, que son muchas)
    cada     segundos entre dos subidas del mismo archivo de `aparte`: las cuotas se mueven todo el día"""

    def __init__(self, carpeta=None, aparte=(), cada=0):
        self.carpeta, self.aparte, self.cada = carpeta, tuple(aparte), cada
        self._lock = threading.Lock()
        self._pendientes: dict = {}        # ruta relativa -> archivo (se lee al enviarlo: siempre va la última versión)
        self._subido: dict = {}            # ruta relativa -> cuándo se subió por última vez
        self._sha: dict = {}               # ruta relativa -> sha del archivo en GitHub (hace falta para actualizarlo)
        # restaurado = ya se intentó (o se está haciendo); restaurado_ok = terminó bien (solo entonces se sube algo)
        self._estado = {"ultimo_ok": None, "ultimo_error": None, "enviados": 0, "restaurados": 0, "restaurado": False, "restaurado_ok": False}
        self._fallo = 0.0                  # cuándo falló la última descarga inicial
        self._hay_trabajo = threading.Event()
        self._hilo = None

    def _cfg(self):
        c = _cfg()
        return {**c, "carpeta": self.carpeta} if c and self.carpeta else c

    def activo(self) -> bool:
        return self._cfg() is not None

    def estado(self) -> dict:
        c = self._cfg()
        with self._lock:
            return {**self._estado, "activo": c is not None, "pendientes": len(self._pendientes),
                    "repo": c["repo"] if c else None, "rama": c["rama"] if c else None, "carpeta": c["carpeta"] if c else None}

    def _subir(self, c, rel, datos):
        url = f"{_API}/repos/{c['repo']}/contents/{_ruta_remota(c, rel)}"
        for intento in range(3):
            if rel not in self._sha:
                self._sha[rel] = _sha_de(c, rel)
            cuerpo = {"message": f"historial: {rel}", "branch": c["rama"], "content": base64.b64encode(datos).decode()}
            if self._sha.get(rel):
                cuerpo["sha"] = self._sha[rel]
            with _SUBIDA:
                r = requests.put(url, headers=_h(c), json=cuerpo, timeout=60)
            if r.status_code in (200, 201):
                self._sha[rel] = r.json()["content"]["sha"]
                return
            if r.status_code in (409, 422):   # el sha cambió (otro guardado): se vuelve a leer y se reintenta
                self._sha.pop(rel, None)
                time.sleep(1 + intento)
                continue
            r.raise_for_status()
        raise RuntimeError(f"GitHub rechazó {rel} tras 3 intentos")

    def _lote(self) -> dict:
        """Lo que toca enviar ahora; lo que se subió hace muy poco espera a la próxima vuelta."""
        ahora = time.time()
        with self._lock:
            lote = {k: v for k, v in self._pendientes.items()
                    if not k.startswith(self.aparte) or ahora - self._subido.get(k, 0) >= self.cada}
            for k in lote:
                del self._pendientes[k]
        return lote

    def _trabajar(self):
        rama_ok = False
        while True:
            self._hay_trabajo.wait(30)
            self._hay_trabajo.clear()
            c = self._cfg()
            if not c:
                continue
            with self._lock:
                listo, en_curso, base, fus = (self._estado["restaurado_ok"], self._estado["restaurado"], self._estado.get("base"),
                                              self._estado.get("fusionar"))
            if not listo:   # nunca se sube nada antes de traer lo que ya hay en GitHub (no se pisa el historial)
                if base and not en_curso:
                    self.restaurar(Path(base), fus)
                with self._lock:
                    listo = self._estado["restaurado_ok"]
                if not listo:
                    time.sleep(60)
                    self._hay_trabajo.set()
                    continue
            lote = self._lote()
            if not lote:
                continue
            try:
                if not rama_ok:
                    _asegurar_rama(c)
                    rama_ok = True
            except Exception as e:  # noqa: BLE001
                log.exception("respaldo GitHub: no se pudo preparar la rama")
                with self._lock:
                    self._estado["ultimo_error"] = f"{time.strftime('%H:%M')} · rama: {type(e).__name__}: {e}"
                    for k, v in lote.items():
                        self._pendientes.setdefault(k, v)
                time.sleep(60)
                self._hay_trabajo.set()
                continue
            for rel, ruta in lote.items():
                try:
                    self._subir(c, rel, Path(ruta).read_bytes())
                    with self._lock:
                        self._subido[rel] = self._estado["ultimo_ok"] = time.time()
                        self._estado["enviados"] += 1
                except FileNotFoundError:
                    log.warning("respaldo GitHub: ya no existe %s", ruta)
                except Exception as e:  # noqa: BLE001
                    log.exception("respaldo GitHub: no se pudo subir %s", rel)
                    with self._lock:
                        self._estado["ultimo_error"] = f"{time.strftime('%H:%M')} · {rel}: {type(e).__name__}: {e}"
                        self._pendientes.setdefault(rel, ruta)   # se reintenta en la próxima vuelta
                time.sleep(0.3)                              # GitHub pide no hacer ráfagas de escrituras

    def encolar(self, ruta: Path, base: Path = None, rel: str = None):
        """Pide subir `ruta` a GitHub, con la ruta relativa `rel` (o la de `ruta` dentro de `base`). No espera: lo hace el hilo de fondo."""
        if not self.activo():
            return
        try:
            rel = rel or str(Path(ruta).resolve().relative_to(Path(base).resolve())).replace("\\", "/")
        except Exception:  # noqa: BLE001
            log.exception("respaldo GitHub: no se pudo preparar %s", ruta)
            return
        with self._lock:
            self._pendientes[rel] = Path(ruta)
            if self._hilo is None or not self._hilo.is_alive():
                self._hilo = threading.Thread(target=self._trabajar, daemon=True, name=f"respaldo-github-{self.carpeta or 'futbol'}")
                self._hilo.start()
        self._hay_trabajo.set()

    def traer(self, ruta: Path, rel: str) -> bool:
        """Descarga un archivo de `aparte` si falta en el disco. True si al terminar está en el disco."""
        c, sha = self._cfg(), self._sha.get(rel)
        if c and sha and not Path(ruta).exists():
            try:
                _escribir(Path(ruta), _blob(c, sha))
            except Exception:  # noqa: BLE001
                log.exception("respaldo GitHub: no se pudo traer %s", rel)
        return Path(ruta).exists()

    def restaurar(self, base: Path, fusionar=None) -> int:
        """Descarga a `base` los archivos del historial que estén en GitHub y falten en el disco (una vez por arranque).
        Si un archivo ya existe en el disco y `fusionar(rel, bytes_de_github)` lo sabe juntar (devuelve True), se juntan los dos:
        así un guardado hecho antes de restaurar nunca pisa lo que ya estaba en GitHub. Devuelve cuántos archivos trajo o juntó."""
        c = self._cfg()
        with self._lock:
            if not c or self._estado["restaurado"] or time.time() - self._fallo < 30:
                return 0
            self._estado["restaurado"] = True
            self._estado["base"] = str(base)
            self._estado["fusionar"] = fusionar
        n = 0
        try:
            r = requests.get(f"{_API}/repos/{c['repo']}/git/trees/{c['rama']}", headers=_h(c), params={"recursive": "1"}, timeout=30)
            if r.status_code == 404:   # todavía no hay rama de historial: nada que restaurar
                with self._lock:
                    self._estado["restaurado_ok"] = True
                return 0
            r.raise_for_status()
            pref = c["carpeta"] + "/"
            for item in r.json().get("tree", []):
                if item.get("type") != "blob" or not item["path"].startswith(pref):
                    continue
                rel = item["path"][len(pref):]
                self._sha[rel] = item.get("sha")
                if rel.startswith(self.aparte):
                    continue
                destino = Path(base) / rel
                if destino.exists() and not (fusionar and rel.endswith(".json") and not rel.startswith(("copias/", "vistas/"))):
                    continue
                datos = _blob(c, item["sha"])
                if destino.exists():
                    try:
                        if fusionar(rel, datos):
                            n += 1
                    except Exception:  # noqa: BLE001
                        log.exception("respaldo GitHub: no se pudo juntar %s", rel)
                    continue
                _escribir(destino, datos)
                n += 1
        except Exception as e:  # noqa: BLE001
            log.exception("respaldo GitHub: no se pudo restaurar")
            with self._lock:
                self._estado["ultimo_error"] = f"{time.strftime('%H:%M')} · restaurar: {type(e).__name__}: {e}"
                self._estado["restaurado"] = False   # se reintenta en la próxima lectura, pasados 30 s
                self._fallo = time.time()
        else:
            with self._lock:
                self._estado["restaurado_ok"] = True
                self._estado["ultimo_error"] = None
        with self._lock:
            self._estado["restaurados"] += n
        return n


_futbol = Respaldo()
activo, estado, encolar, restaurar = _futbol.activo, _futbol.estado, _futbol.encolar, _futbol.restaurar
