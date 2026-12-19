"""Fútbol · últimos partidos de un equipo en TODAS las competiciones (liga, Champions, Europa League, copas, amistosos).

football-data.co.uk solo trae partidos de liga y con retraso, así que los «Últimos 5/10/...» salían incompletos
(faltaban Champions y los partidos más nuevos). Aquí se lee la agenda de cada equipo en ESPN (una petición por temporada, con
todas las competiciones) y, para cada partido terminado, sus estadísticas (tiros, tiros a puerta, córners, faltas, tarjetas).

Devuelve un DataFrame con las MISMAS columnas que football.partidos_por_equipo, así que el resto de la app no cambia.
Si ESPN falla, football_lineas usa los datos de liga como antes.
"""
import json
import re
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

import football_espn
from common import get_json

ESPN_RESUMEN = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary"
# estadísticas de un equipo en un partido: la única de ESPN que trae los goles esperados (xG) del equipo; el resumen solo los da por jugador
ESPN_STATS_EQUIPO = ("https://sports.core.api.espn.com/v2/sports/soccer/leagues/{slug}/events/{ev}/competitions/{comp}"
                     "/competitors/{equipo}/statistics")

# ESPN bloquea por unos minutos la IP que manda muchas peticiones a la vez: como mucho 6 en vuelo entre todas las pantallas
_turno = threading.BoundedSemaphore(6)
_turno_res = threading.BoundedSemaphore(10)   # resúmenes de partidos

_lock = threading.Lock()
_cache: dict = {}


def limpiar_cache():
    with _lock:
        viejos = {k: v for k, v in _cache.items() if k[0] == "re" and v[0] - time.time() > 86400}   # un partido ya jugado no cambia
        _cache.clear()
        _cache.update(viejos)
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


_pidiendo: dict = {}   # clave -> señal de que otro hilo ya la está calculando


_TOPE = 2500      # respuestas guardadas como máximo


def _podar(ahora):
    """Con el cerrojo tomado: borra lo vencido y, si aún sobra, lo más antiguo."""
    for k in [k for k, v in _cache.items() if ahora >= max(v[0], v[2])]:
        del _cache[k]
    for k in list(_cache)[:max(len(_cache) - _TOPE, 0)]:
        del _cache[k]


def _cacheado(clave, ttl, fn):
    """fn() devuelve el valor, o None si falló. Los aciertos se guardan `ttl` segundos; los fallos solo 2 minutos
    (así no se reintenta en cada clic, pero tampoco se esconde un fallo pasajero mucho rato). Los fallos dan None.
    Si un acierto ya venció hace poco (VIEJO_MAX), se devuelve igual AL INSTANTE y se renueva por detrás: nadie espera.
    Si dos hilos piden lo mismo a la vez, se calcula una sola vez."""
    ahora = time.time()
    with _lock:
        hit = _cache.get(clave)
        vale = bool(hit) and (ahora < hit[0] or (hit[1] is not None and ahora < hit[2]))
        otro = None if vale else _pidiendo.get(clave)
        if not vale and otro is None:
            listo = _pidiendo[clave] = threading.Event()
    if vale:
        if ahora >= hit[0]:
            _renovar(clave, ttl, fn)
        return hit[1]
    if otro is not None:
        otro.wait(90)
        with _lock:
            hit = _cache.get(clave)
        return hit[1] if hit else None
    try:
        valor = fn()
        with _lock:
            _cache[clave] = (ahora + (ttl if valor is not None else 120), valor, ahora + (VIEJO_MAX if valor is not None else 0))
            if len(_cache) > _TOPE:
                _podar(ahora)
        return valor
    finally:
        with _lock:
            _pidiendo.pop(clave, None)
        listo.set()


def _num(v):
    if isinstance(v, dict):
        v = v.get("value", v.get("displayValue"))
    try:
        return float(v)
    except (TypeError, ValueError):
        return np.nan


def _logo(t):
    """Escudo del equipo tal como lo trae ESPN (nunca uno armado con su número: los equipos sin escudo dan 404). "" si no hay."""
    t = t if isinstance(t, dict) else {}
    logos = t.get("logos") or []
    url = t.get("logo") or (logos[0].get("href") if logos and isinstance(logos[0], dict) else "")
    return url if isinstance(url, str) and url.startswith("https://") else ""


def _minutos_de(comp):
    """Minuto (entero, sin el tiempo añadido) de cada gol de un partido, leído de los eventos de ESPN."""
    out = []
    for d in comp.get("details") or []:
        tx = str((d.get("type") or {}).get("text") or "").lower()
        gol = bool(d.get("scoringPlay")) or ("goal" in tx and "no goal" not in tx and "disallowed" not in tx) or "penalty - scored" in tx
        if not gol or d.get("shootout"):
            continue
        m = re.search(r"\d+", str((d.get("clock") or {}).get("displayValue") or ""))
        if m:
            out.append(min(int(m.group()), 120))
    return out


def _de_sede(eventos, espn_id, sede):
    if not sede:   # «Local» / «Visita»: sin los de cancha neutral
        return eventos
    return [e for e in eventos if (e["local"]["id"] == str(espn_id)) == (sede == "Local") and not e["neutral"]]


# ---------------------------------------------------------------- agenda real de un equipo y cara a cara oficial
ESPN_AGENDA = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/teams/{id}/schedule"
_TRAMOS_H2H = (range(0, 4), range(4, 10))   # temporadas hacia atrás: primero 4 y, solo si hay pocos cruces, hasta 10
_MIN_H2H = 5


def _agenda(espn_id, anio):
    """Partidos terminados del equipo en la temporada `anio` de ESPN, en TODAS las competiciones y con el torneo de cada uno.
    None si ESPN no respondió. Una temporada vieja ya no cambia: se recuerda 7 días."""
    def pedir():
        try:
            with _turno:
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
                               "nombre": (c.get("team") or {}).get("displayName") or "?", "logo": _logo(c.get("team"))}
                           for k, c in (("local", loc), ("visita", vis))}})
        return out
    hoy = pd.Timestamp.today()
    cerrada = anio < hoy.year - (hoy.month <= 7)      # hasta julio, la temporada europea que empezó el año pasado sigue en juego
    return _cacheado(("ag", str(espn_id), anio), 7 * 86400 if cerrada else 900, pedir)


# torneos amistosos de pretemporada que ESPN no marca como «friendly»: International Champions Cup, Audi Cup, Joan Gamper
_AMISTOSOS = {"global.champs_cup", "ger.audi_cup", "esp.joan_gamper", "nonfifa"}


def es_oficial(e):
    """Los amistosos de ESPN llevan «friendly» en su código (club.friendly, fifa.friendly, friendly.emirates_cup…), salvo _AMISTOSOS."""
    return "friendly" not in e["slug"] and e["slug"] not in _AMISTOSOS


def _agendas(espn_id, anios, antes):
    """Partidos del equipo en esas temporadas, jugados antes de `antes`, del más antiguo al más reciente. None si ESPN falló en todas."""
    with ThreadPoolExecutor(4) as ex:
        partes = list(ex.map(lambda a: _agenda(espn_id, a), anios))
    if all(x is None for x in partes):
        return None
    unicos = {e["id"]: e for x in partes for e in x or [] if e["fecha"] < antes}
    return sorted(unicos.values(), key=lambda e: e["fecha"])


def jugados(espn_id, antes, anios=2):
    """Partidos reales del equipo (esta temporada y las `anios` − 1 anteriores) antes de la fecha `antes`. None si ESPN no responde."""
    return _agendas(espn_id, tuple(antes.year - k for k in range(anios)), antes) if espn_id else None


# ---------------------------------------------------------------- selecciones nacionales
# Torneos de ESPN con selecciones: de sus listas de equipos sale el número de ESPN de cada una (los amistosos FIFA traen casi todas)
_TORNEOS_SELECCIONES = ("fifa.friendly", "fifa.world", "uefa.euro", "uefa.nations", "conmebol.america", "concacaf.gold",
                        "concacaf.nations.league", "caf.nations", "fifa.worldq.uefa", "fifa.worldq.conmebol", "fifa.worldq.concacaf",
                        "fifa.worldq.caf", "fifa.worldq.afc", "fifa.worldq.ofc")
ESPN_EQUIPOS = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/teams"


def ids_selecciones():
    """{"nombre": {nombre en inglés, en minúsculas: número de ESPN}, "codigo": {código de 3 letras: número}} de las selecciones (solo
    los códigos que no se repiten). Medido el 14 dic 2026: encuentra las 207 de selecciones.PAISES (195 por el nombre y 12 por el
    código, como «Czech Republic» = «Czechia»). None si ESPN no responde. Se recuerda 7 días."""
    def pedir():
        def lista(slug):
            try:
                with _turno:
                    js = get_json(ESPN_EQUIPOS.format(slug=slug), retries=1)
                return [t.get("team") or {} for t in js["sports"][0]["leagues"][0]["teams"]]
            except Exception:  # noqa: BLE001
                return None
        with ThreadPoolExecutor(4) as ex:
            partes = list(ex.map(lista, _TORNEOS_SELECCIONES))
        if sum(p is not None for p in partes) < len(partes) // 2:
            return None
        nombres, codigos = {}, {}
        for t in (t for p in partes for t in p or [] if t.get("id")):
            for k in ("displayName", "location", "name"):
                if t.get(k):
                    nombres.setdefault(str(t[k]).lower(), str(t["id"]))
            if t.get("abbreviation"):
                codigos.setdefault(str(t["abbreviation"]), set()).add(str(t["id"]))
        return {"nombre": nombres, "codigo": {c: next(iter(i)) for c, i in codigos.items() if len(i) == 1}}
    return _cacheado(("sel_ids",), 7 * 86400, pedir)


def de_liga(espn_id, slug, n):
    """Últimos `n` partidos del equipo en esa liga (esta temporada y la anterior), sacados de la agenda general: es la misma que se usa
    para el descanso, la forma y el cara a cara, así que no cuesta otra petición. [] si falta alguna de las dos temporadas."""
    ahora = pd.Timestamp.now(tz="UTC")
    anios = [ahora.year - k for k in range(3 if ahora.month <= 7 else 2)]     # hasta julio, la temporada europea es la del año pasado
    eventos = _agendas(espn_id, anios, ahora) or []
    if any(_agenda(espn_id, a) is None for a in anios):
        return []
    return [e for e in eventos if e["slug"] == slug][-n:]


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


def _leer_stats(js):
    """{id de equipo ESPN: {Tiros, TP, Corners, Faltas, Amarillas, Rojas}, "goles": minuto de cada gol}."""
    out = {"goles": _minutos_de(((js.get("header") or {}).get("competitions") or [{}])[0])}
    for t in (js.get("boxscore") or {}).get("teams", []):
        d = {}
        for s in t.get("statistics") or []:
            k = _STATS.get(s.get("name"))
            if k:
                d[k] = _num(s.get("value", s.get("displayValue")))
        out[str((t.get("team") or {}).get("id"))] = d
    for t, mitades in _corners_por_tiempo(js, {k: d for k, d in out.items() if k != "goles"}).items():
        out[t]["Corners1T"], out[t]["Corners2T"] = mitades
    # las tarjetas, de las jugadas clave: la estadística del equipo no cuenta las amarillas del expulsado por doble amarilla.
    # Si las jugadas traen menos tarjetas que la estadística, les falta alguna: queda la estadística
    cartas = football_espn.tarjetas_de(js.get("keyEvents"))
    caja = np.nansum([d.get(k, np.nan) for t, d in out.items() if t != "goles" for k in ("Amarillas", "Rojas")])
    if cartas and sum(map(sum, cartas.values())) >= caja:
        for t, d in out.items():
            if t != "goles":
                d["Amarillas"], d["Rojas"] = map(float, cartas.get(t, [0, 0]))
    equipos = [d for k, d in out.items() if k != "goles"]
    if not np.nansum([d.get(k, np.nan) for d in equipos for k in ("Corners", "Faltas")]):
        # ESPN publica a cero las estadísticas que no tiene: es «sin dato». Las tarjetas solo valen si hay alguna
        tarjetas = np.nansum([d.get(k, np.nan) for d in equipos for k in ("Amarillas", "Rojas")])
        for d in equipos:
            for k in [k for k in d if not tarjetas or k not in ("Amarillas", "Rojas")]:
                del d[k]
    elif not np.nansum([d.get("TP", np.nan) for d in equipos]):      # partidos con córners y faltas, pero sin los tiros a puerta
        for d in equipos:
            d.pop("TP", None)
    for t, mitades in _tp_por_tiempo(js, {k: d for k, d in out.items() if k != "goles"}).items():
        out[t]["TP1T"], out[t]["TP2T"] = mitades
    # al final: lo de arriba borra las estadísticas de los partidos sin datos, pero los goles de cada tiempo valen igual
    for t, (g1, g2, pro) in _goles_por_tiempo(js).items():
        out.setdefault(t, {}).update(G1T=g1, G2T=g2, GPro=pro)
    return out


def _goles_por_tiempo(js):
    """{id del equipo: [goles del 1.er tiempo, del 2.º, de la prórroga]} de un partido; {} si ESPN no los trae bien.

    Se prueban dos fuentes del resumen y vale la primera cuyos goles suman el marcador final de los DOS equipos: el marcador de cada
    tiempo («linescores»: 1.º, 2.º, prórroga 3.º y 4.º; el 5.º son los penales, que no son goles) y las jugadas clave con gol (cada
    una trae su equipo y su tiempo; un autogol cuenta para el equipo al que favorece). Medido el 14 dic 2026 con 120 partidos de 9
    equipos (Premier, LaLiga, Bundesliga, Liga MX, Argentina, Brasil, MLS, Champions, Libertadores, copas y amistosos): las dos
    cuadran y coinciden en 119; en el otro (un amistoso sin jugadas clave) cuadra el marcador de cada tiempo."""
    comp = ((js.get("header") or {}).get("competitions") or [{}])[0]
    final, por_tiempo = {}, {}
    for c in comp.get("competitors") or []:
        t, gol = str(c.get("id") or ""), _num(c.get("score"))
        if not t or gol != gol:
            return {}
        final[t] = int(gol)
        por_tiempo[t] = [_num(x) for x in c.get("linescores") or []][:4]
    if len(final) != 2:
        return {}
    jugadas = {t: [0, 0, 0] for t in final}
    for k in js.get("keyEvents") or []:
        if not k.get("scoringPlay") or k.get("shootout"):
            continue
        t, p = str((k.get("team") or {}).get("id") or ""), (k.get("period") or {}).get("number")
        if t not in jugadas or p not in (1, 2, 3, 4):
            jugadas = None   # un gol sin equipo o sin tiempo: esta fuente no sirve
            break
        jugadas[t][min(p, 3) - 1] += 1
    fuentes = [{t: [v[0], v[1], sum(v[2:])] for t, v in por_tiempo.items() if len(v) >= 2 and all(x == x for x in v)}, jugadas or {}]
    for f in fuentes:
        if len(f) == 2 and all(sum(f[t]) == final[t] for t in final):
            return {t: [float(x) for x in v] for t, v in f.items()}
    return {}


def _es_corner(tipo, texto):
    return "corner" in tipo or texto.lower().startswith("corner,")


def _es_tiro_a_puerta(tipo, texto):
    """Los tiros a puerta de la estadística de ESPN son los atajados («shot-on-target») más los goles (de cabeza, de penal…), sin los
    autogoles: así suman lo mismo que la estadística oficial."""
    return tipo == "shot-on-target" or (tipo.startswith("goal") and "own" not in tipo) or tipo == "penalty---scored"


def _corners_por_tiempo(js, equipos):
    """{id del equipo: [córners del 1.er tiempo, del 2.º]} contados en la narración de ESPN (ver _por_tiempo)."""
    return _por_tiempo(js, equipos, "Corners", _es_corner)


def _tp_por_tiempo(js, equipos):
    """{id del equipo: [tiros a puerta del 1.er tiempo, del 2.º]} contados en la narración de ESPN (ver _por_tiempo). Medido el 13 dic
    2026 con 72 partidos de 6 equipos: cuadra con la estadística oficial en 53; en el resto a la narración le falta algún tiro."""
    return _por_tiempo(js, equipos, "TP", _es_tiro_a_puerta)


def _por_tiempo(js, equipos, dato, es_jugada):
    """{id del equipo: [`dato` del 1.er tiempo, del 2.º]} contados en la narración de ESPN (cada jugada trae su equipo y su tiempo).

    `equipos` = {id: estadísticas del equipo}. Solo vale si la suma de los dos tiempos coincide con el `dato` oficial de cada equipo
    (si ESPN anotó el equipo al revés, se prueba también invertido); si no coincide, o no hay narración, devuelve {} y ese dato queda vacío.
    La narración nombra al equipo sin su número: se reconoce por el nombre que trae la estadística del partido."""
    oficiales = {t: d.get(dato) for t, d in equipos.items()}
    if len(oficiales) != 2 or any(v is None or v != v for v in oficiales.values()):
        return {}
    nombres = {}
    for t in (js.get("boxscore") or {}).get("teams") or []:
        eq = t.get("team") or {}
        for k in ("displayName", "shortDisplayName", "name", "location"):
            if eq.get(k) and str(eq.get("id")) in oficiales:
                nombres[str(eq[k]).lower()] = str(eq["id"])
    cuenta = {t: [0, 0] for t in oficiales}
    for x in js.get("commentary") or []:
        jugada, texto = x.get("play") or {}, str(x.get("text") or "")
        if not es_jugada(str((jugada.get("type") or {}).get("type") or "").lower(), texto):
            continue
        eq = jugada.get("team") or {}
        tiempo = (jugada.get("period") or {}).get("number")
        equipo = str(eq.get("id") or "") or nombres.get(str(eq.get("displayName") or "").lower(), "")
        if tiempo in (1, 2) and equipo in cuenta:
            cuenta[equipo][tiempo - 1] += 1
    if not any(sum(v) for v in cuenta.values()):
        return {}
    a, b = list(cuenta)
    for c in (cuenta, {a: cuenta[b], b: cuenta[a]}):          # tal cual, o con los equipos cambiados
        if all(sum(c[t]) == oficiales[t] for t in c):
            return {t: [float(n) for n in v] for t, v in c.items()}
    return {}


def _leer_xg(js, equipo, otro):
    """{id del equipo: xG} de la respuesta de ESPN_STATS_EQUIPO de `equipo`: sus goles esperados y los que concedió, que son los del
    `otro` (así basta una petición por partido). {} si no los trae."""
    st = {s.get("name"): _num(s) for c in ((js or {}).get("splits") or {}).get("categories") or [] for s in c.get("stats") or []}
    out = {t: round(st[k], 2) for t, k in ((equipo, "expectedGoals"), (otro, "expectedGoalsConceded"))
           if st.get(k) is not None and st[k] == st[k]}
    return out if len(out) == 2 else {}


def _xg_partido(e, js):
    """{id del equipo: goles esperados} de los dos equipos del partido (medido el 13 dic 2026: los traen 48 de 48 partidos de Liga MX,
    Premier, LaLiga, Champions y Copa de la Liga). {} si ESPN no responde o no los tiene: la ficha sigue sin ellos."""
    try:
        comp = ((js.get("header") or {}).get("competitions") or [{}])[0]
        equipo, otro = str(e["local"]["id"]), str(e["visita"]["id"])
        with _turno_res:
            st = get_json(ESPN_STATS_EQUIPO.format(slug=e["slug"], ev=e["id"], comp=comp.get("id") or e["id"], equipo=equipo), retries=1)
        return _leer_xg(st, equipo, otro)
    except Exception:  # noqa: BLE001
        return {}


_VERSION_RESUMEN = 8   # 6: con los tiros a puerta por tiempo · 7: con los goles esperados · 8: con los goles de cada tiempo


def _clave_resumen(e):
    return ("re", e["slug"], e["id"], _VERSION_RESUMEN)


def resumen(e):
    """(estadísticas, jugadores) de un partido terminado de la agenda; None si ESPN no responde. Las dos cosas vienen en la misma respuesta,
    así que se baja una sola vez aunque la pidan varias partes del análisis (más una petición corta por los goles esperados, «xG»).
    Ya no cambia: se recuerda 7 días (1 hora si es de hoy)."""
    def pedir():
        import football_lineas as fl   # aquí dentro: football_lineas importa este módulo
        try:
            with _turno_res:
                js = get_json(ESPN_RESUMEN.format(slug=e["slug"]), params={"event": e["id"]})
        except Exception:  # noqa: BLE001
            return None
        stats = _leer_stats(js)
        for t, xg in _xg_partido(e, js).items():
            if t in stats:
                stats[t]["xG"] = xg
        return zlib.compress(json.dumps([stats, fl._parse_resumen(js)]).encode())     # comprimido: unos 3 KB por partido
    hoy = pd.Timestamp.now(tz="UTC") - e["fecha"] < pd.Timedelta(days=1)
    z = _cacheado(_clave_resumen(e), 3600 if hoy else 7 * 86400, pedir)
    return json.loads(zlib.decompress(z)) if z else None


def _stats_partido(e):
    return (resumen(e) or [{}])[0]


# ---------------------------------------------------------------- tabla del equipo
def _ultimos(espn_id, nombre_equipo, n, liga_espn, sede=None, anios=2, solo_oficiales=False):
    """Últimos `n` partidos terminados del equipo en todas las competiciones (de las últimas `anios` temporadas), del más antiguo al
    más reciente; con `solo_oficiales`, sin los amistosos. Mismas columnas que football.partidos_por_equipo (+ RivalAbbr). DataFrame
    vacío si ESPN no responde."""
    if not espn_id or not liga_espn:
        return pd.DataFrame()
    todos = jugados(espn_id, pd.Timestamp.now(tz="UTC"), anios) or []
    eventos = [e for e in todos if es_oficial(e)] if solo_oficiales else todos
    eventos = _de_sede(eventos, espn_id, sede)[-n:]   # se filtra ANTES de tomar los últimos n (los n últimos de esa sede)
    if not eventos:
        return pd.DataFrame()
    with ThreadPoolExecutor(16) as ex:
        stats = list(ex.map(_stats_partido, eventos))
    eid, filas = str(espn_id), []
    for e, st_ in zip(eventos, stats):
        es_local = e["local"]["id"] == eid
        yo, rv = (e["local"], e["visita"]) if es_local else (e["visita"], e["local"])
        gf, gc = (e["gl"], e["gv"]) if es_local else (e["gv"], e["gl"])
        a, b = st_.get(eid, {}), st_.get(rv["id"], {})
        fecha = pd.to_datetime(e["fecha"], utc=True, errors="coerce")
        filas.append({"Date": fecha.tz_localize(None) if pd.notna(fecha) else pd.NaT, "Temporada": "ESPN", "Equipo": nombre_equipo,
                      "Rival": rv["nombre"], "RivalAbbr": rv["abbr"], "RivalLogo": rv.get("logo") or "",
                      "Condicion": "Local" if es_local else "Visita",
                      "Neutral": e["neutral"], "GF": gf, "GC": gc,
                      # torneo (código y nombre de ESPN) y si se definió por penales: para la ficha de cada barra
                      "TorneoSlug": e.get("slug") or "", "Torneo": e.get("torneo") or "", "Penales": bool(e.get("penales")),
                      # goles de cada tiempo (y de la prórroga, que no es del 2.º tiempo): ver _goles_por_tiempo
                      "GF1T": a.get("G1T", np.nan), "GC1T": b.get("G1T", np.nan), "GF2T": a.get("G2T", np.nan), "GC2T": b.get("G2T", np.nan),
                      "GFPro": a.get("GPro", np.nan), "GCPro": b.get("GPro", np.nan),
                      "Tiros": a.get("Tiros", np.nan), "TirosRival": b.get("Tiros", np.nan),
                      "TP": a.get("TP", np.nan), "TPRival": b.get("TP", np.nan),
                      "Corners": a.get("Corners", np.nan), "CornersRival": b.get("Corners", np.nan),
                      "Faltas": a.get("Faltas", np.nan), "Amarillas": a.get("Amarillas", np.nan), "Rojas": a.get("Rojas", np.nan),
                      "FaltasRival": b.get("Faltas", np.nan), "AmarillasRival": b.get("Amarillas", np.nan), "RojasRival": b.get("Rojas", np.nan),
                      "FueraJuego": a.get("FJ", np.nan), "FueraJuegoRival": b.get("FJ", np.nan),
                      "Corners1T": a.get("Corners1T", np.nan), "Corners2T": a.get("Corners2T", np.nan),
                      "Corners1TRival": b.get("Corners1T", np.nan), "Corners2TRival": b.get("Corners2T", np.nan),
                      "TP1T": a.get("TP1T", np.nan), "TP2T": a.get("TP2T", np.nan),
                      "TP1TRival": b.get("TP1T", np.nan), "TP2TRival": b.get("TP2T", np.nan),
                      "xG": a.get("xG", np.nan), "xGRival": b.get("xG", np.nan)})
    t = pd.DataFrame(filas).dropna(subset=["Date"]).sort_values("Date").reset_index(drop=True)
    t["Resultado"] = np.where(t.GF > t.GC, "G", np.where(t.GF < t.GC, "P", "E"))
    t["Puntos"] = t["Resultado"].map({"G": 3, "E": 1, "P": 0})
    t["Gana"], t["Pierde"] = t.Resultado == "G", t.Resultado == "P"
    t["SinPerder"], t["SinGanar"] = t.Resultado != "P", t.Resultado != "G"
    t["ArcoEnCero"], t["Anota"], t["Concede"] = t.GC == 0, t.GF > 0, t.GC > 0
    t["Total"], t["Margen"] = t.GF + t.GC, t.GF - t.GC
    t["Over25"], t["BTTS"] = t.Total > 2.5, (t.GF > 0) & (t.GC > 0)
    t["BTTSn"] = t["BTTS"].astype(float)
    t["Goles1T"], t["Goles2T"] = t.GF1T + t.GC1T, t.GF2T + t.GC2T
    t["CornersTotal"] = t.Corners + t.CornersRival
    t["Corners1TTotal"], t["Corners2TTotal"] = t.Corners1T + t.Corners1TRival, t.Corners2T + t.Corners2TRival
    # desde el partido anterior que de verdad jugó, aunque ese no salga aquí (un amistoso, o uno de la otra sede)
    dia, jugo = t["Date"].dt.normalize(), pd.Series([e["fecha"].tz_localize(None).normalize() for e in todos])
    antes = [jugo[jugo < d].max() for d in dia]
    desc = (dia - pd.Series(antes, dtype="datetime64[ns]")).dt.days - 1
    t["Descanso"] = desc.where(desc <= 14)
    return t


def ultimos(espn_id, nombre_equipo, n, liga_espn, sede=None, anios=2, solo_oficiales=False):
    """Igual que antes, pero el resultado se recuerda 5 minutos: cambiar de mercado o de tarjeta ya no vuelve a armar la tabla."""
    if not espn_id or not liga_espn:
        return pd.DataFrame()
    def armar():
        d = _ultimos(espn_id, nombre_equipo, n, liga_espn, sede, anios, solo_oficiales)
        return None if d.empty else d
    d = _cacheado(("ul", str(espn_id), nombre_equipo, n, liga_espn, sede, anios, solo_oficiales), 300, armar)
    return pd.DataFrame() if d is None else d.copy()


_calentando: dict = {}


def precalentar(espn_id, nombre_equipo, liga_espn, n=25):
    """En segundo plano baja los últimos `n` partidos oficiales con sus estadísticas. Así, al pasar de «Últimos 5» a «Últimos 25»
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
            ultimos(espn_id, nombre_equipo, n, liga_espn, solo_oficiales=True)
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=tarea, daemon=True).start()


def minutos_goles(espn_id, liga_espn, n=10):
    """Minutos de TODOS los goles (de ambos equipos) en cada uno de los últimos `n` partidos terminados del equipo, en todas las
    competiciones. Una lista por partido. Solo cuentan los partidos cuyos goles con minuto suman el marcador (si ESPN no trae el
    detalle, ese partido se descarta: así nunca se confunde «sin dato» con «sin goles»). [] si ESPN no responde."""
    if not espn_id or not liga_espn:
        return []
    eventos = (jugados(espn_id, pd.Timestamp.now(tz="UTC")) or [])[-n:]
    with ThreadPoolExecutor(8) as ex:
        goles = list(ex.map(lambda e: _stats_partido(e).get("goles") or [], eventos))
    return [g for g, e in zip(goles, eventos) if len(g) == e["gl"] + e["gv"]]


# ---------------------------------------------------------------- rachas: los partidos oficiales, en todas las competiciones
# Una racha («7 seguidos con más de 1.5 goles») cuenta TODOS los partidos oficiales del equipo: si solo se miraran los de liga, un 1-0
# de Europa League en medio no la cortaría y saldría más larga de lo que es.
ESPERA = object()      # «aún no está: ya se pidió por detrás; vuelve a mirar en unos segundos»
_COLA_MAX = 300        # descargas de rachas en cola como máximo; van de a 4 a la vez (de golpe, ESPN bloquea la IP)
_en_cola: set = set()
_fondo = ThreadPoolExecutor(4, thread_name_prefix="rachas-espn")


def _anios_racha(antes):
    """Temporadas de ESPN con esta temporada y la anterior (hasta julio, la europea que empezó el año pasado sigue en juego; una
    temporada que aún no empieza llega vacía, sin error)."""
    return [antes.year - k for k in range(3 if antes.month <= 7 else 2)]


def oficiales(espn_id, antes):
    """Partidos OFICIALES del equipo (liga, copas y torneos internacionales; sin amistosos) jugados antes de `antes`, del más antiguo al
    más reciente, de esta temporada y la anterior. None si ESPN no entregó alguna de esas temporadas: con un hueco, la racha saldría
    más larga de lo que es."""
    if not espn_id:
        return None
    partes = [_agenda(espn_id, a) for a in _anios_racha(antes)]
    if any(x is None for x in partes):
        return None
    unicos = {e["id"]: e for x in partes for e in x if e["fecha"] < antes and es_oficial(e)}
    return sorted(unicos.values(), key=lambda e: e["fecha"])


def _vale(clave):
    """¿Hay en memoria algo que _cacheado devolvería al instante para `clave`?"""
    ahora = time.time()
    with _lock:
        hit = _cache.get(clave)
    return bool(hit) and (ahora < hit[0] or (hit[1] is not None and ahora < hit[2]))


def _por_detras(clave, fn):
    """Corre fn() en segundo plano, una sola vez a la vez por `clave`. False si la cola está llena (se vuelve a intentar después)."""
    with _lock:
        if clave in _en_cola:
            return True
        if len(_en_cola) >= _COLA_MAX:
            return False
        _en_cola.add(clave)

    def tarea():
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _lock:
                _en_cola.discard(clave)
    try:
        _fondo.submit(tarea)
    except RuntimeError:     # el servidor se está cerrando
        with _lock:
            _en_cola.discard(clave)
        return False
    return True


def pendientes():
    """Cuántas descargas de rachas siguen en curso por detrás."""
    with _lock:
        return len(_en_cola)


def oficiales_ya(espn_id, antes):
    """Como `oficiales`, sin hacer esperar a la página: si alguna temporada aún no está en memoria, la pide por detrás y devuelve ESPERA."""
    if not espn_id:
        return None
    faltan = [a for a in _anios_racha(antes) if not _vale(("ag", str(espn_id), a))]
    if not faltan:
        return oficiales(espn_id, antes)
    for a in faltan:
        _por_detras(("ag", str(espn_id), a), lambda a=a: _agenda(espn_id, a))
    return ESPERA


def estadisticas_ya(e):
    """Estadísticas de un partido terminado ({id del equipo: córners, tarjetas…}; {} si ESPN no las tiene), sin hacer esperar:
    ESPERA si aún no están en memoria (y se piden por detrás)."""
    if _vale(_clave_resumen(e)):      # la misma clave que usa `resumen`: con otra, nunca estaría «en memoria» y siempre daría ESPERA
        return _stats_partido(e)
    _por_detras(_clave_resumen(e), lambda: resumen(e))
    return ESPERA
