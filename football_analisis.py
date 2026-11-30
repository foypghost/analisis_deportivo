"""Fútbol · análisis completo de cada próximo partido, con el mismo diseño que la tarjeta de la NBA (nba_hoy.py).

    pronóstico → 4 recuadros (hándicap · favorito · total · mejores picks de jugadores) → desplegables:
    contexto del partido · jugadores en foco · bajas y regresos · emparejamientos probables · picks más seguros ·
    simulación de jugadores y rotaciones

Lo usa football_proximos.py. El estilo y las piezas visuales salen de nba_hoy.py, así las dos secciones se ven igual.
Los cálculos son propios del fútbol (modelo de Poisson, con empate). Si un dato no existe, la tarjeta lo dice: no se inventa.
"""
import math
from html import escape as _e

import pandas as pd

import football_lineas as fl
import football_recientes as fr
import nba_cuotas
import nba_hoy as nh
from common import ZONA

# --- Ajustes ---------------------------------------------------------------------------------------------------------
_CUOTA_MIN, _CUOTA_MAX = 1.40, 2.20   # rango de cuota estimada de los picks del partido
_COMISION = 1.05                      # margen habitual de la casa
_P_MIN_PICK = 0.52                    # con menos probabilidad no se ofrece pick
_HIST_N, _HIST_MIN, _HIST_PRIOR = 20, 8, 20
_HIST_DECAY, _HIST_SEDE, _HIST_TOPE = 0.94, 1.4, 0.10
_PESO_MERCADO = 0.5                   # mezcla modelo / casas (solo si ESPN publica las cuotas)
_MAX_DESVIO_TOTAL = 0.9               # goles: si el modelo se aleja más que esto de las casas, no hay pick de total
_FAV_P_MIN, _FAV_DISC_MAX = 0.60, 0.08
_FAV_SORPRESA = 0.22                  # el favorito se descarta si el rival gana con esta probabilidad o más
_FAV_FORMA_MIN = -0.8                 # goles de diferencia por partido (últimos 5 contra su promedio)
_MJ_MAX, _MJ_MIN = 4, 0.60
_VENTANA_J = 12                        # igual que _N_PARTIDOS_J en football_proximos
_ROTACION_N = 6                       # partidos que se miran para saber quién viene siendo titular
_MIN_SIN = 3                          # partidos mínimos sin un jugador para sacar conclusiones
_VALOR = 1.06                         # «conviene desde» = cuota justa + 6 % de margen a tu favor


# ---------------------------------------------------------------------------
# Probabilidades
# ---------------------------------------------------------------------------
def _matriz(ll, lv, tope=10):
    def pmf(lam):
        p = [math.exp(-lam)]
        for i in range(1, tope + 1):
            p.append(p[-1] * lam / i)
        return p
    a, b = pmf(ll), pmf(lv)
    m = [[x * y for y in b] for x in a]
    s = sum(map(sum, m))
    return [[x / s for x in f] for f in m]


def _suma(m, cond):
    return sum(p for i, f in enumerate(m) for j, p in enumerate(f) if cond(i, j))


def _p_cubre(m, h, local):
    """Hándicap con línea terminada en .5 (no hay «push»)."""
    return _suma(m, lambda i, j: ((i - j) if local else (j - i)) + h > 0)


def _p_mas(m, x):
    return _suma(m, lambda i, j: i + j > x)


def _uno_x_dos(m):
    pl, pv = _suma(m, lambda i, j: i > j), _suma(m, lambda i, j: i < j)
    return pl, 1 - pl - pv, pv


def _biseccion(f, lo, hi, objetivo, n=40):
    """x en [lo, hi] con f(x) = objetivo, para f creciente."""
    for _ in range(n):
        mid = (lo + hi) / 2
        if f(mid) < objetivo:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _total_mercado(linea, cuotas):
    """Goles que esperan las casas, deducidos de la línea Y sus cuotas (la línea sola no es un promedio). None sin cuotas."""
    o, u = (cuotas or {}).get("over"), (cuotas or {}).get("under")
    if not linea or not o or not u or abs(linea * 2 % 2 - 1) > 1e-9:
        return None
    p = (1 / o) / (1 / o + 1 / u)
    return _biseccion(lambda t: _p_mas(_matriz(t / 2, t / 2), linea), 0.3, 7.0, p)


def _margen_mercado(total, cuotas):
    """Diferencia de goles (local − visita) que reflejan las cuotas 1X2. None sin las dos cuotas de ganador."""
    ml = (cuotas or {}).get("ml") or {}
    cl, cv, ce = ml.get("local"), ml.get("visita"), ml.get("empate")
    if not (cl and cv and ce):
        return None
    inv = [1 / cl, 1 / ce, 1 / cv]
    objetivo = (inv[0] - inv[2]) / sum(inv)

    def dif(s):
        pl, _, pv = _uno_x_dos(_matriz(max((total + s) / 2, 0.05), max((total - s) / 2, 0.05)))
        return pl - pv
    return _biseccion(dif, -total + 0.1, total - 0.1, objetivo)


def anclar(pr, p):
    """Mezcla el modelo con las casas cuando ESPN publica cuotas. Guarda también el modelo puro para compararlo."""
    cuotas = p.get("cuotas") or {}
    pr.update(m_modelo=pr["m"], total_modelo=pr["total"], ll_modelo=pr["ll"], lv_modelo=pr["lv"])
    tm = _total_mercado(p.get("linea_total"), cuotas)
    total = pr["total"] if tm is None else (1 - _PESO_MERCADO) * pr["total"] + _PESO_MERCADO * tm
    mm = _margen_mercado(tm if tm is not None else pr["total"], cuotas)
    margen = pr["margen"] if mm is None else (1 - _PESO_MERCADO) * pr["margen"] + _PESO_MERCADO * mm
    ll, lv = max((total + margen) / 2, 0.15), max((total - margen) / 2, 0.15)
    pr.update(total_mercado=tm, margen_mercado=mm, ll=ll, lv=lv, total=ll + lv, margen=ll - lv, m=_matriz(ll, lv))
    pr["p_l"], pr["p_x"], pr["p_v"] = _uno_x_dos(pr["m"])
    pr["btts"] = _suma(pr["m"], lambda i, j: i > 0 and j > 0)
    pr["m_casas"] = None
    if tm is not None or mm is not None:
        t_ = tm if tm is not None else pr["total_modelo"]
        s_ = mm if mm is not None else pr["ll_modelo"] - pr["lv_modelo"]
        pr["m_casas"] = _matriz(max((t_ + s_) / 2, 0.15), max((t_ - s_) / 2, 0.15))
    return pr


def _cuota_est(pr, fn):
    """Cuota estimada: desde la probabilidad de las casas si hay cuotas; si no, desde el modelo."""
    return 1 / (max(fn(pr["m_casas"] or pr["m"]), 0.01) * _COMISION)


# ---------------------------------------------------------------------------
# Historial de cada equipo (liga cargada)
# ---------------------------------------------------------------------------
def _val(r, col):
    v = r.get(col)
    return None if v is None or pd.isna(v) else float(v)


def filas_equipo(t, nombre, n=_HIST_N):
    d = t[t.Equipo == nombre].dropna(subset=["GF", "GC"]).sort_values("Date").tail(n)
    return d.to_dict("records")


def cara_a_cara(t, nom_l, nom_v, n=10):
    d = t[(t.Equipo == nom_l) & (t.Rival == nom_v)].dropna(subset=["GF", "GC"]).sort_values("Date", ascending=False).head(n)
    return d.to_dict("records")


def _fecha(r):
    f = r.get("Date")
    return f"{f:%d/%m/%y}" if f is not None and not pd.isna(f) else ""


def _detalle(filas, texto):
    """Partidos donde la línea falló, en el formato del desplegable de la tarjeta (fecha, resultado, rival, id, ¿en casa?)."""
    return [(_fecha(r), texto(r), str(r.get("Rival", ""))[:14], "", r.get("Condicion") == "Local") for r in reversed(filas)]


def _tasa(filas, cumple, casa_hoy):
    """(tasa ponderada, peso, aciertos, partidos): lo reciente y la misma sede de hoy pesan más."""
    if not filas:
        return None, 0, 0, 0
    n, sw, sk = len(filas), 0.0, 0.0
    for i, r in enumerate(filas):
        w = _HIST_DECAY ** (n - 1 - i) * (_HIST_SEDE if (r.get("Condicion") == "Local") == casa_hoy else 1.0)
        sw += w
        sk += w * cumple(r)
    return sk / sw, n, sum(cumple(r) for r in filas), n


def _mezclar(p_mod, partes):
    """Mezcla la probabilidad del modelo con las tasas del historial; el historial no la mueve más de ±10 %."""
    vals = [(w * tasa + _HIST_PRIOR * p_mod) / (w + _HIST_PRIOR) for tasa, w in partes]
    p = sum(vals) / len(vals) if vals else p_mod
    disc = bool(vals) and abs(p - p_mod) > _HIST_TOPE
    return max(0.05, min(0.95, max(p_mod - _HIST_TOPE, min(p_mod + _HIST_TOPE, p)))), disc


def _etiqueta(p, disc=False):
    if p >= 0.66 and not disc:
        return ("Alta", "alta")
    return ("Media", "media") if p >= 0.58 else ("Baja", "baja")


def _dif(r):
    return r["GF"] - r["GC"]


def _cand_handicap(pr, ab, rival, local):
    """La línea más fácil de este lado cuya cuota estimada entra en el rango, mezclada con el historial. None si no hay."""
    for h in (2.5, 1.5, 0.5, -0.5, -1.5, -2.5):
        cuota = _cuota_est(pr, lambda m: _p_cubre(m, h, local))
        if cuota < _CUOTA_MIN:
            continue
        if cuota > _CUOTA_MAX:
            return None
        p_mod = _p_cubre(pr["m"], h, local)
        mias, suyas = (pr["h_l"], pr["h_v"]) if local else (pr["h_v"], pr["h_l"])
        partes, filas = [], []
        for hist, cumple, casa, titulo in ((mias, lambda r: _dif(r) + h > 0, local, f"{ab} cubrió {h:+g}"),
                                           (suyas, lambda r: -_dif(r) + h > 0, not local, f"{rival} dejó cubrir")):
            tasa, w, k, n = _tasa(hist, cumple, casa)
            if n >= _HIST_MIN:
                partes.append((tasa, w))
                filas.append((titulo, f"{k} de {n}", _detalle([r for r in hist if not cumple(r)], lambda r: f'{r["GF"]:.0f}-{r["GC"]:.0f}')))
        if pr["h2h"]:
            signo = 1 if local else -1
            ok = [signo * _dif(r) + h > 0 for r in pr["h2h"]]
            fallos = [r for r, bien in zip(pr["h2h"], ok) if not bien]
            det = [(_fecha(r), f'{(r["GF"] if local else r["GC"]):.0f}-{(r["GC"] if local else r["GF"]):.0f}', rival, "",
                    (r.get("Condicion") == "Local") == local) for r in fallos]
            filas.append((f"Cara a cara · {ab} {h:+g}", f"{sum(ok)} de {len(ok)}", det))
            if fallos:
                peor = min(signo * _dif(r) for r in fallos)
                filas.append(("Peor derrota", f"por {abs(peor):.0f} gol{'es' if peor < -1 else ''}" if peor < 0 else "ninguna"))
        p, disc = _mezclar(p_mod, partes)
        return {"ab": ab, "v": h, "p": p, "p_modelo": p_mod, "cuota": cuota, "filas": filas, "etq": _etiqueta(p, disc), "local": local,
                "p_puro": _p_cubre(pr["m_modelo"], h, local)}
    return None


def prob_total(pr, x, mas):
    """«Más/menos de x goles», modelo + historial como en el pick: (probabilidad, récord local, récord visita)."""
    p_mod = _p_mas(pr["m"], x) if mas else 1 - _p_mas(pr["m"], x)
    cumple = (lambda r: r["GF"] + r["GC"] > x) if mas else (lambda r: r["GF"] + r["GC"] < x)
    partes, recs = [], []
    for hist, casa in ((pr["h_l"], True), (pr["h_v"], False)):
        tasa, w, k, n = _tasa(hist, cumple, casa)
        if n >= _HIST_MIN:
            partes.append((tasa, w))
        recs.append((k, n) if n else None)
    return _mezclar(p_mod, partes)[0], recs[0], recs[1]


def _forma_dif(filas):
    """Últimos 5: diferencia de goles media menos la de toda la ventana."""
    if len(filas) < 8:
        return None
    return sum(map(_dif, filas[-5:])) / 5 - sum(map(_dif, filas)) / len(filas)


def _revision_favorito(pr, c):
    """Las 6 pruebas del favorito: [(requisito, ¿pasa?, dato medido, lo que se pide, texto si falla)]."""
    loc = c["local"]
    det = pr.get("det_l" if loc else "det_v")
    dudas = [d for d in det or [] if d["p"] < 0.85 and d["aporte"] >= 0.15]
    f = _forma_dif(pr["h_l"] if loc else pr["h_v"])
    dif = abs(c["p"] - c["p_modelo"])
    sorpresa = pr["p_v"] if loc else pr["p_l"]
    return [("Probabilidad", c["p"] >= _FAV_P_MIN, f'{c["p"]:.0%}', f"mín. {_FAV_P_MIN:.0%}", f"no llega al {_FAV_P_MIN:.0%}"),
            ("Modelo sin mercado", c["p_puro"] >= 0.55, f'{c["p_puro"]:.0%}', "mín. 55%", "el modelo puro (sin mercado) no lo respalda"),
            ("Modelo vs historial", dif <= _FAV_DISC_MAX, f"{dif * 100:.0f} pts", f"máx. {_FAV_DISC_MAX * 100:.0f} pts",
             "modelo e historial no coinciden"),
            ("Dudas por lesión", not dudas, "sin dato" if det is None else str(len(dudas)), "ninguna de peso", "tiene dudas de peso por lesión"),
            ("Racha (últ. 5)", f is None or f >= _FAV_FORMA_MIN, "sin dato" if f is None else f"{f:+.1f} gol",
             f"mín. {_FAV_FORMA_MIN:+.1f}", "viene a la baja en los últimos 5"),
            ("Gana el rival", sorpresa < _FAV_SORPRESA, f"{sorpresa:.0%}", f"menos de {_FAV_SORPRESA:.0%}", "la sorpresa del rival es muy posible")]


def picks_partido(pr, rl, rv):
    """(pick hándicap, candidato del favorito, pruebas que no pasó). El del favorito solo se ofrece si pasa todas."""
    cands = [c for c in (_cand_handicap(pr, rl, rv, True), _cand_handicap(pr, rv, rl, False)) if c]
    mejor = max(cands, key=lambda c: c["p"], default=None)
    if mejor and mejor["p"] < _P_MIN_PICK:
        mejor = None
    fav_local = pr["p_l"] >= pr["p_v"]
    fav = next((c for c in cands if c["local"] == fav_local), None)
    if not fav or fav is mejor:
        return mejor, None, []
    return mejor, fav, [x[4] for x in _revision_favorito(pr, fav) if not x[1]]


def pick_total(pr, linea_casas):
    """('pick', dict) · ('desvio', texto) · ('parejo', texto) · (None, None)."""
    tm = pr["total_mercado"]
    if tm is not None and abs(pr["total_modelo"] - tm) > _MAX_DESVIO_TOTAL:
        return "desvio", (f'El modelo espera bastante {"más" if pr["total_modelo"] > tm else "menos"} goles que las casas. '
                          'Con tanta diferencia suele fallar el modelo: no se recomienda.')
    ref = float(linea_casas) if linea_casas else 2.5
    mas = _p_mas(pr["m"], ref) >= 0.5
    for x in ((0.5, 1.5, 2.5, 3.5, 4.5) if mas else (4.5, 3.5, 2.5, 1.5, 0.5)):    # de la línea más fácil a la más difícil
        pf = (lambda m, x=x: _p_mas(m, x)) if mas else (lambda m, x=x: 1 - _p_mas(m, x))
        cuota = _cuota_est(pr, pf)
        if cuota < _CUOTA_MIN:
            continue
        if cuota > _CUOTA_MAX:
            break
        cumple = (lambda r, x=x: r["GF"] + r["GC"] > x) if mas else (lambda r, x=x: r["GF"] + r["GC"] < x)
        partes, filas = [], []
        for ab, hist, casa in ((pr["rl"], pr["h_l"], True), (pr["rv"], pr["h_v"], False)):
            tasa, w, k, n = _tasa(hist, cumple, casa)
            if n >= _HIST_MIN:
                partes.append((tasa, w))
                filas.append((f"En partidos de {ab}", f"{k} de {n}",
                              _detalle([r for r in hist if not cumple(r)], lambda r: f'{r["GF"]:.0f}-{r["GC"]:.0f}')))
        if pr["h2h"]:
            filas.append(("Cara a cara", f'{sum(cumple(r) for r in pr["h2h"])} de {len(pr["h2h"])}'))
        p, disc = _mezclar(pf(pr["m"]), partes)
        if p < _P_MIN_PICK:
            return "parejo", (f'{"Más" if mas else "Menos"} de {x:g} goles se queda en {math.floor(p * 100)}% al sumar el historial '
                              f'(se pide al menos {_P_MIN_PICK:.0%}).')
        return "pick", {"mas": mas, "v": x, "p": p, "cuota": cuota, "filas": filas, "etq": _etiqueta(p, disc)}
    return None, None


def favorito_1x2(pr):
    """'l' (gana el local), 'v' (gana la visita) o None si lo más probable es el empate."""
    if pr["p_x"] == max(pr["p_l"], pr["p_x"], pr["p_v"]):
        return None
    return "l" if pr["p_l"] >= pr["p_v"] else "v"


def marcador_simulado(pr, linea_casas):
    """(goles local, goles visita) en números enteros: el marcador exacto más probable que respeta el resultado anunciado
    en el pronóstico y, si hay pick de total, también su lado (así la tarjeta no se contradice)."""
    gana = favorito_1x2(pr)
    m = pr["m"]
    celdas = [(i, j) for i in range(len(m)) for j in range(len(m))
              if (i > j if gana == "l" else i < j if gana == "v" else i == j)]
    tipo, a = pick_total(pr, linea_casas)
    if tipo == "pick":
        celdas = [(i, j) for i, j in celdas if (i + j > a["v"]) == a["mas"]] or celdas
    return max(celdas, key=lambda c: m[c[0]][c[1]])


def _n_goles(n):
    return f'{n} gol{"" if n == 1 else "es"}'


def pick_ambos(pr):
    si = pr["btts"] >= 0.5
    cumple = (lambda r: r["GF"] > 0 and r["GC"] > 0) if si else (lambda r: not (r["GF"] > 0 and r["GC"] > 0))
    partes, filas = [], []
    for ab, hist, casa in ((pr["rl"], pr["h_l"], True), (pr["rv"], pr["h_v"], False)):
        tasa, w, k, n = _tasa(hist, cumple, casa)
        if n >= _HIST_MIN:
            partes.append((tasa, w))
            filas.append((f"En partidos de {ab}", f"{k} de {n}",
                          _detalle([r for r in hist if not cumple(r)], lambda r: f'{r["GF"]:.0f}-{r["GC"]:.0f}')))
    if pr["h2h"]:
        filas.append(("Cara a cara", f'{sum(cumple(r) for r in pr["h2h"])} de {len(pr["h2h"])}'))
    p, disc = _mezclar(pr["btts"] if si else 1 - pr["btts"], partes)
    return {"si": si, "p": p, "cuota": _cuota_est(pr, lambda m: _suma(m, lambda i, j: (i > 0 and j > 0) == si)),
            "filas": filas, "etq": _etiqueta(p, disc)}


# ---------------------------------------------------------------------------
# Jugadores
# ---------------------------------------------------------------------------
def _eventos_equipo(df):
    """Partidos del equipo en los datos de jugadores, del más antiguo al más reciente."""
    d = df[df.propio]
    return list(d.groupby("evento").fecha.max().sort_values().index)


def _plantel(df, bajas, prob_no):
    """Un resumen por jugador del equipo: apariciones, titularidades recientes, grupo y promedios."""
    d = df[df.propio]
    evs = _eventos_equipo(df)
    rec = set(evs[-_ROTACION_N:])
    fuera = {str(b["jid"]): prob_no(b) for b in bajas or []}
    out = []
    for jid, g in d.groupby("jid"):
        g = g.sort_values("fecha")
        grupos = g.grupo.dropna()
        tit_rec = int(g[g.evento.isin(rec)].titular.sum())
        jug_rec = int(g.evento.isin(rec).sum())
        n_rec = max(len(rec), 1)
        p_no = fuera.get(str(jid), 0.0)
        out.append({"jid": str(jid), "nombre": g.jugador.iloc[-1], "grupo": grupos.mode().iat[0] if len(grupos) else None,
                    "g": g, "pj": len(g), "titular": int(g.titular.sum()), "tit_rec": tit_rec, "jug_rec": jug_rec, "n_rec": n_rec,
                    "p_no": p_no, "p_tit": (tit_rec + 0.25) / (n_rec + 0.5) * (1 - p_no),
                    "p_juega": (jug_rec + 0.25) / (n_rec + 0.5) * (1 - p_no)})
    return out


def _once(plantel):
    """Once probable: 1 portero y los 10 de campo que más vienen siendo titulares, sin las bajas casi seguras."""
    disp = sorted((j for j in plantel if j["p_no"] < 0.85), key=lambda j: (-j["p_tit"], -j["p_juega"], -j["titular"], j["nombre"]))
    portero = [j for j in disp if j["grupo"] == "Portero"][:1]
    return portero + [j for j in disp if j["grupo"] != "Portero"][:10]


def _foco(plantel, n=5):
    """Los que más pesan en ataque, con sus tiros de los últimos 5 contra su promedio anterior."""
    cands = [j for j in plantel if j["pj"] >= 4 and j["grupo"] != "Portero"]
    cands.sort(key=lambda j: -((j["g"].goles.sum() * 3 + j["g"].asist.sum() * 2 + j["g"].tiros.sum() * 0.5)))
    out = []
    for j in cands[:n]:
        g = j["g"]
        u, ant = g.tail(5), g.iloc[:-5]
        act = float(u.tiros.mean())
        antes = float(ant.tiros.mean()) if len(ant) >= 3 else None
        out.append({"jid": j["jid"], "nombre": j["nombre"], "p_no": j["p_no"], "act": act, "antes": antes,
                    "ga": int(u.goles.sum() + u.asist.sum()), "tit": int(u.titular.sum()), "n": len(u),
                    "ult": [float(x) for x in g.tiros.tail(8)]})
    return out


def _marcadores(liga_espn, team_id):
    """{evento: (goles a favor, en contra)} de los partidos cargados del equipo."""
    try:
        return {str(e["id"]): (e["gf"], e["gc"]) for e in fl._agenda_equipo(liga_espn, team_id)
                if e["gf"] is not None and e["gc"] is not None}
    except Exception:  # noqa: BLE001
        return {}


def _record(marc, eventos):
    xs = [marc[str(e)] for e in eventos if str(e) in marc]
    if not xs:
        return None
    return {"n": len(xs), "dif": sum(a - b for a, b in xs) / len(xs), "g": sum(a > b for a, b in xs),
            "e": sum(a == b for a, b in xs), "p": sum(a < b for a, b in xs)}


def _absorben(plantel, jid, con, sin):
    """Compañeros que más suben (tiros + goles + asistencias por partido) cuando ese jugador no está."""
    out = []
    for j in plantel:
        if j["jid"] == jid or j["grupo"] == "Portero" or j["p_no"] >= 0.85:
            continue
        a, b = j["g"][j["g"].evento.isin(sin)], j["g"][j["g"].evento.isin(con)]
        if len(a) < _MIN_SIN or len(b) < _MIN_SIN:
            continue
        d = float((a.tiros + a.goles + a.asist).mean() - (b.tiros + b.goles + b.asist).mean())
        if d >= 0.4:
            out.append({"jid": j["jid"], "nombre": j["nombre"], "d": d})
    return sorted(out, key=lambda x: -x["d"])[:2]


def _bajas_y_regresos(df, plantel, bajas, det, marc):
    evs = _eventos_equipo(df)
    por_jid = {j["jid"]: j for j in plantel}
    lesiones = {str(b["jid"]): b for b in bajas or []}
    nombres_det = {d["nombre"]: d for d in det or []}
    salida = []
    for jid, b in lesiones.items():
        j = por_jid.get(jid)
        item = {"jid": jid, "nombre": b["Jugador"], "estado": b["Estado"], "lesion": b.get("Lesión", ""), "larga": j is None,
                "frac": (nombres_det.get(b["Jugador"]) or {}).get("frac", 0.0), "absorben": []}
        if j:
            jugados = set(j["g"].evento)
            sin_ = [e for e in evs if e not in jugados]
            con_ = [e for e in evs if e in jugados]
            seguidos = 0
            for e in reversed(evs):
                if e in jugados:
                    break
                seguidos += 1
            item.update(pj=j["pj"], tit=j["titular"], ga=int(j["g"].goles.sum() + j["g"].asist.sum()), seguidos=seguidos,
                        con=_record(marc, con_), sin=_record(marc, sin_), absorben=_absorben(plantel, jid, con_, sin_))
        salida.append(item)
    salida.sort(key=lambda x: (x["larga"], -x.get("tit", 0)))
    regresos = []
    for j in plantel:
        if j["jid"] in lesiones or j["titular"] < 5:
            continue
        marca = [e in set(j["g"].evento) for e in evs]
        vuelta = 0
        while vuelta < len(marca) and marca[-1 - vuelta]:
            vuelta += 1
        if not 1 <= vuelta <= 3:
            continue
        perdidos = 0
        while vuelta + perdidos < len(marca) and not marca[-1 - vuelta - perdidos]:
            perdidos += 1
        if perdidos >= 3:
            tras = j["g"].tail(vuelta)
            regresos.append({"jid": j["jid"], "nombre": j["nombre"], "vuelta": vuelta, "perdidos": perdidos,
                             "tit": int(tras.titular.sum())})
    return salida, regresos


def _concede(df, grupo):
    """Tiros por partido que le hacen al equipo los rivales de esa posición."""
    r = df[(~df.propio)]
    n = r.evento.nunique()
    return float(r[r.grupo == grupo].tiros.sum() / n) if n >= 5 else None


def _emparejamientos(pl_l, pl_v, df_l, df_v):
    def grupo(once, g):
        return [j for j in once if j["grupo"] == g]
    ol, ov = _once(pl_l), _once(pl_v)
    pares = []
    for gl, gv in (("Delantero", "Defensa"), ("Medio", "Medio"), ("Defensa", "Delantero"), ("Portero", "Portero")):
        for a, b in zip(grupo(ol, gl), grupo(ov, gv)):
            def info(j):
                u = j["g"].tail(8)
                dato = (f'{u.paradas.mean():.1f} paradas' if j["grupo"] == "Portero"
                        else f'{u.tiros.mean():.1f} tiros · {u.faltas.mean():.1f} faltas')
                return {"jid": j["jid"], "nombre": j["nombre"], "grupo": j["grupo"], "dato": dato, "p_tit": j["p_tit"]}
            pares.append({"l": info(a), "v": info(b)})
    concede = {lado: {g: _concede(d, g) for g in ("Delantero", "Medio", "Defensa")} for lado, d in (("l", df_l), ("v", df_v))}
    return pares, concede


def _simular_jugadores(plantel, goles_equipo):
    """Probabilidades por jugador para este partido: titularidad, tiros esperados y de gol / asistencia / tarjeta."""
    once = {j["jid"] for j in _once(plantel)}
    activos = [j for j in plantel if j["p_juega"] > 0.12 or j["jid"] in once]
    total_goles = sum(j["g"].goles.sum() for j in plantel)
    total_tp = sum(j["g"].tp.sum() for j in plantel)
    total_asist = sum(j["g"].asist.sum() for j in plantel)
    conv = total_goles / total_tp if total_tp else 0.0

    def por_partido(j, col):
        return float(j["g"][col].tail(12).mean())
    # peso goleador: 60 % goles reales y 40 % tiros a puerta (con pocos partidos, los goles solos engañan)
    peso_g = {j["jid"]: (0.6 * j["g"].goles.mean() + 0.4 * j["g"].tp.mean() * conv) * j["p_juega"] for j in activos}
    peso_a = {j["jid"]: (j["g"].asist.sum() + 0.15) / (j["pj"] + 3) * j["p_juega"] for j in activos}
    sg, sa = sum(peso_g.values()) or 1.0, sum(peso_a.values()) or 1.0
    frac_asist = min(total_asist / total_goles, 0.9) if total_goles else 0.0
    filas = []
    for j in activos:
        pj = j["p_juega"]
        lg = goles_equipo * 0.97 * peso_g[j["jid"]] / sg           # 3 % de los goles son en propia puerta
        la = goles_equipo * frac_asist * peso_a[j["jid"]] / sa
        k = int((j["g"].amarillas.tail(15) > 0).sum())
        filas.append({"jid": j["jid"], "nombre": j["nombre"], "grupo": j["grupo"] or "—", "p_tit": j["p_tit"], "p_juega": pj,
                      "tiros": por_partido(j, "tiros") * pj, "tp": por_partido(j, "tp") * pj, "gol": 1 - math.exp(-lg),
                      "asist": 1 - math.exp(-la), "tarjeta": (k + 0.5) / (min(j["pj"], 15) + 5) * pj,
                      "tit_rec": j["tit_rec"], "n_rec": j["n_rec"]})
    for f in filas:
        f["once"] = f["jid"] in once
    orden = {"Portero": 0, "Defensa": 1, "Medio": 2, "Delantero": 3}
    filas.sort(key=lambda f: (not f["once"], orden.get(f["grupo"], 4) if f["once"] else 0, -f["p_tit"], -f["gol"]))
    return filas[:16]


def _forma_pick(df, c):
    """Racha del jugador con esa línea (partidos de titular, del más reciente hacia atrás)."""
    recientes = _eventos_equipo(df)[-_VENTANA_J:]      # la misma ventana con la que se calculó el pick
    g = df[(df.propio) & (df.jid.astype(str) == str(c["k"])) & (df.titular) & df.evento.isin(recientes)].sort_values("fecha")
    v = list(g[c["stat"]])
    racha = 0
    for x in reversed(v):
        if x <= c["linea"]:
            break
        racha += 1
    return racha, sum(x > c["linea"] for x in v[-5:]), len(v[-5:]), v[-5:]


def _vs_rival(df, c, rival_id):
    g = df[(df.propio) & (df.jid.astype(str) == str(c["k"])) & (df.opp_id.astype(str) == str(rival_id))]
    return (int((g[c["stat"]] > c["linea"]).sum()), len(g)) if len(g) else None


# ---------------------------------------------------------------------------
# Contexto del equipo
# ---------------------------------------------------------------------------
def _descanso(eq, liga_espn, fecha_partido, respaldo):
    """Días de descanso y carga reciente, contando TODAS las competiciones si ESPN responde (si no, solo la liga)."""
    fechas, todas = [], True
    try:    # solo hacen falta las fechas: se leen los marcadores (compartidos por toda la liga), sin bajar estadísticas
        evs = fr._partidos_equipo(eq["espn_id"], liga_espn, 10) if eq.get("espn_id") else []
        fechas = [pd.to_datetime(e["fecha"], utc=True).tz_localize(None) for e in evs if e.get("fecha")]
    except Exception:  # noqa: BLE001
        pass
    if not fechas:
        fechas, todas = [r["Date"] for r in respaldo], False
    try:
        hoy = pd.to_datetime(fecha_partido, utc=True).tz_localize(None).normalize()
    except (ValueError, TypeError):
        return None
    dias = [(hoy - pd.Timestamp(f).normalize()).days for f in fechas if pd.Timestamp(f).normalize() < hoy]
    if not dias:
        return None
    return {"desc": max(min(dias) - 1, 0), "en7": sum(x <= 7 for x in dias), "en15": sum(x <= 15 for x in dias), "todas": todas}


_METRICAS = (("Tiros", "Tiros", "TirosRival", True), ("Tiros a puerta", "TP", "TPRival", True), ("Córners", "Corners", "CornersRival", True),
             ("Faltas", "Faltas", "FaltasRival", False), ("Amarillas", "Amarillas", "AmarillasRival", False))


def _prom(filas, col, n=15):
    v = [x for x in (_val(r, col) for r in filas[-n:]) if x is not None]
    return sum(v) / len(v) if len(v) >= 5 else None


def _duelo(h_l, h_v):
    """Cifra esperada de cada equipo: lo que produce, cruzado con lo que concede su rival."""
    out = []
    for nombre, col, col_r, mas in _METRICAS:
        a, ar, b, br = _prom(h_l, col), _prom(h_l, col_r), _prom(h_v, col), _prom(h_v, col_r)
        if None not in (a, ar, b, br):
            out.append((nombre, (a + br) / 2, (b + ar) / 2, mas))
    return out


def _tiempos(h_l, h_v):
    """Qué parte de los goles de los partidos de cada equipo cae en el 1.er tiempo."""
    partes = []
    for filas in (h_l, h_v):
        x = [(r, _val(r, "GF1T"), _val(r, "GC1T")) for r in filas]
        x = [(a + b, r["GF"] + r["GC"]) for r, a, b in x if a is not None and b is not None]
        if len(x) < 8 or sum(t for _, t in x) == 0:
            return None
        partes.append((sum(a for a, _ in x) / sum(t for _, t in x), sum(a > 0 for a, _ in x), len(x)))
    return partes


# ---------------------------------------------------------------------------
# Preparación de un partido (todo lo que necesita la tarjeta; sin dibujar nada)
# ---------------------------------------------------------------------------
def preparar(t, p, pr, liga_espn, dfs, bajas, prob_no):
    """Completa el pronóstico `pr` (de football_proximos) con picks, contexto y análisis de jugadores."""
    L, V = p["local"], p["visita"]
    rl, rv = L["abbr"], V["abbr"]
    if rl == rv:
        rv += " (V)"
    anclar(pr, p)
    pr.update(rl=rl, rv=rv, det_l=pr.get("bajas_l"), det_v=pr.get("bajas_v"),
              h_l=filas_equipo(t, L["fd"]), h_v=filas_equipo(t, V["fd"]), h2h=cara_a_cara(t, L["fd"], V["fd"]),
              casa_l=filas_equipo(t[t.Condicion == "Local"], L["fd"], 10), fuera_v=filas_equipo(t[t.Condicion == "Visita"], V["fd"], 10))
    pr["duelo"] = _duelo(pr["h_l"], pr["h_v"])
    pr["tiempos"] = _tiempos(pr["h_l"], pr["h_v"])
    pr["descanso"] = {lado: _descanso(eq, liga_espn, p["fecha"], hist)
                      for lado, eq, hist in (("l", L, pr["h_l"]), ("v", V, pr["h_v"]))}
    pr["prof"], pr["fotos"] = {}, {}
    mostrados = set()
    planteles = {}
    for lado, eq, otro, goles in (("l", L, V, pr["ll"]), ("v", V, L, pr["lv"])):
        clave = "local" if lado == "l" else "visita"
        df = (dfs or {}).get(clave)
        if df is None or not len(df):
            continue
        pl = _plantel(df, (bajas or {}).get(clave), prob_no)
        planteles[lado] = (pl, df)
        lista_bajas, regresos = _bajas_y_regresos(df, pl, (bajas or {}).get(clave), pr.get("det_" + lado), _marcadores(liga_espn, eq["espn_id"]))
        d = {"foco": _foco(pl), "bajas": lista_bajas, "regresos": regresos, "sim": _simular_jugadores(pl, goles)}
        for c in pr.get("picks_" + lado) or []:
            c["racha"], c["h5"], c["n5"], c["ult5"] = _forma_pick(df, c)
            c["rival"] = _vs_rival(df, c, otro["espn_id"])
        pr["prof"][lado] = d
        mostrados |= {j["jid"] for j in d["foco"] + d["bajas"] + d["regresos"]}
        mostrados |= {f["jid"] for f in d["sim"]} | {str(c["k"]) for c in pr.get("picks_" + lado) or []}
        mostrados |= {a["jid"] for b in d["bajas"] for a in b["absorben"]}
    if len(planteles) == 2:
        (pl_l, df_l), (pl_v, df_v) = planteles["l"], planteles["v"]
        pr["emparejamientos"], pr["concede"] = _emparejamientos(pl_l, pl_v, df_l, df_v)
        mostrados |= {x[k]["jid"] for x in pr["emparejamientos"] for k in ("l", "v")}
    if mostrados:
        try:    # solo las fotos que existen (el resto se dibuja con iniciales)
            pr["fotos"] = fl._fotos_equipo(tuple(sorted((j, fl.FOTO_ESPN.format(id=j)) for j in mostrados)))
        except Exception:  # noqa: BLE001
            pr["fotos"] = {}
    return pr


def cuotas_espn(od):
    """Cuotas decimales (ganador local / empate / visita y más-menos) del bloque «odds» de ESPN; lo que no venga queda en None."""
    return {"ml": {"local": nba_cuotas._cuota(od, ("homeTeamOdds", "moneyLine"), ("moneyline", "home")),
                   "empate": nba_cuotas._cuota(od, ("drawOdds", "moneyLine"), ("moneyline", "draw")),
                   "visita": nba_cuotas._cuota(od, ("awayTeamOdds", "moneyLine"), ("moneyline", "away"))},
            "over": nba_cuotas._cuota(od, ("overOdds",), ("total", "over")),
            "under": nba_cuotas._cuota(od, ("underOdds",), ("total", "under"))}


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------
CSS = nh._CSS_PROX.replace("nba_prox", "fut_prox") + """
.st-key-fut_prox_panel{background:#f1f5f9}
.fx-emp{font-size:.64rem;font-weight:700;color:#64748b;white-space:nowrap}
.fx-emp strong{color:#312e81}
.pr-bar i.x{background:#cbd5e1}
.fx-leg{display:flex;justify-content:space-between;gap:8px;margin:-3px 0 9px;font-size:.66rem;color:#64748b;font-variant-numeric:tabular-nums}
.fx-tb{width:100%;border-collapse:collapse;font-size:.72rem;font-variant-numeric:tabular-nums}
.fx-tb th{padding:4px 5px;font-size:.58rem;font-weight:800;letter-spacing:.06em;text-transform:uppercase;color:#64748b;text-align:center}
.fx-tb td{padding:5px;border-top:1px solid #eef2f7;text-align:center;color:#334155}
.fx-tb th:first-child,.fx-tb td:first-child{text-align:left}
.fx-tb td.g{font-weight:800;color:#047857}
.fx-scroll{overflow-x:auto}
.fx-jn{display:flex;align-items:center;gap:7px;min-width:150px;font-weight:700;color:#0f172a}
.fx-rot{margin-left:4px;padding:0 6px;border-radius:99px;background:#fef3c7;color:#92400e;font-size:.58rem;font-weight:800}
.fx-marc{display:grid;grid-template-columns:repeat(auto-fit,minmax(88px,1fr));gap:6px;margin-bottom:12px}
.fx-marc div{padding:7px;border-radius:10px;background:#eef2ff;border:1px solid #c7d2fe;text-align:center;font-size:.66rem;color:#475569}
.fx-marc b{display:block;font-size:1rem;color:#312e81}
.st-key-fut_prox_panel .pk-fc,[class*="st-key-fut_prox_fila_"] .pk-fc{display:inline-flex !important;align-items:center;justify-content:center;background:#e2e8f0;font-size:.62rem;font-weight:800;color:#64748b;text-indent:0;padding:0;line-height:1}
[class*="st-key-fut_prox_fila_"] .pr-hf>span:last-child{white-space:nowrap;flex:none}
[class*="st-key-fut_prox_fila_"] .pf-2.fc>div{min-width:0}
@media (max-width:640px){[class*="st-key-fut_prox_fila_"] .pf-2.fc{grid-template-columns:minmax(0,1fr) !important}
[class*="st-key-fut_prox_fila_"] .fc .fc-t{min-width:0}
[class*="st-key-fut_prox_fila_"] .fc .fc-r{grid-template-columns:minmax(0,1fr) 40px 34px 52px !important;gap:4px !important}
[class*="st-key-fut_prox_fila_"] .fc .fc-c{padding:2px 3px !important;min-width:0 !important;font-size:.62rem !important;justify-self:end}
[class*="st-key-fut_prox_fila_"] .fc .fc-j{gap:6px !important;min-width:0}
[class*="st-key-fut_prox_fila_"] .fc .fc-t b{white-space:normal !important;overflow:visible !important;line-height:1.2}
[class*="st-key-fut_prox_fila_"] .fc .fc-h span{font-size:.54rem !important;letter-spacing:0 !important}
[class*="st-key-fut_prox_fila_"] .fc .fc-t small{display:flex;flex-wrap:wrap;white-space:normal !important}
[class*="st-key-fut_prox_fila_"] .fc .fc-t small span{white-space:normal !important}}
[class*="st-key-fut_prox_fila_"] .fx-an{display:block;margin-top:6px;text-align:left;font-style:normal;color:#334155;line-height:1.35;font-variant-numeric:tabular-nums}
[class*="st-key-fut_prox_fila_"] .fx-an b,[class*="st-key-fut_prox_fila_"] .fx-an strong{display:inline !important;margin:0 !important;font-size:inherit !important;line-height:inherit !important;letter-spacing:0 !important;text-transform:none !important}
[class*="st-key-fut_prox_fila_"] .fx-sub{margin:10px 0 3px;font-size:.58rem;font-weight:800;letter-spacing:.06em;text-transform:uppercase;color:#64748b}
[class*="st-key-fut_prox_fila_"] table.fx-mt{width:100%;margin:0;border-collapse:collapse;table-layout:auto;font-size:.66rem;background:#fff;border:1px solid #e2e8f0}
[class*="st-key-fut_prox_fila_"] table.fx-mt th{padding:3px 2px;border:0;background:#f1f5f9;font-size:.54rem;font-weight:800;text-transform:uppercase;color:#64748b;text-align:center}
[class*="st-key-fut_prox_fila_"] table.fx-mt td{padding:4px 2px;border:0;border-top:1px solid #eef2f7;text-align:center;white-space:nowrap}
[class*="st-key-fut_prox_fila_"] table.fx-mt.izq th:first-child,[class*="st-key-fut_prox_fila_"] table.fx-mt.izq td:first-child{text-align:left;padding-left:6px;white-space:normal}
[class*="st-key-fut_prox_fila_"] table.fx-mt td small{display:block;font-size:.55rem;color:#94a3b8}
[class*="st-key-fut_prox_fila_"] table.fx-mt td strong{color:#312e81}
[class*="st-key-fut_prox_fila_"] table.fx-mt td.g{font-weight:800;color:#047857}
[class*="st-key-fut_prox_fila_"] .fx-p{display:inline-block;min-width:30px;padding:0 3px;border-radius:5px;font-weight:800}
[class*="st-key-fut_prox_fila_"] .fx-p.a{background:#d1fae5;color:#065f46}
[class*="st-key-fut_prox_fila_"] .fx-p.m{background:#fef3c7;color:#92400e}
[class*="st-key-fut_prox_fila_"] .fx-p.b{color:#64748b}
[class*="st-key-fut_prox_fila_"] table.fx-mt.seis{font-size:.6rem}
[class*="st-key-fut_prox_fila_"] table.fx-mt.seis th{padding:3px 0;font-size:.5rem}
[class*="st-key-fut_prox_fila_"] table.fx-mt.seis td{padding:4px 1px}
[class*="st-key-fut_prox_fila_"] table.fx-mt.seis td:first-child{padding-left:3px}
[class*="st-key-fut_prox_fila_"] table.fx-mt.seis .fx-p{min-width:0;padding:0 2px}
[class*="st-key-fut_prox_fila_"] .fx-ra{display:inline-flex;gap:1px}
[class*="st-key-fut_prox_fila_"] .fx-ra i{width:10px;height:14px;border-radius:3px;font-style:normal;font-size:.52rem;font-weight:800;line-height:14px;text-align:center;color:#fff}
[class*="st-key-fut_prox_fila_"] .fx-ra i.G{background:#10b981}
[class*="st-key-fut_prox_fila_"] .fx-ra i.E{background:#94a3b8}
[class*="st-key-fut_prox_fila_"] .fx-ra i.P{background:#ef4444}
[class*="st-key-fut_prox_fila_"] .fx-guia{margin-top:9px;padding:7px 8px;border-radius:9px;background:#eef2ff;border:1px solid #c7d2fe;font-size:.64rem;color:#3730a3}
[class*="st-key-fut_prox_fila_"] .fx-por{margin-top:7px;font-size:.62rem;color:#94a3b8;text-align:center}
@media (max-width:560px){[class*="st-key-fut_prox_fila_"] .px.pm{gap:6px;justify-content:space-between}
[class*="st-key-fut_prox_fila_"] .px.pm .px-eq{flex-direction:column !important;justify-content:center;gap:4px;min-width:0;flex:1 1 0;text-align:center}
[class*="st-key-fut_prox_fila_"] .px.pm .px-eq>span{text-align:center}
[class*="st-key-fut_prox_fila_"] .px.pm .px-cen{flex:none}}
"""


def _ids(pr, p):
    return {pr["rl"]: p["local"]["espn_id"], pr["rv"]: p["visita"]["espn_id"]}


def _logos(p):
    return {p["local"]["espn_id"]: p["local"].get("logo") or "", p["visita"]["espn_id"]: p["visita"].get("logo") or ""}


def cabecera(p, hora):
    """Fila de arriba: cuota, local, «vs» y hora (con la cuota del empate), visita y cuota."""
    logos = _logos(p)
    ml = (p.get("cuotas") or {}).get("ml") or {}
    cl, cv, ce = ml.get("local"), ml.get("visita"), ml.get("empate")
    fav_l = bool(cl and cv and cl < cv)
    fav_v = bool(cl and cv and cv < cl)

    def eq(e, rol, clase, cuota, fav):
        return nh._eq_prox({"id": e["espn_id"], "abrev": e["abbr"], "nombre": e["nombre"]}, logos, rol, clase, cuota, fav)
    empate = f'<span class="fx-emp">Empate <strong>{ce:.2f}</strong></span>' if ce else ""
    return (f'<div class="px pm">{eq(p["local"], "Local", "loc", cl, fav_l)}'
            f'<div class="px-cen"><span class="px-at">vs</span><span class="px-hora">{hora}</span>{empate}</div>'
            f'{eq(p["visita"], "Visita", "vis", cv, fav_v)}</div>')


def _foto(pr, jid):
    return pr["fotos"].get(str(jid), "")


def _cara(pr, j):
    return nh._cara(j["nombre"], _foto(pr, j["jid"]))


def _explica(ab, h):
    if h == -0.5:
        return f"Se cumple si {ab} gana"
    if h < 0:
        return f"Se cumple si {ab} gana por {math.ceil(-h)} goles o más"
    if h == 0.5:
        return f"Se cumple si {ab} gana o empata"
    return f"Se cumple si {ab} gana, empata o pierde por {math.floor(h)} gol{'es' if h >= 2 else ''} como máximo"


def _tile(tono, rot, val, cuerpo):
    return f'<div class="pr-t {tono}"><small>{rot}</small><b>{val}</b><em>{cuerpo}</em></div>'


def _esc(p, pr, ab):
    url = str(_logos(p).get(_ids(pr, p).get(ab), ""))
    ok = url.startswith("https://") and not any(c in url for c in "\"'()<> \\")
    return (f'<img class="pr-esc" src="{_e(url)}" alt="" width="16" height="16">' if ok else "") + _e(ab)


_UNIDAD = {"tiros": "tiros", "tp": "tiros a puerta", "goles": "gol", "asist": "asistencia", "faltas": "faltas",
           "faltas_rec": "faltas recibidas", "amarillas": "tarjeta amarilla", "paradas": "paradas"}


def _minimo(c):
    n = math.floor(c["linea"]) + 1
    txt = _UNIDAD.get(c["stat"], c["texto"])
    if n == 1:
        txt = {"tiros": "tiro", "tiros a puerta": "tiro a puerta", "faltas": "falta", "faltas recibidas": "falta recibida",
               "paradas": "parada"}.get(txt, txt)
    return f"{n}+ {txt}"


def _mejores_jugadores(p, pr):
    todos = []
    for lado, ab in (("l", pr["rl"]), ("v", pr["rv"])):
        vistos = set()
        for c in sorted(pr.get("picks_" + lado) or [], key=lambda c: (-c["conf"], -c["linea"])):
            if c["k"] not in vistos and c["conf"] >= _MJ_MIN:
                vistos.add(c["k"])
                todos.append((c, ab))
    todos.sort(key=lambda x: (-round(x[0]["conf"], 2), -x[0].get("racha", 0)))
    filas = ""
    for c, ab in todos[:_MJ_MAX]:
        url = str(_logos(p).get(_ids(pr, p)[ab], ""))
        esc = (f'<span class="mj-ls"><img src="{_e(url)}" alt=""></span>' if url.startswith("https://") else f'<i class="mj-ab">{_e(ab)}</i>')
        k, n = c["hit"].split("/")
        l1 = f"Cumplido en {k} de {n}"
        if c.get("racha", 0) >= 3:
            l1 += f' · racha de {c["racha"]}'
        elif c.get("n5", 0) >= 5:
            l1 += f' · {c["h5"]} de los últimos 5'
        lineas = [l1]
        if c.get("rival"):
            lineas.append(f'{c["rival"][0]} de {c["rival"][1]} ante este rival')
        css = "display:block;font-size:.66rem;opacity:.8;line-height:1.3;white-space:normal;margin-top:1px"
        extra = "".join(f'<span class="mj-x" style="{css}">{_e(x)}</span>' for x in lineas)
        filas += (f'<span class="mj-f">{nh._cara_mj(c["nombre"], _foto(pr, c["k"]))}<span class="mj-t">'
                  f'<span class="mj-n">{_e(c["nombre"])}</span><span class="mj-s">{esc}{_e(_minimo(c))}</span>{extra}</span>'
                  f'<span class="mj-p {"alto" if c["conf"] >= 0.9 else "med"}">{c["conf"]:.0%}</span></span>')
    if not filas:
        if not pr.get("con_picks"):
            motivo = "Activa «Datos de jugadores» (o ESPN no entregó alineaciones de estos equipos)"
        else:
            motivo = "Ningún jugador tiene un pick con suficiente confianza"
        filas = f'<span class="mj-v">{motivo}</span>'
    return f'<span class="mj-g"><span class="mj-c">{filas}</span></span>'


def _rec_txt(r):
    return f"{r[0]}/{r[1]}" if r else "—"


def _tono_prob(q):
    return "a" if q >= 0.66 else "m" if q >= _P_MIN_PICK else "b"


def _celda_prob(q):
    return f'<td><span class="fx-p {_tono_prob(q)}">{q:.0%}</span></td>'


def _conviene(q):
    return f"{max(_VALOR / max(q, 0.01), 1.01):.2f}"


def _mini(cab, filas, clase=""):
    th = "".join(f"<th>{c}</th>" for c in cab)
    return f'<table class="fx-mt {clase}"><thead><tr>{th}</tr></thead><tbody>{"".join(filas)}</tbody></table>'


def _guia_cuota():
    return ('<div class="fx-guia">💡 <b>Desde:</b> compara con tu casa. Solo hay valor (según el modelo) si paga <b>esa cuota o más</b>.</div>')


def _cuenta(filas, fn):
    return f"{sum(map(fn, filas))}/{len(filas)}" if filas else "—"


def _gano(r):
    return r["GF"] > r["GC"]


def _empato(r):
    return r["GF"] == r["GC"]


def _perdio(r):
    return r["GF"] < r["GC"]


def _ambos(r):
    return r["GF"] > 0 and r["GC"] > 0


def _tabla_resultado(p, pr, motivo):
    """Los mercados de resultado que más se usan en el fútbol: 1X2, doble oportunidad, empate no apuesta y ambos anotan.
    Las probabilidades de resultado son las mismas de la barra del pronóstico."""
    rl, rv = _e(pr["rl"]), _e(pr["rv"])
    a, b = pr["h_l"], pr["h_v"]
    pl, px, pv = pr["p_l"], pr["p_x"], pr["p_v"]
    ml = (p.get("cuotas") or {}).get("ml") or {}
    hay_casa = all(ml.get(k) for k in ("local", "empate", "visita"))

    def fila(nombre, q, fa_, fb, casa=None):
        extra = ""
        if hay_casa and casa is not None:
            extra = f'<td{" class=g" if casa >= float(_conviene(q)) else ""}>{casa:.2f}</td>'
        return (f"<tr><td><b>{nombre}</b></td>{_celda_prob(q)}<td>{_cuenta(a, fa_)}</td><td>{_cuenta(b, fb)}</td>{extra}"
                f"<td><strong>{_conviene(q)}</strong></td></tr>")
    cab = ["", "Prob.", rl, rv]
    uno = [fila(f"1 · {rl}", pl, _gano, _perdio, ml.get("local") if hay_casa else None),
           fila("X · Empate", px, _empato, _empato, ml.get("empate") if hay_casa else None),
           fila(f"2 · {rv}", pv, _perdio, _gano, ml.get("visita") if hay_casa else None)]
    out = '<div class="fx-sub">Ganador del partido (1X2)</div>' + _mini(cab + (["Casa"] if hay_casa else []) + ["Desde"], uno, "izq seis" if hay_casa else "izq")
    doble = [fila("1X", pl + px, lambda r: not _perdio(r), lambda r: not _gano(r)),
             fila("12", pl + pv, lambda r: not _empato(r), lambda r: not _empato(r)),
             fila("X2", px + pv, lambda r: not _gano(r), lambda r: not _perdio(r))]
    out += '<div class="fx-sub">Doble oportunidad</div>' + _mini(cab + ["Desde"], doble, "izq")
    decididos = (pl + pv) or 1
    sin_empate = []
    for nombre, q, fa_, fb in ((rl, pl / decididos, _gano, _perdio), (rv, pv / decididos, _perdio, _gano)):
        celdas = "".join(f"<td>{_cuenta([r for r in h if not _empato(r)], fn)}</td>" for h, fn in ((a, fa_), (b, fb)))
        sin_empate.append(f"<tr><td><b>{nombre}</b></td>{_celda_prob(q)}{celdas}<td><strong>{_conviene(q)}</strong></td></tr>")
    out += '<div class="fx-sub">Empate no apuesta (si empatan, se devuelve)</div>' + _mini(cab + ["Desde"], sin_empate, "izq")
    btts = [fila("Sí", pr["btts"], _ambos, _ambos), fila("No", 1 - pr["btts"], lambda r: not _ambos(r), lambda r: not _ambos(r))]
    out += '<div class="fx-sub">Ambos equipos anotan</div>' + _mini(cab + ["Desde"], btts, "izq")
    nota = (f'<div class="fx-por">Columnas {rl} y {rv}: veces que ocurrió en sus últimos partidos de liga (hasta 20).'
            f'{" «Casa» (ESPN) sale en verde si llega a «Desde»." if hay_casa else ""}</div>')
    return f'<div class="fx-an">{out}{nota}{_guia_cuota()}<div class="fx-por">Sin pick de hándicap: {motivo}</div></div>'


def _lineas_conteo(pr, col, col_rival, lineas):
    """Filas «más de X» para córners o tarjetas del partido (ambos equipos sumados). None si la liga no trae el dato."""
    totales = []
    for hist in (pr["h_l"], pr["h_v"]):
        xs = [(_val(r, col), _val(r, col_rival)) for r in hist]
        totales.append([x + y for x, y in xs if x is not None and y is not None])
    a, b = totales
    if len(a) < 5 or len(b) < 5:
        return None
    filas = []
    for x in lineas:
        ka, kb = sum(v > x for v in a), sum(v > x for v in b)
        q = (ka + kb + 1) / (len(a) + len(b) + 2)
        filas.append(f"<tr><td><b>+{x:g}</b></td><td>{ka}/{len(a)}</td><td>{kb}/{len(b)}</td>{_celda_prob(q)}"
                     f"<td><strong>{_conviene(q)}</strong></td></tr>")
    return filas


def _tabla_estadisticas(p, pr, fav, fallos):
    """Córners, tarjetas, tiros y la forma del local en casa contra la visita fuera."""
    rl, rv = _e(pr["rl"]), _e(pr["rv"])
    out = ""
    for titulo, col, col_r, lineas, falta in (("🚩 Córners del partido", "Corners", "CornersRival", (8.5, 9.5, 10.5), "córners"),
                                              ("🟨 Amarillas del partido", "Amarillas", "AmarillasRival", (3.5, 4.5, 5.5), "tarjetas")):
        filas = _lineas_conteo(pr, col, col_r, lineas)
        out += f'<div class="fx-sub">{titulo}</div>' + (_mini(["Más de", rl, rv, "Frec.", "Desde"], filas) if filas
                                                         else f'<div class="fx-por">La liga cargada no trae datos de {falta}.</div>')
    if pr["duelo"]:
        filas = [f'<tr><td>{n}</td><td{" class=g" if mas and x > y * 1.1 else ""}>{x:.1f}</td>'
                 f'<td{" class=g" if mas and y > x * 1.1 else ""}>{y:.1f}</td></tr>' for n, x, y, mas in pr["duelo"]]
        out += '<div class="fx-sub">📈 Promedio esperado por equipo</div>' + _mini(["", rl, rv], filas, "izq")
    casa, fuera = pr.get("casa_l") or [], pr.get("fuera_v") or []
    if casa and fuera:
        def racha(h):
            return "".join(f'<i class="{c}">{c}</i>' for c in ("G" if _gano(r) else "P" if _perdio(r) else "E" for r in h[-5:]))
        filas = [f'<tr><td>Últimos 5 →</td><td><span class="fx-ra">{racha(casa)}</span></td><td><span class="fx-ra">{racha(fuera)}</span></td></tr>']
        for n, col in (("Goles a favor", "GF"), ("Goles en contra", "GC")):
            filas.append(f"<tr><td>{n} (prom.)</td>" + "".join(f"<td>{sum(r[col] for r in h) / len(h):.1f}</td>" for h in (casa, fuera)) + "</tr>")
        for n, fn in (("Ganó", _gano), ("Empató", _empato), ("Perdió", _perdio), ("Marcó", lambda r: r["GF"] > 0),
                      ("Valla invicta", lambda r: r["GC"] == 0), ("Más de 2.5 goles", lambda r: r["GF"] + r["GC"] > 2.5),
                      ("Ambos anotaron", _ambos)):
            filas.append(f"<tr><td>{n}</td><td>{_cuenta(casa, fn)}</td><td>{_cuenta(fuera, fn)}</td></tr>")
        out += ('<div class="fx-sub">🏟️ Local en casa vs visita fuera (liga)</div>'
                + _mini(["", f"{rl} casa", f"{rv} fuera"], filas, "izq"))
    nota = ('<div class="fx-por">Frec.: frecuencia ajustada en los últimos partidos de liga de ambos (hasta 20 cada uno); no es una predicción '
            'del modelo. En córners y tarjetas, «Desde» sale de esa frecuencia.</div>')
    motivo = f'<div class="fx-por">Sin pick de favorito ({_e(fav["ab"])} {fav["v"]:+g}, {fav["p"]:.0%} con historial): {_e("; ".join(fallos))}.</div>'
    return f'<div class="fx-an">{out}{nota}{motivo}</div>'


def _mapa_total(pr, motivo):
    """Reemplaza a «Total sin pick»: todas las líneas de goles, por los dos lados."""
    filas = []
    for x in (1.5, 2.5, 3.5):
        for mas in (True, False):
            q, a, b = prob_total(pr, x, mas)
            filas.append(f'<tr><td><b>{"▲" if mas else "▼"} {x:g}</b></td>{_celda_prob(q)}<td>{_rec_txt(a)}</td><td>{_rec_txt(b)}</td>'
                         f'<td><strong>{_conviene(q)}</strong></td></tr>')
    tabla = _mini(["Goles", "Prob.", _e(pr["rl"]), _e(pr["rv"]), "Desde"], filas)
    return (f'<div class="fx-an"><div class="fx-sub">▲ más · ▼ menos · veces en sus últimos de liga</div>{tabla}{_guia_cuota()}'
            f'<div class="fx-por">Sin pick: {motivo}</div></div>')


def _mapa_ambos(pr, a):
    """Reemplaza a «Ambos anotan sin pick»: qué tan seguido marca y recibe cada equipo."""
    filas = []
    for n, fn in (("Marcó", lambda r: r["GF"] > 0), ("Recibió gol", lambda r: r["GC"] > 0), ("Ambos anotaron", lambda r: r["GF"] > 0 and r["GC"] > 0),
                  ("Marcó 2 o más", lambda r: r["GF"] >= 2)):
        celdas = "".join(f"<td>{sum(map(fn, h))}/{len(h)}</td>" if h else "<td>—</td>" for h in (pr["h_l"], pr["h_v"]))
        filas.append(f"<tr><td>{n}</td>{celdas}</tr>")
    q_si = a["p"] if a["si"] else 1 - a["p"]
    ops = [f'<tr><td>{n}</td>{_celda_prob(q)}<td><strong>{_conviene(q)}</strong></td></tr>' for n, q in (("Sí", q_si), ("No", 1 - q_si))]
    return (f'<div class="fx-an">{_mini(["Historial", _e(pr["rl"]), _e(pr["rv"])], filas, "izq")}'
            f'<div class="fx-sub">Ambos anotan</div>{_mini(["Opción", "Prob.", "Desde"], ops, "izq")}{_guia_cuota()}</div>')


def _recuadros(p, pr):
    rl, rv = pr["rl"], pr["rv"]
    ids, logos = _ids(pr, p), _logos(p)

    def sub(a, filas, expl):
        return nh._sub_pick(a, filas, a.get("etq"), a.get("filas"), expl=expl, ids=ids, logos=logos)
    tiles = []
    mejor, fav, fallos = picks_partido(pr, rl, rv)
    if mejor:
        tiles.append(_tile("med", "Pick hándicap", f'{_esc(p, pr, mejor["ab"])} {mejor["v"]:+g}', sub(mejor, [], _explica(mejor["ab"], mejor["v"]))))
    else:
        tiles.append(_tile("", "Resultado del partido", "1X2 y más", _tabla_resultado(
            p, pr, f"ninguna línea con cuota entre {_CUOTA_MIN:.2f} y {_CUOTA_MAX:.2f} llega al {_P_MIN_PICK:.0%}.")))
    if fav and not fallos:
        tiles.append(_tile("med", "Pick favorito", f'{_esc(p, pr, fav["ab"])} {fav["v"]:+g}', sub(fav, [], _explica(fav["ab"], fav["v"]))))
    elif fav:
        tiles.append(_tile("", "Estadísticas clave", "Córners y tarjetas", _tabla_estadisticas(p, pr, fav, fallos)))
    else:       # el favorito ya es el pick principal (o no tiene línea en el rango): el 4.º recuadro es «Ambos anotan»
        a = pick_ambos(pr)
        val = f'Ambos anotan: {"Sí" if a["si"] else "No"}'
        if a["p"] >= _P_MIN_PICK:
            tiles.append(_tile("med", "Pick ambos anotan", val,
                               sub(a, [], "Se cumple si los dos marcan" if a["si"] else "Se cumple si al menos uno no marca")))
        else:
            tiles.append(_tile("", "Ambos anotan sin pick", "Mapa de goles por equipo", _mapa_ambos(pr, a)))
    lt = p.get("linea_total")
    tipo, a = pick_total(pr, lt)
    if tipo == "pick":
        filas = [("Goles simulados", str(sum(pr["marcador_sim"])))]
        filas.append(("Línea casas", f"{float(lt):g}" if lt else "sin dato"))
        n = math.floor(a["v"]) + 1 if a["mas"] else math.floor(a["v"])
        expl = f'Se cumple si hay {n} gol{"es" if n != 1 else ""} o {"más" if a["mas"] else "menos"}'
        tiles.append(_tile("med", "Pick total", f'{"▲ Más" if a["mas"] else "▼ Menos"} {a["v"]:g}', sub(a, filas, expl)))
    else:
        if a:
            motivo = _e(a)
        else:
            motivo = f"ninguna línea de goles tiene cuota estimada entre {_CUOTA_MIN:.2f} y {_CUOTA_MAX:.2f}."
        tiles.append(_tile("", "Total sin pick", "Mapa de goles", _mapa_total(pr, motivo)))
    tiles.append(_tile("med", "Mejores picks de jugadores", "Por % de acierto", _mejores_jugadores(p, pr)))
    return "".join(tiles)


def _bloque(titulo, cuerpo, ancho=False):
    return f'<div class="cx-b{" ancho" if ancho else ""}"><div class="cx-h">{titulo}</div>{cuerpo}</div>'


def _tabla(cab, filas):
    th = "".join(f"<th>{c}</th>" for c in cab)
    return f'<div class="fx-scroll"><table class="fx-tb"><thead><tr>{th}</tr></thead><tbody>{"".join(filas)}</tbody></table></div>'


def _contexto(p, pr):
    rl, rv = pr["rl"], pr["rv"]
    ids, logos = _ids(pr, p), _logos(p)
    esc = lambda ab: nh._img_escudo(ab, ids, logos, "s")   # noqa: E731
    bloques = []
    d = pr["descanso"]
    if d.get("l") or d.get("v"):
        filas = ""
        for ab, lado in ((rl, "l"), (rv, "v")):
            x = d.get(lado)
            if x:
                filas += (f'<div class="pf-m"><div>{esc(ab)} <b>{_e(ab)}</b> · {x["desc"]} día{"s" if x["desc"] != 1 else ""} de descanso '
                          f'{nh._pill("poco descanso", "med") if x["desc"] <= 3 else ""}</div>'
                          f'<div class="pf-s">{x["en7"]} partido{"s" if x["en7"] != 1 else ""} en 7 días · {x["en15"]} en 15 días'
                          f'{"" if x["todas"] else " · solo liga"}</div></div>')
        if d.get("l") and d.get("v") and abs(d["l"]["desc"] - d["v"]["desc"]) >= 2:
            quien = rl if d["l"]["desc"] > d["v"]["desc"] else rv
            filas += f'<div class="pf-s"><b>{_e(quien)}</b> llega más descansado.</div>'
        bloques.append(_bloque("😴 Descanso y carga", filas))
    forma = ""
    for ab, hist in ((rl, pr["h_l"]), (rv, pr["h_v"])):
        u = hist[-5:]
        if not u:
            continue
        letras = "".join(nh._pill("G" if _dif(r) > 0 else "P" if _dif(r) < 0 else "E", "bien" if _dif(r) > 0 else "mal" if _dif(r) < 0 else "med")
                         for r in u)
        forma += (f'<div class="pf-m"><div>{esc(ab)} <b>{_e(ab)}</b> {letras}</div><div class="pf-s">Últimos {len(u)} de liga: '
                  f'{sum(r["GF"] for r in u) / len(u):.1f} goles a favor · {sum(r["GC"] for r in u) / len(u):.1f} en contra · '
                  f'último cargado {_fecha(u[-1])}</div></div>')
    if forma:
        bloques.append(_bloque("📊 Forma actual", forma))
    if pr["duelo"]:
        filas = []
        for nombre, a, b, mas in pr["duelo"]:
            va = ' class="g"' if mas and a > b * 1.1 else ""
            vb = ' class="g"' if mas and b > a * 1.1 else ""
            filas.append(f"<tr><td>{nombre}</td><td{va}>{a:.1f}</td><td{vb}>{b:.1f}</td><td>{a + b:.1f}</td></tr>")
        bloques.append(_bloque("⚔️ Duelo de estadísticas", _tabla(["Esperado", _e(rl), _e(rv), "Total"], filas)
                               + '<div class="pf-s"><em>Lo que produce cada equipo cruzado con lo que concede el rival (últimos 15 de liga). '
                                 'El total da una idea del ritmo del partido.</em></div>'))
    gl, gv = pr["marcador_sim"]
    filas = [("Partido completo", gl, gv)]
    t = pr["tiempos"]
    nota = "Sin datos del descanso en la liga cargada."
    if t:
        f1 = (t[0][0] + t[1][0]) / 2
        l1, v1 = int(gl * f1 + 0.5), int(gv * f1 + 0.5)      # el 2.º tiempo es el resto, así siempre suman el marcador
        filas = [("1.er tiempo", l1, v1), ("2.º tiempo", gl - l1, gv - v1)] + filas
        nota = (f'Hubo gol en el 1.er tiempo en {t[0][1]} de {t[0][2]} partidos de {rl} y {t[1][1]} de {t[1][2]} de {rv}. '
                f'Probabilidad estimada de gol antes del descanso: {1 - math.exp(-pr["total"] * f1):.0%}.')
    filas = [f"<tr><td>{n}</td><td>{a}</td><td>{b}</td><td>{a + b}</td></tr>" for n, a, b in filas]
    bloques.append(_bloque("🕐 Marcador simulado por tiempo", _tabla(["Goles", _e(rl), _e(rv), "Total"], filas) + f'<div class="pf-s"><em>{_e(nota)}</em></div>'))
    h = pr["h2h"]
    if h:
        g, e = sum(_dif(r) > 0 for r in h), sum(_dif(r) == 0 for r in h)
        filas = "".join(f'<div>{_fecha(r)} · {"en casa" if r.get("Condicion") == "Local" else "de visita"}: {_e(rl)} '
                        f'<span class="{"ok" if _dif(r) > 0 else "mal" if _dif(r) < 0 else ""}">{r["GF"]:.0f}–{r["GC"]:.0f}</span> {_e(rv)}</div>'
                        for r in h[:5])
        cuerpo = (f'<div><b>{_e(rl)}: {g} ganados · {e} empates · {len(h) - g - e} perdidos</b></div>'
                  f'<div class="pf-s">Goles por partido: <b>{sum(r["GF"] + r["GC"] for r in h) / len(h):.1f}</b> · ambos anotaron en '
                  f'{sum(r["GF"] > 0 and r["GC"] > 0 for r in h)} de {len(h)}</div>{filas}')
    else:
        cuerpo = "<div><em>Sin enfrentamientos en las temporadas cargadas.</em></div>"
    bloques.append(_bloque("🆚 Cara a cara", cuerpo))
    ml = (p.get("cuotas") or {}).get("ml") or {}
    if all(ml.get(k) for k in ("local", "empate", "visita")):
        inv = [1 / ml["local"], 1 / ml["empate"], 1 / ml["visita"]]
        mod = _uno_x_dos(pr["m_modelo"])
        filas = [f'<tr><td>{n}</td><td>{m:.0%}</td><td>{i / sum(inv):.0%}</td><td>{(m - i / sum(inv)) * 100:+.0f} pp</td></tr>'
                 for n, m, i in zip((f"Gana {_e(rl)}", "Empate", f"Gana {_e(rv)}"), mod, inv)]
        bloques.append(_bloque("💰 Modelo vs casas", _tabla(["1X2", "Modelo", "Casas", "Diferencia"], filas)
                               + '<div class="pf-s"><em>Casas: cuotas de ESPN sin su margen.</em></div>'))
    return nh._plegable("🧭 Contexto del partido", f'<div class="cx-grid">{"".join(bloques)}</div>')


def _columnas(p, pr, fn, sin_datos=None):
    """Una columna por equipo; `fn(lado, datos)` devuelve el HTML (`sin_datos(lado)` si no hay datos de jugadores)."""
    ids, logos = _ids(pr, p), _logos(p)
    cols = []
    for ab, lado in ((pr["rl"], "l"), (pr["rv"], "v")):
        datos = pr["prof"].get(lado)
        cuerpo = fn(lado, datos) if datos else (sin_datos(lado) if sin_datos else _SIN_JUGADORES)
        cols.append(f'<div><div class="fc-eq">{nh._img_escudo(ab, ids, logos, "s")}<span>{_e(ab)}</span></div>{cuerpo}</div>')
    return f'<div class="pf-2 fc">{"".join(cols)}</div>'


def _seccion(titulo, cuerpo, nota=""):
    pie = f'<div class="pf-s fc-nota"><em>{nota}</em></div>' if nota else ""
    return nh._plegable(titulo, f'<div class="cx-b ancho">{cuerpo}{pie}</div>')


_SIN_JUGADORES = ('<div class="pf-s"><em>Sin datos de jugadores: «Datos de jugadores» está apagado o ESPN no entregó las alineaciones.'
                  '</em></div>')


def _bajas_simples(pr, lado):
    """Sin alineaciones: al menos la lista de lesionados y sancionados que publica ESPN."""
    det = pr.get("det_" + lado)
    if det is None:
        return '<div class="pf-s"><em>ESPN no entregó el parte de lesiones ahora.</em></div>'
    if not det:
        return '<div class="pf-s"><em>ESPN no reporta bajas.</em></div>'
    return "".join(f'<div class="bx-w"><div class="bx-r"><div class="bx-n"><b>{_e(d["nombre"])}</b></div>'
                   f'{nh._pill("Baja" if d["p"] >= 0.85 else "Duda", "mal" if d["p"] >= 0.85 else "med")}</div></div>'
                   for d in det) + _SIN_JUGADORES


def _html_foco(p, pr):
    def col(lado, d):
        filas = ['<div class="fc-r fc-h"><span>Jugador</span><span>Tiros actual</span><span>Antes</span><span>Cambio</span><span class="fc-sp-h"></span></div>']
        for j in d["foco"]:
            pill = nh._pill("Fuera" if j["p_no"] >= 0.85 else "Duda", "mal" if j["p_no"] >= 0.85 else "med") if j["p_no"] else ""
            dif = None if j["antes"] is None else j["act"] - j["antes"]
            cambio = ('<span class="fc-c"></span>' if dif is None or abs(dif) < 0.4
                      else f'<span class="fc-c {"up" if dif > 0 else "dn"}">{"▲" if dif > 0 else "▼"} {abs(dif):.1f}</span>')
            tope = max(j["ult"] + [1])
            spark = "".join(f'<i title="{x:.0f} tiros" style="height:{max(12, round(100 * x / tope))}%"></i>' for x in j["ult"])
            antes = "—" if j["antes"] is None else f'{j["antes"]:.1f}'
            filas.append(f'<div class="fc-w"><div class="fc-r{" fuera" if j["p_no"] >= 0.85 else ""}"><span class="fc-j">{_cara(pr, j)}'
                         f'<span class="fc-t"><b title="{_e(j["nombre"])}">{_e(j["nombre"])}</b><small>{pill}<span>titular {j["tit"]}/{j["n"]} · '
                         f'{j["ga"]} gol+asist.</span></small></span></span><span class="fc-p">{j["act"]:.1f}</span>'
                         f'<span class="fc-a">{antes}</span>{cambio}<span class="fc-s"><span class="pf-sp">{spark}</span></span></div></div>')
        return "".join(filas) if len(filas) > 1 else '<div class="pf-s"><em>Sin partidos suficientes.</em></div>'
    return _seccion("🔥 Jugadores en foco", _columnas(p, pr, col),
                    "Tiros por partido en sus últimos 5 apariciones frente a su promedio anterior. Gol+asist.: en esos mismos 5. "
                    "Las barras son sus tiros partido a partido (la última es la más reciente).")


def _rec(r):
    return f'{r["g"]}G-{r["e"]}E-{r["p"]}P ({r["dif"]:+.1f} goles por partido)'


def _html_bajas(p, pr):
    def col(lado, d):
        out = []
        if pr.get("det_" + lado) is None:
            out.append('<div class="pf-s"><em>ESPN no entregó el parte de lesiones ahora.</em></div>')
        if d["bajas"]:
            out.append(f'<div class="bx-t">Bajas<span>{len(d["bajas"])}</span></div>')
        for b in d["bajas"]:
            estado = str(b["estado"]).lower()
            pill = nh._pill("Baja" if ("out" in estado or "suspen" in estado) else "Duda", "mal" if ("out" in estado or "suspen" in estado) else "med")
            info = ""
            if b["larga"]:
                info = '<div class="pf-s">No aparece en los partidos cargados.</div>'
            else:
                info = (f'<div class="pf-s">{b["pj"]} partidos · {b["tit"]} de titular · {b["ga"]} gol+asist. · '
                        + (f'lleva {b["seguidos"]} sin jugar' if b["seguidos"] else "jugó el último") + '</div>')
                con, sin = b["con"], b["sin"]
                if con and sin and sin["n"] >= _MIN_SIN:
                    info += f'<div class="pf-s">Sin él: <b>{_rec(sin)}</b> en {sin["n"]} · con él: <b>{_rec(con)}</b> en {con["n"]}</div>'
                elif sin:
                    info += f'<div class="pf-s"><em>Solo {sin["n"]} partido(s) sin él: muy poco para concluir.</em></div>'
            if b["frac"] >= 0.01:
                info += f'<div class="pf-s">El modelo descuenta <b>{b["frac"]:.0%}</b> de los goles esperados del equipo.</div>'
            if b["absorben"]:
                quienes = "".join(f'<span class="bx-ab">{nh._cara_mini(a["nombre"], _foto(pr, a["jid"]))}{_e(a["nombre"])} <b>+{a["d"]:.1f}</b></span>'
                                  for a in b["absorben"])
                info += f'<div class="bx-abs"><span class="bx-ar">↳</span><span class="bx-abl">lo absorben</span>{quienes}</div>'
            sub = f'<small>{_e(b["lesion"][:90])}</small>' if b["lesion"] else ""
            out.append(f'<div class="bx-w"><div class="bx-r">{_cara(pr, b)}<div class="bx-n"><b>{_e(b["nombre"])}</b>{sub}</div>{pill}</div>{info}</div>')
        if d["regresos"]:
            out.append(f'<div class="bx-t">Regresos<span>{len(d["regresos"])}</span></div>')
            for r in d["regresos"]:
                out.append(f'<div class="bx-w"><div class="bx-r">{_cara(pr, r)}<div class="bx-n"><b>{_e(r["nombre"])}</b>'
                           f'<small>estuvo {r["perdidos"]} partidos sin jugar · titular en {r["tit"]} de {r["vuelta"]} desde su vuelta</small></div>'
                           f'{nh._pill("Volvió", "med")}</div></div>')
        if not d["bajas"] and not d["regresos"] and pr.get("det_" + lado) is not None:
            out.append('<div class="pf-s"><em>ESPN no reporta bajas y no hay regresos recientes.</em></div>')
        return "".join(out)
    return _seccion("🩺 Bajas y regresos", _columnas(p, pr, col, lambda lado: _bajas_simples(pr, lado)),
                    "Lesiones y sanciones según ESPN (en algunas ligas no las publica). «Lo absorben»: compañeros que suman más tiros, goles y "
                    "asistencias por partido cuando él no juega. Un regreso solo indica que volvió a jugar: la ausencia pudo ser por otro motivo.")


def _html_emparejamientos(p, pr):
    pares = pr.get("emparejamientos")
    if not pares:
        return _seccion("🛡️ Emparejamientos probables", '<div class="pf-s"><em>Faltan datos de jugadores para armar los onces.</em></div>')
    rl, rv = pr["rl"], pr["rv"]
    ids, logos = _ids(pr, p), _logos(p)

    def pista(j, rival_lado, otro_lado, rival_ab):
        if j["grupo"] not in ("Delantero", "Medio"):
            return ""
        x, y = pr["concede"][rival_lado].get(j["grupo"]), pr["concede"][otro_lado].get(j["grupo"])
        if x is None or y is None or abs(x - y) < 0.8:
            return ""
        grupo = "delanteros" if j["grupo"] == "Delantero" else "mediocampistas"
        txt = f"{rival_ab} concede {x:.1f} tiros por partido a {grupo}"
        return (f'<span class="em-t {"ok" if x > y else "mal"}" title="{_e(txt)}">'
                f'{"Defensa rival permisiva" if x > y else "Defensa rival cerrada"} {x - y:+.1f} tiros</span>')

    def lado(j, tag, der):
        return (f'<div class="em-j{" der" if der else ""}">{_cara(pr, j)}<div class="em-n"><b>{_e(j["nombre"])}</b>'
                f'<small><span class="pf-pos">{j["grupo"][:3].upper()}</span>{_e(j["dato"])}</small>{tag}</div></div>')
    filas = "".join(f'<div class="em-f">{lado(x["l"], pista(x["l"], "v", "l", rv), False)}<div class="em-c"><span class="em-vs">VS</span></div>'
                    f'{lado(x["v"], pista(x["v"], "l", "v", rl), True)}</div>' for x in pares)
    cab = f'<div class="em-cab"><span>{nh._img_escudo(rl, ids, logos, "s")}{_e(rl)}</span><span>{_e(rv)}{nh._img_escudo(rv, ids, logos, "s")}</span></div>'
    return _seccion("🛡️ Emparejamientos probables", cab + filas,
                    "Onces probables según quién viene siendo titular, cruzados por línea (no son marcas individuales ni la alineación oficial). "
                    "Las etiquetas comparan los tiros que permite cada equipo a esa posición.")


def _mercados_seguros(pr):
    rl, rv, m = pr["rl"], pr["rv"], pr["m"]
    cands = [(f"{rl} gana o empata", pr["p_l"] + pr["p_x"]), (f"{rv} gana o empata", pr["p_v"] + pr["p_x"]),
             ("Más de 1.5 goles", _p_mas(m, 1.5)), ("Más de 2.5 goles", _p_mas(m, 2.5)), ("Menos de 3.5 goles", 1 - _p_mas(m, 3.5)),
             ("Menos de 2.5 goles", 1 - _p_mas(m, 2.5)), (f"{rl} anota", _suma(m, lambda i, j: i > 0)),
             (f"{rv} anota", _suma(m, lambda i, j: j > 0)), ("Ambos anotan: Sí", pr["btts"]), ("Ambos anotan: No", 1 - pr["btts"])]
    return sorted((c for c in cands if c[1] >= 0.65), key=lambda c: -c[1])[:5]


def _html_picks(p, pr):
    def col(titulo, items):
        cuerpo = f'<div class="pk-lista">{"".join(items)}</div>' if items else '<div class="pk-vacio">Sin picks con suficiente confianza.</div>'
        return f'<div><div class="pk-tit">{titulo}</div>{cuerpo}</div>'

    def item(c):
        clase = "riesgo" if c["riesgo"] else "alto" if c["conf"] >= 0.85 else "med"
        ult = ", ".join(f"{x:.0f}" for x in c.get("ult5", []))
        pro = [f'Superó {c["linea"]:g} {_e(c["texto"])} en <b>{c["hit"]}</b> partidos de titular' + (f' (últimos 5: {ult}).' if ult else ".")]
        if abs(c["fr"] - 1) >= 0.03:
            pro.append(f'El rival {"permite más" if c["fr"] > 1 else "permite menos"} que el promedio ({c["fr"] - 1:+.0%}).')
        if c.get("rival"):
            pro.append(f'Ante este rival: {c["rival"][0]} de {c["rival"][1]}.')
        con = ["Tiene duda de jugar: confirma la alineación."] if c["riesgo"] else []
        if int(c["hit"].split("/")[1]) < 8:
            con.append("Muestra corta de partidos como titular.")
        con.append("Un cambio temprano, una lesión o empezar en el banco pueden arruinarlo.")
        ana = (f'<details class="pk-ana"><summary>🧠 Análisis del pick</summary><div class="an"><h5>Por qué es viable</h5><ul>'
               f'{"".join(f"<li>{x}</li>" for x in pro)}</ul><h5>Qué puede salir mal</h5><ul>{"".join(f"<li class=no>{x}</li>" for x in con)}</ul></div></details>')
        cuota = 1 / (max(c["conf"], 0.05) * _COMISION)
        return (f'<div class="pk-it {clase}"><span><b>{_e(c["nombre"])}</b>{" ⚠" if c["riesgo"] else ""} · {_e(_minimo(c))}{ana}</span>'
                f'<span class="pk-rc"><span class="pk-p">{c["conf"]:.0%}</span><span class="pk-cu est">cuota <b>~{cuota:.2f}</b></span></span></div>')
    cols = ""
    for ab, lado in ((pr["rl"], "l"), (pr["rv"], "v")):
        columna = col(f"🎯 {_e(ab)} · picks más seguros", [item(c) for c in pr.get("picks_" + lado) or []])
        notas = "".join(f'<div class="pk-nota">{n}</div>' for n in pr.get("notas_" + lado) or [])
        cols += f"<div>{columna}{notas}</div>"
    partido = [f'<div class="pk-it {"alto" if q >= 0.8 else "med"}"><span><b>{_e(n)}</b></span><span class="pk-rc"><span class="pk-p">{q:.0%}</span></span></div>'
               for n, q in _mercados_seguros(pr)]
    return nh._plegable("🎯 Picks más seguros", f'<div class="pk"><div class="pk-cols">{cols}</div>'
                        f'<div style="margin-top:12px">{col("⚽ Mercados del partido más probables (según el modelo)", partido)}</div></div>', "pks")


def _html_simulacion(p, pr):
    m = pr["m"]
    top = sorted(((i, j, m[i][j]) for i in range(len(m)) for j in range(len(m))), key=lambda x: -x[2])[:6]
    marc = "".join(f'<div><b>{i}-{j}</b>{q:.0%}</div>' for i, j, q in top)
    lineas = [f"<tr><td>Más de {x:g} goles</td><td>{_p_mas(m, x):.0%}</td><td>{1 - _p_mas(m, x):.0%}</td></tr>" for x in (0.5, 1.5, 2.5, 3.5, 4.5)]
    cuerpo = (f'<div class="cx-h">Marcadores más probables ({_e(pr["rl"])} – {_e(pr["rv"])})</div><div class="fx-marc">{marc}</div>'
              + _tabla(["Línea", "Más", "Menos"], lineas))
    for ab, lado in ((pr["rl"], "l"), (pr["rv"], "v")):
        d = pr["prof"].get(lado)
        if not d:
            cuerpo += f'<div class="pf-s"><em>Sin datos de jugadores de {_e(ab)}.</em></div>'
            continue
        filas, banco = [], False
        for f in d["sim"]:
            if not f["once"] and not banco:
                banco = True
                filas.append('<tr><td colspan="7"><b>Alternativas y rotación</b></td></tr>')
            rot = '<span class="fx-rot">rota</span>' if 0.25 < f["tit_rec"] / f["n_rec"] < 0.7 else ""
            filas.append(f'<tr><td><span class="fx-jn">{_cara(pr, f)}<span>{_e(f["nombre"])}{rot}</span></span></td>'
                         f'<td>{f["p_tit"]:.0%}</td><td>{f["tiros"]:.1f}</td><td>{f["tp"]:.1f}</td><td class="g">{f["gol"]:.0%}</td>'
                         f'<td>{f["asist"]:.0%}</td><td>{f["tarjeta"]:.0%}</td></tr>')
        cuerpo += (f'<div class="cx-h" style="margin-top:14px">{nh._img_escudo(ab, _ids(pr, p), _logos(p), "s")} {_e(ab)} · once probable</div>'
                   + _tabla(["Jugador", "Titular", "Tiros", "A puerta", "Gol", "Asiste", "Amarilla"], filas))
    return _seccion("🎲 Simulación de jugadores y rotaciones", cuerpo,
                    f"Titular: según sus titularidades en los últimos {_ROTACION_N} partidos de liga y su estado en ESPN. Gol y asistencia reparten "
                    "los goles esperados del equipo entre quienes probablemente jueguen. Son estimaciones: no hay datos de minutos.")


def pronostico_html(p, pr):
    """Todo lo que se ve al abrir la tarjeta de un partido."""
    rl, rv = pr["rl"], pr["rv"]
    pl, px, pv = pr["p_l"], pr["p_x"], pr["p_v"]
    gana = favorito_1x2(pr)
    pr["marcador_sim"] = gl, gv = marcador_simulado(pr, p.get("linea_total"))
    if gana is None:
        centro = f"Empate · {px:.0%}"
    else:
        centro = f'Gana {rl if gana == "l" else rv} · {max(pl, pv):.0%}'
    m = abs(pr["margen"])
    fuerza = "Muy parejo" if m < 0.3 else "Ligera ventaja" if m < 0.7 else "Ventaja clara" if m < 1.2 else "Amplia ventaja"
    secciones = _contexto(p, pr) + _html_foco(p, pr) + _html_bajas(p, pr) + _html_emparejamientos(p, pr)
    secciones += _html_picks(p, pr) + _html_simulacion(p, pr)
    return (f'<div class="pr"><div class="pr-marc">'
            f'<div class="pr-eq{" gana" if gana == "l" else ""}"><span class="pr-sg"><b>{_e(rl)}</b></span><span class="pr-pts">{gl}</span></div>'
            f'<div class="pr-mid">Pronóstico · marcador simulado<strong>{_e(centro)}</strong>{fuerza}</div>'
            f'<div class="pr-eq der{" gana" if gana == "v" else ""}"><span class="pr-pts">{gv}</span><span class="pr-sg"><b>{_e(rv)}</b></span></div></div>'
            f'<div class="pr-bar"><i style="width:{pl * 100:.1f}%"></i><i class="x" style="width:{px * 100:.1f}%"></i><i class="v" style="flex:1"></i></div>'
            f'<div class="fx-leg"><span>{_e(rl)} {pl:.0%}</span><span>Empate {px:.0%}</span><span>{_e(rv)} {pv:.0%}</span></div>'
            f'<div class="pr-tiles">{_recuadros(p, pr)}</div><div class="cx cxp">{secciones}</div></div>')
