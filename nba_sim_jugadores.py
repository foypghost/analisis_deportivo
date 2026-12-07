"""Simulación de jugadores y rotaciones para cada partido de «Próximos».

Para cada partido simula miles de veces el marcador cuarto a cuarto (con los cuartos y el pronóstico ya anclado al
mercado) y, dentro de cada simulación, reparte los minutos de cada jugador por tramos de 6 minutos: titulares
probables, rotación, banco y «partido decidido» (los titulares se sientan cuando la ventaja es grande). Con esos
minutos se simulan puntos, rebotes, asistencias, triples, robos y tapones, y además los tiros de cada jugador:
cuántos dobles (2P), triples (3P) y tiros libres (TL) mete y cuántos intenta.

Qué tiene en cuenta:
  · rendimiento por minuto de cada jugador en los últimos partidos (los más recientes pesan más);
  · quiénes abren los partidos (quinteto probable) y cuántos minutos juega cada uno;
  · bajas y dudas (según su estado): quien no juega libera minutos y tiros que absorben los compañeros;
  · lo que concede el rival, el ritmo esperado y el cansancio (los mismos factores que usan los picks);
  · los puntos de cada equipo suman el pronóstico del partido;
  · los tiros siempre cuadran con los puntos: 2 × 2P + 3 × 3P + TL = PTS (con su volumen y % de acierto habituales).

Se conecta desde nba_hoy.py: `plantel()` guarda los datos por jugador, `simular()` corre la simulación y `html()`
dibuja el bloque dentro de la tarjeta (el CSS está en `CSS`).
"""
import math
import zlib
from html import escape as _e

import numpy as np

from common import normalizar

N_SIM = 4000                 # partidos simulados por cruce
_DECAY = 0.92                # cada partido anterior pesa un 8 % menos que el siguiente
_MAX_JUG = 13                # jugadores que se muestran por equipo
ESTADS = ("PTS", "REB", "AST", "3PM", "STL", "BLK")
_COLS = ("PTS", "REB", "AST", "STL", "BLK")     # columnas de estadísticas cuando la tabla trae el bloque de tiros (el 3P va allí)
_OTRAS = ("REB", "AST", "3PM", "STL", "BLK")
ETQ = {"PTS": "PTS", "REB": "REB", "AST": "AST", "3PM": "3P", "STL": "ROB", "BLK": "TAP"}
# Dispersión extra (gamma-Poisson) de cada estadística: más alto = más parecido a Poisson puro
_K_DISP = {"REB": 60.0, "AST": 35.0, "3PM": 40.0, "STL": 25.0, "BLK": 12.0}
# Cuánto del total de equipo se conserva cuando falta un compañero (los rebotes casi no se pierden; los triples sí)
_ABSORBE = {"REB": 0.9, "AST": 0.6, "3PM": 0.5, "STL": 0.7, "BLK": 0.8}
# % de acierto «típico» y peso (en intentos) con que se mezcla con el del jugador: evita que 3/3 en triples se lea como 100 %
_PRIOR_TIRO = {"2": (0.53, 30.0), "3": (0.36, 40.0), "FT": (0.77, 20.0)}


def _hoy():
    """El módulo de Próximos (import tardío: él importa a este)."""
    import nba_hoy
    return nba_hoy


def _num(v) -> float:
    if isinstance(v, str) and "-" in v:          # «3-8» (anotados-intentados): se toma el primero
        v = v.split("-")[0]
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(x) else x


def _par(x, claves, k_m, k_a):
    """(anotados, intentados) de un tipo de tiro en el box score de un jugador; None si el partido no lo trae.

    Las fuentes lo entregan como «3-8» en una sola clave o como dos números (anotados e intentados) en claves distintas."""
    for k in claves:
        v = x.get(k)
        if isinstance(v, str) and "-" in v:
            a, _, b = v.partition("-")
            try:
                return float(a), float(b)
            except ValueError:
                continue
    m, a = x.get(k_m), x.get(k_a)
    try:
        if m is not None and a is not None:
            return float(m), float(a)
    except (TypeError, ValueError):
        pass
    return None


def _tiros_caja(x):
    """Dobles, triples y libres (anotados e intentados) de un jugador en un partido; None si faltan datos."""
    fg = _par(x, ("FG", "FGM-A", "FGM-FGA"), "FGM", "FGA")
    tr = _par(x, ("3PT", "3P", "3PM", "FG3M", "FG3", "3PTM", "3PM-A", "TRIPLES"), "3PM", "3PA") \
        or _par(x, (), "FG3M", "FG3A")
    ft = _par(x, ("FT", "FTM-A", "FTM-FTA"), "FTM", "FTA")
    if not (fg and tr and ft):
        return None
    return {"2PM": max(fg[0] - tr[0], 0.0), "2PA": max(fg[1] - tr[1], 0.0), "3PM": tr[0], "3PA": tr[1],
            "FTM": ft[0], "FTA": ft[1]}


# --- Datos por jugador (se guardan junto al pronóstico) ------------------------------------------------------------
def _pf(x):
    """Faltas personales de un jugador en un partido; None si el box score no las trae."""
    for k in ("PF", "FOULS", "FLS", "Faltas"):
        v = x.get(k)
        if v is None or v == "":
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def plantel(serie, team_id, cajas) -> dict:
    """{nombre normalizado: {nombre, id, n, juegos: [...]}} con lo que hizo cada jugador del equipo en la ventana.

    `serie` y `cajas` van en orden cronológico (el último es el más reciente). Un partido cuyo box score trae menos de
    5 jugadores con minutos no se cuenta. `ev` es el número de partido válido; `tit` = abrió el partido.
    `tiros` = True si ese box score trae dobles, triples y libres con intentos (2PM/2PA/3PA/FTM/FTA)."""
    tid, out, validas = str(team_id), {}, 0
    for c in cajas:
        jug = [x for x in (c or {}).get("jugadores", []) if x.get("team_id") == tid and _num(x.get("MIN")) > 0]
        if len(jug) < 5:
            continue
        idx, validas = validas, validas + 1
        for x in jug:
            a = out.setdefault(normalizar(x.get("Jugador", "")),
                               {"nombre": x.get("Jugador", ""), "id": str(x.get("id") or ""), "juegos": []})
            tj = _tiros_caja(x)
            pf = _pf(x)
            g = {"ev": idx, "MIN": _num(x.get("MIN")), "PTS": _num(x.get("PTS")),
                 "REB": _num(x.get("REB")), "AST": _num(x.get("AST")), "3PM": _num(x.get("3PM")),
                 "STL": _num(x.get("STL")), "BLK": _num(x.get("BLK")), "tit": bool(x.get("Titular")),
                 "tiros": tj is not None, "PF": pf or 0.0, "faltas": pf is not None}
            if tj:
                g.update(tj)
                g["3PM"] = tj["3PM"]
            a["juegos"].append(g)
    for a in out.values():
        a["n"] = validas
    return out


def _resumen(a) -> dict | None:
    """Minutos, tasa por minuto y frecuencia de titular de un jugador, con los partidos recientes pesando más.

    Forma actual: los últimos 5 partidos corrigen (con tope) la tasa por minuto y los minutos; `forma` = (puntos de los
    últimos 5, puntos ponderados) cuando el jugador va claramente en alza o a la baja.
    `tiro` = volumen de intentos por minuto y % de acierto (2P, 3P, TL), o None si no hay partidos con ese detalle."""
    js, n = a.get("juegos") or [], a.get("n") or 0
    if not js or not n:
        return None
    w = np.array([_DECAY ** (n - 1 - g["ev"]) for g in js])
    mins = np.array([g["MIN"] for g in js])
    sw, wm = w.sum(), max(float((w * mins).sum()), 1e-9)
    mpg = float((w * mins).sum() / sw)
    tasa = {s: float((w * np.array([g[s] for g in js])).sum() / wm) for s in ESTADS}
    forma = None
    rec = [g for g in js if g["ev"] >= n - 5]
    if len(rec) >= 3 and sum(g["MIN"] for g in rec) > 0:
        mr = sum(g["MIN"] for g in rec)
        mpg = 0.65 * mpg + 0.35 * mr / len(rec)                      # los minutos de ahora mandan más que los de hace 3 semanas
        for s in ESTADS:
            if tasa[s] > 0:
                k, lim = (0.4, 0.12) if s in ("PTS", "REB", "AST", "3PM") else (0.2, 0.10)   # robos y tapones son muy ruidosos
                tasa[s] *= float(np.clip(1 + k * ((sum(g[s] for g in rec) / mr) / tasa[s] - 1), 1 - lim, 1 + lim))
        p5, pw = sum(g["PTS"] for g in rec) / len(rec), float((w * np.array([g["PTS"] for g in js])).sum() / sw)
        if pw >= 5 and abs(p5 - pw) >= 2 and abs(p5 / pw - 1) >= 0.15:
            forma = (p5, pw)
    tiro = None
    tj = [g for g in js if g.get("tiros")]
    if len(tj) >= 3:
        wt = np.array([_DECAY ** (n - 1 - g["ev"]) for g in tj])
        wmt = max(float((wt * np.array([g["MIN"] for g in tj])).sum()), 1e-9)
        suma = lambda s: float((wt * np.array([g[s] for g in tj])).sum())
        pct = lambda m, a_, k: (suma(m) + _PRIOR_TIRO[k][0] * _PRIOR_TIRO[k][1]) / (suma(a_) + _PRIOR_TIRO[k][1])
        tiro = {"r2A": suma("2PA") / wmt, "r3A": suma("3PA") / wmt, "rFTA": suma("FTA") / wmt,
                "p2": pct("2PM", "2PA", "2"), "p3": pct("3PM", "3PA", "3"), "pFT": pct("FTM", "FTA", "FT")}
    tasa_pf = None                                    # faltas por minuto, mezcladas con el promedio de la liga (≈0.066)
    fj = [g for g in js if g.get("faltas")]
    if len(fj) >= 3:
        wf = np.array([_DECAY ** (n - 1 - g["ev"]) for g in fj])
        tasa_pf = float((0.066 * 100 + (wf * np.array([g["PF"] for g in fj])).sum())
                        / (100 + (wf * np.array([g["MIN"] for g in fj])).sum()))
    return {"mpg": mpg, "id": str(a.get("id") or ""), "forma": forma, "tiro": tiro, "tasa_pf": tasa_pf,
            "tit": float((w * np.array([1.0 if g["tit"] else 0.0 for g in js])).sum() / sw),
            "pres": len(js) / n,
            "reciente": any(g["ev"] >= n - 5 for g in js),
            "tasa": tasa}


def _total_equipo(det) -> dict:
    """Promedio ponderado de lo que suma el equipo por partido en cada estadística (para no perder lo de un ausente)."""
    n = max((a.get("n") or 0 for a in det.values()), default=0)
    if not n:
        return {}
    por_ev = {s: np.zeros(n) for s in ESTADS}
    for a in det.values():
        for g in a.get("juegos") or []:
            for s in ESTADS:
                por_ev[s][g["ev"]] += g[s]
    w = np.array([_DECAY ** (n - 1 - i) for i in range(n)])
    return {s: float((w * por_ev[s]).sum() / w.sum()) for s in ESTADS}


# --- Simulación ---------------------------------------------------------------------------------------------------
def _marcadores(pr, rng, H):
    """(ventaja del local al empezar cada tramo de 6 min (N, 8), puntos del local (N,), puntos de la visita (N,))."""
    m, tot = float(pr["margen"]), float(pr["total"])
    cq = pr.get("cuartos")
    if cq:
        T, D = np.array(cq["ql"]) + np.array(cq["qv"]), np.array(cq["ql"]) - np.array(cq["qv"])
    else:
        T, D = np.full(4, tot / 4), np.full(4, m / 4)
    T = T * tot / T.sum()
    D = D + (m - D.sum()) / 4                                         # los cuartos suman el margen proyectado
    d = D[None, :] + rng.normal(0, H._SD_MARGEN / 2, (N_SIM, 4))      # margen (local − visita) de cada cuarto
    t = T[None, :] + rng.normal(0, H._SD_TOTAL / 2, (N_SIM, 4))       # puntos de cada cuarto entre ambos
    M, TOT = d.sum(axis=1), t.sum(axis=1)
    C = np.cumsum(d, axis=1)
    ini = np.concatenate([np.zeros((N_SIM, 1)), C[:, :3]], axis=1)
    lead = np.empty((N_SIM, 8))
    lead[:, 0::2], lead[:, 1::2] = ini, ini + 0.5 * d
    return lead, np.clip((TOT + M) / 2, 60, None), np.clip((TOT - M) / 2, 60, None)


def _minutos(mpg, tit, juega, ventaja, H):
    """Minutos de cada jugador en cada tramo: (N, jugadores, 8).

    Igual que la simulación de paliza, pero con el quinteto probable en vez de «26+ minutos». Los 5 en cancha suman
    30 min por tramo; si la ventaja es grande para el tiempo que queda, salen los titulares y entra el fondo del banco."""
    base = np.where(tit[:, None], H._FRAC_TIT[None, :], H._FRAC_BAN[None, :]) * mpg[:, None]          # (P, 8)
    arriba = ventaja > 0
    desp = np.where(arriba[:, None, :], np.where(mpg >= 34, -2.0, 0.0)[None, :, None], 3.0)
    g = 1 / (1 + np.exp(-(np.abs(ventaja)[:, None, :] - (H._UMBRAL_PULL[None, None, :] + desp)) / 3.0))
    f_tit = 1 - np.where(arriba[:, None, :], 0.93, 0.85) * g
    f_med = 1 - 0.55 * g
    f_fon = 1 + 2.2 * g
    f = np.where(tit[None, :, None], f_tit, np.where((mpg >= 18)[None, :, None], f_med, f_fon))
    m = base[None, :, :] * f * juega[:, :, None]
    for _ in range(4):
        m = np.minimum(m * (30.0 / np.maximum(m.sum(axis=1, keepdims=True), 1e-9)), H._MIN_TRAMO)
    return m


def _ape(nombre) -> str:
    return nombre.split()[-1] if nombre else ""


def _efecto_ausencias(det, k, ausentes, n):
    """Cómo rinde el jugador `k` (por minuto) cuando falta cada compañero ausente, con los partidos que ya jugaron juntos.

    Devuelve ({stat: factor}, motivo o None). Solo cuenta desde la primera vez que el ausente aparece en la ventana
    (así no se confunde con partidos de antes de que llegara) y exige 3+ partidos con y sin él. Se pondera por la
    probabilidad de que falte y por cuántos partidos hay sin él."""
    js = det[k]["juegos"]
    fx, mejor = {s: 1.0 for s in ESTADS}, None
    for ka, p, nom in ausentes:
        if ka == k:
            continue
        ja = (det.get(ka) or {}).get("juegos") or []
        if not ja:
            continue
        evs = {g["ev"] for g in ja}
        ini = min(evs)
        sin = {e for e in range(ini, n) if e not in evs}
        gs = [g for g in js if g["ev"] in sin]
        gc = [g for g in js if g["ev"] >= ini and g["ev"] not in sin]
        ms, mc = sum(g["MIN"] for g in gs), sum(g["MIN"] for g in gc)
        if len(gs) < 3 or len(gc) < 3 or ms <= 0 or mc <= 0:
            continue
        w = min(1.0, (len(gs) - 1) / 5)
        for s in ESTADS:
            rs, rc = sum(g[s] for g in gs) / ms, sum(g[s] for g in gc) / mc
            if rc <= 0:
                continue
            ratio = min(1.3, max(0.75, rs / rc))
            ratio = 1 + (ratio - 1) * len(gs) / (len(gs) + 6)       # pocos partidos sin él = mucho ruido: se encoge hacia 1
            fx[s] *= 1 + p * w * (0.8 if s == "PTS" else 0.5) * (ratio - 1)
            if s in ("PTS", "REB", "AST") and (mejor is None or p * w * abs(ratio - 1) > mejor[0]):
                mejor = (p * w * abs(ratio - 1), s, ratio, nom, len(gs))
    fx = {s: float(np.clip(v, 0.85, 1.2)) for s, v in fx.items()}
    if mejor and mejor[0] >= 0.04:
        _, s, ratio, nom, ng = mejor
        return fx, f"sin {_ape(nom)}: {ratio - 1:+.0%} {ETQ[s]} por minuto (comprobado en {ng} partidos sin él)".replace("-", "−")
    return fx, None


def _factor_reb_rival(det_r, bajas_r, H):
    """(factor de rebotes, nota): si al rival le faltan rebotedores, los jugadores de este equipo cogen algo más."""
    tot = _total_equipo(det_r).get("REB", 0.0)
    if tot <= 0:
        return 1.0, None
    perdido, quien = 0.0, []
    for k, p in H._prob_no_juega(bajas_r).items():
        a = det_r.get(k)
        r = _resumen(a) if a else None
        if not r or p < 0.3:
            continue
        v = p * r["pres"] * sum(g["REB"] for g in a["juegos"]) / len(a["juegos"])
        perdido += v
        quien.append((v, a["nombre"]))
    f = 1 + min(0.06, 0.35 * perdido / tot)
    if f - 1 < 0.01:
        return 1.0, None
    return f, f"rival sin {_ape(max(quien)[1])}: se espera +{f - 1:.0%} de rebotes para este equipo"


def _confirmados(evento) -> set:
    """Ids de los titulares si ESPN ya publicó el quinteto de este partido; vacío si todavía no."""
    if not evento:
        return set()
    try:
        import nba_jugadores
        return set(nba_jugadores._titulares_confirmados(str(evento)) or [])
    except Exception:  # noqa: BLE001
        return set()


def _fallos(m, lam, p, rng) -> int:
    """Intentos de un tipo de tiro dado que metió `m`: los metidos más los fallados.

    Los fallados se sortean mezclando dos ideas: su volumen habitual (`lam` intentos esperados) y lo que implica haber
    metido `m` con su porcentaje `p` (si metió 6 con 50 %, lo razonable es que haya intentado unos 12)."""
    p = min(max(p, 0.2), 0.95)
    media = 0.5 * lam * (1 - p) + 0.5 * m * (1 - p) / p
    return int(m) + int(rng.poisson(max(media, 0.0)))


def _tiros(pts, t3, minutos, tj, f, rng) -> dict:
    """Reparte los puntos de un jugador en dobles, triples y libres, e inventa los intentos de cada uno.

    Siempre cumple 2 × 2P + 3 × 3P + TL = pts. `t3` = triples sorteados (se recortan si no caben en los puntos).
    Devuelve {'2P': (m, a), '3P': (m, a), 'FT': (m, a), 'FG': (m, a)}."""
    t3 = int(max(min(t3, pts // 3), 0))
    resto = pts - 3 * t3
    r2, rft = tj["p2"] * tj["r2A"], tj["pFT"] * tj["rFTA"]                   # dobles y libres que mete por minuto
    w_ft = rft / max(rft + 2 * r2, 1e-9)                                      # parte de los puntos «no triple» que son libres
    ft = int(rng.binomial(resto, min(max(w_ft, 0.0), 1.0))) if resto > 0 else 0
    if (resto - ft) % 2:                                                      # los dobles valen 2: la paridad tiene que cuadrar
        ft = ft + 1 if ft < resto else ft - 1
    d = (resto - ft) // 2
    a2 = _fallos(d, tj["r2A"] * minutos * f, tj["p2"], rng)
    a3 = _fallos(t3, tj["r3A"] * minutos * f, tj["p3"], rng)
    aft = _fallos(ft, tj["rFTA"] * minutos, tj["pFT"], rng)
    return {"2P": (d, a2), "3P": (t3, a3), "FT": (ft, aft), "FG": (d + t3, a2 + a3)}


def _equipo(det, bajas, fr, f_rit, f_fat, ventaja, pts_eq, rng, H, picks=None, conf=None, riv=None, objetivo_pts=None, extra=None):
    """Simula a un equipo: filas por jugador, totales, quinteto, bajas y líderes. None si faltan datos.

    picks = picks de jugadores de este equipo (se compara cada uno con la simulación) · conf = ids de titulares
    confirmados por ESPN · riv = (plantel del rival, bajas del rival)."""
    p_no = H._prob_no_juega(bajas)
    n_ev = max((a.get("n") or 0 for a in det.values()), default=0)
    info, fuera, ausentes = {}, [], []
    for k, a in det.items():
        r = _resumen(a)
        if not r:
            continue
        pn = p_no.get(k, 0.0)
        if pn >= 0.3 and r["mpg"] >= 15:
            ausentes.append((k, pn, a["nombre"]))
        if pn >= 0.999:
            if r["mpg"] >= 8:                        # baja confirmada con peso en la rotación (aunque lleve semanas fuera)
                est = next((str(b.get("Estado") or "") for b in bajas or []
                            if normalizar(str(b.get("Jugador", ""))) == k), "")
                fuera.append((a["nombre"], est, r["mpg"]))
            continue
        # entra quien jugó hace poco, o quien es duda y suele jugar; el que se fue del equipo no aparece
        if not (r["reciente"] or (pn > 0 and r["pres"] >= 0.3)) or r["mpg"] < 3:
            continue
        info[k] = {**r, "nombre": a["nombre"], "p_no": pn}
    if len(info) < 8:
        return None
    # rival sin rebotedores → algo más de rebotes aquí
    nota_riv = None
    if riv and riv[0]:
        f_rr, nota_riv = _factor_reb_rival(riv[0], riv[1], H)
        fr = {**fr, "REB": fr.get("REB", 1.0) * f_rr}
    # quinteto: el confirmado por ESPN si ya está publicado; si no, quienes más abren los partidos
    ini_c = [k for k in info if conf and info[k]["id"] in conf]
    confirmado = len(ini_c) == 5
    ks = sorted(info, key=lambda x: -info[x]["mpg"])[:_MAX_JUG]
    if confirmado:
        ks += [k for k in ini_c if k not in ks]
        ini = ini_c
    else:
        disp_ini = [k for k in ks if info[k]["p_no"] < 0.5]
        ini = sorted((k for k in disp_ini if info[k]["tit"] >= 0.5), key=lambda x: (-info[x]["tit"], -info[x]["mpg"]))[:5]
        if len(ini) < 5:                               # faltan titulares claros: completa con quienes más juegan
            ini += [k for k in sorted(disp_ini, key=lambda x: -info[x]["mpg"]) if k not in ini][:5 - len(ini)]
    # efecto comprobado de las ausencias de compañeros sobre el rendimiento por minuto de cada uno
    for k in ks:
        info[k]["fx"], info[k]["why_aus"] = _efecto_ausencias(det, k, ausentes, n_ev) if ausentes else ({}, None)
    P, n = len(ks), N_SIM
    mpg = np.array([info[k]["mpg"] for k in ks])
    tit = np.array([k in ini for k in ks])
    pno = np.array([info[k]["p_no"] for k in ks])
    juega = (rng.random((n, P)) >= pno[None, :]).astype(float)
    mins = _minutos(mpg, tit, juega, ventaja, H)       # (n, P, 8)
    tot = mins.sum(axis=2)                             # (n, P)

    def tasa_de(s):
        return np.array([info[k]["tasa"][s] * info[k]["fx"].get(s, 1.0) for k in ks])

    # puntos: el pronóstico del equipo se reparte según ritmo de anotación × minutos (el que tiene la noche buena, más)
    w = tasa_de("PTS")[None, :] * tot * rng.lognormal(-0.045, 0.30, (n, P))
    est = {"PTS": pts_eq[:, None] * w / np.maximum(w.sum(axis=1, keepdims=True), 1e-9)}
    # el resto: tasa por minuto × minutos × rival × ritmo × cansancio, ajustado al total habitual del equipo
    objetivo = _total_equipo(det)
    juego_rel = np.clip(pts_eq / pts_eq.mean(), 0.8, 1.2)[:, None]       # más puntos del equipo → más asistencias y triples
    for s in _OTRAS:
        f = fr.get(s, 1.0) * f_rit * f_fat
        lam = tasa_de(s)[None, :] * tot * f * (juego_rel ** 0.9 if s in ("AST", "3PM") else 1.0)
        base = float(lam.sum(axis=1).mean())
        meta = objetivo.get(s, 0.0) * f
        if base > 0 and meta > 0:
            a = _ABSORBE[s]
            lam = lam * float(np.clip((1 - a) + a * meta / base, 0.8, 1.25))
        lam = lam * rng.gamma(_K_DISP[s], 1 / _K_DISP[s], (n, P))
        est[s] = rng.poisson(lam).astype(float)

    # Partido «típico»: la simulación cuyas cifras se parecen más a lo esperado de todos los jugadores a la vez.
    # Así cada número es un resultado entero y posible (no un promedio con decimales) y el equipo suma bien.
    base_j = juega * (pno < 0.5)[None, :]                       # (n, P) solo cuentan los que se espera que jueguen
    mask = (juega == (pno < 0.5)[None, :].astype(float)).all(axis=1)
    cnt = np.maximum(base_j.sum(axis=0), 1.0)
    dist = np.zeros(n)
    for s_ in ESTADS + ("MIN",):
        x = tot if s_ == "MIN" else est[s_]
        mu_ = (x * base_j).sum(axis=0) / cnt
        sd_ = np.sqrt((((x - mu_) ** 2) * base_j).sum(axis=0) / cnt)
        dist += (((x - mu_) / (sd_ + 0.75)) ** 2 * base_j).sum(axis=1)
    meta_pts = int(round(objetivo_pts if objetivo_pts is not None else float(pts_eq.mean())))
    dist += P * ((pts_eq - meta_pts) / (float(pts_eq.std()) + 1.0)) ** 2     # que el marcador del equipo ya sea parecido
    dist = np.where(mask, dist, np.inf) if mask.any() else dist
    r = int(np.argmin(dist))
    # puntos enteros: reparte EXACTAMENTE el marcador pronosticado entre los jugadores que se muestran
    vis = (juega[:, :].sum(axis=0) >= 30) & (juega[r] > 0)
    pr_ = np.where(vis, est["PTS"][r], 0.0)
    cuota = pr_ / max(float(pr_.sum()), 1e-9) * meta_pts
    pts_int = np.floor(cuota)
    for j_ in np.argsort(-(cuota - pts_int))[:meta_pts - int(pts_int.sum())]:
        pts_int[j_] += 1

    # minutos enteros: cada cuarto suma exactamente 60 (5 jugadores × 12 min) y el partido 240
    Qm = mins[r].reshape(P, 4, 2).sum(axis=2) * vis[:, None]
    Qint = np.zeros((P, 4), dtype=int)
    for c_ in range(4):
        cu = Qm[:, c_] / max(float(Qm[:, c_].sum()), 1e-9) * 60.0
        fl = np.floor(cu)
        for j_ in np.argsort(-(cu - fl))[:60 - int(fl.sum())]:
            fl[j_] += 1
        Qint[:, c_] = fl.astype(int)

    picks_k = {}
    for c in picks or []:
        picks_k.setdefault(c.get("k"), []).append(c)
    filas = []
    for i, k in enumerate(ks):
        disp = juega[:, i] > 0
        if disp.sum() < 30:
            continue
        mi = mins[disp, i, :]
        q = mi.reshape(-1, 4, 2).sum(axis=2).mean(axis=0)
        mu_min = float(tot[disp, i].mean())
        pts, reb, ast = np.round(est["PTS"][disp, i]), est["REB"][disp, i], est["AST"][disp, i]
        dd = float((((pts >= 10).astype(int) + (reb >= 10) + (ast >= 10)) >= 2).mean())
        qi = Qint[i]                                                            # minutos enteros por cuarto
        stats = {}
        for s in ESTADS:
            v = int(pts_int[i]) if s == "PTS" else int(round(float(est[s][r, i])))
            if juega[r, i] == 0:
                v = 0
            if s == "3PM":
                v = min(v, int(pts_int[i]) // 3)         # nadie mete más triples de los que caben en sus puntos
            lo_, hi_ = float(np.percentile(est[s][disp, i], 10)), float(np.percentile(est[s][disp, i], 90))
            stats[s] = (v, min(lo_, v), max(hi_, v))
        # tiros: dobles, triples y libres (metidos / intentados) que cuadran con sus puntos
        tiros = None
        tj = info[k].get("tiro")
        if tj and juega[r, i] > 0:
            tiros = _tiros(int(pts_int[i]), stats["3PM"][0], float(tot[r, i]), tj, f_rit * f_fat, rng)
            t3 = tiros["3P"][0]
            stats["3PM"] = (t3, min(stats["3PM"][1], t3), max(stats["3PM"][2], t3))
        # faltas personales: su ritmo habitual por minuto × los minutos que juega (a las 6 se sale del partido)
        faltas = None
        tpf = info[k].get("tasa_pf")
        if tpf is not None and juega[r, i] > 0:
            sim_pf = np.minimum(rng.poisson(tpf * tot[disp, i]), 6)
            v_pf = int(min(round(tpf * float(tot[r, i])), 6))
            faltas = (v_pf, min(float(np.percentile(sim_pf, 10)), v_pf), max(float(np.percentile(sim_pf, 90)), v_pf))
        if k in ini:
            rol = "Titular"
        elif mu_min >= 18:
            rol = "Rotación"
        elif mu_min >= 9:
            rol = "Banco"
        else:
            rol = "Fondo"
        pj = 1 - info[k]["p_no"]
        pk = [{"stat": c["stat"], "linea": c["linea"], "conf": c["conf"],
               "p": float((est[c["stat"]][disp, i] > c["linea"]).mean()) * pj} for c in picks_k.get(k, [])]
        # líneas sueltas (las que vienen cumpliendo): cuántas veces las supera en la simulación, sin dibujarlas en la tabla
        otras = [{"stat": c["stat"], "linea": c["linea"],
                  "p": float((np.round(est[c["stat"]][disp, i]) > c["linea"]).mean()) * pj} for c in extra or [] if c.get("k") == k]
        fm = info[k]["forma"]
        why = [x for x in (info[k]["why_aus"],
                           f"va {'en alza' if fm[0] > fm[1] else 'a la baja'}: {fm[0]:.1f} pts en sus últimos 5 "
                           f"(promedio {fm[1]:.1f})" if fm else None) if x]
        filas.append({"nombre": info[k]["nombre"], "k": k, "tit": k in ini, "rol": rol, "p_juega": pj,
                      "min": mu_min, "min_t": int(qi.sum()), "q": [int(x) for x in qi], "est": stats, "dd": dd, "picks": pk, "why": why,
                      "tiros": tiros, "faltas": faltas, "otras": otras,
                      "forma": None if not fm else ("alza" if fm[0] > fm[1] else "baja")})
    if len(filas) < 8:
        return None
    filas.sort(key=lambda f: (not f["tit"], -f["min"]))
    activos = [f for f in filas if f["p_juega"] >= 0.5]
    lid = {s: max(activos, key=lambda f: f["est"][s][0]) for s in ESTADS} if activos else {}
    con_tiros = [f["tiros"] for f in filas if f.get("tiros")]
    tiros_eq = ({k_: (sum(t[k_][0] for t in con_tiros), sum(t[k_][1] for t in con_tiros)) for k_ in ("FG", "2P", "3P", "FT")}
                if len(con_tiros) >= 5 else None)
    return {"filas": filas, "ini": [info[k]["nombre"] for k in ini], "confirmado": confirmado, "nota_riv": nota_riv,
            "tot": {**{s: float(sum(f["est"][s][0] for f in filas)) for s in ESTADS},
                    "MIN": float(sum(f["min_t"] for f in filas)),
                    "FAL": float(sum(f["faltas"][0] for f in filas if f.get("faltas")))},
            "tiros": tiros_eq,
            "rot": sum(1 for f in activos if f["min"] >= 10),
            "fuera": sorted(fuera, key=lambda x: -x[2])[:4],
            "lid": {s: (f["nombre"], f["est"][s][0]) for s, f in lid.items()}}


def simular(pr, rl, rv, semilla="", evento=None) -> dict | None:
    """Simulación de jugadores del partido; `pr` es el pronóstico ya anclado al mercado. None si faltan datos.

    `evento` = id del partido en ESPN (sirve para leer el quinteto confirmado cuando ya está publicado)."""
    sl, sv = pr.get("sj_l"), pr.get("sj_v")
    if not sl or not sv:
        return None
    H = _hoy()
    rng = np.random.default_rng(zlib.crc32(f"sj|{rl}|{rv}|{semilla}".encode()))
    lead, pts_l, pts_v = _marcadores(pr, rng, H)
    rit = pr.get("ritmo") or {}
    conf = _confirmados(evento)
    eq_l = _equipo(sl, pr.get("raw_bajas_l"), pr.get("fr_l") or {}, rit.get("f_l", 1.0), pr.get("ff_l", 1.0),
                   lead, pts_l, rng, H, pr.get("picks_l"), conf, (sv, pr.get("raw_bajas_v")), pr.get("pts_l"), pr.get("rachas_l"))
    eq_v = _equipo(sv, pr.get("raw_bajas_v"), pr.get("fr_v") or {}, rit.get("f_v", 1.0), pr.get("ff_v", 1.0),
                   -lead, pts_v, rng, H, pr.get("picks_v"), conf, (sl, pr.get("raw_bajas_l")), pr.get("pts_v"), pr.get("rachas_v"))
    if not eq_l or not eq_v:
        return None
    eq_l["pts"], eq_v["pts"] = eq_l["tot"]["PTS"], eq_v["tot"]["PTS"]
    return {"equipos": {rl: eq_l, rv: eq_v}, "n": N_SIM}


# --- Dibujo -------------------------------------------------------------------------------------------------------
def _celda(e, top, linea=None) -> str:
    """Celda de una estadística: cifra del partido típico, rango central y, si hay pick, su línea con ✓ (la supera) o ✗."""
    mu, lo, hi = e
    rango = f"{lo:.0f}–{hi:.0f}" if round(lo) != round(hi) else f"{lo:.0f}"
    ln = ""
    if linea is not None:
        ln = f'<i class="sj-ln {"si" if mu > linea else "no"}">🎯 {linea:.1f} {"✓" if mu > linea else "✗"}</i>'
    return f'<td class="sj-v{" top" if top else ""}{" sj-pkc" if linea is not None else ""}"><b>{mu:.0f}</b><small>{rango}</small>{ln}</td>'


def _celda_tiro(t, linea=None, ini=False) -> str:
    """Celda de tiros «metidos/intentados» con el % de acierto; el 3P puede llevar la línea de un pick de triples."""
    cls = "sj-sh" + (" ini" if ini else "") + (" sj-pkc" if linea is not None else "")
    if not t or not t[1]:
        if t and linea is not None:
            return f'<td class="{cls}"><b>{t[0]}<i>/</i>{t[1]}</b><small>—</small><i class="sj-ln no">🎯 {linea:.1f} ✗</i></td>'
        return f'<td class="{cls} vac"><b>{t[0]}<i>/</i>{t[1]}</b><small>—</small></td>' if t else f'<td class="{cls} vac">—</td>'
    m, a = t
    ln = ""
    if linea is not None:
        ln = f'<i class="sj-ln {"si" if m > linea else "no"}">🎯 {linea:.1f} {"✓" if m > linea else "✗"}</i>'
    return f'<td class="{cls}"><b>{m}<i>/</i>{a}</b><small>{m / a:.0%}</small>{ln}</td>'


def _celda_falta(e) -> str:
    """Celda de faltas personales: cifra del partido típico y su rango; en rojo desde 5 (cerca de la eliminación)."""
    if not e:
        return '<td class="sj-v vac">—</td>'
    mu, lo, hi = e
    rango = f"{lo:.0f}–{hi:.0f}" if round(lo) != round(hi) else f"{lo:.0f}"
    return f'<td class="sj-v{" sj-f5" if mu >= 5 else ""}"><b>{mu}</b><small>{rango}</small></td>'


def _celda_q(m, ini=False) -> str:
    a = min(m / 12.0, 1.0) * 0.5 + 0.04            # más minutos en el cuarto, más intenso
    return f'<td class="sj-qc{" ini" if ini else ""}"><span style="background:rgba(79,70,229,{a:.2f})">{m:.0f}</span></td>'


def _fila(f, fotos, tops, H, hay, hf=False) -> str:
    cara = H._cara(f["nombre"], fotos.get(f["k"]))
    pill = f'<span class="sj-r {f["rol"][:3].lower()}">{f["rol"]}</span>'
    forma = ""
    if f.get("forma"):
        forma = ('<span class="sj-r alza">▲ en alza</span>' if f["forma"] == "alza" else '<span class="sj-r baja">▼ a la baja</span>')
    duda = (f'<span class="sj-r duda" title="Probabilidad de jugar según su estado">⚠ juega {f["p_juega"]:.0%}</span>'
            if f["p_juega"] < 0.995 else "")
    dd = f'<span class="sj-r dd" title="Probabilidad de doble-doble">DD {f["dd"]:.0%}</span>' if f["dd"] >= 0.25 else ""
    pks = ""
    for c in f.get("picks") or []:
        cl = "g" if c["p"] >= c["conf"] - 0.07 else "a" if c["p"] >= c["conf"] - 0.15 else "r"
        pks += (f'<span class="sj-pk {cl}" title="Pick: {c["conf"]:.0%} · simulación: {c["p"]:.0%}">🎯 Más de {c["linea"]:.1f} '
                f'{ETQ[c["stat"]]} · sim {c["p"]:.0%} <em>(pick {c["conf"]:.0%})</em></span>')
    lineas = {c["stat"]: c["linea"] for c in f.get("picks") or []}
    why = "".join(f'<span class="sj-why">{_e(x)}</span>' for x in f.get("why") or [])
    cols = _COLS if hay else ESTADS
    celdas = "".join(_celda(f["est"][s], tops.get(s) == f["nombre"], lineas.get(s)) for s in cols)
    if hf:
        celdas += _celda_falta(f.get("faltas"))
    if hay:
        t = f.get("tiros") or {}
        celdas += (_celda_tiro(t.get("FG"), ini=True) + _celda_tiro(t.get("2P"))
                   + _celda_tiro(t.get("3P"), lineas.get("3PM")) + _celda_tiro(t.get("FT")))
    qs = "".join(_celda_q(x, ini=(i == 0)) for i, x in enumerate(f["q"]))
    return (f'<tr class="{"tit" if f["tit"] else "ban"}"><td class="n"><div class="sj-j">{cara}'
            f'<span class="sj-nm"><b>{_e(f["nombre"])}</b><span class="sj-tags">{pill}{forma}{duda}{dd}</span>{pks}{why}</span></div></td>'
            f'<td class="sj-m"><b>{f["min_t"]}</b><div class="sj-bar"><i style="width:{min(f["min_t"] / 40, 1) * 100:.0f}%"></i></div></td>'
            f'{celdas}{qs}</tr>')


def _tot_tiro(t, ini=False) -> str:
    cls = "sj-sh" + (" ini" if ini else "")
    if not t:
        return f'<td class="{cls} vac">—</td>'
    m, a = t
    return f'<td class="{cls}"><b>{m}<i>/</i>{a}</b><small>{(m / a if a else 0):.0%}</small></td>'


def _bloque_equipo(ab, eq, tid, logos, H) -> str:
    try:
        fotos = H._fotos_plantel(tid) if tid else {}
    except Exception:  # noqa: BLE001
        fotos = {}
    color = H._colores_equipo({"abrev": ab, "nombre": ab})[0]
    tops = {s: v[0] for s, v in eq["lid"].items()}
    ini = ", ".join(_e(x.split()[-1]) for x in eq["ini"])
    tot = eq["tot"]
    tt = eq.get("tiros")                                     # los partidos guardados antes de esta versión no lo traen
    hay = bool(tt) and any(f.get("tiros") for f in eq["filas"])
    hf = any(f.get("faltas") for f in eq["filas"])           # columna de faltas (los partidos guardados antes no la traen)
    chips = []
    if hay:
        chips += [("TC", f'{tt["FG"][0]}/{tt["FG"][1]}'), ("3P", f'{tt["3P"][0]}/{tt["3P"][1]}'), ("TL", f'{tt["FT"][0]}/{tt["FT"][1]}')]
    else:
        chips.append(("3P", f'{tot["3PM"]:.0f}'))
    chips += [(ETQ[s], f"{tot[s]:.0f}") for s in ("REB", "AST", "STL", "BLK")]
    chips_tot = "".join(f'<span class="sj-ct"><small>{k}</small><b>{v}</b></span>' for k, v in chips)
    lid = "".join(f'<span class="sj-ld"><small>{ETQ[s]}</small>{_e(nom.split()[-1])} <b>{v:.0f}</b></span>'
                  for s, (nom, v) in eq["lid"].items())
    logo = str((logos or {}).get(str(tid), ""))
    if logo.startswith("https://") and not any(c in logo for c in "\"'()<> \\"):
        esc = f'<span class="sj-esc"><img src="{_e(logo)}" alt="{_e(ab)}"></span>'
    else:
        esc = f'<span class="sj-esc sj-sin">{_e(ab[:3])}</span>'
    ncol = 2 + (len(_COLS) if hay else len(ESTADS)) + (4 if hay else 0) + (1 if hf else 0) + 4
    filas, sep = [], None
    for f in eq["filas"]:
        grupo = "Titulares" + (" · confirmados por ESPN" if eq.get("confirmado") else " · quinteto probable") if f["tit"] else "Banco y rotación"
        if grupo != sep:
            filas.append(f'<tr class="sep"><td colspan="{ncol}">{grupo}</td></tr>')
            sep = grupo
        filas.append(_fila(f, fotos, tops, H, hay, hf))
    cols = _COLS if hay else ESTADS
    pie = "".join(f'<td class="sj-v"><b>{(eq["pts"] if s == "PTS" else tot[s]):.0f}</b></td>' for s in cols)
    if hf:
        pie += f'<td class="sj-v"><b>{tot.get("FAL", 0):.0f}</b></td>'
    if hay:
        pie += _tot_tiro(tt["FG"], True) + _tot_tiro(tt["2P"]) + _tot_tiro(tt["3P"]) + _tot_tiro(tt["FT"])
    avisos = ""
    if eq["fuera"]:
        avisos += ('<div class="sj-fu"><b>Fuera:</b> ' + " · ".join(
            f'{_e(n)}{f" <em>({_e(e)})</em>" if e else ""}' for n, e, _ in eq["fuera"]) +
            ' — sus minutos y tiros ya se repartieron entre los que juegan.</div>')
    if eq.get("nota_riv"):
        avisos += f'<div class="sj-fu sj-ok">{_e(eq["nota_riv"])}</div>'
    cab2 = ""
    if hay:
        cab2 = ('<th colspan="4" class="g2">Tiros · metidos / intentados</th>')
    cab_main = "".join(f'<th rowspan="2">{ETQ[s]}</th>' for s in cols)
    if hf:
        cab_main += '<th rowspan="2" title="Faltas personales (a las 6 el jugador sale del partido)">FAL</th>'
    sub_tiros = ('<th class="g2 ini">TC</th><th class="g2">2P</th><th class="g2">3P</th><th class="g2">TL</th>' if hay else "")
    return (f'<details class="sj-eq" style="--c:{color}"><summary title="{_e(ab)}">{esc}</summary>'
            f'<div class="sj-h"><div class="sj-ht"><b>{_e(ab)}</b>'
            f'<span>{"Quinteto confirmado" if eq.get("confirmado") else "Quinteto probable"}: {ini}</span>'
            f'<span>Rotación de {eq["rot"]} jugadores (10+ min)</span></div>'
            f'<div class="sj-tt">{chips_tot}</div></div><div class="sj-lds">{lid}</div>{avisos}'
            f'<div class="sj-w"><table class="sj-t"><thead><tr><th rowspan="2" class="n">Jugador</th><th rowspan="2">MIN</th>'
            f'{cab_main}{cab2}'
            '<th colspan="4" class="g ini">Minutos por cuarto</th></tr><tr>' + sub_tiros + '<th class="g ini">1.º</th><th class="g">2.º</th>'
            '<th class="g">3.º</th><th class="g">4.º</th></tr></thead><tbody>' + "".join(filas) +
            f'<tr class="tot"><td class="n">Total proyectado del equipo</td><td class="sj-m"><b>{tot["MIN"]:.0f}</b></td>{pie}'
            '<td colspan="4"></td></tr></tbody></table></div></details>')


def html(rl, rv, pr, ids=None, logos=None, abierto=True) -> str:
    """Bloque «Simulación de jugadores y rotaciones» de la tarjeta; '' si no hay simulación."""
    sim = pr.get("sim_jug")
    if not sim:
        return ""
    H = _hoy()
    ids, logos = ids or {}, logos or {}
    cuerpo = "".join(_bloque_equipo(ab, sim["equipos"][ab], ids.get(ab), logos, H) for ab in (rl, rv) if ab in sim["equipos"])
    leyenda = ('<div class="sj-lg"><span><i class="lg-top"></i>Fondo azul: líder del equipo en esa estadística</span>'
               '<span><i class="lg-pk"></i>Recuadro dorado: la estadística de tu pick; muestra la línea y si el partido simulado la supera (✓) o no (✗)</span>'
               '<span><i class="lg-q"></i>Minutos por cuarto: más intenso = juega más</span></div>')
    nota = (f'Simulación de {sim["n"]:,} partidos. Cada cifra es el resultado de un partido típico simulado (el que más se parece a lo esperado de todos), '
            f'en números enteros; debajo, el rango central (80 % de los casos). Parte de su rendimiento por minuto y sus minutos recientes (los últimos 5 partidos '
            f'corrigen la media), del quinteto (confirmado por ESPN cuando ya se publicó), de las bajas según su estado (con lo que '
            f'cada compañero rindió de verdad sin ellos), del rival (defensa y lesionados), el ritmo y el cansancio, y de que una '
            f'ventaja grande manda a los titulares al banco. Los puntos suman el pronóstico de cada equipo. '
            f'Los tiros salen del volumen y el % de acierto reciente de cada jugador (TC = tiros de campo, 2P = dobles, 3P = triples, '
            f'TL = tiros libres) y siempre cuadran con sus puntos: 2 × 2P + 3 × 3P + TL = PTS. '
            f'🎯 = tu pick: la simulación recalcula su probabilidad y la compara con la del pick. ROB = robos, TAP = tapones, FAL = faltas personales (a las 6 se sale), DD = doble-doble. '
            f'Es una estimación, no una certeza.')
    return f'<div class="sj-body"><div class="sj-pick">{cuerpo}</div>{leyenda}<div class="sj-f">{nota}</div></div>'


CSS = """
.sj-body{display:flex;flex-direction:column;gap:14px;padding:14px;background:#eaeff6}
.sj-pick{display:flex;flex-direction:column;gap:10px}
.sj-eq>summary{display:flex;align-items:center;justify-content:space-between;gap:12px;cursor:pointer;list-style:none;user-select:none;padding:10px 16px;
  background:linear-gradient(180deg,color-mix(in srgb,var(--c,#6366f1) 9%,#fff),#fff);transition:background .15s}
.sj-eq>summary::-webkit-details-marker{display:none}
.sj-eq>summary:hover{background:color-mix(in srgb,var(--c,#6366f1) 16%,#fff)}
.sj-eq>summary::after{content:'▾';color:#64748b;font-size:.9rem;transition:transform .2s}
.sj-eq[open]>summary{border-bottom:1px solid #e2e8f0}
.sj-eq[open]>summary::after{transform:rotate(180deg)}
.sj-esc{display:inline-flex;align-items:center;justify-content:center;width:44px;height:44px;flex:none}
.sj-esc img{display:block !important;width:100% !important;height:100% !important;max-width:100% !important;margin:0 !important;border-radius:0 !important;object-fit:contain !important}
.sj-esc.sj-sin{font-size:.8rem;font-weight:800;letter-spacing:.05em;color:#0f172a}
.sj-eq{background:#fff;border:1px solid #cbd5e1;border-top:4px solid var(--c,#6366f1);border-radius:14px;overflow:hidden;
  box-shadow:0 1px 2px rgba(15,23,42,.06),0 10px 22px -12px rgba(15,23,42,.28)}
.sj-h{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:13px 16px 10px;background:#fff;
  background:linear-gradient(180deg,color-mix(in srgb,var(--c,#6366f1) 9%,#fff),#fff)}
.sj-ht{display:flex;flex-direction:column;line-height:1.35;min-width:0}
.sj-ht b{font-size:1.05rem;font-weight:800;letter-spacing:.05em;color:#0f172a}
.sj-ht span{font-size:.7rem;color:#64748b}
.sj-tt{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}
.sj-ct{display:flex;flex-direction:column;align-items:center;min-width:46px;padding:4px 9px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0}
.sj-ct small{font-size:.54rem;font-weight:800;letter-spacing:.08em;color:#64748b}
.sj-ct b{font-size:.84rem;color:#0f172a;font-variant-numeric:tabular-nums;white-space:nowrap}
.sj-lds{display:flex;flex-wrap:wrap;gap:6px;padding:0 16px 12px}
.sj-ld{display:inline-flex;align-items:center;gap:5px;padding:2px 10px 2px 3px;border-radius:99px;font-size:.68rem;color:#334155;background:#eef2ff;border:1px solid #c7d2fe}
.sj-ld small{padding:1px 6px;border-radius:99px;background:#4f46e5;color:#fff;font-size:.54rem;font-weight:800;letter-spacing:.06em}
.sj-ld b{color:#3730a3;font-variant-numeric:tabular-nums}
.sj-fu{margin:0 16px 10px;padding:6px 11px;border-radius:10px;font-size:.7rem;line-height:1.45;color:#991b1b;background:#fef2f2;border:1px solid #fecaca}
.sj-fu em{font-style:normal;opacity:.8}
.sj-fu.sj-ok{color:#1e3a8a;background:#eff6ff;border-color:#bfdbfe}
.sj-w{overflow-x:auto;border-top:1px solid #e2e8f0}
.sj-t{width:100%;min-width:0;table-layout:auto;border-collapse:separate;border-spacing:0;font-size:.72rem;font-variant-numeric:tabular-nums;color:#334155}
.sj-t th{padding:8px 3px;background:#f1f5f9;border-bottom:1px solid #cbd5e1;font-size:.6rem;font-weight:800;letter-spacing:.07em;
  text-transform:uppercase;color:#475569;text-align:center;white-space:nowrap}
.sj-t th.n,.sj-t td.n{text-align:left;padding-left:12px;padding-right:6px;width:26%;min-width:170px}
.sj-t th.n{background:#f1f5f9}
.sj-t td.n{background:#fff}
.sj-t th.g{background:#e0e7ff;color:#3730a3;border-bottom:1px solid #c7d2fe}
.sj-t th.g2{background:#fff1e0;color:#9a3412;border-bottom:1px solid #fed7aa}
.sj-t th.ini,.sj-t td.ini{border-left:1px solid #cbd5e1}
.sj-t td{padding:7px 3px;border-top:1px solid #eef2f7;text-align:center;vertical-align:middle;background:#fff}
.sj-t tr.ban td,.sj-t tr.ban td.n{background:#fbfcfe}
.sj-t tbody tr:hover td{background:#f5f7ff}
.sj-t tbody tr:hover td.n{background:#f5f7ff}
.sj-t tr.sep td{padding:5px 16px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:.58rem;font-weight:800;letter-spacing:.09em;text-transform:uppercase;color:#94a3b8;text-align:left}
.sj-t tr.tot td{background:#f1f5f9;border-top:2px solid #cbd5e1;font-weight:700}
.sj-t tr.tot td.n{background:#f1f5f9;font-size:.66rem;letter-spacing:.04em;text-transform:uppercase;color:#475569}
.sj-j{display:flex;align-items:center;gap:10px;min-width:0}
.sj-nm{display:flex;flex-direction:column;gap:3px;min-width:0}
.sj-nm b{font-size:.8rem;color:#0f172a;white-space:nowrap}
.sj-tags{display:flex;flex-wrap:wrap;gap:4px}
.sj-r{padding:0 7px;border-radius:99px;font-size:.58rem;font-weight:700;letter-spacing:.03em;border:1px solid #cbd5e1;background:#f1f5f9;color:#475569;white-space:nowrap}
.sj-r.tit{background:#e0e7ff;border-color:#c7d2fe;color:#3730a3}
.sj-r.rot{background:#ecfdf5;border-color:#a7f3d0;color:#047857}
.sj-r.duda{background:#fffbeb;border-color:#fde68a;color:#b45309}
.sj-r.dd{background:#fdf4ff;border-color:#f0abfc;color:#a21caf}
.sj-r.alza{background:#ecfdf5;border-color:#a7f3d0;color:#047857}
.sj-r.baja{background:#fef2f2;border-color:#fecaca;color:#b91c1c}
.sj-m b{font-size:.86rem;color:#0f172a}
.sj-bar{height:4px;margin:4px auto 0;width:44px;border-radius:99px;background:#e2e8f0;overflow:hidden}
.sj-bar i{display:block;height:100%;background:linear-gradient(90deg,#6366f1,#818cf8)}
.sj-v b,.sj-sh b{display:block;font-size:.88rem;color:#0f172a;line-height:1.15}
.sj-v small,.sj-sh small{display:block;font-size:.58rem;color:#94a3b8;line-height:1.3}
.sj-sh b i{font-style:normal;color:#94a3b8;font-weight:600;margin:0 1px}
.sj-sh.vac,.sj-sh.vac b{color:#cbd5e1}
.sj-t td.sj-v.top{background:#eef2ff}
.sj-t td.sj-v.top b{color:#3730a3}
.sj-t td.sj-f5{background:#fef2f2}
.sj-t td.sj-f5 b{color:#b91c1c}
.sj-t td.vac{color:#cbd5e1}
.sj-qc span{display:inline-block;min-width:24px;padding:3px 0;border-radius:6px;font-size:.68rem;font-weight:700;color:#1e1b4b}
.sj-pk{align-self:flex-start;padding:1px 8px;border-radius:8px;font-size:.62rem;font-weight:700;border:1px solid #cbd5e1;background:#f8fafc;color:#334155;white-space:normal;line-height:1.35}
.sj-pk em{font-style:normal;font-weight:600;opacity:.75}
.sj-pk.g{background:#ecfdf5;border-color:#86efac;color:#047857}
.sj-pk.a{background:#fffbeb;border-color:#fde68a;color:#b45309}
.sj-pk.r{background:#fef2f2;border-color:#fca5a5;color:#b91c1c}
.sj-why{font-size:.6rem;line-height:1.3;color:#64748b;font-style:italic}
.sj-t td.sj-pkc{background:#fffbeb;box-shadow:inset 0 0 0 2px #f5b83d;border-radius:0}
.sj-ln{display:block;margin-top:1px;font-style:normal;font-size:.54rem;font-weight:800;letter-spacing:.02em;white-space:nowrap}
.sj-ln.si{color:#047857}
.sj-ln.no{color:#b45309}
.sj-lg{display:flex;flex-wrap:wrap;gap:6px 18px;padding:2px 4px 0;font-size:.66rem;color:#475569}
.sj-lg span{display:inline-flex;align-items:center;gap:6px}
.sj-lg i{display:inline-block;width:14px;height:14px;border-radius:4px;flex:none}
.sj-lg .lg-top{background:#eef2ff;border:1px solid #c7d2fe}
.sj-lg .lg-pk{background:#fffbeb;box-shadow:inset 0 0 0 2px #f5b83d}
.sj-lg .lg-q{background:rgba(79,70,229,.35)}
.sj-f{font-size:.66rem;line-height:1.5;color:#64748b}
"""
