"""Fútbol · análisis completo de cada próximo partido, con el mismo diseño que la tarjeta de la NBA (nba_hoy.py).

    pronóstico → botón «Cuota ~1.45 | Cuota ~2» (_bloque_c2) → recuadros (tarjetas · córners · total · tarjetas de un equipo · ambos
    anotan · resultado · 1.er tiempo · remates · remates de un equipo · mejores picks de jugadores) → desplegables:
    contexto del partido · jugadores en foco · bajas y regresos · emparejamientos probables · picks de jugadores ·
    marcadores más probables

Lo usa football_proximos.py. El estilo y las piezas visuales salen de nba_hoy.py, así las dos secciones se ven igual.
Los cálculos son propios del fútbol (modelo de Poisson, con empate). Si un dato no existe, la tarjeta lo dice: no se inventa.
"""
import logging
import math
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from html import escape as _e
from itertools import chain

import pandas as pd

import football_lineas as fl
import football_modelo as fm
import football_recientes as fr
import nba_cuotas
import nba_hoy as nh
import secciones
from common import ZONA
import football_arbitro
import football_espn
from football_cuotas_jug import CASA

# --- Ajustes ---------------------------------------------------------------------------------------------------------
# Picks que pagan ≈ 1.40–1.50 (pedido del usuario, 5 dic 2026). Medido en 17.337 partidos de 38 ligas desde julio de 2025, sin ver el futuro:
# la línea más probable de cada mercado con cuota estimada entre 1.37 y 1.55 acierta el 66 % y paga 1.45 de media (2,6 picks por partido).
# Antes se pedía el 80 % con cuota de 1.12 o más: acertaban el 85 % y pagaban 1.13. Con los jugadores, el mismo rango acierta el 67 % (894 picks).
# Se probaron también el historial de la línea en los partidos de cada equipo, los días de descanso, el guion y la fuente de datos: no
# mejoran lo que ya dice el modelo (ver football_modelo para el resto de factores).
_CUOTA_MIN, _CUOTA_MAX = 1.37, 1.55   # rango de cuota estimada de los picks (del partido y de jugadores)
_CUOTA_CENTRO = 1.45                  # sin pick, se muestra la línea que paga más cerca de esto
_CUOTA_PISO = _CUOTA_MIN              # sin ninguna dentro del rango no hay pick: no se baja a una más fácil
_COMISION = 1.05                      # margen habitual de la casa
_COMISION_J = 1.11                    # en las líneas de jugadores se queda con más (medido con las cuotas de DraftKings)
_P_MIN_PICK = 0.60                    # además, el modelo tiene que darle al menos esto (con cuotas de las casas puede creer menos que ellas)
_SIN_PICK = f"ninguna línea paga entre {_CUOTA_MIN:.2f} y {_CUOTA_MAX:.2f} (cuota estimada) con al menos un {_P_MIN_PICK:.0%} de probabilidad."
_HOLGURA_P = 0.04                     # la línea que ya se mostró se mantiene aunque otra tenga este % más
_HIST_N = 20
_HIST_DECAY, _HIST_SEDE = 0.94, 1.4
_PESO_MERCADO = 0.85                  # mezcla modelo / casas (solo si ESPN publica las cuotas): las casas son lo más preciso
_MAX_DESVIO_TOTAL = 0.9               # goles: si el modelo se aleja más que esto de las casas, no hay pick de total
_MJ_MAX, _MJ_MIN = 12, 0.5
_ROTACION_N = 6                       # partidos que se miran para saber quién viene siendo titular
_MIN_SIN = 3                          # partidos mínimos sin un jugador para sacar conclusiones
_H2H_MIN = 3                          # cruces mínimos para que el cara a cara cambie un porcentaje
# Picks a cuota ~2 (botón «Cuota ~2» del análisis, pedido el 5 dic 2026). Medido en 2.855 partidos de 7 ligas con cuotas (2025-26), cada uno
# con lo que se sabía antes: la línea más probable que paga entre 1.80 y 2.25, con al menos 47 %, acierta el 55,6 % en remates a puerta,
# el 54,1 % en córners y el 53,1 % en faltas, con cuota estimada 1.85 (cada liga, entre el 49 y el 59 %). Goles, ambos anotan, resultado y
# tarjetas se quedaron en el 49–51 %, y con las cuotas reales de las casas devolvían de 0.87 a 0.95 por cada 1 apostado: no entran.
# Las líneas que pagan 1.95 o más acertaron el 45–47 %: por eso se elige la más probable del rango.
_C2_MIN, _C2_MAX, _C2_P = 1.80, 2.25, 0.47
_C2_MERCADOS = ("tp", "corners")          # faltas se quitó el 10 dic 2026, a pedido del usuario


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


# Estas tres se llaman muchas veces: en vez de mirar casilla por casilla, toman el trozo de cada fila.
def _p_equipo(m, x, local):
    """Probabilidad de que el local (o la visita) marque más de x goles."""
    k = math.floor(x) + 1
    return _suma_filas(m[k:] if local else [f[k:] for f in m])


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
    pr["m_casas"] = pr["l_casas"] = None
    pr["ml_casas"] = _ml_sin_margen(cuotas)          # para la cuota estimada del recuadro de resultado
    if tm is not None or mm is not None:
        t_ = tm if tm is not None else pr["total_modelo"]
        s_ = mm if mm is not None else pr["ll_modelo"] - pr["lv_modelo"]
        pr["l_casas"] = (max((t_ + s_) / 2, 0.15), max((t_ - s_) / 2, 0.15))      # goles que esperan las casas de cada uno
        pr["m_casas"] = _matriz(*pr["l_casas"])
    return pr


def _cuota_est(pr, fn):
    """Cuota estimada: desde la probabilidad de las casas si hay cuotas; si no, desde el modelo."""
    return 1 / (max(fn(pr["m_casas"] or pr["m"]), 0.01) * _COMISION)


# ---------------------------------------------------------------------------
# Historial de cada equipo (liga cargada)
# ---------------------------------------------------------------------------
def _val(r, col):
    return fm.dato(r, col)      # «Tarjetas» (amarillas + rojas) se arma si la fila no la trae


def filas_equipo(t, nombre, n=_HIST_N):
    d = t[t.Equipo == nombre].dropna(subset=["GF", "GC"]).sort_values("Date").tail(n)
    return d.to_dict("records")


def cara_a_cara(t, nom_l, nom_v, n=10):
    d = t[(t.Equipo == nom_l) & (t.Rival == nom_v)].dropna(subset=["GF", "GC"]).sort_values("Date", ascending=False).head(n)
    return d.to_dict("records")


def _fecha(r):
    f = r.get("Date")
    return f"{f:%d/%m/%y}" if f is not None and not pd.isna(f) else ""


# Escudos de los equipos por nombre (football-data, normalizado con fl._n). Los deja football_proximos._asignar al emparejar el calendario
# con ESPN (fl._equipos_liga ya los tiene guardados): así el historial de los recuadros dibuja el escudo de cada rival sin pedir nada más.
ESCUDOS: dict = {}


def _escudo_rival(r):
    """Escudo del rival de una fila del historial: el que trajo ESPN, el de su liga o, si no se conoce, un círculo con sus iniciales."""
    logo = r.get("RivalLogo")
    if isinstance(logo, str) and logo:
        return logo
    nombre = str(r.get("Rival") or "").strip()
    if not nombre:
        return ""
    return ESCUDOS.get(fl._n(nombre)) or fl._insignia(nombre, fl._color_eq(nombre))


def _detalle(filas, texto, icono="gol"):
    """Partidos donde la línea falló, en el formato del desplegable de la tarjeta (nba_hoy._sub_pick): fecha, resultado, rival, id,
    ¿en casa?, ¿acertó?, escudo del rival e ícono del mercado («gol», «tarjeta», «corner», «puerta» o «remate»). El nombre va entero:
    si no cabe, la tarjeta lo corta con «…»."""
    return [(_fecha(r), texto(r), str(r.get("Rival", "")), "", r.get("Condicion") == "Local", False, _escudo_rival(r), icono)
            for r in reversed(filas)]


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
# por «Menos de 12.5». Se usa en la tarjeta (pr["vistas"]).
VISTAS: dict = {}


def _opciones(pr, lineas, p_mas, **datos):
    """«Más» y «Menos» de cada línea, con su probabilidad y su cuota estimada. `p_mas(m, x)` = probabilidad de «Más de x»."""
    ops = []
    for x in lineas:
        for mas in (True, False):
            def pf(m, x=x, mas=mas):
                return p_mas(m, x) if mas else 1 - p_mas(m, x)
            ops.append({"mas": mas, "v": x, "p": pf(pr["m"]), "cuota": _cuota_est(pr, pf), **datos})
    return ops


def _lado(o):
    return f'{o["eq"]} {"más" if o["mas"] else "menos"}' if "eq" in o else o["mas"]


def _elegir(pr, mercado, ops):
    """La línea más probable de las que pagan entre _CUOTA_MIN y _CUOTA_MAX. Si ninguna llega al mínimo de probabilidad, la que más paga de
    las que sí llegan pagando _CUOTA_PISO (hoy es el mismo mínimo: sin línea dentro del rango no hay pick).
    La ya mostrada se mantiene mientras valga: solo cambia si el pronóstico cambia de verdad. None si ninguna paga lo suficiente."""
    def pagan(minimo):
        return [o for o in ops if minimo <= round(o["cuota"], 2) <= _CUOTA_MAX]
    vistas = pr.get("vistas")
    vista = (vistas or {}).get(mercado) or [None, None]
    mejor = max(pagan(_CUOTA_MIN), key=lambda o: o["p"], default=None)
    if not mejor or not _llega(mejor["p"]):
        seguras = [o for o in pagan(_CUOTA_PISO) if _llega(o["p"])]
        mejor = min(seguras, key=lambda o: (vista[0] not in (None, _lado(o)), o["p"]), default=mejor)      # mejor sin cambiar de lado
    if vistas is None or not mejor:
        return mejor
    fija = next((o for o in pagan(_CUOTA_PISO) if [_lado(o), o["v"]] == vista), None)
    if fija and fija["p"] + _HOLGURA_P >= mejor["p"] and (_llega(fija["p"]) or not _llega(mejor["p"])):
        mejor = fija
    vistas[mercado] = [_lado(mejor), mejor["v"]]
    return mejor


def _elegir_c2(pr, mercado, ops):
    """Como _elegir, para los picks a cuota ~2: la línea más probable de las que pagan entre _C2_MIN y _C2_MAX; None si no llega al _C2_P.
    La ya mostrada se mantiene mientras siga en el rango y no quede a más de _HOLGURA_P de la mejor."""
    pagan = [o for o in ops if _C2_MIN <= round(o["cuota"], 2) <= _C2_MAX and o["p"] >= _C2_P]     # sin redondear, como se midió
    mejor = max(pagan, key=lambda o: o["p"], default=None)
    vistas = pr.get("vistas")
    if vistas is None or not mejor:
        return mejor
    fija = next((o for o in pagan if [_lado(o), o["v"]] == vistas.get(mercado)), None)
    if fija and fija["p"] + _HOLGURA_P >= mejor["p"]:
        mejor = fija
    vistas[mercado] = [_lado(mejor), mejor["v"]]
    return mejor


def _cercana(ops):
    """La línea (sin pick) cuya cuota estimada queda más cerca de _CUOTA_CENTRO, para que el recuadro no quede vacío. None sin líneas."""
    return dict(min(ops, key=lambda o: abs(math.log(max(o["cuota"], 1.001) / _CUOTA_CENTRO)))) if ops else None


def _etiqueta(p):
    t = nh._tono_p(p)       # igual que en la NBA: alta desde el 66 %, media desde el 60 %
    return t.capitalize(), t


def _fila_hist(titulo, hist, cumple):
    """«k de n» de esa línea en el historial, con los partidos donde falló ([] si no hay partidos)."""
    if not hist:
        return []
    fallos = [r for r in hist if not cumple(r)]
    return [(titulo, f"{len(hist) - len(fallos)} de {len(hist)}", _detalle(fallos, lambda r: f'{r["GF"]:.0f}-{r["GC"]:.0f}'))]


def _cumple_total(x, mas):
    return (lambda r: r["GF"] + r["GC"] > x) if mas else (lambda r: r["GF"] + r["GC"] < x)


def pick_total(pr):
    """(la mejor línea de goles, por qué no es pick: «» si lo es). Sin ninguna dentro del rango de cuota, la que paga más cerca de él."""
    ops = _opciones(pr, (0.5, 1.5, 2.5, 3.5, 4.5, 5.5), _p_mas)
    elegida = _elegir(pr, "total", ops)
    c, tm = elegida or _cercana(ops), pr["total_mercado"]
    if c:
        cumple = _cumple_total(c["v"], c["mas"])
        c["filas"] = _fila_hist(f'En partidos de {pr["rl"]}', pr["h_l"], cumple) + _fila_hist(f'En partidos de {pr["rv"]}', pr["h_v"], cumple)
        if pr["h2h"]:
            c["filas"].append(("Cara a cara", f'{sum(cumple(r) for r in pr["h2h"])} de {len(pr["h2h"])}'))
        c["etq"] = _etiqueta(c["p"])
    if tm is not None and abs(pr["total_modelo"] - tm) > _MAX_DESVIO_TOTAL:
        return c, (f'el modelo espera bastante {"más" if pr["total_modelo"] > tm else "menos"} goles que las casas. '
                   'Con tanta diferencia suele fallar el modelo.')
    return c, "" if elegida and _llega(elegida["p"]) else _SIN_PICK


def pick_equipo(pr):
    """La mejor línea de goles de un solo equipo; None si ninguna paga dentro del rango con el mínimo de probabilidad.

    Con el rango de 1.37 a 1.55 acierta el 66 % (0,76 picks por partido)."""
    rl, rv = pr["rl"], pr["rv"]
    a = _elegir(pr, "equipo", [o for eq in (rl, rv) for o in _opciones(pr, (0.5, 1.5, 2.5, 3.5), lambda m, x, eq=eq: _p_equipo(m, x, eq == rl), eq=eq)])
    if not a or not _llega(a["p"]):
        return None
    local = a["eq"] == rl

    def cumple(clave):
        return lambda r: (r[clave] > a["v"]) == a["mas"]
    mios, suyos = (pr["h_l"], pr["h_v"]) if local else (pr["h_v"], pr["h_l"])
    a["filas"] = _fila_hist(f'Lo cumplió {a["eq"]}', mios, cumple("GF")) + _fila_hist(f"Contra {rv if local else rl}", suyos, cumple("GC"))
    if pr["h2h"]:
        a["filas"].append(("Cara a cara", f'{sum(map(cumple("GF" if local else "GC"), pr["h2h"]))} de {len(pr["h2h"])}'))
    return {**a, "etq": _etiqueta(a["p"])}


def pick_equipo_05(pr):
    """«Un equipo marca más de 0.5 goles»: solo esa línea, del equipo en que es más probable dentro del rango de picks; None si ninguno."""
    rl, rv = pr["rl"], pr["rv"]
    ops = [o for eq in (rl, rv) for o in _opciones(pr, (0.5,), lambda m, x, eq=eq: _p_equipo(m, x, eq == rl), eq=eq) if o["mas"]]
    a = _elegir(pr, "equipo05", ops)
    if not a or not _llega(a["p"]):
        return None
    local = a["eq"] == rl
    mios, suyos = (pr["h_l"], pr["h_v"]) if local else (pr["h_v"], pr["h_l"])
    filas = (_fila_hist(f'Lo cumplió {a["eq"]}', mios, lambda r: r["GF"] > 0.5)
             + _fila_hist(f"Contra {rv if local else rl}", suyos, lambda r: r["GC"] > 0.5))
    if pr["h2h"]:
        filas.append(("Cara a cara", f'{sum(r["GF" if local else "GC"] > 0.5 for r in pr["h2h"])} de {len(pr["h2h"])}'))
    return {**a, "filas": filas, "etq": _etiqueta(a["p"])}


def favorito_1x2(pr):
    """'l' (gana el local), 'v' (gana la visita) o None si lo más probable es el empate."""
    if pr["p_x"] == max(pr["p_l"], pr["p_x"], pr["p_v"]):
        return None
    return "l" if pr["p_l"] >= pr["p_v"] else "v"


def marcador_simulado(pr):
    """(goles local, goles visita) en números enteros: el marcador exacto más probable que respeta el resultado anunciado
    en el pronóstico y, si los hay, los picks de goles (así la tarjeta no se contradice)."""
    gana = favorito_1x2(pr)
    m = pr["m"]
    celdas = [(i, j) for i in range(len(m)) for j in range(len(m))
              if (i > j if gana == "l" else i < j if gana == "v" else i == j)]
    a, motivo = pick_total(pr)
    if not motivo:
        celdas = [(i, j) for i, j in celdas if (i + j > a["v"]) == a["mas"]] or celdas
    a = pick_equipo(pr)
    if a:
        celdas = [c for c in celdas if (c[a["eq"] != pr["rl"]] > a["v"]) == a["mas"]] or celdas
    a = pick_equipo_05(pr)      # el equipo de ese recuadro no puede quedar en cero
    if a:
        celdas = [c for c in celdas if c[a["eq"] != pr["rl"]] > 0] or celdas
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
    cuota = _cuota_est(pr, lambda m: _suma(m, lambda i, j: (i > 0 and j > 0) == si))
    return {"si": si, "p": p, "cuota": cuota, "filas": filas, "etq": _etiqueta(p),
            "es_pick": _llega(p) and _CUOTA_MIN <= round(cuota, 2) <= _CUOTA_MAX}


# Resultado: doble oportunidad (1X, X2, 12) o empate no válido (gana el elegido; si empatan se devuelve lo apostado), en un solo recuadro.
# Medido con 2.750 partidos de 7 ligas con cuotas (2025-26), cada uno con lo que se sabía antes: acierta el 68 % con cuota estimada 1.44
# (0,6 picks por partido; los empates del «no válido» no cuentan). Con las cuotas reales de las casas pagaba 1.39 de media.
_RESULTADOS = ("1X", "X2", "12", "L", "V")      # L y V: empate no válido con el local o con la visita
# Calibración del 1X2 (13 dic 2026), medida con 8.749 partidos de 19 ligas (2025-26 y 2026-27), cada uno con lo que se sabía antes: el
# reparto de goles daba 24,0 % de empates (hubo 25,9 %) y se quedaba corto con el favorito (lo que daba 70 % pasaba el 73 %). Por eso el
# recuadro prometía 66 % y acertaba casi el 69 %, pero con una cuota estimada que la casa no pagaba (la de arriba: 1.44 estimada, 1.39 real).
# «Gana o empata» de cada lado se corrige con logit(p') = a·logit(p) + b y el resto sale de ahí (empate = 1X + X2 − 1). La cuota estimada sale
# de las cuotas 1X2 de las casas sin su margen cuando ESPN las publica. Aprendido en una temporada y probado en la otra: promete 68 % y acierta
# el 67–67,5 %, ya con la cuota que de verdad paga la casa.
_CAL_1X2 = {"1X": (1.20, -0.06), "X2": (1.25, -0.04)}


def _calibrar(p, ab):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return 1 / (1 + math.exp(-(ab[0] * math.log(p / (1 - p)) + ab[1])))


def uno_x_dos_calibrado(pl, px, pv):
    """(local, empate, visita) corregidos con _CAL_1X2."""
    a, b = _calibrar(pl + px, _CAL_1X2["1X"]), _calibrar(px + pv, _CAL_1X2["X2"])
    e, l, v = max(a + b - 1, 0.02), max(1 - b, 0.01), max(1 - a, 0.01)
    s = l + e + v
    return l / s, e / s, v / s


def _resultados_de(pl, px, pv):
    sin_empate = max(pl + pv, 1e-9)
    return {"1X": pl + px, "X2": px + pv, "12": pl + pv, "L": pl / sin_empate, "V": pv / sin_empate}


def _p_resultados(m):
    """Probabilidad de cada resultado (_RESULTADOS) con el 1X2 calibrado del reparto de goles `m`."""
    return _resultados_de(*uno_x_dos_calibrado(*_uno_x_dos(m)))


def _ml_sin_margen(cuotas):
    """(local, empate, visita) de las cuotas 1X2 de las casas sin su margen; None si falta alguna."""
    ml = [((cuotas or {}).get("ml") or {}).get(k) for k in ("local", "empate", "visita")]
    if not all(isinstance(c, (int, float)) and c > 1 for c in ml):
        return None
    inv = [1 / c for c in ml]
    return tuple(x / sum(inv) for x in inv)


def _gana(r):
    return r["GF"] > r["GC"]


def _pierde(r):
    return r["GF"] < r["GC"]


def _sin_empates(filas):
    return [r for r in filas if r["GF"] != r["GC"]]


def pick_resultado(pr):
    """Doble oportunidad o empate no válido: el más probable de los que pagan entre _CUOTA_MIN y _CUOTA_MAX. None si ninguno llega al
    mínimo. {k: "1X" | "X2" | "12" | "L" | "V", eq: sigla del equipo elegido ("" en 12), p, cuota, filas, etq}."""
    p = _p_resultados(pr["m"])
    c = _resultados_de(*pr["ml_casas"]) if pr.get("ml_casas") else _p_resultados(pr["m_casas"] or pr["m"])
    a = _elegir(pr, "resultado", [{"mas": k, "v": 0, "p": p[k], "cuota": 1 / (max(c[k], 0.01) * _COMISION)} for k in _RESULTADOS])
    if not a or not _llega(a["p"]):
        return None
    k, rl, rv = a["mas"], pr["rl"], pr["rv"]
    local = k in ("1X", "L", "12")
    eq, otro = ("", "") if k == "12" else (rl, rv) if local else (rv, rl)
    mios, suyos = (pr["h_l"], pr["h_v"]) if local else (pr["h_v"], pr["h_l"])
    if k == "12":
        def con_ganador(r):
            return r["GF"] != r["GC"]
        filas = _fila_hist(f"Partidos de {rl} con ganador", pr["h_l"], con_ganador) + _fila_hist(f"Partidos de {rv} con ganador", pr["h_v"], con_ganador)
        h2h, cumple = pr["h2h"], con_ganador
    elif k in ("1X", "X2"):
        filas = (_fila_hist(f"No perdió {eq}", mios, lambda r: not _pierde(r)) + _fila_hist(f"No ganó {otro}", suyos, lambda r: not _gana(r)))
        h2h, cumple = pr["h2h"], (lambda r: not _pierde(r)) if local else (lambda r: not _gana(r))      # el cara a cara es del local
    else:
        filas = (_fila_hist(f"Ganó {eq} (sin contar empates)", _sin_empates(mios), _gana)
                 + _fila_hist(f"Perdió {otro} (sin contar empates)", _sin_empates(suyos), _pierde))
        h2h, cumple = _sin_empates(pr["h2h"]), _gana if local else _pierde
    if h2h:
        filas.append(("Cara a cara", f"{sum(map(cumple, h2h))} de {len(h2h)}"))
    return {"k": k, "eq": eq, "p": a["p"], "cuota": a["cuota"], "filas": filas, "etq": _etiqueta(a["p"])}


def pick_primer_tiempo(pr):
    """La mejor línea de goles del 1.er tiempo; None si ninguna paga dentro del rango con el mínimo de probabilidad. Los goles esperados
    del partido, con la parte que suele caer antes del descanso (football_modelo._PRIMER_TIEMPO). Medido igual que el resultado: acierta
    el 66 % con cuota estimada 1.45 (0,5 picks por partido)."""
    s, lc = fm._PRIMER_TIEMPO["goles"], pr.get("l_casas")
    q = {"m": _matriz(pr["ll"] * s, pr["lv"] * s), "m_casas": _matriz(lc[0] * s, lc[1] * s) if lc else None, "vistas": pr.get("vistas")}
    a = _elegir(q, "1t", _opciones(q, (0.5, 1.5, 2.5), _p_mas))
    if not a or not _llega(a["p"]):
        return None

    def goles(r):
        return _val(r, "GF1T") + _val(r, "GC1T")

    def cumple(r):
        return (goles(r) > a["v"]) == a["mas"]
    con, filas = [[r for r in h if _val(r, "GF1T") is not None and _val(r, "GC1T") is not None] for h in (pr["h_l"], pr["h_v"], pr["h2h"])], []
    for ab, h in zip((pr["rl"], pr["rv"]), con[:2]):
        if h:
            filas.append((f"En partidos de {ab}", f"{sum(map(cumple, h))} de {len(h)}",
                          _detalle([r for r in h if not cumple(r)], lambda r: f'{_val(r, "GF1T"):.0f}-{_val(r, "GC1T"):.0f} al descanso')))
    if con[2]:
        filas.append(("Cara a cara", f"{sum(map(cumple, con[2]))} de {len(con[2])}"))
    return {**a, "filas": filas, "etq": _etiqueta(a["p"]), "esperado": (pr["ll"] + pr["lv"]) * s}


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
    """Los que más pesan en ataque y pueden jugar (sin las bajas), con sus tiros de los últimos 5 contra su promedio anterior."""
    cands = [j for j in plantel if j["pj"] >= 4 and j["grupo"] != "Portero"]
    cands.sort(key=lambda j: -((j["g"].goles.sum() * 3 + j["g"].asist.sum() * 2 + j["g"].tiros.sum() * 0.5)))
    out = []
    for j in [j for j in cands if j["p_no"] < 0.85][:n]:      # los que no juegan dejan su lugar al siguiente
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
        item = {"jid": jid, "nombre": b["Jugador"], "estado": b["Estado"], "lesion": b.get("Lesión", ""), "pos": b.get("Posición", ""), "larga": j is None,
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
             ("Faltas", "Faltas", "FaltasRival", False), ("Tarjetas", "Tarjetas", "TarjetasRival", False))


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
            + [lambda e=e: fr.oficiales(e.get("espn_id"), inicio) for e in (L, V)]      # rachas: hasta julio, también la temporada de antes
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
    pr["fuente_st"] = fuente_stats(f_l, f_v)
    pr["nom_v"] = V.get("nombre")
    pr["liga_ct"] = fm.promedios_conteo(t)
    pr["avance"] = _avance(t, L["fd"], p["fecha"])
    pr["duelo"] = _duelo(pr["h_l"], pr["h_v"])
    pr["tiempos"] = _tiempos(pr["h_l"], pr["h_v"])
    _reales(p, pr)
    inicio = pd.to_datetime(p["fecha"], utc=True)
    pr["rachas"] = {lado: rachas_oficiales(eq, inicio, [] if eq.get("estimado") else filas_equipo(t, eq["fd"], 400), lado == "l")
                    for lado, eq in (("l", L), ("v", V))}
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
/* recuadros: un ancho mínimo que deja leer cada fila; dentro, el dato a la izquierda y su valor alineado a la derecha, sin salirse */
[class*="st-key-fut_prox_fila_"] .pr-tiles{grid-template-columns:repeat(auto-fill,minmax(min(232px,100%),1fr)) !important}
:is([class*="st-key-fut_prox_fila_"],.pxr-tab) .pr-t{min-width:0;overflow:hidden}
:is([class*="st-key-fut_prox_fila_"],.pxr-tab) .pr-t em{min-width:0}
:is([class*="st-key-fut_prox_fila_"],.pxr-tab) .pr-hf{display:flex;align-items:baseline;justify-content:space-between;gap:10px;min-width:0}
:is([class*="st-key-fut_prox_fila_"],.pxr-tab) .pr-hf>*:first-child{flex:1 1 auto;min-width:0;text-align:left}
[class*="st-key-fut_prox_fila_"] .pr-hf>span:last-child,.pxr-tab .pr-hf>span:last-child{flex:0 1 auto;max-width:58%;white-space:normal;text-align:right;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
:is([class*="st-key-fut_prox_fila_"],.pxr-tab) .pr-t em :is(div,span,p):has(>i+span){display:flex;align-items:baseline;justify-content:space-between;gap:10px;min-width:0}
:is([class*="st-key-fut_prox_fila_"],.pxr-tab) .pr-t em :is(div,span,p):has(>i+span)>i{flex:1 1 auto;min-width:0;text-align:left}
:is([class*="st-key-fut_prox_fila_"],.pxr-tab) .pr-t em :is(div,span,p):has(>i+span)>i+span{flex:0 1 auto;max-width:58%;text-align:right;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
:is([class*="st-key-fut_prox_fila_"],.pxr-tab) .pr-t>.pr-fin{overflow-wrap:anywhere}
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
.cf-ls{display:grid;grid-template-columns:minmax(0,1.3fr) repeat(3,minmax(0,1fr));align-items:stretch;text-align:center}
.cf-ls>span{display:flex;align-items:center;justify-content:center;padding:9px 0;border-top:1px solid #e2e8f0;font-size:1rem;color:#334155;font-variant-numeric:tabular-nums}
.cf-ls>.h{align-items:flex-end;padding:0 3px 7px;border-top:0;font-size:.72rem;line-height:1.2;color:#475569}
.cf-ls>.e{justify-content:flex-start}
.cf-ls>.fin{background:#f1f5f9;font-size:1.15rem;font-weight:700;color:#0f172a}.cf-ls>.h.fin{background:none;font-size:.72rem;font-weight:700}
.cf-pq{display:grid;gap:9px;margin-top:14px}.cf-pq>em{font-style:normal;font-size:.74rem;font-weight:700;color:#334155}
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
/* modelo frente a las casas: por resultado, una barra del modelo y otra de las casas */
.cf:has(.ar-q,.ar-b,.ar-t) .cf-c{justify-content:flex-start;gap:14px}.ar-q{display:flex;align-items:center;gap:10px}.ar-q img{width:26px !important;height:26px !important;border-radius:50%;object-fit:cover;box-shadow:0 0 0 1px #dfe5ee}
.ar-q strong{display:block;font-size:1.02rem;font-weight:700;color:#0f172a;line-height:1.2}.ar-q small{font-size:.72rem;color:#64748b}
.ar-q img{flex:none}.ar-v .cx-pill{font-size:.76rem;padding:4px 12px}
.ar-m{font-size:.76rem;color:#475569}.ar-m>div:first-child{margin-bottom:2px;font-weight:700;color:#0f172a}
.ar-d{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.ar-d div{padding:8px 4px 7px;border-radius:10px;background:#f1f5f9;text-align:center}.ar-d b{display:block;font-size:1.1rem;font-weight:700;color:#0f172a}
.ar-d small{display:block;font-size:.66rem;line-height:1.25;color:#475569}
.ar-b{display:flex;align-items:flex-end;gap:3px;height:74px}.ar-b span{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;font-size:.62rem;font-weight:700;color:#475569}
.ar-b i{display:block;width:100%;margin-top:2px;border-radius:3px 3px 0 0;background:#fbbf24}.ar-b .r i{background:linear-gradient(0deg,#fbbf24 62%,#dc2626 62%)}
.ar-l{display:grid;grid-template-columns:5.4rem minmax(0,1fr) 5.6rem;align-items:center;gap:8px;padding:5px 6px;border-radius:8px;font-size:.76rem;color:#475569}
.ar-l.hoy{background:#fef3c7;color:#0f172a;font-weight:700}.ar-l>div{height:8px;border-radius:4px;background:#e2e8f0;overflow:hidden}.ar-l>div i{display:block;height:100%;background:#d97706}
.ar-l b{text-align:right;font-variant-numeric:tabular-nums}.ar-l b small{font-weight:500;color:#64748b}
.ar-p{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 8px;padding:7px 0;border-top:1px solid #edf1f6;font-size:.78rem;color:#334155}.ar-p:first-of-type{border-top:0}
.ar-p small{grid-column:1/-1;font-size:.68rem;color:#64748b}.ar-p span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ar-p span+span{white-space:nowrap;font-weight:700;color:#0f172a}.ar-t{font-size:.74rem;font-weight:700;color:#334155}
.bx-n b:has(>.bx-pos){white-space:normal}
.bx-n .bx-pos{margin-left:8px;padding:1px 8px;border-radius:999px;background:#eef2ff;color:#3730a3;font-size:.64rem;font-weight:700;vertical-align:1px}
.fc .fc-fuera{padding:8px 2px 0;font-size:.74rem;font-weight:600;color:#b42318}
@media (min-width:641px){.fc .fc-r{grid-template-columns:minmax(0,1fr) 54px 40px 58px 62px !important;gap:0 8px !important}}
.cf-vr+.cf-vr{margin-top:12px;padding-top:12px;border-top:1px solid #e2e8f0}
.cf-vr .cf-f{margin-bottom:6px}.cf-vr strong{font-weight:700;color:#0f172a}
.cf-vr em{padding:2px 9px;border-radius:99px;background:#f1f5f9;font-style:normal;font-size:.7rem;font-weight:600;white-space:nowrap;color:#475569}
.cf-vr em.mas{background:#dcfce7;color:#166534}.cf-vr em.menos{background:#fee2e2;color:#991b1b}
.cf-vs{display:grid;grid-template-columns:3.6rem minmax(0,1fr) 2.6rem;align-items:center;gap:8px;margin-top:4px;font-size:.76rem;color:#475569}
.cf-vs>div{height:8px;border-radius:4px;background:#edf1f6;overflow:hidden}.cf-vs>div i{display:block;height:100%;border-radius:4px;background:#12684a}
.cf-vs.c>div i{background:#94a3b8}
.cf-vs b{font-size:.86rem;font-weight:600;text-align:right;font-variant-numeric:tabular-nums}.cf-vs.m b{font-weight:800;color:#0f172a}
.pr-t.fx-jug{grid-column:1/-1}.pr-t.fx-jug em .mj-c{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(270px,100%),1fr));gap:4px 28px}
.pr-t.fx-jug em .mj-f{align-items:flex-start;border-bottom:0}
/* botón «Ver» al lado de la línea: abre «Líneas» con esa línea (si no cabe, baja debajo); el resultado y el detalle van debajo */
.pr-t.pr-cv{display:flex;flex-wrap:wrap;align-content:flex-start;align-items:center;justify-content:center;column-gap:8px}
.pr-t.pr-cv>small,.pr-t.pr-cv>em,.pr-t.pr-cv>.pr-fin{flex:0 0 100%}
.pr-t.pr-cv>.pr-fin{order:1}.pr-t.pr-cv>em{order:2}
/* de quién es cada línea: de los dos equipos sumados (gris) o de uno solo (azul), en la misma tabla */
.pr-t.pr-cv>.pr-amb{order:-1;flex:1 0 calc(100% + 24px);display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:1px 8px;margin:-9px -12px 8px;padding:6px 10px;
  border-bottom:1px solid #d5dee9;background:#e8eef5;font-size:.72rem;line-height:1.3;color:#334155;min-width:0}
.pr-amb strong{font-weight:800;min-width:0;overflow-wrap:anywhere}
.pr-amb i{display:inline-flex;align-items:center;gap:4px;font-style:normal;font-weight:600;white-space:nowrap}
.pr-amb u{text-decoration:none;opacity:.7}.pr-amb .pr-esc{width:15px;height:15px;margin:0 !important;object-fit:contain}
.pr-t.pr-cv>.pr-amb.eq{background:#1e40af;border-color:#1e40af;color:#fff}
.pr-sec{display:none}
.pr-t>.pr-ver{display:inline-flex;flex:none;align-items:center;justify-content:center;min-height:24px;padding:0 10px;border:1px solid #e8c88a;border-radius:8px;background:#fff;font-size:.66rem;font-weight:700;line-height:1;color:#92400e;text-decoration:none}
.pr-t>.pr-ver:hover{background:#92400e;border-color:#92400e;color:#fff}
.pr-t>.pr-ver:focus-visible{outline:2px solid #92400e;outline-offset:2px}
@media (pointer:coarse){.pr-t>.pr-ver{min-height:32px;padding:0 12px}}
/* en vivo: minuto y cuántas van; debajo, la probabilidad con lo que falta frente a la de antes, o si la línea ya se decidió */
.pr-t>.pr-vivo{display:block;margin:6px 0 4px;padding:5px 8px 6px;border:1px solid #e2e8f0;border-radius:8px;background:#fff;line-height:1.3}
.pr-t.pr-cv>.pr-vivo{flex:0 0 100%;order:1}
.pr-t .pr-vivo .pr-vm{display:flex;align-items:center;justify-content:center;gap:6px;font-size:.68rem;font-weight:600;color:#475569;font-variant-numeric:tabular-nums}
.pr-t .pr-vivo .pr-vm i{flex:none;width:7px;height:7px;border-radius:50%;background:#dc2626;animation:pr-late 1.6s ease-in-out infinite}
.pr-t .pr-vivo .pr-vp{display:block;margin:2px 0 0;font-size:.8rem;font-weight:800;color:#0f172a;font-variant-numeric:tabular-nums}
.pr-t .pr-vivo.sube .pr-vp{color:#047857}.pr-t .pr-vivo.baja .pr-vp{color:#b91c1c}
.pr-t .pr-vivo.si{border-color:#b5dcc8}.pr-t .pr-vivo.si .pr-vp{color:#12684a}
.pr-t .pr-vivo.no{border-color:#f3c9c4}.pr-t .pr-vivo.no .pr-vp{color:#b42318}
.pr-t:has(>.pr-vivo.si){background:#f1faf5;border-color:#b5dcc8;border-left-color:#12684a}
.pr-t:has(>.pr-vivo.no){background:#fef5f4;border-color:#f3c9c4;border-left-color:#b42318}
@keyframes pr-late{50%{opacity:.25}}
@media (prefers-reduced-motion:reduce){.pr-t .pr-vivo .pr-vm i{animation:none}}
@media (max-width:1100px){.cx-grid.cfg{grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr))}}
/* botón «Cuota ~1.45 | Cuota ~2» (_bloque_c2): abierto, los picks a cuota ~2 ocupan el lugar de los de siempre */
.fx-c2>summary{display:flex;width:max-content;max-width:100%;margin:2px auto 10px;padding:3px;border:1px solid #e8c88a;border-radius:99px;
  background:#fffbeb;list-style:none;cursor:pointer;user-select:none;-webkit-tap-highlight-color:transparent}
.fx-c2>summary::-webkit-details-marker{display:none}
.fx-c2>summary span{padding:6px 16px;border-radius:99px;font-size:.74rem;font-weight:700;color:#92400e;white-space:nowrap;transition:background .15s,color .15s}
.fx-c2:not([open])>summary .a,.fx-c2[open]>summary .b{background:#92400e;color:#fff}
.fx-c2:not([open])>summary:hover .b,.fx-c2[open]>summary:hover .a{background:#fef3c7}
.fx-c2>summary:focus-visible{outline:2px solid #92400e;outline-offset:2px}
.fx-c2[open]+.pr-tiles{display:none}
.fx-c2-n{display:block;max-width:640px;margin:0 auto 10px;font-size:.7rem;line-height:1.45;color:#64748b;text-align:center}
.fx-c2-v{grid-column:1/-1;padding:14px;font-size:.74rem;line-height:1.45;color:#64748b;text-align:center}
@media (pointer:coarse){.fx-c2>summary span{padding:9px 18px}}
@media (prefers-reduced-motion:reduce){.fx-c2>summary span{transition:none}}
/* «⭐ Lo más seguro contra este rival» (_html_segura): arriba de los recuadros. 14 dic 2026: con el azul noche de la página, el mismo
   fondo de la tarjeta de «Líneas» (luces índigo y violeta, franja de color arriba), en vez del verde bosque. Verde y rojo solo para lo
   que suma o resta (el %, ✓ y ✗), con los mismos tonos de esa tarjeta */
.fx-seg{position:relative;overflow:hidden;isolation:isolate;margin:2px 0 14px;padding:16px 18px 13px;border:1px solid rgba(165,180,252,.24);
  border-radius:16px;color:#eef1ff;font-variant-numeric:tabular-nums;
  background:radial-gradient(620px 300px at 0% 0%,rgba(99,102,241,.40),transparent 62%),
    radial-gradient(600px 320px at 100% 100%,rgba(139,92,246,.32),transparent 62%),
    radial-gradient(460px 240px at 100% 0%,rgba(56,189,248,.12),transparent 65%),
    linear-gradient(160deg,#0f172a 0%,#1e1b4b 55%,#2b1d66 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.07),0 18px 34px -22px rgba(30,27,75,.75)}
.fx-seg::before{content:"";position:absolute;left:0;right:0;top:0;height:3px;background:linear-gradient(90deg,#6366f1 0%,#8b5cf6 55%,#38bdf8 100%);
  pointer-events:none}
.fx-seg-h{display:flex;flex-direction:column;gap:3px;margin-bottom:12px}
.fx-seg-h b{font-family:'Plus Jakarta Sans','Inter',sans-serif;font-size:1rem;font-weight:700;letter-spacing:-.01em;color:#fff}
.fx-seg-h span{font-size:.72rem;line-height:1.45;color:rgba(226,232,240,.68)}
.fx-seg-g{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:10px}
.fx-seg-c{display:flex;flex-direction:column;gap:9px;min-width:0;padding:13px 14px 12px;border-radius:12px;background:rgba(255,255,255,.05);
  box-shadow:inset 0 0 0 1px rgba(165,180,252,.16)}
.fx-seg-c>small{font-size:.6rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:#a5b4fc}
.fx-seg-l{display:flex;align-items:center;gap:10px;min-width:0}
.fx-seg-l strong{flex:1;min-width:0;font-family:'Plus Jakarta Sans','Inter',sans-serif;font-size:1.02rem;font-weight:700;line-height:1.25;color:#fff;
  overflow-wrap:anywhere}
.fx-seg-l strong i{display:block;margin-top:2px;font-family:'Inter',sans-serif;font-style:normal;font-size:.72rem;font-weight:500;color:rgba(203,211,245,.78)}
.fx-seg-pc{flex:none;text-align:right;line-height:1}
.fx-seg-pc b{display:block;font-family:'Plus Jakarta Sans','Inter',sans-serif;font-size:1.65rem;font-weight:700;color:#4ade80}
.fx-seg-pc i{font-style:normal;font-size:.6rem;letter-spacing:.04em;color:rgba(226,232,240,.62)}
.fx-seg-f{display:flex;flex-wrap:wrap;gap:5px}
.fx-seg-f span{display:inline-flex;align-items:baseline;gap:4px;padding:3px 9px;border-radius:99px;background:rgba(255,255,255,.07);font-size:.68rem;
  line-height:1.35;color:rgba(238,241,255,.86)}
.fx-seg-f span b{font-weight:700;color:#fff;white-space:nowrap}
.fx-seg-f span::before{font-weight:700}
.fx-seg-f .si::before{content:"✓";color:#4ade80}.fx-seg-f .medio::before{content:"≈";color:#fbbf24}.fx-seg-f .no::before{content:"✗";color:#f87171}
.fx-seg-f .no{background:rgba(248,113,113,.14)}
.fx-seg-pie{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:.68rem;line-height:1.4;color:rgba(226,232,240,.72)}
.fx-seg-ver{display:inline-flex;flex:none;align-items:center;justify-content:center;min-height:26px;padding:0 12px;border:1px solid rgba(199,210,254,.3);
  border-radius:7px;background:rgba(255,255,255,.04);font-size:.7rem;font-weight:600;color:#fff !important;text-decoration:none !important;
  transition:background .15s,border-color .15s}
.fx-seg-ver:hover{border-color:#818cf8;background:linear-gradient(135deg,#4f46e5 0%,#7c3aed 100%);color:#fff !important}
.fx-seg-ver:focus-visible{outline:2px solid #a5b4fc;outline-offset:2px}
.fx-seg-alt{padding-top:8px;border-top:1px solid rgba(255,255,255,.1);font-size:.66rem;line-height:1.45;color:rgba(226,232,240,.62)}
.fx-seg-v{font-size:.76rem;line-height:1.45;color:rgba(226,232,240,.74)}
.fx-seg-n{display:block;margin-top:10px;font-size:.64rem;line-height:1.45;color:rgba(226,232,240,.52)}
.fx-seg-cara .mj-fc{display:inline-grid;place-items:center;width:38px;height:38px;border-radius:50%;overflow:hidden;background:rgba(255,255,255,.1);
  box-shadow:0 0 0 1px rgba(165,180,252,.3);font-size:.7rem;font-weight:700;color:#c7d2fe}
.fx-seg-cara .mj-fc img{width:38px !important;height:38px !important;object-fit:cover}
@media (pointer:coarse){.fx-seg-ver{min-height:32px;padding:0 14px}}
@media (max-width:640px){.fx-seg{padding:14px 13px 12px}.fx-seg-pc b{font-size:1.4rem}}
@media (prefers-reduced-motion:reduce){.fx-seg-ver{transition:none}}
/* Historial: lo que pasó con cada pick del cuadro (football_proximos.marcador_de), debajo de «Línea del partido» y «Jugador» */
.fx-seg-r{display:inline-flex;align-self:flex-start;align-items:center;gap:5px;max-width:100%;padding:3px 10px;border-radius:99px;
  background:rgba(255,255,255,.08);font-size:.68rem;font-weight:700;line-height:1.35;color:#e0e7ff}
.fx-seg-r.si{background:rgba(74,222,128,.16);color:#86efac}.fx-seg-r.no{background:rgba(248,113,113,.16);color:#fca5a5}
"""


def _clave_escudo(e, lado):
    """Con qué se busca el escudo de un equipo: su id de ESPN; en las ligas que se leen de FotMob (sin id de ESPN), el de FotMob, y si no
    hay ninguno, el lado. Con el id de ESPN vacío en los dos, el escudo de la visita pisaba al del local y salían iguales."""
    return str(e.get("espn_id") or "") or (f"fm:{e['fm_id']}" if e.get("fm_id") else lado)


def _ids(pr, p):
    """{sigla: clave del equipo}. La clave sirve para el escudo; donde hace falta el id de ESPN (_url_jugador) solo se usa si es un número."""
    return {pr["rl"]: _clave_escudo(p["local"], "L"), pr["rv"]: _clave_escudo(p["visita"], "V")}


def _logos(p):
    return {_clave_escudo(p["local"], "L"): p["local"].get("logo") or "", _clave_escudo(p["visita"], "V"): p["visita"].get("logo") or ""}


def cabecera(p, hora):
    """Fila de arriba: cuota, local, «vs» y hora (con la cuota del empate), visita y cuota."""
    logos = _logos(p)
    ml = (p.get("cuotas") or {}).get("ml") or {}
    cl, cv, ce = ml.get("local"), ml.get("visita"), ml.get("empate")
    fav_l = bool(cl and cv and cl < cv)
    fav_v = bool(cl and cv and cv < cl)

    def eq(e, rol, clase, cuota, fav):
        return nh._eq_prox({"id": _clave_escudo(e, rol[0]), "abrev": e["abbr"], "nombre": e["nombre"]}, logos, rol, clase, cuota, fav)
    empate = f'<span class="fx-emp">Empate <strong>{ce:.2f}</strong></span>' if ce else ""
    return (f'<div class="px pm">{eq(p["local"], "Local", "loc", cl, fav_l)}'
            f'<div class="px-cen"><span class="px-at">vs</span><span class="px-hora">{hora}</span>{empate}</div>'
            f'{eq(p["visita"], "Visita", "vis", cv, fav_v)}</div>')


def _foto(pr, jid):
    return pr["fotos"].get(str(jid), "")


def _cara(pr, j):
    return nh._cara(j["nombre"], _foto(pr, j["jid"]))


def _explica(a):
    n = math.floor(a["v"]) + a["mas"]
    return f'Se cumple si {a["eq"]} ' + (f'marca {_n_goles(n)} o {"más" if a["mas"] else "menos"}' if n else "no marca")


def _url_lineas(p, pr, que, a=None):
    """Dirección de «Líneas» con los dos equipos, el mercado `que` (una clave de football_lineas.ENLACES), el lado y la línea de este
    recuadro ya puestos. En «goles de un equipo», «tarjetas de un equipo», «ganador» (empate no válido) y «X2» el equipo del pick va
    primero (Equipo A). None si algún equipo no está en «Líneas»."""
    import football   # aquí dentro: football importa football_proximos, que importa este módulo
    ids = [str(p["local"].get("id") or ""), str(p["visita"].get("id") or "")]
    if que in ("equipo", "tarjetaseq", "tpeq", "tiroseq", "ganador") and a and a.get("eq") == pr.get("rv"):
        ids.reverse()
    elif que == "dcvisita":
        ids.reverse()
    partes = ids + [que]
    if a and "v" in a and "mas" in a:
        partes += ["mas" if a["mas"] else "menos", f'{min(math.floor(a["v"]) + 0.5, 99.5):.1f}']
    lin = "-".join(partes)
    if que not in fl.ENLACES or not fl.RE_ENLACE.fullmatch(lin):
        return None
    return "?" + urllib.parse.urlencode({"s": secciones.FUTBOL, "sl_f_g": football.G_EQUIPOS, "sl_f_v": football.LINEAS, "lin": lin})


def _url_jugador(c, team_id):
    """Dirección de «Jugador» con este jugador, su estadística y la línea del pick ya puestas (None si el dato no sirve para la dirección)."""
    import football   # aquí dentro: football importa football_proximos, que importa este módulo
    tid = str(team_id or "")
    fjug = f'{c.get("k")}-{tid if tid.isdigit() else ""}-{"tarjetas" if c.get("stat") == "amarillas" else c.get("stat")}-{min(math.floor(c["linea"]) + 0.5, 99.5):.1f}'
    if not fl.RE_JUGADOR.fullmatch(fjug):
        return None
    return "?" + urllib.parse.urlencode({"s": secciones.FUTBOL, "sl_f_g": football.G_EQUIPOS, "sl_f_v": football.JUGADOR, "fjug": fjug})


def _de_quien(p, pr, eq=None, titulo="Total del partido"):
    """La franja que encabeza un recuadro: de quién es la línea. Con `eq` (una sigla), solo de ese equipo; sin él, de los dos sumados."""
    if eq is None:
        return (f'<span class="pr-amb tot"><strong>{titulo}</strong><i>{_esc(p, pr, pr["rl"])}<u>+</u>{_esc(p, pr, pr["rv"])}</i></span>')
    local = eq == pr["rl"]
    nombre = ((p.get("local") if local else p.get("visita")) or {}).get("nombre") or eq
    return f'<span class="pr-amb eq"><strong>Solo {_e(nombre)}</strong><i>{_esc(p, pr, eq)}<u>·</u>{"local" if local else "visita"}</i></span>'


def _tile(tono, rot, val, cuerpo, ver=None, vivo="", ambito=""):
    """Un recuadro. `ver` = dirección de «Líneas» con esta línea (_url_lineas): suma el botón «Ver» al lado de la línea. `vivo` = la franja
    del partido en juego (_franja_vivo). Los dos van después de </b> para que football_proximos._RE_RECUADRO siga leyendo el título y la
    línea de los recuadros guardados. `ambito` = de quién es la línea (_de_quien): se ve arriba del todo, pero también va después de </b>."""
    if ambito and not ver:
        tono = f"{tono} pr-cv".lstrip()
    if ver:
        tono = f"{tono} pr-cv".lstrip()
        boton = (f'<a class="pr-ver" href="{_e(ver)}" target="_blank" title="Ver el historial de esta línea en Líneas" '
                 f'aria-label="Ver esta línea en Líneas">Ver</a>')
    else:
        boton = ""
    return f'<div class="pr-t {tono}"><small>{rot}</small><b>{val}</b>{boton}{ambito}{vivo}<em>{cuerpo}</em></div>'


# ---------------------------------------------------------------------------
# En vivo: cómo va cada línea con el partido en juego
# ---------------------------------------------------------------------------
def _vivo(p):
    """Cómo va el partido si se está jugando (football_proximos._en_juego); None antes, después o en la prórroga."""
    v = p.get("vivo")
    return v if p.get("estado") == "in" and v else None


def _franja_vivo(v, que, cumple=None, ahora=None, antes=None):
    """La franja «en vivo» de un recuadro: el minuto y cuántas van (`que`, HTML ya escapado) y, debajo, si la línea ya se decidió
    (`cumple` True o False) o su probabilidad con lo que falta (`ahora`) frente a la de antes del partido (`antes`).
    Sin <strong>: football_proximos._RE_DATOS lee el primero del recuadro, que es el de antes del partido."""
    if cumple is not None:
        tono, txt = ("si", "✓ Ya se cumplió") if cumple else ("no", "✗ Ya no se cumple")
    elif ahora is not None:
        ahora = min(max(ahora, 0.01), 0.99)       # mientras se juega nada es seguro
        tono = "sube" if ahora > antes + 0.02 else "baja" if ahora < antes - 0.02 else ""
        txt = f"Ahora {ahora:.0%} · antes {antes:.0%}"
    else:
        tono, txt = "", ""
    return (f'<span class="pr-vivo {tono}"><span class="pr-vm"><i aria-hidden="true"></i>{_e(v["cuando"])} · {que}</span>'
            + (f'<b class="pr-vp">{txt}</b>' if txt else "") + "</span>")


def _van(n, uno, varios):
    return f"aún sin {varios}" if n == 0 else f"va {n} {uno}" if n == 1 else f"van {n} {varios}"


def _vivo_conteo(p, clave, a):
    """Franja en vivo del recuadro de un conteo (tarjetas, córners, remates…). Lo que ya pasó corrige lo que se esperaba
    (football_modelo.prob_mas_en_vivo): 4 tarjetas al descanso dicen que el partido viene caliente."""
    v, c = _vivo(p), _CONTEOS[clave]
    if not v:
        return ""
    n = v.get(clave)
    if n is None:
        return _franja_vivo(v, f'ESPN no da {c["art"]} {c["varios"]} de este partido')
    que = _van(n, c["uno"], c["varios"])
    if n > a["v"]:
        return _franja_vivo(v, que, a["mas"])
    sobre = fm.prob_mas_en_vivo(clave, a["esperado"], n, fm.parte_que_queda(clave, v["min"], v["tiempo"]), a["v"])
    return _franja_vivo(v, que, ahora=sobre if a["mas"] else 1 - sobre, antes=a["p"])


def _vivo_tarjetas_eq(p, pr, a):
    """Franja en vivo del recuadro de tarjetas de un equipo: las que lleva ese equipo (football_proximos._en_juego, `tarjetas_eq`)."""
    v = _vivo(p)
    if not v:
        return ""
    n = (v.get("tarjetas_eq") or (None, None))[0 if a["eq"] == pr["rl"] else 1]
    if n is None:
        return _franja_vivo(v, "ESPN no da las tarjetas de este partido")
    que = f'{_e(a["eq"])} {_van(n, "tarjeta", "tarjetas")}'
    if n > a["v"]:
        return _franja_vivo(v, que, a["mas"])
    sobre = fm.prob_mas_en_vivo("tarjetas", a["esperado"], n, fm.parte_que_queda("tarjetas", v["min"], v["tiempo"]), a["v"])
    return _franja_vivo(v, que, ahora=sobre if a["mas"] else 1 - sobre, antes=a["p"])


def _vivo_goles(p, pr, antes, ya, cumple, nulo=None):
    """Franja en vivo de un recuadro de goles: el marcador y, si el marcador aún no la decidió (`ya` None; si no, True o False), la
    probabilidad con los goles que se esperan en lo que falta. `cumple(i, j)`: si la línea se da con un final i–j. `nulo(i, j)`: con ese
    final se devuelve lo apostado (empate no válido), así que la probabilidad se cuenta sin esos finales, como antes del partido."""
    v = _vivo(p)
    if not v:
        return ""
    gl, gv = v["goles"]
    que = f'{_e(pr["rl"])} {gl}–{gv} {_e(pr["rv"])}'
    if ya is not None:
        return _franja_vivo(v, que, ya)
    q = fm.parte_que_queda("goles", v["min"], v["tiempo"])
    m = _matriz(pr["ll"] * q, pr["lv"] * q)
    ahora = _suma(m, lambda i, j: cumple(gl + i, gv + j))
    if nulo:
        ahora /= max(1 - _suma(m, lambda i, j: nulo(gl + i, gv + j)), 1e-9)
    return _franja_vivo(v, que, ahora=ahora, antes=antes)


def _vivo_1t(p, pr, a):
    """Franja en vivo del recuadro del 1.er tiempo: en el 1.º, el marcador y lo que falta hasta el descanso; después, si se cumplió con el
    marcador del descanso (football_proximos._en_juego lo da en `goles_1t`)."""
    v = _vivo(p)
    if not v:
        return ""
    gl, gv = v["goles"]
    que = f'{_e(pr["rl"])} {gl}–{gv} {_e(pr["rv"])}'
    if v["tiempo"] == 1:
        if gl + gv > a["v"]:
            return _franja_vivo(v, que, a["mas"])
        q = fm._PRIMER_TIEMPO["goles"] * max(1 - v["min"] / fm._DURA[0], 1 / fm._DURA[0])     # parte del partido que falta hasta el descanso
        m = _matriz(pr["ll"] * q, pr["lv"] * q)
        return _franja_vivo(v, que, ahora=_suma(m, lambda i, j: (gl + gv + i + j > a["v"]) == a["mas"]), antes=a["p"])
    g1 = v.get("goles_1t")
    if g1 is None:
        return _franja_vivo(v, f"{que} · ESPN no da el marcador del descanso")
    return _franja_vivo(v, f"{que} · al descanso {g1[0]}–{g1[1]}", (sum(g1) > a["v"]) == a["mas"])


def _esc(p, pr, ab):
    url = str(_logos(p).get(_ids(pr, p).get(ab), ""))
    ok = url.startswith("https://") and not any(c in url for c in "\"'()<> \\")
    return (f'<img class="pr-esc" src="{_e(url)}" alt="" width="16" height="16">' if ok else "") + _e(ab)


_UNIDAD = {"tiros": "tiros", "tp": "tiros a puerta", "goles": "gol", "asist": "asistencia", "faltas": "faltas",
           "faltas_rec": "faltas recibidas", "amarillas": "tarjeta amarilla", "paradas": "paradas", "fuera_juego": "fuera de juego"}


def _minimo(c):
    n = math.floor(c["linea"]) + 1
    txt = _UNIDAD.get(c["stat"], c["texto"])
    if n == 1:
        txt = {"tiros": "tiro", "tiros a puerta": "tiro a puerta", "faltas": "falta", "faltas recibidas": "falta recibida",
               "paradas": "parada"}.get(txt, txt)
    return f"{n}+ {txt}"


def orden_jugador(c):
    """Primero las líneas más probables y con la racha más larga."""
    return -(round(c["conf"], 2) + 0.02 * min(c.get("racha", 0), 10)), -c["linea"], c["nombre"]


def elegir_jugadores(pr):
    """[(línea, lado «l» o «v»)] del recuadro de jugadores. El simulador comprueba estas mismas."""
    todos = [(c, lado) for lado in ("l", "v") for c in pr.get("picks_" + lado) or [] if c["conf"] >= _MJ_MIN]
    return sorted(todos, key=lambda x: orden_jugador(x[0]))[:_MJ_MAX]


def _mejores_jugadores(p, pr):
    todos = [(c, pr["r" + lado]) for c, lado in elegir_jugadores(pr)]
    filas = ""
    for c, ab in todos:
        ver = _url_jugador(c, _ids(pr, p)[ab])
        url = str(_logos(p).get(_ids(pr, p)[ab], ""))
        esc = (f'<span class="mj-ls"><img src="{_e(url)}" alt=""></span>' if url.startswith("https://") else f'<i class="mj-ab">{_e(ab)}</i>')
        k, n = c["hit"].split("/")
        l1 = f"Cumplido en {k} de {n}"
        if c.get("racha", 0) >= 3:
            l1 = f'🔥 {c["racha"]} seguidos · {l1.lower()}'
        cuota = c.get("cuota")
        lineas = [l1, f"Cuota {cuota:.2f} en {CASA}" if cuota else f'Cuota ~{1 / (max(c["conf"], 0.05) * _COMISION_J):.2f} (estimada)']
        if c.get("riesgo"):
            lineas.append("⚠ Es duda: confirma la alineación")
        if c.get("rival"):
            lineas.append(f'{c["rival"][0]} de {c["rival"][1]} ante este rival')
        css = "display:block;font-size:.66rem;opacity:.8;line-height:1.3;white-space:normal;margin-top:1px"
        extra = "".join(f'<span class="mj-x" style="{css}">{_e(x)}</span>' for x in lineas)
        pct = (f'<span class="mj-p {"alto" if c["conf"] >= 0.66 else "med"}" style="--r:{min(1, c["conf"]) * 100:.0f}%">'   # --r: la barra bajo el %
               f'{c["conf"]:.0%}</span>')
        if ver:   # como en la NBA: el % y debajo «Ver», que abre su ficha con esta estadística y esta línea
            pct = (f'<span class="mj-pv">{pct}<a class="mj-ver" href="{_e(ver)}" target="_blank" title="Abrir su ficha con esta línea" '
                   f'aria-label="Ver los datos de {_e(c["nombre"])}: {_e(_minimo(c))}">Ver</a></span>')
        filas += (f'<span class="mj-f">{nh._cara_mj(c["nombre"], _foto(pr, c["k"]))}<span class="mj-t">'
                  f'<span class="mj-n">{_e(c["nombre"])}</span><span class="mj-s">{esc}{_e(_minimo(c))}</span>{extra}</span>{pct}</span>')
    if not filas:
        if pr.get("en_camino"):
            motivo = "Cargando los jugadores…"
        elif not pr.get("con_picks"):
            motivo = "Activa «Datos de jugadores» (o ESPN no entregó alineaciones de estos equipos)"
        else:
            motivo = "Ningún titular habitual viene en racha con una línea"
        filas = f'<span class="mj-v">{motivo}</span>'
    return f'<span class="mj-g"><span class="mj-c">{filas}</span></span>'


_CONTEOS = {   # conteos del partido: columnas, líneas posibles y cómo se nombran
    # tarjetas: todas las que muestra el árbitro, amarillas y rojas (una doble amarilla son 3: amarilla, amarilla y roja), como en las casas
    "tarjetas": {"cols": ("Tarjetas", "TarjetasRival"), "lineas": (1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5), "rot": "tarjetas",
                 "uno": "tarjeta", "varios": "tarjetas", "art": "las", "esperadas": "Tarjetas esperadas", "icono": "🟨", "nota": " (amarillas y rojas)"},
    "corners": {"cols": ("Corners", "CornersRival"), "lineas": (5.5, 6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5, 13.5, 14.5), "rot": "córners",
                "uno": "córner", "varios": "córners", "art": "los", "esperadas": "Córners esperados", "icono": "🚩"},
    # Estos tres solo se muestran cuando son pick (_EXTRA). Medidos con 2.750 partidos de 7 ligas con cuotas (2025-26), cada uno con lo que
    # se sabía antes y la misma regla (cuota estimada de 1.37 a 1.55, al menos 60 %): faltas 69 %, remates a puerta 68 % y remates 67,5 %,
    # frente al 65–66 % de tarjetas y córners, con cuota estimada 1.41–1.44.
    "tp": {"cols": ("TP", "TPRival"), "lineas": tuple(x + 0.5 for x in range(3, 15)), "rot": "remates a puerta", "uno": "remate a puerta",
           "varios": "remates a puerta", "art": "los", "esperadas": "Remates a puerta esperados", "icono": "🎯"},
    "tiros": {"cols": ("Tiros", "TirosRival"), "lineas": tuple(x + 0.5 for x in range(14, 34)), "rot": "remates", "uno": "remate",
              "varios": "remates", "art": "los", "esperadas": "Remates esperados", "icono": "👟", "nota": " (a puerta y fuera)"},
    "faltas": {"cols": ("Faltas", "FaltasRival"), "lineas": tuple(x + 0.5 for x in range(16, 34)), "rot": "faltas", "uno": "falta",
               "varios": "faltas", "art": "las", "esperadas": "Faltas esperadas", "icono": "🦵"},
}
_EXTRA = ("tp", "tiros")
_ICONO_CONTEO = {"tarjetas": "tarjeta", "corners": "corner", "tp": "puerta", "tiros": "remate"}     # ícono del historial (nba_hoy._ICONO_HIST)
# Ya no son pick (pedido del usuario, 10 dic 2026): ni recuadro, ni línea recordada, ni historial. Siguen en _CONTEOS porque el simulador usa
# cuántas faltas se esperan para su box score.
_SIN_RECUADRO = ("faltas",)
_PRIOR_CONTEO = 4          # fueras de juego y minutos de gol (football_proximos): partidos «imaginarios» para no exagerar,
_PESO_RACHA = 0.5          # peso extra de cada uno de los últimos 5 partidos
_PESO_H2H = 1.0            # y de cada cruce entre ambos
_MIN_CONTEO = 8            # partidos mínimos con el dato, por equipo


def _total_de(r, cols):
    a, b = _val(r, cols[0]), _val(r, cols[1])
    return None if a is None or b is None else a + b


def _hist_estadisticas(h, eq, liga_espn, cols=("Tarjetas", "TarjetasRival", "Corners", "CornersRival")):
    """Historial para tarjetas y córners. Si la liga cargada no trae esos datos (Brasil, Argentina, MLS, Liga MX… en football-data
    solo vienen los resultados), se usan los últimos partidos del equipo en ESPN, que sí traen tarjetas y córners de cada partido.
    En las ligas que se leen de FotMob (sus equipos no tienen id de ESPN) se leen de la página de cada partido en FotMob.
    Devuelve (filas, «espn» | «fotmob» | «liga»)."""
    con_dato = sum(1 for r in h if all(_val(r, c) is not None for c in cols[:2]) or all(_val(r, c) is not None for c in cols[2:]))
    if con_dato >= _MIN_CONTEO or not liga_espn:
        return h, "liga"
    if not eq.get("espn_id"):
        if not football_espn.es_fotmob(liga_espn):
            return h, "liga"
        try:
            filas = football_espn.completar_stats_fotmob(liga_espn, h, _HIST_N)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("tarjetas y córners: no se pudieron leer de FotMob (%s)", liga_espn)
            return h, "liga"
        n_fm = sum(1 for r in filas if all(_val(r, c) is not None for c in cols[:2]) or all(_val(r, c) is not None for c in cols[2:]))
        return (filas, "fotmob") if n_fm > con_dato else (h, "liga")
    try:
        d = fr.ultimos(eq["espn_id"], eq.get("fd") or eq.get("nombre"), _HIST_N, liga_espn)
    except Exception:  # noqa: BLE001
        return h, "liga"
    filas = d.to_dict("records") if d is not None and len(d) else []
    n_espn = sum(1 for r in filas if all(_val(r, c) is not None for c in cols[:2]) or all(_val(r, c) is not None for c in cols[2:]))
    return (filas, "espn") if n_espn > con_dato else (h, "liga")


def fuente_stats(*fuentes):
    """De dónde salieron las tarjetas y córners del análisis («espn», «fotmob» o «liga»), con lo que dio _hist_estadisticas a cada equipo."""
    return next((x for x in ("espn", "fotmob") if x in fuentes), "liga")


_FUENTE_ST = {"espn": "ESPN · todas las competiciones", "fotmob": "FotMob · partidos de liga"}


def _linea_esperada(pr, clave, esperado, c2=False):
    """La mejor línea de tarjetas o córners cuando se esperan `esperado` en el partido. Con `c2`, la del rango de cuota ~2 (None si no hay)."""
    ops = []
    for x in _CONTEOS[clave]["lineas"]:
        p = fm.prob_mas(clave, esperado, x)
        ops += [{"v": x, "mas": mas, "p": q, "cuota": 1 / (max(q, 0.01) * _COMISION)} for mas, q in ((True, p), (False, 1 - p))]
    if c2:
        a = _elegir_c2(pr, f"c2:{clave}", ops)
        return a and {**a, "es_pick": True, "etq": None, "esperado": esperado, "filas": []}
    a = _elegir(pr, clave, ops)
    es_pick = bool(a) and _llega(a["p"])
    a = a or _cercana(ops)
    a.update(es_pick=es_pick, etq=_etiqueta(a["p"]), esperado=esperado, filas=[])
    return a


def _datos_conteo(pr, clave):
    """(historial de cada equipo con el dato, medias de la liga, árbitro, total esperado del partido) de un conteo; None si faltan datos."""
    c = _CONTEOS[clave]
    hists = [[r for r in h if _total_de(r, c["cols"]) is not None] for h in (pr.get("hs_l") or pr["h_l"], pr.get("hs_v") or pr["h_v"])]
    if min(map(len, hists)) < _MIN_CONTEO:
        return None
    liga = pr.get("liga_ct")
    if pr.get("fuente_st") == "espn" or not (liga or {}).get(c["cols"][0]):
        liga = fm.medias_de(hists[0] + hists[1])
    arb = (liga.get("arbitros") or {}).get(pr.get("arbitro"))
    return hists, liga, arb, fm.conteo_esperado(clave, *hists, liga, pr.get("margen"), pr.get("total"), pr.get("derbi"), pr.get("avance"), arb)


def _nota_arbitro(pr, arb):
    dif = math.exp(arb) - 1
    return (f'Árbitro: {pr["arbitro"]}', "en la media" if abs(dif) < 0.03 else f'{abs(dif):.0%} {"más" if dif > 0 else "menos"} tarjetas')


_TARJ_EQ = (0.5, 1.5, 2.5, 3.5, 4.5)


def _linea_tarjetas_eq(pr, esperados):
    """La mejor línea de tarjetas de uno de los dos equipos cuando se esperan `esperados` = (local, visita); None si ninguna es pick."""
    ops = []
    for eq, e in zip((pr["rl"], pr["rv"]), esperados):
        for x in _TARJ_EQ:
            q = fm.prob_mas("tarjetas", e, x)
            ops += [{"eq": eq, "v": x, "mas": mas, "p": p, "cuota": 1 / (max(p, 0.01) * _COMISION), "esperado": e} for mas, p in ((True, q), (False, 1 - q))]
    a = _elegir(pr, "tarjetas_eq", ops)
    return {**a, "etq": _etiqueta(a["p"]), "filas": []} if a and _llega(a["p"]) else None


def linea_tarjetas_equipo(pr):
    """Tarjetas (amarillas y rojas) de un solo equipo: la línea más probable de los dos que paga entre _CUOTA_MIN y _CUOTA_MAX. None si
    faltan datos o ninguna es pick. Es la línea del mercado que acierta más parejo (football_modelo.reparto): el total del partido, el mismo
    del recuadro de tarjetas, repartido entre los dos."""
    if "esperados" in pr:       # partido guardado: lo que se esperaba de cada uno
        e = pr["esperados"].get("tarjetas_eq")
        return _linea_tarjetas_eq(pr, e) if e else None
    d = _datos_conteo(pr, "tarjetas")
    if not d:
        return None
    hists, liga, arb, total = d
    s = fm.reparto(*hists, "Tarjetas", liga["Tarjetas"])
    a = _linea_tarjetas_eq(pr, (total * s, total * (1 - s)))
    if not a:
        return None
    local = a["eq"] == pr["rl"]
    mios, suyos = hists if local else hists[::-1]

    def cumple(col):
        return lambda r: (_val(r, col) > a["v"]) == a["mas"]
    a["filas"] = [(f'Lo cumplió {a["eq"]}', f'{sum(map(cumple("Tarjetas"), mios))} de {len(mios)}',
                   _detalle([r for r in mios if not cumple("Tarjetas")(r)], lambda r: _plural(round(_val(r, "Tarjetas")), "tarjeta"), "tarjeta")),
                  (f'Rivales de {pr["rv"] if local else pr["rl"]}', f'{sum(map(cumple("TarjetasRival"), suyos))} de {len(suyos)}',
                   _detalle([r for r in suyos if not cumple("TarjetasRival")(r)], lambda r: _plural(round(_val(r, "TarjetasRival")), "tarjeta"),
                            "tarjeta"))]
    h2h = [r for r in pr["h2h"] if _total_de(r, _CONTEOS["tarjetas"]["cols"]) is not None]      # del lado del local
    if h2h:
        a["filas"].append(("Cara a cara", f'{sum(map(cumple("Tarjetas" if local else "TarjetasRival"), h2h))} de {len(h2h)}'))
    if arb is not None:
        a["filas"].append(_nota_arbitro(pr, arb))
    return a


_TP_EQ = tuple(x + 0.5 for x in range(1, 10))      # de 1.5 a 9.5 remates a puerta de un equipo


_TIROS_EQ = tuple(x + 0.5 for x in range(4, 27))   # de 4.5 a 26.5 remates de un equipo
# remates de un solo equipo: mercado en pr["vistas"] y pr["esperados"], líneas, columna de los partidos y cómo se lee cada uno
_REMATES_EQ = {"tp": ("tp_eq", _TP_EQ, "TP", "a puerta", "remate a puerta", "remates a puerta"),
               "tiros": ("tiros_eq", _TIROS_EQ, "Tiros", "remates", "remate", "remates")}


def _linea_remates_eq(pr, clave, esperados):
    """La mejor línea de remates (`clave` «tiros») o remates a puerta («tp») de uno de los dos equipos cuando se esperan `esperados` =
    (local, visita); None si ninguna es pick."""
    mercado, lineas = _REMATES_EQ[clave][:2]
    ops = []
    for eq, e in zip((pr["rl"], pr["rv"]), esperados):
        for x in lineas:
            q = fm.prob_mas_equipo(clave, e, x)
            ops += [{"eq": eq, "v": x, "mas": mas, "p": p, "cuota": 1 / (max(p, 0.01) * _COMISION), "esperado": e} for mas, p in ((True, q), (False, 1 - q))]
    a = _elegir(pr, mercado, ops)
    return {**a, "etq": _etiqueta(a["p"]), "filas": []} if a and _llega(a["p"]) else None


def _linea_remates_equipo(pr, clave):
    """El total esperado del partido repartido entre los dos equipos (football_modelo.reparto). None si faltan datos o ninguna línea es pick."""
    mercado, _, col, corto, _, _ = _REMATES_EQ[clave]
    if "esperados" in pr:       # partido guardado: lo que se esperaba de cada uno
        e = pr["esperados"].get(mercado)
        return _linea_remates_eq(pr, clave, e) if e else None
    d = _datos_conteo(pr, clave)
    if not d:
        return None
    hists, liga, _, total = d
    s = fm.reparto(*hists, col, liga[col])
    a = _linea_remates_eq(pr, clave, (total * s, total * (1 - s)))
    if not a:
        return None
    local = a["eq"] == pr["rl"]
    mios, suyos = hists if local else hists[::-1]

    def fila(titulo, filas, c):
        fallos = [r for r in filas if (_val(r, c) > a["v"]) != a["mas"]]
        texto = (lambda r: f"{_val(r, c):.0f} {corto}") if clave == "tp" else (lambda r: _plural(round(_val(r, c)), "remate"))
        return titulo, f"{len(filas) - len(fallos)} de {len(filas)}", _detalle(fallos, texto, "puerta" if clave == "tp" else "remate")
    a["filas"] = [fila(f'Lo cumplió {a["eq"]}', mios, col), fila(f'Rivales de {pr["rv"] if local else pr["rl"]}', suyos, col + "Rival")]
    h2h = [r for r in pr["h2h"] if _total_de(r, _CONTEOS[clave]["cols"]) is not None]      # del lado del local
    if h2h:
        a["filas"].append(fila("Cara a cara", h2h, col if local else col + "Rival")[:2])
    if pr.get("fuente_st") in _FUENTE_ST:
        a["filas"].append(("Fuente", _FUENTE_ST[pr["fuente_st"]]))
    return a


def linea_tp_equipo(pr):
    """Remates a puerta de un solo equipo. Este mercado todavía no está medido con partidos pasados."""
    return _linea_remates_equipo(pr, "tp")


def linea_tiros_equipo(pr):
    """Remates (a puerta y fuera) de un solo equipo. Acertaba el 63–65 % prometiendo 68 %; con la corrección de football_modelo._REMATES_EQ
    (13 dic 2026: el local remata más, diferencias más marcadas y más variación) promete 68 % y acierta el 68–70 %."""
    return _linea_remates_equipo(pr, "tiros")


def _vivo_remates_eq(p, pr, clave, a):
    """Franja en vivo del recuadro de remates de un equipo (football_proximos._en_juego, `tp_eq` y `tiros_eq`)."""
    mercado, _, _, _, uno, varios = _REMATES_EQ[clave]
    v = _vivo(p)
    if not v or mercado not in v:      # football_proximos no lee ese dato en vivo: sin franja
        return ""
    n = (v.get(mercado) or (None, None))[0 if a["eq"] == pr["rl"] else 1]
    if n is None:
        return _franja_vivo(v, f"ESPN no da los {varios} de este partido")
    que = f'{_e(a["eq"])} {_van(n, uno, varios)}'
    if n > a["v"]:
        return _franja_vivo(v, que, a["mas"])
    sobre = fm.prob_mas_en_vivo(clave, a["esperado"], n, fm.parte_que_queda(clave, v["min"], v["tiempo"]), a["v"], fm.disp_equipo(clave))
    return _franja_vivo(v, que, ahora=sobre if a["mas"] else 1 - sobre, antes=a["p"])


def linea_conteo(pr, clave, c2=False):
    """La mejor línea (una sola) de tarjetas o córners del partido. None si faltan datos (o, con `c2`, si no hay pick a cuota ~2).

    El total esperado sale de football_modelo (liga, equipos, guion del partido, derbi, árbitro…). De todas las líneas «más» y
    «menos» se elige la más probable cuya cuota estimada está dentro del rango de picks. El historial solo se muestra."""
    d = None if clave in _SIN_RECUADRO else _datos_conteo(pr, clave)
    if not d:
        return None
    c, (hists, liga, arb, esperado) = _CONTEOS[clave], d
    a = _linea_esperada(pr, clave, esperado, c2)
    if not a:
        return None

    def cumple(r):
        return (_total_de(r, c["cols"]) > a["v"]) == a["mas"]
    h2h = [r for r in pr["h2h"] if _total_de(r, c["cols"]) is not None]
    if not h2h and pr.get("fuente_st") in _FUENTE_ST:   # cruces directos dentro de los partidos de ESPN o de FotMob
        h2h = [r for r in hists[0] if str(r.get("Rival") or "").lower() == str(pr.get("nom_v") or "").lower()][-10:]
    filas = []
    uno_varios = ("a puerta", "a puerta") if clave == "tp" else (c["uno"], c["varios"])     # «5 a puerta»: la diana ya dice que son remates
    for ab, h in zip((pr["rl"], pr["rv"]), hists):
        filas.append((f"En partidos de {ab}", f"{sum(map(cumple, h))} de {len(h)}",
                      _detalle([r for r in h if not cumple(r)], lambda r: _plural(round(_total_de(r, c["cols"])), *uno_varios),
                               _ICONO_CONTEO.get(clave, ""))))
    if h2h:
        filas.append(("Cara a cara", f"{sum(map(cumple, h2h))} de {len(h2h)}"))
    if clave == "tarjetas" and arb is not None:
        filas.append(_nota_arbitro(pr, arb))
    ctx = [x for x in ("derbi" if pr.get("derbi") else None,
                       {"parejo": "partido parejo", "desigual": "partido desigual"}.get(fm.guion(pr.get("margen")))) if x]
    if ctx:
        filas.append(("Contexto", " · ".join(ctx)))
    if pr.get("fuente_st") in _FUENTE_ST:
        filas.append(("Fuente", _FUENTE_ST[pr["fuente_st"]]))
    a["filas"] = filas
    return a


def _recuadro_conteo(p, pr, clave, c2=False, cands=None):
    """El recuadro de un conteo del partido. Los de _EXTRA (remates) y los de cuota ~2 (`c2`) solo salen si son pick: sin datos o sin
    pick no se muestran. En `cands` (si se pasa) queda el pick para «Lo más seguro contra este rival» (_html_segura)."""
    if clave in _SIN_RECUADRO:
        return ""
    c = _CONTEOS[clave]
    if "esperados" in pr:       # partido guardado: solo se conoce el total que se esperaba
        if clave not in pr["esperados"]:
            return ""
        a = _linea_esperada(pr, clave, pr["esperados"][clave], c2)
    else:
        a = linea_conteo(pr, clave, c2)
    if (clave in _EXTRA or c2) and not (a and a["es_pick"]):
        return ""
    if not a:
        return _tile("", f'{c["icono"]} {c["rot"]}', "Sin datos",
                     f'No hay al menos {_MIN_CONTEO} partidos con {c["varios"]} de cada equipo (ni en la liga, ni en ESPN ni en FotMob).')
    n = math.floor(a["v"]) + 1 if a["mas"] else math.floor(a["v"])
    expl = f'Se cumple si hay {n} {c["uno"] if n == 1 else c["varios"]} o {"más" if a["mas"] else "menos"} entre los dos equipos{c.get("nota", "")}'
    es_pick = a["es_pick"]
    cuerpo = nh._sub_pick(a, [(c["esperadas"], f'{a["esperado"]:.1f}')], a["etq"] if es_pick else None, a["filas"], expl=expl, ids=_ids(pr, p),
                          logos=_logos(p))
    if not es_pick:
        cuerpo += f'<span class="fx-por">Sin pick: {_SIN_PICK}</span>'
    rot = f'{c["icono"]} Pick {c["rot"]}' if es_pick else f'{c["icono"]} {c["rot"]} · sin pick'
    ver = _url_lineas(p, pr, clave, a)
    if es_pick and not c2 and cands is not None:
        cands.append(_candidato(f'{c["icono"]} {c["rot"].capitalize()} del partido', _txt_linea(a), a, ver, clave))
    return _tile("med" if es_pick else "", rot, f'{"▲ Más" if a["mas"] else "▼ Menos"} {a["v"]:g}', cuerpo, ver,
                 _vivo_conteo(p, clave, a), _de_quien(p, pr))


def _bloque_c2(p, pr):
    """Botón «Cuota ~1.45 | Cuota ~2» sobre los recuadros. Al pasar a ~2 se ven, en lugar de los de siempre, los picks de remates a puerta
    y córners que pagan entre _C2_MIN y _C2_MAX (los únicos que acertaron más del 53 % a esa cuota). Es HTML puro: cambia al
    instante y va dentro del análisis guardado. Queda fuera de la tabla de recuadros (football_proximos._RE_TABLA): sus picks no se mezclan
    con los de ~1.45 en las estadísticas ni en los avisos."""
    tiles = "".join(_recuadro_conteo(p, pr, k, True) for k in _C2_MERCADOS)
    if not tiles:
        tiles = (f'<span class="fx-c2-v">Hoy ninguna línea de remates a puerta o córners paga entre {_C2_MIN:.2f} y {_C2_MAX:.2f} '
                 f'con al menos un {_C2_P:.0%} de probabilidad (o faltan datos de esos mercados).</span>')
    return ('<details class="fx-c2"><summary aria-label="Cambiar entre los picks a cuota 1.45 y los picks a cuota 2">'
            '<span class="a">Cuota ~1.45</span><span class="b">Cuota ~2</span></summary>'
            '<span class="fx-c2-n">Solo remates a puerta y córners: en 2.855 partidos pasados acertaron cerca del 55 % con cuota estimada '
            '~1.85, apenas lo que hace falta para no perder. Los demás mercados aciertan menos a esta cuota. Tómalo solo si tu casa paga al '
            f'menos la cuota estimada de cada recuadro.</span><div class="pr-tiles fx-c2t">{tiles}</div></details>')


def _recuadro_resultado(p, pr, sub, cands=None):
    """Recuadro de doble oportunidad o empate no válido (pick_resultado); "" si no hay pick."""
    a = pick_resultado(pr)
    if not a:
        return ""
    k, rl, rv, eq = a["k"], pr["rl"], pr["rv"], a["eq"]
    gl_, ge_, gv_ = uno_x_dos_calibrado(*_uno_x_dos(pr["m"]))      # los mismos % con los que se eligió el pick
    filas = [(f"Gana {rl}", f'{gl_:.0%}'), ("Empate", f'{ge_:.0%}'), (f"Gana {rv}", f'{gv_:.0%}')]
    nulo = None
    if k == "12":
        rot, val, expl, que = "Pick doble oportunidad", f"{_e(rl)} o {_e(rv)}", "Se cumple si no terminan empatados", "sinempate"

        def cumple(i, j):
            return i != j
    elif k in ("1X", "X2"):
        rot, val, expl, que = "Pick doble oportunidad", f"{_esc(p, pr, eq)} o empate", f"Se cumple si {eq} gana o empata", "dclocal" if k == "1X" else "dcvisita"

        def cumple(i, j):
            return i >= j if k == "1X" else i <= j
    else:
        rot, val, que = "Pick empate no válido", f"{_esc(p, pr, eq)} gana", "ganador"
        expl = f"Se cumple si {eq} gana; si empatan, se devuelve lo apostado"

        def cumple(i, j):
            return i > j if k == "L" else i < j

        def nulo(i, j):
            return i == j
    ver = _url_lineas(p, pr, que, a)
    if cands is not None:
        cands.append(_candidato("🆚 Resultado del partido", f"{rl} o {rv} (sin empate)" if k == "12" else f"{eq} o empate" if k in ("1X", "X2")
                                else f"{eq} gana (empate no válido)", a, ver, "resultado"))
    return _tile("med", rot, val, sub(a, filas, expl), ver, _vivo_goles(p, pr, a["p"], None, cumple, nulo),
                 _de_quien(p, pr, titulo="Resultado del partido"))


def _recuadro_remates_eq(p, pr, clave, sub, cands=None):
    """Recuadro de remates a puerta («tp») o de remates totales («tiros») de un solo equipo; "" si no hay pick."""
    a = linea_tp_equipo(pr) if clave == "tp" else linea_tiros_equipo(pr)
    if not a:
        return ""
    uno, varios = _REMATES_EQ[clave][4:]
    n = math.floor(a["v"]) + 1 if a["mas"] else math.floor(a["v"])
    expl = f'Se cumple si {a["eq"]} hace {n} {uno if n == 1 else varios} o {"más" if a["mas"] else "menos"}' + ("" if clave == "tp" else " (a puerta y fuera)")
    rot, que = ("🎯 Pick remates a puerta de un equipo", "tpeq") if clave == "tp" else ("👟 Pick remates totales de un equipo", "tiroseq")
    ver = _url_lineas(p, pr, que, a)
    if cands is not None:
        cands.append(_candidato(f'{"🎯 Remates a puerta" if clave == "tp" else "👟 Remates"} de {a["eq"]}', _txt_linea(a), a, ver, clave + "_eq"))
    return _tile("med", rot, f'{_esc(p, pr, a["eq"])} {"▲ Más" if a["mas"] else "▼ Menos"} {a["v"]:g}',
                 sub(a, [(f'{varios.capitalize()} esperados de {a["eq"]}', f'{a["esperado"]:.1f}')], expl), ver,
                 _vivo_remates_eq(p, pr, clave, a), _de_quien(p, pr, a["eq"]))


def _recuadros(p, pr, cands=None):
    """Los recuadros del análisis. En `cands` (si se pasa una lista) quedan sus picks para «Lo más seguro contra este rival»."""
    ids, logos = _ids(pr, p), _logos(p)
    cands = [] if cands is None else cands

    def sub(a, filas, expl):
        return nh._sub_pick(a, filas, a.get("etq"), a.get("filas"), expl=expl, ids=ids, logos=logos)
    # Una sola tabla: cada total del partido y, justo al lado, la línea de un solo equipo de esa misma estadística. Primero tarjetas y
    # córners, luego los goles y el resultado, después los remates y, al final y a todo lo ancho, los jugadores.
    tiles = []

    def poner(orden, html):
        tiles.append((orden, html))
    poner(10, _recuadro_conteo(p, pr, "tarjetas", cands=cands))
    poner(20, _recuadro_conteo(p, pr, "corners", cands=cands))
    gl, gv = (_vivo(p) or {}).get("goles") or (0, 0)       # en vivo, el marcador de ahora (para ver si ya se decidió la línea)
    a, motivo = pick_total(pr)
    if a:      # sin pick también se muestra la línea más probable, sin etiqueta de confianza
        lt, n = p.get("linea_total"), math.floor(a["v"]) + a["mas"]
        cuerpo = sub({**a, "etq": None if motivo else a["etq"]},
                     [("Goles simulados", str(sum(pr["marcador_sim"]))), ("Línea casas", f"{float(lt):g}" if lt else "sin dato")],
                     f'Se cumple si hay {_n_goles(n)} o {"más" if a["mas"] else "menos"} entre los dos equipos')
        x, mas = a["v"], a["mas"]
        if not motivo:
            cands.append(_candidato("⚽ Goles del partido", _txt_linea(a), a, _url_lineas(p, pr, "total", a), "total"))
        poner(30, _tile("" if motivo else "med", "Total · sin pick" if motivo else "Pick total", f'{"▲ Más" if a["mas"] else "▼ Menos"} {a["v"]:g}',
                           cuerpo + (f'<span class="fx-por">Sin pick: {motivo}</span>' if motivo else ""), _url_lineas(p, pr, "total", a),
                           _vivo_goles(p, pr, a["p"], mas if gl + gv > x else None, lambda i, j: (i + j > x) == mas), _de_quien(p, pr)))
    a = pick_equipo_05(pr)
    if a:
        marco = (gl if a["eq"] == pr["rl"] else gv) > 0
        cands.append(_candidato(f'⚽ Goles de {a["eq"]}', "Marca (más de 0.5)", a, _url_lineas(p, pr, "equipo", a), "equipo05"))
        poner(31, _tile("med", "Pick goles de un equipo", f'{_esc(p, pr, a["eq"])} ▲ Más 0.5',
                           sub(a, [], f'Se cumple si {a["eq"]} marca 1 gol o más'), _url_lineas(p, pr, "equipo", a),
                           _vivo_goles(p, pr, a["p"], True if marco else None,
                                       lambda i, j, local=a["eq"] == pr["rl"]: (i if local else j) > 0), _de_quien(p, pr, a["eq"])))
    a = linea_tarjetas_equipo(pr)
    if a:
        n = math.floor(a["v"]) + 1 if a["mas"] else math.floor(a["v"])
        expl = (f'Se cumple si {a["eq"]} recibe {n} tarjeta{"" if n == 1 else "s"} o {"más" if a["mas"] else "menos"} (amarillas y rojas)' if n
                else f'Se cumple si {a["eq"]} no recibe tarjetas')
        cands.append(_candidato(f'🟨 Tarjetas de {a["eq"]}', _txt_linea(a), a, _url_lineas(p, pr, "tarjetaseq", a), "tarjetas_eq"))
        poner(11, _tile("med", "🟨 Pick tarjetas de un equipo", f'{_esc(p, pr, a["eq"])} {"▲ Más" if a["mas"] else "▼ Menos"} {a["v"]:g}',
                           sub(a, [(f'Tarjetas esperadas de {a["eq"]}', f'{a["esperado"]:.1f}')], expl), _url_lineas(p, pr, "tarjetaseq", a),
                           _vivo_tarjetas_eq(p, pr, a), _de_quien(p, pr, a["eq"])))
    poner(51, _recuadro_remates_eq(p, pr, "tp", sub, cands))
    a = pick_ambos(pr)
    if a["es_pick"]:
        si = a["si"]
        cands.append(_candidato("⚽ Ambos anotan", "Sí" if si else "No", a, _url_lineas(p, pr, "ambossi" if si else "ambosno"), "ambos"))
        poner(33, _tile("med", "Pick ambos anotan", f'Ambos anotan: {"Sí" if a["si"] else "No"}',
                           sub(a, [], "Se cumple si los dos marcan" if a["si"] else "Se cumple si al menos uno no marca"),
                           _url_lineas(p, pr, "ambossi" if a["si"] else "ambosno"),
                           _vivo_goles(p, pr, a["p"], si if gl and gv else None, lambda i, j: (i > 0 and j > 0) == si),
                           _de_quien(p, pr, titulo="Los dos equipos")))
    poner(34, _recuadro_resultado(p, pr, sub, cands))
    a = pick_primer_tiempo(pr)
    if a:
        n = math.floor(a["v"]) + a["mas"]
        expl = (f'Se cumple si hay {_n_goles(n)} o {"más" if a["mas"] else "menos"} entre los dos antes del descanso' if n
                else "Se cumple si no hay goles antes del descanso")
        cands.append(_candidato("⏱️ Goles del 1.er tiempo", _txt_linea(a), a, _url_lineas(p, pr, "primertiempo", a), "1t"))
        poner(32, _tile("med", "Pick goles 1.er tiempo", f'{"▲ Más" if a["mas"] else "▼ Menos"} {a["v"]:g}',
                           sub(a, [("Goles esperados al descanso", f'{a["esperado"]:.1f}')], expl), _url_lineas(p, pr, "primertiempo", a),
                           _vivo_1t(p, pr, a), _de_quien(p, pr, titulo="Total del 1.er tiempo")))
    poner(50, _recuadro_conteo(p, pr, "tp", cands=cands))
    poner(60, _recuadro_conteo(p, pr, "tiros", cands=cands))
    poner(61, _recuadro_remates_eq(p, pr, "tiros", sub, cands))
    if "esperados" not in pr:
        poner(90, _tile("med fx-jug", "Mejores picks de jugadores", "En racha · titulares oficiales" if pr.get("once") else "Líneas en racha",
                           _mejores_jugadores(p, pr)))
    return "".join(html for _, html in sorted(tiles, key=lambda x: x[0]))


def recuadros_guardados(p, pr, esperados):
    """Los mismos recuadros con lo que se guarda de todos los partidos: los goles del modelo y `esperados` = {mercado: total}. Sin el
    historial de los equipos ni los jugadores, que solo se piden al abrir el análisis."""
    pr["rl"], pr["rv"] = _siglas(p)
    anclar(pr, p).update(h_l=[], h_v=[], h2h=[], esperados=esperados)
    pr["marcador_sim"] = marcador_simulado(pr)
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
    """Los goles del marcador simulado repartidos en 1.er y 2.º tiempo. La parte que cae antes del descanso sale de los partidos de los dos
    equipos; si su liga no trae los goles por tiempo (copas europeas, por ejemplo), es la de siempre (football_modelo._PRIMER_TIEMPO)."""
    rl, rv, t = pr["rl"], pr["rv"], pr["tiempos"]
    gl, gv = pr["marcador_sim"]
    f1 = (t[0][0] + t[1][0]) / 2 if t else fm._PRIMER_TIEMPO["goles"]
    q1, q2 = (1 - math.exp(-pr["total"] * f) for f in (f1, 1 - f1))
    l1, v1 = int(gl * f1 + 0.5), int(gv * f1 + 0.5)      # el 2.º tiempo es el resto, así siempre suman el marcador
    if not l1 + v1 and gl + gv and q1 >= 0.5:      # lo más probable es un gol antes del descanso: que el marcador no diga lo contrario
        l1, v1 = (1, 0) if (gl, pr["ll"]) >= (gv, pr["lv"]) else (0, 1)
    cols = [("1.er tiempo", l1, v1), ("2.º tiempo", gl - l1, gv - v1), ("Final", gl, gv)]
    celdas = '<span class="h"></span>' + "".join(f'<span class="h{" fin" if c[0] == "Final" else ""}">{c[0]}</span>' for c in cols)
    for ab, k in ((rl, 1), (rv, 2)):
        celdas += f'<span class="e">{eq(ab)}</span>' + "".join(f'<span class="{"fin" if c[0] == "Final" else ""}">{c[k]}</span>' for c in cols)
    tabla = f'<div class="cf-ls">{celdas}</div>'
    barras = "".join(f'<div><div class="cf-f"><span>Gol en el {n}</span><b>{q:.0%}</b></div><div class="cf-me"><i style="width:{q * 100:.0f}%"></i></div></div>'
                     for n, q in (("1.er tiempo", q1), ("2.º tiempo", q2)))
    nota = (f"Hubo gol en el 1.er tiempo en {t[0][1]} de {t[0][2]} partidos de {_e(rl)} y en {t[1][1]} de {t[1][2]} de {_e(rv)}." if t
            else f"Reparto estimado: en promedio, el {f1:.0%} de los goles cae en el 1.er tiempo.") + estimados
    return _tarjeta("Goles por tiempo", f'{tabla}<div class="cf-pq"><em>Probabilidad de gol</em>{barras}</div>', "Simulado", nota)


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
    """Lo que el modelo le da a cada resultado frente a lo que dicen las cuotas: dos barras por resultado y, al lado, cuánto difieren."""
    ml = (p.get("cuotas") or {}).get("ml") or {}
    casas = None
    if all(ml.get(k) for k in ("local", "empate", "visita")):
        inv = [1 / ml["local"], 1 / ml["empate"], 1 / ml["visita"]]
        casas = [i / sum(inv) for i in inv]
    mod = _uno_x_dos(pr["m_modelo"])

    def barra(quien, q, clase):
        return f'<div class="cf-vs {clase}"><span>{quien}</span><div><i style="width:{q * 100:.0f}%"></i></div><b>{q:.0%}</b></div>'
    filas = ""
    for k, n in enumerate((f"Gana {_e(pr['rl'])}", "Empate", f"Gana {_e(pr['rv'])}")):
        m, dif = mod[k], ""
        if casas:
            d = round(m * 100) - round(casas[k] * 100)      # con los porcentajes tal como se leen
            dif = ('<em>Casi igual</em>' if abs(d) < 2 else f'<em class="{"mas" if d > 0 else "menos"}">Modelo {d:+d} puntos</em>'.replace("-", "−"))
        filas += (f'<div class="cf-vr"><div class="cf-f"><strong>{n}</strong>{dif}</div>{barra("Modelo", m, "m")}'
                  f'{barra("Casas", casas[k], "c") if casas else ""}</div>')
    nota = ("Casas: lo que dicen las cuotas de ESPN, sin su margen. «Modelo +4 puntos»: el modelo lo ve 4 puntos más probable que las casas." if casas
            else "ESPN todavía no publica cuotas de este partido.")
    return _tarjeta("Modelo vs casas", filas, "Quién gana", nota)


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
        return '<div class="pf-s"><em>No se pudo leer el parte de lesiones ahora.</em></div>'
    if not det:
        return '<div class="pf-s"><em>No hay bajas informadas.</em></div>'
    return "".join(f'<div class="bx-w"><div class="bx-r"><div class="bx-n">{_nom_pos(d)}{"<small>" + _e(d["lesion"][:90]) + "</small>" if d.get("lesion") else ""}</div>'
                   f'{nh._pill("Baja" if d["p"] >= 0.85 else "Duda", "mal" if d["p"] >= 0.85 else "med")}</div></div>'
                   for d in det) + _SIN_JUGADORES


def _es_baja(estado):
    e = str(estado).lower()
    return "out" in e or "suspen" in e


def _nom_pos(b):
    """Nombre del jugador y, al lado, su posición (si se sabe)."""
    pos = f'<span class="bx-pos">{_e(b["pos"])}</span>' if b.get("pos") else ""
    return f'<b>{_e(b["nombre"])}{pos}</b>'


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
        fuera = [b["nombre"] + (f' ({b["pos"].lower()})' if b.get("pos") else "") for b in d["bajas"] if _es_baja(b["estado"])]
        if fuera:
            filas.append(f'<div class="fc-fuera">No juegan: {_e(", ".join(fuera))}</div>')
        return "".join(filas) if len(filas) > 1 else '<div class="pf-s"><em>Sin partidos suficientes.</em></div>'
    return _seccion("🔥 Jugadores en foco", _columnas(p, pr, col),
                    "Tiros por partido en sus últimos 5 apariciones frente a su promedio anterior. Gol+asist.: en esos mismos 5. "
                    "Las barras son sus tiros partido a partido (la última es la más reciente). No se cuentan los lesionados ni los sancionados.")


def _rec(r):
    return f'{r["g"]}G-{r["e"]}E-{r["p"]}P ({r["dif"]:+.1f} goles por partido)'


def _html_bajas(p, pr):
    def col(lado, d):
        out = []
        if pr.get("det_" + lado) is None:
            out.append('<div class="pf-s"><em>No se pudo leer el parte de lesiones ahora.</em></div>')
        if d["bajas"]:
            out.append(f'<div class="bx-t">Bajas y dudas<span>{len(d["bajas"])}</span></div>')
        for b in d["bajas"]:
            baja = _es_baja(b["estado"])
            pill = nh._pill("Baja" if baja else "Duda", "mal" if baja else "med")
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
            out.append(f'<div class="bx-w"><div class="bx-r">{_cara(pr, b)}<div class="bx-n">{_nom_pos(b)}{sub}</div>{pill}</div>{info}</div>')
        if d["regresos"]:
            out.append(f'<div class="bx-t">Regresos<span>{len(d["regresos"])}</span></div>')
            for r in d["regresos"]:
                out.append(f'<div class="bx-w"><div class="bx-r">{_cara(pr, r)}<div class="bx-n"><b>{_e(r["nombre"])}</b>'
                           f'<small>estuvo {r["perdidos"]} partidos sin jugar · titular en {r["tit"]} de {r["vuelta"]} desde su vuelta</small></div>'
                           f'{nh._pill("Volvió", "med")}</div></div>')
        if not d["bajas"] and not d["regresos"] and pr.get("det_" + lado) is not None:
            out.append('<div class="pf-s"><em>No hay bajas informadas ni regresos recientes.</em></div>')
        return "".join(out)
    return _seccion("🩺 Bajas y regresos", _columnas(p, pr, col, lambda lado: _bajas_simples(pr, lado)),
                    "Lesiones, sanciones y dudas según FotMob y ESPN. «Lo absorben»: compañeros que suman más tiros, goles y "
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


# ---------------------------------------------------------------------------
# Rachas de cada equipo: qué viene logrando partido tras partido
# ---------------------------------------------------------------------------
_RACHA_MIN = 4            # partidos seguidos para hablar de racha
_RACHA_SEDE_MIN = 3       # misma sede que hoy (de local / de visita): cuenta con menos partidos, pero solo si supera a la racha general


def _gf_gc(r):
    return _val(r, "GF"), _val(r, "GC")


def _si(r, f):
    """f(GF, GC) con los goles de la fila; None si falta alguno."""
    a, b = _gf_gc(r)
    return None if a is None or b is None else bool(f(a, b))


def _si_total(r, cols, minimo):
    t = _total_de(r, cols)
    return None if t is None else t >= minimo


# (clave, «lleva N partidos seguidos…», qué cumple una fila, la clave más fuerte que la hace innecesaria)
_RACHAS = (
    ("g2", "marcando 2 o más goles", lambda r: _si(r, lambda a, b: a >= 2), None),
    ("g1", "marcando gol", lambda r: _si(r, lambda a, b: a >= 1), "g2"),
    ("cero", "dejando la portería a cero", lambda r: _si(r, lambda a, b: b == 0), None),
    ("gana", "ganando", lambda r: _si(r, lambda a, b: a > b), None),
    ("invicto", "sin perder", lambda r: _si(r, lambda a, b: a >= b), "gana"),
    ("pierde", "perdiendo", lambda r: _si(r, lambda a, b: a < b), None),
    ("sin_ganar", "sin ganar", lambda r: _si(r, lambda a, b: a <= b), "pierde"),
    ("ambos", "con ambos equipos anotando", lambda r: _si(r, lambda a, b: a >= 1 and b >= 1), None),
    ("m25", "con más de 2.5 goles en el partido", lambda r: _si(r, lambda a, b: a + b >= 3), None),
    ("m15", "con más de 1.5 goles en el partido", lambda r: _si(r, lambda a, b: a + b >= 2), "m25"),
    ("u15", "con menos de 1.5 goles en el partido", lambda r: _si(r, lambda a, b: a + b <= 1), None),
    ("u25", "con menos de 2.5 goles en el partido", lambda r: _si(r, lambda a, b: a + b <= 2), "u15"),
)
_RACHAS_STATS = (        # salen de las filas con tarjetas y córners (liga o ESPN)
    ("c10", "con más de 9.5 córners en el partido", lambda r: _si_total(r, ("Corners", "CornersRival"), 10), None),
    ("t5", "con más de 4.5 tarjetas en el partido", lambda r: _si_total(r, ("Tarjetas", "TarjetasRival"), 5), None),
)


def _en_orden(filas):
    """Del partido más antiguo al más reciente (por fecha si la trae; si no, como vienen)."""
    try:
        return sorted(filas, key=lambda r: (r.get("Date") is None or pd.isna(r.get("Date")), r.get("Date")))
    except Exception:  # noqa: BLE001 - fechas de tipos mezclados
        return list(filas)


def _seguidos(filas, cumple):
    """Cuántos partidos seguidos, contando desde el más reciente, cumplió `cumple`. Para donde falte el dato."""
    n = 0
    for r in reversed(filas):
        if cumple(r) is not True:
            break
        n += 1
    return n


def _rachas_equipo(h, hs, local):
    """[(partidos seguidos, texto, sede o "")] de un equipo, de la más larga a la más corta, sin repetir lo que otra implica.

    h = últimos partidos de liga del equipo (goles) · hs = los de tarjetas y córners · local = ¿hoy juega de local?
    Cuenta todas las rachas de _RACHA_MIN partidos o más y, aparte, las de su misma sede de hoy (_RACHA_SEDE_MIN o más) si superan a la general."""
    out = []
    sede = "Local" if local else "Visita"
    for filas, definiciones in ((_en_orden(h or []), _RACHAS), (_en_orden(hs or []), _RACHAS_STATS)):
        gen = {k: _seguidos(filas, f) for k, _, f, _ in definiciones}
        misma = [r for r in filas if r.get("Condicion") == sede]      # sin los de cancha neutral
        loc = {k: _seguidos(misma, f) for k, _, f, _ in definiciones}
        for k, texto, _f, fuerte in definiciones:
            n, ns = gen[k], loc[k]
            if n >= _RACHA_MIN and not (fuerte and gen[fuerte] >= n):
                out.append((n, texto, ""))
            if ns >= _RACHA_SEDE_MIN and ns > n and not (fuerte and loc[fuerte] >= ns):
                out.append((ns, texto, "de local" if local else "de visita"))
    return sorted(out, key=lambda x: -x[0])


# Las rachas cuentan TODOS los partidos oficiales del equipo (agenda de ESPN: liga, copas y torneos internacionales; sin amistosos).
# Con solo los de liga, un 1-0 de Europa League en medio no cortaba «más de 1.5 goles» y salía una racha de 17 donde había 7.
_LOTE_STATS = 4        # partidos sin córners ni tarjetas que se piden a ESPN por pasada (en la cartelera; el análisis, de a 8)
_UN_DIA = pd.Timedelta(days=1)


def filas_racha(eventos, espn_id, h=None):
    """Los partidos oficiales de un equipo (`eventos`, de fr.oficiales) como filas del historial para contar sus rachas: goles, sede y
    fecha, y los córners y tarjetas de su fila en la liga cargada (`h`) cuando es el mismo partido (fecha ±1 día y mismo marcador).
    Los demás (copas, torneos internacionales o lo que la liga aún no trae) quedan sin ese dato hasta `completar_stats`."""
    yo = str(espn_id)
    por_dia = {}
    for r in h or []:
        d = pd.Timestamp(r["Date"]) if r.get("Date") is not None else pd.NaT
        if not pd.isna(d):
            por_dia.setdefault(d.normalize(), []).append(r)
    filas = []
    for e in eventos:
        local = e["local"]["id"] == yo
        rv = e["visita"] if local else e["local"]
        gf, gc = (e["gl"], e["gv"]) if local else (e["gv"], e["gl"])
        fecha = pd.Timestamp(e["fecha"]).tz_convert(None)
        f = {"Date": fecha, "GF": gf, "GC": gc, "Condicion": "Neutral" if e["neutral"] else "Local" if local else "Visita",
             "Rival": rv["nombre"], "Torneo": e.get("torneo") or "", "_e": e, "_yo": yo, "_rv": str(rv["id"])}
        dia = fecha.normalize()
        par = next((r for d in (dia, dia - _UN_DIA, dia + _UN_DIA) for r in por_dia.get(d, ())
                    if _val(r, "GF") == gf and _val(r, "GC") == gc), None)
        if par is not None:
            for c in ("Corners", "Tarjetas", "Amarillas", "Rojas"):
                for col in (c, c + "Rival"):
                    v = _val(par, col)
                    if v is not None:
                        f[col] = v
        filas.append(f)
    return filas


def _sin_stats(filas, local, con_sede=True, claves=None):
    """Partidos aún sin córners o tarjetas que podrían caer dentro de una racha: desde el último hasta el primero que seguro la corta, y
    solo si contándolos como cumplidos llegaría al mínimo (si no, da igual lo que pasó en ellos). Del más reciente al más antiguo.
    `claves`: solo esas rachas de _RACHAS_STATS («c10», «t5»); None, las dos."""
    sede = "Local" if local else "Visita"
    grupos = [(filas, _RACHA_MIN)] + ([([r for r in filas if r.get("Condicion") == sede], _RACHA_SEDE_MIN)] if con_sede else [])
    out = []
    for grupo, minimo in grupos:
        for k, _t, cumple, _f in _RACHAS_STATS:
            if claves is not None and k not in claves:
                continue
            n, dudosos = 0, []
            for r in reversed(grupo):
                v = cumple(r)
                if v is False or (v is None and (r.get("_visto") or "_e" not in r)):
                    break
                n += 1
                if v is None:
                    dudosos.append(r)
            if n >= minimo:
                out += [r for r in dudosos if all(r is not x for x in out)]
    return sorted(out, key=lambda r: r["Date"], reverse=True)


def completar_stats(filas, local, stats_de, lote=_LOTE_STATS, con_sede=True, claves=None):
    """Pone los córners y tarjetas de ESPN (`stats_de(evento)` → {id del equipo: Corners, Amarillas, Rojas…}, o fr.ESPERA si aún no
    llega) en los partidos de `filas` que pueden caer dentro de una racha, de a `lote`. Si ESPN no tiene el dato de uno, queda marcado y
    la racha se corta ahí: no se sabe si la cumplió. True si alguno todavía no llega."""
    for _ in range(25):
        faltan = _sin_stats(filas, local, con_sede, claves)[:lote]
        if not faltan:
            return False
        with ThreadPoolExecutor(len(faltan)) as ex:
            datos = list(ex.map(lambda r: stats_de(r["_e"]), faltan))
        espera = False
        for r, s in zip(faltan, datos):
            if s is fr.ESPERA:
                espera = True
                continue
            r["_visto"] = True
            a, b = (s or {}).get(r["_yo"]) or {}, (s or {}).get(r["_rv"]) or {}
            for c in ("Corners", "Amarillas", "Rojas"):
                x, y = fm._num(a.get(c)), fm._num(b.get(c))
                if x is not None and y is not None:
                    r[c], r[c + "Rival"] = x, y
        if espera:
            return True
    return False


def rachas_oficiales(eq, inicio, h, local):
    """Rachas de un equipo ([(seguidos, texto, sede o "")], como _rachas_equipo) con todos sus partidos oficiales antes de `inicio`. Los
    córners y tarjetas que la liga no trae se piden a ESPN, solo de los partidos que pueden caer dentro de una racha. None si ESPN no
    entregó sus partidos: entonces se usan los de liga."""
    try:
        ev = fr.oficiales(eq.get("espn_id"), inicio)
        if ev is None:
            return None
        filas = filas_racha(ev, eq["espn_id"], h)
        completar_stats(filas, local, fr._stats_partido, lote=8)
        return _rachas_equipo(filas, filas, local)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("análisis: no se pudieron contar las rachas de %s con ESPN", eq.get("nombre"))
        return None


def _html_rachas(p, pr):
    """«Rachas de cada equipo»: qué viene logrando seguido cada uno, para leer junto a la simulación. Con los partidos oficiales de ESPN
    (pr["rachas"]) si llegaron los de los dos equipos; si no (o es un análisis guardado antes), con los de liga."""
    ids, logos = _ids(pr, p), _logos(p)
    cols, hay = [], False
    ofi = pr.get("rachas") or {}
    todas = all(ofi.get(x) is not None for x in ("l", "v"))
    for ab, lado, local, h, hs in ((pr["rl"], "l", True, pr.get("h_l"), pr.get("hs_l")), (pr["rv"], "v", False, pr.get("h_v"), pr.get("hs_v"))):
        rachas = ofi[lado] if todas else _rachas_equipo(h, hs or h, local)
        hay = hay or bool(rachas)
        if rachas:
            chips = "".join(f'<span class="rc-c"><b>{n} seguidos</b>{_e(txt)}' + (f" <i>({_e(sede)})</i>" if sede else "") + "</span>" for n, txt, sede in rachas[:6])
            cuerpo = f'<div class="rc-l">{chips}</div>'
        else:
            cuerpo = f'<div class="rc-n">Sin rachas de {_RACHA_MIN} partidos o más{"" if h else " (no hay partidos recientes cargados)"}.</div>'
        cols.append(f'<div><div class="fc-eq">{nh._img_escudo(ab, ids, logos, "s")}<span>{_e(ab)}</span></div>{cuerpo}</div>')
    de_donde = ("Cuentan todos sus partidos oficiales de esta temporada y la anterior: liga, copas y torneos internacionales (sin amistosos). "
                "Las de córners y tarjetas, con el dato de cada partido: si falta el de alguno, la racha se corta ahí." if todas else
                f"Salen de sus últimos {_HIST_N} partidos de liga; las de córners y tarjetas, de los que traen ese dato.")
    return _seccion("🔥 Rachas de cada equipo", f'<div class="pf-2 fc">{"".join(cols)}</div>',
                    f"Partidos seguidos, contando desde el último, en que el equipo cumplió eso. {de_donde} "
                    "Una racha no asegura el próximo partido: es una pista junto a la simulación.")


def _rachas_o_nada(p, pr):
    """Las rachas son un extra: si algo falla al armarlas, el análisis sale completo, sin esa sección."""
    try:
        return _html_rachas(p, pr)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("análisis: no se pudieron armar las rachas de los equipos")
        return ""


def _html_simulacion(p, pr):
    m = pr["m"]
    top = sorted(((i, j, m[i][j]) for i in range(len(m)) for j in range(len(m))), key=lambda x: -x[2])[:6]
    marc = "".join(f'<div><b>{i}-{j}</b>{q:.0%}</div>' for i, j, q in top)
    lineas = [f"<tr><td>Más de {x:g} goles</td><td>{_p_mas(m, x):.0%}</td><td>{1 - _p_mas(m, x):.0%}</td></tr>" for x in (0.5, 1.5, 2.5, 3.5, 4.5)]
    cuerpo = (f'<div class="cx-h">{_e(pr["rl"])} – {_e(pr["rv"])}</div><div class="fx-marc">{marc}</div>'
              + _tabla(["Línea", "Más", "Menos"], lineas))
    return _seccion("🎲 Marcadores más probables", cuerpo)


# ---------------------------------------------------------------------------
# El árbitro del partido
# ---------------------------------------------------------------------------
_ARB_LINEAS = (2.5, 3.5, 4.5, 5.5, 6.5)


def _arb_perfil(a):
    v = football_arbitro.veredicto(a)
    if v and a.get("otra_liga"):      # lo que dirige más no es la competición de hoy: se compara con la suya
        v = (v[0] + " para su liga" if v[0] != "En la media" else "En la media de su liga", v[1])
    nacio = pd.to_datetime(a.get("nacio") or None, errors="coerce")
    edad = "" if pd.isna(nacio) else f"{int((pd.Timestamp.now() - nacio).days / 365.25)} años"
    band = a.get("bandera") or ""
    img = f'<img src="{_e(band)}" alt="">' if band.startswith("https://") and not any(c in band for c in "\"'()<> \\") else ""
    cab = (f'<div class="ar-q">{img}<div><strong>{_e(a["nombre"])}</strong><small>{edad}</small></div></div>'
           f'{"<div class=ar-v>" + nh._pill(v[0], v[1]) + "</div>" if v else ""}')
    medias = ""
    for k, titulo in (("amarillas", "Amarillas por partido"), ("faltas", "Faltas por partido")):
        suyo, media = a.get(k) or (None, None)
        if suyo is None or not media:
            continue
        tope, d = max(suyo, media) * 1.15, suyo / media - 1
        dif = "casi igual" if abs(d) < 0.03 else f'{abs(d):.0%} {"más" if d > 0 else "menos"}'
        medias += (f'<div class="ar-m"><div class="cf-f"><span>{titulo}</span><span>{dif}</span></div>'
                   + "".join(f'<div class="cf-vs {c}"><span>{q}</span><div><i style="width:{x / tope * 100:.0f}%"></i></div><b>{x:.1f}</b></div>'
                             for c, q, x in (("m", "Suyas", suyo), ("c", "Media", media))) + "</div>")
    datos = []
    if a.get("pj"):
        n = a["pj"]
        datos = [(a["rojas"], f"expulsiones en {_plural(n, 'partido')}"), (a["penales"], f"penales en {_plural(n, 'partido')}")]
        am, fa_ = (a.get("amarillas") or (None,))[0], (a.get("faltas") or (None,))[0]
        if am and fa_:
            datos.append((f"{fa_ / am:.1f}", "faltas por cada amarilla"))
    cajas = f'<div class="ar-d">{"".join(f"<div><b>{x}</b><small>{y}</small></div>" for x, y in datos)}</div>' if datos else ""
    nota = ""
    if a.get("pj"):
        nota = f'Sus {_plural(a["pj"], "partido")} de {_e(a["liga"])} de esta temporada y la anterior, frente a la media de esa competición.'
        if a["pj"] < 10:
            nota += " Son pocos: tómalo con cuidado."
    return _tarjeta("Cómo pita", cab + medias + cajas, "", nota)


def _arb_tarjetas(p, pr, a):
    ult = a["partidos"]
    n, tope = len(ult), max(max(x["tarjetas"] for x in ult), 1)
    barras = "".join(f'<span class="{"r" if x["ro"] else ""}" title="{_e(x["local"])} {x["gl"]}–{x["gv"]} {_e(x["visita"])}: {x["am"]} amarillas, {x["ro"]} rojas">'
                     f'{x["tarjetas"]}<i style="height:{max(4, round(78 * x["tarjetas"] / tope))}%"></i></span>' for x in reversed(ult))
    pick = linea_conteo(pr, "tarjetas")
    pick = pick if pick and pick.get("es_pick") else None
    filas, pie = "", ""
    for x in sorted({*_ARB_LINEAS, *([pick["v"]] if pick else [])}):
        k = sum(y["tarjetas"] > x for y in ult)
        hoy = pick and pick["v"] == x
        filas += (f'<div class="ar-l{" hoy" if hoy else ""}"><span>Más de {x:g}</span><div><i style="width:{k / n * 100:.0f}%"></i></div>'
                  f'<b>{k / n:.0%} <small>({k} de {n})</small></b></div>')
        if hoy:
            c = k if pick["mas"] else n - k
            pie = (f'<b>El pick de tarjetas de hoy es {"más" if pick["mas"] else "menos"} de {x:g}</b>: se habría cumplido en {c} de sus últimos '
                   f'{_plural(n, "partido")} ({c / n:.0%}). ')
    return _tarjeta("Tarjetas en sus partidos", f'<div class="ar-b">{barras}</div><div>{filas}</div>', f'{sum(x["tarjetas"] for x in ult) / n:.1f} de media',
                    pie + "Amarillas y rojas de los dos equipos; cada barra es un partido (el último, a la derecha; con rojo, si hubo expulsión).")


def _arb_partidos(p, pr, a):
    def fila(x):
        f = x["fecha"].tz_convert(ZONA)
        extra = [_fecha_corta(f), x["liga"]] + ([f'{x["faltas"]:g} faltas'] if x.get("faltas") is not None else []) + ([_plural(x["penales"], "penal", "penales")] if x["penales"] else [])
        return (f'<div class="ar-p"><span>{_e(x["local"])} {x["gl"]}–{x["gv"]} {_e(x["visita"])}</span><span>🟨 {x["am"]}{(" 🟥 " + str(x["ro"])) if x["ro"] else ""}</span>'
                f'<small>{_e(" · ".join(extra))}</small></div>')
    ult, eqs = a["partidos"], [str(i) for i in a.get("equipos") or () if i]
    con = [x for x in ult if any(str(i) in eqs for i in x["ids"])]
    nombres = " ni a ".join(_e(p[k].get("nombre") or ab) for k, ab in (("local", pr["rl"]), ("visita", pr["rv"])))
    html = '<div><div class="ar-t">Con estos equipos</div>'
    html += "".join(map(fila, con[:4])) if con else f'<div class="cf-s" style="margin-top:4px">No dirigió a {nombres} en sus últimos {len(ult)} partidos.</div>'
    otros = [x for x in ult if x not in con][:5]
    html += f'</div><div><div class="ar-t">Últimos que dirigió</div>{"".join(map(fila, otros))}</div>' if otros else "</div>"
    g, e = sum(x["gl"] > x["gv"] for x in ult), sum(x["gl"] == x["gv"] for x in ult)
    v = len(ult) - g - e
    return _tarjeta("Partidos que dirigió", html, "", f'En sus últimos {len(ult)}: ganó el local en <b>{g}</b>, empate en <b>{e}</b> y ganó la visita en <b>{v}</b>.')


def _html_arbitro(p, pr):
    a = pr.get("juez")
    if not a:
        return _seccion("🟨 Árbitro del partido", '<div class="pf-s"><em>Todavía no se sabe quién dirige este partido: suele anunciarse entre uno y tres '
                        'días antes. En algunas ligas no se publica.</em></div>')
    cuerpo = _arb_perfil(a)
    if a.get("partidos"):
        cuerpo += _arb_tarjetas(p, pr, a) + _arb_partidos(p, pr, a)
    return nh._plegable("🟨 Árbitro del partido", f'<div class="cx-grid cfg">{cuerpo}</div>')


def _arbitro_o_nada(p, pr):
    """Como las rachas: si algo falla al armarlo, el análisis sale igual, sin esa tabla. Mientras se calcula (en camino), no se muestra."""
    if pr.get("en_camino"):
        return ""
    try:
        return _html_arbitro(p, pr)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("análisis: no se pudo armar la tabla del árbitro")
        return ""


# ---------------------------------------------------------------------------
# Lo más seguro contra este rival (pedido del usuario, 13 dic 2026)
# ---------------------------------------------------------------------------
# De todos los picks del análisis (los recuadros: pagan de 1.37 a 1.55 con al menos un 60 %) y de los de jugadores, el que tiene más a su
# favor contra el rival de hoy. El % del modelo ya junta la fuerza de los dos, la sede, las bajas, el árbitro, el derbi, el guion y las
# cuotas de las casas; aquí se le suma lo que dicen los partidos de esa misma línea: cuántas veces la cumplió el equipo, cuántas se la
# permitió el rival y el cara a cara (en jugadores: sus últimos partidos de titular y los que jugó contra este rival). El modelo vale
# _PESO_MODELO partidos: medido con partidos pasados, el historial solo no acierta más que el modelo, así que el modelo manda y el
# historial desempata y baja a los que tienen algo en contra.
_PESO_MODELO = 20          # jugadores: partidos que «vale» el % del modelo frente a sus últimos partidos y lo que hizo ante el rival
_PESO_H2H = 0.5            # cada cruce directo pesa la mitad: son pocos y de otras temporadas
_RE_DE = re.compile(r"(\d+) de (\d+)")
# Línea del partido: cuánto acierta cada mercado por encima (+) o por debajo (−) de lo que dice el modelo. Medido el 13 dic 2026 con
# 75.645 picks de 8.748 partidos de 19 ligas (2025-26 y 2026-27), cada uno con lo que se sabía antes, ya con los remates de un equipo
# (football_modelo._REMATES_EQ) y el resultado (_CAL_1X2) calibrados: antes de eso los remates de un equipo prometían 3,7 puntos de más y
# el resultado 2,7 de menos. Elegir por el % así corregido acertó el 67,9–69,6 % (aprendido en una temporada y probado en la otra), frente
# al 68,0–68,6 % del % sin corregir y el 66,9 % de un pick cualquiera. Juntarlo con lo que cumplió cada equipo (equipo, rival y cara a
# cara, como en los jugadores) acertó menos que el modelo solo con cualquier peso: en la línea del partido se muestra, pero no cambia el %.
# En jugadores (526 partidos de 4 ligas) juntar el modelo con sus partidos acertó lo mismo que el modelo solo (74 % y 73 %): se queda.
_SESGO_MERCADO = {"tarjetas": 0.005, "corners": -0.004, "tp": 0.010, "tiros": -0.006, "total": 0.002, "equipo05": 0.008,
                  "tarjetas_eq": 0.007, "ambos": -0.011, "resultado": -0.002, "1t": 0.002, "tp_eq": -0.002, "tiros_eq": 0.007}


def _txt_linea(a):
    return f'{"Más" if a["mas"] else "Menos"} de {a["v"]:g}'


def _evidencias(filas):
    """[(de dónde, aciertos, partidos)] de las filas «k de n» del historial de un pick: el equipo, su rival y el cara a cara."""
    out = []
    for f in filas or []:
        m = _RE_DE.fullmatch(str(f[1]).strip()) if len(f) > 1 else None
        if m and int(m[2]) > 0:
            out.append((str(f[0]), int(m[1]), int(m[2])))
    return out


def _confianza(p, evid, peso=_PESO_MODELO):
    """El % del modelo con el historial sumado: el modelo vale `peso` partidos y cada partido del historial, uno (un cruce directo, medio)."""
    k = n = 0.0
    for de, si, total in evid:
        w = _PESO_H2H if de == "Cara a cara" else 1.0
        k, n = k + w * si, n + w * total
    return (peso * p + k) / (peso + n)


def _candidato(mercado, linea, a, ver, clave=""):
    """Un pick de los recuadros para «Lo más seguro contra este rival». `clave` es su mercado en _SESGO_MERCADO: «conf» es el % del modelo
    corregido con lo que acierta ese mercado. El historial («evid») solo se muestra."""
    s = _SESGO_MERCADO.get(clave, 0.0)
    return {"mercado": mercado, "linea": linea, "p": a["p"], "cuota": a.get("cuota"), "evid": _evidencias(a.get("filas")), "ver": ver,
            "clave": clave, "sesgo": s, "conf": min(max(a["p"] + s, 0.0), 0.99)}


def _cuota_jugador(c):
    """La cuota de la casa si la publica; si no, la estimada (como en el recuadro de jugadores)."""
    return c.get("cuota") or 1 / (max(c["conf"], 0.05) * _COMISION_J)


def _jugadores_seguros(pr):
    """(los que pagan entre _CUOTA_MIN y _CUOTA_MAX, todos) de los picks del recuadro de jugadores, con su confianza contra este rival:
    {c, lado, evid, conf, p}. Los que son duda, solo si no hay otros."""
    out = []
    for c, lado in elegir_jugadores(pr):
        evid = []
        try:
            k, n = (int(x) for x in str(c.get("hit") or "0/0").split("/"))
        except ValueError:
            k = n = 0
        if n:
            evid.append(("Sus últimos partidos", k, n))
        if c.get("rival") and c["rival"][1]:
            evid.append((f'Ante {pr["rv" if lado == "l" else "rl"]}', int(c["rival"][0]), int(c["rival"][1])))
        out.append({"c": c, "lado": lado, "evid": evid, "conf": _confianza(c["conf"], evid), "p": c["conf"]})
    out = [x for x in out if not x["c"].get("riesgo")] or out
    return [x for x in out if _CUOTA_MIN <= round(_cuota_jugador(x["c"]), 2) <= _CUOTA_MAX], out


def _el_mejor(cands, clave, vistas, llave):
    """El de más confianza. El ya mostrado (vistas[llave]) sigue arriba mientras se vea con el mismo % que el mejor: así no salta de una
    línea a otra con cada recarga, y debajo («Le siguen») nunca aparece uno con más %."""
    if not cands:
        return None
    mejor = max(cands, key=lambda c: (round(c["conf"], 4), c["p"]))
    if vistas is not None:
        fijo = next((c for c in cands if clave(c) == vistas.get(llave)), None)
        if fijo is not None and round(fijo["conf"] * 100) >= round(mejor["conf"] * 100):
            mejor = fijo
        vistas[llave] = clave(mejor)
    return mejor


def _tono_dato(tasa):
    return "si" if tasa >= 0.6 else "medio" if tasa >= 0.5 else "no"


def _datos_html(datos):
    """Los factores de un pick: ✓ a favor, ≈ a medias, ✗ en contra."""
    return "".join(f'<span class="{cls}">{_e(txt)} <b>{_e(val)}</b></span>' for txt, val, cls in datos)


def _resumen_datos(datos):
    a_favor = sum(cls == "si" for *_, cls in datos)
    contra = [txt for txt, _, cls in datos if cls == "no"]
    if a_favor == len(datos):
        return f"Todo a favor: {a_favor} de {len(datos)}"
    return f"{a_favor} de {len(datos)} a favor" + (f' · en contra: {", ".join(contra)}' if contra else "")


def _caja_segura(rot, titulo, sub, conf, datos, pie, ver, siguen, cara="", etq="confianza"):
    boton = (f'<a class="fx-seg-ver" href="{_e(ver)}" target="_blank" rel="noopener" title="Revisar esta línea" '
             f'aria-label="Ver {_e(titulo)}">Ver</a>' if ver else "")
    return (f'<div class="fx-seg-c"><small>{_e(rot)}</small>'
            f'<div class="fx-seg-l">{cara}<strong>{_e(titulo)}<i>{_e(sub)}</i></strong>'
            f'<span class="fx-seg-pc"><b>{conf:.0%}</b><i>{_e(etq)}</i></span></div>'
            f'<div class="fx-seg-f">{_datos_html(datos)}</div>'
            f'<div class="fx-seg-pie"><span>{_e(pie)}</span>{boton}</div>'
            + (f'<div class="fx-seg-alt">Le siguen: {_e(siguen)}</div>' if siguen else "") + "</div>")


# Un recuadro: título (<small>), línea (<b>) y su botón «Ver», sin pasar de un recuadro al siguiente
_RE_RECUADRO_SEG = re.compile(r'<div class="pr-t [^"]*"><small>((?:(?!</small>).)*)</small><b>((?:(?!</b>).)*)</b>(<a class="pr-ver" href="[^"]*")?', re.S)


def _recuadro_de_la_segura(pr, tiles):
    """Anota en pr["segura"]["linea"] el título y la línea del recuadro de donde salió (el de su mismo botón «Ver»): con ellos
    football_proximos.resolver_segura marca después si se dio, igual que en ese recuadro. Sin botón, resolver_segura lo busca en la
    tabla guardada por su tipo y su línea."""
    s = (pr.get("segura") or {}).get("linea")
    if not s or not s.get("ver"):
        return
    href = f'<a class="pr-ver" href="{_e(s["ver"])}"'
    for m in _RE_RECUADRO_SEG.finditer(tiles):
        if m[3] == href:
            s["rot"], s["val"] = m[1], m[2]
            return


def _html_segura(p, pr, cands):
    """«⭐ Lo más seguro contra este rival»: de todos los picks del partido, el más probable según el modelo corregido por mercado
    (_SESGO_MERCADO), y de los de jugadores, el de más confianza (_confianza: el modelo con sus partidos). Con cada factor a la vista y los
    que le siguen. Va arriba de los recuadros."""
    vistas = pr.get("vistas")
    a = _el_mejor(cands, lambda c: [c["mercado"], c["linea"]], vistas, "_segura")
    seg = pr["segura"] = {"linea": None, "jugador": None}      # lo que se guarda en el Historial (football_registro._instantanea)
    if a:
        seg["linea"] = {"mercado": a["mercado"], "linea": a["linea"], "clave": a.get("clave"), "conf": round(a["conf"], 4),
                        "p": round(a["p"], 4), "cuota": a.get("cuota"), "ver": a.get("ver")}
        datos = [("Modelo", f'{a["p"]:.0%}', "si" if _llega(a["p"]) else "medio")]
        s = a.get("sesgo") or 0.0
        if abs(s) >= 0.005:
            datos.append(("Este tipo de línea", f'acierta {abs(s) * 100:.1f} pts {"más" if s > 0 else "menos"}'.replace(".", ","),
                          "si" if s > 0 else "no"))
        datos += [(de, f"{si} de {n}", _tono_dato(si / n)) for de, si, n in a["evid"]]
        pie = _resumen_datos(datos) + (f' · cuota estimada {a["cuota"]:.2f}' if a.get("cuota") else "")
        siguen = " · ".join(f'{c["mercado"]}: {c["linea"]} ({c["conf"]:.0%})'
                            for c in sorted((c for c in cands if c is not a), key=lambda c: -c["conf"])[:3])
        eq = _caja_segura("Línea del partido", a["linea"], a["mercado"], a["conf"], datos, pie, a["ver"], siguen, etq="probabilidad")
    else:
        eq = (f'<div class="fx-seg-c"><small>Línea del partido</small><span class="fx-seg-v">Hoy ninguna línea del partido paga entre '
              f'{_CUOTA_MIN:.2f} y {_CUOTA_MAX:.2f} con al menos un {_P_MIN_PICK:.0%}.</span></div>')
    js, todos_j = _jugadores_seguros(pr)
    j = _el_mejor(js, lambda x: [str(x["c"]["k"]), x["c"]["stat"], x["c"]["linea"]], vistas, "_segura_j")
    if j:
        c, lado = j["c"], j["lado"]
        ab, rival = pr["r" + lado], pr["rv" if lado == "l" else "rl"]
        seg["jugador"] = {"nombre": c["nombre"], "k": str(c["k"]), "stat": c["stat"], "texto": c.get("texto"), "linea": c["linea"],
                          "minimo": _minimo(c), "lado": lado, "conf": round(j["conf"], 4), "p": round(j["p"], 4),
                          "cuota": round(_cuota_jugador(c), 2), "casa": bool(c.get("cuota"))}
        datos = [("Modelo y casa" if c.get("cuota") else "Modelo", f'{c["conf"]:.0%}', "si" if c["conf"] >= _P_MIN_PICK else "medio")]
        datos += [(de, f"{si} de {n}", _tono_dato(si / n)) for de, si, n in j["evid"]]
        if c.get("racha", 0) >= 3:
            datos.append(("Racha", f'{c["racha"]} seguidos', "si"))
        f_r = float(c.get("fr") or 1.0)
        if abs(f_r - 1) >= 0.03:
            datos.append((f"{rival} permite", f'{f_r - 1:+.0%} de {c["texto"]}', "si" if f_r > 1 else "no"))
        if pr.get("once"):
            datos.append(("Alineación", "titular confirmado", "si"))
        cuota = c.get("cuota")
        pie = _resumen_datos(datos) + (f" · cuota {cuota:.2f} en {CASA}" if cuota else
                                        f' · cuota ~{1 / (max(c["conf"], 0.05) * _COMISION_J):.2f} (estimada)')
        siguen = " · ".join(f'{x["c"]["nombre"]}: {_minimo(x["c"])} ({x["conf"]:.0%})'
                            for x in sorted((x for x in js if x is not j), key=lambda x: -x["conf"])[:2])
        cara = f'<span class="fx-seg-cara">{nh._cara_mj(c["nombre"], _foto(pr, c["k"]))}</span>'
        jug = _caja_segura("Jugador", f'{c["nombre"]} · {_minimo(c)}', f"{ab} · contra {rival}", j["conf"], datos, pie,
                           _url_jugador(c, _ids(pr, p)[ab]), siguen, cara)
    elif todos_j:      # hay picks de jugadores, pero ninguno paga lo que se pide: el más probable, solo como referencia
        x = max(todos_j, key=lambda x: x["conf"])
        motivo = (f"Ningún pick de jugador paga entre {_CUOTA_MIN:.2f} y {_CUOTA_MAX:.2f}. Fuera de ese rango, el más probable: "
                  f'{x["c"]["nombre"]} · {_minimo(x["c"])} ({x["conf"]:.0%}, cuota ~{_cuota_jugador(x["c"]):.2f}).')
        jug = f'<div class="fx-seg-c"><small>Jugador</small><span class="fx-seg-v">{_e(motivo)}</span></div>'
    else:
        motivo = ("Cargando los jugadores…" if pr.get("en_camino") else
                  "Activa «Datos de jugadores» (o ESPN no entregó alineaciones de estos equipos)." if not pr.get("con_picks") else
                  "Ningún titular habitual viene en racha con una línea.")
        jug = f'<div class="fx-seg-c"><small>Jugador</small><span class="fx-seg-v">{_e(motivo)}</span></div>'
    return (f'<div class="fx-seg"><div class="fx-seg-h"><b>⭐ Lo más seguro contra este rival</b><span>De todas las líneas del análisis, la '
            f'más probable: el modelo (fuerza de los dos, sede, bajas, árbitro y cuotas) corregido con lo que acierta cada tipo de línea. '
            f'Debajo, lo que cumple cada equipo, lo que permite el rival y el cara a cara.</span></div><div class="fx-seg-g">{eq}{jug}</div>'
            f'<span class="fx-seg-n">Medido en 8.748 partidos pasados de 19 ligas: elegir así acertó entre el 68 y el 70 %, frente al 67 % de '
            f'un pick cualquiera. Lo que cumplió cada equipo se muestra, pero no cambia el %: sumarlo empeoraba la elección. En jugadores sí cuenta: '
            f'la confianza junta el modelo con sus partidos (el modelo pesa como {_PESO_MODELO}). No es una garantía.</span></div>')


def pronostico_html(p, pr):
    """Todo lo que se ve al abrir la tarjeta de un partido. Con pr["en_camino"], solo lo que no depende de los jugadores."""
    rl, rv = pr["rl"], pr["rv"]
    pl, px, pv = pr["p_l"], pr["p_x"], pr["p_v"]
    pr["vistas"] = VISTAS.setdefault(p["id"], {})
    gana = favorito_1x2(pr)
    pr["marcador_sim"] = gl, gv = marcador_simulado(pr)
    if gana is None:
        centro = f"Empate · {px:.0%}"
    else:
        centro = f'Gana {rl if gana == "l" else rv} · {max(pl, pv):.0%}'
    m = abs(pr["margen"])
    fuerza = "Muy parejo" if m < 0.3 else "Ligera ventaja" if m < 0.7 else "Ventaja clara" if m < 1.2 else "Amplia ventaja"
    cands = []
    tiles = _recuadros(p, pr, cands)
    seguro = _html_segura(p, pr, cands)
    _recuadro_de_la_segura(pr, tiles)
    secciones = _contexto(p, pr) + _arbitro_o_nada(p, pr) + _rachas_o_nada(p, pr)
    if not pr.get("en_camino"):
        secciones += _html_foco(p, pr) + _html_bajas(p, pr) + _html_emparejamientos(p, pr) + _html_simulacion(p, pr)
    return (f'<div class="pr"><div class="pr-marc">'
            f'<div class="pr-eq{" gana" if gana == "l" else ""}"><span class="pr-sg"><b>{_e(rl)}</b></span><span class="pr-pts">{gl}</span></div>'
            f'<div class="pr-mid">Pronóstico · marcador simulado<strong>{_e(centro)}</strong>{fuerza}</div>'
            f'<div class="pr-eq der{" gana" if gana == "v" else ""}"><span class="pr-pts">{gv}</span><span class="pr-sg"><b>{_e(rv)}</b></span></div></div>'
            f'<div class="pr-bar"><i style="width:{pl * 100:.1f}%"></i><i class="x" style="width:{px * 100:.1f}%"></i><i class="v" style="flex:1"></i></div>'
            f'<div class="fx-leg"><span>{_e(rl)} {pl:.0%}</span><span>Empate {px:.0%}</span><span>{_e(rv)} {pv:.0%}</span></div>'
            f'{seguro}{_bloque_c2(p, pr)}<div class="pr-tiles">{tiles}</div><div class="cx cxp">{secciones}</div></div>')
