"""El árbitro de un partido según FotMob: quién es, cuántas tarjetas y faltas pita frente a la media de su competición y sus últimos partidos.

El nombre y sus números salen de la página del partido (la misma de football_bajas) y el historial, de la página del árbitro. Solo se piden al
abrir un análisis; si falta algo, la tabla sale con lo que haya o avisa de que aún no se conoce al árbitro.
"""
from __future__ import annotations

import logging

import pandas as pd
import streamlit as st

import football_bajas as fb

log = logging.getLogger(__name__)
_PRIOR = 8      # partidos «imaginarios» en la media de la competición: con pocos partidos no se exagera


@st.cache_data(ttl=6 * 3600, show_spinner=False, max_entries=120)
def _ficha(numero):
    """Nacimiento y últimos partidos dirigidos, del más reciente al más antiguo (sin amistosos). Tarjetas = todas las que enseñó: la doble
    amarilla cuenta 3 (amarilla, amarilla y roja), como en el resto de la app; FotMob ya suma las dos amarillas."""
    d = fb._pagina(f"/referees/{numero}")
    ahora, partidos = pd.Timestamp.now(tz="UTC"), []
    for m in d.get("matches") or []:
        s = m.get("stats") or {}
        fecha = pd.to_datetime(m.get("matchDate"), utc=True, errors="coerce")
        if s.get("yellowCards") is None or m.get("homeScore") is None or pd.isna(fecha) or fecha > ahora or "friendl" in str(m.get("leagueName")).lower():
            continue
        rojas = int(s.get("redCards") or 0) + int(s.get("secondYellowCards") or 0)
        partidos.append({"fecha": fecha, "liga": str(m.get("leagueName") or ""), "local": str(m.get("homeTeam") or "?"), "visita": str(m.get("awayTeam") or "?"),
                         "ids": (m.get("homeTeamId"), m.get("awayTeamId")), "gl": int(m["homeScore"]), "gv": int(m.get("awayScore") or 0),
                         "am": int(s["yellowCards"]), "ro": rojas, "tarjetas": int(s["yellowCards"]) + rojas,
                         "faltas": s.get("fouls"), "penales": int(s.get("penalties") or 0)})
    partidos.sort(key=lambda x: x["fecha"], reverse=True)
    return {"nacio": str((d.get("data") or {}).get("dateOfBirth") or ""), "partidos": partidos}


def del_partido(info):
    """Todo lo del árbitro a partir de lo que dio football_bajas.del_partido. None si FotMob no tiene el partido o aún no dice quién pita."""
    ref = (info or {}).get("arbitro") or {}
    if not ref.get("nombre"):
        return None
    ficha = {"nacio": "", "partidos": []}
    if ref.get("id"):
        try:
            ficha = _ficha(ref["id"])
        except Exception:  # noqa: BLE001 - sin historial quedan el nombre y las medias
            log.info("árbitro: FotMob no entregó la ficha de %s", ref["id"], exc_info=True)
    return {**ref, **ficha, "equipos": info.get("equipos")}


def veredicto(a):
    """(texto, clase, cuánto se aparta de la media) según sus amarillas frente a las de su competición; None sin datos."""
    n, (v, media) = a.get("pj") or 0, a.get("amarillas") or (None, None)
    if not n or v is None or not media:
        return None
    r = (n * v + _PRIOR * media) / (n + _PRIOR) / media
    txt, clase = (("Saca muchas tarjetas", "mal") if r >= 1.10 else ("Saca algo más que la media", "med") if r >= 1.04 else ("En la media", "")
                  if r > 0.96 else ("Saca algo menos que la media", "bien") if r > 0.90 else ("Saca pocas tarjetas", "bien"))
    return txt, clase, v / media - 1
