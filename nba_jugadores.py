"""Estadísticas por jugador de la NBA: resumen, comparación y partidos de lo más reciente a lo más antiguo.

Reutiliza la descarga de datos de nba_h2h_jugadores (lista de jugadores y registro de partidos de ESPN).

Cómo usarlo desde otro archivo:
    import nba_jugadores
    nba_jugadores.render()
"""
import html
import json
import os
import re
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import numpy as np
import streamlit as st

import ficha_linea
import graficos
import nba_h2h_jugadores as h

COLORES = ["#6366f1", "#ea580c", "#0d9488", "#db2777"]   # un color por jugador (máximo 4)
VENTANA_PRINCIPAL = 10   # partidos que promedia la pantalla principal
VENTANAS = [5, 10, 15, 20, 25, 0]                         # 0 = todos los partidos

# (columna, etiqueta corta, ¿más alto es mejor?)
GRANDES = [("PTS", "PTS", True), ("REB", "REB", True), ("AST", "AST", True)]
PEQUENAS = [("STL", "ROB", True), ("BLK", "TAP", True), ("3PM", "3P", True), ("TO", "PER", False),
            ("MIN", "MIN", True), ("FG%", "FG%", True), ("3P%", "3P%", True), ("FT%", "FT%", True)]
NOMBRES = {"PTS": "Puntos", "REB": "Rebotes", "AST": "Asistencias", "STL": "Robos", "BLK": "Tapones",
           "3PM": "Triples", "TO": "Pérdidas", "MIN": "Minutos", "FG%": "% tiros de campo",
           "3P%": "% triples", "FT%": "% tiros libres", "REB+AST": "Rebotes + asistencias",
           "PTS+REB": "Puntos + rebotes",
           "PTS+AST": "Puntos + asistencias",
           "P+R+A": "Puntos + rebotes + asistencias", "DD": "Doble-doble"}

# ---------------------------------------------------------------------------
# Cálculos
# ---------------------------------------------------------------------------
def _hechos(texto):
    """'10-20' -> (10, 20). Si no se puede leer, (0, 0)."""
    try:
        hechos, intentos = str(texto).split("-")
        return int(hechos), int(intentos)
    except (ValueError, TypeError):
        return 0, 0


def _porcentaje(juegos, clave):
    """Porcentaje de tiro sumando todos los tiros (más justo que promediar porcentajes)."""
    hechos = intentos = 0
    for g in juegos:
        a, b = _hechos(g.get(clave))
        hechos += a
        intentos += b
    return round(100 * hechos / intentos, 1) if intentos else None


def promedios(juegos):
    """Promedios por partido de una lista de partidos."""
    p = {col: h._promedio([g[col] for g in juegos]) for _, col, _ in h.ESTADISTICAS}
    p["FG%"] = _porcentaje(juegos, "FG")
    p["3P%"] = _porcentaje(juegos, "3PT")
    p["FT%"] = _porcentaje(juegos, "FT")
    return p


def lideres(lista_promedios):
    """Para cada estadística, índice del jugador que lidera (None si hay empate o un solo jugador)."""
    res = {}
    if len(lista_promedios) < 2:
        return res
    for col, _, mas_es_mejor in GRANDES + PEQUENAS:
        valores = [p.get(col) for p in lista_promedios]
        validos = [v for v in valores if v is not None]
        if len(validos) < 2:
            continue
        mejor = max(validos) if mas_es_mejor else min(validos)
        if validos.count(mejor) == 1:
            res[col] = valores.index(mejor)
    return res


def _claves():
    """Estadísticas que se pueden elegir: las de la fuente de datos más la combinada Rebotes + asistencias."""
    return [c for _, c, _ in h.ESTADISTICAS] + ["REB+AST", "PTS+REB", "PTS+AST", "P+R+A"]


_CATS_DD = ("PTS", "REB", "AST", "STL", "BLK")   # categorías que cuentan para doble-doble / triple-doble


def _doble_doble(g):
    """1 si el jugador hizo doble-doble en ese partido (10 o más en al menos dos de PTS, REB, AST, ROB, TAP), 0 si no.
    None si el partido no trae ninguna de esas estadísticas."""
    vals = [g.get(c) for c in _CATS_DD]
    if all(v is None for v in vals):
        return None
    return int(sum(1 for v in vals if v is not None and v >= 10) >= 2)


def _con_combinadas(juegos):
    """Copia de los partidos con la estadística combinada REB+AST (rebotes + asistencias del mismo partido)."""
    res = []
    for g in juegos:
        pts, reb, ast = g.get("PTS"), g.get("REB"), g.get("AST")
        total = None if reb is None and ast is None else (reb or 0) + (ast or 0)
        pra = None if pts is None and reb is None and ast is None else (pts or 0) + (reb or 0) + (ast or 0)
        pr = None if pts is None and reb is None else (pts or 0) + (reb or 0)
        pa = None if pts is None and ast is None else (pts or 0) + (ast or 0)
        res.append({**g, "REB+AST": total, "PTS+REB": pr, "PTS+AST": pa, "P+R+A": pra, "DD": _doble_doble(g)})
    return res


def _historial_ordenado(pid, temporadas, playoffs):
    """Partidos del más reciente al más antiguo (con la estadística combinada REB+AST incluida)."""
    ordenados = sorted(h._historial(pid, temporadas, playoffs), key=lambda g: g["fecha"], reverse=True)
    return _con_combinadas(ordenados)


def _solo_contra(historiales, rival):
    """Deja en cada historial solo los partidos jugados contra el equipo `rival` (sigla, p. ej. "TOR"). Sin rival, no cambia nada."""
    if not rival:
        return historiales
    return [[g for g in hist if str(g.get("rival", "")).upper() == rival.upper()] for hist in historiales]


def _solo_mismo_partido(historiales):
    """Deja en cada historial solo los partidos en que TODOS los jugadores elegidos jugaron el mismo partido (compañeros o rivales).

    Sirve para comparar quién rinde más dentro del mismo partido. Mantiene el orden del más reciente al más antiguo."""
    if len(historiales) < 2:
        return historiales
    comunes = set.intersection(*[{g["event"] for g in hist} for hist in historiales])
    return [[g for g in hist if g["event"] in comunes] for hist in historiales]


def _solo_companeros(historiales):
    """Deja en cada historial solo los partidos en que TODOS los jugadores elegidos jugaron y del mismo lado (compañeros).

    Dos jugadores del mismo partido son compañeros si tienen el mismo rival (así también se descartan los partidos en que
    uno ya había sido traspasado). Mantiene el orden del más reciente al más antiguo."""
    if len(historiales) < 2:
        return historiales
    por_evento = [{g["event"]: g for g in hist} for hist in historiales]
    comunes = set(por_evento[0])
    for d in por_evento[1:]:
        comunes &= set(d)
    comunes = {e for e in comunes if len({d[e]["rival_id"] for d in por_evento}) == 1}
    return [[g for g in hist if g["event"] in comunes] for hist in historiales]


def _solo_rivales(historiales):
    """Deja en cada historial solo los partidos en que TODOS los jugadores elegidos jugaron y NO todos del mismo lado.

    Con 2 jugadores son los partidos en que se enfrentaron (equipos distintos). Con 3 o 4, los partidos en que hubo
    al menos un jugador en cada bando. Mantiene el orden del más reciente al más antiguo."""
    if len(historiales) < 2:
        return historiales
    por_evento = [{g["event"]: g for g in hist} for hist in historiales]
    comunes = set(por_evento[0])
    for d in por_evento[1:]:
        comunes &= set(d)
    comunes = {e for e in comunes if len({d[e]["rival_id"] for d in por_evento}) > 1}
    return [[g for g in hist if g["event"] in comunes] for hist in historiales]


# ---------------------------------------------------------------------------
# Equipos y partidos
# ---------------------------------------------------------------------------
def _fmt(valor, clave):
    texto = h._fmt(valor)
    return texto + "%" if (valor is not None and clave.endswith("%")) else texto


EQUIPOS_NBA = {
    "ATL": "Atlanta Hawks", "BOS": "Boston Celtics", "BKN": "Brooklyn Nets", "CHA": "Charlotte Hornets",
    "CHI": "Chicago Bulls", "CLE": "Cleveland Cavaliers", "DAL": "Dallas Mavericks", "DEN": "Denver Nuggets",
    "DET": "Detroit Pistons", "GS": "Golden State Warriors", "HOU": "Houston Rockets", "IND": "Indiana Pacers",
    "LAC": "LA Clippers", "LAL": "Los Angeles Lakers", "MEM": "Memphis Grizzlies", "MIA": "Miami Heat",
    "MIL": "Milwaukee Bucks", "MIN": "Minnesota Timberwolves", "NO": "New Orleans Pelicans", "NY": "New York Knicks",
    "OKC": "Oklahoma City Thunder", "ORL": "Orlando Magic", "PHI": "Philadelphia 76ers", "PHX": "Phoenix Suns",
    "POR": "Portland Trail Blazers", "SAC": "Sacramento Kings", "SA": "San Antonio Spurs", "TOR": "Toronto Raptors",
    "UTAH": "Utah Jazz", "WSH": "Washington Wizards",
}

def _marcador(g):
    """(puntos del equipo del jugador, puntos del rival) a partir del texto del marcador y de si ganó su equipo."""
    nums = re.findall(r"\d+", str(g.get("marcador", "")))
    if len(nums) < 2:
        return None, None
    a, b = int(nums[0]), int(nums[1])
    return (max(a, b), min(a, b)) if g.get("gano_equipo") else (min(a, b), max(a, b))


def _descanso_por_partido(hist):
    """{clave del partido: días de descanso antes de él} sobre el historial COMPLETO (más reciente primero).

    0 = back-to-back (jugó el día anterior). Se calcula con todo el historial, no con el recortado por rival o ventana,
    para que el partido previo sea siempre el real. Sin partido previo cargado, o con más de 10 días de pausa
    (inicio de temporada), no hay dato y el partido no se incluye."""
    res = {}
    for i, g in enumerate(hist[:-1]):
        a, b = _fecha_iso(g.get("fecha")), _fecha_iso(hist[i + 1].get("fecha"))
        if not a or not b:
            continue
        descanso = (a - b).days - 1
        if 0 <= descanso <= 10:
            res[g.get("event") or g.get("fecha")] = descanso
    return res


_MARGEN_PALIZA = 15      # igual que en nba_hoy: decidido por 15 puntos o más


def _detalle_partido(g, descansos=None, equipo=None):
    """Lo que muestra el tooltip de cada barra: fecha, rival, resultado, minutos, fase, días de descanso y triples intentados."""
    mios, rival = _marcador(g)
    triples = _leer_tiros(g.get("3PT"))
    gano = g.get("gano_equipo")
    resultado, paliza = "", None
    if mios is not None:
        dif = abs(mios - rival)
        resultado = f"{'Victoria' if gano else 'Derrota'} {mios}–{rival} · por {dif} pts"
        sig_rival = str(g.get("rival") or "")
        ganador, perdedor = (equipo, sig_rival) if gano else (sig_rival, equipo)
        es = dif >= _MARGEN_PALIZA
        paliza = {"es": es, "dif": dif, "ganador": ganador or "", "perdedor": perdedor or "",
                  "logo_ganador": _url_escudo_nba(ganador) if es else "", "logo_perdedor": _url_escudo_nba(perdedor) if es else ""}
    elif gano is not None:
        resultado = "Victoria" if gano else "Derrota"
    sigla = g.get("rival", "")
    return {"fecha": g.get("fecha"), "rival": g.get("rival_nombre") or EQUIPOS_NBA.get(sigla, sigla), "sede": g.get("sede"),
            "resultado": resultado, "paliza": paliza, "gano": None if gano is None else bool(gano), "minutos": g.get("MIN"), "fase": g.get("fase"),
            "descanso": (descansos or {}).get(g.get("event") or g.get("fecha")),
            "anotacion": _anotacion(g),
            "intentos": {"3PM": triples[1]} if triples and triples[0] <= triples[1] else {},
            "stats": {c: g.get(c) for c in _CATS_DD}}


def nota_companeros(metidos, tiros):
    """Debajo de sus asistencias: los tiros de sus compañeros con él en cancha. ESPN no publica los pases que acaban en un tiro
    fallado (las «asistencias potenciales» de la NBA): esto es lo más cercano que sí está en sus datos."""
    return f"Con él en cancha, sus compañeros tiraron {tiros} {'vez' if tiros == 1 else 'veces'} y metieron {metidos}"


_POSICIONES = {"PG": "Base", "SG": "Escolta", "SF": "Alero", "PF": "Ala-pívot", "C": "Pívot",
               "G": "Guardia", "F": "Alero", "GF": "Escolta-alero", "FC": "Ala-pívot"}


@st.cache_data(ttl=3600, show_spinner=False)
def _biometria():
    """{id: (posición en español, altura en cm)} de la misma lista de jugadores que usa la vista; {} si no se pudo leer."""
    try:
        return {str(j["id"]): (_POSICIONES.get(str(j.get("pos") or "").upper().replace("-", ""), j.get("pos") or ""), j.get("cm"))
                for j in h._jugadores()}
    except Exception:  # noqa: BLE001
        return {}


def _bio_texto(pid, separador=" · "):
    """«Alero · 2.03 m» (o solo una de las dos partes, o «» si no hay datos)."""
    pos, cm = _biometria().get(str(pid), ("", None))
    return separador.join(x for x in (pos, f"{cm / 100:.2f} m" if cm else "") if x)


# --- Minutos por cuarto -----------------------------------------------------------------------------------------
# ESPN no da los minutos por cuarto, pero sí los cambios de cada partido (quién entra y quién sale, con cuarto y reloj).
# Con los titulares y esos cambios se reconstruye cuánto estuvo en cancha cada cuarto. Si lo reconstruido no suma los
# minutos oficiales del partido (± 1), el dato se descarta: mejor nada que minutos inventados.
_CAMBIOS = {}   # evento -> {"tit": {ids}, "cambios": [(cuarto, segundos que faltan, id1, id2)], "n": cuartos,
#                          "eq": {jugador: equipo}, "tiros": [(cambios hechos antes del tiro, tirador, si entró)],
#                          "q": {jugador: {estadística: {cuarto: cuánto}}}} | None (sin datos)


def _reloj_seg(txt):
    """'11:34' -> 694; '45.2' -> 45; None si no se entiende."""
    try:
        t = str(txt).strip()
        if ":" in t:
            m, s_ = t.split(":")
            return int(m) * 60 + int(float(s_))
        return int(float(t))
    except (ValueError, TypeError):
        return None


def _bajar_cambios(eid):
    """Titulares, cambios, tiros de campo y lo de cada jugador en cada cuarto, o None si ESPN no los trae. Sin Streamlit: corre en hilos."""
    j = h._get_json(f"{h.BASE}/summary?event={eid}")
    tit, de_equipo = set(), {}
    for eq in (j.get("boxscore") or {}).get("players") or []:
        tid = str((eq.get("team") or {}).get("id"))
        for grupo in eq.get("statistics") or []:
            for a in grupo.get("athletes") or []:
                aid = str((a.get("athlete") or {}).get("id"))
                de_equipo[aid] = tid
                if a.get("starter"):
                    tit.add(aid)
    cambios, tiros, n, cuarto = [], [], 4, {}

    def sumar(aid, stat, per, k=1):
        fila = cuarto.setdefault(aid, {}).setdefault(stat, {})
        fila[per] = fila.get(per, 0) + k

    for p in j.get("plays") or []:
        per = (p.get("period") or {}).get("number")
        if isinstance(per, int):
            n = max(n, per)
        txt = p.get("text") or ""
        ids = [str((x.get("athlete") or {}).get("id")) for x in p.get("participants") or []]
        if isinstance(per, int) and ids:      # lo de cada jugador en cada cuarto (el primer participante es quien tira, rebotea o pierde)
            if p.get("shootingPlay") and p.get("scoringPlay"):
                sumar(ids[0], "PTS", per, int(p.get("scoreValue") or 0))
                if p.get("scoreValue") == 3:
                    sumar(ids[0], "3PM", per)
                if len(ids) > 1 and "assist" in txt:
                    sumar(ids[1], "AST", per)
            elif p.get("shootingPlay") and len(ids) > 1 and " blocks " in txt:
                sumar(ids[1], "BLK", per)
            elif "Rebound" in str((p.get("type") or {}).get("text") or ""):
                sumar(ids[0], "REB", per)
            elif len(ids) > 1 and "steals" in txt:
                sumar(ids[1], "STL", per)
        if p.get("shootingPlay"):        # tiros de campo; los libres (valen 1) no cuentan
            quien = [str((x.get("athlete") or {}).get("id")) for x in p.get("participants") or []][:1]
            libre = p.get("pointsAttempted") == 1 or "free throw" in str((p.get("type") or {}).get("text") or "").lower()
            if quien and not libre:
                tiros.append((len(cambios), quien[0], bool(p.get("scoringPlay"))))
            continue
        if "Substitution" not in str((p.get("type") or {}).get("text") or "") and " enters the game for " not in txt:
            continue
        ids = [str((x.get("athlete") or {}).get("id")) for x in p.get("participants") or []]
        seg = _reloj_seg((p.get("clock") or {}).get("displayValue"))
        if len(ids) >= 2 and isinstance(per, int) and seg is not None:
            cambios.append((per, seg, ids[0], ids[1]))
    return {"tit": tit, "cambios": cambios, "n": n, "eq": de_equipo, "tiros": tiros, "q": cuarto} if tit and cambios else None


def _minutos_por_cuarto(datos, pid, total, entra_primero):
    """Segundos jugados en cada cuarto por `pid`, o None si no suman `total` minutos (± 1 min)."""
    largo = lambda per: 720 if per <= 4 else 300
    mins, periodo, desde = {}, 1, (720 if str(pid) in datos["tit"] else None)

    def avanzar_hasta(destino):
        nonlocal periodo, desde
        while periodo < destino:
            if desde is not None:
                mins[periodo] = mins.get(periodo, 0) + desde       # estaba en cancha hasta el final del cuarto
                desde = largo(periodo + 1)                         # y sigue en cancha al empezar el siguiente
            periodo += 1

    for per, seg, a, b in datos["cambios"]:
        avanzar_hasta(per)
        entra, sale = (a, b) if entra_primero else (b, a)
        if entra == str(pid) and desde is None:
            desde = seg
        elif sale == str(pid) and desde is not None:
            mins[per] = mins.get(per, 0) + desde - seg
            desde = None
    avanzar_hasta(datos["n"] + 1)
    segundos = [int(round(mins.get(k, 0))) for k in range(1, datos["n"] + 1)]
    if total is None or abs(sum(segundos) / 60 - float(total)) > 1.0:
        return None
    return segundos


def _tiros_companeros(datos, pid, entra_primero):
    """(metidos, lanzados) por sus compañeros mientras él estaba en cancha, o None si el partido no trae los tiros."""
    pid, eqs = str(pid), datos.get("eq") or {}
    if not datos.get("tiros") or pid not in eqs:
        return None
    dentro, en_cancha = pid in datos["tit"], []
    for _per, _seg, a, b in datos["cambios"]:
        en_cancha.append(dentro)               # en_cancha[k] = si estaba en cancha después de los primeros k cambios
        entra, sale = (a, b) if entra_primero else (b, a)
        dentro = True if entra == pid else False if sale == pid else dentro
    en_cancha.append(dentro)
    suyos = [m for k, q, m in datos["tiros"] if en_cancha[k] and q != pid and eqs.get(q) == eqs[pid]]
    return sum(suyos), len(suyos)


def _cuartos_de_partidos(pid, juegos):
    """Una lista por partido (en el orden de `juegos`): (segundos por cuarto, tiros de sus compañeros con él en cancha).
    Los dos son None donde no se pudo. Los tiros solo se dan si los minutos cuadran: así se sabe que los cambios están bien."""
    faltan = list({g.get("event") for g in juegos if g.get("event") and g.get("event") not in _CAMBIOS})
    if faltan:
        def bajar(e):
            try:
                return True, _bajar_cambios(e)
            except Exception:  # noqa: BLE001 - una falla de red no se guarda: se reintenta en la próxima carga
                return False, None
        with ThreadPoolExecutor(max_workers=8) as pool:
            for e, (ok, d) in zip(faltan, pool.map(bajar, faltan)):
                if ok:
                    _CAMBIOS[e] = d
    salida = []
    for g in juegos:
        d, total = _CAMBIOS.get(g.get("event")), g.get("MIN")
        r = t = None
        if d:
            quien = g.get("id_jugador") or pid
            for entra_primero in (True, False):   # no se sabe cuál de los dos participantes es el que entra: gana el orden que cuadra
                r = _minutos_por_cuarto(d, quien, total, entra_primero)
                if r:
                    t = _tiros_companeros(d, quien, entra_primero)
                    break
        try:
            if t and float(g.get("AST") or 0) > t[0]:      # más asistencias que canastas de sus compañeros: el dato no cuadra
                t = None
        except (TypeError, ValueError):
            t = None
        salida.append((r, t))
    return salida


_EN_CUARTOS = ("PTS", "REB", "AST", "3PM", "STL", "BLK")


def _por_cuarto(datos, pid, g):
    """{estadística: [lo que hizo en cada cuarto]} sacado de la jugada a jugada. Solo las que suman lo mismo que el partido `g`:
    si no cuadra, mejor sin dato. {} si ESPN no narró el partido."""
    if not datos or "q" not in datos:
        return {}
    suyo, res = datos["q"].get(str(pid)) or {}, {}
    for c in _EN_CUARTOS:
        try:
            total = float(g.get(c))
        except (TypeError, ValueError):
            continue
        fila = [(suyo.get(c) or {}).get(k, 0) for k in range(1, datos["n"] + 1)]
        if abs(sum(fila) - total) < 1e-9:
            res[c] = fila
    return res


def _tiempos_nba(por_cuarto, segundos):
    """Para el tooltip: {estadística: [(«C1», lo que hizo en ese cuarto, minutos que jugó en él), ...]}. Las combinadas suman sus
    partes (solo si están todas). Sin los minutos de cada cuarto, ese texto queda vacío."""
    if not por_cuarto:
        return {}
    n = len(next(iter(por_cuarto.values())))
    etq = [f"C{k + 1}" if k < 4 else f"TP{k - 3}" for k in range(n)]
    jugo = [""] * n if not segundos or len(segundos) != n else ["no jugó" if s == 0 else f"{s // 60}:{s % 60:02d}" for s in segundos]
    filas = dict(por_cuarto)
    for c, partes in _COMBINADAS_FR.items():
        if c != "DD" and all(p in por_cuarto for p in partes):
            filas[c] = [sum(por_cuarto[p][k] for p in partes) for k in range(n)]
    return {c: list(zip(etq, f, jugo)) for c, f in filas.items()}


def _leer_tiros(texto):
    """'5-11' -> (5, 11); None si el dato no existe o no se entiende (a diferencia de _hechos, que devuelve (0, 0))."""
    try:
        hechos, intentos = str(texto).split("-")
        return int(hechos), int(intentos)
    except (ValueError, TypeError):
        return None


def _anotacion(g):
    """Cómo se hicieron los puntos de un partido: {"dobles": (canastas, pts), "triples": (...), "libres": (...)}.

    Dobles = tiros de campo anotados menos los triples. Si no hay datos de tiros, o si lo calculado no suma los
    puntos del partido (datos incompletos), devuelve None y el tooltip simplemente no muestra el desglose."""
    fg, tp, ft = _leer_tiros(g.get("FG")), _leer_tiros(g.get("3PT")), _leer_tiros(g.get("FT"))
    if fg is None or tp is None or ft is None or fg[0] < tp[0]:
        return None
    dobles, triples, libres = fg[0] - tp[0], tp[0], ft[0]
    total = dobles * 2 + triples * 3 + libres
    try:
        if g.get("PTS") is not None and abs(float(g["PTS"]) - total) > 1e-6:
            return None
    except (TypeError, ValueError):
        return None
    return {"dobles": (dobles, dobles * 2), "triples": (triples, triples * 3), "libres": (libres, libres)}


def _url_escudo_nba(abbr):
    """URL del escudo NBA de ESPN para una sigla (la misma fuente que usa la tabla de últimos partidos)."""
    abbr = str(abbr or "").strip().lower()
    return f"https://a.espncdn.com/i/teamlogos/nba/500/{abbr}.png" if re.fullmatch(r"[a-z]{2,5}", abbr) else ""


def _victorias(series, clave, mas_es_mejor):
    """Cuántas filas (partidos comparados) gana cada jugador en esa estadística. Los empates no cuentan."""
    ganadas = [0] * len(series)
    for k in range(max(len(s) for s in series)):
        valores = [s[k].get(clave) if k < len(s) and s[k] else None for s in series]
        validos = [v for v in valores if v is not None]
        if len(validos) < 2:
            continue
        mejor = max(validos) if mas_es_mejor else min(validos)
        if validos.count(mejor) == 1:
            ganadas[valores.index(mejor)] += 1
    return ganadas


def _foto(pid):
    return f"https://a.espncdn.com/i/headshots/nba/players/full/{pid}.png"


_PCT = ("FG%", "3P%", "FT%")


def _filtrar_historiales(historiales, ventana, juntos, rivales):
    """Aplica «solo compañeros» / «solo rivales» y recorta a los últimos `ventana` partidos (0 = todos)."""
    if juntos:
        historiales = _solo_companeros(historiales)
    elif rivales:
        historiales = _solo_rivales(historiales)
    return [hist if ventana == 0 else hist[:ventana] for hist in historiales]


def _boton_historia_comparacion(key, nombres, series, clave, ids, equipos, mas_es_mejor, ventana, filtro="", en_ventana=False):
    """Botón «📸 Historia» de la comparación (imagen 1080 × 1920 con los mismos números de las tarjetas y la tabla).
    Si falta comparacion_ig.py (o cara_a_cara_ig.py / historia_ig.py), la pantalla funciona igual: solo no aparece el botón."""
    if len(nombres) < 2:
        return
    try:
        import comparacion_ig as ci
    except Exception as e:  # noqa: BLE001
        falta = getattr(e, "name", None) or type(e).__name__
        st.caption(f"📸 Historia no disponible: no se pudo cargar «{falta}». Copia comparacion_ig.py e historia_ig.py "
                   "junto a la app y reinicia.")
        return
    total = max(len(s) for s in series)
    ganadas = _victorias(series, clave, mas_es_mejor)
    jugadores = []
    for i, (n, s, pid, eq) in enumerate(zip(nombres, series, ids, equipos)):
        vals = [g[clave] for g in s if g and g.get(clave) is not None]
        jugadores.append(ci.Jugador(
            nombre=n, equipo=eq or "", foto=_foto(pid) if pid else "", logo=_url_escudo_nba(eq), prom=h._promedio(vals),
            mejor=(max(vals) if mas_es_mejor else min(vals)) if vals else None, gana=ganadas[i],
            color=COLORES[i % len(COLORES)]))
    filas = []
    for k in range(min(total, 10)):                       # las 10 filas más recientes (fila 1 = último partido)
        fila = []
        for s in series:
            g = s[k] if k < len(s) else None
            v = g.get(clave) if g else None
            fila.append((v, " ".join(h._fecha_bonita(g["fecha"]).split()[:2]) if (g and v is not None) else ""))
        filas.append(fila)
    comp = ci.Comparacion(
        stat=NOMBRES[clave], jugadores=jugadores, filas=filas, total_filas=total, mas_es_mejor=mas_es_mejor,
        sufijo="%" if clave in _PCT else "", ventana="Todos los partidos" if ventana == 0 else f"Últimos {ventana} partidos",
        filtro=filtro)
    ci.boton(key, comp, en_ventana=en_ventana)


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def _etiqueta_temporada(t):
    return f"{t - 1}-{str(t)[2:]}"


def _sincronizar_desde_pestana(clave):
    """Lo que se elige en el buscador de una pestaña queda elegido también arriba (y en las demás pestañas)."""
    st.session_state["jug_elegidos"] = list(st.session_state.get(clave, []))


def _cambiar_jugador_pestana(clave, idx):
    """Buscador de la tarjeta (máximo 1 jugador): cambia o quita SOLO al jugador de esa posición en la lista de arriba."""
    lista = list(st.session_state.get("jug_elegidos", []))
    valor = st.session_state.get(clave)
    nuevo = [valor] if valor else []
    if not nuevo:
        if idx < len(lista):
            del lista[idx]
    elif nuevo[-1] not in lista or (idx < len(lista) and lista[idx] == nuevo[-1]):
        if idx < len(lista):
            lista[idx] = nuevo[-1]
        else:
            lista.append(nuevo[-1])
    st.session_state["jug_elegidos"] = lista


def _buscador_rapido(por_id, elegidos, nombre, idx=None):
    """Buscador de jugadores DENTRO de una pestaña, para cambiar o agregar jugadores sin subir al inicio de la página.

    Es el mismo selector de arriba: siempre muestra los jugadores actuales y cualquier cambio se refleja en todos lados."""
    clave = f"jug_busca_{nombre}"
    if idx is not None:
        # Buscador de la tarjeta: UN solo jugador (el de esta posición); para agregar más se usa el selector de arriba
        # Es un selector simple (no de varios): escribes, eliges y reemplaza al jugador; no hay mensaje de límite
        st.session_state[clave] = elegidos[idx] if idx < len(elegidos) and elegidos[idx] in por_id else None
        try:
            st.selectbox("Buscar o cambiar jugador", _orden_favoritos(por_id), index=None, key=clave,
                         format_func=_fmt_jugador(por_id), placeholder="Buscar jugador",
                         label_visibility="collapsed", on_change=_cambiar_jugador_pestana, args=(clave, idx))
        except TypeError:   # Streamlit antiguo sin index=None / placeholder
            st.selectbox("Buscar o cambiar jugador", _orden_favoritos(por_id), key=clave,
                         format_func=_fmt_jugador(por_id), label_visibility="collapsed",
                         on_change=_cambiar_jugador_pestana, args=(clave, idx))
        return
    st.session_state[clave] = [i for i in elegidos if i in por_id]   # siempre alineado con el selector principal
    st.multiselect("Buscar o cambiar jugadores", _orden_favoritos(por_id), max_selections=4, key=clave,
                   format_func=_fmt_jugador(por_id),
                   placeholder="🔎 Escribe un nombre para buscar, agregar o cambiar jugadores...",
                   label_visibility="collapsed", on_change=_sincronizar_desde_pestana, args=(clave,))


# ---------------------------------------------------------------------------
# Favoritos: mini carpeta de jugadores guardados para ponerlos rápido en el buscador
# ---------------------------------------------------------------------------
ARCHIVO_FAVORITOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "favoritos_jugadores.json")


def _leer_favoritos():
    """Ids (como texto) guardados en el archivo; lista vacía si no existe o no se puede leer."""
    try:
        with open(ARCHIVO_FAVORITOS, encoding="utf-8") as f:
            datos = json.load(f)
        return [str(i) for i in datos] if isinstance(datos, list) else []
    except (OSError, ValueError):
        return []


def _favoritos_actuales():
    if "jug_favoritos" not in st.session_state:
        st.session_state["jug_favoritos"] = _leer_favoritos()
    return list(st.session_state["jug_favoritos"])


def _guardar_favoritos(ids):
    """Guarda en la sesión y en el archivo (si el archivo no se puede escribir, igual quedan durante la sesión)."""
    st.session_state["jug_favoritos"] = list(ids)
    try:
        with open(ARCHIVO_FAVORITOS, "w", encoding="utf-8") as f:
            json.dump(list(ids), f, ensure_ascii=False)
        st.session_state.pop("jug_fav_error", None)
    except OSError:
        st.session_state["jug_fav_error"] = True


def _orden_favoritos(por_id):
    """Ids de todos los jugadores: primero los favoritos y luego el resto, cada grupo en orden alfabético (A→Z)."""
    favs = set(_favoritos_actuales())
    return sorted(h.ordenar_abc(por_id), key=lambda i: str(i) not in favs)   # el orden es estable: conserva el A→Z


def _fmt_jugador(por_id):
    """Nombre para los buscadores: los favoritos llevan una ⭐ delante."""
    favs = set(_favoritos_actuales())
    return lambda i: f"{'⭐ ' if str(i) in favs else ''}{por_id[i]['nombre']} ({por_id[i]['equipo']})"


def _fav_poner_en_buscador(pid):
    actuales = list(st.session_state.get("jug_elegidos", []))
    if pid in actuales:
        return
    if len(actuales) >= 4:
        st.session_state["jug_fav_aviso"] = "El buscador ya tiene 4 jugadores. Quita uno para poner otro."
        return
    st.session_state.pop("jug_fav_aviso", None)
    st.session_state["jug_elegidos"] = actuales + [pid]


def _fav_agregar(ids):
    favs = _favoritos_actuales()
    for i in ids:
        if str(i) not in favs:
            favs.append(str(i))
    _guardar_favoritos(favs)


def _fav_guardar_elegidos():
    _fav_agregar(st.session_state.get("jug_elegidos", []))


def _fav_guardar_nuevos():
    _fav_agregar(st.session_state.get("jug_fav_nuevos", []))
    st.session_state["jug_fav_nuevos"] = []


def _fav_quitar():
    quitar = {str(i) for i in st.session_state.get("jug_fav_quitar", [])}
    _guardar_favoritos([f for f in _favoritos_actuales() if f not in quitar])
    st.session_state["jug_fav_quitar"] = []


# Fondo del círculo del rostro: luz índigo claro arriba que baja a índigo vivo; contrasta con pieles claras y oscuras
_FONDO_ROSTRO = "radial-gradient(circle at 50% 28%,#e0e7ff 0%,#a5b4fc 42%,#6366f1 100%)"


def _css_rostros_favoritos(pids):
    """Una regla por favorito: su rostro (foto de ESPN) en un círculo, a la izquierda del botón. Un botón de Streamlit no
    admite imágenes, así que la foto va como ::before del botón, identificado por la clave del botón."""
    reglas = []
    for pid in pids:
        pid = str(pid)
        if not re.fullmatch(r"\d+", pid):
            continue
        reglas.append(
            f'.st-key-jug_fav_btn_{pid} button::before{{background-image:url("{_foto(pid)}"),{_FONDO_ROSTRO}}}')
    if not reglas:
        return ""
    return ("<style>"
            '[class*="st-key-jug_fav_btn_"] button{position:relative;min-height:58px !important;padding-left:66px !important;'
            'transition:transform .2s ease,box-shadow .2s ease,border-color .2s ease}'
            '[class*="st-key-jug_fav_btn_"] button:hover:not(:disabled){transform:translateY(-2px);'
            'box-shadow:0 10px 22px -12px rgba(30,41,90,.4)}'
            '[class*="st-key-jug_fav_btn_"] button::before{content:"";position:absolute;left:9px;top:50%;width:46px;height:46px;'
            'margin-top:-23px;border-radius:50%;background-color:#6366f1;background-repeat:no-repeat;'
            'background-size:190% auto,100% 100%;background-position:50% 2%,center;'
            'box-shadow:0 0 0 2px rgba(255,255,255,.92),0 6px 14px rgba(15,23,42,.45)}'
            + "".join(reglas) + "</style>")


_CAJA_FAV = "jug_fav_caja"

def _carpeta_favoritos(por_id, elegidos):
    """«Mis favoritos», dentro de la tarjeta del buscador (los colores están en nba_cara.css)."""
    with st.container(key=_CAJA_FAV):
        _carpeta_favoritos_interna(por_id, elegidos)


def _carpeta_favoritos_interna(por_id, elegidos):
    """Expander «Mis favoritos»: toca un jugador para ponerlo en el buscador; también guarda y quita favoritos."""
    claves = {str(k): k for k in por_id}
    favs = [f for f in _favoritos_actuales() if f in claves]
    etiqueta = lambda i: f"{por_id[i]['nombre']} ({por_id[i]['equipo']})"
    with st.expander(f"⭐ Mis favoritos ({len(favs)})"):
        if favs:
            st.caption("Toca un jugador para ponerlo en el buscador (hasta 4).")
            st.markdown(_css_rostros_favoritos([claves[f] for f in favs]), unsafe_allow_html=True)
            cols = st.columns(4)
            for k, f in enumerate(favs):
                pid = claves[f]
                cols[k % 4].button(("✅ " if pid in elegidos else "") + etiqueta(pid), key=f"jug_fav_btn_{f}",
                                   on_click=_fav_poner_en_buscador, args=(pid,), use_container_width=True)
        else:
            st.caption("Todavía no tienes favoritos. Elige jugadores en el buscador y guárdalos aquí, o agrégalos desde la lista de abajo.")
        if st.session_state.get("jug_fav_aviso"):
            st.warning(st.session_state["jug_fav_aviso"])
        st.button("⭐ Guardar los jugadores elegidos en favoritos", key="jug_fav_guardar_elegidos", on_click=_fav_guardar_elegidos,
                  disabled=not elegidos)
        resto = [i for i in por_id if str(i) not in favs]
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        c1.multiselect("Agregar otros jugadores a favoritos", resto, key="jug_fav_nuevos", format_func=etiqueta,
                       placeholder="Escribe un nombre para buscar...")
        c2.button("⭐ Guardar", key="jug_fav_guardar_nuevos", on_click=_fav_guardar_nuevos, use_container_width=True)
        if favs:
            c3, c4 = st.columns([3, 1], vertical_alignment="bottom")
            c3.multiselect("Quitar de favoritos", [claves[f] for f in favs], key="jug_fav_quitar", format_func=etiqueta,
                           placeholder="Elige los que quieras quitar...")
            c4.button("🗑 Quitar", key="jug_fav_quitar_btn", on_click=_fav_quitar, use_container_width=True)
        if st.session_state.get("jug_fav_error"):
            st.caption("⚠️ No se pudo escribir el archivo de favoritos: durarán solo mientras esta sesión esté abierta.")


# ---------------------------------------------------------------------------
# Autoanálisis y simulación del próximo partido
# ---------------------------------------------------------------------------
SIM_STATS = [("PTS", "Puntos"), ("REB", "Rebotes"), ("AST", "Asistencias"), ("REB+AST", "REB+AST"), ("PTS+REB", "PTS+REB"), ("PTS+AST", "PTS+AST"), ("P+R+A", "P+R+A"), ("DD", "Doble-doble"),
             ("3PM", "Triples"), ("STL", "Robos"), ("BLK", "Tapones"), ("MIN", "Minutos")]
SIM_DRAWS = 10000      # partidos simulados por estadística
CLAVES_RIVAL_DIEZMADO = ("PTS", "REB", "AST", "REB+AST", "PTS+REB", "PTS+AST", "P+R+A", "3PM")   # donde un rival con bajas pesa (ajuste estimado)

CSS_SIM = """
<style>
.sm-wrap { border-radius: 24px; padding: 1.2rem 1.4rem 1.1rem; color: #fff; margin: .8rem 0 1rem;
  background: linear-gradient(160deg, #0f172a 0%, #1e1b4b 100%); border: 1px solid rgba(255,255,255,.10); box-shadow: 0 24px 60px rgba(15,23,42,.35); }
.sm-t { font-size: 1.3rem; font-weight: 800; letter-spacing: -.01em; }
.sm-s { margin-top: .15rem; font-size: .84rem; color: rgba(255,255,255,.62); }
.sm-banner { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin: .9rem 0 .8rem;
  padding: .7rem .95rem; border-radius: 16px; background: rgba(99,102,241,.16); border: 1px solid rgba(165,180,252,.38); }
.sm-banner b { font-size: 1rem; }
.sm-banner span { font-size: .78rem; color: rgba(255,255,255,.7); }
.sm-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 10px; }
.sm-c { padding: .75rem .85rem .7rem; border-radius: 16px; background: rgba(255,255,255,.05); border: 1px solid rgba(255,255,255,.10);
  transition: transform .2s ease, border-color .2s ease; }
.sm-c:hover { transform: translateY(-3px); border-color: rgba(165,180,252,.55); }
.sm-c.sel { border-color: #a5b4fc; box-shadow: 0 0 0 2px rgba(165,180,252,.25); }
.sm-c small { display: block; font-size: .62rem; font-weight: 700; letter-spacing: .13em; text-transform: uppercase; color: rgba(255,255,255,.55); }
.sm-c b { display: block; margin-top: .1rem; font-size: 2.1rem; font-weight: 800; line-height: 1.1; font-variant-numeric: tabular-nums; }
.sm-rango { position: relative; height: 8px; margin: .55rem 0 .25rem; border-radius: 99px; background: rgba(255,255,255,.12); }
.sm-rango i { position: absolute; top: 0; bottom: 0; border-radius: 99px; background: linear-gradient(90deg, #6366f1, #a78bfa); }
.sm-rango em { position: absolute; top: -3px; width: 3px; height: 14px; border-radius: 2px; background: #fff; }
.sm-pie { display: flex; justify-content: space-between; font-size: .68rem; color: rgba(255,255,255,.55); }
.sm-chip { display: inline-block; margin-top: .45rem; padding: .08rem .55rem; border-radius: 999px; font-size: .7rem; font-weight: 700;
  background: rgba(148,163,184,.18); color: #cbd5e1; }
.sm-chip.v { background: rgba(34,197,94,.18); color: #86efac; } .sm-chip.r { background: rgba(239,68,68,.18); color: #fca5a5; }
.sm-ten { margin-top: .35rem; font-size: .72rem; color: rgba(255,255,255,.62); }
.sm-ten .sube { color: #86efac; } .sm-ten .baja { color: #fca5a5; }
.sm-nota { margin: .9rem 0 0; padding: 0; list-style: none; display: grid; gap: .35rem; }
.sm-nota li { font-size: .84rem; color: rgba(255,255,255,.82); padding-left: 1.2rem; position: relative; }
.sm-nota li::before { content: "▸"; position: absolute; left: 0; color: #a5b4fc; }
.sm-sec { margin-top: 1rem; font-size: .7rem; font-weight: 800; letter-spacing: .13em; text-transform: uppercase; color: rgba(255,255,255,.55); }
.sm-les { display: flex; flex-wrap: wrap; gap: 6px; margin-top: .4rem; }
.sm-les span { padding: .12rem .6rem; border-radius: 999px; font-size: .72rem; font-weight: 600; background: rgba(148,163,184,.16); color: #cbd5e1; }
.sm-les span.out { background: rgba(239,68,68,.18); color: #fca5a5; } .sm-les span.dud { background: rgba(234,179,8,.18); color: #fde68a; }
.sm-les span.rot { box-shadow: inset 0 0 0 1px rgba(165,180,252,.6); }
.sm-tag { display: inline-block; margin: .5rem .35rem 0 0; padding: .1rem .6rem; border-radius: 999px; font-size: .72rem; font-weight: 700;
  background: rgba(99,102,241,.2); color: #c7d2fe; }
.sm-tag.v { background: rgba(34,197,94,.18); color: #86efac; }
.sm-est { color: rgba(253,230,138,.9); }
.sm-aviso { margin-top: .8rem; font-size: .7rem; color: rgba(255,255,255,.5); }
</style>
"""


@st.cache_data(ttl=1800, show_spinner=False)
def _proximo_partido(equipo):
    """Próximo partido sin jugar del equipo según el calendario de ESPN: {rival, rival_nombre, sede, fecha, evento} o None."""
    try:
        equipos = h._get_json(h.BASE + "/teams")["sports"][0]["leagues"][0]["teams"]
        tid = next(str(t["team"]["id"]) for t in equipos if t["team"].get("abbreviation", "").upper() == str(equipo).upper())
        eventos = h._get_json(f"{h.BASE}/teams/{tid}/schedule").get("events", [])
    except Exception:  # noqa: BLE001 - sin calendario seguimos sin rival automático
        return None
    pendientes = []
    for ev in eventos:
        try:
            comp = ev["competitions"][0]
            if comp.get("status", {}).get("type", {}).get("completed"):
                continue
            mio = next(c for c in comp["competitors"] if str(c["team"]["id"]) == tid)
            rival = next(c for c in comp["competitors"] if str(c["team"]["id"]) != tid)
            pendientes.append((str(ev.get("date", "")), {
                "rival": str(rival["team"].get("abbreviation", "")).upper(),
                "rival_nombre": rival["team"].get("displayName", ""),
                "sede": "Local" if mio.get("homeAway") == "home" else "Visita",
                "fecha": str(ev.get("date", ""))[:10], "evento": str(ev.get("id", ""))}))
        except (KeyError, StopIteration, IndexError):
            continue
    return min(pendientes, key=lambda x: x[0])[1] if pendientes else None


def _contexto_rival(equipo, rival_elegido):
    """Rival y sede de la simulación: el equipo elegido en «Contra el equipo» o, si no hay, el próximo rival del calendario."""
    prox = _proximo_partido(equipo)
    if rival_elegido:
        coincide = prox is not None and prox["rival"] == rival_elegido.upper()
        return {"rival": rival_elegido.upper(), "sede": prox["sede"] if coincide else None,
                "fecha": prox["fecha"] if coincide else None, "evento": prox["evento"] if coincide else "", "origen": "elegido"}
    if prox:
        return {**prox, "origen": "calendario"}
    return {"rival": "", "sede": None, "fecha": None, "evento": "", "origen": None}


# ----- Lesiones, titulares y descanso -----
def _p_juega(estado, texto):
    """Probabilidad aproximada de que juegue según el estado del reporte de lesiones (Out = 0)."""
    e, t = str(estado or "").lower(), str(texto or "").lower()
    if e.startswith("out") or any(f in t for f in ("out for the season", "ruled out", "will not play", "will miss")):
        return 0.0
    if "doubtful" in e or "doubtful" in t:
        return 0.15
    if "probable" in e or "probable" in t:
        return 0.85
    return 0.5   # questionable / day-to-day / sin dato


@st.cache_data(ttl=1200, show_spinner=False)
def _lesiones():
    """Reporte de lesiones de ESPN: {sigla: [{id, nombre, estado, detalle, p_juega}]}; {} si no se puede descargar."""
    try:
        data = h._get_json(h.BASE + "/injuries")
        equipos = h._get_json(h.BASE + "/teams")["sports"][0]["leagues"][0]["teams"]
    except Exception:  # noqa: BLE001
        return {}
    por_id = {str(t["team"]["id"]): t["team"].get("abbreviation", "").upper() for t in equipos}
    por_nombre = {t["team"].get("displayName", ""): t["team"].get("abbreviation", "").upper() for t in equipos}
    res = {}
    for eq in data.get("injuries", []):
        sigla = por_id.get(str(eq.get("id"))) or por_nombre.get(eq.get("displayName", ""), "")
        for it in eq.get("injuries", []):
            a = it.get("athlete") or {}
            if not a.get("id") or not sigla:
                continue
            estado = it.get("status", "")
            texto = f"{it.get('shortComment') or ''} {it.get('longComment') or ''}"
            detalle = (it.get("details") or {}).get("type") or (it.get("type") or {}).get("description") or ""
            res.setdefault(sigla, []).append({"id": str(a["id"]), "nombre": a.get("displayName") or a.get("fullName", "?"),
                                              "estado": estado, "detalle": detalle, "p_juega": _p_juega(estado, texto)})
    return res


@st.cache_data(ttl=120, show_spinner=False)
def _titulares_confirmados(evento):
    """Ids de los titulares del partido si ESPN ya los publicó (suele ser solo al acercarse o empezar el partido); si no, vacío."""
    if not evento:
        return set()
    try:
        data = h._get_json(f"{h.BASE}/summary?event={evento}")
    except Exception:  # noqa: BLE001
        return set()
    ids = set()
    for r in data.get("rosters", []):
        for j in r.get("roster", []):
            if j.get("starter"):
                ids.add(str((j.get("athlete") or {}).get("id")))
    for t in (data.get("boxscore") or {}).get("players", []):
        for grupo in t.get("statistics", []):
            for a in grupo.get("athletes", []):
                if a.get("starter"):
                    ids.add(str((a.get("athlete") or {}).get("id")))
    return ids if len(ids) >= 5 else set()


def _flags_ausencia(hist, hist_tm):
    """Para cada uno de los últimos 80 partidos del jugador: True = su compañero NO jugó, False = jugó, None = no se sabe.

    Solo cuenta desde el primer partido que jugaron juntos (así no se confunde con partidos de antes de que llegara).
    Devuelve None si jugaron juntos menos de 5 veces."""
    por_ev = {g["event"]: g for g in hist_tm}
    juntos = [g["fecha"] for g in hist if g["event"] in por_ev and por_ev[g["event"]].get("rival_id") == g.get("rival_id")]
    if len(juntos) < 5:
        return None
    desde = min(juntos)
    flags = []
    for g in hist[:80]:
        if g["fecha"] < desde:
            flags.append(None)
        elif g["event"] in por_ev:
            flags.append(False if por_ev[g["event"]].get("rival_id") == g.get("rival_id") else None)
        else:
            flags.append(True)
    return flags


def _fecha_iso(texto):
    try:
        return date.fromisoformat(str(texto)[:10])
    except ValueError:
        return None


def _flags_b2b(hist):
    """True = ese partido fue en back-to-back (el día siguiente al anterior), False = con descanso, None = sin partido previo."""
    flags = []
    for i, g in enumerate(hist[:80]):
        a, b = _fecha_iso(g.get("fecha")), (_fecha_iso(hist[i + 1].get("fecha")) if i + 1 < len(hist) else None)
        flags.append(None if not a or not b else (a - b).days == 1)
    return flags


def _contexto_partido(pid, equipo, hist, ctx, temporadas, playoffs):
    """Todo lo que rodea al partido: lesiones propias y del rival, compañeros ausentes con su efecto, rival con bajas, descanso y rol."""
    les = _lesiones()
    mios = [x for x in les.get(equipo, []) if x["id"] != str(pid)][:8]
    del_rival = les.get(ctx["rival"], [])[:8] if ctx["rival"] else []
    companeros, peso_rival, filas_p, filas_r, explicaciones = [], 0.0, [], [], []
    for x in mios:
        hist_tm = _historial_ordenado(x["id"], temporadas, playoffs)
        mins = [g["MIN"] for g in hist_tm[:15] if g.get("MIN") is not None]
        prom = float(np.mean(mins)) if len(mins) >= 5 else 0.0
        fila = {**x, "min": prom, "rot": prom >= 12}
        filas_p.append(fila)
        if prom < 12:
            continue
        flags = _flags_ausencia(hist, hist_tm)
        if flags is None:
            continue
        companeros.append({"nombre": x["nombre"], "p_juega": x["p_juega"], "flags": flags})
        sin = [g for g, f in zip(hist, flags) if f is True]
        con = [g for g, f in zip(hist, flags) if f is False]
        if len(sin) >= 3 and len(con) >= 5:
            m = lambda lst, c: float(np.mean([g[c] for g in lst if g.get(c) is not None] or [0]))
            explicaciones.append(f"Sin {x['nombre']} ({x['estado'] or 'en el reporte'}) promedia {h._fmt(m(sin, 'PTS'))} pts y "
                                 f"{h._fmt(m(sin, 'MIN'))} min en {len(sin)} partidos; con él, {h._fmt(m(con, 'PTS'))} pts y {h._fmt(m(con, 'MIN'))} min.")
    for x in del_rival:
        hist_r = _historial_ordenado(x["id"], temporadas, playoffs)
        mins = [g["MIN"] for g in hist_r[:15] if g.get("MIN") is not None]
        prom = float(np.mean(mins)) if len(mins) >= 5 else 0.0
        filas_r.append({**x, "min": prom, "rot": prom >= 20})
        if prom >= 20:
            peso_rival += (1 - x["p_juega"]) * min(prom, 36.0) / 30.0
    factor_rival = 1.0 + min(0.06, 0.02 * peso_rival)

    b2b_hoy, fecha_prox = None, _fecha_iso(ctx.get("fecha"))
    if fecha_prox and hist and _fecha_iso(hist[0].get("fecha")):
        dias = (fecha_prox - _fecha_iso(hist[0]["fecha"])).days
        b2b_hoy = True if dias == 1 else (False if dias > 1 else None)
    fb = _flags_b2b(hist)
    b2b = [g for g, f in zip(hist, fb) if f is True]
    desc = [g for g, f in zip(hist, fb) if f is False]
    if b2b_hoy is not None and len(b2b) >= 4 and len(desc) >= 8:
        m = lambda lst, c: float(np.mean([g[c] for g in lst if g.get(c) is not None] or [0]))
        explicaciones.append(f"{'Juega en back-to-back' if b2b_hoy else 'Llega con descanso'}: en back-to-back promedia {h._fmt(m(b2b, 'PTS'))} pts y "
                             f"{h._fmt(m(b2b, 'MIN'))} min ({len(b2b)} partidos); con descanso, {h._fmt(m(desc, 'PTS'))} pts y {h._fmt(m(desc, 'MIN'))} min.")

    mins10 = [g["MIN"] for g in hist[:10] if g.get("MIN") is not None]
    prom_min = float(np.mean(mins10)) if mins10 else 0.0
    rol = "titular probable" if prom_min >= 28 else ("rotación" if prom_min >= 18 else "banca")
    conf = _titulares_confirmados(ctx.get("evento"))
    titular = (str(pid) in conf) if conf else None
    return {"propios": filas_p, "rival": filas_r, "companeros": companeros, "factor_rival": factor_rival, "b2b_hoy": b2b_hoy,
            "explicaciones": explicaciones, "rol": rol, "prom_min": prom_min, "titular": titular}


def simular_estadistica(hist, clave, rival="", sede=None, semilla=0, partidos=SIM_DRAWS, companeros=None, b2b_hoy=None, factor_rival=1.0):
    """Simula `partidos` veces el próximo partido de un jugador en una estadística.

    hist         partidos del más reciente al más antiguo (con REB+AST incluida).
    Proyección = 60 % forma reciente (últimos 10, los más nuevos pesan más) + 40 % media de hasta 40 partidos,
    más un ajuste por el rival y por la sede (local/visita) que pesa más cuantos más partidos haya de cada tipo.
    La dispersión sale de cómo varió el jugador (se remuestrean sus propios partidos).
    companeros   [{nombre, p_juega, flags}]: en cada partido simulado el compañero juega o no según su probabilidad, y se suma
                 cuánto cambia el jugador sin él (solo la parte que su forma reciente aún no refleja).
    b2b_hoy      True/False si el partido es (o no) en back-to-back; ajusta con lo que rinde el jugador en back-to-back.
    factor_rival multiplicador estimado (>1) si el rival tiene bajas importantes (solo en CLAVES_RIVAL_DIEZMADO).
    Devuelve None con menos de 5 partidos."""
    valores = [g[clave] for g in hist if g.get(clave) is not None]
    if len(valores) < 5:
        return None
    todos, recientes = valores[:40], valores[:10]
    media = float(np.mean(todos))
    forma = float(np.average(recientes, weights=[0.85 ** k for k in range(len(recientes))]))
    base = 0.6 * forma + 0.4 * media
    vs = [g[clave] for g in hist[:80] if rival and str(g.get("rival", "")).upper() == rival.upper() and g.get(clave) is not None]
    aj_rival = (len(vs) / (len(vs) + 3)) * 0.6 * (float(np.mean(vs)) - media) if vs else 0.0
    misma_sede = [g[clave] for g in hist[:40] if sede and g.get("sede") == sede and g.get(clave) is not None]
    aj_sede = (len(misma_sede) / (len(misma_sede) + 6)) * 0.5 * (float(np.mean(misma_sede)) - media) if len(misma_sede) >= 4 else 0.0
    proyeccion = max(base + aj_rival + aj_sede, 0.0)

    muestra = np.array(valores[:30], dtype=float)
    rng = np.random.default_rng(semilla)
    sim = proyeccion + rng.choice(muestra - muestra.mean(), partidos) + rng.normal(0, 0.12 * (muestra.std() or 1), partidos)

    # ---- contexto del partido: compañeros ausentes, descanso y rival con bajas ----
    vals80 = [g.get(clave) for g in hist[:80]]
    aj_comp = np.zeros(partidos)
    activos = 0
    for c in companeros or []:
        fl = c["flags"]
        sin = [v for v, f in zip(vals80, fl) if f is True and v is not None]
        con = [v for v, f in zip(vals80, fl) if f is False and v is not None]
        if len(sin) < 3 or len(con) < 5:
            continue
        delta = (float(np.mean(sin)) - float(np.mean(con))) * len(sin) / (len(sin) + 4)
        rec = [(f is True) for f in fl[:10] if f is not None]
        w = [0.85 ** k for k, f in enumerate(fl[:10]) if f is not None]
        frac_rec = float(np.average(rec, weights=w)) if rec else 0.0
        f40 = [(f is True) for f in fl[:40] if f is not None]
        frac_base = 0.6 * frac_rec + 0.4 * (float(np.mean(f40)) if f40 else 0.0)   # cuánto de su ausencia ya está en la proyección
        ausente = (rng.random(partidos) > c["p_juega"]).astype(float)
        aj_comp += delta * (ausente - frac_base)
        activos += 1
    if activos > 1:
        aj_comp *= 0.75      # varios ausentes se solapan: no se suman completos
    aj_b2b = 0.0
    if b2b_hoy is not None:
        fb = _flags_b2b(hist)
        con_b, sin_b = [v for v, f in zip(vals80, fb) if f is True and v is not None], [v for v, f in zip(vals80, fb) if f is False and v is not None]
        if len(con_b) >= 4 and len(sin_b) >= 8:
            delta = (float(np.mean(con_b)) - float(np.mean(sin_b))) * len(con_b) / (len(con_b) + 6)
            fb40 = [f for f in fb[:40] if f is not None]
            aj_b2b = delta * ((1.0 if b2b_hoy else 0.0) - (float(np.mean(fb40)) if fb40 else 0.0))
    aj_riv_les = proyeccion * (factor_rival - 1.0) if clave in CLAVES_RIVAL_DIEZMADO else 0.0
    tope = 0.45 * max(proyeccion, 1.0)
    if clave == "DD":
        # Doble-doble es sí/no: la proyección (0–1) ya es una probabilidad. Con los mismos ajustes de contexto se simula un
        # lanzamiento de moneda por partido (así «Más de 0.5» = % de partidos con doble-doble).
        prob = np.clip(proyeccion + np.clip(aj_comp + aj_b2b + aj_riv_les, -tope, tope), 0.0, 1.0)
        sim = (rng.random(partidos) < prob).astype(float)
    else:
        sim = sim + np.clip(aj_comp + aj_b2b + aj_riv_les, -tope, tope)
        sim = np.clip(np.round(sim), 0, None)

    ultimos5, previos = valores[:5], valores[5:20]
    cambio = (float(np.mean(ultimos5)) - float(np.mean(previos))) if previos else 0.0
    umbral = max(0.1 * float(np.mean(previos)), 0.5) if previos else 0.5
    tendencia = 1 if cambio > umbral else (-1 if cambio < -umbral else 0)
    cv = float(muestra.std() / muestra.mean()) if muestra.mean() > 0 else 0.0
    return {"sim": sim, "esperado": float(sim.mean()), "p10": float(np.percentile(sim, 10)), "p50": float(np.percentile(sim, 50)),
            "p90": float(np.percentile(sim, 90)),
            "linea": 0.5 if clave == "DD" else min(max(float(np.floor(np.median(recientes))) + 0.5, 0.5), 399.5),
            "tendencia": tendencia, "cambio": cambio, "media": media, "vs_n": len(vs),
            "vs_media": float(np.mean(vs)) if vs else None, "cv": cv, "n": len(valores),
            "aj_comp": float(aj_comp.mean()), "aj_b2b": float(aj_b2b), "aj_riv_les": float(aj_riv_les)}


def _prob(res, linea, mas=True):
    """Porcentaje de partidos simulados que cumplen «más de / menos de» la línea."""
    sim = res["sim"]
    return round(100 * float(np.mean(sim > linea if mas else sim < linea)))


def _chips_lesiones(filas):
    """Chips con los lesionados: rojo = fuera, amarillo = dudoso; con borde = jugador de rotación."""
    if not filas:
        return '<span>Sin bajas en el reporte</span>'
    esc = html.escape
    chips = []
    for x in filas:
        clase = "out" if x["p_juega"] == 0 else ("dud" if x["p_juega"] < 1 else "")
        rot = " rot" if x.get("rot") else ""
        mins = f" · {x['min']:.0f} min" if x.get("min") else ""
        chips.append(f'<span class="{clase}{rot}" title="{esc(str(x.get("detalle", "")))}">{esc(x["nombre"])} · {esc(x["estado"] or "?")}{mins}</span>')
    return "".join(chips)


def _simulacion_html(nombre, ctx, res, sel, extra=None):
    """Tarjeta de simulación: una caja por estadística, contexto del partido, autoanálisis y, si hay, tu línea de la tarjeta de arriba."""
    esc = html.escape
    extra = extra or {}
    if ctx["rival"]:
        sede = {"Local": " (de local)", "Visita": " (de visita)"}.get(ctx["sede"], "")
        fecha = f" · {h._fecha_bonita(ctx['fecha'])}" if ctx["fecha"] else ""
        origen = "próximo partido" if ctx["origen"] == "calendario" else "rival elegido"
        sub = f"{origen}: vs {esc(EQUIPOS_NBA.get(ctx['rival'], ctx['rival']))} ({esc(ctx['rival'])}){sede}{fecha}"
    else:
        sub = "no se encontró el próximo rival: se usa solo su forma reciente (elige un equipo arriba para simular contra él)"

    etiquetas_rol = ""
    if extra.get("activo"):
        titular = extra.get("titular")
        if titular is True:
            etiquetas_rol += '<span class="sm-tag v">✅ Titular confirmado</span>'
        elif titular is False:
            etiquetas_rol += '<span class="sm-tag">Saldría desde la banca (quinteto publicado)</span>'
        else:
            etiquetas_rol += f'<span class="sm-tag">Rol estimado: {esc(extra.get("rol", ""))} (quinteto aún no publicado)</span>'
        if extra.get("b2b_hoy") is not None:
            etiquetas_rol += f'<span class="sm-tag">{"Back-to-back" if extra["b2b_hoy"] else "Con descanso"}</span>'

    banner = ""
    if sel:
        clave, lado, linea, pct_hist, pct_sim = sel
        etq = {"PTS": "puntos", "REB": "rebotes", "AST": "asistencias", "REB+AST": "reb + ast", "PTS+REB": "pts + reb", "PTS+AST": "pts + ast", "P+R+A": "pts + reb + ast", "3PM": "triples",
               "STL": "robos", "BLK": "tapones", "MIN": "minutos", "DD": "doble-doble"}.get(clave, clave)
        lectura = "favorable" if pct_sim >= 60 else ("desfavorable" if pct_sim < 45 else "pareja")
        titulo_sel = (f"Tu mercado: {'Sí' if lado == 'Más de' else 'No'} {etq}" if clave == "DD"
                      else f"Tu línea: {lado} {linea:g} {etq}")
        banner = (f'<div class="sm-banner"><div><b>{esc(titulo_sel)}</b><br>'
                  f'<span>Simulación {pct_sim}% · historial de la tarjeta {pct_hist}%</span></div>'
                  f'<span class="sm-chip {"v" if pct_sim >= 60 else ("r" if pct_sim < 45 else "")}">Lectura {lectura}</span></div>')

    cajas = []
    for clave, titulo in SIM_STATS:
        r = res.get(clave)
        if not r:
            continue
        if clave == "DD":   # sí/no: se muestra la probabilidad, no un rango de valores
            p_si = round(100 * r["esperado"])
            chip_dd = "v" if p_si >= 55 else ("r" if p_si <= 45 else "")
            flecha_dd = {1: '<span class="sube">▲ en alza</span>', -1: '<span class="baja">▼ en baja</span>', 0: "● estable"}[r["tendencia"]]
            cajas.append(
                f'<div class="sm-c{" sel" if sel and sel[0] == clave else ""}"><small>{esc(titulo)}</small><b>{p_si}%</b>'
                f'<div class="sm-rango"><i style="left:0%;width:{p_si}%"></i></div>'
                f'<div class="sm-pie"><span>No {100 - p_si}%</span><span>probabilidad</span><span>Sí {p_si}%</span></div>'
                f'<span class="sm-chip {chip_dd}">Hace doble-doble: {p_si}%</span>'
                f'<div class="sm-ten">{flecha_dd}</div></div>')
            continue
        escala = max(r["p90"] * 1.15, r["esperado"] * 1.15, 1.0)
        izq = 100 * r["p10"] / escala
        ancho = max(100 * (r["p90"] - r["p10"]) / escala, 2)
        pct = _prob(r, r["linea"])
        chip = "v" if pct >= 55 else ("r" if pct <= 45 else "")
        flecha = {1: '<span class="sube">▲ en alza</span>', -1: '<span class="baja">▼ en baja</span>', 0: "● estable"}[r["tendencia"]]
        rival_txt = ""
        if r["vs_media"] is not None:
            dif = r["vs_media"] - r["media"]
            rival_txt = f' · vs {esc(ctx["rival"])}: {h._fmt(r["vs_media"])} ({"+" if dif >= 0 else ""}{h._fmt(dif)})'
        ctx_aj = r["aj_comp"] + r["aj_b2b"] + r["aj_riv_les"]
        ajuste_txt = f' · contexto {"+" if ctx_aj >= 0 else ""}{h._fmt(ctx_aj)}' if extra.get("activo") and abs(ctx_aj) >= 0.05 else ""
        cajas.append(
            f'<div class="sm-c{" sel" if sel and sel[0] == clave else ""}"><small>{esc(titulo)}</small><b>{h._fmt(r["esperado"])}</b>'
            f'<div class="sm-rango"><i style="left:{izq:.1f}%;width:{ancho:.1f}%"></i><em style="left:{100 * r["esperado"] / escala:.1f}%"></em></div>'
            f'<div class="sm-pie"><span>{r["p10"]:g}</span><span>rango 80%</span><span>{r["p90"]:g}</span></div>'
            f'<span class="sm-chip {chip}">Más de {r["linea"]:g}: {pct}%</span>'
            f'<div class="sm-ten">{flecha}{rival_txt}{ajuste_txt}</div></div>')

    # ---- Lesiones y contexto ----
    bloque_ctx = ""
    if extra.get("activo"):
        rival_rotulo = f" ({esc(ctx['rival'])})" if ctx["rival"] else ""
        bloque_ctx = (f'<div class="sm-sec">Bajas de su equipo</div><div class="sm-les">{_chips_lesiones(extra.get("propios"))}</div>'
                      f'<div class="sm-sec">Bajas del rival{rival_rotulo}</div>'
                      f'<div class="sm-les">{_chips_lesiones(extra.get("rival")) if ctx["rival"] else "<span>Sin rival definido</span>"}</div>')

    # ---- Autoanálisis en palabras ----
    notas = []
    nombres_stat = dict(SIM_STATS)
    alza = [nombres_stat[c] for c, _ in SIM_STATS if res.get(c) and res[c]["tendencia"] == 1]
    baja = [nombres_stat[c] for c, _ in SIM_STATS if res.get(c) and res[c]["tendencia"] == -1]
    if alza:
        notas.append(f"En alza (últimos 5 partidos sobre sus 15 anteriores): {esc(', '.join(alza))}.")
    if baja:
        notas.append(f"En baja: {esc(', '.join(baja))}.")
    if not alza and not baja:
        notas.append("Su rendimiento reciente está estable en todas las estadísticas.")
    if extra.get("activo"):
        for t in extra.get("explicaciones", []):
            notas.append(esc(t))
        mp = res.get("MIN")
        if mp:
            notas.append(f"Minutos proyectados: {h._fmt(mp['esperado'])} (su promedio normal es {h._fmt(mp['media'])}).")
        if extra.get("factor_rival", 1.0) > 1.0:
            notas.append(f'<span class="sm-est">Estimado: el rival tiene bajas de rotación; se sube su producción esperada cerca de '
                         f'{(extra["factor_rival"] - 1) * 100:.0f}% en puntos, rebotes, asistencias y triples (ajuste aproximado, no sale de datos).</span>')
        if extra.get("sin_reporte"):
            notas.append("No se pudo leer el reporte de lesiones de ESPN: la simulación no incluye bajas.")
    if ctx["rival"]:
        mejores = [(c, res[c]["vs_media"] - res[c]["media"]) for c in ("PTS", "REB", "AST") if res.get(c) and res[c]["vs_n"] >= 2]
        for c, dif in mejores:
            base = max(res[c]["media"], 1)
            if abs(dif) >= 0.1 * base:
                notas.append(f"Contra {esc(ctx['rival'])} rinde {'más' if dif > 0 else 'menos'} en {esc(nombres_stat[c].lower())}: "
                             f"{h._fmt(res[c]['vs_media'])} de promedio en {res[c]['vs_n']} partidos frente a {h._fmt(res[c]['media'])} normal.")
        pocos = max((res[c]["vs_n"] for c in ("PTS", "REB", "AST") if res.get(c)), default=0)
        if pocos < 3:
            notas.append(f"Hay pocos partidos contra {esc(ctx['rival'])} ({pocos}); el ajuste por rival pesa poco. Agrega más temporadas arriba para mejorarlo.")
    regulares = sorted(((res[c]["cv"], c) for c in ("PTS", "REB", "AST") if res.get(c)))
    if regulares:
        notas.append(f"Es más regular en {esc(nombres_stat[regulares[0][1]].lower())} y más irregular en {esc(nombres_stat[regulares[-1][1]].lower())}.")
    n = max(r["n"] for r in res.values())
    notas.append(f"Base de cálculo: {n} partidos de las temporadas elegidas, {SIM_DRAWS:,} partidos simulados por estadística.".replace(",", "."))
    lista = "".join(f"<li>{t}</li>" for t in notas)

    aviso = ("Estimación estadística con su historial y el reporte de lesiones de ESPN; no es una predicción segura. "
             "Las bajas pueden cambiar hasta minutos antes del partido, y ESPN no publica los quintetos ni el plan de minutos del entrenador de antemano.")
    return (f'<div class="sm-wrap"><div class="sm-t">🔮 Simulación · {esc(nombre)}</div><div class="sm-s">{sub}</div>{etiquetas_rol}{banner}'
            f'<div class="sm-grid">{"".join(cajas)}</div>{bloque_ctx}<ul class="sm-nota">{lista}</ul>'
            f'<div class="sm-aviso">{aviso}</div></div>')


def _preparar_simulacion(idx, pid, equipo, hist, rival_elegido, temporadas, playoffs):
    """Calcula la simulación del próximo partido ANTES de dibujar la tarjeta, para que el encabezado de la tarjeta y el panel
    de debajo usen exactamente los mismos números. Devuelve {"ctx", "res", "extra", "fallo"}."""
    ctx = _contexto_rival(equipo, rival_elegido)
    usar = st.session_state.get(f"sim_ctx_{idx}", True)      # el interruptor se dibuja más abajo; su valor ya está en el estado
    extra = {"activo": False}
    parametros = {}
    fallo = False
    if usar:
        try:
            with st.spinner("Revisando lesiones y contexto del partido..."):
                cp = _contexto_partido(pid, equipo, hist, ctx, temporadas, playoffs)
            extra = {"activo": True, "propios": cp["propios"], "rival": cp["rival"], "explicaciones": cp["explicaciones"],
                     "rol": cp["rol"], "titular": cp["titular"], "b2b_hoy": cp["b2b_hoy"], "factor_rival": cp["factor_rival"],
                     "sin_reporte": not _lesiones()}
            parametros = {"companeros": cp["companeros"], "b2b_hoy": cp["b2b_hoy"], "factor_rival": cp["factor_rival"]}
        except Exception:  # noqa: BLE001 - si el contexto falla, la simulación sigue sin él
            extra = {"activo": False}
            fallo = True
    res = {}
    for clave, _ in SIM_STATS:
        semilla = zlib.crc32(f"{pid}|{clave}|{ctx['rival']}|{ctx['sede']}".encode())
        r = simular_estadistica(hist, clave, ctx["rival"], ctx["sede"], semilla, **parametros)
        if r:
            res[clave] = r
    return {"ctx": ctx, "res": res, "extra": extra, "fallo": fallo}


def _pct_simulacion(prep):
    """Función que la tarjeta llama con (estadística, línea, lado «Más de») y devuelve el % simulado, o None si no hay simulación."""
    res = prep["res"]

    def pct(stat, linea, mas):
        return _prob(res[stat], float(linea), bool(mas)) if stat in res else None
    return pct


def _mostrar_simulacion(idx, nombre, hist_tarjeta, prep):
    """Dibuja el autoanálisis del próximo partido (justo debajo de la tarjeta de línea) con lo ya calculado en _preparar_simulacion."""
    st.toggle("Considerar lesiones, quinteto, minutos y descanso", True, key=f"sim_ctx_{idx}",
              help="Suma al cálculo las bajas de su equipo y del rival, lo que rinde el jugador sin sus compañeros ausentes, "
                   "los minutos y si juega en back-to-back. Desactívalo para ver solo su historial.")
    ctx, res, extra = prep["ctx"], prep["res"], prep["extra"]
    if prep["fallo"]:
        st.caption("No se pudo cargar el contexto del partido (lesiones/descanso); se muestra la simulación solo con su historial.")
    if not res:
        st.caption("Todavía no hay suficientes partidos (mínimo 5) para simular el próximo partido.")
        return
    sel = None
    clave = st.session_state.get(f"fl_{idx}_stat")      # la estadística, el lado y la línea que tienes en la tarjeta
    if clave in res:
        lado = st.session_state.get(f"fl_{idx}_lado", "Más de")
        linea = st.session_state.get(f"fl_{idx}_linea_{clave}")
        if linea is not None:
            mas = lado == "Más de"
            valores = [g.get(clave) or 0 for g in hist_tarjeta[:10]]
            sel = (clave, lado, float(linea), ficha_linea.evaluar(valores, float(linea), mas)[3], _prob(res[clave], float(linea), mas))
    st.markdown(CSS_SIM, unsafe_allow_html=True)   # aparte del HTML: la app oculta los bloques que traen <style>
    st.markdown(_simulacion_html(nombre, ctx, res, sel, extra), unsafe_allow_html=True)


def _texto_equipo(a):
    return f"{EQUIPOS_NBA.get(a, a)} ({a})"


def _opciones_rival(hist):
    """Siglas de los 30 equipos (más cualquier otra que aparezca en el historial), ordenadas por nombre; \"\" = todos."""
    siglas = set(EQUIPOS_NBA) | {str(g.get("rival")).upper() for g in hist if g.get("rival")}
    return [""] + sorted(siglas, key=lambda a: EQUIPOS_NBA.get(a, a))


# Estilo del buscador de la tarjeta: caja oscura, borde claro, lupa a la izquierda y sin flecha (solo el buscador del jugador).
_LUPA = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='22' height='22' viewBox='0 0 24 24' fill='none' "
         "stroke='%23c7cbd6' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='11' cy='11' r='7.5'/%3E"
         "%3Cpath d='M21 21l-4.3-4.3'/%3E%3C/svg%3E")
_SEL_BUSCADOR = '[data-testid="stMain"] [class*="st-key-jug_busca_linea_"] [data-baseweb="select"]'
_CSS_BUSCADOR = ("<style>"
                 f'{_SEL_BUSCADOR} > div{{background-color:#141416 !important;background-image:url("{_LUPA}") !important;'
                 'background-repeat:no-repeat !important;background-position:16px center !important;background-size:20px !important;'
                 'border:1.5px solid rgba(255,255,255,.88) !important;border-radius:15px !important;min-height:50px !important;'
                 'padding-left:44px !important;box-shadow:none !important;transition:border-color .15s,box-shadow .15s}'
                 f'{_SEL_BUSCADOR} > div:focus-within{{border-color:#fff !important;box-shadow:0 0 0 3px rgba(255,255,255,.14) !important}}'
                 f'{_SEL_BUSCADOR} input::placeholder{{color:rgba(255,255,255,.6) !important;opacity:1 !important}}'
                 f'{_SEL_BUSCADOR} svg[title="open"]{{display:none !important}}'
                 "</style>")


def _poner_proximo_rival(idx, equipo, opciones):
    """Callback del botón «Próximo rival»: deja en «Contra el equipo» al próximo rival del calendario de su equipo."""
    prox = _proximo_partido(equipo)
    rival = (prox or {}).get("rival", "")
    if rival in opciones:
        st.session_state[f"jug_vs_{idx}"] = rival
        st.session_state.pop(f"jug_sin_prox_{idx}", None)
    else:
        st.session_state[f"jug_sin_prox_{idx}"] = True


def _volver_a_todos(idx):
    """Callback del botón de retroceso: quita el rival elegido y vuelve a «Todos los equipos»."""
    st.session_state[f"jug_vs_{idx}"] = ""
    st.session_state.pop(f"jug_sin_prox_{idx}", None)


def _buscador_linea(por_id, elegidos, idx, opciones_rival, equipo=None):
    """Lo que va dentro de la tarjeta de línea: buscador de jugadores + selector de equipo rival, en una sola fila.

    Las claves usan la POSICIÓN (no el jugador): al quitar o cambiar al jugador, la estadística, el lado y la línea se mantienen."""
    st.markdown(_CSS_BUSCADOR, unsafe_allow_html=True)
    c1, c2 = st.columns([3, 2])
    with c1:
        _buscador_rapido(por_id, elegidos, f"linea_{idx}", idx)
    with c2:
        st.selectbox("Contra el equipo", opciones_rival, key=f"jug_vs_{idx}", label_visibility="collapsed",
                     format_func=lambda a: "Todos los equipos" if not a else _texto_equipo(a))
        if equipo:
            con_rival = bool(st.session_state.get(f"jug_vs_{idx}"))      # con un rival elegido aparece, al lado, el botón para volver a todos
            b_prox, b_atras = st.columns([3, 2], gap="small") if con_rival else (st.container(), None)
            with b_prox:
                st.button("⏭️ Próximo rival", key=f"jug_prox_{idx}", use_container_width=True, on_click=_poner_proximo_rival,
                          args=(idx, equipo, opciones_rival), help="Elige al instante el próximo rival de su equipo según el calendario.")
            if b_atras is not None:
                with b_atras:
                    st.button("↩️ Todos", key=f"jug_todos_{idx}", use_container_width=True, on_click=_volver_a_todos, args=(idx,),
                              help="Quita el rival elegido y vuelve a «Todos los equipos».")
            if st.session_state.get(f"jug_sin_prox_{idx}"):
                st.caption("No encontré un próximo partido en el calendario.")


# ----- Contexto del partido y próximo rival para la tarjeta de línea (ficha_linea.render) -----
# Estadísticas que se dibujan en la tarjeta de línea (DD = doble-doble, 1/0 por partido; la línea fija es 0.5: «Más de» = Sí)
STATS_TARJETA = ("PTS", "REB", "AST", "REB+AST", "PTS+REB", "PTS+AST", "P+R+A", "DD", "3PM", "STL", "BLK")
_COMBINADAS_FR = {"REB+AST": ("REB", "AST"), "PTS+REB": ("PTS", "REB"), "PTS+AST": ("PTS", "AST"), "P+R+A": ("PTS", "REB", "AST"),
                  "DD": ("PTS", "REB", "AST")}   # DD: aproximación con lo que el rival concede en las tres categorías principales


@st.cache_data(ttl=3600, show_spinner=False)
def _titulares_partidos(pid, eventos):
    """{evento: True/False} = si el jugador abrió ese partido, leído de los box scores (nba_extra; se guardan en disco, así que
    cada partido se descarga una sola vez). El registro de partidos de ESPN no trae este dato. Los partidos cuyo box score no se
    pueda leer simplemente no aparecen. {} si falla todo."""
    try:
        import nba_extra
        cajas, _ = nba_extra.cargar_cajas([str(e) for e in eventos])
    except Exception:  # noqa: BLE001 - el rol es un extra: sin él la tarjeta sale igual (sin ese filtro)
        return {}
    out = {}
    for ev, caja in cajas.items():
        for j in caja.get("jugadores", []):
            if str(j.get("id")) == str(pid):
                out[str(ev)] = bool(j.get("Titular"))
                break
    return out


_SUFIJOS = ("jr", "sr", "ii", "iii", "iv")


def _apellido(nombre):
    """«Jaren Jackson Jr.» -> «Jackson»; «Nikola Jokić» -> «Jokić»."""
    partes = str(nombre or "?").replace(".", "").split()
    return partes[-2] if len(partes) > 1 and partes[-1].lower() in _SUFIJOS else partes[-1]


@st.cache_data(ttl=3600, show_spinner=False)
def _titulares_equipo(pid, eventos):
    """{evento: {"todos": bool, "faltan": [apellidos]}}: si en ese partido jugaron los 5 titulares habituales de su equipo.

    Los habituales son los 5 que más partidos abrieron en la ventana (con al menos 3). «Jugó» = minutos > 0 en el box score.
    {} si no se pueden leer los box scores o no hay 5 titulares claros; los partidos en que él no aparece no traen dato."""
    try:
        import nba_extra
        cajas, _ = nba_extra.cargar_cajas([str(e) for e in eventos])
    except Exception:  # noqa: BLE001 - es un extra del tooltip
        return {}

    def minutos(x):
        try:
            return float(x.get("MIN") or 0)
        except (TypeError, ValueError):
            return 0.0
    mias = {}
    for ev, caja in cajas.items():
        filas = caja.get("jugadores", [])
        yo = next((x for x in filas if str(x.get("id")) == str(pid)), None)
        if yo is not None:
            tid = str(yo.get("team_id"))
            mias[str(ev)] = (tid, [x for x in filas if str(x.get("team_id")) == tid])
    ult = next((mias[str(e)][0] for e in reversed(eventos) if str(e) in mias), None)    # su equipo en el partido más reciente
    cuenta, nombres = {}, {}
    for tid, filas in mias.values():
        if tid == ult:
            for x in filas:
                i = str(x.get("id"))
                nombres[i] = x.get("Jugador", "")
                cuenta[i] = cuenta.get(i, 0) + bool(x.get("Titular"))
    habituales = [i for i, n in sorted(cuenta.items(), key=lambda kv: -kv[1])[:5] if n >= 3]
    if len(habituales) < 5:
        return {}
    out = {}
    for ev, (tid, filas) in mias.items():
        if tid == ult:
            jugaron = {str(x.get("id")) for x in filas if minutos(x) > 0}
            faltan = [_apellido(nombres[i]) for i in habituales if i not in jugaron]
            out[ev] = {"todos": not faltan, "faltan": faltan,
                       "faltan_nombres": [nombres[i] for i in habituales if i not in jugaron]}      # nombre completo, para «Sin Trae Young»
    return out


def _titulares_con_aviso(pid, juegos):
    """Envoltorio de _titulares_partidos con aviso de carga (la primera vez baja varios box scores). {} si falla."""
    eventos = tuple(str(g.get("event")) for g in juegos if g.get("event"))
    if not eventos or pid is None:
        return {}
    try:
        with st.spinner("Leyendo titularidades de los últimos partidos…"):
            return _titulares_partidos(str(pid), eventos)
    except Exception:  # noqa: BLE001
        return {}


def _partidos_contexto(juegos, titulares=None):
    """Lo que `detalles` no trae y la tarjeta usa para sus filtros: diferencia final del equipo («paliza») y si fue titular.

    `juegos` va del más antiguo al más reciente; `titulares` = {evento: bool} (ver _titulares_partidos). Si un partido no está
    ahí, queda en None, y si ninguno lo está la tarjeta no ofrece el filtro de rol. Sede, descanso, resultado y minutos ya
    viajan en `detalles`, y la tarjeta los une con esto."""
    titulares = titulares or {}
    out = []
    for g in juegos:
        mios, rival = _marcador(g)
        tit = titulares.get(str(g.get("event")))
        out.append({"margen": None if mios is None else mios - rival, "titular": tit})
    return out


@st.cache_data(ttl=300, show_spinner=False)
def _datos_rival(equipo, rival, sede, fecha, jugador):
    """Del próximo rival: lo que concede (factor por estadística), su ritmo y las bajas de ambos equipos. None si no se puede.

    Reutiliza el pronóstico de «Próximos» (nba_hoy._pronostico, ya con caché) y las bajas de ficha_equipos. Con la sede
    desconocida (rival elegido a mano sin partido en el calendario) solo se muestran las bajas."""
    import ficha_equipos as fe
    import nba_hoy
    alias = nba_hoy._ALIAS_ABREV
    inverso = {v: k for k, v in alias.items()}
    equipos = fe._equipos()

    def buscar(ab):
        ab = str(ab).upper()
        cand = {ab, alias.get(ab, ab), inverso.get(ab, ab)}
        return next((e for e in equipos if str(e.get("abbr", "")).upper() in cand), None)

    e_riv, e_mio = buscar(rival), buscar(equipo)
    if not e_riv:
        return None
    pr = None
    if sede in ("Local", "Visita") and e_mio:
        loc, vis = (e_mio["id"], e_riv["id"]) if sede == "Local" else (e_riv["id"], e_mio["id"])
        try:
            pr = nba_hoy._pronostico(loc, vis, fecha or None)
        except Exception:  # noqa: BLE001 - sin pronóstico seguimos con las bajas
            pr = None
    if pr:
        local = sede == "Local"
        bajas_riv = pr.get("raw_bajas_v" if local else "raw_bajas_l")
        bajas_eq = pr.get("raw_bajas_l" if local else "raw_bajas_v")
        rit = pr.get("ritmo")
        fr = pr.get("fr_l" if local else "fr_v") or {}
        ritmo = {"valor": rit["pos"], "liga": nba_hoy._RITMO_LIGA, "nota": rit["cat"]} if rit else None
    else:
        fr, ritmo = {}, None
        bajas_riv = fe._bajas_hoy(e_riv["id"], e_riv["nombre"])
        bajas_eq = fe._bajas_hoy(e_mio["id"], e_mio["nombre"]) if e_mio else None
    propias = [b for b in (bajas_eq or []) if str(b.get("Jugador", "")).strip().lower() != str(jugador).strip().lower()]
    return {"fr": fr, "ritmo": ritmo, "bajas": list(bajas_riv or []), "bajas_equipo": propias,
            "margen_local": pr.get("margen") if pr else None}


def _factor_stat(fr, stat, series):
    """Factor de lo que el rival concede de `stat` (1.0 = en la media). Las combinadas se pesan por lo que aporta cada parte."""
    if stat in fr:
        return fr[stat]
    comp = _COMBINADAS_FR.get(stat)
    if comp and all(c in fr for c in comp):
        pesos = [sum(series.get(c) or [0]) / max(len(series.get(c) or [0]), 1) for c in comp]
        if sum(pesos) > 0:
            return sum(p * fr[c] for p, c in zip(pesos, comp)) / sum(pesos)
    return None


def _riesgo_paliza(equipo, ctx, margen_modelo):
    """Riesgo de que el próximo partido se decida por 15+ puntos (los titulares juegan menos en el último cuarto).

    Parte del margen del modelo (local − visita) y, si ESPN ya publicó el hándicap, lo mezcla con el del mercado igual que
    «Próximos». Devuelve {prob, margen, fav, mercado, handicap, umbral, alto} o None si falta la sede o el margen."""
    if ctx.get("sede") not in ("Local", "Visita") or margen_modelo is None:
        return None
    import favoritos_datos as fd
    import nba
    import nba_hoy
    m, mercado, txt = float(margen_modelo), False, None
    try:
        if ctx.get("evento") and ctx.get("fecha"):
            dia = str(ctx["fecha"])[:10].replace("-", "")      # el marcador de ESPN se agrupa por día en hora del Este
            j = next((g for g in nba.scoreboard(dia) if str(g.get("id")) == str(ctx["evento"])), None)
            esp = fd.spread_local(j.get("linea_txt"), j["local"]["abrev"]) if j else None
            if esp is not None:
                m = (1 - nba_hoy._PESO_MERCADO) * m + nba_hoy._PESO_MERCADO * (-esp)
                mercado, txt = True, j.get("linea_txt")
    except Exception:  # noqa: BLE001 - sin hándicap se queda con el modelo
        pass
    m_eq = m if ctx["sede"] == "Local" else -m
    return {"prob": nba_hoy._prob_paliza(m), "margen": abs(m), "fav": equipo if m_eq > 0 else ctx["rival"],
            "mercado": mercado, "handicap": txt, "umbral": nba_hoy._MARGEN_PALIZA, "alto": nba_hoy._AVISO_PALIZA}


def _proximo_rival(nombre, equipo, ctx, series):
    """`proximo` para ficha_linea.render: rival, lo que concede de cada estadística, su ritmo y las bajas (Out y Day-To-Day)."""
    if not ctx.get("rival"):
        return None
    try:
        with st.spinner("Revisando al próximo rival..."):
            d = _datos_rival(equipo, ctx["rival"], ctx.get("sede"), ctx.get("fecha"), nombre)
    except Exception:  # noqa: BLE001 - el rival es un extra: si falla, la tarjeta sale igual
        return None
    if not d:
        return None
    concede = {}
    for stat in series:
        f = _factor_stat(d["fr"], stat, series)
        if f is not None:
            concede[stat] = {"valor": (f - 1) * 100, "rel": True}
    return {"rival": ctx["rival"], "sede": {"Local": "vs", "Visita": "@"}.get(ctx.get("sede"), ""),
            "concede": concede, "ritmo": d["ritmo"], "bajas": d["bajas"], "bajas_equipo": d["bajas_equipo"],
            "paliza": _riesgo_paliza(equipo, ctx, d.get("margen_local"))}


def _ficha_vacia(por_id):
    """Tarjeta sin jugador: silueta desconocida y todo en 0. Mantiene el buscador y los controles para elegir otro."""
    opciones = [""] + sorted(EQUIPOS_NBA, key=lambda a: EQUIPOS_NBA[a])
    series = {c: [0.0] * 10 for c in STATS_TARJETA}
    ficha_linea.render(nombre="Elige un jugador", foto_url=ficha_linea.SILUETA, contexto="sin partidos · todo en 0",
                       series=series, key="fl_0", buscador=lambda: _buscador_linea(por_id, [], 0, opciones))


def _abrir_enlace(por_id):
    """Deja puestos el jugador, la estadística y la línea que trae la dirección (?jug=id-estadística-línea): es el botón «Ver» de
    «Mejores picks de jugadores» (nba_hoy._url_estadistica). Se lee una vez por sesión; al cambiar de jugador se quita."""
    ss, qp = st.session_state, st.query_params
    m = re.fullmatch(r"(\d+)-(\w+)-(\d{1,2}\.5)", qp.get("jug", ""))
    if not m:
        return
    pid, stat, linea = m.groups()
    if not ss.get("jug_url_leida"):
        ss["jug_url_leida"] = True
        if pid in por_id and stat in STATS_TARJETA:
            ss["jug_elegidos"], ss["fl_0_stat"], ss[f"fl_0_linea_{stat}"] = [pid], stat, float(linea)
    elif ss.get("jug_elegidos") != [pid]:
        del qp["jug"]


def render():
    import nba_cara     # aquí y no arriba: nba_cara usa este módulo

    nba_cara.css()
    st.title("Jugadores")
    st.caption("Analiza la línea de un jugador o ponlo frente a frente con otros tres.")

    try:
        jugadores = h._jugadores()
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo cargar la lista de jugadores ({type(e).__name__}). Revisa la sección Diagnóstico.")
        return
    if not jugadores:
        st.warning("No se encontraron jugadores.")
        return

    por_id = {j["id"]: j for j in jugadores}
    _abrir_enlace(por_id)
    ids = _orden_favoritos(por_id)
    # rostros y resaltado en la lista de todos los buscadores de jugadores + escudos en el selector de equipo
    h.rostros_en_buscadores(por_id, extra={_texto_equipo(a): _url_escudo_nba(a) for a in EQUIPOS_NBA})

    hoy = date.today()
    actual = hoy.year + (1 if hoy.month >= 10 else 0)
    opciones = list(range(actual, actual - 6, -1))
    c1, c2 = st.container(key="jug_filtros").columns([4, 1], vertical_alignment="bottom")
    temporadas = c1.multiselect("Temporadas", opciones, default=opciones[:2], format_func=_etiqueta_temporada,
                                key="jug_temporadas", help="Más temporadas = más partidos, pero tarda un poco más en cargar.")
    playoffs = c2.toggle("Incluir playoffs", True, key="jug_playoffs")

    # Espacio FIJO para avisos y carga, y pestañas SIEMPRE las mismas y en el mismo sitio: así, al activar un filtro o
    # quitar al jugador, no aparecen ni desaparecen elementos encima de las pestañas (si eso cambia, Streamlit las
    # reinicia y te devuelve a la primera). Las pestañas se crean ya; su contenido se llena más abajo.
    avisos = st.container()
    tab_linea, tab_part = st.tabs(["🎯 Línea y tendencia", "⚔️ Cara a cara y partidos"])

    # El buscador de jugadores (hasta 4, para compararlos) vive en la pestaña de partidos
    with tab_part, st.container(key="jug_selector"):
        elegidos = st.multiselect("¿A quién quieres comparar? (hasta 4 jugadores)", ids, max_selections=4,
                                  format_func=_fmt_jugador(por_id),
                                  placeholder="Escribe un nombre para buscar...", key="jug_elegidos")
        _carpeta_favoritos(por_id, elegidos)

    if not elegidos:
        with tab_linea:
            _ficha_vacia(por_id)
        with tab_part:
            st.info("Elige al menos un jugador para ver sus partidos.")
        return
    if not temporadas:
        avisos.warning("Elige al menos una temporada.")
        return

    with avisos:
        with st.spinner("Cargando partidos..."):
            historiales = [_historial_ordenado(i, temporadas, playoffs) for i in elegidos]
    nombres = [por_id[i]["nombre"] for i in elegidos]
    equipos = [por_id[i]["equipo"] for i in elegidos]

    sin_datos = [n for n, hist in zip(nombres, historiales) if not hist]
    if sin_datos:
        avisos.warning("Sin partidos en las temporadas elegidas para: " + ", ".join(sin_datos) + ".")
    if all(not hist for hist in historiales):
        return

    # ---- Cara a cara y partidos (primero: no espera a la simulación y los cuartos de la otra pestaña) ----
    with tab_part:
        nba_cara.pestanas([{"id": i, "nombre": n, "equipo": e, "color": COLORES[k % len(COLORES)]}
                           for k, (i, n, e) in enumerate(zip(elegidos, nombres, equipos))], historiales)

    # ---- Línea y tendencia (tarjeta "más de / menos de" + historial completo de cada jugador) ----
    with tab_linea:
        pest_linea = st.tabs([f"👤 {n}" for n in nombres]) if len(nombres) > 1 else [st.container()]
        for idx, (pest, n, eq, hist, pid) in enumerate(zip(pest_linea, nombres, equipos, historiales, elegidos)):
            with pest:
                opciones_rival = _opciones_rival(hist)
                clave_vs = f"jug_vs_{idx}"
                if st.session_state.get(clave_vs, "") not in opciones_rival:
                    st.session_state[clave_vs] = ""
                rival_sel = st.session_state.get(clave_vs, "")
                hist_vs = _solo_contra([hist], rival_sel)[0]     # solo partidos contra ese equipo (o todos)
                buscador = lambda idx=idx, o=opciones_rival, e=eq: _buscador_linea(por_id, elegidos, idx, o, e)
                ultimos = list(reversed(hist_vs[:20]))       # del más antiguo al más reciente (izquierda → derecha)
                if not ultimos:
                    # Misma tarjeta (misma clave) con todo en 0: así no desaparece ni se reinicia al elegir un rival sin partidos
                    ficha_linea.render(
                        nombre=n,
                        foto_url=f"https://a.espncdn.com/i/headshots/nba/players/full/{pid}.png",
                        contexto=f"{eq} · sin partidos" + (f" contra {rival_sel}" if rival_sel else "") + " · todo en 0",
                        series={c: [0.0] * 10 for c in STATS_TARJETA},
                        rivales=None, key=f"fl_{idx}", buscador=buscador,
                        logo_equipo=_url_escudo_nba(eq))
                    if rival_sel:
                        st.info(f"{n} no jugó contra {EQUIPOS_NBA.get(rival_sel, rival_sel)} en las temporadas elegidas. "
                                "Prueba agregando más temporadas.")
                    else:
                        st.info("Sin partidos en las temporadas elegidas.")
                    continue
                series = {c: [g.get(c) or 0 for g in ultimos] for c in STATS_TARJETA
                          if any(g.get(c) is not None for g in ultimos)}
                rivales = [f'{"vs" if g.get("sede") == "Local" else "@"} {g.get("rival", "?")}' for g in ultimos]
                contexto = eq + (f" · {_bio_texto(pid)}" if _bio_texto(pid) else "") + (f" · contra {rival_sel}" if rival_sel else "")   # la tarjeta añade «últimos N partidos» según la ventana
                # La simulación se calcula antes de la tarjeta: su % aparece junto al del historial en el encabezado
                prep_sim = _preparar_simulacion(idx, pid, eq, hist, rival_sel, temporadas, playoffs)
                descansos = _descanso_por_partido(hist)     # del historial completo: el filtro por rival no rompe el «día anterior»
                detalles_tt = [_detalle_partido(g, descansos, eq) for g in ultimos]
                try:        # ¿jugaron los 5 titulares habituales? (extra del tooltip: si falla, sale sin esa línea)
                    with st.spinner("Revisando los titulares de cada partido…"):
                        tit_eq = _titulares_equipo(str(pid), tuple(str(g.get("event")) for g in ultimos if g.get("event")))
                    for g_tt, d_tt in zip(ultimos, detalles_tt):
                        if tit_eq.get(str(g_tt.get("event"))):
                            d_tt["titulares"] = tit_eq[str(g_tt.get("event"))]
                except Exception:  # noqa: BLE001
                    pass
                with st.spinner("Cargando lo de cada cuarto..."):
                    for g_tt, d_tt, (c_tt, t_tt) in zip(ultimos, detalles_tt, _cuartos_de_partidos(pid, ultimos)):
                        d_tt["cuartos"] = c_tt
                        d_tt["tiempos"] = _tiempos_nba(_por_cuarto(_CAMBIOS.get(g_tt.get("event")), g_tt.get("id_jugador") or pid, g_tt), c_tt)
                        if t_tt:
                            d_tt["notas"] = {"AST": nota_companeros(*t_tt)}
                ficha_linea.render(
                    nombre=n,
                    foto_url=f"https://a.espncdn.com/i/headshots/nba/players/full/{pid}.png",
                    contexto=contexto,
                    series=series, rivales=rivales, key=f"fl_{idx}",
                    buscador=buscador, escudo=_url_escudo_nba, logo_equipo=_url_escudo_nba(eq),
                    ultimos=20, ventanas=(5, 10, 15, 20),
                    historico={c: [float(g.get(c) or 0) for g in reversed(hist_vs)] for c in series},
                    simulacion=_pct_simulacion(prep_sim),
                    detalles=detalles_tt,
                    partidos=_partidos_contexto(ultimos, _titulares_con_aviso(pid, ultimos)),
                    proximo=_proximo_rival(n, eq, prep_sim["ctx"], series))
                if rival_sel and len(ultimos) < 10:
                    st.caption(f"Solo hay {len(ultimos)} partido(s) de {n} contra {EQUIPOS_NBA.get(rival_sel, rival_sel)} "
                               "en las temporadas elegidas; agrega más temporadas arriba para tener más muestra.")
                _mostrar_simulacion(idx, n, hist_vs, prep_sim)
                with st.expander("📏 Historial completo contra una línea (con medias móviles)"):
                    clave_h = st.selectbox("Estadística", _claves(), key=f"jug_hist_{pid}",
                                           format_func=lambda c: NOMBRES[c])
                    graficos.mostrar_jugador_vs_linea(hist_vs, clave_h, NOMBRES[clave_h], f"jug_{pid}_{clave_h}_{rival_sel}", nombre=n)
