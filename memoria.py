"""Memoria: que la app no pase del límite de Streamlit Cloud («This app has gone over its resource limits»).

Se activa con `import memoria` al comienzo de app.py.

  · Linux (Streamlit Cloud): Python con muchos hilos (descargas en paralelo, ligas en segundo plano) guarda la memoria que ya
    soltó en «arenas» de glibc, hasta 8 por núcleo, y no se la devuelve al sistema: la app crecía sin parar aunque los datos
    fueran los mismos. Se limita a 2 arenas y cada minuto se devuelve al sistema lo que quedó libre.
  · Cada 10 minutos se anota en el registro (Manage app → Logs) cuánta memoria usa: «[memoria] 612 MB · 31 hilos».
  · Válvula: si pasa de VALVULA_MB se sueltan las cachés que se vuelven a armar solas (lo descargado sigue en disco, ver turbo.py)
    y si pasa de VALVULA_DURA_MB, todas. Así la app se aligera en vez de caerse.
"""
import ctypes
import gc
import os
import sys
import threading
import time

VALVULA_MB = int(os.environ.get("MEMORIA_VALVULA_MB", 1200))
VALVULA_DURA_MB = int(os.environ.get("MEMORIA_VALVULA_DURA_MB", 1800))
PAUSA_VALVULA = 600    # segundos mínimos entre dos vaciados (si no, se vaciaría y se volvería a llenar sin parar)
CADA = 60              # cada cuánto se revisa
CADA_REGISTRO = 600    # cada cuánto se anota en el registro
M_ARENA_MAX = -8       # constante de glibc para mallopt

_libc = None


def _glibc():
    """La libc de Linux (o False en Windows y macOS, donde no hace falta)."""
    global _libc
    if _libc is None:
        _libc = False
        if sys.platform.startswith("linux"):
            try:
                _libc = ctypes.CDLL("libc.so.6")
            except OSError:
                pass
    return _libc


def rss_mb():
    """Memoria que ocupa ahora el proceso (MB), o None si no se puede leer."""
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/self/status", encoding="ascii") as f:
                for linea in f:
                    if linea.startswith("VmRSS:"):
                        return int(linea.split()[1]) // 1024
        elif sys.platform == "win32":
            from ctypes import wintypes

            class _Pmc(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                    (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                   "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                                                   "PagefileUsage", "PeakPagefileUsage")]
            c = _Pmc()
            c.cb = ctypes.sizeof(c)
            k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Pmc), wintypes.DWORD]
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
                return c.WorkingSetSize // 2**20
    except Exception:  # noqa: BLE001
        pass
    return None


def devolver(recolectar=False):
    """Devuelve al sistema la memoria libre (Linux). Con recolectar=True, antes junta la basura de Python."""
    if recolectar:
        gc.collect()
    libc = _glibc()
    if libc:
        try:
            libc.malloc_trim(0)
        except Exception:  # noqa: BLE001
            pass


def soltar_imagenes():
    """Vacía las capas de imagen que guardan los videos (textos, tarjetas, sombras): pueden ser cientos de MB y solo sirven
    mientras se dibuja un video."""
    for nombre in ("video_analisis", "video_pro", "video_fx"):
        mod = sys.modules.get(nombre)
        for f in list(vars(mod).values()) if mod else ():
            if hasattr(f, "cache_clear") and hasattr(f, "cache_info"):   # funciones con @lru_cache
                try:
                    f.cache_clear()
                except Exception:  # noqa: BLE001
                    pass


def vaciar(duro=False):
    """Suelta lo que se puede volver a armar. duro=False: imágenes de video, partidos por jugador y datos vencidos;
    duro=True: además todas las cachés de Streamlit y de ESPN."""
    m = sys.modules
    soltar_imagenes()
    try:
        fl = m.get("football_lineas")
        if fl and hasattr(fl, "_cargar_jugadores"):
            fl._cargar_jugadores.clear()
    except Exception:  # noqa: BLE001
        pass
    fb = m.get("football")
    if fb is not None and hasattr(fb, "_MEMO"):
        ahora = time.time()
        with fb._MEMO_LOCK:   # vencido = se seguía sirviendo mientras se renovaba por detrás
            for k in [k for k, v in fb._MEMO.items() if duro or ahora > v[0]]:
                del fb._MEMO[k]
    if duro:
        try:
            import streamlit as st
            st.cache_data.clear()
        except Exception:  # noqa: BLE001
            pass
        for nombre in ("football_espn", "football_recientes"):
            mod = m.get(nombre)
            if mod is not None and hasattr(mod, "limpiar_cache"):
                try:
                    mod.limpiar_cache()
                except Exception:  # noqa: BLE001
                    pass
    devolver(recolectar=True)


def _vigilar():
    registro = valvula = 0.0
    while True:
        time.sleep(CADA)
        try:
            devolver()
            mb, ahora = rss_mb(), time.time()
            if mb and mb > VALVULA_MB and ahora - valvula > PAUSA_VALVULA:
                duro = mb > VALVULA_DURA_MB
                vaciar(duro)
                valvula = ahora
                print(f"[memoria] válvula {'dura' if duro else 'suave'}: {mb} MB -> {rss_mb()} MB", flush=True)
            elif mb and ahora - registro > CADA_REGISTRO:
                print(f"[memoria] {mb} MB · {threading.active_count()} hilos", flush=True)
                registro = ahora
        except Exception:  # noqa: BLE001 - vigilar la memoria nunca debe romper la app
            pass


def iniciar():
    """Una sola vez por proceso (Streamlit vuelve a ejecutar app.py en cada clic, pero el módulo queda importado)."""
    libc = _glibc()
    if libc:
        try:
            libc.mallopt(M_ARENA_MAX, 2)
        except Exception:  # noqa: BLE001
            pass
    if not any(h.name == "memoria" for h in threading.enumerate()):
        threading.Thread(target=_vigilar, daemon=True, name="memoria").start()


if os.environ.get("MEMORIA", "1") != "0":
    iniciar()
