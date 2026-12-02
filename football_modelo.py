"""Fútbol · modelo de goles y filtros de contexto para los picks de «Próximos».

Ajustado y comprobado con 8 ligas (Inglaterra 1.ª y 2.ª, España, Alemania, Italia, Francia, Países Bajos y Portugal), temporadas
23/24 a 26/27 de football-data.co.uk: se ajustó con los partidos hasta junio de 2025 y se midió con los de después (que no vio).

Goles (total, hándicap, ganador)
  · Cada equipo: goles a favor, goles del rival en contra, tiros y tiros a puerta a favor y en contra. Los tiros funcionan como un
    «xG» aproximado: corrigen la suerte de cara al gol (conversión y portero), que tiende a volver a lo normal. Lo reciente y la
    misma sede de hoy pesan más; con pocos partidos se suaviza hacia el promedio de la liga.
  · Resultado medido (partidos no vistos): más preciso que el modelo anterior en el total (log-loss 0,622 → 0,605) y en el
    ganador (1,015 → 1,000). Las cuotas de las casas siguen siendo lo más fino (0,598), por eso, cuando ESPN las publica, pesan
    el 85 % (ver football_analisis._PESO_MERCADO).

Contexto de córners y tarjetas (filtros: no cambian el %, descartan el lado del pick que el contexto contradice)
  · Guion probable: en partidos desiguales hay menos tarjetas y más córners (el favorito encierra al rival); en partidos parejos,
    al revés. · Derbis y rivalidades: más tarjetas.
  · Picks que estos filtros descartan acertaban 68-69 % frente al 74-77 % del resto.

Factores probados SIN efecto medible (no mueven nada): zona caliente de la tabla, final de temporada, puntos de diferencia en la
tabla y días de descanso. El árbitro sí influye mucho en las tarjetas, pero ESPN no publica quién pitará, así que no se usa.
No hay datos para xG real, grandes ocasiones, altura de la línea, presión, centros, clima ni VAR: no se inventan.
"""
import math
import re
import unicodedata

import pandas as pd

DECAY, SEDE, PRIOR_N, N_HIST = 0.92, 1.3, 3.0, 20
_MIN_PARTIDOS = 5

# log(goles esperados / media de la liga) = b0 + Σ coef · log(dato del equipo / media de la liga)
_COEF_TIROS = {"b0": -0.085, "g_for": 0.422, "g_ag": 0.231, "tp_for": 0.211, "tp_ag": 0.230, "sh_for": 0.741, "sh_ag": 0.623,
               "home": 0.164}
_COEF_GOLES = {"b0": -0.079, "g_for": 0.828, "g_ag": 0.595, "home": 0.177}   # ligas sin tiros en los datos (las de América)

PAREJO, DESIGUAL = 0.35, 1.0    # diferencia de goles esperada (en valor absoluto) que separa «parejo» y «desigual»

DERBIS = {frozenset(x) for x in (
    # Inglaterra
    ("Arsenal", "Tottenham"), ("Arsenal", "Chelsea"), ("Chelsea", "Tottenham"), ("Liverpool", "Everton"), ("Liverpool", "Man United"),
    ("Man United", "Man City"), ("Newcastle", "Sunderland"), ("Crystal Palace", "Brighton"), ("West Ham", "Tottenham"),
    ("West Ham", "Millwall"), ("Aston Villa", "Birmingham"), ("Wolves", "West Brom"), ("Nott'm Forest", "Derby"),
    ("Nott'm Forest", "Leicester"), ("Leeds", "Man United"), ("Sheffield United", "Sheffield Weds"), ("Ipswich", "Norwich"),
    ("Southampton", "Portsmouth"), ("Cardiff", "Swansea"), ("Bristol City", "Cardiff"), ("Blackburn", "Burnley"),
    ("Middlesbrough", "Sunderland"), ("Coventry", "Leicester"),
    # España
    ("Real Madrid", "Barcelona"), ("Real Madrid", "Ath Madrid"), ("Barcelona", "Espanol"), ("Sevilla", "Betis"),
    ("Ath Bilbao", "Sociedad"), ("Valencia", "Levante"), ("Valencia", "Villarreal"), ("Celta", "La Coruna"), ("Getafe", "Leganes"),
    ("Real Madrid", "Getafe"), ("Ath Madrid", "Getafe"), ("Real Madrid", "Vallecano"), ("Ath Madrid", "Vallecano"),
    ("Barcelona", "Ath Madrid"), ("Osasuna", "Ath Bilbao"), ("Osasuna", "Sociedad"), ("Alaves", "Ath Bilbao"),
    # Italia
    ("Milan", "Inter"), ("Roma", "Lazio"), ("Juventus", "Torino"), ("Juventus", "Inter"), ("Genoa", "Sampdoria"), ("Napoli", "Roma"),
    ("Juventus", "Milan"), ("Fiorentina", "Juventus"), ("Napoli", "Juventus"),
    # Alemania
    ("Dortmund", "Schalke 04"), ("Bayern Munich", "Dortmund"), ("Hamburg", "Werder Bremen"), ("Hamburg", "St Pauli"),
    ("FC Koln", "M'gladbach"), ("FC Koln", "Leverkusen"), ("Union Berlin", "Hertha"), ("Ein Frankfurt", "Mainz"),
    ("Bochum", "Dortmund"), ("Bochum", "Schalke 04"), ("Werder Bremen", "Wolfsburg"),
    # Francia
    ("Paris SG", "Marseille"), ("Lyon", "St Etienne"), ("Nice", "Monaco"), ("Lens", "Lille"), ("Marseille", "Lyon"),
    ("Nantes", "Rennes"), ("Paris SG", "Paris FC"), ("Marseille", "Nice"),
    # Países Bajos
    ("Ajax", "Feyenoord"), ("Ajax", "PSV Eindhoven"), ("Feyenoord", "PSV Eindhoven"), ("Feyenoord", "Sparta Rotterdam"),
    ("Groningen", "Heerenveen"), ("Twente", "Heracles"), ("Ajax", "AZ Alkmaar"), ("Utrecht", "Ajax"),
    # Portugal
    ("Benfica", "Sp Lisbon"), ("Benfica", "Porto"), ("Porto", "Sp Lisbon"), ("Sp Braga", "Guimaraes"), ("Porto", "Boavista"),
    # Escocia y Turquía
    ("Celtic", "Rangers"), ("Hearts", "Hibernian"), ("Galatasaray", "Fenerbahce"), ("Galatasaray", "Besiktas"), ("Fenerbahce", "Besiktas"),
    # Ligas armadas con ESPN (nombres de ESPN; se comparan sin tildes, guiones ni mayúsculas)
    ("Colo Colo", "Universidad de Chile"), ("Colo Colo", "Universidad Catolica"), ("Universidad de Chile", "Universidad Catolica"),
    ("Maccabi Tel Aviv", "Hapoel Tel Aviv"), ("Maccabi Haifa", "Hapoel Haifa"), ("Maccabi Tel Aviv", "Maccabi Haifa"),
    ("Beitar Jerusalem", "Hapoel Jerusalem"), ("Maccabi Tel Aviv", "Beitar Jerusalem"), ("Maccabi Haifa", "Beitar Jerusalem"),
    ("Hapoel Beer Sheva", "Maccabi Tel Aviv"), ("Hapoel Beer Sheva", "Maccabi Haifa"),
    ("Atletico Nacional", "Independiente Medellin"), ("Millonarios", "Independiente Santa Fe"), ("Millonarios", "Santa Fe"),
    ("America de Cali", "Deportivo Cali"), ("Atletico Nacional", "Millonarios"),
    ("Alianza Lima", "Universitario"), ("Penarol", "Nacional"), ("Olimpia", "Cerro Porteno"), ("Barcelona SC", "Emelec"),
    ("Al Hilal", "Al Nassr"), ("Al Ittihad", "Al Ahli"), ("Al Hilal", "Al Ittihad"),
    ("Boca Juniors", "River Plate"), ("Racing Club", "Independiente"), ("Rosario Central", "Newells Old Boys"),
    ("America", "Guadalajara"), ("Club America", "Guadalajara"), ("Monterrey", "Tigres UANL"), ("Club America", "Cruz Azul"),
)}


def _clave_derbi(nombre):
    t = unicodedata.normalize("NFD", str(nombre or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


_DERBIS_N = {frozenset(_clave_derbi(x) for x in par) for par in DERBIS}


def es_derbi(a, b):
    """¿Es un derbi o una rivalidad directa? (nombres de football-data.co.uk)."""
    return bool(a and b) and (frozenset((a, b)) in DERBIS or frozenset((_clave_derbi(a), _clave_derbi(b))) in _DERBIS_N)


# ---------------------------------------------------------------------------
# Modelo de goles
# ---------------------------------------------------------------------------
def _num(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


def media(filas, col, casa_hoy, prior, n_prior=PRIOR_N):
    """Media de `col` en el historial (lo reciente y la misma sede de hoy pesan más), suavizada hacia `prior`."""
    n, sw, sk = len(filas), 0.0, 0.0
    for i, r in enumerate(filas):
        v = _num(r.get(col))
        if v is None:
            continue
        w = DECAY ** (n - 1 - i) * (SEDE if (r.get("Condicion") == "Local") == casa_hoy else 1.0)
        sw += w
        sk += w * v
    return (sk + n_prior * prior) / (sw + n_prior)


def _lr(x, ref):
    return math.log(max(x, 1e-6) / max(ref, 1e-6))


def promedios_liga(t):
    """Medias por equipo y partido del último año de la tabla (goles del partido, tiros y tiros a puerta). None si hay pocos datos."""
    d = t.dropna(subset=["GF", "GC"])
    if len(d) < 60:
        return None
    d = d[d.Date >= d.Date.max() - pd.Timedelta(days=365)]
    out = {"Goles": 2 * float(d.GF.mean())}
    for c in ("Tiros", "TP"):
        v = d[c].dropna() if c in d else []
        out[c] = float(v.mean()) if len(v) >= 60 else None
    return out


def _con_dato(filas, col):
    return sum(_num(r.get(col)) is not None for r in filas)


def goles_esperados(t, nom_l, nom_v, liga=None):
    """(goles esperados local, visita, ¿usó tiros?) con los últimos 20 partidos de cada uno. None si falta historial."""
    liga = liga or promedios_liga(t)
    if not liga or not nom_l or not nom_v:
        return None
    hs = []
    for nombre in (nom_l, nom_v):
        d = t[t.Equipo == nombre].dropna(subset=["GF", "GC"]).sort_values("Date").tail(N_HIST)
        if len(d) < _MIN_PARTIDOS:
            return None
        hs.append(d.to_dict("records"))
    h_l, h_v = hs
    g = liga["Goles"] / 2
    tiros = bool(liga.get("Tiros") and liga.get("TP")) and all(_con_dato(h, c) >= _MIN_PARTIDOS for h in hs for c in ("Tiros", "TP"))
    lam = []
    for hs_, ho, casa in ((h_l, h_v, True), (h_v, h_l, False)):
        x = {"g_for": _lr(media(hs_, "GF", casa, g), g), "g_ag": _lr(media(ho, "GC", not casa, g), g), "home": 1.0 if casa else 0.0}
        if tiros:
            x.update(tp_for=_lr(media(hs_, "TP", casa, liga["TP"]), liga["TP"]),
                     tp_ag=_lr(media(ho, "TPRival", not casa, liga["TP"]), liga["TP"]),
                     sh_for=_lr(media(hs_, "Tiros", casa, liga["Tiros"]), liga["Tiros"]),
                     sh_ag=_lr(media(ho, "TirosRival", not casa, liga["Tiros"]), liga["Tiros"]))
        coef = _COEF_TIROS if tiros else _COEF_GOLES
        lam.append(g * math.exp(coef["b0"] + sum(coef[k] * x[k] for k in coef if k != "b0")))
    return lam[0], lam[1], tiros


# ---------------------------------------------------------------------------
# Contexto de córners y tarjetas
# ---------------------------------------------------------------------------
def guion(margen):
    """'parejo' · 'desigual' · None (intermedio o sin dato), según la diferencia de goles esperada."""
    if margen is None:
        return None
    a = abs(margen)
    return "parejo" if a < PAREJO else "desigual" if a > DESIGUAL else None


def veto(clave, mas, margen, derbi):
    """Motivo por el que el contexto contradice ese lado del pick (texto) o None si no hay nada en contra."""
    g = guion(margen)
    if clave == "tarjetas":
        if not mas and derbi:
            return "es un derbi: suele haber más tarjetas"
        if not mas and g == "parejo":
            return "partido parejo: suele haber más tarjetas"
        if mas and g == "desigual":
            return "partido desigual: suele haber menos tarjetas"
    elif clave == "corners":
        if not mas and g == "desigual":
            return "partido desigual: el favorito suele forzar más córners"
        if mas and g == "parejo":
            return "partido parejo: suele haber menos córners"
    return None
