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

  · El total se acerca a lo normal de la liga (ver goles_esperados). Medido en 10.200 partidos sin cuotas: «Menos de 3.5» prometía el 82 % y
    acertaba el 79 %; ahora las líneas de goles aciertan lo que prometen.

Conteos (tarjetas, córners, tiros, tiros a puerta, faltas y atajadas del partido)
  · Cada total se calcula con la media de la liga, lo que suele haber en los partidos de los dos equipos, si el partido es parejo o
    desigual, los goles que se esperan, si es un derbi, cuánto va de temporada y el árbitro (solo donde se publica antes: Inglaterra y
    Escocia). Ajustado con 16 ligas hasta junio de 2025 y medido en 7.100 partidos posteriores: más preciso que contar cuántas veces
    se dio la línea en el historial, que es lo que se hacía antes, en los seis conteos.

Qué aportó cada factor en tarjetas (de más a menos): parejo o desigual, derbi, árbitro, faltas de los equipos, momento de la temporada.
Probados SIN efecto (no mueven nada): lluvia, viento, zona caliente de la tabla, días de descanso, rojas y cruces anteriores; en
córners, centros, tiros bloqueados y posesión; y en goles y hándicap, nada mejora lo que ya dicen las cuotas.
No hay datos para xG real, grandes ocasiones, altura de la línea, presión ni VAR: no se inventan.
"""
import math
import re
import unicodedata

import numpy as np
import pandas as pd

DECAY, SEDE, PRIOR_N, N_HIST = 0.92, 1.3, 3.0, 20
_MIN_PARTIDOS = 5
_GOLES_TIPICO = 2.9          # goles de un partido cualquiera, para goles_esperados()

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


def goles_esperados(t, nom_l, nom_v):
    """(goles esperados local, visita, ¿usó tiros?) con los últimos 20 partidos de cada uno. None si falta historial.

    El total de los equipos por sí solo exagera (tras una racha de goleadas se marca menos de lo que dice, y al revés): solo cuenta la mitad. El
    resto es lo normal en su liga (40 %) y en cualquiera (10 %). La diferencia entre los dos equipos no exagera y no se toca."""
    liga = promedios_liga(t)
    if not liga or not nom_l or not nom_v:
        return None
    h_l, h_v = hs = [t[t.Equipo == n].dropna(subset=["GF", "GC"]).sort_values("Date").tail(N_HIST).to_dict("records") for n in (nom_l, nom_v)]
    if min(map(len, hs)) < _MIN_PARTIDOS:
        return None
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
    ajuste = (0.4 * liga["Goles"] + 0.1 * _GOLES_TIPICO - 0.5 * sum(lam)) / 2
    return max(lam[0] + ajuste, 0.15), max(lam[1] + ajuste, 0.15), tiros


# ---------------------------------------------------------------------------
# Conteos del partido: tarjetas, córners, tiros, tiros a puerta, faltas y atajadas
# ---------------------------------------------------------------------------
_CT_DECAY, _CT_PRIOR = 0.94, 4.0
_LIGA_TIPICA = {"Tarjetas": 2.2, "Corners": 4.9, "Faltas": 12.4, "Tiros": 12.5, "TP": 4.4}     # por equipo y partido

# log(total esperado) = b0 + liga · log(media de la liga) + Σ historial · log(lo que hay en sus partidos / media de la liga) + contexto
# `disp`: cuánto más varía el total que en un reparto de Poisson
# Tarjetas = amarillas + rojas, todas las que muestra el árbitro (una doble amarilla son 3). El modelo se ajustó con las amarillas: con las
# rojas el total sube un 5 % y varía más (temporada 25/26 de las 5 grandes ligas), de ahí b0 (+0.006) y disp (0.0082 → 0.03).
_CONTEO = {
    "tarjetas": {"col": "Tarjetas", "b0": 0.9213, "liga": 0.8791, "hist": {"Tarjetas": 0.7207, "Faltas": 0.6650}, "amm": -0.0948,
                 "derbi": 0.1442, "avance": -0.1547, "arbitro": 0.5102, "disp": 0.03},
    "corners": {"col": "Corners", "b0": 1.1788, "liga": 0.6062, "hist": {"Corners": 0.5004, "Tiros": 0.2639}, "tm": 0.1328, "amm": 0.0115,
                "disp": 0.0146},
    "tiros": {"col": "Tiros", "b0": 1.1976, "liga": 0.7382, "hist": {"Tiros": 1.1944}, "tm": 0.1464, "amm": 0.0157, "disp": 0.0104},
    "tp": {"col": "TP", "b0": 1.1155, "liga": 0.3394, "hist": {"TP": 0.1610, "Tiros": 0.6604}, "tm": 0.5383, "amm": 0.0085, "disp": 0.0102},
    "faltas": {"col": "Faltas", "b0": 0.8480, "liga": 0.9587, "hist": {"Faltas": 1.5349}, "amm": -0.0559, "derbi": 0.0650,
               "avance": -0.0410, "disp": 0.0052},
    "atajadas": {"col": "TP", "b0": 0.7319, "liga": 0.4976, "hist": {"TP": 0.2262, "Tiros": 0.8237}, "tm": 0.3142, "amm": 0.0081,
                 "disp": 0.0281},
}


def dato(r, col):
    """Un número de una fila de partido (None si falta). «Tarjetas» (amarillas + rojas) se arma si la fila no la trae."""
    v = _num(r.get(col))
    if v is None and col.startswith("Tarjetas"):
        am = _num(r.get(col.replace("Tarjetas", "Amarillas")))
        v = None if am is None else am + (_num(r.get(col.replace("Tarjetas", "Rojas"))) or 0.0)
    return v


def con_tarjetas(t):
    """La tabla con las columnas Tarjetas y TarjetasRival (amarillas + rojas; sin el dato de rojas, las amarillas)."""
    if "Amarillas" not in t or "Tarjetas" in t:
        return t
    t = t.copy()
    for s in ("", "Rival"):
        t["Tarjetas" + s] = t["Amarillas" + s] + (t["Rojas" + s].fillna(0) if "Rojas" + s in t else 0)
    return t


def promedios_conteo(t):
    """Medias actuales de la liga por equipo y partido (lo reciente pesa más) y {árbitro: cuánto se aparta en tarjetas}."""
    d = con_tarjetas(t[t.Condicion == "Local"].sort_values("Date", kind="stable"))
    out = {"arbitros": {}}
    for c in _LIGA_TIPICA:
        v = ((d[c] + d[c + "Rival"]) / 2).dropna().to_numpy(float)[-400:] if c in d and c + "Rival" in d else []
        if len(v) >= 40:
            out[c] = float(np.average(v, weights=0.99 ** np.arange(len(v))[::-1]))
    if "Arbitro" in d and d["Arbitro"].notna().any():
        x = pd.DataFrame({"a": d["Arbitro"], "y": d["Tarjetas"] + d["TarjetasRival"], "s": d["Temporada"]}).dropna()
        x["e"] = x.groupby("s").y.transform("mean")                      # lo que se esperaba: la media de su temporada
        for a, g in x.groupby("a"):
            g = g.tail(60)
            if len(g) >= 5:
                out["arbitros"][a] = math.log((g.y.sum() + 30) / (g.e.sum() + 30))
    return out


def medias_de(filas):
    """Lo mismo que promedios_conteo, para ligas sin estos datos en la tabla: sale de los partidos de los dos equipos."""
    out = {"arbitros": {}}
    for c, tip in _LIGA_TIPICA.items():
        v = [(a + b) / 2 for a, b in ((dato(r, c), dato(r, c + "Rival")) for r in filas) if a is not None and b is not None]
        out[c] = (sum(v) + 20 * tip) / (len(v) + 20)
    return out


def _media_total(filas, col, casa_hoy, prior):
    """Media de local + visita de `col` en los partidos de un equipo (lo reciente y la misma sede pesan más)."""
    n, sw, sk = len(filas), _CT_PRIOR, _CT_PRIOR * prior
    for i, r in enumerate(filas):
        a, b = dato(r, col), dato(r, col + "Rival")
        if a is not None and b is not None:
            w = _CT_DECAY ** (n - 1 - i) * (SEDE if (r.get("Condicion") == "Local") == casa_hoy else 1.0)
            sw += w
            sk += w * (a + b)
    return sk / sw


def avance_temporada(jugados, equipos):
    """Parte de la temporada que ya se jugó (0 a 1.2)."""
    return min(jugados / (2 * (max(equipos, 10) - 1)), 1.2)


def conteo_esperado(clave, h_l, h_v, liga, margen=None, total=None, derbi=False, avance=None, arbitro=None):
    """Total esperado del partido para `clave` (tarjetas, corners…). None si la liga no trae ese dato."""
    c = _CONTEO[clave]
    if not liga or not liga.get(c["col"]):
        return None
    s = c["b0"] + c["liga"] * math.log(liga[c["col"]])
    for col, k in c["hist"].items():
        m = liga.get(col)
        if m:
            s += k * _lr(_media_total(h_l, col, True, 2 * m) + _media_total(h_v, col, False, 2 * m), 4 * m)
    s += c["amm"] * abs(0.6 if margen is None else margen) + c.get("tm", 0) * math.log(total or 2.65)
    s += c.get("derbi", 0) * bool(derbi) + c.get("avance", 0) * (0.5 if avance is None else avance)
    return math.exp(s + c.get("arbitro", 0) * (arbitro or 0.0))


def prob_mas(clave, media_, x):
    """P(total > x) con la variación real de ese conteo."""
    return _sobre(media_, _CONTEO[clave]["disp"], x)


def _media_col(filas, col, casa_hoy, prior):
    """Media de `col` en los partidos de un equipo (lo reciente y la misma sede pesan más), suavizada hacia `prior`."""
    n, sw, sk = len(filas), _CT_PRIOR, _CT_PRIOR * prior
    for i, r in enumerate(filas):
        a = dato(r, col)
        if a is not None:
            w = _CT_DECAY ** (n - 1 - i) * (SEDE if (r.get("Condicion") == "Local") == casa_hoy else 1.0)
            sw += w
            sk += w * a
    return sk / sw


def reparto(h_l, h_v, col, media_liga):
    """Parte del total de `col` (p. ej. «Tarjetas») que es del local: lo que él suele tener cruzado con lo que suele provocar la visita en sus
    rivales, frente a lo mismo al revés. Repartir así el total esperado deja a cada equipo con la misma dispersión que el total (prob_mas sirve).

    Tarjetas de un equipo, medido con 1.500 picks de las 5 ligas con tarjetas y cuotas (2025-26), cada partido con lo que se sabía antes y
    la regla de los picks (cuota estimada de 1.37 a 1.55, al menos 60 %): acierta el 67 % con cuota estimada 1.43, entre el 66 y el 70 % en
    cada liga, y lo que promete (67 %) es lo que acierta. Con córners (63 %) y remates (65 %) de un equipo no llega: no se usan.

    Remates («Tiros»): se corrige con _REMATES_EQ (el local remata más y las diferencias son más marcadas)."""
    a = math.sqrt(_media_col(h_l, col, True, media_liga) * _media_col(h_v, col + "Rival", False, media_liga))
    b = math.sqrt(_media_col(h_v, col, False, media_liga) * _media_col(h_l, col + "Rival", True, media_liga))
    s = a / (a + b) if a + b > 0 else 0.5
    if col == "Tiros":
        s = min(max(0.5 + _REMATES_EQ["local"] + _REMATES_EQ["k"] * (s - 0.5), 0.15), 0.85)
    return s


# Remates (a puerta y fuera) de UN equipo. Medido el 13 dic 2026 con 8.352 partidos de 19 ligas (2025-26 y 2026-27), cada uno con lo que se
# sabía antes: reparto() dejaba al local con el 50 % de los remates del partido y en realidad hace el 55 %, las diferencias entre los dos
# equipos son el doble de marcadas y cada equipo varía más que el total. El pick prometía 68 % y acertaba el 63–65 %; con esto (aprendido en
# una temporada y probado en la otra) promete 68 % y acierta el 68–70 %. Los remates a puerta de un equipo ya acertaban lo que prometían.
_REMATES_EQ = {"local": 0.04, "k": 1.9, "disp": 0.05}
_DISP_EQ = {"tiros": _REMATES_EQ["disp"]}


def disp_equipo(clave):
    """Variación de `clave` (tiros, tp, tarjetas…) para UN equipo: la propia si está medida; si no, la del total del partido."""
    return _DISP_EQ.get(clave, _CONTEO[clave]["disp"])


def prob_mas_equipo(clave, media_, x):
    """P(lo de un equipo > x)."""
    return _sobre(media_, disp_equipo(clave), x)


# En vivo: parte de cada conteo que suele caer en el primer tiempo. En el segundo hay algo más de goles y bastantes más tarjetas; los
# córners se reparten casi parejo. Es el reparto típico de las ligas grandes (aproximado), no un dato de cada partido. De remates y faltas
# las tablas no traen el dato por tiempo: se reparten parejo.
_PRIMER_TIEMPO = {"tarjetas": 0.40, "corners": 0.47, "goles": 0.45, "tiros": 0.5, "tp": 0.5, "faltas": 0.5}
_DURA = (47, 50)    # minutos de reloj de cada tiempo con el añadido de siempre (aprox.): el reloj sigue en el añadido (45'+2' es el 47)


def parte_que_queda(clave, minuto, tiempo):
    """Parte de lo que se espera del partido que falta por jugar: 1 al empezar, casi 0 al final. `minuto` con el añadido (45'+2' es 47),
    `tiempo` 1 o 2 (en el descanso: 45 y 2). Mientras se juega queda al menos un minuto: el árbitro puede alargar el añadido."""
    s, m = _PRIMER_TIEMPO[clave], max(float(minuto), 0.0)
    if tiempo == 1:
        return 1 - s + s * max(1 - m / _DURA[0], 1 / _DURA[0])
    return (1 - s) * max(1 - (max(m, 45) - 45) / _DURA[1], 1 / _DURA[1])


def prob_mas_en_vivo(clave, media_, n, queda, x, disp=None):
    """P(total del partido > x) con el partido en juego: ya van `n` y falta `queda` (parte_que_queda).

    La media del modelo trae su incertidumbre (la `disp` de prob_mas: una gamma sobre el ritmo del partido). Lo que ya pasó la corrige:
    4 tarjetas en el primer tiempo dicen que este partido es de más tarjetas que lo esperado. Lo que falta sale de una binomial negativa
    con el ritmo corregido. `disp`: la de un solo equipo (disp_equipo), si es lo de uno."""
    if n > x:
        return 1.0
    r = 1 / (disp or _CONTEO[clave]["disp"])
    forma = r + n
    resto = forma / (r / media_ + 1 - queda) * queda
    return _sobre(resto, 1 / forma, x - n) if resto > 0 else 0.0


def _sobre(media_, disp, x):
    """P(conteo > x) con una binomial negativa: media `media_` y varianza media + disp · media²."""
    r = 1 / disp
    q, acum = (r / (r + media_)) ** r, 0.0
    for k in range(int(x) + 1):
        acum += q
        q *= (r + k) / (k + 1) * media_ / (r + media_)
    return 1 - acum


def guion(margen):
    """'parejo' · 'desigual' · None (intermedio o sin dato), según la diferencia de goles esperada."""
    if margen is None:
        return None
    a = abs(margen)
    return "parejo" if a < PAREJO else "desigual" if a > DESIGUAL else None


# ---------------------------------------------------------------------------
# Jugadores: cantidad esperada de un titular
# ---------------------------------------------------------------------------
# Ajustado con 7.300 titulares de 5 ligas (temporada 26/27) y probado partido a partido: los 4 picks de cada tarjeta acertaron el
# 78 %. La regla anterior («la superó en el 80 % de sus últimos partidos») prometía 79 % y acertaba 63 %: con 8 o 10 partidos, una
# racha parece una costumbre. Por eso aquí su media se acerca a la de su puesto.
# log(esperado) = b0 + propio · log(su media) + puesto · log(media del puesto) + rival + goles esperados (de su equipo o del rival)
_PUESTO = {"tiros": {"Defensa": 0.589, "Medio": 1.262, "Delantero": 2.171}, "tp": {"Defensa": 0.161, "Medio": 0.407, "Delantero": 0.858},
           "faltas": {"Defensa": 0.934, "Medio": 1.036, "Delantero": 0.980},
           "faltas_rec": {"Defensa": 0.701, "Medio": 1.079, "Delantero": 1.154}, "paradas": {"Portero": 3.237}}
_JUGADOR = {
    "tiros": {"b0": -0.212, "propio": 0.873, "puesto": 0.145, "rival": 0.533, "goles": 0.326, "casa": 0.158, "disp": 0.095},
    "tp": {"b0": -0.326, "propio": 0.535, "puesto": 0.443, "goles": 0.639, "casa": 0.136, "disp": 0.084},
    "faltas": {"b0": 0.016, "propio": 0.697, "rival": 0.875, "disp": 0.077},
    "faltas_rec": {"b0": 0.008, "propio": 0.928, "puesto": 0.079, "disp": 0.102},
    "paradas": {"b0": 0.818, "propio": 0.101, "goles_rival": 0.595, "disp": 0.065},
}
STATS_JUGADOR = tuple(_JUGADOR)
_EQUIPO_TIPICO = {"tiros": 14.1, "faltas": 11.7}     # lo que hace un equipo por partido


def factor_rival(stat, concede):
    """Cuánto más (1.10 = 10 %) le hacen a un rival que a un equipo normal. `concede`: total del contrario en cada uno de sus partidos."""
    m = _EQUIPO_TIPICO.get(stat)
    v = list(concede)[-12:]
    return (sum(v) + 5 * m) / (len(v) + 5) / m if m and "rival" in _JUGADOR[stat] else 1.0


def prob_jugador(stat, valores, grupo, x, rival=1.0, goles=1.35, goles_rival=1.35, casa=False, fijo=1.0):
    """P(un jugador supera la línea x si juega). `valores`: lo que hizo en sus partidos de titular, del más antiguo al más reciente.
    `fijo`: parte de los últimos 6 partidos de su equipo en que fue titular (si empieza en el banco, la línea cae al 45 %)."""
    c, puesto = _JUGADOR[stat], _PUESTO[stat].get(grupo)
    if not puesto:
        return None
    v = list(valores)[-20:]
    w = [0.97 ** (len(v) - 1 - i) for i in range(len(v))]
    propio = (sum(a * b for a, b in zip(w, v)) + 4 * puesto) / (sum(w) + 4)
    s = c["b0"] + c["propio"] * math.log(propio) + c.get("puesto", 0) * math.log(puesto) + c.get("rival", 0) * math.log(rival)
    s += c.get("goles", 0) * math.log(goles) + c.get("goles_rival", 0) * math.log(goles_rival) + c.get("casa", 0) * bool(casa)
    p = min(max(_sobre(math.exp(s), c["disp"], x), 0.001), 0.999)
    return 1 / (1 + math.exp(0.288 - 1.097 * math.log(p / (1 - p)) - 0.562 * (fijo - 1)))
