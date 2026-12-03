"""Cuánto se espera HOY de cada jugador (puntos, rebotes, asistencias y triples) y con qué probabilidad supera una línea.

Parte del promedio del jugador en la ventana del equipo (20 partidos) y lo multiplica por el efecto de cada factor que, medido
en partidos ya jugados, de verdad cambia su cifra:
  · sus minutos recientes, · los compañeros que faltan y los que vuelven, · cuánto tira (no solo cuánto mete),
  · lo que concede el rival, · el ritmo, · los puntos que las casas esperan de su equipo, · su cara a cara con este rival.
Los pesos (_COEF) y la dispersión (_DISP) salen de un ajuste con los box scores de la temporada 2026 y lo que va de la 2027.
No hay Streamlit ni descargas aquí: solo cuentas sobre box scores que ya se tienen.
"""
import math

from common import normalizar

ESTAD = ("PTS", "REB", "AST", "3PM")
_DEC = 0.93                  # cada partido anterior pesa un 7 % menos
_MIN_JUEGOS, _MIN_MPG = 8, 16.0
_ROT_MPG, _ROT_JUEGOS = 14.0, 3     # desde aquí un compañero cuenta como rotación (para saber quién falta y quién vuelve)
_EQ = {"REB": "reb", "AST": "ast", "3PM": "tpm"}
_VOL = {"PTS": "FGA", "REB": "REB", "AST": "AST", "3PM": "3PA"}     # lo que deja libre un ausente: tiros, rebotes, pases, triples
_LIGA = {"PTS": 113.4, "REB": 43.3, "AST": 26.3, "3PM": 13.1}      # lo que concede un equipo medio por 48 min
_COEF = {
    "PTS": {"c": 0.002, "l_mw": 1.255, "l_m5": 0.158, "x_aus": 0.713, "x_ret": -0.692, "x_ausm": 0.681, "x_retm": -0.569,
            "l_tu": 0.773, "l_riv": 0.493, "l_ipt": 0.285, "l_h2h": 0.184, "l_xp": 0.536},
    "REB": {"c": -0.017, "l_mw": 0.794, "l_m5": 0.267, "x_aus": 0.474, "x_ret": -0.432, "x_ausm": 0.658, "x_retm": -0.518,
            "l_tu": 0.309, "l_riv": 0.562, "l_h2h": 0.194},
    "AST": {"c": -0.013, "l_mw": 0.863, "l_m5": 0.426, "x_aus": 0.787, "x_ret": -0.649, "x_ausm": 0.637, "x_retm": -0.506,
            "l_tu": 0.745, "l_riv": 0.148, "l_ipt": 0.852, "l_h2h": 0.268},
    "3PM": {"c": -0.004, "l_mw": 0.724, "l_m5": 0.366, "x_aus": 0.537, "x_ret": -0.541, "x_ausm": 0.612, "x_retm": -0.426,
            "l_tu": 0.82, "l_riv": 0.282, "l_ipt": 0.375, "l_h2h": 0.122, "l_x3": 0.851},
}
_DISP = {"PTS": 7.4, "REB": 13.6, "AST": 14.1, "3PM": 9.4}      # dispersión: cuanto menor, más varían sus partidos


def _f(v):
    return float(v) if isinstance(v, (int, float)) and v == v else 0.0


def _tope(x, t):
    return max(-t, min(t, x))


def _pond(vals):
    n = len(vals)
    w = [_DEC ** (n - 1 - i) for i in range(n)]
    return sum(a * b for a, b in zip(vals, w)) / sum(w)


def perfil(serie, cajas, team_id):
    """Ritmo, puntos y lo que concede un equipo, por 48 minutos y con lo reciente pesando más; None con menos de 8 partidos."""
    tid, d = str(team_id), {"ritmo": [], "pf": [], **{s: [] for s in ESTAD}}
    for g, c in zip(serie, cajas):
        eq = (c or {}).get("equipos") or {}
        riv = next((v for k, v in eq.items() if k != tid), None)
        if tid not in eq or not riv or g.get("ritmo") is None or g.get("pf") is None or g.get("pc") is None:
            continue
        k48 = 48 / (48 + 5 * max(0, (g.get("per") or 4) - 4))
        d["ritmo"].append(g["ritmo"])
        d["pf"].append(g["pf"] * k48)
        d["PTS"].append(g["pc"] * k48)
        for s, k in _EQ.items():
            d[s].append(_f(riv.get(k)) * k48)
    return {k: _pond(v) for k, v in d.items()} if len(d["pf"]) >= 8 else None


def variables(cajas, team_id, p_no, plantel, propio, rival, h2h=None):
    """{jugador: {mpg, n, med: {stat: promedio}, x: {stat: {factor: valor}}}} con lo que se sabe antes del partido.

    p_no = {jugador: probabilidad de no jugar} · plantel = jugadores que siguen en el equipo (vacío = no se sabe) ·
    propio / rival = `perfil` de cada equipo · h2h = {jugador: [{stat: valor}]} en los duelos anteriores con este rival."""
    tid = str(team_id)
    pj = [[x for x in (c or {}).get("jugadores", []) if x.get("team_id") == tid and _f(x.get("MIN")) > 0] for c in cajas]
    pj = [p for p in pj if len(p) >= 5]
    n = len(pj)
    if n < _MIN_JUEGOS or not propio or not rival:
        return {}
    peso = [_DEC ** (n - 1 - i) for i in range(n)]
    hist = {}
    for i, p in enumerate(pj):
        for x in p:
            hist.setdefault(normalizar(x.get("Jugador", "")), []).append((i, x))
    claves = ("MIN", "FGA", "REB", "AST", "3PA")
    tot = {a: sum(_f(x.get(a)) for p in pj for x in p) / n or 1.0 for a in claves}
    aus, ret = dict.fromkeys(claves, 0.0), dict.fromkeys(claves, 0.0)
    for k, h in hist.items():
        if len(h) < _ROT_JUEGOS or sum(_f(x.get("MIN")) for _, x in h) / len(h) < _ROT_MPG:
            continue
        if k not in p_no and not (k in plantel if plantel else h[-1][0] >= n - 5):
            continue                                        # ya no está en el equipo: ni falta ni vuelve
        p, pres = p_no.get(k, 0.0), sum(peso[i] for i, _ in h) / sum(peso)
        for a in claves:
            m = sum(_f(x.get(a)) for _, x in h) / len(h) / tot[a]
            aus[a] += p * pres * m
            ret[a] += (1 - p) * (1 - pres) * m
    rit = math.log((propio["ritmo"] + rival["ritmo"]) / 2 / propio["ritmo"])
    out = {}
    for k, h in hist.items():
        if len(h) < _MIN_JUEGOS:
            continue
        mins, w = [_f(x.get("MIN")) for _, x in h], [peso[i] for i, _ in h]
        mpg = sum(mins) / len(h)
        if mpg < _MIN_MPG:
            continue
        wm = sum(a * b for a, b in zip(mins, w))
        tasa = {a: sum(_f(x.get(a)) * b for (_, x), b in zip(h, w)) / wm for a in ("PTS", "REB", "AST", "3PM", "FGA", "3PA", "FTA")}
        com = {"l_mw": _tope(math.log(wm / sum(w) / mpg), 0.4), "l_m5": _tope(math.log(sum(mins[-5:]) / min(5, len(h)) / mpg), 0.4),
               "l_rit": rit, "x_ausm": math.log1p(aus["MIN"]) * (30 - mpg) / 10, "x_retm": math.log1p(ret["MIN"]) * (30 - mpg) / 10}
        d = {"mpg": mpg, "n": len(h), "med": {}, "x": {}, "pf": propio["pf"]}
        for s in ESTAD:
            med = sum(_f(x.get(s)) for _, x in h) / len(h)
            v = dict(com, l_tu=_tope(math.log((tasa[s] + 1e-3) / (med / mpg + 1e-3)), 0.5),
                     l_riv=math.log(rival[s] / _LIGA[s]), x_aus=math.log1p(aus[_VOL[s]]), x_ret=math.log1p(ret[_VOL[s]]))
            if s == "PTS" and tasa["FGA"] > 0:               # puntos que daría su volumen de tiro con un acierto normal
                ep = 2 * 0.545 * (tasa["FGA"] - tasa["3PA"]) + 3 * 0.36 * tasa["3PA"] + 0.78 * tasa["FTA"]
                v["l_xp"] = _tope(math.log((ep + 0.02) / (tasa["PTS"] + 0.02)), 0.5)
            if s == "3PM" and tasa["3PA"] > 0:
                v["l_x3"] = _tope(math.log((0.36 * tasa["3PA"] + 0.01) / (tasa["3PM"] + 0.01)), 0.8)
            j = [g[s] for g in (h2h or {}).get(k, []) if g.get(s) is not None]
            v["l_h2h"] = math.log((sum(j) + 3 * med) / ((len(j) + 3) * med)) if j and med > 0.3 else 0.0
            d["med"][s], d["x"][s] = med, v
        out[k] = d
    return out


def l_ipt(d, pts_casas):
    """Cuánto más (o menos) que lo habitual esperan las casas que anote su equipo hoy; 0 sin línea."""
    return _tope(math.log(pts_casas / d["pf"]), 0.2) if pts_casas and d.get("pf") else 0.0


def esperado(d, s, pts_casas=None):
    """Lo que se espera hoy del jugador en la estadística `s`."""
    v = dict(d["x"][s], l_ipt=l_ipt(d, pts_casas))
    return max(d["med"][s], 0.15) * math.exp(sum(b * (1.0 if k == "c" else v.get(k, 0.0)) for k, b in _COEF[s].items()))


def prob_sobre(mu, s, linea):
    """Probabilidad de superar `linea` si se espera `mu` (binomial negativa: los días flojos y los muy buenos son frecuentes)."""
    r = _DISP[s]
    p = r / (r + mu)
    t = math.exp(r * math.log(p))
    ac = t if linea >= 0 else 0.0
    for i in range(1, math.floor(linea) + 1):
        t *= (r + i - 1) / i * (1 - p)
        ac += t
    return max(0.0, 1 - ac)


def segun_linea(s, linea, p_mas):
    """Lo que espera la casa de un jugador: la cifra con la que superar `linea` tiene probabilidad `p_mas`."""
    a, b = 0.05, 70.0
    for _ in range(30):
        m = (a + b) / 2
        a, b = (m, b) if prob_sobre(m, s, linea) < p_mas else (a, m)
    return (a + b) / 2


def desviacion(mu, s):
    """Cuánto se suele alejar de lo esperado en un partido."""
    return math.sqrt(mu + mu * mu / _DISP[s])


def linea_segura(mu, s, p_min, minima):
    """La línea más alta que supera con probabilidad `p_min` o más (nunca por debajo de `minima`)."""
    ln = minima
    while prob_sobre(mu, s, ln + 1) >= p_min:
        ln += 1
    return ln


_GRUPOS = {"bajas": ("x_aus", "x_ausm", "x_ret", "x_retm"), "minutos": ("l_mw", "l_m5"), "forma": ("l_tu", "l_xp", "l_x3"),
           "rival": ("l_riv",), "equipo": ("l_ipt",), "h2h": ("l_h2h",)}


def efectos(d, s, pts_casas=None):
    """{grupo: cuánto sube o baja hoy su cifra por ese motivo}, en la misma unidad que la estadística."""
    v, mu = dict(d["x"][s], l_ipt=l_ipt(d, pts_casas)), esperado(d, s, pts_casas)
    return {g: mu * (1 - math.exp(-sum(_COEF[s].get(k, 0.0) * v.get(k, 0.0) for k in ks))) for g, ks in _GRUPOS.items()}
