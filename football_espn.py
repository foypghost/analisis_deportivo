"""Fútbol · ligas que NO están en football-data.co.uk (Chile, Israel, Colombia, Perú, Arabia Saudita…), armadas con ESPN.

Se leen los marcadores de ESPN (scoreboard por rangos de fechas) y se convierten al MISMO formato que los CSV de
football-data (HomeTeam, AwayTeam, FTHG, FTAG, HTHG, HTAG, HS, AS, HST, AST, HC, AC, HF, AF, HY, AY, HR, AR, Temporada),
así el resto de la app (Elo, tabla por equipo, Líneas, Próximos) no cambia.

  · Goles y resultado: siempre.
  · Goles del 1.er tiempo: de los minutos de los goles (solo si cuadran con el marcador de cada equipo).
  · Tiros, tiros a puerta, córners, faltas y tarjetas: de las estadísticas que ESPN incluye en el marcador; si una liga no
    las publica quedan vacías (NaN) y la tarjeta muestra «sin datos» en esos mercados, como en las ligas /new/.
  · Los nombres de los equipos son los de ESPN, así los escudos se emparejan sin alias.

Los bloques de fechas van anclados a una fecha fija: un bloque ya terminado se guarda 24 h y no se vuelve a pedir.
"""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from common import get_json

ESPN_SCORE = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"

# nombre en pantalla -> (código ESPN, tipo de temporada): "anual" = de enero a diciembre (Sudamérica, Asia oriental…);
# "europea" = de julio a junio (se etiqueta «2025/26»)
LIGAS_ESPN = {
    # Sudamérica
    "Primera Nacional (Argentina, 2ª)": ("arg.2", "anual"), "Segunda División (Uruguay)": ("uru.2", "anual"),
    "Primera División (Chile)": ("chi.1", "anual"), "Primera B (Chile)": ("chi.2", "anual"),
    "Primera A (Colombia)": ("col.1", "anual"), "Liga 1 (Perú)": ("per.1", "anual"),
    "Primera División (Uruguay)": ("uru.1", "anual"), "Primera División (Paraguay)": ("par.1", "anual"),
    "LigaPro (Ecuador)": ("ecu.1", "anual"), "División Profesional (Bolivia)": ("bol.1", "anual"),
    "Liga FUTVE (Venezuela)": ("ven.1", "anual"), "Serie B (Brasil)": ("bra.2", "anual"),
    # Norte y Centroamérica
    "Liga de Expansión MX (México, 2ª)": ("mex.2", "europea"), "Primera División (Costa Rica)": ("crc.1", "europea"),
    "USL Championship (EE.UU.)": ("usa.usl.1", "anual"), "USL League One (EE.UU.)": ("usa.usl.l1", "anual"),
    "Liga Nacional (Honduras)": ("hon.1", "europea"), "Liga Nacional (Guatemala)": ("gua.1", "europea"),
    "Primera División (El Salvador)": ("slv.1", "europea"),
    # Europa (las que football-data no trae)
    "Ligat ha'Al (Israel)": ("isr.1", "europea"), "3. Liga (Alemania, 3ª)": ("ger.3", "europea"),
    "Eerste Divisie (Países Bajos, 2ª)": ("ned.2", "europea"), "National League (Inglaterra, 5ª)": ("eng.5", "europea"),
    "HNL (Croacia)": ("cro.1", "europea"), "Chance Liga (Rep. Checa)": ("cze.1", "europea"),
    "First Division (Chipre)": ("cyp.1", "europea"), "SuperLiga (Serbia)": ("srb.1", "europea"),
    "Premier League (Ucrania)": ("ukr.1", "europea"),
    # Asia, Oceanía y África
    "Saudi Pro League (Arabia Saudita)": ("ksa.1", "europea"), "K League 1 (Corea del Sur)": ("kor.1", "anual"),
    "A-League (Australia)": ("aus.1", "europea"), "Stars League (Catar)": ("qat.1", "europea"),
    "Pro League (Emiratos Árabes)": ("uae.1", "europea"), "Super League (India)": ("ind.1", "europea"), "I-League (India)": ("ind.2", "europea"),
    "Premier League (Egipto)": ("egy.1", "europea"), "Botola Pro (Marruecos)": ("mar.1", "europea"),
    "Premiership (Sudáfrica)": ("rsa.1", "europea"),
}

TROZO_DIAS = 50               # igual que football_recientes (rango probado con ESPN); ≈ 60 partidos de una liga por petición
DIAS_HISTORIA = 2 * 365 + 60  # algo más de dos temporadas: la actual y la anterior completas
_ANCLA = pd.Timestamp("2020-01-01")   # los bloques empiezan siempre en el mismo día: así se reaprovechan en caché

_STATS = {"totalShots": "S", "shotsOnTarget": "ST", "wonCorners": "C", "foulsCommitted": "F",
          "yellowCards": "Y", "redCards": "R"}

_lock = threading.Lock()
_cache: dict = {}
# ESPN (Akamai) bloquea por unos minutos la IP que manda muchas peticiones a la vez: como mucho 3 en vuelo para TODAS las ligas
_turno = threading.BoundedSemaphore(3)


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


def _detalles(comp, id_l, id_v):
    """(goles 1.er tiempo local, visita, amarillas local, visita, rojas local, visita) leídos de los eventos del partido.
    Los goles del 1.er tiempo quedan en None (NaN) si no se pueden asignar con seguridad."""
    g1 = {id_l: 0, id_v: 0}
    goles = {id_l: 0, id_v: 0}
    am = {id_l: 0, id_v: 0}
    ro = {id_l: 0, id_v: 0}
    hay = False
    for d in comp.get("details") or []:
        hay = True
        tid = str((d.get("team") or {}).get("id"))
        tx = str((d.get("type") or {}).get("text") or "").lower()
        if tid not in goles:
            continue
        if d.get("yellowCard") or "yellow" in tx:
            am[tid] += 1
        if d.get("redCard") or "red card" in tx:
            ro[tid] += 1
        gol = bool(d.get("scoringPlay")) or ("goal" in tx and "no goal" not in tx and "disallowed" not in tx) or "penalty - scored" in tx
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
        goles, g1, am, ro = _detalles(comp, id_l, id_v)
        if goles[id_l] == gl and goles[id_v] == gv:   # solo si los eventos explican el marcador completo
            fila["HTHG"], fila["HTAG"] = g1[id_l], g1[id_v]
        if am is not None:
            for p, tid in (("H", id_l), ("A", id_v)):
                if np.isnan(fila[f"{p}Y"]):
                    fila[f"{p}Y"] = am[tid]
                if np.isnan(fila[f"{p}R"]):
                    fila[f"{p}R"] = ro[tid]
        filas.append(fila)
    return filas


def _bloque(slug, tipo, k):
    """Partidos del bloque k (k = 0 es el que contiene a hoy). Un bloque ya cerrado se guarda 24 h; el actual, 15 min.
    None si ESPN falló (no se guarda mucho rato)."""
    hoy = pd.Timestamp.today().normalize()
    n_hoy = (hoy - _ANCLA).days // TROZO_DIAS
    ini = _ANCLA + pd.Timedelta(days=TROZO_DIAS * (n_hoy - k))
    fin = ini + pd.Timedelta(days=TROZO_DIAS - 1)
    clave = (slug, ini.strftime("%Y%m%d"))
    ahora = time.time()
    with _lock:
        hit = _cache.get(clave)
    if hit and ahora < hit[0]:
        return hit[1]
    try:
        with _turno:
            js = get_json(ESPN_SCORE.format(slug=slug), params={"dates": f"{ini:%Y%m%d}-{fin:%Y%m%d}", "limit": 400}, retries=1)
            time.sleep(0.15)
        valor = _partidos_de(js, tipo)
    except Exception:  # noqa: BLE001
        valor = None
    cerrado = fin < hoy - pd.Timedelta(days=3)
    ttl = (86400 if cerrado else 900) if valor is not None else 120
    with _lock:
        _cache[clave] = (ahora + ttl, valor)
    return valor


def bajar_liga(slug, tipo="europea", dias=DIAS_HISTORIA):
    """DataFrame en formato football-data (sin limpiar) con las últimas ~2 temporadas. Vacío si ESPN no respondió nada."""
    n = -(-dias // TROZO_DIAS)
    with ThreadPoolExecutor(3) as ex:
        bloques = list(ex.map(lambda k: _bloque(slug, tipo, k), range(n)))
    if all(b is None for b in bloques):
        raise RuntimeError(f"ESPN no respondió para {slug}")
    filas = [f for b in bloques if b for f in b]
    if not filas:
        return pd.DataFrame()
    df = pd.DataFrame(filas).drop_duplicates("EventoESPN")
    df = df.dropna(subset=["HomeTeam", "AwayTeam"])
    for c in ("HTHG", "HTAG"):
        if c not in df.columns:
            df[c] = np.nan
    return df.sort_values("Date").reset_index(drop=True)


def codigo(liga_n):
    """Código ESPN de una liga de LIGAS_ESPN (o None)."""
    x = LIGAS_ESPN.get(liga_n)
    return x[0] if x else None
