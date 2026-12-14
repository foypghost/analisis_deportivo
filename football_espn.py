"""Fútbol · ligas que NO están en football-data.co.uk (Chile, Israel, Colombia, Arabia Saudita…), armadas con ESPN.

Se leen los marcadores de ESPN (scoreboard por años) y se convierten al MISMO formato que los CSV de
football-data (HomeTeam, AwayTeam, FTHG, FTAG, HTHG, HTAG, HS, AS, HST, AST, HC, AC, HF, AF, HY, AY, HR, AR, Temporada),
así el resto de la app (Elo, tabla por equipo, Líneas, Próximos) no cambia.

  · Goles y resultado: siempre.
  · Goles del 1.er tiempo: de los minutos de los goles (solo si cuadran con el marcador de cada equipo).
  · Tiros, tiros a puerta, córners, faltas y tarjetas: de las estadísticas que ESPN incluye en el marcador; si una liga no
    las publica quedan vacías (NaN) y la tarjeta muestra «sin datos» en esos mercados, como en las ligas /new/.
  · Los nombres de los equipos son los de ESPN, así los escudos se emparejan sin alias.

ESPN rechaza los rangos de fechas (error 400), pero entrega un año entero en una sola petición: cada liga son 3 (una por año), que
se guardan 24 h. Entre medias solo se renueva el mes en curso.
"""
import json
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import numpy as np
import pandas as pd

from common import get_bytes, get_json

ESPN_SCORE = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"

# nombre en pantalla -> (código ESPN, tipo de temporada): "anual" = de enero a diciembre (Sudamérica, Asia oriental…);
# "europea" = de julio a junio (se etiqueta «2025/26»)
LIGAS_ESPN = {
    # Sudamérica
    "Segunda División (Uruguay)": ("uru.2", "anual"),
    "Primera División (Chile)": ("chi.1", "anual"), "Primera B (Chile)": ("chi.2", "anual"),
    "Primera A (Colombia)": ("col.1", "anual"),
    "Primera División (Uruguay)": ("uru.1", "anual"), "Primera División (Paraguay)": ("par.1", "anual"),
    "LigaPro (Ecuador)": ("ecu.1", "anual"),
    "Liga FUTVE (Venezuela)": ("ven.1", "anual"), "Serie B (Brasil)": ("bra.2", "anual"),
    # Norte y Centroamérica
    "Liga de Expansión MX (México, 2ª)": ("mex.2", "europea"),
    "USL Championship (EE.UU.)": ("usa.usl.1", "anual"), "USL League One (EE.UU.)": ("usa.usl.l1", "anual"),
    "Primera División (El Salvador)": ("slv.1", "europea"),
    # Europa (las que football-data no trae)
    "Ligat ha'Al (Israel)": ("isr.1", "europea"), "3. Liga (Alemania, 3ª)": ("ger.3", "europea"),
    "Eerste Divisie (Países Bajos, 2ª)": ("ned.2", "europea"), "National League (Inglaterra, 5ª)": ("eng.5", "europea"),
    "HNL (Croacia)": ("cro.1", "europea"), "Chance Liga (Rep. Checa)": ("cze.1", "europea"),
    "First Division (Chipre)": ("cyp.1", "europea"), "SuperLiga (Serbia)": ("srb.1", "europea"),
    "Premier League (Ucrania)": ("ukr.1", "europea"), "NB I (Hungría)": ("hun.1", "europea"),
    # football-data.co.uk dejó de actualizar Rusia en agosto de 2026; ESPN la tiene al día (y con tiros, córners y tarjetas)
    "Premier Liga (Rusia)": ("rus.1", "europea"),
    # Asia, Oceanía y África
    "Saudi Pro League (Arabia Saudita)": ("ksa.1", "europea"), "K League 1 (Corea del Sur)": ("kor.1", "anual"),
    "A-League (Australia)": ("aus.1", "europea"), "Stars League (Catar)": ("qat.1", "europea"),
    "Pro League (Emiratos Árabes)": ("uae.1", "europea"),
    "Premier League (Egipto)": ("egy.1", "europea"), "Botola Pro (Marruecos)": ("mar.1", "europea"),
    "Premiership (Sudáfrica)": ("rsa.1", "europea"),
}

# Torneos internacionales de clubes: se simulan SOLO con los partidos del propio torneo. Así todos los datos salen de rivales de ese
# mismo nivel y no se comparan los goles de una liga fuerte con los de una débil. No aparecen en la lista de «Líneas».
# Medido en el último año (pronóstico del ganador, partido a partido): en todos estos el modelo mejora a las frecuencias del torneo.
# Fuera quedan la Concacaf Champions Cup y las dos copas de la CAF, donde salía peor (sus equipos juegan muy pocos partidos).
TORNEOS_ESPN = {
    "Champions League": ("uefa.champions", "europea"), "Europa League": ("uefa.europa", "europea"),
    "Conference League": ("uefa.europa.conf", "europea"),
    "Copa Libertadores": ("conmebol.libertadores", "anual"), "Copa Sudamericana": ("conmebol.sudamericana", "anual"),
    "Leagues Cup": ("concacaf.leagues.cup", "anual"), "Copa Centroamericana": ("concacaf.central.american.cup", "anual"),
    "AFC Champions League": ("afc.champions", "europea"), "AFC Champions League Two": ("afc.cup", "europea"),
}
TODAS = {**LIGAS_ESPN, **TORNEOS_ESPN}

# Ligas que ESPN dejó de cubrir (su API responde «400» o ya no trae partidos): los resultados se leen de la página de la liga en FotMob,
# que publica la temporada en curso y las anteriores completas. Solo trae el marcador final: tiros, córners, faltas, tarjetas y goles del
# 1.er tiempo quedan vacíos y la tarjeta dice «sin datos» en esos mercados. Código de la liga -> su número en FotMob.
FOTMOB = {"uru.2": 9122, "chi.2": 9126, "ger.3": 208, "cro.1": 252, "cze.1": 122, "srb.1": 182, "ukr.1": 441, "kor.1": 9080,
          "qat.1": 535, "uae.1": 538, "egy.1": 519, "mar.1": 530, "isr.1": 127, "cyp.1": 136, "hun.1": 212}
# Ligas cuyos resultados vienen de football-data pero cuyo calendario (para «Próximos») ESPN ya no da: se lee de FotMob.
# «den.cup» (código propio: ESPN no tiene la copa de Dinamarca) es la DBU Pokalen, hoy «Betano Pokalen»; se analiza con la Superliga.
CALENDARIO_FOTMOB = {"pol.1": 196, "den.cup": 242}
FOTMOB_LIGA = "https://www.fotmob.com/leagues/{id}"
FOTMOB_PARTIDO = "https://www.fotmob.com/match/{id}"
ESCUDO_FOTMOB = "https://images.fotmob.com/image_resources/logo/teamlogo/{id}.png"

DIAS_HISTORIA = 2 * 365 + 60  # algo más de dos temporadas: la actual y la anterior completas

_STATS = {"totalShots": "S", "shotsOnTarget": "ST", "wonCorners": "C", "foulsCommitted": "F",
          "yellowCards": "Y", "redCards": "R"}

_lock = threading.Lock()
_cache: dict = {}
# ESPN (Akamai) bloquea por unos minutos la IP que manda muchas peticiones a la vez: como mucho 3 en vuelo para TODAS las ligas
_turno = threading.BoundedSemaphore(3)
_turno_fm = threading.BoundedSemaphore(2)   # lo mismo con FotMob: páginas grandes, de a dos
_turno_fm_p = threading.BoundedSemaphore(4)  # páginas de un partido de FotMob (estadísticas): rápidas, de a cuatro


def limpiar_cache():
    with _lock:
        _cache.clear()


def _num(v):
    if isinstance(v, dict):
        v = v.get("value", v.get("displayValue"))
    try:
        return float(v)
    except (TypeError, ValueError):
        return np.nan


def _temporada(fecha, tipo):
    if tipo == "anual":
        return str(fecha.year)
    a = fecha.year if fecha.month >= 7 else fecha.year - 1
    return f"{a}/{(a + 1) % 100:02d}"


def tarjetas_de(jugadas):
    """{id de equipo: [amarillas, rojas]} de los eventos de un partido, contadas como football-data: la segunda amarilla también es una
    amarilla (ESPN solo anota la roja) y no cuentan las del cuerpo técnico (eventos sin jugador). None si no hubo ninguna tarjeta.
    Las tarjetas del partido son amarillas + rojas: una doble amarilla suma 3 (amarilla, amarilla y roja).
    Sirve para los `details` del marcador y para los `keyEvents` del resumen (allí el jugador viene en `participants`)."""
    cartas = []
    for d in jugadas or []:
        tx = str((d.get("type") or {}).get("text") or "").lower()
        amarilla, roja = bool(d.get("yellowCard")) or "yellow" in tx, bool(d.get("redCard")) or "red card" in tx
        if amarilla or roja:
            gente = list(d.get("athletesInvolved") or []) + [x.get("athlete") or {} for x in d.get("participants") or []]
            quien = tuple(str(a["displayName"]) for a in gente if a.get("displayName"))
            cartas.append((str((d.get("team") or {}).get("id")), quien, amarilla, roja))
    con_jugador = any(q for _, q, _, _ in cartas)      # si ESPN no anota a nadie, se cuentan todas
    out, amonestados = {}, set()
    for tid, quien, amarilla, roja in cartas:
        if con_jugador and not quien:
            continue
        t = out.setdefault(tid, [0, 0])
        if roja:
            t[1] += 1
            t[0] += bool(amarilla or (quien and (tid, quien) in amonestados))      # roja por doble amarilla: la segunda amarilla
        else:
            t[0] += 1
            amonestados.add((tid, quien))
    return out or None


def _detalles(comp, id_l, id_v):
    """(goles 1.er tiempo local, visita, amarillas local, visita, rojas local, visita) leídos de los eventos del partido.
    Los goles del 1.er tiempo quedan en None (NaN) si no se pueden asignar con seguridad."""
    g1 = {id_l: 0, id_v: 0}
    goles = {id_l: 0, id_v: 0}
    hay = bool(comp.get("details"))
    cartas = tarjetas_de(comp.get("details")) or {}
    am = {t: (cartas.get(t) or [0, 0])[0] for t in (id_l, id_v)}
    ro = {t: (cartas.get(t) or [0, 0])[1] for t in (id_l, id_v)}
    for d in comp.get("details") or []:
        tid = str((d.get("team") or {}).get("id"))
        tx = str((d.get("type") or {}).get("text") or "").lower()
        if tid not in goles:
            continue
        gol =bool(d.get("scoringPlay")) or ("goal" in tx and "no goal" not in tx and "disallowed" not in tx) or "penalty - scored" in tx
        if not gol or d.get("shootout"):
            continue
        goles[tid] += 1
        m = re.search(r"\d+", str((d.get("clock") or {}).get("displayValue") or ""))
        if m and int(m.group()) <= 45:
            g1[tid] += 1
    return goles, g1, (am if hay else None), (ro if hay else None)


def _partidos_de(js, tipo):
    """Filas en formato football-data de un scoreboard de ESPN (solo partidos terminados)."""
    filas = []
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
        fecha = pd.to_datetime(e.get("date"), utc=True, errors="coerce")
        if np.isnan(gl) or np.isnan(gv) or pd.isna(fecha):
            continue
        fecha = fecha.tz_localize(None)
        id_l, id_v = str((loc.get("team") or {}).get("id")), str((vis.get("team") or {}).get("id"))
        fila = {"Date": fecha, "Temporada": _temporada(fecha, tipo), "EventoESPN": str(e.get("id")),
                "HomeTeam": (loc.get("team") or {}).get("displayName"), "AwayTeam": (vis.get("team") or {}).get("displayName"),
                "HomeId": id_l, "AwayId": id_v, "Neutral": bool(comp.get("neutralSite")), "FTHG": gl, "FTAG": gv}
        for p, c in (("H", loc), ("A", vis)):
            st_ = {s.get("name"): s for s in (c.get("statistics") or [])}
            for nombre, col in _STATS.items():
                fila[f"{p}{col}"] = _num(st_[nombre].get("displayValue", st_[nombre].get("value"))) if nombre in st_ else np.nan
        # Cuando ESPN no tiene las estadísticas de un partido las publica a cero: 0 córners y 0 faltas es «sin dato». En algunas ligas
        # (la 5.ª inglesa) los «tiros» son entonces los goles: tampoco sirven
        sin_stats = not np.nansum([fila[p + c] for p in "HA" for c in ("C", "F")])
        if sin_stats:
            fila.update({p + c: np.nan for p in "HA" for c in _STATS.values()})
        goles, g1, am, ro = _detalles(comp, id_l, id_v)
        if sin_stats and am is not None and not sum(am.values()) + sum(ro.values()):
            am = ro = None   # sin estadísticas ni una sola tarjeta: ESPN solo anotó los goles
        if goles[id_l] == gl and goles[id_v] == gv:   # solo si los eventos explican el marcador completo
            fila["HTHG"], fila["HTAG"] = g1[id_l], g1[id_v]
        if am is not None:
            # las de los eventos mandan: la estadística del equipo no cuenta las amarillas del que se fue expulsado por doble amarilla.
            # Si los eventos traen menos tarjetas que la estadística, les falta alguna: queda la estadística
            n = sum(am.values()) + sum(ro.values())
            usar = n > 0 and n >= np.nansum([fila[p + c] for p in "HA" for c in "YR"])
            for p, tid in (("H", id_l), ("A", id_v)):
                for col, v in (("Y", am[tid]), ("R", ro[tid])):
                    if usar or np.isnan(fila[p + col]):
                        fila[p + col] = v
        filas.append(fila)
    return filas


def _guardado(clave):
    """(¿sigue vigente?, valor) de un bloque ya descargado."""
    with _lock:
        hit = _cache.get(clave)
    return (True, hit[1]) if hit and time.time() < hit[0] else (False, None)


def _bloque(slug, tipo, fechas, ttl):
    """Partidos terminados de un año («2026») o de un mes («202612»). None si ESPN falló (no se guarda mucho rato)."""
    vigente, valor = _guardado((slug, fechas))
    if vigente:
        return valor
    try:
        with _turno:
            js = get_json(ESPN_SCORE.format(slug=slug), params={"dates": fechas, "limit": 1000}, retries=1)
            time.sleep(0.15)
        valor = _partidos_de(js, tipo)
    except Exception:  # noqa: BLE001
        valor = None
    with _lock:
        _cache[(slug, fechas)] = (time.time() + (ttl if valor is not None else 120), valor)
    return valor


def _pagina_fotmob(lid, temporada=None):
    """Lo que trae dentro la página de una liga en FotMob (la temporada en curso o la pedida). Lanza error si no se puede leer."""
    url = FOTMOB_LIGA.format(id=int(lid)) + (f"?season={quote(str(temporada), safe='')}" if temporada else "")
    with _turno_fm:
        estado, cuerpo = get_bytes(url, timeout=20)
        time.sleep(0.3)
    m = re.search(r'__NEXT_DATA__"[^>]*>(.*?)</script>', cuerpo.decode("utf-8", "replace"), re.S) if estado == 200 else None
    if not m:
        raise RuntimeError(f"FotMob no devolvió la liga {lid}")
    return json.loads(m[1])["props"]["pageProps"]


def _temporada_fotmob(lid, temporada, ttl):
    """{"partidos": [(fecha UTC, local, id local, visita, id visita, goles local, goles visita, id del partido)], "equipos": {nombre: id},
    "temporadas": [...], "todos": [...]} de una temporada de la liga en FotMob (None = la que está en curso). None si FotMob falló.
    `partidos` son los terminados; `todos`, cada partido con cómo está (ver partidos_fotmob)."""
    clave = ("fm", int(lid), temporada)
    vigente, valor = _guardado(clave)
    if vigente:
        return valor
    try:
        pp = _pagina_fotmob(lid, temporada)
        partidos, equipos, todos = [], {}, []
        for x in (pp.get("fixtures") or {}).get("allMatches") or []:
            loc, vis, est = x.get("home") or {}, x.get("away") or {}, x.get("status") or {}
            for t in (loc, vis):
                if t.get("name") and t.get("id"):
                    equipos[str(t["name"])] = str(t["id"])
            g = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", str(est.get("scoreStr") or ""))
            anulado = bool(est.get("cancelled") or est.get("awarded"))   # suspendido o dado por la mesa (ese 3-0 no se jugó)
            if loc.get("name") and vis.get("name"):
                todos.append({"id": str(x.get("id")), "fecha": str(est.get("utcTime") or ""), "local": (str(loc["name"]), str(loc.get("id") or "")),
                              "visita": (str(vis["name"]), str(vis.get("id") or "")), "empezado": bool(est.get("started")),
                              "terminado": bool(est.get("finished")) and not anulado, "anulado": anulado,
                              "aplazado": anulado and (est.get("reason") or {}).get("longKey") == "postponed",
                              "goles": (float(g[1]), float(g[2])) if g and est.get("finished") and not anulado else None})
            if not est.get("finished") or anulado:
                continue   # por jugar, suspendido o dado por la mesa
            if g and est.get("utcTime") and loc.get("name") and vis.get("name"):
                partidos.append((str(est["utcTime"]), str(loc["name"]), str(loc.get("id")), str(vis["name"]), str(vis.get("id")),
                                 float(g[1]), float(g[2]), str(x.get("id"))))
        valor = {"partidos": partidos, "equipos": equipos, "temporadas": [str(s) for s in pp.get("allAvailableSeasons") or []],
                 "todos": todos}
    except Exception:  # noqa: BLE001
        valor = None
    with _lock:
        _cache[clave] = (time.time() + (ttl if valor is not None else 120), valor)
    return valor


def _filas_fotmob(bloque, tipo):
    """Los partidos de una temporada de FotMob en el formato de football-data (sin tiros, córners, faltas ni tarjetas)."""
    filas = []
    for utc, loc, id_l, vis, id_v, gl, gv, mid in bloque["partidos"]:
        fecha = pd.to_datetime(utc, utc=True, errors="coerce")
        if pd.isna(fecha):
            continue
        fecha = fecha.tz_localize(None)
        fila = {"Date": fecha, "Temporada": _temporada(fecha, tipo), "EventoESPN": f"fm{mid}", "HomeTeam": loc, "AwayTeam": vis,
                "HomeId": f"fm{id_l}", "AwayId": f"fm{id_v}", "Neutral": False, "FTHG": gl, "FTAG": gv, "HTHG": np.nan, "HTAG": np.nan}
        for p in "HA":
            for col in _STATS.values():
                fila[p + col] = np.nan
        filas.append(fila)
    return filas


def _bloques_fotmob(lid, tipo, desde):
    """Partidos (formato football-data) de la temporada en curso y de las anteriores que hagan falta para llegar a `desde`."""
    actual = _temporada_fotmob(lid, None, 1800)
    if actual is None:
        raise RuntimeError(f"FotMob no respondió para la liga {lid}")
    bloques = [_filas_fotmob(actual, tipo)]
    for t in actual["temporadas"][1:4]:   # [0] es la que está en curso
        if any(f["Date"] < desde for b in bloques for f in b):
            break
        previa = _temporada_fotmob(lid, t, 86400)
        if previa is not None:
            bloques.append(_filas_fotmob(previa, tipo))
    return bloques


def partidos_fotmob(slug):
    """Todos los partidos de la temporada en curso de una liga cuyo calendario se lee de FotMob (FOTMOB o CALENDARIO_FOTMOB), para la
    cartelera de «Próximos» y el historial: [{id, fecha (UTC, ISO), local: (nombre, id), visita: (nombre, id), empezado, terminado,
    anulado (cancelado, aplazado o dado por la mesa), aplazado, goles: (local, visita) o None}]. [] si la liga no está en FotMob o no responde. La página se guarda 30 minutos."""
    lid = FOTMOB.get(slug) or CALENDARIO_FOTMOB.get(slug)
    bloque = _temporada_fotmob(lid, None, 1800) if lid else None
    return list((bloque or {}).get("todos") or [])


def equipos_fotmob(lid):
    """{nombre del equipo: su número en FotMob} de la temporada en curso de una liga de FotMob ({} si no responde). Sirve para los escudos."""
    bloque = _temporada_fotmob(lid, None, 1800)
    return dict(bloque["equipos"]) if bloque else {}


# ---- estadísticas de cada partido de FotMob (remates, córners, faltas y tarjetas) ----
# La página de la liga trae solo el marcador; la de cada partido trae sus estadísticas y sus eventos. Se leen solo los partidos que
# hacen falta (los últimos de los dos equipos de un análisis), no la liga entera: cada página pesa ~850 KB.
_STATS_FM = (("total_shots", "S"), ("ShotsOnTarget", "ST"), ("corners", "C"), ("fouls", "F"))


def es_fotmob(slug):
    """¿Los partidos de esta liga se leen de FotMob (resultados o calendario)?"""
    return bool(slug) and (slug in FOTMOB or slug in CALENDARIO_FOTMOB)


def stats_de_pagina(pp):
    """{"S", "ST", "C", "F", "Y", "R": (local, visita)} de la página de un partido de FotMob (su pageProps), con lo que traiga: las ligas
    chicas solo traen remates y córners. Las tarjetas salen de los eventos y se cuentan como football-data: la doble amarilla suma una
    amarilla y una roja; sin eventos, de las estadísticas («discipline»). {} si no trae nada."""
    cont = pp.get("content") or {}
    vistos = {}
    for g in ((((cont.get("stats") or {}).get("Periods") or {}).get("All") or {}).get("stats") or []):
        for s in g.get("stats") or []:
            k, v = s.get("key"), s.get("stats")
            if k and k not in vistos and isinstance(v, list) and len(v) == 2:
                vistos[k] = v
    out = {}
    for k, col in _STATS_FM + (("yellow_cards", "Y"), ("red_cards", "R")):
        par = tuple(_num(x) for x in vistos.get(k) or (None, None))
        if not any(np.isnan(x) for x in par):
            out[col] = par
    eventos = ((cont.get("matchFacts") or {}).get("events") or {}).get("events") or []
    if any(e.get("type") in ("Card", "Goal", "Substitution") for e in eventos):     # con el partido narrado, sin tarjetas = 0
        cartas = [e for e in eventos if e.get("type") == "Card"]
        con_jugador = any((e.get("player") or {}).get("id") or e.get("nameStr") for e in cartas)
        am, ro = [0.0, 0.0], [0.0, 0.0]
        for e in cartas:
            if con_jugador and not ((e.get("player") or {}).get("id") or e.get("nameStr")):
                continue       # las del cuerpo técnico no cuentan
            i, c = 0 if e.get("isHome") else 1, str(e.get("card") or "").lower()
            am[i] += "yellow" in c
            ro[i] += "red" in c
        out["Y"], out["R"] = tuple(am), tuple(ro)
    return out


def stats_partido_fotmob(mid):
    """Las estadísticas de un partido terminado de FotMob (stats_de_pagina); None si la página no se pudo leer (se reintenta a los 10
    minutos). Un partido terminado no cambia: lo leído se guarda 30 días."""
    clave = ("fm_st", str(mid))
    vigente, valor = _guardado(clave)
    if vigente:
        return valor
    try:
        with _turno_fm_p:
            estado, cuerpo = get_bytes(FOTMOB_PARTIDO.format(id=int(mid)), timeout=20)
        m = re.search(r'__NEXT_DATA__"[^>]*>(.*?)</script>', cuerpo.decode("utf-8", "replace"), re.S) if estado == 200 else None
        valor = stats_de_pagina(json.loads(m[1])["props"]["pageProps"]) if m else None
    except Exception:  # noqa: BLE001
        valor = None
    with _lock:
        _cache[clave] = (time.time() + (30 * 86400 if valor is not None else 600), valor)
    return valor


def _jugados_fotmob(lid, desde):
    """[(fecha UTC sin zona, local, visita, goles local, goles visita, id)] de los partidos terminados de la liga desde `desde`: la temporada
    en curso y, si hace falta, las anteriores (ya guardadas si la liga se cargó de FotMob)."""
    actual = _temporada_fotmob(lid, None, 1800)
    if actual is None:
        return []
    bloques = [actual]
    for t in actual["temporadas"][1:3]:
        if any(pd.Timestamp(x[0]).tz_localize(None) < desde for b in bloques for x in b["partidos"]):
            break
        previa = _temporada_fotmob(lid, t, 86400)
        if previa is not None:
            bloques.append(previa)
    out = []
    for b in bloques:
        for utc, loc, _il, vis, _iv, gl, gv, mid in b["partidos"]:
            f = pd.to_datetime(utc, utc=True, errors="coerce")
            if not pd.isna(f) and f.tz_localize(None) >= desde:
                out.append((f.tz_localize(None), loc, vis, gl, gv, mid))
    return out


def _palabras(nombre):
    """Las palabras de 4 letras o más de un nombre, sin tildes: «Ferencváros» → {"ferencvaros"}."""
    plano = unicodedata.normalize("NFKD", str(nombre or "")).encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z0-9]+", plano) if len(w) >= 4}


def _partido_de(r, jugados):
    """El id de FotMob del partido de una fila de equipo (misma fecha ±1 día y mismo marcador; si hay más de uno, el que tiene a los
    equipos del lado que toca). None si no se reconoce con seguridad."""
    fecha, gf, gc = pd.Timestamp(r.get("Date")), _num(r.get("GF")), _num(r.get("GC"))
    if pd.isna(fecha) or np.isnan(gf) or np.isnan(gc):
        return None
    visita = r.get("Condicion") == "Visita"
    gl, gv = (gc, gf) if visita else (gf, gc)
    dia = fecha.normalize()
    cands = [x for x in jugados if abs((x[0].normalize() - dia).days) <= 1 and x[3] == gl and x[4] == gv]
    if len(cands) > 1:
        yo, rival = _palabras(r.get("Equipo")), _palabras(r.get("Rival"))
        casa, fuera = (rival, yo) if visita else (yo, rival)
        cands = [x for x in cands if casa & _palabras(x[1]) or fuera & _palabras(x[2])]
    return cands[0][5] if len(cands) == 1 else None


def _con_stats(r, s):
    """Copia de una fila de equipo con las estadísticas de FotMob que le falten (las que ya trae no se tocan)."""
    r, (i, j) = dict(r), ((1, 0) if r.get("Condicion") == "Visita" else (0, 1))
    for col, nombre in (("S", "Tiros"), ("ST", "TP"), ("C", "Corners"), ("F", "Faltas"), ("Y", "Amarillas"), ("R", "Rojas")):
        if col in s:
            for suf, k in (("", i), ("Rival", j)):
                if np.isnan(_num(r.get(nombre + suf))):
                    r[nombre + suf] = s[col][k]
    if "C" in s and "CornersTotal" in r and np.isnan(_num(r["CornersTotal"])):
        r["CornersTotal"] = s["C"][0] + s["C"][1]
    return r


def completar_stats_fotmob(slug, filas, n=20):
    """Las filas de un equipo (formato de football.partidos_por_equipo, de la más vieja a la más reciente) de una liga que se lee de
    FotMob, con los remates, córners, faltas y tarjetas de sus `n` partidos más recientes leídos de la página de cada partido.
    Devuelve copias; las que no se reconocen o no se pudieron leer quedan como estaban."""
    lid = FOTMOB.get(slug) or CALENDARIO_FOTMOB.get(slug)
    filas = list(filas or [])
    recientes = filas[-n:]
    fechas = [pd.Timestamp(r.get("Date")) for r in recientes]
    fechas = [f for f in fechas if not pd.isna(f)]
    if not lid or not fechas:
        return filas
    jugados = _jugados_fotmob(lid, min(fechas).normalize() - pd.Timedelta(days=2))
    ids = [_partido_de(r, jugados) for r in recientes]
    pedir = sorted({m for m in ids if m})
    with ThreadPoolExecutor(4) as ex:
        stats = dict(zip(pedir, ex.map(stats_partido_fotmob, pedir)))
    nuevas = [_con_stats(r, stats[m]) if m and stats.get(m) else r for r, m in zip(recientes, ids)]
    return filas[:len(filas) - len(recientes)] + nuevas


def bajar_liga(slug, tipo="europea", dias=DIAS_HISTORIA):
    """DataFrame en formato football-data (sin limpiar) con las últimas ~2 temporadas. Lanza error si ESPN (o FotMob, para las ligas de
    FOTMOB) no responde."""
    hoy = pd.Timestamp.today().normalize()
    desde = hoy - pd.Timedelta(days=dias)
    if slug in FOTMOB:
        bloques = _bloques_fotmob(FOTMOB[slug], tipo, desde)
    else:
        anios = [str(a) for a in range(hoy.year, desde.year - 1, -1)]
        ya_estaba = _guardado((slug, anios[0]))[0]
        bloques = [_bloque(slug, tipo, anios[0], 86400)]
        if bloques[0] is None:   # sin el año en curso la liga saldría desactualizada: mejor reintentar luego (y no pedir los demás años)
            raise RuntimeError(f"ESPN no respondió para {slug}")
        with ThreadPoolExecutor(3) as ex:
            bloques += ex.map(lambda a: _bloque(slug, tipo, a, 86400), anios[1:])
        if ya_estaba:   # el año viene de la memoria: se renueva solo lo más reciente
            bloques += [_bloque(slug, tipo, m, 900) for m in sorted({f"{hoy - pd.Timedelta(days=d):%Y%m}" for d in (0, 2)})]
    filas = [f for b in bloques if b for f in b if f["Date"] >= desde]
    if not filas:
        return pd.DataFrame()
    df = pd.DataFrame(filas).drop_duplicates("EventoESPN", keep="last")
    df = df.dropna(subset=["HomeTeam", "AwayTeam"])
    for c in ("HTHG", "HTAG"):
        if c not in df.columns:
            df[c] = np.nan
    return df.sort_values("Date").reset_index(drop=True)


def codigo(liga_n):
    """Código ESPN de una liga de LIGAS_ESPN (o None)."""
    x = LIGAS_ESPN.get(liga_n)
    return x[0] if x else None
