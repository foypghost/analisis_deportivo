"""Cuadro de líneas para equipos de la NBA: over/under de puntos, puntos del equipo, triples y hándicap.

Se usa desde app.py con:  ficha_equipos.render()
Datos: ESPN (calendario de cada equipo + box score de cada partido, que se guarda en disco vía nba_extra).
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
import math
import os
import re
import unicodedata
from difflib import SequenceMatcher
from html import escape as _e
from statistics import mean, median, stdev

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import buscador
import estilos
import historia_ig
import nba
import nba_extra
from common import ZONA, _session, normalizar

# Mercados agrupados por tipo. Cada mercado es UNA entrada (clase Mercado): de ella salen el tipo de tarjeta, el rango del
# hándicap y los textos, así que ni _tarjeta ni render() mantienen listas propias de claves.
# Datos que calcula _serie_equipo en cada partido, además de los de ESPN:
#   tq1..tq4 = total de puntos del cuarto (ambos equipos)   pq1..pq4 = puntos del equipo en el cuarto
#   gq1..gq4 = diferencia del equipo en el cuarto (>0 = ganó el cuarto)
#   th1/th2  = total de puntos del primer / segundo tiempo (cuartos 1+2 y 3+4, ambos equipos)
#   ph1/ph2  = puntos del equipo en el primer / segundo tiempo
#   gh1/gh2  = diferencia del equipo en el primer / segundo tiempo (>0 = ganó el tiempo)
#   ftm / fta / dos = tiros libres anotados / intentados / tiros de 2 anotados del equipo   oreb = rebotes ofensivos
#   gft / g2 = diferencia de tiros libres / de 2 anotados contra el rival (>0 = el equipo anotó más)
@dataclass(frozen=True)
class Mercado:
    clave: str            # identificador del mercado
    tipo: str = "over"    # "over" (más/menos de una línea) | "handicap" | "ganador" (verde = ganó o anotó más que el rival)
    dato: str = ""        # dato que se lee de cada partido cuando no es la propia clave (alias: el hándicap del 1.er cuarto lee gq1)
    rango: float = 0.0    # solo hándicap: límite (±) del selector de línea
    ayuda: str = ""       # solo ganador: texto que se muestra bajo el selector
    tag: str = "GANADOR"  # solo ganador: etiqueta y texto grande de la tarjeta
    grande: str = "Gana"
    verbo: str = "Ganó"   # solo ganador: inicio del resumen («Ganó 7 de 10»)
    sino: str = ""        # solo mercados de sí/no (cada barra vale +1 / −1): "si" (+1 = se dio) o "no" (+1 = NO se dio, p. ej. «Ambos anotan: No»).
                          # En la ficha de cada barra, en vez de «+1» / «−1» se lee «Sí» / «No»: si se dio o no lo que dice el mercado

    @property
    def campo(self):
        """Clave del dato que se lee en cada partido."""
        return self.dato or self.clave


def _ganar_periodo(clave, periodo):
    return Mercado(clave, "ganador", ayuda=(
        f"Mide cuántas veces el equipo ganó ese {periodo} (verde = lo ganó; un empate en el {periodo} no cuenta como ganado). "
        f"El número de cada barra es la diferencia de puntos en el {periodo}."))


def _anotar_mas(clave, que):
    return Mercado(clave, "ganador", tag="MÁS ANOTADOS", grande="Más", verbo="Anotó más que el rival en", ayuda=(
        f"Mide cuántas veces el equipo anotó más {que} que su rival (verde = anotó más; un empate no cuenta). "
        "El número de cada barra es la diferencia contra el rival."))


_O = Mercado   # atajo: mercado de más/menos de una línea
_ORDINALES = {1: "1.er", 2: "2.º", 3: "3.er", 4: "4.º"}
_TIEMPOS = {1: "primer", 2: "segundo"}
_CUARTOS = {}
for _h, _n in _TIEMPOS.items():
    _CUARTOS[f"Total de puntos del {_n} tiempo (ambos equipos)"] = _O(f"th{_h}")
    _CUARTOS[f"Puntos del equipo en el {_n} tiempo"] = _O(f"ph{_h}")
    _CUARTOS[f"Ganador del {_n} tiempo"] = _ganar_periodo(f"gh{_h}", "tiempo")
    _CUARTOS[f"Hándicap del {_n} tiempo"] = Mercado(f"hh{_h}", "handicap", dato=f"gh{_h}", rango=25.0)
for _k, _o in _ORDINALES.items():
    _CUARTOS[f"Total de puntos del {_o} cuarto (ambos equipos)"] = _O(f"tq{_k}")
    _CUARTOS[f"Puntos del equipo en el {_o} cuarto"] = _O(f"pq{_k}")
    _CUARTOS[f"Ganador del {_o} cuarto"] = _ganar_periodo(f"gq{_k}", "cuarto")
    _CUARTOS[f"Hándicap del {_o} cuarto"] = Mercado(f"hq{_k}", "handicap", dato=f"gq{_k}", rango=15.0)

_PORCENTAJES = {   # «% de equipos»: porcentaje de acierto del equipo en cada partido
    "% de tiros de campo": _O("fgp"), "% de tiros de 3 pts": _O("tpp"),
    "% de tiros libres": _O("ftp"), "% de tiros de 2 pts": _O("dosp"),
}
_CUARTOS.update(_PORCENTAJES)

GRUPOS_MERCADO = {
    "🏀 Puntos": {
        "Total de puntos (over/under)": _O("total"), "Puntos anotados por equipo": _O("pf"), "Puntos recibidos": _O("pc"),
        "Total de tiros de 3 pts anotados (ambos equipos)": _O("tri_t"), "Tiros de 3 pts anotados por equipo": _O("tri"),
        "Equipo con más triples anotados": _anotar_mas("gtri", "triples"),
        "Total de tiros libres anotados en el partido": _O("ftm_t"), "Total de tiros libres anotados por equipo": _O("ftm"),
        "Equipo con más tiros libres anotados": _anotar_mas("gft", "tiros libres"),
        "Total de tiros de 2 pts anotados (ambos equipos)": _O("dos_t"), "Tiros de 2 pts anotados por equipo": _O("dos"),
        "Equipo con más tiros de 2 puntos anotados": _anotar_mas("g2", "tiros de 2 puntos"),
    },
    "⏱️ Cuartos y tiempos": _CUARTOS,
    "📊 Estadísticas": {
        "Rebotes": _O("reb"), "Rebotes ofensivos": _O("oreb"), "Asistencias": _O("ast"), "Robos": _O("stl"),
        "Tapones": _O("blk"), "Pérdidas": _O("to"), "Faltas": _O("fal"),
        "Tiros libres intentados": _O("fta"), "Puntos en la pintura": _O("paint"), "Puntos de contraataque": _O("fast"),
    },
    "🆚 Resultado": {
        "Hándicap": Mercado("margen", "handicap", rango=40.0),
        # ganar = margen mayor que 0: usa los mismos datos del hándicap
        "Ganador (local o visita)": Mercado("ganador", "ganador", dato="margen", ayuda=(
            "Mide cuántas veces ganó el equipo (verde = victoria). «En casa» y «De visita» muestran su récord según la sede.")),
    },
}
MERCADOS = {nombre: m for grupo in GRUPOS_MERCADO.values() for nombre, m in grupo.items()}   # nombre -> Mercado
# Los estilos viven en css/equipos.css y css/escudos.css (cargados con estilos.py).


# ---------------------------------------------------------------------------
# Datos
# ---------------------------------------------------------------------------
def _json(url):
    for _ in range(2):  # un reintento: un fallo momentáneo de ESPN no debe dejar partidos fuera
        try:
            r = _session.get(url, timeout=10)
            r.raise_for_status()
            return r.json()
        except Exception:  # noqa: BLE001
            continue
    return None


@st.cache_data(ttl=3600, show_spinner=False, max_entries=150)
def _temporada_api():
    """Año de la temporada en curso según ESPN (2027 = temporada 2026-27); None si no se pudo leer."""
    datos = _json(nba.BASE + "/scoreboard") or {}
    try:
        return int(datos["leagues"][0]["season"]["year"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _temporada_actual():
    hoy = date.today()
    base = hoy.year + (1 if hoy.month >= 10 else 0)
    api = _temporada_api()
    return max(base, api) if api else base


def _color_equipo(t):
    """Color del equipo para el brillo de su tarjeta: el oficial de ESPN; si es casi negro, el alterno; si no hay, índigo."""
    def hex_ok(c):
        c = str(c or "")
        return len(c) == 6 and all(x in "0123456789abcdefABCDEF" for x in c)

    def brillo(c):
        r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
        return (0.299 * r + 0.587 * g + 0.114 * b) / 255

    for clave in ("color", "alternateColor"):
        c = t.get(clave)
        if hex_ok(c) and brillo(c) >= 0.2:
            return "#" + c
    return "#4f46e5"


@st.cache_data(ttl=3600, show_spinner=False, max_entries=150)
def _equipos():
    datos = _json(nba.BASE + "/teams") or {}
    out = []
    for liga in (datos.get("sports") or [{}])[0].get("leagues", []):
        for t in liga.get("teams", []):
            t = t.get("team", {})
            logos = t.get("logos") or [{}]
            out.append({"id": str(t.get("id")), "abbr": t.get("abbreviation", ""), "nombre": t.get("displayName", ""),
                        "logo": logos[0].get("href", ""), "color": _color_equipo(t)})
    return sorted(out, key=lambda e: e["nombre"])


def _pts(competidor):
    s = competidor.get("score")
    try:
        return int(float(s.get("value") if isinstance(s, dict) else s))
    except (TypeError, ValueError, AttributeError):
        return None


@st.cache_data(ttl=900, show_spinner=False, max_entries=150)
def _eventos(team_id, temp, tipo):
    """Eventos crudos del calendario de un equipo (terminados y futuros) en una temporada y fase."""
    url = f"{nba.BASE}/teams/{team_id}/schedule" + (f"?season={temp}&seasontype={tipo}" if temp else "")
    datos = _json(url)
    if datos is None:   # una excepción no se guarda en caché: así un fallo no esconde partidos durante 15 min
        raise RuntimeError("ESPN no respondió")
    return datos.get("events", [])


def _ev(team_id, temp, tipo):
    try:
        return _eventos(team_id, temp, tipo)
    except Exception:  # noqa: BLE001
        return []


@st.cache_data(ttl=900, show_spinner=False, max_entries=150)
def _partidos(team_id, temporadas):
    """Partidos terminados del equipo, del más reciente al más antiguo."""
    juegos, vistos = [], set()
    fuentes = [(temp, tipo) for temp in temporadas for tipo in (2, 3)] + [(None, None)]  # 2 = regular, 3 = playoffs; al final, el calendario actual sin filtros
    for temp, tipo in fuentes:
        for ev in _ev(team_id, temp, tipo):
            if str(ev.get("id")) in vistos:
                continue
            comp = (ev.get("competitions") or [{}])[0]
            est = (comp.get("status") or ev.get("status") or {}).get("type") or {}
            if not (est.get("completed") or est.get("state") == "post"):
                continue
            vistos.add(str(ev.get("id")))
            mio = next((c for c in comp.get("competitors", []) if str((c.get("team") or {}).get("id")) == str(team_id)), None)
            rival = next((c for c in comp.get("competitors", []) if c is not mio), None)
            if not mio or not rival or _pts(mio) is None or _pts(rival) is None:
                continue
            juegos.append({"fecha": ev.get("date", ""), "evento": str(ev.get("id")), "sede": mio.get("homeAway"),
                           "rival": (rival.get("team") or {}).get("abbreviation", "?"), "rival_id": str((rival.get("team") or {}).get("id")),
                           "pf": _pts(mio), "pc": _pts(rival),
                           "per": int(((comp.get("status") or ev.get("status") or {}).get("period")) or 4)})
    juegos.sort(key=lambda g: g["fecha"], reverse=True)
    return juegos


def _limpio(x):
    """12.0 -> 12 (los enteros se muestran sin decimales); el resto queda igual."""
    return int(x) if isinstance(x, float) and x.is_integer() else x


def _porcentaje(hechos, intentos):
    return round(100 * hechos / intentos, 1) if hechos is not None and intentos else None


def _oreb(e):
    """Rebotes ofensivos del box score compacto (acepta los nombres de clave más comunes)."""
    for k in ("oreb", "orb", "oreb_", "reb_of", "rebo"):
        if e.get(k) is not None:
            return e.get(k)
    return None


def _stats_de_caja(caja):
    """{id de equipo: {clave: valor}} con las estadísticas que usan los mercados, sacadas del box score compacto
    (el mismo que usa nba_extra y que se guarda en disco: así cada partido se descarga una sola vez)."""
    res = {}
    cuartos = (caja or {}).get("cuartos") or {}
    for tid, e in ((caja or {}).get("equipos") or {}).items():
        d = {"tri": e.get("tpm"), "fgm": e.get("fgm"), "ftm": e.get("ftm"), "reb": e.get("reb"), "ast": e.get("ast"),
             "stl": e.get("stl"), "blk": e.get("blk"), "fta": e.get("fta"), "oreb": _oreb(e), "to": e.get("tov"), "fal": e.get("fal"),
             "paint": e.get("paint"), "fast": e.get("fb"),
             "fgp": _porcentaje(e.get("fgm"), e.get("fga")), "tpp": _porcentaje(e.get("tpm"), e.get("tpa")),
             "ftp": _porcentaje(e.get("ftm"), e.get("fta")),
             "dosp": (_porcentaje(e["fgm"] - e["tpm"], e["fga"] - e["tpa"])
                      if None not in (e.get("fgm"), e.get("tpm"), e.get("fga"), e.get("tpa")) else None)}
        for i, q in enumerate(cuartos.get(tid) or [], start=1):
            d[f"q{i}"] = q
        res[tid] = {k: _limpio(v) for k, v in d.items() if v is not None}
    return res


# ---------------------------------------------------------------------------
# Contexto del partido: local/visita, descanso, lesiones y ritmo
# ---------------------------------------------------------------------------
def _fecha_et(iso):
    """Fecha del partido en hora del este de EE. UU. (la fecha de calendario que usa la NBA); None si no se puede leer."""
    try:
        return pd.Timestamp(iso).tz_convert("America/New_York").date()
    except Exception:  # noqa: BLE001
        try:  # sin zona horaria: restar 6 h a UTC da la fecha correcta para cualquier horario de la NBA
            return (pd.Timestamp(iso) - pd.Timedelta(hours=6)).date()
        except Exception:  # noqa: BLE001
            return None


def _contexto_calendario(completos):
    """{evento: {"desc": días de descanso (0 = back-to-back) o None, "g7": partidos en los 7 días previos}}.

    Se calcula con el calendario completo del equipo, no solo con la ventana que se analiza.
    Si el partido anterior quedó a más de 10 días (receso o inicio de temporada), el descanso queda en None."""
    fechas = [(g["evento"], _fecha_et(g["fecha"])) for g in sorted(completos, key=lambda x: x["fecha"])]
    out = {}
    for i, (ev, d) in enumerate(fechas):
        if d is None:
            continue
        prev = fechas[i - 1][1] if i > 0 else None
        desc = (d - prev).days - 1 if prev else None
        if desc is not None and not 0 <= desc <= 10:
            desc = None
        out[ev] = {"desc": desc, "g7": sum(1 for _, x in fechas[:i] if x and 0 < (d - x).days <= 7)}
    return out


def _caja(evento):
    """Box score compacto (con caché en disco) o None si ESPN no lo entrega."""
    try:
        c = nba_extra.box_compacto(evento)
        return c if c and c.get("equipos") else None
    except Exception:  # noqa: BLE001
        return None


def _ritmo_y_eficiencia(caja, team_id, pf, pc, periodo):
    """(ritmo por 48 min, puntos por 100 posesiones, puntos recibidos por 100 posesiones) o None si faltan datos.

    Posesiones = tiros de campo intentados + 0.44 x tiros libres intentados - rebotes ofensivos + pérdidas;
    se promedian las del equipo y las del rival (misma fórmula de la sección de métricas avanzadas)."""
    if not caja:
        return None
    own = (caja.get("equipos") or {}).get(str(team_id))
    rivales = [v for k, v in (caja.get("equipos") or {}).items() if k != str(team_id)]
    if not own or not rivales:
        return None
    vals = [x for x in (nba_extra._posesiones(own), nba_extra._posesiones(rivales[0])) if not math.isnan(x)]
    if not vals:
        return None
    poss = sum(vals) / len(vals)
    if poss <= 0:
        return None
    minutos = 48 + 5 * max(0, (periodo or 4) - 4)  # con tiempo extra hay más posesiones: se lleva a 48 min
    return round(poss * 48 / minutos, 1), round(100 * pf / poss, 1), round(100 * pc / poss, 1)


def _marcar_estrellas(juegos, cajas, team_id):
    """Anota en cada partido qué estrellas faltaron (g['bajas']: None = sin datos, [] = nadie faltó).

    Estrella = los 2 máximos anotadores por partido de la ventana (con al menos un tercio de apariciones).
    Faltó = no aparece con minutos en el box score de ese partido. Si un jugador llegó por traspaso a mitad
    de la ventana, los partidos anteriores a su llegada cuentan como «falta»: es una aproximación."""
    tid, n = str(team_id), len(juegos)
    acum, presentes = {}, []
    for c in cajas:
        jug = [j for j in (c or {}).get("jugadores", []) if j.get("team_id") == tid and (j.get("MIN") or 0) > 0]
        if len(jug) < 5:  # box score incompleto: no se puede saber quién faltó
            presentes.append(None)
            continue
        presentes.append({j["id"] for j in jug})
        for j in jug:
            a = acum.setdefault(j["id"], {"nombre": j["Jugador"], "pts": 0.0, "pj": 0})
            a["pts"] += j.get("PTS") or 0
            a["pj"] += 1
    minimo = max(2, -(-n // 3))
    top = sorted(((a["pts"] / a["pj"], k) for k, a in acum.items() if a["pj"] >= minimo), reverse=True)[:2]
    estrellas = {k: acum[k]["nombre"] for _, k in top}
    for g, pres in zip(juegos, presentes):
        g["_estrellas"] = list(estrellas.values())
        g["bajas"] = None if pres is None else [nom for k, nom in estrellas.items() if k not in pres]


def _contexto_hoy(team_id, temporada, completos):
    """Próximo partido del equipo: rival, cuándo, días de descanso, partidos en los últimos 7 días y si es back-to-back."""
    prox = None
    for tipo in (2, 3):
        for ev in _ev(team_id, temporada, tipo):
            comp = (ev.get("competitions") or [{}])[0]
            if ((comp.get("status") or ev.get("status") or {}).get("type") or {}).get("state") not in ("pre", "in"):
                continue
            f = _fecha_et(ev.get("date", ""))
            if f is not None and (prox is None or f < prox[0]):
                prox = (f, ev, comp)
    if not prox:
        return None
    f, ev, comp = prox
    mio = next((c for c in comp.get("competitors", []) if str((c.get("team") or {}).get("id")) == str(team_id)), None)
    rival = next((c for c in comp.get("competitors", []) if c is not mio), None)
    if not mio or not rival:
        return None
    fechas = [x for x in (_fecha_et(g["fecha"]) for g in completos) if x and x < f]
    desc = (f - max(fechas)).days - 1 if fechas else None
    if desc is not None and desc > 10:
        desc = None
    hoy = pd.Timestamp.now(tz="America/New_York").date()
    dif = (f - hoy).days
    cuando = "hoy" if dif == 0 else "mañana" if dif == 1 else f.strftime("%d/%m")
    return {"etq": f'{"vs" if mio.get("homeAway") == "home" else "@"} {(rival.get("team") or {}).get("abbreviation", "?")}',
            "cuando": cuando, "desc": desc, "g7": sum(1 for x in fechas if 0 < (f - x).days <= 7),
            "b2b": desc == 0, "rival_id": str((rival.get("team") or {}).get("id")), "sede": mio.get("homeAway"),
            "rival": (rival.get("team") or {}).get("displayName") or ""}


@st.cache_data(ttl=60, show_spinner=False, max_entries=150)
def _lesiones_espn(minuto):
    """Lesionados de TODOS los equipos directo de ESPN: {id_equipo: [{Jugador, Estado, Lesión}]}.

    Se vuelve a pedir como máximo cada 60 s (`minuto` cambia cada minuto y fuerza la renovación). Si ESPN falla se lanza
    una excepción, así que un fallo nunca queda guardado en memoria y la siguiente visita lo reintenta."""
    datos = _json(nba.BASE + "/injuries")
    if not datos or "injuries" not in datos:
        raise RuntimeError("ESPN no entregó lesiones")
    out = {}
    for eq in datos.get("injuries") or []:
        lista = []
        for it in eq.get("injuries") or []:
            atleta = it.get("athlete") or {}
            nombre = atleta.get("displayName") or atleta.get("fullName")
            if not nombre:
                continue
            det = it.get("details") or {}
            lesion = " ".join(x for x in (det.get("side"), det.get("type"), det.get("detail")) if x) or it.get("shortComment") or ""
            lista.append({"Jugador": nombre, "Estado": it.get("status") or (it.get("type") or {}).get("description") or "?",
                          "Lesión": lesion})
        out[str(eq.get("id"))] = lista
    return out


def _bajas_hoy(team_id, nombre):
    """Lesionados del equipo: lista de dicts, [] si no hay, None si no se pudo leer.

    Primero se pide la lista fresca a ESPN (renovada cada minuto); si falla, se usa la sección de lesiones de nba_extra."""
    try:
        todas = _lesiones_espn(int(pd.Timestamp.now().timestamp() // 60))
        return todas.get(str(team_id), [])
    except Exception:  # noqa: BLE001
        pass
    try:
        df = nba_extra.lesiones()
    except Exception:  # noqa: BLE001
        return None
    if df is None or df.empty:
        return []
    return df[df["Equipo"] == nombre].to_dict("records")


# Cómo viene cada baja en las fuentes -> qué significa (las del fútbol ya traen su «Etiqueta» en español)
_ESTADOS = {"out": "no juega", "suspended": "sancionado", "suspension": "sancionado", "doubtful": "difícil que juegue", "questionable": "en duda",
            "day-to-day": "en duda, día a día", "probable": "es probable que juegue"}


def _html_proximo(h):
    """«Próximo partido»: cuándo, contra quién, descanso y carga. `h` = ctx["hoy"] (None si no se conoce)."""
    if not h:
        return ""
    en_casa = h["sede"] == "home" if h.get("sede") else str(h["etq"]).startswith("vs")
    contra = h.get("rival") or re.sub(r"^(vs|@)\s+", "", str(h["etq"]))
    cuando, desc = str(h["cuando"]), h["desc"]
    return _seccion("Próximo partido", "Con cuánto descanso y cuántos partidos encima llega") + _cuadros([
        ("Cuándo", _e(cuando[:1].upper() + cuando[1:]), f'{"de local" if en_casa else "de visita"} contra {_e(contra)}', "", ""),
        ("Descanso", "Sin dato" if desc is None else "Ninguno" if h["b2b"] else f'{desc} día{"s" if desc != 1 else ""}',
         "jugó el día anterior (back-to-back)" if h["b2b"] else "desde su último partido", "neg" if h["b2b"] else "", "Días completos sin jugar antes de ese partido."),
        ("Carga", f'{h["g7"]} partido{"s" if h["g7"] != 1 else ""}', "en los 7 días anteriores", "", "Partidos jugados en los 7 días previos, en todas las competiciones que trae la tarjeta."),
    ])


def _html_bajas(ctx, estrellas):
    """«Bajas y dudas»: cada jugador con lo que se sabe de él, y de dónde salió."""
    if not ctx:
        return ""
    bajas = ctx.get("bajas")
    fuentes = list(ctx.get("fuentes") or ())   # fútbol: de dónde salieron (Fantasy de la Premier, FotMob, ESPN)
    segun = (", ".join(fuentes[:-1]) + " y " + fuentes[-1]) if len(fuentes) > 1 else "".join(fuentes) or "ESPN"
    if not bajas:
        nada = "No se pudieron leer las lesiones ahora." if bajas is None else f"Sin lesionados ni sancionados según {_e(segun)}."
        return _seccion("Bajas y dudas") + f'<p class="eq-t">{nada}</p>'
    est = {normalizar(x) for x in estrellas}

    def fuera(b):   # baja segura (rojo); lo demás es duda (amarillo)
        return str(b.get("Estado")).lower() in ("out", "suspended", "suspension")
    bajas = sorted(bajas, key=lambda b: (not fuera(b), str(b.get("Jugador"))))
    no = sum(map(fuera, bajas))
    cuantos = " y ".join(x for x in (f"{no} no juega{'n' if no != 1 else ''}" if no else "", f"{len(bajas) - no} en duda" if len(bajas) > no else "") if x)
    celdas = "".join(
        f'<span class="eq-f {"baja" if fuera(b) else "duda"}" title="{_e(str(b.get("Lesión") or ""))}"><i></i>'
        f'<b>{"⭐ " if normalizar(b.get("Jugador", "")) in est else ""}{_e(str(b.get("Jugador")))}</b>'
        f'<em>{_e(str(b.get("Etiqueta") or _ESTADOS.get(str(b.get("Estado")).lower()) or b.get("Estado")))}</em></span>'
        for b in bajas[:10])
    mas = f'<span class="eq-f mas"><b>y {len(bajas) - 10} más</b></span>' if len(bajas) > 10 else ""
    return _seccion("Bajas y dudas", f"{cuantos}, según {_e(segun)}") + f'<div class="eq-l ancha">{celdas}{mas}</div>'


class _SerieIncompleta(Exception):
    """Falló alguna descarga: la serie no se guarda en memoria (así se reintenta en el siguiente cambio) pero se puede usar."""

    def __init__(self, serie):
        super().__init__("serie incompleta")
        self.serie = serie


def _calcular_serie(team_id, temporadas, n, rival_id, sin_ot=False):
    """Calcula la serie. Devuelve (partidos, completa); completa=False si algún box score no se pudo leer."""
    todos = _partidos(team_id, temporadas)
    calendario = _contexto_calendario(todos)  # descanso y carga de partidos con el calendario completo
    if rival_id:  # solo los partidos contra ese rival (enfrentamientos directos)
        todos = [g for g in todos if g["rival_id"] == str(rival_id)]
    if sin_ot:    # solo partidos que terminaron en los 4 cuartos; se siguen tomando n (los n más recientes sin tiempo extra)
        todos = [g for g in todos if (g.get("per") or 4) <= 4]
    ultimos = list(reversed(todos[:n]))
    with ThreadPoolExecutor(max_workers=8) as pool:
        cajas = list(pool.map(lambda g: _caja(g["evento"]), ultimos))
    tri = [_stats_de_caja(c) for c in cajas]
    _marcar_estrellas(ultimos, cajas, team_id)
    for g, t, caja in zip(ultimos, tri, cajas):
        g["total"] = g["pf"] + g["pc"]
        g["margen"] = g["pf"] - g["pc"]
        g["ot"] = (g.get("per") or 4) > 4       # fue a tiempo extra (los puntos del partido lo incluyen; los cuartos no)
        mio, riv = t.get(str(team_id)) or {}, t.get(g["rival_id"]) or {}
        for clave, valor in mio.items():
            g[clave] = valor
        for k in (1, 2, 3, 4):                     # cuartos: puntos del equipo, total y diferencia
            a, b = mio.get(f"q{k}"), riv.get(f"q{k}")
            if a is not None and b is not None:
                g[f"pq{k}"], g[f"tq{k}"], g[f"gq{k}"] = a, a + b, a - b
        for h, (qa, qb) in {1: (1, 2), 2: (3, 4)}.items():             # tiempos: cuartos 1+2 y 3+4 (no incluyen tiempo extra)
            if all(g.get(f"pq{q}") is not None and g.get(f"tq{q}") is not None for q in (qa, qb)):
                g[f"th{h}"] = g[f"tq{qa}"] + g[f"tq{qb}"]                # total, ambos equipos
                g[f"ph{h}"] = g[f"pq{qa}"] + g[f"pq{qb}"]                # puntos del equipo
                g[f"gh{h}"] = g[f"gq{qa}"] + g[f"gq{qb}"]                # diferencia del equipo
        dos_a = mio["fgm"] - mio["tri"] if mio.get("fgm") is not None and mio.get("tri") is not None else None
        dos_b = riv["fgm"] - riv["tri"] if riv.get("fgm") is not None and riv.get("tri") is not None else None
        if dos_a is not None:
            g["dos"] = dos_a
        if dos_a is not None and dos_b is not None:
            g["g2"] = dos_a - dos_b
        if mio.get("ftm") is not None and riv.get("ftm") is not None:
            g["gft"] = mio["ftm"] - riv["ftm"]
            g["ftm_t"] = mio["ftm"] + riv["ftm"]                  # total del partido, ambos equipos
        if mio.get("tri") is not None and riv.get("tri") is not None:
            g["gtri"] = mio["tri"] - riv["tri"]
            g["tri_t"] = mio["tri"] + riv["tri"]
        if dos_a is not None and dos_b is not None:
            g["dos_t"] = dos_a + dos_b
        for clave, valor in riv.items():           # lo que hizo el rival en ese partido (r_…): sirve para saber qué permite cada equipo
            g[f"r_{clave}"] = valor
        if dos_b is not None:
            g["r_dos"] = dos_b
        for h, (qa, qb) in {1: (1, 2), 2: (3, 4)}.items():
            if riv.get(f"q{qa}") is not None and riv.get(f"q{qb}") is not None:
                g[f"r_ph{h}"] = riv[f"q{qa}"] + riv[f"q{qb}"]
        g["etq"] = f'{"vs" if g["sede"] == "home" else "@"} {g["rival"]}'
        g["dia"] = _fecha_et(g["fecha"])
        r = _ritmo_y_eficiencia(caja, team_id, g["pf"], g["pc"], g.get("per"))
        if r:
            g["ritmo"], g["ortg"], g["drtg"] = r
        c = calendario.get(g["evento"]) or {}
        g["desc"], g["g7"] = c.get("desc"), c.get("g7")
    completa = all(t.get(str(team_id)) for t in tri) and all(c is not None for c in cajas)
    return ultimos, completa


@st.cache_data(ttl=900, show_spinner=False, max_entries=150)
def _serie_guardada(team_id, temporadas, n, rival_id, sin_ot):
    serie, completa = _calcular_serie(team_id, temporadas, n, rival_id, sin_ot)
    if not completa:
        raise _SerieIncompleta(serie)   # las excepciones no se guardan en caché
    return serie


def _serie_equipo(team_id, temporadas, n=10, rival_id=None, sin_ot=False):
    """Últimos n partidos (del más antiguo al más reciente) con puntos, total, margen y estadísticas del boxscore.

    El resultado se guarda 15 min en memoria: cambiar la línea, el lado o el mercado no vuelve a calcular nada.
    Si alguna descarga falló, se devuelve igual pero sin guardarlo, para que el próximo cambio lo reintente."""
    try:
        return _serie_guardada(team_id, tuple(temporadas), n, rival_id, bool(sin_ot))
    except _SerieIncompleta as e:
        return e.serie


# ---------------------------------------------------------------------------
# Tarjeta
# ---------------------------------------------------------------------------
def _cuando(g):
    """' · 09/11/26 · 111-122' (fecha en hora del este y marcador pf-pc) para el texto que sale al pasar el mouse."""
    d = g.get("dia")
    return (f" · {d:%d/%m/%y}" if d else "") + f' · {g["pf"]}-{g["pc"]}'


def _medio(x):
    return round(x * 2) / 2


@dataclass
class Estadisticas:
    """Números de una tarjeta, sin HTML. Los calcula _estadisticas y los pinta _html_tarjeta."""
    n: int            # partidos con dato
    k: int            # cuántos cumplen la línea
    pct: int
    cumple: list      # un bool por partido
    margenes: list    # cuánto cumplió (+) o falló (−) cada partido respecto a la línea
    mm: float         # margen medio
    mu: float         # promedio
    mu_p: float       # promedio ponderado (los partidos recientes pesan más)
    sd: float
    escala: float
    lo: float         # límites del eje de las barras
    hi: float
    direc: int        # hacia qué lado se apuesta (+1 / −1)
    tendencia: tuple  # (flecha, diferencia, cuántos recientes, su promedio, el de los anteriores) o None si hay menos de 6 partidos
    justa: float      # línea que deja el promedio ponderado en el centro
    prob: int         # probabilidad estimada (%) o None si no hay variación


# La distribución normal con pocos partidos promete de más: con los últimos 10, lo que decía 85 % se cumplía el 77 % y lo que decía 94 %, el
# 84 %. Medido el 19 dic 2026 con 2 temporadas de 34 ligas de fútbol (413.000 casos) y de la NBA (87.000): en los dos deportes se arregla
# acercando la estimación al 50 %, tanto más cuantos menos partidos hay (queda n / (n + 2.7) de la distancia; probado con 5, 10, 15, 20 y 25).
_PRUDENCIA = 2.7


def _estadisticas(vals, umbral, lado, modo):
    """Cuenta cuántos valores cumplen la línea y calcula promedio, variación, tendencia, línea justa y probabilidad."""
    n = len(vals)
    cumple = [v > umbral for v in vals] if modo == "handicap" or lado == "Más de" else [v < umbral for v in vals]
    k = sum(cumple)
    todos = vals + [umbral]
    lo = 0 if min(todos) >= 0 else min(todos) - 2
    hi = max(todos) * 1.08 + 0.5
    if hi <= lo:
        hi = lo + 1
    direc = -1 if (modo != "handicap" and lado == "Menos de") else 1       # hacia qué lado se apuesta
    margenes = [direc * (v - umbral) for v in vals]
    sd = stdev(vals) if n > 1 else 0.0
    pesos = [0.9 ** (n - 1 - i) for i in range(n)]                          # el partido más reciente pesa 1; cada anterior, 10 % menos
    mu, mu_p = mean(vals), sum(p * v for p, v in zip(pesos, vals)) / sum(pesos)
    tendencia = None                                                         # último tercio contra el resto
    if n >= 6:
        k3 = max(3, n // 3)
        ult, antes = mean(vals[-k3:]), mean(vals[:-k3])
        delta = ult - antes
        tendencia = ("↑" if delta > 0.25 * sd else "↓" if delta < -0.25 * sd else "→", delta, k3, ult, antes)
    prob = None                                                              # distribución normal con el promedio ponderado
    if sd > 0:
        cdf = 0.5 * (1 + math.erf(((umbral - mu_p) / sd) / math.sqrt(2)))
        prob = round(50 + (100 * ((1 - cdf) if direc == 1 else cdf) - 50) * n / (n + _PRUDENCIA))
    return Estadisticas(n=n, k=k, pct=round(100 * k / n), cumple=cumple, margenes=margenes, mm=mean(margenes), mu=mu, mu_p=mu_p,
                        sd=sd, escala=1.5 * sd or 1.0, lo=lo, hi=hi, direc=direc, tendencia=tendencia,
                        justa=_medio(mu_p), prob=prob)


# ---------------------------------------------------------------------------
# HTML de la tarjeta (solo presentación: todos los números llegan ya calculados)
# ---------------------------------------------------------------------------
def _seccion(titulo, nota=""):
    """Título de un bloque de la tarjeta y, a su lado, en una frase, qué cuenta."""
    return f'<div class="eq-sec"><b>{titulo}</b>{f"<span>{nota}</span>" if nota else ""}</div>'


def _cuadros(datos):
    """Cifras en una cuadrícula: [(rótulo, valor, qué es, color, ayuda)]; `color`: "pos", "neg" o "". En cada fila, los rótulos, los números y
    las explicaciones quedan a la misma altura aunque alguno ocupe dos líneas."""
    celdas = "".join(f'<div class="eq-c" title="{_e(ayuda)}"><small>{rotulo}</small><b class="{clase}">{valor}</b><em>{nota}</em></div>'
                     for rotulo, valor, nota, clase, ayuda in datos)
    return f'<div class="eq-g n{len(datos)}">{celdas}</div>'


# Qué cuenta cada dato de la NBA: (uno, varios). El fútbol lo trae puesto en cada partido («cosa»: ver football_lineas._con_ficha)
_COSAS = {"reb": ("rebote", "rebotes"), "oreb": ("rebote ofensivo", "rebotes ofensivos"), "ast": ("asistencia", "asistencias"), "stl": ("robo", "robos"),
          "blk": ("tapón", "tapones"), "to": ("pérdida", "pérdidas"), "fal": ("falta", "faltas"),
          **dict.fromkeys(("tri", "tri_t", "gtri"), ("triple", "triples")), **dict.fromkeys(("ftm", "ftm_t", "fta", "gft"), ("tiro libre", "tiros libres")),
          **dict.fromkeys(("dos", "dos_t", "g2"), ("tiro de 2", "tiros de 2")),
          **dict.fromkeys(("total", "pf", "pc", "margen", "paint", "fast"), ("punto", "puntos"))}


def _cosa(juegos, campo):
    """(uno, varios) de lo que cuenta el dato de la tarjeta: ("gol", "goles"), ("rebote", "rebotes")…; ("", "") si no se sabe (los porcentajes)."""
    g = juegos[0] if juegos else {}
    if "cosa" in g:
        return g["cosa"]
    if "per" not in g:      # solo los partidos de la NBA dicen cuántos cuartos se jugaron
        return "", ""
    return _COSAS.get(campo) or (("punto", "puntos") if re.fullmatch(r"[tpg][qh][1-4]", campo) else ("", ""))


def _dec(x, signo=False):
    """Un número con un decimal y, si hace falta, su signo; el cero va sin signo («0.0», no «+0.0» ni «-0.0»)."""
    return "0.0" if abs(x) < .05 else f"{x:{'+' if signo else ''}.1f}"


def _cant(x, cosa, signo=False):
    """Un promedio con lo que cuenta: «3.0 goles», «+0.6 goles»."""
    return f"{_dec(x, signo)} {cosa[1]}".strip()


def _valor(v, cosa, signo=False):
    """Lo que pasó en un partido: «2 goles», «1 gol», «+3 puntos»."""
    return f"{v:{'+' if signo and v else ''}g} {cosa[0] if abs(v) == 1 else cosa[1]}".strip()


def _diferencia(v, cosa):
    """Una diferencia contra el rival, en palabras: «ganó por 2», «empató», «perdió por 1» (goles y puntos) o «3 córners menos»."""
    if cosa[1] in ("goles", "puntos"):
        return "empató" if v == 0 else f'{"ganó" if v > 0 else "perdió"} por {abs(v):g}'
    return "igual que el rival" if v == 0 else f'{_valor(abs(v), cosa)} {"más" if v > 0 else "menos"}'


def _marcas_juego(g):
    """(HTML de los puntos, texto para el tooltip) de back-to-back y estrellas ausentes en ese partido."""
    a, r = g.get("desc") == 0, bool(g.get("bajas"))
    dos = " dos" if a and r else ""
    html = (f'<i class="mk a{dos}"></i>' if a else "") + (f'<i class="mk r{dos}"></i>' if r else "")
    texto = (" · back-to-back" if a else "") + (f' · sin {", ".join(g["bajas"])}' if r else "") + (" · tiempo extra" if g.get("ot") else "")
    return html, texto


def _nombre_rival(g):
    """Nombre completo del rival de un partido (p. ej. «Indiana Pacers»); si no se encuentra, su sigla."""
    try:
        nombres = {e["id"]: e["nombre"] for e in _equipos()}
    except Exception:
        nombres = {}
    return nombres.get(str(g.get("rival_id"))) or g.get("rival") or "?"


_MESES_TIP = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
_TIEMPOS_TIP = ("1.er tiempo", "2.º tiempo", "Prórroga")


def _fecha_tip(d):
    """Fecha de la ficha de una barra: «9 dic 2026» ("" si no hay)."""
    return f"{d.day} {_MESES_TIP[d.month - 1]} {d.year}" if d else ""


def _num(x):
    """¿x es un número de verdad (no None ni NaN)?"""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def _escudo_tip(url):
    u = _logo_seguro(url)
    return (f'<span class="fx-tip-esc"><img src="{_e(u)}" alt=""></span>' if u
            else '<span class="fx-tip-esc vacio" aria-hidden="true"></span>')   # sin escudo, un círculo que guarda el lugar


def _final_tip(g):
    """Cómo terminó un partido de fútbol, para debajo del marcador: «Penales», «Prórroga» (si hubo goles en ella) o «Final»."""
    if g.get("penales"):
        return "Penales"
    return "Prórroga" if sum(x for x in (g.get("p_pro"), g.get("pc_pro")) if _num(x)) > 0 else "Final"


def _marcador_tip(g):
    """Marcador de la ficha de una barra, como en las apps de resultados: escudo y sigla de cada equipo (el local a la izquierda, como
    se escribe un resultado; el equipo de la tarjeta resaltado) y, al medio, el resultado con los goles del ganador destacados.

    · Mercado del partido: el resultado final, cómo terminó (final, prórroga o penales) y los goles esperados (`xg`, `xg_riv`, si ESPN
      los trae) bajo cada equipo.
    · Mercado de un tiempo (`mitad`: 1 o 2, p. ej. «Total de goles del 1.er tiempo»): manda ese tiempo. Al medio va su marcador (goles
      de cada equipo en ese tiempo: `p1`/`pc1` o `p2`/`pc2`) con «1.er tiempo» debajo, y el resultado final y los goles esperados
      (que son de todo el partido) quedan en una línea aparte, más chica. Si ese partido no trae los goles del tiempo, como uno del
      partido."""
    mitad = g.get("mitad")
    gt = (g.get(f"p{mitad}"), g.get(f"pc{mitad}")) if mitad in (1, 2) else (None, None)
    por_tiempo = _num(gt[0]) and _num(gt[1])
    yo = ("yo", g.get("eq_abbr") or "", g.get("eq_logo"), g["pf"], g.get("xg"), gt[0])
    rv = ("", g.get("rival_abbr") or "", g.get("rival_logo"), g["pc"], g.get("xg_riv"), gt[1])
    a, b = (rv, yo) if g.get("sede") == "away" else (yo, rv)
    xg = _num(a[4]) and _num(b[4])

    def equipo(t):
        return (f'<span class="fx-tip-eq {t[0]}">{_escudo_tip(t[2])}<b>{_e(t[1])}</b>'
                + (f'<small>xG <b>{t[4]:.2f}</b></small>' if xg and not por_tiempo else "") + "</span>")

    def goles(x, y):
        return f'<b class="{"gana" if x > y else "pierde" if x < y else "empata"}">{_limpio(x)}</b>'
    k = 5 if por_tiempo else 3                                   # qué marcador va al medio: el del tiempo o el final
    debajo = '<small class="mitad">' + _TIEMPOS_TIP[mitad - 1] if por_tiempo else "<small>" + _final_tip(g)
    centro = f'<span class="fx-tip-gl"><span>{goles(a[k], b[k])}<i>–</i>{goles(b[k], a[k])}</span>{debajo}</small></span>'
    pie = ""
    if por_tiempo:   # el resultado final y los goles esperados, aparte: son de todo el partido
        como = {"Penales": " · penales", "Prórroga": " · con prórroga"}.get(_final_tip(g), "")
        pie = (f'<span class="fx-tip-fin"><span>Final{como} <b>{a[3]} – {b[3]}</b></span>'
               + (f'<span>xG <b>{a[4]:.2f} – {b[4]:.2f}</b></span>' if xg else "") + "</span>")
    return f'<span class="fx-tip-s{" mitad" if por_tiempo else ""}">{equipo(a)}{centro}{equipo(b)}{pie}</span>'


def _resultado_tip(g):
    """NBA: el resultado del equipo de la tarjeta («Ganó» / «Perdió», con el marcador) y las marcas de ese partido (back-to-back,
    estrellas que faltaron), con el mismo color que el punto de la barra."""
    pf, pc = g.get("pf"), g.get("pc")
    html = ""
    if _num(pf) and _num(pc):
        clase, txt = ("gana", "Ganó") if pf > pc else ("pierde", "Perdió") if pf < pc else ("", "Empató")
        html = (f'<span class="fx-tip-res {clase}"><span>{txt}' + (" · tiempo extra" if g.get("ot") else "")
                + f'</span><b>{pf} – {pc}</b></span>')
    marcas = ([("a", "Back-to-back")] if g.get("desc") == 0 else []) \
        + ([("r", "Sin " + ", ".join(g["bajas"]))] if g.get("bajas") else [])
    if marcas:
        html += '<span class="fx-tip-c">' + "".join(f'<i class="{k}">{_e(t)}</i>' for k, t in marcas) + "</span>"
    return html


def _tiempos_tip(t, fmt):
    """Lo de cada tiempo (y la prórroga, si hubo goles en ella): una barra partida en proporción y, debajo, cuánto fue en cada uno."""
    if not t:
        return '<span class="fx-tip-h0">Sin detalle por tiempo</span>'
    total = sum(x for x in t if x > 0)
    tramos = "".join(f'<i class="t{k}" style="flex-grow:{x / total:.3f}"></i>' for k, x in enumerate(t) if x > 0) if total else ""
    cifras = "".join(f'<span class="t{k}"><small>{r}</small><b>{fmt(x)}</b></span>' for k, (r, x) in enumerate(zip(_TIEMPOS_TIP, t)))
    return (f'<span class="fx-tip-h{" tres" if len(t) > 2 else ""}"><span class="fx-tip-hb">{tramos}</span>'
            f'<span class="fx-tip-hl">{cifras}</span></span>')


def _sino_txt(v, sino):
    """«Sí» / «No» de una barra de un mercado de sí/no (+1 / −1): si se dio lo que pregunta el mercado. En los de «No» (`sino` "no",
    p. ej. «Ambos anotan: No»), +1 es que NO se dio."""
    return "Sí" if (v > 0) == (sino == "si") else "No"


def _tip_barra(g, v, c, m, fmt, i, n, rotulo="", sino=""):
    """Ficha que aparece al pasar el mouse por una barra (solo CSS), en tres partes, como las fichas de las apps de resultados:
    · cabecera: torneo (`torneo`) y fecha; el rival y una pastilla «Cumple» / «No cumple». La sede no va: la dice la L / V de debajo
      de la barra;
    · el dato de la barra en grande con lo que cuenta (`unidad`, p. ej. «goles en el 1.er tiempo · entre ARS y RMA») y, en fútbol,
      cuánto fue en cada tiempo (`tiempos`);
    · el partido: en fútbol, el marcador con escudos y goles esperados (`eq_abbr`; en un mercado de un tiempo, primero el marcador de
      ese tiempo: ver _marcador_tip); en la NBA, el resultado y lo que pesa (back-to-back, bajas, tiempo extra).
    `m` (cuánto le sobró o le faltó respecto de la línea) no se muestra. Sin `unidad` (NBA, hándicap, ganador), junto al número va
    el nombre del mercado (`rotulo`, sin «(más/menos)»). En un mercado de sí/no (`sino`, ver Mercado.sino) no va «+1» / «−1» sino
    «Sí» / «No» (si se dio lo que pregunta el mercado; verde o rojo según cumplió la apuesta), y el mercado sin su «: Sí» / «: No»."""
    borde = max(1, round(n * .35))
    pos = " izq" if i < borde else " der" if i >= n - borde else ""   # sin «cqw», cerca de los extremos se ancla al borde de la tarjeta
    estado = "si" if c else "no"
    meta = "".join(f"<span>{_e(x)}</span>" for x in (g.get("torneo"), _fecha_tip(g.get("dia"))) if x)
    cab = ('<span class="fx-tip-cab">' + (f'<span class="fx-tip-meta">{meta}</span>' if meta else "")
           + f'<span class="fx-tip-tt"><b class="fx-tip-t">{"vs" if g.get("sede") != "away" else "@"} {_e(_nombre_rival(g))}</b>'
           + f'<em class="fx-tip-r {"ok" if c else "no"}">{"Cumple" if c else "No cumple"}</em></span></span>')
    unidad = ""
    if g.get("unidad"):
        sing, plur, de = g["unidad"]
        unidad = f'<span class="fx-tip-u"><b>{_e(sing if abs(v) == 1 else plur)}</b>' + (f"<small>{_e(de)}</small>" if de else "") + "</span>"
    elif rotulo:
        mercado = re.sub(r"\s*\([^)]*\)\s*$", "", rotulo)
        if sino:   # «Ambos anotan: No» → «Ambos anotan»: el «Sí» / «No» grande ya dice qué pasó
            mercado = re.sub(r":\s*(Sí|No)\s*$", "", mercado)
        unidad = f'<span class="fx-tip-u"><small>{_e(mercado)}</small></span>'
    tiempos = _tiempos_tip(g["tiempos"], fmt) if "tiempos" in g else ""
    grande = _sino_txt(v, sino) if sino else fmt(v)
    dato = f'<span class="fx-tip-d"><span class="fx-tip-n"><b class="fx-tip-v">{grande}</b>{unidad}</span>{tiempos}</span>'
    partido = _marcador_tip(g) if "eq_abbr" in g else _resultado_tip(g)
    return f'<span class="fx-tip{pos} fx-tip-{estado}" style="--i:{i};--n:{n}">{cab}{dato}{partido}</span>'


def _html_sedes_barras(juegos, denso):
    """Fila bajo las barras: una L (local) o una V (visita) debajo de cada una (N si fue en cancha neutral)."""
    letras = {"home": ("l", "L", "Local"), "away": ("v", "V", "Visita")}
    celdas = "".join(f'<span class="{c}" title="{t}"><b>{x}</b></span>'
                     for c, x, t in (letras.get(g.get("sede"), ("n", "N", "Cancha neutral")) for g in juegos))
    return f'<div class="fx-sd{denso}" aria-hidden="true">{celdas}</div>'


def _html_barras(juegos, vals, est, umbral, signo, rotulo="", sino=""):
    """Una barra por partido (verde = cumplió la línea), con sus marcas de back-to-back, estrella ausente y tiempo extra. En un mercado
    de sí/no (`sino`) la barra dice «Sí» / «No» en vez de «+1» / «−1»."""
    fmt = (lambda v: format(v, "+g")) if signo else (lambda v: format(v, "g"))
    txt = (lambda v: _sino_txt(v, sino)) if sino else fmt
    marcas = [_marcas_juego(g) for g in juegos]
    n = len(juegos)
    return "".join(
        f'<div class="fl-b {"ok" if c else ""}{" ot" if g.get("ot") else ""}{" vis" if g.get("sede") == "away" else " loc" if g.get("sede") == "home" else ""}" '
        f'aria-label="{_e(g["etq"])}: {txt(v)}" '
        f'style="height:{max((v - est.lo) / (est.hi - est.lo) * 100, 7):.0f}%;animation-delay:{min(i * .04, .6):.2f}s'
        f'{";opacity:%.2f" % (0.55 + 0.45 * min(1, m / est.escala)) if c else ""}">{txt(v)}{mh}'
        f'{_tip_barra(g, v, c, m, fmt, i, n, rotulo, sino)}</div>'
        for i, (v, c, g, m, (mh, mt)) in enumerate(zip(vals, est.cumple, juegos, est.margenes, marcas)))


def _html_estadisticas(est, vals, mercado, umbral, lado="Más de", hand=None, cosa=("", "")):
    """«Qué dicen los números»: una lectura en palabras, lo esencial (ya se cumplió, probabilidad estimada y cuota mínima) y las seis cifras de
    las que sale, cada una con lo que cuenta y qué significa (19 dic 2026: «que no haya que buscar en otra aplicación para entenderlo»)."""
    modo, direc, n = mercado.tipo, est.direc, est.n
    linea, dif = f"{abs(umbral):g}", est.mu - umbral
    if modo == "over":
        de_que = f"de {lado.lower()} {linea} {cosa[1]}".strip()
        frase = (f"Salen <b>{_cant(est.mu, cosa)}</b> de media por partido, "
                 + (f"justo la línea de {linea}." if abs(dif) < .05 else f'{abs(dif):.1f} {"más" if dif > 0 else "menos"} que la línea de {linea}.'))
    elif modo == "handicap":
        de_que = f"de cubrir el {hand:+g}"
        frase = f"Su diferencia media con el rival es de <b>{_cant(est.mu, cosa, True)}</b> por partido; con el hándicap de {hand:+g} queda en {_dec(est.mm, True)}."
    else:
        de_que = "de ganar" if mercado.tag == "GANADOR" else f"de tener más {cosa[1]} que el rival".replace("  ", " ")
        frase = f"Su diferencia media con el rival es de <b>{_cant(est.mu, cosa, True)}</b> por partido."
    signo = modo != "over"
    num = lambda x: _dec(x, signo)                                   # noqa: E731
    if est.tendencia:
        flecha, delta, k3, ult, antes = est.tendencia
        frase += (f' {dict(zip("↑↓→", ("Va en subida", "Va en bajada", "Se mantiene parejo")))[flecha]}: {num(ult)} en los últimos {k3} partidos '
                  f"y {num(antes)} en los {n - k3} anteriores.")
        tend = (f"{flecha} {_dec(delta, True)}", f"{num(ult)} en los últimos {k3}, antes {num(antes)}", "" if flecha == "→" else "pos" if direc * delta > 0 else "neg")
    else:
        tend = ("—", "se ve desde 6 partidos", "")
    if est.prob is not None:
        frase += f" {_por_que(est)}"
    esencial = [
        ("Ya se cumplió", f"{est.pct}%", f"{est.k} de {n} partidos", "pos" if est.pct >= 50 else "neg", "Veces que se cumplió en los partidos de arriba."),
        ("Probabilidad estimada", "—" if est.prob is None else f"{est.prob}%", de_que if est.prob is not None else "todos los partidos dieron lo mismo",
         "" if est.prob is None else "pos" if est.prob >= 50 else "neg",
         "Para el próximo partido, con el promedio reciente y la variación. No cuenta quién es el rival. Es una estimación, no una garantía."),
        ("Cuota mínima", "—" if not est.prob else f"{100 / est.prob:.2f}", "si tu casa paga menos, no compensa", "",
         "La cuota que equilibra la probabilidad estimada: 100 entre el porcentaje."),
    ]
    facil = direc * (est.justa - umbral)      # > 0: la línea elegida es más fácil que la pareja
    esta = f"{hand:+g}" if modo == "handicap" else linea
    pareja = ("con ese hándicap sería mitad y mitad" if modo == "ganador" else "es la elegida: mitad y mitad" if facil == 0 else
              f'ahí sería mitad y mitad; {esta} es más {"fácil" if facil > 0 else "difícil"}')
    if modo == "ganador":
        seguidas = next((i for i, x in enumerate(reversed(est.cumple)) if x != est.cumple[-1]), n)
        frente = ("Racha actual", f"{seguidas} seguido{'s' if seguidas != 1 else ''}", "cumpliéndose" if est.cumple[-1] else "sin cumplirse", "pos" if est.cumple[-1] else "neg",
                  "Partidos seguidos, contando desde el último, con el mismo resultado.")
    else:
        frente = ("Frente al hándicap" if signo else "Frente a la línea", _dec(est.mm if signo else dif, True),
                  f"{cosa[1] or 'de media'}, ya sumado el {hand:+g}" if signo else "justo en la línea" if abs(dif) < .05 else
                  f'{cosa[1] or "de media"} {"por encima" if dif > 0 else "por debajo"} de {linea}', "pos" if est.mm > 0 else "neg" if est.mm < 0 else "",
                  "Cuánto se separa su promedio de la línea. Verde: a favor de lo elegido.")
    bajo, alto = min(vals), max(vals)
    seis = [
        ("Diferencia media" if signo else "Promedio", num(est.mu), f"{cosa[1]} por partido".strip(), "", "Promedio simple de estos partidos."),
        ("Diferencia reciente" if signo else "Promedio reciente", num(est.mu_p), "lo último pesa más", "",
         "Promedio en el que cada partido anterior vale un 10 % menos que el siguiente."),
        frente,
        ("Tendencia", tend[0], tend[1], tend[2], "Promedio de los partidos más recientes menos el de los anteriores."),
        ("Variación", f"± {est.sd:.1f}", f"de {_valor(bajo, ('', ''), signo)} a {_valor(alto, cosa, signo)}, según el partido", "",
         "Desviación estándar: cuánto se aleja un partido normal del promedio. Cuanto más baja, más regular es."),
        ("Hándicap parejo" if signo else "Línea pareja", _valor(-est.justa + 0, ("", ""), True) if signo else f"{est.justa:g}", pareja, "",
         "La línea que deja su promedio reciente en el centro."),
    ]
    return f'<p class="eq-t">{frase}</p>{_cuadros(esencial)}{_cuadros(seis)}'


def _por_que(est):
    """Por qué la probabilidad estimada no es lo mismo que las veces que se cumplió: de las tres cosas que las separan, la que más pesa."""
    dif = est.prob - est.pct
    if abs(dif) < 5:
        return f"La estimación para el próximo ({est.prob}%) va en línea con las veces que ya se cumplió ({est.pct}%)."

    def normal(margen):
        return 50 * (1 + math.erf(margen / est.sd / math.sqrt(2)))
    sube = 1 if dif > 0 else -1
    reciente = est.direc * (est.mu_p - est.mu)
    a_favor, en_contra = [m for m in est.margenes if m > 0], [-m for m in est.margenes if m <= 0]
    margen = mean(a_favor) - mean(en_contra) if a_favor and en_contra else 0          # > 0: se cumple por más de lo que falla
    pocos = f"{est.n} partidos son pocos para {'darlo por hecho' if sube < 0 else 'descartarlo'}" if (est.pct - 50) * sube < 0 else ""
    causas = [
        (normal(est.mm) - est.pct, ("cuando se cumple es por más margen que cuando falla" if sube > 0 else "cuando falla es por más margen que cuando se cumple")
         if margen * sube > 0 else pocos),
        (normal(est.mm + reciente) - normal(est.mm), f'lo más reciente va {"a favor" if sube > 0 else "en contra"}'),
        (est.prob - normal(est.mm + reciente), pocos)]
    porque = next((txt for peso, txt in sorted(causas, key=lambda c: -c[0] * sube) if txt and peso * sube > 0), pocos or "mira cuánto salió en cada partido, no solo si pasó la línea")
    return f'La estimación para el próximo ({est.prob}%) es más {"alta" if sube > 0 else "baja"} que las veces que ya se cumplió ({est.pct}%) porque {porque}.'


def _html_estadisticas_sino(est):
    """Lo mismo para un mercado de sí/no («Ambos anotan», «Hay gol en el 1.er tiempo»…): promedio, variación o línea pareja de una serie de
    +1 / −1 no dicen nada. Van las veces que se cumplió en los últimos 5, la racha, el % con lo reciente pesando más y la tendencia."""
    c, n = list(est.cumple), est.n
    ult = c[-5:]
    seguidas = next((i for i, x in enumerate(reversed(c)) if x != c[-1]), n) if c else 0
    pesos = [0.9 ** (n - 1 - i) for i in range(n)]
    pond = round(100 * sum(p for p, x in zip(pesos, c) if x) / sum(pesos)) if n else 0
    va = bool(c and c[-1])
    frase = (f"Se cumplió en <b>{est.k} de {n} partidos</b> ({est.pct}%) y en {sum(ult)} de los últimos {len(ult)}. "
             + (f'Lleva {seguidas} seguidos {"cumpliéndose" if va else "sin cumplirse"}.' if seguidas > 1 else f'En el último {"sí" if va else "no"} se cumplió.'))
    datos = [
        ("Últimos 5", f"{sum(ult)} de {len(ult)}", "veces que se cumplió", "pos" if 2 * sum(ult) > len(ult) else "neg", "Veces que se cumplió en los 5 más recientes."),
        ("Racha actual", f"{seguidas} seguido{'s' if seguidas != 1 else ''}", "cumpliéndose" if va else "sin cumplirse", "pos" if va else "neg",
         "Partidos seguidos, contando desde el último, con el mismo resultado."),
        ("Acierto reciente", f"{pond}%", "lo último pesa más", "pos" if pond >= 50 else "neg",
         "Porcentaje de veces que se cumplió en el que cada partido anterior vale un 10 % menos que el siguiente."),
    ]
    if n >= 6:   # último tercio contra el resto, como la tendencia de los demás mercados
        k3 = max(3, n // 3)
        p_ult, p_antes = round(100 * sum(c[-k3:]) / k3), round(100 * sum(c[:-k3]) / (n - k3))
        flecha = "↑" if p_ult - p_antes >= 10 else "↓" if p_antes - p_ult >= 10 else "→"
        datos.append(("Tendencia", f"{flecha} {p_ult}%", f"en los últimos {k3}, antes {p_antes}%", {"↑": "pos", "↓": "neg"}.get(flecha, ""),
                      f"Se cumplió en el {p_ult} % de los últimos {k3} y en el {p_antes} % de los anteriores."))
    return f'<p class="eq-t">{frase}</p>{_cuadros(datos)}'


def _html_contexto(juegos, ventana, cumple):
    """(bloque «Según el descanso y las estrellas», estrellas de la ventana): cuántas veces cumplió la línea en cada caso."""
    def _frac(sel):
        idx = [i for i, x in enumerate(sel) if x]
        if not idx:
            return None
        kk = sum(cumple[i] for i in idx)
        p = round(100 * kk / len(idx))
        return f"{kk} de {len(idx)}", "pos" if p >= 50 else "neg", len(idx), p

    grupos = []
    if any(g.get("desc") == 0 for g in juegos):
        grupos += [("⏱️ Back-to-back", [g.get("desc") == 0 for g in juegos], "Partidos jugados sin día de descanso."),
                   ("😴 Con descanso", [(g.get("desc") or 0) > 0 for g in juegos], "Partidos con al menos un día de descanso.")]
    estrellas = (ventana[-1].get("_estrellas") or []) if ventana else []
    if any(g.get("bajas") for g in juegos):
        quienes = ", ".join(estrellas)
        grupos += [("🩹 Sin estrella", [bool(g.get("bajas")) for g in juegos],
                    f"Partidos en que faltó alguna de las 2 estrellas de la ventana ({quienes}). Se detecta porque no aparece en el box score."),
                   ("⭐ Con estrellas", [g.get("bajas") == [] for g in juegos], "Partidos con las 2 estrellas en cancha.")]
    tiles = []
    for rot, sel, ayuda in grupos:
        f = _frac(sel)
        if f:
            tiles.append((rot, f[0], f"se cumplió el {f[3]}%" + (' <span class="fx-poco">(pocos partidos)</span>' if f[2] < 3 else ""), f[1], ayuda))
    bloque = _seccion("Según el descanso y las estrellas", "Cuántas veces se cumplió en cada caso") + _cuadros(tiles) if tiles else ""
    return bloque, estrellas


def _html_leyenda(juegos, corte=""):
    """Qué es cada cosa de las barras, justo debajo de ellas. `corte`: la línea dibujada («2.5»), si tiene sentido."""
    sedes = {g.get("sede") for g in juegos}
    items = [("ok", "", "se cumplió"), ("no", "", "no se cumplió")] + ([("raya", "", f"la línea, {corte}")] if corte else []) \
        + [(c, x, txt) for sede, c, x, txt in (("home", "l", "L", "de local"), ("away", "v", "V", "de visita"), ("neutral", "n", "N", "cancha neutral")) if sede in sedes] \
        + ([("a", "", "back-to-back")] if any(g.get("desc") == 0 for g in juegos) else []) \
        + ([("r", "", "faltó una estrella")] if any(g.get("bajas") for g in juegos) else []) \
        + ([("o", "", "tiempo extra")] if any(g.get("ot") for g in juegos) else [])
    return '<div class="eq-ley">' + "".join(f'<span><i class="{c}">{x}</i>{txt}</span>' for c, x, txt in items) + "</div>"


def _por_sede(juegos, vals, cumple):
    """{sede: (veces que cumplió, partidos, promedio)} separando partidos de local («home») y de visita («away»)."""
    out = {}
    for sede in ("home", "away"):
        idx = [i for i, g in enumerate(juegos) if g.get("sede") == sede]
        if idx:
            out[sede] = (sum(cumple[i] for i in idx), len(idx), mean(vals[i] for i in idx))
    return out


def _pct_sede(d, sede):
    return round(100 * d[sede][0] / d[sede][1])


def _celda_sede(icono, nombre, dato, signo, top=False, sino=False, cosa=("", ""), proximo=False):
    if not dato:
        return f'<div class="fx-sede vacio"><span class="fx-t">{icono} {nombre}</span><em>sin partidos</em></div>'
    k, n, m = dato
    p = round(100 * k / n)
    marca = '<i class="eq-prox" title="Su próximo partido lo juega así">próximo<span> partido</span></i>' if proximo else ""
    detalle = f"se cumplió el {p}%" + ("" if sino else f", {'diferencia media' if signo else 'promedio'} {_cant(m, cosa, signo)}")   # sí/no: el promedio de +1 / −1 no dice nada
    detalle += ' <span class="fx-poco">(pocos partidos)</span>' if n < 3 else ""
    return (f'<div class="fx-sede {"si" if p >= 50 else "no"}{" top" if top else ""}">'
            f'<span class="fx-t">{icono} {nombre}{marca}</span><b>{k} de {n}</b>'
            f'<div class="fx-bar"><i style="width:{p}%"></i></div>'
            f'<small>{detalle}</small></div>')


def _html_fallos(juegos, vals, cumple, signo, titulo, ok_txt, maximo=10, sino=False, cosa=("", "")):
    """Los partidos en que NO se cumplió la línea (el más reciente primero), en columnas: L / V como debajo de las barras, el rival y lo que
    salió ese día (una diferencia va en palabras: «perdió por 1»; en un mercado de sí/no, sin valor: sería un «−1»)."""
    fallos = [(g, v) for g, v, c in zip(juegos, vals, cumple) if not c][::-1]
    if not fallos:
        return f'<p class="eq-t ok">✅ {ok_txt}</p>'
    letras = {"home": ("l", "L"), "away": ("v", "V")}
    celdas = "".join(
        f'<span class="eq-f" title="{_e(_nombre_rival(g))}{_e(_cuando(g))}"><i class="{letras.get(g.get("sede"), ("n", "N"))[0]}">{letras.get(g.get("sede"), ("n", "N"))[1]}</i>'
        f'<b><small>vs</small> {_e(_nombre_rival(g) if "per" in g else g.get("rival") or "?")}</b>{"" if sino else f"<em>{_diferencia(v, cosa) if signo else _valor(v, cosa)}</em>"}</span>'
        for g, v in fallos[:maximo])
    mas = f'<span class="eq-f mas"><b>y {len(fallos) - maximo} más</b></span>' if len(fallos) > maximo else ""
    return (_seccion(titulo, f"{len(fallos)} de {len(vals)} partidos, del más reciente al más antiguo") + f'<div class="eq-l">{celdas}{mas}</div>')


def _html_sede(juegos, vals, cumple, signo, sino=False, cosa=("", ""), proximo=None):
    """Bloque «Local y visita»: cuántas veces se cumple la línea en cada sede y dónde rinde mejor. `proximo`: en qué sede juega el próximo."""
    d = _por_sede(juegos, vals, cumple)
    if not d:
        return ""
    mejor = None
    if len(d) == 2:
        ph, pa = _pct_sede(d, "home"), _pct_sede(d, "away")
        if abs(ph - pa) >= 15:
            mejor = "home" if ph > pa else "away"
            veredicto = f'Se cumple más {"de local" if mejor == "home" else "de visita"}: {max(ph, pa)}% contra {min(ph, pa)}%'
        else:
            veredicto = f"Se cumple parecido: {ph}% de local y {pa}% de visita"
    else:
        veredicto = "Solo hay partidos de una sede en esta ventana"
    return (_seccion("Local y visita", veredicto)
            + f'<div class="fx-sedes">{_celda_sede("🏠", "De local", d.get("home"), signo, mejor == "home", sino, cosa, proximo == "home")}'
              f'{_celda_sede("✈️", "De visita", d.get("away"), signo, mejor == "away", sino, cosa, proximo == "away")}</div>')


# Qué dato del partido del RIVAL equivale a «lo que permite» frente a la estadística del equipo.
#   "permite": lo que el rival deja hacer a sus oponentes (su dato «r_…» = lo que hizo el contrario en sus partidos)
#   "ataca":   la estadística es algo que el equipo concede (puntos recibidos…): se compara con lo que el rival logra
#   "comun":   dato del partido entero (total, ritmo): se mira cómo salen los partidos del rival
CAMPOS_EXTRA = {}   # campo -> (campo del rival, signo, tipo): lo registra otro deporte (fútbol) para reutilizar esta tarjeta


def _campo_permitido(campo):
    """(campo que se lee en los partidos del rival, signo, tipo)."""
    if campo in CAMPOS_EXTRA:
        return CAMPOS_EXTRA[campo]
    if campo in ("total", "ritmo", "tri_t", "ftm_t", "dos_t") or campo[:2] in ("tq", "th"):
        return campo, 1, "comun"
    if campo == "pf":
        return "pc", 1, "permite"
    if campo == "pc":
        return "pf", 1, "ataca"
    if campo == "ortg":
        return "drtg", 1, "permite"
    if campo == "drtg":
        return "ortg", 1, "ataca"
    if campo in ("margen", "gft", "g2", "gtri") or campo[:2] in ("gq", "gh"):
        return campo, -1, "permite"     # una diferencia a favor del equipo es una diferencia en contra del rival
    if campo[:2] == "pq":
        return f"r_q{campo[2:]}", 1, "permite"
    if campo[:2] == "ph":
        return f"r_ph{campo[2:]}", 1, "permite"
    return f"r_{campo}", 1, "permite"


def _frase_rival(tipo, mercado, mas, k, n, r, lin, de_que, hand, mu, cosa):
    """En palabras: qué se miró en los partidos del rival y cuántas veces se dio."""
    cuenta = f"en <b>{k} de {n} partidos</b>"
    if mercado.tipo == "handicap":
        return f"Los rivales de {r} habrían cubierto el {hand:+g} {cuenta}."
    if mercado.tipo == "ganador":
        return f"«{de_que}» se dio {cuenta} de {r}." if tipo == "comun" else f"Los rivales de {r} cumplieron «{de_que}» {cuenta}."
    cifra, pasa = f"<b>{_cant(mu, cosa)}</b>", "de más de" if mas else "de menos de"
    veces = f"y {k} de {n} fueron {pasa} {lin}."
    if tipo == "permite":
        return f"Contra {r}, sus rivales promedian {cifra} por partido, {veces}"
    if tipo == "ataca":
        return f"{r} promedia {cifra} por partido, {veces}"
    return f"En los partidos de {r} salen {cifra} de media, {veces}"


_VEREDICTOS_RIVAL = ("A favor", "Parejo", "En contra")


def _html_permite(est, mercado, umbral, lado, rival, etiqueta="", hand=None, cosa=("", ""), equipo="el equipo"):
    """(bloque «El rival», sus partidos en que no se dio): la MISMA condición de la tarjeta sobre los últimos partidos del rival."""
    campo, signo, tipo = _campo_permitido(mercado.campo)
    r = _e(rival.get("nombre") or rival["abbr"])
    jr = [g for g in rival["juegos"] if g.get(campo) is not None]
    titulo = f"El rival: {r}"
    if len(jr) < 3:
        return f'{_seccion(titulo)}<p class="eq-t">No hay datos suficientes de {r} para esta estadística.</p>', ""
    vr = [signo * g[campo] for g in jr]
    mas = mercado.tipo == "handicap" or lado == "Más de"
    cr = [v > umbral for v in vr] if mas else [v < umbral for v in vr]
    n, k = len(vr), sum(cr)
    pr = round(100 * k / n)
    nivel = "ok" if pr >= 60 else "no" if pr <= 40 else "medio"
    veredicto = _VEREDICTOS_RIVAL[("ok", "medio", "no").index(nivel)]
    cumple, equipo = est.pct >= 50, equipo[:1].upper() + equipo[1:]
    suele = f"{equipo} suele cumplirla" if est.pct >= 60 else f"{equipo} la cumple en el {est.pct}% de sus partidos"
    if nivel == "medio":
        cruce = f"{r} queda en el medio: no confirma ni contradice."
    elif cumple and nivel == "ok":
        cruce = f"{'Coinciden: ' if est.pct >= 60 else ''}{suele} y los de {r} van en la misma dirección."
    elif cumple:
        cruce = f"{'Se contradicen: ' if est.pct >= 60 else ''}{suele}, pero los de {r} van en contra."
    elif nivel == "ok":
        cruce = f"{equipo} no la cumple seguido, pero los partidos de {r} sí van en esa dirección."
    else:
        cruce = f"Coinciden en contra: ni {equipo} ni los partidos de {r} suelen cumplirla."
    mu, dif = mean(vr), mercado.tipo != "over"
    lin, sino = f"{abs(umbral):g}", bool(mercado.sino)
    de_que = _e(re.sub(r"\s*\([^)]*\)\s*$", "", etiqueta))
    frase = _frase_rival(tipo, mercado, mas, k, n, r, lin, de_que, hand, mu, cosa)
    if sino:          # sí/no: el promedio de +1 / −1 no dice nada
        medio = ("Últimos 5", f"{sum(cr[-5:])} de {len(cr[-5:])}", "veces que se dio", "", "Veces que se dio en sus 5 partidos más recientes.")
    elif dif:         # la diferencia, vista desde el propio rival, como la lista de abajo («ganó por 2»)
        medio = ("Diferencia media", _dec(signo * mu, True), f"{cosa[1]} por partido".strip(), "", f"Lo que {r} le saca en promedio a sus rivales (con menos, lo que le sacan).")
    else:
        medio = ("Promedio", _dec(mu), f"{cosa[1]} por partido".strip(), "", f"Promedio de los partidos de {r}.")
    cifras = [("Se dio en sus partidos", f"{pr}%", f"{k} de {n} partidos", {"ok": "pos", "no": "neg"}.get(nivel, "mid"), "La misma línea, en los últimos partidos del rival."), medio]
    d = _por_sede(jr, vr, cr)
    for sede, nombre in (("home", "De local"), ("away", "De visita")):
        if sede in d:
            kk, nn, _ = d[sede]
            cifras.append((nombre, f"{kk} de {nn}", f"se dio el {round(100 * kk / nn)}%" + (", así juega el próximo" if rival.get("sede") == sede else ""), "", ""))
        else:
            cifras.append((nombre, "—", "sin partidos", "", ""))
    return (f'{_seccion(titulo, f"""<i class="eq-v {nivel}">{veredicto}</i>""")}<p class="eq-t"><b>{cruce}</b> {frase}</p>{_cuadros(cifras)}',
            _html_fallos(jr, [g[campo] for g in jr], cr, dif, f"Partidos de {r} en que no se dio", f"Se dio contra todos los rivales de {r}.", sino=sino, cosa=cosa))


def _logo_seguro(url):
    """URL de escudo apta para un <img>: https o insignia SVG en base64, sin comillas ni paréntesis. "" si no sirve."""
    url = url if isinstance(url, str) else ""
    ok = url.startswith("https://") or url.startswith("data:image/svg+xml;base64,")
    return url if ok and not any(c in url for c in "\"'()<> \\") else ""


def _etiquetas_rival(juegos):
    """Fila bajo las barras: el escudo pequeño de cada rival (`rival_logo`) y debajo «vs LIV» / «@ LIV».
    Si ningún partido trae escudo, solo el texto de siempre; si faltan algunos, un círculo vacío los mantiene alineados."""
    logos = [_logo_seguro(g.get("rival_logo")) for g in juegos]
    if not any(logos):
        return "".join(f'<span>{_e(g["etq"])}</span>' for g in juegos)

    def texto(etq):   # «vs» / «@» aparte: si la fila es angosta (móvil) se oculta y queda la sigla; la sede ya la dice la L / V de debajo de la barra
        m = re.match(r"^(vs|@)\s+(.+)$", etq)
        return f"<small>{_e(m.group(1))} </small>{_e(m.group(2))}" if m else _e(etq)
    return "".join(
        f'<span class="fx-rv" title="{_e(str(g.get("rival") or g["etq"]))}">'
        + (f'<img src="{_e(u)}" alt="" loading="lazy">' if u else '<em aria-hidden="true"></em>')
        + f'<i>{texto(str(g["etq"]))}</i></span>'
        for g, u in zip(juegos, logos))


def _html_tarjeta(eq, juegos, ventana, vals, est, mercado, umbral, lado, etiqueta, hand, h2h, ctx, rival=None, equipo=""):
    """Arma la tarjeta con los números de `est`. `juegos` y `vals` son los partidos que tienen dato de este mercado."""
    n, k, pct = est.n, est.k, est.pct
    modo, clave = mercado.tipo, mercado.campo
    barras = _html_barras(juegos, vals, est, umbral, signo=modo != "over", rotulo=etiqueta, sino=mercado.sino)
    bloque_ctx, estrellas = _html_contexto(juegos, ventana, est.cumple)
    aviso = f'<div class="fl-aviso">⚠️ Muestra pequeña ({n} partidos): tómalo con cautela.</div>' if n < 8 else ""
    denso = " denso" if n > 10 else ""
    # con muchos partidos las etiquetas de rival no caben: quedan en el texto que sale al pasar el mouse
    riv = ('<div class="fl-riv' + denso + '">' + _etiquetas_rival(juegos) + "</div>") if n <= 15 else ""
    ventana_txt = f"{n} enfrentamientos directos" if h2h else f"últimos {n} partidos"
    if modo == "ganador":
        tag, grande = mercado.tag, mercado.grande
        resumen = f"{mercado.verbo} {k} de {n}"
    elif modo == "handicap":
        tag, grande = "HÁNDICAP", f"{hand:+g}"
        resumen = f"Cubrió el hándicap en {k} de {n}"
    else:
        tag, grande = lado.upper(), f"{abs(umbral):g}"   # puntos/triples nunca llevan signo
        resumen = f'{"Superó" if lado == "Más de" else "Quedó bajo"} la línea en {k} de {n}'
    clase = "si" if pct >= 50 else "no"
    sino = bool(mercado.sino)
    cosa, signo = _cosa(juegos, clave), modo != "over"
    h = (ctx or {}).get("hoy") or {}
    proximo = h.get("sede") or ({"v": "home", "@": "away"}.get(str(h.get("etq"))[:1]) if h else None)
    leyenda = _html_leyenda(juegos, f"{abs(umbral):g}" if modo == "over" else "")
    # las cifras, con un título que dice de qué son: el mercado (sin «(más/menos)») y la ventana
    de_que = re.sub(r"\s*\([^)]*\)\s*$", "", etiqueta)
    el_rival, rival_no = _html_permite(est, mercado, umbral, lado, rival, etiqueta, hand, cosa, _e(eq["nombre"])) if rival else ("", "")
    # primero lo que se concluye y las cifras; al final, las listas. Así, con dos equipos lado a lado, los mismos bloques quedan a la misma altura
    bloques = [
        _seccion("Qué dicen los números", f"{_e(de_que)}, {ventana_txt}") + (_html_estadisticas_sino(est) if sino else _html_estadisticas(est, vals, mercado, umbral, lado, hand, cosa)) + aviso,
        _html_sede(juegos, vals, est.cumple, signo, sino, cosa, proximo),
        equipo, bloque_ctx, _html_proximo(h), el_rival, _html_bajas(ctx, estrellas),
        _html_fallos(juegos, vals, est.cumple, signo, "Cuándo no se cumplió", "Se cumplió contra todos los rivales de esta ventana.", sino=sino, cosa=cosa),
        rival_no]
    abajo = "".join(f"<section>{x}</section>" for x in bloques if x)
    return f"""
<div class="fl eq" style="--tc:{_e(eq.get('color') or '#4f46e5')}">
  <img class="fl-logo" src="{_e(eq['logo'])}" alt="">
  <div class="fl-nombre">{_e(eq['nombre'])}</div>
  <div class="fl-ctx">{_e(etiqueta)} · {ventana_txt}</div>
  <div class="fl-fila fx-fila">
    <div><div class="fl-tag {clase}">{tag}</div><div class="fl-linea">{grande}</div></div>
    <div class="fx-anillo {clase}" style="--p:{pct};--n:{pct}" role="img" aria-label="{pct}% ({k} de {n})"><i></i><b><span class="fx-num"></span><small>{k} de {n}</small></b></div>
  </div>
  <div class="fx-resumen {'v' if pct >= 50 else 'r'}">{resumen}</div>
  <div class="fl-barras{denso}"><div class="corte" style="bottom:{(umbral - est.lo) / (est.hi - est.lo) * 100:.1f}%"></div>{barras}</div>
  {_html_sedes_barras(juegos, denso)}{riv}{leyenda}
  <div class="eq-b">{abajo}</div>
</div>""".replace("$", "&#36;")


def _tarjeta(eq, juegos, mercado, umbral, lado, etiqueta, hand=None, h2h=False, ctx=None, rival=None, equipo=""):
    """HTML de una tarjeta. `mercado` es un Mercado: su tipo decide si es 'over' (más/menos de umbral), 'handicap'
    (margen + hándicap > 0) o 'ganador'.

    ctx = {"hoy": próximo partido, "bajas": lesionados} (opcional, ver _contexto_hoy y _bajas_hoy).
    rival = {"nombre", "abbr", "juegos", "sede"} (opcional): sus partidos recientes, para ver si permite la línea.
    equipo = HTML de un bloque propio del deporte (opcional): va después de las cifras, p. ej. «Cómo llega el equipo» en fútbol."""
    ventana = juegos  # todos los partidos de la ventana, aunque alguno no tenga dato de este mercado
    clave = mercado.campo
    con_dato = [g for g in juegos if g.get(clave) is not None]
    if not con_dato:
        return f'<div class="fl eq"><div class="fl-nombre">{_e(eq["nombre"])}</div><div class="fl-ctx">Sin datos de {etiqueta.lower()}.</div></div>'
    vals = [g[clave] for g in con_dato]
    est = _estadisticas(vals, umbral, lado, mercado.tipo)
    return _html_tarjeta(eq, con_dato, ventana, vals, est, mercado, umbral, lado, etiqueta, hand, h2h, ctx, rival, equipo)


# ---------------------------------------------------------------------------
# Imagen para historias (botón «📸 Historia»): el mismo diseño 1080 × 1920 que en Jugadores (historia_ig.py)
# ---------------------------------------------------------------------------
def _wilson(k, n, z=1.96):
    """Rango probable (Wilson 95 %) del porcentaje real: (bajo, alto) en enteros; None si no hay partidos."""
    if n <= 0:
        return None
    p = k / n
    d = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / d
    medio = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0, round(100 * (centro - medio))), min(100, round(100 * (centro + medio)))


def _frase_sedes(d):
    """Misma frase del bloque «Local vs visita» de la tarjeta, sin emojis (la fuente de la imagen no los dibuja)."""
    if len(d) < 2:
        return "Solo hay partidos de una sede en esta ventana"
    ph, pa = _pct_sede(d, "home"), _pct_sede(d, "away")
    if abs(ph - pa) >= 15:
        return f'Se cumple más {"de local" if ph > pa else "de visita"} ({max(ph, pa)}% vs {min(ph, pa)}%)'
    return f"Rinde parecido en casa y de visita ({ph}% · {pa}%)"


def _historia_equipo(eq, juegos, mercado, umbral, lado, etiqueta, hand=None, h2h=False, ctx=None):
    """Historia (imagen) con los mismos números que la tarjeta de pantalla. None si no hay datos de este mercado."""
    clave = mercado.campo
    con_dato = [g for g in juegos if g.get(clave) is not None]
    if not con_dato:
        return None
    vals = [g[clave] for g in con_dato]
    est = _estadisticas(vals, umbral, lado, mercado.tipo)
    modo, n, k = mercado.tipo, est.n, est.k
    logos = {e["id"]: e["logo"] for e in _equipos()}
    pesos = [0.9 ** (n - 1 - i) for i in range(n)]                       # mismo peso que «Ponderado»: lo reciente vale más
    pond = round(100 * sum(p for p, c in zip(pesos, est.cumple) if c) / sum(pesos))
    por_sede = _por_sede(con_dato, vals, est.cumple)
    prox = (ctx or {}).get("hoy") or {}
    extra = {}
    if modo == "ganador":
        extra = dict(tag=mercado.tag, linea_txt=mercado.grande, veredicto=f"{mercado.verbo} {k} de {n}")
    elif modo == "handicap":
        extra = dict(tag="HÁNDICAP", linea_txt=f"{hand:+g}", veredicto=f"Cubrió el hándicap en {k} de {n}")
    return historia_ig.Historia(
        nombre=eq["nombre"], stat=etiqueta, stat_txt=etiqueta, lado=lado, linea=umbral, valores=vals,
        estados=["ok" if c else "no" for c in est.cumple], pct=est.pct, k=k, n_validos=n,
        rivales=[g["etq"] for g in con_dato], escudos=[logos.get(str(g.get("rival_id")), "") for g in con_dato],
        descansos=[g.get("desc") for g in con_dato], logo_url=eq["logo"], equipo=True,
        proximo=prox.get("etq", ""), proximo_logo_url=logos.get(str(prox.get("rival_id")), "") if prox else "",
        resumen=(mean(vals), median(vals), min(vals), max(vals), est.sd),
        etiqueta=f"{n} enfrentamientos directos" if h2h else f"últimos {n} partidos",
        pond=pond, rango=_wilson(k, n), piso=est.lo, techo=est.hi, signo=modo != "over",
        ots=[bool(g.get("ot")) for g in con_dato], bajas=[bool(g.get("bajas")) for g in con_dato],
        sedes=(por_sede.get("home"), por_sede.get("away")), sedes_txt=_frase_sedes(por_sede), **extra)


def _boton_historia(key, *args, **kw):
    """Botón «📸 Historia» de una tarjeta de equipo. Un fallo al preparar la imagen nunca debe romper la página."""
    try:
        h = _historia_equipo(*args, **kw)
    except Exception:  # noqa: BLE001
        h = None
    if h is not None:
        historia_ig.boton(key, h)


def _armar_rival(otro, serie_otro, ctx, por_id, temporadas, n, sin_ot):
    """Datos del rival para el bloque «¿lo permite?».

    `otro` es el otro equipo elegido (comparación o cruce directo); si no hay, se usa el rival del próximo partido."""
    prox = (ctx or {}).get("hoy")
    if otro:
        r, serie = otro, serie_otro
    elif prox and prox.get("rival_id") in por_id:
        r = por_id[prox["rival_id"]]
        serie = _serie_equipo(r["id"], temporadas, n, sin_ot=sin_ot)
    else:
        return None
    if not serie:
        return None
    sede = None
    if prox and prox.get("rival_id") == r["id"]:
        sede = "away" if prox.get("sede") == "home" else "home"   # el rival juega en la sede contraria
    return {"nombre": r["nombre"], "abbr": r["abbr"] or r["nombre"][:3], "juegos": serie, "sede": sede}


_CSS_MEJORAS = """
.fl.eq{--fx-ok:#4ade80;--fx-no:#f87171;--fx-mid:#fbbf24;--fx-mute:rgba(226,232,240,.62)}
.fl.eq .fx-fila{display:flex;align-items:center;justify-content:space-between;gap:16px;margin:14px 0 6px}
.fx-anillo{position:relative;width:104px;height:104px;flex:none;--fx-c:var(--fx-ok)}
.fx-anillo.no{--fx-c:var(--fx-no)}
.fx-anillo i{position:absolute;inset:0;border-radius:50%;--fx-p:var(--p);animation:fx-llenar 1.1s cubic-bezier(.22,.8,.3,1) .1s both;
  background:conic-gradient(var(--fx-c) calc(var(--fx-p) * 1%),rgba(255,255,255,.09) 0);
  -webkit-mask:radial-gradient(farthest-side,transparent calc(100% - 10px),#000 calc(100% - 9px));
  mask:radial-gradient(farthest-side,transparent calc(100% - 10px),#000 calc(100% - 9px));
  filter:drop-shadow(0 0 8px color-mix(in srgb,var(--fx-c) 45%,transparent))}
.fx-anillo b{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;
  font-size:1.75rem;line-height:1;color:var(--fx-c);font-variant-numeric:tabular-nums}
.fx-anillo b small{display:block;margin-top:4px;font-size:.62rem;font-weight:600;letter-spacing:.04em;color:var(--fx-mute)}
.fx-resumen{margin:8px 0 4px;padding:7px 12px;border-radius:10px;font-size:.76rem;font-weight:700;letter-spacing:.03em;
  background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.07);color:var(--fx-mute)}
.fx-resumen.v{color:var(--fx-ok);background:rgba(74,222,128,.09);border-color:rgba(74,222,128,.25)}
.fx-resumen.r{color:var(--fx-no);background:rgba(248,113,113,.09);border-color:rgba(248,113,113,.25)}
.fl.eq .fl-b{transition:box-shadow .15s}
/* local o visita: una L / V debajo de cada barra, alineada con ella (mismo relleno y separación que la fila de barras) */
.fl.eq .fx-sd{display:flex;gap:5px;margin-top:6px;padding:0 4px}
.fl.eq .fx-sd.denso{gap:3px}
.fl.eq .fx-sd span{flex:1 1 0;min-width:0;display:flex;justify-content:center}
.fl.eq .fx-sd b{display:flex;align-items:center;justify-content:center;width:min(17px,100%);aspect-ratio:1;border-radius:50%;
  font-size:.6rem;font-weight:800;line-height:1;color:#fff;box-shadow:0 1px 4px rgba(0,0,0,.45)}
.fl.eq .fx-sd .l b{background:#0284c7}
.fl.eq .fx-sd .v b{background:#ea580c}
.fl.eq .fx-sd .n b{background:rgba(255,255,255,.2)}
.fl.eq .fx-sd.denso b{width:min(15px,100%);font-size:.54rem}
.fl.eq .fl-riv:has(.fx-rv){align-items:flex-start;margin-top:8px;container-type:inline-size}
.fl.eq .fl-riv .fx-rv i small{font-size:inherit}
@container (max-width:400px){.fl.eq .fl-riv .fx-rv i small{display:none}}
@container (max-width:470px){.fl.eq .fl-riv.denso .fx-rv i small{display:none}}
.fl.eq .fl-riv span.fx-rv{display:flex;flex-direction:column;align-items:center;gap:4px;overflow:visible}
.fl.eq .fl-riv .fx-rv img,.fl.eq .fl-riv .fx-rv em{flex:none;width:20px;height:20px;box-sizing:border-box;padding:2px;border-radius:50%;
  object-fit:contain;background:rgba(255,255,255,.94);box-shadow:0 2px 6px rgba(2,6,23,.45);transition:transform .15s}
.fl.eq .fl-riv .fx-rv em{background:rgba(255,255,255,.07);box-shadow:inset 0 0 0 1px rgba(255,255,255,.16)}
.fl.eq .fl-riv .fx-rv:hover img{transform:translateY(-1px) scale(1.12)}
.fl.eq .fl-riv .fx-rv i{display:block;max-width:100%;overflow:hidden;text-overflow:ellipsis;font-style:normal}
.fl.eq .fl-riv.denso .fx-rv img,.fl.eq .fl-riv.denso .fx-rv em{width:15px;height:15px;padding:1px}
@media (max-width:640px){.fl.eq .fl-riv .fx-rv img,.fl.eq .fl-riv .fx-rv em{width:16px;height:16px;padding:1.5px}
  .fl.eq .fl-riv.denso .fx-rv img,.fl.eq .fl-riv.denso .fx-rv em{width:13px;height:13px;padding:1px}}
.fl.eq .fl-b.ot{outline:2px solid #a78bfa !important;outline-offset:1px;box-shadow:0 0 14px rgba(167,139,250,.65) !important}
.fl.eq .fl-b.ot::after{content:"OT";position:absolute;top:4px;left:50%;transform:translateX(-50%);padding:1px 6px;border-radius:99px;
  font-size:.58rem;font-weight:800;letter-spacing:.06em;line-height:1.3;color:#fff;background:#7c3aed;text-shadow:none;pointer-events:none;
  writing-mode:horizontal-tb !important;text-orientation:mixed !important}
/* ===== debajo de las barras: cada bloque con su título y, a la derecha, qué cuenta; todas las cifras en la misma cuadrícula ===== */
.eq-ley{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:12px;font-size:.75rem;color:rgba(226,232,240,.78)}
.eq-ley span{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.eq-ley i,.eq-f i{flex:none;display:grid;place-items:center;width:17px;height:17px;border-radius:50%;font-style:normal;font-size:.6rem;font-weight:800;line-height:1;color:#fff}
.eq-ley .ok,.eq-ley .no{width:11px;height:11px;border-radius:3px;background:#10b981}.eq-ley .no{background:#dc5555}
.eq-ley .raya{width:18px;height:0;border-radius:0;border-top:2px dashed #f5c542}
.eq-ley .l,.eq-f .l{background:#0284c7}.eq-ley .v,.eq-f .v{background:#ea580c}.eq-ley .n,.eq-f .n{background:rgba(255,255,255,.2)}
.eq-ley .a,.eq-ley .r{width:8px;height:8px;background:#fbbf24}.eq-ley .r{background:#f43f5e}
.eq-ley .o{width:10px;height:10px;border-radius:3px;box-shadow:inset 0 0 0 2px #a78bfa}
.eq-b{container-type:inline-size;display:grid;grid-template-columns:minmax(0,1fr);gap:28px;margin-top:26px}
.eq-sec{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:2px 16px;margin:0 0 12px;padding-bottom:8px;border-bottom:1px solid rgba(255,255,255,.12)}
.eq-sec b{font-size:1rem;font-weight:700;letter-spacing:-.005em;color:#fff}
.eq-sec span{font-size:.8rem;color:rgba(226,232,240,.78)}
.fl.eq :is(.eq-t,.eq-t b){font-family:inherit !important}.fl.eq .eq-t{max-width:118ch;margin:0 0 14px !important;font-size:.88rem !important;line-height:1.6;color:#dbe2ff}.eq-t b{color:#fff}.fl.eq .eq-t:last-child{margin-bottom:0 !important}
.fl.eq .eq-t.ok{font-weight:600;color:var(--fx-ok)}
/* cada cuadro toma sus tres filas (rótulo, número, qué es) de la cuadrícula: quedan a la misma altura en toda la fila */
.eq-g{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:0 10px;margin-bottom:-10px}
.eq-g+.eq-g{margin-top:10px}
.eq-c{display:grid;grid-row:span 3;grid-template-rows:subgrid;align-content:start;margin-bottom:10px;padding:12px 14px;border-radius:14px;
  background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.08)}
.eq-c small{font-size:.78rem;font-weight:600;line-height:1.3;color:rgba(226,232,240,.8)}
.eq-c b{margin:5px 0 4px;font-family:var(--fuente-marcador,'Barlow Condensed',sans-serif);font-size:1.65rem;font-weight:700;line-height:1.1;color:#fff;font-variant-numeric:tabular-nums}
.eq-c b.pos,.eq-c b .g{color:var(--fx-ok)}.eq-c b.neg,.eq-c b .p{color:var(--fx-no)}.eq-c b.mid,.eq-c b .e{color:var(--fx-mid)}.eq-c b.res{white-space:nowrap}.eq-c b i{margin-right:.3em;font-style:normal}
.eq-c em{font-size:.76rem;font-style:normal;line-height:1.4;color:rgba(226,232,240,.72)}
.eq-g.n3 .eq-c{grid-column:span 2}.eq-g.n2 .eq-c{grid-column:span 3}.eq-g.n1 .eq-c{grid-column:1/-1}.eq-g.n4{grid-template-columns:repeat(4,minmax(0,1fr))}
/* listas en columnas iguales: los partidos en que falló y las bajas */
.eq-l{display:grid;grid-template-columns:repeat(auto-fill,minmax(232px,1fr));gap:8px 10px}.eq-l.ancha{grid-template-columns:repeat(auto-fill,minmax(310px,1fr))}
.eq-f{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;gap:10px;padding:9px 12px;border-radius:12px;font-size:.82rem;line-height:1.3;
  background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.08)}
.eq-f b{font-weight:600;color:#fff;overflow-wrap:anywhere}.eq-f em{font-style:normal;font-weight:700;text-align:right;color:#fca5a5;font-variant-numeric:tabular-nums}
.eq-f.baja i,.eq-f.duda i{width:9px;height:9px;background:var(--fx-no)}.eq-f.duda i{background:var(--fx-mid)}.eq-f.duda em{color:#fde68a}
.eq-f.mas{grid-template-columns:1fr}.eq-f.mas b{font-weight:500;color:rgba(226,232,240,.72)}
.eq-f b small{font-size:.74rem;font-weight:500;color:rgba(226,232,240,.62)}
.eq-prox{display:inline-block;margin-left:6px;padding:2px 9px;border-radius:99px;font-style:normal;font-size:.72rem;font-weight:600;white-space:nowrap;background:rgba(129,140,248,.24);color:#c7d2fe}
.eq-v{display:inline-block;padding:3px 11px;border-radius:99px;font-style:normal;font-size:.78rem;font-weight:700;background:rgba(251,191,36,.16);color:var(--fx-mid)}
.eq-v.ok{background:rgba(74,222,128,.16);color:var(--fx-ok)}.eq-v.no{background:rgba(248,113,113,.16);color:var(--fx-no)}
/* local y visita: las filas (título, barra y detalle) también se comparten entre las dos, para que queden a la misma altura */
.fx-sedes{display:grid;grid-template-columns:1fr 1fr;gap:0 10px;margin-bottom:-10px}
.fx-sede{display:grid;grid-row:span 3;grid-template-rows:subgrid;grid-template-columns:minmax(0,1fr) auto;align-items:center;align-content:start;gap:0 8px;margin-bottom:10px;
  padding:12px 14px;border-radius:14px;background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.08)}
.fx-sede.top{border-color:rgba(74,222,128,.5);background:rgba(74,222,128,.08)}
.fx-sede.top.no{border-color:rgba(248,113,113,.5);background:rgba(248,113,113,.07)}
.fx-sede .fx-t{font-size:.82rem;font-weight:600;color:rgba(226,232,240,.85)}
.fx-sede b{font-family:var(--fuente-marcador,'Barlow Condensed',sans-serif);font-size:1.5rem;font-weight:700;line-height:1.1;white-space:nowrap;font-variant-numeric:tabular-nums;color:#f8fafc}
.fx-sede .fx-bar{grid-column:1 / -1;height:5px;margin:8px 0 7px;border-radius:99px;background:rgba(255,255,255,.09);overflow:hidden}
.fx-sede .fx-bar i{display:block;height:100%;border-radius:inherit;background:linear-gradient(90deg,#22c55e,#4ade80)}
.fx-sede.no .fx-bar i{background:linear-gradient(90deg,#ef4444,#f87171)}
.fx-sede small{grid-column:1 / -1;font-size:.78rem;line-height:1.4;color:rgba(226,232,240,.78)}
.fx-poco{color:var(--fx-mid)}
.fx-sede.vacio{opacity:.55}
.fx-sede.vacio em{grid-column:1 / -1;font-style:normal;font-size:.78rem;color:var(--fx-mute)}
/* según el ancho de la tarjeta (dos equipos lado a lado, celular), no el de la pantalla: van al final para que manden */
@container (max-width:860px){.eq-g{grid-template-columns:repeat(3,minmax(0,1fr))}.eq-g.n3 .eq-c{grid-column:span 1}.eq-g.n2{grid-template-columns:repeat(2,minmax(0,1fr))}.eq-g.n2 .eq-c{grid-column:auto}}
@container (max-width:700px){.eq-g.n4{grid-template-columns:repeat(2,minmax(0,1fr))}.eq-prox span{display:none}}
@container (max-width:520px){.eq-g{grid-template-columns:repeat(2,minmax(0,1fr))}.eq-g.n3 .eq-c:first-child{grid-column:1/-1}
  .fx-sedes,.eq-l,.eq-l.ancha{grid-template-columns:minmax(0,1fr)}.eq-prox span{display:inline}}
@container (max-width:400px){.eq-c b.res{align-self:end;font-size:1.4rem}}
/* dos equipos lado a lado: se reserva el alto habitual de cada lectura para que los bloques de las dos tarjetas queden a la misma altura */
@container (min-width:401px) and (max-width:520px){.eq-b>section:has(.n6)>.eq-t{min-height:8em}.eq-b>section:has(.eq-v)>.eq-t{min-height:4.8em}}
@container (min-width:521px) and (max-width:700px){.eq-b>section:has(.n6)>.eq-t{min-height:6.4em}.eq-b>section:has(.eq-v)>.eq-t{min-height:4.8em}}
@property --fx-p{syntax:"<number>";inherits:false;initial-value:0}
@property --fx-n{syntax:"<integer>";inherits:false;initial-value:0}
@keyframes fx-llenar{from{--fx-p:0}}
@keyframes fx-cuenta{from{--fx-n:0}}
@keyframes fx-entra{from{opacity:0;transform:translateY(10px)}}
@keyframes fx-ancho{from{transform:scaleX(0)}}
@keyframes fx-pulso{0%,100%{box-shadow:0 0 0 0 color-mix(in srgb,var(--fx-c) 35%,transparent)}50%{box-shadow:0 0 0 7px transparent}}
.fx-num{--fx-n:var(--n);animation:fx-cuenta 1.1s cubic-bezier(.22,.8,.3,1) .1s both;counter-reset:fxn var(--fx-n)}
.fx-num::before{content:counter(fxn) "%"}
.fx-anillo{border-radius:50%;animation:fx-pulso 1.6s ease-out 1.2s 1}
.fx-resumen{animation:fx-entra .45s ease-out .15s both}
.fx-sedes{animation:fx-entra .5s ease-out .35s both}
.fx-sede .fx-bar i{transform-origin:left;animation:fx-ancho .9s cubic-bezier(.22,.8,.3,1) .6s both}
.fx-sede{transition:border-color .15s,background .15s}
.fx-sede:hover{border-color:rgba(255,255,255,.22)}
/* al pasar el mouse la barra se aclara con una capa por dentro (sin «filter»: aclararía también la ficha que lleva dentro) */
.fl.eq .fl-barras .fl-b:hover{opacity:1 !important;filter:none;box-shadow:inset 0 0 0 999px rgba(255,255,255,.1),0 0 16px rgba(52,211,153,.5)}
.fl.eq .fl-barras .fl-b:not(.ok):hover{box-shadow:inset 0 0 0 999px rgba(255,255,255,.1),0 0 16px rgba(248,113,113,.45)}
.fl.eq .fl-barras{overflow:visible}
.fl.eq .fl-b{position:relative;cursor:default}
.fl.eq .fl-b:hover{z-index:30;overflow:visible}
/* ===== ficha de cada barra (sale al pasar el mouse): cabecera (torneo, fecha, rival y «Cumple»), el dato y el partido =====
   Panel azul noche con una línea arriba del color del resultado (verde cumple, rojo no) y una flecha que apunta a su barra. */
.fx-tip{--tip-ok:#34d399;--tip-no:#f87171;--tip-acc:var(--tip-ok);--tip-borde:rgba(165,180,252,.22);--tip-mute:rgba(203,211,245,.6);
  --tip-fondo:#10142f;position:absolute;bottom:calc(100% + 13px);left:50%;z-index:40;box-sizing:border-box;width:248px;
  display:flex;flex-direction:column;padding:0;border-radius:14px;border:1px solid var(--tip-borde);
  background:linear-gradient(180deg,#1a1f4a 0%,var(--tip-fondo) 62%);
  box-shadow:inset 0 2px 0 var(--tip-acc),0 22px 44px -14px rgba(2,6,23,.85),0 4px 12px rgba(2,6,23,.4);
  color:#e7eaff;font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif;font-size:.72rem;font-weight:500;line-height:1.3;
  text-align:left;letter-spacing:0;text-transform:none;white-space:normal;font-variant-numeric:tabular-nums;
  writing-mode:horizontal-tb !important;text-orientation:mixed !important;direction:ltr;rotate:none;
  opacity:0;visibility:hidden;pointer-events:none;transform:translateX(-50%) translateY(6px) scale(.98);transform-origin:50% 100%;
  transition:opacity .16s ease,transform .22s cubic-bezier(.2,.8,.2,1),visibility .16s}
.fx-tip.fx-tip-no{--tip-acc:var(--tip-no)}
.fx-tip::after{content:"";position:absolute;bottom:-6px;left:50%;width:11px;height:11px;margin-left:-6px;box-sizing:border-box;
  background:var(--tip-fondo);border-right:1px solid var(--tip-borde);border-bottom:1px solid var(--tip-borde);border-bottom-right-radius:3px;
  transform:rotate(45deg)}
.fx-tip.izq{left:0;transform:translateY(6px) scale(.98);transform-origin:0 100%}
.fx-tip.der{left:auto;right:0;transform:translateY(6px) scale(.98);transform-origin:100% 100%}
.fx-tip.izq::after,.fx-tip.der::after{display:none}
.fl.eq .fl-b:hover .fx-tip{opacity:1;visibility:visible;transform:translateX(-50%)}
.fl.eq .fl-b:hover .fx-tip.izq,.fl.eq .fl-b:hover .fx-tip.der{transform:none}
/* donde se puede medir el ancho de la fila de barras (cqw), la ficha se centra sobre su barra (--i de --n) sin salirse de la fila y la
   flecha apunta al centro de la barra: --w = ancho de cada barra, --x = dónde empieza, --tw = ancho de la ficha, --tl = dónde empieza
   la ficha; «izq» / «der» quedan para los navegadores que no lo entienden */
@supports (width:1cqw){
  .fl.eq .fl-barras{container-type:inline-size}
  .fl.eq .fx-tip{--g:5px;--tw:min(248px,100cqw);--w:calc((100cqw - (var(--n) - 1) * var(--g)) / var(--n));--x:calc(var(--i) * (var(--w) + var(--g)));
    --tl:clamp(0px,var(--x) + var(--w) / 2 - var(--tw) / 2,100cqw - var(--tw));--cx:clamp(14px,var(--x) + var(--w) / 2 - var(--tl),var(--tw) - 14px);
    width:var(--tw);left:calc(var(--tl) - var(--x));right:auto;transform:translateY(6px) scale(.98);transform-origin:var(--cx) 100%}
  .fl.eq .fl-barras.denso .fx-tip{--g:3px}
  .fl.eq .fl-b:hover .fx-tip,.fl.eq .fl-b:hover .fx-tip.izq,.fl.eq .fl-b:hover .fx-tip.der{transform:none}
  .fl.eq .fx-tip::after,.fl.eq .fx-tip.izq::after,.fl.eq .fx-tip.der::after{display:block;left:var(--cx)}
}
:where(.fx-tip)>span{display:block;max-width:100%;writing-mode:horizontal-tb}   /* sin peso: cada parte dice su propio display */
/* cabecera: torneo · fecha en versalitas; el rival y la pastilla «Cumple» / «No cumple» */
.fx-tip-cab{padding:12px 13px 11px}
/* el torneo a la izquierda y la fecha a la derecha; si no caben juntos, la fecha baja a otra línea (nada se corta con «…») */
.fx-tip-meta{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:3px 10px;margin-bottom:6px;font-size:.58rem;
  font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--tip-mute)}
.fx-tip-meta span{min-width:0;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fx-tip-meta span:first-child:not(:last-child){color:#c3c9f6}
/* el rival y la pastilla: si el nombre es largo, la pastilla baja a la línea siguiente */
.fx-tip-tt{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:7px 10px}
.fx-tip-t{min-width:0;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:'Plus Jakarta Sans',Inter,sans-serif;
  font-size:.9rem;font-weight:800;letter-spacing:-.01em;color:#fff}
.fx-tip-r{flex:none;display:inline-flex;align-items:center;gap:5px;padding:3px 9px 3px 4px;border-radius:99px;font-style:normal;
  font-size:.56rem;font-weight:800;letter-spacing:.08em;line-height:1.2;text-transform:uppercase;white-space:nowrap}
.fx-tip-r::before{content:"✓";display:inline-grid;place-items:center;width:14px;height:14px;border-radius:50%;font-size:.52rem;
  font-weight:900;line-height:1;letter-spacing:0;color:#052e1f;background:var(--tip-ok)}
.fx-tip-r.ok{color:var(--tip-ok);background:rgba(52,211,153,.12);box-shadow:inset 0 0 0 1px rgba(52,211,153,.32)}
.fx-tip-r.no{color:var(--tip-no);background:rgba(248,113,113,.12);box-shadow:inset 0 0 0 1px rgba(248,113,113,.32)}
.fx-tip-r.no::before{content:"✕";color:#450a0a;background:var(--tip-no)}
/* el dato: el número en grande (verde o rojo) con lo que cuenta y, debajo, la barra partida de cada tiempo */
.fx-tip-d{padding:11px 13px 12px;border-top:1px solid rgba(255,255,255,.07)}
.fx-tip-n{display:flex;align-items:center;gap:10px;min-width:0}
.fx-tip-v{flex:none;font-family:var(--fuente-marcador,'Barlow Condensed',sans-serif);font-size:2.2rem;font-weight:800;line-height:.9;
  letter-spacing:.01em;color:var(--tip-acc);font-variant-numeric:tabular-nums}
.fx-tip-u{display:flex;flex-direction:column;gap:2px;min-width:0;line-height:1.2}
.fx-tip-u b{font-size:.8rem;font-weight:700;color:#fff}
.fx-tip-u small{font-size:.64rem;font-weight:500;color:var(--tip-mute)}
.fx-tip-h{display:block;margin-top:11px}
.fx-tip-hb{display:flex;gap:2px;height:6px;border-radius:99px;overflow:hidden;background:rgba(255,255,255,.08)}
.fx-tip-hb i{display:block;flex:0 1 0;min-width:4px;height:100%}
.fx-tip-hb .t0,.fx-tip-hl .t0 small::before{background:#818cf8}
.fx-tip-hb .t1,.fx-tip-hl .t1 small::before{background:#c084fc}
.fx-tip-hb .t2,.fx-tip-hl .t2 small::before{background:#fbbf24}
.fx-tip-hl{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px}
.fx-tip-h.tres .fx-tip-hl{grid-template-columns:1fr 1fr 1fr;gap:6px}
.fx-tip-hl span{display:flex;flex-direction:column;gap:3px;min-width:0}
.fx-tip-hl small{display:flex;align-items:center;gap:5px;font-size:.6rem;font-weight:600;color:var(--tip-mute);white-space:nowrap}
.fx-tip-hl small::before{content:"";flex:none;width:6px;height:6px;border-radius:2px}
.fx-tip-hl b{padding-left:11px;font-size:.95rem;font-weight:800;line-height:1;color:#fff}
.fx-tip-h0{display:block;margin-top:9px;font-size:.62rem;font-weight:600;color:var(--tip-mute)}
/* el partido (fútbol): escudo, sigla y goles esperados de cada equipo y, al medio, el resultado y cómo terminó */
.fx-tip-s{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);align-items:center;gap:6px;margin:0 8px 8px;
  padding:10px 6px 9px;border-radius:11px;background:rgba(255,255,255,.045);box-shadow:inset 0 0 0 1px rgba(255,255,255,.06)}
.fx-tip-eq{display:flex;flex-direction:column;align-items:center;gap:4px;min-width:0}
.fx-tip-esc{display:grid;place-items:center;width:28px;height:28px;box-sizing:border-box;padding:4px;border-radius:50%;
  background:radial-gradient(circle at 30% 25%,#fff,#e4e8f5);box-shadow:0 3px 8px rgba(2,6,23,.45)}
.fx-tip-esc img{display:block;width:100%;height:100%;object-fit:contain}
.fx-tip-esc.vacio{background:rgba(255,255,255,.1);box-shadow:inset 0 0 0 1px rgba(255,255,255,.14)}
.fx-tip-eq>b{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:.66rem;font-weight:800;
  letter-spacing:.06em;color:rgba(226,232,240,.66)}
.fx-tip-eq.yo>b{color:#fff}
.fx-tip-eq small{font-size:.58rem;font-weight:600;white-space:nowrap;color:var(--tip-mute)}
.fx-tip-eq small b{font-weight:700;color:#e7eaff}
.fx-tip-gl{display:flex;flex-direction:column;align-items:center;gap:4px}
.fx-tip-gl>span{display:flex;align-items:center;gap:7px;font-family:var(--fuente-marcador,'Barlow Condensed',sans-serif);font-size:1.8rem;
  font-weight:800;line-height:1;font-variant-numeric:tabular-nums}
.fx-tip-gl>span b{color:#fff}
.fx-tip-gl>span b.pierde{color:rgba(226,232,240,.4)}
.fx-tip-gl i{font-style:normal;font-size:1rem;color:rgba(226,232,240,.32)}
.fx-tip-gl small{padding:2px 7px;border-radius:99px;background:rgba(255,255,255,.07);font-size:.52rem;font-weight:800;letter-spacing:.1em;
  text-transform:uppercase;color:var(--tip-mute)}
/* mercado de un tiempo: al medio, el marcador de ese tiempo (etiqueta índigo) y, abajo y más chico, el final y los goles esperados */
.fx-tip-gl small.mitad{background:rgba(129,140,248,.2);box-shadow:inset 0 0 0 1px rgba(129,140,248,.35);color:#c7d2fe}
.fx-tip-fin{grid-column:1 / -1;display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 10px;margin-top:3px;padding:7px 4px 0;
  border-top:1px solid rgba(255,255,255,.07);font-size:.6rem;font-weight:600;color:var(--tip-mute);white-space:nowrap}
.fx-tip-fin b{font-weight:800;color:#e7eaff;font-variant-numeric:tabular-nums}
/* el partido (NBA): ganó o perdió con el marcador y las marcas de la barra (back-to-back, estrella que faltó) */
.fx-tip-res{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:0 8px 8px;padding:9px 11px;border-radius:11px;
  background:rgba(255,255,255,.045);box-shadow:inset 0 0 0 1px rgba(255,255,255,.06)}
.fx-tip-res span{font-size:.6rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:var(--tip-mute)}
.fx-tip-res.gana span{color:#6ee7b7}
.fx-tip-res.pierde span{color:#fca5a5}
.fx-tip-res b{font-family:var(--fuente-marcador,'Barlow Condensed',sans-serif);font-size:1.3rem;font-weight:800;line-height:1;color:#fff}
.fx-tip-c{display:flex;flex-wrap:wrap;gap:5px;padding:0 9px 10px}
.fx-tip-c i{display:inline-flex;align-items:center;gap:5px;padding:3px 9px 3px 7px;border-radius:99px;font-style:normal;font-size:.62rem;
  font-weight:600;color:#dfe3fb;background:rgba(255,255,255,.07)}
.fx-tip-c i::before{content:"";width:6px;height:6px;border-radius:50%}
.fx-tip-c i.a::before{background:#fbbf24}
.fx-tip-c i.r::before{background:#f43f5e}
@media (prefers-reduced-motion:reduce){
  .fx-anillo,.fx-anillo i,.fx-num,.fx-resumen,.fx-sedes,.fx-sede .fx-bar i{animation:none}
  .fx-tip,.fx-sede{transition:none}
}
"""


def _valores(serie, clave):
    """Los valores de `clave` en una serie de partidos, sin los que faltan (lo usa también football_lineas)."""
    return [g[clave] for g in serie if g.get(clave) is not None]


# ---------------------------------------------------------------------------
# Elegir equipos hablando (micrófono)
# ---------------------------------------------------------------------------
_HTML_VOZ = r'''<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<style>
  :root { --txt: #31333f; --pri: #6366f1; --fondo2: #f0f2f6; }
  html, body { margin: 0; padding: 0; background: transparent; font-family: "Source Sans Pro", system-ui, sans-serif; color: var(--txt); }
  #raiz { padding: 2px 3px 4px; }
  .fila { display: flex; align-items: center; gap: 8px; height: 44px; }
  button, select { font: inherit; color: var(--txt); background: var(--fondo2); border: 1px solid rgba(127,127,127,.35); border-radius: 999px; }
  button { flex: 0 0 auto; padding: 0 16px; height: 40px; cursor: pointer; font-weight: 700; white-space: nowrap; transition: transform .15s ease, box-shadow .15s ease; }
  button:hover { transform: translateY(-1px); box-shadow: 0 4px 12px rgba(99,102,241,.25); }
  button.on { background: #ef4444; border-color: #ef4444; color: #fff; animation: pulso 1.2s ease-in-out infinite; }
  select { flex: 0 0 auto; height: 40px; padding: 0 8px; cursor: pointer; }
  #estado { font-size: .85rem; line-height: 1.3; white-space: normal; word-break: break-word; margin-top: 2px; }
  #estado.tenue { opacity: .7; }
  #estado:empty { display: none; }
  @keyframes pulso { 0%,100% { box-shadow: 0 0 0 0 rgba(239,68,68,.5); } 50% { box-shadow: 0 0 0 8px rgba(239,68,68,0); } }
</style>
</head>
<body>
<div id="raiz">
  <div class="fila">
    <button id="mic" type="button" title="Di el equipo local y después el visitante">🎤 Decir equipos</button>
    <select id="idioma" title="Idioma del reconocimiento de voz">
      <option value="es-CL">ES</option>
      <option value="en-US">EN</option>
    </select>
  </div>
  <div id="estado"></div>
</div>
<script>
  // ---------- Protocolo mínimo de componentes de Streamlit ----------
  function enviar(tipo, extra) {
    window.parent.postMessage(Object.assign({ isStreamlitMessage: true, type: tipo }, extra || {}), "*");
  }
  function ajustarAlto() {
    var alto = document.getElementById("raiz").offsetHeight + 6;
    enviar("streamlit:setFrameHeight", { height: Math.max(alto, 48) });
  }
  enviar("streamlit:componentReady", { apiVersion: 1 });
  ajustarAlto();
  window.addEventListener("resize", ajustarAlto);

  window.addEventListener("message", function (e) {
    if (!e.data || e.data.type !== "streamlit:render") return;
    var t = e.data.theme || (e.data.args && e.data.args.theme);
    if (!t) return;
    var r = document.documentElement.style;
    if (t.textColor) r.setProperty("--txt", t.textColor);
    if (t.primaryColor) r.setProperty("--pri", t.primaryColor);
    if (t.secondaryBackgroundColor) r.setProperty("--fondo2", t.secondaryBackgroundColor);
  });

  // ---------- Elementos y estado ----------
  var btn = document.getElementById("mic");
  var sel = document.getElementById("idioma");
  var estado = document.getElementById("estado");
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  var escuchando = false, parar = null;
  var usarVosk = !SR;            // Brave (o sin API de voz) => motor Vosk dentro del navegador
  var textoActual = "", ultimoEnviado = "", tEnvio = 0, contador = 0, timerSilencio = null;

  if (navigator.brave && navigator.brave.isBrave) {
    navigator.brave.isBrave().then(function (es) { if (es) usarVosk = true; });
  }

  function texto(t, tenue) {
    estado.textContent = t;
    estado.className = tenue ? "tenue" : "";
    ajustarAlto();
  }

  // Manda lo dicho a Python (en vivo, con un pequeño límite de frecuencia)
  function mandar(t, parcial) {
    if (!t) return;
    ultimoEnviado = t; tEnvio = Date.now();
    enviar("streamlit:setComponentValue", {
      value: { texto: t, id: Date.now() + "-" + (++contador), parcial: !!parcial },
      dataType: "json"
    });
  }

  // Se llama cada vez que cambia el texto reconocido (mientras hablas)
  function actualizar(t) {
    t = (t || "").replace(/\s+/g, " ").trim();
    if (t === textoActual) return;
    textoActual = t;
    texto(t ? "«" + t + "»" : "Escuchando… di el local y después el visitante", !t);
    if (t && t !== ultimoEnviado && Date.now() - tEnvio > 500) mandar(t, true);
    // si dejas de hablar ~2,5 s, termina solo
    clearTimeout(timerSilencio);
    if (t) timerSilencio = setTimeout(function () { if (escuchando && parar) parar(); }, 2500);
  }

  function ui(on) {
    escuchando = on;
    btn.classList.toggle("on", on);
    btn.textContent = on ? "⏹ Escuchando…" : "🎤 Decir equipos";
  }

  function terminar() {
    clearTimeout(timerSilencio);
    ui(false);
    parar = null;
    if (textoActual) {
      mandar(textoActual, false);   // resultado final
      texto("«" + textoActual + "»");
    }
  }

  function mensajeError(codigo) {
    if (codigo === "not-allowed" || codigo === "service-not-allowed")
      return "Sin permiso para el micrófono: actívalo con el candado de la barra de direcciones.";
    if (codigo === "no-speech") return "No te escuché. Prueba otra vez.";
    if (codigo === "audio-capture") return "No encuentro ningún micrófono.";
    return "No se pudo usar la voz (" + codigo + ").";
  }

  // ---------- Motor 1: voz del navegador (Chrome, Edge, Safari) ----------
  function iniciarNavegador() {
    var rec = new SR();
    rec.lang = sel.value;
    rec.interimResults = true;
    rec.continuous = true;
    rec.maxAlternatives = 1;
    var huboError = false, cayoAVosk = false;
    parar = function () { try { rec.stop(); } catch (e) {} };

    rec.onstart = function () { ui(true); texto("Escuchando… di el local y después el visitante", true); };
    rec.onresult = function (ev) {
      var t = "";
      for (var i = 0; i < ev.results.length; i++) t += ev.results[i][0].transcript + " ";
      actualizar(t);
    };
    rec.onerror = function (ev) {
      huboError = true;
      if (ev.error === "network") {          // el navegador bloquea el servicio de voz => motor propio
        cayoAVosk = true; usarVosk = true; ui(false); iniciarVosk(); return;
      }
      texto(mensajeError(ev.error));
    };
    rec.onend = function () {
      if (cayoAVosk) return;
      if (!textoActual && !huboError) texto("No te escuché. Prueba otra vez.");
      terminar();
    };
    try { rec.start(); } catch (err) { texto("No se pudo iniciar el micrófono."); }
  }

  // ---------- Motor 2: Vosk (reconocimiento dentro del navegador, sin Google) ----------
  var BASE = "https://ccoreilly.github.io/vosk-browser/models/";
  var MODELOS = {
    "es-CL": BASE + "vosk-model-small-es-0.42.tar.gz",
    "en-US": BASE + "vosk-model-small-en-us-0.15.tar.gz"
  };
  var cacheModelos = {}, promesaLib = null;

  function cargarLibVosk() {
    if (window.Vosk) return Promise.resolve();
    if (!promesaLib) promesaLib = new Promise(function (ok, mal) {
      var s = document.createElement("script");
      s.src = "https://cdn.jsdelivr.net/npm/vosk-browser@0.0.5/dist/vosk.js";
      s.onload = ok; s.onerror = function () { promesaLib = null; mal(new Error("no se pudo descargar la librería de voz")); };
      document.head.appendChild(s);
    });
    return promesaLib;
  }
  function cargarModelo(idioma) {
    if (!cacheModelos[idioma]) {
      cacheModelos[idioma] = cargarLibVosk().then(function () { return window.Vosk.createModel(MODELOS[idioma]); })
        .catch(function (e) { delete cacheModelos[idioma]; throw e; });
    }
    return cacheModelos[idioma];
  }

  function iniciarVosk() {
    var cancelado = false;
    var ac = new (window.AudioContext || window.webkitAudioContext)();   // se crea dentro del clic
    var stream = null, nodo = null, fuente = null, recog = null, finales = [];
    ui(true);
    parar = function () { cancelado = true; limpiar(); terminar(); };
    texto("Cargando el modelo de voz… (solo tarda la primera vez, ~40 MB)", true);

    function limpiar() {
      try { if (nodo) { nodo.onaudioprocess = null; nodo.disconnect(); } } catch (e) {}
      try { if (fuente) fuente.disconnect(); } catch (e) {}
      try { if (stream) stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
      try { if (recog) recog.remove(); } catch (e) {}
      try { ac.close(); } catch (e) {}
    }

    Promise.all([
      cargarModelo(sel.value),
      navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 }, video: false })
    ]).then(function (r) {
      if (cancelado) { r[1].getTracks().forEach(function (t) { t.stop(); }); return; }
      var modelo = r[0]; stream = r[1];
      if (ac.state === "suspended") ac.resume();
      recog = new modelo.KaldiRecognizer(ac.sampleRate);
      recog.on("result", function (m) {
        var t = m && m.result && m.result.text;
        if (t) { finales.push(t); actualizar(finales.join(" ")); }
      });
      recog.on("partialresult", function (m) {
        var p = (m && m.result && m.result.partial) || "";
        actualizar((finales.join(" ") + " " + p));
      });
      nodo = ac.createScriptProcessor(4096, 1, 1);
      nodo.onaudioprocess = function (e) { try { recog.acceptWaveform(e.inputBuffer); } catch (x) {} };
      fuente = ac.createMediaStreamSource(stream);
      fuente.connect(nodo); nodo.connect(ac.destination);
      texto("Escuchando… di el local y después el visitante", true);
    }).catch(function (err) {
      cancelado = true; limpiar(); ui(false); parar = null;
      if (err && (err.name === "NotAllowedError" || err.name === "SecurityError"))
        texto("Sin permiso para el micrófono: actívalo con el candado de la barra de direcciones.");
      else if (err && err.name === "NotFoundError") texto("No encuentro ningún micrófono.");
      else texto("No se pudo cargar el motor de voz: " + (err && err.message ? err.message : err));
    });
  }

  // ---------- Botón ----------
  btn.addEventListener("click", function () {
    if (escuchando) { if (parar) parar(); return; }
    textoActual = ""; ultimoEnviado = "";
    if (usarVosk) iniciarVosk(); else iniciarNavegador();
  });
</script>
</body>
</html>
'''


def _ruta_voz():
    """Escribe el componente de voz (embebido en este archivo) en voz_equipos/index.html y devuelve la carpeta.
    Así basta con este único archivo y siempre se usa la versión más reciente."""
    import tempfile
    base = os.path.dirname(os.path.abspath(__file__))
    for carpeta in (os.path.join(base, "voz_equipos"), os.path.join(tempfile.gettempdir(), "voz_equipos")):
        try:
            os.makedirs(carpeta, exist_ok=True)
            destino = os.path.join(carpeta, "index.html")
            try:
                with open(destino, encoding="utf-8") as f:
                    igual = f.read() == _HTML_VOZ
            except OSError:
                igual = False
            if not igual:
                with open(destino, "w", encoding="utf-8") as f:
                    f.write(_HTML_VOZ)
            return carpeta
        except OSError:
            continue
    return None


_RUTA_VOZ = _ruta_voz()
_VOZ_ERROR = None
try:
    _VOZ = components.declare_component("voz_equipos", path=_RUTA_VOZ) if _RUTA_VOZ else None
    if _VOZ is None:
        _VOZ_ERROR = "No encuentro index.html del micrófono. Ponlo en la carpeta voz_equipos/ junto a ficha_equipos.py."
except Exception as _e:  # noqa: BLE001
    _VOZ = None
    _VOZ_ERROR = f"No se pudo cargar el micrófono: {_e}"

_AMBIGUOS_VOZ = {"los angeles", "la", "new york city"}   # nombres de ciudad que valen para más de un equipo
_EXTRAS_VOZ = {   # cómo se dice o cómo suena cada equipo (clave = apodo sin acentos)
    "76ers": ["sixers", "setenta y seis", "filadelfia", "76"],
    "knicks": ["niks", "nicks", "nueva york"],
    "thunder": ["oklahoma", "okc", "zander", "sander"],
    "pelicans": ["nueva orleans", "pelicanos"],
    "trail blazers": ["blazers"],
    "cavaliers": ["cavs"], "mavericks": ["mavs"], "timberwolves": ["wolves", "timberwolf"],
    "celtics": ["seltics", "keltics"], "lakers": ["leikers", "laykers"],
    "clippers": ["los angeles clippers", "clipers"],
    "warriors": ["guerreros", "warrior", "golden"], "grizzlies": ["grizzly", "grizlis"],
    "raptors": ["raptores"], "bulls": ["toros"], "hornets": ["avispones"], "nuggets": ["naguets", "nugets"],
    "wizards": ["magos", "wizard"], "rockets": ["cohetes"], "pistons": ["piston"], "pacers": ["peisers"],
    "spurs": ["espurs"], "kings": ["reyes"],
}


def _sin_acentos(t):
    t = unicodedata.normalize("NFD", str(t).lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _equipos_en_frase(texto, equipos):
    """Ids de los equipos nombrados en la frase, en el orden en que se dijeron (máximo 2)."""
    t = _sin_acentos(texto)
    if not t:
        return []
    alias = {}
    for e in equipos:
        n = _sin_acentos(e["nombre"])
        if not n:
            continue
        apodo = " ".join(n.split()[-2:]) if n.endswith("trail blazers") else n.split()[-1]
        ciudad = n[:len(n) - len(apodo)].strip()
        for a in (n, apodo, ciudad, *_EXTRAS_VOZ.get(apodo, ())):
            a = _sin_acentos(a)
            if len(a) >= 3 and a not in _AMBIGUOS_VOZ:
                alias.setdefault(a, set()).add(e["id"])
    alias = {a: next(iter(ids)) for a, ids in alias.items() if len(ids) == 1}   # un alias que sirve a dos equipos no se usa

    usados, hallados = [], []   # (inicio, fin) ya tomados y (posición, id) de cada mención

    def libre(s, f):
        return not any(s < u1 and f > u0 for u0, u1 in usados)

    candidatos = []
    for a, eid in alias.items():
        for m in re.finditer(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", t):
            candidatos.append((m.start(), m.end(), eid))
    for s, f, eid in sorted(candidatos, key=lambda c: (-(c[1] - c[0]), c[0])):   # primero lo más largo ("Los Angeles Lakers" antes que "Lakers")
        if libre(s, f):
            usados.append((s, f))
            hallados.append((s, eid))

    if len({eid for _, eid in hallados}) < 2:   # lo que no calzó exacto: nombres mal escuchados («leikers», «seltics»…)
        toks = [(m.start(), m.end()) for m in re.finditer(r"[a-z0-9]+", t)]
        for i in range(len(toks)):
            for k in (2, 1):
                if i + k > len(toks):
                    continue
                s, f = toks[i][0], toks[i + k - 1][1]
                frase = t[s:f]
                if len(frase) < 4 or not libre(s, f):
                    continue
                r, eid = max(((SequenceMatcher(None, frase, a).ratio(), eid) for a, eid in alias.items() if len(a) >= 4),
                             default=(0, None))
                if r >= 0.8:
                    usados.append((s, f))
                    hallados.append((s, eid))
                    break

    orden = []
    for _, eid in sorted(hallados):
        if eid not in orden:
            orden.append(eid)
    return orden[:2]


def _aplicar_voz(valor, equipos, por_id):
    """Primer equipo que se dice = local; el segundo = visita."""
    if not isinstance(valor, dict) or valor.get("id") is None or valor["id"] == st.session_state.get("fe_voz_id"):
        return
    st.session_state["fe_voz_id"] = valor["id"]   # cada frase se procesa una sola vez, aunque la pantalla se vuelva a dibujar
    texto = re.sub(r"[*_`\[\]]", "", str(valor.get("texto", "")))
    ids = _equipos_en_frase(texto, equipos)
    if not ids:
        if not valor.get("parcial"):   # mientras aún hablas no molestamos con avisos
            st.session_state["fe_voz_msg"] = ("warning", f"Escuché «{texto}», pero no reconocí ningún equipo. Prueba otra vez.")
        return
    st.session_state["fe_a"] = ids[0]
    st.session_state["fe_b"] = ids[1] if len(ids) > 1 else None
    resumen = f"🏠 Local: **{por_id[ids[0]]['nombre']}**"
    resumen += f" · ✈️ Visita: **{por_id[ids[1]]['nombre']}**" if len(ids) > 1 else " (sin visita: di dos equipos para compararlos)"
    st.session_state["fe_voz_msg"] = ("success", f"Escuché «{texto}» → {resumen}")


def _transcribir(audio_bytes, idioma="es-CL"):
    """Pasa el audio grabado a texto desde el servidor (sirve en Brave, que bloquea la voz del navegador)."""
    import io
    try:
        import speech_recognition as sr
    except ImportError:
        try:   # se instala sola la primera vez
            import importlib
            import subprocess
            import sys
            subprocess.check_call([sys.executable, "-m", "pip", "install", "SpeechRecognition"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            importlib.invalidate_caches()
            import speech_recognition as sr
        except Exception:  # noqa: BLE001
            return None, "No pude instalar SpeechRecognition solo. Ejecuta: pip install SpeechRecognition"
    try:
        rec = sr.Recognizer()
        with sr.AudioFile(io.BytesIO(audio_bytes)) as fuente:
            audio = rec.record(fuente)
        return rec.recognize_google(audio, language=idioma), None
    except sr.UnknownValueError:
        return None, "No se entendió el audio. Prueba otra vez, más cerca del micrófono."
    except Exception as e:  # noqa: BLE001
        return None, f"No se pudo transcribir el audio ({e}). ¿El servidor tiene internet?"


def _grabar_audio(equipos, por_id):
    """Alternativa al botón del navegador: graba con el micrófono de Streamlit y transcribe en el servidor."""
    if not hasattr(st, "audio_input"):
        return
    with st.expander("🎙️ Grabar audio (usa esto si estás en Brave)"):
        audio = st.audio_input("Di el equipo local y después el visitante", key="fe_voz_audio")
        if audio is None:
            return
        datos = audio.getvalue()
        marca = hash(datos)
        if marca == st.session_state.get("fe_voz_audio_hash"):
            return   # esta grabación ya se procesó
        st.session_state["fe_voz_audio_hash"] = marca
        with st.spinner("Transcribiendo…"):
            texto, error = _transcribir(datos)
        if error:
            st.session_state["fe_voz_msg"] = ("warning", error)
        else:
            _aplicar_voz({"texto": texto, "id": f"audio-{marca}"}, equipos, por_id)
        st.rerun()


def _barra_voz(equipos, por_id):
    if _VOZ is None:
        if _VOZ_ERROR:
            st.caption("🎤 " + _VOZ_ERROR)
    else:
        try:
            c_mic, c_msg = st.columns([2, 5], vertical_alignment="center")
        except TypeError:   # Streamlit antiguo sin vertical_alignment
            c_mic, c_msg = st.columns([2, 5])
        with c_mic:
            valor = _VOZ(key="fe_voz", default=None)
        _aplicar_voz(valor, equipos, por_id)
        msg = st.session_state.get("fe_voz_msg")
        if msg:
            with c_msg:
                getattr(st, msg[0])(msg[1])
    _grabar_audio(equipos, por_id)


def _elegir(clave, valor):
    st.session_state[clave] = valor
    st.session_state.pop("fe_voz_msg", None)   # el aviso de la voz ya no describe lo que está elegido
    if clave == "fe_a" and st.session_state.get("fe_b") == valor:  # A y B no pueden ser el mismo equipo
        st.session_state["fe_b"] = None


_ET = "America/New_York"       # ESPN agrupa los partidos por día en hora del Este


@st.cache_data(ttl=120, show_spinner=False, max_entries=150)
def _juegan_hoy():
    """[{local, visita, texto}] de los partidos de hoy (día del Este, como ESPN), por hora. `local` y `visita` = {id, abbr, nombre, logo};
    `estado` = in / pre / post y `hora` = la de tu zona; en vivo primero, luego los que faltan y al final los terminados. [] si hoy no hay partidos o ESPN no responde."""
    try:
        juegos = nba.scoreboard(f"{pd.Timestamp.now(tz=_ET):%Y%m%d}")
        eq = {e["id"]: e for e in _equipos()}
    except Exception:  # noqa: BLE001 - es un atajo: sin él, se elige a mano como siempre
        return []
    out = []
    for j in sorted(juegos, key=lambda j: j.get("fecha") or ""):
        lado = lambda x: {"id": x["id"], "abbr": x.get("abrev") or eq.get(x["id"], {}).get("abbr", "?"),     # noqa: E731
                          "nombre": x["nombre"], "logo": eq.get(x["id"], {}).get("logo", "")}
        hora = pd.to_datetime(j["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M") if j.get("fecha") else "—"
        out.append({"local": lado(j["local"]), "visita": lado(j["visita"]), "estado": j["estado"] if j["estado"] in ("in", "post") else "pre", "hora": hora})
    return sorted(out, key=lambda x: {"in": 0, "pre": 1, "post": 2}[x["estado"]])      # estable: dentro de cada grupo queda por hora


def _a_partido(local_id, visita_id):
    """Callback de un partido de «Juegan hoy»: deja el local y la visita elegidos en los buscadores de abajo."""
    ss = st.session_state
    ss["fe_a"], ss["fe_b"] = str(local_id), str(visita_id)
    ss.pop("fe_voz_msg", None)


_CSS_HOY = """<style>
/* «Juegan hoy»: filas de 4 recuadros, cada uno «SIGLA escudo · @ hora · escudo SIGLA» */
.st-key-fe_hoy{gap:.6rem !important;margin:.1rem 0 .9rem}
.fh-t{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;padding:2px 0 12px;font-size:.74rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#475569;line-height:1.6}
.fh-t span{font-weight:500;letter-spacing:0;text-transform:none;color:#94a3b8}
[class*="st-key-fe_hoy_c"]{position:relative;min-width:0;gap:0 !important;padding:9px 12px;border-radius:15px;background:#fff;border:1px solid #e2e8f0;
  box-shadow:0 1px 2px rgba(15,23,42,.04),0 8px 18px -14px rgba(30,41,90,.4);transition:transform .15s ease,border-color .15s ease,box-shadow .15s ease,background .15s ease}
[class*="st-key-fe_hoy_c"]:hover{border-color:#a5b4fc;box-shadow:0 1px 2px rgba(15,23,42,.05),0 12px 22px -14px rgba(79,70,229,.45)}
[class*="st-key-fe_hoy_c"]:has(.fh.on){border-color:#6366f1;background:linear-gradient(180deg,#f5f6ff,#eceeff);box-shadow:0 0 0 2px rgba(99,102,241,.2)}
[class*="st-key-fe_hoy_c"]:has(.fh.fin){background:#f8fafc}
[class*="st-key-fe_hoy_c"] [data-testid="stMarkdownContainer"]{margin:0 !important}
.fh{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);align-items:center;gap:8px;font-family:inherit}
.fh-e{display:flex;align-items:center;gap:7px;min-width:0}
.fh-e.v{justify-content:flex-end}
.fh-e img{flex:none;width:30px;height:30px;object-fit:contain;filter:drop-shadow(0 1px 1px rgba(15,23,42,.18))}
.fh-e b{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:.9rem;font-weight:800;letter-spacing:.01em;color:#1e293b}
.fh-m{display:flex;flex-direction:column;align-items:center;gap:1px;min-width:44px;text-align:center}
.fh-m i{font-style:normal;font-size:.66rem;font-weight:700;color:#94a3b8;line-height:1}
.fh-m strong{font-size:.86rem;font-weight:800;color:#334155;font-variant-numeric:tabular-nums;line-height:1.15}
.fh-m em{font-style:normal;font-size:.62rem;font-weight:800;letter-spacing:.05em;text-transform:uppercase;color:#64748b;line-height:1.2}
.fh.vivo .fh-m em{display:inline-flex;align-items:center;gap:4px;color:#dc2626}
.fh.vivo .fh-m em::before{content:"";width:6px;height:6px;border-radius:50%;background:#dc2626;animation:fhp 1.4s ease-in-out infinite}
.fh.fin .fh-e,.fh.fin .fh-m strong{opacity:.6}
@keyframes fhp{50%{opacity:.25}}
@media (prefers-reduced-motion:reduce){.fh.vivo .fh-m em::before{animation:none}[class*="st-key-fe_hoy_c"]{transition:none}}
[class*="st-key-fe_hoy_b"]{position:absolute !important;inset:0;width:100% !important;height:100% !important;z-index:2}
[class*="st-key-fe_hoy_b"] :is(.stButton,button,[data-testid="stTooltipHoverTarget"]){width:100% !important;height:100% !important;min-height:0 !important;border-radius:15px}
[class*="st-key-fe_hoy_b"] button{opacity:0 !important;cursor:pointer}
[class*="st-key-fe_hoy_c"]:has(button:focus-visible){outline:2px solid #6366f1;outline-offset:2px}
</style>"""


_CSS_CONTROLES = """<style>
/* ---- el cuadro de controles ---- */
.st-key-fe_ctrl{gap:1rem !important;padding:18px 20px 20px;border-radius:22px;background:rgba(255,255,255,.66);border:1px solid #e2e8f0;
  box-shadow:0 1px 2px rgba(15,23,42,.04),0 18px 36px -26px rgba(30,41,90,.45);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)}
/* ---- etiquetas ---- */
.st-key-fe_ctrl [data-testid="stWidgetLabel"] :is(p,label),[class*="st-key-fe_l5_"] [data-testid="stWidgetLabel"] p,.st-key-fe_lado [data-testid="stWidgetLabel"] p{
  font-size:.8rem !important;font-weight:800 !important;letter-spacing:.04em;text-transform:uppercase;color:#475569 !important}
/* ---- grupos de botones: una pastilla blanca y la opción elegida con degradado ---- */
:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"]{gap:4px !important;padding:5px !important;width:fit-content;max-width:100%;flex-wrap:wrap;
  background:#fff !important;border:1px solid #e2e8f0 !important;border-radius:16px !important;box-shadow:0 1px 2px rgba(15,23,42,.04),0 10px 22px -18px rgba(30,41,90,.5) !important}
:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"] label{margin:0 !important;padding:8px 15px !important;border-radius:12px !important;
  background:transparent !important;box-shadow:none !important;cursor:pointer;transition:background .15s ease,box-shadow .2s ease,transform .15s ease}
:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"] label[data-baseweb="radio"]>div:not(:has([data-testid="stMarkdownContainer"])){display:none !important}
:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"] label p{margin:0 !important;font-size:.9rem !important;font-weight:650 !important;color:#475569 !important;white-space:nowrap}
:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"] label:hover{background:#f1f5f9 !important}
:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"] label:has(input:checked){background:linear-gradient(135deg,#6366f1,#7c3aed) !important;
  box-shadow:0 8px 16px -8px rgba(99,102,241,.8) !important}
:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"] label:has(input:checked) p{color:#fff !important}
:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"] label:has(input:focus-visible){outline:2px solid #6366f1;outline-offset:2px}
/* ---- mercado (lista desplegable) y línea (campo numérico) ---- */
[class*="st-key-fe_mercado_"] [data-baseweb="select"]>div,[class*="st-key-fe_l5_"] [data-baseweb="input"],[class*="st-key-fe_l5_"] [data-testid="stNumberInputContainer"]{
  min-height:48px;background:#fff !important;border:1px solid #dbe3f0 !important;border-radius:14px !important;box-shadow:0 1px 2px rgba(15,23,42,.04) !important;transition:border-color .15s ease,box-shadow .15s ease}
[class*="st-key-fe_mercado_"] [data-baseweb="select"]>div:hover,[class*="st-key-fe_l5_"] [data-baseweb="input"]:hover{border-color:#a5b4fc !important}
[class*="st-key-fe_mercado_"] [data-baseweb="select"]:focus-within>div,[class*="st-key-fe_l5_"] [data-baseweb="input"]:focus-within{border-color:#6366f1 !important;box-shadow:0 0 0 3px rgba(99,102,241,.18) !important}
[class*="st-key-fe_mercado_"] [data-baseweb="select"] :is(input,div[value],span){color:#1e293b !important;font-weight:600}
[class*="st-key-fe_mercado_"] [data-baseweb="select"] svg{color:#6366f1 !important;fill:#6366f1 !important}
[class*="st-key-fe_l5_"] input{font-weight:800 !important;color:#1e293b !important;font-variant-numeric:tabular-nums}
[class*="st-key-fe_l5_"] [data-testid="stNumberInput"] button{width:34px;margin:4px 3px;border:0 !important;border-radius:10px !important;background:#eef2ff !important;color:#4f46e5 !important;transition:background .15s ease}
[class*="st-key-fe_l5_"] [data-testid="stNumberInput"] button:hover{background:#e0e7ff !important}
[class*="st-key-fe_l5_"] [data-testid="stNumberInput"] button svg{color:#4f46e5 !important;fill:#4f46e5 !important}
/* ---- interruptor ---- */
.st-key-fe_sin_ot label[data-baseweb="checkbox"]:has(input:checked)>span:first-of-type{background:#6366f1 !important}
.st-key-fe_ctrl .st-key-fe_sin_ot :is([data-testid="stWidgetLabel"] p,label p){font-size:.92rem !important;font-weight:650 !important;letter-spacing:0 !important;text-transform:none !important;color:#334155 !important}
@media (prefers-reduced-motion:reduce){:is(.st-key-fe_grupo_mercado,.st-key-fe_ventana,.st-key-fe_lado) [role="radiogroup"] label{transition:none}}
@media (max-width:640px){.st-key-fe_ctrl{padding:14px 12px 16px;border-radius:18px}}
</style>"""


def _juegan_hoy_panel():
    """«Juegan hoy»: un recuadro por partido, de 4 en 4 (en vivo primero, luego los que faltan y al final los terminados). Al apretar uno
    quedan elegidos el local y la visita en los buscadores de abajo."""
    juegos = _juegan_hoy()
    if not juegos:
        return
    ss = st.session_state
    st.markdown(_CSS_HOY, unsafe_allow_html=True)
    en_vivo = sum(j["estado"] == "in" for j in juegos)
    with st.container(key="fe_hoy"):
        st.markdown(f'<div class="fh-t">Juegan hoy<span>{len(juegos)} partidos{f" · {en_vivo} en vivo" if en_vivo else ""} · toca uno para cargar los dos equipos</span></div>',
                    unsafe_allow_html=True)
        for fila in range(0, len(juegos), 4):
            cols = st.columns(4, gap="small")
            for col, (i, j) in zip(cols, list(enumerate(juegos))[fila:fila + 4]):
                L, V = j["local"], j["visita"]
                img = lambda e: f'<img src="{_e(e["logo"])}" alt="" loading="lazy">' if e["logo"] else ""      # noqa: E731
                clase = {"in": " vivo", "post": " fin"}.get(j["estado"], "") + (" on" if ss.get("fe_a") == L["id"] and ss.get("fe_b") == V["id"] else "")
                etiqueta = {"in": "En vivo", "post": "Final"}.get(j["estado"], "")
                with col, st.container(key=f"fe_hoy_c{i}"):
                    st.markdown(f'<div class="fh{clase}"><div class="fh-e v"><b>{_e(V["abbr"])}</b>{img(V)}</div>'
                                f'<div class="fh-m"><i>@</i><strong>{_e(j["hora"])}</strong>{f"<em>{etiqueta}</em>" if etiqueta else ""}</div>'
                                f'<div class="fh-e">{img(L)}<b>{_e(L["abbr"])}</b></div></div>', unsafe_allow_html=True)
                    st.button(f"{V['nombre']} en {L['nombre']}", key=f"fe_hoy_b{i}", on_click=_a_partido, args=(L["id"], V["id"]),
                              use_container_width=True, help=f"Local: {L['nombre']} · Visita: {V['nombre']}")


def _intercambiar():
    """Callback del botón: el local (fe_a) pasa a visita (fe_b) y al revés."""
    ss = st.session_state
    if ss.get("fe_b") is not None:
        ss["fe_a"], ss["fe_b"] = ss["fe_b"], ss["fe_a"]
        ss.pop("fe_voz_msg", None)


def _alias_busqueda(equipos):
    """{id: otros nombres} para el buscador («cavs», «sixers»…), con la misma tabla que usa la voz."""
    out = {}
    for e in equipos:
        n = _sin_acentos(e["nombre"])
        for apodo, extras in _EXTRAS_VOZ.items():
            if n.endswith(apodo):
                out[e["id"]] = list(extras)
    return out


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def _leer_handicap(texto, rango, defecto):
    """Número del campo de hándicap («+4.5», «-4.5», «4,5»); si no se entiende, el valor por defecto.
    Siempre termina en .5 (un entero sube al .5 siguiente) y queda dentro de ±rango."""
    try:
        v = float(str(texto).strip().replace(",", ".").replace("−", "-"))
    except ValueError:
        v = defecto
    v = math.floor(v) + 0.5 if v % 1 != 0.5 else v
    return min(max(v, -rango + 0.5), rango - 0.5)


def _normalizar_handicap(clave, rango, defecto):
    """Al terminar de escribir: deja el texto como +4.5 / -4.5 (con signo y terminado en .5)."""
    st.session_state[clave] = f"{_leer_handicap(st.session_state.get(clave, defecto), rango, defecto):+.1f}"


def _paso_handicap(clave, paso, rango, defecto):
    """Callback de los botones − y +: suma el paso (1 punto, así sigue terminando en .5) y deja el texto con su signo."""
    v = _leer_handicap(st.session_state.get(clave, defecto), rango, defecto) + paso
    st.session_state[clave] = f"{_leer_handicap(v, rango, defecto):+.1f}"


# Fragmento: la línea, el lado y las tarjetas se redibujan solos. Al cambiar el número, el hándicap o «Más/Menos de» solo se
# vuelve a ejecutar esta parte (no los escudos, los selectores ni la carga de partidos), así la respuesta es inmediata.
_fragmento = getattr(st, "fragment", getattr(st, "experimental_fragment", lambda f: f))


@_fragmento
def _zona_linea(m, mercado, sa, sb, ida, idb, por_id, temporadas, actual, ventana, h2h, sin_ot, sugerida):
    l1, l2 = st.columns(2)
    if m.tipo == "ganador":
        linea, lado = 0.0, "Más de"
        l1.caption(m.ayuda)
    elif m.tipo == "handicap":
        # Campo de texto para que el signo (+/-) se vea junto al número; los botones − y + mueven de 0.5 en 0.5
        kh = f"fe_lh_{m.clave}_{ida}_{idb}"
        ini = _leer_handicap(sugerida, m.rango, 0.5)
        if kh not in st.session_state:
            st.session_state[kh] = f"{ini:+.1f}"
        c_txt, c_menos, c_mas = l1.columns([8, 1.3, 1.3], vertical_alignment="bottom", gap="small")
        c_txt.text_input(f"Hándicap de {por_id[ida]['nombre']}", key=kh,
                         help="Ej.: -5.5 = debe ganar por 6 o más. +3.5 = puede perder por hasta 3.",
                         on_change=_normalizar_handicap, args=(kh, m.rango, ini))
        c_menos.button("−", key=kh + "_m", on_click=_paso_handicap, args=(kh, -1.0, m.rango, ini), use_container_width=True)
        c_mas.button("+", key=kh + "_p", on_click=_paso_handicap, args=(kh, 1.0, m.rango, ini), use_container_width=True)
        linea = _leer_handicap(st.session_state[kh], m.rango, ini)
        lado = "Más de"
    else:
        # La línea siempre termina en .5 (como las de las casas de apuestas): la sugerida se ajusta al .5 más cercano
        # y el paso es de 1, así «+» y «−» no sacan el valor del .5. Si alguien escribe un entero, se sube a .5.
        sugerida_5 = min(max(math.floor(sugerida) + 0.5, 0.5), 399.5)
        linea = l1.number_input("Línea", 0.5, 399.5, float(sugerida_5), 1.0, format="%.1f", key=f"fe_l5_{m.clave}_{ida}_{idb}")
        if linea % 1 == 0:
            linea += 0.5
        lado = l2.radio("Apuesta", ["Más de", "Menos de"], horizontal=True, key="fe_lado")

    estilos.cargar("ficha_linea", "equipos")   # primero la base (.fl), luego lo propio de equipos
    st.markdown(f"<style>{_CSS_MEJORAS}</style>", unsafe_allow_html=True)   # retoques visuales y bloques nuevos
    modo = m.tipo
    eq_a = por_id[ida]
    # Solo el hándicap se invierte para la visita; en los demás mercados la línea es la misma para los dos
    linea_b = -linea if modo == "handicap" else linea
    cards = [(eq_a, sa, linea)] + ([(por_id[idb], sb, linea_b)] if idb else [])
    cols = st.columns(len(cards))
    # Partidos recientes de cada equipo para ver qué permite como rival. En un cruce directo los partidos entre ellos
    # no sirven (serían los mismos), así que se usan sus últimos 10 partidos.
    n_rival = ventana if isinstance(ventana, int) else 10
    rec_a = rec_b = None
    if idb and h2h:
        with st.spinner("Cargando los últimos partidos de cada equipo..."):
            rec_a = _serie_equipo(ida, temporadas, n_rival, sin_ot=sin_ot)
            rec_b = _serie_equipo(idb, temporadas, n_rival, sin_ot=sin_ot)
    for i, (col, (eq, serie, l)) in enumerate(zip(cols, cards)):
        umbral = -l if modo == "handicap" else abs(l)  # margen necesario para cubrir el hándicap
        ctx = {"hoy": _contexto_hoy(eq["id"], actual, _partidos(eq["id"], temporadas)), "bajas": _bajas_hoy(eq["id"], eq["nombre"])}
        otro = cards[1 - i][0] if idb else None
        serie_otro = (rec_b if i == 0 else rec_a) if (idb and h2h) else (cards[1 - i][1] if idb else None)
        rival = _armar_rival(otro, serie_otro, ctx, por_id, temporadas, n_rival, sin_ot)
        with col:
            _boton_historia(f"fe_{eq['id']}_{i}", eq, serie, m, umbral, lado, mercado, hand=l, h2h=h2h, ctx=ctx)
            st.markdown(_tarjeta(eq, serie, m, umbral, lado, mercado, hand=l, h2h=h2h, ctx=ctx, rival=rival), unsafe_allow_html=True)

    st.caption("Back-to-back y estrellas ausentes se marcan en las barras (punto amarillo y rojo). Las estrellas son los 2 máximos anotadores de la ventana; "
               "si alguien llegó por traspaso a mitad de ventana, sus partidos previos cuentan como ausencia. \n\n"
               "La frecuencia es histórica (cuántas veces cumplieron la línea), no una predicción del partido. "
               "El hándicap de la visita es el opuesto al del local. Verde más intenso = superó la línea por más margen.")


# Botón «Ver» de los recuadros de picks de Próximos (nba_hoy._url_lineas): ?lin=local-visita-mercado-mas|menos-línea. En el hándicap la
# línea es la del local: «mas» = le dan puntos (+), «menos» = los da (−). mercado -> (grupo, nombre, «Últimos N»: los que cuenta el recuadro)
ENLACES = {"handicap": ("🆚 Resultado", "Hándicap", 20), "total": ("🏀 Puntos", "Total de puntos (over/under)", 10)}
RE_ENLACE = re.compile(r"(\d{1,12})-(\d{1,12})-(" + "|".join(ENLACES) + r")-(mas|menos)-(\d{1,3}\.5)")


def _abrir_enlace(por_id):
    """Deja puestos los dos equipos, el mercado y la línea que trae la dirección (?lin=…): es el botón «Ver» de los picks de Próximos.
    Se lee una vez por sesión, antes de dibujar los selectores; al cambiar de equipos se quita de la dirección."""
    ss, qp = st.session_state, st.query_params
    m = RE_ENLACE.fullmatch(qp.get("lin") or "")
    if not m:
        return
    ida, idb, que, lado, linea = m.groups()
    if ss.get("fe_url_leida"):
        if (ss.get("fe_a"), ss.get("fe_b")) != (ida, idb):
            del qp["lin"]
        return
    ss["fe_url_leida"] = True
    if ida == idb or ida not in por_id or idb not in por_id:
        return
    grupo, mercado, ultimos = ENLACES[que]
    clave = MERCADOS[mercado].clave
    ss.update({"fe_a": ida, "fe_b": idb, "fe_grupo_mercado": grupo, f"fe_mercado_{grupo}": mercado, "fe_ventana": ultimos})
    if que == "handicap":
        ss[f"fe_lh_{clave}_{ida}_{idb}"] = f'{"+" if lado == "mas" else "-"}{linea}'
    else:
        ss[f"fe_l5_{clave}_{ida}_{idb}"], ss["fe_lado"] = float(linea), "Más de" if lado == "mas" else "Menos de"


def render():
    st.title("🎯 Líneas de equipos")
    equipos = _equipos()
    if not equipos:
        st.error("No se pudo cargar la lista de equipos. Revisa la sección Diagnóstico.")
        return
    por_id = {e["id"]: e for e in equipos}
    hoy = date.today()
    actual = _temporada_actual()
    temporadas = (actual, actual - 1)  # temporada actual y anterior, por si aún van pocos partidos

    _abrir_enlace(por_id)      # botón «Ver» de los picks de Próximos
    st.session_state.setdefault("fe_a", equipos[0]["id"])
    st.session_state.setdefault("fe_b", None)
    if st.session_state["fe_a"] not in por_id:
        st.session_state["fe_a"] = equipos[0]["id"]
    if st.session_state["fe_b"] not in por_id:
        st.session_state["fe_b"] = None
    _barra_voz(equipos, por_id)   # 🎤 decir «local contra visita»; se aplica antes de dibujar los buscadores
    st.markdown(_CSS_CONTROLES, unsafe_allow_html=True)
    _juegan_hoy_panel()   # los partidos de hoy: un toque y quedan elegidos abajo
    alias = _alias_busqueda(equipos)
    c_a, c_b = st.columns(2)
    with c_a:
        buscador.buscar_equipo("🏠 Local", "fe_a", equipos, st.session_state["fe_a"], _elegir, alias=alias)
    with c_b:
        buscador.buscar_equipo("✈️ Visita", "fe_b", equipos, st.session_state["fe_b"], _elegir,
                               bloqueado=st.session_state["fe_a"], opcional=True, alias=alias)
    _, c_cambio, _ = st.columns([2, 3, 2])
    c_cambio.button("⇄ Intercambiar local y visita", key="fe_intercambiar", on_click=_intercambiar,
                    disabled=st.session_state["fe_b"] is None, use_container_width=True,
                    help="El local pasa a ser visita y la visita pasa a ser local. Primero elige los dos equipos.")
    ida, idb = st.session_state["fe_a"], st.session_state["fe_b"]
    with st.container(key="fe_ctrl"):      # los controles del mercado en un solo cuadro
        if st.session_state.get("fe_grupo_mercado") not in GRUPOS_MERCADO:   # p. ej. «Tiros» o «Ritmo» ya no existen
            st.session_state["fe_grupo_mercado"] = next(iter(GRUPOS_MERCADO))
        grupo = st.radio("Tipo de mercado", list(GRUPOS_MERCADO), horizontal=True, key="fe_grupo_mercado", label_visibility="collapsed")
        opciones = list(GRUPOS_MERCADO[grupo])   # orden lógico de GRUPOS_MERCADO (totales, por equipo, «equipo con más»…), no alfabético
        if st.session_state.get(f"fe_mercado_{grupo}") not in opciones:       # mercado renombrado: vuelve al primero
            st.session_state.pop(f"fe_mercado_{grupo}", None)
        try:   # «placeholder» existe solo en versiones recientes de Streamlit
            mercado = st.selectbox("Mercado", opciones, key=f"fe_mercado_{grupo}",
                                   placeholder="🔍 Escribe para buscar (ej.: triples, libres, cuarto…)")
        except TypeError:
            mercado = st.selectbox("Mercado", opciones, key=f"fe_mercado_{grupo}")

        ventanas = [5, 10, 15, 20, 25] + (["h2h"] if idb else [])
        ventana = st.radio("Partidos a analizar", ventanas, index=1, horizontal=True, key="fe_ventana",
                           format_func=lambda v: "⚔️ Enfrentamientos directos" if v == "h2h" else f"Últimos {v}")
        h2h = ventana == "h2h"
        sin_ot = st.toggle("Excluir partidos con tiempo extra", key="fe_sin_ot",
                           help="Los puntos del partido y casi todas las estadísticas incluyen el tiempo extra; los mercados de cuartos y "
                                "del primer tiempo no. Al excluirlos se toman igualmente los últimos N partidos, pero de los que terminaron "
                                "en los 4 cuartos. Los partidos con tiempo extra se ven con borde violeta en las barras.")
    with st.spinner("Cargando partidos y estadísticas..."):
        if h2h:  # los cruces directos son pocos por temporada: se buscan en las últimas 4
            temps = (actual, actual - 1, actual - 2, actual - 3)
            sa = _serie_equipo(ida, temps, 25, rival_id=idb, sin_ot=sin_ot)
            sb = _serie_equipo(idb, temps, 25, rival_id=ida, sin_ot=sin_ot)
        else:
            sa = _serie_equipo(ida, temporadas, ventana, sin_ot=sin_ot)
            sb = _serie_equipo(idb, temporadas, ventana, sin_ot=sin_ot) if idb else []
    if not sa:
        if h2h:
            st.info("Estos equipos no se han enfrentado en las últimas 4 temporadas.")
        else:
            st.warning("No hay partidos terminados para el equipo local en estas temporadas.")
        return

    if h2h:
        u = sa[-1]
        st.caption(f"⚔️ Último cruce: {u['dia']:%d/%m/%Y} · {por_id[ida]['abbr']} {u['pf']} – {u['rival']} {u['pc']}"
                   f" ({'ganó' if u['pf'] > u['pc'] else 'perdió'} {por_id[ida]['abbr']}, {'local' if u['sede'] == 'home' else 'visita'})."
                   if u.get("dia") else f"⚔️ Último cruce: {por_id[ida]['abbr']} {u['pf']} – {u['rival']} {u['pc']}.")
    m = MERCADOS[mercado]
    clave = m.campo   # el dato que se lee en cada partido (en "Ganador (local o visita)" es el margen)
    medianas = [median([g[clave] for g in s if g.get(clave) is not None]) for s in (sa, sb) if any(g.get(clave) is not None for g in s)]
    if not medianas:
        st.warning("ESPN no entregó datos de este mercado para estos partidos. Prueba otro mercado.")
        return
    if m.tipo == "handicap":
        sugerida = -_medio(medianas[0] if len(medianas) == 1 else (medianas[0] - medianas[1]) / 2)
    else:
        sugerida = _medio(mean(medianas))

    _zona_linea(m, mercado, sa, sb, ida, idb, por_id, temporadas, actual, ventana, h2h, sin_ot, sugerida)
