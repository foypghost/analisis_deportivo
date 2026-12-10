"""Líneas de jugadores de un partido en la casa de apuestas que publica ESPN (DraftKings): remates, remates a puerta, faltas cometidas y
recibidas, paradas, goles, asistencias, fueras de juego y amarillas, cada una con su cuota. Solo se piden al abrir un análisis."""
from __future__ import annotations

import logging
import re

import streamlit as st

from common import get_json

log = logging.getLogger(__name__)
CASA = "DraftKings"
_URL = ("https://sports.core.api.espn.com/v2/sports/soccer/leagues/{liga}/events/{id}/competitions/{id}/odds/100/propBets?limit=1000")

# nombre del mercado en ESPN -> estadística de football_lineas._STATS_J. «Fouls Milestones» son las faltas RECIBIDAS (comprobado el 10 dic 2026
# en 9 partidos de Premier: 0,70 de correlación con las que recibe cada jugador y 0,53 con las que hace).
_MERCADOS = {"Shots Milestones": "tiros", "Shots on Target Milestones": "tp", "Fouls Committed Milestones": "faltas",
             "Fouls Milestones": "faltas_rec", "Goalkeeper Saves Milestones": "paradas", "Assists Milestones": "asist",
             "Offsides Milestones": "fuera_juego", "Anytime Goalscorer": "goles", "To Receive a Card": "amarillas"}
_SIN_META = ("goles", "amarillas")      # «marca» o «ve tarjeta»: no traen número, son 1 o más


def leer(items):
    """{id del jugador: {estadística: {línea: cuota}}}; la línea «2+» de la casa es «más de 1.5»."""
    out = {}
    for x in items or []:
        try:
            stat = _MERCADOS.get(x["type"]["name"])
            jug = re.search(r"/athletes/(\d+)", x["athlete"]["$ref"])
            if not stat or not jug:
                continue
            ahora = x["current"]
            minimo = 1.0 if stat in _SIN_META else float(ahora["target"]["value"])
            cuota = float(ahora["over"]["decimal"])
        except (KeyError, TypeError, ValueError):
            continue
        if minimo >= 1 and cuota > 1:
            out.setdefault(jug[1], {}).setdefault(stat, {})[minimo - 0.5] = cuota
    return out


@st.cache_data(ttl=900, show_spinner=False, max_entries=120)
def _bajar(liga, pid):
    return leer(get_json(_URL.format(liga=liga, id=pid)).get("items"))


def del_partido(liga, pid):
    """Las líneas de jugadores del partido (ver `leer`); {} si la casa no las publica o ESPN no responde."""
    try:
        return _bajar(liga, str(pid))
    except Exception as e:  # noqa: BLE001 - 404 = la casa no tiene líneas de jugadores de ese partido
        log.info("sin líneas de jugadores de %s: %s", pid, e)
        return {}
