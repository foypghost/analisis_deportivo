"""⏱ Diagnóstico de velocidad de la sección de fútbol.

Mide cuánto tarda en el SERVIDOR cada tramo de la pantalla (marcas), cuántas veces se ejecuta la página por cada clic,
qué hay en las cachés y si ESPN trae datos de tiros, córners, faltas y fueras de juego. Todo se ve en un desplegable
al final de la página («⏱ Diagnóstico de velocidad»), con un bloque de texto listo para copiar o capturar.

Nunca rompe la app: si algo falla aquí, se ignora.
"""
import sys
import threading
import time

import streamlit as st

_SEG, _T0, _ULT, _NOTAS, _ARR, _N = "_dg_seg", "_dg_t0", "_dg_ult", "_dg_notas", "_dg_arr", "_dg_n"


def iniciar():
    """Llamar al principio de cada ejecución de la página."""
    try:
        ss, ahora = st.session_state, time.perf_counter()
        ss[_SEG], ss[_NOTAS], ss[_T0], ss[_ULT] = [], {}, ahora, ahora
        ss[_N] = ss.get(_N, 0) + 1
        arr = [x for x in ss.get(_ARR, []) if time.time() - x < 3]
        arr.append(time.time())
        ss[_ARR] = arr
    except Exception:  # noqa: BLE001
        pass


def marca(nombre):
    """Guarda lo que tardó el tramo desde la marca anterior hasta esta."""
    try:
        ss, ahora = st.session_state, time.perf_counter()
        ss.setdefault(_SEG, []).append((nombre, (ahora - ss.get(_ULT, ahora)) * 1000))
        ss[_ULT] = ahora
    except Exception:  # noqa: BLE001
        pass


def nota(clave, valor):
    try:
        st.session_state.setdefault(_NOTAS, {})[clave] = valor
    except Exception:  # noqa: BLE001
        pass


def resumen(d):
    """Qué trae una tabla de partidos: cuántos, de dónde y cuántos tienen cada estadística."""
    try:
        if d is None or len(d) == 0:
            return "sin partidos"
        partes = [f"{len(d)} partidos"]
        if "Temporada" in d:
            espn = int((d["Temporada"] == "ESPN").sum())
            partes.append(f"{espn} de ESPN / {len(d) - espn} de la liga")
        for etiqueta, col in (("tiros", "Tiros"), ("córners", "Corners"), ("faltas", "Faltas"), ("fueras de juego", "FueraJuego")):
            partes.append(f"{etiqueta}: {int(d[col].notna().sum())}/{len(d)} con dato" if col in d else f"{etiqueta}: columna ausente")
        return " · ".join(partes)
    except Exception as e:  # noqa: BLE001
        return f"(no se pudo resumir: {e})"


def _caches():
    out = []
    try:
        import football_recientes as fr
        with fr._lock:
            n, ref = len(fr._cache), len(fr._refrescando)
        out.append(f"Caché de ESPN: {n} entradas · {ref} renovándose por detrás")
    except Exception as e:  # noqa: BLE001
        out.append(f"Caché de ESPN: no disponible ({e})")
    try:
        import football_lineas as fl
        ahora = time.time()
        pre = {k: int(v - ahora) for k, v in fl._PRECARGA.items() if v > ahora}
        out.append("Precarga de ligas (segundos hasta repetirse): " + (", ".join(f"{k}: {v}" for k, v in pre.items()) or "ninguna"))
    except Exception as e:  # noqa: BLE001
        out.append(f"Precarga: no disponible ({e})")
    fb = sys.modules.get("football")
    if fb is not None and hasattr(fb, "_MEMO"):
        out.append(f"Memoria de ligas y temporadas: {len(fb._MEMO)} entradas")
    out.append(f"Hilos activos en el servidor: {threading.active_count()}")
    return out


def panel():
    """Dibuja el desplegable de diagnóstico (al final de la página)."""
    try:
        ss = st.session_state
        segs = list(ss.get(_SEG, []))
        total = (time.perf_counter() - ss.get(_T0, time.perf_counter())) * 1000
        resto = total - sum(m for _, m in segs)
        if resto > 1:
            segs.append(("Otros / dibujar el resto", resto))
        notas = ss.get(_NOTAS, {})
        seguidas = len(ss.get(_ARR, []))

        lineas = [f"Tiempo de ESTA ejecución en el servidor: {total:,.0f} ms",
                  f"Ejecuciones de la página en esta sesión: {ss.get(_N, 1)} · en los últimos 3 s: {seguidas}", "", "Tramos (ms · % del total):"]
        for nombre, ms in segs:
            pct = ms / total * 100 if total else 0
            aviso = "  ⚠ LENTO" if ms > 150 and pct > 30 else ""
            lineas.append(f"  {ms:7,.0f} ms · {pct:4.0f}% {'█' * int(pct / 4):<25} {nombre}{aviso}")
        lineas += ["", "Datos recibidos:"] + [f"  {k}: {v}" for k, v in notas.items()] + ["", "Estado interno:"] + [f"  {x}" for x in _caches()]

        avisos = []
        if seguidas > 1:
            avisos.append(f"La página se ejecutó {seguidas} veces en 3 s: un solo clic está provocando más de una ejecución.")
        for nombre, ms in segs:
            if "recientes" in nombre.lower() and ms > 400:
                avisos.append(f"«{nombre}» tardó {ms:,.0f} ms: la descarga de ESPN no estaba en caché (la precarga aún no terminó o expiró).")
            elif ms > 500:
                avisos.append(f"«{nombre}» tardó {ms:,.0f} ms: es un tramo lento.")
        if any("0/" in str(v) and "fueras de juego" in str(v) for v in notas.values()):
            avisos.append("Algún equipo tiene 0 partidos con dato de fueras de juego: ESPN no los devolvió (o la liga no usa ESPN).")
        if avisos:
            lineas += ["", "Avisos:"] + [f"  ⚠ {a}" for a in avisos]
        lineas += ["", "Nota: lo que tú notas = tiempo del servidor + viaje de red (unos 200–400 ms desde Chile)."]

        with st.expander("⏱ Diagnóstico de velocidad"):
            st.caption("Haz la acción lenta (por ejemplo, tocar un escudo), abre esto y mándame una captura o copia el texto.")
            c1, c2, c3 = st.columns(3)
            c1.metric("Esta ejecución", f"{total:,.0f} ms")
            c2.metric("Ejecuciones en 3 s", seguidas)
            c3.metric("Ejecuciones totales", ss.get(_N, 1))
            st.code("\n".join(lineas), language=None)
    except Exception:  # noqa: BLE001
        pass
