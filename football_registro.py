"""Fútbol · registro de pronósticos y simulaciones (el equivalente al «Historial» de la NBA).

Cada vez que ves «Próximos partidos», se guarda en disco, por partido:
  · las probabilidades del modelo (1X2, goles esperados, total, ambos marcan, marcador más probable) y las cuotas de ESPN;
  · los picks de jugadores y la simulación que trae el análisis;
  · la tarjeta tal como se vio (en archivos aparte, para que el historial principal siga siendo liviano).
Solo se conserva la última versión vista ANTES del partido. Cuando el partido termina, se lee el resultado en ESPN y se marca
qué mercados acertó el modelo y qué picks de jugadores se cumplieron.

Nada se borra con el tiempo: no hay límite de días ni de partidos. Protecciones para que no se pierda:
  · cada guardado vuelve a incluir los partidos que ya estaban en el archivo (no se pueden pisar por accidente);
  · copia anterior en `picks.bak.json` y una copia por mes en `copias/picks-AAAAMM.json` (se actualiza a diario, nunca se borra);
  · si el archivo principal desaparece, se recupera de la copia más reciente;
  · el botón «Descargar» y «Restaurar» del Historial permiten guardar y recuperar todo a mano.
Carpeta: `historial_futbol/` junto a este archivo, o la de la variable de entorno FUT_PICKS_DIR. Si tu servidor borra archivos al
reiniciar, apunta FUT_PICKS_DIR a una carpeta permanente (un disco o volumen persistente).

Uso desde football_proximos.py:
    football_registro.registrar(liga_espn, nombre_liga, partidos, analisis, vistas, dia)   # al mostrar los partidos
    football_registro.panel_historial()                                                    # pestaña «📊 Historial»
"""
import json
from html import escape as _esc
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import football_espn
import football_lineas as fl
import respaldo_github as rgh
from common import ZONA, get_json

log = logging.getLogger(__name__)

ESPN_MARCADOR = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/scoreboard"

_DIR = Path(os.environ.get("FUT_PICKS_DIR") or Path(__file__).parent / "historial_futbol")
_DIR_ANTIGUA = Path(__file__).parent / ".cache_picks_futbol"     # nombre de la primera versión: se mueve sola a la nueva
_DIR_COPIAS = _DIR / "copias"                 # una copia por mes; NUNCA se borra nada de aquí
_RUTA = _DIR / "picks.json"
_RUTA_BAK = _DIR / "picks.bak.json"          # última copia buena, antes de cada guardado
_DIR_VISTAS = _DIR / "vistas"                 # una tarjeta HTML por partido
_DIR_LINEAS = _DIR / "lineas"                 # «Líneas del día» y «Más mercados»: un archivo por día, nunca se borra
_ERR = "fut_pk_err"                           # último error de guardado (se muestra en el Historial)
_TS_RES = "fut_pk_res_ts"
_ESPERA_RESOLVER_S = 90                       # cada cuánto se buscan resultados nuevos (como máximo)
_DURACION_H = 2.0                             # horas desde el inicio hasta mirar si el partido terminó
_ANULAR_DIAS = 5                              # si pasan tantos días y ESPN no lo trae, se descarta
_MAX_SIM_BYTES = 200_000                      # tope de la simulación guardada por partido
_VERSION = 1
_SUMA_CAMBIO = ("tiros", "tp", "goles", "asist", "faltas", "amarillas")     # cuenta también lo que hizo quien entró por él, como en «Líneas»


# ---------------------------------------------------------------------------
# Guardado y lectura (atómico, con copia de seguridad)
# ---------------------------------------------------------------------------
def _json_def(o):
    """Para guardar lo que venga de numpy / pandas sin que falle todo el guardado."""
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "item"):
        return o.item()
    return str(o)


def _limpio(x):
    """Copia solo con tipos de JSON (numpy -> Python, NaN -> None)."""
    def fix(v):
        if isinstance(v, dict):
            return {str(k): fix(w) for k, w in v.items()}
        if isinstance(v, (list, tuple, set)):
            return [fix(w) for w in v]
        if isinstance(v, float) and v != v:
            return None
        return v
    return fix(json.loads(json.dumps(x, ensure_ascii=False, default=_json_def)))


# El pick de faltas del partido se quitó (10 dic 2026): lo que quedó guardado de él se borra para que no ocupe espacio. Los picks de faltas de
# JUGADORES no se tocan.
_RE_FALTAS = re.compile(r'<div class="pr-t[^"]*"><small>(?:(?!</small>).)*\bfaltas\b', re.I)
_RE_DIV = re.compile(r"<(/?)div\b")


def _html_sin_faltas(html):
    """La tarjeta guardada sin los recuadros de faltas del partido."""
    html, desde = (html or "").replace("🦶 Pick disparos por equipo", "👟 Pick remates totales de un equipo"), 0      # título que duró unas horas
    while (m := _RE_FALTAS.search(html, desde)):
        hondo = 0
        for d in _RE_DIV.finditer(html, m.start()):
            hondo += -1 if d[1] else 1
            if not hondo:
                html = html[:m.start()] + html[html.index(">", d.end()) + 1:]
                desde = m.start()
                break
        else:                      # HTML cortado: no se toca
            desde = m.end()
    return html


def _sin_faltas(e):
    """Quita de un partido del historial las líneas de faltas recordadas. Modifica `e` y lo devuelve."""
    if isinstance(e, dict) and isinstance(e.get("lineas"), dict):
        for k in ("faltas", "c2:faltas"):
            e["lineas"].pop(k, None)
    return e


def _leer_dict(ruta):
    d = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(d, dict):
        raise ValueError("el historial no es un diccionario")
    return d


def _fusionar_remoto(rel, datos) -> bool:
    """Junta un archivo traído de GitHub con el que ya hay en el disco (no se pierde nada de ninguno de los dos)."""
    remoto = json.loads(datos.decode("utf-8"))
    if rel == "picks.json" and isinstance(remoto, dict):
        local = _leer_dict(_RUTA)
        if _union(local, remoto):
            tmp = _RUTA.with_suffix(".tmp")
            tmp.write_text(json.dumps(local, ensure_ascii=False, default=_json_def), encoding="utf-8")
            os.replace(tmp, _RUTA)
            rgh.encolar(_RUTA, _DIR)
        return True
    if rel.startswith("lineas/") and isinstance(remoto, dict):
        ruta = _DIR / rel
        local = json.loads(ruta.read_text(encoding="utf-8"))
        part = {**(remoto.get("partidos") or {}), **(local.get("partidos") or {})}   # lo local (más nuevo) manda
        if len(part) != len(local.get("partidos") or {}):
            local["partidos"] = part
            tmp = ruta.with_suffix(".tmp")
            tmp.write_text(json.dumps(local, ensure_ascii=False, default=_json_def), encoding="utf-8")
            os.replace(tmp, ruta)
            rgh.encolar(ruta, _DIR)
        return True
    return False


def _restaurar():
    """Al arrancar (Streamlit Cloud borra el disco): trae el historial guardado en GitHub. Solo hace algo la primera vez."""
    if rgh.activo() and not rgh.estado()["restaurado"]:
        try:
            _DIR.mkdir(parents=True, exist_ok=True)
            rgh.restaurar(_DIR, _fusionar_remoto)
        except Exception:  # noqa: BLE001
            log.exception("no se pudo restaurar el historial desde GitHub")


def cargar() -> dict:
    """El historial guardado. {} si no existe; si está dañado, se aparta una copia y se usa la última copia buena
    (nunca se devuelve {} en silencio, porque el siguiente guardado pisaría todo)."""
    _restaurar()
    _migrar_carpeta_antigua()
    if not _RUTA.exists():
        for origen in (_RUTA_BAK, *_copias_recientes()):
            try:
                if origen.exists():
                    return _leer_dict(origen)
            except Exception:  # noqa: BLE001
                continue
        return {}
    try:
        return _leer_dict(_RUTA)
    except Exception as e:  # noqa: BLE001
        log.exception("no se pudo leer el historial de fútbol")
        aviso = f"el historial no se pudo leer ({type(e).__name__})"
        try:
            import shutil
            dest = _RUTA.with_name(f"picks.danado-{time.strftime('%Y%m%d-%H%M%S')}.json")
            shutil.copy2(_RUTA, dest)
            aviso += f"; se apartó una copia en {dest.name}"
        except Exception:  # noqa: BLE001
            pass
        st.session_state[_ERR] = aviso
        for origen in (_RUTA_BAK, *_copias_recientes()):
            try:
                return _leer_dict(origen)
            except Exception:  # noqa: BLE001
                continue
        return {}


def _copias_recientes():
    """Copias mensuales, de la más nueva a la más vieja."""
    try:
        return sorted(_DIR_COPIAS.glob("picks-*.json"), reverse=True)
    except Exception:  # noqa: BLE001
        return []


def _migrar_carpeta_antigua():
    """La primera versión guardaba en .cache_picks_futbol: si existe y la nueva carpeta no, se mueve entera."""
    try:
        if _DIR_ANTIGUA.exists() and not _DIR.exists() and _DIR != _DIR_ANTIGUA:
            _DIR_ANTIGUA.rename(_DIR)
    except Exception:  # noqa: BLE001
        log.exception("no se pudo mover la carpeta antigua del historial")


def _copia_mensual():
    """Una copia por mes (actualizada como mucho una vez al día). Nunca se borra ninguna."""
    try:
        destino = _DIR_COPIAS / f"picks-{datetime.now():%Y%m}.json"
        if destino.exists() and time.time() - destino.stat().st_mtime < 86400:
            return
        _DIR_COPIAS.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_suffix(".tmp")
        tmp.write_bytes(_RUTA.read_bytes())
        os.replace(tmp, destino)
    except Exception:  # noqa: BLE001
        log.exception("no se pudo hacer la copia mensual del historial")


def _union(reg: dict, otro: dict) -> int:
    """Añade a `reg` los partidos de `otro` que le faltan; si un partido está en los dos, se queda el más avanzado
    (con resultado antes que pendiente). Devuelve cuántos partidos se añadieron o mejoraron."""
    n = 0
    for k, v in (otro or {}).items():
        if not isinstance(v, dict):
            continue
        a = reg.get(k)
        if a is None or (v.get("final") and not a.get("final")) or (v.get("jug_ok") and a.get("final") and not a.get("jug_ok")):
            reg[k] = v
            n += 1
    return n


def guardar(reg: dict) -> bool:
    _restaurar()   # primero lo que ya hay en GitHub: así este guardado lo incluye
    try:
        _DIR.mkdir(parents=True, exist_ok=True)
        try:   # nunca se pierde un partido ya guardado: lo que está en el archivo y falta en `reg` se conserva
            _union(reg, _leer_dict(_RUTA))
        except Exception:  # noqa: BLE001
            pass
        try:   # antes de pisar el archivo, se conserva la versión anterior si estaba sana
            previo = _RUTA.read_bytes()
            json.loads(previo)
            _RUTA_BAK.write_bytes(previo)
        except Exception:  # noqa: BLE001
            pass
        for e in reg.values():
            _sin_faltas(e)
        tmp = _RUTA.with_suffix(".tmp")
        tmp.write_text(json.dumps(reg, ensure_ascii=False, default=_json_def), encoding="utf-8")
        os.replace(tmp, _RUTA)
        rgh.encolar(_RUTA, _DIR)   # copia permanente en GitHub (si está configurado)
        _copia_mensual()
        return True
    except Exception as e:  # noqa: BLE001
        log.exception("no se pudo guardar el historial de fútbol")
        st.session_state[_ERR] = f"{type(e).__name__}: {e}"
        return False


# ---------------------------------------------------------------------------
# Líneas del día (tablas Top) guardadas para siempre: un JSON por día con los datos de cada partido tal como se vieron.
# Se suman partidos a lo largo del día (los que ya empezaron dejan de salir en «Hoy», pero aquí se quedan).
# ---------------------------------------------------------------------------
def _ruta_lineas(dia_txt):
    return _DIR_LINEAS / f"{re.sub(r'[^0-9-]', '', dia_txt)}.json"


def leer_lineas(dia_txt) -> dict:
    """{id de partido: datos} de ese día ({} si no hay). Si el archivo está dañado, se usa su copia .bak."""
    _restaurar()
    for ruta in (_ruta_lineas(dia_txt), _ruta_lineas(dia_txt).with_suffix(".bak")):
        try:
            d = json.loads(ruta.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d.get("partidos", d)
        except FileNotFoundError:
            continue
        except Exception:  # noqa: BLE001
            log.exception("líneas guardadas: no se pudo leer %s", ruta)
    return {}


def guardar_lineas(dia_txt, partidos: dict) -> bool:
    """Suma `partidos` ({id: datos}) a los ya guardados de ese día (lo nuevo reemplaza a lo viejo del MISMO partido, pero si lo nuevo
    no trae «m» se conserva el anterior). Escritura atómica con copia .bak. True si se guardó."""
    try:
        _DIR_LINEAS.mkdir(parents=True, exist_ok=True)
        ruta = _ruta_lineas(dia_txt)
        todo = leer_lineas(dia_txt)
        for pid, d in partidos.items():
            viejo = todo.get(pid) or {}
            nuevo = {**viejo, **{k: v for k, v in d.items() if v is not None}}
            if isinstance(nuevo.get("m"), dict) and "faltas" in nuevo["m"]:      # mercado quitado: no se acumula
                nuevo["m"] = {k: v for k, v in nuevo["m"].items() if k != "faltas"}
            todo[pid] = nuevo
        if ruta.exists():
            previo = ruta.read_bytes()
            json.loads(previo)                      # solo se respalda una copia buena
            ruta.with_suffix(".bak").write_bytes(previo)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "dia": dia_txt, "actualizado": time.time(), "partidos": _limpio(todo)},
                                  ensure_ascii=False, default=_json_def), encoding="utf-8")
        os.replace(tmp, ruta)
        rgh.encolar(ruta, _DIR)
        return True
    except Exception as e:  # noqa: BLE001
        log.exception("líneas guardadas: no se pudo guardar %s", dia_txt)
        st.session_state[_ERR] = f"no se pudieron guardar las líneas del {dia_txt}: {e}"
        return False


def dias_lineas() -> list:
    """Días con líneas guardadas ('AAAA-MM-DD'), del más reciente al más antiguo."""
    _restaurar()
    try:
        return sorted((r.stem for r in _DIR_LINEAS.glob("*.json") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", r.stem)), reverse=True)
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------------------
# Exportación automática a una carpeta (archivos para abrir a mano: HTML y CSV/Excel), un subcarpeta por día:
#   <carpeta>/AAAA-MM/AAAA-MM-DD/lineas.html · lineas.csv · pronosticos.csv
# La carpeta se elige en el Historial (se recuerda en historial_futbol/config.json) o con la variable FUT_EXPORT_DIR.
# ---------------------------------------------------------------------------
_RUTA_CONFIG = _DIR / "config.json"


def _config() -> dict:
    try:
        return json.loads(_RUTA_CONFIG.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def carpeta_exportacion() -> Path:
    """Carpeta donde se escriben las copias legibles. Por defecto historial_futbol/exportados."""
    c = _config().get("export_dir") or os.environ.get("FUT_EXPORT_DIR")
    return Path(c).expanduser() if c else _DIR / "exportados"


def fijar_carpeta_exportacion(ruta: str):
    """Guarda la carpeta elegida (texto vacío = volver a la de por defecto). Devuelve (ok, mensaje)."""
    ruta = str(ruta or "").strip().strip('"')
    try:
        if ruta:
            p = Path(ruta).expanduser()
            p.mkdir(parents=True, exist_ok=True)
            prueba = p / ".prueba_escritura"
            prueba.write_text("ok", encoding="utf-8")
            prueba.unlink()
        _DIR.mkdir(parents=True, exist_ok=True)
        cfg = _config()
        cfg["export_dir"] = ruta or None
        _RUTA_CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return True, f"Las copias se guardarán en: {carpeta_exportacion()}"
    except Exception as e:  # noqa: BLE001
        return False, f"No se puede escribir en esa carpeta ({type(e).__name__}: {e}). Revisa la ruta o los permisos."


def exportar(dia_txt, archivos: dict) -> bool:
    """Escribe {nombre: texto} en <carpeta>/AAAA-MM/AAAA-MM-DD/ (escritura atómica). True si se pudo."""
    try:
        destino = carpeta_exportacion() / dia_txt[:7] / dia_txt
        destino.mkdir(parents=True, exist_ok=True)
        for nombre, texto in archivos.items():
            if texto is None:
                continue
            tmp = destino / (nombre + ".tmp")
            # utf-8 con BOM en los CSV: Excel muestra bien tildes y eñes al abrirlos con doble clic
            tmp.write_text(texto, encoding="utf-8-sig" if nombre.endswith(".csv") else "utf-8")
            os.replace(tmp, destino / nombre)
            rgh.encolar(destino / nombre, rel=f"exportados/{dia_txt[:7]}/{dia_txt}/{nombre}")   # se ven directo en GitHub
        return True
    except Exception as e:  # noqa: BLE001
        log.exception("exportación: no se pudo escribir %s", dia_txt)
        st.session_state[_ERR] = f"no se pudo exportar el {dia_txt} a {carpeta_exportacion()}: {e}"
        return False


def pronosticos_csv(dia_txt) -> str | None:
    """CSV (separado por «;», como lo abre Excel en español) con los pronósticos de ese día y, si ya terminó, su resultado."""
    filas = []
    for e in cargar().values():
        try:
            f_loc = pd.Timestamp(e.get("fecha")).tz_convert(ZONA)
        except Exception:  # noqa: BLE001
            continue
        if f"{f_loc:%Y-%m-%d}" != dia_txt:
            continue
        fin, res = e.get("final") or {}, e.get("res") or {}
        ok = lambda k: "" if k not in res or res[k].get("ok") is None else ("Sí" if res[k]["ok"] else "No")  # noqa: E731
        pc = lambda k: None if e.get(k) is None else round(100 * e[k])  # noqa: E731
        filas.append({"Hora": f"{f_loc:%H:%M}", "Liga": e.get("liga") or e.get("liga_espn"),
                      "Local": (e.get("local") or {}).get("nombre"), "Visita": (e.get("visita") or {}).get("nombre"),
                      "% Local": pc("p_l"), "% Empate": pc("p_x"), "% Visita": pc("p_v"),
                      "Goles esp. local": None if e.get("ll") is None else round(e["ll"], 2),
                      "Goles esp. visita": None if e.get("lv") is None else round(e["lv"], 2),
                      "% Ambos anotan": pc("btts"),
                      "Resultado": f'{fin["gl"]:g}-{fin["gv"]:g}' if fin else ("Anulado" if e.get("anulado") else "Pendiente"),
                      "Acertó 1X2": ok("1x2"), "Acertó total": ok("total"), "Acertó ambos anotan": ok("btts"),
                      "Acertó marcador": ok("marcador"), "Guardado tarde": "Sí" if e.get("tarde") else ""})
    if not filas:
        return None
    df = pd.DataFrame(filas).sort_values(["Hora", "Liga"])
    for c in [c for c in df.columns if c.startswith("%")]:
        df[c] = df[c].astype("Int64")   # «66», no «66,0», aunque haya celdas vacías
    return df.to_csv(index=False, sep=";", decimal=",")


def _ruta_vista(clave):
    return _DIR_VISTAS / (re.sub(r"[^\w.-]", "_", clave) + ".json")


def _guardar_vista(clave, vista):
    try:
        _DIR_VISTAS.mkdir(parents=True, exist_ok=True)
        ruta = _ruta_vista(clave)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(vista, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, ruta)
        rgh.encolar(ruta, _DIR)
        return True
    except Exception:  # noqa: BLE001
        log.exception("no se pudo guardar la tarjeta de %s", clave)
        return False


def _leer_vista(clave):
    try:
        v = json.loads(_ruta_vista(clave).read_text(encoding="utf-8"))
        if isinstance(v, dict) and v.get("html"):
            limpia = _html_sin_faltas(v["html"])
            if limpia != v["html"]:      # tarjeta de antes: se vuelve a guardar sin el recuadro de faltas
                v["html"] = limpia
                _guardar_vista(clave, v)
        return v
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# Instantánea de un partido
# ---------------------------------------------------------------------------
def _fecha(e):
    """Hora de inicio (UTC, con zona) de una entrada del registro, o None."""
    f = pd.to_datetime(e.get("fecha"), utc=True, errors="coerce")
    return None if pd.isna(f) else f.to_pydatetime()


def _equipo(x):
    return {"nombre": x.get("nombre"), "abbr": x.get("abbr"), "espn_id": str(x.get("espn_id") or "")}


def _picks(lista):
    campos = ("nombre", "k", "stat", "texto", "linea", "conf", "riesgo", "fr", "hit")
    return [{c: pk.get(c) for c in campos} | {"real": None, "ok": None} for pk in lista or []]


def _instantanea(liga_espn, liga_nombre, p, pr, dia):
    """Lo que se guarda de un partido: modelo, picks, simulación y cuotas (la tarjeta va aparte)."""
    reg = pr.get("reg") or {}

    def g(k):
        v = reg.get(k)
        return pr.get(k) if v is None else v

    marcador = g("marcador")
    con_picks = bool(g("con_picks"))
    sim = {k: v for k, v in pr.items() if "sim" in str(k).lower()}
    if sim:
        try:
            sim = _limpio(sim)
            if len(json.dumps(sim)) > _MAX_SIM_BYTES:
                sim = None
        except Exception:  # noqa: BLE001
            sim = None
    return {"id": str(p["id"]), "liga_espn": liga_espn, "liga": liga_nombre or liga_espn, "fecha": p.get("fecha"),
            "dia": f"{dia:%Y-%m-%d}", "local": _equipo(p["local"]), "visita": _equipo(p["visita"]),
            "p_l": g("p_l"), "p_x": g("p_x"), "p_v": g("p_v"), "ll": g("ll"), "lv": g("lv"), "total": g("total"),
            "btts": g("btts"), "marcador": list(marcador) if marcador else None,
            "linea_total": p.get("linea_total"), "linea_txt": p.get("linea_txt"), "cuotas": p.get("cuotas"),
            "con_picks": con_picks,
            "picks_l": _picks(g("picks_l")) if con_picks else [], "picks_v": _picks(g("picks_v")) if con_picks else [],
            "sim": sim or None, "lineas": pr.get("vistas"), "segura": _segura(pr.get("segura")),
            "v": _VERSION, "visto": int(time.time()), "final": None, "res": None, "jug_ok": False}


def _segura(s):
    """Los dos picks de «⭐ Lo más seguro contra este rival» (football_analisis._html_segura: la línea del partido y el jugador), cada uno
    con lo que prometía y su resultado aún vacío. None si el análisis no los mostró."""
    if not s or not (s.get("linea") or s.get("jugador")):
        return None
    return {k: ({**s[k], "ok": None, "real": None} if s.get(k) else None) for k in ("linea", "jugador")}


def texto_segura(tipo, x, e):
    """(acertó, qué pasó) de un pick de «Lo más seguro» (`tipo` «linea» o «jugador») de un partido terminado; None si aún no se sabe.
    `acertó` es None cuando no cuenta: el jugador no jugó, la apuesta se devuelve o no hubo dato para comprobarla."""
    if not x or not e.get("final"):
        return None
    if tipo == "jugador":
        if x.get("ok") is not None:
            return x["ok"], f'{"Acertó" if x["ok"] else "Falló"} · tuvo {float(x.get("real") or 0):g}' + (" con su cambio" if x.get("cambio") else "")
        if e.get("jug_ok") or x.get("revisado"):
            return None, "No jugó: no cuenta"
        return (None, "Sin alineaciones de ESPN: no cuenta") if e.get("jug_error") else None
    if x.get("ok") is not None:
        return x["ok"], f'{"Acertó" if x["ok"] else "Falló"}' + (f' · {x["real"]}' if x.get("real") else "")
    if x.get("nulo"):
        return None, x.get("real") or "Se devuelve"
    return (None, "Sin dato para comprobarla") if x.get("nd") else None


def lineas_vistas(liga_espn, pid):
    """Las líneas que ya se mostraron de un partido (football_analisis.VISTAS), para mantenerlas aunque la app se reinicie."""
    return dict(_sin_faltas(cargar().get(f"{liga_espn}:{pid}") or {}).get("lineas") or {})


def sin_registrar(liga_espn, partidos):
    """Los partidos de la lista que todavía no están en el historial."""
    reg = cargar()
    return [p for p in partidos if f"{liga_espn}:{p['id']}" not in reg]


def registrar(liga_espn, liga_nombre, partidos, analisis, vistas, dia, permitir_tarde=False):
    """Guarda (o actualiza, mientras el partido no empiece) los partidos que se están mostrando.

    permitir_tarde  también guarda, UNA sola vez, los partidos que ya empezaron o terminaron y no estaban guardados (quedan marcados
                    con «tarde»: su pronóstico se calculó con el partido ya en juego, así que pudo ver datos del propio partido).

    analisis  {id del partido: análisis completo (el `pr` de football_proximos)}
    vistas    {id del partido: {"cab": html de la cabecera, "html": html del cuerpo}} tal como se vio

    Cada partido se guarda por separado: si uno falla, los demás igual se guardan y el error queda anotado. True si todo salió bien."""
    reg, cambio, errores = cargar(), False, []
    ahora = datetime.now(timezone.utc)
    for p in partidos:
        pr = analisis.get(p["id"])
        if not pr:
            continue
        clave = f"{liga_espn}:{p['id']}"
        previo = reg.get(clave) or {}
        if previo.get("final") or previo.get("anulado"):
            continue
        ini = pd.to_datetime(p.get("fecha"), utc=True, errors="coerce")
        if pd.isna(ini):
            continue
        tarde = ini.to_pydatetime() <= ahora
        if tarde and (not permitir_tarde or previo):   # empezado: ya no es un pronóstico «antes del partido»
            continue
        try:
            nuevo = _sin_faltas(_limpio(_instantanea(liga_espn, liga_nombre, p, pr, dia)))
            if tarde:
                nuevo["tarde"] = True
        except Exception as e:  # noqa: BLE001
            log.exception("registro: no se pudo preparar el partido %s", p["id"])
            errores.append(f"{p['id']}: {type(e).__name__}: {e}")
            continue
        if previo.get("con_picks") and not nuevo["con_picks"]:
            continue   # visto antes con datos de jugadores: no se degrada
        if {k: v for k, v in previo.items() if k != "visto"} == {k: v for k, v in nuevo.items() if k != "visto"}:
            continue
        reg[clave] = nuevo
        cambio = True
        v = (vistas or {}).get(p["id"])
        if v and v.get("html"):
            _guardar_vista(clave, {"cab": v.get("cab", ""), "html": _html_sin_faltas(v["html"])})
    if cambio and not guardar(reg):
        errores.append("no se pudo escribir el archivo del historial")
    if errores:
        st.session_state[_ERR] = "; ".join(errores)[:300]
    elif cambio:
        st.session_state.pop(_ERR, None)
    return not errores


# ---------------------------------------------------------------------------
# Resultados: se leen de ESPN cuando el partido termina
# ---------------------------------------------------------------------------
def _num(x):
    if isinstance(x, dict):
        x = x.get("value", x.get("displayValue"))
    try:
        v = float(x)
        return None if v != v else v
    except (TypeError, ValueError):
        return None


@st.cache_data(ttl=120, show_spinner=False, max_entries=150)
def _marcadores(liga, dia):
    """{id del partido: {estado, completed, nombre, gl, gv}} del scoreboard de ESPN para ese día (YYYYMMDD). Lanza error si ESPN falla."""
    js = get_json(ESPN_MARCADOR.format(liga=liga), params={"dates": dia})
    out = {}
    for ev in js.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        tipo = (comp.get("status") or ev.get("status") or {}).get("type") or {}
        cs = comp.get("competitors") or []
        loc = next((c for c in cs if c.get("homeAway") == "home"), None)
        vis = next((c for c in cs if c.get("homeAway") == "away"), None)
        if not loc or not vis:
            continue
        out[str(ev.get("id"))] = {"estado": tipo.get("state"), "completed": bool(tipo.get("completed")), "nombre": tipo.get("name") or "",
                                  "gl": _num(loc.get("score")), "gv": _num(vis.get("score"))}
    return out


def _marcador_fotmob(liga, pid):
    """Como una entrada de _marcadores, para un partido de las ligas cuyo calendario se lee de FotMob (id «fm…», ver
    football_proximos._DE_FOTMOB). None si FotMob no lo trae."""
    x = next((x for x in football_espn.partidos_fotmob(liga) if f"fm{x['id']}" == str(pid)), None)
    if x is None:
        return None
    gl, gv = x["goles"] if x["terminado"] and x["goles"] else (None, None)
    return {"estado": "post" if gl is not None else "in" if x["empezado"] else "pre", "completed": gl is not None,
            "nombre": ("STATUS_POSTPONED" if x.get("aplazado") else "STATUS_CANCELED") if x["anulado"] else "", "gl": gl, "gv": gv}


def _evaluar(e, gl, gv):
    """Qué mercados acertó el modelo. Cada uno: {pred, real, ok} (ok=None si hay empate exacto con la línea)."""
    res, tot = {}, gl + gv
    pl, px, pv = e.get("p_l"), e.get("p_x"), e.get("p_v")
    if None not in (pl, px, pv):
        pred = max((("l", pl), ("x", px), ("v", pv)), key=lambda t: t[1])
        real = "l" if gl > gv else "v" if gv > gl else "x"
        res["1x2"] = {"pred": pred[0], "p": round(pred[1], 3), "real": real, "ok": pred[0] == real}
    if e.get("total") is not None:
        linea = float(e.get("linea_total") or 2.5)
        mas = e["total"] > linea
        res["total"] = {"linea": linea, "pred": "Más" if mas else "Menos", "p": None, "real": tot,
                        "ok": None if tot == linea else (tot > linea) == mas}
    if e.get("btts") is not None:
        si = e["btts"] >= 0.5
        res["btts"] = {"pred": "Sí" if si else "No", "p": round(e["btts"] if si else 1 - e["btts"], 3),
                       "real": "Sí" if (gl > 0 and gv > 0) else "No", "ok": si == (gl > 0 and gv > 0)}
    if e.get("marcador"):
        i, j = e["marcador"][0], e["marcador"][1]
        res["marcador"] = {"pred": f"{int(i)}-{int(j)}", "real": f"{int(gl)}-{int(gv)}", "ok": (int(i), int(j)) == (int(gl), int(gv))}
    return res


def _cerrar(e, gl, gv):
    e["final"] = {"gl": gl, "gv": gv}
    e["res"] = _evaluar(e, gl, gv)


def _marcar_pick(pk, jug):
    """Anota en el pick lo que hizo su jugador (`jug`: {id: jugador} de su equipo en el partido)."""
    j = jug.get(str(pk["k"]))
    if j is None:                      # no jugó: el pick queda sin resultado (no cuenta ni a favor ni en contra)
        pk["real"], pk["ok"] = None, None
        return
    nombres = fl._STATS_J.get(pk["stat"], ((), ""))[0]
    suplente = jug.get(str(j.get("cambio"))) if pk["stat"] in _SUMA_CAMBIO else None
    v, v_sup = (next((x["stats"][n] for n in nombres if n in x["stats"]), 0.0) if x else 0.0 for x in (j, suplente))
    pk["real"], pk["ok"], pk["cambio"] = v + v_sup, bool(v + v_sup > float(pk["linea"])), v_sup > 0


def _resolver_jugadores(e):
    """Marca cada pick de jugador (y el jugador de «Lo más seguro») con lo que hizo en el partido. True si se pudo; False si ESPN aún no
    trae alineaciones."""
    seguro = (e.get("segura") or {}).get("jugador")
    if not (e.get("picks_l") or e.get("picks_v") or seguro):
        return True
    js = get_json(fl.ESPN_RESUMEN.format(liga=e["liga_espn"]), params={"event": e["id"]})
    ros = fl._parse_resumen(js)
    if not ros:
        return False
    for lado, tid in (("picks_l", e["local"]["espn_id"]), ("picks_v", e["visita"]["espn_id"])):
        if not e.get(lado):
            continue
        if str(tid) not in ros:
            return False
        jug = {j["id"]: j for j in ros[str(tid)]}
        for pk in e[lado]:
            _marcar_pick(pk, jug)
    if seguro:
        tid = str(e["local" if seguro.get("lado") == "l" else "visita"]["espn_id"])
        if tid not in ros:
            return False
        _marcar_pick(seguro, {j["id"]: j for j in ros[tid]})
    return True


def resolver(reg: dict) -> bool:
    """Busca el resultado de los partidos pendientes y marca los aciertos. Devuelve True si algo cambió (hay que guardar)."""
    ahora, cambio = datetime.now(timezone.utc), False
    for e in reg.values():
        if e.get("anulado"):
            continue
        if not e.get("final"):
            ini = _fecha(e)
            if ini is None or ahora < ini + timedelta(hours=_DURACION_H):
                continue                       # aún no terminó
            dias = {ini.strftime("%Y%m%d"), ini.astimezone(ZoneInfo("America/New_York")).strftime("%Y%m%d"),
                    ini.astimezone(ZoneInfo(ZONA)).strftime("%Y%m%d")}
            info = None
            if str(e["id"]).startswith("fm"):   # liga que ESPN ya no cubre: el resultado sale de FotMob
                try:
                    info = _marcador_fotmob(e["liga_espn"], e["id"])
                except Exception:  # noqa: BLE001
                    info = None
                dias = ()
            for d in sorted(dias):
                try:
                    m = _marcadores(e["liga_espn"], d)
                except Exception:  # noqa: BLE001
                    continue
                if str(e["id"]) in m:
                    info = m[str(e["id"])]
                    break
            if info is None:
                if ahora - ini > timedelta(days=_ANULAR_DIAS):
                    e["anulado"], cambio = "ESPN no trae el partido", True
                continue
            nombre = str(info.get("nombre") or "").upper()
            if (info["completed"] or info["estado"] == "post") and info["gl"] is not None and info["gv"] is not None:
                _cerrar(e, info["gl"], info["gv"])
                cambio = True
            elif "POSTPONED" in nombre or "CANCEL" in nombre or "ABANDON" in nombre:
                e["anulado"], cambio = "suspendido o cancelado", True
        if e.get("final") and not e.get("jug_ok"):
            intentos = int(e.get("jug_intentos") or 0)
            try:
                ok = _resolver_jugadores(e)
            except Exception:  # noqa: BLE001
                ok = False
            e["jug_intentos"] = intentos + 1
            if ok or e["jug_intentos"] >= 6:   # tras varios intentos se deja sin resultado de jugadores
                e["jug_ok"] = bool(ok)
                if not ok:
                    e["jug_error"] = True
            cambio = True
    return cambio


def resolver_y_guardar(reg: dict, forzar=False) -> dict:
    """Con un descanso mínimo entre búsquedas (para no consultar ESPN en cada clic)."""
    ahora = time.time()
    if not forzar and ahora - st.session_state.get(_TS_RES, 0) < _ESPERA_RESOLVER_S:
        return reg
    st.session_state[_TS_RES] = ahora
    try:
        if resolver(reg):
            guardar(reg)
    except Exception:  # noqa: BLE001
        log.exception("no se pudieron resolver los partidos del historial")
    return reg


# ---------------------------------------------------------------------------
# Pantalla «📊 Historial»
# ---------------------------------------------------------------------------
_NOMBRE_1X2 = {"l": "Local", "x": "Empate", "v": "Visita"}


def _porc(k, n):
    return f"{100 * k / n:.0f}%" if n else "–"


def _tabla_mercados(entradas):
    filas = []
    for clave, etq in (("1x2", "Ganador (1X2)"), ("total", "Total de goles"), ("btts", "Ambos marcan"), ("marcador", "Marcador exacto")):
        oks = [e["res"][clave]["ok"] for e in entradas if e.get("res") and clave in e["res"] and e["res"][clave]["ok"] is not None]
        filas.append({"Mercado": etq, "Aciertos": sum(oks), "Partidos": len(oks), "%": _porc(sum(oks), len(oks))})
    pk = [p for e in entradas if e.get("final") for p in (e.get("picks_l") or []) + (e.get("picks_v") or []) if p.get("ok") is not None]
    filas.append({"Mercado": "Picks de jugadores", "Aciertos": sum(p["ok"] for p in pk), "Partidos": len(pk),
                  "%": _porc(sum(p["ok"] for p in pk), len(pk))})
    return pd.DataFrame(filas), pk


def _tabla_confianza(picks):
    filas = []
    niveles = ((0.55, 0.62, "55–61 %"), (0.62, 0.70, "62–69 %"),      # los de ahora (cuota ≈ 1.40–1.50)
               (0.70, 0.80, "70–79 %"), (0.80, 0.90, "80–89 %"), (0.90, 1.01, "90 % o más"))     # los guardados antes del 5 dic 2026
    for lo, hi, etq in niveles:
        sub = [p for p in picks if p.get("conf") is not None and lo <= p["conf"] < hi]
        filas.append({"Confianza del pick": etq, "Aciertos": sum(p["ok"] for p in sub), "Picks": len(sub),
                      "Acierto real": _porc(sum(p["ok"] for p in sub), len(sub))})
    return pd.DataFrame(filas)


def _tabla_partido(e):
    r, f = e.get("res") or {}, e.get("final")
    filas = []
    if "1x2" in r:
        x = r["1x2"]
        filas.append({"Mercado": "Ganador (1X2)", "Modelo": f"{_NOMBRE_1X2[x['pred']]} ({x['p']:.0%})", "Real": _NOMBRE_1X2[x["real"]], "": "✅" if x["ok"] else "❌"})
    if "total" in r:
        x = r["total"]
        filas.append({"Mercado": f"Total de goles ({x['linea']:g})", "Modelo": f"{x['pred']} de {x['linea']:g}", "Real": f"{x['real']:g} goles",
                      "": "➖" if x["ok"] is None else "✅" if x["ok"] else "❌"})
    if "btts" in r:
        x = r["btts"]
        filas.append({"Mercado": "Ambos marcan", "Modelo": f"{x['pred']} ({x['p']:.0%})", "Real": x["real"], "": "✅" if x["ok"] else "❌"})
    if "marcador" in r:
        x = r["marcador"]
        filas.append({"Mercado": "Marcador más probable", "Modelo": x["pred"], "Real": x["real"], "": "✅" if x["ok"] else "❌"})
    return pd.DataFrame(filas) if f else pd.DataFrame()


def _tabla_picks(e):
    filas = []
    for lado in ("picks_l", "picks_v"):
        eq = (e["local"] if lado == "picks_l" else e["visita"]).get("nombre")
        for p in e.get(lado) or []:
            filas.append({"Jugador": p["nombre"], "Equipo": eq, "Pick": f"Más de {p['linea']:g} {p['texto']}",
                          "Confianza": f"{(p.get('conf') or 0):.0%}", "Racha": p.get("hit"),
                          "Real": "–" if p.get("real") is None else f"{p['real']:g}",
                          "": "no jugó" if (e.get("final") and p.get("ok") is None and e.get("jug_ok")) else
                              "" if p.get("ok") is None else "✅" if p["ok"] else "❌"})
    return pd.DataFrame(filas)


_TIPOS_SEGURA = (("linea", "Línea del partido"), ("jugador", "Jugador"))


def _fila_segura(etq, picks):
    k = sum(bool(x["ok"]) for x in picks)
    prom = [float(x["conf"]) for x in picks if x.get("conf") is not None]
    return {"Pick": etq, "Aciertos": k, "Picks": len(picks), "Acierto real": _porc(k, len(picks)),
            "Prometía": f"{sum(prom) / len(prom):.0%}" if prom else "–"}


def _tabla_segura(entradas):
    """«⭐ Lo más seguro contra este rival»: cuántos picks del cuadro acertaron frente al % que prometían (el que mostraba el cuadro).
    Solo los que tienen resultado: el jugador que no jugó o la línea que se devuelve no cuentan."""
    filas, todos = [], []
    for tipo, etq in _TIPOS_SEGURA:
        picks = [s[tipo] for e in entradas for s in [e.get("segura") or {}] if s.get(tipo) and s[tipo].get("ok") is not None]
        todos += picks
        filas.append(_fila_segura(etq, picks))
    filas.append(_fila_segura("Los dos", todos))
    return pd.DataFrame(filas), len(todos)


def _pick_segura(tipo, x):
    if tipo == "jugador":
        que = x.get("minimo") or "más de {:g} {}".format(float(x.get("linea") or 0), x.get("texto") or x.get("stat"))
        return "{} · {}".format(x.get("nombre"), que)
    return "{}: {}".format(x.get("mercado"), x.get("linea"))


def _lista_segura(entradas, tope=40):
    """Los picks de «Lo más seguro» uno por uno, del partido más nuevo al más viejo: qué prometía y qué pasó."""
    filas = []
    for e in entradas:
        s, f = e.get("segura") or {}, e.get("final")
        marcador = "{:g}–{:g}".format(f["gl"], f["gv"]) if f else "vs"
        partido = "{} {} {}".format(e["local"].get("nombre"), marcador, e["visita"].get("nombre"))
        for tipo, etq in _TIPOS_SEGURA:
            x = s.get(tipo)
            if not x:
                continue
            r = texto_segura(tipo, x, e)
            icono = ("🚫" if e.get("anulado") else "⏳" if r is None else "➖" if r[0] is None else "✅" if r[0] else "❌")
            filas.append({"Fecha": _hora_local(e), "Partido": partido, "Tipo": etq, "Pick": _pick_segura(tipo, x),
                          "Prometía": "–" if x.get("conf") is None else f'{float(x["conf"]):.0%}', "Resultado": icono,
                          "Qué pasó": e["anulado"] if e.get("anulado") else "Pendiente" if r is None else r[1]})
            if len(filas) >= tope:
                return pd.DataFrame(filas)
    return pd.DataFrame(filas)


def _seccion_segura(entradas, cerradas):
    """«⭐ Lo más seguro contra este rival» en el Historial: cuánto acierta lo que promete el cuadro y cada pick con lo que pasó."""
    con = [e for e in entradas if (e.get("segura") or {}).get("linea") or (e.get("segura") or {}).get("jugador")]
    if not con:
        return
    ids = {id(e) for e in con}
    st.markdown("##### ⭐ Lo más seguro contra este rival")
    tabla, n = _tabla_segura([e for e in cerradas if id(e) in ids])
    if n:
        st.dataframe(tabla, hide_index=True, use_container_width=True)
        st.caption("«Prometía» es el % medio que mostraba el cuadro en esos picks. Si el acierto real queda cerca o por encima, lo que "
                   "promete se cumple. No cuentan los jugadores que no jugaron ni las líneas que se devuelven o no se pudieron comprobar.")
    else:
        st.caption("Todavía ningún pick del cuadro tiene resultado: cuando terminen los partidos, aquí verás cuántos acertó.")
    st.dataframe(_lista_segura(con), hide_index=True, use_container_width=True)
    st.caption("Se guardan los dos picks del cuadro (la línea del partido y el jugador) de cada partido cuyo análisis se abrió antes de "
               "empezar, tal como se vieron por última vez.")


def _hora_local(e):
    f = _fecha(e)
    return "" if f is None else f.astimezone(ZoneInfo(ZONA)).strftime("%d/%m/%Y %H:%M")


_CSS_BANDA = """
.hr-c{margin:0 0 10px;padding:16px 18px;border-radius:16px;background:#fff;border:1px solid #e2e8f4;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.hr-c small.t{display:block;margin-bottom:8px;font-size:.64rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:#64748b;text-align:center}
.hr-c .bar{display:flex;height:9px;border-radius:99px;overflow:hidden;background:#e2e8f0}
.hr-c .bar i{display:block;height:100%}
.hr-c .pct{display:flex;justify-content:space-between;margin:6px 0 12px;font-size:.78rem;color:#64748b;font-weight:600}
.hr-c .pct b{color:#0f172a}
.hr-c .st{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px}
.hr-c .st div{padding:8px 10px;border-radius:12px;background:#f8fafc;border:1px solid #eef2f7}
.hr-c .st small{display:block;font-size:.6rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase;color:#94a3b8}
.hr-c .st b{font-size:1.05rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums}
.hr-b{display:flex;align-items:center;flex-wrap:wrap;gap:10px 18px;margin:2px 0 12px;padding:12px 16px;border-radius:14px;
  background:#fff;border:1px solid #e2e8f4;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.hr-b.fin{border-left:4px solid #0f172a}.hr-b.pend{border-left:4px solid #f59e0b;background:#fffbeb}
.hr-m{display:flex;align-items:center;gap:10px;font-weight:800;font-size:1.05rem;color:#0f172a}
.hr-m b{padding:2px 10px;border-radius:9px;background:#0f172a;color:#fff;font-variant-numeric:tabular-nums}
.hr-m small{font-size:.62rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;color:#64748b}
.hr-ok{display:flex;flex-wrap:wrap;gap:6px;margin-left:auto}
.hr-ok span{padding:3px 10px;border-radius:99px;font-size:.74rem;font-weight:700;border:1px solid #e2e8f0;background:#f8fafc;color:#475569}
.hr-ok span.si{background:#ecfdf5;border-color:#a7f3d0;color:#047857}.hr-ok span.no{background:#fef2f2;border-color:#fecaca;color:#b91c1c}
"""


def _tarjeta_corta(e, L, V):
    """Versión corta de la tarjeta (con los datos guardados) para los partidos sin tarjeta completa."""
    if any(e.get(k) is None for k in ("p_l", "p_x", "p_v")):
        return ""
    pl, px, pv = (round(100 * e[k]) for k in ("p_l", "p_x", "p_v"))
    datos = []
    if e.get("ll") is not None and e.get("lv") is not None:
        datos.append(("Goles esperados", f"{e['ll']:.1f} – {e['lv']:.1f}"))
    if e.get("total") is not None:
        datos.append(("Total esperado", f"{e['total']:.1f}"))
    if e.get("btts") is not None:
        datos.append(("Ambos anotan", f"{round(100 * e['btts'])}%"))
    if e.get("marcador"):
        datos.append(("Marcador probable", f"{int(e['marcador'][0])} – {int(e['marcador'][1])}"))
    st_ = "".join(f"<div><small>{a}</small><b>{b}</b></div>" for a, b in datos)
    return (f'<div class="hr-c"><small class="t">Pronóstico del modelo</small><div class="bar"><i style="width:{pl}%;background:#4f46e5"></i>'
            f'<i style="width:{px}%;background:#cbd5e1"></i><i style="width:{max(0, 100 - pl - px)}%;background:#f59e0b"></i></div>'
            f'<div class="pct"><span>{_esc(str(L))} <b>{pl}%</b></span><span>Empate {px}%</span><span><b>{pv}%</b> {_esc(str(V))}</span></div>'
            f'<div class="st">{st_}</div></div>')


def _banda_resultado(e, L, V):
    """Franja sobre la tarjeta: resultado final y qué acertó el modelo (o «pendiente»). Sus estilos (_CSS_BANDA) los pone panel_historial()."""
    f, res = e.get("final"), e.get("res") or {}
    if not f:
        txt = f"🚫 Anulado: {e['anulado']}" if e.get("anulado") else "⏳ Pendiente: cuando termine el partido aquí aparece el resultado y si acertó"
        return f'<div class="hr-b pend"><span class="hr-m"><small>Resultado</small></span><span>{txt}</span></div>'
    nombres = {"1x2": "Ganador", "total": "Total de goles", "btts": "Ambos anotan", "marcador": "Marcador exacto"}
    chips = "".join(f'<span class="{"si" if r.get("ok") else "no"}">{"✅" if r.get("ok") else "❌"} {nombres.get(k, k)}</span>'
                    for k, r in res.items() if k in nombres and r.get("ok") is not None)
    return (f'<div class="hr-b fin"><span class="hr-m"><small>Final</small>{_esc(str(L))} <b>{f["gl"]:g} – {f["gv"]:g}</b> {_esc(str(V))}</span>'
            f'<span class="hr-ok">{chips}</span></div>')


_fragmento = getattr(st, "fragment", None) or (lambda f: f)


def _expansor(titulo, clave):
    """Expansor que solo arma lo de dentro al abrirlo (`.open`, Streamlit 1.5x en adelante); en los viejos, uno normal (`.open` es None)."""
    try:
        return st.expander(titulo, key=clave, on_change="rerun")
    except TypeError:
        return st.expander(titulo)


def _titulo_partido(e):
    L, V, f = e["local"].get("nombre"), e["visita"].get("nombre"), e.get("final")
    if f:
        ok = (e.get("res") or {}).get("1x2", {}).get("ok")
        icono = "➖" if ok is None else "✅" if ok else "❌"
        return f"{icono} {L} {f['gl']:g}–{f['gv']:g} {V} · {_hora_local(e)}" + (" · ⏱ guardado tarde" if e.get("tarde") else "")
    if e.get("anulado"):
        return f"🚫 {L} vs {V} · {_hora_local(e)} · {e['anulado']}"
    return f"⏳ {L} vs {V} · {_hora_local(e)}" + (" · ⏱ guardado tarde" if e.get("tarde") else "")


@_fragmento
def _partido_guardado(e):
    """Un partido de «Pronósticos por partido». Su tarjeta (unos 60 KB) solo se arma al abrirlo: antes iban las 20 enteras dentro de los
    expansores cerrados en cada clic. En un fragmento: abrirlo, cerrarlo o ver sus tablas solo vuelve a dibujar este partido."""
    caja = _expansor(_titulo_partido(e), f"fut_hist_exp_{e['liga_espn']}_{e['id']}")
    if getattr(caja, "open", None) is False:      # cerrado: nada que armar (None = Streamlit viejo, se arma como antes)
        return
    L, V, f = e["local"].get("nombre"), e["visita"].get("nombre"), e.get("final")
    with caja:
        v = _leer_vista(f"{e['liga_espn']}:{e['id']}")
        st.markdown(_banda_resultado(e, L, V), unsafe_allow_html=True)
        if e.get("tarde"):
            st.caption("⏱ Guardado con el partido ya empezado o terminado: el pronóstico se calculó entonces y pudo ver datos del propio partido.")
        if v and v.get("html"):
            import football_proximos as fp   # aquí dentro: football_proximos importa este módulo
            # la MISMA tarjeta de simulación de «Próximos», tal como se vio antes del partido (mismos estilos)
            with st.container(key=f"fut_prox_fila_h_{re.sub(r'[^0-9A-Za-z_]', '_', str(e['liga_espn']))}_{e['id']}"):
                st.markdown(f'<div class="cr-ana"><details class="gm" open><summary>{v.get("cab", "")}</summary>'
                            f'<div class="gm-b">{fp.marcador_de([e])(e, v["html"])}</div></details></div>', unsafe_allow_html=True)
        else:
            corta = _tarjeta_corta(e, L, V)
            if corta:
                st.markdown(corta, unsafe_allow_html=True)
            st.caption("La tarjeta completa (picks de tarjetas, córners, total y jugadores) se guarda al apretar «Ver análisis» del "
                       "partido antes de que empiece.")
        if st.toggle("Ver detalle en tablas", key=f"fut_hist_tab_{e['liga_espn']}_{e['id']}"):
            if all(e.get(k) is not None for k in ("p_l", "p_x", "p_v")):
                extra = f" · goles esperados {e['ll']:.2f}–{e['lv']:.2f}" if e.get("ll") is not None and e.get("lv") is not None else ""
                st.markdown(f"**Modelo:** {L} {e['p_l']:.0%} · Empate {e['p_x']:.0%} · {V} {e['p_v']:.0%}{extra}")
            t = _tabla_partido(e)
            if not t.empty:
                st.dataframe(t, hide_index=True, use_container_width=True)
            tp = _tabla_picks(e)
            if not tp.empty:
                st.markdown("**Picks de jugadores**")
                st.dataframe(tp, hide_index=True, use_container_width=True)
                if f and e.get("jug_error"):
                    st.caption("ESPN no trajo las alineaciones de este partido: los picks de jugadores quedaron sin resultado.")
            elif not e.get("con_picks"):
                st.caption("Este partido se vio con «Datos de jugadores» apagado: no hay picks guardados.")
        st.caption(f"{e.get('liga', '')} · guardado por última vez {datetime.fromtimestamp(e.get('visto', 0)):%d/%m %H:%M}")


def panel_historial():
    """Pestaña «📊 Historial»: aciertos del modelo y de los picks, y cada partido guardado con su tarjeta."""
    reg = cargar()
    c_f, c_b = st.columns([3, 1.3], vertical_alignment="bottom")
    if c_b.button("🔄 Buscar resultados", key="fut_hist_buscar", use_container_width=True,
                  help="Lee en ESPN los partidos que ya terminaron y marca los aciertos."):
        forzar = True
    else:
        forzar = False
    with st.spinner("Buscando resultados…"):
        reg = resolver_y_guardar(reg, forzar)
        try:      # «Lo más seguro»: completa los guardados antes y marca las líneas que ya se pueden comprobar
            import football_proximos as fp   # aquí dentro: football_proximos importa este módulo
            if fp.resolver_segura(reg):
                guardar(reg)
        except Exception:  # noqa: BLE001 - sin esto el Historial se ve igual, solo sin esos resultados
            log.exception("historial: no se pudo completar «Lo más seguro»")
    if st.session_state.get(_ERR):
        st.warning(f"Aviso del historial: {st.session_state[_ERR]}")
    if not reg:
        st.info("Todavía no hay partidos guardados. Se guardan solos al abrir «Hoy» o «Mañana»; cuando terminen, aquí verás si el modelo acertó.")
        st.caption(f"Carpeta: {_DIR}")
        return
    ligas = sorted({e.get("liga") or e["liga_espn"] for e in reg.values()})
    sel = c_f.selectbox("Liga", ["Todas las ligas"] + ligas, key="fut_hist_liga")
    entradas = [e for e in reg.values() if sel == "Todas las ligas" or (e.get("liga") or e["liga_espn"]) == sel]
    entradas.sort(key=lambda e: e.get("fecha") or "", reverse=True)
    n_tarde = sum(1 for e in entradas if e.get("tarde"))
    incluir_tarde = True
    if n_tarde:
        incluir_tarde = st.toggle(f"Contar en los aciertos los {n_tarde} partido(s) guardados con el partido ya empezado", True,
                                  key="fut_hist_tarde",
                                  help="Se guardaron cuando el partido ya había empezado o terminado, así que el pronóstico pudo ver datos del "
                                       "propio partido (sobre todo los picks de jugadores). Apágalo para medir solo los pronósticos hechos antes.")
    cerradas = [e for e in entradas if e.get("final") and (incluir_tarde or not e.get("tarde"))]
    pend = [e for e in entradas if not e.get("final") and not e.get("anulado")]

    m1, m2, m3 = st.columns(3)
    m1.metric("Partidos guardados", len(entradas))
    m2.metric("Con resultado", len(cerradas))
    m3.metric("Pendientes", len(pend))
    if cerradas:
        tabla, picks = _tabla_mercados(cerradas)
        st.markdown("##### Acierto del modelo")
        st.dataframe(tabla, hide_index=True, use_container_width=True)
        if picks:
            st.markdown("##### Picks de jugadores según su confianza")
            st.dataframe(_tabla_confianza(picks), hide_index=True, use_container_width=True)
            st.caption("Si el acierto real de cada nivel es parecido a su confianza, el modelo está bien calibrado. Los jugadores que no "
                       "jugaron no cuentan.")
    else:
        st.info("Aún no hay partidos terminados. Cuando acaben, aquí aparecerán los aciertos.")
    _seccion_segura(entradas, cerradas)

    st.markdown(f"<style>{_CSS_BANDA}</style>", unsafe_allow_html=True)      # los estilos de la franja de cada partido, una sola vez
    st.markdown("##### Partidos")
    tope = st.slider("Partidos a mostrar", 5, 100, 20, 5, key="fut_hist_n") if len(entradas) > 10 else len(entradas)
    for e in entradas[:tope]:
        _partido_guardado(e)
    if len(entradas) > tope:
        st.caption(f"Hay {len(entradas) - tope} partidos más; sube el control «Partidos a mostrar».")
    with st.expander("♻️ Restaurar una copia (JSON)"):
        subido = st.file_uploader("Archivo historial_futbol.json", type="json", key="fut_hist_subir")
        if subido is not None and st.button("Añadir al historial", key="fut_hist_restaurar"):
            try:
                otro = json.loads(subido.getvalue().decode("utf-8"))
                if not isinstance(otro, dict):
                    raise ValueError("el archivo no es un historial")
                actual = cargar()
                n = _union(actual, otro)
                if n and not guardar(actual):
                    st.error("No se pudo guardar el historial restaurado.")
                else:
                    st.success(f"Se añadieron o mejoraron {n} partidos. Los que ya tenías no se tocan.")
            except Exception as e:  # noqa: BLE001
                st.error(f"No se pudo leer el archivo: {e}")
    st.download_button("⬇️ Descargar historial (JSON)", json.dumps(reg, ensure_ascii=False, default=_json_def),
                       file_name="historial_futbol.json", mime="application/json", key="fut_hist_descarga",
                       help="Copia de seguridad: útil si tu servidor borra archivos al reiniciar.")
    st.caption(f"Se guarda en {_DIR}. Nada se borra con el tiempo. Si tu servidor borra archivos al reiniciar, apunta la variable "
               "FUT_PICKS_DIR a una carpeta permanente.")
