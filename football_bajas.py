"""Bajas de un partido (lesionados, sancionados y dudas) según FotMob: ESPN no las publica en casi ninguna competición.

Dos páginas públicas: la de la competición (para encontrar el partido, se recuerda 6 horas) y la del partido (su lista de ausentes, 30
minutos). Solo se piden al abrir un análisis. Si FotMob no responde o no tiene el partido, se sigue con lo que diga ESPN.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import time
import unicodedata

import pandas as pd
import streamlit as st

from common import get_bytes, get_json

log = logging.getLogger(__name__)
_WEB = "https://www.fotmob.com"

# código de la competición en ESPN -> su número en FotMob
LIGAS = {c: int(i) for c, i in (x.split(":") for x in (
    "eng.1:47 eng.2:48 eng.3:108 eng.4:109 eng.5:117 eng.fa:132 eng.league_cup:133 eng.trophy:142 esp.1:87 esp.2:140 "
    "esp.copa_del_rey:138 esp.super_cup:139 ger.1:54 ger.2:146 ger.3:208 ger.dfb_pokal:209 ita.1:55 ita.2:86 ita.coppa_italia:141 "
    "ita.super_cup:222 fra.1:53 fra.2:110 fra.coupe_de_france:134 fra.super_cup:207 ned.1:57 ned.2:111 ned.cup:235 por.1:61 "
    "por.taca.portugal:186 sco.1:64 sco.2:123 sco.tennents:137 sco.cis:180 sco.challenge:179 bel.1:40 tur.1:71 gre.1:135 arg.1:112 "
    "arg.copa:9305 bra.1:268 bra.2:8814 bra.copa_do_brazil:9067 usa.1:130 usa.usl.1:8972 usa.open:9441 mex.1:230 mex.2:8976 "
    "aut.1:38 den.1:46 sui.1:69 nor.1:59 swe.1:67 rou.1:189 rus.1:63 jpn.1:223 chn.1:120 irl.1:126 fin.1:51 col.1:274 col.copa:9490 "
    "chi.1:273 chi.2:9126 chi.copa_chi:9091 ecu.1:246 uru.1:161 uru.2:9122 par.1:199 ven.1:339 ksa.1:536 "
    "ksa.kings.cup:9942 isr.1:127 cze.1:122 pol.1:196 hun.1:212 cro.1:252 srb.1:182 ukr.1:441 cyp.1:136 aus.1:113 kor.1:9080 "
    "qat.1:535 uae.1:538 egy.1:519 mar.1:530 rsa.1:537 slv.1:335 concacaf.champions:297 "
    "concacaf.leagues.cup:10043 concacaf.central.american.cup:9682 conmebol.libertadores:45 conmebol.sudamericana:299 "
    "conmebol.recopa:491 uefa.champions:42 uefa.europa:73 uefa.europa.conf:10216 uefa.champions_qual:10611 uefa.europa_qual:10613 "
    "uefa.europa.conf_qual:10615 uefa.super_cup:74 afc.champions:525 afc.cup:9469 caf.champions:526 fifa.cwc:78 "
    "fifa.intercontinental_cup:10703 fifa.world:77").split())}

_FALLO: dict = {}          # página -> cuándo falló: no se insiste en 10 minutos (cada intento haría esperar al abrir el análisis)
_LETRAS = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ð": "d", "ı": "i", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th", "ə": "e"})
_SOBRAN = {"fc", "cf", "sc", "ac", "afc", "cd", "ca", "club", "de", "the", "sk", "fk", "nk", "if", "bk", "as", "ud", "sv", "ss"}


def _norm(x):
    t = unicodedata.normalize("NFKD", str(x or "").lower().translate(_LETRAS))
    t = "".join(c for c in t if not unicodedata.combining(c)).replace("'", "").replace("’", "")
    return " ".join(re.findall(r"[a-z0-9]+", t))


def _parecido(a, b):
    """0 a 1: cuánto se parecen dos nombres de equipo."""
    ta, tb = ([w for w in _norm(x).split() if w not in _SOBRAN] for x in (a, b))
    if not ta or not tb:
        return 0.0
    if set(ta) <= set(tb) or set(tb) <= set(ta):
        return 1.0 if set(ta) == set(tb) else 0.9
    return difflib.SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()


def _pagina(ruta):
    """Los datos que trae dentro una página de FotMob. Lanza error si no se puede leer."""
    if time.time() - _FALLO.get(ruta, 0) < 600:
        raise RuntimeError("FotMob no respondió hace poco")
    try:
        estado, cuerpo = get_bytes(_WEB + ruta, timeout=12)
        m = re.search(r'__NEXT_DATA__"[^>]*>(.*?)</script>', cuerpo.decode("utf-8", "replace"), re.S) if estado == 200 else None
        return json.loads(m[1])["props"]["pageProps"]
    except Exception:
        _FALLO[ruta] = time.time()
        raise


@st.cache_data(ttl=6 * 3600, show_spinner=False, max_entries=60)
def _partidos(liga):
    """[(fecha, local, visita, número, página)] de los partidos por jugar de la competición."""
    todos = (_pagina(f"/leagues/{liga}").get("fixtures") or {}).get("allMatches") or []
    return [(str(x["status"]["utcTime"]), x["home"]["name"], x["away"]["name"], str(x["id"]), x["pageUrl"].split("#")[0])
            for x in todos if not x["status"].get("finished") and x["status"].get("utcTime")]


@st.cache_data(ttl=1800, show_spinner=False, max_entries=120)
def _ausentes(ruta, numero):
    """{"local": [...], "visita": [...]} con los ausentes de un partido, su árbitro y los números de los equipos, o None si la página es de otro cruce de esos equipos."""
    d = _pagina(ruta)
    if str((d.get("general") or {}).get("matchId")) != numero:
        return None
    once = (d.get("content") or {}).get("lineup") or {}
    otros = {"arbitro": _arbitro(((d.get("content") or {}).get("matchFacts") or {}).get("infoBox") or {}),
             "equipos": tuple((d["general"].get(k) or {}).get("id") for k in ("homeTeam", "awayTeam"))}
    if not once.get("homeTeam") or not once.get("awayTeam"):
        return otros
    return otros | {lado: [{**_ausente(x), "fm": (once[k].get("id"), x.get("id"))} for x in once[k].get("unavailable") or []]
            for lado, k in (("local", "homeTeam"), ("visita", "awayTeam"))}


def _arbitro(caja):
    """El árbitro del partido y sus medias en la competición que más dirige; None si aún no se sabe quién es."""
    r, torneo = caja.get("Referee") or {}, caja.get("Tournament") or {}
    if not str(r.get("text") or "").strip():
        return None
    st_ = {s.get("type"): s for s in r.get("stats") or []}

    def total(k):
        return int((st_.get(k) or {}).get("value") or 0)

    def media(k):
        s = st_.get(k) or {}
        return s.get("value"), s.get("average")
    # «unknown» son sus expulsiones por doble amarilla (FotMob las da sin nombre, entre las rojas y los penales)
    return {"id": r.get("id"), "nombre": str(r["text"]).strip(), "pais": str(r.get("country") or ""), "bandera": str(r.get("imgUrl") or ""),
            "liga": str(r.get("leagueName") or ""), "otra_liga": r.get("leagueId") not in (torneo.get("parentLeagueId"), torneo.get("id")), "pj": total("matches"), "amarillas": media("yellowCards"), "faltas": media("fouls"),
            "rojas": total("redCards") + total("unknown"), "penales": total("penalties")}


_PUESTO = {"keeper": "Portero", "defender": "Defensa", "midfielder": "Mediocampista", "attacker": "Delantero"}


@st.cache_data(ttl=24 * 3600, show_spinner=False, max_entries=120)
def _puestos(equipo):
    """{número del jugador: posición} del plantel de un equipo en FotMob."""
    out = {}

    def ver(o):
        if isinstance(o, list):
            for x in o:
                ver(x)
        elif isinstance(o, dict):
            puesto = _PUESTO.get(str((o["role"] or {}).get("key")).split("_")[0]) if isinstance(o.get("role"), dict) else None
            if puesto and o.get("id"):
                out[o["id"]] = puesto
            for x in o.values():
                ver(x)
    ver(((_pagina(f"/teams/{equipo}/squad").get("fallback") or {}).get(f"team-{equipo}") or {}).get("squad"))
    return out


def con_posicion(bajas, puestos):
    """Las mismas bajas con la «Posición» de cada jugador: la de `puestos` ({jid: posición}, de ESPN) y, si ahí no está, la de FotMob."""
    out = []
    for b in bajas or []:
        pos = puestos.get(str(b["jid"])) or ""
        if not pos and b.get("fm"):
            try:
                pos = _puestos(b["fm"][0]).get(b["fm"][1], "")
            except Exception:  # noqa: BLE001 - sin el dato, la baja sale sin posición
                pass
        out.append({**b, "Posición": pos})
    return bajas and out


_MES = {m: e for m, e in zip("january february march april may june july august september october november december".split(),
                             "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split())}
_CUANDO = {"early": "a principios", "mid": "a mediados", "late": "a fines"}


def _vuelve(txt):
    """«Early January 2027» -> «vuelve a principios de enero de 2027»."""
    t = str(txt or "").strip()
    b = t.lower()
    m = re.fullmatch(r"(early|mid|late)[ -]([a-z]+) (\d{4})", b)
    if m and m[2] in _MES:
        return f"vuelve {_CUANDO[m[1]]} de {_MES[m[2]]} de {m[3]}"
    if "training" in b:
        return "ya entrena, en duda"
    if "doubt" in b:
        return "en duda"
    if "few days" in b:
        return "vuelve en unos días, en duda"
    if "few weeks" in b:
        return "vuelve en unas semanas"
    if "season" in b:
        return "no vuelve esta temporada"
    return "sin fecha de vuelta" if not b or "unknown" in b else t


def _ausente(x):
    """Un ausente con la forma de las bajas de ESPN (football_proximos._plantilla); el jid se completa en `juntar`."""
    u = x.get("unavailability") or {}
    tipo, vuelta = str(u.get("type") or "").lower(), str(u.get("expectedReturn") or "")
    duda = any(k in vuelta.lower() for k in ("training", "doubt", "few days"))
    if "susp" in tipo or "card" in tipo:
        estado, por = "Suspended", "Sancionado"
    elif "international" in tipo:
        estado, por = "Out", "Con su selección"
    else:
        estado, por = ("Questionable" if duda else "Out"), f"{'Lesión' if 'injur' in tipo else 'Ausente'} · {_vuelve(vuelta)}"
    return {"jid": f"fm-{x.get('id')}", "Jugador": str(x.get("name") or "?"), "Estado": estado, "Lesión": por}


def del_partido(p, comp):
    """{"local": [...], "visita": [...], "arbitro": …, "equipos": …} con las bajas (y el árbitro) que informa FotMob para el partido `p` de la competición `comp` (código de ESPN), o
    None si no se sabe (competición sin datos, partido no encontrado o FotMob sin responder)."""
    liga = LIGAS.get(comp)
    if not liga:
        return None
    try:
        hora, mejores = pd.to_datetime(p["fecha"], utc=True), []
        L, V = ([e.get("nombre"), *(e.get("nombres") or [])[:2]] for e in (p["local"], p["visita"]))
        for fecha, a, b, numero, ruta in _partidos(liga):
            lejos = abs(pd.to_datetime(fecha, utc=True) - hora)
            if lejos > pd.Timedelta(hours=14):
                continue
            x, y = max(_parecido(n, a) for n in L), max(_parecido(n, b) for n in V)
            if max(x, y) >= 0.75 and (min(x, y) >= 0.5 or lejos <= pd.Timedelta(hours=1)):
                mejores.append((x + y, numero, ruta))
        mejores.sort(reverse=True)
        if not mejores or (len(mejores) > 1 and mejores[0][0] - mejores[1][0] < 0.1):
            return None
        return _ausentes(mejores[0][2], mejores[0][1])
    except Exception:  # noqa: BLE001 - es un extra: sin FotMob quedan las de ESPN
        log.info("bajas: FotMob no entregó las de %s", p.get("id"), exc_info=True)
        return None


def _quien(nombre, plantel):
    """El jid de ese jugador en `plantel` ({jid: nombre}); None si no está o no está claro cuál es."""
    n = _norm(nombre)
    pal = n.split()
    if not pal:
        return None
    nombres = {j: _norm(x).split() for j, x in plantel.items()}
    for regla in (lambda w: " ".join(w) == n,
                  lambda w: set(pal) <= set(w) or (len(w) > 1 and set(w) <= set(pal)),
                  lambda w: len(w) > 1 and len(pal) > 1 and w[-1] == pal[-1] and w[0][:1] == pal[0][:1]):
        hay = [j for j, w in nombres.items() if w and regla(w)]
        if len(hay) == 1:
            return hay[0]
        if hay:
            return None
    return None


def juntar(espn, fotmob, plantel):
    """Las bajas de un equipo: las de FotMob (con el jid que ESPN le da a cada jugador) y las de ESPN que FotMob no trae. None si ninguna
    de las dos fuentes respondió."""
    if fotmob is None:
        return espn
    out = []
    for b in fotmob:
        out.append({**b, "jid": _quien(b["Jugador"], plantel) or b["jid"]})
    ya, nombres = {b["jid"] for b in out}, {_norm(b["Jugador"]) for b in out}
    return out + [b for b in espn or [] if b["jid"] not in ya and _norm(b["Jugador"]) not in nombres]


# ---------------------------------------------------------------------------
# Bajas de UN EQUIPO, sin partido de por medio (tarjeta de «Líneas»). 14 dic 2026: Líneas solo miraba ESPN, que casi nunca publica
# las bajas de fútbol («ESPN no reporta lesionados» con Saka y Zubimendi lesionados).
# ---------------------------------------------------------------------------
_FPL = "https://fantasy.premierleague.com/api/bootstrap-static/"
# nombres cortos del Fantasy -> el nombre completo (así se encuentran igual que en ESPN o football-data)
_FPL_NOMBRE = {"man utd": "Manchester United", "man city": "Manchester City", "spurs": "Tottenham Hotspur",
               "nottm forest": "Nottingham Forest", "wolves": "Wolverhampton Wanderers"}
_PARTE = {"thigh": "muslo", "hamstring": "isquiotibiales", "knee": "rodilla", "ankle": "tobillo", "calf": "gemelo", "groin": "ingle",
          "foot": "pie", "hip": "cadera", "back": "espalda", "shoulder": "hombro", "muscle": "muscular", "achilles": "tendón de Aquiles",
          "adductor": "aductor", "toe": "dedo del pie", "head": "cabeza", "concussion": "conmoción", "illness": "enfermedad",
          "knock": "golpe", "hand": "mano", "wrist": "muñeca", "rib": "costilla", "quad": "cuádriceps", "quadriceps": "cuádriceps",
          "neck": "cuello", "leg": "pierna", "arm": "brazo", "face": "cara", "eye": "ojo", "shin": "tibia", "heel": "talón",
          "abdominal": "abdominal", "cruciate": "ligamento cruzado", "ligament": "ligamento", "meniscus": "menisco", "fracture": "fractura",
          "broken": "fractura", "pelvis": "pelvis", "elbow": "codo", "chest": "pecho"}
_MES_CORTO = dict(zip("jan feb mar apr may jun jul aug sep oct nov dec".split(), "ene feb mar abr may jun jul ago sep oct nov dic".split()))
_ESTADO_CORTO = {"out": "baja", "suspended": "sancionado", "suspension": "sancionado", "questionable": "duda", "doubtful": "duda",
                 "day-to-day": "duda", "probable": "duda"}


@st.cache_data(ttl=600, show_spinner=False, max_entries=2)
def _fpl():
    """Equipos y jugadores del Fantasy oficial de la Premier League, con el estado y la noticia de cada jugador (lo actualizan al
    momento: lesión, duda con el % de que juegue, sanción). Lanza error si no responde (así no se guarda vacío)."""
    js = get_json(_FPL, timeout=12)
    campos = ("team", "web_name", "first_name", "second_name", "known_name", "status", "news", "chance_of_playing_next_round", "id")
    return {"equipos": {t["id"]: t["name"] for t in js["teams"]}, "jugadores": [{k: p.get(k) for k in campos} for p in js["elements"]]}


def _equipo_fpl(nombres, equipos):
    """El número del equipo en el Fantasy que corresponde a `nombres` (el nombre y sus alias); None si no hay uno claro."""
    puntos = sorted(((max(_parecido(n, x) for n in nombres if n for x in (nombre, _FPL_NOMBRE.get(_norm(nombre), nombre))), i)
                     for i, nombre in equipos.items()), reverse=True)
    if not puntos or puntos[0][0] < 0.85 or (len(puntos) > 1 and puntos[1][0] >= puntos[0][0]):
        return None
    return puntos[0][1]


def _fecha_fpl(texto):
    """«… Expected back 27 Dec» / «Suspended until 20 Dec» -> «27 dic» (o "" si no trae fecha)."""
    m = re.search(r"(?:expected back|until|back)\s+(\d{1,2})\s+([a-z]{3})", str(texto or "").lower())
    return f"{int(m[1])} {_MES_CORTO.get(m[2], m[2])}" if m else ""


def _parte_fpl(texto):
    """«Hamstring injury - 75% chance of playing» -> «isquiotibiales» (la parte del cuerpo, si se reconoce)."""
    t = str(texto or "").lower()
    return next((es for en, es in _PARTE.items() if re.search(rf"\b{en}\b", t)), "")


def _bajas_fpl(nombres):
    """Bajas del equipo según el Fantasy de la Premier: lesionados (baja), dudas (con el % de que juegue) y sancionados. Los que se
    fueron del club o están cedidos («u», «n») no cuentan. None si el equipo no está en el Fantasy."""
    d = _fpl()
    eq = _equipo_fpl(nombres, d["equipos"])
    if eq is None:
        return None
    out = []
    for p in d["jugadores"]:
        estado, noticia = p.get("status"), str(p.get("news") or "").strip()
        if p.get("team") != eq or estado not in ("i", "d", "s"):
            continue
        completo = f"{p.get('first_name') or ''} {p.get('second_name') or ''}".strip()
        nombre = p.get("known_name") or (completo if 0 < len(completo) <= 24 else p.get("web_name")) or "?"
        fecha, parte = _fecha_fpl(noticia), _parte_fpl(noticia)
        if estado == "s":
            est, etq, por = "Suspended", "sancionado" + (f" hasta el {fecha}" if fecha else ""), "Sancionado"
        elif estado == "i":
            est, etq, por = "Out", "baja" + (f", vuelve el {fecha}" if fecha else ""), "Lesión" + (f" ({parte})" if parte else "")
        else:
            pct = p.get("chance_of_playing_next_round")
            est, etq, por = "Questionable", "duda" + (f", {pct} % de jugar" if pct is not None else ""), \
                "En duda" + (f" ({parte})" if parte else "")
        out.append({"jid": f"fpl-{p.get('id')}", "Jugador": nombre, "Estado": est, "Etiqueta": etq,
                    "Lesión": por + (f" · {noticia}" if noticia else "") + " · Fantasy Premier League"})
    return out


@st.cache_data(ttl=1800, show_spinner=False, max_entries=200)
def _ausentes_equipo(equipo):
    """Ausentes de un equipo según su página de FotMob: los de su última alineación (lesionados y sancionados) y los lesionados de su
    plantel. Una sanción ya cumplida no cuenta. Lanza error si FotMob no responde."""
    t = ((_pagina(f"/teams/{equipo}/overview").get("fallback") or {}).get(f"team-{equipo}") or {}).get("overview") or {}
    out, vistos, ahora = [], set(), pd.Timestamp.now(tz="UTC")
    for x in (t.get("lastLineupStats") or {}).get("unavailable") or []:
        fin = pd.to_datetime((x.get("unavailability") or {}).get("expectedReturnDate"), utc=True, errors="coerce")
        if not pd.isna(fin) and fin < ahora:
            continue
        out.append(_ausente(x))
        vistos.add(x.get("id"))
    for grupo in t.get("squad") or []:
        for m in grupo.get("members") or []:
            if m.get("injured") and m.get("id") not in vistos:
                vistos.add(m.get("id"))
                out.append(_ausente({"id": m.get("id"), "name": m.get("name"),
                                     "unavailability": {"type": "injury", "expectedReturn": (m.get("injury") or {}).get("expectedReturn")}}))
    return out


def _con_etiqueta(b):
    """La baja con `Etiqueta`, lo que se lee en la tarjeta junto al nombre («baja, vuelve a fines de diciembre», «duda», «sancionado»)."""
    if b.get("Etiqueta"):
        return b
    est = _ESTADO_CORTO.get(str(b.get("Estado") or "").lower(), str(b.get("Estado") or "").lower() or "baja")
    por = str(b.get("Lesión") or "")
    vuelta = re.sub(r"\s+de \d{4}$", "", por.split(" · ", 1)[1]) if " · " in por else ""
    if por.startswith("Con su selección"):
        est = "con su selección"
    return {**b, "Etiqueta": est + (f", {vuelta}" if vuelta.startswith("vuelve") else "")}


def _mismo(a, b):
    """¿Es el mismo jugador? («Saka» y «Bukayo Saka», «Martín Zubimendi» y «Zubimendi»)."""
    ta, tb = set(_norm(a).split()), set(_norm(b).split())
    return bool(ta and tb) and (ta <= tb or tb <= ta or difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio() >= 0.9)


def del_equipo(nombres, liga_espn, fm_id=None, espn=None):
    """Bajas (lesionados, dudas y sancionados) de un equipo para la tarjeta de «Líneas», de las fuentes más al día que respondan:
    · en la Premier League, el Fantasy oficial: lo actualizan al momento y dice el % de que juegue cada duda;
    · en todas las ligas que tiene FotMob (`fm_id`, el número del equipo ahí), su página: lesionados y sancionados;
    · lo que publica ESPN (`espn`: su lista ya leída, o None si no respondió).
    Un jugador va una sola vez (manda la primera fuente). Devuelve (lista, fuentes que respondieron); lista None si ninguna respondió."""
    out, fuentes = [], []

    def sumar(bajas, fuente):
        fuentes.append(fuente)
        for b in bajas:
            if not any(_mismo(b["Jugador"], x["Jugador"]) for x in out):
                out.append(_con_etiqueta(b))
    if liga_espn == "eng.1":
        try:
            fpl = _bajas_fpl([n for n in nombres if n])
            if fpl is not None:
                sumar(fpl, "Fantasy Premier League")
        except Exception:  # noqa: BLE001 - sin el Fantasy quedan FotMob y ESPN
            log.info("bajas: el Fantasy de la Premier no respondió", exc_info=True)
    if fm_id:
        try:
            sumar(_ausentes_equipo(int(fm_id)), "FotMob")
        except Exception:  # noqa: BLE001
            log.info("bajas: FotMob no entregó las del equipo %s", fm_id, exc_info=True)
    if espn is not None:
        sumar(espn, "ESPN")
    return (out if fuentes else None), tuple(fuentes)
