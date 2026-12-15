"""Avisos escritos por ti: «Courtois lleva 2 atajadas», «cada remate de Vidal», «tarjetas de River», «Curry 5 triples».

Cómo funciona
  · entender()  convierte la frase en una regla: estadística + cuándo avisar (cada vez, o al llegar a 1, 2, 3…) + de quién.
  · buscar()    encuentra en ESPN al jugador o equipo que nombraste.
  · Un hilo del servidor lee los partidos en juego de tus avisos cada 10 s (ESPN no renueva sus datos antes) y compara con lo último que te avisó. No depende de que
    tengas la página abierta: mientras el servidor esté despierto, los avisos salen igual.
  · Cada aviso va a la página, que lo recoge en 2 s (difundir) y lo muestra con sonido (y, si eliges la voz, te lo cuenta en voz alta),
    y, si lo activas, al celular con la app gratuita ntfy.

Lo que nunca hace: repetir un aviso (se recuerda el último valor avisado de cada partido) ni insistir si ESPN pide parar (403/429:
15 minutos sin pedir nada). Solo se lee el detalle de los partidos que interesan a algún aviso.

Se guarda todo en .cache_avisos/avisos.json, con copia en GitHub igual que el historial (respaldo_github). La pantalla es avisos_pagina.py.
"""
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import uuid
from pathlib import Path

import pandas as pd
import requests

import respaldo_github as rgh
from common import ZONA, normalizar
from selecciones import PAISES

log = logging.getLogger(__name__)

_DIR = Path(os.environ.get("AVISOS_DIR") or Path(__file__).parent / ".cache_avisos")     # AVISOS_DIR: para las pruebas
_RUTA = _DIR / "avisos.json"
CANAL = _DIR / "canal"                    # carpeta que lee la página (alertas.py)
_NUBE = rgh.Respaldo("avisos")

MAX_REGLAS = 40
CADA_VIVO, CADA_TABLERO = 10, 120        # segundos entre dos lecturas: partido en juego · lista de partidos del día
PAUSA_ESPN, PAUSA_NTFY = 900, 3600
CADA_CIERRE = 900                        # cada cuánto se mira si ya terminó el último partido de fútbol del día
ET = "America/New_York"                  # ESPN agrupa los partidos por día en hora del este

_API = "https://site.api.espn.com/apis/site/v2/sports/"
RUTAS = {"f": _API + "soccer/all/", "n": _API + "basketball/nba/"}
BUSCADOR = "https://site.web.api.espn.com/apis/common/v3/search"
FICHA = "https://site.web.api.espn.com/apis/common/v3/sports/soccer/all/athletes/"
NTFY = "https://ntfy.sh"

# ================================================================ estadísticas
# clave: (emoji, singular, plural, «de»/«para», campos de ESPN que se suman, campo del equipo si no es la suma de sus jugadores)
STATS = {
    "f": {
        "atajadas": ("🧤", "atajada", "atajadas", "de", ("saves",), "saves"),
        "arco": ("🎯", "remate al arco", "remates al arco", "de", ("shotsOnTarget",), "shotsOnTarget"),
        "remates": ("👟", "remate", "remates", "de", ("totalShots",), "totalShots"),
        "goles": ("⚽", "gol", "goles", "de", ("totalGoals",), "marcador"),
        "asistencias": ("🅰️", "asistencia", "asistencias", "de", ("goalAssists",), None),
        "tarjetas": ("🟨", "tarjeta", "tarjetas", "para", ("yellowCards", "redCards"), None),
        "amarillas": ("🟨", "amarilla", "amarillas", "para", ("yellowCards",), None),
        "rojas": ("🟥", "roja", "rojas", "para", ("redCards",), None),
        "faltas": ("🛑", "falta", "faltas", "de", ("foulsCommitted",), "foulsCommitted"),
        "recibidas": ("🤕", "falta recibida", "faltas recibidas", "de", ("foulsSuffered",), None),
        "offsides": ("🚩", "fuera de juego", "fueras de juego", "de", ("offsides",), "offsides"),
        "corners": ("📐", "córner", "córners", "para", (), "wonCorners"),
        "penales": ("🥅", "penal", "penales", "para", (), "penaltyKickShots"),
        "cambios": ("🔁", "entrada de cambio", "cambios", "de", ("subIns",), None),
    },
    "n": {
        "puntos": ("🏀", "punto", "puntos", "de", ("PTS",), "marcador"),
        "rebotes": ("💪", "rebote", "rebotes", "de", ("REB",), None),
        "asistencias": ("🅰️", "asistencia", "asistencias", "de", ("AST",), None),
        "triples": ("🎯", "triple", "triples", "de", ("3PT",), None),
        "robos": ("🥷", "robo", "robos", "de", ("STL",), None),
        "tapones": ("🖐️", "tapón", "tapones", "de", ("BLK",), None),
        "libres": ("🎯", "tiro libre", "tiros libres", "de", ("FT",), None),
        "perdidas": ("💨", "pérdida", "pérdidas", "de", ("TO",), None),
        "faltas": ("🛑", "falta", "faltas", "de", ("PF",), None),
    },
}
# Momentos del partido: (emoji, frase del aviso, cómo se describe la regla)
MOMENTOS = {"inicio": ("🟢", "Empezó", "Cuando empiece"), "descanso": ("⏸️", "Descanso", "Al descanso"), "final": ("🏁", "Terminó", "Cuando termine")}

# ================================================================ entender la frase
# En orden: lo más específico primero («remate al arco» antes que «remate»). Sobre el texto sin tildes y en minúsculas.
_PATRONES = [(k, re.compile(r"\b(?:" + p + r")\b")) for k, p in (
    ("arco", r"(?:remat\w*|tir\w{1,4}|dispar\w*|chut\w*)\s+(?:al?|en el)\s+(?:la\s+)?(?:arco|puerta|porteria|marco)|(?:remat\w*|tiros?|disparos?) entre los (?:3|tres) palos"),
    ("corners", r"(?:tiros?|saques?) de esquina|corners?"),
    ("libres", r"tiros? libres?"),
    ("recibidas", r"faltas? (?:recibidas?|sufridas?)|(?:reciba|recibe|sufra|sufre) (?:una )?faltas?"),
    ("penales", r"penal(?:es|tis?|ty)?"),
    ("atajadas", r"ataj\w*|paradas?|salvadas?|tapadas?"),
    ("asistencias", r"asist\w*"),
    ("amarillas", r"(?:tarjetas? )?amarillas?|amonest\w*"),
    ("rojas", r"(?:tarjetas? )?rojas?|expuls\w*"),
    ("tarjetas", r"tarjetas?"),
    ("goles", r"gol(?:es|azo)?"),
    ("remates", r"remat\w*|tiros?|dispar\w*|chut\w*"),
    ("faltas", r"faltas?|infraccion(?:es)?"),
    ("offsides", r"fueras? de juego|off ?sides?|posicion(?:es)? adelantadas?"),
    ("cambios", r"cambios?|sustitucion(?:es)?"),
    ("puntos", r"puntos?|pts"),
    ("rebotes", r"rebot\w*"),
    ("triples", r"triples?"),
    ("robos", r"rob(?:os?|a|e)"),
    ("tapones", r"tapon(?:es)?|bloqueos?|tapas"),
    ("perdidas", r"perdidas?"),
)]
_SUELTOS = [(k, re.compile(r"\b(?:" + p + r")\b")) for k, p in (      # solo si no hay ninguna estadística en la frase
    ("goles", r"anot\w+|marque|marca|marco|convierta|convierte"),
    ("descanso", r"entretiempo|descanso|medio tiempo"),
    ("inicio", r"empiec\w+|empiez\w+|comienc\w+|comienz\w+|inici\w+|arran\w+"),
    ("final", r"termin\w+|acab\w+|finalic\w+|finaliz\w+"),
)]
_NUMEROS = {"dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "quince": 15, "veinte": 20,
            "veinticinco": 25, "treinta": 30, "cuarenta": 40, "cincuenta": 50, "primer": 1, "primera": 1, "primero": 1, "segunda": 2, "tercera": 3}
_RE_NUM = re.compile(r"(?:(mas de|\+)\s*)?\b(\d+(?:[.,]\d+)?|" + "|".join(_NUMEROS) + r")\b")
_RE_LIMITE = re.compile(r"\b(minutos?|(?:primer|segundo|1er|2do) tiempo|(?:primer|segundo|tercer|ultimo) cuarto|menos de)\b")
_RE_HASTA = re.compile(r"\bhasta(?:\s+(?:llegar|que\s+(?:llegue|lleguen|vaya|vayan))\s+a)?\s+(?:los\s+|las\s+)?" + _RE_NUM.pattern)   # «cada córner hasta 9»
_ROLES = {"arquero": "arquero", "arqueros": "arquero", "portero": "arquero", "porteros": "arquero", "guardameta": "arquero", "golero": "arquero",
          "jugador": "jugador", "jugadores": "jugador", "alguien": "jugador", "partido": "partido", "partidos": "partido", "juego": "partido",
          "ambos": "partido", "equipos": "partido", "total": "partido", "totales": "partido"}      # «córners totales» = los de los dos equipos
_VACIAS = set("""a al algun alguna algun alcance alcanza avisa avisame avisar aviso cada como con cualquier cuando de del e el en entre es esta este
 general ha haga hace hacen hagan hay haya hizo la las le les lleva llevan lleve lleven llega llegan llegue lleguen lo logre los mas me mete meta muestren
 notifica notificame notificar o otra otro para pongan por que quiero reciba recibe reciben realice realiza saca saque saquen se si sobre su sus suma sume
 tal tenga tengan tiene todas todos total u un una uno van vayan vez y ya equipo primer al menos minimo cometa comete haciendo vivo hoy""".split())
_ARTICULOS = ("la", "las", "los", "al")
_APODOS = {"la u": "universidad de chile", "u de chile": "universidad de chile", "la catolica": "universidad catolica", "la cato": "universidad catolica",
           "napoles": "napoli", "marsella": "marseille", "barca": "barcelona", "atleti": "atletico de madrid", "dibu martinez": "emiliano martinez",
           "dibu": "emiliano martinez", "emi martinez": "emiliano martinez", "bono": "yassine bounou", "cr7": "cristiano ronaldo", "vini": "vinicius junior", "vini jr": "vinicius junior"}
_PAIS = {normalizar(es): en for en, (es, *_r) in PAISES.items()}


def _numero(m):
    """Valor entero que pide el número encontrado: «más de 2» → 3, «2.5» → 3."""
    x = _NUMEROS.get(m.group(2)) or float(m.group(2).replace(",", "."))
    return int(x) + 1 if m.group(1) else math.ceil(x)


def entender(texto) -> dict:
    """{partes: [{stat, cada | marcas, hasta?}], sujeto, rol, error}. `cada` = avisar cada tantas; `marcas` = avisar al llegar a esos números;
    `hasta` = con `cada`, dejar de avisar cuando el total llegue a ese número."""
    texto = " ".join(str(texto).split())
    # sin tildes y en minúsculas, letra por letra: así cada posición es la misma que en el texto original
    t = "".join((normalizar(c) or (c if c in ".,+" else " ")) if c != " " else " " for c in texto)
    vacio = {"partes": [], "sujeto": "", "rol": "", "error": None}
    if not t.strip():
        return vacio
    lim = _RE_LIMITE.search(t)
    if lim:
        return {**vacio, "error": f"Todavía no puedo limitar por «{lim.group(1)}». Escríbelo sin esa parte."}
    libre, halladas = t, []                # libre = el texto, con lo ya reconocido borrado
    for grupo in (_PATRONES, _SUELTOS):
        for k, rx in grupo:
            for m in list(rx.finditer(libre)):
                if m.group() == "rojas" and texto[m.start()] == "R" and (halladas or _otra(libre, m)):
                    continue               # «Rojas» con mayúscula junto a otra estadística es un apellido
                halladas.append((m.start(), m.end(), k))
                libre = libre[:m.start()] + "|" * (m.end() - m.start()) + libre[m.end():]
        if halladas:
            break
    halladas.sort()
    hasta = None                          # «cada córner hasta 9»: avisa cada uno y deja de avisar al llegar a 9
    mh = _RE_HASTA.search(libre)
    if mh:
        hasta = _numero(mh)
        libre = libre[:mh.start()] + " " * (mh.end() - mh.start()) + libre[mh.end():]
    partes, orden = {}, []
    nums = []
    for m in _RE_NUM.finditer(libre):
        nums.append((m.start(), _numero(m)))
        libre = libre[:m.start()] + " " * (m.end() - m.start()) + libre[m.end():]
    cada = re.search(r"\bcada\b", libre)
    for i, (ini, _fin, k) in enumerate(halladas):
        desde = halladas[i - 1][1] if i else 0
        mios = [n for p, n in nums if desde <= p < ini or (i == len(halladas) - 1 and p > ini)]      # los números van antes: «2 atajadas»
        if k not in partes:
            partes[k] = []
            orden.append(k)
        partes[k] += [n for n in mios if n > 0]
    palabras = [x for x in re.split(r"[^a-z0-9|]+", libre) if x]
    rol = next((_ROLES[x] for x in palabras if x in _ROLES), "")
    if not orden and rol == "arquero":
        orden, partes = ["atajadas"], {"atajadas": [n for _p, n in nums if n > 0]}
    trozos, actual = [], []
    for x in palabras + ["|"]:
        if "|" in x or x in _ROLES:
            trozos.append(actual)
            actual = []
        else:
            actual.append(x)
    limpios = []
    for tr in trozos:
        entero = " ".join(tr)
        apodo = next((a for a in _APODOS if re.search(rf"\b{a}\b", entero)), None)
        articulo = ""
        while not apodo and tr and tr[0] in _VACIAS:
            articulo, tr = tr[0], tr[1:]
        while not apodo and tr and tr[-1] in _VACIAS:
            tr = tr[:-1]
        if tr and articulo in _ARTICULOS:
            tr = [articulo] + tr          # puede ser parte del nombre: Las Palmas, Al Hilal, La Calera
        if apodo or tr:
            limpios.append(apodo or " ".join(tr))
    sal = []
    for k in orden:
        ns = sorted(set(partes[k]))
        if hasta:
            sal.append({"stat": k, "cada": ns[0] if cada and ns else 1, "hasta": hasta})
        elif cada and ns:
            sal.append({"stat": k, "cada": ns[0]})
        else:
            sal.append({"stat": k, "marcas": ns} if ns else {"stat": k, "cada": 1})
    error = None if sal else "No reconozco qué quieres contar. Prueba con atajadas, remates, remates al arco, goles, tarjetas, faltas, córners, puntos…"
    return {"partes": sal, "sujeto": " ".join(limpios), "rol": rol, "error": error}


def _otra(libre, m):
    """¿Hay otra estadística en la frase además de `m`?"""
    resto = libre[:m.start()] + " " * (m.end() - m.start()) + libre[m.end():]
    return any(rx.search(resto) for _k, rx in _PATRONES)


# ================================================================ leer ESPN
_web = requests.Session()
_web.headers.update({"User-Agent": "Mozilla/5.0 (analisis-deportivo)"})
_pausa = {"espn": 0.0, "ntfy": 0.0}
_cerrojo = threading.RLock()
_memoria: dict = {}                       # (qué) -> (vence, valor)


def _pedir(url, **params):
    """Una sola petición, sin reintentos. Si ESPN pide parar, no se le pide nada más durante 15 minutos."""
    if time.time() < _pausa["espn"]:
        raise RuntimeError("ESPN pidió esperar")
    r = _web.get(url, params=params, timeout=15)
    if r.status_code in (403, 429):
        _pausa["espn"] = time.time() + PAUSA_ESPN
    r.raise_for_status()
    return r.json()


def _num(x):
    """Número con el que empieza un valor de ESPN: 3, «3», «3-7» (triples) → 3.0; None si no hay."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)", str(x))
    return float(m.group(1)) if m else None


def _color(t):
    """Color del equipo; si el principal es casi blanco (o no hay), el alterno."""
    for c in (t.get("color"), t.get("alternateColor")):
        if re.fullmatch(r"[0-9a-fA-F]{6}", str(c or "")) and sum(int(c[i:i + 2], 16) * k for i, k in ((0, .3), (2, .59), (4, .11))) < 175:
            return "#" + c
    return ""


def _equipo(c, dep):
    """Un equipo del partido. Sin escudo en la respuesta de ESPN queda "" (la pantalla pone sus iniciales): armar la dirección por su
    número daba error 404 en todos los casos probados (escudo roto)."""
    t = c.get("team") or {}
    logos = t.get("logos") or [{}]
    logo = t.get("logo") or logos[0].get("href") or ""
    return {"id": str(t.get("id")), "nombre": t.get("displayName") or "?", "abrev": t.get("abbreviation") or "", "logo": logo, "color": _color(t), "marcador": _num(c.get("score"))}


def _lados(comp, dep):
    cs = sorted(comp.get("competitors") or [], key=lambda c: c.get("homeAway") != "home")
    return [_equipo(c, dep) for c in cs[:2]]


# ---- la liga de cada partido: la lista de ESPN de «todo el fútbol» no trae su nombre, solo su número (uid «s:600~l:740~e:…»)
CABECERA = "https://site.web.api.espn.com/apis/v2/scoreboard/header"
CADA_LIGAS = 1800
_LIGA_ID: dict = {}                       # número de liga de ESPN -> {cod, nombre}; se va llenando y sirve también los días siguientes
_ETAPAS = re.compile(r"season|round|final|playoff|stage|phase|group|apertura|clausura|torneo|promotion|league-phase|knockout|qualif|friendly|division")


def _ligas_de_hoy(fecha):
    """Llena _LIGA_ID con las ligas que tienen partidos ese día, con su nombre en español (la barra de marcadores de espn.com).
    Como mucho cada 30 min; si falla, la lista sale sin el nombre de esas ligas (no se pausa ESPN por esto)."""
    with _cerrojo:
        hit = _memoria.get(("ligas", fecha))
        if hit and time.time() - hit < CADA_LIGAS:
            return
        _memoria[("ligas", fecha)] = time.time()
    try:
        r = _web.get(CABECERA, params={"sport": "soccer", "lang": "es", "region": "us", "dates": fecha, "limit": 1000}, timeout=15)
        r.raise_for_status()
        for s in r.json().get("sports") or []:
            for lg in s.get("leagues") or []:
                nombre = lg.get("shortName") or lg.get("name") or ""
                if lg.get("id") and nombre:
                    _LIGA_ID[str(lg["id"])] = {"cod": str(lg.get("slug") or ""), "nombre": nombre}
    except Exception as e:  # noqa: BLE001 - solo es el nombre de la liga
        log.info("avisos: sin nombres de ligas (%s)", e)


def _liga(e, dep) -> dict:
    """{cod, nombre} de la liga de un partido de la lista de ESPN («eng.1», «Premier League»). nombre "" si no se sabe."""
    if dep == "n":
        return {"cod": "nba", "nombre": "NBA"}
    lid = next((x[2:] for x in str(e.get("uid") or "").split("~") if x.startswith("l:")), "")
    if lid in _LIGA_ID:
        return _LIGA_ID[lid]
    slug = re.sub(r"^\d{4}(?:-\d{2})?-", "", str((e.get("season") or {}).get("slug") or ""))      # «2026-27-english-premier-league»
    nombre = "" if not slug or _ETAPAS.search(slug) else " ".join(w.capitalize() for w in slug.split("-") if w)
    return {"cod": "", "nombre": nombre}


def tablero(dep, vence=CADA_TABLERO) -> list:
    """Partidos de hoy de todo el mundo (fútbol) o de la NBA: [{id, dep, inicio, estado, minuto, equipos: [local, visita], liga: {cod, nombre}}]."""
    with _cerrojo:
        hit = _memoria.get(dep)
    if hit and time.time() - hit[0] < vence:
        return hit[1]
    et = pd.Timestamp.now(tz=ET)
    dias = [et] + ([et - pd.Timedelta(days=1)] if et.hour < 6 else [])          # de madrugada siguen en juego los de ayer
    out = {}
    for d in dias:
        eventos = _pedir(RUTAS[dep] + "scoreboard", dates=d.strftime("%Y%m%d"), limit=1000).get("events", [])
        if dep == "f" and eventos:
            _ligas_de_hoy(d.strftime("%Y%m%d"))
        for e in eventos:
            comp = (e.get("competitions") or [{}])[0]
            est = e.get("status") or comp.get("status") or {}
            lados = _lados(comp, dep)
            if len(lados) == 2:
                out[str(e["id"])] = {"id": str(e["id"]), "dep": dep, "inicio": pd.Timestamp(e["date"]).timestamp(),
                                     "estado": (est.get("type") or {}).get("state", "pre"), "minuto": est.get("displayClock") or "", "equipos": lados,
                                     "liga": _liga(e, dep)}
    partidos = sorted(out.values(), key=lambda p: (p["estado"] != "in", p["inicio"]))
    with _cerrojo:
        _memoria[dep] = (time.time(), partidos)
    return partidos


def cuarto(n, reloj="", fin=False) -> str:
    """Momento de un partido de la NBA: «4.º cuarto, 5:32», «fin del 3.er cuarto», «prórroga, 2:10»."""
    q = f"{n}{'.er' if n in (1, 3) else '.º'} cuarto" if n <= 4 else "prórroga" if n == 5 else f"{n - 4}.ª prórroga"
    if fin:
        return f"fin {'del' if n <= 4 else 'de la'} {q}"
    return f"{q}, {reloj}" if reloj else q


def leer(dep, evento) -> dict:
    """El partido ahora mismo: estado, minuto, equipos (con sus estadísticas en `st`) y jugadores {id: {nombre, eid, pos, st}}."""
    d = _pedir(RUTAS[dep] + "summary", event=evento)
    comp = d["header"]["competitions"][0]
    est = comp.get("status") or {}
    tipo = est.get("type") or {}
    p = {"id": str(evento), "dep": dep, "estado": tipo.get("state", "pre"), "fase": tipo.get("name") or "", "periodo": est.get("period") or 0,
         "minuto": est.get("displayClock") or "", "equipos": _lados(comp, dep), "jug": {}}
    if "HALFTIME" in p["fase"]:
        p["minuto"] = "descanso"
    elif dep == "n":
        p["minuto"] = cuarto(p["periodo"], p["minuto"], "END_PERIOD" in p["fase"]) if p["estado"] == "in" else "final" if p["estado"] == "post" else ""
    de_equipo = {str((t.get("team") or {}).get("id")): {s.get("name"): _num(s.get("displayValue")) for s in t.get("statistics") or []}
                 for t in (d.get("boxscore") or {}).get("teams", [])}
    for e in p["equipos"]:
        e["st"] = {**de_equipo.get(e["id"], {}), "marcador": e["marcador"]}
    if dep == "f":
        for r in d.get("rosters") or []:
            for j in r.get("roster") or []:
                a = j.get("athlete") or {}
                p["jug"][str(a.get("id"))] = {"nombre": a.get("displayName") or "?", "corto": a.get("shortName") or "", "eid": str(r["team"]["id"]),
                                              "pos": (j.get("position") or {}).get("abbreviation") or "",
                                              "st": {s.get("name"): _num(s.get("displayValue", s.get("value"))) for s in j.get("stats") or []}}
        if not any(j["st"] for j in p["jug"].values()):
            p["jug"] = _de_eventos(d)
    else:
        for b in (d.get("boxscore") or {}).get("players", []):
            for tabla in b.get("statistics") or []:
                etq = tabla.get("labels") or tabla.get("names") or []
                for j in tabla.get("athletes") or []:
                    a = j.get("athlete") or {}
                    p["jug"][str(a.get("id"))] = {"nombre": a.get("displayName") or "?", "corto": a.get("shortName") or "", "eid": str(b["team"]["id"]), "pos": "",
                                                  "st": {k: _num(v) or 0.0 for k, v in zip(etq, j.get("stats") or [])}}
    return p


def _de_eventos(d) -> dict:
    """En las ligas sin estadísticas, ESPN publica al menos los goles y las tarjetas: se cuentan por jugador."""
    out = {}
    for ev in d.get("keyEvents") or []:
        tx = str((ev.get("type") or {}).get("type") or "")
        k = "redCards" if "red" in tx.split("-") else "yellowCards" if "yellow" in tx else "totalGoals" if ev.get("scoringPlay") and not ev.get("shootout") else None
        a = ((ev.get("participants") or [{}])[0].get("athlete")) or {}
        if k and a.get("id") and "own" not in tx:
            j = out.setdefault(str(a["id"]), {"nombre": a.get("displayName") or "?", "corto": "", "eid": str((ev.get("team") or {}).get("id")), "pos": "",
                                              "st": dict.fromkeys(("totalGoals", "yellowCards", "redCards"), 0.0)})
            j["st"][k] += 1
    return out


# ================================================================ de quién hablas
def buscar(sujeto) -> list:
    """Jugadores y equipos (fútbol y NBA) que se llaman así: [{tipo, id, nombre, dep, eid, equipo, foto}]. El más probable, primero."""
    q = normalizar(sujeto)
    q = _APODOS.get(q) or _PAIS.get(q) or q
    entero = q
    if q.split(" ")[0] in _ARTICULOS and " " in q:
        q = q.split(" ", 1)[1]
    partes = re.split(r"\b(?:del?|en|con|contra|vs)\b", q)
    for intento in dict.fromkeys([q, partes[0].strip()]):          # «courtois del real madrid»: si todo junto no existe, vale «courtois»
        if len(intento) < 2:
            continue
        hit = _memoria.get(("b", intento))
        if not hit or time.time() - hit[0] > 3600:
            hit = (time.time(), _pedir(BUSCADOR, query=intento, limit=10, type="player,team").get("items", []))
            _memoria[("b", intento)] = hit
        out = [c for c in map(_candidato, hit[1]) if c]
        if out:
            pide = set(normalizar(intento).split())
            extra = set(normalizar(" ".join(partes[1:])).split())
            out.sort(key=lambda c: (entero == q or not f" {normalizar(c['nombre'])} ".count(f" {entero} "), not pide <= set(normalizar(c["nombre"]).split()), bool(extra) and not extra & set(normalizar(c["equipo"]).split()),
                                    c["tipo"] == "jugador"))      # «Monterrey» es antes el equipo que alguien con ese apellido
            return out[:8]
    return []


def _tablero_seguro(dep):
    try:
        return tablero(dep)
    except Exception:  # noqa: BLE001 - solo sirve para ordenar o mostrar
        return []


def _foto(dep, pid, eid) -> str:
    """NBA: la foto del jugador. Fútbol: el escudo de su equipo, porque ESPN casi no tiene fotos de futbolistas."""
    if dep == "n":
        return f"https://a.espncdn.com/i/headshots/nba/players/full/{pid}.png"
    return f"https://a.espncdn.com/i/teamlogos/soccer/500/{eid}.png" if eid else ""


def _candidato(x):
    dep = "f" if x.get("sport") == "soccer" else "n" if x.get("league") == "nba" else None
    if not dep or x.get("type") not in ("player", "team"):
        return None
    if x["type"] == "team":
        logo = next((i.get("href") for i in x.get("logos") or []), "") or (f"https://a.espncdn.com/i/teamlogos/soccer/500/{x['id']}.png" if dep == "f" else "")
        return {"tipo": "equipo", "id": str(x["id"]), "nombre": x["displayName"], "dep": dep, "eid": str(x["id"]), "equipo": "", "foto": logo,
                "liga": x.get("defaultLeagueSlug") or ""}
    rel = next((r for r in x.get("teamRelationships") or [] if r.get("type") == "team"), {})
    eid = str((rel.get("core") or {}).get("id") or "")
    return {"tipo": "jugador", "id": str(x["id"]), "nombre": x["displayName"], "dep": dep, "eid": eid,
            "equipo": re.sub(r"\s*\(.*\)$", "", rel.get("displayName") or ""), "foto": _foto(dep, x["id"], eid),
            "pos": str((x.get("position") or {}).get("abbreviation") or "")}      # «G»: arquero


# lo que se ofrece al escribir solo un nombre («Arturo Vidal», «Curry», «River»), en este orden. De un jugador, solo lo que ESPN cuenta por
# jugador (los córners son del equipo); las atajadas, solo a los arqueros.
SUGERIDAS = {("f", "jugador"): ("remates", "arco", "goles", "asistencias", "tarjetas", "faltas", "recibidas", "offsides"),
             ("f", "equipo"): ("corners", "remates", "arco", "goles", "tarjetas", "faltas", "offsides", "atajadas"),
             ("n", "jugador"): ("puntos", "rebotes", "asistencias", "triples", "robos", "tapones", "libres", "perdidas", "faltas"),
             ("n", "equipo"): ("puntos", "triples", "rebotes", "asistencias", "robos", "tapones", "perdidas", "faltas")}


def sugeridas(c) -> list:
    """Lo que se puede vigilar de un jugador o equipo de buscar(): fútbol, remates, tarjetas, córners…; NBA, puntos, rebotes, triples…"""
    out = list(SUGERIDAS[(c["dep"], c["tipo"])])
    return ["atajadas"] + out if c["dep"] == "f" and c["tipo"] == "jugador" and c.get("pos") in ("G", "GK") else out


def completar(c) -> dict:
    """El candidato con `eids`: todos los equipos donde mirar. La búsqueda de ESPN da a veces solo la selección de un futbolista; su ficha, el club."""
    c = {**c, "eids": [c["eid"]] if c["eid"] else []}
    if c["tipo"] == "jugador" and c["dep"] == "f":
        hit = _memoria.get(("j", c["id"]))
        if not hit or time.time() - hit[0] > 3600:
            try:
                hit = (time.time(), _pedir(FICHA + c["id"]).get("athlete", {}).get("team") or {})
                _memoria[("j", c["id"])] = hit
            except Exception:  # noqa: BLE001 - sin ficha se mira el equipo que dio la búsqueda
                return c
        if hit[1].get("id"):
            c["eids"] = list(dict.fromkeys([str(hit[1]["id"])] + c["eids"]))
            c["eid"], c["equipo"] = c["eids"][0], hit[1].get("displayName") or hit[1].get("name") or c["equipo"]
            c["foto"] = _foto("f", c["id"], c["eid"])
    return c


# ================================================================ guardar
_datos = None


def _restaurar():
    """Al arrancar en la nube, trae de GitHub lo guardado. Hasta saber qué había no se guarda nada encima."""
    if _NUBE.activo() and not _NUBE.estado()["restaurado_ok"]:
        _NUBE.restaurar(_DIR)
        return _NUBE.estado()["restaurado_ok"]
    return True


def datos() -> dict:
    """{reglas, estado: {regla: {partido: {t, v: {quién: último valor avisado}}}}, ultimos, canal, celular}. Es la copia viva: no la modifiques sin guardar()."""
    global _datos
    with _cerrojo:
        if _datos is None:
            listo = _restaurar()
            try:
                d = json.loads(_RUTA.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                d = {}
            base = {"reglas": [], "estado": {}, "ultimos": [], "canal": "scoreline-" + secrets.token_hex(6), "celular": False, "voz": False}
            d = {**base, **(d if isinstance(d, dict) else {})}
            if not listo:
                return d                  # GitHub aún no responde: se enseña lo que haya, sin darlo por bueno
            _datos = d
        return _datos


def guardar() -> bool:
    with _cerrojo:
        if _datos is None:
            return False
        try:
            _DIR.mkdir(parents=True, exist_ok=True)
            tmp = _RUTA.with_suffix(".nuevo")
            tmp.write_text(json.dumps(_datos, ensure_ascii=False), encoding="utf-8")
            tmp.replace(_RUTA)
        except OSError:
            log.exception("avisos: no se pudo guardar")
            return False
    _NUBE.encolar(_RUTA, rel=_RUTA.name)
    return True


def armar(texto, parte, cand=None, partido=None, rol="") -> tuple:
    """(regla, "") a partir de una parte de entender(), el candidato de completar() y/o un partido de tablero(); (None, motivo) si no se puede."""
    dep = cand["dep"] if cand else partido["dep"]
    stat = parte["stat"]
    if stat not in MOMENTOS and stat not in STATS[dep]:
        nombre = next(s[stat][2] for s in STATS.values() if stat in s)
        return None, f"ESPN no publica {nombre} en {'fútbol' if dep == 'f' else 'la NBA'}."
    if cand and cand["tipo"] == "jugador" and stat not in MOMENTOS:
        if not STATS[dep][stat][4]:
            return None, f"Los {STATS[dep][stat][2]} se cuentan por equipo, no por jugador. Escribe el nombre del equipo."
        alcance = "jugador"
    elif rol in ("arquero", "jugador") and stat not in MOMENTOS and STATS[dep][stat][4]:
        alcance = "cualquiera"
    else:
        alcance = "partido" if rol == "partido" or not cand else "equipo"
    r = {"id": uuid.uuid4().hex[:8], "texto": str(texto)[:120], "activa": True, "creada": int(time.time()), "dep": dep, "stat": stat, "alcance": alcance, "rol": rol,
         "pid": cand["id"] if alcance == "jugador" else "", "eid": cand["eid"] if cand else "", "eids": cand["eids"] if cand else [], "nombre": cand["nombre"] if cand else "",
         "foto": cand["foto"] if cand else "", "equipo": cand["equipo"] if cand else "",
         "evento": partido["id"] if partido else "", "duelo": " – ".join(e["nombre"] for e in partido["equipos"]) if partido else "",
         "hora": partido["inicio"] if partido else 0}
    r.update({k: parte[k] for k in ("cada", "marcas", "hasta") if k in parte})
    return r, ""


_IGUAL = ("dep", "stat", "alcance", "pid", "eid", "evento", "cada", "marcas", "hasta")


def repetido(r) -> bool:
    """¿Ya hay un aviso que vigila exactamente lo mismo?"""
    return any(all(x.get(k) == r.get(k) for k in _IGUAL) for x in datos()["reglas"])


def crear(r) -> tuple:
    """Guarda una regla de armar(). (ok, mensaje)."""
    d, dep = datos(), r["dep"]
    if _datos is None:
        return False, "Todavía no se pudo leer lo guardado en GitHub. Prueba otra vez en medio minuto."
    if len(d["reglas"]) >= MAX_REGLAS:
        return False, f"Ya tienes {MAX_REGLAS} avisos. Borra alguno para crear otro."
    if repetido(r):
        return False, "Ya tienes un aviso igual."
    # si el partido ya está en juego, lo que ya pasó no se avisa: se cuenta desde ahora
    for p in [x for x in _tablero_seguro(dep) if x["estado"] == "in" and interesa(r, x)][:1]:
        try:
            foto = leer(dep, p["id"])
            d["estado"].setdefault(r["id"], {})[p["id"]] = {"t": int(time.time()), "v": {c["clave"]: c["valor"] for c in contadores(r, foto) if c["valor"]}}
            _fotos[p["id"]] = foto
        except Exception:  # noqa: BLE001
            log.warning("avisos: no se pudo leer el partido %s al crear el aviso", p["id"])
    with _cerrojo:
        d["reglas"].append(r)
    ok = guardar()
    _despertar.set()
    return ok, "Aviso creado." if ok else "No se pudo guardar el aviso."


def cambiar(rid, activa) -> bool:
    """Activa o pone en pausa un aviso. False si ya no existe (se borró)."""
    hay = False
    for r in datos()["reglas"]:
        if r["id"] == rid:
            r["activa"], hay = bool(activa), True
    if hay:
        guardar()
        _despertar.set()
    return hay


def borrar(rid):
    d = datos()
    with _cerrojo:
        d["reglas"] = [r for r in d["reglas"] if r["id"] != rid]
        d["estado"].pop(rid, None)
    guardar()


def usar_celular(si):
    datos()["celular"] = bool(si)
    guardar()


def usar_voz(si):
    """True: además del sonido, una voz dice cada aviso (la página abierta, también en otra pestaña). False: solo el sonido."""
    datos()["voz"] = bool(si)
    guardar()


# ================================================================ con un toque: mercados de un partido y picks del análisis
# lo que ofrece la pantalla al elegir un partido, en este orden (lo demás se pide escribiendo)
MERCADOS = {"f": ("corners", "tarjetas", "goles", "arco", "remates", "atajadas", "faltas", "offsides"),
            "n": ("puntos", "triples", "rebotes", "asistencias", "robos", "tapones", "perdidas", "faltas")}


def foto_partido(dep, evento, vence=20) -> dict:
    """El partido ahora mismo (leer()), sin pedirlo de nuevo a ESPN si se leyó hace menos de `vence` segundos."""
    with _cerrojo:
        hit = _memoria.get(("s", evento))
    if hit and time.time() - hit[0] < vence:
        return hit[1]
    p = leer(dep, evento)
    with _cerrojo:
        _memoria[("s", evento)] = (time.time(), p)
    _fotos[evento] = p
    return p


def mercados(p) -> list:
    """Lo que se puede vigilar en un partido (una lectura de leer()): [{stat, valores: [local, visita]}]. Un valor None = ESPN no lo publica
    en ese partido (o aún no empieza)."""
    return [{"stat": k, "valores": [c["valor"] for c in contadores({"dep": p["dep"], "stat": k, "alcance": "partido", "cada": 1, "eid": "", "rol": ""}, p)]}
            for k in MERCADOS[p["dep"]]]


_RE_PICK = re.compile(r"(▲ Más|▼ Menos) (\d+(?:\.\d+)?)$")


def picks_de_tabla(html, siglas) -> list:
    """Los picks de los recuadros del análisis de fútbol (football_analisis): [{stat, mas, linea, lado}]. lado = 0 (local), 1 (visita) o
    None (el partido). `siglas` = (local, visita) como salen en los recuadros. «Ambos anotan» y los jugadores no se cuentan: no son un número."""
    import html as h
    import football_proximos as fp       # aquí dentro: carga todo el análisis de fútbol
    out = []
    for rot, val in fp._RE_RECUADRO.findall(html or ""):
        rot = rot.lower()
        txt = h.unescape(re.sub(r"<[^>]+>", "", val)).strip()
        m = _RE_PICK.search(txt)
        if "pick" not in rot or "sin pick" in rot or not m:
            continue
        stat = "tarjetas" if "tarjetas" in rot else "corners" if "córners" in rot else "goles" if "total" in rot or "goles de" in rot else None
        eq, de_uno = txt[:m.start()].strip(), "goles de" in rot or "de un equipo" in rot      # goles o tarjetas de un solo equipo
        if not stat or (de_uno and eq not in siglas):
            continue
        out.append({"stat": stat, "mas": m[1].endswith("Más"), "linea": float(m[2]), "lado": siglas.index(eq) if de_uno else None})
    return out


def picks_guardados(p) -> list:
    """Los picks del análisis de Fútbol → Próximos para este partido (de las líneas que guarda la cartelera; no pide nada a internet). [] si
    no hay: la cartelera no lo mostró o no es de fútbol."""
    if p["dep"] != "f":
        return []
    try:
        import football_proximos as fp
        import football_registro as freg
        dia = pd.Timestamp(p["inicio"], unit="s", tz="UTC").tz_convert(ZONA)
        for f in (dia, dia - pd.Timedelta(days=1)):       # la cartelera de anoche puede traer el partido de pasada la medianoche
            d = freg.leer_lineas(f"{f:%Y-%m-%d}").get(p["id"])
            if d:
                rl, rv = ((d.get(x) or {}).get("abbr") or "" for x in ("local", "visita"))
                return picks_de_tabla(fp._tabla_vista(p["id"], d), (rl, rv + " (V)" if rl == rv else rv))
    except Exception:  # noqa: BLE001 - sin picks, la pantalla sigue igual
        log.exception("avisos: no se pudieron leer los picks del partido %s", p.get("id"))
    return []


def _y(xs):
    xs = [str(x) for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " y " + xs[-1]


def describir(r, corto=False) -> str:
    """La regla en una frase: «Cada remate de Arturo Vidal», «Thibaut Courtois llega a 1 y 2 atajadas». `corto`: sin el partido (la lista de
    avisos lo pone encima, una sola vez por partido): «Cada córner del partido», «Pick Más 8.5 córners»."""
    quien = {"jugador": r["nombre"], "equipo": r["nombre"], "partido": r["nombre"] and f"el partido de {r['nombre']}"}.get(r["alcance"], "")
    if r["alcance"] == "cualquiera":
        quien = ("un arquero" if r["rol"] == "arquero" else "un jugador") + (f" de {r['nombre']}" if r["nombre"] else "")
    if r["stat"] in MOMENTOS:
        return f"{MOMENTOS[r['stat']][2]} el partido" + ("" if corto else f" de {r['nombre']}" if r["nombre"] else f" {r['duelo']}")
    _e, sing, plur, prep, *_r = STATS[r["dep"]][r["stat"]]
    sufijo = f" en {r['duelo']}" if r["duelo"] and not corto else ""
    if r.get("pick"):
        return f"Pick {r['pick']['txt']} {plur}" + (f" de {r['nombre']}" if r["alcance"] == "equipo" else "") + sufijo
    if corto and r["alcance"] == "partido":
        quien = "el partido"
    if r.get("cada"):
        que = f"Cada {sing}" if r["cada"] == 1 else f"Cada {r['cada']} {plur}"
        tope = f", hasta llegar a {r['hasta']}" if r.get("hasta") else ""
        if corto and r["alcance"] == "partido":
            return f"{que} del partido{tope}"
        return (f"{que} {prep} {quien}{sufijo}" if quien and r["alcance"] != "partido" else f"{que} en {quien or r['duelo']}") + tope
    quien = quien or r["duelo"]
    return f"{quien[0].upper()}{quien[1:]} llega a {_y(r['marcas'])} {sing if r['marcas'] == [1] else plur}" + (sufijo if r["nombre"] or r["alcance"] == "cualquiera" else "")


# ================================================================ comparar el partido con cada aviso
_fotos: dict = {}                         # partido -> última lectura (la pantalla la usa para mostrar cómo va)
_antes: dict = {}                         # (regla, partido) -> {jugador: valor}, para saber quién lo hizo
_bajas: dict = {}                         # (regla, partido, quién) -> lecturas seguidas con menos goles que los avisados


def interesa(r, p) -> bool:
    return p["id"] == r["evento"] if r["evento"] else p["dep"] == r["dep"] and any(e["id"] in r["eids"] for e in p["equipos"])


def _suma(st, campos):
    vals = [st[c] for c in campos if st.get(c) is not None]
    return int(sum(vals)) if vals else None


def contadores(r, p) -> list:
    """Lo que cuenta la regla en ese partido: [{clave, nombre, eid, pid, valor}]. valor None = ESPN no publica ese dato."""
    nombre = " – ".join(e["nombre"] for e in p["equipos"])
    if r["stat"] in MOMENTOS:
        v = {"inicio": p["estado"] == "in" and p["periodo"] == 1, "descanso": "HALFTIME" in p["fase"], "final": p["estado"] == "post"}[r["stat"]]
        return [{"clave": "p", "nombre": nombre, "eid": r["eid"], "pid": "", "valor": int(v)}]
    _e, _s, _p, _prep, campos, de_equipo = STATS[r["dep"]][r["stat"]]
    if r["alcance"] == "jugador":
        j = p["jug"].get(r["pid"])
        return [{"clave": r["pid"], "nombre": j["nombre"], "eid": j["eid"], "pid": r["pid"], "valor": _suma(j["st"], campos)}] if j else []
    if r["alcance"] == "cualquiera":
        return [{"clave": i, "nombre": j["nombre"], "eid": j["eid"], "pid": i, "valor": _suma(j["st"], campos)} for i, j in p["jug"].items()
                if r["eid"] in ("", j["eid"]) and (r["rol"] != "arquero" or j["pos"] in ("G", "GK") or j["st"].get("saves"))]
    totales = []
    for e in p["equipos"]:
        v = e["st"].get(de_equipo) if de_equipo else None
        totales.append(int(v) if v is not None else _suma({i: _suma(j["st"], campos) for i, j in p["jug"].items() if j["eid"] == e["id"]}, p["jug"]))
    if r["alcance"] == "equipo" or r.get("cada") == 1:      # «cada córner del partido» se cuenta por equipo: así el aviso dice de quién fue
        return [{"clave": e["id"], "nombre": e["nombre"], "eid": e["id"], "pid": "", "valor": v} for e, v in zip(p["equipos"], totales)
                if r["alcance"] == "partido" or e["id"] == r["eid"]]
    return [{"clave": "p", "nombre": nombre, "eid": r["eid"], "pid": "", "valor": None if all(v is None for v in totales) else sum(v or 0 for v in totales)}]


def partido_de(r):
    """El partido de hoy (aún sin terminar) que vigila el aviso, con lo último que se leyó de él si ya empezó; None si no hay."""
    p = next((p for p in _tablero_seguro(r["dep"]) if p["estado"] != "post" and interesa(r, p)), None)
    foto = _fotos.get(p["id"]) if p else None
    return {**p, **foto} if foto and foto["estado"] != "pre" else p


def cuenta(r, p) -> str:
    """Cuánto lleva lo que vigila el aviso en el partido `p` (con lo leído de ESPN): «Van 5 (3–2)», «Lleva 2», «Sin datos de ESPN»; "" si
    aún no hay lectura o es un momento del partido."""
    if r["stat"] in MOMENTOS or "jug" not in p:
        return ""
    cs = [c["valor"] for c in contadores({**r, "cada": 1} if r["alcance"] == "partido" else r, p)]   # del partido: por equipo, «(4–3)»
    vals = [v for v in cs if v is not None]
    if not vals:
        return "Sin datos de ESPN"
    n = sum(vals) if r["alcance"] == "partido" else max(vals)
    txt = (f"Van {n} ({cs[0] or 0}–{cs[1] or 0})" if len(cs) == 2 else f"Van {n}") if r["alcance"] == "partido" else f"Lleva {n}"
    if r.get("hasta"):                    # «cada córner hasta 9»: cuánto falta para dejar de avisar
        txt += f" · ✓ llegó a {r['hasta']}" if n >= r["hasta"] else f" · hasta {r['hasta']}"
    pk = r.get("pick")
    if pk:                                # cómo va la apuesta: «faltan 3», «margen 2», «cumplido», «perdido»
        falta = math.floor(pk["linea"]) + 1 - n
        if pk["mas"]:
            txt += " · ✓ cumplido" if falta <= 0 else f" · {'falta' if falta == 1 else 'faltan'} {falta}"
        else:
            txt += " · ✗ perdido" if falta <= 0 else " · al límite" if falta == 1 else f" · margen de {falta - 1}"
    return txt


def progreso(r, p):
    """(cuántos van, número al que avisa) para dibujar una barra en la lista: la próxima marca, el «hasta» o la línea del pick.
    None si el aviso no tiene un número (cada córner, momentos del partido) o todavía no hay lectura."""
    if r["stat"] in MOMENTOS or "jug" not in p:
        return None
    vals = [c["valor"] for c in contadores({**r, "cada": 1} if r["alcance"] == "partido" else r, p) if c["valor"] is not None]
    if not vals:
        return None
    n = sum(vals) if r["alcance"] == "partido" else max(vals)
    if r.get("pick"):
        meta = math.floor(r["pick"]["linea"]) + 1
    elif r.get("hasta"):
        meta = r["hasta"]
    elif r.get("marcas"):
        meta = next((m for m in sorted(r["marcas"]) if m > n), max(r["marcas"]))
    else:
        return None
    return n, meta


def como_va(r) -> tuple:
    """(estado, texto) del aviso ahora mismo: vivo, hoy, espera, pausa o fin."""
    if r.get("terminado"):
        return "fin", "Partido terminado"
    if not r["activa"]:
        return "pausa", "En pausa"
    p = partido_de(r)
    if not p:                             # un aviso de un partido concreto (evento) no espera otro: ese partido ya terminó
        return "espera", "Hoy no juega" if r["eids"] and not r.get("evento") else "Partido terminado"
    if p["estado"] == "pre":
        return "hoy", f"{hora(p['inicio'])} · " + " – ".join(e["nombre"] for e in p["equipos"])
    van = cuenta(r, p)
    return "vivo", " · ".join(x for x in (p["minuto"], _marcador(p), van[:1].lower() + van[1:]) if x)


def _toca(r, antes, ahora):
    if r.get("cada"):
        return ahora // r["cada"] > antes // r["cada"]
    return any(antes < m <= ahora for m in r.get("marcas") or [1])


def evaluar(r, p, visto) -> list:
    """Avisos nuevos de una regla en un partido. `visto` = {quién: último valor avisado} y se modifica."""
    campos = () if r["stat"] in MOMENTOS else STATS[r["dep"]][r["stat"]][4]
    ahora_j = {i: _suma(j["st"], campos) or 0 for i, j in p["jug"].items()} if campos else {}
    antes_j = _antes.get((r["id"], p["id"]))
    _antes[(r["id"], p["id"])] = ahora_j
    subieron = [i for i, v in ahora_j.items() if v > (antes_j or {}).get(i, 0)]
    out, cs, tocan = [], contadores(r, p), []
    # «cada córner del partido»: se cuenta por equipo (para saber de quién fue), pero el aviso es del partido: uno por lectura, con el total
    general = r["alcance"] == "partido" and r.get("cada") == 1 and len(cs) == 2
    total = sum(c["valor"] or 0 for c in cs) if general or r.get("hasta") else None
    if r.get("hasta") and sum(visto.get(c["clave"], 0) for c in cs) >= r["hasta"]:
        return []                         # «cada córner hasta 9»: con el total ya avisado en 9, no avisa más
    for c in cs:
        v, antes, llave = c["valor"], visto.get(c["clave"], 0), (r["id"], p["id"], c["clave"])
        if v is None:
            continue
        if v < antes:                     # solo los goles se anulan de verdad; y se espera a verlo en dos lecturas seguidas
            _bajas[llave] = _bajas.get(llave, 0) + 1
            if r["stat"] == "goles" and _bajas[llave] >= 2:
                visto[c["clave"]] = v
                out.append(_aviso(r, p, c, v, anulado=True))
            continue
        _bajas.pop(llave, None)
        if _toca(r, antes, v):
            visto[c["clave"]] = v
            autores = [i for i in subieron if p["jug"][i]["eid"] == c["eid"]]
            tocan.append((c, antes, autores[0] if not c["pid"] and len(autores) == 1 else ""))
    if general and tocan:                 # aunque hayan sumado los dos equipos en la misma lectura, sale un solo aviso
        sube = sum(c["valor"] - antes for c, antes, _a in tocan)
        c, antes, autor = tocan[-1]
        return out + [_aviso(r, p, c, antes, autor=autor if len(tocan) == 1 else "", total=total, general=(sube, cs))]
    return out + [_aviso(r, p, c, antes, autor=autor, total=total) for c, antes, autor in tocan]


def estado_hasta(r, total) -> str:
    """«🏁 Llegó a 9 córners: no te aviso más» cuando un aviso «cada … hasta N» llega a su número; "" si no."""
    if not r.get("hasta") or total is None or total < r["hasta"]:
        return ""
    _e, sing, plur, *_r = STATS[r["dep"]][r["stat"]]
    return f"🏁 Llegó a {r['hasta']} {sing if r['hasta'] == 1 else plur}: no te aviso más"


def estado_pick(r, n) -> str:
    """Cómo va el pick del análisis que vigila la regla, con `n` en el marcador: «⏳ Pick Más 8.5 córners: falta 1», «✓ …: cumplido»,
    «⚠️ Pick Menos 4.5 tarjetas: al límite», «✗ …: perdido». "" si la regla no es de un pick o `n` no dice nada de él."""
    pk = r.get("pick")
    if not pk:
        return ""
    que = f"Pick {pk['txt']} {STATS[r['dep']][r['stat']][2]}"
    if n > pk["linea"]:
        return f"✓ {que}: cumplido" if pk["mas"] else f"✗ {que}: perdido"
    if n == math.floor(pk["linea"]):
        return f"⏳ {que}: falta 1" if pk["mas"] else f"⚠️ {que}: al límite"
    return ""


def regla_pick(pk, partido) -> tuple:
    """(regla, "") que vigila un pick de picks_guardados() en ese partido: avisa a falta de 1 y al pasar la línea (ganado si es «Más»,
    perdido si es «Menos»). (None, motivo) si no se puede."""
    n = math.floor(pk["linea"])
    parte = {"stat": pk["stat"], "marcas": [x for x in (n, n + 1) if x > 0]}
    cand = None
    if pk["lado"] is not None:
        e = partido["equipos"][pk["lado"]]
        cand = {"tipo": "equipo", "id": e["id"], "nombre": e["nombre"], "dep": partido["dep"], "eid": e["id"], "eids": [e["id"]], "equipo": "", "foto": e["logo"]}
    txt = f"{'Más' if pk['mas'] else 'Menos'} {pk['linea']:g}"
    r, motivo = armar(f"Pick {txt}", parte, cand, partido, "" if cand else "partido")
    if r:
        r["pick"] = {"mas": pk["mas"], "linea": pk["linea"], "txt": txt}
    return r, motivo


def _marcador(p):
    a, b = p["equipos"]
    if a["marcador"] is None or b["marcador"] is None:
        return f"{a['nombre']} – {b['nombre']}"
    return f"{a['nombre']} {a['marcador']:.0f}-{b['marcador']:.0f} {b['nombre']}"


def _corta(t, n):
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def _aviso(r, p, c, antes, autor="", anulado=False, total=None, general=None) -> dict:
    """El aviso listo para el celular (titulo, texto) y para la página (el resto lo dibuja movimiento.py). `general` = (cuántos subieron,
    contadores por equipo) en «cada córner del partido»: el aviso es del partido, con el total, y no de un equipo."""
    n, pid = c["valor"], c["pid"] or autor
    j = p["jug"].get(pid)
    nombre = j["nombre"] if j else c["nombre"]
    sub = []                              # cuántos van, si el titular no lo dice ya
    quien, grande, pie = "", "", []       # cómo se reparte la frase en la tarjeta de la página: «Curry» / «15 puntos»
    decir = ""
    if r["stat"] in MOMENTOS:
        emoji, frase = MOMENTOS[r["stat"]][0], MOMENTOS[r["stat"]][1] if r["stat"] == "descanso" else f"{MOMENTOS[r['stat']][1]} el partido"
    else:
        emoji, sing, plur, prep, *_r = STATS[r["dep"]][r["stat"]]
        if r["stat"] == "tarjetas" and j and j["st"].get("redCards"):
            emoji = "🟥"
        van = f"{n} {sing if n == 1 else plur}"
        if anulado:
            emoji, frase = "❌", f"Gol anulado: {c['nombre']} queda con {n}"
            quien, grande, pie = c["nombre"], "Gol anulado", [f"Queda con {n}"]
        elif general:                     # «Córner · van 7 en el partido» / «RAC 3 – 4 DEP · córner para Deportivo»
            sube, cs = general
            n, uno = total, sing[0].upper() + sing[1:]
            en_total = f"{total} {sing if total == 1 else plur}"
            frase = f"{uno} · van {total} en el partido" if sube == 1 else f"Van {en_total} en el partido"
            quien, grande = "En el partido", f"Van {en_total}"
            ab = [x["abrev"] or x["nombre"][:3].upper() for x in p["equipos"]]
            sub = [f"{ab[0]} {cs[0]['valor'] or 0} – {cs[1]['valor'] or 0} {ab[1]}" + (f" · {sing} {prep} {nombre}" if sube == 1 else "")]
            decir = f"{uno}. Van {total} en el partido" if sube == 1 else f"Van {en_total} en el partido"
        elif r.get("cada") == 1 and n - antes == 1:
            frase = f"{sing[0].upper()}{sing[1:]} {prep} {nombre}"
            sub = [f"{van} del equipo" if autor else f"Lleva {n}"]
            quien, grande = nombre, sing[0].upper() + sing[1:]
        else:
            frase = f"Van {van}" if c["clave"] == "p" else f"{c['nombre']} lleva {van}"
            quien, grande = ("", frase) if c["clave"] == "p" else (c["nombre"], van)
    # la voz: solo quién y cuántos lleva («VJ Edgecombe, 15 puntos»), con el nombre completo; sin equipos, marcador ni minuto
    decir = decir or (frase if r["stat"] in MOMENTOS else f"Gol anulado. {c['nombre']}, {van}" if anulado else f"Van {van}" if c["clave"] == "p" else f"{c['nombre']}, {van}")
    nota = "" if anulado or r["stat"] in MOMENTOS else estado_pick(r, n) or estado_hasta(r, total)
    if nota:                              # un pick del análisis (cómo va la apuesta) o el fin de «hasta N»: en la tarjeta, el celular y la voz
        sub, pie = [nota] + sub, [nota] + pie if pie else []
        decir += ". " + nota.split(" ", 1)[1]
    breves = [(nombre, j["corto"] if j else "")] + [(x["nombre"], x["abrev"]) for x in p["equipos"]]
    for largo, breve in breves:           # en el celular el título se corta: «B. Cortés lleva 2 atajadas» cabe entero
        if len(frase) > 42 and breve:
            frase = frase.replace(largo, breve)
    minuto = p["minuto"] if p["estado"] == "in" else "final"
    texto = _corta(" · ".join(sub + [_marcador(p)] + ([minuto] if minuto else [])), 110)
    e = None if general else next((x for x in p["equipos"] if x["id"] == (j["eid"] if j else c["eid"])), None)
    escudo = lambda x: {"abrev": x["abrev"] or x["nombre"][:3].upper(), "nombre": x["nombre"], "url": x["logo"], "color": x.get("color") or "",  # noqa: E731
                        "fav": bool(e) and x["id"] == e["id"], "p": None if x["marcador"] is None else int(x["marcador"])}
    foto = "" if general else _foto("n", pid, "") if j and p["dep"] == "n" else (e or p["equipos"][0])["logo"]
    a = {"id": f"av:{r['id']}:{p['id']}:{'p' if general else c['clave']}:{n}{'x' if anulado else ''}", "ts": time.time(), "tipo": "aviso", "emoji": emoji,
         "titulo": _corta(f"{emoji} {frase}", 45), "texto": texto, "v": 2, "kicker": quien, "titulo2": grande or frase,
         "equipos": [escudo(x) for x in p["equipos"]], "reloj": minuto, "lineas": pie or sub, "icono": foto, "sonido": "gol" if r["stat"] == "goles" and not anulado else "aviso", "cuerpo": texto,
         "decir": decir,
         "regla": r["id"], "regla_txt": describir(r)}      # movimiento.py: «Desactivar este aviso» en la tarjeta (alertas.py lo recibe)
    if general:
        a["general"] = True               # movimiento.py: la tarjeta lleva el emoji, no el escudo de un equipo
    if j and p["dep"] == "n" and not general:
        a["jugador"] = {"nombre": nombre, "foto": foto, "equipo": escudo(e) if e else None}
    return a


# ================================================================ voz
_PICTOS = re.compile("[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")


def _queda(m) -> str:
    """«cuarto, 5:32» -> «cuarto, quedan 5 minutos»; «cuarto, 0:41» -> «cuarto, quedan 41 segundos»."""
    n, unidad = (int(m[2]), "minuto") if int(m[2]) else (int(m[3]), "segundo")
    return f"{m[1]}, queda 1 {unidad}" if n == 1 else f"{m[1]}, quedan {n} {unidad}s"


def _para_decir(t) -> str:
    """El texto como lo leería una persona: sin emojis, «→» = «a», «-3.5» = «menos 3,5», «67'» = «minuto 67», «pts» = «puntos»."""
    t = str(t).replace("→", " a ").replace("@", " contra ").replace("–", ", ").replace("—", ", ").replace("·", ",")
    for orden, palabra in (("1.er", "primer"), ("2.º", "segundo"), ("3.er", "tercer"), ("4.º", "cuarto"), ("2.ª", "segunda"), ("3.ª", "tercera")):
        t = t.replace(orden, palabra)
    t = re.sub(r"(cuarto|prórroga), (\d+):(\d\d)\b", _queda, t)      # el reloj de la NBA: «5:32» sonaría como una hora
    t = re.sub(r"\b(\d+)'\s*\+\s*(\d+)'", r"minuto \1 más \2", t)
    t = re.sub(r"\b(\d+)'", r"minuto \1", t)
    t = re.sub(r"(?<![\w,.])-(?=\d)", "menos ", t)
    t = re.sub(r"(?<![\w,.])\+(?=\d)", "más ", t)
    t = re.sub(r"(\d)\.(\d)", r"\1,\2", t)
    for corto, largo in (("pts", "puntos"), ("pt", "punto"), ("min", "minutos"), ("vs", "contra")):
        t = re.sub(rf"\b{corto}\b", largo, t)
    t = re.sub(r"\s+([,.])", r"\1", re.sub(r"\s{2,}", " ", _PICTOS.sub("", t))).strip()
    return re.sub(r"(^|[.!?] )([a-záéíóúñ])", lambda m: m.group(1) + m.group(2).upper(), t)


def texto_voz(a) -> str:
    """Lo que dice la voz de un aviso: qué pasó, sin equipos ni marcador. Sirve para los de avisos.py, alertas.py y reglas.py."""
    if a.get("decir"):
        partes = [a["decir"]]
    else:
        nombre = (a.get("jugador") or {}).get("nombre") or ""
        grande = a.get("titulo2") or a.get("titulo") or ""
        lineas = [str(x) for x in a.get("lineas") or []]
        partes = [a["kicker"]] if a.get("kicker") and a["kicker"] not in (grande, nombre) else []
        if nombre and nombre not in grande and not any(nombre in x for x in lineas[:1]):
            grande = f"{nombre}: {grande}"
        partes.append(grande)
        if a.get("movs"):
            partes += [m.get("texto", "") for m in a["movs"]]
        elif lineas and not lineas[0].startswith("Lo ves porque") and not lineas[0].startswith("Marcador"):
            partes.append(lineas[0])
    texto =". ".join(x.strip().rstrip(".") for x in partes if x and str(x).strip())
    return _para_decir(texto + ".")[:260] if texto else ""


def con_voz(lista) -> list:
    """Si elegiste la voz, cada aviso de 🔔 Avisos lleva lo que hay que decir (movimiento.py lo lee después del sonido). Los demás
    (lesiones, líneas, reglas de la NBA…) y todos si no elegiste la voz quedan igual: solo suenan."""
    if not datos().get("voz"):
        return list(lista)
    return [{**a, "voz": texto_voz(a)} if a.get("tipo") == "aviso" else a for a in lista]


# ================================================================ celular (ntfy)
_cola: list = []
envio = {"error": ""}


def _publicar(titulo, texto, icono=""):
    """Manda una notificación a tu canal de ntfy. Prioridad alta: suena aunque el teléfono esté en reposo."""
    cuerpo = {"topic": datos()["canal"], "title": titulo, "message": texto, "priority": 4}
    if icono:
        cuerpo["icon"] = icono
    r = requests.post(NTFY, json=cuerpo, timeout=10)
    if r.status_code in (403, 429):       # límite de ntfy: no se insiste
        _pausa["ntfy"] = time.time() + PAUSA_NTFY
    r.raise_for_status()


def _enviar_cola():
    """Envía lo pendiente; si falla la red se reintenta en la próxima vuelta, durante 10 minutos como mucho."""
    if not datos()["celular"] or time.time() < _pausa["ntfy"]:
        _cola.clear()
        return
    _cola[:] = [a for a in _cola if time.time() - a["ts"] < 600]
    lote = [(a["titulo"], a["texto"], a["icono"]) for a in _cola]
    if len(lote) > 4:                     # muchos a la vez: uno solo que los resume
        lote = [(f"🔔 {len(lote)} avisos", "\n".join(f"{t} · {x}" for t, x, _i in lote)[:3000], "")]
    try:
        for x in lote:
            _publicar(*x)
        if lote:
            envio["error"] = ""
        _cola.clear()
    except requests.HTTPError as e:
        envio["error"] = f"ntfy rechazó el envío (código {e.response.status_code})"
        _cola.clear()
    except requests.RequestException as e:
        envio["error"] = f"no se pudo conectar con ntfy ({type(e).__name__})"


def probar_celular() -> str:
    """Manda un aviso de prueba. '' si ntfy lo aceptó; si no, el motivo."""
    try:
        _publicar("🔔 Avisos activados", "Así te llegarán los avisos de ScoreLine.")
        envio["error"] = ""
    except requests.HTTPError as e:
        envio["error"] = f"ntfy rechazó el envío (código {e.response.status_code})"
    except requests.RequestException as e:
        envio["error"] = f"no se pudo conectar con ntfy ({type(e).__name__})"
    return envio["error"]


# ================================================================ el vigilante
_NOMBRE = "vigilante-avisos"
_despertar = threading.Event()
_seguidos: dict = {}                      # partidos en juego que se están leyendo: id -> deporte
_arranque = threading.Lock()


def difundir(ultimos):
    """Deja los avisos recientes en un archivo que la página lee cada 2 s: no espera a que Streamlit la vuelva a ejecutar."""
    try:
        CANAL.mkdir(parents=True, exist_ok=True)
        (CANAL / "avisos.json").write_text(json.dumps(con_voz([a for a in ultimos if time.time() - a["ts"] < 120])), encoding="utf-8")
    except OSError:
        log.exception("avisos: no se pudo escribir el canal de la página")       # la página los recibe igual, unos segundos después


def vuelta() -> float:
    """Una revisión completa. Devuelve cuántos segundos esperar hasta la siguiente."""
    d = datos()
    if _datos is None:                    # en la nube, GitHub aún no dijo qué había guardado
        return 30
    reglas = [r for r in d["reglas"] if r["activa"]]
    ahora = time.time()
    if not reglas or ahora < _pausa["espn"]:
        _seguidos.clear()
        if _cola:
            _enviar_cola()
        return CADA_TABLERO
    proximo = ahora + CADA_TABLERO
    cerrados = set()
    for dep in sorted({r["dep"] for r in reglas}):
        for p in _tablero_seguro(dep):
            if p["id"] in _seguidos or not any(interesa(r, p) for r in reglas):
                continue
            if p["estado"] == "post":     # terminó sin que se estuviera mirando (el servidor dormía): sus avisos se cierran sin avisar tarde
                cerrados.add(p["id"])
                continue
            if p["estado"] == "in" or (p["estado"] == "pre" and ahora - 3 * 3600 < p["inicio"] <= ahora):      # la lista puede ir 2 min atrasada
                _seguidos[p["id"]] = dep
            elif p["estado"] == "pre" and p["inicio"] > ahora:
                proximo = min(proximo, p["inicio"])
    nuevos, sin_empezar = [], 0
    for ev, dep in list(_seguidos.items()):
        try:
            p = leer(dep, ev)
        except Exception as e:  # noqa: BLE001
            log.warning("avisos: no se pudo leer el partido %s: %s", ev, e)
            if time.time() < _pausa["espn"]:
                break
            continue
        _fotos[ev] = p
        if p["estado"] == "pre":          # se retrasa: se vuelve a mirar cuando toque la lista
            _seguidos.pop(ev)
            sin_empezar += 1
            continue
        salen = []
        for r in reglas:
            if interesa(r, p):
                guardado = d["estado"].get(r["id"], {}).get(ev, {"v": {}})
                avisos = evaluar(r, p, guardado["v"])
                if avisos:
                    d["estado"].setdefault(r["id"], {})[ev] = {"t": int(ahora), "v": guardado["v"]}
                    salen += avisos
        if salen:                         # a la página van ya, sin esperar a leer los demás partidos
            with _cerrojo:
                d["ultimos"] = (sorted(salen, key=lambda a: -a["ts"]) + d["ultimos"])[:30]
            difundir(d["ultimos"])
            nuevos += salen
        if p["estado"] == "post":
            _seguidos.pop(ev)
            cerrados.add(ev)
        time.sleep(0.3)
    fin = [r for r in reglas if r["evento"] and (r["evento"] in cerrados or ahora - r["hora"] > 86400)]
    if nuevos or fin:
        with _cerrojo:
            for r in fin:                 # un aviso para un solo partido ya cumplió su función
                r.update(activa=False, terminado=True)
            for rid in list(d["estado"]):
                d["estado"][rid] = {ev: x for ev, x in d["estado"][rid].items() if ahora - x["t"] < 3 * 86400}
        guardar()
        _cola.extend(nuevos)
    if _cola:
        _enviar_cola()
    if _seguidos:
        return max(CADA_VIVO, 2 * len(_seguidos))
    return 60 if sin_empezar else max(5, min(CADA_TABLERO, proximo - time.time()))


_cierre = {"t": 0.0}                      # cuándo toca volver a mirar si terminó el día


def cerrar_dia():
    """Cuando termina el último partido de fútbol del día, manda al celular las líneas que mejor van. Una sola vez por día."""
    d = datos()
    if _datos is None or not d["celular"] or time.time() < max(_cierre["t"], _pausa["espn"]):
        return
    _cierre["t"] = time.time() + CADA_CIERRE
    import football_proximos              # aquí dentro: carga todo el análisis de fútbol
    hoy = pd.Timestamp.now(tz=ZONA)
    for f in (hoy - pd.Timedelta(days=1), hoy):       # los partidos de la noche terminan pasada la medianoche
        dia = f"{f:%Y-%m-%d}"
        texto = football_proximos.resumen_celular(dia) if dia > d.get("resumen", "") else None
        if texto is None:
            continue
        with _cerrojo:
            d["resumen"] = dia
        guardar()
        if texto:
            _cola.append({"ts": time.time(), "titulo": f"⚽ Líneas del {football_proximos._fecha_larga(f).lower()}", "texto": texto, "icono": ""})


def _trabajar(parar):
    while not parar.is_set():
        try:
            cerrar_dia()
            espera = vuelta()
        except Exception as e:  # noqa: BLE001 - un fallo de red no detiene la vigilancia
            log.warning("avisos: %s: %s", type(e).__name__, e)
            espera = 60
        _despertar.wait(espera)
        _despertar.clear()


def vigilar():
    """Arranca el vigilante si no está en marcha (alertas.py lo llama en cada pantalla; es inmediato)."""
    with _arranque:
        for h in threading.enumerate():
            if h.name == _NOMBRE:
                if getattr(h, "modulo", None) is _arranque:
                    return
                h.parar.set()             # es de una versión anterior del código: se detiene
        parar = threading.Event()
        h = threading.Thread(target=_trabajar, args=(parar,), daemon=True, name=_NOMBRE)
        h.parar, h.modulo = parar, _arranque
        h.start()


def desde(ts) -> list:
    """Avisos posteriores a `ts`, del más antiguo al más nuevo (para mostrarlos en la página)."""
    return sorted((a for a in datos()["ultimos"] if a["ts"] > ts), key=lambda a: a["ts"])


def hora(ts) -> str:
    t = pd.Timestamp(ts, unit="s", tz="UTC").tz_convert(ZONA)
    return t.strftime("%H:%M") if t.date() == pd.Timestamp.now(tz=ZONA).date() else t.strftime("%d/%m %H:%M")
