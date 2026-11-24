"""Cuotas del mercado (moneyline, hándicap y total) de los partidos NBA del día, leídas del marcador de ESPN.

ESPN publica las cuotas en formato americano (-110, +150); aquí se pasan a decimal (1.91, 2.50), que es el formato que
ya usa el resto de la app. Si no hay cuotas (o ESPN no responde) devuelve {} y la vista sigue como antes.
"""
import json
import logging
import urllib.request

import streamlit as st

log = logging.getLogger(__name__)

_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={fecha}"


def americana_a_decimal(x):
    """'-110' -> 1.91, '+150' -> 2.50, 'EVEN' -> 2.00. None si no es una cuota válida."""
    if x is None or isinstance(x, bool):
        return None
    s = str(x).strip().upper().replace("−", "-").replace("+", "")
    if s in ("EVEN", "EV", "PK"):
        return 2.0
    try:
        n = float(s)
    except ValueError:
        return None
    if n == 0 or abs(n) < 100:      # una cuota americana siempre es ≥100 en valor absoluto
        return None
    return 1 + n / 100 if n > 0 else 1 + 100 / abs(n)


def _get(d, *ruta):
    for k in ruta:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _cuota(od, directa, anidada):
    """Primero el campo plano de ESPN; si no está, el bloque anidado (cierre y luego apertura)."""
    v = americana_a_decimal(_get(od, *directa))
    if v:
        return v
    for fase in ("close", "open"):
        v = americana_a_decimal(_get(od, *anidada, fase, "odds"))
        if v:
            return v
    return None


def _de_evento(ev):
    comp = (ev.get("competitions") or [{}])[0]
    odds = comp.get("odds") or []
    if not odds:
        return None
    # el primer proveedor que traiga alguna cuota
    for od in odds:
        r = {"prov": _get(od, "provider", "name") or "ESPN",
             "ml": {"local": _cuota(od, ("homeTeamOdds", "moneyLine"), ("moneyline", "home")),
                    "visita": _cuota(od, ("awayTeamOdds", "moneyLine"), ("moneyline", "away"))},
             "sp": {"local": _cuota(od, ("homeTeamOdds", "spreadOdds"), ("pointSpread", "home")),
                    "visita": _cuota(od, ("awayTeamOdds", "spreadOdds"), ("pointSpread", "away"))},
             "over": _cuota(od, ("overOdds",), ("total", "over")),
             "under": _cuota(od, ("underOdds",), ("total", "under"))}
        if any(r["ml"].values()) or any(r["sp"].values()) or r["over"] or r["under"]:
            return r
    return None


@st.cache_data(ttl=300, show_spinner=False)
def del_dia(fecha_yyyymmdd: str) -> dict:
    """{id del partido (texto): {prov, ml:{local,visita}, sp:{local,visita}, over, under}} con cuotas decimales."""
    try:
        req = urllib.request.Request(_URL.format(fecha=fecha_yyyymmdd), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:       # noqa: S310 (URL fija de ESPN)
            datos = json.load(r)
    except Exception as e:  # noqa: BLE001
        log.warning("No se pudieron leer las cuotas de ESPN: %s", e)
        return {}
    out = {}
    for ev in datos.get("events") or []:
        try:
            c = _de_evento(ev)
        except Exception:  # noqa: BLE001
            c = None
        if c:
            out[str(ev.get("id"))] = c
    return out
