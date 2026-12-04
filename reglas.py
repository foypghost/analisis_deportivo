"""Reglas propias de alerta sobre jugadores.

Una regla es una condición que escribes tú, por ejemplo:

    «Stephen Curry supera 4.5 triples en 4 de sus últimos 5 partidos»

y la app te avisa cuando pasa de NO cumplirse a cumplirse (opcionalmente también cuando deja de cumplirse).

Piezas de una regla
  jugador · estadística (PTS, REB, AST, combinaciones, 3PM, STL, BLK) · condición (más de / menos de) · línea
  · ventana «k de los últimos n» · filtro de sede (todos / solo local / solo visita) · incluir playoffs · avisar al dejar de cumplirse

Reglas de cálculo (las mismas que usa graficos.py)
  · «Más de» cuenta un partido solo si el valor es ESTRICTAMENTE mayor que la línea; «menos de», estrictamente menor.
    Un partido exactamente en la línea (empate) no cuenta para ninguno de los dos lados.
  · La ventana son los n partidos más recientes que pasan los filtros (sede / playoffs) y tienen dato de esa estadística.
    Si no hay n partidos, la regla queda «sin datos suficientes» y NO cambia de estado (nunca avisa por falta de datos).
  · Los partidos se ordenan por fecha aquí mismo (el historial de ESPN llega sin ordenar).

Cómo avisa (ver avisos_reglas)
  · La primera evaluación de una regla solo toma el estado de partida: no avisa de lo que ya se cumplía al crearla.
  · Avisa solo en el CAMBIO de estado, nunca en cada revisión.
  · Si los datos «retroceden» (la fecha del último partido es anterior a la ya vista: p. ej. falló la descarga de la
    temporada actual y solo llegó la anterior), esa evaluación se ignora para no provocar avisos falsos.
  · Una regla apagada o borrada olvida su estado: al reactivarla vuelve a tomar punto de partida.

Archivos: reglas_alertas.json (las reglas, escritura atómica) y, dentro de alertas_estado.json, la clave «reglas» (estado).
Este módulo NO importa alertas.py (alertas.py es quien lo usa), así que no hay dependencias circulares.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from html import escape as e

import streamlit as st

import favoritos_datos as fd
import nba

try:                      # historial de partidos por jugador (el mismo que usa la vista Jugadores)
    import nba_h2h_jugadores as h
except Exception:  # noqa: BLE001
    h = None

_CARPETA = os.path.dirname(os.path.abspath(__file__))
ARCHIVO = os.path.join(_CARPETA, "reglas_alertas.json")
MAX_REGLAS = 30
MAX_N = 20
MAX_LINEA = 200.0
CONTEXTO_MAX_MIN = 48 * 60            # «su equipo juega…» solo si el partido es en las próximas 48 h

# clave: (etiqueta, nombre en frases, componentes que se suman)
STATS = {
    "PTS": ("Puntos", "puntos", ("PTS",)),
    "REB": ("Rebotes", "rebotes", ("REB",)),
    "AST": ("Asistencias", "asistencias", ("AST",)),
    "REB+AST": ("Reb + Ast", "rebotes + asistencias", ("REB", "AST")),
    "PTS+REB": ("Pts + Reb", "puntos + rebotes", ("PTS", "REB")),
    "PTS+AST": ("Pts + Ast", "puntos + asistencias", ("PTS", "AST")),
    "P+R+A": ("Pts + Reb + Ast", "puntos + rebotes + asistencias", ("PTS", "REB", "AST")),
    "3PM": ("Triples", "triples", ("3PM",)),
    "STL": ("Robos", "robos", ("STL",)),
    "BLK": ("Tapones", "tapones", ("BLK",)),
}
LADOS = {"mas": "Más de", "menos": "Menos de"}
LOCS = {"todos": "Todos los partidos", "local": "Solo de local", "visita": "Solo de visita"}
_SEDE = {"local": "Local", "visita": "Visita"}


# ---------------------------------------------------------------- validación y almacenamiento
def _flotante(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _clave(r) -> tuple:
    """Lo que hace «igual» a una regla (sin id, nombre ni opciones de aviso)."""
    return (r["pid"], r["stat"], r["lado"], r["linea"], r["k"], r["n"], r["loc"], r["playoffs"])


def normalizar(d):
    """Regla válida y con tipos correctos, o None si algo no cuadra. Nunca lanza excepciones."""
    if not isinstance(d, dict):
        return None
    pid = str(d.get("pid", "")).strip()
    stat, lado, loc = d.get("stat"), d.get("lado"), d.get("loc", "todos")
    if not (isinstance(stat, str) and isinstance(lado, str) and isinstance(loc, str)):
        return None
    linea = _flotante(d.get("linea"))
    try:
        n, k = int(d.get("n")), int(d.get("k"))
    except (TypeError, ValueError):
        return None
    if not pid.isdigit() or stat not in STATS or lado not in LADOS or loc not in LOCS:
        return None
    if linea is None or not (0 <= linea <= MAX_LINEA) or not (1 <= n <= MAX_N and 1 <= k <= n):
        return None
    r = {"pid": pid, "jugador": str(d.get("jugador") or f"Jugador {pid}").strip()[:80] or f"Jugador {pid}",
         "stat": stat, "lado": lado, "linea": round(linea, 2), "k": k, "n": n, "loc": loc,
         "playoffs": bool(d.get("playoffs", True)), "avisar_fin": bool(d.get("avisar_fin", False)),
         "activa": bool(d.get("activa", True)), "nombre": str(d.get("nombre") or "").strip()[:60]}
    rid = str(d.get("id") or "")
    ok_id = 1 <= len(rid) <= 16 and all(c.isalnum() or c in "_-" for c in rid)
    r["id"] = rid if ok_id else hashlib.sha1(repr(_clave(r)).encode()).hexdigest()[:8]   # estable aunque se relea el archivo
    try:
        r["creada"] = int(float(d.get("creada") or time.time()))
    except (TypeError, ValueError):
        r["creada"] = int(time.time())
    return r


def cargar() -> list[dict]:
    """Reglas guardadas (las inválidas o repetidas se descartan en silencio)."""
    try:
        with open(ARCHIVO, encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(datos, list):
        return []
    out, vistos = [], set()
    for d in datos:
        r = normalizar(d)
        if r and r["id"] not in vistos:
            vistos.add(r["id"])
            out.append(r)
    return out[:MAX_REGLAS]


def guardar(lista) -> bool:
    """Escritura atómica: se escribe un archivo temporal y se reemplaza, así un corte a mitad no deja el archivo roto."""
    tmp = ARCHIVO + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(lista, f, ensure_ascii=False, indent=1)
        os.replace(tmp, ARCHIVO)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def agregar(d):
    """(ok, mensaje, regla). Rechaza datos inválidos, reglas repetidas y pasar del máximo."""
    r = normalizar({**(d if isinstance(d, dict) else {}), "id": uuid.uuid4().hex[:8], "creada": time.time(), "activa": True})
    if r is None:
        return False, "La regla no es válida: revisa el jugador, la línea y la ventana.", None
    lista = cargar()
    if len(lista) >= MAX_REGLAS:
        return False, f"Llegaste al máximo de {MAX_REGLAS} reglas. Borra alguna para crear otra.", None
    if any(_clave(x) == _clave(r) for x in lista):
        return False, "Ya tienes una regla idéntica.", None
    lista.append(r)
    if not guardar(lista):
        return False, "No se pudo guardar el archivo de reglas (¿permisos de escritura?).", None
    return True, "Regla guardada.", r


def actualizar(rid, **campos) -> bool:
    """Cambia «activa» y/o «avisar_fin» de una regla. Ignora cualquier otro campo."""
    lista, cambio = cargar(), False
    for r in lista:
        if r["id"] == rid:
            for k, v in campos.items():
                if k in ("activa", "avisar_fin") and r[k] != bool(v):
                    r[k], cambio = bool(v), True
    return guardar(lista) if cambio else False


def eliminar(rid) -> bool:
    lista = cargar()
    nueva = [r for r in lista if r["id"] != rid]
    return len(nueva) != len(lista) and guardar(nueva)


def hay_activas() -> bool:
    return any(r["activa"] for r in cargar())


# ---------------------------------------------------------------- cálculo (funciones puras)
def valor_stat(g, stat):
    """Valor de la estadística (o suma de componentes) en un partido; None si falta alguno."""
    total = 0.0
    for comp in STATS[stat][2]:
        v = _flotante(g.get(comp))
        if v is None:
            return None
        total += v
    return total


def _cuenta(r, v) -> bool:
    return v > r["linea"] if r["lado"] == "mas" else v < r["linea"]


def evaluar(r, juegos) -> dict:
    """Evalúa la regla contra el historial (sin ordenar, con cualquier mezcla de temporadas/fases).

    Devuelve {estado: 'cumple'|'no'|'sin_datos', ok, k, n, disp, items, firma, fecha_ult, empates}.
    `items` va del partido más antiguo al más reciente de la ventana: {v, ok, empate, fecha, rival, sede}."""
    base = []
    for g in juegos or []:
        if not isinstance(g, dict):
            continue
        if r["loc"] != "todos" and g.get("sede") != _SEDE[r["loc"]]:
            continue
        if not r["playoffs"] and g.get("fase") != "Temporada regular":
            continue
        v = valor_stat(g, r["stat"])
        if v is not None:
            base.append((g, v))
    base.sort(key=lambda gv: (str(gv[0].get("fecha", "")), str(gv[0].get("event", ""))), reverse=True)
    ventana = base[: r["n"]]
    items = [{"v": v, "ok": _cuenta(r, v), "empate": v == r["linea"], "fecha": str(g.get("fecha", "")),
              "rival": str(g.get("rival", "?")), "sede": str(g.get("sede", ""))} for g, v in reversed(ventana)]
    ok = sum(1 for it in items if it["ok"])
    ult = ventana[0][0] if ventana else {}
    res = {"ok": ok, "k": r["k"], "n": r["n"], "disp": len(ventana), "items": items,
           "firma": f'{ult.get("fecha", "")}:{ult.get("event", "")}', "fecha_ult": str(ult.get("fecha", "")),
           "empates": sum(1 for it in items if it["empate"])}
    res["estado"] = "sin_datos" if len(ventana) < r["n"] else ("cumple" if ok >= r["k"] else "no")
    return res


def sugerir_linea(juegos, stat, n=10) -> float:
    """Promedio de sus últimos n partidos redondeado a .5 (como propone la vista Jugadores); 0.5 si no hay datos."""
    vals = []
    for g in sorted([x for x in juegos or [] if isinstance(x, dict)], key=lambda g: (str(g.get("fecha", "")), str(g.get("event", ""))), reverse=True):
        v = valor_stat(g, stat)
        if v is not None:
            vals.append(v)
        if len(vals) == n:
            break
    return max(0.5, round(sum(vals) / len(vals) * 2) / 2) if vals else 0.5


def historial_jugador(pid) -> list[dict]:
    """Partidos de la temporada actual y la anterior (con playoffs; los filtros los aplica evaluar). Nunca lanza."""
    if h is None:
        return []
    try:
        act = nba.temporada_actual()
        return list(h._historial(str(pid), [act, act - 1], True))
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------- textos
def _filtro(r) -> str:
    return {"local": " de local", "visita": " de visita"}.get(r["loc"], "")


def _en_k_de_n(k, n) -> str:
    """'en 4 de sus últimos 5 partidos' / 'en su último partido'."""
    if n == 1:
        return "en su último partido"
    return f"en {k} de sus últimos {n} partidos"


def describir(r) -> str:
    """Descripción corta: 'Triples más de 4.5 · 4 de los últimos 5 (de local)'."""
    ventana = "en el último partido" if r["n"] == 1 else f'{r["k"]} de los últimos {r["n"]}'
    extra = {"local": " · de local", "visita": " · de visita"}.get(r["loc"], "") + ("" if r["playoffs"] else " · sin playoffs")
    return f'{STATS[r["stat"]][0]} {LADOS[r["lado"]].lower()} {r["linea"]:g} · {ventana}{extra}'


def titulo(r) -> str:
    return r["nombre"] or f'{r["jugador"]}: {describir(r)}'


def frase(r, res, cumple) -> str:
    verbo = "superó" if r["lado"] == "mas" else "quedó por debajo de"
    base = f'{r["jugador"]} {verbo} {r["linea"]:g} {STATS[r["stat"]][1]} {_en_k_de_n(res["ok"], r["n"])}{_filtro(r)}'
    return base + "." if cumple else f'Ya no se cumple: {base}; tu regla pedía {r["k"]}.'


# ---------------------------------------------------------------- avisos
def _num_json(v):
    return int(v) if float(v).is_integer() else round(float(v), 1)


def _contexto_partido(eq) -> str:
    try:
        prox = fd.calendario_seguro(eq["id"]).get("proximo")
        if prox and prox.get("estado") == "pre":
            texto, mins = fd.cuando(prox["fecha"])
            if mins is not None and 0 <= mins <= CONTEXTO_MAX_MIN:
                return f'Su equipo juega {texto} {"vs" if prox.get("local") else "@"} {prox.get("rival", "?")}.'
    except Exception:  # noqa: BLE001
        pass
    return ""


def construir_aviso(r, res, cumple) -> dict:
    """Aviso v2 (lo dibuja movimiento.py). Mismo esquema que alertas.alerta()."""
    try:
        eq = fd.equipo_de_jugador(r["pid"])
    except Exception:  # noqa: BLE001
        eq = None
    kicker = "Regla cumplida" if cumple else "Regla: dejó de cumplirse"
    lineas = [frase(r, res, cumple)]
    lineas.append(f'Tu regla pedía {_en_k_de_n(r["k"], r["n"])}: ' + (f'se cumple con {res["ok"]}.' if cumple else f'ahora solo {res["ok"]}.')
                  if r["n"] > 1 else "Tu regla mira solo su último partido.")
    if res["empates"]:
        lineas.append("Un partido quedó exactamente en la línea y no cuenta para ninguno de los dos lados.")
    ctx = _contexto_partido(eq) if eq else ""
    if ctx:
        lineas.append(ctx)
    lineas.append("Mira solo sus partidos recientes; no es una predicción.")
    chips = [{"k": "Cumple", "t": f'{res["ok"]} de {r["n"]}', "c": "ok" if cumple else "duda"},
             {"k": "Línea", "t": f'{LADOS[r["lado"]]} {r["linea"]:g}'}, {"k": "Estadística", "t": STATS[r["stat"]][0]}]
    if r["loc"] != "todos":
        chips.append({"k": "Filtro", "t": LOCS[r["loc"]]})
    items = [{"v": _num_json(it["v"]), "ok": it["ok"], "t": f'{"vs" if it["sede"] == "Local" else "@"} {it["rival"]} · {it["fecha"][8:10]}/{it["fecha"][5:7]}'}
             for it in res["items"]]
    eq_d = ({"abrev": eq["abrev"], "nombre": eq["nombre"], "url": fd.escudo(eq["abrev"]), "color": fd.color(eq["abrev"]), "fav": True}) if eq else None
    return {"id": f'regla:{r["id"]}:{"si" if cumple else "no"}:{res["firma"]}', "tipo": "regla", "emoji": "🎯" if cumple else "📉",
            "titulo": kicker, "texto": f'{titulo(r)} — {res["ok"]} de {r["n"]}', "v": 2, "kicker": kicker, "titulo2": kicker,
            "nivel": "sube" if cumple else "baja", "chips": chips, "lineas": lineas, "icono": fd.foto(r["pid"]), "sonido": "ok",
            "jugador": {"nombre": r["jugador"], "foto": fd.foto(r["pid"]), "equipo": eq_d, "sub": describir(r)},
            "barras": {"linea": r["linea"], "items": items},
            "cuerpo": " ".join(lineas)}


def avisos_reglas(est, ahora) -> list[dict]:
    """Avisos nuevos de las reglas activas. `est` es el estado guardado {id_regla: {cumple, fecha_ult, ok, ts}} y se modifica."""
    reglas = [r for r in cargar() if r["activa"]]
    activos = {r["id"] for r in reglas}
    for rid in [k for k in est if k not in activos]:                    # borrada o apagada: olvida su estado
        est.pop(rid, None)
    cache, avisos = {}, []
    for r in reglas:
        try:
            if r["pid"] not in cache:
                cache[r["pid"]] = historial_jugador(r["pid"])
            res = evaluar(r, cache[r["pid"]])
        except Exception:  # noqa: BLE001 - una regla con problemas no debe frenar a las demás
            continue
        if res["estado"] == "sin_datos":
            continue
        prev = est.get(r["id"])
        if prev and res["fecha_ult"] < str(prev.get("fecha_ult", "")):  # datos incompletos (más viejos que lo ya visto): se ignora
            continue
        cumple = res["estado"] == "cumple"
        est[r["id"]] = {"cumple": cumple, "fecha_ult": res["fecha_ult"], "ok": res["ok"], "ts": ahora}
        if prev is None or prev.get("cumple") == cumple:
            continue                                                    # primera vez (punto de partida) o sin cambio de estado
        if cumple or r["avisar_fin"]:
            avisos.append(construir_aviso(r, res, cumple))
    return avisos


# ---------------------------------------------------------------- pantalla
_CSS = """
<style>
.rg-card { display: flex; flex-direction: column; gap: .55rem; }
.rg-top { display: flex; align-items: center; gap: .8rem; }
.rg-foto { width: 52px; height: 52px; flex: none; border-radius: 50%; object-fit: cover; object-position: 50% 8%;
  background: radial-gradient(circle at 50% 28%, #e0e7ff, #a5b4fc 60%, #6366f1); box-shadow: 0 0 0 2px #fff, 0 6px 14px -6px rgba(55, 48, 163, .55); }
.rg-id { min-width: 0; flex: 1; }
.rg-nom { font-family: 'Plus Jakarta Sans', 'Inter', sans-serif; font-weight: 700; font-size: 1.02rem; line-height: 1.2; color: var(--pl-ink, #0F172A); }
.rg-sub { margin-top: .15rem; font-size: .8rem; color: var(--pl-suave, #64748B); }
.rg-chip { flex: none; font-size: .74rem; font-weight: 700; padding: .25rem .7rem; border-radius: 999px; white-space: nowrap; }
.rg-chip.si { color: #15803D; background: #DCFCE7; } .rg-chip.no { color: #475569; background: #E2E8F0; }
.rg-chip.sd { color: #A16207; background: #FEF9C3; } .rg-chip.off { color: #64748B; background: #F1F5F9; }
.rg-bars { position: relative; padding-top: 16px; }
.rg-area { position: relative; display: flex; align-items: flex-end; gap: 6px; height: 64px; }
.rg-b { position: relative; flex: 1; max-width: 52px; }
.rg-b i { display: block; width: 100%; border-radius: 7px 7px 3px 3px; background: #CBD5E1; }
.rg-b.ok i { background: linear-gradient(180deg, #4ADE80, #16A34A); }
.rg-b.push i { background: repeating-linear-gradient(45deg, #CBD5E1 0 4px, #E2E8F0 4px 8px); }
.rg-b span { position: absolute; left: 0; right: 0; bottom: 100%; margin-bottom: 2px; text-align: center; font-size: .7rem; font-weight: 700;
  font-variant-numeric: tabular-nums; color: var(--pl-texto, #334155); }
.rg-l { position: absolute; left: 0; right: 0; height: 0; border-top: 2px dashed #C9A227; pointer-events: none; }
.rg-lt { position: absolute; right: 0; font-size: .64rem; font-weight: 700; color: #A16207; transform: translateY(-115%); background: #fff; padding: 0 3px; border-radius: 4px; }
.rg-leyenda { display: flex; justify-content: space-between; margin-top: .3rem; font-size: .68rem; color: var(--pl-suave, #64748B); }
.rg-nota { font-size: .8rem; color: var(--pl-texto, #334155); }
.rg-vacio { text-align: center; padding: 1.4rem 1rem; border: 1px dashed var(--pl-borde, #D9DFEA); border-radius: 16px; background: #fff; color: var(--pl-suave, #64748B); }
.rg-vacio b { display: block; font-size: 1.02rem; color: var(--pl-ink, #0F172A); margin-bottom: .25rem; }
</style>
"""


def html_barras(items, linea) -> str:
    """Barras de los partidos de la ventana (antiguo → reciente) con la línea punteada. Vacío si no hay partidos."""
    if not items:
        return ""
    tope = max([float(linea)] + [float(it["v"]) for it in items] + [1.0]) * 1.08
    partes = []
    for it in items:
        clase = " ok" if it["ok"] else (" push" if it.get("empate") else "")
        valor = f"{float(it['v']):g}"
        alto = max(6, round(100 * float(it["v"]) / tope))
        partes.append(f'<div class="rg-b{clase}" title="{e(str(it.get("t", "")))}"><span>{e(valor)}</span><i style="height:{alto}%"></i></div>')
    pos = round(100 * float(linea) / tope)
    linea_txt = f"{float(linea):g}"
    return (f'<div class="rg-bars"><div class="rg-area">{"".join(partes)}<div class="rg-l" style="bottom:{pos}%"></div>'
            f'<div class="rg-lt" style="bottom:{pos}%">{e(linea_txt)}</div></div>'
            '<div class="rg-leyenda"><span>← más antiguo</span><span>más reciente →</span></div></div>')


def _estado_chip(r, res) -> str:
    if not r["activa"]:
        return '<span class="rg-chip off">⏸️ Pausada</span>'
    if res["estado"] == "sin_datos":
        return f'<span class="rg-chip sd">Sin datos ({res["disp"]} de {r["n"]})</span>'
    if res["estado"] == "cumple":
        return f'<span class="rg-chip si">✅ Se cumple · {res["ok"]} de {r["n"]}</span>'
    return f'<span class="rg-chip no">No se cumple · {res["ok"]} de {r["n"]}</span>'


def html_regla(r, res, equipo_abrev="") -> str:
    """Tarjeta de una regla (nombre, descripción, estado actual y barras)."""
    nota = ""
    if res["estado"] == "sin_datos":
        nota = (f'<div class="rg-nota">Solo hay {res["disp"]} partidos con estos filtros y la regla mira {r["n"]}. '
                "No cambiará de estado hasta que haya suficientes.</div>")
    return (f'<div class="rg-card"><div class="rg-top"><img class="rg-foto" src="{e(fd.foto(r["pid"]))}" alt="">'
            f'<div class="rg-id"><div class="rg-nom">{e(titulo(r))}</div><div class="rg-sub">{e(r["jugador"])}'
            f'{" · " + e(equipo_abrev) if equipo_abrev else ""} · {e(describir(r))}</div></div>{_estado_chip(r, res)}</div>'
            f'{html_barras(res["items"], r["linea"])}{nota}</div>')


def _flash(tipo, texto):
    st.session_state["rg_msg"] = (tipo, texto)


def _guardar_borrador():
    """Callback del botón «Guardar regla» (corre antes de redibujar, por eso puede limpiar los campos)."""
    ss = st.session_state
    pid = ss.get("rg_pid")
    info = fd.jugadores_info()
    if not pid:
        return _flash("error", "Elige un jugador.")
    ok, msg, _ = agregar({"pid": pid, "jugador": info.get(pid, {}).get("nombre", f"Jugador {pid}"), "stat": ss.get("rg_stat"),
                          "lado": ss.get("rg_lado"), "linea": ss.get("rg_linea"), "k": ss.get("rg_k"), "n": ss.get("rg_n"),
                          "loc": ss.get("rg_loc", "todos"), "playoffs": ss.get("rg_playoffs", True), "avisar_fin": ss.get("rg_fin", False),
                          "nombre": ss.get("rg_nombre", "")})
    _flash("ok" if ok else "error", msg)
    if ok:
        ss["rg_pid"], ss["rg_nombre"] = None, ""


def _cambiar(rid, campo, clave):
    actualizar(rid, **{campo: st.session_state.get(clave)})


def _borrar(rid):
    ok = eliminar(rid)
    _flash("ok" if ok else "error", "Regla borrada." if ok else "No se pudo borrar la regla.")


def _nueva():
    info = fd.jugadores_info()
    ss = st.session_state
    with st.container(border=True):
        st.markdown("#### ➕ Nueva regla")
        msg = ss.pop("rg_msg", None)
        if msg:
            (st.success if msg[0] == "ok" else st.error)(msg[1])
        if not info:
            st.warning("No se pudo cargar la lista de jugadores. Reintenta en unos segundos.")
            return
        ids = sorted(info, key=lambda i: info[i]["nombre"])
        c1, c2 = st.columns([3, 2])
        pid = c1.selectbox("Jugador", ids, index=None, key="rg_pid", placeholder="Escribe un nombre para buscar…",
                           format_func=lambda i: f'{info[i]["nombre"]} ({info[i]["equipo"]})')
        stat = c2.selectbox("Estadística", list(STATS), key="rg_stat", format_func=lambda s: STATS[s][0])
        juegos = historial_jugador(pid) if pid else []
        if ss.get("rg_clave") != (pid, stat):                         # al cambiar jugador o estadística propone la línea de su promedio reciente
            ss["rg_clave"] = (pid, stat)
            ss["rg_linea"] = sugerir_linea(juegos, stat) if pid else float(ss.get("rg_linea", 4.5))
        ss.setdefault("rg_n", 5)
        c3, c4, c5, c6 = st.columns([2, 1.4, 1.6, 1.6])
        lado = c3.radio("Condición", list(LADOS), format_func=LADOS.get, horizontal=True, key="rg_lado")
        linea = c4.number_input("Línea", min_value=0.0, max_value=MAX_LINEA, step=0.5, key="rg_linea")
        n = c5.number_input("De los últimos … partidos", min_value=1, max_value=MAX_N, step=1, key="rg_n")
        ss["rg_k"] = max(1, min(int(ss.get("rg_k", 4)), int(n)))
        k = c6.number_input("Debe cumplirse en …", min_value=1, max_value=int(n), step=1, key="rg_k",
                            help="Cuántos de esos partidos deben cumplir la condición.")
        c7, c8, c9 = st.columns([2, 1.4, 1.6])
        loc = c7.selectbox("Partidos a considerar", list(LOCS), format_func=LOCS.get, key="rg_loc")
        playoffs = c8.toggle("Incluir playoffs", True, key="rg_playoffs")
        fin = c9.toggle("Avisar también al dejar de cumplirse", False, key="rg_fin")
        st.text_input("Nombre (opcional)", key="rg_nombre", max_chars=60, placeholder="Si lo dejas vacío se usa una descripción automática")
        borrador = {"pid": pid or "0", "jugador": info.get(pid, {}).get("nombre", "") if pid else "", "stat": stat, "lado": lado, "linea": linea,
                    "k": int(k), "n": int(n), "loc": loc, "playoffs": playoffs, "avisar_fin": fin}
        r = normalizar(borrador)
        if pid and r:
            res = evaluar(r, juegos)
            r["jugador"] = info[pid]["nombre"]
            st.markdown(f"**Así estaría hoy** — {describir(r)}", unsafe_allow_html=False)
            st.markdown(f'<div class="rg-card"><div class="rg-top">{_estado_chip(r, res)}</div>{html_barras(res["items"], r["linea"])}</div>', unsafe_allow_html=True)
            if res["estado"] == "sin_datos":
                st.caption(f'Solo hay {res["disp"]} partidos con estos filtros y la regla mira {r["n"]}: no podrá avisar hasta que haya suficientes.')
            elif res["empates"]:
                st.caption("Un partido quedó exactamente en la línea: no cuenta para ninguno de los dos lados.")
        elif pid and not r:
            st.warning("Revisa la línea y la ventana: la regla no es válida.")
        st.button("Guardar regla", type="primary", key="rg_guardar", on_click=_guardar_borrador, disabled=not pid)


def _mis_reglas():
    lista = cargar()
    st.markdown(f"#### 📋 Mis reglas ({len(lista)} de {MAX_REGLAS})")
    if not lista:
        st.markdown('<div class="rg-vacio"><b>Aún no tienes reglas</b>Crea la primera arriba. Ejemplo: «Curry supera 4.5 triples en 4 de sus últimos 5 partidos».</div>',
                    unsafe_allow_html=True)
        return
    info = fd.jugadores_info()
    for r in lista:
        res = evaluar(r, historial_jugador(r["pid"]))
        with st.container(border=True):
            st.markdown(html_regla(r, res, info.get(r["pid"], {}).get("equipo", "")), unsafe_allow_html=True)
            c1, c2, c3 = st.columns([1.1, 2.4, 1])
            c1.toggle("Activa", r["activa"], key=f'rg_act_{r["id"]}', on_change=_cambiar, args=(r["id"], "activa", f'rg_act_{r["id"]}'))
            c2.toggle("Avisar también al dejar de cumplirse", r["avisar_fin"], key=f'rg_fin_{r["id"]}', on_change=_cambiar,
                      args=(r["id"], "avisar_fin", f'rg_fin_{r["id"]}'))
            if hasattr(st, "popover"):
                try:
                    pop = c3.popover("🗑️ Borrar", use_container_width=True)
                except TypeError:
                    pop = c3.popover("🗑️ Borrar")
                with pop:
                    st.caption("¿Borrar esta regla? No se puede deshacer.")
                    st.button("Sí, borrar", key=f'rg_del_{r["id"]}', on_click=_borrar, args=(r["id"],), type="primary")
            else:
                c3.button("🗑️ Borrar", key=f'rg_del_{r["id"]}', on_click=_borrar, args=(r["id"],))


def render():
    st.markdown(_CSS, unsafe_allow_html=True)
    st.title("🔔 Reglas de alerta")
    st.caption("Define tus propias condiciones sobre un jugador y la app te avisa cuando se cumplan. "
               "Ejemplo: «Curry supera 4.5 triples en 4 de sus últimos 5 partidos». Los avisos llegan con el mismo sonido y notificación que el resto de alertas.")
    try:                                                                   # import tardío: alertas.py importa este módulo
        from alertas import cargar_config
        if not cargar_config().get("x_reglas", True):
            st.info("Las alertas de reglas están apagadas: actívalas en el menú 🔔 Alertas de favoritos → «Mis reglas».")
    except Exception:  # noqa: BLE001
        pass
    _nueva()
    _mis_reglas()
