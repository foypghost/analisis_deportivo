"""Respaldo permanente del historial en GitHub (para Streamlit Community Cloud, que BORRA los archivos al reiniciar).

Cada archivo que guarda el historial (picks.json, lineas/AAAA-MM-DD.json, vistas/…, exportados/…) se sube también a una rama
aparte del repositorio (por defecto «historial»). Al arrancar, si la carpeta local está vacía, se descarga todo desde ahí.
Se usa una rama distinta a la de la app a propósito: Streamlit Cloud reinicia la app con cada commit en SU rama, no en las demás.

Configuración (Streamlit Cloud → tu app → ⋮ → Settings → Secrets):

    [github_historial]
    token = "github_pat_..."            # token con permiso «Contents: Read and write» sobre el repositorio
    repo = "tu_usuario/analisis_deportivo"
    rama = "historial"                  # opcional
    carpeta = "historial_futbol"        # opcional: carpeta dentro de la rama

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

_lock = threading.Lock()
_pendientes: dict = {}        # ruta relativa -> bytes (si se guarda dos veces antes de enviarse, va solo la última versión)
_sha: dict = {}               # ruta relativa -> sha del archivo en GitHub (hace falta para actualizarlo)
# restaurado = ya se intentó (o se está haciendo); restaurado_ok = terminó bien (solo entonces se sube algo)
_estado = {"ultimo_ok": None, "ultimo_error": None, "enviados": 0, "restaurados": 0, "restaurado": False, "restaurado_ok": False}
_hay_trabajo = threading.Event()
_hilo = None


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


def activo() -> bool:
    return _cfg() is not None


def estado() -> dict:
    c = _cfg()
    with _lock:
        return {**_estado, "activo": c is not None, "pendientes": len(_pendientes),
                "repo": c["repo"] if c else None, "rama": c["rama"] if c else None, "carpeta": c["carpeta"] if c else None}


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


def _ruta_remota(c, rel):
    return f"{c['carpeta']}/{rel}".replace("\\", "/")


def _sha_de(c, rel):
    r = requests.get(f"{_API}/repos/{c['repo']}/contents/{_ruta_remota(c, rel)}", headers=_h(c), params={"ref": c["rama"]}, timeout=20)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json().get("sha")


def _subir(c, rel, datos):
    url = f"{_API}/repos/{c['repo']}/contents/{_ruta_remota(c, rel)}"
    for intento in range(3):
        if rel not in _sha:
            _sha[rel] = _sha_de(c, rel)
        cuerpo = {"message": f"historial: {rel}", "branch": c["rama"], "content": base64.b64encode(datos).decode()}
        if _sha.get(rel):
            cuerpo["sha"] = _sha[rel]
        r = requests.put(url, headers=_h(c), json=cuerpo, timeout=60)
        if r.status_code in (200, 201):
            _sha[rel] = r.json()["content"]["sha"]
            return
        if r.status_code in (409, 422):   # el sha cambió (otro guardado): se vuelve a leer y se reintenta
            _sha.pop(rel, None)
            time.sleep(1 + intento)
            continue
        r.raise_for_status()
    raise RuntimeError(f"GitHub rechazó {rel} tras 3 intentos")


def _trabajar():
    rama_ok = False
    while True:
        _hay_trabajo.wait(30)
        _hay_trabajo.clear()
        c = _cfg()
        if not c:
            continue
        with _lock:
            listo, en_curso, base, fus = (_estado["restaurado_ok"], _estado["restaurado"], _estado.get("base"),
                                          _estado.get("fusionar"))
        if not listo:   # nunca se sube nada antes de traer lo que ya hay en GitHub (no se pisa el historial)
            if base and not en_curso:
                restaurar(Path(base), fus)
            with _lock:
                listo = _estado["restaurado_ok"]
            if not listo:
                time.sleep(60)
                _hay_trabajo.set()
                continue
        with _lock:
            lote = dict(_pendientes)
            _pendientes.clear()
        if not lote:
            continue
        try:
            if not rama_ok:
                _asegurar_rama(c)
                rama_ok = True
        except Exception as e:  # noqa: BLE001
            log.exception("respaldo GitHub: no se pudo preparar la rama")
            with _lock:
                _estado["ultimo_error"] = f"{time.strftime('%H:%M')} · rama: {type(e).__name__}: {e}"
                for k, v in lote.items():
                    _pendientes.setdefault(k, v)
            time.sleep(60)
            _hay_trabajo.set()
            continue
        for rel, datos in lote.items():
            try:
                _subir(c, rel, datos)
                with _lock:
                    _estado["ultimo_ok"] = time.time()
                    _estado["enviados"] += 1
            except Exception as e:  # noqa: BLE001
                log.exception("respaldo GitHub: no se pudo subir %s", rel)
                with _lock:
                    _estado["ultimo_error"] = f"{time.strftime('%H:%M')} · {rel}: {type(e).__name__}: {e}"
                    _pendientes.setdefault(rel, datos)   # se reintenta en la próxima vuelta
            time.sleep(0.3)                              # GitHub pide no hacer ráfagas de escrituras


def encolar(ruta: Path, base: Path = None, rel: str = None):
    """Pide subir `ruta` a GitHub, con la ruta relativa `rel` (o la de `ruta` dentro de `base`). No espera: lo hace el hilo de fondo."""
    global _hilo
    if not activo():
        return
    try:
        rel = rel or str(Path(ruta).resolve().relative_to(Path(base).resolve())).replace("\\", "/")
        datos = Path(ruta).read_bytes()
    except Exception:  # noqa: BLE001
        log.exception("respaldo GitHub: no se pudo leer %s", ruta)
        return
    with _lock:
        _pendientes[rel] = datos
        if _hilo is None or not _hilo.is_alive():
            _hilo = threading.Thread(target=_trabajar, daemon=True, name="respaldo-github")
            _hilo.start()
    _hay_trabajo.set()


def restaurar(base: Path, fusionar=None) -> int:
    """Descarga a `base` los archivos del historial que estén en GitHub y falten en el disco (una vez por arranque).
    Si un archivo ya existe en el disco y `fusionar(rel, bytes_de_github)` lo sabe juntar (devuelve True), se juntan los dos:
    así un guardado hecho antes de restaurar nunca pisa lo que ya estaba en GitHub. Devuelve cuántos archivos trajo o juntó."""
    c = _cfg()
    with _lock:
        if not c or _estado["restaurado"]:
            return 0
        _estado["restaurado"] = True
        _estado["base"] = str(base)
        _estado["fusionar"] = fusionar
    n = 0
    try:
        r = requests.get(f"{_API}/repos/{c['repo']}/git/trees/{c['rama']}", headers=_h(c), params={"recursive": "1"}, timeout=30)
        if r.status_code == 404:   # todavía no hay rama de historial: nada que restaurar
            with _lock:
                _estado["restaurado_ok"] = True
            return 0
        r.raise_for_status()
        pref = c["carpeta"] + "/"
        for item in r.json().get("tree", []):
            if item.get("type") != "blob" or not item["path"].startswith(pref):
                continue
            rel = item["path"][len(pref):]
            _sha[rel] = item.get("sha")
            destino = Path(base) / rel
            if destino.exists() and not (fusionar and rel.endswith(".json") and not rel.startswith(("copias/", "vistas/"))):
                continue
            b = requests.get(f"{_API}/repos/{c['repo']}/git/blobs/{item['sha']}", headers=_h(c), timeout=60)
            b.raise_for_status()
            datos = base64.b64decode(b.json()["content"])
            if destino.exists():
                try:
                    if fusionar(rel, datos):
                        n += 1
                except Exception:  # noqa: BLE001
                    log.exception("respaldo GitHub: no se pudo juntar %s", rel)
                continue
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(datos)
            n += 1
    except Exception as e:  # noqa: BLE001
        log.exception("respaldo GitHub: no se pudo restaurar")
        with _lock:
            _estado["ultimo_error"] = f"{time.strftime('%H:%M')} · restaurar: {type(e).__name__}: {e}"
            _estado["restaurado"] = False   # se reintenta en la próxima lectura
    else:
        with _lock:
            _estado["restaurado_ok"] = True
            _estado["ultimo_error"] = None
    with _lock:
        _estado["restaurados"] += n
    return n
