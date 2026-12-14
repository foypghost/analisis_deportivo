"""Fútbol · Próximos partidos: la misma tarjeta que la NBA, con el análisis completo de cada partido.

Funciona con la liga que ya está cargada en football.py (`liga.t`) y con el calendario de ESPN. Este archivo trae el
calendario, el modelo de goles, las bajas, los picks de jugadores y la pantalla; el análisis y el diseño de la tarjeta
están en football_analisis.py (que reutiliza el estilo de nba_hoy.py).

Uso desde football.py:

    import football_proximos
    football_proximos.proximos(liga)

Pronóstico (modelo de Poisson, el estándar para goles de fútbol; detalle y pruebas en football_modelo.py):
  · Goles esperados de cada equipo: sus goles, tiros y tiros a puerta (a favor) cruzados con lo que concede el rival, en los
    últimos 20 partidos, con más peso a lo reciente y a la misma sede. Los tiros hacen de «xG» y corrigen rachas de suerte.
  · Bajas: leídas de la plantilla de ESPN. Con «Datos de jugadores» activo se descuenta lo que el ausente aportaba.
  · Si ESPN publica cuotas, el pronóstico se apoya sobre todo en ellas (85 %), que son lo más preciso que hay.
"""
import base64
import io
import json
import math
import re
import unicodedata
import time
import urllib.parse
import zlib
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from functools import partial
from html import escape as _e, unescape as _sin_e
import logging

import pandas as pd
import streamlit as st

import football_analisis as fa
import football_arbitro
import football_bajas
import football_cuotas_jug
import football_espn
import football_lineas as fl
import football_modelo as fm
import football_recientes as fr
import football_registro as freg
import movimiento
import respaldo_github as rgh
import secciones
from common import ZONA, get_bytes, get_json

ESPN_MARCADOR = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/scoreboard"
ESPN_PLANTILLA = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/teams/{id}/roster"
DESIGNACIONES = "https://www.football-data.co.uk/fixtures.csv"      # trae el árbitro de los próximos partidos de Inglaterra y Escocia

# --- Ajustes del modelo -------------------------------------------------------------------------------------------
_MIN_PARTIDOS = 5        # menos que esto: no se proyecta
_MAX_GOLES = 10          # tamaño de la tabla de marcadores
_LINEA_STD = 2.5         # total de goles de referencia cuando ESPN no trae línea
_MAX_BAJA = 0.25         # las bajas nunca quitan más de este % de los goles esperados
_ABSORBEN = 0.5          # de lo que aportaba un ausente, los compañeros cubren este %

log = logging.getLogger(__name__)

# --- Ajustes de los picks de jugadores ------------------------------------------------------------------------------
_N_PARTIDOS_J = 12       # partidos del equipo que se miran
_RACHA_J = 3             # partidos seguidos de titular superando la línea para mostrarla
_CUOTA_J_MIN = 1.05      # una línea de la casa que paga menos que esto no dice nada
_RECIENTES_J = 20        # partidos (de todas las competiciones) con los que se miden las rachas
_PICKS_EQUIPO = 6

# (clave en fl._cargar_jugadores, texto, líneas posibles de menor a mayor). Las que no traen líneas solo salen si las publica la casa.
_STATS_PICK = [
    ("tiros", "tiros", (0.5, 1.5, 2.5, 3.5)),
    ("tp", "tiros a puerta", (0.5, 1.5)),
    ("faltas", "faltas cometidas", (0.5, 1.5)),
    ("faltas_rec", "faltas recibidas", (0.5, 1.5)),
    ("paradas", "paradas", (1.5, 2.5, 3.5, 4.5)),
    ("goles", "goles", ()), ("asist", "asistencias", ()), ("fuera_juego", "fueras de juego", ()), ("amarillas", "tarjetas amarillas", ()),
]

_ESTADO_ES = {"out": "Baja", "doubtful": "Duda", "questionable": "Duda", "day-to-day": "Día a día", "suspen": "Suspendido"}
_GRAVEDAD = {"out": 0, "suspen": 0, "doubtful": 1, "questionable": 2, "day": 3}
_PROB_BAJA = {"out": 1.0, "suspen": 1.0, "doubtful": 0.85, "questionable": 0.5, "day": 0.3}


# ---------------------------------------------------------------------------
# Calendario (ESPN)
# ---------------------------------------------------------------------------
def _hoy():
    return pd.Timestamp.now(tz=ZONA).date()


def _num(x):
    try:
        v = float(x)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


def _equipo_espn(c):
    t = c.get("team") or {}
    logos = t.get("logos") or []
    return {"espn_id": str(t.get("id", "")), "abbr": t.get("abbreviation") or "", "logo": t.get("logo") or (logos[0].get("href", "") if logos else ""),
            "nombres": [t.get(k) for k in ("displayName", "shortDisplayName", "name", "location")]}


# Cuotas y líneas de ANTES del partido, por id de ESPN. Cuando el partido empieza, ESPN puede cambiarlas (o quitarlas): el análisis
# de un partido en vivo usa estas, así es el mismo que se veía antes del pitazo.
_PREVIA: dict = {}


# Todos los partidos del día vienen en UNA consulta («soccer/all»), y cada uno dice de qué competición es con este número. Antes se
# preguntaba competición por competición: casi 400 consultas cada vez, y la página se quedaba esperando.
_LIGA_ID = {i: c for c, i in (x.split(":") for x in (
    "eng.1:700 esp.1:740 ger.1:720 ita.1:730 fra.1:710 ned.1:725 por.1:715 sco.1:735 eng.2:3914 esp.2:3921 ger.2:3927 ita.2:3931 "
    "fra.2:3926 bel.1:3901 tur.1:3946 gre.1:3955 arg.1:745 bra.1:630 usa.1:770 mex.1:760 eng.3:3915 eng.4:3916 sco.2:3940 "
    "aut.1:3907 den.1:3913 sui.1:3944 nor.1:3960 swe.1:3945 rou.1:10747 rus.1:3939 jpn.1:750 chn.1:8376 irl.1:3930 fin.1:5315 "
    "uru.2:3948 chi.1:640 chi.2:3909 col.1:650 uru.1:680 par.1:3934 ecu.1:660 ven.1:3949 bra.2:4007 "
    "mex.2:3932 usa.usl.1:4002 usa.usl.l1:19915 slv.1:3943 isr.1:10750 ned.2:3933 eng.5:3917 "
    "cze.1:5347 cyp.1:5346 ksa.1:21231 aus.1:3906 rsa.1:3937 uefa.champions:775 uefa.europa:776 "
    "uefa.europa.conf:20296 uefa.champions_qual:19874 uefa.europa_qual:19887 uefa.europa.conf_qual:20221 uefa.super_cup:5462 "
    "conmebol.libertadores:783 conmebol.sudamericana:5454 conmebol.recopa:8333 concacaf.champions:5699 concacaf.leagues.cup:19425 "
    "campeones.cup:18771 concacaf.central.american.cup:22947 afc.champions:3902 afc.champions_qual:24452 afc.cup:2466 "
    "caf.champions:2391 caf.confed:18000 fifa.cwc:5501 fifa.intercontinental_cup:22902 esp.copa_del_rey:3951 esp.super_cup:8102 "
    "ita.coppa_italia:3956 ita.super_cup:8103 ger.dfb_pokal:3954 ger.super_cup:8101 eng.fa:3918 eng.league_cup:3920 "
    "eng.charity:5329 fra.coupe_de_france:3952 fra.super_cup:8357 ned.cup:3957 ned.supercup:10749 por.taca.portugal:20922 "
    "sco.tennents:3959 sco.cis:5330 sco.challenge:5331 eng.trophy:18481 bra.copa_do_brazil:8306 bra.supercopa_do_brazil:19721 "
    "bra.camp.paulista:8207 bra.camp.carioca:2265 bra.camp.gaucho:2272 bra.camp.mineiro:10872 arg.copa:8107 arg.supercopa:8346 "
    "arg.trofeo_de_la_campeones:19705 chi.copa_chi:8312 chi.super_cup:8364 col.copa:8313 col.superliga:19112 "
    "par.1.supercopa:20526 mex.campeon:17893 ksa.kings.cup:22057 usa.open:5337"
).split())}
# Estas no están en ESPN (responde error siempre): no se piden. Una competición nueva sin número en la tabla se pide aparte.
_SIN_CALENDARIO = {"pol.1", "ger.3", "cro.1", "srb.1", "ukr.1", "kor.1", "qat.1", "uae.1", "egy.1", "mar.1"}
# 14 dic 2026: ESPN dejó de cubrir también Israel y República Checa (responde error). Estas ligas salen igual en «Próximos» con su
# calendario de FotMob (football_espn.partidos_fotmob): sin cuotas ni el partido en juego, que FotMob no da ahí. 14 dic 2026, a pedido
# del usuario: también la liga de Egipto (ESPN no la tiene) y la copa de Dinamarca («Betano Pokalen», que ESPN tampoco tiene)
_DE_FOTMOB = {"isr.1", "cze.1", "pol.1", "hun.1", "egy.1", "den.cup"}


_CONTEO_ESPN = {"corners": "wonCorners", "tiros": "totalShots", "tp": "shotsOnTarget", "faltas": "foulsCommitted"}
_SIN_JUGAR = {"STATUS_POSTPONED": "Aplazado", "STATUS_CANCELED": "Cancelado"}


def _final(comp, estado, loc, vis):
    """Cómo terminó un partido, para marcar qué líneas se dieron; None si no ha terminado. Las líneas son a los 90 minutos (`p90` y `min`, los
    minutos de los goles): con prórroga no se guardan los córners, remates, faltas ni tarjetas, porque ESPN suma los de los 120."""
    tipo, gl, gv = estado.get("type") or {}, _num(loc.get("score")), _num(vis.get("score"))
    if tipo.get("state") != "post":
        return None
    if not tipo.get("completed") or gl is None or gv is None:
        return {"nota": _SIN_JUGAR.get(tipo.get("name"), "Suspendido")}
    fin, prorroga = {"gl": int(gl), "gv": int(gv)}, (estado.get("period") or 2) > 2
    if prorroga:
        fin["prorroga"] = True
    jugadas = comp.get("details") or []
    goles = [(int(m.group()), str((x.get("team") or {}).get("id")) == str((loc.get("team") or {}).get("id"))) for x in jugadas
             if x.get("scoringPlay") and not x.get("shootout") for m in [re.match(r"\d+", str((x.get("clock") or {}).get("displayValue")))] if m]
    detalle = len(goles) == gl + gv      # si no, ESPN no trae los goles de esa liga
    if detalle:
        fin["min"] = sorted(m for m, _ in goles if m <= 90)
        fin["p90"] = [sum(m <= 90 and local == lado for m, local in goles) for lado in (True, False)]
    elif not prorroga:
        fin["p90"] = [int(gl), int(gv)]
    datos = [{x.get("name"): _num(x.get("displayValue")) for x in c.get("statistics") or []} for c in (loc, vis)]
    conteos = {k: [d.get(n) for d in datos] for k, n in _CONTEO_ESPN.items()}
    # ESPN publica a cero lo que no tiene: sin córners ni faltas no hay estadísticas (sus «remates» son los goles)
    if not prorroga and all(conteos["tiros"]) and any(conteos["corners"] + conteos["faltas"]):
        fin.update({k: int(sum(v)) for k, v in conteos.items() if None not in v and (k != "tp" or any(v))})
        if detalle and jugadas:     # todas las que mostró el árbitro: amarillas (la segunda también) y rojas. `v` 2: antes eran solo las amarillas
            caja = sum(d.get(k) or 0 for d in datos for k in ("yellowCards", "redCards"))      # la de ESPN, por si a los eventos les falta alguna
            cartas = football_espn.tarjetas_de(jugadas)
            fin["tarjetas"], fin["v"] = int(max(sum(map(sum, (cartas or {}).values())), caja)), 2
            fin["tarjetas_eq"] = _tarjetas_eq(cartas, datos, loc, vis)
        if "tp" in fin:
            fin["tp_eq"] = [int(x) for x in conteos["tp"]]
        fin["corners_eq"] = [int(x or 0) for x in conteos["corners"]]
        fin["tiros_eq"] = [int(x) for x in conteos["tiros"]]
        if detalle and "tp" in fin:
            fin["atajadas"] = max(fin["tp"] - len(goles) + sum(bool(x.get("ownGoal")) for x in jugadas), 0)
    return fin


def _tarjetas_eq(cartas, datos, loc, vis):
    """[tarjetas del local, de la visita]: todas las que mostró el árbitro (football_espn.tarjetas_de) o, si los eventos traen menos, la
    estadística de ESPN de cada uno. Las dos suman lo mismo que «tarjetas»."""
    eventos = [sum((cartas or {}).get(str((c.get("team") or {}).get("id")), (0, 0))) for c in (loc, vis)]
    caja = [sum(d.get(k) or 0 for k in ("yellowCards", "redCards")) for d in datos]
    return [int(x) for x in (eventos if sum(eventos) >= sum(caja) else caja)]


def _en_juego(comp, estado, loc, vis):
    """Cómo va un partido que se está jugando, para los recuadros del análisis: {min, tiempo, cuando, goles, corners, tarjetas, tiros, tp,
    faltas y, desde el descanso, goles_1t}. Sale del mismo marcador que «En vivo» ya pide cada 30 s (ninguna consulta más). None si no se
    juega o va en la prórroga: las líneas son a los 90 minutos. `min` cuenta el añadido (45'+2' es 47); los conteos son None (y goles_1t
    no está) si ESPN no los publica de ese partido."""
    tipo, gl, gv = estado.get("type") or {}, _num(loc.get("score")), _num(vis.get("score"))
    tiempo, reloj = estado.get("period") or 1, str(estado.get("displayClock") or "").strip()
    if tipo.get("state") != "in" or tiempo > 2 or gl is None or gv is None:
        return None
    nums = [int(x) for x in re.findall(r"\d+", reloj)[:2]]
    if tipo.get("name") == "STATUS_HALFTIME":
        tiempo, minuto, cuando = 2, 45, "Descanso"
    elif nums:
        minuto, cuando = max(sum(nums), 45 if tiempo == 2 else 0), reloj
    else:
        return None
    datos = [{x.get("name"): _num(x.get("displayValue")) for x in c.get("statistics") or []} for c in (loc, vis)]
    # como en _final: ESPN pone ceros en lo que no tiene. Sin una falta ni un córner, no hay estadísticas de este partido
    hay = any((d.get("wonCorners") or 0) + (d.get("foulsCommitted") or 0) for d in datos)
    jugadas = comp.get("details") or []
    cartas = football_espn.tarjetas_de(jugadas)
    caja = sum(d.get(k) or 0 for d in datos for k in ("yellowCards", "redCards"))
    out = {"min": minuto, "tiempo": tiempo, "cuando": cuando, "goles": [int(gl), int(gv)],
           "corners": int(sum(d.get("wonCorners") or 0 for d in datos)) if hay else None,
           "tarjetas": int(max(sum(map(sum, (cartas or {}).values())), caja)) if hay or cartas else None,
           "tarjetas_eq": _tarjetas_eq(cartas, datos, loc, vis) if hay or cartas else None}
    for k in ("tiros", "tp", "faltas"):
        v = [d.get(_CONTEO_ESPN[k]) for d in datos]
        out[k] = int(sum(v)) if hay and None not in v and (k != "tp" or any(v)) else None
    for k in ("tp", "tiros"):
        out[k + "_eq"] = [int(d[_CONTEO_ESPN[k]]) for d in datos] if out[k] is not None else None
    # marcador del descanso (para la línea del 1.er tiempo): en el descanso es el de ahora; en el 2.º, el de los goles hasta el 45'+
    marcados = [(int(m.group()), str((x.get("team") or {}).get("id")) == str((loc.get("team") or {}).get("id"))) for x in jugadas
                if x.get("scoringPlay") for m in [re.match(r"\d+", str((x.get("clock") or {}).get("displayValue")))] if m]
    if cuando == "Descanso":
        out["goles_1t"] = [int(gl), int(gv)]
    elif tiempo == 2 and len(marcados) == gl + gv:      # solo si ESPN trae todos los goles de este partido
        out["goles_1t"] = [sum(m <= 45 and local == lado for m, local in marcados) for lado in (True, False)]
    return out


def _leer_evento(ev):
    """Un partido del marcador de ESPN con la forma que usa la app; None si le falta un equipo."""
    comp = (ev.get("competitions") or [{}])[0]
    tipo = (comp.get("status") or ev.get("status") or {}).get("type") or {}
    comps = comp.get("competitors") or []
    loc = next((c for c in comps if c.get("homeAway") == "home"), None)
    vis = next((c for c in comps if c.get("homeAway") == "away"), None)
    if not loc or not vis:
        return None
    odds = (comp.get("odds") or [{}])[0] or {}
    st_ = comp.get("status") or ev.get("status") or {}
    p = {"id": str(ev.get("id")), "fecha": ev.get("date"), "estado": tipo.get("state"), "local": _equipo_espn(loc),
         "visita": _equipo_espn(vis), "linea_total": _num(odds.get("overUnder")), "linea_txt": str(odds.get("details") or ""),
         "cuotas": fa.cuotas_espn(odds),
         # marcador en vivo: goles, minuto («67'», «HT»…) y texto corto del estado
         "gl": _num(loc.get("score")), "gv": _num(vis.get("score")),
         "reloj": str(st_.get("displayClock") or ""), "detalle": str(tipo.get("shortDetail") or tipo.get("detail") or ""),
         "fin": _final(comp, st_, loc, vis), "vivo": _en_juego(comp, st_, loc, vis)}
    if p["estado"] == "pre":
        _PREVIA[p["id"]] = {k: p[k] for k in ("linea_total", "linea_txt", "cuotas")}
    return p


def _bajar_dia(dia, liga="all"):
    """{código ESPN: [partidos]} de un día ('YYYYMMDD'), con todas las competiciones de la app en una sola consulta."""
    js = get_json(ESPN_MARCADOR.format(liga=liga), params={"dates": dia, "limit": 1000})
    out = {}
    for ev in js.get("events") or []:
        num = re.search(r"~l:(\d+)", str(ev.get("uid")))
        cod = liga if liga != "all" else _LIGA_ID.get(num.group(1)) if num else None
        p = _leer_evento(ev) if cod else None
        if p:
            p["comp"] = cod      # su competición: con ella se buscan las bajas (football_bajas)
            out.setdefault(cod, []).append(p)
    return out


_dia_espn = st.cache_data(ttl=600, show_spinner=False, max_entries=60)(_bajar_dia)
_dia_vivo = st.cache_data(ttl=30, show_spinner=False, max_entries=60)(_bajar_dia)   # marcadores en vivo: cada 30 s


def _calendarios(dias, liga="all", bajar=_dia_espn):
    """{código ESPN: [partidos]} de varios días. Si falla un día se ignora; solo LANZA error si fallan todos."""
    def pedir(d):
        try:
            return bajar(d, liga), None
        except Exception as e:  # noqa: BLE001
            return None, e
    with _hilos(max(1, len(dias))) as ex:   # un día por hilo: tarda lo de uno solo, no la suma de todos
        res = list(ex.map(pedir, dias))
    if all(r is None for r, _ in res):
        raise res[0][1] if res else ValueError("sin días")
    out, vistos = {}, set()
    for r, _ in res:
        for cod, ps in (r or {}).items():
            out.setdefault(cod, []).extend(p for p in ps if p["id"] not in vistos and not vistos.add(p["id"]))
    return out


def _siglas_fm(nombre):
    """Siglas de 3 letras para un equipo de FotMob (que no las da): «Hapoel Beer Sheva» → HBS, «Hapoel Haifa» → HHA, «Teplice» → TEP.
    Con solo las 3 primeras letras, los dos Hapoel de un partido saldrían iguales."""
    limpio = unicodedata.normalize("NFKD", str(nombre or "")).encode("ascii", "ignore").decode()
    p = [w for w in re.findall(r"[A-Za-z0-9]+", limpio) if w.lower() not in {"fc", "fk", "sk", "sc", "ks", "afc", "cf", "club", "de"}]
    if not p:
        return (limpio[:3] or "?").upper()
    if len(p) == 1:
        return p[0][:3].upper()
    if len(p) == 2:
        return (p[0][0] + p[1][:2]).upper()
    return "".join(w[0] for w in p[:3]).upper()


def _evento_fotmob(x, cod, ahora=None):
    """Un partido de FotMob (football_espn.partidos_fotmob) con la forma de _leer_evento. Sin cuotas; uno que ya empezó (o debió
    empezar) va «in» pero sin datos del juego, y uno terminado lleva solo el marcador final (`fin` con `p90`: las ligas no tienen
    prórroga). Los equipos van sin id de ESPN (`espn_id` vacío): rachas y simulación salen del historial de la liga, como con cualquier
    equipo sin id de ESPN; el de FotMob queda en `fm_id`."""
    ahora = ahora if ahora is not None else pd.Timestamp.now(tz="UTC")

    def equipo(nombre, fid):
        return {"espn_id": "", "fm_id": fid, "abbr": _siglas_fm(nombre), "logo": football_espn.ESCUDO_FOTMOB.format(id=fid) if fid else "", "nombres": [nombre]}
    ini = pd.to_datetime(x["fecha"], utc=True, errors="coerce")
    gl, gv = x["goles"] if x["terminado"] and x["goles"] else (None, None)
    if gl is not None:
        estado, fin = "post", {"gl": int(gl), "gv": int(gv), "p90": [int(gl), int(gv)]}
    elif x["anulado"]:
        estado, fin = "post", {"nota": "Aplazado" if x.get("aplazado") else "Suspendido"}
    else:
        estado, fin = ("in" if x["empezado"] or (not pd.isna(ini) and ini <= ahora) else "pre"), None
    return {"id": f"fm{x['id']}", "fecha": x["fecha"], "estado": estado, "local": equipo(*x["local"]), "visita": equipo(*x["visita"]),
            "linea_total": None, "linea_txt": "", "cuotas": fa.cuotas_espn({}), "gl": gl, "gv": gv, "reloj": "", "detalle": "",
            "fin": fin, "vivo": None, "comp": cod}


def _cartelera_fotmob(dias, codigos):
    """{código: [partidos]} de las ligas de _DE_FOTMOB que estén en `codigos`, en esos días ('YYYYMMDD' con la fecha de Nueva York, como
    los reparte ESPN). Si FotMob no responde, esa liga queda sin partidos y la cartelera sigue."""
    ny, ahora = "America/New_York", pd.Timestamp.now(tz="UTC")

    def una(cod):
        try:
            ps = []
            for x in football_espn.partidos_fotmob(cod):
                ini = pd.to_datetime(x["fecha"], utc=True, errors="coerce")
                if not pd.isna(ini) and f"{ini.tz_convert(ny):%Y%m%d}" in dias:
                    ps.append(_evento_fotmob(x, cod, ahora))
            return cod, ps
        except Exception:  # noqa: BLE001
            log.exception("cartelera: no se pudo leer el calendario de FotMob de %s", cod)
            return cod, []
    pedir = sorted(_DE_FOTMOB & set(codigos))
    with _hilos(max(1, len(pedir))) as ex:
        return {c: ps for c, ps in ex.map(una, pedir) if ps}


def _calendario(liga_espn, dias):
    """Partidos de una competición en los días dados (tupla de 'YYYYMMDD')."""
    if liga_espn in _DE_FOTMOB:
        return _cartelera_fotmob(dias, {liga_espn}).get(liga_espn, [])
    if liga_espn in _SIN_CALENDARIO:
        return []
    return _calendarios(dias, "all" if liga_espn in _LIGA_ID.values() else liga_espn).get(liga_espn, [])


def _clave_eq(e):
    """Con qué se reconoce a un equipo del calendario: su id de ESPN o, en las ligas que se leen de FotMob, el de FotMob."""
    return str(e.get("espn_id") or "") or f"fm:{e.get('fm_id') or ''}"


def _asignar(partidos, nombres, liga_espn):
    """Añade a cada equipo del calendario su nombre en football-data (`fd`) y su id en la lista de Líneas (`id`)."""
    espn, vistos = [], set()
    for p in partidos:
        for lado in ("local", "visita"):
            e = p[lado]
            if _clave_eq(e) not in vistos:
                vistos.add(_clave_eq(e))
                espn.append(e)
    casado = fl._emparejar(nombres, espn)                      # {nombre football-data: equipo ESPN}
    inv = {_clave_eq(e): nombre for nombre, e in casado.items()}
    ids = {e["nombre"]: e for e in fl._equipos_liga(nombres, liga_espn)}
    for e in ids.values():   # escudo de cada equipo por nombre: el historial de los recuadros lo dibuja junto a cada rival
        if e.get("logo"):
            fa.ESCUDOS[fl._n(e["nombre"])] = e["logo"]
            for x in e.get("alias") or []:
                fa.ESCUDOS.setdefault(fl._n(x), e["logo"])
    for codigo in ([liga_espn] + fl.LIGA_VECINA.get(liga_espn, [])) if liga_espn else []:
        try:   # y los de ESPN de la liga y su vecina (ascendidos y descendidos): _equipos_liga ya los pidió, no se pide nada nuevo
            for e in fl._equipos_espn(codigo):
                for x in (e.get("nombres") or [])[:3] if e.get("logo") else []:
                    if x:
                        fa.ESCUDOS.setdefault(fl._n(x), e["logo"])
        except Exception:  # noqa: BLE001 - sin escudo el historial muestra las iniciales
            continue
    for p in partidos:
        for lado in ("local", "visita"):
            e = p[lado]
            fd = inv.get(_clave_eq(e))
            e["fd"] = fd
            e["id"] = ids[fd]["id"] if fd in ids else None
            e["color"] = ids[fd]["color"] if fd in ids else None
            e["nombre"] = fd or next((n for n in e["nombres"] if n), "?")
            e["abbr"] = e["abbr"] or e["nombre"][:3].upper()
    return partidos


# ---------------------------------------------------------------------------
# Modelo de goles (Poisson)
# ---------------------------------------------------------------------------
def _pmf(lam):
    p = [math.exp(-lam)]
    for i in range(1, _MAX_GOLES + 1):
        p.append(p[-1] * lam / i)
    return p


def _matriz(ll, lv):
    """m[i][j] = probabilidad de que el local marque i y la visita j."""
    pl, pv = _pmf(ll), _pmf(lv)
    m = [[a * b for b in pv] for a in pl]
    s = sum(map(sum, m))
    return [[x / s for x in fila] for fila in m]


def _pronostico_base(t, nom_l, nom_v):
    """Goles esperados del partido (football_modelo); None si falta información de alguno de los dos equipos."""
    g = fm.goles_esperados(t, nom_l, nom_v)
    if not g:
        return None
    return {"lam_l": g[0], "lam_v": g[1], "con_tiros": g[2]}


def _completar(pr, loss_l=0.0, loss_v=0.0):
    """Aplica las bajas (fracción de goles que pierde cada equipo) y calcula todas las probabilidades."""
    ll, lv = pr["lam_l"] * (1 - loss_l), pr["lam_v"] * (1 - loss_v)
    m = _matriz(ll, lv)
    n = len(m)
    p_l = sum(m[i][j] for i in range(n) for j in range(n) if i > j)
    p_v = sum(m[i][j] for i in range(n) for j in range(n) if i < j)
    (mi, mj) = max(((i, j) for i in range(n) for j in range(n)), key=lambda ij: m[ij[0]][ij[1]])
    btts = sum(m[i][j] for i in range(1, n) for j in range(1, n))
    return {**pr, "ll": ll, "lv": lv, "m": m, "p_l": p_l, "p_x": 1 - p_l - p_v, "p_v": p_v, "total": ll + lv, "margen": ll - lv,
            "marcador": (mi, mj, m[mi][mj]), "btts": btts, "loss_l": loss_l, "loss_v": loss_v}


# ---------------------------------------------------------------------------
# Bajas (ESPN) y su efecto
# ---------------------------------------------------------------------------
def _clave_estado(estado):
    e = str(estado or "").lower()
    return next((k for k in _GRAVEDAD if k in e), None)


@st.cache_data(ttl=1800, show_spinner=False, max_entries=150)
def _plantilla(liga_espn, team_id):
    """(bajas, fotos, nombres, posiciones) de la plantilla del equipo en ESPN: [{jid, Jugador, Estado, Lesión}] de los jugadores con lesión o sanción y
    {jugador: foto} («» si no tiene), {jugador: nombre} y {jugador: posición}. Lanza error si ESPN no responde."""
    js = get_json(ESPN_PLANTILLA.format(liga=liga_espn, id=team_id))
    out, fotos, nombres, puestos = [], {}, {}, {}
    for a in fl._atletas(js):
        nombres[str(a.get("id"))] = str(a.get("displayName") or a.get("fullName") or "")
        puestos[str(a.get("id"))] = fl.posicion((a.get("position") or {}).get("abbreviation"))
        fotos[str(a.get("id"))] = (a.get("headshot") or {}).get("href") or ""
        for inj in a.get("injuries") or []:
            estado = inj.get("status") or (inj.get("type") or {}).get("description") or ""
            det = inj.get("details") or {}
            out.append({"jid": str(a.get("id")), "Jugador": a.get("displayName") or a.get("fullName") or "?", "Estado": str(estado),
                        "Lesión": str(inj.get("shortComment") or det.get("type") or "")})
            break
    return out, fotos, nombres, puestos


def _bajas_espn(liga_espn, team_id):
    return _plantilla(liga_espn, team_id)[0]


@st.cache_data(ttl=6 * 3600, show_spinner=False, max_entries=150)
def _designaciones():
    """{(local, visita): árbitro} de los próximos partidos. Lanza error si no se puede leer (así no se guarda vacío)."""
    d = pd.read_csv(io.BytesIO(get_bytes(DESIGNACIONES, timeout=10)[1]), encoding="utf-8-sig")
    return {(r.HomeTeam, r.AwayTeam): str(r.Referee).strip() for r in d.dropna(subset=["HomeTeam", "AwayTeam", "Referee"]).itertuples()}


def _arbitro(nom_l, nom_v):
    try:
        return _designaciones().get((nom_l, nom_v))
    except Exception:  # noqa: BLE001
        log.info("no se pudo leer quién arbitra %s - %s", nom_l, nom_v)
        return None


def _estado_es(estado):
    e = str(estado or "").lower()
    return next((v for k, v in _ESTADO_ES.items() if k in e), str(estado or ""))


def _prob_no_juega(b):
    k = _clave_estado(b.get("Estado"))
    return _PROB_BAJA.get(k, 0.5)


def _aporte(df, jid):
    """Parte de los goles del equipo en que participó ese jugador (gol = 1, asistencia = 0.5; el total del equipo suma 1.5 por gol)."""
    if df is None or not len(df):
        return 0.0
    d = df[df.propio]
    goles_eq = d.goles.sum()
    if goles_eq <= 0:
        return 0.0
    j = d[d.jid == str(jid)]
    return float((j.goles.sum() + 0.5 * j.asist.sum()) / (1.5 * goles_eq))


def _impacto_bajas(bajas, df):
    """(fracción de goles que pierde el equipo, detalle [(jugador, estado, goles que pierde, aporte)]) sobre los ausentes con peso."""
    perdido, detalle = 0.0, []
    for b in bajas or []:
        p = _prob_no_juega(b)
        ap = _aporte(df, b["jid"])
        perdido += _ABSORBEN * ap * p
        detalle.append({"nombre": b["Jugador"], "estado": b["Estado"], "lesion": b.get("Lesión", ""), "pos": b.get("Posición", ""), "p": p, "aporte": ap, "frac": _ABSORBEN * ap * p,
                        "grav": _GRAVEDAD.get(_clave_estado(b["Estado"]), 9)})
    if perdido > _MAX_BAJA:   # tope: se reparte entre los ausentes para que el detalle sume lo mismo que se descuenta
        for d in detalle:
            d["frac"] *= _MAX_BAJA / perdido
    detalle.sort(key=lambda x: (x["grav"], -x["aporte"], x["nombre"]))
    return min(perdido, _MAX_BAJA), detalle


# ---------------------------------------------------------------------------
# Picks de jugadores
# ---------------------------------------------------------------------------
def _factores_rival(df_r):
    """{estadística: factor} para los jugadores que se enfrentan a ese rival. 1.05 = suele permitir un 5 % más que un equipo normal."""
    suyo = df_r[~df_r.propio].sort_values("fecha")
    return {s: fm.factor_rival(s, suyo.groupby("evento", sort=False)[s].sum()) for s in fm.STATS_JUGADOR}


def _titulares(p):
    """{id del equipo: sus 11 titulares} si ESPN ya publicó la alineación (cerca de una hora antes del partido). {} si aún no."""
    if p.get("estado") == "post" or pd.to_datetime(p["fecha"], utc=True) - pd.Timestamp.now(tz="UTC") > pd.Timedelta(minutes=80):
        return {}
    js = get_json(fl.ESPN_RESUMEN.format(liga="all"), params={"event": p["id"]})
    once = {str((x.get("team") or {}).get("id")): {str((j.get("athlete") or {}).get("id")) for j in x.get("roster") or [] if j.get("starter")}
            for x in js.get("rosters") or []}
    return once if len(once) == 2 and all(len(v) == 11 for v in once.values()) else {}


def _racha(v, linea):
    """Cuántos de los últimos partidos seguidos superó esa línea."""
    n = 0
    for x in reversed(v):
        if x <= linea:
            break
        n += 1
    return n


def _picks_equipo(df, bajas, fr, goles=1.35, goles_rival=1.35, casa=False, once=None, lineas=None):
    """Líneas de jugadores que vienen en racha (pedido del usuario, 10 dic 2026): para cada titular habitual y cada estadística, la línea
    «Más de X.5» más alta que superó en sus últimos _RACHA_J partidos seguidos de titular (o en 8 de cada 10 de los últimos 12, con los dos últimos) y con al menos fa._MJ_MIN de probabilidad.

    `lineas` (football_cuotas_jug): las que tiene la casa de apuestas con su cuota; si las publica solo se usan esas, y la probabilidad es la
    media entre football_modelo y la de la casa. Sin ellas, las líneas habituales de _STATS_PICK con la cuota estimada.

    Con la alineación oficial (`once`) solo cuentan sus titulares. Sin ella, los que salieron de titular en 3 de los últimos 5 partidos."""
    d = df[df.propio]
    eventos = sorted(d.evento.unique(), key=lambda e: d[d.evento == e].fecha.max())
    ne = len(eventos[-_N_PARTIDOS_J:])
    if ne < _MIN_PARTIDOS:
        return []
    prob_no = {str(b["jid"]): _prob_no_juega(b) for b in bajas or []}
    textos = {c: txt for c, txt, _ in _STATS_PICK}
    publica = {c for x in (lineas or {}).values() for c in x}
    cand = []
    for jid, g in d.groupby("jid"):
        jid, tit = str(jid), g[g.titular].sort_values("fecha")
        rec = int(tit.evento.isin(eventos[-_N_PARTIDOS_J:]).sum())
        if rec < 4 or (jid not in once if once else prob_no.get(jid, 0) >= 0.5 or tit.evento.isin(eventos[-5:]).sum() < 3):
            continue
        fijo = 1.0 if once else int(tit.evento.isin(eventos[-6:]).sum()) / 6
        grupos = tit.grupo.dropna()
        grupo = grupos.mode().iat[0] if len(grupos) else None
        # de la casa, las estadísticas que publica para este partido; las demás (o todas, si no publica), con las líneas habituales
        suyas = {c: (lineas or {}).get(jid, {}).get(c, {}) if c in publica else dict.fromkeys(ls) for c, _, ls in _STATS_PICK}
        for clave, opciones in suyas.items():
            if clave not in tit or not d[clave].sum() > 0:      # si ESPN no trae esa estadística, no se inventa
                continue
            v = tit[clave].tolist()
            for L in sorted(opciones, reverse=True):
                cuota, racha, u = opciones[L], _racha(v, L), v[-_N_PARTIDOS_J:]
                en_racha = racha >= _RACHA_J or (racha >= 2 and len(u) >= 8 and sum(x > L for x in u) >= 0.8 * len(u))
                if not en_racha or (cuota and cuota < _CUOTA_J_MIN):
                    continue
                p = fm.prob_jugador(clave, v, grupo, L, fr.get(clave, 1.0), goles, goles_rival, casa, fijo) if clave in fm.STATS_JUGADOR else None
                if p is not None and clave in ("faltas", "faltas_rec"):
                    p -= 0.04           # medido: aciertan 4 puntos menos de lo que promete el modelo
                de_casa = 1 / (cuota * fa._COMISION_J) if cuota else None
                p = p if de_casa is None else de_casa if p is None else (p + de_casa) / 2
                if p is None or p < fa._MJ_MIN:
                    continue
                cand.append({"nombre": tit.jugador.iloc[-1], "k": jid, "stat": clave, "texto": textos[clave], "linea": L, "conf": p, "cuota": cuota,
                             "riesgo": jid in prob_no and not once, "fr": fr.get(clave, 1.0), "hit": f"{sum(x > L for x in u)}/{len(u)}",
                             "racha": racha, "h5": sum(x > L for x in v[-5:]), "n5": len(v[-5:])})
                break
    cand.sort(key=fa.orden_jugador)
    picks, por_jugador, por_stat = [], {}, {}
    for c in cand:
        if por_jugador.get(c["k"], 0) >= 2 or por_stat.get(c["stat"], 0) >= 3:      # variedad: ni todo de un jugador ni todo remates
            continue
        por_jugador[c["k"]], por_stat[c["stat"]] = por_jugador.get(c["k"], 0) + 1, por_stat.get(c["stat"], 0) + 1
        picks.append(c)
        if len(picks) == _PICKS_EQUIPO:
            break
    return picks


# ---------------------------------------------------------------------------
# Colores y fondo de cada tarjeta
# ---------------------------------------------------------------------------
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _color(eq):
    c = eq.get("color")
    return c if isinstance(c, str) and _HEX.match(c) else fl._color_eq(eq["nombre"])


def _rgba(hexa, alfa):
    r, g, b = (int(hexa[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alfa})"


def _logo_ok(url):
    url = str(url or "")
    return url if (url.startswith("https://") or url.startswith("data:image/svg+xml;base64,")) and not any(c in url for c in "\"'()<> \\") else ""


def _css_fondos(partidos):
    """Una regla por partido: franja con los colores de ambos equipos, velo suave en cada esquina y escudos translúcidos de fondo."""
    reglas = []
    for p in partidos:
        sel = f".st-key-fut_prox_fila_{p['id']}"
        cl, cv = _color(p["local"]), _color(p["visita"])
        fondo = (f"linear-gradient(90deg,{cl} 0%,{cl} 45%,{cv} 55%,{cv} 100%) top/100% 5px no-repeat,"
                 f"radial-gradient(560px 300px at 0% 0%,{_rgba(cl, .13)},transparent 70%),"
                 f"radial-gradient(560px 300px at 100% 0%,{_rgba(cv, .13)},transparent 70%)")
        reglas.append(f"{sel}{{position:relative;isolation:isolate;overflow:hidden !important;background:{fondo},#fff !important;"
                      f"border:1px solid #d9e0ec !important;border-left:1px solid #d9e0ec !important;"
                      f"box-shadow:0 1px 2px rgba(15,23,42,.05),0 16px 34px -18px rgba(15,23,42,.38) !important}}")
        for pseudo, lado, eq in (("before", "left", p["local"]), ("after", "right", p["visita"])):
            url = _logo_ok(eq.get("logo"))
            if url:
                reglas.append(f"{sel}::{pseudo}{{content:'';position:absolute;{lado}:-46px;top:-24px;width:230px;height:230px;"
                              f"background:url('{url}') center/contain no-repeat;opacity:.09;pointer-events:none;z-index:-1}}")
    return "".join(reglas)


def _linea_total(p):
    """Línea de total de goles de ESPN, o la estándar."""
    return float(p["linea_total"]) if p.get("linea_total") else _LINEA_STD


# ---------------------------------------------------------------------------
# Botón «Analizar» y pantalla
# ---------------------------------------------------------------------------
_fragmento = getattr(st, "fragment", None) or getattr(st, "experimental_fragment", None)
_HAY_FRAGMENTOS = _fragmento is not None
if not _HAY_FRAGMENTOS:
    _fragmento = lambda f: f   # noqa: E731


def _a_lineas(id_local, id_visita, linea):
    """Callback de «Analizar»: deja elegidos en «Líneas» el local (A), la visita (B), el mercado Total de goles y su línea.

    Corre antes de dibujar los widgets, por eso puede fijar sus valores. Las claves son las de football_lineas.render()."""
    ss = st.session_state
    ss["f_ir_a_lineas"] = True   # football.render() cambia a la pestaña «Líneas»
    ss["fut_px_ir_full"] = True  # la fila es un fragmento: pide recargar TODA la pantalla para que cambie de pestaña
    ss["fe_a"], ss["fe_b"] = id_local, id_visita
    ss["ff_grupo_mercado"] = "⚽ Goles"
    ss["ff_mercado_⚽ Goles"] = "Total de goles del partido (más/menos)"
    if linea:
        ss[f"ff_l5_total_{id_local}_{id_visita}"] = min(max(math.floor(float(linea)) + 0.5, 0.5), 99.5)


def _calcular(t, p, liga_espn, con_picks):
    """Pronóstico y análisis completo de un partido (o None si no hay datos suficientes de alguno de los equipos)."""
    base = _pronostico_base(t, p["local"]["fd"], p["visita"]["fd"])
    if not base:
        return None
    lados = ("local", "visita")
    fotmob = str(p["id"]).startswith("fm")      # liga que ESPN ya no cubre (calendario de FotMob): nada de lo que da ESPN
    con_picks = con_picks and not fotmob

    def pedir(fn, *a):   # None si no llegó
        try:
            return fn(*a)
        except Exception:  # noqa: BLE001
            return None

    with _hilos(10) as ex:     # todo lo que hace falta de ESPN, a la vez
        plant = {x: None if fotmob else ex.submit(pedir, _plantilla, liga_espn, p[x]["espn_id"]) for x in lados}
        jug = {x: ex.submit(pedir, fl._cargar_jugadores, liga_espn, p[x]["espn_id"]) for x in lados if con_picks}
        todo = {x: ex.submit(pedir, fl._cargar_jugadores, liga_espn, p[x]["espn_id"], _RECIENTES_J) for x in lados if con_picks}
        de_casa = ex.submit(football_cuotas_jug.del_partido, p.get("comp") or liga_espn, p["id"]) if con_picks else None
        once = ex.submit(pedir, _titulares, p) if con_picks else None
        arbitro = ex.submit(_arbitro, p["local"]["fd"], p["visita"]["fd"]) if liga_espn.startswith(("eng.", "sco.")) else None
        ausentes = ex.submit(pedir, football_bajas.del_partido, p, p.get("comp") or liga_espn)
        for fn in fa.descargas(t, p, liga_espn):
            ex.submit(pedir, fn)
    plant = {x: f.result() if f else None for x, f in plant.items()}
    ausentes = ausentes.result() or {}
    juez = pedir(football_arbitro.del_partido, ausentes)      # FotMob: las bajas (ESPN casi nunca las publica) y el árbitro
    dfs = {x: jug[x].result()[0] if x in jug and jug[x].result() else None for x in lados}
    bajas = {}
    for x in lados:
        conocidos, puestos = (dict(plant[x][2]), dict(plant[x][3])) if plant[x] else ({}, {})
        if dfs[x] is not None and len(dfs[x]):      # los que ya jugaron y no salen en la plantilla de ESPN
            propios = dfs[x][dfs[x].propio]
            conocidos = {**dict(zip(propios.jid.astype(str), propios.jugador)), **conocidos}
            for jid, pos in zip(propios.jid.astype(str), propios.pos):
                if not puestos.get(jid):
                    puestos[jid] = fl.posicion(pos)
        bajas[x] = football_bajas.con_posicion(football_bajas.juntar(plant[x] and plant[x][0], ausentes.get(x), conocidos), puestos)
    loss_l, det_l = _impacto_bajas(bajas["local"], dfs["local"])
    loss_v, det_v = _impacto_bajas(bajas["visita"], dfs["visita"])
    pr = _completar(base, loss_l, loss_v)
    pr["bajas_l"] = None if bajas["local"] is None else det_l
    pr["bajas_v"] = None if bajas["visita"] is None else det_v
    pr["juez"] = juez
    pr["con_picks"] = False
    if dfs["local"] is not None and dfs["visita"] is not None:
        x = fa.anclar(dict(pr), p)               # goles esperados de cada equipo, ya con las cuotas
        pr["once"] = once.result() or {}
        for k, yo, rival, g, gr in (("l", "local", "visita", x["ll"], x["lv"]), ("v", "visita", "local", x["lv"], x["ll"])):
            rec = todo[yo].result()      # con los partidos de todas las competiciones la racha es la de verdad
            pr["picks_" + k] = _picks_equipo(rec[0] if rec else dfs[yo], bajas[yo], _factores_rival(dfs[rival]), g, gr, k == "l",
                                             pr["once"].get(str(p[yo]["espn_id"])), de_casa.result())
        pr["con_picks"] = True
    if arbitro:
        pr["arbitro"] = arbitro.result()
    pr["caras"] = {**plant["local"][1], **plant["visita"][1]} if all(plant.values()) else None
    res = fa.preparar(t, p, pr, liga_espn, dfs, bajas, _prob_no_juega)
    if isinstance(res, dict):   # para el historial (football_registro): probabilidades del modelo y picks de jugadores
        res["reg"] = {k: pr.get(k) for k in ("p_l", "p_x", "p_v", "ll", "lv", "total", "margen", "marcador", "btts", "con_picks",
                                              "picks_l", "picks_v")}
    return res


def _hilos(n):
    """Grupo de hilos que heredan el contexto de Streamlit (para que las funciones con caché funcionen dentro)."""
    return ThreadPoolExecutor(n, initializer=fl._hilo_con_ctx())


class _Incompleto(Exception):
    """ESPN falló en parte: el resultado se muestra, pero no se guarda en caché (así se reintenta en el siguiente clic)."""

    def __init__(self, pr):
        super().__init__("análisis incompleto")
        self.pr = pr


@st.cache_data(ttl=600, show_spinner=False, max_entries=60)
def _calcular_cache(_t, _p, liga_espn, con_picks, clave):
    """El análisis completo de cada partido se recuerda 10 minutos: volver a la pestaña o tocar un botón es inmediato."""
    pr = _calcular(_t, _p, liga_espn, con_picks)
    sin_picks = str(_p["id"]).startswith("fm")   # las ligas de FotMob no tienen jugadores: que no los traiga no es un fallo
    if pr and (pr["bajas_l"] is None or pr["bajas_v"] is None or (con_picks and not pr["con_picks"] and not sin_picks)):
        raise _Incompleto(pr)
    return pr


_VERSION_MODELO = 15    # súbelo al cambiar el modelo: así la caché no sirve resultados del modelo anterior


def _clave(t, p):
    return (_VERSION_MODELO, p["id"], p["fecha"], p["local"]["fd"], p["visita"]["fd"], p.get("linea_total"), str(p.get("cuotas")),
            len(t), str(t.Date.max()), float(t.GF.sum()))


def _guardar_hoy(liga, liga_espn):
    """Guarda en el historial los partidos de HOY que aún no están, incluidos los que ya empezaron o terminaron (la pantalla
    «Hoy» solo lista los que no han empezado). Quedan marcados como «tarde». Devuelve cuántos guardó."""
    dia = _hoy()
    crudo = _calendario(liga_espn, tuple(f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0, 1)))
    del_dia = [p for p in crudo if p["fecha"] and pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).date() == dia]
    faltan = freg.sin_registrar(liga_espn, del_dia)
    if not faltan:
        return 0
    t = liga.t
    ultima = t.loc[t.Date.idxmax(), "Temporada"]
    actuales = set(t.loc[t.Temporada == ultima, "Equipo"])
    nombres = tuple(sorted(actuales if len(actuales) >= 4 else t.Equipo.unique()))
    partidos = sorted(_asignar(faltan, nombres, liga_espn), key=lambda x: x["fecha"])
    picks = st.session_state.get("fut_prox_jug", True)

    def uno(p):
        try:
            try:
                pr = _calcular_cache(t, p, liga_espn, picks, _clave(t, p))
            except _Incompleto as parcial:
                pr = parcial.pr
            return p["id"], pr, (fa.pronostico_html(p, pr) if pr else None)
        except Exception:  # noqa: BLE001
            log.exception("historial: no se pudo analizar el partido %s", p["id"])
            return p["id"], None, None
    analisis, vistas = {}, {}
    with _hilos(3) as ex:
        for gid, pr, html in ex.map(uno, partidos):
            analisis[gid] = pr
            if html:
                p = next(x for x in partidos if x["id"] == gid)
                hora = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M")
                vistas[gid] = {"cab": fa.cabecera(p, hora), "html": html}
    freg.registrar(liga_espn, st.session_state.get("f_liga"), partidos, analisis, vistas, dia, permitir_tarde=True)
    return len(partidos)


def _guardar_hoy_seguro(liga, liga_espn):
    """Envoltorio: nunca debe romper la pantalla."""
    try:
        with st.spinner("Guardando en el historial los partidos de hoy…"):
            _guardar_hoy(liga, liga_espn)
    except Exception:  # noqa: BLE001
        log.exception("no se pudieron guardar los partidos de hoy en el historial")


def _cuerpo(liga):
    st.subheader("📅 Próximos partidos")
    if liga.codigo == "INT":
        st.info("Los próximos partidos están disponibles para las ligas de clubes (no para selecciones).")
        return
    liga_espn = fl.ESPN_LIGA.get(st.session_state.get("f_liga"))
    if not liga_espn:
        st.info("Esta liga no tiene calendario en ESPN, así que no se pueden mostrar sus próximos partidos.")
        return
    cuando = st.radio("Día", ["Hoy", "Mañana", "📊 Historial"], horizontal=True, key="fut_prox_dia", label_visibility="collapsed")
    if cuando == "📊 Historial":
        _guardar_hoy_seguro(liga, liga_espn)    # los partidos de hoy que aún no estén guardados (también los ya empezados)
        try:
            freg.panel_historial()
        except Exception as e:  # noqa: BLE001
            log.exception("historial de fútbol")
            st.caption(f"No se pudo leer el historial: {type(e).__name__}: {e}")
        return
    dia = _hoy() + (timedelta(days=1) if cuando == "Mañana" else timedelta(0))
    picks = st.toggle("🧍 Datos de jugadores (picks, foco, bajas, emparejamientos y simulación)", value=True, key="fut_prox_jug",
                      help="Descarga las alineaciones de los últimos partidos de cada equipo (ESPN). La primera vez del día tarda; "
                           "después quedan guardadas una hora. Apágalo si solo quieres ver rápido el pronóstico y los picks del partido.")

    try:
        crudo = _calendario(liga_espn, tuple(f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0, 1)))
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo leer el calendario de ESPN: {e}")
        return
    partidos = [p for p in crudo if p["estado"] == "pre" and p["fecha"]
                and pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).date() == dia]
    if not partidos:
        if cuando == "Hoy":    # todos los de hoy ya empezaron o terminaron: igual se guardan en el historial
            _guardar_hoy_seguro(liga, liga_espn)
        st.info("No hay partidos por jugar ese día en esta liga.")
        return

    t = liga.t
    ultima = t.loc[t.Date.idxmax(), "Temporada"]
    actuales = set(t.loc[t.Temporada == ultima, "Equipo"])
    nombres = tuple(sorted(actuales if len(actuales) >= 4 else t.Equipo.unique()))
    partidos = sorted(_asignar(partidos, nombres, liga_espn), key=lambda x: x["fecha"])
    st.markdown(f"<style>{_css_fondos(partidos)}</style>", unsafe_allow_html=True)

    def uno(p):
        try:
            try:
                pr = _calcular_cache(t, p, liga_espn, picks, _clave(t, p))
            except _Incompleto as parcial:
                pr = parcial.pr
            return p["id"], pr, (fa.pronostico_html(p, pr) if pr else None)
        except Exception:  # noqa: BLE001
            log.exception("no se pudo analizar el partido %s", p["id"])
            return p["id"], None, None

    barra = st.progress(0.0, text="Analizando partidos…" + (" (la primera vez descarga alineaciones y tarda)" if picks else ""))
    resultados, analisis = {}, {}
    with _hilos(3) as ex:     # varios partidos a la vez
        for i, (gid, pr, html) in enumerate(ex.map(uno, partidos), 1):
            resultados[gid] = html
            analisis[gid] = pr
            barra.progress(i / len(partidos), text=f"Analizando partidos… {i} de {len(partidos)}")
    barra.empty()

    vistas = {}     # la tarjeta tal como se ve, para guardarla en el historial
    for p in partidos:
        L, V = p["local"], p["visita"]
        hora = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M")
        cuerpo = resultados.get(p["id"]) or (
            '<div class="pr"><div class="pr-bajas">Sin datos suficientes para proyectar este partido '
            '(falta historial de alguno de los equipos en la liga cargada) o falló la descarga.</div></div>')
        if resultados.get(p["id"]):
            vistas[p["id"]] = {"cab": fa.cabecera(p, hora), "html": resultados[p["id"]]}
        with st.container(key=f"fut_prox_fila_{p['id']}"):
            st.markdown(f'<details class="gm"><summary>{fa.cabecera(p, hora)}</summary><div class="gm-b">{cuerpo}</div></details>',
                        unsafe_allow_html=True)
            analizable = bool(L["id"] and V["id"])
            st.button("🎯 Analizar en Líneas", key=f"fut_prox_lin_{p['id']}", type="primary", disabled=not analizable,
                      on_click=_a_lineas, args=(L["id"], V["id"], _linea_total(p)),
                      help="Carga estos dos equipos (A = local, B = visita) y la línea de total de goles en el análisis de abajo."
                           if analizable else "Este equipo no está en los datos de la liga cargada (por ejemplo, recién ascendido).")
    try:   # guarda pronósticos y simulaciones en el historial (carpeta .cache_picks_futbol); nunca debe romper la pantalla
        freg.registrar(liga_espn, st.session_state.get("f_liga"), partidos, analisis, vistas, dia)
    except Exception:  # noqa: BLE001
        log.exception("no se pudo registrar el historial de fútbol")
    if cuando == "Hoy":     # los de hoy que ya empezaron (no se listan arriba) también quedan en el historial
        _guardar_hoy_seguro(liga, liga_espn)
    st.caption("Probabilidades de un modelo con los partidos de la liga cargada, no una garantía. Las cuotas de la cabecera son de ESPN y "
               "solo aparecen si las publica. Las «cuotas estimadas» no son cuotas reales: compáralas con tu casa. "
               "Lesiones y alineaciones: ESPN.")


def proximos(liga):
    """Panel «Próximos partidos» (hoy o mañana) de la liga cargada. Va en la pestaña «Líneas», antes de football_lineas.render()."""
    st.markdown(f"<style>{fa.CSS}</style>", unsafe_allow_html=True)
    with st.container(key="fut_prox_panel"):
        try:
            _cuerpo(liga)
        except Exception as e:  # noqa: BLE001  (un fallo aquí no debe tumbar el resto de la página)
            st.error(f"No se pudieron mostrar los próximos partidos: {e}")


# ===========================================================================
# CARTELERA DE TODAS LAS LIGAS
# Un solo panel con los partidos de hoy o mañana de todas las ligas (y copas), con la simulación de cada uno a la vista.
# El análisis completo (bajas, picks de jugadores, mercado) se calcula solo al abrir un partido, para que la pantalla cargue rápido.
# ===========================================================================
# Competiciones que no son ligas. Las copas nacionales se simulan con COPA_LIGAS y los torneos internacionales con sus propios partidos
# (football_espn.TORNEOS_ESPN); las demás (supercopas, previas…) tienen muy pocos partidos y solo muestran el calendario
EXTRA_COMPETICIONES = {
    # internacionales de clubes
    "Champions League": "uefa.champions", "Europa League": "uefa.europa", "Conference League": "uefa.europa.conf",
    "Champions League (previa)": "uefa.champions_qual", "Europa League (previa)": "uefa.europa_qual",
    "Conference League (previa)": "uefa.europa.conf_qual", "Supercopa de Europa": "uefa.super_cup",
    "Copa Libertadores": "conmebol.libertadores", "Copa Sudamericana": "conmebol.sudamericana", "Recopa Sudamericana": "conmebol.recopa",
    "Concacaf Champions Cup": "concacaf.champions", "Leagues Cup": "concacaf.leagues.cup", "Campeones Cup": "campeones.cup",
    "Copa Centroamericana": "concacaf.central.american.cup",
    "AFC Champions League": "afc.champions", "AFC Champions League (previa)": "afc.champions_qual", "AFC Champions League Two": "afc.cup",
    "CAF Champions League": "caf.champions", "Copa Confederación CAF": "caf.confed",
    "Mundial de Clubes": "fifa.cwc", "Copa Intercontinental": "fifa.intercontinental_cup",
    # copas nacionales
    "Copa del Rey (España)": "esp.copa_del_rey", "Supercopa de España": "esp.super_cup",
    "Coppa Italia": "ita.coppa_italia", "Supercopa de Italia": "ita.super_cup",
    "DFB-Pokal (Alemania)": "ger.dfb_pokal", "Supercopa de Alemania": "ger.super_cup",
    "FA Cup (Inglaterra)": "eng.fa", "Carabao Cup (Inglaterra)": "eng.league_cup", "Community Shield": "eng.charity",
    "Coupe de France": "fra.coupe_de_france", "Trophée des Champions (Francia)": "fra.super_cup",
    "KNVB Beker (Países Bajos)": "ned.cup", "Supercopa de Países Bajos": "ned.supercup", "Taça de Portugal": "por.taca.portugal",
    "Betano Pokalen (Dinamarca)": "den.cup",
    "Scottish Cup": "sco.tennents", "Copa de la Liga (Escocia)": "sco.cis", "Challenge Cup (Escocia)": "sco.challenge",
    "EFL Trophy (Inglaterra)": "eng.trophy",
    "Copa do Brasil": "bra.copa_do_brazil", "Supercopa do Brasil": "bra.supercopa_do_brazil",
    "Campeonato Paulista": "bra.camp.paulista", "Campeonato Carioca": "bra.camp.carioca", "Campeonato Gaúcho": "bra.camp.gaucho",
    "Campeonato Mineiro": "bra.camp.mineiro",
    "Copa Argentina": "arg.copa", "Supercopa Argentina": "arg.supercopa", "Trofeo de Campeones (Argentina)": "arg.trofeo_de_la_campeones",
    "Copa Chile": "chi.copa_chi", "Supercopa de Chile": "chi.super_cup", "Copa Colombia": "col.copa", "Superliga (Colombia)": "col.superliga",
    "Supercopa de Paraguay": "par.1.supercopa", "Campeón de Campeones (México)": "mex.campeon",
    "King's Cup (Arabia Saudita)": "ksa.kings.cup", "US Open Cup": "usa.open",
}

# Copas nacionales que se pueden analizar con el historial de las ligas de ese país (los equipos de 1.ª y 2.ª están ahí;
# un equipo amateur o de una categoría sin datos solo muestra el calendario).
COPA_LIGAS = {
    "esp.copa_del_rey": ["La Liga (España)", "Segunda División (España)"], "esp.super_cup": ["La Liga (España)"],
    "ita.coppa_italia": ["Serie A (Italia)", "Serie B (Italia)"], "ita.super_cup": ["Serie A (Italia)"],
    "ger.dfb_pokal": ["Bundesliga (Alemania)", "2. Bundesliga (Alemania)", "3. Liga (Alemania, 3ª)"], "ger.super_cup": ["Bundesliga (Alemania)"],
    "eng.fa": ["Premier League (Inglaterra)", "Championship (Inglaterra, 2ª)", "League One (Inglaterra, 3ª)", "League Two (Inglaterra, 4ª)"],
    "eng.league_cup": ["Premier League (Inglaterra)", "Championship (Inglaterra, 2ª)", "League One (Inglaterra, 3ª)",
                       "League Two (Inglaterra, 4ª)"],
    "eng.charity": ["Premier League (Inglaterra)"],
    "fra.coupe_de_france": ["Ligue 1 (Francia)", "Ligue 2 (Francia)"], "fra.super_cup": ["Ligue 1 (Francia)"],
    "ned.cup": ["Eredivisie (Países Bajos)", "Eerste Divisie (Países Bajos, 2ª)"], "ned.supercup": ["Eredivisie (Países Bajos)"],
    "por.taca.portugal": ["Primeira Liga (Portugal)"], "den.cup": ["Superliga (Dinamarca)"],
    "sco.tennents": ["Premiership (Escocia)", "Championship (Escocia, 2ª)"], "sco.cis": ["Premiership (Escocia)", "Championship (Escocia, 2ª)"],
    "sco.challenge": ["Championship (Escocia, 2ª)"],
    "eng.trophy": ["League One (Inglaterra, 3ª)", "League Two (Inglaterra, 4ª)", "National League (Inglaterra, 5ª)"],
    "bra.copa_do_brazil": ["Brasileirão (Brasil)", "Serie B (Brasil)"], "bra.supercopa_do_brazil": ["Brasileirão (Brasil)"],
    "bra.camp.paulista": ["Brasileirão (Brasil)", "Serie B (Brasil)"], "bra.camp.carioca": ["Brasileirão (Brasil)", "Serie B (Brasil)"],
    "bra.camp.gaucho": ["Brasileirão (Brasil)", "Serie B (Brasil)"], "bra.camp.mineiro": ["Brasileirão (Brasil)", "Serie B (Brasil)"],
    "arg.copa": ["Liga Argentina"], "arg.supercopa": ["Liga Argentina"],
    "arg.trofeo_de_la_campeones": ["Liga Argentina"],
    "chi.copa_chi": ["Primera División (Chile)", "Primera B (Chile)"], "chi.super_cup": ["Primera División (Chile)"],
    "col.copa": ["Primera A (Colombia)"], "col.superliga": ["Primera A (Colombia)"],
    "par.1.supercopa": ["Primera División (Paraguay)"], "mex.campeon": ["Liga MX (México)"],
    "ksa.kings.cup": ["Saudi Pro League (Arabia Saudita)"],
    "usa.open": ["MLS (EE.UU.)", "USL Championship (EE.UU.)", "USL League One (EE.UU.)"],
}

_CSS_CARTELERA = """
/* ---- resumen «de un vistazo» y tablas de líneas ---- */
.cr-res{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));margin:2px 0 22px;background:#fff;border:1px solid #e1e8e4;border-radius:12px;
  overflow:hidden}
/* cada dato traza su raya de arriba y de la izquierda; las de los bordes las recorta la caja, así las divisiones salen bien con 4, 2 o 1 por fila */
.cr-dato{display:flex;flex-direction:column;justify-content:space-between;gap:12px;min-width:0;min-height:106px;padding:16px 20px 15px;
  box-shadow:-1px 0 0 #e1e8e4,0 -1px 0 #e1e8e4}
.cr-dato small{display:block;font-size:.68rem;font-weight:600;letter-spacing:.07em;text-transform:uppercase;color:#5c6c63}
.cr-dato small em,.cr-th em{display:none}
.cr-num{font-size:2rem;line-height:1;font-weight:600;letter-spacing:-.03em;color:#14241c;font-variant-numeric:tabular-nums}
.cr-dato .sub{display:block;font-size:.78rem;font-weight:500;color:#5c6c63;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cr-par{display:flex;align-items:center;gap:6px;min-width:0}
.cr-par b{font-size:.84rem;font-weight:600;color:#14241c;white-space:nowrap}
.cr-par b.dim{color:#8a968f;font-weight:500}
.cr-par i{font-style:normal;font-size:.64rem;font-weight:500;color:#a3aea8;padding:0 1px}
.cr-fav{flex:none;margin-left:-2px;color:#12684a;font-size:.66rem;line-height:1}
.cr-dato .cr-fav{font-size:.74rem}
.cr-esc{width:22px;height:22px;flex:none;object-fit:contain}
.cr-esc.ph{display:grid;place-items:center;border-radius:50%;background:#eef3f0;color:#5c6c63;font-size:.5rem;font-weight:700}
.cr-dato .cr-par{gap:8px}
.cr-dato .cr-par b{font-size:1.06rem;letter-spacing:-.01em}
.cr-dato .cr-esc{width:28px;height:28px}.cr-dato .cr-esc.ph{font-size:.6rem}
.cr-dato .cr-par i{font-size:.7rem}
@media(max-width:640px){.cr-dato{min-height:0;gap:9px;padding:13px 16px 12px}.cr-num{font-size:1.7rem}}
.cr-sec{display:flex;align-items:baseline;flex-wrap:wrap;gap:2px 12px;margin:4px 0 10px}
.cr-sec-t{font-size:1.02rem;font-weight:600;letter-spacing:-.01em;color:#14241c}
.cr-sec-s{font-size:.8rem;color:#5c6c63;font-weight:400}
.cr-tabs{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px;margin:0 0 22px}
.cr-t{background:#fff;border:1px solid #e1e8e4;border-radius:12px;padding:14px 16px 6px;min-width:0}
.cr-th{display:flex;align-items:center;gap:8px;padding-bottom:10px;font-size:.88rem;font-weight:600;color:#14241c}
.cr-chip{font-size:.66rem;font-weight:600;padding:2px 8px;border-radius:6px;background:#f2f5f3;color:#5c6c63;white-space:nowrap}
.cr-th span{margin-left:auto;font-size:.66rem;letter-spacing:.06em;text-transform:uppercase;color:#8a968f;font-weight:600}
.cr-r{display:grid;grid-template-columns:16px minmax(0,1fr) auto 38px;align-items:center;gap:10px;padding:9px 0;border-top:1px solid #edf1ee}
.cr-n{color:#a3aea8;font-size:.74rem;font-weight:500;font-variant-numeric:tabular-nums}
.cr-r.top .cr-n{color:#14241c;font-weight:700}
.cr-v{display:flex;align-items:center;justify-content:flex-end;gap:10px}
.cr-v b{min-width:36px;text-align:right;font-size:.88rem;font-weight:600;color:#14241c;font-variant-numeric:tabular-nums;white-space:nowrap}
.cr-b{flex:none;display:flex;width:44px;height:4px;border-radius:99px;background:#e9efeb;overflow:hidden}
.cr-b i{display:block;height:100%;background:#12684a}
.cr-h{text-align:right;font-size:.7rem;font-weight:700;color:#94a3b8;font-variant-numeric:tabular-nums;white-space:nowrap}
.cr-h.si,.pxr-fin .si,.pr-fin.si{color:#12684a}.cr-h.no,.pxr-fin .no,.pr-fin.no{color:#b42318}
/* botón «Ver» de las tablas de rachas: abre «Líneas» con el equipo, el mercado y la línea de la racha */
.cr-r.cv{grid-template-columns:16px minmax(0,1fr) auto 38px auto}
.cr-t .cr-r .cr-ver{display:inline-flex;align-items:center;justify-content:center;min-height:24px;padding:0 10px;border:1px solid #d6e0da;
  border-radius:7px;background:#fff;font-size:.68rem;font-weight:600;line-height:1;color:#12684a;text-decoration:none;white-space:nowrap;
  transition:background .15s,border-color .15s,color .15s}
.cr-t .cr-r a.cr-ver:hover{background:#12684a;border-color:#12684a;color:#fff}
.cr-t .cr-r a.cr-ver:focus-visible{outline:2px solid #12684a;outline-offset:2px}
.cr-t .cr-r .cr-ver.off{border-color:#edf1ee;color:#b8c2bc;cursor:not-allowed}
@media (pointer:coarse){.cr-t .cr-r .cr-ver{min-height:30px;padding:0 12px}}
/* ---- las líneas que mejor van: una sola tabla, con las mismas columnas para todas ---- */
.ra{container-type:inline-size;margin:0 0 8px;padding:8px 18px 10px;background:#fff;border:1px solid #e1e8e4;border-radius:14px;color:#14241c;font-size:.86rem;
  font-variant-numeric:tabular-nums}
.ra-f{display:grid;grid-template-columns:var(--c);align-items:center;gap:0 14px;padding:8px 0;text-align:right}
.ra-f>:first-child{text-align:left}.ra-f small{display:none}
.ra-h{font-size:.76rem;color:#5c6c63}
.ra-g{margin:8px -10px 0;padding:8px 10px;border-radius:8px;background:#eef5f1;font-weight:700}
.ra details+details{border-top:1px solid #eef3f0}
.ra summary{list-style:none;cursor:pointer;border-radius:6px}.ra summary::-webkit-details-marker{display:none}
.ra summary::after{content:"";justify-self:center;width:7px;height:7px;border:solid #5c6c63;border-width:0 1.5px 1.5px 0;transform:translateY(-2px) rotate(45deg)}
.ra [open]>summary::after{transform:translateY(2px) rotate(225deg)}
.ra summary:hover{background:#f6faf8}.ra summary:focus-visible{outline:2px solid #1c8a63;outline-offset:2px}
.ra-t{display:flex;align-items:flex-end;justify-content:flex-end;gap:2px;height:16px}
.ra-t i{width:4px;height:16px;border-radius:2px;background:#1c8a63}.ra-t .no{height:6px;background:#d0624f}
.ra-v{font-size:.98rem;font-weight:800}.ra .si{color:#12684a}.ra .no{color:#b42318}
.ra-d{margin:2px 0 12px;padding:10px 14px;border-radius:10px;background:#f6faf8;line-height:1.45}
.ra-p{display:grid;grid-template-columns:14px 46px minmax(0,1.5fr) minmax(0,1fr) auto;gap:2px 12px;align-items:baseline;padding:5px 0;border-top:1px solid #e1e8e4}
.rc-l{display:flex;flex-wrap:wrap;gap:6px 8px;margin-top:2px}.rc-c{display:inline-flex;align-items:baseline;gap:6px;padding:5px 11px;border-radius:8px;border:1px solid #e1e8e4;background:#fff;font-size:.8rem;line-height:1.3;color:#34443b}
.rc-c b{font-weight:700;color:#12684a}.rc-c i{font-style:normal;font-size:.72rem;color:#8a968f}.rc-n{font-size:.84rem;color:#5c6c63}
.ra-cnt{margin:8px 0 2px;font-size:.78rem;color:#5c6c63}.ra-sc{max-height:440px;overflow-y:auto;overscroll-behavior:contain;padding-right:6px}
.ra-corte{margin:6px 0 2px;padding:3px 0;border-top:2px dashed #d97706;font-size:.74rem;font-weight:700;color:#b45309}
.ra-p:first-of-type{margin-top:8px}.ra-p :is(time,em){font-style:normal;color:#5c6c63}
.ra-n{margin:0 0 24px;font-size:.8rem;line-height:1.5;color:#5c6c63}
@container (max-width:640px){.ra-f{grid-template-columns:minmax(0,1fr) auto 50px 12px;gap:0 10px}.ra-f .x,.ra-h{display:none}.ra-f small{display:block;font-size:.74rem;font-weight:400;color:#5c6c63}
  .ra-p{grid-template-columns:14px auto minmax(0,1fr) auto;gap:2px 8px}.ra-p time+b{grid-area:1/2/2/-1}.ra-p time{grid-area:2/2}.ra-p span{grid-area:2/3}.ra-p em{grid-area:2/4}}
@media(max-width:420px){.cr-tabs{grid-template-columns:minmax(0,1fr)}.cr-r{gap:8px}.cr-b{width:30px}.cr-r:has(.cr-fav) .cr-b{display:none}}
/* ---- las ligas que más aciertan: un podio en filas sueltas, cada liga con su barra y la raya de lo que pide su cuota ---- */
.lg{container-type:inline-size;display:grid;gap:6px;margin:0 0 10px;font-family:'Inter',system-ui,sans-serif;color:#14241c;font-variant-numeric:tabular-nums}
.lg-r{background:#fff;border:1px solid #e1e8e4;border-radius:14px;transition:border-color .16s,box-shadow .16s}
.lg-r:hover{border-color:#b3cdbf}.lg-r[open]{border-color:#7fb39a;box-shadow:0 14px 30px -24px rgba(13,58,43,.6)}
.lg-r summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:28px minmax(190px,1.6fr) minmax(90px,1fr) 56px 66px 10px;
  align-items:center;gap:0 14px;padding:11px 16px;border-radius:14px}
.lg-r summary::-webkit-details-marker{display:none}.lg-r summary:focus-visible{outline:2px solid #1c8a63;outline-offset:2px}
.lg-r summary::after{content:"";width:7px;height:7px;border:solid #5c6c63;border-width:0 1.5px 1.5px 0;transform:translateY(-2px) rotate(45deg)}
.lg-r[open] summary::after{transform:translateY(2px) rotate(225deg)}
.lg-n{display:grid;place-items:center;width:26px;height:26px;border-radius:50%;background:#f1f5f3;color:#5c6c63;font-size:.78rem;font-weight:800}
.lg-r.top .lg-n{background:#12684a;color:#fff}
.lg-l{display:flex;align-items:center;gap:10px;min-width:0}
.lg-l img,.lg-sb{flex:none;width:26px;height:18px;border-radius:3px;object-fit:cover;box-shadow:0 0 0 1px rgba(20,36,28,.12)}
.lg-sb{display:block;background:#e1e8e4}
.lg-l>span{display:flex;flex-direction:column;min-width:0}
.lg-l b{font-size:.92rem;font-weight:800;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lg-l small{font-size:.74rem;color:#5c6c63;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lg-bar{position:relative;height:10px;border-radius:99px;background:#eef3f0}
.lg-bar i{position:absolute;left:0;top:0;bottom:0;border-radius:99px;background:#1c8a63}.lg-bar i.no{background:#d0624f}
.lg-bar u{position:absolute;top:-4px;bottom:-4px;width:2px;margin-left:-1px;border-radius:1px;background:#14241c;opacity:.6}
.lg-p{text-align:right;font-size:1.25rem;font-weight:800;letter-spacing:-.02em}
.lg-u{justify-self:end;padding:3px 8px;border-radius:99px;background:#f1f5f3;color:#5c6c63;font-size:.74rem;font-weight:800;white-space:nowrap}
.lg-u.si{background:#e3f2ea;color:#12684a}.lg-u.no{background:#fbe9e6;color:#b42318}
.lg-d{display:flex;flex-wrap:wrap;gap:6px;padding:0 16px 14px 58px}
.lg-dt{flex-basis:100%;margin-bottom:2px;font-size:.74rem;color:#5c6c63}
.lg-m{display:inline-flex;align-items:baseline;gap:6px;padding:4px 10px;border:1px solid #e1e8e4;border-radius:99px;font-size:.78rem}
.lg-m b{font-weight:800;color:#5c6c63}.lg-m.si{border-color:#b9dac9;background:#f2f9f5}.lg-m.si b{color:#12684a}
.lg-pocas{padding:4px 4px 0;font-size:.78rem;line-height:1.5;color:#5c6c63}
@container (max-width:600px){.lg-r summary{grid-template:"n l u" auto "n b p" auto/26px minmax(0,1fr) auto;gap:6px 10px;padding:10px 12px}
  .lg-r summary::after{display:none}.lg-n{grid-area:n;align-self:start}.lg-l{grid-area:l}.lg-bar{grid-area:b}.lg-p{grid-area:p;font-size:1.05rem}.lg-u{grid-area:u}
  .lg-d{padding:0 12px 12px}}
@media (prefers-reduced-motion:reduce){.lg-r{transition:none}}
/* ---- un partido: los dos equipos enfrentados, la hora al medio y la barra de probabilidades de lado a lado ---- */
[class*="st-key-fut_px_fila_"]{--t:#14241c;--s:#5c6c63;--l:#e1e8e4;--v:#12684a;gap:0 !important;background:#fff;border:1px solid var(--l);border-radius:14px;
  padding:18px 20px 18px 24px;transition:border-color .16s,box-shadow .16s}
[class*="st-key-fut_px_fila_"]:hover{border-color:#b3cdbf;box-shadow:0 14px 30px -24px rgba(13,58,43,.6)}
[class*="st-key-fut_px_fila_"]:has(.pxr.on){border-color:#7fb39a;box-shadow:0 18px 40px -28px rgba(13,58,43,.6)}
[data-testid="stMarkdown"]:has(.pxr){margin-bottom:0 !important}
[data-testid="stMarkdownContainer"]:has(> .pxr){container-type:inline-size;margin-bottom:0 !important}
.pxr{display:grid;gap:16px;margin:0 !important;color:var(--t);font-family:'Inter',system-ui,sans-serif;font-variant-numeric:tabular-nums}
.pxr-eqs{display:grid;grid-template:"g g g" auto "l c v" auto/minmax(0,1fr) auto minmax(0,1fr);align-items:center;gap:12px 10px}
.pxr-eq{grid-area:l;align-self:start;display:flex;flex-direction:column;align-items:center;gap:7px;min-width:0;text-align:center}.pxr-eq.v{grid-area:v}
.pxr-eq img,.pxr-ph{width:38px;height:38px;flex:none;object-fit:contain}
.pxr-ph{display:grid;place-items:center;border-radius:50%;background:#eef3f0;color:var(--s);font-size:.68rem;font-weight:700}
.pxr-eq b{min-width:0;max-width:100%;font-family:'Plus Jakarta Sans','Inter',sans-serif;font-size:.98rem;font-weight:700;line-height:1.2;letter-spacing:-.01em;
  overflow-wrap:anywhere}
.pxr-eq b.largo{font-size:.84rem}
.pxr-c{grid-area:c;text-align:center}
.pxr-c strong{display:block;font-family:'Plus Jakarta Sans','Inter',sans-serif;font-size:1.36rem;font-weight:700;line-height:1.15;letter-spacing:-.02em;white-space:nowrap}
.pxr-liga,.pxr-c small{display:flex;align-items:center;justify-content:center;gap:6px;font-size:.76rem;line-height:1.3;color:var(--s)}
.pxr-liga{grid-area:g}.pxr-liga img{flex:none;width:16px;height:11px;object-fit:cover;border-radius:2px}
.pxr-c .vivo{margin-bottom:2px;white-space:nowrap;font-weight:600;color:#c81e1e}
.pxr-c .vivo i{width:7px;height:7px;border-radius:50%;background:#dc2626;animation:pxr-vivo 1.6s infinite}
@keyframes pxr-vivo{50%{opacity:.25}}
@media (prefers-reduced-motion:reduce){.pxr-c .vivo i{animation:none}}
.pxr-bar{display:flex;gap:3px;height:6px;margin:14px 0 8px}
.pxr-bar i{display:block;min-width:4px;border-radius:2px;background:#a8c8b7}
.pxr-bar i:first-child{border-radius:6px 2px 2px 6px}.pxr-bar i:last-child{border-radius:2px 6px 6px 2px}
.pxr-bar .x{background:#e3eae6}.pxr-bar .f{background:var(--v)}
.pxr-pct{display:grid;grid-template-columns:1fr auto 1fr;align-items:baseline;font-size:.8rem;color:var(--s)}
.pxr-pct b{font-size:.95rem;font-weight:600}.pxr-pct b:last-child{text-align:right}.pxr-pct .f{font-weight:700;color:var(--v)}
.pxr-st{display:grid;grid-template-columns:repeat(3,auto);justify-content:space-between;gap:4px 12px;padding-top:14px;border-top:1px solid var(--l)}
.pxr-st b{display:block;font-size:1.08rem;font-weight:600;line-height:1.3;letter-spacing:-.01em;white-space:nowrap}
.pxr-st b.hi{font-weight:700;color:var(--v)}
.pxr-st small,.pxr-sin{font-size:.76rem;line-height:1.4;color:var(--s)}
.pxr-st div small{white-space:nowrap}.pxr-nota{grid-column:1/-1;cursor:help}
.pxr-fin{grid-column:1/-1;display:flex;flex-wrap:wrap;gap:4px 20px;padding-top:12px;border-top:1px solid var(--l);font-size:.84rem;font-weight:600}
.pr-fin{display:block;margin:2px 0 6px;font-size:.84rem;font-weight:700}
.pr-t em .pr-fin{margin:3px 0 0;font-size:.72rem;line-height:1.3;word-spacing:0;color:#5c6c63}.pr-t em .pr-fin.si{color:#12684a}.pr-t em .pr-fin.no{color:#b42318}
.pr-t:has(>.pr-fin.si){background:#f6faf8;border-color:#cfe3d8;box-shadow:inset 3px 0 0 #12684a}.pr-t:has(>.pr-fin.no){background:#fdf7f6;border-color:#efd6d2;box-shadow:inset 3px 0 0 #b42318}
.pr-fin.rac{color:#8a6a2a}.pr-fin.rac.lig{color:#2f7d73}.pr-fin.rac2{margin:-4px 0 6px;font-size:.72rem;font-weight:500;color:#7d7462}.pr-fin.rac2.lig{color:#55786f}
.pr-t:has(>.pr-fin.rac.lig){background:#f6faf9;border-color:#cfe3df;box-shadow:inset 3px 0 0 #2f7d73}.pr-t:has(>.pr-fin.rac){background:#fcfaf5;border-color:#ebe0c8;box-shadow:inset 3px 0 0 #b58a3c}
/* una tarjeta solo muestra un análisis: si quedó uno viejo de antes de actualizar la app, se oculta */
[class*="st-key-fut_px_fila_"]>:has(.cr-ana):has(~ * .cr-ana){display:none !important}
.pxr-tab{padding-top:16px;border-top:1px solid #e1e8e4;content-visibility:auto;contain-intrinsic-size:auto 300px}
@media(max-width:640px){.pxr-tab .pr-tiles{grid-template-columns:repeat(2,minmax(0,1fr))}.pxr-tab .pr-t{padding:9px 9px 10px}.pxr-tab .pr-t:has(.mj-g){grid-column:1/-1;order:1}
  .pxr-tab .pr-t em :is(.pr-hh,.pr-hfs.sin){display:none}}
@container (min-width:480px){.pxr-eqs{grid-template:"l c v" 1fr "l g v" 1fr/minmax(0,1fr) auto minmax(0,1fr);gap:3px 14px}.pxr-c{align-self:end}
  .pxr-liga{align-self:start;max-width:124px;text-align:center}}
@container (min-width:700px){.pxr{grid-template-columns:minmax(0,1fr) 302px;gap:0 24px;align-items:center}.pxr-fin{margin-top:14px}
  .pxr-st{grid-template-columns:98px 66px 84px;gap:4px 14px;padding:6px 0 6px 24px;border-top:0;border-left:1px solid var(--l)}
  .pxr-sin{padding:6px 0 6px 24px;border-left:1px solid var(--l)}}
@container (min-width:840px){.pxr-eq{align-self:center;flex-direction:row;gap:12px;text-align:left}.pxr-eq.v{flex-direction:row-reverse;text-align:right}}
/* ---- análisis desplegado dentro de la misma tarjeta ---- */
[class*="st-key-fut_px_fila_"] [class*="st-key-fut_prox_fila_"]{background:none !important;border:0 !important;box-shadow:none !important;
  padding:0 !important;margin:0 !important;border-radius:0 !important;overflow:visible !important;min-height:0 !important;transform:none !important}
[class*="st-key-fut_px_fila_"] [class*="st-key-fut_prox_fila_"]::before,[class*="st-key-fut_px_fila_"] [class*="st-key-fut_prox_fila_"]::after{
  display:none !important;content:none !important}
[class*="st-key-fut_px_fila_"] > :has(.pxr) ~ *{margin-top:18px}
.cr-ana{padding-top:16px;border-top:1px solid #e1e8e4;animation:cr-abrir .26s ease-out both}
@keyframes cr-abrir{from{opacity:0;transform:translateY(-8px)}to{opacity:1;transform:none}}
[class*="st-key-fut_px_fila_"] details.gm{border:0 !important;box-shadow:none !important;background:transparent !important;margin:0 !important;
  border-radius:0 !important;overflow:visible !important}
[class*="st-key-fut_px_fila_"] details.gm>summary{list-style:none;cursor:default;pointer-events:none;padding:0 !important;margin:0 !important;
  background:none !important;border:0 !important;min-height:0 !important}
[class*="st-key-fut_px_fila_"] details.gm>summary:empty{display:none}
[class*="st-key-fut_px_fila_"] details.gm>summary::-webkit-details-marker{display:none}
[class*="st-key-fut_px_fila_"] details.gm>summary::marker{content:""}
[class*="st-key-fut_px_fila_"] details.gm>summary::before,[class*="st-key-fut_px_fila_"] details.gm>summary::after{display:none !important;content:none !important}
[class*="st-key-fut_px_fila_"] details.gm>.gm-b{padding:18px 0 0 !important;margin:0 !important;border:0 !important;background:transparent !important}
/* la barra y los porcentajes ya están arriba, en la tarjeta */
[class*="st-key-fut_px_fila_"]:has(.pxr-bar) .pr > :is(.pr-bar,.fx-leg){display:none !important}
[class*="st-key-fut_px_fila_"] .pr-eq.gana :is(.pr-sg b,.pr-pts){color:#12684a !important}
.cr-cuotas{display:flex;flex-wrap:wrap;align-items:center;gap:4px 22px;font-family:'Inter',system-ui,sans-serif}
.cr-cuotas em{font-style:normal;font-size:.8rem;font-weight:400;color:#5c6c63}
.cr-cu{display:inline-flex;align-items:baseline;gap:7px}
.cr-cu small{font-size:.8rem;font-weight:500;color:#5c6c63}
.cr-cu b{font-size:.95rem;font-weight:600;color:#14241c;font-variant-numeric:tabular-nums}
.cr-cu.fav b{font-weight:700;color:#12684a}
/* ---- botones de la fila: «Ver análisis» es el principal; «Abrir en Líneas» queda como texto ---- */
[class*="st-key-fut_px_bot_"]{gap:4px !important}
[class*="st-key-fut_px_bot_"] :is([data-testid="stElementContainer"],.stButton,.stTooltipIcon,.stTooltipHoverTarget,[data-testid="stTooltipIcon"],[data-testid="stTooltipHoverTarget"]){width:100% !important;min-width:0}
[class*="st-key-fut_px_bot_"] button{display:flex !important;align-items:center !important;justify-content:center !important;width:100% !important;margin:0 !important;box-sizing:border-box;letter-spacing:0 !important;text-align:center;min-height:40px !important;padding:0 8px !important;border-radius:10px !important;border:1px solid transparent !important;
  box-shadow:none !important;transform:none !important;white-space:nowrap;transition:background .14s,color .14s,border-color .14s}
[class*="st-key-fut_px_bot_"] button p{margin:0 !important;font-size:.86rem !important;font-weight:600 !important;line-height:1.2 !important;color:inherit !important;white-space:nowrap}
[class*="st-key-fut_px_bot_"] button :is(div,span){margin:0 !important;justify-content:center;text-align:center}
[class*="st-key-fut_px_ab_"] button{background:#e9f4ee !important;color:#0e563d !important}
[class*="st-key-fut_px_fila_"]:hover [class*="st-key-fut_px_ab_"] button:not(:disabled){background:#12684a !important;color:#fff !important}
[class*="st-key-fut_px_fila_"]:has(.pxr.on) [class*="st-key-fut_px_ab_"] button{background:#fff !important;border-color:#b3cdbf !important;color:#0e563d !important}
[class*="st-key-fut_px_lin_"] button{background:transparent !important;color:#43544b !important}
[class*="st-key-fut_px_lin_"] button:hover:not(:disabled){background:#f1f6f3 !important;color:#0e563d !important}
[class*="st-key-fut_px_bot_"] button:focus-visible{outline:2px solid #12684a !important;outline-offset:-1px}
[class*="st-key-fut_px_bot_"] button:disabled{opacity:.45;cursor:not-allowed}
@media(min-width:641px){[class*="st-key-fut_px_fila_"] > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"],
  [class*="st-key-fut_px_fila_"] > [data-testid="stHorizontalBlock"]{flex-wrap:nowrap !important;gap:20px !important}
  [class*="st-key-fut_px_fila_"] [data-testid="stColumn"]:has(.pxr){flex:1 1 0 !important;width:auto !important;min-width:0 !important}
  [class*="st-key-fut_px_fila_"] [data-testid="stColumn"]:has([class*="st-key-fut_px_bot_"]){flex:0 0 172px !important;width:172px !important;min-width:172px !important}}
@media(max-width:640px){[class*="st-key-fut_px_fila_"]{padding:18px 16px 12px}
  [class*="st-key-fut_px_bot_"]{flex-direction:row !important;flex-wrap:wrap !important}[class*="st-key-fut_px_bot_"] > *{flex:1 1 calc(50% - 4px) !important;width:auto !important;min-width:140px !important}}
/* la barra de Streamlit (Share, estrella…) con fondo, para que no se mezcle con el texto al bajar */
header[data-testid="stHeader"]{background:#fbfdfc !important}
/* ---- filtros ---- */
[class*="st-key-fut_px_ligas"] label p,[class*="st-key-fut_px_eq1"] label p,[class*="st-key-fut_px_orden"] label p{font-size:.78rem;font-weight:700;color:#475569}
[class*="st-key-fut_px_ligas"] [data-baseweb="select"]>div,[class*="st-key-fut_px_eq1"] [data-baseweb="select"]>div,
[class*="st-key-fut_px_orden"] [data-baseweb="select"]>div{min-height:44px;border-radius:12px;background:#fff;border-color:#d5dcea;transition:border-color .15s,box-shadow .15s}
[class*="st-key-fut_px_ligas"] [data-baseweb="select"]>div:focus-within,[class*="st-key-fut_px_eq1"] [data-baseweb="select"]>div:focus-within,
[class*="st-key-fut_px_orden"] [data-baseweb="select"]>div:focus-within{border-color:#1c8a63 !important;box-shadow:0 0 0 3px rgba(28,138,99,.18) !important}
"""


# Análisis abierto y recuadros guardados, en la misma línea que la cartelera: tarjetas blancas con borde fino, un solo color (el verde de la
# marca), cifras en gris oscuro y sin emojis ni fondos de color. Va después de fa.CSS (lo comparte con la NBA y el tenis, que no cambian).
_CSS_SOBRIO = """
html,body,[data-testid="stMain"],[data-testid="stAppViewContainer"],section.main{scrollbar-color:#a9b8b0 #eef2ef !important}
::-webkit-scrollbar-track{background:#eef2ef !important}
::-webkit-scrollbar-thumb{background:#a9b8b0 !important;border-color:#eef2ef !important}::-webkit-scrollbar-thumb:hover{background:#8a9c92 !important}
/* pronóstico: marcador simulado */
.cr-ana .pr{margin-top:0;padding-top:2px;border-top:0}
.cr-ana .pr-eq b{font-size:.78rem;font-weight:600;letter-spacing:.06em;color:#5c6c63}
.cr-ana .pr-pts{font-size:1.9rem;font-weight:600;letter-spacing:-.02em;color:#a3aea8}
.cr-ana .pr-mid{font-size:.64rem;font-weight:500;letter-spacing:.08em;color:#8a968f}
.cr-ana .pr-mid strong{margin:3px 0 2px;font-size:.95rem;font-weight:600;letter-spacing:-.01em;color:#14241c}
/* «Cuota ~1.45 | Cuota ~2»: control segmentado gris; el lado elegido, en blanco */
.cr-ana .fx-c2>summary{margin:6px auto 14px;padding:3px;border:0;border-radius:9px;background:#edf1ee}
.cr-ana .fx-c2>summary span{padding:6px 18px;border-radius:7px;font-size:.76rem;font-weight:600;color:#5c6c63}
.cr-ana .fx-c2:not([open])>summary .a,.cr-ana .fx-c2[open]>summary .b{background:#fff;color:#14241c;box-shadow:0 1px 2px rgba(20,36,28,.14)}
.cr-ana .fx-c2:not([open])>summary:hover .b,.cr-ana .fx-c2[open]>summary:hover .a{background:transparent;color:#14241c}
.cr-ana .fx-c2>summary:focus-visible{outline-color:#12684a}
.cr-ana .fx-c2-n{color:#8a968f}
/* recuadros de picks */
:is(.cr-ana,.pxr-tab) .pr-tiles{gap:10px}
:is(.cr-ana,.pxr-tab) .pr-t{padding:14px 16px;border:1px solid #e1e8e4;border-radius:12px;background:#fff;text-align:left;line-height:1.25}
:is(.cr-ana,.pxr-tab) .pr-t:not(.med){background:#fafbfa}
:is(.cr-ana,.pxr-tab) .pr-t>small{font-size:.64rem;font-weight:600;letter-spacing:.08em;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t>b{margin:5px 0 0;font-size:1.12rem;font-weight:600;letter-spacing:-.01em;color:#14241c}
:is(.cr-ana,.pxr-tab) .pr-t:not(.med)>b{color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t.pr-cv{justify-content:flex-start;column-gap:10px}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-ver{margin-left:auto;min-height:26px;padding:0 12px;border:1px solid #d6e0da;border-radius:7px;background:#fff;font-size:.7rem;
  font-weight:600;color:#12684a}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-ver:hover{background:#12684a;border-color:#12684a;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-ver:focus-visible{outline-color:#12684a}
/* de quién es la línea: la fila de arriba, con la etiqueta a la izquierda y los escudos a la derecha */
:is(.cr-ana,.pxr-tab) .pr-t.pr-cv>.pr-amb{flex:1 0 calc(100% + 32px);justify-content:flex-start;gap:2px 8px;margin:-14px -16px 12px;padding:9px 16px;
  border-bottom:1px solid #edf1ee;border-radius:11px 11px 0 0;background:transparent;font-size:.72rem;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-amb strong{font-weight:600;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-amb i{margin-left:auto;font-weight:500;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-amb u{opacity:.55}
:is(.cr-ana,.pxr-tab) .pr-t.pr-cv>.pr-amb.eq{border-color:#e3ece7;background:#f4f8f6;color:#0c3527}
:is(.cr-ana,.pxr-tab) .pr-amb.eq strong,:is(.cr-ana,.pxr-tab) .pr-amb.eq i{color:#0c3527}
/* probabilidad, confianza (un punto de color y texto) y barra */
:is(.cr-ana,.pxr-tab) .pr-t em{font-size:.7rem;line-height:1.6;letter-spacing:0;word-spacing:0;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hp{justify-content:flex-start;column-gap:6px;margin-top:4px}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hp strong{font-size:1.65rem;font-weight:600;letter-spacing:-.02em;color:#14241c}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hp .pr-hp-t{font-size:.7rem;font-weight:500;color:#8a968f}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hcw{margin:7px 0 0;text-align:left}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc{display:inline-flex;align-items:center;gap:6px;padding:0;border-radius:0;background:none;font-size:.62rem;font-weight:600;
  letter-spacing:.07em;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc::before{content:"";flex:none;width:6px;height:6px;border-radius:50%;background:#a3aea8}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc.alta::before{background:#12684a}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc.media::before{background:#c49a3c}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc.baja::before{background:#b42318}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hbar{height:4px;margin:10px 0;background:#e9efeb}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hbar i{background:#12684a}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hx{margin:0 0 10px;text-align:left;font-size:.72rem;font-weight:500;color:#34443b}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf i{font-weight:400;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf span{font-weight:600;color:#14241c}
/* cifras del pick: celdas suaves, la cifra arriba y qué es debajo (no filas de tabla). La última es la cuota, en verde; con un número
   impar de cifras ocupa todo el ancho */
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin){display:grid;grid-template-columns:repeat(auto-fit,minmax(92px,1fr));gap:6px;padding:0;border:0}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf{flex-direction:column;justify-content:flex-start;align-items:flex-start;gap:3px;min-width:0;padding:8px 10px 9px;
  border-radius:9px;background:#f3f6f4;line-height:1.3}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf>i{flex:none;font-size:.64rem;font-weight:500;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf>span{order:-1;flex:none;max-width:100%;text-align:left;font-size:.95rem;font-weight:600;letter-spacing:-.01em;line-height:1.1;
  color:#14241c;font-variant-numeric:tabular-nums}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf:last-child{background:#e9f3ed}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf:last-child>span{color:#12684a}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf:last-child:nth-child(odd){grid-column:1/-1}
:is(.cr-ana,.pxr-tab) .pr-t:not(.med) em .pr-hfs:not(.sin)>.pr-hf:not(:last-child){background:#fff;box-shadow:inset 0 0 0 1px #e9efeb}
/* historial y cara a cara: cada fila con una barra fina debajo, lo que se cumplió de esa muestra (verde desde el 60 %, oro desde el
   40 %, rojo por debajo). Las que se despliegan llevan una flecha fina a la derecha */
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hh{display:flex;align-items:center;gap:8px;margin:16px 0 2px;text-align:left;font-size:.6rem;font-weight:600;letter-spacing:.08em;color:#8a968f}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hh::after{content:"";flex:1;height:1px;background:#edf1ee}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs.sin{padding-top:0;border-top:0}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs.sin .pr-hf:not(.pr-hs){gap:8px;padding:6px 0 5px;line-height:1.35}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs.sin .pr-hf:not(.pr-hs)>i{flex:1 1 auto;min-width:0}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs.sin .pr-hf:not(.pr-hs)>span{font-variant-numeric:tabular-nums;white-space:nowrap}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs.sin:has(>.pr-hdx)>.pr-hf{padding-right:15px}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hr{--c:#12684a;position:relative;padding-bottom:12px}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hr.mid{--c:#c49a3c}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hr.lo{--c:#b42318}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hr::before{content:"";position:absolute;left:0;right:0;bottom:3px;height:3px;border-radius:2px;
  background:linear-gradient(90deg,var(--c) var(--r),#e6ece8 var(--r))}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary i::before{content:none}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary::after{content:"";flex:none;align-self:center;width:6px;height:6px;margin:0 1px 3px 0;border-right:1.5px solid #8a968f;
  border-bottom:1.5px solid #8a968f;transform:rotate(45deg);transition:transform .15s}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary.pr-hr::after{margin-bottom:9px}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx[open]>summary::after{transform:translateY(3px) rotate(-135deg)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary:hover i,:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx[open]>summary i{color:#14241c}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary:hover::after{border-color:#14241c}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary:focus-visible{outline:2px solid #12684a;outline-offset:2px;border-radius:4px}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd{margin:2px 0 6px;padding:5px 10px;border-left:0;border-radius:8px;background:#f6f8f7}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs>span{color:#b42318}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs.ok>span{color:#12684a}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs i span{font-weight:500;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs i .pr-rv{font-weight:600;color:#14241c}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hn{background:#f2f5f3;font-weight:500;color:#34443b}
:is(.cr-ana,.pxr-tab) .fx-por{text-align:left;color:#8a968f}
/* en vivo: cómo va la línea, con la misma raya fina que los resultados */
:is(.cr-ana,.pxr-tab) .pr-t>.pr-vivo{border-color:#e1e8e4;text-align:left}
:is(.cr-ana,.pxr-tab) .pr-t .pr-vivo .pr-vm{justify-content:flex-start}
:is(.cr-ana,.pxr-tab) .pr-t:has(>.pr-vivo.si){background:#f6faf8;border-color:#cfe3d8;box-shadow:inset 3px 0 0 #12684a}
:is(.cr-ana,.pxr-tab) .pr-t:has(>.pr-vivo.no){background:#fdf7f6;border-color:#efd6d2;box-shadow:inset 3px 0 0 #b42318}
/* mejores picks de jugadores: cada uno en una tarjeta suave, con el % y su barra a la derecha (la misma barra que el historial) */
:is(.cr-ana,.pxr-tab) .pr-t.fx-jug em .mj-c{gap:8px 10px;margin-top:12px}
:is(.cr-ana,.pxr-tab) .pr-t.fx-jug em .mj-f{align-items:center;gap:12px;padding:11px 12px;border:1px solid #edf1ee;border-radius:10px;background:#fafbfa;
  transition:border-color .15s,background-color .15s}
:is(.cr-ana,.pxr-tab) .pr-t.fx-jug em .mj-f:hover{border-color:#dfe7e2;background:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-fc{width:34px;height:34px;line-height:34px;background:#eef3f0;box-shadow:0 0 0 1px #e1e8e4;color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-fc img{width:34px !important;height:34px !important}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-n{font-size:.82rem;font-weight:600;color:#14241c}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-s{font-size:.72rem;font-weight:500;color:#34443b}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-x{color:#5c6c63}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p{min-width:0;padding:0;border-radius:0;background:none;font-size:1rem;font-weight:600;color:#14241c}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p.alto{color:#12684a}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p[style]{--c:#c49a3c;text-align:right}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p.alto[style]{--c:#12684a}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p[style]::after{content:"";display:block;width:40px;height:3px;margin:4px 0 1px auto;border-radius:2px;
  background:linear-gradient(90deg,var(--c) var(--r),#e6ece8 var(--r))}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-pv{align-items:flex-end;gap:6px}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-ver{min-height:24px;padding:0 10px;border-color:#d6e0da;border-radius:7px;font-size:.68rem;font-weight:600;color:#12684a}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-ver:hover{background:#12684a;border-color:#12684a;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-v{text-align:left;color:#8a968f}
/* secciones plegables del análisis (contexto, árbitro, rachas…) */
.cr-ana .cx.cxp{margin-top:18px;padding:0;border:0;border-radius:0;background:none}
.cr-ana .plg{margin-top:8px;border:1px solid #e1e8e4;border-radius:12px;background:#fff}
.cr-ana .cxp>.plg:first-child{margin-top:0}
.cr-ana .plg>summary{padding:15px 18px;background:#fff;font-size:.9rem;font-weight:600;letter-spacing:-.005em;text-transform:none;color:#14241c}
.cr-ana .plg>summary:hover{background:#fafbfa;color:#14241c}
.cr-ana .plg>summary::after{width:7px;height:7px;margin:-4px 4px 0 0;border-right:1.5px solid #5c6c63;border-bottom:1.5px solid #5c6c63}
.cr-ana .plg[open]>summary{border-bottom:1px solid #edf1ee;color:#14241c}
.cr-ana .plg[open]>summary::after{margin-top:4px}
.cr-ana .plg>.cx-grid,.cr-ana .plg>.cx-grid.cfg{background:#f6f8f7}
.cr-ana .cx-h{color:#34443b;border-bottom-color:#edf1ee}
.cr-ana .cx-b.cf{--l:#12684a;--v:#b58a3c;--x:#d5ddd8;border-color:#e1e8e4;box-shadow:none;color:#34443b}
.cr-ana .cf-h b{font-weight:600;color:#14241c}
.cr-ana .cf-fo div,.cr-ana .ar-d div{background:#f3f6f4}
.cr-ana .cf-fo .g{background:#e6f2ec}.cr-ana .cf-fo .g b{color:#12684a}
.cr-ana .cf-fo .p{background:#f9e9e7}.cr-ana .cf-fo .p b{color:#b42318}
.cr-ana .cf-cal i{background:#edf1ee}.cr-ana .cf-cal i.on{background:var(--c)}
.cr-ana .cf-me i{background:#14241c}
.cr-ana .ar-b i{background:#a9c7b7}.cr-ana .ar-b .r i{background:linear-gradient(0deg,#a9c7b7 62%,#b42318 62%)}
.cr-ana .ar-l.hoy{background:#eef5f1}.cr-ana .ar-l>div i{background:#12684a}
.cr-ana .fx-emp strong,.cr-ana .fx-marc b{color:#14241c}
.cr-ana .fx-marc div{background:#f3f6f4;border-color:#e1e8e4;color:#5c6c63}
.cr-ana .fx-tb td.g{color:#12684a}
.cr-ana .fx-rot{background:#f2f5f3;color:#5c6c63}
.cr-ana .bx-n .bx-pos{background:#eef3f0;color:#34443b}
@media(max-width:640px){:is(.cr-ana,.pxr-tab) .pr-t{padding:12px 13px}
  :is(.cr-ana,.pxr-tab) .pr-t.pr-cv>.pr-amb{flex-basis:calc(100% + 26px);margin:-12px -13px 10px;padding:8px 13px}}
"""


_MAPAS: dict = {}   # último resultado de _hacer_mapas, para todas las sesiones


def _hacer_mapas(cargadas):
    """Los equipos de «Líneas», para que «Abrir en Líneas» cargue exactamente a esos dos: {(liga, nombre): id} y, para copas y torneos
    internacionales, {id de ESPN: id}."""
    import football as fb   # aquí dentro: football importa este módulo
    primera = next(iter(fb.LIGAS))
    todos, _ = fl._catalogo(fb.universos(primera, None), primera)
    espn = {}
    for e in todos:
        if e.get("espn_id") and not e.get("_nacional"):
            espn.setdefault(str(e["espn_id"]), e["id"])
    _MAPAS.update(ids={(e["_u"], e["nombre"]): e["id"] for e in todos}, espn=espn, hora=time.time(),
                  ligas=_MAPAS.get("ligas", set()) | set(cargadas))
    return True


def _mapas(cargadas):
    """(ids por nombre, ids por ESPN, ¿se están rehaciendo?). Se rehacen por detrás cuando llega una liga nueva o cada 15 min."""
    faltan = []
    if not set(cargadas) <= _MAPAS.get("ligas", set()) or time.time() - _MAPAS.get("hora", 0) > 900:
        faltan = _lo_que_este({"mapas": partial(_hacer_mapas, cargadas)}, .3)[1]
    return _MAPAS.get("ids", {}), _MAPAS.get("espn", {}), bool(faltan)


def _actuales(t):
    """Nombres de los equipos de la temporada en curso, en orden."""
    equipos = set(t.loc[t.Temporada == t.loc[t.Date.idxmax(), "Temporada"], "Equipo"])
    return tuple(sorted(equipos if len(equipos) >= 4 else t.Equipo.unique()))


def _tabla_copa(ligas, espn):
    """(tabla combinada, nombres de los equipos actuales, {equipo: liga}) de las ligas del país de una copa; None si no hay datos."""
    partes, nombres, de_liga = [], set(), {}
    for nombre_liga in COPA_LIGAS.get(espn, []):
        lg = ligas.get(nombre_liga)
        if lg is None:
            continue
        t = lg.t
        ultima = t.loc[t.Date.idxmax(), "Temporada"]
        actuales = set(t.loc[t.Temporada == ultima, "Equipo"])
        actuales = actuales if len(actuales) >= 4 else set(t.Equipo.unique())
        nombres |= actuales
        for eq in actuales:
            de_liga.setdefault(eq, nombre_liga)
        partes.append(t)
    if not partes:
        return None
    t = pd.concat(partes, ignore_index=True).sort_values(["Equipo", "Date"]).reset_index(drop=True)
    return t, tuple(sorted(nombres)), de_liga, partes[-1]


# Equipo de copa sin datos (Primera RFEF, Tercera, National League…): casi siempre es de una categoría más baja que las cargadas.
# Se le arma un historial «de referencia» con los partidos de los equipos más flojos de la liga más baja que sí hay, rebajado
# una categoría. Es una estimación: la fila lo avisa.
_ATAQUE_INF, _DEFENSA_INF = 0.80, 1.25   # goles (y remates) a favor ×0,80 y en contra ×1,25 por bajar una categoría
_N_FLOJOS = 4


def _historial_inferior(t_baja, nombre):
    """Filas de referencia (formato de la tabla por equipo) para un equipo sin datos, con su nombre. None si no se puede."""
    if t_baja is None or t_baja.empty:
        return None
    ultima = t_baja.loc[t_baja.Date.idxmax(), "Temporada"]
    d = t_baja[t_baja.Temporada == ultima]
    ppp = d.groupby("Equipo")["Puntos"].mean()
    if len(ppp) < _N_FLOJOS + 2:
        return None
    flojos = ppp.nsmallest(_N_FLOJOS).index
    ref = (t_baja[t_baja.Equipo.isin(flojos)].sort_values("Date").groupby("Equipo").tail(10)
           .sort_values("Date").tail(20).copy())
    if len(ref) < 5:
        return None
    for c in ("GF", "GF1T", "Tiros", "TP"):
        if c in ref:
            ref[c] = ref[c] * _ATAQUE_INF
    for c in ("GC", "GC1T", "TirosRival", "TPRival"):
        if c in ref:
            ref[c] = ref[c] * _DEFENSA_INF
    ref["Total"], ref["Margen"] = ref.GF + ref.GC, ref.GF - ref.GC
    ref["Equipo"] = nombre
    ref["Rival"] = "(estimado)"   # esos partidos los jugaron otros clubes: con el rival real saldrían como «cara a cara» de este equipo
    return ref


@st.cache_data(ttl=900, show_spinner=False, max_entries=150)
def _sim_cache(_t, nom_l, nom_v, clave, cuotas=None, linea_total=None):
    """Resumen de la simulación de un partido: el modelo de goles ajustado con las cuotas, igual que en el análisis completo (que
    además descuenta las bajas y se abre aparte). Sin cuotas, solo el modelo."""
    base = _pronostico_base(_t, nom_l, nom_v)
    if not base:
        return None
    pr = fa.anclar(_completar(base), {"cuotas": cuotas, "linea_total": linea_total})
    m = pr["m"]
    n = len(m)
    top = sorted(((m[i][j], i, j) for i in range(n) for j in range(n)), reverse=True)[:3]
    return {"p_l": pr["p_l"], "p_x": pr["p_x"], "p_v": pr["p_v"], "ll": pr["ll"], "lv": pr["lv"], "total": pr["total"],
            "lam_l": pr["lam_l"], "lam_v": pr["lam_v"],     # sin las cuotas: con esto se rehace la simulación en «Líneas guardadas»
            "btts": pr["btts"], "o25": sum(m[i][j] for i in range(n) for j in range(n) if i + j >= 3), "top": top}


def _escudo(e):
    """Escudo del equipo; si no hay (o la URL no es segura) un círculo con sus siglas."""
    url = _logo_ok(e.get("logo"))
    if url:
        return f'<img src="{_e(url)}" alt="">'
    return f'<span class="pxr-ph">{_e((e.get("abbr") or "?")[:3])}</span>'


def _aciertos(p, sim):
    """[(lo que decía el modelo, si se dio)] de un partido terminado: ganador, 2.5 goles y ambos anotan."""
    marcador = (p.get("fin") or {}).get("p90")
    if not sim or not marcador:
        return []
    a, b = marcador
    lado, gano = max((("p_l", a > b), ("p_x", a == b), ("p_v", a < b)), key=lambda x: sim[x[0]])
    quien = {"p_l": f"Gana {p['local']['nombre']}", "p_x": "Empate", "p_v": f"Gana {p['visita']['nombre']}"}[lado]
    mas, ambos = sim["o25"] >= .5, sim["btts"] >= .5
    return [(quien, gano), (f"{'Más' if mas else 'Menos'} de 2.5 goles", (a + b > 2.5) == mas),
            ("Ambos anotan" if ambos else "No anotan los dos", (a > 0 and b > 0) == ambos)]


def _marca(ok, texto, clase=""):
    """Un resultado con ✓ o ✗ delante; sin marca si no era una apuesta (`ok` None)."""
    return f'<span class="{clase}{"" if ok is None else " si" if ok else " no"}">{"" if ok is None else "✓ " if ok else "✗ "}{_e(texto)}</span>'


def _fila_cartelera(p, hora, liga_n, espn, sim, abierto=False, cargando=False, racha=None):
    """Un partido: los dos equipos enfrentados con la hora (o el marcador) al medio, las probabilidades debajo y tres datos clave al lado."""
    L, V = p["local"], p["visita"]
    iso = _PAIS_ISO.get(str(espn or "").split(".")[0])
    liga = (f'<img src="https://flagcdn.com/w40/{iso}.png" alt="">{_e(_nombre_corto(liga_n))}' if iso else _e(liga_n))
    centro = f"<strong>{_e(hora)}</strong>"
    if p.get("estado") == "in":
        minuto = p.get("reloj") or p.get("detalle") or "En vivo"
        if p.get("detalle", "").upper() in ("HT", "HALFTIME", "MEDIO TIEMPO"):
            minuto = "Entretiempo"
        gl, gv = p.get("gl"), p.get("gv")
        marcador = _e(hora) if gl is None or gv is None else f"{int(gl)} – {int(gv)}"
        centro = f'<small class="vivo"><i></i>{_e(minuto)}</small><strong>{marcador}</strong>'
    fin = p.get("fin") or {}      # partidos guardados que ya terminaron
    if fin:
        rotulo = fin.get("nota") or ("Final con prórroga" if fin.get("prorroga") else "Final")
        centro = f"<small>{rotulo}</small><strong>{fin['gl']} – {fin['gv']}</strong>" if "gl" in fin else f"<small>{rotulo}</small>{centro}"

    def eq(e, lado=""):
        larga = max(map(len, str(e["nombre"]).split()), default=0) > 13      # «Mönchengladbach» va más chico para no partirse
        return f'<div class="pxr-eq{lado}">{_escudo(e)}<b{" class=largo" if larga else ""}>{_e(e["nombre"])}</b></div>'
    eqs = f'<div class="pxr-eqs">{eq(L)}<div class="pxr-c">{centro}</div><div class="pxr-liga">{liga}{_punto_racha(racha)}</div>{eq(V, " v")}</div>'
    clase = "pxr on" if abierto else "pxr"
    if not sim:
        motivo = ("Descargando el historial de esta liga. La simulación aparece sola en unos segundos." if cargando
                  else "Solo calendario: no hay historial suficiente para simular este partido.")
        return f'<div class="{clase}">{eqs}<div class="pxr-sin">{motivo}</div></div>'
    pl, px, pv = round(100 * sim["p_l"]), round(100 * sim["p_x"]), round(100 * sim["p_v"])
    pv = 100 - pl - px if pl + px + pv != 100 else pv
    fl_, fv_ = (' class="f"' if pl > pv else ""), (' class="f"' if pv > pl else "")      # el favorito, en verde
    barra = (f'<div class="pxr-bar"><i{fl_} style="flex:{pl}"></i><i class="x" style="flex:{px}"></i><i{fv_} style="flex:{pv}"></i></div>'
             f'<div class="pxr-pct"><b{fl_}>{pl}%</b><span>Empate {px}%</span><b{fv_}>{pv}%</b></div>')

    def d(rot, val, alto=False):
        return f'<div><b{" class=hi" if alto else ""}>{val}</b><small>{rot}</small></div>'
    o25, btts = round(100 * sim["o25"]), round(100 * sim["btts"])
    datos = (d("Goles esperados", f"{sim['ll']:.1f} – {sim['lv']:.1f}") + d("Más de 2.5", f"{o25}%", o25 >= 60)
             + d("Ambos anotan", f"{btts}%", btts >= 60))
    est = [p[lado]["nombre"] for lado in ("local", "visita") if p[lado].get("estimado")]
    if est:
        datos += ('<small class="pxr-nota" title="Sin historial propio: se estima como equipo de categoría inferior (los más flojos de la liga más baja '
                  f'cargada, rebajados una categoría). Tómalo como orientación.">Datos estimados de {_e(" y ".join(est))}</small>')
    marcas = "".join(_marca(ok, txt) for txt, ok in _aciertos(p, sim))
    return (f'<div class="{clase}"><div>{eqs}{barra}</div><div class="pxr-st">{datos}</div>'
            + (f'<div class="pxr-fin">{marcas}</div>' if marcas else "") + "</div>")


# Buscador de equipos del menú: componente propio sin iframe (st.components.v2), así la lista flota sobre la página con los escudos.
# Los nombres y escudos vienen de ESPN: el JS los pone siempre como texto o como src de una imagen, nunca como HTML.
_BQ_HTML = """<div class="fbq">
  <div class="fbq-caja">
    <span class="fbq-icono" aria-hidden="true"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/></svg></span>
    <input class="fbq-entrada" type="text" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-label="Buscar equipo"
           autocomplete="off" autocapitalize="off" spellcheck="false" enterkeyhint="search">
    <span class="fbq-meta" hidden></span>
    <button class="fbq-quitar" type="button" aria-label="Quitar equipo" title="Quitar equipo" hidden><svg viewBox="0 0 24 24"><path d="M7 7l10 10M17 7 7 17"/></svg></button>
  </div>
  <div class="fbq-panel" hidden><ul class="fbq-lista" role="listbox" aria-label="Equipos"></ul></div>
</div>"""

# Botón «★ Favoritos» de la fila de los días: los equipos guardados, cada uno con su partido del día y una ✕ para quitarlo.
_BF_HTML = """<div class="fbf">
  <button class="fbf-boton" type="button" aria-haspopup="true" aria-expanded="false">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.8l2.8 5.7 6.3.9-4.55 4.43 1.07 6.27L12 17.13 6.38 20.1l1.07-6.27L2.9 9.4l6.3-.9z"/></svg>
    <span>Favoritos</span><span class="fbf-n"></span>
  </button>
  <div class="fbf-panel" role="dialog" aria-label="Tus favoritos" hidden>
    <div class="fbf-cab"><span>Tus favoritos</span><span class="fbf-total"></span></div>
    <ul class="fbf-lista"></ul>
    <div class="fbf-vacio" hidden><b>Todavía no tienes favoritos</b>Busca un equipo y toca «Añadir a favoritos»: aparecerá aquí.</div>
  </div>
</div>"""

# Recuadros de picks con fondo propio, como piezas editoriales: el azul noche de la cabecera «Próximos partidos» (_CSS_MENU) y de «Lo más
# seguro», texto claro, cifras en blanco, la cuota en oro y las barras en verde / ámbar / rojo. Va después de _CSS_SOBRIO y le gana con sus mismos selectores.
_CSS_TARJETAS = """
:is(.cr-ana,.pxr-tab) .pr-t{--k-bg:radial-gradient(130% 80% at 100% 0%,rgba(139,92,246,.24) 0%,rgba(139,92,246,0) 58%),
    radial-gradient(120% 70% at 0% 0%,rgba(99,102,241,.30) 0%,rgba(99,102,241,0) 60%),linear-gradient(160deg,#0f172a 0%,#1e1b4b 55%,#2b1d66 100%);
  --k-t:#eef1ff;--k-s:#b3bbea;--k-m:rgba(226,232,240,.64);--k-l:rgba(165,180,252,.16);--k-f:rgba(255,255,255,.05);--k-oro:#ecca7c;--k-ok:#4ade80;
  --k-med:#fbbf24;--k-no:#f87171;--k-sombra:inset 0 1px 0 rgba(255,255,255,.07),0 18px 34px -22px rgba(30,27,75,.75);
  border:1px solid rgba(165,180,252,.24);border-radius:14px;background:var(--k-bg);box-shadow:var(--k-sombra);color:var(--k-t)}
/* los «sin pick» (sin .med): _CSS_SOBRIO les pone un fondo casi blanco con un selector más fuerte; sin repetir aquí el fondo, el texto claro
   quedaba sobre blanco y el recuadro se veía vacío */
:is(.cr-ana,.pxr-tab) .pr-t:not(.med){--k-bg:linear-gradient(160deg,#1b1f3b 0%,#181a33 55%,#14162b 100%);background:var(--k-bg)}
:is(.cr-ana,.pxr-tab) .pr-t>small{letter-spacing:.1em;color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-t>b{font-family:'Plus Jakarta Sans','Inter',sans-serif;font-weight:700;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t:not(.med)>b{color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-ver{border-color:rgba(238,241,255,.24);background:transparent;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-ver:hover{border-color:#818cf8;background:linear-gradient(135deg,#4f46e5 0%,#7c3aed 100%);color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-ver:focus-visible{outline-color:var(--k-oro)}
/* franja de arriba (de quién es la línea): más oscura; los escudos, en un círculo blanco para que se vean sobre el azul */
:is(.cr-ana,.pxr-tab) .pr-t.pr-cv>.pr-amb{border-bottom-color:var(--k-l);background:rgba(0,0,0,.16);color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-amb strong{color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-amb i{color:var(--k-t)}
:is(.cr-ana,.pxr-tab) .pr-t.pr-cv>.pr-amb.eq{border-color:rgba(129,140,248,.3);background:rgba(99,102,241,.18);color:#e0e7ff}
:is(.cr-ana,.pxr-tab) .pr-amb.eq strong,:is(.cr-ana,.pxr-tab) .pr-amb.eq i{color:#e0e7ff}
:is(.cr-ana,.pxr-tab) .pr-amb img.pr-esc{box-sizing:border-box !important;width:19px !important;height:19px !important;max-width:19px !important;
  max-height:19px !important;padding:2px !important;border-radius:50% !important;background:#fff}
/* probabilidad, confianza y barra */
:is(.cr-ana,.pxr-tab) .pr-t em{color:var(--k-m)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hp strong{font-family:'Plus Jakarta Sans','Inter',sans-serif;font-weight:700;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hp .pr-hp-t{color:var(--k-m)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc{color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc::before{background:rgba(238,241,255,.4)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc.alta::before{background:var(--k-ok);box-shadow:0 0 0 3px rgba(74,222,128,.18)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc.media::before{background:var(--k-med);box-shadow:0 0 0 3px rgba(251,191,36,.18)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hc.baja::before{background:var(--k-no);box-shadow:0 0 0 3px rgba(248,113,113,.18)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hbar{background:rgba(238,241,255,.12)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hbar i{background:linear-gradient(90deg,#6366f1,#a78bfa)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hx{color:rgba(238,241,255,.88)}
/* cifras: celdas de cristal; la cuota, en oro */
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf,:is(.cr-ana,.pxr-tab) .pr-t:not(.med) em .pr-hfs:not(.sin)>.pr-hf:not(:last-child){background:var(--k-f);box-shadow:inset 0 0 0 1px rgba(238,241,255,.08)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf>i{color:var(--k-m)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf>span{font-family:'Plus Jakarta Sans','Inter',sans-serif;font-weight:700;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf:last-child{background:rgba(236,202,124,.12);box-shadow:inset 0 0 0 1px rgba(236,202,124,.3)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf:last-child>span{color:var(--k-oro)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hfs:not(.sin)>.pr-hf:last-child>i{color:rgba(236,202,124,.78)}
/* historial: rótulo y barras en menta / oro / coral sobre una pista clara */
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hh{color:rgba(238,241,255,.5)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hh::after{background:var(--k-l)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf i{color:rgba(238,241,255,.76)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf span{color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hr{--c:var(--k-ok)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hr.mid{--c:var(--k-med)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hr.lo{--c:var(--k-no)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hr::before{background:linear-gradient(90deg,var(--c) var(--r),rgba(238,241,255,.13) var(--r))}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary::after{border-color:rgba(238,241,255,.5)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary:hover i,:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx[open]>summary i{color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary:hover::after{border-color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary:focus-visible{outline-color:var(--k-oro)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd{background:rgba(0,0,0,.2)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs>span{color:var(--k-no)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs.ok>span{color:var(--k-ok)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs i span{color:var(--k-m)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs i .pr-vs{color:rgba(238,241,255,.45)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hf.pr-hs i .pr-rv{color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hesc{border-radius:50%;background:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hesc img{transform:scale(.78)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hn{background:var(--k-f);color:rgba(238,241,255,.86)}
:is(.cr-ana,.pxr-tab) .fx-por{color:var(--k-m)}
/* historial desplegable («En partidos de…»): no se selecciona al tocar rápido. Cada partido en columnas (escudo · sede · rival · fecha ·
   ícono y resultado) que comparten el ancho en toda la lista (subgrid): todo queda alineado. En una lista angosta, solo ícono y cifra */
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx{-webkit-user-select:none;user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx>summary{cursor:pointer}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx .pr-hdd{display:flex;flex-direction:column;margin:4px 0 8px;padding:2px 0;border-radius:10px;container-type:inline-size;
  background:rgba(0,0,0,.22);box-shadow:inset 0 0 0 1px rgba(238,241,255,.06);overflow:hidden}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs{display:flex;align-items:center;justify-content:space-between;gap:7px;min-height:30px;padding:4px 10px;
  line-height:1.2;font-size:.68rem;transition:background .15s}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs+.pr-hf.pr-hs{border-top:1px solid rgba(238,241,255,.06)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs:hover{background:rgba(238,241,255,.045)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs>i{display:grid;grid-template-columns:18px auto minmax(0,1fr) auto;align-items:center;column-gap:7px;
  flex:1 1 auto;min-width:0;white-space:nowrap}
@supports (grid-template-columns:subgrid){
  :is(.cr-ana,.pxr-tab) .pr-t em .pr-hdx .pr-hdd{display:grid;grid-template-columns:auto auto minmax(0,1fr) auto auto;column-gap:7px}
  :is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs{display:grid;grid-column:1/-1;grid-template-columns:subgrid}
  :is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs>i{display:contents}}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs i .pr-hesc{grid-column:1;position:relative;display:block;width:18px;height:18px;border-radius:50%;
  background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.35);overflow:hidden}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs i .pr-hesc img{position:absolute;left:0;top:0;width:18px !important;height:18px !important;min-width:0 !important;
  max-width:none !important;max-height:none !important;margin:0 !important;padding:0 !important;border-radius:0 !important;object-fit:contain;
  transform:scale(.76)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs i .pr-hesc.vacio{background:rgba(238,241,255,.1);box-shadow:inset 0 0 0 1px rgba(238,241,255,.16)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs i .pr-vs{grid-column:2;display:flex;align-items:center;justify-content:center;min-width:20px;height:15px;
  padding:0 3px;box-sizing:border-box;border-radius:4px;font-size:.54rem;font-weight:700;letter-spacing:.04em;text-transform:uppercase;
  color:rgba(238,241,255,.62);background:rgba(238,241,255,.08)}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs i .pr-rv{grid-column:3;min-width:0;overflow:hidden;text-overflow:ellipsis;font-weight:600;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs i .pr-fd{grid-column:4;margin:0;font-size:.62rem;font-weight:500;color:rgba(238,241,255,.5);
  font-variant-numeric:tabular-nums}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs>span{grid-column:5;display:inline-flex;align-items:center;justify-content:flex-end;gap:5px;flex:none;
  max-width:none;font-variant-numeric:tabular-nums;white-space:nowrap}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs>span b{font-weight:700;color:inherit}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs>span small{font-size:inherit;font-weight:600;letter-spacing:0;text-transform:none;color:inherit;opacity:.85}
:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs>span .pr-ico{flex:none;width:13px;height:13px;filter:drop-shadow(0 1px 1px rgba(0,0,0,.35))}
@container (max-width:340px){:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs>span small{display:none}}
@media(max-width:640px){:is(.cr-ana,.pxr-tab) .pr-t em .pr-hdd .pr-hf.pr-hs{padding:4px 8px}}
/* partido ya jugado o en vivo: el mismo fondo, con la raya de color a la izquierda */
:is(.cr-ana,.pxr-tab) .pr-t:is(:has(>.pr-fin),:has(>.pr-vivo)){background:var(--k-bg)}
/* con el fondo aquí también: en vivo, con la línea ya decidida, _CSS_SOBRIO (:has(>.pr-vivo.si/.no)) le ganaba con un fondo claro */
:is(.cr-ana,.pxr-tab) .pr-t:is(:has(>.pr-fin.si),:has(>.pr-vivo.si)){border-color:rgba(74,222,128,.5);background:var(--k-bg);box-shadow:inset 3px 0 0 var(--k-ok),var(--k-sombra)}
:is(.cr-ana,.pxr-tab) .pr-t:is(:has(>.pr-fin.no),:has(>.pr-vivo.no)){border-color:rgba(248,113,113,.5);background:var(--k-bg);box-shadow:inset 3px 0 0 var(--k-no),var(--k-sombra)}
/* línea en racha: también con el fondo azul aquí. Si no, la regla clara de _CSS_CARTELERA (.pr-t:has(>.pr-fin.rac.lig), más específica
   que la del fondo de arriba) dejaba casi blancos los recuadros con racha en la liga */
:is(.cr-ana,.pxr-tab) .pr-t:has(>.pr-fin.rac){border-color:rgba(236,202,124,.45);background:var(--k-bg);box-shadow:inset 3px 0 0 var(--k-oro),var(--k-sombra)}
:is(.cr-ana,.pxr-tab) .pr-t:has(>.pr-fin.rac.lig){border-color:rgba(95,220,202,.45);background:var(--k-bg);box-shadow:inset 3px 0 0 #5fdcca,var(--k-sombra)}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-fin,:is(.cr-ana,.pxr-tab) .pr-t em .pr-fin{color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-fin.si,:is(.cr-ana,.pxr-tab) .pr-t em .pr-fin.si{color:var(--k-ok)}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-fin.no,:is(.cr-ana,.pxr-tab) .pr-t em .pr-fin.no{color:var(--k-no)}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-fin.rac{color:var(--k-oro)}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-fin.rac.lig{color:#5fdcca}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-fin.rac2{color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-t>.pr-vivo{border-color:var(--k-l);background:rgba(0,0,0,.2)}
:is(.cr-ana,.pxr-tab) .pr-t .pr-vivo .pr-vm{color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-t .pr-vivo .pr-vp{color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t .pr-vivo:is(.si,.sube) .pr-vp{color:var(--k-ok)}
:is(.cr-ana,.pxr-tab) .pr-t .pr-vivo:is(.no,.baja) .pr-vp{color:var(--k-no)}
/* mejores picks de jugadores: tarjetas de cristal sobre el azul */
:is(.cr-ana,.pxr-tab) .pr-t.fx-jug em .mj-f{border-color:rgba(238,241,255,.08);background:var(--k-f)}
:is(.cr-ana,.pxr-tab) .pr-t.fx-jug em .mj-f:hover{border-color:rgba(238,241,255,.18);background:rgba(238,241,255,.1)}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-fc{background:rgba(238,241,255,.1);box-shadow:0 0 0 1px rgba(238,241,255,.16);color:var(--k-s)}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-n{color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-s{color:rgba(238,241,255,.88)}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-x,:is(.cr-ana,.pxr-tab) .pr-t em .mj-ab,:is(.cr-ana,.pxr-tab) .pr-t em .mj-v{color:var(--k-m)}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-ls{border-radius:50%;background:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-ls img{transform:scale(.78)}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p{font-family:'Plus Jakarta Sans','Inter',sans-serif;font-weight:700;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p.alto{color:var(--k-ok)}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p[style]{--c:var(--k-med)}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p.alto[style]{--c:var(--k-ok)}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-p[style]::after{background:linear-gradient(90deg,var(--c) var(--r),rgba(238,241,255,.14) var(--r))}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-ver{border-color:rgba(238,241,255,.24);background:transparent;color:#fff}
:is(.cr-ana,.pxr-tab) .pr-t em .mj-ver:hover{border-color:#818cf8;background:linear-gradient(135deg,#4f46e5 0%,#7c3aed 100%);color:#fff}
"""


# Cada partido de «Próximos» (tarjeta cerrada y análisis abierto) en el azul noche de la cabecera «Próximos partidos» (_CSS_MENU) y de
# «Lo más seguro»: luces índigo y violeta, texto claro y un solo acento (índigo → violeta). Va después de _CSS_TARJETAS y le gana con el
# prefijo de la tarjeta (§). Solo aquí: los partidos guardados del historial (football_registro) siguen con sus colores.
_CSS_AZUL = """
/* la tarjeta: el fondo de la cabecera; la abierta lleva además la franja de color arriba */
§{--t:#eef1ff;--s:#b3bbea;--l:rgba(165,180,252,.16);--v:#a5b4fc;--az-l:rgba(165,180,252,.16);--az-m:rgba(226,232,240,.66);--az-f:rgba(238,241,255,.05);
  --az-f2:rgba(238,241,255,.1);--az-oro:#ecca7c;--az-ok:#86efac;--az-no:#fca5a5;--az-med:#fde68a;
  --az-fondo:radial-gradient(560px 260px at 0% 0%,rgba(99,102,241,.26),transparent 65%),radial-gradient(560px 300px at 100% 100%,rgba(139,92,246,.18),transparent 65%),
    linear-gradient(160deg,#0f172a 0%,#1e1b4b 58%,#2b1d66 100%);
  color:var(--t);border-color:rgba(165,180,252,.2);background:var(--az-fondo);box-shadow:inset 0 1px 0 rgba(255,255,255,.06),0 16px 32px -26px rgba(30,27,75,.75)}
§:hover{border-color:rgba(165,180,252,.42);box-shadow:inset 0 1px 0 rgba(255,255,255,.08),0 20px 38px -24px rgba(79,70,229,.55)}
§:has(.pxr.on){border-color:rgba(129,140,248,.55);background:linear-gradient(90deg,#6366f1 0%,#8b5cf6 55%,#38bdf8 100%) top/100% 3px no-repeat,var(--az-fondo);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.08),0 24px 44px -30px rgba(79,70,229,.6)}
/* cabecera del partido: escudos en un círculo blanco (los oscuros no se ven sobre el azul) y la barra en el degradado */
§ .pxr-eq img{box-sizing:content-box;padding:4px;border-radius:50%;background:#fff;box-shadow:0 3px 10px -3px rgba(0,0,0,.5)}
§ .pxr-ph{background:var(--az-f2);color:var(--s)}
§ .pxr-bar i{background:rgba(165,180,252,.3)}
§ .pxr-bar .x{background:rgba(238,241,255,.13)}
§ .pxr-bar .f{background:linear-gradient(90deg,#6366f1,#a78bfa)}
§ .pxr-c .vivo{color:var(--az-no)}
§ .pxr-c .vivo i{background:#ef4444}
§ .pxr-fin .si{color:var(--az-ok)}
§ .pxr-fin .no{color:var(--az-no)}
/* cualquier otro botón secundario de la tarjeta («Box en vivo», «Cerrar simulación»…): con borde, sobre el azul (los de abajo le ganan) */
§ :is(button[kind="secondary"],button[data-testid="stBaseButton-secondary"]){background:transparent !important;border-color:rgba(238,241,255,.28) !important;color:#eef1ff !important;box-shadow:none !important}
§ :is(button[kind="secondary"],button[data-testid="stBaseButton-secondary"]):hover:not(:disabled){background:rgba(238,241,255,.08) !important;border-color:rgba(238,241,255,.45) !important;color:#fff !important}
/* botones: «Ver análisis» en índigo suave y, al pasar por la tarjeta, en el degradado; «Cerrar análisis» con borde; «Simular partido» en el degradado */
§ [class*="st-key-fut_px_ab_"] button{background:rgba(129,140,248,.16) !important;border-color:rgba(165,180,252,.32) !important;color:#e0e7ff !important}
§:hover [class*="st-key-fut_px_ab_"] button:not(:disabled){background:linear-gradient(135deg,#6366f1,#8b5cf6) !important;border-color:transparent !important;
  color:#fff !important;box-shadow:0 8px 18px -8px rgba(99,102,241,.75) !important}
§:has(.pxr.on) [class*="st-key-fut_px_ab_"] button{background:transparent !important;border-color:rgba(238,241,255,.28) !important;color:#eef1ff !important;
  box-shadow:none !important}
§:has(.pxr.on) [class*="st-key-fut_px_ab_"] button:hover{background:rgba(238,241,255,.08) !important;border-color:rgba(238,241,255,.45) !important}
§ [class*="st-key-fut_px_lin_"] button{border-color:transparent !important;background:transparent !important;color:var(--s) !important}
§ [class*="st-key-fut_px_lin_"] button:hover:not(:disabled){background:rgba(238,241,255,.08) !important;color:#fff !important}
§ [class*="st-key-fut_px_sim_"] button{background:linear-gradient(135deg,#6366f1,#8b5cf6) !important;border-color:transparent !important;color:#fff !important;
  box-shadow:0 8px 18px -8px rgba(99,102,241,.75) !important}
§ [class*="st-key-fut_px_sim_"] button:hover{filter:brightness(1.1)}
§ [class*="st-key-fut_px_sim_"] :is(button[kind="secondary"],button[data-testid="stBaseButton-secondary"]){background:transparent !important;
  border-color:rgba(238,241,255,.28) !important;color:#eef1ff !important;box-shadow:none !important}
§ [class*="st-key-fut_px_bot_"] button:focus-visible{outline:2px solid #a5b4fc !important}
§ [class*="st-key-fut_px_bot_"] button:disabled{opacity:.4}
§ [data-testid="stCaptionContainer"],§ [data-testid="stCaptionContainer"] *{color:var(--az-m) !important}
/* análisis abierto: cuotas, pronóstico y el selector «Cuota ~1.45 | Cuota ~2» */
§ .cr-ana,§ .pxr-tab{border-top-color:var(--l)}
§ .cr-cuotas em,§ .cr-cu small{color:var(--s)}
§ .cr-cu b{color:#fff}
§ .cr-cu.fav b{color:var(--az-oro)}
§ .cr-ana .pr-eq b{color:var(--s)}
§ .cr-ana .pr-pts{color:rgba(238,241,255,.56)}
§ .cr-ana .pr-eq.gana :is(.pr-sg b,.pr-pts){color:var(--v) !important}
§ .cr-ana .pr-mid{color:var(--az-m)}
§ .cr-ana .pr-mid strong{color:#fff}
§ .fx-por{color:var(--az-m)}
§ .cr-ana .fx-c2>summary{background:rgba(0,0,0,.26);box-shadow:inset 0 0 0 1px var(--az-l)}
§ .cr-ana .fx-c2>summary span{color:var(--s)}
§ .cr-ana .fx-c2:not([open])>summary .a,§ .cr-ana .fx-c2[open]>summary .b{background:linear-gradient(135deg,#6366f1,#8b5cf6);color:#fff;
  box-shadow:0 4px 12px -4px rgba(99,102,241,.7)}
§ .cr-ana .fx-c2:not([open])>summary:hover .b,§ .cr-ana .fx-c2[open]>summary:hover .a{background:transparent;color:#fff}
§ .cr-ana .fx-c2>summary:focus-visible{outline-color:#a5b4fc}
§ .cr-ana :is(.fx-c2-n,.fx-c2-v){color:var(--az-m)}
/* secciones plegables (contexto, árbitro, rachas…): cristal sobre el azul; la abierta, con una raya índigo a la izquierda del título */
§ .cr-ana .plg{border-color:var(--az-l);background:var(--az-f);box-shadow:none}
§ .cr-ana .plg>summary{background:transparent;color:var(--t)}
§ .cr-ana .plg>summary:hover{background:rgba(238,241,255,.06);color:#fff}
§ .cr-ana .plg>summary::after{border-color:#a5b4fc}
§ .cr-ana .plg[open]{border-color:rgba(129,140,248,.4);background:rgba(15,23,42,.38)}
§ .cr-ana .plg[open]>summary{border-bottom-color:var(--az-l);box-shadow:inset 3px 0 0 #818cf8;color:#fff}
§ .cr-ana .plg>:is(.cx-grid,.cx-grid.cfg){background:transparent}
§ .plg .cx-b{border-color:var(--az-l);background:var(--az-f);box-shadow:none;color:var(--s)}
§ .plg>.cx-b{background:transparent}
§ .plg .cx-b b{color:#fff}
§ .plg .cx-b em{color:var(--az-m)}
§ .plg .cx-h{border-bottom-color:var(--az-l);color:#c7d2fe}
§ .plg .cx-pill{border-color:rgba(238,241,255,.16);background:var(--az-f2);color:var(--t)}
§ .plg .cx-pill.mal{border-color:rgba(248,113,113,.38);background:rgba(248,113,113,.14);color:var(--az-no)}
§ .plg .cx-pill.bien{border-color:rgba(74,222,128,.36);background:rgba(74,222,128,.13);color:var(--az-ok)}
§ .plg .cx-pill.med{border-color:rgba(251,191,36,.36);background:rgba(251,191,36,.13);color:var(--az-med)}
§ .plg .h2-lg{box-sizing:border-box;padding:2px;border-radius:50%;background:#fff}
§ .plg .h2-lg.g{padding:3px}
§ .plg .h2-lg.h2-sin{padding:0;background:var(--az-f2);color:var(--s)}
§ .plg .pk-fc{border-color:rgba(238,241,255,.18);background:rgba(238,241,255,.12);color:var(--s)}
/* contexto del partido: local en índigo, visita en oro */
§ .plg .cx-b.cf{--l:#818cf8;--v:#ecca7c;--x:rgba(238,241,255,.2)}
§ .plg :is(.cf-2+.cf-2,.cf-n,.cf-pa,.ar-p,.cf-vr+.cf-vr,.cf-ls>span){border-top-color:var(--az-l)}
§ .plg :is(.cf-h span,.cf-s,.cf-n,.cf-hh small,.cf-pa small,.cf-du em,.cf-ma em,.ar-q small,.ar-l b small,.ar-p small){color:var(--az-m)}
§ .plg :is(.cf-dn,.cf-du b,.cf-ls>.h,.cf-hh>.m strong,.cf-vs,.cf-vr em,.cf-fo small,.ar-m,.ar-b span,.ar-l,.ar-d small){color:var(--s)}
§ .plg :is(.cf-n b,.cf-du span,.cf-pa>span:first-child,.cf-pq>em,.cf-ls>span,.ar-t,.ar-p){color:var(--t)}
§ .plg :is(.cf-eq b,.cf-dn b,.cf-du b.g,.cf-ls>.fin,.cf-ls>.h.fin,.cf-hh strong,.cf-ma b,.cf-ma em.g,.cf-vr strong,.cf-vs b,.cf-vs.m b,.ar-q strong,
  .ar-m>div:first-child,.ar-d b,.ar-p span+span,.ar-l b){color:#fff}
§ .plg :is(.cf-cal i,.cf-fo div,.ar-d div,.cf-vr em,.cf-me,.cf-vs>div,.ar-l>div){background:var(--az-f2)}
§ .plg .cf-ls>.fin{background:var(--az-f2)}
§ .plg .cf-ls>.h.fin{background:none}
§ .plg .cf-cal i.on{background:var(--c)}
§ .plg .cf-cal i.hoy{background:transparent;box-shadow:inset 0 0 0 1.5px #a5b4fc}
§ .plg .cf-fo div.g{background:rgba(74,222,128,.14)}
§ .plg .cf-fo div.g b{color:var(--az-ok)}
§ .plg .cf-fo div.p{background:rgba(248,113,113,.14)}
§ .plg .cf-fo div.p b{color:var(--az-no)}
§ .plg .cf-me i{background:#a5b4fc}
§ .plg .cf-vs>div i{background:#818cf8}
§ .plg .cf-vs.c>div i{background:rgba(238,241,255,.36)}
§ .plg .cf-vr em.mas{background:rgba(74,222,128,.14);color:var(--az-ok)}
§ .plg .cf-vr em.menos{background:rgba(248,113,113,.14);color:var(--az-no)}
/* árbitro */
§ .plg .ar-q img{box-shadow:0 0 0 1px rgba(238,241,255,.25)}
§ .plg .ar-b i{background:#818cf8}
§ .plg .ar-b .r i{background:linear-gradient(0deg,#818cf8 62%,#f87171 62%)}
§ .plg .ar-l.hoy{background:rgba(129,140,248,.16);color:#fff}
§ .plg .ar-l>div i{background:#a5b4fc}
/* rachas, jugadores en foco, bajas y emparejamientos */
§ .plg .rc-l .rc-c{border-color:var(--az-l);background:var(--az-f);color:var(--t)}
§ .plg .rc-l .rc-c b{color:#a5b4fc}
§ .plg .rc-l .rc-c i{color:var(--az-m)}
§ .plg :is(.fc-eq,.pf-eq,.em-cab span,.fc-t b,.fc-p,.bx-n b,.em-n b,.pf-n,.bx-s b,.bx-im b,.fx-jn,.bx-guia b){color:#fff}
§ .plg :is(.fc-t small,.fc-a,.em-n small,.em-s,.bx-n small,.bx-s small,.bx-im,.bx-det,.bx-ml,.bx-abl,.bx-ar,.bx-ab i,.pf-vs,.rc-n){color:var(--az-m)}
§ .plg :is(.pf-s,.bx-abs,.bx-ml .bx-pc,.bx-lg,.bx-guia){color:var(--s)}
§ .plg :is(.bx-t,.bx-ml b){color:var(--t)}
§ .plg .fc-h{border-bottom-color:var(--az-l) !important;color:var(--az-m)}
§ .plg :is(.fc-w,.bx-w,.bx-eq,.em-cab,.em-f,.pf-r,.pf-b,.pf-m){border-bottom-color:var(--az-l)}
§ .plg .fc-nota{border-top-color:var(--az-l)}
§ .plg .fc-sub .fc-j::before{border-color:rgba(238,241,255,.22)}
§ .plg :is(.fc-c.up,.bx-i.ok,.em-t.ok){background:rgba(74,222,128,.14);color:var(--az-ok)}
§ .plg :is(.fc-c.dn,.bx-i.mal,.em-t.mal){background:rgba(248,113,113,.14);color:var(--az-no)}
§ .plg :is(.fc-fuera,.pf-dn,.bx-det b.bx-p,.bx-guia .mal){color:var(--az-no)}
§ .plg :is(.pf-up,.bx-ab b,.bx-det b.bx-g,.bx-guia .ok){color:var(--az-ok)}
§ .plg .pf-sp i{background:rgba(165,180,252,.45)}
§ .plg .pf-sp i:last-child{background:#a5b4fc}
§ .plg .bx-t::after{background:var(--az-l)}
§ .plg :is(.bx-t span,.bx-n .bx-pos,.pf-pos){background:rgba(129,140,248,.2);color:#c7d2fe}
/* el box score de la simulación (football_simulador) usa también .bx-w / .bx-n / .bx-g con otro sentido (tabla blanca, marcador
   grande): una vez simulado, aquí se devuelven las filas de «Bajas y regresos» a su forma */
§ .plg .bx-w{overflow:visible;border:0;border-bottom:1px solid var(--az-l);border-radius:0;background:transparent}
§ .plg .bx-w:last-of-type{border-bottom:0}
§ .plg .bx-n{font-size:inherit;font-weight:inherit;line-height:inherit;text-align:left;white-space:normal}
§ .plg .bx-n small{margin-top:0;font-weight:400}
§ .plg b.bx-g{display:inline;padding:0;font-size:inherit;line-height:inherit}
§ .plg .bx-abs{background:rgba(0,0,0,.2)}
§ .plg .bx-ab>span[style]{border-color:rgba(238,241,255,.18) !important;background:rgba(238,241,255,.12) !important;color:var(--s) !important}
§ .plg .bx-mt{background:var(--az-f2)}
§ .plg :is(.bx-lg,.bx-guia){border-color:var(--az-l);background:var(--az-f)}
§ .plg .em-vs{border-color:rgba(165,180,252,.35);background:rgba(129,140,248,.18);box-shadow:none;color:#c7d2fe}
§ .plg .em-h{background:rgba(251,191,36,.14);color:var(--az-med)}
/* marcadores más probables */
§ .plg .fx-marc div{border-color:var(--az-l);background:var(--az-f);color:var(--s)}
§ .plg .fx-marc b{color:#fff}
§ .plg .fx-tb :is(tr,th,td){border-color:var(--az-l)}
§ .plg .fx-tb th{color:var(--az-m)}
§ .plg .fx-tb td{color:var(--t)}
§ .plg .fx-tb td.g{color:var(--az-ok)}
§ .plg .fx-rot{background:rgba(251,191,36,.14);color:var(--az-med)}
§ .plg .fx-emp{color:var(--az-m)}
§ .plg .fx-emp strong{color:#c7d2fe}
/* box en vivo (box_vivo) dentro de la tarjeta: el mismo azul; tabla opaca porque la columna del jugador queda fija al deslizar */
§ .bxv{--ac:#a5b4fc;--tx:#eef1ff;--su:rgba(226,232,240,.66);--li:rgba(165,180,252,.16);background:var(--az-f);box-shadow:none}
§ .bxv.futbol,§ .bxv-st,§ .bxv-st.futbol{--ac:#a5b4fc}
§ .bxv-eq img{box-sizing:content-box;padding:5px;border-radius:50%;background:#fff}
§ .bxv-st .cab img{box-sizing:content-box;padding:2px;border-radius:50%;background:#fff}
§ .bxv-reloj.vivo{color:var(--az-ok)}
§ .bxv-reloj.vivo i,§ .bxv-j .cc{background:#4ade80}
§ .bxv-pts span.pierde,§ .bxv-pts .sep{color:rgba(238,241,255,.45)}
§ :is(.bxv-tab,.bxv-st){border-color:var(--az-l);background:#17163a;color:var(--t)}
§ .bxv-j{color:var(--t)}
§ .bxv-tab .bxv-j th{border-bottom-color:var(--az-l) !important;background:#17163a;color:var(--az-m)}
§ .bxv-tab .bxv-j td{border-bottom-color:rgba(165,180,252,.1) !important}
§ .bxv-j :is(th.n,td.n){background:#17163a}
§ .bxv-j :is(.dor,.pos),§ .bxv-pie,§ .bxv-st .cab,§ .bxv-st .f span{color:var(--az-m)}
§ .bxv-j td.c0{color:rgba(238,241,255,.42)}
§ .bxv-j tr.grupo td{background:#211f4d;color:var(--s)}
§ .bxv-tab .bxv-j tr.tot td,§ .bxv-j tr.tot td.n{background:#211f4d}
§ .bxv-j .mk{background:var(--az-f2);color:var(--s)}
§ .bxv-j .mk.gol{background:rgba(74,222,128,.14);color:var(--az-ok)}
§ .bxv-j .mk.ag{background:rgba(248,113,113,.14);color:var(--az-no)}
§ .bxv-j .mk.entra{color:var(--az-ok)}
§ .bxv-j .mk.sale{color:var(--az-no)}
§ .bxv-st .barra i{background:rgba(238,241,255,.18)}
§ .bxv-st .barra i.mejor{background:#a5b4fc}
/* selector del box (equipo / equipo / estadísticas): el elegido en el degradado */
§ [data-testid="stButtonGroup"] button{border-color:rgba(238,241,255,.22) !important;background:transparent !important;color:var(--s) !important}
§ [data-testid="stButtonGroup"] button:hover{background:rgba(238,241,255,.08) !important;color:#fff !important}
§ [data-testid="stButtonGroup"] button:is([aria-checked="true"],[kind="segmented_controlActive"],[data-testid="stBaseButton-segmented_controlActive"]){
  border-color:transparent !important;background:linear-gradient(135deg,#6366f1,#8b5cf6) !important;color:#fff !important}
""".replace("§", '[class*="st-key-fut_px_fila_"]')

_BQ_CSS = """
.fbq{position:relative;scroll-margin-top:72px;font-size:1rem;line-height:1.3}
.fbq [hidden]{display:none !important}
.fbq .fbq-caja{display:flex;align-items:center;gap:10px;height:46px;padding:0 6px 0 12px;border-radius:12px;cursor:text;
  background:rgba(238,241,255,.08);border:1px solid rgba(238,241,255,.2);transition:background-color .15s,border-color .15s,box-shadow .15s}
.fbq .fbq-caja:hover{border-color:rgba(238,241,255,.38)}
.fbq.abierto .fbq-caja{background:#fff;border-color:#fff;box-shadow:0 0 0 3px rgba(238,241,255,.2)}
.fbq .fbq-icono{flex:none;display:grid;place-items:center;width:28px;height:28px;color:#b3bbea}
.fbq.abierto .fbq-icono{color:#5b6390}
.fbq .fbq-icono svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round}
.fbq .fbq-entrada{flex:1;min-width:0;height:100%;margin:0;padding:0;border:0;outline:0;background:transparent;box-shadow:none;
  font:inherit;font-size:.95rem;font-weight:500;color:#eef1ff;caret-color:#4f46e5;text-overflow:ellipsis}
.fbq .fbq-entrada:is(:focus,:focus-visible){outline:none !important}   /* el foco se ve en la caja entera, no en el texto (efectos.py pone un marco a todo) */
.fbq .fbq-caja:has(.fbq-entrada:focus-visible){border-color:#fff;box-shadow:0 0 0 3px rgba(238,241,255,.2)}
.fbq .fbq-entrada::placeholder{color:rgba(238,241,255,.66);opacity:1}
.fbq.con-equipo .fbq-entrada{font-weight:700;color:#fff}
.fbq.abierto .fbq-entrada{font-weight:500;color:#1e1b4b}
.fbq.abierto .fbq-entrada::placeholder{color:#8088b0}
.fbq .fbq-meta{flex:none;padding:3px 8px;border-radius:7px;background:rgba(238,241,255,.13);color:#eef1ff;font-size:.78rem;font-weight:700;
  font-variant-numeric:tabular-nums;white-space:nowrap}
.fbq .fbq-meta.no{background:none;color:#b3bbea;font-weight:600}
.fbq .fbq-quitar{flex:none;display:grid;place-items:center;width:30px;height:30px;min-height:0;margin:0;padding:0;border:0;border-radius:8px;
  background:transparent;box-shadow:none;color:#b3bbea;cursor:pointer}
.fbq .fbq-quitar:hover{background:rgba(238,241,255,.13);color:#fff}
.fbq .fbq-quitar:focus-visible{outline:2px solid #fff;outline-offset:1px}
.fbq .fbq-quitar svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round}
.fbq .fbq-panel{position:absolute;z-index:1000;left:0;right:0;top:calc(100% + 6px);overflow:hidden;border-radius:14px;background:#fff;
  box-shadow:0 22px 50px -18px rgba(15,23,42,.55),0 0 0 1px rgba(30,27,75,.1);animation:fbq-entra .14s ease-out}
@keyframes fbq-entra{from{opacity:0;transform:translateY(-4px)}}
@media(prefers-reduced-motion:reduce){.fbq .fbq-panel{animation:none}.fbq .fbq-caja{transition:none}}
.fbq .fbq-lista{max-height:min(380px,58vh);margin:0;padding:6px;overflow-y:auto;overscroll-behavior:contain;list-style:none}
.fbq .fbq-lista li{margin:0;list-style:none}
.fbq .fbq-lista::-webkit-scrollbar{width:10px}
.fbq .fbq-lista::-webkit-scrollbar-thumb{border:3px solid #fff;border-radius:10px;background:#c7cdf0}
.fbq .fbq-grupo{display:flex;justify-content:space-between;align-items:baseline;padding:10px 10px 6px;font-size:.74rem;font-weight:700;color:#5b6390}
.fbq .fbq-grupo:not(:first-child){margin-top:4px;border-top:1px solid #eceffa}
.fbq .fbq-n{font-weight:600;color:#9ba1c4;font-variant-numeric:tabular-nums}
.fbq .fbq-op{display:grid;grid-template-columns:34px minmax(0,1fr) auto;align-items:center;column-gap:12px;min-height:54px;padding:7px 10px;
  border-radius:10px;cursor:pointer;color:#1e1b4b}
.fbq .fbq-op.activa{background:#eef0ff}
:is(.fbq,.fbf) .fbq-esc{display:grid;place-items:center;width:34px;height:34px;overflow:hidden}
:is(.fbq,.fbf) .fbq-esc img{display:block;width:30px;height:30px;max-width:none;margin:0;padding:0;border:0;border-radius:0;box-shadow:none;
  object-fit:contain;filter:drop-shadow(0 1px 1px rgba(0,0,0,.12))}
:is(.fbq,.fbf) .fbq-esc.sin{border-radius:50%;background:#e6e9fb;color:#4f46e5;font-size:.62rem;font-weight:800;letter-spacing:.02em}
.fbq .fbq-icono .fbq-esc{width:26px;height:26px}
.fbq .fbq-icono .fbq-esc img{width:24px;height:24px;filter:drop-shadow(0 1px 2px rgba(0,0,0,.35))}
.fbq .fbq-icono .fbq-esc.sin{background:rgba(238,241,255,.16);color:#fff;font-size:.56rem}
:is(.fbq,.fbf) .fbq-txt{display:flex;flex-direction:column;min-width:0}
:is(.fbq,.fbf) .fbq-nom{display:block;font-size:.93rem;font-weight:600;line-height:1.25;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
:is(.fbq .fbq-op,.fbf .fbf-op).elegida .fbq-nom{color:#4f46e5}
.fbq .fbq-nom mark{padding:0;background:none;color:#4f46e5;font-weight:800}
.fbq .fbq-fav{margin-left:6px;color:#e2a811;font-size:.8em}
:is(.fbq,.fbf) .fbq-sub{display:flex;align-items:center;gap:6px;min-width:0;margin-top:2px;font-size:.76rem;color:#646b8c;white-space:nowrap}
:is(.fbq,.fbf) .fbq-sub span{min-width:0;overflow:hidden;text-overflow:ellipsis}
:is(.fbq,.fbf) .fbq-ban{flex:none;display:block;width:16px;height:11px;max-width:none;margin:0;border-radius:2px;object-fit:cover;
  box-shadow:0 0 0 1px rgba(0,0,0,.08)}
:is(.fbq,.fbf) .fbq-hora{justify-self:end;padding:4px 8px;border-radius:7px;background:#f1f3fd;color:#1e1b4b;font-size:.8rem;font-weight:700;
  font-variant-numeric:tabular-nums;white-space:nowrap}
:is(.fbq .fbq-op.activa,.fbf .fbf-op:hover) .fbq-hora{background:#fff}
:is(.fbq,.fbf) .fbq-hora.no{background:none;color:#9ba1c4;font-weight:600}
:is(.fbq,.fbf) .fbq-hora.vivo{display:inline-flex;align-items:center;gap:6px;background:#fdecea;color:#b42318}
:is(.fbq,.fbf) .fbq-hora.vivo::before{content:"";flex:none;width:7px;height:7px;border-radius:50%;background:#e5372b;animation:fbq-late 1.6s ease-in-out infinite}
@keyframes fbq-late{50%{opacity:.3}}
:is(.fbq,.fbf) .fbq-hora.prox{display:flex;flex-direction:column;align-items:flex-end;gap:1px;padding:4px 8px;line-height:1.15}
:is(.fbq,.fbf) .fbq-hora.prox small{font-size:.68rem;font-weight:600;color:#5b6390}
.fbq .fbq-meta.vivo{background:rgba(229,55,43,.24)}
@media(prefers-reduced-motion:reduce){:is(.fbq,.fbf) .fbq-hora.vivo::before{animation:none}}
.fbq .fbq-vacio{padding:22px 14px;text-align:center;font-size:.88rem;color:#646b8c}
@media(max-width:640px){.fbq .fbq-op{min-height:56px}.fbq .fbq-lista{max-height:min(380px,52vh)}}
/* botón «Favoritos» */
.fbf{position:relative;display:inline-block;font-size:1rem;line-height:1.3}
.fbf [hidden]{display:none !important}
.fbf .fbf-boton{display:inline-flex;align-items:center;gap:8px;height:38px;min-height:0;margin:0;padding:0 12px 0 11px;border:1px solid rgba(238,241,255,.13);
  border-radius:10px;background:transparent;box-shadow:none;color:#eef1ff;font:inherit;font-size:.82rem;font-weight:600;white-space:nowrap;cursor:pointer;
  transition:background-color .12s,border-color .12s}
.fbf .fbf-boton:hover,.fbf.abierto .fbf-boton{background:rgba(238,241,255,.09);border-color:rgba(238,241,255,.3)}
.fbf .fbf-boton:focus-visible{outline:2px solid #fff;outline-offset:2px}
.fbf .fbf-boton svg{flex:none;width:16px;height:16px;fill:#f5c84c}
.fbf .fbf-n{min-width:20px;height:20px;padding:0 6px;border-radius:99px;background:rgba(238,241,255,.15);font-size:.72rem;font-weight:700;line-height:20px;
  text-align:center;font-variant-numeric:tabular-nums}
.fbf .fbf-n:empty{display:none}
.fbf .fbf-panel{position:absolute;z-index:1000;top:calc(100% + 8px);left:0;width:340px;overflow:hidden;border-radius:14px;background:#fff;color:#1e1b4b;
  text-align:left;box-shadow:0 22px 50px -18px rgba(15,23,42,.55),0 0 0 1px rgba(30,27,75,.1);animation:fbq-entra .14s ease-out}
@media(prefers-reduced-motion:reduce){.fbf .fbf-panel{animation:none}.fbf .fbf-boton{transition:none}}
.fbf .fbf-cab{display:flex;justify-content:space-between;align-items:baseline;padding:12px 16px 6px;font-size:.74rem;font-weight:700;color:#5b6390}
.fbf .fbf-total{font-weight:600;color:#9ba1c4;font-variant-numeric:tabular-nums}
.fbf .fbf-lista{max-height:min(400px,60vh);margin:0;padding:0 6px 6px;overflow-y:auto;overscroll-behavior:contain;list-style:none}
.fbf .fbf-lista::-webkit-scrollbar{width:10px}
.fbf .fbf-lista::-webkit-scrollbar-thumb{border:3px solid #fff;border-radius:10px;background:#c7cdf0}
.fbf .fbf-op{display:flex;align-items:center;gap:2px;margin:0;border-radius:10px;list-style:none}
.fbf .fbf-op:hover{background:#eef0ff}
.fbf .fbf-ir{flex:1;min-width:0;display:grid;grid-template-columns:34px minmax(0,1fr) auto;align-items:center;column-gap:12px;min-height:54px;
  margin:0;padding:7px 4px 7px 10px;border:0;border-radius:10px;background:none;box-shadow:none;color:inherit;font:inherit;text-align:left;cursor:pointer}
.fbf .fbf-ir:focus-visible{outline:2px solid #4f46e5;outline-offset:-2px}
.fbf .fbf-quitar{flex:none;display:grid;place-items:center;width:30px;height:30px;min-height:0;margin:0 6px 0 0;padding:0;border:0;border-radius:8px;
  background:none;box-shadow:none;color:#a3a9c9;cursor:pointer}
.fbf .fbf-quitar:hover{background:#fbeaea;color:#b9382c}
.fbf .fbf-quitar:focus-visible{outline:2px solid #4f46e5;outline-offset:1px}
.fbf .fbf-quitar svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round}
.fbf .fbf-vacio{padding:14px 20px 22px;text-align:center;font-size:.85rem;line-height:1.45;color:#646b8c}
.fbf .fbf-vacio b{display:block;margin-bottom:4px;font-size:.92rem;color:#1e1b4b}
"""

_BQ_JS = r"""
const norm = (t) => String(t || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
const nodo = (tag, cls, txt) => { const n = document.createElement(tag); if (cls) n.className = cls; if (txt != null) n.textContent = txt; return n; };
const quieto = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
let serie = 0;

// Escudo del equipo; si no tiene o la imagen falla, un círculo con sus siglas (nunca un ícono roto).
function escudo(e) {
  const caja = nodo("span", "fbq-esc");
  const siglas = () => { caja.textContent = (e.abbr || e.nombre || "?").slice(0, 3).toUpperCase(); caja.classList.add("sin"); };
  if (e.logo) {
    const img = nodo("img");
    img.alt = ""; img.loading = "lazy"; img.decoding = "async";
    img.addEventListener("error", siglas, { once: true });
    img.src = e.logo;
    caja.appendChild(img);
  } else siglas();
  return caja;
}

// Cada palabra escrita debe ser el comienzo de una palabra del equipo (o estar dentro del nombre). Menor = mejor.
function puntaje(e, partes) {
  const pal = norm(e.nombre).split(" "), abbr = norm(e.abbr), junto = pal.join("");
  let t = 0;
  for (const p of partes) {
    if (abbr && abbr === p) t += 0;
    else if (pal.some((w) => w.startsWith(p))) t += 1;
    else if (p.length >= 3 && junto.includes(p)) t += 3;   // con 1 o 2 letras, solo comienzos de palabra
    else return -1;
  }
  return t + (pal[0].startsWith(partes[0]) ? 0 : 0.5);
}

function resaltado(nombre, partes) {
  const frag = document.createDocumentFragment();
  String(nombre).split(/(\s+)/).forEach((w) => {
    const n = norm(w).replace(/ /g, "");
    const p = n && partes.filter((x) => n.startsWith(x)).sort((a, b) => b.length - a.length)[0];
    if (p) frag.append(nodo("mark", null, w.slice(0, p.length)), w.slice(p.length));
    else frag.append(w);
  });
  return frag;
}

// Lo que muestra cada equipo en una lista: escudo, nombre (y ★ si es favorito), bandera con rival y competición, y a la derecha la hora
// de su partido del día. Si ese día no juega: «En vivo» (está jugando ahora) o la fecha y la hora de su próximo partido.
function contenido(e, partes, nojuega) {
  const txt = nodo("span", "fbq-txt"), nom = nodo("span", "fbq-nom"), sub = nodo("span", "fbq-sub"), hay = !!(e.hora || e.estado);
  nom.appendChild(resaltado(e.nombre, partes));
  if (e.fav) { const f = nodo("span", "fbq-fav", "★"); f.title = "Favorito"; nom.appendChild(f); }
  if (hay && e.bandera) {
    const b = nodo("img", "fbq-ban");
    b.alt = ""; b.loading = "lazy";
    b.addEventListener("error", () => b.remove(), { once: true });
    b.src = e.bandera;
    sub.appendChild(b);
  }
  sub.appendChild(nodo("span", null, hay ? [e.rival ? "vs " + e.rival : "", e.liga].filter(Boolean).join(" · ") : nojuega));
  txt.append(nom, sub);
  let lado;
  if (e.hora) lado = nodo("span", "fbq-hora", e.hora);
  else if (e.estado === "vivo") lado = nodo("span", "fbq-hora vivo", "En vivo");
  else if (e.estado === "prox") { lado = nodo("span", "fbq-hora prox"); lado.append(nodo("small", null, e.cuando), nodo("span", null, e.a_las)); }
  else lado = nodo("span", "fbq-hora no", "—");
  return [escudo(e), txt, lado];
}

// Texto corto del equipo elegido, a la derecha del buscador cerrado.
const resumen = (e) => e.hora || (e.estado === "vivo" ? "En vivo" : e.estado === "prox" ? e.cuando + " · " + e.a_las : "No juega");

function cruz() {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"), p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); p.setAttribute("d", "M7 7l10 10M17 7 7 17");
  s.appendChild(p);
  return s;
}

function crear(raiz) {
  const S = { equipos: [], elegido: null, abierto: false, activa: -1, ops: [], enviar: null, rotulo: "", nojuega: "" };
  const q = (c) => raiz.querySelector(c);
  const caja = q(".fbq-caja"), icono = q(".fbq-icono"), entrada = q(".fbq-entrada"), meta = q(".fbq-meta"),
        quitar = q(".fbq-quitar"), panel = q(".fbq-panel"), lista = q(".fbq-lista");
  const base = "fbq" + (++serie) + Math.random().toString(36).slice(2, 7), LUPA = icono.innerHTML;
  lista.id = base + "-lista";
  entrada.setAttribute("aria-controls", lista.id);
  const equipo = (id) => S.equipos.find((e) => e.id === id);

  function mostrar() {   // cerrado: el equipo elegido con su escudo y su hora, o el campo vacío
    const e = S.elegido ? equipo(S.elegido) : null;
    entrada.value = e ? e.nombre : "";
    raiz.classList.toggle("con-equipo", !!e);
    icono.textContent = "";
    if (e) icono.appendChild(escudo(e)); else icono.innerHTML = LUPA;
    meta.textContent = e ? resumen(e) : "";
    meta.classList.toggle("no", !!e && !e.hora && !e.estado);
    meta.classList.toggle("vivo", !!e && !e.hora && e.estado === "vivo");
    meta.hidden = quitar.hidden = !e;
  }

  function marcar(mover) {
    S.ops.forEach((li, i) => { li.classList.toggle("activa", i === S.activa); li.setAttribute("aria-selected", i === S.activa ? "true" : "false"); });
    const li = S.ops[S.activa];
    if (li) { entrada.setAttribute("aria-activedescendant", li.id); if (mover) li.scrollIntoView({ block: "nearest" }); }
    else entrada.removeAttribute("aria-activedescendant");
  }

  function fila(e, partes) {
    const li = nodo("li", "fbq-op" + (e.id === S.elegido ? " elegida" : ""));
    li.id = base + "-" + S.ops.length;
    li.setAttribute("role", "option");
    li.dataset.id = e.id;
    if (e.detalle) li.title = e.detalle;
    li.append(...contenido(e, partes, S.nojuega));
    return li;
  }

  function pintar() {
    const partes = norm(entrada.value).split(" ").filter(Boolean);
    let grupos;
    if (!partes.length) {   // los favoritos tienen su propio botón: aquí solo llevan la ★
      grupos = [[S.rotulo, S.equipos.filter((e) => e.hora)]];
    } else {
      const r = S.equipos.map((e) => [e, puntaje(e, partes)]).filter((x) => x[1] >= 0)
        .sort((a, b) => a[1] - b[1] || a[0].nombre.localeCompare(b[0].nombre, "es")).map((x) => x[0]);
      grupos = [[r.length === 1 ? "1 equipo" : r.length + " equipos", r]];
    }
    lista.textContent = "";
    S.ops = [];
    grupos.forEach(([titulo, eqs]) => {
      if (!eqs.length) return;
      const g = nodo("li", "fbq-grupo");
      g.setAttribute("role", "presentation");
      g.append(nodo("span", null, titulo), nodo("span", "fbq-n", partes.length ? "" : String(eqs.length)));
      lista.appendChild(g);
      eqs.forEach((e) => { const li = fila(e, partes); S.ops.push(li); lista.appendChild(li); });
    });
    if (!S.ops.length) {
      const v = nodo("li", "fbq-vacio", partes.length ? "Ningún equipo coincide con «" + entrada.value.trim() + "»." : "No hay equipos para mostrar.");
      v.setAttribute("role", "presentation");
      lista.appendChild(v);
    }
    S.activa = partes.length && S.ops.length ? 0 : -1;
    lista.scrollTop = 0;
    marcar(false);
  }

  function abrir() {
    if (S.abierto) return;
    S.abierto = true;
    raiz.classList.add("abierto");
    entrada.setAttribute("aria-expanded", "true");
    entrada.value = "";
    icono.innerHTML = LUPA;
    meta.hidden = quitar.hidden = true;
    pintar();
    panel.hidden = false;
    if (window.matchMedia("(max-width: 640px)").matches)   // en el celular sube el buscador: la lista queda a la vista sobre el teclado
      setTimeout(() => { if (S.abierto) raiz.scrollIntoView({ block: "start", behavior: quieto() ? "auto" : "smooth" }); }, 280);
  }

  function cerrar() {
    if (!S.abierto) return;
    S.abierto = false;
    raiz.classList.remove("abierto");
    entrada.setAttribute("aria-expanded", "false");
    panel.hidden = true;
    lista.textContent = "";
    S.ops = [];
    S.activa = -1;
    entrada.removeAttribute("aria-activedescendant");
    mostrar();
  }

  function elegir(id) {
    S.elegido = id;
    cerrar();
    mostrar();
    entrada.blur();
    if (S.enviar) S.enviar("elegido", { id: id, n: Date.now() });
  }

  entrada.addEventListener("focus", abrir);
  entrada.addEventListener("blur", cerrar);
  entrada.addEventListener("input", () => { if (!S.abierto) abrir(); pintar(); });
  entrada.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      if (!S.abierto) abrir();
      if (!S.ops.length) return;
      const d = ev.key === "ArrowDown" ? 1 : -1;
      S.activa = S.activa < 0 ? (d > 0 ? 0 : S.ops.length - 1) : (S.activa + d + S.ops.length) % S.ops.length;
      marcar(true);
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      const li = S.ops[S.activa];
      if (li) elegir(li.dataset.id);
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      entrada.blur();
    }
  });
  // los clics dentro del buscador no le quitan el foco al campo (si no, la lista se cerraría antes de elegir)
  caja.addEventListener("mousedown", (ev) => { if (ev.target !== entrada && !ev.target.closest(".fbq-quitar")) { ev.preventDefault(); entrada.focus(); } });
  quitar.addEventListener("mousedown", (ev) => ev.preventDefault());
  quitar.addEventListener("click", () => elegir(null));
  lista.addEventListener("mousedown", (ev) => ev.preventDefault());
  lista.addEventListener("click", (ev) => { const li = ev.target.closest(".fbq-op"); if (li) elegir(li.dataset.id); });
  lista.addEventListener("mousemove", (ev) => {
    const i = S.ops.indexOf(ev.target.closest(".fbq-op"));
    if (i >= 0 && i !== S.activa) { S.activa = i; marcar(false); }
  });

  S.actualizar = (data, enviar) => {   // cada vez que la página se vuelve a dibujar llegan los equipos y el elegido
    S.enviar = enviar;
    S.equipos = Array.isArray(data.equipos) ? data.equipos : [];
    S.elegido = data.elegido == null ? null : String(data.elegido);
    S.rotulo = data.rotulo || "Equipos";
    S.nojuega = data.nojuega || "No juega este día";
    entrada.placeholder = data.placeholder || "Buscar equipo…";
    if (S.abierto) pintar(); else mostrar();
  };
  return S;
}

function crearFavs(raiz) {
  const S = { favs: [], elegido: null, abierto: false, enviar: null, nojuega: "" };
  const q = (c) => raiz.querySelector(c);
  const boton = q(".fbf-boton"), cuenta = q(".fbf-n"), panel = q(".fbf-panel"), total = q(".fbf-total"), lista = q(".fbf-lista"), vacio = q(".fbf-vacio");
  const fuera = (ev) => { if (!raiz.contains(ev.target)) cerrar(); };
  const tecla = (ev) => { if (ev.key === "Escape") { cerrar(); boton.focus(); } };
  const contar = () => { cuenta.textContent = total.textContent = S.favs.length ? String(S.favs.length) : ""; };

  function ubicar() {   // el panel nunca se sale de la pantalla (en el celular el botón queda a la izquierda)
    const ancho = Math.min(340, window.innerWidth - 24), r = raiz.getBoundingClientRect();
    const izq = Math.max(12, Math.min(r.right - ancho, window.innerWidth - 12 - ancho));
    panel.style.width = ancho + "px";
    panel.style.left = Math.round(izq - r.left) + "px";
  }

  function pintar() {
    contar();
    lista.textContent = "";
    lista.hidden = !S.favs.length;
    vacio.hidden = !!S.favs.length;
    S.favs.forEach((e) => {
      const li = nodo("li", "fbf-op" + (e.id === S.elegido ? " elegida" : ""));
      const ir = nodo("button", "fbf-ir"), x = nodo("button", "fbf-quitar");
      ir.type = x.type = "button";
      ir.dataset.id = x.dataset.quitar = e.id;
      if (e.detalle) ir.title = e.detalle;
      ir.append(...contenido(e, [], S.nojuega));
      x.title = "Quitar de favoritos";
      x.setAttribute("aria-label", "Quitar " + e.nombre + " de favoritos");
      x.appendChild(cruz());
      li.append(ir, x);
      lista.appendChild(li);
    });
  }

  function abrir() {
    S.abierto = true;
    raiz.classList.add("abierto");
    boton.setAttribute("aria-expanded", "true");
    pintar();
    panel.hidden = false;
    ubicar();
    document.addEventListener("pointerdown", fuera, true);
    document.addEventListener("keydown", tecla, true);
    window.addEventListener("resize", ubicar);
  }

  function cerrar() {
    if (!S.abierto) return;
    S.abierto = false;
    raiz.classList.remove("abierto");
    boton.setAttribute("aria-expanded", "false");
    panel.hidden = true;
    document.removeEventListener("pointerdown", fuera, true);
    document.removeEventListener("keydown", tecla, true);
    window.removeEventListener("resize", ubicar);
  }

  boton.addEventListener("click", () => (S.abierto ? cerrar() : abrir()));
  lista.addEventListener("click", (ev) => {
    const x = ev.target.closest(".fbf-quitar"), ir = ev.target.closest(".fbf-ir");
    if (x) {   // se quita al instante; la página lo borra del archivo y vuelve a mandar la lista
      const id = x.dataset.quitar;
      S.favs = S.favs.filter((e) => e.id !== id);
      pintar();
      if (S.enviar) S.enviar("quitar", { id: id, n: Date.now() });
    } else if (ir) {
      S.elegido = ir.dataset.id;
      cerrar();
      if (S.enviar) S.enviar("elegido", { id: ir.dataset.id, n: Date.now() });
    }
  });

  S.actualizar = (data, enviar) => {
    S.enviar = enviar;
    S.favs = Array.isArray(data.favs) ? data.favs : [];
    S.elegido = data.elegido == null ? null : String(data.elegido);
    S.nojuega = data.nojuega || "No juega este día";
    if (S.abierto) pintar(); else contar();
  };
  return S;
}

export default function (c) {   // Streamlit la llama al montar y con cada dato nuevo: cada pieza se arma una sola vez
  const raiz = c.parentElement && c.parentElement.querySelector(".fbq, .fbf");
  if (!raiz) return;
  if (!raiz.__fbq) raiz.__fbq = raiz.classList.contains("fbf") ? crearFavs(raiz) : crear(raiz);
  raiz.__fbq.actualizar(c.data || {}, c.setTriggerValue);
}
"""

_JS_IR_PARTIDO = """<script>
(function () {   // equipo recién elegido en el menú: la página baja hasta su partido (__ID__) en cuanto aparece
  var W = window.parent, D = W.document, n = 0, quieto = W.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var t = setInterval(function () {
    var f = D.querySelector(".st-key-fut_px_fila___ID__");
    if (f || ++n > 100) { clearInterval(t); if (f) f.scrollIntoView({behavior: quieto ? "auto" : "smooth", block: "start"}); }
  }, 100);
})();
</script>"""

_JS_BUSCADOR = r"""
<script>
(function () {
  var W = window.parent, D = W.document;
  if (W.__pxBuscador) return;            // una sola vez, aunque Streamlit repinte la página
  W.__pxBuscador = true;
  var norm = function (t) { return (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim(); };
  var MAX = 3;                           // sugerencias visibles
  var enEquipo = function (el) { return el && el.closest && el.closest(".st-key-fut_px_eq1"); };   // solo el de la lista (no el del menú)

  // 1) con cada letra se filtran las filas de partidos (sin esperar a Enter)
  D.addEventListener("input", function (e) {
    if (!enEquipo(e.target)) return;
    var q = norm(e.target.value);
    D.querySelectorAll('[class*="st-key-fut_px_fila_"]').forEach(function (f) {
      f.style.display = (!q || norm(f.innerText).indexOf(q) >= 0) ? "" : "none";
    });
  }, true);

  // 2) el desplegable muestra como máximo 3 equipos (y oculta «Select N matches»)
  var recortar = function () {
    if (!enEquipo(D.activeElement)) return;
    var items = D.querySelectorAll('ul[role="listbox"] li');
    var n = 0;
    items.forEach(function (li) {
      var t = li.innerText || "";
      var oculto = /^select\s+\d+|^seleccionar\s+\d+/i.test(t.trim()) || n >= MAX;
      if (!oculto) n++;
      li.style.display = oculto ? "none" : "";
    });
  };
  var pendiente = false;                 // las mutaciones llegan a ráfagas: se recorta una sola vez por fotograma
  var programar = function () {
    if (pendiente) return;
    pendiente = true;
    W.requestAnimationFrame(function () { pendiente = false; recortar(); });
  };
  new W.MutationObserver(programar).observe(D.body, {childList: true, subtree: true});
  D.addEventListener("input", function () { setTimeout(recortar, 0); }, true);

  // al elegir un equipo (o vaciar el campo) Streamlit vuelve a filtrar: se muestran las filas que él decida
  D.addEventListener("focusout", function (e) {
    if (!enEquipo(e.target)) return;
    D.querySelectorAll('[class*="st-key-fut_px_fila_"]').forEach(function (f) { f.style.display = ""; });
  }, true);
})();
</script>
"""


def _esc_cr(e):
    """Escudo del resumen; sin logo (o con URL no segura) un círculo con las siglas."""
    url = _logo_ok(e.get("logo"))
    if url:
        return f'<img class="cr-esc" src="{_e(url)}" alt="">'
    return f'<span class="cr-esc ph">{_e((e.get("abbr") or "?")[:3])}</span>'


def _par_html(L, V, fav=None):
    """Escudo + siglas de los dos equipos; con fav = «l» o «v», el favorito lleva la marca ★ y el otro va atenuado."""
    bl = ' class="dim"' if fav == "v" else ""
    bv = ' class="dim"' if fav == "l" else ""
    ml = '<span class="cr-fav" title="Favorito">★</span>' if fav == "l" else ""
    mv = '<span class="cr-fav" title="Favorito">★</span>' if fav == "v" else ""
    return f'{_esc_cr(L)}<b{bl}>{_e(L["abbr"])}</b>{ml}<i>vs</i>{_esc_cr(V)}<b{bv}>{_e(V["abbr"])}</b>{mv}'


def _lado_fav(sim):
    return "l" if sim["p_l"] >= sim["p_v"] else "v"


def _barra1(pct):
    return f'<span class="cr-b"><i style="width:{max(0, min(100, pct))}%"></i></span>'


def _barra3(a, b, c):
    return (f'<span class="cr-b"><i style="width:{a}%;background:#12684a"></i><i style="width:{b}%;background:#d5ddd8"></i>'
            f'<i style="width:{c}%;background:#b58a3c"></i></span>')


def _fila_top(i, f, valor, barra, lado=None, extra="", ver=None, real=None):
    """Una fila de tabla Top: posición, escudos y siglas, valor con barra y hora. Con `real` = (lo que pasó, si se dio), eso en vez de la hora.
    `ver` = dirección del botón «Ver» al final de la fila (None: sin botón; "": el botón apagado, el equipo no está en «Líneas»)."""
    p = f["p"]
    tip = f'{p["local"]["nombre"]} vs {p["visita"]["nombre"]} · {f["liga"]}' + (f" · {extra}" if extra else "")
    if ver is None:
        boton = ""
    elif ver:
        boton = (f'<a class="cr-ver" href="{_e(ver)}" target="_blank" rel="noopener" title="Revisar sus partidos en Líneas" '
                 f'aria-label="Ver sus partidos en Líneas">Ver</a>')
    else:
        boton = '<span class="cr-ver off" title="Este partido todavía no se puede abrir en «Líneas»" aria-disabled="true">Ver</span>'
    return (f'<div class="cr-r{" top" if i == 0 else ""}{" cv" if ver is not None else ""}" title="{_e(tip)}"><span class="cr-n">{i + 1}</span>'
            f'<div class="cr-par">{_par_html(p["local"], p["visita"], lado)}</div>'
            f'<div class="cr-v"><b>{valor}</b>{barra}</div>{_marca(real[1], real[0], "cr-h") if real else _marca(None, f["hora"].strftime("%H:%M"), "cr-h")}'
            f'{boton}</div>')


def _tabla_top(ico, titulo, color, items, n_top=5, chip="", real=None):
    """Tarjeta con el Top de un mercado. items = [(partido, valor, barra, lado, nota)] ya ordenados de mayor a menor. `real`: función que dice
    (lo que pasó, si se dio la línea) en un partido, o None si no se sabe."""
    reales = [real(it[0]) if real else None for it in items[:n_top]]
    filas_t = "".join(_fila_top(i, *it, real=r) for i, (it, r) in enumerate(zip(items, reales)))
    oks = [r[1] for r in reales if r and r[1] is not None]
    rot = f"Acertó {sum(oks)} de {len(oks)}" if oks else f"Top {min(n_top, len(items))}"
    etq = f'<b class="cr-chip">{_e(chip)}</b>' if chip else ""
    return (f'<div class="cr-t" style="--c:{color}"><div class="cr-th"><em>{ico}</em>{_e(titulo)}{etq}<span>{rot}</span></div>'
            f'{filas_t}</div>')


def _resumen_html(filas, n_top=5, solo_tarjetas=False, solo_tablas=False):
    """Tarjetas «de un vistazo» y tablas Top con las líneas más claras del día, con los escudos de cada partido."""
    con = [f for f in filas if f["sim"]]
    pct = lambda x: round(100 * x)   # noqa: E731

    def tarjeta(ico, rot, color, cuerpo, sub):
        return (f'<div class="cr-dato" style="--c:{color}"><small><em>{ico}</em>{rot}</small>{cuerpo}'
                f'<span class="sub" title="{_e(sub)}">{_e(sub)}</span></div>')
    tarjetas = [tarjeta("📅", "Partidos", "#6366f1", f'<div class="cr-num">{len(filas)}</div>',
                        _pl(len({f["liga"] for f in filas}), "competición", "competiciones"))]
    if con:
        goles = max(con, key=lambda f: f["sim"]["total"])
        parejo = min(con, key=lambda f: abs(f["sim"]["p_l"] - f["sim"]["p_v"]))
        fav = max(con, key=lambda f: max(f["sim"]["p_l"], f["sim"]["p_v"]))
        par = lambda f, lado=None: f'<div class="cr-par">{_par_html(f["p"]["local"], f["p"]["visita"], lado)}</div>'   # noqa: E731
        tarjetas += [
            tarjeta("🔥", "Más goles esperados", "#f97316", par(goles), f'{goles["sim"]["total"]:.1f} goles · {goles["liga"]}'),
            tarjeta("⚖️", "Más parejo", "#0ea5e9", par(parejo),
                    f'{pct(parejo["sim"]["p_l"])}% – {pct(parejo["sim"]["p_v"])}% · {parejo["liga"]}'),
            tarjeta("⭐", "Favorito más claro", "#f59e0b", par(fav, _lado_fav(fav["sim"])),
                    f'Favorito: {fav["p"]["local" if _lado_fav(fav["sim"]) == "l" else "visita"]["nombre"]} · '
                    f'{pct(max(fav["sim"]["p_l"], fav["sim"]["p_v"]))}% de ganar')]
    out = f'<div class="cr-res">{"".join(tarjetas)}</div>'
    if solo_tarjetas or not con:
        return out

    def tabla(ico, titulo, color, orden, valor, gana=None):
        """`gana`: función (goles del local, de la visita, partido) -> si se dio la línea. Sin ella se ve el marcador, sin marca."""
        def real(f):
            m = (f["p"].get("fin") or {}).get("p90")
            return m and (f"{m[0]}–{m[1]}", gana(*m, f) if gana else None)
        items = []
        for f in sorted(con, key=orden)[:n_top]:
            v = valor(f)
            items.append((f, v[0], v[1], v[2] if len(v) > 2 else None, ""))
        return _tabla_top(ico, titulo, color, items, n_top, real=real)

    def tres(f):
        s_ = f["sim"]
        a, b = pct(s_["p_l"]), pct(s_["p_x"])
        return a, b, max(0, 100 - a - b)
    tablas = [
        tabla("📈", "Más de 2.5 goles", "#4f46e5", lambda f: -f["sim"]["o25"],
              lambda f: (f'{pct(f["sim"]["o25"])}%', _barra1(pct(f["sim"]["o25"]))), lambda a, b, f: a + b > 2.5),
        tabla("🤝", "Ambos anotan", "#10b981", lambda f: -f["sim"]["btts"],
              lambda f: (f'{pct(f["sim"]["btts"])}%', _barra1(pct(f["sim"]["btts"]))), lambda a, b, f: a > 0 and b > 0),
        tabla("⭐", "Favoritos claros", "#f59e0b", lambda f: -max(f["sim"]["p_l"], f["sim"]["p_v"]),
              lambda f: (f'{pct(max(f["sim"]["p_l"], f["sim"]["p_v"]))}%', _barra1(pct(max(f["sim"]["p_l"], f["sim"]["p_v"]))),
                         _lado_fav(f["sim"])), lambda a, b, f: a > b if _lado_fav(f["sim"]) == "l" else b > a),
        tabla("⚖️", "Partidos parejos", "#0ea5e9", lambda f: abs(f["sim"]["p_l"] - f["sim"]["p_v"]),
              lambda f: (f'{pct(f["sim"]["p_l"])}–{pct(f["sim"]["p_v"])}%', _barra3(*tres(f)))),
        tabla("🧊", "Menos de 2.5 goles", "#64748b", lambda f: f["sim"]["o25"],
              lambda f: (f'{100 - pct(f["sim"]["o25"])}%', _barra1(100 - pct(f["sim"]["o25"]))), lambda a, b, f: a + b < 2.5),
        tabla("🔥", "Más goles esperados", "#f97316", lambda f: -f["sim"]["total"],
              lambda f: (f'{f["sim"]["total"]:.1f}', _barra1(round(100 * min(f["sim"]["total"], 5) / 5)))),
    ]
    if solo_tablas:
        return f'<div class="cr-tabs">{"".join(tablas)}</div>'
    return (out + f'<div class="cr-sec"><div class="cr-sec-t">Líneas del día</div>'
            f'<div class="cr-sec-s">Los {n_top} partidos con más probabilidad en cada línea, según el modelo</div></div>'
            f'<div class="cr-tabs">{"".join(tablas)}</div>')


# ---------------------------------------------------------------------------
# Más mercados del día (remates, tarjetas, córners, tiempos, fueras de juego y minutos de gol)
# Los conteos salen de football_modelo, igual que en el análisis completo, y los goles por tiempo, de los goles esperados. Cada mercado se
# compara en una línea de referencia fija. Solo los fueras de juego y los minutos de gol (ESPN) siguen saliendo del historial reciente.
# ---------------------------------------------------------------------------
_CONTEO_DIA = {"corners": 9.5, "tarjetas": 3.5, "tp": 8.5, "tiros": 24.5, "atajadas": 5.5}     # clave: línea de referencia
_PARTE_1T = 0.445          # parte de los goles que cae en el 1.er tiempo (7.044 partidos)
_FJ_REF = ("FueraJuego", "FueraJuegoRival"), 4.5     # solo con datos de ESPN
_MIN_ESPN = 6              # partidos mínimos con el dato (ESPN trae 10 como máximo)
_MIN_TEMPRANO, _MIN_TARDIO = 30, 75    # «gol antes del minuto 30» y «gol desde el minuto 75»
_N_ESPN = 10


def _tot(r, cols):
    a, b = fa._val(r, cols[0]), fa._val(r, cols[1])
    return None if a is None or b is None else a + b


def _p_blend(h_l, h_v, h2h, cumple, minimo, p0=0.5):
    """Probabilidad de que se cumpla `cumple` en este partido, o None si algún equipo tiene menos de `minimo` partidos con el dato."""
    if min(len(h_l), len(h_v)) < minimo:
        return None
    num, den = p0 * fa._PRIOR_CONTEO, fa._PRIOR_CONTEO
    for h, casa in ((h_l, True), (h_v, False)):
        tasa, w, _, _ = fa._tasa(h, cumple, casa)
        num, den = num + tasa * w, den + w
        u = h[-5:]
        num, den = num + fa._PESO_RACHA * sum(map(cumple, u)), den + fa._PESO_RACHA * len(u)
    if len(h2h) >= fa._H2H_MIN:
        num, den = num + fa._PESO_H2H * sum(map(cumple, h2h)), den + fa._PESO_H2H * len(h2h)
    return num / den


def _conteo(h_l, h_v, h2h, cols, ref, minimo):
    """{mas, menos, tipico} de un total frente a la línea `ref`, o None sin datos. `cols` = (columna propia, columna del rival)."""
    hl, hv, hh = ([r for r in h if _tot(r, cols) is not None] for h in (h_l, h_v, h2h))
    p = _p_blend(hl, hv, hh, lambda r: _tot(r, cols) > ref, minimo)
    if p is None:
        return None
    tot = sorted(_tot(r, cols) for h in (hl, hv) for r in h)
    n = len(tot)
    return {"mas": p, "menos": 1 - p, "tipico": (tot[(n - 1) // 2] + tot[n // 2]) / 2}


@st.cache_data(ttl=900, show_spinner=False, max_entries=600)
def _mercados_cache(_t, nom_l, nom_v, clave, margen=None, total=None):
    """Probabilidades de los mercados del día para un partido, con la tabla de la liga. `margen` y `total` = goles esperados del partido."""
    out = {}
    try:
        hs = [fa.filas_equipo(_t, n) for n in (nom_l, nom_v)]
        if min(map(len, hs)) >= fa._MIN_CONTEO:
            liga = fm.promedios_conteo(_t)
            avance, derbi = fa._avance(_t, nom_l, pd.Timestamp.now(tz="UTC")), fm.es_derbi(nom_l, nom_v)
            arb = liga["arbitros"].get(_arbitro(nom_l, nom_v)) if liga["arbitros"] else None
            for k, ref in _CONTEO_DIA.items():
                n = fm.conteo_esperado(k, *hs, liga, margen, total, derbi, avance, arb)
                if n:
                    p = fm.prob_mas(k, n, ref)
                    out[k] = {"mas": p, "menos": 1 - p, "esperado": n}
                    if k == "tarjetas":      # las de cada equipo, para el recuadro «tarjetas de un equipo» de la tabla guardada
                        s = fm.reparto(*hs, "Tarjetas", liga["Tarjetas"])
                        out[k]["eq"] = [n * s, n * (1 - s)]
                    col = {"tp": "TP", "tiros": "Tiros"}.get(k)
                    if col and liga.get(col):
                        s = fm.reparto(*hs, col, liga[col])
                        out[k]["eq"] = [n * s, n * (1 - s)]
    except Exception:  # noqa: BLE001
        log.exception("mercados del día: no se pudo leer el historial de %s - %s", nom_l, nom_v)
    if total:
        for k, parte in (("g1", _PARTE_1T), ("g2", 1 - _PARTE_1T)):
            q = math.exp(-total * parte)
            out[k] = {"mas": 1 - q, "menos": q}
    return out


def _mercados_de(f):
    """Los mercados de una fila de la cartelera; None si su liga no tiene historial."""
    nl, nv, s = f["p"]["local"].get("fd"), f["p"]["visita"].get("fd"), f["sim"] or {}
    if f["t"] is None or not nl or not nv:
        return None
    return _mercados_cache(f["t"], nl, nv, (_VERSION_MODELO, f["clave_t"], nl, nv), s["ll"] - s["lv"] if s else None, s.get("total"))


@st.cache_data(ttl=600, show_spinner=False, max_entries=150)
def _espn_extra(liga_espn, id_l, nom_l, id_v, nom_v):
    """Datos que solo trae ESPN: fueras de juego y minuto de los goles (últimos 10 partidos de cada equipo, todas las competiciones).
    {} si ESPN no responde. Es lo más lento de la pantalla, por eso solo se pide si la persona lo activa."""
    import football_recientes as fr
    out = {}
    try:
        dl, dv = fr.ultimos(id_l, nom_l, _N_ESPN, liga_espn), fr.ultimos(id_v, nom_v, _N_ESPN, liga_espn)
        if not dl.empty and not dv.empty:
            c = _conteo(dl.to_dict("records"), dv.to_dict("records"), [], _FJ_REF[0], _FJ_REF[1], _MIN_ESPN)
            if c:
                out["fj"] = c
        ml, mv = fr.minutos_goles(id_l, liga_espn, _N_ESPN), fr.minutos_goles(id_v, liga_espn, _N_ESPN)
        for k, pred, p0 in (("temprano", lambda m: m < _MIN_TEMPRANO, 0.55), ("tardio", lambda m: m >= _MIN_TARDIO, 0.45)):
            # una «fila» por partido: dict con la bandera «hubo gol en ese tramo»; _p_blend pondera lo reciente al final de la lista
            hs = [[{"Condicion": "", "x": any(pred(m) for m in g)} for g in lista] for lista in (ml, mv)]
            p = _p_blend(hs[0], hs[1], [], lambda r: r["x"], _MIN_ESPN, p0)
            if p is not None:
                out[k] = {"mas": p, "menos": 1 - p}
    except Exception:  # noqa: BLE001
        log.exception("mercados del día: ESPN no entregó datos de %s - %s", nom_l, nom_v)
    return out


def _mercados_html(filas, mas=True, n_top=5):
    """Tablas Top de los mercados que no son goles. `filas` ya trae f["m"] (liga) y, si se pidió, f["x"] (ESPN)."""
    pct = lambda x: round(100 * x)   # noqa: E731
    dirx = "Más de" if mas else "Menos de"
    tablas = []

    def conteo(clave):
        """Lo que pasó en un mercado que se cuenta (córners, tarjetas…)."""
        def real(f):
            n = (f["p"].get("fin") or {}).get(clave)
            return None if n is None else (f"{n}", (n > _CONTEO_DIA[clave]) == mas)
        return real

    def gol(tramo):
        """Lo que pasó en «¿Gol en…?»: cuántos hubo en ese tramo del partido."""
        def real(f):
            minutos = (f["p"].get("fin") or {}).get("min")
            n = None if minutos is None else sum(map(tramo, minutos))
            return None if n is None else (f"{n}", (n > 0) == mas)
        return real

    def agregar(ico, titulo, color, datos, chip, real=None):
        """datos = [(partido, probabilidad, nota)] de cualquier orden."""
        datos = sorted(datos, key=lambda d: -d[1])
        if not datos:
            return
        items = [(f, f"{pct(p)}%", _barra1(pct(p)), None, nota) for f, p, nota in datos]
        tablas.append(_tabla_top(ico, titulo, color, items, n_top, chip, real))

    def de(fuente, clave, siempre_mas=False):
        """[(partido, probabilidad, nota)]: «más de» o «menos de» según el selector (siempre «más» en los mercados de sí/no)."""
        out = []
        for f in filas:
            d = (f.get(fuente) or {}).get(clave)
            if d:
                out.append((f, d["mas"] if (siempre_mas or mas) else d["menos"], f'esperado {d["esperado"]:.1f}' if "esperado" in d
                            else f'típico {d["tipico"]:.0f}' if "tipico" in d else ""))
        return out
    for clave, titulo, ico, color in (("corners", "Córners", "🚩", "#0d9488"), ("tarjetas", "Tarjetas (amarillas y rojas)", "🟨", "#ca8a04"),
                                      ("tp", "Remates al arco", "🎯", "#7c3aed"), ("atajadas", "Atajadas de los arqueros", "🧤", "#0f766e"),
                                      ("tiros", "Remates totales", "👟", "#db2777")):
        agregar(ico, titulo, color, de("m", clave), f"{dirx} {_CONTEO_DIA[clave]:g}", conteo(clave))
    if any(f.get("x") for f in filas):
        agregar("⛔", "Fueras de juego", "#0284c7", de("x", "fj"), f"{dirx} {_FJ_REF[1]:g}")
    sn = "Sí" if mas else "No"   # en los mercados de sí/no, «Más de» = Sí y «Menos de» = No
    for clave, titulo, ico, color, tramo in (("g1", "¿Gol en el 1.er tiempo?", "1️⃣", "#16a34a", lambda m: m <= 45),
                                             ("g2", "¿Gol en el 2.º tiempo?", "2️⃣", "#8b5cf6", lambda m: m > 45)):
        agregar(ico, titulo, color, de("m", clave), sn, gol(tramo))
    if any(f.get("x") for f in filas):
        agregar("⚡", f"¿Gol antes del min. {_MIN_TEMPRANO}?", "#e11d48", de("x", "temprano"), sn, gol(lambda m: m < _MIN_TEMPRANO))
        agregar("⏳", f"¿Gol desde el min. {_MIN_TARDIO}?", "#9333ea", de("x", "tardio"), sn, gol(lambda m: m >= _MIN_TARDIO))
    return f'<div class="cr-tabs">{"".join(tablas)}</div>' if tablas else ""


_DIAS_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MESES_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def _fecha_larga(d):
    """«Martes 1 de diciembre» (sin depender del idioma del servidor)."""
    return f"{_DIAS_ES[d.weekday()].capitalize()} {d.day} de {_MESES_ES[d.month - 1]}"


def _alternar_abierto(pid):
    ab = st.session_state.setdefault("fut_px_abiertos", set())
    ab.symmetric_difference_update({pid})
    st.session_state.get("fut_px_sim", {}).pop(pid, None)      # la simulación vive mientras el análisis esté abierto
    hechos = st.session_state.get("fut_px_pr_vivo") or {}
    for k in [k for k in hechos if k[0] == pid]:     # el análisis en vivo guardado: al cerrar se olvida, al abrir se calcula de nuevo
        del hechos[k]


def _semilla():
    import random
    return random.SystemRandom().randrange(1, 2 ** 31)


def _alternar_sim(pid):
    """«🎲 Simular partido»: lo abre con una semilla nueva o lo cierra. {id del partido: semilla} en la sesión."""
    sims = st.session_state.setdefault("fut_px_sim", {})
    if pid in sims:
        del sims[pid]
    else:
        sims[pid] = _semilla()


def _otra_sim(pid):
    """«Simular otro partido»: otra semilla, mismos datos."""
    st.session_state.setdefault("fut_px_sim", {})[pid] = _semilla()


def _simulacion(f, p, picks):
    """El partido simulado (football_simulador) con los datos del análisis ya calculado (se recuerdan 10 min: no se vuelve a pedir nada a ESPN).
    None si no se pudo; la pantalla sigue igual."""
    semilla = st.session_state.get("fut_px_sim", {}).get(p["id"])
    if semilla is None:
        return None
    import football_simulador as fsim
    try:
        try:
            pr = _calcular_cache(f["t"], p, f.get("espn_ana") or f["espn"], picks, _clave(f["t"], p))
        except _Incompleto as parcial:
            pr = parcial.pr
        if not pr:
            return None
        with st.spinner("Jugando el partido…"):
            return fsim.simular(p, pr, semilla)
    except Exception:  # noqa: BLE001
        log.exception("simulación: no se pudo simular %s", p["id"])
        st.warning("No se pudo simular este partido ahora.")
        return None


def _alternar_box(pid):
    st.session_state.setdefault("fut_px_box", set()).symmetric_difference_update({pid})


def _box_vivo(espn, pid, liga):
    """Box del partido en juego (va en su propio fragmento: se refresca solo cada 30 s sin redibujar la fila)."""
    import box_vivo
    box_vivo.futbol(espn, pid, f"fut_{pid}", liga)


def _competiciones():
    """{nombre: código ESPN} de todas las ligas y copas de la cartelera."""
    return {**fl.ESPN_LIGA, **{k: v for k, v in EXTRA_COMPETICIONES.items() if v not in fl.ESPN_LIGA.values()}}


def _cartelera(dias, bajar=_dia_espn):
    """[(nombre de liga, código ESPN, partido)] de esos días, en todas las ligas y copas. Las de _DE_FOTMOB, con su calendario de FotMob
    (no en «En vivo»: FotMob no da el partido en juego)."""
    ligas, todo = _competiciones(), _calendarios(dias, bajar=bajar)
    for espn in ligas.values():
        if espn not in todo and espn not in _SIN_CALENDARIO | _DE_FOTMOB and espn not in _LIGA_ID.values():   # competición nueva, sin número
            try:
                todo.update(_calendarios(dias, espn, bajar))
            except Exception:  # noqa: BLE001
                pass
    if bajar is not _dia_vivo:
        todo.update(_cartelera_fotmob(dias, ligas.values()))
    return [(n, espn, p) for n, espn in ligas.items() for p in todo.get(espn, [])]


def _partidos_de_todas(dia):
    """Los partidos por jugar de ese día. ESPN reparte los días con la hora de Nueva York, que va detrás de la nuestra: los de la
    madrugada salen en el día anterior."""
    return [(n, espn, p) for n, espn, p in _cartelera(tuple(f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0)))
            if p["estado"] == "pre" and p["fecha"] and pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).date() == dia]


def _ya_empezados(dia):
    """(en juego, terminados) de los partidos de ese día, con la misma cartelera guardada que «Hoy» (no pide nada nuevo). En juego, sin
    las ligas de FotMob: no salen en «En vivo»."""
    vivos = terminados = 0
    for _, espn, p in _cartelera(tuple(f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0))):
        if p["fecha"] and pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).date() == dia:
            vivos += p["estado"] == "in" and espn not in _DE_FOTMOB
            terminados += p["estado"] == "post"
    return vivos, terminados


def _ir_a_vivo():
    st.session_state["fut_prox_dia"] = "🔴 En vivo"


def _aviso_sin_partidos(dia, cuando, acciones):
    """El aviso de «Hoy» o «Mañana» sin partidos por jugar. Si es porque los de hoy ya empezaron, lo dice con cuántos van y pone un botón
    a «En vivo» (14 dic 2026: con todo empezado, «Hoy» parecía vacío, como si se hubiera borrado)."""
    vivos = terminados = 0
    if cuando == "Hoy":
        try:
            vivos, terminados = _ya_empezados(dia)
        except Exception:  # noqa: BLE001 - sin esto queda el aviso de siempre
            log.exception("cartelera: no se pudieron contar los partidos ya empezados")
    if not (vivos or terminados):
        return "No quedan partidos por jugar ese día en las competiciones disponibles."
    if vivos:
        acciones.button(":material/sensors: Ver en vivo", key="fut_px_ir_vivo", on_click=_ir_a_vivo,
                        help="Los partidos que se están jugando, con su análisis de antes del partido.")
    jugando = f"{vivos} se {'está' if vivos == 1 else 'están'} jugando (míralos en «En vivo»)" if vivos else ""
    fin = f"{terminados} {'terminó' if terminados == 1 else 'terminaron'}" if terminados else ""
    if not vivos:
        return f"Ya no quedan partidos por jugar hoy: {fin} y su resumen está aquí abajo."
    return "Ya empezaron todos los partidos de hoy: " + " y ".join(x for x in (jugando, fin) if x) + "."


def _partidos_en_vivo(dia):
    """Los partidos que se están jugando AHORA. Primero se mira el calendario guardado (10 min) y solo se refrescan los días con algún
    partido ya empezado o a punto de empezar."""
    ahora, dias = pd.Timestamp.now(tz="UTC"), []
    for d in (f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0)):
        for _, _, p in _cartelera((d,)):
            ini = pd.to_datetime(p["fecha"], utc=True) if p["estado"] == "pre" and p["fecha"] else None
            if p["estado"] == "in" or (ini is not None and ini - pd.Timedelta(minutes=10) <= ahora <= ini + pd.Timedelta(hours=3)):
                dias.append(d)
                break
    out = []
    for n, espn, p in _cartelera(tuple(dias), _dia_vivo) if dias else []:
        if p["estado"] != "in":
            continue
        previa = _PREVIA.get(p["id"])
        if previa:   # mismas cuotas y líneas de antes del partido: el análisis no cambia al empezar
            p.update(previa)
        p["previa_ok"] = bool(previa)
        out.append((n, espn, p))
    return out


def _cuotas_html(p):
    """Franja con las cuotas 1X2 (local, empate, visita) para la parte alta del análisis desplegado; '' si ESPN no las publica."""
    ml = (p.get("cuotas") or {}).get("ml") or {}
    cl, cv, ce = ml.get("local"), ml.get("visita"), ml.get("empate")
    if not (cl or cv or ce):
        return ""

    def c(rot, v, fav=False):
        return f'<span class="cr-cu{" fav" if fav else ""}"><small>{_e(rot)}</small><b>{v:.2f}</b></span>' if v else ""
    return ('<div class="cr-cuotas"><em>Cuotas</em>' + c(p["local"]["abbr"], cl, bool(cl and cv and cl < cv)) + c("Empate", ce)
            + c(p["visita"]["abbr"], cv, bool(cl and cv and cv < cl)) + "</div>")


# el emoji con que empiezan los títulos de los recuadros y de las secciones, y el de las rachas: se quita solo al mostrarlos (lo guardado no
# cambia; _RE_RECUADRO y _marcar_lineas siguen leyendo los títulos como siempre)
_RE_ICONO = re.compile(r'(<div class="pr-t [^"]*"><small>|<details class="plg[^"]*"><summary>|<span class="mj-x"[^>]*>|<span class="pr-fin rac[^"]*">)'
                       r'[\U0001F000-\U0001FAFF\u2600-\u26FF\u2B50]\uFE0F?\s*')


def _sin_iconos(html):
    return _RE_ICONO.sub(r"\1", html)


def _analisis_html(p, html):
    """El análisis completo, como se ve dentro de la tarjeta del partido."""
    return f'<div class="cr-ana"><details class="gm" open><summary>{_cuotas_html(p)}</summary><div class="gm-b">{_sin_iconos(html)}</div></details></div>'


_RE_RECUADRO = re.compile(r'<div class="pr-t [^"]*"><small>(.*?)</small><b>(.*?)</b>', re.S)
_RE_TABLA = re.compile(r'<div class="pr-tiles">(.*?)</div><div class="cx cxp">', re.S)
_RE_DATOS = re.compile(r'<strong>(\d+)%</strong>.*?<span class=pr-hx>([^<]*)</span>.*?<i>Cuota estimada[^<]*</i><span>([\d.]+)', re.S)
_RE_JUGADOR = re.compile(r'<span class="mj-n">([^<]*)</span><span class="mj-s">.*?(\d+\+ [^<]*)</span>', re.S)


_FIN_SIN_DATOS = {"p90": (0, 0), "tarjetas": 0, "corners": 0, "tp": 0, "tiros": 0, "faltas": 0, "tarjetas_eq": (0, 0), "tp_eq": (0, 0), "tiros_eq": (0, 0), "corners_eq": (0, 0),
                  "min": []}   # solo para reconocer cada línea


def _texto_racha(r, rl, liga):
    """(frase principal, frase del acierto) de una línea en racha: general, en su liga o en las dos. Con el % de acierto de esa semana y lo
    que pide su cuota para no perder."""
    pct = lambda x: f"{x['bien'] / x['n']:.0%}"      # noqa: E731
    partes = ([f"general {r['seg']} seguidas ({r['bien']} de {r['n']} · {pct(r)})"] if r else []) \
        + ([f"en {liga} {rl['seg']} seguidas ({rl['bien']} de {rl['n']} · {pct(rl)})"] if rl else [])
    base = r or rl
    sub = ""
    if base.get("pide"):
        sub = f"Esta semana acertó el {pct(base)}; su cuota pide {base['pide']:.0%}" + (": lo supera" if base["bien"] / base["n"] >= base["pide"] else ": no lo supera")
    return "🔥 Racha " + " y ".join(partes), sub


def _marcar_lineas(html, p, e=None, lineas=None, rachas=None, liga=None, rachas_liga=None):
    """Los recuadros guardados, con lo que pasó en cada línea: tarjetas, córners, total, tarjetas de un equipo, ambos anotan, doble
    oportunidad, empate no válido, 1.er tiempo, remates, remates a puerta, faltas (y hándicap y goles de un equipo, en los de antes del 5 de
    diciembre de 2026) y, si el partido está en el registro (`e`), cada jugador. En `lineas` (una lista) se apunta cada una con lo que decía su recuadro y lo que pasó."""
    fin, e = (_FIN_SIN_DATOS, {}) if rachas is not None else (p.get("fin") or {}, e or {})
    # con `rachas` ({línea: {seg, bien, n}}) no se marca lo que pasó, sino qué líneas del partido van en racha en la tabla «Las líneas que mejor van»

    def anotar(m, tabla, linea, ok, texto, que, x=None, eq=""):
        if rachas is not None:
            r, rl = rachas.get(linea), (rachas_liga or {}).get((liga, linea))
            if not r and not rl:
                return m[0]
            if lineas is not None:
                lineas.append({"linea": linea, "gen": r["seg"] if r else 0, "lig": rl["seg"] if rl else 0})
            texto, sub = _texto_racha(r, rl, liga)
            return (m[0] + _marca(None, texto, "pr-fin rac" + ("" if r else " lig"))
                    + (_marca(None, sub, "pr-fin rac2" + ("" if r else " lig")) if sub else ""))
        if lineas is not None and ok is not None:
            if x:      # un jugador: su pick trae la probabilidad
                prob, dice, cuota = x["conf"], "", 1 / (x["conf"] * fa._COMISION_J)
            else:
                sigue = m.string.find('<div class="pr-t ', m.end())
                d = _RE_DATOS.search(m.string, m.end(), sigue if sigue > 0 else len(m.string))
                prob, dice, cuota = (int(d[1]) / 100, d[2].replace(f"si {eq} ", "si el equipo elegido "), float(d[3])) if d else (None, "", None)
            lineas.append({"tabla": tabla, "linea": linea, "ok": ok, "que": que, "p": prob, "dice": dice, "cuota": cuota,
                           "pick": "sin pick" not in m[1].lower()})      # los recuadros «· sin pick» también se apuntan
        return m[0] + _marca(ok, texto, "pr-fin")
    hizo = None
    if e.get("jug_ok"):
        hizo = {(_e(x["nombre"]), _e(fa._minimo(x))): x for x in e["picks_l"] + e["picks_v"]}
    elif fin.get("jug"):      # partido simulado (football_simulador): los picks de jugadores que se pudieron comprobar
        hizo = {(_e(x["nombre"]), _e(x["texto"])): x for x in fin["jug"]}
    if hizo:

        def jugador(m):
            x = hizo.get((m[1], m[2]))
            if not x:
                return m[0]
            return anotar(m, "Jugadores", f"Jugador con {m[2]}", x["ok"],
                          "No jugó" if x["ok"] is None else f"Tuvo {x['real']:g}{' con su cambio' if x.get('cambio') else ''}", f"{m[1]}: {x['real'] or 0:g}", x)
        html = _RE_JUGADOR.sub(jugador, html)
    if not fin.get("p90"):
        return html
    a, b = fin["p90"]

    def marcar(m):
        sig = [str((p.get(k) or {}).get("abbr") or "") for k in ("local", "visita")]

        def reparto(n, par):      # « en total (BOU 4 · PLZ 3)»: lo que puso cada uno, si se sabe y suma lo mismo
            return f" ({sig[0]} {par[0]} · {sig[1]} {par[1]})".replace(" ", " ").replace(" ", " ", 1) if par and all(sig) and None not in par and sum(par) == n else ""
        rot, linea = m[1].lower(), re.sub(r"<[^>]+>", "", m[2]).strip()
        num = re.search(r"[+-]?\d+(\.\d+)?$", linea)
        local_ab = _e((p.get("local") or {}).get("abbr") or "")
        visita_ab = _e((p.get("visita") or {}).get("abbr") or "")      # puede faltar (registros viejos): entonces lo que no es el local es la visita

        def es_local(eq):      # True = local, False = visita, None = no se sabe de quién es (la sigla de la visita lleva « (V)» si es igual a la del local)
            if eq == local_ab:
                return True
            if not visita_ab:
                return False
            return False if eq in (visita_ab, visita_ab + " (V)") else None
        if "ambos anotan" in rot:
            return anotar(m, "Ambos anotan", linea, (a > 0 and b > 0) == linea.endswith("Sí"), f"Terminó {a}–{b}", "")
        if "doble oportunidad" in rot:
            if not linea.endswith(" o empate"):
                if " o " not in linea:
                    return m[0]
                return anotar(m, "Doble oportunidad", "Sin empate (12)", a != b, f"Terminó {a}–{b}", "")
            eq = linea[:-len(" o empate")].strip()
            loc = es_local(eq)
            if loc is None:
                return m[0]
            return anotar(m, "Doble oportunidad", "Local o empate (1X)" if loc else "Visita o empate (X2)", a >= b if loc else b >= a,
                          f"Terminó {a}–{b}", f"Con {eq}", eq=eq)
        if "empate no válido" in rot:      # empate: se devuelve lo apostado, ni acierto ni fallo
            eq = linea.rsplit(" gana", 1)[0].strip()
            loc = es_local(eq)
            if loc is None:
                return m[0]
            return anotar(m, "Empate no válido", "Gana el local" if loc else "Gana la visita", None if a == b else (a > b) == loc,
                          f"Terminó {a}–{b}" + (": se devuelve" if a == b else ""), f"Con {eq}", eq=eq)
        if not num:
            return m[0]
        x = float(num.group())
        mas = "Más" in linea
        eq = re.split("[▲▼]", linea[:num.start()])[0].strip()
        eq = re.sub(r"\s*\b(Más|Menos)\s*$", "", eq).strip()      # «▲ Más 3.5» o «Más 3.5»: línea del partido, sin equipo
        loc = es_local(eq) if eq else None
        if eq and loc is None:
            return m[0]
        if loc is None and any(k in rot for k in ("hándicap", "favorito", "goles de", "tarjetas de", "a puerta de", "remates totales de", "disparos por")):
            return m[0]       # línea de un equipo sin equipo reconocible
        suyos, otros = (a, b) if loc else (b, a)
        quien = (sig[0] if loc else sig[1]) or "El equipo"
        if "hándicap" in rot or "favorito" in rot:
            return anotar(m, "Hándicap", f"Hándicap {x:+g}", suyos - otros + x > 0, f"Terminó {a}–{b}", f"Con {eq}", eq=eq)
        if "goles de" in rot:
            return anotar(m, "Goles de un equipo", f"{'Local' if loc else 'Visita'} con {'más' if mas else 'menos'} de {x:g} goles", (suyos > x) == mas,
                          f"{quien} marcó {_pl(suyos, 'gol', 'goles')}", f"{eq}: {_pl(suyos, 'gol', 'goles')}", eq=eq)
        if "tarjetas de" in rot:      # antes que «tarjetas» (las del partido)
            n = (fin.get("tarjetas_eq") or (None, None))[0 if loc else 1]
            return m[0] if n is None else anotar(m, "Tarjetas de un equipo", f"Equipo con {'más' if mas else 'menos'} de {x:g} tarjetas",
                                                 (n > x) == mas, f"{quien} recibió {_pl(n, 'tarjeta', 'tarjetas')}", f"{eq}: {_pl(n, 'tarjeta', 'tarjetas')}", eq=eq)
        if "a puerta de" in rot:      # antes que «a puerta» (los del partido)
            n = (fin.get("tp_eq") or (None, None))[0 if loc else 1]
            return m[0] if n is None else anotar(m, "Remates a puerta de un equipo", f"Equipo con {'más' if mas else 'menos'} de {x:g} remates a puerta",
                                                 (n > x) == mas, f"{quien} hizo {_pl(n, 'remate a puerta', 'remates a puerta')}", f"{eq}: {_pl(n, 'remate a puerta', 'remates a puerta')}", eq=eq)
        if "remates totales de" in rot or "disparos por" in rot:      # antes que «remates» (los de los dos equipos juntos)
            n = (fin.get("tiros_eq") or (None, None))[0 if loc else 1]
            return m[0] if n is None else anotar(m, "Remates de un equipo", f"Equipo con {'más' if mas else 'menos'} de {x:g} remates",
                                                 (n > x) == mas, f"{quien} hizo {_pl(n, 'remate', 'remates')}", f"{eq}: {_pl(n, 'remate', 'remates')}", eq=eq)
        if "1.er tiempo" in rot:
            n = sum(x_ <= 45 for x_ in fin["min"]) if "min" in fin else None       # minutos de los goles: 45'+2' cuenta como 45
            return m[0] if n is None else anotar(m, "Goles del 1.er tiempo", f"{'Más' if mas else 'Menos'} de {x:g} goles al descanso",
                                                 (n > x) == mas, f"Al descanso, {_pl(n, 'gol', 'goles')}", _pl(n, "gol", "goles"))
        # «remates a puerta» antes que «remates»: el primero que aparezca en el título manda
        n, uno, varios = next((v for k, v in {"tarjetas": (fin.get("tarjetas"), "tarjeta", "tarjetas"), "córners": (fin.get("corners"), "córner", "córners"),
                                              "a puerta": (fin.get("tp"), "remate a puerta", "remates a puerta"),
                                              "remates": (fin.get("tiros"), "remate", "remates"), "faltas": (fin.get("faltas"), "falta", "faltas"),
                                              "total": (a + b, "gol", "goles")}.items() if k in rot), (None, "", ""))
        par = (a, b) if uno == "gol" else fin.get({"tarjeta": "tarjetas_eq", "córner": "corners_eq", "remate a puerta": "tp_eq", "remate": "tiros_eq"}.get(uno))
        return m[0] if n is None else anotar(m, varios.capitalize(), f"{'Más' if mas else 'Menos'} de {x:g} {varios}", (n > x) == mas,
                                             f"Hubo {_pl(n, uno, varios)} en total{reparto(n, par)}", _pl(n, uno, varios))
    return _RE_RECUADRO.sub(marcar, html)


def marcador_de(entradas):
    """Función (entrada, html) que marca el análisis de cada partido del registro. Los córners y las tarjetas salen de los resultados de ese
    día; si no están, se marca lo que depende del marcador."""
    dias = {d: _con_resultados(d) for d in {e.get("dia") for e in entradas if e.get("final")} if d}

    def marcar(e, html):
        f = e.get("final")
        fin = (dias.get(e.get("dia"), {}).get(e["id"]) or {}).get("fin") or (f and {"p90": [f["gl"], f["gv"]]})
        return _marcar_segura(_marcar_lineas(html, {"local": e["local"], "visita": e.get("visita"), "fin": fin}, e), e)
    return marcar


# ---------------------------------------------------------------------------
# «⭐ Lo más seguro contra este rival» en el Historial: si se dio lo que prometía el cuadro
# ---------------------------------------------------------------------------
_SEG_DESDE = "2026-12-13"     # desde ese día el registro recuerda los dos picks del cuadro (e["lineas"]["_segura"] y ["_segura_j"])
_SEG_DIAS_SIN_DATO = 3        # si a los tantos días del partido no hay con qué comprobar la línea, queda «sin dato» (no cuenta)
_RE_SIN_ICONO = re.compile(r"^\W+")
# un pick del cuadro guardado: (tipo, título, % que prometía). Si el cuadro no mostró pick («Hoy ninguna línea…»), no hay
_RE_SEG_CAJA = re.compile(r'<div class="fx-seg-c"><small>(Línea del partido|Jugador)</small>(?:(?!<div class="fx-seg-c">).)*?'
                          r'<strong>((?:(?!<i>|<div class="fx-seg-c">).)*)<i>(?:(?!<div class="fx-seg-c">).)*?'
                          r'<span class="fx-seg-pc"><b>(\d+)%</b>', re.S)
_SEG_EQUIPO = (("goles de ", "goles de un equipo"), ("tarjetas de ", "tarjetas de un equipo"),
               ("remates a puerta de ", "remates a puerta de un equipo"), ("remates de ", "remates totales de un equipo"))


def _sin_html(x):
    return _sin_e(re.sub(r"<[^>]+>", "", x or "")).strip()


def _rot_de_mercado(mercado, linea):
    """El título (en minúsculas y sin ícono) del recuadro del que sale una línea de «Lo más seguro»: «🎯 Remates a puerta del partido» →
    «pick remates a puerta». None si no se reconoce."""
    m = _RE_SIN_ICONO.sub("", mercado or "").lower()
    if m == "resultado del partido":
        return "pick empate no válido" if "empate no válido" in (linea or "").lower() else "pick doble oportunidad"
    fijos = {"goles del partido": "pick total", "goles del 1.er tiempo": "pick goles 1.er tiempo", "ambos anotan": "pick ambos anotan"}
    if m in fijos:
        return fijos[m]
    for ini, rot in _SEG_EQUIPO:
        if m.startswith(ini):
            return "pick " + rot
    return "pick " + m[:-len(" del partido")] if m.endswith(" del partido") else None


def _misma_linea(linea, val):
    """¿El recuadro (`val`, su <b>) tiene la misma línea que la guardada («Menos de 10.5», «Marca (más de 0.5)»)?"""
    d = re.search(r"\b(más|menos) de (\d+(?:\.\d+)?)", (linea or "").lower())
    if not d:
        return True
    t = re.search(r"\b(más|menos)\s+(\d+(?:\.\d+)?)$", _sin_html(val).lower())
    return bool(t) and t[1] == d[1] and float(t[2]) == float(d[2])


def _recuadro_de(tabla, mercado, linea):
    """(título, línea) del recuadro de la tabla guardada del que salió la línea de «Lo más seguro»; None si no está."""
    quiere = _rot_de_mercado(mercado, linea)
    for m in fa._RE_RECUADRO_SEG.finditer(tabla or "") if quiere else ():
        if _RE_SIN_ICONO.sub("", _sin_html(m[1])).lower() == quiere and _misma_linea(linea, m[2]):
            return m[1], m[2]
    return None


def _segura_guardada(clave, e):
    """«segura» de un partido guardado antes de que se guardara (desde el 13 dic 2026): los dos picks del cuadro salen de lo que recordaba
    el registro (e["lineas"]), el % que prometía de la tarjeta guardada y el recuadro de la línea, de su tabla. Solo los que el cuadro
    guardado de verdad mostró: lo recordado puede ser de una vista anterior. None si no queda ninguno."""
    vl = e.get("lineas") or {}
    s_l, s_j = vl.get("_segura"), vl.get("_segura_j")
    if not (s_l or s_j):
        return None
    h = (freg._leer_vista(clave) or {}).get("html") or ""
    caja = {rot: (_sin_html(tit), int(pc) / 100) for rot, tit, pc in _RE_SEG_CAJA.findall(h)}
    out = {"linea": None, "jugador": None}
    tit, conf = caja.get("Línea del partido", ("", None))
    if isinstance(s_l, list) and len(s_l) == 2 and tit == str(s_l[1]).strip():
        x = out["linea"] = {"mercado": s_l[0], "linea": s_l[1], "conf": conf, "ok": None, "real": None}
        r = _recuadro_de((_RE_TABLA.search(h) or ("", ""))[1], *s_l)
        if r:
            x["rot"], x["val"] = r
    tit, conf = caja.get("Jugador", ("", None))
    if isinstance(s_j, list) and len(s_j) == 3 and tit:
        for lado in ("l", "v"):
            pk = next((pk for pk in e.get("picks_" + lado) or [] if [str(pk.get("k")), pk.get("stat"), pk.get("linea")] == [str(s_j[0]), s_j[1], s_j[2]]), None)
            if pk and tit == f'{pk.get("nombre")} · {fa._minimo(pk)}':
                out["jugador"] = {"nombre": pk.get("nombre"), "k": str(pk.get("k")), "stat": pk.get("stat"), "texto": pk.get("texto"),
                                  "linea": pk.get("linea"), "minimo": fa._minimo(pk), "lado": lado, "conf": conf, "p": pk.get("conf"),
                                  "ok": pk.get("ok"), "real": pk.get("real"), "cambio": pk.get("cambio")}
                break
    return out if out["linea"] or out["jugador"] else None


def _evaluar_linea_segura(x, e, fin):
    """(acertó, qué pasó) de la línea de «Lo más seguro», marcada igual que su recuadro (_marcar_lineas); acertó None si se devuelve.
    None si aún no hay con qué comprobarla."""
    if not x.get("rot") or not fin:
        return None
    recuadro, lineas = f'<div class="pr-t med"><small>{x["rot"]}</small><b>{x.get("val") or ""}</b>', []
    hecho = _marcar_lineas(recuadro, {"local": e["local"], "visita": e.get("visita"), "fin": fin}, None, lineas)
    if hecho == recuadro:
        return None
    return (lineas[0]["ok"] if lineas else None), _sin_html(hecho[len(recuadro):]).lstrip("✓✗ ")


def resolver_segura(reg):
    """Completa «segura» en los partidos guardados desde el 13 dic que no la tienen y marca si se dio la línea de los que ya terminaron
    (el jugador lo marca football_registro con los demás picks de jugadores). True si cambió algo (hay que guardar)."""
    cambio, dias, hoy = False, {}, pd.Timestamp.now(tz=ZONA).date()
    for clave, e in reg.items():
        if not isinstance(e, dict):
            continue
        if "segura" not in e and str(e.get("dia") or "") >= _SEG_DESDE:
            e["segura"], cambio = _segura_guardada(clave, e), True
        x = (e.get("segura") or {}).get("linea")
        f = e.get("final")
        if not x or not f or e.get("anulado") or x.get("ok") is not None or x.get("nulo") or x.get("nd"):
            continue
        if not x.get("rot") and not x.get("buscado"):      # su recuadro no tenía botón «Ver»: se busca en la tabla guardada
            r = _recuadro_de((_RE_TABLA.search((freg._leer_vista(clave) or {}).get("html") or "") or ("", ""))[1], x.get("mercado"), x.get("linea"))
            x["buscado"], cambio = True, True
            if r:
                x["rot"], x["val"] = r
        dia = e.get("dia")
        if dia not in dias:
            dias[dia] = _con_resultados(dia) if dia else {}
        fin = (dias[dia].get(e["id"]) or {}).get("fin") or {"p90": [f["gl"], f["gv"]]}
        r = _evaluar_linea_segura(x, e, fin)
        if r:
            x["ok"], x["real"] = r
            x["nulo"] = r[0] is None
            cambio = True
        elif dia and (hoy - pd.Timestamp(dia).date()).days >= _SEG_DIAS_SIN_DATO:
            x["nd"], cambio = True, True
    return cambio


def _marcar_segura(html, e):
    """En el cuadro «Lo más seguro» de la tarjeta guardada, lo que pasó con cada pick (debajo de «Línea del partido» y «Jugador»)."""
    s = e.get("segura") or {}
    for tipo, rot in (("linea", "Línea del partido"), ("jugador", "Jugador")):
        r = freg.texto_segura(tipo, s.get(tipo), e)
        if r is None:
            continue
        ok, texto = r
        marca = (f'<span class="fx-seg-r{"" if ok is None else " si" if ok else " no"}">'
                 f'{"" if ok is None else "✓ " if ok else "✗ "}{_e(texto)}</span>')
        ini = f'<div class="fx-seg-c"><small>{rot}</small>'
        html = html.replace(ini, ini + marca, 1)
    return html


def _hueco_analisis(pid):
    """El único lugar de la tarjeta donde se dibuja el análisis. Se reserva antes de cualquier espera: si la página se interrumpe y se
    vuelve a dibujar, el análisis nuevo cae en el mismo sitio y reemplaza al anterior en vez de salir debajo. Su clave («fut_prox_fila_»)
    conserva los estilos del análisis; el CSS de la cartelera le quita el aspecto de tarjeta propia."""
    return st.container(key=f"fut_prox_fila_{pid}")      # el .empty() va al dibujar: aquí borraría el análisis mientras se simula


def _abrir_analisis(p, liga_n, espn, t, picks, dia, espn_ana=None, hueco=None):
    """Análisis completo de un partido (el mismo de «Próximos»): bajas, picks, cuotas, simulación.
    Se dibuja DENTRO de la tarjeta de la fila (quien llama ya está en su contenedor): la tarjeta crece hacia abajo."""
    hora, liga_ana = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).strftime("%H:%M"), espn_ana or espn
    if p["id"] not in fa.VISTAS:
        try:
            fa.VISTAS[p["id"]] = freg.lineas_vistas(espn, p["id"])
        except Exception:  # noqa: BLE001
            log.exception("cartelera: no se pudieron leer las líneas ya mostradas de %s", p["id"])
    hueco = _hueco_analisis(p["id"]) if hueco is None else hueco
    hueco = hueco.empty()
    with st.spinner("Analizando el partido…"):

        def mostrar(pr):
            html, vista = _vista_analisis(p, pr, liga_n)
            hueco.markdown(vista, unsafe_allow_html=True)
            return html
        try:
            with _hilos(1) as ex:
                todo = ex.submit(_calcular_cache, t, p, liga_ana, picks, _clave(t, p))
                if picks and not wait([todo], timeout=0.3).done:   # los jugadores tardan unos segundos: mientras, lo demás
                    previo = _calcular(t, p, liga_ana, False)
                    # con bajas se espera: descuentan goles según lo que aporta cada jugador y los porcentajes cambiarían a la vista
                    if previo and not (previo["bajas_l"] or previo["bajas_v"]):
                        previo["en_camino"] = True
                        if not todo.done():
                            mostrar(previo)
                try:
                    pr = todo.result()
                except _Incompleto as parcial:
                    pr = parcial.pr
            cuerpo = mostrar(pr) if pr else None
        except Exception:  # noqa: BLE001
            log.exception("cartelera: no se pudo analizar %s", p["id"])
            cuerpo = None
    if not cuerpo:
        hueco.warning("No se pudo analizar este partido ahora (falta historial o falló la descarga de ESPN).")
        return None
    if p.get("estado") in ("in", "post"):   # en vivo o recién terminado: el análisis de antes del partido, sin registrarlo como nuevo
        return pr
    try:   # queda en el historial, como en la pantalla de una sola liga
        freg.registrar(espn, liga_n, [p], {p["id"]: pr}, {p["id"]: {"cab": fa.cabecera(p, hora), "html": cuerpo}}, dia)
    except Exception:  # noqa: BLE001
        log.exception("cartelera: no se pudo registrar en el historial")
    return pr


def _resumen_racha(js):
    """Lo que se muestra de una línea en racha: seguidas, aciertos de los que salió y el acierto que pide su cuota media (como en la tabla)."""
    cu = [j["cuota"] for j in js if j.get("cuota")]
    return {"seg": _seguidas(js), "bien": _aciertos_de(js), "n": len(js), "pide": len(cu) / sum(cu) if cu else None}


@st.cache_data(ttl=600, show_spinner=False, max_entries=150)
def _rachas_datos(dia_txt):
    """(general, por liga): {línea: resumen} y {(liga, línea): resumen} de las líneas que van en racha esta semana (mismo criterio que _rachas: salió al
    menos _MIN_RACHA veces y acertó _MIN_RACHA o más seguidas). Cada una se mira por separado: una línea puede ir en racha en todas las ligas
    juntas, solo dentro de una liga, o en las dos cosas. ({}, {}) si todavía no hay bastantes resultados."""
    partidos = _con_resultados(dia_txt)
    reg = freg.resolver_y_guardar(freg.cargar())
    jugadas = _jugadas(dia_txt, partidos, reg)
    general, por_liga = {}, {}
    for j in jugadas:
        general.setdefault(j["linea"], []).append(j)
        if j.get("liga"):
            por_liga.setdefault((j["liga"], j["linea"]), []).append(j)
    en_racha = lambda js: len(js) >= _MIN_RACHA and _seguidas(js) >= _MIN_RACHA     # noqa: E731
    return ({k: _resumen_racha(js) for k, js in general.items() if en_racha(js)},
            {k: _resumen_racha(js) for k, js in por_liga.items() if en_racha(js)})


def _rachas_vigentes(dia_txt):
    return _rachas_datos(dia_txt)[0]


def _rachas_ligas(dia_txt):
    return _rachas_datos(dia_txt)[1]


_MEMO_RACHA: dict = {}      # dia -> (momento, resultado): se recalcula cada 20 s (3 s si salió vacío: puede que aún no se hayan guardado las líneas del día)


def _racha_por_partido(dia_txt):
    """{id del partido: {"gen": [(línea, seguidas)], "lig": [(línea, seguidas)]}} de los partidos de ese día con alguna línea en racha en su
    tabla guardada: la racha general y la de su propia liga. {} si no hay rachas o todavía no se guardaron las líneas del día. Es un extra:
    si algo falla, {}."""
    hit = _MEMO_RACHA.get(dia_txt)
    if hit and time.time() - hit[0] < (20 if hit[1] else 3):
        return hit[1]
    out = {}
    try:
        general, por_liga = _rachas_datos(f"{_hoy():%Y-%m-%d}")
        if general or por_liga:
            for pid, d in freg.leer_lineas(dia_txt).items():
                if d.get("local") and d.get("visita"):
                    marcadas = []
                    _marcar_lineas(_tabla_guardada(d), {"local": d["local"], "visita": d["visita"]}, rachas=general, lineas=marcadas,
                                   liga=d.get("liga"), rachas_liga=por_liga)
                    if marcadas:
                        out[pid] = {"gen": [(x["linea"], x["gen"]) for x in marcadas if x["gen"]],
                                    "lig": [(x["linea"], x["lig"]) for x in marcadas if x["lig"]]}
    except Exception:  # noqa: BLE001
        log.exception("cartelera: no se pudieron buscar los partidos con líneas en racha")
        out = {}
    _MEMO_RACHA[dia_txt] = (time.time(), out)
    return out


def _punto_racha(racha):
    """Los puntos de una fila de la cartelera: naranja = línea en racha general; verde azulado = en racha dentro de su liga. El detalle sale
    al pasar el mouse. \"\" sin racha."""
    out = ""
    for clave, clase, rotulo in (("gen", "", "Racha general"), ("lig", " rl", "Racha en esta liga")):
        lineas = (racha or {}).get(clave)
        if lineas:
            texto = f"{rotulo}: " + " · ".join(f"{linea} ({seg} seguidas)" for linea, seg in sorted(lineas, key=lambda x: -x[1])[:4])
            out += f'<i class="rdot{clase}" title="{_e(texto)}" aria-label="{_e(texto)}"></i>'
    return out


def _con_rachas(html, p, liga=None):
    """El análisis con las líneas que van en racha marcadas. Es un extra: si algo falla, se ve igual que antes."""
    try:
        general, por_liga = _rachas_datos(f"{_hoy():%Y-%m-%d}")
        return _marcar_lineas(html, p, rachas=general, liga=liga, rachas_liga=por_liga) if general or por_liga else html
    except Exception:  # noqa: BLE001
        log.exception("cartelera: no se pudieron marcar las líneas en racha")
        return html


def _vista_analisis(p, pr, liga=None):
    """(HTML del análisis, cómo se muestra). Con el partido en juego los recuadros llevan la franja «en vivo» (football_analisis); ya
    terminado, cada línea marcada con lo que pasó, como en «Líneas guardadas». El partido simulado («Simular
    partido») no marca nada aquí: solo se ve en su box score (football_simulador)."""
    html = fa.pronostico_html(p, pr)
    return html, _analisis_html(p, _marcar_lineas(html, p) if p.get("estado") == "post" else _con_rachas(html, p, liga))


_EN_JUEGO = ("estado", "gl", "gv", "reloj", "detalle", "fin", "vivo")      # lo que cambia mientras se juega


def _al_dia(p, espn, dia):
    """El partido `p` con el marcador de ahora. Lo de _EN_JUEGO sale del mismo marcador que pide «En vivo» (guardado 30 s: una consulta
    para todos); lo demás (equipos, cuotas y líneas de antes del partido) queda igual, así el análisis no cambia. Si ESPN no responde,
    `p` tal cual. Uno que ya terminó se recuerda en la sesión y no se vuelve a pedir."""
    terminados = st.session_state.setdefault("fut_px_terminados", {})
    if p["id"] in terminados:
        return terminados[p["id"]]
    liga, ahora = "all" if espn in _LIGA_ID.values() else espn, None
    try:
        for d in (f"{dia + timedelta(days=k):%Y%m%d}" for k in (-1, 0)):
            if any(x["id"] == p["id"] for x in _calendarios((d,), liga).get(espn, [])):    # su día en ESPN (calendario guardado 10 min)
                ahora = next((x for x in _calendarios((d,), liga, _dia_vivo).get(espn, []) if x["id"] == p["id"]), None)
                break
    except Exception:  # noqa: BLE001
        log.exception("en vivo: no se pudo leer el marcador de %s", p["id"])
    if not ahora:
        return p
    p = {**p, **{k: ahora.get(k) for k in _EN_JUEGO}}
    if p["estado"] == "post":
        terminados[p["id"]] = p
    return p


def _cabecera_viva(f, dia):
    """La fila de un partido en juego con el análisis abierto, en su propio fragmento (cada 30 s): el marcador y el minuto, al día como los
    recuadros de debajo."""
    st.markdown(_fila_cartelera(_al_dia(f["p"], f["espn"], dia), f["hora"].strftime("%H:%M"), f["liga"], f["espn"], f["sim"], True,
                                f["cargando"], _racha_por_partido(f"{dia:%Y-%m-%d}").get(f["p"]["id"])), unsafe_allow_html=True)


def _analisis_en_vivo(f, picks, dia):
    """El análisis abierto de un partido en juego. Va en su propio fragmento, que se repite cada 30 s: vuelve a leer el marcador y redibuja
    los recuadros con el minuto y lo que va. El análisis se calcula una vez y se guarda en la sesión (así cada vuelta no pide nada más a
    ESPN); al cerrarlo se olvida (_alternar_abierto)."""
    p, clave = _al_dia(f["p"], f["espn"], dia), (f["p"]["id"], bool(picks))
    hechos = st.session_state.setdefault("fut_px_pr_vivo", {})
    if clave not in hechos:     # None si no se pudo: no se reintenta cada 30 s (cerrar y abrir lo reintenta)
        hechos[clave] = _abrir_analisis(p, f["liga"], f["espn"], f["t"], picks, dia, f.get("espn_ana"))
        return
    caja = st.container(key=f"fut_prox_fila_{p['id']}")
    if hechos[clave] is None:
        caja.warning("No se pudo analizar este partido ahora (falta historial o falló la descarga de ESPN).")
    else:
        caja.markdown(_vista_analisis(p, hechos[clave], f["liga"])[1], unsafe_allow_html=True)


# Lo que tarda (historial de las ligas, lista de equipos de «Líneas») se pide por detrás: la página sale enseguida con los partidos y
# las simulaciones se suman solas cuando llegan.
_FONDO = ThreadPoolExecutor(8, thread_name_prefix="proximos")
_TAREAS: dict = {}   # clave -> tarea en marcha (la comparten todas las sesiones)
_FALLOS: dict = {}   # clave -> momento en que no se pudo cargar: no se insiste en 2 minutos


def _lo_que_este(tareas, espera):
    """({clave: resultado}, [claves que siguen cargando]) tras esperar como mucho `espera` segundos. `tareas` = {clave: función}; cada
    función debe recordar su resultado: si termina después, la próxima vez responde al instante."""
    def lanzar(clave, fn):
        def fin(f):
            if f.exception() or f.result() is None:
                _FALLOS[clave] = time.time()
            _TAREAS.pop(clave, None)
        f = _TAREAS.get(clave)
        if f is None:
            f = _TAREAS[clave] = _FONDO.submit(fn)
            f.add_done_callback(fin)
        return f
    marcha = {c: lanzar(c, fn) for c, fn in tareas.items() if time.time() - _FALLOS.get(c, 0) > 120}
    wait(marcha.values(), timeout=espera if _HAY_FRAGMENTOS else None)   # sin fragmentos la página no se completa sola: se espera
    listo = {c: None if f.exception() else f.result() for c, f in marcha.items() if f.done()}
    return listo, [c for c in marcha if c not in listo]


def _ligas_de(crudos):
    """Las ligas cuyo historial hace falta para simular esos partidos (en las copas nacionales, las de ese país)."""
    claves = {n for n, _, _ in crudos if n in fl.ESPN_LIGA or n in football_espn.TORNEOS_ESPN}
    return sorted(claves | {x for _, espn, _ in crudos for x in COPA_LIGAS.get(espn, [])})


def _preparar(clave):
    """Historial de una liga, con los escudos e ids de sus equipos ya guardados."""
    import football as fb   # aquí dentro: football importa este módulo
    lg = fb._liga_defecto(clave)
    if lg is not None:
        try:
            fl._equipos_liga(_actuales(lg.t), fl.ESPN_LIGA.get(clave))
        except Exception:  # noqa: BLE001
            pass
    return lg


def precalentar():
    """Al arrancar el servidor: deja listos los partidos de hoy y el historial de sus ligas, para que la primera visita no espere."""
    import football as fb   # aquí dentro: football importa este módulo
    crudos = _partidos_de_todas(_hoy())
    claves = _ligas_de(crudos)
    _lo_que_este({c: partial(_preparar, c) for c in claves if c not in football_espn.TODAS}, None)
    for c in claves:   # las de ESPN pasan al frente de su propia cola
        if c in football_espn.TODAS:
            fb._liga_defecto(c)
    try:   # y los partidos oficiales de cada equipo de hoy (rachas), por detrás
        for _, _, p in crudos:
            for lado in ("local", "visita"):
                fr.oficiales_ya(p[lado].get("espn_id"), pd.to_datetime(p["fecha"], utc=True))
    except Exception:  # noqa: BLE001
        log.exception("precalentar: no se pudieron pedir las agendas de los equipos")


def _esperar_datos(grupos):
    """Cada 2 s mira si terminó de llegar alguno de los `grupos` (funciones que dicen si aún falta) y entonces vuelve a dibujar la pantalla."""
    if not _HAY_FRAGMENTOS:
        return

    @_fragmento(run_every=2)
    def mirar():
        if not all(falta() for falta in grupos):
            st.rerun()
    mirar()


_ESPERA = "Cargando los datos de esta liga: se activa solo en unos segundos."


@_fragmento
def _fila_partido(f, picks, dia):
    """Una fila de la cartelera. Va en un fragmento: abrir o cerrar el análisis vuelve a dibujar SOLO esta tarjeta,
    no toda la pantalla (calendario, tablas, filtros y las demás filas se quedan como están)."""
    if _HAY_FRAGMENTOS and st.session_state.pop("fut_px_ir_full", False):
        st.rerun()   # «Abrir en Líneas»: aquí sí hace falta recargar todo para cambiar de pestaña
    p = f["p"]
    abierto = p["id"] in st.session_state.setdefault("fut_px_abiertos", set())
    # análisis abierto de un partido en juego: la fila y los recuadros se redibujan solos cada 30 s con el marcador de ahora
    en_juego = abierto and f["t"] is not None and p.get("estado") == "in" and _HAY_FRAGMENTOS
    with st.container(key=f"fut_px_fila_{p['id']}"):
        c_info, c_bot = st.columns([8, 1.3], vertical_alignment="center", gap="small")
        if en_juego:
            with c_info:
                st.fragment(run_every=30)(_cabecera_viva)(f, dia)
        else:
            c_info.markdown(_fila_cartelera(p, f["hora"].strftime("%H:%M"), f["liga"], f["espn"], f["sim"], abierto, f["cargando"],
                                            _racha_por_partido(f"{dia:%Y-%m-%d}").get(p["id"])), unsafe_allow_html=True)
        botones = c_bot.container(key=f"fut_px_bot_{p['id']}")
        botones.button("Cerrar análisis" if abierto else "Ver análisis", key=f"fut_px_ab_{p['id']}",
                       on_click=_alternar_abierto, args=(p["id"],), use_container_width=True, disabled=f["t"] is None,
                       help=None if f["t"] is not None else _ESPERA if f["cargando"]
                       else "Esta competición solo tiene calendario: no hay historial para analizarla.")
        analizable = bool(p["local"]["id"] and p["visita"]["id"])
        botones.button("Abrir en Líneas", key=f"fut_px_lin_{p['id']}", disabled=not analizable,
                       on_click=_a_lineas, args=(p["local"]["id"], p["visita"]["id"], _linea_total(p)), use_container_width=True,
                       help="Carga estos dos equipos y la línea de total de goles en «Líneas»." if analizable
                       else _ESPERA if f["cargando"] or f["sin_mapas"] else "Estos equipos no están en la lista de Líneas.")
        # «🎲 Simular partido»: solo con el análisis abierto y antes de que empiece (en vivo y terminado ya hay datos reales)
        puede_sim = abierto and f["t"] is not None and p.get("estado") not in ("in", "post")
        sim_on = puede_sim and p["id"] in st.session_state.get("fut_px_sim", {})
        if puede_sim:
            botones.button("Cerrar simulación" if sim_on else "🎲 Simular partido", key=f"fut_px_sim_{p['id']}", on_click=_alternar_sim,
                           args=(p["id"],), use_container_width=True, type="primary" if not sim_on else "secondary",
                           help="Juega el partido minuto a minuto con los datos de este análisis y abre su box score.")
        zona = st.container()      # avisos y marcador de la simulación (y el box en vivo): siempre encima, sin mover el análisis de su sitio
        hueco = _hueco_analisis(p["id"]) if abierto and f["t"] is not None and not en_juego else None
        with zona:
            sim = _simulacion(f, p, picks) if sim_on else None
        box = p.get("estado") == "in" and p["id"] in st.session_state.get("fut_px_box", set())
        if p.get("estado") == "in":
            botones.button("Cerrar box" if box else "Box en vivo", key=f"fut_px_box_{p['id']}", on_click=_alternar_box, args=(p["id"],),
                           use_container_width=True, help="Marcador, goles, jugadores y estadísticas del partido, al día cada 30 segundos.")
        if box:
            with zona:
                if _HAY_FRAGMENTOS:
                    st.fragment(run_every=30)(_box_vivo)(f["espn"], p["id"], f["liga"])
                else:
                    _box_vivo(f["espn"], p["id"], f["liga"])
        if abierto and f["t"] is not None:   # el análisis se despliega dentro de esta misma tarjeta, debajo de la fila
            if sim:      # abre el box score del partido simulado; los recuadros del análisis no cambian
                import football_simulador as fsim
                with zona:
                    fsim.caja(sim, _otra_sim)
            if en_juego:
                st.fragment(run_every=30)(_analisis_en_vivo)(f, picks, dia)
            else:
                _abrir_analisis(p, f["liga"], f["espn"], f["t"], picks, dia, f.get("espn_ana"), hueco)


# ---------------------------------------------------------------------------
# Secciones plegables: una franja-botón (título, descripción, resumen y flecha). Lo de dentro solo se calcula al abrirla,
# y como cada sección va en un fragmento, abrir o cerrar solo vuelve a dibujar esa sección.
# ---------------------------------------------------------------------------
_CSS_PLEGABLE = """
[class*="st-key-fut_pl_caja_"]{position:relative;gap:0 !important;margin:2px 0 12px;container-type:inline-size}
.pl-h{display:flex;align-items:center;gap:18px;min-height:64px;padding:13px 20px;border-radius:12px;background:#fff;border:1px solid #e1e8e4;
  transition:border-color .16s,background .16s}
.pl-ic{display:none}
.pl-tx{min-width:150px;flex:1 1 200px}      /* el título no se aplasta: antes se esconden las etiquetas */
.pl-tx b{display:block;font-size:.98rem;font-weight:600;letter-spacing:-.01em;color:#14241c}
.pl-tx small{display:block;margin-top:3px;font-size:.78rem;font-weight:400;color:#5c6c63;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pl-chips{display:flex;flex-wrap:wrap;justify-content:flex-end;flex:0 1 auto;min-width:0;max-height:20px;overflow:hidden}   /* una sola fila: las que no caben no se ven */
.pl-chips span{font-size:.74rem;font-weight:500;line-height:20px;color:#8a968f;white-space:nowrap}
.pl-chips span+span::before{content:"·";margin:0 8px;color:#c4cdc8}
.pl-flecha{display:flex;align-items:center;gap:9px;flex:none;height:28px;padding-left:18px;border-left:1px solid #e1e8e4;font-size:.8rem;font-weight:600;
  color:#12684a}
.pl-flecha i{display:block;width:7px;height:7px;font-size:0;border:solid currentColor;border-width:0 1.5px 1.5px 0;transform:translateY(-2px) rotate(45deg);
  transition:transform .2s}
.pl-h.on{border-color:#cfdad4;border-bottom-left-radius:0;border-bottom-right-radius:0}
.pl-h.on .pl-flecha i{transform:translateY(2px) rotate(225deg)}
[class*="st-key-fut_pl_caja_"]:has(button:hover) .pl-h{border-color:#c2d2c9;background:#fbfcfb}
/* el botón real ocupa toda la franja, invisible: toda la franja es clicable y accesible con el teclado */
[class*="st-key-fut_pl_btn_"]{position:absolute !important;inset:0;margin:0 !important;z-index:2}
[class*="st-key-fut_pl_btn_"] .stButton,[class*="st-key-fut_pl_btn_"] [data-testid="stButton"],
[class*="st-key-fut_pl_btn_"] button{width:100% !important;height:100% !important;min-height:0 !important}
[class*="st-key-fut_pl_btn_"] button{opacity:0;cursor:pointer;border:0 !important}
[class*="st-key-fut_pl_btn_"] button:focus-visible{opacity:1;background:transparent !important;outline:2px solid #12684a !important;
  outline-offset:2px;border-radius:12px !important;color:transparent !important}
[class*="st-key-fut_pl_cuerpo_"]{margin:-12px 0 14px;padding:18px 18px 8px;border:1px solid #cfdad4;border-top:0;border-radius:0 0 12px 12px;background:#fbfcfb}
[class*="st-key-fut_pl_cuerpo_"] .cr-tabs{margin-bottom:10px}
@container(max-width:620px){.pl-chips{display:none}}
@media(max-width:640px){.pl-chips{display:none}.pl-h{gap:12px;padding:12px 14px}.pl-flecha{padding-left:12px}}
"""


def _alternar_plegable(clave):
    st.session_state[clave] = not st.session_state.get(clave, False)


def _plegable(nombre, icono, titulo, sub, chips=()):
    """Franja-botón de una sección plegable. Devuelve True si está abierta."""
    clave = f"fut_pl_abierto_{nombre}"
    abierto = st.session_state.get(clave, False)
    st.markdown(f"<style>{_CSS_PLEGABLE}</style>", unsafe_allow_html=True)
    with st.container(key=f"fut_pl_caja_{nombre}"):
        st.markdown(
            f'<div class="pl-h{" on" if abierto else ""}"><div class="pl-ic">{icono}</div>'
            f'<div class="pl-tx"><b>{_e(titulo)}</b><small>{_e(sub)}</small></div>'
            f'<div class="pl-chips">{"".join(f"<span>{_e(c)}</span>" for c in chips)}</div>'
            f'<div class="pl-flecha">{"Ocultar" if abierto else "Ver"} <i>▾</i></div></div>', unsafe_allow_html=True)
        st.button(f"{'Ocultar' if abierto else 'Mostrar'} {titulo}", key=f"fut_pl_btn_{nombre}", on_click=_alternar_plegable,
                  args=(clave,), use_container_width=True)
    return abierto


@_fragmento
def _seccion_lineas(filas):
    """«Líneas del día» plegada: los Top de cada línea solo se arman al abrirla."""
    con = sum(1 for f in filas if f["sim"])
    if not con:
        return
    if not _plegable("lineas", "📊", "Líneas del día", "Los 5 partidos con más probabilidad en cada línea, según el modelo",
                     ("Más/Menos de 2.5", "Ambos anotan", "Favoritos", "Parejos", f"{con} partidos")):
        return
    with st.container(key="fut_pl_cuerpo_lineas"):
        st.markdown(_resumen_html(filas, solo_tablas=True), unsafe_allow_html=True)


@_fragmento
def _seccion_rachas(filas):
    """«Rachas de equipos» plegada: por cada línea, los equipos del día que más partidos seguidos la llevan cumpliendo."""
    faltan = []
    lineas = _orden_lineas(_rachas_equipos(filas, faltan))
    if not lineas:
        return
    n_eq = len({(x["f"]["p"].get("id"), x["lado"]) for _, xs in lineas for x in xs})
    if not _plegable("rachas_eq", "🔥", "Rachas de equipos", "Las líneas que cada equipo viene cumpliendo partido tras partido, de la racha más larga a la más corta",
                     tuple(_LINEAS_RACHA[k][0] for k, _ in lineas[:4]) + (_pl(n_eq, "equipo", "equipos"),)):
        return
    with st.container(key="fut_pl_cuerpo_rachas_eq"):
        st.markdown(_rachas_tablas_html(lineas), unsafe_allow_html=True)
        if faltan:
            st.caption(f"⏳ Faltan los partidos de {_pl(len(faltan), 'equipo', 'equipos')}: sus rachas aparecen solas en unos segundos.")
        st.caption(f"Partidos seguidos, contando desde el último, en que el equipo cumplió la línea ({fa._RACHA_MIN} o más). Cuentan todos "
                   "sus partidos oficiales de esta temporada y la anterior: liga, copas y torneos internacionales (sin amistosos). Un número "
                   "con «+» quiere decir que la cumplió en todos esos partidos. Córners y tarjetas, con el dato de cada partido: si falta el de "
                   "alguno, la racha se corta ahí. ★ marca el equipo en racha. Una racha no asegura el próximo partido: es una pista para "
                   "leer junto a la simulación.")


@_fragmento
def _seccion_mercados(filas, dia=None, guardadas=False):
    """«Más mercados»: remates, tarjetas, córners, tiempos y (con ESPN) fueras de juego y minutos de gol. En un fragmento: cambiar
    «Más de / Menos de» o activar ESPN solo vuelve a dibujar esta sección. `dia`: en qué día se guarda lo de ESPN (None: no se guarda).
    `guardadas`: las filas son de «Líneas guardadas» y ya traen sus mercados."""
    if not _plegable("mercados", "🎯", "Más mercados", "Remates, tarjetas, córners, goles por tiempo y minutos de gol, según el modelo", ("Córners", "Tarjetas", "Remates", "Atajadas", "Goles por tiempo")):
        return   # cerrada: no se calcula nada (la pantalla carga más rápido)
    cuerpo = st.container(key="fut_pl_cuerpo_mercados")
    c_dir, c_espn = cuerpo.columns([3, 5], vertical_alignment="center")
    mas = c_dir.radio("Sentido de la línea", ["Más de · Sí", "Menos de · No"], horizontal=True, key="fut_px_dir2", label_visibility="collapsed",
                      help="«Más de» / «Menos de» se aplica a córners, tarjetas, remates y fueras de juego (cada uno con su línea de referencia). "
                           "En los mercados de gol por tiempo y minuto, «Sí» o «No» según el sentido elegido.").startswith("Más")
    espn_on = not guardadas and c_espn.toggle("Ampliar con ESPN: fueras de juego y minuto de los goles", value=False, key="fut_px_espn",
                            help="Descarga los últimos 10 partidos de cada equipo (todas las competiciones). La primera vez tarda; luego queda guardado.")
    for f in () if guardadas else filas:
        f["m"], f["x"] = _mercados_de(f), None
    if espn_on:
        def _ext(f):
            p_ = f["p"]
            if f["t"] is None or not (p_["local"].get("espn_id") and p_["visita"].get("espn_id")):
                return None
            return _espn_extra(f.get("espn_ana") or f["espn"], p_["local"]["espn_id"], p_["local"]["nombre"], p_["visita"]["espn_id"], p_["visita"]["nombre"])
        with cuerpo, st.spinner("Descargando las estadísticas de ESPN (la primera vez tarda)…"):
            with _hilos(6) as ex:
                for f, x in zip(filas, ex.map(_ext, filas)):
                    f["x"] = x or None
        if dia:
            _guardar_lineas_seguro(dia, filas)
    html_m = _mercados_html(filas, mas)
    if html_m:
        cuerpo.markdown(html_m, unsafe_allow_html=True)
    else:
        cuerpo.caption("Todavía no hay historial suficiente para estos mercados.")


# ---------------------------------------------------------------------------
# Líneas guardadas para siempre (football_registro): los datos de cada partido con los que se arman su tarjeta, «Líneas del día» y
# «Más mercados», para volver a verlos tal cual cualquier día después.
# ---------------------------------------------------------------------------
_SIM_GUARDAR = ("p_l", "p_x", "p_v", "total", "o25", "btts", "ll", "lv", "lam_l", "lam_v")
_MAX_DETALLE = 120        # partidos que se listan al abrir una línea de «Las líneas que mejor van» (todos los de la semana, con tope)
_MIN_RACHA = 5             # veces que tiene que haber salido una línea para compararla con las demás
_FIRMA_LINEAS: dict = {}   # dia -> firma de lo último guardado (si no cambió nada, no se vuelve a escribir el archivo)


def _equipo_snap(e):
    return {"abbr": e.get("abbr"), "nombre": e.get("nombre"), "logo": _logo_ok(e.get("logo")) or "", "estimado": bool(e.get("estimado"))}


def _hacer_tabla(d):
    """Los recuadros de la simulación (tarjetas, córners, total…) de un partido, con los números que se guardan de él. "" si no se simuló."""
    s, m = d.get("sim"), d.get("m") or {}
    if not s:
        return ""
    p = {"local": {**d["local"], "espn_id": "l"}, "visita": {**d["visita"], "espn_id": "v"}, "cuotas": d.get("cuotas"), "linea_total": d.get("linea")}
    return fa.recuadros_guardados(p, _completar({"lam_l": s.get("lam_l", s["ll"]), "lam_v": s.get("lam_v", s["lv"])}),
                                  {**{k: m[k]["esperado"] for k in ("tarjetas", "corners", *fa._EXTRA) if "esperado" in m.get(k, {})},
                                   **({"tarjetas_eq": m["tarjetas"]["eq"]} if "eq" in m.get("tarjetas", {}) else {}),
                                   **({"tp_eq": m["tp"]["eq"]} if "eq" in m.get("tp", {}) else {}),
                                   **({"tiros_eq": m["tiros"]["eq"]} if "eq" in m.get("tiros", {}) else {})})


def _tabla_guardada(d):
    """La tabla tal como quedó antes del partido; en los días guardados antes de que existiera se hace ahora, con los números de entonces."""
    return freg._html_sin_faltas(zlib.decompress(base64.b85decode(d["tabla"])).decode()) if d.get("tabla") else _hacer_tabla(d)


def _tabla_vista(pid, d):
    """La tabla que se vio de ese partido: la de su análisis si se abrió antes de empezar; si no, la guardada."""
    vista = freg._leer_vista(f"{d.get('espn')}:{pid}")
    tabla = (_RE_TABLA.search(vista.get("html", "")) or ("", ""))[1] if vista else ""
    return tabla if _RE_RECUADRO.search(tabla) else _tabla_guardada(d)


_POR_PASADA = 4          # partidos que se completan cada vez que se abre la cartelera: de golpe, ESPN bloquea y la memoria se llena
_INTENTOS: dict = {}     # id del partido -> cuándo se intentó sin lograrlo (no se insiste en 30 minutos)


def _completar_mercados(f, m):
    """Los conteos de un partido (tarjetas, córners, remates, faltas) calculados igual que en «Ver análisis»: si la liga no los trae,
    con los últimos partidos de cada equipo en ESPN. Devuelve `m` completado, o None si no se pudo."""
    p, t, s = f["p"], f["t"], f["sim"] or {}
    L, V = p["local"], p["visita"]
    if t is None or not s or not L.get("fd") or not V.get("fd"):
        return None
    try:
        h = [fa.filas_equipo(t, e["fd"]) for e in (L, V)]
        (hs_l, f_l), (hs_v, f_v) = (fa._hist_estadisticas(x, e, f.get("espn_ana") or f["espn"]) for x, e in zip(h, (L, V)))
        pr = {"h_l": h[0], "h_v": h[1], "hs_l": hs_l, "hs_v": hs_v, "fuente_st": fa.fuente_stats(f_l, f_v),
              "liga_ct": fm.promedios_conteo(t), "margen": s["ll"] - s["lv"], "total": s.get("total"),
              "derbi": fm.es_derbi(L["fd"], V["fd"]), "avance": fa._avance(t, L["fd"], p["fecha"]), "arbitro": _arbitro(L["fd"], V["fd"])}
        out, nuevos = dict(m or {}), 0
        for k in ("tarjetas", "corners", *fa._EXTRA):
            d = fa._datos_conteo(pr, k)
            if not d:
                continue
            hists, liga, _, n = d
            q = fm.prob_mas(k, n, _CONTEO_DIA[k])
            out[k] = {"mas": q, "menos": 1 - q, "esperado": n}
            col = {"tarjetas": "Tarjetas", "tp": "TP", "tiros": "Tiros"}.get(k)
            if col:
                parte = fm.reparto(*hists, col, liga[col])
                out[k]["eq"] = [n * parte, n * (1 - parte)]
            nuevos += 1
        return out if nuevos else None
    except Exception:  # noqa: BLE001
        log.exception("líneas guardadas: no se pudo completar %s - %s", L.get("fd"), V.get("fd"))
        return None


def _guardar_lineas_dia(dia, filas):
    """Guarda (sumando a lo ya guardado del día) los datos de los partidos de la cartelera. Los mercados de cada partido se calculan
    una sola vez por partido y día aunque «Más mercados» esté cerrada."""
    dia_txt = f"{dia:%Y-%m-%d}"
    ya = freg.leer_lineas(dia_txt)
    snaps = {}
    for f in filas:
        p = f["p"]
        if not f["sim"] and f["t"] is None:
            continue
        m = f.get("m")
        if not m and not (ya.get(p["id"]) or {}).get("m"):
            m = _mercados_de(f)
        snaps[p["id"]] = {"liga": f["liga"], "espn": f["espn"], "hora": f["hora"].isoformat(),
                          "local": _equipo_snap(p["local"]), "visita": _equipo_snap(p["visita"]),
                          "sim": {k: f["sim"][k] for k in _SIM_GUARDAR if k in f["sim"]} if f["sim"] else None,
                          "m": m or None, "x": f.get("x"), "cuotas": p.get("cuotas"), "linea": p.get("linea_total"), "guardado": pd.Timestamp.now(tz=ZONA).isoformat()}
    if not snaps:
        return
    hechos, ahora = 0, pd.Timestamp.now(tz=ZONA)
    for f in filas:
        pid = f["p"]["id"]
        if pid not in snaps:
            continue
        if (ya.get(pid) or {}).get("completo"):      # ya está completo: no se pisa con los datos reducidos
            snaps[pid].update(m=None, completo=True)
        elif hechos < _POR_PASADA and f["hora"] > ahora and time.time() - _INTENTOS.get(pid, 0) > 1800:
            hechos += 1
            m = _completar_mercados(f, snaps[pid]["m"] or (ya.get(pid) or {}).get("m"))
            if m:
                snaps[pid].update(m=m, completo=True)
            else:
                _INTENTOS[pid] = time.time()
    # en % enteros, como se ven: las cuotas se mueven todo el día y un cambio mínimo no merece otro guardado (ni otra subida a GitHub)
    firma = hash(str(sorted((k, str({c: round(x, 2) for c, x in (v["sim"] or {}).items()}), bool(v["m"]), bool(v["x"]), bool(v.get("completo"))) for k, v in snaps.items())))
    if _FIRMA_LINEAS.get(dia_txt) == firma:
        return
    for pid, d in snaps.items():
        tabla = _hacer_tabla({**d, "m": d["m"] or (ya.get(pid) or {}).get("m")})
        d["tabla"] = base64.b85encode(zlib.compress(tabla.encode(), 9)).decode() if tabla else None      # comprimida: 1 KB por partido
    if freg.guardar_lineas(dia_txt, snaps):
        _FIRMA_LINEAS[dia_txt] = firma


def _guardar_lineas_seguro(dia, filas):
    """Envoltorio: nunca debe romper la pantalla."""
    try:
        _guardar_lineas_dia(dia, filas)
    except Exception:  # noqa: BLE001
        log.exception("cartelera: no se pudieron guardar las líneas del día")


def _con_resultados(dia_txt):
    """Los partidos guardados de ese día. A los que ya terminaron les anota cómo quedaron: una consulta a ESPN por día, y solo si falta alguno."""
    todo, ahora = freg.leer_lineas(dia_txt), pd.Timestamp.now(tz="UTC")
    faltan = {pid for pid, d in todo.items() if not d.get("fin") and d.get("hora") and pd.Timestamp(d["hora"]) + pd.Timedelta(minutes=105) < ahora}
    # los guardados antes de contar todas las tarjetas (solo las amarillas) se vuelven a leer una vez
    viejos = {pid for pid, d in todo.items() if "tarjetas" in (d.get("fin") or {}) and d["fin"].get("v", 1) < 2}
    if not faltan | viejos:
        return todo
    try:
        partidos = _cartelera(tuple(f"{pd.Timestamp(dia_txt) + timedelta(days=k):%Y%m%d}" for k in (-1, 0)))
        nuevos = {p["id"]: {"fin": p["fin"]} for _, _, p in partidos if p["id"] in faltan | viejos and p.get("fin")}
        # ESPN trae el partido, pero ya no su detalle: sin tarjetas, mejor que un número equivocado
        nuevos.update({pid: {"fin": {**{k: v for k, v in todo[pid]["fin"].items() if k != "tarjetas"}, "v": 2}}
                       for pid in viejos & set(nuevos) if "tarjetas" not in nuevos[pid]["fin"]})
        if nuevos:
            freg.guardar_lineas(dia_txt, nuevos)
            todo = {pid: {**d, **nuevos.get(pid, {})} for pid, d in todo.items()}
    except Exception:  # noqa: BLE001 - sin resultados se ven igual que antes del partido
        log.exception("líneas guardadas: no se pudieron leer los resultados del %s", dia_txt)
    return todo


@st.cache_data(max_entries=1000, show_spinner=False)     # uno por día: «Las ligas que más aciertan» cuenta todos los días guardados
def _lineas_jugadas(dia_txt, firma, _partidos, _reg):
    """Cada línea de las tablas de ese día (lo que apunta _marcar_lineas) con su partido y su liga, en orden. `firma` cambia cuando llegan
    resultados. `_partidos`: los partidos del día o una función que los lee (así un día que ya está en la caché no se lee del disco)."""
    out = []
    for pid, d in (_partidos() if callable(_partidos) else _partidos).items():
        marcador = (d.get("fin") or {}).get("p90")
        if marcador and d.get("hora") and d.get("local"):
            lineas = []
            _marcar_lineas(_tabla_vista(pid, d), d, _reg.get(f"{d.get('espn')}:{pid}"), lineas)
            partido = f"{d['local']['nombre']} {marcador[0]}–{marcador[1]} {d['visita']['nombre']}"
            out += [{**x, "dia": dia_txt, "hora": d["hora"], "partido": partido, "liga": d.get("liga") or "", "espn": d.get("espn") or ""}
                    for x in lineas]
    return _en_orden(out)


def _en_orden(jugadas):
    """De la más vieja a la más nueva. A la misma hora, los fallos al final: ninguna racha sale más larga de lo que es."""
    return sorted(jugadas, key=lambda j: (j["hora"], not j["ok"]))


def _jugadas(dia_txt, partidos, reg, dias=7):
    """Las líneas de las tablas de los `dias` días que acaban en `dia_txt` (None: todos los guardados hasta ese día), de la más vieja a la
    más nueva. Los días anteriores salen de lo guardado: no se pide nada a ESPN y, si su archivo no cambió, ni siquiera se vuelve a leer.
    Las de una liga que ya se quitó de la app no cuentan (sus partidos siguen en el Historial)."""
    vigentes = {*_competiciones().values(), ""}
    desde = "" if dias is None else f"{pd.Timestamp(dia_txt) - timedelta(days=dias - 1):%Y-%m-%d}"
    jug, out = sum(bool(e.get("jug_ok")) for e in reg.values()), []
    for d in sorted(x for x in freg.dias_lineas() if desde <= x <= dia_txt):
        version = None if d == dia_txt else _version_lineas(d)
        if version is None:
            ps = partidos if d == dia_txt else freg.leer_lineas(d)
            firma = ("fin", sum(bool(x.get("fin")) for x in ps.values()), jug)
        else:
            ps, firma = (lambda d=d: freg.leer_lineas(d)), ("archivo", version, jug)
        out += [j for j in _lineas_jugadas(d, firma, ps, reg) if j["espn"] in vigentes]
    return out


def _version_lineas(dia_txt):
    """Cuándo se escribió por última vez el archivo de ese día (cambia al llegar resultados). None si no se puede saber."""
    try:
        return freg._ruta_lineas(dia_txt).stat().st_mtime_ns
    except Exception:  # noqa: BLE001
        return None


def _semana(dia_txt, partidos, reg):
    """{línea: cada vez que salió en una tabla} en los 7 días que acaban en `dia_txt`, de la más vieja a la más nueva."""
    lineas = {}
    for j in _jugadas(dia_txt, partidos, reg):
        lineas.setdefault(j["linea"], []).append(j)
    return lineas


def _aciertos_de(js):
    return sum(j["ok"] for j in js)


def _seguidas(js):
    return next((i for i, j in enumerate(reversed(js)) if not j["ok"]), len(js))


def _fiable(js):
    """Para ordenar: el % de acierto, contando también cuántas veces salió (48 de 50 va antes que 5 de 5)."""
    return (_aciertos_de(js) + 1) / (len(js) + 2)


def _rachas(lineas):
    """(las 5 líneas con más aciertos seguidos, las 5 que más se aciertan) de lo que devuelve _semana()."""
    filas = [(linea, js) for linea, js in lineas.items() if len(js) >= _MIN_RACHA]
    racha = sorted((f for f in filas if _seguidas(f[1]) >= _MIN_RACHA), key=lambda f: (_seguidas(f[1]), len(f[1])), reverse=True)
    mejores = sorted(filas, key=lambda f: _fiable(f[1]), reverse=True)[:5]
    return racha[:5], sorted(mejores, key=lambda f: (_aciertos_de(f[1]) / len(f[1]), len(f[1])), reverse=True)


def _rachas_html(dia_txt, partidos, reg):
    """Cómo les va a las líneas de cada tabla (córners, goles, remates…), de la mejor a la peor. Cada una se abre y muestra de qué partidos sale.
    "" si todavía no hay bastantes resultados. Sin las de jugadores (14 dic 2026, a pedido del usuario): ni su grupo ni en el resumen de arriba."""
    lineas = {k: js for k, js in _semana(dia_txt, partidos, reg).items() if js[0]["tabla"] != "Jugadores"}
    en_racha, mejores = _rachas(lineas)
    if not mejores:
        return ""
    es_hoy = dia_txt == f"{_hoy():%Y-%m-%d}"
    hay_dia = any(j["dia"] == dia_txt for js in lineas.values() for j in js)
    cols = [("Últimas 10", 72), ("Seguidas", 60), *([("Hoy" if es_hoy else "Ese día", 60)] if hay_dia else []), ("7 días", 66), ("Acierto", 54), ("Cuota", 42), ("Necesita", 58)]

    def media(js, clave):
        v = [j[clave] for j in js if j[clave]]
        return sum(v) / len(v) if v else None

    def celdas(nombre, js, total=False):
        bien, dia, cuota = _aciertos_de(js), [j for j in js if j["dia"] == dia_txt], media(js, "cuota")
        tira = "" if total else "".join(f'<i{"" if j["ok"] else " class=no"}></i>' for j in js[-10:])
        semana, pide = f"{bien} de {len(js)}", 1 / cuota if cuota else None
        breve = [semana] + ([f"cuota {cuota:.2f}"] if cuota else [])
        supera = pide and len(js) >= _MIN_RACHA and bien / len(js) >= pide      # con 1 de 1 todavía no se sabe
        seguidas = _seguidas(js) if len({j["linea"] for j in js}) == 1 and not total else ""
        return (f'<span>{nombre}<small>{", ".join(breve)}</small></span><span class="ra-t" aria-hidden="true">{tira}</span>'
                f'<span class="x">{seguidas}</span>'
                + (f'<span class="x">{f"{_aciertos_de(dia)} de {len(dia)}" if dia else "–"}</span>' if hay_dia else "")
                + f'<span class="x">{semana}</span><span class="ra-v{" si" if supera else ""}">{bien / len(js):.0%}</span>'
                f'<span class="x">{f"{cuota:.2f}" if cuota else "–"}</span><span class="x">{f"{pide:.0%}" if pide else "–"}</span>')

    def detalle(nombre, js):
        una, prob = len({j["linea"] for j in js}) == 1, media(js, "p")
        dice = js[-1]["dice"] if una else ""
        texto = ". ".join(x for x in (dice, f"Las tablas le daban un {prob:.0%} de media" if prob else "") if x)
        filas, seg = "", _seguidas(js)
        for k, j in enumerate(reversed(js[-_MAX_DETALLE:])):
            if una and seg and k == seg and seg < len(js):      # dónde se corta la racha de ahora
                filas += f'<div class="ra-corte">↑ racha actual: {seg} seguidas</div>'
            h = pd.Timestamp(j["hora"])
            que = ", ".join(x for x in ("" if una else j["linea"], j["que"]) if x)
            decia = f"La tabla decía {j['p']:.0%}" if j["p"] else ""
            filas += (f'<div class="ra-p"><b class="{"si" if j["ok"] else "no"}">{"✓" if j["ok"] else "✗"}</b><time>{h.day} {_MESES_ES[h.month - 1][:3]}</time>'
                      f'<b>{_e(j["partido"])}</b><span>{que}</span><em>{decia}</em></div>')
        resto = len(js) - _MAX_DETALLE
        cuenta = (f'<div class="ra-cnt">Los {len(js)} de esta semana, del más reciente al más antiguo'
                  + (f" (se muestran los {_MAX_DETALLE} más recientes)" if resto > 0 else "") + "</div>")
        filas = f'{cuenta}<div class="ra-sc">{filas}</div>'
        return f'<div class="ra-d">{texto}.{filas}</div>' if texto else f'<div class="ra-d">{filas}</div>'

    def fila(nombre, js):
        return f'<details><summary class="ra-f">{celdas(nombre, js)}</summary>{detalle(nombre, js)}</details>'
    tablas, cuerpo = {}, ""
    for linea, js in lineas.items():
        tablas.setdefault(js[0]["tabla"], []).append((linea, js))
    todas = {t: _en_orden(j for _, js in ls for j in js) for t, ls in tablas.items()}
    for t in sorted(tablas, key=lambda t: _fiable(todas[t]), reverse=True):
        ls = sorted(tablas[t], key=lambda f: (len(f[1]) >= _MIN_RACHA, _fiable(f[1])), reverse=True)
        n = min(4, sum(len(js) >= _MIN_RACHA for _, js in ls))
        n = len(ls) if len(ls) - n == 1 else n      # una sola no se esconde detrás de «Otras»
        cuerpo += f'<div class="ra-f ra-g">{celdas(t, todas[t], True)}</div>' + "".join(fila(*f) for f in ls[:n])
        if ls[n:]:
            cuerpo += fila(f"{'Otras ' if n else ''}{len(ls) - n} líneas", _en_orden(j for _, js in ls[n:] for j in js))
    faltan = sum(not x.get("fin") for x in partidos.values()) if es_hoy else 0
    mejor, js = mejores[0]
    resumen = f"La que más acierta es {mejor.lower()} ({_aciertos_de(js)} de {len(js)})."
    if en_racha:
        resumen += f" La racha más larga es de {en_racha[0][0].lower()}, con {_seguidas(en_racha[0][1])} seguidas."
    if faltan:
        resumen += f" {'Falta' if faltan == 1 else 'Faltan'} {_pl(faltan, 'partido', 'partidos')} por terminar: todavía puede cambiar."
    return (f'<div class="cr-sec"><div class="cr-sec-t">Las líneas que mejor van</div><div class="cr-sec-s">{resumen}</div></div>'
            f'<div class="ra" style="--c:minmax(0,1fr) {" ".join(f"{w}px" for _, w in cols)} 12px"><div class="ra-f ra-h"><span>Línea</span>'
            + "".join(f"<span>{c}</span>" for c, _ in cols) + f'</div>{cuerpo}</div><div class="ra-n">Toca una línea para ver de qué partidos sale. «Necesita» es el acierto que pide su '
            'cuota estimada para no perder; en verde, las que lo superan. Una racha no asegura el próximo acierto.</div>')


_MIN_LIGA = 10        # con menos picks una liga no entra en el orden (2 de 2 no dice nada): va al final, aparte


def _tasa(js):
    return _aciertos_de(js) / len(js)


def _por_tasa(grupos):
    """[(nombre, picks)] del que más acierta al que menos; empatados, el de más picks primero."""
    return sorted(grupos.items(), key=lambda x: (_tasa(x[1]), len(x[1])), reverse=True)


def _pide(js):
    """El acierto que pide la cuota media de esos picks para no perder (1 / cuota media). None si ninguno trae cuota."""
    cuotas = [j["cuota"] for j in js if j.get("cuota")]
    return len(cuotas) / sum(cuotas) if cuotas else None


def _supera(js):
    return _pide(js) is not None and _tasa(js) >= _pide(js)


def _ganancia(js):
    """Unidades ganadas apostando 1 a cada pick, con su cuota estimada (los que no la traen no cuentan)."""
    return sum((j["cuota"] - 1) if j["ok"] else -1 for j in js if j.get("cuota"))


def _fila_liga(i, liga, js):
    """Una liga de «Las ligas que más aciertan»: puesto, bandera, barra con la raya de lo que pide su cuota, % y ganancia; al tocarla, sus mercados."""
    iso, pais = _PAIS_ISO.get(str(js[0].get("espn") or "").split(".")[0]), re.search(r"\(([^)]*)\)", liga)
    bandera = f'<img src="https://flagcdn.com/w40/{iso}.png" alt="">' if iso else '<i class="lg-sb"></i>'
    pide, u, tasa = _pide(js), round(_ganancia(js), 1) + 0.0, _tasa(js)      # + 0.0: sin «−0.0»
    mercados = {}
    for j in js:
        mercados.setdefault(j["tabla"], []).append(j)
    def _repaso(ms):      # un renglón por pick (los más recientes primero) para comprobar el dato a mano
        return "&#10;".join(f'{"✓" if j["ok"] else "✗"} {_e(j["partido"])} · {_e(j["linea"])}' for j in reversed(ms[-15:]))
    pastillas = "".join(f'<span class="lg-m{" si" if _supera(ms) else ""}" title="{_repaso(ms)}">{_e(t)}<b>{_aciertos_de(ms)} de {len(ms)}</b></span>'
                        for t, ms in _por_tasa(mercados))
    raya = f'<u style="left:{pide * 100:.1f}%" title="Hace falta un {pide:.0%} para no perder"></u>' if pide else ""
    falta, ganado = f", hace falta {pide:.0%}" if pide else "", f"{u:+.1f}".replace("-", "−")
    return (f'<details class="lg-r{" top" if i < 3 else ""}"><summary>'
            f'<span class="lg-n">{i + 1}</span>'
            f'<span class="lg-l">{bandera}<span><b>{_e(_nombre_corto(liga))}</b>'
            f'<small>{_e(pais[1]) + ", " if pais else ""}{_aciertos_de(js)} de {_pl(len(js), "pick", "picks")}</small></span></span>'
            f'<span class="lg-bar" role="img" aria-label="{tasa:.0%} de acierto{falta}">'
            f'<i class="{"si" if _supera(js) else "no"}" style="width:{tasa * 100:.1f}%"></i>{raya}</span>'
            f'<span class="lg-p">{tasa:.0%}</span>'
            f'<span class="lg-u {"si" if u > 0 else "no" if u < 0 else ""}">{ganado} u</span></summary>'
            f'<div class="lg-d"><span class="lg-dt">Por mercado, del que más acierta al que menos</span>{pastillas}</div></details>')


def _ligas_html_de(jugadas):
    """«Las ligas que más aciertan»: cada liga con sus picks (los de los recuadros y los de jugadores, no los «sin pick»), de la que más acierta
    a la que menos. Cuenta todo lo guardado, no un día ni unos días. Las de menos de _MIN_LIGA picks van aparte, al final. "" si no hay picks
    con resultado."""
    por = {}
    for j in jugadas:
        if j.get("pick", True) and j.get("liga"):
            por.setdefault(j["liga"], []).append(j)
    if not por:
        return ""
    orden = [x for x in _por_tasa(por) if len(x[1]) >= _MIN_LIGA]
    pocas = sorted((x for x in por.items() if len(x[1]) < _MIN_LIGA), key=lambda x: (-len(x[1]), x[0]))
    cuerpo = "".join(_fila_liga(i, liga, js) for i, (liga, js) in enumerate(orden))
    if pocas:
        cuerpo += (f'<div class="lg-pocas"><b>Con menos de {_MIN_LIGA} picks todavía:</b> '
                   + ", ".join(f"{_e(_nombre_corto(liga))} ({_aciertos_de(js)} de {len(js)})" for liga, js in pocas) + "</div>")
    primero = min((j["dia"] for js in por.values() for j in js if j.get("dia")), default=None)
    desde = f" desde el {pd.Timestamp(primero).day} de {_MESES_ES[pd.Timestamp(primero).month - 1]}" if primero else ""
    if orden:
        (l1, j1), (l2, j2) = orden[0], orden[-1]
        resumen = f"Con todo lo guardado{desde}, la que más acierta es {_nombre_corto(l1)}: {_aciertos_de(j1)} de {len(j1)} ({_tasa(j1):.0%})."
        if len(orden) > 1:
            resumen += f" La que menos, {_nombre_corto(l2)}: {_aciertos_de(j2)} de {len(j2)} ({_tasa(j2):.0%})."
    else:
        resumen = f"Ninguna liga llega todavía a {_MIN_LIGA} picks con resultado{desde}."
    return (f'<div class="cr-sec"><div class="cr-sec-t">Las ligas que más aciertan</div><div class="cr-sec-s">{_e(resumen)}</div></div>'
            f'<div class="lg">{cuerpo}</div><div class="ra-n">Cuenta los picks de los recuadros y de los jugadores, no las líneas «sin pick». '
            'La raya en cada barra es el acierto que pide la cuota estimada para no perder: en verde, las ligas que lo superan. «u» es lo que '
            'se habría ganado apostando 1 a cada pick con esa cuota. Toca una liga para ver en qué mercados acierta más.</div>')


def _ligas_html(dia_txt, partidos, reg):
    """_ligas_html_de() con todos los picks guardados hasta `dia_txt` (`partidos`: los de ese día, con sus resultados)."""
    return _ligas_html_de(_jugadas(dia_txt, partidos, reg, None))


def resumen_celular(dia_txt):
    """El resumen de _rachas() en texto, para mandarlo cuando terminó el último partido guardado de ese día (lo llama avisos.py, sin página
    abierta). None si todavía no toca; "" si no hay bastantes resultados."""
    horas = [pd.Timestamp(d["hora"]) for d in freg.leer_lineas(dia_txt).values() if d.get("hora")]
    pasado = pd.Timestamp.now(tz="UTC") - max(horas) if horas else pd.Timedelta(0)
    if not pd.Timedelta(minutes=105) < pasado < pd.Timedelta(hours=12):
        return None
    partidos = _con_resultados(dia_txt)
    if pasado < pd.Timedelta(hours=3) and any(not d.get("fin") for d in partidos.values()):      # después ya no se espera: ESPN no trae alguno
        return None
    reg = freg.cargar()
    freg.resolver({k: e for k, e in reg.items() if e.get("dia") == dia_txt})      # los jugadores de hoy; guardarlo es cosa de la página
    en_racha, mejores = _rachas(_semana(dia_txt, partidos, reg))
    bloques = (("En racha", [f"{linea}: {_seguidas(js)} seguidas" for linea, js in en_racha]),
               ("Las que más aciertan", [f"{linea}: {_aciertos_de(js) / len(js):.0%} ({_aciertos_de(js)} de {len(js)})" for linea, js in mejores]))
    return "\n\n".join("\n".join([titulo, *lineas]) for titulo, lineas in bloques if lineas)


def _resumen_dia(dia_txt, partidos, reg):
    """_rachas_html() y _ligas_html() sin romper la página: son un extra y, si fallan, lo demás se ve igual."""
    out = ""
    for fn in (_rachas_html, _ligas_html):
        try:
            out += fn(dia_txt, partidos, reg)
        except Exception:  # noqa: BLE001
            log.exception("no se pudo hacer el resumen del %s (%s)", dia_txt, fn.__name__)
    return out


def _desde_snap(pid, d):
    """Fila con la forma que esperan la tarjeta del partido y las tablas Top, a partir de lo guardado."""
    return {"liga": d.get("liga", ""), "espn": d.get("espn", ""), "hora": pd.Timestamp(d["hora"]).tz_convert(ZONA),
            "p": {"id": pid, "local": d["local"], "visita": d["visita"], "fin": d.get("fin")}, "sim": d.get("sim"), "m": d.get("m"), "x": d.get("x"), "t": None, "snap": d}


# ---- copia legible automática (HTML + CSV) en la carpeta de exportación ----
_NOMBRE_MERCADO = {"corners": "córners", "tarjetas": "tarjetas", "tp": "remates al arco", "tiros": "remates totales",
                   "atajadas": "atajadas"}
_EXPORTADO: dict = {}   # dia -> (firma, momento): no se reescribe si nada cambió (y como mucho cada 10 min)


def _lineas_csv(filas):
    pc = lambda x: None if x is None else round(100 * x)  # noqa: E731
    out = []
    for f in sorted(filas, key=lambda f: f["hora"]):
        s_, m, fin = f["sim"] or {}, f["m"] or {}, f["p"].get("fin") or {}
        fila = {"Hora": f"{f['hora']:%H:%M}", "Competición": f["liga"], "Local": f["p"]["local"].get("nombre"),
                "Visita": f["p"]["visita"].get("nombre"), "Resultado": f"{fin['gl']}-{fin['gv']}" if "gl" in fin else fin.get("nota", ""),
                "% Local": pc(s_.get("p_l")), "% Empate": pc(s_.get("p_x")),
                "% Visita": pc(s_.get("p_v")), "Goles esperados": None if s_.get("total") is None else round(s_["total"], 2),
                "% Más de 2.5": pc(s_.get("o25")), "% Ambos anotan": pc(s_.get("btts"))}
        for k, ref in _CONTEO_DIA.items():
            if k in m:
                fila[f"% Más de {ref:g} {_NOMBRE_MERCADO.get(k, k)}"] = pc(m[k].get("mas"))
        for k, txt in (("g1", "% Gol en el 1.er tiempo"), ("g2", "% Gol en el 2.º tiempo")):
            if k in m:
                fila[txt] = pc(m[k].get("mas"))
        out.append(fila)
    if not out:
        return None
    df = pd.DataFrame(out)
    for c in [c for c in df.columns if c.startswith("%")]:
        df[c] = df[c].astype("Int64")
    return df.to_csv(index=False, sep=";", decimal=",")


def _lineas_pagina(dia_txt, filas):
    """Página HTML independiente con las tablas y los partidos del día (se abre con doble clic, sin la app)."""
    fecha = _fecha_larga(pd.Timestamp(dia_txt).date())
    cuerpo = _resumen_html(filas, solo_tarjetas=True)
    if any(f["sim"] for f in filas):
        cuerpo += ('<div class="cr-sec"><div class="cr-sec-t">Líneas del día</div><div class="cr-sec-s">Los 5 partidos con más '
                   'probabilidad en cada línea, según el modelo</div></div>' + _resumen_html(filas, solo_tablas=True))
    for mas, txt in ((True, "Más de · Sí"), (False, "Menos de · No")):
        h = _mercados_html(filas, mas) if any(f["m"] for f in filas) else ""
        if h:
            cuerpo += f'<div class="cr-sec"><div class="cr-sec-t">Más mercados</div><div class="cr-sec-s">{txt}</div></div>{h}'
    cuerpo += '<div class="cr-sec"><div class="cr-sec-t">Partidos</div></div>' + "".join(
        f'<div class="st-key-fut_px_fila_"><div data-testid="stMarkdownContainer">'
        f'{_fila_cartelera(f["p"], f["hora"].strftime("%H:%M"), f["liga"], f["espn"], f["sim"])}</div></div>' for f in sorted(filas, key=lambda f: f["hora"]))
    return ('<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Líneas · {fecha}</title><style>body{{margin:0;padding:28px clamp(14px,4vw,48px);background:#f6f8fc;'
            'font-family:"Source Sans Pro",system-ui,-apple-system,"Segoe UI",sans-serif;color:#0f172a}'
            'h1{margin:0 0 4px;font-size:1.5rem;letter-spacing:-.02em}.meta{margin:0 0 22px;color:#64748b;font-size:.9rem}'
            f'{_CSS_CARTELERA}.st-key-fut_px_fila_{{margin:0 0 14px}}</style></head><body><h1>{_e(fecha)}</h1>'
            f'<p class="meta">{len(filas)} partido{"s" if len(filas) != 1 else ""} · {len({f["liga"] for f in filas})} '
            f'competici{"ones" if len({f["liga"] for f in filas}) != 1 else "ón"} · '
            f'exportado {pd.Timestamp.now(tz=ZONA):%d/%m/%Y %H:%M} · datos de antes de cada partido</p>{cuerpo}</body></html>')


def _exportar_dia(dia_txt, forzar=False):
    """Escribe lineas.html, lineas.csv y pronosticos.csv de ese día en la carpeta de exportación. True si escribió algo."""
    filas = [_desde_snap(pid, d) for pid, d in freg.leer_lineas(dia_txt).items() if d.get("hora") and d.get("local")]
    pron = freg.pronosticos_csv(dia_txt)
    if not filas and not pron:
        return False
    firma = hash((str(sorted((f["p"]["id"], str(f["sim"]), bool(f["m"]), bool(f["p"]["fin"])) for f in filas)), pron, str(freg.carpeta_exportacion())))
    previo = _EXPORTADO.get(dia_txt)
    if not forzar and previo and (previo[0] == firma or time.time() - previo[1] < 600):
        return False
    ok = freg.exportar(dia_txt, {"lineas.html": _lineas_pagina(dia_txt, filas) if filas else None,
                                 "lineas.csv": _lineas_csv(filas) if filas else None, "pronosticos.csv": pron})
    if ok:
        _EXPORTADO[dia_txt] = (firma, time.time())
    return ok


def _exportar_auto(dia):
    """Tras abrir la cartelera: el día que se ve y el anterior (así el CSV de pronósticos recoge los resultados de ayer)."""
    if not hasattr(freg, "exportar"):   # football_registro.py viejo: el aviso sale en el Historial
        return
    for d in (dia, dia - timedelta(days=1)):
        try:
            _con_resultados(f"{d:%Y-%m-%d}")
            _exportar_dia(f"{d:%Y-%m-%d}")
        except Exception:  # noqa: BLE001
            log.exception("exportación automática %s", d)


def _panel_respaldo():
    """Estado del respaldo permanente en GitHub (imprescindible en Streamlit Cloud, que borra el disco al reiniciar)."""
    e = rgh.estado()
    en_nube = str(freg._DIR).startswith("/mount/src")
    if e["activo"]:
        url = f"https://github.com/{e['repo']}/tree/{e['rama']}/{e['carpeta']}"
        ult = time.strftime("%H:%M", time.localtime(e["ultimo_ok"])) if e["ultimo_ok"] else "aún nada"
        txt = (f"☁️ **Respaldo en GitHub activo** · rama `{e['rama']}` · último envío: {ult}"
               + (f" · {e['pendientes']} por enviar" if e["pendientes"] else "")
               + (f" · {e['restaurados']} archivos recuperados al arrancar" if e["restaurados"] else "")
               + f" · [ver en GitHub]({url}) · [copias HTML/CSV]({url}/exportados)")
        st.success(txt)
        if e["ultimo_error"]:
            st.warning(f"Último problema con GitHub: {e['ultimo_error']}. Se reintenta solo.")
        return
    if en_nube:
        st.error("⚠️ **Tu app está en Streamlit Cloud, que borra el historial cada vez que se reinicia.** Para que sea permanente, "
                 "activa el respaldo en GitHub (abre la guía de abajo).")
    with st.expander("☁️ Cómo activar el respaldo permanente en GitHub (5 minutos)", expanded=en_nube):
        st.markdown(
            "1. En GitHub ve a **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.\n"
            "2. En *Repository access* elige **Only select repositories** y marca el repositorio de esta app.\n"
            "3. En *Permissions → Repository permissions* pon **Contents: Read and write**. Genera el token y cópialo.\n"
            "4. En Streamlit Cloud abre tu app → **⋮ → Settings → Secrets** y pega (con tus datos):\n\n"
            "```toml\n[github_historial]\ntoken = \"github_pat_...\"\nrepo = \"tu_usuario/tu_repositorio\"\n```\n"
            "5. Guarda: la app se reinicia sola. Desde ese momento todo el historial se guarda también en la rama **historial** de "
            "tu repositorio (no reinicia la app) y vuelve solo después de cada reinicio.")


def _panel_carpeta():
    """Dónde se exportan las copias y cómo cambiarlo."""
    with st.expander(f"📁 Copias automáticas en carpeta · {freg.carpeta_exportacion()}"):
        st.caption("Cada día se escribe solo, en una subcarpeta por mes y por día: **lineas.html** (las tablas tal cual, se abre con doble "
                   "clic), **lineas.csv** y **pronosticos.csv** (se abren en Excel; el de pronósticos se completa con los resultados). "
                   "La carpeta es la del computador donde corre la app: puede ser Documentos o una carpeta de Google Drive / OneDrive.")
        c_r, c_g = st.columns([4, 1.2], vertical_alignment="bottom")
        ruta = c_r.text_input("Carpeta", value=str(freg.carpeta_exportacion()), key="fut_exp_ruta",
                              help="Ej.: C:\\Users\\tu_usuario\\Documents\\Historial fútbol  ·  Déjalo vacío para volver a la de por defecto.")
        if c_g.button("Guardar carpeta", key="fut_exp_guardar", use_container_width=True):
            ok, msg = freg.fijar_carpeta_exportacion(ruta)
            (st.success if ok else st.error)(msg)
            if ok:
                _EXPORTADO.clear()
        if st.button("⬇️ Exportar ahora todos los días guardados", key="fut_exp_todo"):
            dias = set(freg.dias_lineas())
            for e in freg.cargar().values():
                try:
                    dias.add(f"{pd.Timestamp(e.get('fecha')).tz_convert(ZONA):%Y-%m-%d}")
                except Exception:  # noqa: BLE001
                    pass
            with st.spinner(f"Exportando {len(dias)} días…"):
                n = sum(bool(_exportar_dia(d, forzar=True)) for d in sorted(dias))
            st.success(f"Listo: {n} días exportados en {freg.carpeta_exportacion()}")


_DIAS_RESULTADOS = 3      # «Líneas guardadas» busca los resultados que faltan de hoy y los 2 días guardados anteriores (los de antes ya quedaron)


def _historial_lineas():
    """«📋 Líneas guardadas»: las ligas que más aciertan con todos los picks guardados, sin elegir día. Desde el 14 dic 2026 solo eso:
    «Las líneas que mejor van», «Líneas del día», «Más mercados» y los partidos con sus recuadros hacían la página muy pesada. Cada partido
    sigue en «Pronósticos por partido»."""
    if not hasattr(freg, "dias_lineas"):
        st.warning("Esta vista necesita la versión nueva de **football_registro.py**. Reemplázalo y reinicia la app.")
        return
    dias = freg.dias_lineas()
    if not dias:
        st.info("Todavía no hay líneas guardadas. Se guardan solas cada vez que abres «Hoy» o «Mañana».")
        return
    hoy = f"{_hoy():%Y-%m-%d}"
    with st.spinner("Buscando los resultados…"):
        try:
            for d in [x for x in dias if x < hoy][:_DIAS_RESULTADOS - 1]:      # los que terminaron después de la última visita
                _con_resultados(d)
            html = _ligas_html(hoy, _con_resultados(hoy), freg.resolver_y_guardar(freg.cargar()))
        except Exception:  # noqa: BLE001
            log.exception("líneas guardadas: no se pudo armar «Las ligas que más aciertan»")
            html = None
    if html:
        st.markdown(html, unsafe_allow_html=True)
    elif html is None:
        st.warning("No se pudo armar «Las ligas que más aciertan». Prueba de nuevo en un momento.")
    else:
        st.info("Todavía no hay picks con resultado.")


# ---------------------------------------------------------------------------
# Menú de la cartelera: una sola pieza azul noche (el degradado de la página) con el título, los días y las competiciones de ese día.
# ---------------------------------------------------------------------------
_PREFIJOS_INTER = ("uefa.", "conmebol.", "concacaf.", "afc.", "caf.", "fifa.", "campeones.")
DIAS = ["Hoy", "🔴 En vivo", "Mañana", "📊 Historial"]   # pestañas del menú (app.py las pone en la URL)
_GRUPOS_COMP = (("ligas", "Ligas"), ("copas", "Copas nacionales"), ("inter", "Internacionales"))

_CSS_MENU = """
.st-key-fut_px_menu{--m-fondo:#1e1b4b;--m-texto:#eef1ff;--m-suave:#b3bbea;--m-linea:rgba(165,180,252,.18);--m-paso:rgba(238,241,255,.1);--m-ficha:rgba(238,241,255,.05);--m-oro:#ecca7c;
  position:relative;overflow:hidden;gap:0 !important;margin:2px 0 18px;padding:26px 28px 28px;border-radius:20px;color:var(--m-texto);
  /* el azul noche de la página (como la tarjeta de «Líneas»): luces índigo y violeta y la franja de color arriba (en el fondo, así
     respeta las esquinas redondeadas aunque el menú deje salir la lista del buscador) */
  background:linear-gradient(90deg,#6366f1 0%,#8b5cf6 55%,#38bdf8 100%) top/100% 3px no-repeat,
    radial-gradient(620px 300px at 0% 0%,rgba(99,102,241,.40),transparent 62%),
    radial-gradient(600px 320px at 100% 100%,rgba(139,92,246,.32),transparent 62%),
    radial-gradient(460px 240px at 100% 0%,rgba(56,189,248,.12),transparent 65%),
    linear-gradient(160deg,#0f172a 0%,var(--m-fondo) 55%,#2b1d66 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.08),0 26px 44px -34px rgba(30,27,75,.7)}
.st-key-fut_px_menu [data-testid="stHorizontalBlock"]{gap:6px !important}
.fpm-t h2{margin:0;padding:0;font-size:1.6rem;line-height:1.15;font-weight:700;letter-spacing:-.005em !important;color:#fff}
.fpm-t p{margin:6px 0 0 !important;font-size:.88rem;line-height:1.4;color:var(--m-suave)}
.fpm-t p b{font-weight:600;color:var(--m-texto)}
.pxr-liga .rdot.rl{background:#0d9488;box-shadow:0 0 0 3px rgba(13,148,136,.22)}
.pxr-liga .rdot{display:inline-block;flex:none;width:9px;height:9px;margin-left:7px;border-radius:50%;background:#f59e0b;box-shadow:0 0 0 3px rgba(245,158,11,.22);vertical-align:middle;cursor:help}
/* líneas en racha: una tira con el número de aciertos seguidos delante */
.fpm-r{margin-top:20px;container-type:inline-size}
.fpm-r + .fpm-r{margin-top:14px}
.fpm-r .cab{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;margin-bottom:8px;font-size:.8rem;color:var(--m-suave)}
.fpm-r .cab b{font-weight:600;color:#fff}
.fpm-r .tira{display:grid;grid-template-columns:repeat(var(--n,4),minmax(0,1fr));overflow:hidden;border:1px solid var(--m-linea);border-radius:12px;background:var(--m-ficha)}
.fpm-r .ch{display:flex;align-items:center;gap:12px;min-width:0;padding:12px 16px;box-shadow:-1px 0 0 var(--m-linea),0 -1px 0 var(--m-linea)}
.fpm-r .num{flex:none;font-size:1.6rem;font-weight:700;line-height:1;color:var(--m-oro);font-variant-numeric:tabular-nums}
.fpm-r.rl .num{color:#5fdcca}
.fpm-r .txt{min-width:0;font-size:.84rem;font-weight:600;line-height:1.3;color:var(--m-texto)}
.fpm-r .txt small{display:block;margin-top:2px;font-size:.75rem;font-weight:400;color:var(--m-suave)}
@container(max-width:860px){.fpm-r .tira{grid-template-columns:repeat(min(var(--n,4),2),minmax(0,1fr))}}
/* rachas de equipos: al final del menú, con los escudos de quienes la llevan */
.fpm-r.eq{margin-top:26px}
.fpm-r.eq .ch{cursor:help}
.fpm-r.eq .num{color:#ff9d76}
.fpm-r.eq .txt{flex:1}
.fpm-r.eq .txt small{display:flex;align-items:center;gap:7px;min-width:0}
.fpm-r .esc{display:inline-flex;flex:none}
.fpm-r .esc img{width:18px;height:18px;margin-left:-5px;padding:1.5px;border-radius:50%;background:#eef1ff;object-fit:contain;box-shadow:0 0 0 1.5px #1e1b4b}
.fpm-r .esc img:first-child{margin-left:0}
.fpm-r .nom{min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
@container(max-width:520px){.fpm-r .esc{display:none}.fpm-r .nom{white-space:normal;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}}   /* celular: el nombre antes que los escudos */
/* botones del menú: discretos, solo contorno */
.st-key-fut_px_menu .stButton{display:flex;justify-content:flex-end}
.st-key-fut_px_menu :is(.st-key-f_actualizar,.st-key-fut_px_vivo_ref){margin-left:auto}
.st-key-fut_px_menu .stButton button{width:auto !important;min-height:38px;padding:0 14px !important;border-radius:10px !important;background:transparent !important;
  border:1px solid var(--m-linea) !important;color:var(--m-texto) !important;box-shadow:none !important;transform:none !important}
.st-key-fut_px_menu .stButton button *{color:inherit !important;font-size:.82rem !important;font-weight:600 !important}
.st-key-fut_px_menu .stButton button:hover{background:var(--m-paso) !important;border-color:rgba(238,241,255,.3) !important}
/* sin competiciones debajo (En vivo sin partidos, Historial) las pestañas cierran el menú */
.st-key-fut_px_menu:not(:has(.fpm-g,.st-key-fut_px_equipos,[data-testid="stSpinner"],[data-testid="stAlert"])) .st-key-fut_px_dias{margin-bottom:-28px;border-bottom-color:transparent}
/* días: pestañas apoyadas en la línea que separa el título de las competiciones */
.st-key-fut_px_menu .st-key-fut_px_dias{margin:18px 0 20px;padding-bottom:14px;border-bottom:1px solid var(--m-linea)}
/* días: pestañas en una pista oscura propia; la elegida, en el degradado índigo → violeta (resaltan sobre el azul del cuadro) */
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia [role="radiogroup"]{display:inline-flex !important;flex-wrap:nowrap !important;gap:4px !important;
  padding:4px !important;background:rgba(8,11,32,.55) !important;border:1px solid rgba(165,180,252,.26) !important;border-radius:13px !important;
  box-shadow:inset 0 1px 3px rgba(0,0,0,.35) !important}
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia [role="radiogroup"] label{position:relative;margin:0 !important;padding:8px 16px !important;
  border:0 !important;border-radius:9px !important;background:none !important;box-shadow:none !important;transform:none !important;animation:none !important;cursor:pointer;
  transition:background-color .15s ease}
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia label p{display:flex;align-items:center;gap:7px;margin:0;font-size:.98rem !important;font-weight:700 !important;
  color:#dde2ff !important;white-space:nowrap}
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia label:hover{background:rgba(255,255,255,.08) !important}
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia label:hover p,
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia label:has(input:checked) p{color:#fff !important}
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia label:has(input:checked){background:linear-gradient(135deg,#6366f1,#8b5cf6) !important;
  box-shadow:0 4px 14px rgba(99,102,241,.45),inset 0 1px 0 rgba(255,255,255,.2) !important}
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia label:has(input:checked)::after{display:none !important}
[data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia label:has(input:focus-visible){outline:2px solid #fff !important;outline-offset:2px;border-radius:9px !important}
.st-key-fut_px_menu .st-key-fut_prox_dia label div:has(+ [data-testid="stMarkdownContainer"]),
.st-key-fut_px_menu .st-key-fut_prox_dia label[data-baseweb="radio"] > div:not(:has([data-testid="stMarkdownContainer"])){display:none !important}
.st-key-fut_px_menu .st-key-fut_prox_dia [role="radiogroup"] > :nth-child(2) p::before{content:"";width:8px;height:8px;border-radius:50%;background:#ff5d55}
/* puntos de racha, con los colores de la leyenda (el de la liga va en negrita: así se distinguen) */
.st-key-fut_px_menu [data-testid="stButtonGroup"] button p > span:not(:last-child){color:#f59e0b !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button p > span:not(:last-child):has(strong){color:#2dd4bf !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button p > span strong{color:inherit !important}
/* competiciones: fichas en columnas, con el número de partidos a la derecha. La elegida se enciende entera */
.st-key-fut_px_menu [data-testid="stMarkdownContainer"]:has(> .fpm-g),.st-key-fut_px_menu [data-testid="stMarkdownContainer"]:is(:has(> .fpm-t),:has(> .fpm-r)){margin-bottom:0 !important}
.fpm-g{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;margin:0 !important;padding:0 0 10px;font-size:.8rem;font-weight:600;color:#fff}
.fpm-g span{font-weight:400;color:var(--m-suave)}
.fpm-g .ley{margin-left:auto}
.fpm-g .fpm-rp{display:inline;color:#f59e0b;font-weight:700}.fpm-g .fpm-rp.rl{color:#2dd4bf}
.st-key-fut_px_menu [class*="st-key-fut_px_comp_"],.st-key-fut_px_menu [class*="st-key-fut_px_comp_"] [data-testid="stButtonGroup"]{width:100% !important}
.st-key-fut_px_menu [data-testid="stColumn"] > [data-testid="stVerticalBlock"]{gap:0 !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] > div{display:grid !important;width:100% !important;max-width:none !important;overflow:visible !important;
  grid-template-columns:repeat(auto-fill,minmax(min(100%,max(185px,(100% - 24px)/var(--k,4))),1fr));gap:8px !important}   /* --k columnas como mucho; menos si no caben */
.st-key-fut_px_menu [class*="st-key-fut_px_cols"]{gap:0 !important}
.st-key-fut_px_menu [class*="st-key-fut_px_cols1"]{--k:1}.st-key-fut_px_menu [class*="st-key-fut_px_cols2"]{--k:2}.st-key-fut_px_menu [class*="st-key-fut_px_cols3"]{--k:3}
.st-key-fut_px_menu :is([class*="_copas"],[class*="_inter"])[class*="st-key-fut_px_cols"]{margin-top:20px}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button{width:100% !important;min-width:0 !important;height:40px !important;min-height:40px !important;padding:0 12px !important;
  justify-content:flex-start !important;border:0 !important;border-radius:10px !important;background:var(--m-ficha) !important;box-shadow:none !important;outline:none !important;
  color:var(--m-texto) !important;transform:none !important;transition:background .12s}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button:hover{background:var(--m-paso) !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button:focus-visible{box-shadow:0 0 0 2px #fff !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button > div,.st-key-fut_px_menu [data-testid="stButtonGroup"] button span[data-has-shortcut],
.st-key-fut_px_menu [data-testid="stButtonGroup"] button [data-testid="stMarkdownContainer"]{width:100% !important;min-width:0}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button span[data-has-shortcut]{display:flex !important;align-items:center;gap:0 !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button p{display:block !important;position:relative;width:100%;margin:0 !important;padding-right:18px !important;
  font-size:.83rem !important;font-weight:500 !important;color:inherit !important;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button p > span:last-child{position:absolute;right:0;font-weight:600;color:var(--m-suave) !important;font-variant-numeric:tabular-nums}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button img{width:19px !important;height:13px !important;max-height:none !important;object-fit:cover;margin:0 8px 0 0 !important;
  border-radius:2px;vertical-align:-1px}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button span:has(> [data-testid="stIconMaterial"]){flex:none;width:auto !important;height:auto !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button [data-testid="stIconMaterial"]{width:19px;height:19px;margin:0 8px 0 0;font-size:19px !important;line-height:1;color:var(--m-suave)}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button:is([kind$="Active"],[data-testid$="Active"],[aria-checked="true"],[aria-pressed="true"],[data-selected="true"]){
  background:#fff !important;color:#1e1b4b !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button:is([kind$="Active"],[data-testid$="Active"],[aria-checked="true"],[aria-pressed="true"],[data-selected="true"]) p{font-weight:700 !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button:is([kind$="Active"],[data-testid$="Active"],[aria-checked="true"],[aria-pressed="true"],[data-selected="true"]) :is(p > span,[data-testid="stIconMaterial"]){
  color:#4f46e5 !important}
.st-key-fut_px_menu [data-testid="stButtonGroup"] button[aria-pressed="true"] img{box-shadow:0 0 0 1px rgba(30,27,75,.18)}
.st-key-fut_px_menu [data-testid="stSpinner"] *{color:var(--m-suave) !important}
/* copas y torneos: nombres largos, pueden ocupar dos líneas */
.st-key-fut_px_menu :is([class*="st-key-fut_px_comp_copas_"],[class*="st-key-fut_px_comp_inter_"]) [data-testid="stButtonGroup"] button{height:auto !important;padding:8px 12px !important}
.st-key-fut_px_menu :is([class*="st-key-fut_px_comp_copas_"],[class*="st-key-fut_px_comp_inter_"]) [data-testid="stButtonGroup"] button p{white-space:normal;line-height:1.3 !important;font-size:.79rem !important}
.st-key-fut_px_menu :is([class*="st-key-fut_px_comp_copas_"],[class*="st-key-fut_px_comp_inter_"]) [data-testid="stButtonGroup"] button p:has(> img){text-indent:-27px;padding-left:27px !important}
/* Historial: «Pronósticos por partido» y «Líneas guardadas» con la misma forma que las pestañas de los días, en una pista con el azul noche
   de la página (14 dic 2026: antes, píldora verde con el círculo de radio y emojis) */
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"]{display:inline-flex !important;flex-wrap:nowrap !important;gap:4px !important;padding:5px !important;
  border:1px solid rgba(165,180,252,.26) !important;border-radius:14px !important;
  background:radial-gradient(280px 120px at 0% 0%,rgba(99,102,241,.40),transparent 70%),radial-gradient(280px 120px at 100% 100%,rgba(139,92,246,.32),transparent 70%),
    linear-gradient(160deg,#0f172a 0%,#1e1b4b 55%,#2b1d66 100%) !important;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.08),0 14px 30px -22px rgba(30,27,75,.75) !important}
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label{position:relative;margin:0 !important;padding:8px 16px !important;border:0 !important;
  border-radius:10px !important;background:none !important;box-shadow:none !important;transform:none !important;animation:none !important;cursor:pointer;
  transition:background-color .15s ease}
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label p{display:flex;align-items:center;gap:7px;margin:0;font-size:.95rem !important;font-weight:700 !important;
  color:#dde2ff !important;white-space:nowrap}
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label [data-testid="stIconMaterial"]{font-size:18px !important;color:inherit !important}
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label:hover{background:rgba(255,255,255,.08) !important}
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label:hover p,
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label:has(input:checked) p{color:#fff !important}
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label:has(input:checked){background:linear-gradient(135deg,#6366f1,#8b5cf6) !important;
  box-shadow:0 4px 14px rgba(99,102,241,.45),inset 0 1px 0 rgba(255,255,255,.2) !important}
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label:has(input:checked)::after{display:none !important}
[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label:has(input:focus-visible){outline:2px solid #fff !important;outline-offset:2px}
.st-key-fut_hist_vista label div:has(+ [data-testid="stMarkdownContainer"]),
.st-key-fut_hist_vista label[data-baseweb="radio"] > div:not(:has([data-testid="stMarkdownContainer"])){display:none !important}
@media(max-width:640px){[data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"]{display:flex !important;width:100% !important;max-width:none !important}
  [data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label{flex:1 1 0;justify-content:center;padding:8px 8px !important}
  [data-testid="stMain"] .st-key-fut_hist_vista [role="radiogroup"] label p{justify-content:center;font-size:.86rem !important;white-space:normal;text-align:center;line-height:1.2}}
/* equipos: buscador y favoritos, arriba de las competiciones */
.st-key-fut_px_menu .st-key-fut_px_equipos{gap:8px !important;margin-bottom:22px}
/* sin equipo elegido no hay botón al lado: el buscador ocupa todo el ancho */
.st-key-fut_px_menu .st-key-fut_px_equipos [data-testid="stColumn"]:not(:has(.st-key-fut_px_buscador,.stSelectbox,.stButton)){display:none}
.st-key-fut_px_menu:has(.fbq.abierto,.fbf.abierto){overflow:visible}   /* las listas del buscador y de Favoritos pueden salir del menú */
.st-key-fut_px_menu .st-key-fut_px_acciones{gap:8px !important;padding-bottom:9px}
.st-key-fut_px_menu .st-key-fut_px_acciones > :has(.stButton){order:-1}   /* «Ver todas» antes: «Favoritos» queda siempre en su sitio */
.st-key-fut_px_menu .st-key-fut_px_equipos [data-baseweb="select"] > div{min-height:40px;border-radius:10px;border-color:transparent;background:#eef1ff}
.st-key-fut_px_menu .st-key-fut_px_equipos [data-baseweb="select"] > div:focus-within{border-color:#fff;box-shadow:0 0 0 2px rgba(255,255,255,.35)}
.st-key-fut_px_menu .st-key-fut_px_equipos .stButton{justify-content:flex-start}
.st-key-fut_px_menu .st-key-fut_px_equipos .stButton button [data-testid="stIconMaterial"]{color:#f5c84c !important}
[class*="st-key-fut_px_fila_"]{scroll-margin-top:72px}
@media(max-width:640px){.st-key-fut_px_menu{padding:20px 16px 18px;border-radius:16px}.st-key-fut_px_menu [data-testid="stHorizontalBlock"]{gap:12px !important}
  .fpm-t h2{font-size:1.35rem}.st-key-fut_px_menu .stButton{justify-content:flex-start}
  .st-key-fut_px_menu :is(.st-key-f_actualizar,.st-key-fut_px_vivo_ref){margin-left:0}.fpm-g .ley{margin-left:0}
  .fpm-r .ch{gap:10px;padding:10px 12px}.fpm-r .num{font-size:1.35rem}.fpm-r .txt{font-size:.8rem}
  .st-key-fut_px_menu .st-key-fut_px_dias{border-bottom:0}.st-key-fut_px_menu .st-key-fut_prox_dia,.st-key-fut_px_menu .st-key-fut_prox_dia .stRadio{width:100% !important}
  [data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia [role="radiogroup"]{display:flex !important;gap:3px !important;width:100% !important;max-width:none !important}
  [data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia [role="radiogroup"] label{flex:1 1 auto;justify-content:center;padding:8px 8px !important}
  [data-testid="stMain"] .st-key-fut_px_menu .st-key-fut_prox_dia label p{font-size:.9rem !important}
  .st-key-fut_px_menu [data-testid="stButtonGroup"] > div{grid-template-columns:repeat(2,minmax(0,1fr));gap:6px !important}
  .st-key-fut_px_menu [data-testid="stButtonGroup"] button{height:42px !important;padding:0 10px !important}
  .st-key-fut_px_menu [data-testid="stButtonGroup"] button img{margin-right:7px !important}
  .st-key-fut_px_menu .st-key-fut_px_acciones{justify-content:flex-start !important}}
"""


# Bandera de cada competición según el país de su código ESPN (imágenes de flagcdn.com: Windows no dibuja los emojis de bandera)
_PAIS_ISO = {
    "eng": "gb-eng", "sco": "gb-sct", "wal": "gb-wls", "nir": "gb-nir", "esp": "es", "ger": "de", "ita": "it", "fra": "fr", "ned": "nl",
    "por": "pt", "bel": "be", "tur": "tr", "gre": "gr", "aut": "at", "sui": "ch", "den": "dk", "nor": "no", "swe": "se", "fin": "fi",
    "pol": "pl", "hun": "hu", "rou": "ro", "rus": "ru", "irl": "ie", "isr": "il", "cro": "hr", "cze": "cz", "cyp": "cy", "srb": "rs", "ukr": "ua",
    "arg": "ar", "bra": "br", "chi": "cl", "col": "co", "per": "pe", "uru": "uy", "par": "py", "ecu": "ec", "bol": "bo", "ven": "ve",
    "mex": "mx", "usa": "us", "can": "ca", "crc": "cr", "hon": "hn", "gua": "gt", "slv": "sv", "pan": "pa", "jam": "jm",
    "ksa": "sa", "jpn": "jp", "kor": "kr", "chn": "cn", "aus": "au", "qat": "qa", "uae": "ae", "ind": "in", "egy": "eg", "mar": "ma",
    "rsa": "za", "uefa": "eu", "campeones": "us",
}
_ICONO_CONF = {"conmebol": ":material/public:", "concacaf": ":material/public:", "afc": ":material/public:", "caf": ":material/public:",
               "fifa": ":material/language:"}


def _bandera_url(espn):
    iso = _PAIS_ISO.get(str(espn or "").split(".")[0])
    return f"https://flagcdn.com/w40/{iso}.png" if iso else ""


def _bandera_md(espn):
    """Markdown de la bandera (imagen pequeña) o del icono de la competición; '' si no se conoce."""
    pref = str(espn or "").split(".")[0]
    iso = _PAIS_ISO.get(pref)
    if iso:
        return f"![{iso}]({_bandera_url(espn)}) "
    return (_ICONO_CONF.get(pref, "") + " ") if pref in _ICONO_CONF else ""


def _nombre_corto(nombre):
    """Nombre sin el país ni la categoría (los dice la bandera): «Championship (Inglaterra, 2ª)» -> «Championship»."""
    quitar = lambda m: " previa" if m.group(1) == "previa" else ""  # noqa: E731 - sin «previa» se confunde con el torneo
    return re.sub(r"\s*\(([^)]*)\)", quitar, str(nombre)).strip() or str(nombre)


def _grupo_comp(nombre, espn):
    if str(espn).startswith(_PREFIJOS_INTER):
        return "inter"
    return "ligas" if nombre in fl.ESPN_LIGA else "copas"


def _limpiar_comp(dia_txt):
    """«Ver todas»: suelta las competiciones y el equipo elegidos."""
    for g, _ in _GRUPOS_COMP:
        st.session_state[f"fut_px_comp_{g}_{dia_txt}"] = []
    st.session_state[f"fut_px_equipo_{dia_txt}"] = None


def _aviso_rachas(ligas_hoy=()):
    """Líneas del encabezado con las líneas que van en racha: las generales (todas las ligas juntas) y las de cada liga que juega hoy, las más
    largas primero. \"\" si no hay ninguna. Es un extra: si algo falla, el encabezado sale igual que antes."""
    try:
        general, por_liga = _rachas_datos(f"{_hoy():%Y-%m-%d}")
    except Exception:  # noqa: BLE001
        log.exception("cartelera: no se pudieron leer las líneas en racha")
        return ""
    orden = lambda kv: (-kv[1]["seg"], -kv[1]["n"])     # noqa: E731
    gen = sorted(general.items(), key=orden)[:4]
    lig = sorted(((k, r) for k, r in por_liga.items() if k[0] in set(ligas_hoy)), key=orden)[:4]

    def fila(titulo, nota, chips, n, clase=""):
        return f'<div class="fpm-r{clase}"><div class="cab"><b>{titulo}</b>{nota}</div><div class="tira" style="--n:{n}">{chips}</div></div>' if chips else ""

    def ficha(r, linea, detalle, donde):
        return (f'<div class="ch" title="{r["seg"]} aciertos seguidos, {donde}"><span class="num">{r["seg"]}</span>'
                f'<div class="txt">{_e(linea)}<small>{detalle}{r["bien"]} de {r["n"]} esta semana</small></div></div>')
    c_gen = "".join(ficha(r, linea, "", "en todas las ligas juntas") for linea, r in gen)
    c_lig = "".join(ficha(r, linea, f"{_e(_nombre_corto(liga))} · ", f"solo en {_e(liga)}") for (liga, linea), r in lig)
    return fila("Racha general", "Aciertos seguidos en todas las ligas", c_gen, len(gen)) + fila("Racha por liga", "Aciertos seguidos en las ligas de este día", c_lig, len(lig), " rl")


# --- Rachas de los equipos del día: qué línea viene cumpliendo cada uno, partido tras partido. Es el mismo cálculo que «Rachas de cada
# equipo» del análisis completo (football_analisis), hecho para todos los equipos de la pestaña a la vez.
_LINEAS_RACHA = {    # clave de fa._RACHAS y fa._RACHAS_STATS: (cómo se lee como línea, icono, color de su tabla)
    "g2": ("Marca 2 o más goles", "⚽", "#4f46e5"), "g1": ("Marca gol", "⚽", "#6366f1"),
    "gana": ("Gana", "🏆", "#f59e0b"), "invicto": ("Sin perder", "🛡️", "#10b981"),
    "pierde": ("Pierde", "📉", "#ef4444"), "sin_ganar": ("Sin ganar", "➖", "#94a3b8"),
    "cero": ("Portería a cero", "🧤", "#0ea5e9"), "ambos": ("Ambos anotan", "🤝", "#14b8a6"),
    "m25": ("Más de 2.5 goles", "📈", "#4f46e5"), "m15": ("Más de 1.5 goles", "📈", "#6366f1"),
    "u15": ("Menos de 1.5 goles", "🧊", "#64748b"), "u25": ("Menos de 2.5 goles", "🧊", "#64748b"),
    "c10": ("Más de 9.5 córners", "🚩", "#f97316"), "t5": ("Más de 4.5 tarjetas", "🟨", "#eab308"),
}
_MEMO_RACHA_EQ: dict = {}    # (tabla, equipo, id de ESPN, inicio del partido) -> sus rachas: no se recalculan en cada vuelta de la página
_STATS_RACHA = {c for c, *_ in fa._RACHAS_STATS}     # córners y tarjetas


def _rachas_de(f, lado):
    """([(seguidos, clave de la línea, ¿llega al primero de los partidos mirados?)], ¿falta algo por llegar?) de un equipo del día.

    Es su racha general en TODOS sus partidos oficiales antes de este (agenda de ESPN: liga, copas y torneos internacionales; sin
    amistosos), igual que en el análisis: un partido de copa o de Europa en medio también la corta. La de su misma sede (de local / de
    visita) no va: en la tabla se leería como la general. Mientras ESPN no entrega sus partidos: ([], True), y se piden por detrás; si
    ESPN no responde, nada (mejor que una racha inventada). Sin id de ESPN, con sus últimos fa._HIST_N partidos de la liga cargada.
    Córners y tarjetas: solo si su liga trae ese dato (si no, habría que bajar de ESPN cada partido); los que no lo tienen (copas,
    torneos internacionales) se completan con ESPN."""
    e = f["p"][lado]
    inicio = pd.to_datetime(f["p"].get("fecha") or f["hora"], utc=True)
    k = (f["clave_t"], e["fd"], str(e.get("espn_id") or ""), str(inicio))
    if k in _MEMO_RACHA_EQ:
        return _MEMO_RACHA_EQ[k], False
    espera = False
    if e.get("espn_id"):
        ev = fr.oficiales_ya(e["espn_id"], inicio)
        if ev is fr.ESPERA:
            return [], True
        if ev is None:
            return [], False
        filas = fa.filas_racha(ev, e["espn_id"], fa.filas_equipo(f["t"], e["fd"], 400))
        claves = {k for k, col in (("c10", "Corners"), ("t5", "Tarjetas")) if sum(col in r for r in filas) >= fa._MIN_CONTEO}
        espera = bool(claves) and fa.completar_stats(filas, lado == "local", fr.estadisticas_ya, con_sede=False, claves=claves)
    else:
        filas, claves = fa.filas_equipo(f["t"], e["fd"]), _STATS_RACHA
    clave_de = {txt: c for c, txt, _, _ in (*fa._RACHAS, *fa._RACHAS_STATS) if c in _LINEAS_RACHA}
    out = [(n, clave_de[txt], n >= len(filas)) for n, txt, sede in fa._rachas_equipo(filas, filas, lado == "local")
           if not sede and txt in clave_de and (clave_de[txt] not in _STATS_RACHA or (clave_de[txt] in claves and not espera))]
    if not espera:
        if len(_MEMO_RACHA_EQ) > 5000:
            _MEMO_RACHA_EQ.clear()
        _MEMO_RACHA_EQ[k] = out
    return out, espera


def _eq_racha(x):
    return x["f"]["p"]["local" if x["lado"] == "l" else "visita"]


def _num_racha(x):
    return f'{x["n"]}+' if x["tope"] else str(x["n"])


def _rachas_equipos(filas, faltan=None):
    """{clave de la línea: [{n, tope, sede, f, lado}]} de los equipos de `filas` en racha (fa._RACHA_MIN partidos seguidos o más), de la
    más larga a la más corta. Sin los torneos internacionales (su historial es solo el del torneo) ni los equipos de historial estimado.
    En `faltan` (si se pasa una lista) quedan los equipos cuyos partidos aún no llegan de ESPN. Es un extra: si algo falla, {}."""
    out = {}
    try:
        for f in filas:
            if f.get("t") is None or not f.get("clave_t") or _grupo_comp(f["liga"], f["espn"]) == "inter":
                continue
            for lado, ab in (("local", "l"), ("visita", "v")):
                e = f["p"][lado]
                if not e.get("fd") or e.get("estimado"):
                    continue
                lista, espera = _rachas_de(f, lado)
                if espera and faltan is not None:
                    faltan.append(e.get("nombre") or e["fd"])
                for n, k, tope in lista:
                    out.setdefault(k, []).append({"n": n, "tope": tope, "sede": "", "f": f, "lado": ab})
        for xs in out.values():
            xs.sort(key=lambda x: (-x["n"], not x["tope"], x["f"]["hora"], str(_eq_racha(x)["nombre"])))
    except Exception:  # noqa: BLE001
        log.exception("cartelera: no se pudieron calcular las rachas de los equipos")
        return {}
    return out


def _orden_lineas(rachas):
    """[(clave, equipos)] de las líneas con algún equipo en racha: primero la racha más larga; a igual largo, la que llevan más equipos."""
    orden = list(_LINEAS_RACHA)
    return sorted(((k, xs) for k, xs in rachas.items() if xs and k in _LINEAS_RACHA),
                  key=lambda kv: (-kv[1][0]["n"], not kv[1][0]["tope"], -len(kv[1]), orden.index(kv[0])))


def _rachas_eq_html(rachas, quien="entre los equipos de este día", cargando=False, n_max=8):
    """Tira «Rachas de equipos» del menú: una ficha por línea, con la racha más larga delante y los equipos que la vienen cumpliendo
    (el detalle de cada uno, al pasar el mouse). \"\" si no hay ninguna."""
    lineas = _orden_lineas(rachas)[:n_max]
    if not lineas:
        return ""

    def detalle(x):
        rival = x["f"]["p"]["visita" if x["lado"] == "l" else "local"]["nombre"]
        return f'{_eq_racha(x)["nombre"]} {_num_racha(x)}{" " + x["sede"] if x["sede"] else ""} (contra {rival}, {x["f"]["hora"]:%H:%M})'
    fichas = ""
    for k, xs in lineas:
        linea = _LINEAS_RACHA[k][0]
        escudos = "".join(f'<img src="{_e(u)}" alt="">' for u in (_logo_ok(_eq_racha(x).get("logo")) for x in xs[:3]) if u)
        escudos = f'<span class="esc">{escudos}</span>' if escudos else ""
        lider = xs[0]      # el del número; en la misma sede de hoy, se dice
        nombres = (_e(str(_eq_racha(lider)["nombre"])) + (f' ({_e(lider["sede"])})' if lider["sede"] else "")
                   + (f" y {len(xs) - 1} más" if len(xs) > 1 else ""))
        tip = f"{linea}. Partidos seguidos: " + " · ".join(map(detalle, xs[:10])) + (f" y {len(xs) - 10} más" if len(xs) > 10 else "")
        fichas += (f'<div class="ch" title="{_e(tip)}"><span class="num">{_num_racha(xs[0])}</span><div class="txt">{_e(linea)}'
                   f'<small>{escudos}<span class="nom">{nombres}</span></small></div></div>')
    nota = f"Partidos seguidos cumpliéndola, {quien}" + (". Faltan datos por cargar" if cargando else "")
    return (f'<div class="fpm-r eq"><div class="cab"><b>Rachas de equipos</b>{_e(nota)}</div>'
            f'<div class="tira" style="--n:{min(4, len(lineas))}">{fichas}</div></div>')


# «Ver» de las tablas de rachas: abre «Líneas» con el equipo en racha de Equipo A y su rival de hoy de Equipo B, el mercado y la línea de
# la racha, y los últimos partidos que la cubren más el que la cortó («Últimos 5…25»)
_VER_RACHA = {"g2": ("equipo", "mas", 1.5), "g1": ("equipo", "mas", 0.5), "gana": ("ganador", None, None),
              "invicto": ("nopierde", None, None), "pierde": ("pierde", None, None), "sin_ganar": ("ganador", None, None),
              "cero": ("cero", None, None), "ambos": ("ambossi", None, None),
              "m25": ("total", "mas", 2.5), "m15": ("total", "mas", 1.5), "u15": ("total", "menos", 1.5), "u25": ("total", "menos", 2.5),
              "c10": ("corners", "mas", 9.5), "t5": ("tarjetas", "mas", 4.5)}


def _id_en_lineas(f, lado):
    """Id del equipo en «Líneas»: el de la cartelera o, si la lista de equipos de «Líneas» llegó después de armarla (la sección es un
    fragmento y se vuelve a dibujar con la cartelera de antes), el de _MAPAS. "" si no está."""
    e = f["p"][lado]
    return str(e.get("id") or (_MAPAS.get("ids", {}).get((f.get("liga"), e.get("fd"))) if e.get("fd") else None)
               or _MAPAS.get("espn", {}).get(str(e.get("espn_id") or "")) or "")


def _url_racha(x, k):
    """Dirección de «Líneas» para revisar la racha `k` del equipo de `x` (botón «Ver» de las tablas de rachas). None si algún equipo
    no está en «Líneas»."""
    import football   # aquí dentro: football importa este módulo
    if k not in _VER_RACHA:
        return None
    que, lado, linea = _VER_RACHA[k]
    yo, otro = ("local", "visita") if x["lado"] == "l" else ("visita", "local")
    ultimos = 25 if x["tope"] else next((v for v in (5, 10, 15, 20, 25) if v > x["n"]), 25)
    lin = "-".join([_id_en_lineas(x["f"], yo), _id_en_lineas(x["f"], otro), que, *([lado, f"{linea:.1f}"] if lado else []), f"u{ultimos}"])
    if que not in fl.ENLACES or not fl.RE_ENLACE.fullmatch(lin):
        return None
    return "?" + urllib.parse.urlencode({"s": secciones.FUTBOL, "sl_f_g": football.G_EQUIPOS, "sl_f_v": football.LINEAS, "lin": lin})


def _rachas_tablas_html(lineas, n_top=5):
    """Una tabla por línea con los equipos que más partidos seguidos la llevan cumpliendo (★ = el equipo en racha), cada uno con su
    botón «Ver» para revisar sus partidos en «Líneas»."""
    tablas = []
    for k, xs in lineas:
        linea, ico, color = _LINEAS_RACHA[k]
        items = [(x["f"], _num_racha(x), _barra1(min(100, 5 * x["n"])), x["lado"],
                  f'{_eq_racha(x)["nombre"]}: {_num_racha(x)} partidos seguidos' + (f' {x["sede"]}' if x["sede"] else ""),
                  _url_racha(x, k) or "")
                 for x in xs[:n_top]]
        tablas.append(_tabla_top(ico, linea, color, items, n_top, chip=_pl(len(xs), "equipo", "equipos")))
    return f'<div class="cr-tabs">{"".join(tablas)}</div>'.replace('title="Favorito"', 'title="En racha"')


def _titulo_menu(texto):
    return f'<div class="fpm-t"><h2>Próximos partidos</h2><p>{texto}</p></div>'


def _pl(n, uno, varios):
    return f"{n} {uno if n == 1 else varios}"


def _panel_competiciones(crudos, dia, vivo=False):
    """Las competiciones del día dentro del menú, agrupadas. Devuelve el conjunto de las elegidas (vacío = todas).
    Las que tienen partidos con líneas en racha llevan un punto naranja."""
    info = {}
    con_racha = _racha_por_partido(f"{dia:%Y-%m-%d}")
    for n, espn, p in crudos:
        h = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA)
        d = info.setdefault(n, {"espn": espn, "n": 0, "h": h, "gen": 0, "lig": 0})
        d["n"] += 1
        d["gen"] += bool((con_racha.get(p["id"]) or {}).get("gen"))
        d["lig"] += bool((con_racha.get(p["id"]) or {}).get("lig"))
        d["h"] = min(d["h"], h)
    por_grupo = {g: [] for g, _ in _GRUPOS_COMP}
    for n, d in info.items():
        por_grupo[_grupo_comp(n, d["espn"])].append(n)
    for g in por_grupo:   # primero las que empiezan antes; a igual hora, las que tienen más partidos
        por_grupo[g].sort(key=lambda n: (info[n]["h"], -info[n]["n"], n))
    dia_txt = f"{dia:%Y%m%d}" + ("v" if vivo else "")   # «En vivo» guarda su propia selección
    con_md = hasattr(st, "pills")   # las píldoras aceptan Markdown: la bandera y el número van dentro
    # las ligas ocupan las 4 columnas del menú; copas y torneos se reparten la fila de abajo para quedar parejos de alto
    nc, ni = len(por_grupo["copas"]), len(por_grupo["inter"])
    k = min((1, 2, 3), key=lambda k: max(math.ceil(nc / k), math.ceil(ni / (4 - k)))) if nc and ni else 4
    cols = {"ligas": 3 if len(por_grupo["ligas"]) == 3 else 4, "copas": k, "inter": 4 - k or 4}   # con 3 ligas, la fila queda completa
    cortos = [_nombre_corto(n) for n in info]

    def rotulo(n):   # «Primera División» de dos países el mismo día: se añade el país
        corto, pais = _nombre_corto(n), re.search(r"\(([^),]+)", str(n))
        return f"{corto} · {pais.group(1)}" if pais and cortos.count(corto) > 1 else corto
    arriba, abajo = st.container(), st.columns([k, 4 - k]) if k < 4 else [st.container()] * 2
    sitio = {"ligas": arriba, "copas": abajo[0], "inter": abajo[1]}
    elegidas, pista = set(), ('<span>Elige una o varias para ver solo esos partidos</span>'
                              + ('<span class="ley"><b class="fpm-rp">●</b> Racha general &nbsp; <b class="fpm-rp rl">●</b> Racha en la liga</span>' if con_racha else ''))
    qp, ss = st.query_params, st.session_state
    pedidas = [] if ss.get("fut_px_url_leida") else qp.get_all("liga")   # liga abierta con la ruedita en otra pestaña (rueda.py), o F5
    ss["fut_px_url_leida"] = True
    for g, titulo in _GRUPOS_COMP:
        nombres = por_grupo[g]
        if not nombres:
            continue
        key = f"fut_px_comp_{g}_{dia_txt}"
        ss[key] = [x for x in (ss.get(key) or pedidas) if x in nombres]   # un partido que ya empezó puede quitar opciones
        lado = sitio[g].container(key=f"fut_px_cols{cols[g]}_{g}")
        lado.markdown(f'<div class="fpm-g" data-ligas="{_e("|".join(nombres))}">{titulo}{pista}</div>', unsafe_allow_html=True)
        pista = ""
        if con_md:
            v = lado.pills(titulo, nombres, selection_mode="multi", key=key, label_visibility="collapsed",
                           format_func=lambda n: f"{_bandera_md(info[n]['espn'])}{rotulo(n)}" + (" :orange[●]" if info[n]["gen"] else "")
                                      + (" :green[**●**]" if info[n]["lig"] else "") + f" :gray[{info[n]['n']}]")      # el número va al final: el CSS lo manda a la derecha
        else:   # Streamlit antiguo
            v = lado.multiselect(titulo, nombres, key=key, label_visibility="collapsed", placeholder="Todas",
                                 format_func=lambda n: f"{n}" + (" ●" if info[n]["gen"] else "") + (" ◆" if info[n]["lig"] else "") + f" · {info[n]['n']}")
        elegidas |= set(v or [])
    if elegidas and set(qp.get_all("liga")) != elegidas:
        qp["liga"] = sorted(elegidas)
    elif not elegidas and "liga" in qp:
        del qp["liga"]
    return elegidas


# ---------------------------------------------------------------------------
# Equipos del menú: un buscador y los favoritos. Elegir uno deja solo sus partidos, con la simulación abierta.
# Los favoritos van en la carpeta del historial: así el respaldo en GitHub los trae de vuelta cuando Streamlit Cloud se reinicia.
# ---------------------------------------------------------------------------
def _ruta_favs():
    return freg._DIR / "favoritos_equipos.json"


def _id_eq(e):
    """Id de ESPN del equipo (el mismo en todas sus competiciones); sin él, su nombre."""
    return str(e.get("espn_id") or "") or f"n:{_nombre_eq(e)}"


def _nombre_eq(e):
    return e.get("nombre") or next((x for x in e.get("nombres") or [] if x), "") or e.get("abbr") or "?"


def favoritos():
    """[{id, nombre, logo}] de los equipos favoritos, en el orden en que se marcaron."""
    ss = st.session_state
    if "fut_favs" not in ss:
        freg._restaurar()      # en la nube, recién reiniciada: primero lo que está guardado en GitHub
        try:
            d = json.loads(_ruta_favs().read_text(encoding="utf-8"))
            ss["fut_favs"] = [x for x in d if isinstance(x, dict) and x.get("id")] if isinstance(d, list) else []
        except FileNotFoundError:
            ss["fut_favs"] = []
        except Exception:  # noqa: BLE001
            log.exception("favoritos de fútbol: no se pudo leer el archivo")
            ss["fut_favs"] = []
    return ss["fut_favs"]


def _guardar_favs(favs):
    st.session_state["fut_favs"] = favs
    try:
        ruta = _ruta_favs()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(favs, ensure_ascii=False), encoding="utf-8")
        tmp.replace(ruta)
        rgh.encolar(ruta, freg._DIR)
    except Exception:  # noqa: BLE001 - sin disco siguen valiendo en esta sesión
        log.exception("favoritos de fútbol: no se pudieron guardar")


def _alternar_fav(eq):
    favs = favoritos()
    otros = [f for f in favs if f["id"] != eq["id"]]
    _guardar_favs(otros if len(otros) < len(favs) else favs + [{k: eq[k] for k in ("id", "nombre", "logo")}])


def _fav_tocado(clave, clave_favs):
    """Tocar un favorito es buscarlo (y llevar a su partido); tocarlo otra vez lo suelta."""
    _elegir_eq(clave, st.session_state.get(clave_favs))


def _equipos_del_dia(crudos):
    """{id: {id, nombre, abbr, logo, n, hora, rival, liga, bandera}} de los equipos que juegan en `crudos` (hora, rival y competición:
    los de su primer partido)."""
    out = {}
    for liga, espn, p in crudos:
        h = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA)
        for lado, otro in (("local", "visita"), ("visita", "local")):
            e = p[lado]
            d = out.setdefault(_id_eq(e), {"id": _id_eq(e), "nombre": _nombre_eq(e), "abbr": e.get("abbr") or "",
                                           "logo": _logo_ok(e.get("logo")) or "", "n": 0, "hora": None})
            d["n"] += 1
            if d["hora"] is None or h < d["hora"]:
                d.update(hora=h, rival=_nombre_eq(p[otro]), liga=_nombre_corto(liga), bandera=_bandera_url(espn))
    return out


def _del_equipo(crudos, eq):
    return [x for x in crudos if eq in (_id_eq(x[2]["local"]), _id_eq(x[2]["visita"]))]


# --- calendario de cada favorito (ESPN, todas sus competiciones): si está jugando ahora o cuándo es su próximo partido
ESPN_AGENDA_EQ = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/teams/{id}/schedule"
_AGENDAS: dict = {}       # id de ESPN -> (momento, partidos): se guarda 1 hora para todas las sesiones
_AGENDA_PAUSA = [0.0]     # tras un 403/429 de ESPN no se piden calendarios durante 30 min
_HORAS_PARTIDO = 2.25     # uno empezado hace menos que esto se da por en juego (3 h si ESPN ya lo daba en juego: prórroga y penales)


def _agenda_fav(espn_id):
    """Partidos por jugar del equipo (y el que esté jugando) en todas sus competiciones, según su calendario de ESPN: [{ini (hora local),
    estado, rival, liga, espn}] del más cercano al más lejano. Lanza error si ESPN no responde (no se guarda: se reintenta en 2 min)."""
    guardada = _AGENDAS.get(espn_id)
    if guardada and time.time() - guardada[0] < 3600:
        return guardada[1]
    if time.time() < _AGENDA_PAUSA[0]:
        raise RuntimeError("ESPN pidió esperar: calendarios en pausa")
    try:
        js = get_json(ESPN_AGENDA_EQ.format(id=espn_id), params={"fixture": "true"}, timeout=8, retries=0)
    except Exception as e:
        if getattr(getattr(e, "response", None), "status_code", 0) in (403, 429):
            _AGENDA_PAUSA[0] = time.time() + 1800
        raise
    nombres, out = {v: k for k, v in _competiciones().items()}, []
    for ev in js.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        cs = comp.get("competitors") or []
        yo = next((c for c in cs if str((c.get("team") or {}).get("id")) == str(espn_id)), None)
        rival = next((c for c in cs if c is not yo), None)
        ini = pd.to_datetime(ev.get("date"), utc=True, errors="coerce")
        if yo is None or rival is None or pd.isna(ini):
            continue
        lg, t = ev.get("league") or {}, rival.get("team") or {}
        slug = str(lg.get("slug") or "")
        out.append({"ini": ini.tz_convert(ZONA), "estado": str(((comp.get("status") or {}).get("type") or {}).get("state") or ""),
                    "rival": str(t.get("displayName") or t.get("shortDisplayName") or t.get("abbreviation") or "?"),
                    "liga": _nombre_corto(nombres[slug]) if slug in nombres else str(lg.get("abbreviation") or lg.get("name") or ""),
                    "espn": slug})
    out.sort(key=lambda x: x["ini"])
    _AGENDAS[espn_id] = (time.time(), out)
    return out


def _en_agenda(agenda, ahora=None):
    """(partido que está jugando o None, próximo partido o None) según el calendario del equipo."""
    ahora = ahora if ahora is not None else pd.Timestamp.now(tz=ZONA)
    vivo = prox = None
    for x in agenda or []:
        if x["estado"] == "post":      # terminado, aplazado o suspendido
            continue
        if x["ini"] > ahora:
            prox = prox or x
        elif ahora - x["ini"] <= pd.Timedelta(hours=3 if x["estado"] == "in" else _HORAS_PARTIDO):
            vivo = vivo or x
    return vivo, prox


def _agendas_favs(favs, juegan, espera=2.5):
    """{id: (en juego, próximo)} de los favoritos que no juegan en la pestaña abierta (solo los que tienen id de ESPN). Uno que no
    llega a tiempo sale en la próxima vuelta."""
    ids = [f["id"] for f in favs if f["id"] not in juegan and not str(f["id"]).startswith("n:")]
    if not ids:
        return {}
    listos, _ = _lo_que_este({("agenda", i): partial(_agenda_fav, i) for i in ids}, espera)
    return {c[1]: _en_agenda(v) for c, v in listos.items() if v is not None}


def _dia_corto(d, hoy=None):
    """«Hoy», «Mañana» o «Lun 8 dic»."""
    hoy = hoy or _hoy()
    if d == hoy:
        return "Hoy"
    if d == hoy + timedelta(days=1):
        return "Mañana"
    return f"{_DIAS_ES[d.weekday()][:3].capitalize()} {d.day} {_MESES_ES[d.month - 1][:3]}"


def _cuando_txt(ini, hoy=None):
    """«hoy a las 21:00», «mañana a las 21:00» o «el lunes 8 de diciembre a las 21:00»."""
    hoy, d = hoy or _hoy(), ini.date()
    dia = "hoy" if d == hoy else "mañana" if d == hoy + timedelta(days=1) else f"el {_fecha_larga(d).lower()}"
    return f"{dia} a las {ini:%H:%M}"


def _partido_txt(p, vivo=False):
    contra = f"contra {p['rival']}" + (f" ({p['liga']})" if p.get("liga") else "")
    return f"Jugando ahora {contra}" if vivo else f"Próximo partido: {_cuando_txt(p['ini'])}, {contra}"


def _aviso_no_juega(x, en_vivo):
    """Lo que se dice al elegir un equipo que no juega en la pestaña abierta: cuándo es su próximo partido, si se sabe."""
    txt = f"{x['nombre']} no juega {'en este momento' if en_vivo else 'este día'}."
    return f"{txt} {_partido_txt(x['prox'])}." if x.get("prox") else f"{txt} Elige otro equipo o toca «Ver todas»."


def _clave_equipo(pestana, hoy=None):
    """Clave de session_state con el equipo elegido en esa pestaña (cada día, y «En vivo», guarda el suyo)."""
    dia = (hoy or _hoy()) + timedelta(days=1 if pestana == DIAS[2] else 0)
    return f"fut_px_equipo_{dia:%Y%m%d}" + ("v" if pestana == DIAS[1] else "")


def _donde_juega(id_eq, actual):
    """Pestaña con el partido del equipo: la abierta si juega en ella; si no, «En vivo» si se está jugando, «Hoy» o «Mañana».
    None si no juega en ninguna (o ESPN no respondió). Sale de los mismos marcadores que dibujan las pestañas (ya guardados)."""
    hoy = _hoy()
    for pestana in dict.fromkeys((actual, DIAS[1], DIAS[0], DIAS[2])):
        try:
            crudos = _partidos_en_vivo(hoy) if pestana == DIAS[1] else _partidos_de_todas(hoy + timedelta(days=int(pestana == DIAS[2])))
        except Exception:  # noqa: BLE001
            log.warning("favoritos: no se pudo mirar «%s»", pestana, exc_info=True)
            continue
        if _del_equipo(crudos, id_eq):
            return pestana
    return None


def _elegir_eq(clave, id_eq):
    """Deja elegido el equipo; si es uno (no la ✕), pide llevar a la pestaña de su partido (ver _ir_al_partido)."""
    ss = st.session_state
    ss[clave] = id_eq
    if id_eq:
        ss["fut_px_ir_eq"] = {"id": id_eq, "desde": clave}
    else:
        ss.pop("fut_px_ir_eq", None)


def _ir_al_partido():
    """Equipo recién tocado (en Favoritos o el buscador) que no juega en la pestaña abierta: se pasa a la que tiene su partido (en vivo,
    hoy o mañana) con el equipo ya elegido. Corre antes de dibujar las pestañas; si no juega en ninguna, se queda y se avisa su próximo
    partido."""
    ss = st.session_state
    ir, actual = ss.pop("fut_px_ir_eq", None), ss.get("fut_prox_dia") or DIAS[0]
    if not isinstance(ir, dict) or not ir.get("id") or actual not in DIAS[:3] or ss.get(ir.get("desde")) != ir["id"]:
        return
    with st.spinner("Buscando su partido…"):
        destino = _donde_juega(ir["id"], actual)
    if destino and destino != actual:
        ss[ir["desde"]] = None    # la pestaña de la que se sale vuelve a la lista completa
        ss["fut_prox_dia"] = destino
        ss[_clave_equipo(destino)] = ir["id"]
        st.rerun()    # otra vuelta: así la dirección (?d=) también queda con la pestaña nueva


_COMPS = {}


def _componente(nombre, html):
    """Componentes propios del menú (buscador y favoritos), registrados una sola vez. None si Streamlit no tiene componentes v2."""
    if nombre not in _COMPS:
        try:
            from streamlit.components.v2 import component
            _COMPS[nombre] = component(nombre, html=html, css=_BQ_CSS, js=_BQ_JS, isolate_styles=False)
        except Exception:  # noqa: BLE001
            log.exception("menú de fútbol: no se pudo registrar el componente %s", nombre)
            _COMPS[nombre] = None
    return _COMPS[nombre]


def _componente_buscador():
    return _componente("fut_buscador_equipos", _BQ_HTML)


def _componente_favoritos():
    return _componente("fut_favoritos_equipos", _BF_HTML)


def _evento(clave_comp, nombre):
    """Lo que mandó un componente del menú en este clic ({id, n}), o None."""
    v = (st.session_state.get(clave_comp) or {}).get(nombre)
    return v if isinstance(v, dict) else None


def _eq_buscado(clave, clave_comp="fut_px_buscador"):
    """Equipo elegido en el buscador (o en Favoritos). Corre antes de dibujar la página: así todo se dibuja ya con él."""
    v = _evento(clave_comp, "elegido")
    if v is not None:
        _elegir_eq(clave, v.get("id"))


def _quitar_fav(id_eq):
    favs = favoritos()
    if any(f["id"] == id_eq for f in favs):
        _guardar_favs([f for f in favs if f["id"] != id_eq])


def _fav_quitado(clave_comp="fut_px_favoritos"):
    v = _evento(clave_comp, "quitar")
    if v is not None:
        _quitar_fav(v.get("id"))


def _copiar_eq(desde, hacia):
    _elegir_eq(hacia, st.session_state.get(desde))


def _dato_eq(i, x):
    """Un equipo tal como lo dibujan el buscador y Favoritos. Si no juega en la pestaña abierta: «vivo» (está jugando) o «prox» (su
    próximo partido), con su rival y competición."""
    d = {"id": i, "nombre": x["nombre"], "abbr": x.get("abbr") or "", "logo": _logo_ok(x.get("logo")),
         "hora": f"{x['hora']:%H:%M}" if x.get("hora") is not None else "", "rival": x.get("rival") or "",
         "liga": x.get("liga") or "", "bandera": x.get("bandera") or ""}
    p = None if d["hora"] else x.get("vivo") or x.get("prox")
    if p:
        vivo = p is x.get("vivo")
        d.update(estado="vivo" if vivo else "prox", rival=p["rival"], liga=p["liga"], bandera=_bandera_url(p["espn"]),
                 detalle=_partido_txt(p, vivo) + (". Tócalo para verlo en «En vivo»." if vivo else "."))
        if not vivo:
            d.update(cuando=_dia_corto(p["ini"].date()), a_las=f"{p['ini']:%H:%M}")
    return d


def _favoritos_menu(lugar, todos, ids_fav, clave, nojuega):
    """Botón «★ Favoritos»: tocar un equipo lo elige (su partido, con la simulación abierta); la ✕ lo quita de favoritos."""
    ss, elegido = st.session_state, st.session_state.get(clave)

    def orden(r):   # primero los que están jugando, luego los del día por hora, los demás por la fecha de su próximo partido
        x, est = todos[r["id"]], r.get("estado")
        momento = x["hora"] if r["hora"] else x["prox"]["ini"] if est == "prox" else None
        return ({"vivo": 0}.get(est, 1 if r["hora"] else 2 if est == "prox" else 3),
                momento.isoformat() if momento is not None else "", fl.normalizar(r["nombre"]))
    filas = sorted((_dato_eq(i, todos[i]) for i in ids_fav), key=orden)
    comp = _componente_favoritos()
    if comp is not None:
        try:
            with lugar:
                r = comp(key="fut_px_favoritos", data={"favs": filas, "elegido": elegido, "nojuega": nojuega}, width="content",
                         on_elegido_change=partial(_eq_buscado, clave, "fut_px_favoritos"), on_quitar_change=_fav_quitado)
        except Exception:  # noqa: BLE001 - sin el componente queda un desplegable de Streamlit
            log.warning("favoritos: el componente no se pudo dibujar; se usa el desplegable simple", exc_info=True)
        else:
            v, quitar = r.get("elegido"), r.get("quitar")
            nuevo = (v.get("id") if v.get("id") in todos else None) if isinstance(v, dict) else elegido
            quitar = quitar.get("id") if isinstance(quitar, dict) and quitar.get("id") in ids_fav else None
            if nuevo != elegido or quitar:   # no los guardaron las funciones del evento: se guardan y se redibuja (una sola vez)
                if nuevo != elegido:
                    _elegir_eq(clave, nuevo)
                if quitar:
                    _quitar_fav(quitar)
                st.rerun()
            return
    clave_favs = f"{clave}_fav"

    def chip(i):
        d = _dato_eq(i, todos[i])
        cuando = d["hora"] or {"vivo": "en vivo", "prox": f"{d.get('cuando')} {d.get('a_las')}"}.get(d.get("estado"), "no juega")
        return (f"![]({d['logo']}) " if d["logo"] else "") + f"{d['nombre']} :gray[{cuando}]"
    with lugar, st.popover(f"Favoritos ({len(filas)})" if filas else "Favoritos", icon=":material/star:"):
        if not filas:
            st.caption("Todavía no tienes favoritos. Busca un equipo y toca «Añadir a favoritos».")
        else:
            ss[clave_favs] = elegido if elegido in ids_fav else None
            st.pills("Favoritos", [f["id"] for f in filas], selection_mode="single", key=clave_favs, format_func=chip,
                     on_change=_fav_tocado, args=(clave, clave_favs), label_visibility="collapsed")


def _buscador_equipos(todos, ids_fav, clave, rotulo, nojuega):
    """Dibuja el buscador; lo elegido queda en st.session_state[clave]."""
    ss, elegido = st.session_state, st.session_state.get(clave)
    orden = sorted(todos, key=lambda i: fl.normalizar(todos[i]["nombre"]))
    comp = _componente_buscador()
    if comp is not None:
        datos = {"equipos": [{**_dato_eq(i, todos[i]), "fav": i in ids_fav} for i in orden],
                 "elegido": elegido, "rotulo": rotulo, "nojuega": nojuega,
                 "placeholder": "Busca el partido de un equipo"}
        try:
            v = comp(key="fut_px_buscador", data=datos, on_elegido_change=partial(_eq_buscado, clave)).get("elegido")
        except Exception:  # noqa: BLE001 - sin el componente queda la lista simple de Streamlit
            log.warning("buscador de equipos: el componente no se pudo dibujar; se usa la lista simple", exc_info=True)
        else:
            nuevo = (v.get("id") if v.get("id") in todos else None) if isinstance(v, dict) else elegido
            if nuevo != elegido:   # no lo guardó _eq_buscado: se guarda y se redibuja con él (una sola vez: luego ya coinciden)
                _elegir_eq(clave, nuevo)
                st.rerun()
            return
    lista = f"{clave}_lista"
    ss[lista] = elegido

    def etiqueta(i):
        x = todos[i]
        return f"{x['nombre']} · {x['hora']:%H:%M}" if x.get("hora") is not None else f"{x['nombre']} · {nojuega.lower()}"
    st.selectbox("Buscar equipo", orden, key=lista, index=None, format_func=etiqueta, placeholder="Buscar equipo…",
                 label_visibility="collapsed", on_change=_copiar_eq, args=(lista, clave))


def _panel_equipos(crudos, dia_txt, rotulo="Juegan hoy", nojuega="No juega este día", lugar_favs=None):
    """Buscador de equipos dentro del menú y el botón «★ Favoritos» (en `lugar_favs`: la fila de los días). Devuelve (id del equipo
    elegido o None, {id: equipo} de los del día y los favoritos)."""
    ss, juegan, favs = st.session_state, _equipos_del_dia(crudos), favoritos()
    agendas = _agendas_favs(favs, juegan)    # los favoritos que no juegan aquí: si están jugando ahora o cuándo vuelven a jugar
    todos = {**{f["id"]: {**f, "n": 0, "hora": None, **dict(zip(("vivo", "prox"), agendas.get(f["id"], (None, None))))} for f in favs},
             **juegan}
    clave = f"fut_px_equipo_{dia_txt}"
    if ss.get(clave) not in todos:     # ya no está (en vivo, su partido terminó): sin elegir
        ss[clave] = None
    ids_fav = [f["id"] for f in favs]
    caja = st.container(key="fut_px_equipos")
    _favoritos_menu(lugar_favs if lugar_favs is not None else caja, todos, ids_fav, clave, nojuega)
    c_b, c_f = caja.columns([3, 1.4], vertical_alignment="center")
    with c_b:
        _buscador_equipos(todos, ids_fav, clave, rotulo, nojuega)
    elegido = ss.get(clave)
    if elegido:
        es_fav = elegido in ids_fav
        c_f.button("Quitar de favoritos" if es_fav else "Añadir a favoritos", key="fut_px_fav_btn", on_click=_alternar_fav,
                   args=(todos[elegido],), icon=":material/star:" if es_fav else ":material/star_border:", use_container_width=True)
    return elegido, todos


def _refrescar():
    """«Actualizar datos»: vuelve a pedir los partidos del día y el historial de las ligas."""
    import football as fb   # aquí dentro: football importa este módulo
    for f in (_dia_espn, _dia_vivo, _FALLOS, _AGENDAS):
        f.clear()
    fb._actualizar()


def _buscar_y_ordenar(filas):
    """Buscador de equipo y orden de los partidos. Devuelve los que se ven, ya ordenados."""
    c_eq, c_orden = st.columns([3, 2])
    # buscador con sugerencias al instante: al escribir cada letra el desplegable filtra los equipos del día (sin pulsar Enter)
    equipos = sorted({e["nombre"] for f in filas for e in (f["p"]["local"], f["p"]["visita"])}, key=fl.normalizar)
    q = c_eq.selectbox("Equipo", equipos, index=None, key="fut_px_eq1", placeholder="Buscar equipo…")   # un solo equipo
    movimiento.script(_JS_BUSCADOR)
    claves = {"Hora": lambda f: f["hora"],
              "Más goles esperados": lambda f: -(f["sim"]["total"] if f["sim"] else -1),
              "Más parejos": lambda f: abs(f["sim"]["p_l"] - f["sim"]["p_v"]) if f["sim"] else 9,
              "Favorito más claro": lambda f: -(max(f["sim"]["p_l"], f["sim"]["p_v"]) if f["sim"] else -1)}
    orden = c_orden.selectbox("Ordenar por", list(claves), key="fut_px_orden")
    return sorted((f for f in filas if not q or q in (f["p"]["local"]["nombre"], f["p"]["visita"]["nombre"])), key=claves[orden])


# Las dos vistas del Historial: el valor queda igual (lo usan session_state y el resto del código); se muestran con íconos de línea
_VISTAS_HIST = {"🎯 Pronósticos por partido": ":material/target: Pronósticos por partido",
                "📋 Líneas guardadas": ":material/assignment: Líneas guardadas"}


def proximos_todas():
    """Cartelera de todas las ligas: quién juega hoy o mañana, con la simulación de cada partido a la vista."""
    import football as fb   # aquí dentro: football importa este módulo
    st.markdown(f"<style>{fa.CSS}{_CSS_CARTELERA}{_CSS_SOBRIO}{_CSS_TARJETAS}{_CSS_AZUL}{_CSS_MENU}</style>", unsafe_allow_html=True)
    if st.session_state.get("fut_prox_dia") not in DIAS:
        st.session_state.pop("fut_prox_dia", None)
    _ir_al_partido()   # equipo recién tocado: a la pestaña de su partido (antes de dibujar las pestañas)
    en_vivo = st.session_state.get("fut_prox_dia") == "🔴 En vivo"
    menu = st.container(key="fut_px_menu")
    with menu:
        c_tit, c_act = st.columns([5, 1.5])
        titulo = c_tit.empty()   # se completa al final, cuando ya se sabe cuántos partidos hay
        if en_vivo:   # un clic = volver a dibujar: los marcadores se guardan 30 s
            c_act.button(":material/refresh: Actualizar", key="fut_px_vivo_ref")
        else:
            c_act.button(":material/refresh: Actualizar datos", on_click=_refrescar, key="f_actualizar",
                         help="Vuelve a descargar los partidos y marcadores. Los archivos de football-data.co.uk se guardan 1 hora.")
        rachas = st.empty()      # las líneas en racha, a todo el ancho: también se completan al final
        c_dias, c_acc = st.container(key="fut_px_dias").columns([3.2, 2.2], vertical_alignment="center")
        cuando = c_dias.radio("Día", DIAS, horizontal=True, key="fut_prox_dia", label_visibility="collapsed",
                              format_func=lambda x: x.split(" ", 1)[-1])
        try:   # «★ Favoritos» y «Ver todas», en fila a la derecha de los días
            acciones = c_acc.container(key="fut_px_acciones", horizontal=True, horizontal_alignment="right", vertical_alignment="center")
        except TypeError:   # Streamlit sin contenedores en fila
            acciones = c_acc.container(key="fut_px_acciones")
    if cuando == "📊 Historial":
        titulo.markdown(_titulo_menu("Los pronósticos y las líneas que se fueron guardando cada día."), unsafe_allow_html=True)
        vista = st.radio("Historial", list(_VISTAS_HIST), horizontal=True, key="fut_hist_vista", label_visibility="collapsed",
                         format_func=_VISTAS_HIST.get)
        faltan = [f for f in ("carpeta_exportacion", "fijar_carpeta_exportacion", "exportar", "pronosticos_csv",
                              "leer_lineas", "guardar_lineas", "dias_lineas") if not hasattr(freg, f)]
        if faltan:   # versión vieja de football_registro.py: se avisa en vez de esconder la sección
            st.warning("📁 Las copias automáticas en carpeta necesitan la versión nueva de **football_registro.py**. Reemplaza ese "
                       "archivo y reinicia la app (detenla y vuelve a lanzarla).")
        else:
            try:
                _panel_respaldo()
            except Exception as e:  # noqa: BLE001
                log.exception("estado del respaldo en GitHub")
                st.warning(f"No se pudo leer el estado del respaldo en GitHub: {type(e).__name__}: {e}")
            try:
                _panel_carpeta()
            except Exception as e:  # noqa: BLE001
                log.exception("panel de carpeta de exportación")
                st.warning(f"📁 No se pudo mostrar «Copias automáticas en carpeta»: {type(e).__name__}: {e}")
        try:
            if vista.startswith("📋"):
                _historial_lineas()
            else:
                freg.panel_historial()
        except Exception as e:  # noqa: BLE001
            log.exception("historial de fútbol")
            st.caption(f"No se pudo leer el historial: {type(e).__name__}: {e}")
        return
    dia = _hoy() + (timedelta(days=1) if cuando == "Mañana" else timedelta(0))
    fecha = _fecha_larga(dia)
    with menu:
        with st.spinner("Buscando los partidos que se están jugando…" if en_vivo else "Buscando los partidos de todas las ligas…"):
            try:
                crudos = _partidos_en_vivo(dia) if en_vivo else _partidos_de_todas(dia)
            except Exception:  # noqa: BLE001
                log.exception("cartelera: ESPN no respondió")
                titulo.markdown(_titulo_menu(f"<b>{fecha}</b>"), unsafe_allow_html=True)
                st.warning("ESPN no respondió. Espera un momento y pulsa «Actualizar datos».")
                return
        dia_txt = f"{dia:%Y%m%d}" + ("v" if en_vivo else "")   # «En vivo» guarda su propia selección
        eq = None
        if crudos or favoritos():   # sin partidos, «★ Favoritos» sigue: lleva al partido de cada uno o avisa el próximo
            eq, equipos = _panel_equipos(crudos, dia_txt, rotulo="En juego ahora" if en_vivo else f"Juegan {cuando.lower()}",
                                         nojuega="No está jugando ahora" if en_vivo else "No juega este día", lugar_favs=acciones)
        if crudos:
            sel = _panel_competiciones(crudos, dia, vivo=en_vivo)
            rachas_eq = st.empty()   # «Rachas de equipos»: se completa cuando ya están las tablas de las ligas
        else:
            aviso = ("No hay partidos en juego en este momento: mira los próximos en «Hoy»." if en_vivo else
                     _aviso_sin_partidos(dia, cuando, acciones))
            titulo.markdown(_titulo_menu(f"<b>{fecha}.</b> " + aviso), unsafe_allow_html=True)
    if not crudos:
        if eq:
            st.info(_aviso_no_juega(equipos[eq], en_vivo))
        if cuando == "Hoy":
            with st.spinner("Buscando los resultados de hoy…"):
                html = _resumen_dia(f"{dia:%Y-%m-%d}", _con_resultados(f"{dia:%Y-%m-%d}"), freg.resolver_y_guardar(freg.cargar()))
            st.markdown(html, unsafe_allow_html=True)
        return
    n_comp = _pl(len({n for n, _, _ in crudos}), "competición", "competiciones")
    suyos = _del_equipo(crudos, eq) if eq else []
    if eq or sel:
        acciones.button("Ver todas", key="fut_px_comp_limpiar", on_click=_limpiar_comp, args=(dia_txt,))
    if eq:
        nombre = equipos[eq]["nombre"]
        txt = (f"Viendo {'el partido' if len(suyos) == 1 else f'los {len(suyos)} partidos'} de {_e(nombre)}, de {len(crudos)}."
               if suyos else f"{_e(nombre)} no juega {'en este momento' if en_vivo else 'este día'}.")
    elif sel:
        txt = f"Viendo {sum(n in sel for n, _, _ in crudos)} de {_pl(len(crudos), 'partido', 'partidos')}."
    elif en_vivo:
        txt = f"{_pl(len(crudos), 'partido', 'partidos')} en juego en {n_comp}."
    else:
        primero = min(pd.to_datetime(p["fecha"], utc=True) for _, _, p in crudos).tz_convert(ZONA)
        txt = f"{_pl(len(crudos), 'partido', 'partidos')} en {n_comp}, desde las {primero:%H:%M} hora local."
    if en_vivo:
        txt += f" Marcadores de las {pd.Timestamp.now(tz=ZONA):%H:%M:%S}; el análisis es el de antes del partido."
    titulo.markdown(_titulo_menu(f"<b>{fecha}.</b> {txt}"), unsafe_allow_html=True)
    en_racha = _aviso_rachas({n for n, _, _ in crudos})
    if en_racha:
        rachas.markdown(en_racha, unsafe_allow_html=True)
    ss, ir_a = st.session_state, None
    visto, abiertos = ss.get("fut_px_eq_visto"), ss.setdefault("fut_px_abiertos", set())
    if visto and visto[:2] != (dia_txt, eq):   # se dejó ese equipo: se cierra lo que se abrió solo (la lista completa sigue liviana)
        abiertos.difference_update(visto[2])
        ss.pop("fut_px_eq_visto")
    if eq:   # un equipo: solo sus partidos (de cualquier competición), y solo se cargan y simulan esos
        crudos = suyos
        if not crudos:
            st.info(_aviso_no_juega(equipos[eq], en_vivo))
            return
        if "fut_px_eq_visto" not in ss:   # recién elegido: su simulación se abre sola y la página baja hasta ella
            nuevos = {p["id"] for _, _, p in crudos} - abiertos
            abiertos |= nuevos
            ss["fut_px_eq_visto"] = (dia_txt, eq, nuevos)
            ir_a = min(crudos, key=lambda x: x[2]["fecha"])[2]["id"]
    elif sel:   # solo se cargan y simulan las competiciones elegidas: además de ordenar, la pantalla va más rápido
        crudos = [x for x in crudos if x[0] in sel]

    # Datos de cada liga (solo las que tienen partidos): tabla de partidos para la simulación
    claves = _ligas_de(crudos)
    nuevas = fb.espn_sin_probar(claves)   # antes de leer las ligas: la descarga sigue en segundo plano y puede acabar entre medias
    ligas = {c: fb._liga_defecto(c) if c in football_espn.TODAS else None for c in claves}   # las de ESPN no hacen esperar
    listas, bajando = _lo_que_este({c: partial(_preparar, c) for c in claves if c not in football_espn.TODAS}, .6)
    ligas.update(listas)
    lentas = [c for c in nuevas if ligas[c] is None]
    pend = bajando + lentas
    cargadas = tuple(c for c in claves if ligas[c] is not None)
    ids, ids_espn, sin_mapas = ({}, {}, False) if bajando else _mapas(cargadas)
    por_liga, filas = {}, []
    for n, espn, p in crudos:
        por_liga.setdefault((n, espn), []).append(p)
    with _hilos(8) as ex:   # escudos de las ligas de ESPN, todos a la vez (quedan guardados)
        list(ex.map(lambda x: fl._equipos_liga(*x), [(_actuales(ligas[n].t), espn) for n, espn in por_liga
                                                     if n in football_espn.TODAS and ligas.get(n) is not None]))
    for (n, espn), ps in por_liga.items():
        lg = ligas.get(n)
        copa = _tabla_copa(ligas, espn) if lg is None and espn in COPA_LIGAS else None
        espn_ana = espn   # código con el que se piden bajas, jugadores y últimos partidos
        if copa is not None:   # copa nacional: historial combinado de las ligas del país
            t, nombres, de_liga, t_baja = copa
            espn_ana = fl.ESPN_LIGA.get(COPA_LIGAS[espn][0], espn)
            ps = _asignar(ps, nombres, espn_ana)   # escudos con la liga principal del país (y su vecina)
            extra, hechos = [], set()
            for p in ps:
                for lado in ("local", "visita"):
                    fd = p[lado].get("fd")
                    p[lado]["id"] = ids.get((de_liga.get(fd), fd)) if fd else None
                    if not p[lado]["id"]:
                        p[lado]["id"] = ids_espn.get(str(p[lado].get("espn_id")))
                    if not fd:   # equipo de categoría inferior sin datos: historial estimado
                        nombre = p[lado]["nombre"]
                        ref = None if nombre in hechos else _historial_inferior(t_baja, nombre)
                        if ref is not None:
                            extra.append(ref)
                            hechos.add(nombre)
                        if nombre in hechos:
                            p[lado]["fd"], p[lado]["estimado"] = nombre, True
            if extra:
                t = pd.concat([t, *extra], ignore_index=True).sort_values(["Equipo", "Date"]).reset_index(drop=True)
            clave_t = (_VERSION_MODELO, n, len(t), str(t.Date.max()), float(t.GF.sum()))
        elif lg is not None:
            t = lg.t
            ps = _asignar(ps, _actuales(t), espn)
            for p in ps:
                for lado in ("local", "visita"):
                    p[lado]["id"] = (ids.get((n, p[lado]["fd"])) if p[lado].get("fd") else None) or ids_espn.get(str(p[lado].get("espn_id")))
            clave_t = (_VERSION_MODELO, n, len(t), str(t.Date.max()), float(t.GF.sum()))
        else:   # competición sin historial: solo calendario
            t, clave_t = None, None
            for p in ps:
                for lado in ("local", "visita"):
                    e = p[lado]
                    e["fd"], e["id"], e["color"] = None, None, None
                    e["nombre"] = next((x for x in e["nombres"] if x), "?")
                    e["abbr"] = e["abbr"] or e["nombre"][:3].upper()
                    e["id"] = ids_espn.get(str(e.get("espn_id")))   # si el club está en Líneas, «Abrir en Líneas» funciona igual
        for p in ps:
            previas = p if p.get("previa_ok", True) else {}   # en vivo sin las cuotas de antes del partido: solo el modelo
            sim = _sim_cache(t, p["local"]["fd"], p["visita"]["fd"], (clave_t, p["local"]["fd"], p["visita"]["fd"]),
                             previas.get("cuotas"), previas.get("linea_total")) \
                if t is not None and p["local"].get("fd") and p["visita"].get("fd") else None
            filas.append({"liga": n, "espn": espn, "espn_ana": espn_ana, "t": t, "clave_t": clave_t, "p": p, "sim": sim,
                          "cargando": n in pend or any(x in pend for x in COPA_LIGAS.get(espn, [])), "sin_mapas": bool(bajando or sin_mapas),
                          "hora": pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA)})

    faltan_r = []    # equipos cuyos partidos de ESPN (rachas) aún no llegan
    try:
        quien = ("en este partido" if len(filas) == 1 else "en estos partidos") if eq else "en las competiciones elegidas" if sel else \
            "entre los equipos en juego" if en_vivo else "entre los equipos de este día"
        rachas_eq.markdown(_rachas_eq_html(_rachas_equipos(filas, faltan_r), quien, bool(pend or faltan_r)), unsafe_allow_html=True)
    except Exception:  # noqa: BLE001 - es un extra: el menú sale igual sin ella
        log.exception("cartelera: no se pudo dibujar «Rachas de equipos»")

    def al_final():
        """Con la página ya dibujada: guardar las líneas del día (Historial → «📋 Líneas guardadas»; en vivo no) y esperar lo que falta."""
        if not en_vivo and not bajando:
            _guardar_lineas_seguro(dia, filas)
            _exportar_auto(dia)   # copia legible (HTML + CSV) en la carpeta elegida
        grupos = []
        if bajando:
            grupos.append(lambda: any(c in _TAREAS for c in bajando))
        if sin_mapas:
            grupos.append(lambda: "mapas" in _TAREAS)
        if lentas:   # llegan de una en una: se suman de a varias, sin redibujar por cada una
            grupos.append(lambda: len(fb.espn_sin_probar(lentas)) > len(lentas) // 3)
        if faltan_r:   # partidos de ESPN para las rachas: se redibuja cuando llega la mitad de lo que faltaba
            n0 = fr.pendientes()
            grupos.append(lambda: fr.pendientes() > n0 // 2)
        if grupos:
            _esperar_datos(grupos)

    # --- resumen "de un vistazo" y tablas con las líneas del día
    st.markdown(_resumen_html(filas, solo_tarjetas=True), unsafe_allow_html=True)
    _seccion_lineas(filas)   # plegada: se abre con su franja
    _seccion_rachas(filas)

    _seccion_mercados(filas, None if en_vivo or bajando else dia)

    # --- filtros (las competiciones se eligen en el panel del inicio)
    vis = _buscar_y_ordenar(filas)
    picks = st.toggle("🧍 Incluir datos de jugadores en el análisis completo", value=True, key="fut_prox_jug",
                      help="Al abrir un partido, descarga las alineaciones recientes (ESPN) para picks, bajas y emparejamientos. "
                           "La primera vez tarda; luego queda guardado.")
    if not vis:
        st.info("Ningún partido coincide con esos filtros.")
        al_final()
        return

    # --- vista «Contenido»: una fila por partido; el análisis completo se abre dentro de la misma tarjeta
    if ir_a:   # antes de las filas: baja apenas aparece la del partido, sin esperar a que termine su análisis
        movimiento.script(_JS_IR_PARTIDO.replace("__ID__", re.sub(r"\W", "", str(ir_a))))
    for f in vis:
        _fila_partido(f, picks, dia)
    if pend:
        st.caption("⏳ Cargando el historial de " + ", ".join(pend) + ". Su simulación aparece sola en unos segundos.")
    st.caption("Probabilidades de un modelo de goles con los partidos recientes de cada liga, ajustadas con las cuotas cuando ESPN las "
               "publica: no son una garantía. "
               "Las copas nacionales se simulan con el historial de las ligas de ese país. Las copas internacionales (Champions, "
               "Libertadores…), solo con los partidos de ese mismo torneo.")
    al_final()
