"""Tenis · datos: calendario y marcadores de ESPN, historial de partidos y calificaciones al día.

tenis_base/ trae el historial hasta diciembre de 2026 ya calculado (un arranque rápido). Al abrir la app se suman los partidos nuevos:
los de TennisMyLife (con estadísticas de saque) y los de ESPN (que llegan antes e incluyen los WTA 125 y las fases previas).
"""
import gzip
import io
import json
import logging
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import selecciones
import tenis_modelo as tm
from common import ZONA, get_bytes, get_json

log = logging.getLogger(__name__)
BASE = Path(__file__).parent / "tenis_base"
CIRCUITOS = ("ATP", "WTA")
MARCADOR = "https://site.api.espn.com/apis/site/v2/sports/tennis/{t}/scoreboard"
RANKING = "https://site.api.espn.com/apis/site/v2/sports/tennis/{t}/rankings"
FOTO = "https://a.espncdn.com/i/headshots/tennis/players/full/{i}.png"
FOTO_CHICA = "https://a.espncdn.com/combiner/i?img=/i/headshots/tennis/players/full/{i}.png&w=130&h=95"
TML = "https://stats.tennismylife.org/data/"
_SUP = {"Hard": "Dura", "Clay": "Arcilla", "Grass": "Césped", "Carpet": "Dura"}
_RONDAS = {"Qualifying 1st Round": "Previa, 1.ª ronda", "Qualifying 2nd Round": "Previa, 2.ª ronda", "Qualifying Final": "Final de la previa",
           "Round 1": "1.ª ronda", "Round 2": "2.ª ronda", "Round 3": "3.ª ronda", "Round 4": "4.ª ronda", "Group Stage": "Fase de grupos",
           "Quarterfinal": "Cuartos de final", "Semifinal": "Semifinal", "Final": "Final", "Bronze Medal Match": "Por el bronce",
           "Gold Medal Match": "Por el oro", "QF": "Cuartos de final", "SF": "Semifinal", "F": "Final", "RR": "Fase de grupos", "R128": "1.ª ronda",
           "R64": "R64", "R32": "R32", "R16": "Octavos", "Q1": "Previa", "Q2": "Previa", "Q3": "Previa", "Q4": "Previa", "BR": "Por el bronce"}
_PAISES = {"USA": "EE. UU.", "Czechia": "Chequia", "Monaco": "Mónaco", "Great Britain": "Gran Bretaña", "Korea": "Corea del Sur",
           "Türkiye": "Turquía", "Chinese Taipei": "Taiwán", "Ireland": "Irlanda"}      # los que ESPN nombra distinto que selecciones.py
_RAROS = re.compile(r"next ?gen", re.I)      # sets a 4 games: ni entran al historial ni llevan picks
_COLS = {"w": ("wa", "wd", "wp", "wg", "wb", "wf"), "l": ("la", "ld", "lp", "lg", "lb", "lf")}
_VERSION = 1


# ---------------------------------------------------------------------------
# Nombres
# ---------------------------------------------------------------------------
def clave(nombre):
    """Nombre sin tildes ni orden: «Zhang Shuai» y «Shuai Zhang» son la misma jugadora."""
    s = unicodedata.normalize("NFKD", str(nombre)).encode("ascii", "ignore").decode().lower()
    return " ".join(sorted(re.sub(r"[-.]", " ", s).replace("'", "").split()))


def pais(en):
    return _PAISES.get(en) or selecciones.nombre(en)


def ronda(r):
    return _RONDAS.get(str(r), str(r or ""))


# ---------------------------------------------------------------------------
# Historial
# ---------------------------------------------------------------------------
class Datos:
    """Todo lo de un circuito: calificaciones (`estado`), partidos (`t`, del más antiguo al más nuevo), nombres y torneos."""

    def __init__(self, tour, estado, t, base):
        self.tour, self.estado, self.t, self.alias, self.torneos = tour, estado, t, base["alias"], base["torneos"]
        self.nombres = dict(zip(base["claves"], base["nombres"]))
        self.acierto, self.corte = base["acierto"], base["corte"]
        self.agenda = {}      # {jugador: días exactos en que jugó hace poco} (ESPN; el historial a veces solo trae el inicio del torneo)

    def jugador(self, nombre):
        """Clave del jugador en el historial. Si el nombre no coincide, vale el único que comparte al menos dos palabras con él."""
        k = clave(nombre)
        k = self.alias.get(k, k)
        if k in self.estado.j or len(k.split()) < 2:
            return k
        p = set(k.split())
        parecidos = [q for q in self.estado.j if len(p & set(q.split())) >= 2 and (p <= set(q.split()) or set(q.split()) <= p)]
        return parecidos[0] if len(parecidos) == 1 else k

    def superficie(self, ev):
        """(superficie, nombre del torneo en el historial) por el número de torneo de ESPN; (None, None) si es nuevo."""
        return tuple(self.torneos.get(str(ev).split("-")[0]) or (None, None))

    def partidos(self, k, antes=None):
        """Partidos de un jugador, del más reciente al más antiguo: [{fecha, torneo, sup, ronda, mejor, gana, rival, sets, completo, saque…}]."""
        d = self.t[(self.t.w == k) | (self.t.l == k)]
        if antes is not None:
            d = d[d.f < pd.Timestamp(antes)]
        out = []
        for x in d.iloc[::-1].to_dict("records"):
            gana = x["w"] == k
            yo, el = ("w", "l") if gana else ("l", "w")
            sets = [tuple(map(int, s.split("-"))) for s in x["g"].split()]
            rival = x[el]
            out.append({"fecha": x["f"], "torneo": x["t"], "sup": x["s"], "ronda": x["r"], "mejor": x["m"], "nivel": x["n"], "gana": gana,
                        "clave": rival, "rival": self.nombres.get(rival, rival.title()), "completo": bool(x["c"]),
                        "sets": sets if gana else [(b, a) for a, b in sets],
                        "st": None if pd.isna(x["wp"]) or not x["wp"] else {"yo": [x[c] for c in _COLS[yo]], "el": [x[c] for c in _COLS[el]]}})
        return out


def _leer_base(tour):
    b = json.loads(gzip.decompress((BASE / f"estado_{tour}.json.gz").read_bytes()))
    t = pd.read_csv(io.BytesIO(gzip.decompress((BASE / f"partidos_{tour}.csv.gz").read_bytes())), dtype={"f": str, "n": str})
    t["f"] = pd.to_datetime(t.f, format="%Y%m%d")
    for c in "wl":
        t[c] = t[c].map(dict(enumerate(b["claves"])))
    t["s"] = t.s.map({s[0]: s for s in tm.SUPERFICIES})
    return b, t


@st.cache_data(ttl=1800, show_spinner=False)
def _tml(nombre):
    """Un archivo de TennisMyLife; None si todavía no existe (el de la temporada nueva, por ejemplo)."""
    estado, crudo = get_bytes(TML + nombre, timeout=25)
    return pd.read_csv(io.BytesIO(crudo), low_memory=False) if estado == 200 and len(crudo) > 400 else None


@st.cache_data(ttl=7 * 86400, show_spinner=False)
def _espn_cerrado(tour, rango):
    return _espn_rango(tour, rango)


@st.cache_data(ttl=600, show_spinner=False)
def _espn_reciente(tour, rango):
    return _espn_rango(tour, rango)


def _espn_rango(tour, rango):
    """Partidos individuales de un circuito: los torneos en juego un día («20261204») o los que empiezan o terminan en un rango
    («20261201-20261231»; ESPN no incluye en el rango los que ya habían empezado y siguen después)."""
    js = get_json(MARCADOR.format(t=tour.lower()), params={"dates": rango, "limit": 500}, timeout=30)
    return _leer_marcador(js, tour)


def _leer_marcador(js, tour):
    out, vistos = [], set()
    for e in js.get("events") or []:
        for g in e.get("groupings") or []:
            if (g.get("grouping") or {}).get("slug") != ("mens-singles" if tour == "ATP" else "womens-singles"):
                continue
            for c in g.get("competitions") or []:
                cs = sorted(c.get("competitors") or [], key=lambda x: x.get("order", 0))
                if len(cs) != 2 or c.get("id") in vistos:
                    continue
                vistos.add(c.get("id"))
                tipo = (c.get("status") or {}).get("type") or {}
                r = (c.get("round") or {}).get("displayName") or ""
                a, b = (_jugador_espn(x) for x in cs)
                mejor = ((c.get("format") or {}).get("regulation") or {}).get("periods") or 3
                out.append({"id": str(c["id"]), "tour": tour, "fecha": c.get("date"), "hora": bool(c.get("timeValid")), "ev": str(e.get("id")),
                            "torneo": e.get("shortName") or e.get("name") or "", "grande": bool(e.get("major")),
                            "sede": ", ".join(pais(s) for s in ((c.get("venue") or {}).get("fullName") or "").split(", ")), "pista": (c.get("venue") or {}).get("court") or "", "ronda": r,
                            "mejor": 3 if r.startswith("Qual") else int(mejor), "raro": bool(_RAROS.search(e.get("name") or "")),
                            "estado": tipo.get("state"), "fin": tipo.get("name") or "", "detalle": tipo.get("shortDetail") or "",
                            "a": a, "b": b, "sets": [(int(x.get("value") or 0), int(y.get("value") or 0)) for x, y in
                                                     zip(cs[0].get("linescores") or [], cs[1].get("linescores") or [])],
                            "gana": "a" if cs[0].get("winner") else "b" if cs[1].get("winner") else None})
    return out


def _jugador_espn(x):
    a = x.get("athlete") or {}
    band = a.get("flag") or {}
    return {"id": str(x.get("id") or ""), "nombre": a.get("displayName") or "TBD", "pais": pais(band.get("alt") or ""), "bandera": band.get("href") or "",
            "siembra": (x.get("curatedRank") or {}).get("current")}


def _num(x):
    return None if x is None or pd.isna(x) else float(x)


def _de_tml(df, desde):
    """Filas nuevas de un archivo de TennisMyLife, con el mismo formato que el historial."""
    out = []
    for x in df.to_dict("records"):
        f = pd.to_datetime(str(x.get("tourney_date")), format="%Y%m%d", errors="coerce")
        if pd.isna(f) or f < desde or pd.isna(x.get("winner_name")) or pd.isna(x.get("loser_name")):
            continue
        sets = re.findall(r"(?<!\S)(\d+)-(\d+)(?:\(\d+\))?(?!\S)", str(x.get("score")))
        if not sets:
            continue
        fila = {"f": f, "t": x.get("tourney_name"), "s": _SUP.get(x.get("surface"), "Dura"), "n": str(x.get("tourney_level")), "r": str(x.get("round")),
                "m": int(_num(x.get("best_of")) or 3), "nw": x["winner_name"], "nl": x["loser_name"], "g": " ".join(f"{a}-{b}" for a, b in sets),
                "c": int(not re.search(r"[A-Za-z]", str(x.get("score")))), "e": 0,
                "rank": (_num(x.get("winner_rank")), _num(x.get("loser_rank"))), "pts": (_num(x.get("winner_rank_points")), _num(x.get("loser_rank_points")))}
        for lado in "wl":
            v = {c: _num(x.get(f"{lado}_{c}")) for c in ("ace", "df", "svpt", "1stWon", "2ndWon", "bpFaced", "bpSaved")}
            if None not in v.values():
                fila.update(zip(_COLS[lado], (v["ace"], v["df"], v["svpt"], v["1stWon"] + v["2ndWon"], v["bpFaced"] - v["bpSaved"], v["bpFaced"])))
        out.append(fila)
    return out


def _de_espn(lista, d):
    out = []
    for p in lista:
        if p["estado"] != "post" or not p["gana"] or not p["sets"] or p["raro"] or "WALKOVER" in p["fin"] or "CANCEL" in p["fin"]:
            continue
        w, l = (p["a"], p["b"]) if p["gana"] == "a" else (p["b"], p["a"])      # noqa: E741
        sets = p["sets"] if p["gana"] == "a" else [(y, x) for x, y in p["sets"]]
        sup, nombre = d.superficie(p["ev"])
        out.append({"f": pd.Timestamp(p["fecha"]).tz_convert(None).normalize(), "t": nombre or p["torneo"], "s": sup or "Dura", "n": "E", "r": p["ronda"],
                    "m": p["mejor"], "nw": w["nombre"], "nl": l["nombre"], "g": " ".join(f"{x}-{y}" for x, y in sets),
                    "c": int(p["fin"] == "STATUS_FINAL"), "e": 1, "rank": (None, None), "pts": (None, None)})
    return out


def _meses(desde, hasta):
    """Rangos de ESPN mes a mes («AAAAMMDD-AAAAMMDD») entre dos fechas."""
    out, d = [], desde
    while d <= hasta:
        fin = min((d.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1), hasta)
        out.append(f"{d:%Y%m%d}-{fin:%Y%m%d}")
        d = fin + timedelta(days=1)
    return out


@st.cache_resource(ttl=1800, show_spinner=False, max_entries=4)
def datos(tour, version=_VERSION):
    """Historial y calificaciones del circuito hasta hoy. Si internet falla, queda el que trae la app."""
    b, t = _leer_base(tour)
    d = Datos(tour, tm.Estado(b["estado"]), t, b)
    hoy, hasta, espn = date.today(), pd.Timestamp(b["corte"]["hasta"]), pd.Timestamp(b["corte"]["espn"])
    anios = [y for y in range(hasta.year, hoy.year + 1) if y >= hoy.year - 1]
    archivos = [f"{y}{x}" for y in anios for x in (("_wta.csv",) if tour == "WTA" else (".csv", "_challenger.csv"))]
    archivos += ["wta_ongoing_tourneys.csv"] if tour == "WTA" else ["ongoing_tourneys.csv", "challenger_ongoing_tourneys.csv"]
    hace_poco = pd.Timestamp(hoy) - pd.Timedelta(days=25)      # como mínimo, para saber cuánto ha descansado cada uno
    rangos = _meses((min(espn, hace_poco) if tour == "WTA" else hace_poco).date(), hoy + timedelta(days=16))

    def bajar(x):
        try:
            if x in archivos:
                df = _tml(x)
                return [] if df is None else _de_tml(df, hasta - pd.Timedelta(days=21))
            lista = (_espn_reciente if x[-8:] >= f"{hoy:%Y%m%d}" else _espn_cerrado)(tour, x)
            for p in lista:
                if p["sets"] and p["estado"] == "post" and definido(p):
                    for j in "ab":
                        d.agenda.setdefault(d.jugador(p[j]["nombre"]), set()).add(dia_local(p))
            return _de_espn(lista, d)
        except Exception as e:  # noqa: BLE001
            log.warning("tenis: no se pudo leer %s (%s)", x, e)
            return []
    with ThreadPoolExecutor(max_workers=4) as ex:
        nuevos = [f for lote in ex.map(bajar, archivos + rangos) for f in lote]     # primero TennisMyLife: trae el saque
    _sumar(d, nuevos, hasta)
    return d


def _sumar(d, nuevos, hasta):
    """Añade los partidos que faltan al historial y a las calificaciones. El mismo partido puede venir de las dos fuentes."""
    ya, filas = {}, []
    reciente = d.t[d.t.f >= hasta - pd.Timedelta(days=60)]
    for f, w, l in zip(reciente.f, reciente.w, reciente.l):      # noqa: E741
        ya.setdefault((w, l), []).append(f)
    for x in nuevos:
        w, l = d.jugador(x["nw"]), d.jugador(x["nl"])            # noqa: E741
        if any(abs((x["f"] - q).days) <= 21 for q in ya.get((w, l), [])):
            continue
        ya.setdefault((w, l), []).append(x["f"])
        filas.append({**x, "w": w, "l": l})
    filas.sort(key=lambda x: x["f"])
    for x in filas:
        for k, n in ((x["w"], x["nw"]), (x["l"], x["nl"])):
            d.nombres.setdefault(k, n)
        sq = (x["wp"], x["wg"], x["lp"], x["lg"]) if x.get("wp") and x.get("lp") else None
        d.estado.avanza(x["w"], x["l"], x["s"], x["f"].toordinal(), [tuple(map(int, s.split("-"))) for s in x["g"].split()], bool(x["c"]), x["t"],
                        sq, x["rank"], x["pts"])
    if filas:
        d.t = pd.concat([d.t, pd.DataFrame(filas).reindex(columns=d.t.columns)], ignore_index=True).sort_values("f", kind="stable")


# ---------------------------------------------------------------------------
# Calendario, ranking y fotos
# ---------------------------------------------------------------------------
@st.cache_data(ttl=60, show_spinner=False)
def _calendario(tour, dia):
    return _espn_rango(tour, dia)


def calendario():
    """Partidos de los torneos que se juegan hoy o mañana en los dos circuitos. (lista, circuitos que fallaron)"""
    hoy = datetime.now(ZoneInfo(ZONA)).date()
    pedidos = [(t, f"{hoy + timedelta(days=k):%Y%m%d}") for t in CIRCUITOS for k in (0, 1)]

    def uno(x):
        try:
            return _calendario(*x)
        except Exception as e:  # noqa: BLE001
            log.warning("tenis: calendario %s: %s", x, e)
            return None
    out, fallos = {}, set()
    with ThreadPoolExecutor(max_workers=4) as ex:
        for (t, _), r in zip(pedidos, ex.map(uno, pedidos)):
            if r is None:
                fallos.add(t)
            for p in r or []:
                out.setdefault((t, p["id"]), p)
    return list(out.values()), sorted(fallos)


def dia_local(p):
    """Día del partido en la hora de la app. Sin hora confirmada, ESPN pone la medianoche de Nueva York."""
    f = pd.Timestamp(p["fecha"])
    return f.tz_convert(ZONA if p["hora"] else "America/New_York").date()


def definido(p):
    return "TBD" not in (p["a"]["nombre"], p["b"]["nombre"]) and bool(p["fecha"])


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def proximos_torneos(dia):
    """Torneos que empiezan en los próximos 45 días: [(fecha, nombre, circuitos)]."""
    d, tor = date.fromisoformat(dia), {}
    for t in CIRCUITOS:
        js = get_json(MARCADOR.format(t=t.lower()), params={"dates": f"{d:%Y%m%d}-{d + timedelta(days=45):%Y%m%d}"}, timeout=30)
        for e in js.get("events") or []:
            f = pd.Timestamp(e["date"]).tz_convert("America/New_York").date()
            if f > d:
                tor.setdefault((f, e.get("shortName") or e["name"]), []).append(t)
    return [(f, n, " y ".join(c)) for (f, n), c in sorted(tor.items())]


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def ranking(tour):
    """{id de ESPN: (puesto, puntos)} de los 150 primeros."""
    js = get_json(RANKING.format(t=tour.lower()), timeout=20)
    return {str((x.get("athlete") or {}).get("id")): (x.get("current"), x.get("points")) for x in js["rankings"][0]["ranks"]}


def ranking_seguro(tour):
    try:
        return ranking(tour)
    except Exception as e:  # noqa: BLE001
        log.warning("tenis: ranking %s: %s", tour, e)
        return {}
