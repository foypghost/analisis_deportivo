"""Fútbol · análisis completo de cada próximo partido, con el mismo diseño que la tarjeta de la NBA (nba_hoy.py).

    pronóstico → 4 recuadros (hándicap · favorito · total · mejores picks de jugadores) → desplegables:
    contexto del partido · jugadores en foco · bajas y regresos · emparejamientos probables · picks más seguros ·
    simulación de jugadores y rotaciones

Lo usa football_proximos.py. El estilo y las piezas visuales salen de nba_hoy.py, así las dos secciones se ven igual.
Los cálculos son propios del fútbol (modelo de Poisson, con empate). Si un dato no existe, la tarjeta lo dice: no se inventa.
"""
import math
from html import escape as _e
from itertools import chain

import pandas as pd

import football_lineas as fl
import football_modelo as fm
import football_recientes as fr
import nba_cuotas
import nba_hoy as nh
from common import ZONA

# --- Ajustes ---------------------------------------------------------------------------------------------------------
# Umbrales elegidos con 7.465 partidos pasados de 16 ligas (25/26 y 26/27): con cuota estimada desde 1.20 y al menos 75 % de
# probabilidad, los picks acertaron 79 % (tarjetas), 77 % (córners), 78 % (total) y 78 % (hándicap). Antes, con 1.30, 70 % y el historial
# mezclado en el %, acertaban 76, 73, 71 y 71 %. Con una cuota mínima más alta no se puede: una línea que paga 1.30 se cumple, como mucho, el 73 %.
_CUOTA_MIN, _CUOTA_MAX = 1.20, 2.20   # rango de cuota estimada de los picks del partido
_COMISION = 1.05                      # margen habitual de la casa
_COMISION_J = 1.11                    # en las líneas de jugadores se queda con más (medido con las cuotas de DraftKings)
_P_MIN_PICK = 0.75                    # con menos probabilidad no se ofrece pick
_HOLGURA_CUOTA, _HOLGURA_P = 0.04, 0.04   # la línea que ya se mostró se mantiene aunque pague esto menos u otra tenga este % más
_HIST_N = 20
_HIST_DECAY, _HIST_SEDE = 0.94, 1.4
_PESO_MERCADO = 0.85                  # mezcla modelo / casas (solo si ESPN publica las cuotas): las casas son lo más preciso
_MAX_DESVIO_TOTAL = 0.9               # goles: si el modelo se aleja más que esto de las casas, no hay pick de total
_FAV_SORPRESA = 0.22                  # el favorito se descarta si el rival gana con esta probabilidad o más
_FAV_FORMA_MIN = -0.8                 # goles de diferencia por partido (últimos 5 contra su promedio)
_MJ_MAX, _MJ_MIN = 4, 0.60
_VENTANA_J = 12                        # igual que _N_PARTIDOS_J en football_proximos
_ROTACION_N = 6                       # partidos que se miran para saber quién viene siendo titular
_MIN_SIN = 3                          # partidos mínimos sin un jugador para sacar conclusiones
_H2H_MIN = 3                          # cruces mínimos para que el cara a cara cambie un porcentaje
_BT_PARTIDOS = 250                    # partidos pasados con los que se comprueba el acierto
_BT_MIN = 50                          # picks mínimos para que esa comprobación diga algo
_BT_TOLERANCIA = 0.04                 # cuánto puede quedar el acierto real por debajo de lo prometido
_BT_MALO = 0.10                       # si queda más de esto por debajo (o bajo el 52 %), ese mercado deja de dar pick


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


def _suma_filas(filas):
    return sum(chain.from_iterable(filas))


# Estas tres se llaman cientos de miles de veces al comprobar el acierto: en vez de mirar casilla por casilla, toman el trozo de cada fila.
def _p_cubre(m, h, local):
    """Hándicap con línea terminada en .5 (no hay «push»)."""
    if local:
        return _suma_filas(f[:max(math.ceil(i + h), 0)] for i, f in enumerate(m))
    return _suma_filas(f[max(math.floor(i - h) + 1, 0):] for i, f in enumerate(m))


def _p_mas(m, x):
    k = math.floor(x) + 1
    return _suma_filas(f[max(k - i, 0):] for i, f in enumerate(m))


def _uno_x_dos(m):
    pl, pv = _suma_filas(f[:i] for i, f in enumerate(m)), _suma_filas(f[i + 1:] for i, f in enumerate(m))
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


def _llega(p, minimo=_P_MIN_PICK):
    """¿Llega al mínimo tal como se ve en la tarjeta (en % redondeado)? Así nunca se lee «70 %» en un pick rechazado por no llegar al 70 %."""
    return round(p * 100) >= round(minimo * 100)


# {id del partido: {mercado: [lado, línea]}}: lo que ya se mostró. Sin esto, una cuota que se mueve dos céntimos cambiaba «Más de 7.5 córners»
# por «Menos de 12.5». Solo se usa en la tarjeta (pr["vistas"]); la comprobación con partidos pasados no tiene memoria.
VISTAS: dict = {}


def _paga(pr, mercado, lado, v, cuota):
    """¿Llega a la cuota mínima, tal como se ve (con dos decimales)? A la línea ya mostrada se le perdona un poco."""
    vista = (pr.get("vistas") or {}).get(mercado) == [lado, v]
    return round(cuota, 2) >= round(_CUOTA_MIN - _HOLGURA_CUOTA * vista, 2)


def _elegir(pr, mercado, cands, lado):
    """La línea más probable, salvo que la ya mostrada siga valiendo: solo cambia si el pronóstico cambia de verdad. None sin candidatas."""
    mejor = max(cands, key=lambda c: c["p"], default=None)
    vistas = pr.get("vistas")
    if vistas is None or not mejor:
        return mejor
    fija = next((c for c in cands if [c[lado], c["v"]] == vistas.get(mercado)), None)
    if fija and fija["p"] + _HOLGURA_P >= mejor["p"] and (_llega(fija["p"]) or not _llega(mejor["p"])):
        mejor = fija
    vistas[mercado] = [mejor[lado], mejor["v"]]
    return mejor


def _etiqueta(p):
    return ("Alta", "alta") if _llega(p) else ("Baja", "baja")


def _dif(r):
    return r["GF"] - r["GC"]


def _fila_hist(titulo, hist, cumple):
    """«k de n» de esa línea en el historial, con los partidos donde falló ([] si no hay partidos)."""
    if not hist:
        return []
    fallos = [r for r in hist if not cumple(r)]
    return [(titulo, f"{len(hist) - len(fallos)} de {len(hist)}", _detalle(fallos, lambda r: f'{r["GF"]:.0f}-{r["GC"]:.0f}'))]


def _cand_handicap(pr, ab, rival, local):
    """La línea más fácil de este lado cuya cuota estimada entra en el rango. None si no hay.

    El % sale del modelo y las cuotas; el historial solo se muestra (mezclarlo bajaba el acierto: 71 % frente a 74 %)."""
    for h in (2.5, 1.5, 0.5, -0.5, -1.5, -2.5):
        cuota = _cuota_est(pr, lambda m: _p_cubre(m, h, local))
        if not _paga(pr, "handicap", local, h, cuota):
            continue
        if cuota > _CUOTA_MAX:
            return None
        p = _p_cubre(pr["m"], h, local)
        mias, suyas = (pr["h_l"], pr["h_v"]) if local else (pr["h_v"], pr["h_l"])
        filas = []
        for hist, cumple, titulo in ((mias, lambda r: _dif(r) + h > 0, f"{ab} cubrió {h:+g}"),
                                     (suyas, lambda r: -_dif(r) + h > 0, f"{rival} dejó cubrir")):
            filas += _fila_hist(titulo, hist, cumple)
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
        return {"ab": ab, "v": h, "p": p, "cuota": cuota, "filas": filas, "etq": _etiqueta(p), "local": local,
                "p_puro": _p_cubre(pr["m_modelo"], h, local)}
    return None


def _cumple_total(x, mas):
    return (lambda r: r["GF"] + r["GC"] > x) if mas else (lambda r: r["GF"] + r["GC"] < x)


def _forma_dif(filas):
    """Últimos 5: diferencia de goles media menos la de toda la ventana."""
    if len(filas) < 8:
        return None
    return sum(map(_dif, filas[-5:])) / 5 - sum(map(_dif, filas)) / len(filas)


def _revision_favorito(pr, c):
    """Las pruebas del favorito: [(requisito, ¿pasa?, dato medido, lo que se pide, texto si falla)]."""
    loc = c["local"]
    det = pr.get("det_l" if loc else "det_v")
    dudas = [d for d in det or [] if d["p"] < 0.85 and d["aporte"] >= 0.15]
    f = _forma_dif(pr["h_l"] if loc else pr["h_v"])
    sorpresa = pr["p_v"] if loc else pr["p_l"]
    return [("Probabilidad", _llega(c["p"]), f'{c["p"]:.0%}', f"mín. {_P_MIN_PICK:.0%}", f"no llega al {_P_MIN_PICK:.0%}"),
            ("Modelo sin mercado", c["p_puro"] >= 0.55, f'{c["p_puro"]:.0%}', "mín. 55%", "el modelo puro (sin mercado) no lo respalda"),
            ("Dudas por lesión", not dudas, "sin dato" if det is None else str(len(dudas)), "ninguna de peso", "tiene dudas de peso por lesión"),
            ("Racha (últ. 5)", f is None or f >= _FAV_FORMA_MIN, "sin dato" if f is None else f"{f:+.1f} gol",
             f"mín. {_FAV_FORMA_MIN:+.1f}", "viene a la baja en los últimos 5"),
            ("Gana el rival", sorpresa < _FAV_SORPRESA, f"{sorpresa:.0%}", f"menos de {_FAV_SORPRESA:.0%}", "la sorpresa del rival es muy posible")]


def picks_partido(pr, rl, rv):
    """(pick hándicap, candidato del favorito, pruebas que no pasó). El del favorito solo se ofrece si pasa todas."""
    cands = [c for c in (_cand_handicap(pr, rl, rv, True), _cand_handicap(pr, rv, rl, False)) if c]
    mejor = _elegir(pr, "handicap", cands, "local")
    if mejor and not _llega(mejor["p"]):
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
    lado = _p_mas(pr["m"], ref) >= 0.5
    cands = []
    for mas in (lado, not lado):          # los dos lados: en un partido parejo, «Menos de 3.5» puede ser lo más seguro
        for x in ((0.5, 1.5, 2.5, 3.5, 4.5) if mas else (4.5, 3.5, 2.5, 1.5, 0.5)):    # de la línea más fácil a la más difícil
            pf = (lambda m, x=x: _p_mas(m, x)) if mas else (lambda m, x=x: 1 - _p_mas(m, x))
            cuota = _cuota_est(pr, pf)
            if not _paga(pr, "total", mas, x, cuota):
                continue
            if cuota > _CUOTA_MAX:
                break
            cumple = _cumple_total(x, mas)
            filas = _fila_hist(f'En partidos de {pr["rl"]}', pr["h_l"], cumple) + _fila_hist(f'En partidos de {pr["rv"]}', pr["h_v"], cumple)
            if pr["h2h"]:
                filas.append(("Cara a cara", f'{sum(cumple(r) for r in pr["h2h"])} de {len(pr["h2h"])}'))
            p = pf(pr["m"])
            cands.append({"mas": mas, "v": x, "p": p, "cuota": cuota, "filas": filas, "etq": _etiqueta(p)})
            break                         # en cada lado basta la línea más fácil dentro del rango
    c = _elegir(pr, "total", cands, "mas")
    if c and _llega(c["p"]):
        return "pick", c
    if c:
        return "parejo", (f'{"Más" if c["mas"] else "Menos"} de {c["v"]:g} goles se queda en {c["p"]:.0%} '
                          f'(se pide al menos {_P_MIN_PICK:.0%}).')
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
    filas = _fila_hist(f'En partidos de {pr["rl"]}', pr["h_l"], cumple) + _fila_hist(f'En partidos de {pr["rv"]}', pr["h_v"], cumple)
    if pr["h2h"]:
        filas.append(("Cara a cara", f'{sum(cumple(r) for r in pr["h2h"])} de {len(pr["h2h"])}'))
    p = pr["btts"] if si else 1 - pr["btts"]
    return {"si": si, "p": p, "cuota": _cuota_est(pr, lambda m: _suma(m, lambda i, j: (i > 0 and j > 0) == si)),
            "filas": filas, "etq": _etiqueta(p)}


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
def _dia_local(f):
    return pd.Timestamp(f).tz_convert(ZONA).tz_localize(None).normalize()


def _descanso(reales, inicio, respaldo):
    """Días de descanso y carga reciente, contando TODAS las competiciones si ESPN responde (si no, solo la liga).
    `dias` = hace cuántos días jugó cada partido de los últimos 15."""
    hoy = _dia_local(inicio)
    fechas = [_dia_local(e["fecha"]) for e in reales or []] or [pd.Timestamp(r["Date"]).normalize() for r in respaldo]
    dias = [(hoy - f).days for f in fechas if f < hoy]
    if not dias:
        return None
    return {"desc": max(min(dias) - 1, 0), "en7": sum(x <= 7 for x in dias), "en15": sum(x <= 15 for x in dias), "todas": bool(reales),
            "dias": sorted({x for x in dias if x <= 15})}


def _resultado(e, espn_id):
    """Un partido real visto desde un equipo: goles a favor y en contra, rival, sede, torneo y fecha."""
    casa = e["local"]["id"] == str(espn_id)
    return {"gf": e["gl"] if casa else e["gv"], "gc": e["gv"] if casa else e["gl"], "rival": e["visita" if casa else "local"],
            "casa": casa, "torneo": e["torneo"], "fecha": _dia_local(e["fecha"]), "penales": e["penales"]}


def _de_liga(r):
    """Lo mismo, a partir de una fila de la liga cargada (respaldo si ESPN no responde)."""
    rival = str(r.get("Rival") or "?")
    return {"gf": int(r["GF"]), "gc": int(r["GC"]), "rival": {"abbr": rival[:3].upper(), "nombre": rival}, "casa": r.get("Condicion") == "Local",
            "torneo": "Liga", "fecha": pd.Timestamp(r["Date"]).normalize(), "penales": False}


def _reales(p, pr):
    """Descanso, forma y cara a cara con los partidos que de verdad jugó cada equipo (agenda de ESPN, todas las competiciones).

    Si ESPN no responde se usa la liga cargada, salvo en los equipos «estimados»: su historial es una referencia hecha con partidos
    de otros clubes, así que sirve para el modelo pero no se puede mostrar como suyo."""
    L, V = p["local"], p["visita"]
    inicio = pd.to_datetime(p["fecha"], utc=True)
    pr["descanso"], pr["forma"] = {}, {}
    for lado, eq in (("l", L), ("v", V)):
        propio = [] if eq.get("estimado") else pr["h_" + lado]
        try:
            reales = fr.jugados(eq.get("espn_id"), inicio)
        except Exception:  # noqa: BLE001
            reales = None
        pr["descanso"][lado] = _descanso(reales, inicio, propio)
        ofi = [_resultado(e, eq["espn_id"]) for e in reales or [] if fr.es_oficial(e)]
        pr["forma"][lado] = (ofi or [_de_liga(r) for r in propio])[-5:]
    try:
        cruces = fr.cruces_oficiales(L.get("espn_id"), V.get("espn_id"), inicio)
    except Exception:  # noqa: BLE001
        cruces = None
    pr["cruces"] = [_de_liga(r) for r in pr["h2h"]] if cruces is None else [_resultado(e, L["espn_id"]) for e in cruces]
    pr["cruces_espn"] = cruces is not None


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
def _avance(t, equipo, fecha):
    """Parte de la temporada que lleva jugada un equipo. Si hace dos meses que no juega, la temporada nueva aún no empieza."""
    d = t[t.Equipo == equipo]
    if d.empty:
        return None
    ultimo = d.loc[d.Date.idxmax()]
    if (pd.to_datetime(fecha, utc=True).tz_localize(None) - ultimo.Date).days > 55:
        return 0.0
    temp = t[t.Temporada == ultimo.Temporada]
    return fm.avance_temporada(int((temp.Equipo == equipo).sum()), temp.Equipo.nunique())


def descargas(t, p, liga_espn):
    """Lo que `preparar` va a necesitar de ESPN además de los jugadores. Quien llama lo pide todo a la vez: queda en la memoria de
    football_recientes y `preparar` ya no espera nada."""
    L, V, inicio = p["local"], p["visita"], pd.to_datetime(p["fecha"], utc=True)
    return ([lambda e=e: fr.jugados(e.get("espn_id"), inicio) for e in (L, V)]
            + [lambda: fr.cruces_oficiales(L.get("espn_id"), V.get("espn_id"), inicio)]
            + [lambda e=e: _hist_estadisticas(filas_equipo(t, e["fd"]), e, liga_espn) for e in (L, V)])


def _siglas(p):
    rl, rv = p["local"]["abbr"], p["visita"]["abbr"]
    return rl, rv + " (V)" if rl == rv else rv


def preparar(t, p, pr, liga_espn, dfs, bajas, prob_no):
    """Completa el pronóstico `pr` (de football_proximos) con picks, contexto y análisis de jugadores. pr["caras"] = {jugador: foto}
    de las dos plantillas, o None si alguna no llegó."""
    L, V = p["local"], p["visita"]
    rl, rv = _siglas(p)
    anclar(pr, p)
    pr.update(rl=rl, rv=rv, det_l=pr.get("bajas_l"), det_v=pr.get("bajas_v"), derbi=fm.es_derbi(L.get("fd"), V.get("fd")),
              h_l=filas_equipo(t, L["fd"]), h_v=filas_equipo(t, V["fd"]), h2h=cara_a_cara(t, L["fd"], V["fd"]))
    # tarjetas y córners: si la liga no los trae, salen de los últimos partidos de cada equipo en ESPN
    (pr["hs_l"], f_l), (pr["hs_v"], f_v) = (_hist_estadisticas(pr["h_l"], L, liga_espn), _hist_estadisticas(pr["h_v"], V, liga_espn))
    pr["fuente_st"] = "espn" if "espn" in (f_l, f_v) else "liga"
    pr["nom_v"] = V.get("nombre")
    pr["liga_ct"] = fm.promedios_conteo(t)
    pr["avance"] = _avance(t, L["fd"], p["fecha"])
    pr["duelo"] = _duelo(pr["h_l"], pr["h_v"])
    pr["tiempos"] = _tiempos(pr["h_l"], pr["h_v"])
    _reales(p, pr)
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
    caras = pr.pop("caras", None)
    if caras is not None:
        pr["fotos"] = {j: caras[j] for j in mostrados if caras.get(j)}
    elif mostrados:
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
[class*="st-key-fut_prox_fila_"] .fx-por{display:block;margin-top:9px;font-size:.62rem;font-style:normal;color:#94a3b8;text-align:center}
@media (max-width:560px){[class*="st-key-fut_prox_fila_"] .px.pm{gap:6px;justify-content:space-between}
[class*="st-key-fut_prox_fila_"] .px.pm .px-eq{flex-direction:column !important;justify-content:center;gap:4px;min-width:0;flex:1 1 0;text-align:center}
[class*="st-key-fut_prox_fila_"] .px.pm .px-eq>span{text-align:center}
[class*="st-key-fut_prox_fila_"] .px.pm .px-cen{flex:none}}
/* ---- Contexto del partido: 6 tarjetas. --l = local, --v = visita: el mismo color por equipo en todas ---- */
[class*="st-key-fut_prox_fila_"] .plg>.cx-grid.cfg{gap:14px;padding:14px;background:#f3f5f9}
.cx-b.cf{--l:#4f46e5;--v:#d97706;--x:#cbd5e1;display:flex;flex-direction:column;min-width:0;padding:16px 18px 15px;border:1px solid #dfe5ee;border-radius:14px;
  box-shadow:0 1px 2px rgba(15,23,42,.04);font-size:.8rem;line-height:1.4;color:#475569;font-variant-numeric:tabular-nums}
.cf .l{--c:var(--l)}.cf .v{--c:var(--v)}.cf .x{--c:var(--x)}
.cf-h{display:flex;align-items:baseline;justify-content:space-between;gap:10px;margin-bottom:14px}
.cf-h b{font-size:.95rem;font-weight:700;letter-spacing:-.01em;white-space:nowrap}
.cf-h span{font-size:.72rem;color:#64748b;text-align:right}
.cf-c{flex:1;display:flex;flex-direction:column;justify-content:space-between;gap:12px}
.cf-2{flex:1;display:flex;flex-direction:column;justify-content:center}
.cf-2+.cf-2{padding-top:14px;border-top:1px solid #edf1f6}
.cf-n{margin-top:14px;padding-top:11px;border-top:1px solid #edf1f6;font-size:.72rem;line-height:1.45;color:#64748b}
.cf-n b{font-weight:700;color:#334155}
.cf-eq{display:inline-flex;align-items:center;gap:7px;min-width:0}
.cf-eq b{font-size:.84rem;font-weight:700}
.cf-f{display:flex;align-items:center;justify-content:space-between;gap:10px}.cf-f>:last-child{flex:none}
.cf-s{font-size:.72rem;color:#64748b}
/* barra repartida entre los dos equipos */
.cf-bar{display:flex;gap:2px;height:6px}
.cf-bar i{display:block;min-width:2px;background:var(--c)}
.cf-bar i:first-child{border-radius:4px 0 0 4px}.cf-bar i:last-child{border-radius:0 4px 4px 0}
/* descanso: un cuadro por día, relleno si jugó */
.cf-dn{font-size:.76rem;color:#475569}.cf-dn b{margin-right:3px;font-size:1.3rem;font-weight:700;letter-spacing:-.02em;line-height:1}
.cf-cal{display:grid;grid-template-columns:repeat(16,1fr);gap:3px;margin:9px 0 6px}
.cf-cal i{height:16px;border-radius:3px;background:#edf1f6}
.cf-cal i.on{background:var(--c)}
.cf-cal i.hoy{background:#fff;box-shadow:inset 0 0 0 1.5px #64748b}
/* forma: marcador de cada partido */
.cf-fo{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:6px;margin-top:9px}
.cf-fo div{padding:6px 2px 5px;border-radius:8px;background:#f1f5f9;text-align:center;line-height:1.2}
.cf-fo b{display:block;font-size:.86rem;font-weight:700;white-space:nowrap}
.cf-fo small{display:block;margin-top:2px;font-size:.66rem;color:#475569;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cf-fo .g{background:#dcfce7}.cf-fo .g b{color:#166534}
.cf-fo .p{background:#fee2e2}.cf-fo .p b{color:#991b1b}
/* duelo */
.cf-du{display:grid;grid-template-columns:3rem 1fr 3rem;align-items:baseline;margin-bottom:5px;text-align:center}
.cf-du b{font-size:.92rem;font-weight:500;color:#475569;text-align:left}.cf-du b:last-child{text-align:right}
.cf-du b.g{font-weight:700;color:#0f172a}
.cf-du span{color:#334155}.cf-du em{margin-left:4px;font-size:.72rem;color:#64748b}
/* marcador por tiempos */
.cf-ls{display:grid;align-items:stretch;text-align:center}
.cf-ls>span{display:flex;align-items:center;justify-content:center;padding:9px 0;border-top:1px solid #edf1f6;font-size:.95rem;color:#475569}
.cf-ls>.h{padding:0 0 7px;border-top:0;font-size:.72rem;color:#64748b}
.cf-ls>.e{justify-content:flex-start}
.cf-ls>.fin{font-size:1.15rem;font-weight:700;color:#0f172a}.cf-ls>.h.fin{font-size:.72rem;font-weight:600;color:#334155}
.cf-ls>.t{padding:7px 0;font-size:.78rem;font-weight:400;color:#64748b}
.cf-me{height:6px;margin-top:6px;border-radius:4px;background:#e2e8f0;overflow:hidden}.cf-me i{display:block;height:100%;border-radius:4px;background:#334155}
/* cara a cara */
.cf-hh{display:grid;grid-template-columns:1fr auto 1fr;align-items:end;gap:8px;margin-bottom:8px}
.cf-hh>div{display:flex;align-items:center;gap:9px;line-height:1.1}.cf-hh>div:last-child{flex-direction:row-reverse;text-align:right}
.cf-hh strong{display:block;font-size:1.5rem;font-weight:700;letter-spacing:-.02em;color:#0f172a}
.cf-hh small{display:block;font-size:.7rem;color:#64748b}
.cf-hh>.m{display:block;text-align:center}.cf-hh>.m strong{font-size:1.1rem;font-weight:600;color:#475569}
.cf-pa{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:baseline;gap:6px;padding:5px 0;border-top:1px solid #edf1f6}
.cf-pa>span:first-child{min-width:0;font-size:.72rem;color:#334155;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cf-pa small{margin-left:5px;font-size:.7rem;color:#64748b}
.cf-ma{display:grid;grid-template-columns:1.9rem 2.6rem 1.9rem;align-items:baseline;gap:3px;text-align:center}
.cf-ma em{font-size:.74rem;text-align:right}.cf-ma em:last-child{text-align:left}
.cf-ma em.g{font-weight:700;color:#0f172a}
.cf-ma b{font-size:.88rem;font-weight:700;white-space:nowrap}
/* modelo frente a las casas: punto lleno = modelo, aro = casas */
.cf-mc{display:grid;grid-template-columns:1fr 3.6rem 3.2rem 2.4rem;align-items:baseline;text-align:right}
.cf-mc>span:first-child{text-align:left;color:#334155}
.cf-mc.h{font-size:.72rem;color:#64748b}
.cf-mc.h .cf-pt{width:8px;height:8px;margin-right:5px}
.cf-mc .p{font-size:.95rem;font-weight:700;color:#0f172a}
.cf-mc .k{font-size:.95rem}
.cf-tr{position:relative;height:2px;margin:12px 6px 6px;border-radius:2px;background:#e2e8f0}
.cf-tr u{position:absolute;top:0;height:2px;background:#64748b;text-decoration:none}
.cf-pt{flex:none;display:inline-block;width:9px;height:9px;border-radius:50%;background:#0f172a}
.cf-pt.c{background:#fff;box-shadow:inset 0 0 0 2px #64748b}
.cf-tr .cf-pt{position:absolute;top:1px;width:11px;height:11px;margin:-5.5px 0 0 -5.5px;outline:2px solid #fff}
@media (max-width:1100px){.cx-grid.cfg{grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr))}}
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
        if pr.get("en_camino"):
            motivo = "Cargando los jugadores…"
        elif not pr.get("con_picks"):
            motivo = "Activa «Datos de jugadores» (o ESPN no entregó alineaciones de estos equipos)"
        else:
            motivo = "Ningún jugador tiene un pick con suficiente confianza"
        filas = f'<span class="mj-v">{motivo}</span>'
    return f'<span class="mj-g"><span class="mj-c">{filas}</span></span>'


_CONTEOS = {   # tarjetas y córners del partido: columnas, líneas posibles y cómo se nombran
    "tarjetas": {"cols": ("Amarillas", "AmarillasRival"), "lineas": (1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5), "rot": "tarjetas",
                 "uno": "amarilla", "varios": "amarillas", "esperadas": "Amarillas esperadas", "icono": "🟨"},
    "corners": {"cols": ("Corners", "CornersRival"), "lineas": (6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5, 13.5), "rot": "córners",
                "uno": "córner", "varios": "córners", "esperadas": "Córners esperados", "icono": "🚩"},
}
_PRIOR_CONTEO = 4          # fueras de juego y minutos de gol (football_proximos): partidos «imaginarios» para no exagerar,
_PESO_RACHA = 0.5          # peso extra de cada uno de los últimos 5 partidos
_PESO_H2H = 1.0            # y de cada cruce entre ambos
_MIN_CONTEO = 8            # partidos mínimos con el dato, por equipo


def _total_de(r, cols):
    a, b = _val(r, cols[0]), _val(r, cols[1])
    return None if a is None or b is None else a + b


def _hist_estadisticas(h, eq, liga_espn, cols=("Amarillas", "AmarillasRival", "Corners", "CornersRival")):
    """Historial para tarjetas y córners. Si la liga cargada no trae esos datos (Brasil, Argentina, MLS, Liga MX… en football-data
    solo vienen los resultados), se usan los últimos partidos del equipo en ESPN, que sí traen amarillas y córners de cada partido.
    Devuelve (filas, «espn» | «liga»)."""
    con_dato = sum(1 for r in h if all(_val(r, c) is not None for c in cols[:2]) or all(_val(r, c) is not None for c in cols[2:]))
    if con_dato >= _MIN_CONTEO or not eq.get("espn_id") or not liga_espn:
        return h, "liga"
    try:
        d = fr.ultimos(eq["espn_id"], eq.get("fd") or eq.get("nombre"), _HIST_N, liga_espn)
    except Exception:  # noqa: BLE001
        return h, "liga"
    filas = d.to_dict("records") if d is not None and len(d) else []
    n_espn = sum(1 for r in filas if all(_val(r, c) is not None for c in cols[:2]) or all(_val(r, c) is not None for c in cols[2:]))
    return (filas, "espn") if n_espn > con_dato else (h, "liga")


def _linea_esperada(pr, clave, esperado):
    """La mejor línea de amarillas o córners cuando se esperan `esperado` en el partido."""
    ops = []
    for x in _CONTEOS[clave]["lineas"]:
        p = fm.prob_mas(clave, esperado, x)
        ops += [{"v": x, "mas": mas, "p": q, "cuota": 1 / (max(q, 0.01) * _COMISION)} for mas, q in ((True, p), (False, 1 - p))]
    en_rango = [o for o in ops if _paga(pr, clave, o["mas"], o["v"], o["cuota"]) and o["cuota"] <= _CUOTA_MAX]
    a = _elegir(pr, clave, en_rango, "mas") if en_rango else min(ops, key=lambda o: abs(o["p"] - 0.62))
    a.update(es_pick=bool(en_rango) and _llega(a["p"]), etq=_etiqueta(a["p"]), esperado=esperado, filas=[])
    return a


def linea_conteo(pr, clave):
    """La mejor línea (una sola) de amarillas o córners del partido. None si faltan datos.

    El total esperado sale de football_modelo (liga, equipos, guion del partido, derbi, árbitro…). De todas las líneas «más» y
    «menos» se elige la más probable cuya cuota estimada está dentro del rango de picks. El historial solo se muestra."""
    c = _CONTEOS[clave]
    hists = [[r for r in h if _total_de(r, c["cols"]) is not None] for h in (pr.get("hs_l") or pr["h_l"], pr.get("hs_v") or pr["h_v"])]
    if min(map(len, hists)) < _MIN_CONTEO:
        return None
    liga = pr.get("liga_ct")
    if pr.get("fuente_st") == "espn" or not (liga or {}).get(c["cols"][0]):
        liga = fm.medias_de(hists[0] + hists[1])
    arb = (liga.get("arbitros") or {}).get(pr.get("arbitro"))
    esperado = fm.conteo_esperado(clave, *hists, liga, pr.get("margen"), pr.get("total"), pr.get("derbi"), pr.get("avance"), arb)
    a = _linea_esperada(pr, clave, esperado)

    def cumple(r):
        return (_total_de(r, c["cols"]) > a["v"]) == a["mas"]
    h2h = [r for r in pr["h2h"] if _total_de(r, c["cols"]) is not None]
    if not h2h and pr.get("fuente_st") == "espn":   # cruces directos dentro de los partidos de ESPN
        h2h = [r for r in hists[0] if str(r.get("Rival") or "").lower() == str(pr.get("nom_v") or "").lower()][-10:]
    filas = []
    for ab, h in zip((pr["rl"], pr["rv"]), hists):
        filas.append((f"En partidos de {ab}", f"{sum(map(cumple, h))} de {len(h)}",
                      _detalle([r for r in h if not cumple(r)], lambda r: f'{_total_de(r, c["cols"]):.0f} {c["varios"]}')))
    if h2h:
        filas.append(("Cara a cara", f"{sum(map(cumple, h2h))} de {len(h2h)}"))
    if clave == "tarjetas" and arb is not None:
        dif = math.exp(arb) - 1
        filas.append((f'Árbitro: {pr["arbitro"]}', "en la media" if abs(dif) < 0.03 else f'{abs(dif):.0%} {"más" if dif > 0 else "menos"} tarjetas'))
    ctx = [x for x in ("derbi" if pr.get("derbi") else None,
                       {"parejo": "partido parejo", "desigual": "partido desigual"}.get(fm.guion(pr.get("margen")))) if x]
    if ctx:
        filas.append(("Contexto", " · ".join(ctx)))
    if pr.get("fuente_st") == "espn":
        filas.append(("Fuente", "ESPN · todas las competiciones"))
    a["filas"] = filas
    return a


def _cuotas_guardadas(r):
    """Cuotas que tenía el partido antes de jugarse (columnas Cuota* de football.partidos_por_equipo), con la forma de las de
    ESPN, para anclar el pronóstico igual que en vivo. {} si el archivo no trae cuotas."""
    ml = {"local": _val(r, "CuotaL"), "empate": _val(r, "CuotaE"), "visita": _val(r, "CuotaV")}
    over, under = _val(r, "CuotaMas25"), _val(r, "CuotaMenos25")
    if not all(ml.values()) and not (over and under):
        return {}
    return {"cuotas": {"ml": ml, "over": over, "under": under}, "linea_total": 2.5 if over and under else None}


def comprobar(t, pronostico_base, completar, n_partidos=_BT_PARTIDOS):
    """Prueba «hacia atrás»: para cada uno de los últimos partidos de la liga arma el pick SOLO con lo que se sabía antes de
    jugarlo y revisa si acertó. Devuelve {mercado: (aciertos, picks, probabilidad media prometida)}.

    El total y el hándicap se prueban dos veces: con las cuotas que tenía el partido (como en vivo cuando ESPN las publica) y sin
    ellas («…_sin_cuotas», como en vivo cuando no las publica). No incluye lesiones (no hay registro de las de cada partido)."""
    base = t.dropna(subset=["GF", "GC"]).sort_values("Date", kind="stable")
    por_equipo = {}
    for r in base.to_dict("records"):
        por_equipo.setdefault(r["Equipo"], []).append(r)
    res = {k: [0, 0, 0.0] for k in ("tarjetas", "corners", "total", "handicap", "total_sin_cuotas", "handicap_sin_cuotas")}

    def anotar(k, acierto, prob):
        res[k][0] += bool(acierto)
        res[k][1] += 1
        res[k][2] += prob

    equipos = base.groupby("Temporada").Equipo.nunique()
    antes_de, previa, liga_ct, medias = {}, None, None, None
    for juego in base[base.Condicion == "Local"].tail(n_partidos).to_dict("records"):
        fecha, nl, nv = juego["Date"], juego["Equipo"], juego["Rival"]
        todo_l = [r for r in por_equipo.get(nl, []) if r["Date"] < fecha]
        todo_v = [r for r in por_equipo.get(nv, []) if r["Date"] < fecha]
        pr = {"h_l": todo_l[-_HIST_N:], "h_v": todo_v[-_HIST_N:], "h2h": [r for r in todo_l if r["Rival"] == nv][::-1][:10],
              "rl": "L", "rv": "V", "derbi": fm.es_derbi(nl, nv), "arbitro": juego.get("Arbitro")}
        if fecha != previa:                                  # la tabla «antes del partido» sirve para todos los del mismo día
            antes_de, previa = base[base.Date < fecha], fecha
            liga_ct = fm.promedios_conteo(antes_de)
            medias = fm.promedios_liga(antes_de) if len(antes_de) else None
        temp = juego["Temporada"]
        pr.update(liga_ct=liga_ct, avance=fm.avance_temporada(sum(r["Temporada"] == temp for r in todo_l), equipos[temp]))
        modelo = pronostico_base(antes_de, nl, nv, medias, (todo_l, todo_v)) if medias else None
        if modelo:
            dif, goles = juego["GF"] - juego["GC"], juego["GF"] + juego["GC"]
            previas = _cuotas_guardadas(juego)
            for sufijo, partido in (("", previas), ("_sin_cuotas", {})):
                x = {**pr, **completar(modelo)}
                anclar(x, partido)
                if not sufijo:
                    pr.update(margen=x["margen"], total=x["total"])     # guion probable: mueve los córners y las tarjetas
                mejor = picks_partido(x, "L", "V")[0]
                if mejor:
                    anotar("handicap" + sufijo, (dif if mejor["local"] else -dif) + mejor["v"] > 0, mejor["p"])
                tipo, a = pick_total(x, partido.get("linea_total"))
                if tipo == "pick":
                    anotar("total" + sufijo, (goles > a["v"]) == a["mas"], a["p"])
        for clave, c in _CONTEOS.items():
            real = _total_de(juego, c["cols"])
            a = linea_conteo(pr, clave) if real is not None else None
            if a and a["es_pick"]:
                anotar(clave, (real > a["v"]) == a["mas"], a["p"])
    return {k: (ok, n, suma / n if n else 0.0) for k, (ok, n, suma) in res.items()}


def clave_prueba(pr, mercado):
    """Qué prueba hacia atrás corresponde: el total y el hándicap se miden sin cuotas si ESPN no las publicó para este partido."""
    if mercado in ("total", "handicap") and pr.get("total_mercado") is None and pr.get("margen_mercado") is None:
        if (mercado + "_sin_cuotas") in (pr.get("comprobado") or {}):
            return mercado + "_sin_cuotas"
    return mercado


def sello(pr, mercado):
    """Estado del acierto comprobado de un mercado: 'bien' · 'flojo' · 'malo' · 'sin' (no hay base para opinar)."""
    dato = (pr.get("comprobado") or {}).get(clave_prueba(pr, mercado))
    if not dato or dato[1] < _BT_MIN:
        return "sin"
    ok, n, prometido = dato
    real = ok / n
    return "malo" if real < max(0.52, prometido - _BT_MALO) else "flojo" if real < prometido - _BT_TOLERANCIA else "bien"


def _segun_prueba(pr, mercado, a, es_pick):
    """(etiqueta, ¿es pick?) según el acierto comprobado: si no ha funcionado deja de ser pick; si rinde menos, confianza baja."""
    estado = sello(pr, mercado)
    if estado == "malo":
        return None, False
    etq = a.get("etq") if es_pick else None
    if etq and estado == "flojo":
        etq = ("Baja", "baja")
    elif etq and estado == "sin" and etq[1] == "alta":
        etq = ("Media", "media")
    return etq, es_pick


def _recuadro_conteo(p, pr, clave):
    c = _CONTEOS[clave]
    if "esperados" in pr:       # partido guardado: solo se conoce el total que se esperaba
        if clave not in pr["esperados"]:
            return ""
        a = _linea_esperada(pr, clave, pr["esperados"][clave])
    else:
        a = linea_conteo(pr, clave)
    if not a:
        return _tile("", f'{c["icono"]} {c["rot"]}', "Sin datos",
                     f'No hay al menos {_MIN_CONTEO} partidos con {c["varios"]} de cada equipo (ni en la liga ni en ESPN).')
    n = math.floor(a["v"]) + 1 if a["mas"] else math.floor(a["v"])
    expl = f'Se cumple si hay {n} {c["uno"] if n == 1 else c["varios"]} o {"más" if a["mas"] else "menos"} en el partido'
    etq, es_pick = _segun_prueba(pr, clave, a, a["es_pick"])
    cuerpo = nh._sub_pick(a, [(c["esperadas"], f'{a["esperado"]:.1f}')], etq, a["filas"], expl=expl, ids=_ids(pr, p), logos=_logos(p))
    if not es_pick:
        if not a["es_pick"]:
            motivo = f"ninguna línea llega al {_P_MIN_PICK:.0%} con cuota estimada de {_CUOTA_MIN:.2f} o más."
        else:
            motivo = "en esta liga este mercado no cumplió lo que prometía en los partidos pasados."
        cuerpo += f'<span class="fx-por">Sin pick: {_e(motivo)}</span>'
    rot = f'{c["icono"]} Pick {c["rot"]}' if es_pick else f'{c["icono"]} {c["rot"]} · sin pick'
    return _tile("med" if es_pick else "", rot, f'{"▲ Más" if a["mas"] else "▼ Menos"} {a["v"]:g}', cuerpo)


def _recuadros(p, pr):
    rl, rv = pr["rl"], pr["rv"]
    ids, logos = _ids(pr, p), _logos(p)

    def sub(a, filas, expl):
        return nh._sub_pick(a, filas, a.get("etq"), a.get("filas"), expl=expl, ids=ids, logos=logos)
    # fila fija: tarjetas · córners · total de goles · jugadores. Los picks de resultado se agregan solo cuando existen.
    tiles = [_recuadro_conteo(p, pr, "tarjetas"), _recuadro_conteo(p, pr, "corners")]
    lt = p.get("linea_total")
    tipo, a = pick_total(pr, lt)
    motivo = ""
    if tipo != "pick":      # sin pick: igual se muestra UNA línea (la de las casas o 2.5), sin etiqueta de confianza
        motivo = a or f"ninguna línea tiene cuota estimada entre {_CUOTA_MIN:.2f} y {_CUOTA_MAX:.2f}."
        x = math.floor(float(lt or 2.5)) + 0.5
        mas = _p_mas(pr["m"], x) >= 0.5
        pf = lambda m: _p_mas(m, x) if mas else 1 - _p_mas(m, x)   # noqa: E731
        hist = [y for ab, h in ((rl, pr["h_l"]), (rv, pr["h_v"])) for y in _fila_hist(f"En partidos de {ab}", h, _cumple_total(x, mas))]
        a = {"v": x, "mas": mas, "p": pf(pr["m"]), "cuota": _cuota_est(pr, pf), "filas": hist, "etq": None}
    filas = [("Goles simulados", str(sum(pr["marcador_sim"]))), ("Línea casas", f"{float(lt):g}" if lt else "sin dato")]
    n = math.floor(a["v"]) + 1 if a["mas"] else math.floor(a["v"])
    expl = f'Se cumple si hay {n} gol{"es" if n != 1 else ""} o {"más" if a["mas"] else "menos"}'
    etq, es_pick = _segun_prueba(pr, "total", a, tipo == "pick")
    cuerpo = sub({**a, "etq": etq}, filas, expl) + (f'<span class="fx-por">Sin pick: {_e(motivo)}</span>' if motivo else "")
    tiles.append(_tile("med" if es_pick else "", "Pick total" if es_pick else "Total · sin pick",
                       f'{"▲ Más" if a["mas"] else "▼ Menos"} {a["v"]:g}', cuerpo))
    if "esperados" not in pr:
        tiles.append(_tile("med", "Mejores picks de jugadores", "Por % de acierto", _mejores_jugadores(p, pr)))
    mejor, fav, fallos = picks_partido(pr, rl, rv)
    if mejor:
        etq, es_pick = _segun_prueba(pr, "handicap", mejor, True)
        tiles.append(_tile("med" if es_pick else "", "Pick hándicap" if es_pick else "Hándicap · sin pick",
                           f'{_esc(p, pr, mejor["ab"])} {mejor["v"]:+g}',
                           sub({**mejor, "etq": etq}, [], _explica(mejor["ab"], mejor["v"]))))
    if fav and not fallos:
        tiles.append(_tile("med", "Pick favorito", f'{_esc(p, pr, fav["ab"])} {fav["v"]:+g}', sub(fav, [], _explica(fav["ab"], fav["v"]))))
    elif not fav:
        a = pick_ambos(pr)
        if _llega(a["p"]):
            tiles.append(_tile("med", "Pick ambos anotan", f'Ambos anotan: {"Sí" if a["si"] else "No"}',
                               sub(a, [], "Se cumple si los dos marcan" if a["si"] else "Se cumple si al menos uno no marca")))
    return "".join(tiles)


def recuadros_guardados(p, pr, esperados):
    """Los mismos recuadros con lo que se guarda de todos los partidos: los goles del modelo y `esperados` = {mercado: total}. Sin el
    historial de los equipos ni los jugadores, que solo se piden al abrir el análisis."""
    pr["rl"], pr["rv"] = _siglas(p)
    anclar(pr, p).update(h_l=[], h_v=[], h2h=[], esperados=esperados)
    pr["marcador_sim"] = marcador_simulado(pr, p.get("linea_total"))
    return _recuadros(p, pr)


def _tabla(cab, filas):
    th = "".join(f"<th>{c}</th>" for c in cab)
    return f'<div class="fx-scroll"><table class="fx-tb"><thead><tr>{th}</tr></thead><tbody>{"".join(filas)}</tbody></table></div>'


def _fecha_corta(f):
    return f"{f.day} {nh._MESES[f.month - 1]} {f:%y}"


def _plural(n, uno, varios=None):
    return f"{n} {uno if n == 1 else varios or uno + 's'}"


def _tarjeta(titulo, cuerpo, dato="", nota=""):
    """Una de las 6 tarjetas del contexto: título, dato breve a la derecha, cuerpo y nota al pie."""
    return (f'<div class="cx-b cf"><div class="cf-h"><b>{titulo}</b><span>{dato}</span></div><div class="cf-c">{cuerpo}</div>'
            + (f'<div class="cf-n">{nota}</div>' if nota else "") + "</div>")


def _barra(*partes):
    """Barra repartida: (clase de color, valor). Los que valen 0 no se dibujan."""
    return '<div class="cf-bar">' + "".join(f'<i class="{c}" style="flex:{v:.3f}"></i>' for c, v in partes if v > 0) + "</div>"


def _ctx_descanso(pr, eq):
    rl, rv, d = pr["rl"], pr["rv"], pr["descanso"]
    filas = ""
    for ab, lado in ((rl, "l"), (rv, "v")):
        x = d.get(lado)
        if not x:
            filas += f'<div class="cf-2"><div class="cf-f">{eq(ab)}<span class="cf-s">Sin partidos recientes</span></div></div>'
            continue
        cal = "".join(f'<i class="{"on" if k in x["dias"] else ""}" title="{"Jugó" if k in x["dias"] else "Sin partido"} {k} días antes"></i>'
                      for k in range(15, 0, -1))
        corto = nh._pill("Poco descanso", "med") if x["desc"] <= 3 else ""
        filas += (f'<div class="cf-2 {lado}"><div class="cf-f">{eq(ab)}<span class="cf-dn"><b>{x["desc"]}</b>'
                  f'{"día" if x["desc"] == 1 else "días"} de descanso</span></div>'
                  f'<div class="cf-cal">{cal}<i class="hoy" title="Este partido"></i></div>'
                  f'<div class="cf-f cf-s"><span>{_plural(x["en7"], "partido")} en 7 días, {x["en15"]} en 15{"" if x["todas"] else " (solo liga)"}</span>'
                  f'{corto}</div></div>')
    nota = "Cada cuadro es un día; los de color, días con partido."
    if d.get("l") and d.get("v"):
        dif = d["l"]["desc"] - d["v"]["desc"]
        if abs(dif) >= 2:
            nota = f"<b>{_e(rl if dif > 0 else rv)}</b> llega con {abs(dif)} días más de descanso. " + nota
    return _tarjeta("Descanso y carga", filas, "Últimos 15 días", nota)


def _ctx_forma(pr, eq):
    filas = ""
    for ab, lado in ((pr["rl"], "l"), (pr["rv"], "v")):
        u = pr["forma"].get(lado)
        if not u:
            filas += f'<div class="cf-2"><div class="cf-f">{eq(ab)}<span class="cf-s">Sin partidos recientes</span></div></div>'
            continue
        g, e = sum(r["gf"] > r["gc"] for r in u), sum(r["gf"] == r["gc"] for r in u)
        celdas = ""
        for r in u:
            letra = "g" if r["gf"] > r["gc"] else "p" if r["gf"] < r["gc"] else "e"
            det = (f'{ {"g": "Ganó", "e": "Empató", "p": "Perdió"}[letra]} {r["gf"]}–{r["gc"]} {"en casa" if r["casa"] else "de visita"} '
                   f'contra {r["rival"]["nombre"]}, {r["torneo"]}, {_fecha_corta(r["fecha"])}')
            celdas += f'<div class="{letra}" title="{_e(det)}"><b>{r["gf"]}–{r["gc"]}</b><small>{_e(r["rival"]["abbr"])}</small></div>'
        filas += (f'<div class="cf-2"><div class="cf-f">{eq(ab)}<span class="cf-s">{g}G {e}E {len(u) - g - e}P, goles {sum(r["gf"] for r in u)}–'
                  f'{sum(r["gc"] for r in u)}</span></div><div class="cf-fo">{celdas}</div></div>')
    return _tarjeta("Forma actual", filas, "Últimos 5 oficiales", "Goles del equipo primero. El más reciente, a la derecha.")


def _ctx_duelo(pr, eq, estimados):
    rl, rv = pr["rl"], pr["rv"]
    if not pr["duelo"]:
        return _tarjeta("Duelo de estadísticas", '<div class="cf-s">La liga cargada no trae tiros, córners ni tarjetas de estos equipos.</div>')
    filas = f'<div class="cf-f">{eq(rl)}{eq(rv)}</div>'
    for nombre, a, b, mas in pr["duelo"]:
        ga, gb = ' class="g"' if mas and a > b * 1.1 else "", ' class="g"' if mas and b > a * 1.1 else ""
        filas += (f'<div><div class="cf-du"><b{ga}>{a:.1f}</b><span>{nombre}<em>{a + b:.1f} en total</em></span><b{gb}>{b:.1f}</b></div>'
                  f'{_barra(("l", a), ("v", b))}</div>')
    return _tarjeta("Duelo de estadísticas", filas, "Cifra esperada",
                    "Lo que produce cada equipo cruzado con lo que concede su rival (últimos 15 de liga)." + estimados)


def _ctx_tiempos(pr, eq, estimados):
    rl, rv, t = pr["rl"], pr["rv"], pr["tiempos"]
    gl, gv = pr["marcador_sim"]
    cols, pie, nota = [("Final", gl, gv)], "", "La liga cargada no trae los goles por tiempo."
    if t:
        f1 = (t[0][0] + t[1][0]) / 2
        l1, v1 = int(gl * f1 + 0.5), int(gv * f1 + 0.5)      # el 2.º tiempo es el resto, así siempre suman el marcador
        cols = [("1T", l1, v1), ("2T", gl - l1, gv - v1)] + cols
        q = 1 - math.exp(-pr["total"] * f1)
        pie = (f'<div><div class="cf-f"><span>Gol antes del descanso</span><b>{q:.0%}</b></div>'
               f'<div class="cf-me"><i style="width:{q * 100:.0f}%"></i></div></div>')
        nota = f"Hubo gol en el 1.er tiempo en {t[0][1]} de {t[0][2]} partidos de {_e(rl)} y en {t[1][1]} de {t[1][2]} de {_e(rv)}." + estimados
    fin = lambda i: " fin" if i == len(cols) - 1 else ""   # noqa: E731
    celdas = '<span class="h"></span>' + "".join(f'<span class="h{fin(i)}">{c[0]}</span>' for i, c in enumerate(cols))
    for ab, k in ((rl, 1), (rv, 2)):
        celdas += f'<span class="e">{eq(ab)}</span>' + "".join(f'<span class="{fin(i).strip()}">{c[k]}</span>' for i, c in enumerate(cols))
    celdas += '<span class="e t">Total</span>' + "".join(f'<span class="t">{c[1] + c[2]}</span>' for c in cols)
    tabla = f'<div class="cf-ls" style="grid-template-columns:1.4fr repeat({len(cols)},1fr)">{celdas}</div>'
    return _tarjeta("Marcador por tiempo", tabla + pie, "Simulado", nota)


_MAX_CRUCES = 7     # enfrentamientos que se listan en «Cara a cara»


def _ctx_cruces(pr, esc):
    """Enfrentamientos oficiales reales. En cada partido, el equipo de la izquierda fue el local."""
    rl, rv, h = pr["rl"], pr["rv"], pr["cruces"]
    aviso = "" if pr["cruces_espn"] else " ESPN no respondió: solo salen los de la liga cargada."
    if not h:
        return _tarjeta("Cara a cara", f'<div class="cf-s">{_e(rl)} y {_e(rv)} no tienen enfrentamientos oficiales en las últimas 10 temporadas.</div>'
                        if pr["cruces_espn"] else '<div class="cf-s">ESPN no respondió. Vuelve a abrir este partido en unos minutos para ver sus enfrentamientos.</div>',
                        "Partidos oficiales")
    n = len(h)
    g, e = sum(r["gf"] > r["gc"] for r in h), sum(r["gf"] == r["gc"] for r in h)
    p = n - g - e
    cab = (f'<div><div class="cf-hh"><div>{esc(rl, "g")}<span><strong>{g}</strong><small>{_e(rl)}</small></span></div>'
           f'<div class="m"><strong>{e}</strong><small>{"Empate" if e == 1 else "Empates"}</small></div>'
           f'<div>{esc(rv, "g")}<span><strong>{p}</strong><small>{_e(rv)}</small></span></div></div>{_barra(("l", g), ("x", e), ("v", p))}</div>')
    filas = ""
    for r in h[:_MAX_CRUCES]:
        (a, ga), (b, gb) = ((rl, r["gf"]), (rv, r["gc"])) if r["casa"] else ((rv, r["gc"]), (rl, r["gf"]))
        filas += (f'<div class="cf-pa"><span title="{_e(r["torneo"])}">{_fecha_corta(r["fecha"])}<small>{_e(r["torneo"])}{" (penales)" if r["penales"] else ""}</small></span>'
                  f'<span class="cf-ma"><em class="{"g" if ga > gb else ""}">{_e(a)}</em><b>{ga} – {gb}</b>'
                  f'<em class="{"g" if gb > ga else ""}">{_e(b)}</em></span></div>')
    nota = (f'<b>{sum(r["gf"] + r["gc"] for r in h) / n:.1f}</b> goles por partido. Ambos anotaron en {sum(r["gf"] > 0 and r["gc"] > 0 for r in h)} de {n}.'
            + (f" Se listan los últimos {_MAX_CRUCES}." if n > _MAX_CRUCES else "") + aviso)
    return _tarjeta("Cara a cara", f'{cab}<div style="margin-bottom:auto">{filas}</div>', _plural(n, "partido oficial", "partidos oficiales"), nota)


def _ctx_casas(p, pr):
    ml = (p.get("cuotas") or {}).get("ml") or {}
    casas = None
    if all(ml.get(k) for k in ("local", "empate", "visita")):
        inv = [1 / ml["local"], 1 / ml["empate"], 1 / ml["visita"]]
        casas = [i / sum(inv) for i in inv]
    mod = _uno_x_dos(pr["m_modelo"])
    tope = max([*mod, *(casas or [])]) * 1.08
    pos = lambda q: f"{100 * q / tope:.1f}%"   # noqa: E731
    filas = ('<div class="cf-mc h"><span></span><span><i class="cf-pt"></i>Modelo</span><span><i class="cf-pt c"></i>Casas</span>'
             '<span>Dif.</span></div>')
    for k, n in enumerate((f"Gana {_e(pr['rl'])}", "Empate", f"Gana {_e(pr['rv'])}")):
        m, c = mod[k], casas[k] if casas else None
        union = aro = ""
        if c is not None:
            union = f'<u style="left:{pos(min(m, c))};width:{pos(abs(m - c))}"></u>'
            aro = f'<i class="cf-pt c" style="left:{pos(c)}"></i>'
        d = None if c is None else round(m * 100) - round(c * 100)      # con los porcentajes tal como se leen
        dif = "–" if d is None else f"{d:+d}".replace("-", "−") if d else "0"
        filas += (f'<div><div class="cf-mc"><span>{n}</span><span class="p">{m:.0%}</span><span class="k">{"–" if c is None else f"{c:.0%}"}</span>'
                  f'<span>{dif}</span></div><div class="cf-tr">{union}{aro}<i class="cf-pt" style="left:{pos(m)}"></i></div></div>')
    nota = ("Casas: probabilidad según las cuotas de ESPN, sin el margen de la casa. La diferencia va en puntos porcentuales." if casas
            else "ESPN todavía no publica cuotas de este partido.")
    return _tarjeta("Modelo vs casas", filas, "Resultado final", nota)


def _contexto(p, pr):
    ids, logos = _ids(pr, p), _logos(p)
    esc = lambda ab, tam="s": nh._img_escudo(ab, ids, logos, tam)   # noqa: E731
    eq = lambda ab: f'<span class="cf-eq">{esc(ab)}<b>{_e(ab)}</b></span>'   # noqa: E731
    sin_datos = [ab for ab, lado in ((pr["rl"], "local"), (pr["rv"], "visita")) if p[lado].get("estimado")]
    estimados = f" <b>{_e(' y '.join(sin_datos))}</b>: estimado, sin historial propio cargado." if sin_datos else ""
    tarjetas = [_ctx_descanso(pr, eq), _ctx_forma(pr, eq), _ctx_tiempos(pr, eq, estimados),   # las de alto parecido van en la misma fila
                _ctx_duelo(pr, eq, estimados), _ctx_cruces(pr, esc), _ctx_casas(p, pr)]
    return nh._plegable("🧭 Contexto del partido", f'<div class="cx-grid cfg">{"".join(tarjetas)}</div>')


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
    return sorted((c for c in cands if _llega(c[1])), key=lambda c: -c[1])[:5]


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
        cuota = 1 / (max(c["conf"], 0.05) * _COMISION_J)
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
    """Todo lo que se ve al abrir la tarjeta de un partido. Con pr["en_camino"], solo lo que no depende de los jugadores."""
    rl, rv = pr["rl"], pr["rv"]
    pl, px, pv = pr["p_l"], pr["p_x"], pr["p_v"]
    pr["vistas"] = VISTAS.setdefault(p["id"], {})
    gana = favorito_1x2(pr)
    pr["marcador_sim"] = gl, gv = marcador_simulado(pr, p.get("linea_total"))
    if gana is None:
        centro = f"Empate · {px:.0%}"
    else:
        centro = f'Gana {rl if gana == "l" else rv} · {max(pl, pv):.0%}'
    m = abs(pr["margen"])
    fuerza = "Muy parejo" if m < 0.3 else "Ligera ventaja" if m < 0.7 else "Ventaja clara" if m < 1.2 else "Amplia ventaja"
    secciones = _contexto(p, pr)
    if not pr.get("en_camino"):
        secciones += _html_foco(p, pr) + _html_bajas(p, pr) + _html_emparejamientos(p, pr) + _html_picks(p, pr) + _html_simulacion(p, pr)
    return (f'<div class="pr"><div class="pr-marc">'
            f'<div class="pr-eq{" gana" if gana == "l" else ""}"><span class="pr-sg"><b>{_e(rl)}</b></span><span class="pr-pts">{gl}</span></div>'
            f'<div class="pr-mid">Pronóstico · marcador simulado<strong>{_e(centro)}</strong>{fuerza}</div>'
            f'<div class="pr-eq der{" gana" if gana == "v" else ""}"><span class="pr-pts">{gv}</span><span class="pr-sg"><b>{_e(rv)}</b></span></div></div>'
            f'<div class="pr-bar"><i style="width:{pl * 100:.1f}%"></i><i class="x" style="width:{px * 100:.1f}%"></i><i class="v" style="flex:1"></i></div>'
            f'<div class="fx-leg"><span>{_e(rl)} {pl:.0%}</span><span>Empate {px:.0%}</span><span>{_e(rv)} {pv:.0%}</span></div>'
            f'<div class="pr-tiles">{_recuadros(p, pr)}</div><div class="cx cxp">{secciones}</div></div>')
