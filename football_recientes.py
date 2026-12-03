"""Fútbol · últimos partidos de un equipo en TODAS las competiciones (liga, Champions, Europa League, copas, amistosos).

football-data.co.uk solo trae partidos de liga y con retraso, así que los «Últimos 5/10/...» salían incompletos
(faltaban Champions y los partidos más nuevos). Aquí se leen los marcadores de ESPN (scoreboard por rango de fechas) y,
para cada partido terminado, sus estadísticas (tiros, tiros a puerta, córners, faltas, tarjetas).

Devuelve un DataFrame con las MISMAS columnas que football.partidos_por_equipo, así que el resto de la app no cambia.
Si ESPN falla, football_lineas usa los datos de liga como antes.
"""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from common import get_json

ESPN_SCORE = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
ESPN_RESUMEN = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary"

DIAS_ATRAS = 200      # tope de la búsqueda hacia atrás (4 bloques de 50 días); solo se llega hasta ahí si hacen falta más partidos
TROZO_DIAS = 50       # el scoreboard se pide en trozos para que ESPN no recorte la lista
EUROPA = ["uefa.champions", "uefa.europa", "uefa.europa.conf", "uefa.super_cup",
          "uefa.champions_qual", "uefa.europa_qual", "uefa.europa.conf_qual"]   # con las previas (equipos de Israel, Chipre, Croacia…)
SUDAMERICA = ["conmebol.libertadores", "conmebol.sudamericana", "conmebol.recopa"]
CONCACAF = ["concacaf.champions", "concacaf.leagues.cup"]
ASIA = ["afc.champions", "afc.champions_qual", "afc.cup"]
AFRICA = ["caf.champions", "caf.confed"]
MUNDIAL_CLUBES = ["fifa.cwc"]
# Copas nacionales (y supercopas) de cada liga. Un código que ESPN no reconozca simplemente no devuelve partidos.
COPAS = {
    "eng.1": ["eng.fa", "eng.league_cup", "eng.charity"], "esp.1": ["esp.copa_del_rey", "esp.super_cup"],
    "ger.1": ["ger.dfb_pokal", "ger.super_cup"], "ita.1": ["ita.coppa_italia", "ita.super_cup"],
    "fra.1": ["fra.coupe_de_france", "fra.super_cup"], "ned.1": ["ned.cup", "ned.supercup"], "ned.2": ["ned.cup"], "por.1": ["por.taca.portugal"],
    "sco.1": ["sco.tennents", "sco.cis"], "eng.2": ["eng.fa", "eng.league_cup"], "esp.2": ["esp.copa_del_rey"],
    "ger.2": ["ger.dfb_pokal"], "ger.3": ["ger.dfb_pokal"], "ita.2": ["ita.coppa_italia"], "fra.2": ["fra.coupe_de_france"],
    "eng.3": ["eng.fa", "eng.league_cup", "eng.trophy"], "eng.4": ["eng.fa", "eng.league_cup", "eng.trophy"],
    "sco.2": ["sco.tennents", "sco.cis"],
    "eng.5": ["eng.fa", "eng.trophy"],
    "arg.1": ["arg.copa", "arg.supercopa", "arg.trofeo_de_la_campeones"], "arg.2": ["arg.copa"],
    "bra.1": ["bra.copa_do_brazil", "bra.supercopa_do_brazil", "bra.camp.paulista", "bra.camp.carioca", "bra.camp.gaucho",
              "bra.camp.mineiro"],
    "bra.2": ["bra.copa_do_brazil", "bra.camp.paulista", "bra.camp.carioca", "bra.camp.gaucho", "bra.camp.mineiro"],
    "chi.1": ["chi.copa_chi", "chi.super_cup"], "chi.2": ["chi.copa_chi"], "col.1": ["col.copa", "col.superliga"],
    "par.1": ["par.1.supercopa"], "bol.1": ["bol.copa"], "ksa.1": ["ksa.kings.cup"],
    "mex.1": ["mex.campeon"], "usa.1": ["usa.open", "campeones.cup"], "usa.usl.1": ["usa.open"], "usa.usl.l1": ["usa.open", "usa.usl.l1.cup"],
}


def _region(liga_espn):
    """Torneos internacionales de clubes a los que pueden ir los equipos de esa liga."""
    pais = str(liga_espn or "").split(".")[0]
    if pais in ("arg", "bra", "chi", "col", "per", "uru", "par", "ecu", "bol", "ven"):
        return SUDAMERICA
    if pais in ("mex", "usa", "crc", "can", "gua", "hon", "slv", "pan", "jam"):
        return CONCACAF
    if pais in ("ksa", "jpn", "kor", "chn", "aus", "qat", "uae", "ind", "irn", "tha"):
        return ASIA
    if pais in ("egy", "mar", "rsa", "tun", "alg", "nga"):
        return AFRICA
    return EUROPA


AMISTOSOS = ["club.friendly"]

_lock = threading.Lock()
_cache: dict = {}


def limpiar_cache():
    with _lock:
        _cache.clear()
        _calentando.clear()


VIEJO_MAX = 1200   # segundos extra en que un dato vencido aún se sirve al instante (mientras se renueva por detrás)
_refrescando: set = set()


def _renovar(clave, ttl, fn):
    """Vuelve a calcular `clave` en segundo plano (una sola vez a la vez) sin hacer esperar a nadie."""
    with _lock:
        if clave in _refrescando:
            return
        _refrescando.add(clave)

    def tarea():
        try:
            valor = fn()
            if valor is not None:
                t = time.time()
                with _lock:
                    _cache[clave] = (t + ttl, valor, t + VIEJO_MAX)
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _lock:
                _refrescando.discard(clave)
    threading.Thread(target=tarea, daemon=True).start()


def _cacheado(clave, ttl, fn):
    """fn() devuelve el valor, o None si falló. Los aciertos se guardan `ttl` segundos; los fallos solo 2 minutos
    (así no se reintenta en cada clic, pero tampoco se esconde un fallo pasajero mucho rato). Los fallos dan None.
    Si un acierto ya venció hace poco (VIEJO_MAX), se devuelve igual AL INSTANTE y se renueva por detrás: nadie espera."""
    ahora = time.time()
    with _lock:
        hit = _cache.get(clave)
    if hit:
        if ahora < hit[0]:
            return hit[1]
        if hit[1] is not None and ahora < hit[2]:
            _renovar(clave, ttl, fn)
            return hit[1]
    valor = fn()
    with _lock:
        _cache[clave] = (ahora + (ttl if valor is not None else 120), valor, ahora + (VIEJO_MAX if valor is not None else 0))
    return valor


def competiciones(liga_espn):
    """Códigos de ESPN donde puede haber jugado un equipo de esta liga."""
    out = [liga_espn] + COPAS.get(liga_espn, []) + _region(liga_espn) + MUNDIAL_CLUBES + AMISTOSOS
    return list(dict.fromkeys(out))


def _num(v):
    if isinstance(v, dict):
        v = v.get("value", v.get("displayValue"))
    try:
        return float(v)
    except (TypeError, ValueError):
        return np.nan


def _minutos_de(comp):
    """Minuto (entero, sin el tiempo añadido) de cada gol de un partido, leído de los eventos del marcador de ESPN."""
    out = []
    for d in comp.get("details") or []:
        tx = str((d.get("type") or {}).get("text") or "").lower()
        gol = bool(d.get("scoringPlay")) or ("goal" in tx and "no goal" not in tx and "disallowed" not in tx) or "penalty - scored" in tx
        if not gol:
            continue
        m = re.search(r"\d+", str((d.get("clock") or {}).get("displayValue") or ""))
        if m:
            out.append(min(int(m.group()), 120))
    return out


# ---------------------------------------------------------------- marcadores
def _eventos(slug, d1, d2):
    """Partidos terminados de una competición entre dos fechas (YYYYMMDD). Si falla devuelve [] sin romper nada."""
    def pedir():
        try:
            js = get_json(ESPN_SCORE.format(slug=slug), params={"dates": f"{d1}-{d2}", "limit": 400}, retries=1)
        except Exception:  # noqa: BLE001
            return None
        out = []
        for e in js.get("events", []):
            comp = (e.get("competitions") or [{}])[0]
            est = (comp.get("status") or e.get("status") or {}).get("type") or {}
            if not (est.get("completed") or est.get("state") == "post"):
                continue
            cs = comp.get("competitors") or []
            loc = next((c for c in cs if c.get("homeAway") == "home"), None)
            vis = next((c for c in cs if c.get("homeAway") == "away"), None)
            if not loc or not vis:
                continue
            gl, gv = _num(loc.get("score")), _num(vis.get("score"))
            if np.isnan(gl) or np.isnan(gv):
                continue
            eq = lambda c: {"id": str((c.get("team") or {}).get("id")), "nombre": (c.get("team") or {}).get("displayName") or "?",  # noqa: E731
                           "abbr": (c.get("team") or {}).get("abbreviation") or ""}
            out.append({"id": str(e.get("id")), "slug": slug, "fecha": e.get("date"), "neutral": bool(comp.get("neutralSite")),
                        "local": eq(loc), "visita": eq(vis), "gl": gl, "gv": gv, "goles": _minutos_de(comp)})
        return out
    # un fallo no se guarda mucho rato en caché (para reintentar pronto); un acierto, 15 min
    return _cacheado(("ev", slug, d1, d2), 900, pedir) or []


def _bloques(k):
    """Bloque k (0 = el más reciente) de TROZO_DIAS días, anclado al día de hoy: así todas las consultas comparten las mismas
    peticiones en caché (pedir 5 partidos y luego 25 no repite lo ya descargado)."""
    hoy = pd.Timestamp.today().normalize()
    fin = hoy - pd.Timedelta(days=TROZO_DIAS * k)
    ini = fin - pd.Timedelta(days=TROZO_DIAS - 1)
    return ini.strftime("%Y%m%d"), fin.strftime("%Y%m%d")


def _de_sede(eventos, espn_id, sede):
    if not sede:   # «Local» / «Visita»: sin los de cancha neutral
        return eventos
    return [e for e in eventos if (e["local"]["id"] == str(espn_id)) == (sede == "Local") and not e["neutral"]]


def _partidos_equipo(espn_id, liga_espn, n=25, sede=None):
    """Partidos terminados del equipo, del más antiguo al más reciente. Empieza por pocas semanas (lo normal para 5-10 partidos)
    y solo si no alcanzan retrocede hasta DIAS_ATRAS. Todas las peticiones salen a la vez (16 hilos)."""
    def buscar():
        comps = competiciones(liga_espn)
        total = -(-DIAS_ATRAS // TROZO_DIAS)
        primero = min(total, max(1, -(-(n * 9) // TROZO_DIAS)))
        vistos, mios, hechos = set(), [], 0
        for hasta in sorted({primero, total}):
            tareas = [(s_, *_bloques(k)) for s_ in comps for k in range(hechos, hasta)]
            hechos = hasta
            with ThreadPoolExecutor(16) as ex:
                resultados = list(ex.map(lambda x: _eventos(*x), tareas))
            for lista in resultados:
                for e in lista:
                    if e["id"] in vistos:
                        continue
                    if str(espn_id) in (e["local"]["id"], e["visita"]["id"]):
                        vistos.add(e["id"])
                        mios.append(e)
            mios.sort(key=lambda e: e["fecha"] or "")
            if len(_de_sede(mios, espn_id, sede)) >= n:
                break
        return mios or None   # None = no se guarda mucho rato (se reintenta pronto)
    return _cacheado(("pe", str(espn_id), liga_espn, n, sede), 300, buscar) or []


# ---------------------------------------------------------------- agenda real de un equipo y cara a cara oficial
ESPN_AGENDA = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/teams/{id}/schedule"
_TRAMOS_H2H = (range(0, 4), range(4, 10))   # temporadas hacia atrás: primero 4 y, solo si hay pocos cruces, hasta 10
_MIN_H2H = 5


def _agenda(espn_id, anio):
    """Partidos terminados del equipo en la temporada `anio` de ESPN, en TODAS las competiciones y con el torneo de cada uno.
    None si ESPN no respondió. Una temporada vieja ya no cambia: se recuerda 7 días."""
    def pedir():
        try:
            js = get_json(ESPN_AGENDA.format(id=espn_id), params={"season": anio}, retries=1)
        except Exception:  # noqa: BLE001
            return None
        out = []
        for e in js.get("events", []):
            comp = (e.get("competitions") or [{}])[0]
            est = (comp.get("status") or {}).get("type") or {}
            cs = comp.get("competitors") or []
            loc = next((c for c in cs if c.get("homeAway") == "home"), None)
            vis = next((c for c in cs if c.get("homeAway") == "away"), None)
            fecha = pd.to_datetime(e.get("date"), utc=True, errors="coerce")
            if not est.get("completed") or not loc or not vis or pd.isna(fecha):
                continue
            gl, gv = _num(loc.get("score")), _num(vis.get("score"))
            if np.isnan(gl) or np.isnan(gv):
                continue
            lg = e.get("league") or {}
            out.append({"id": str(e.get("id")), "fecha": fecha, "slug": str(lg.get("slug") or ""),
                        "torneo": lg.get("abbreviation") or lg.get("name") or "", "neutral": bool(comp.get("neutralSite")),
                        "penales": "PEN" in str(est.get("name") or "").upper(), "gl": int(gl), "gv": int(gv),
                        **{k: {"id": str((c.get("team") or {}).get("id")), "abbr": (c.get("team") or {}).get("abbreviation") or "",
                               "nombre": (c.get("team") or {}).get("displayName") or "?"} for k, c in (("local", loc), ("visita", vis))}})
        return out
    return _cacheado(("ag", str(espn_id), anio), 7 * 86400 if anio < pd.Timestamp.today().year - 1 else 900, pedir)


def es_oficial(e):
    """Los amistosos de ESPN llevan «friendly» en su código (club.friendly, fifa.friendly, friendly.emirates_cup…)."""
    return "friendly" not in e["slug"]


def _agendas(espn_id, anios, antes):
    """Partidos del equipo en esas temporadas, jugados antes de `antes`, del más antiguo al más reciente. None si ESPN falló en todas."""
    with ThreadPoolExecutor(4) as ex:
        partes = list(ex.map(lambda a: _agenda(espn_id, a), anios))
    if all(x is None for x in partes):
        return None
    unicos = {e["id"]: e for x in partes for e in x or [] if e["fecha"] < antes}
    return sorted(unicos.values(), key=lambda e: e["fecha"])


def jugados(espn_id, antes):
    """Partidos reales del equipo (esta temporada y la anterior) antes de la fecha `antes`. None si ESPN no responde."""
    return _agendas(espn_id, (antes.year, antes.year - 1), antes) if espn_id else None


def cruces_oficiales(id_a, id_b, antes):
    """Enfrentamientos OFICIALES entre dos equipos (liga, copas y torneos internacionales; sin amistosos) antes de `antes`, del más
    reciente al más antiguo. None si ESPN no responde."""
    if not id_a or not id_b:
        return None
    todos, respondio = {}, False
    for tramo in _TRAMOS_H2H:
        lista = _agendas(id_a, [antes.year - k for k in tramo], antes)
        respondio |= lista is not None
        todos.update({e["id"]: e for e in lista or [] if str(id_b) in (e["local"]["id"], e["visita"]["id"]) and es_oficial(e)})
        if len(todos) >= _MIN_H2H:
            break
    return sorted(todos.values(), key=lambda e: e["fecha"], reverse=True) if respondio else None


# ---------------------------------------------------------------- estadísticas del partido
_STATS = {"totalShots": "Tiros", "shotsOnTarget": "TP", "wonCorners": "Corners", "foulsCommitted": "Faltas",
          "yellowCards": "Amarillas", "redCards": "Rojas", "offsides": "FJ"}


def _stats_partido(slug, evento_id):
    """{id de equipo ESPN: {Tiros, TP, Corners, Faltas, Amarillas, Rojas}}. Un partido terminado no cambia: caché de 7 días."""
    def pedir():
        try:
            js = get_json(ESPN_RESUMEN.format(slug=slug), params={"event": evento_id})
        except Exception:  # noqa: BLE001
            return None
        out = {}
        for t in (js.get("boxscore") or {}).get("teams", []):
            d = {}
            for s in t.get("statistics") or []:
                k = _STATS.get(s.get("name"))
                if k:
                    d[k] = _num(s.get("value", s.get("displayValue")))
            out[str((t.get("team") or {}).get("id"))] = d
        return out
    return _cacheado(("st", slug, evento_id), 7 * 86400, pedir) or {}


# ---------------------------------------------------------------- tabla del equipo
def _ultimos(espn_id, nombre_equipo, n, liga_espn, sede=None):
    """Últimos `n` partidos terminados del equipo en todas las competiciones, del más antiguo al más reciente.
    Mismas columnas que football.partidos_por_equipo (+ RivalAbbr). DataFrame vacío si ESPN no responde."""
    if not espn_id or not liga_espn:
        return pd.DataFrame()
    eventos = _partidos_equipo(espn_id, liga_espn, n, sede)
    eventos = _de_sede(eventos, espn_id, sede)[-n:]   # se filtra ANTES de tomar los últimos n (los n últimos de esa sede)
    if not eventos:
        return pd.DataFrame()
    with ThreadPoolExecutor(16) as ex:
        stats = list(ex.map(lambda e: _stats_partido(e["slug"], e["id"]), eventos))
    eid, filas = str(espn_id), []
    for e, st_ in zip(eventos, stats):
        es_local = e["local"]["id"] == eid
        yo, rv = (e["local"], e["visita"]) if es_local else (e["visita"], e["local"])
        gf, gc = (e["gl"], e["gv"]) if es_local else (e["gv"], e["gl"])
        a, b = st_.get(eid, {}), st_.get(rv["id"], {})
        fecha = pd.to_datetime(e["fecha"], utc=True, errors="coerce")
        filas.append({"Date": fecha.tz_localize(None) if pd.notna(fecha) else pd.NaT, "Temporada": "ESPN", "Equipo": nombre_equipo,
                      "Rival": rv["nombre"], "RivalAbbr": rv["abbr"], "Condicion": "Local" if es_local else "Visita",
                      "Neutral": e["neutral"], "GF": gf, "GC": gc, "GF1T": np.nan, "GC1T": np.nan,
                      "Tiros": a.get("Tiros", np.nan), "TirosRival": b.get("Tiros", np.nan),
                      "TP": a.get("TP", np.nan), "TPRival": b.get("TP", np.nan),
                      "Corners": a.get("Corners", np.nan), "CornersRival": b.get("Corners", np.nan),
                      "Faltas": a.get("Faltas", np.nan), "Amarillas": a.get("Amarillas", np.nan), "Rojas": a.get("Rojas", np.nan),
                      "FaltasRival": b.get("Faltas", np.nan), "AmarillasRival": b.get("Amarillas", np.nan), "RojasRival": b.get("Rojas", np.nan),
                      "FueraJuego": a.get("FJ", np.nan), "FueraJuegoRival": b.get("FJ", np.nan)})
    t = pd.DataFrame(filas).dropna(subset=["Date"]).sort_values("Date").reset_index(drop=True)
    t["Resultado"] = np.where(t.GF > t.GC, "G", np.where(t.GF < t.GC, "P", "E"))
    t["Puntos"] = t["Resultado"].map({"G": 3, "E": 1, "P": 0})
    t["Gana"], t["Pierde"] = t.Resultado == "G", t.Resultado == "P"
    t["SinPerder"], t["SinGanar"] = t.Resultado != "P", t.Resultado != "G"
    t["ArcoEnCero"], t["Anota"], t["Concede"] = t.GC == 0, t.GF > 0, t.GC > 0
    t["Total"], t["Margen"] = t.GF + t.GC, t.GF - t.GC
    t["Over25"], t["BTTS"] = t.Total > 2.5, (t.GF > 0) & (t.GC > 0)
    t["BTTSn"] = t["BTTS"].astype(float)
    t["Goles1T"], t["Goles2T"] = np.nan, np.nan   # ESPN no da el marcador del descanso de forma fiable
    t["CornersTotal"] = t.Corners + t.CornersRival
    dia = t["Date"].dt.normalize()
    desc = (dia - dia.shift()).dt.days - 1
    t["Descanso"] = desc.where(desc <= 14).clip(lower=0)
    return t


def ultimos(espn_id, nombre_equipo, n, liga_espn, sede=None):
    """Igual que antes, pero el resultado se recuerda 5 minutos: cambiar de mercado o de tarjeta ya no vuelve a armar la tabla."""
    if not espn_id or not liga_espn:
        return pd.DataFrame()
    def armar():
        d = _ultimos(espn_id, nombre_equipo, n, liga_espn, sede)
        return None if d.empty else d
    d = _cacheado(("ul", str(espn_id), nombre_equipo, n, liga_espn, sede), 300, armar)
    return pd.DataFrame() if d is None else d.copy()


_calentando: dict = {}


def precalentar(espn_id, nombre_equipo, liga_espn, n=25):
    """En segundo plano baja los últimos `n` partidos con sus estadísticas. Así, al pasar de «Últimos 5» a «Últimos 25»
    (o a otra sede) los datos ya están en caché y el cambio es instantáneo. No bloquea la pantalla ni lanza errores."""
    if not espn_id or not liga_espn:
        return
    clave, ahora = (str(espn_id), liga_espn, n), time.time()
    with _lock:
        if _calentando.get(clave, 0) > ahora:
            return
        _calentando[clave] = ahora + 300

    def tarea():
        try:
            ultimos(espn_id, nombre_equipo, n, liga_espn)
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=tarea, daemon=True).start()


def calentar_eventos(liga_espn):
    """Baja (en paralelo) todos los marcadores recientes de las competiciones de la liga: sirven a TODOS sus equipos."""
    tareas = [(s_, *_bloques(k)) for s_ in competiciones(liga_espn) for k in range(-(-DIAS_ATRAS // TROZO_DIAS))]
    with ThreadPoolExecutor(16) as ex:
        list(ex.map(lambda x: _eventos(*x), tareas))


def minutos_goles(espn_id, liga_espn, n=10):
    """Minutos de TODOS los goles (de ambos equipos) en cada uno de los últimos `n` partidos terminados del equipo, en todas las
    competiciones. Una lista por partido. Solo cuentan los partidos cuyos goles con minuto suman el marcador (si ESPN no trae el
    detalle, ese partido se descarta: así nunca se confunde «sin dato» con «sin goles»). [] si ESPN no responde."""
    if not espn_id or not liga_espn:
        return []
    eventos = _partidos_equipo(espn_id, liga_espn, n)[-n:]
    return [e.get("goles") or [] for e in eventos if len(e.get("goles") or []) == int(e["gl"] + e["gv"])]
