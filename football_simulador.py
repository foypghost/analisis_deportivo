"""Fútbol · botón «🎲 Simular partido» del análisis de un próximo partido.

Juega UN partido completo, minuto a minuto, con los números que ya calcula el sistema (goles esperados, remates, remates a puerta,
córners, faltas y tarjetas de cada equipo), y lo compara con cada pick del análisis: ✓ si se cumplió, ✗ si no. Además repite el partido
miles de veces para decir con qué frecuencia se cumple cada pick y contrastarlo con la probabilidad que anuncia el modelo.

Qué entra en la simulación (todo sale de datos del propio análisis; lo que no hay no se inventa, se avisa):
  · Goles que nacen de remates: remate → a puerta → gol o parada. Los goles, los remates y las paradas son coherentes entre sí.
  · El reloj: ritmo creciente dentro de cada tiempo (más goles y tarjetas en el 2.º), tiempo añadido que depende de lo que pasó
    (goles, tarjetas, penales, expulsiones).
  · Guion del partido: el que va perdiendo ataca más (sobre todo al final), el que va ganando se repliega y contragolpea mejor.
  · Expulsiones: con uno menos se ataca menos y se concede más; la doble amarilla es expulsión (y suma 3 tarjetas, como en las casas).
  · Penales (con su amarilla), goles anulados por fuera de juego o VAR, fueras de juego, córners que nacen de remates bloqueados o atajados.
  · Derbi y partido parejo o desigual: ya vienen en las faltas y tarjetas esperadas del modelo.
  · Jugadores: goleadores, asistentes, amonestados y remates por jugador, según el once probable y lo que hace cada uno (si hay datos).

Antes de jugar se «calibra»: se ajusta la intensidad de cada evento para que, repitiendo el partido, el promedio coincida con lo que
espera el modelo. Así la simulación no contradice al análisis; solo añade lo que un promedio no enseña: cómo puede ser UN partido.

Uso (football_proximos._fila_partido):
    sim = football_simulador.simular(p, pr, semilla)      # dict con «fin» (para marcar los recuadros) y lo necesario para la caja
    football_simulador.caja(sim, al_repetir)             # abre el box score en una ventana y deja el marcador en la página
"""
import json
import math
import zlib
from html import escape as _e

import numpy as np

import football_modelo as fm

VERSION = 1
_N_CALIBRAR, _N_MONTECARLO = 1600, 3000

_PRIMER_T = {"goles": 0.45, "tiros": 0.465, "corners": 0.47, "faltas": 0.50, "tarjetas": 0.40}   # parte de cada total que cae antes del descanso
_P_VAR = 0.07           # de los goles marcados, los que se anulan (fuera de juego, falta previa, VAR)
_PENAL = 0.105          # penales por equipo y partido (promedio de las grandes ligas)
_PENAL_GOL = 0.78
_ROJA_DIRECTA = 0.02    # expulsiones directas por equipo y partido (las de doble amarilla salen aparte)
_PESO_TARJETA = (0.02, 0.10, 0.12, 0.12, 0.10, 0.15, 0.15, 0.12, 0.10, 0.08, 0.06)   # quién recibe la tarjeta: portero, defensas, medios, delanteros
_TIPICO = {"tarjetas": 4.4, "corners": 9.8, "tiros": 25.0, "tp": 8.8, "faltas": 24.8}


# ---------------------------------------------------------------------------
# Motor: simula `n` partidos a la vez (arrays de numpy). Con n = 1 además anota cada suceso con su minuto.
# ---------------------------------------------------------------------------
def _entradas_tipicas(ent):
    """Completa con valores típicos lo que el análisis no trae (y lo anota en `sin_datos`)."""
    ll, lv = ent["ll"], ent["lv"]
    base = {"tiros": [12.5 * (x / 1.35) ** 0.45 for x in (ll, lv)], "tp": [4.4 * (x / 1.35) ** 0.55 for x in (ll, lv)],
            "corners": [4.9 * (x / 1.35) ** 0.35 for x in (ll, lv)], "faltas": [12.4, 12.4], "tarjetas": [2.2, 2.2]}
    for c, v in base.items():
        if not ent.get(c):
            ent[c] = v
            ent.setdefault("sin_datos", []).append(c)
    return ent


def _correr(ent, k, n, rng, ev=None):
    """Juega `n` partidos. `k`: factores de calibración. `ev`: lista donde anotar los sucesos (solo con n = 1)."""
    lam = np.array([ent["ll"], ent["lv"]], float)
    pen = np.array([_PENAL, _PENAL], float) * (0.75 + 0.5 * lam / lam.sum())      # el que más ataca fuerza más penales
    pen = pen * (1.10 if ent.get("derbi") else 1.0)
    es_ab = np.maximum(np.array(ent["tiros"], float) - pen, 1.0)
    etp = np.maximum(np.array(ent["tp"], float), 0.5)
    ec, ef, etj = (np.array(ent[c], float) for c in ("corners", "faltas", "tarjetas"))
    eo = np.array(ent.get("fuera", (1.9, 1.9)), float)
    lam_ab = np.maximum(lam - pen * _PENAL_GOL, 0.1)
    q = np.clip(etp / np.maximum(np.array(ent["tiros"], float), 1.0), 0.2, 0.55)
    g = np.clip(lam_ab / np.maximum(es_ab * q, 0.5) / (1 - _P_VAR), 0.04, 0.6)
    c_tiro = np.clip(0.62 * ec / np.maximum(es_ab - lam_ab, 1.0), 0.0, 0.5)
    p_am = np.clip(0.92 * etj / np.maximum(ef, 1.0), 0.02, 0.6)
    r_dir = np.array([_ROJA_DIRECTA, _ROJA_DIRECTA]) * (1.3 if ent.get("derbi") else 1.0)

    def peso(metrica, mitad, minuto):
        s, kk = _PRIMER_T[metrica], min(minuto, 45)
        return s * (1 + 0.30 * (kk / 45 - 0.5)) / 45 if mitad == 1 else (1 - s) * (1 + 0.55 * (kk / 45 - 0.5)) / 45

    z = lambda dt=np.int32: np.zeros((n, 2), dt)      # noqa: E731
    S = {c: z() for c in ("gol", "g1", "tiros", "sot", "bloq", "par", "cor", "fal", "yel", "red", "off", "pen", "peng", "anul")}
    S["pres"] = z(float)
    yj = np.zeros((n, 2, 11), np.int8)
    filas = np.arange(n)
    base = [np.array(w, float) for w in (ent.get("peso_tarjeta") or (_PESO_TARJETA, _PESO_TARJETA))]
    uno = np.ones(n, bool)

    def quien(i):
        """Quién recibe la tarjeta: según su perfil; el que ya tiene una amarilla se cuida (pesa una quinta parte) y el expulsado no juega."""
        w = base[i][None, :] * np.where(yj[:, i, :] == 0, 1.0, np.where(yj[:, i, :] == 1, 0.2, 0.0))
        w[w.sum(1) == 0] = 1.0
        c = np.cumsum(w, 1)
        return np.minimum(((rng.random(n) * c[:, -1])[:, None] > c).sum(1), 10)

    def etiqueta(mitad, kk):
        if mitad == 1:
            return (45, f"45+{kk - 45}'") if kk > 45 else (kk, f"{kk}'")
        return (90, f"90+{kk - 45}'") if kk > 45 else (45 + kk, f"{45 + kk}'")

    def amarillas(i, cnt, et):
        for r in range(int(cnt.max()) if cnt.size else 0):
            m = cnt > r
            idx = quien(i)
            previa = yj[filas, i, idx]
            m &= previa < 2                      # el expulsado ya no está en la cancha
            seg, pri = m & (previa == 1), m & (previa == 0)
            S["yel"][m, i] += 1
            yj[filas[pri], i, idx[pri]] = 1
            yj[filas[seg], i, idx[seg]] = 2      # segunda amarilla: expulsado
            S["red"][seg, i] += 1
            if ev is not None:
                if pri[0]:
                    ev.append((et, "am", i, int(idx[0])))
                if seg[0]:
                    ev.append((et, "doble", i, int(idx[0])))

    def rojas(i, cnt, et):
        for r in range(int(cnt.max()) if cnt.size else 0):
            m = cnt > r
            idx = quien(i)
            m &= yj[filas, i, idx] < 2
            yj[filas[m], i, idx[m]] = 2
            S["red"][m, i] += 1
            if ev is not None and m[0]:
                ev.append((et, "roja", i, int(idx[0])))

    def paso(mitad, kk, act):
        m_abs = kk if mitad == 1 else 45 + kk
        tarde = 0.3 + 0.7 * np.clip((min(m_abs, 90) - 30) / 55, 0, 1)
        et = etiqueta(mitad, kk)
        diff = S["gol"][:, 0] - S["gol"][:, 1]
        nuevo = []
        for i in (0, 1):
            j = 1 - i
            d = diff if i == 0 else -diff
            est = np.where(d < 0, 1 + 0.20 * np.minimum(-d, 2) * tarde, np.where(d > 0, 1 - 0.08 * np.minimum(d, 2) * tarde, 1 + 0.04 * (m_abs > 75)))
            atq = est * 0.72 ** S["red"][:, i] * 1.18 ** S["red"][:, j]
            # --- remates de juego: a puerta, gol (o anulado) o atajado; los otros, bloqueados o fuera
            lam_s = es_ab[i] * k["s"][i] * peso("tiros", mitad, kk) * atq * act
            ns = rng.poisson(lam_s)
            sot = rng.binomial(ns, np.clip(q[i] * k["q"][i], 0.05, 0.8))
            conv = np.clip(g[i] * k["g"][i] * (1 + 0.08 * ((d > 0) & (m_abs > 60))), 0.01, 0.9)
            gb = rng.binomial(sot, conv)
            an = rng.binomial(gb, _P_VAR)
            gol = gb - an
            bloq = rng.binomial(ns - sot, 0.38)
            cor = (rng.binomial(ns - gb, np.clip(c_tiro[i] * k["c"][i], 0, 0.6))
                   + rng.poisson(0.38 * ec[i] * k["c"][i] * peso("corners", mitad, kk) * atq ** 0.8 * act))
            # --- penales
            npen = rng.poisson(pen[i] * peso("goles", mitad, kk) * atq ** 0.7 * act)
            pg = rng.binomial(npen, _PENAL_GOL)
            ps = rng.binomial(npen - pg, 0.65)
            nuevo.append((i, j, ns, sot, gb, an, gol, bloq, cor, npen, pg, ps, atq, lam_s, d))
        for i, j, ns, sot, gb, an, gol, bloq, cor, npen, pg, ps, atq, lam_s, d in nuevo:
            S["tiros"][:, i] += ns + npen
            S["sot"][:, i] += sot + pg + ps
            S["bloq"][:, i] += bloq
            S["par"][:, i] += (sot - gb) + ps
            S["gol"][:, i] += gol + pg
            if mitad == 1:
                S["g1"][:, i] += gol + pg
            S["anul"][:, i] += an
            S["cor"][:, i] += cor
            S["pen"][:, i] += npen
            S["peng"][:, i] += pg
            S["pres"][:, i] += lam_s
            S["fal"][:, j] += npen
            lam_f = ef[i] * k["f"][i] * peso("faltas", mitad, kk) * (1 + 0.10 * (d < 0) + 0.06 * S["red"][:, i]) * act
            nf = rng.poisson(lam_f)
            S["fal"][:, i] += nf
            pc = np.clip(p_am[i] * k["y"][i] * peso("tarjetas", mitad, kk) / peso("faltas", mitad, kk), 0, 0.9)
            amarillas(i, rng.binomial(nf, pc), et)
            amarillas(j, rng.binomial(npen, 0.45), et)       # el que comete un penal suele ver la amarilla
            rojas(j, rng.binomial(npen, 0.04) + rng.poisson(r_dir[j] * peso("tarjetas", mitad, kk) * act), et)
            S["off"][:, i] += rng.poisson(eo[i] * k["o"][i] * peso("tiros", mitad, kk) * atq * act) + an
            if ev is not None:
                for _ in range(int(gol[0])):
                    ev.append((et, "gol", i, S["gol"][0].tolist()))
                for _ in range(int(an[0])):
                    ev.append((et, "anulado", i, None))
                for tipo, cuantos in (("penal_gol", pg[0]), ("penal_para", ps[0]), ("penal_fuera", npen[0] - pg[0] - ps[0])):
                    ev.extend([(et, tipo, i, None)] * int(cuantos))

    tarj_1t = np.zeros(n)
    for mitad in (1, 2):
        for kk in range(1, 46):
            paso(mitad, kk, uno)
        tj = (S["yel"] + S["red"]).sum(1)
        if mitad == 1:       # lo que va a señalar el cuarto árbitro: depende de lo que pasó en el tiempo
            añ = np.clip(1 + np.round(0.5 * S["g1"].sum(1) + 0.15 * tj + 0.6 * S["pen"].sum(1)) + rng.poisson(1.0, n), 1, 7).astype(int)
            S["add1"] = añ
        else:
            g2 = S["gol"].sum(1) - S["g1"].sum(1)
            añ = np.clip(2 + np.round(0.45 * g2 + 0.12 * (tj - tarj_1t) + 0.35 * S["red"].sum(1) + 0.4 * S["pen"].sum(1)) + rng.poisson(1.5, n), 2, 13).astype(int)
            S["add2"] = añ
        for kk in range(46, 46 + int(añ.max())):
            paso(mitad, kk, (kk - 45) <= añ)
        if mitad == 1:
            tarj_1t = (S["yel"] + S["red"]).sum(1)
        if ev is not None:
            ev.append(("", "fin_tiempo", mitad, S["gol"][0].tolist()))
    return S


def _calibrar(ent, rng):
    """Factores por equipo para que, repitiendo el partido, los promedios coincidan con lo que espera el modelo."""
    k = {c: np.ones(2) for c in ("s", "q", "g", "c", "f", "y", "o")}
    meta = {"s": ("tiros", ent["tiros"]), "q": ("sot", ent["tp"]), "g": ("gol", (ent["ll"], ent["lv"])), "c": ("cor", ent["corners"]),
            "f": ("fal", ent["faltas"]), "o": ("off", ent.get("fuera", (1.9, 1.9)))}
    for _ in range(4):
        S = _correr(ent, k, _N_CALIBRAR, rng)
        for c, (col, objetivo) in meta.items():
            real = np.maximum(S[col].mean(0), 1e-3)
            k[c] = k[c] * np.clip(np.array(objetivo, float) / real, 0.6, 1.7) ** 0.9
        real = np.maximum((S["yel"] + S["red"]).mean(0), 1e-3)
        k["y"] = k["y"] * np.clip(np.array(ent["tarjetas"], float) / real, 0.6, 1.7) ** 0.9
    return k


def _montecarlo_crudo(clave):
    ent = json.loads(clave)
    rng = np.random.default_rng(zlib.crc32(clave.encode()))
    k = _calibrar(ent, rng)
    return k, _correr(ent, k, _N_MONTECARLO, rng)


try:    # en la app, el resultado se recuerda 15 minutos (la calibración y las 3.000 repeticiones tardan un par de segundos)
    import streamlit as st
    _montecarlo = st.cache_data(ttl=900, show_spinner=False, max_entries=30)(_montecarlo_crudo)
except Exception:  # noqa: BLE001
    _montecarlo = _montecarlo_crudo


def _un_partido(clave, k, semilla):
    ent = json.loads(clave)
    rng = np.random.default_rng(semilla)
    ev = []
    S = _correr(ent, k, 1, rng, ev)
    return S, ev


# ---------------------------------------------------------------------------
# Entradas: lo que el análisis ya calculó
# ---------------------------------------------------------------------------
def entradas(pr):
    """Los números del análisis (goles esperados, remates, córners, faltas y tarjetas de cada equipo) en un dict con solo números."""
    import football_analisis as fa
    ent = {"ll": round(float(pr["ll"]), 3), "lv": round(float(pr["lv"]), 3), "derbi": bool(pr.get("derbi")), "sin_datos": []}
    cols = {"tarjetas": "Tarjetas", "corners": "Corners", "tiros": "Tiros", "tp": "TP", "faltas": "Faltas"}
    for clave, col in cols.items():
        total, s = None, 0.5
        try:
            if "esperados" in pr:       # partido guardado: solo se conoce el total
                total = pr["esperados"].get(clave)
            else:
                d = fa._datos_conteo(pr, clave)
                total = d[3] if d else None
                if d:
                    try:       # qué parte del total es de cada equipo (lo que hace él y lo que concede el otro)
                        s = fm.reparto(*d[0], col, d[1][col])
                    except Exception:  # noqa: BLE001
                        s = 0.5
        except Exception:  # noqa: BLE001
            total = None
        if total:
            s = min(max(s, 0.2), 0.8)       # un equipo no hace el 90 % de los remates de un partido
            ent[clave] = [round(total * s, 3), round(total * (1 - s), 3)]
    filas = [_filas(pr, "l")[:11], _filas(pr, "v")[:11]]
    if all(len(f) == 11 and all(x.get("once") for x in f) for f in filas):       # quién recibe las tarjetas: según cada jugador del once
        ent["peso_tarjeta"] = [[round(max(float(x.get("tarjeta") or 0), 0.01), 3) for x in f] for f in filas]
    return _entradas_tipicas(ent)


# ---------------------------------------------------------------------------
# Picks del análisis y cómo se comprueba cada uno
# ---------------------------------------------------------------------------
def _total(S, col):
    return S[col].sum(1)


def _tarj(S):
    return S["yel"] + S["red"]


def lista_picks(p, pr):
    """Los picks que muestra el análisis (los mismos recuadros), cada uno con la función que dice si la simulación lo cumple.
    Cada elemento: {id, icono, titulo, linea, p, hit(S) -> (cumple, devuelto), val(S) -> valor, unidad}."""
    import football_analisis as fa
    pr = dict(pr)
    pr["vistas"] = fa.VISTAS.setdefault(p["id"], {})
    rl, rv = pr["rl"], pr["rv"]
    out = []

    def mas_menos(a):
        return f'{"Más" if a["mas"] else "Menos"} {a["v"]:g}'

    def total(col, a):
        v, mas = a["v"], a["mas"]
        return lambda S: ((_total(S, col) > v) == mas, np.zeros(len(S[col]), bool))

    def add(id_, icono, titulo, linea, prob, hit, val, unidad, cuota=None):
        out.append({"id": id_, "icono": icono, "titulo": titulo, "linea": linea, "p": prob, "hit": hit, "val": val, "unidad": unidad, "cuota": cuota})

    def seguro(fn, *a):
        try:
            return fn(*a)
        except Exception:  # noqa: BLE001
            return None

    nombres = {"tarjetas": ("🟨", "Tarjetas del partido", "tarjetas"), "corners": ("🚩", "Córners del partido", "córners"), "tp": ("🎯", "Remates a puerta del partido", "a puerta"),
               "tiros": ("👟", "Remates del partido", "remates")}

    def conteo(clave, c2=False):
        a = seguro(fa.linea_conteo, pr, clave, c2)
        if not a or not a.get("es_pick"):
            return
        ic, tit, un = nombres[clave]
        if clave == "tarjetas":
            h, val = (lambda S, a=a: ((_tarj(S).sum(1) > a["v"]) == a["mas"], np.zeros(len(S["yel"]), bool))), (lambda S: _tarj(S).sum(1))
        else:
            col = {"corners": "cor", "tp": "sot", "tiros": "tiros"}[clave]
            h, val = total(col, a), (lambda S, col=col: _total(S, col))
        add(f"{clave}{'_c2' if c2 else ''}", ic, tit + (" · cuota ~2" if c2 else ""), mas_menos(a), a["p"], h, val, un, a.get("cuota"))
    conteo("tarjetas")
    conteo("corners")
    a, motivo = seguro(fa.pick_total, pr) or (None, "x")
    if a and not motivo:
        add("total", "⚽", "Goles del partido", mas_menos(a), a["p"], total("gol", a), lambda S: _total(S, "gol"), "goles", a.get("cuota"))
    a = seguro(fa.pick_equipo_05, pr)
    if a:
        i = 0 if a["eq"] == rl else 1
        add("eq05", "⚽", f'Goles de {a["eq"]}', "Más 0.5", a["p"], lambda S, i=i: (S["gol"][:, i] > 0, np.zeros(len(S["gol"]), bool)),
            lambda S, i=i: S["gol"][:, i], "goles", a.get("cuota"))
    a = seguro(fa.linea_tarjetas_equipo, pr)
    if a:
        i = 0 if a["eq"] == rl else 1
        add("tarj_eq", "🟨", f'Tarjetas de {a["eq"]}', mas_menos(a), a["p"], lambda S, i=i, a=a: ((_tarj(S)[:, i] > a["v"]) == a["mas"], np.zeros(len(S["yel"]), bool)),
            lambda S, i=i: _tarj(S)[:, i], "tarjetas", a.get("cuota"))
    a = seguro(fa.linea_tp_equipo, pr)
    if a:
        i = 0 if a["eq"] == rl else 1
        add("tp_eq", "🎯", f'Remates a puerta de {a["eq"]}', mas_menos(a), a["p"], lambda S, i=i, a=a: ((S["sot"][:, i] > a["v"]) == a["mas"], np.zeros(len(S["sot"]), bool)),
            lambda S, i=i: S["sot"][:, i], "a puerta", a.get("cuota"))
    a = seguro(fa.linea_tiros_equipo, pr)
    if a:
        i = 0 if a["eq"] == rl else 1
        add("tiros_eq", "👟", f'Remates de {a["eq"]}', mas_menos(a), a["p"], lambda S, i=i, a=a: ((S["tiros"][:, i] > a["v"]) == a["mas"], np.zeros(len(S["tiros"]), bool)),
            lambda S, i=i: S["tiros"][:, i], "remates", a.get("cuota"))
    a = seguro(fa.pick_ambos, pr)
    if a and a.get("es_pick"):
        si = a["si"]
        add("ambos", "🥅", "Ambos anotan", "Sí" if si else "No", a["p"],
            lambda S, si=si: (((S["gol"][:, 0] > 0) & (S["gol"][:, 1] > 0)) == si, np.zeros(len(S["gol"]), bool)), None, "", a.get("cuota"))
    a = seguro(fa.pick_resultado, pr)
    if a:
        k = a["k"]
        etq = {"1X": f"{rl} o empate", "X2": f"{rv} o empate", "12": "Sin empate (12)", "L": f"{rl} gana (empate no válido)", "V": f"{rv} gana (empate no válido)"}[k]

        def hit(S, k=k):
            gl, gv = S["gol"][:, 0], S["gol"][:, 1]
            ok = {"1X": gl >= gv, "X2": gv >= gl, "12": gl != gv, "L": gl > gv, "V": gv > gl}[k]
            return ok, (gl == gv) if k in ("L", "V") else np.zeros(len(gl), bool)
        add("resultado", "🏆", "Resultado", etq, a["p"], hit, None, "", a.get("cuota"))
    a = seguro(fa.pick_primer_tiempo, pr)
    if a:
        add("1t", "⏱️", "Goles del 1.er tiempo (ambos)", mas_menos(a), a["p"], total("g1", a), lambda S: _total(S, "g1"), "goles", a.get("cuota"))
    for clave in ("tp", "tiros"):
        conteo(clave)
    for clave in fa._C2_MERCADOS:
        conteo(clave, True)
    return out


# ---------------------------------------------------------------------------
# Jugadores (solo del partido simulado): quién marca, asiste, ve tarjeta y remata
# ---------------------------------------------------------------------------
def _filas(pr, lado):
    return list(((pr.get("prof") or {}).get(lado) or {}).get("sim") or [])


def _pesos(filas, campo, minimo=0.0):
    w = np.array([max(float(f.get(campo) or 0) * (1 if f.get("p_juega", 1) > 0.15 else 0), minimo) for f in filas], float)
    return w / w.sum() if w.sum() > 0 else None


def jugadores(S, ev, pr, rng):
    """{lado: {...}}: por jugador, lo que hizo en el partido simulado. None si el análisis no trae jugadores de los dos equipos."""
    filas = [_filas(pr, "l"), _filas(pr, "v")]
    if not all(len(f) >= 11 for f in filas):
        return None
    once = [f[:11] if all(x.get("once") for x in f[:11]) else None for f in filas]
    cuenta = [{str(x["jid"]): {"nombre": x["nombre"], "tiros": 0, "tp": 0, "goles": 0, "asist": 0, "paradas": 0, "amarilla": 0, "roja": 0} for x in f} for f in filas]
    notas = []        # (etiqueta de minuto, tipo, equipo, texto) para la línea de tiempo
    goles_ev = [e for e in ev if e[1] in ("gol", "penal_gol")]
    expulsado = {}    # (equipo, jugador) -> en qué momento se fue
    for pos, (_, tipo, i, idx) in enumerate(ev):
        if tipo in ("doble", "roja") and once[i]:
            expulsado.setdefault((i, str(once[i][idx]["jid"])), pos)

    def pesos_en(i, campo, pos, minuto):
        """Quién puede marcar o asistir en ese momento: no el expulsado, y los suplentes solo desde el minuto 60."""
        w = _pesos(filas[i], campo)
        if w is None:
            return None
        en_cancha = np.array([expulsado.get((i, str(x["jid"])), 10 ** 6) > pos and (x.get("once") or minuto >= 60 or not once[i]) for x in filas[i]], float)
        w = w * en_cancha
        return w / w.sum() if w.sum() > 0 else None

    for pos, (et, tipo, i, extra) in enumerate(ev):
        if tipo not in ("gol", "penal_gol"):
            continue
        w = pesos_en(i, "gol", pos, et[0])
        quien = filas[i][int(rng.choice(len(filas[i]), p=w))] if w is not None else None
        asist = None
        if tipo == "gol" and quien is not None and rng.random() < 0.72:
            wa = pesos_en(i, "asist", pos, et[0])
            if wa is not None:
                wa = wa.copy()
                wa[[str(x["jid"]) for x in filas[i]].index(str(quien["jid"]))] = 0
                if wa.sum() > 0:
                    asist = filas[i][int(rng.choice(len(filas[i]), p=wa / wa.sum()))]
        if quien is not None:
            c = cuenta[i][str(quien["jid"])]
            c["goles"] += 1
            c["tiros"] += 1
            c["tp"] += 1
        if asist is not None:
            cuenta[i][str(asist["jid"])]["asist"] += 1
        notas.append((et, tipo, i, quien["nombre"] if quien else None, asist["nombre"] if asist else None, extra))
    # remates: los goles ya cuentan; el resto se reparte según lo que hace cada uno
    for i in (0, 1):
        gol_ab = sum(1 for e in goles_ev if e[2] == i)
        sot_resto = max(int(S["sot"][0, i]) - gol_ab, 0)
        tir_resto = max(int(S["tiros"][0, i]) - gol_ab, 0)
        wt, wp = _pesos(filas[i], "tiros", 1e-3), _pesos(filas[i], "tp", 1e-3)
        if wt is None or wp is None:
            continue
        for _ in range(sot_resto):
            x = filas[i][int(rng.choice(len(filas[i]), p=wp))]
            cuenta[i][str(x["jid"])]["tp"] += 1
            cuenta[i][str(x["jid"])]["tiros"] += 1
        for _ in range(max(tir_resto - sot_resto, 0)):
            x = filas[i][int(rng.choice(len(filas[i]), p=wt))]
            cuenta[i][str(x["jid"])]["tiros"] += 1
        porteros = [x for x in filas[1 - i][:11] if x.get("grupo") == "Portero"]
        if porteros:
            cuenta[1 - i][str(porteros[0]["jid"])]["paradas"] += int(S["par"][0, i])
    for et, tipo, i, idx in (e for e in ev if e[1] in ("am", "doble", "roja")):
        x = (once[i] or [None] * 11)[idx] if once[i] else None
        nombre = x["nombre"] if x else None
        if x is not None:
            c = cuenta[i][str(x["jid"])]
            if tipo in ("am", "doble"):
                c["amarilla"] += 1
            if tipo in ("doble", "roja"):
                c["roja"] += 1
        notas.append((et, tipo, i, nombre, None, None))
    return {"cuenta": cuenta, "notas": notas, "filas": filas}


def picks_jugadores(pr, cuenta):
    """Los picks de jugadores del análisis (los mismos del recuadro «Mejores picks de jugadores») que sí se pueden comprobar con lo simulado."""
    import football_analisis as fa
    todos = []
    for lado, i in (("l", 0), ("v", 1)):
        vistos = set()
        for c in sorted(pr.get("picks_" + lado) or [], key=lambda c: (-c["conf"], -c["linea"])):
            if c["k"] not in vistos and c["conf"] >= fa._MJ_MIN:
                vistos.add(c["k"])
                todos.append((c, i))
    todos.sort(key=lambda x: (-round(x[0]["conf"], 2), -x[0].get("racha", 0)))
    out = []
    for c, i in todos[:fa._MJ_MAX]:
        col = {"tiros": "tiros", "tp": "tp", "paradas": "paradas"}.get(c["stat"])
        x = cuenta[i].get(str(c["k"]))
        if col is None or x is None:
            continue
        out.append({"nombre": c["nombre"], "texto": fa._minimo(c), "p": c["conf"], "real": x[col], "ok": x[col] > c["linea"], "eq": i})
    return out


# ---------------------------------------------------------------------------
# Resultado completo
# ---------------------------------------------------------------------------
def _fin(S, ev):
    """El «fin» del partido en el mismo formato que usa la app para marcar los recuadros (✓ / ✗)."""
    t = (S["yel"] + S["red"])[0]
    mins = []
    for et, tipo, i, extra in (e for e in ev if e[1] in ("gol", "penal_gol")):
        mins.append(int(et[0]))       # el 45'+2' cuenta como minuto 45: es del primer tiempo
    return {"p90": [int(S["gol"][0, 0]), int(S["gol"][0, 1])], "tarjetas": int(t.sum()), "corners": int(S["cor"][0].sum()), "corners_eq": (int(S["cor"][0, 0]), int(S["cor"][0, 1])),
            "tp": int(S["sot"][0].sum()), "tiros": int(S["tiros"][0].sum()), "faltas": int(S["fal"][0].sum()),
            "tarjetas_eq": (int(t[0]), int(t[1])), "tp_eq": (int(S["sot"][0, 0]), int(S["sot"][0, 1])), "tiros_eq": (int(S["tiros"][0, 0]), int(S["tiros"][0, 1])),
            "min": sorted(mins)}


def simular(p, pr, semilla):
    """Juega un partido (la `semilla` decide cuál) y lo compara con los picks. Devuelve todo lo que necesita la caja y el marcado de recuadros."""
    ent = entradas(pr)
    clave = json.dumps({**ent, "v": VERSION}, sort_keys=True)
    ent_j = json.loads(clave)
    k, MC = _montecarlo(clave)
    S, ev = _un_partido(clave, k, semilla)
    picks = lista_picks(p, pr)
    for pk in picks:
        h, push = pk["hit"](MC)
        pk["mc"] = float(h.sum() / max(len(h) - push.sum(), 1))
        h1, push1 = pk["hit"](S)
        pk["ok"] = None if push1[0] else bool(h1[0])
        pk["real"] = pk["val"](S)[0] if pk["val"] else None
        pk["marcador"] = f'{int(S["gol"][0, 0])}–{int(S["gol"][0, 1])}'
    rng = np.random.default_rng(semilla + 1)
    try:
        jug = jugadores(S, ev, pr, rng)
        pj = picks_jugadores(pr, jug["cuenta"]) if jug else []
    except Exception:  # noqa: BLE001
        jug, pj = None, []
    fin = _fin(S, ev)
    fin["jug"] = [{"nombre": x["nombre"], "texto": x["texto"], "ok": bool(x["ok"]), "real": float(x["real"]), "conf": float(x["p"])} for x in pj]
    gl, gv = MC["gol"][:, 0], MC["gol"][:, 1]
    resumen = {"ganal": float((gl > gv).mean()), "empate": float((gl == gv).mean()), "ganav": float((gl < gv).mean()),
               "goles": float((gl + gv).mean()), "ambos": float(((gl > 0) & (gv > 0)).mean()), "mas25": float(((gl + gv) > 2.5).mean()),
               "marcadores": sorted(((f"{a}-{b}", float(((gl == a) & (gv == b)).mean())) for a in range(6) for b in range(6)), key=lambda x: -x[1])[:5]}
    return {"S": S, "ev": ev, "fin": fin, "picks": picks, "jug": jug, "pj": pj, "resumen": resumen, "ent": ent_j, "n_mc": _N_MONTECARLO,
            "semilla": semilla, "p": p, "pr": pr}


# ---------------------------------------------------------------------------
# La caja
# ---------------------------------------------------------------------------
_CSS = """<style>
.sm{font-family:'Inter',system-ui,sans-serif;margin:6px 0 14px;border-radius:18px;overflow:hidden;background:#fff;border:1px solid #d9e4dd;box-shadow:0 22px 40px -32px rgba(6,38,27,.7)}
.sm *{box-sizing:border-box}
.sm-h{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:12px 18px;background:#0d3a2b;color:#fff}
.sm-h b{font-size:.95rem;font-weight:700;letter-spacing:.01em}.sm-h small{font-size:.74rem;color:#a3c4b4;text-align:right}
.sm-m{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:16px;padding:16px 18px 10px;text-align:center}
.sm-m .e{font-weight:700;font-size:1rem;color:#14241c}.sm-m .e.l{text-align:right}.sm-m .e.v{text-align:left}
.sm-m .n{font-size:2.6rem;font-weight:800;line-height:1;color:#14241c;letter-spacing:.02em}.sm-m .n i{font-style:normal;color:#9db1a6;padding:0 .25em}
.sm-ht{text-align:center;font-size:.78rem;color:#5c6c63;padding:0 18px 12px}
.sm-guion{margin:0 18px 14px;padding:10px 14px;border-radius:12px;background:#eef6f1;color:#27443a;font-size:.86rem;line-height:1.45}
.sm-c{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:0;border-top:1px solid #e8eeea}
@media(max-width:820px){.sm-c{grid-template-columns:1fr}}
.sm-c>div{padding:14px 18px 16px;min-width:0}.sm-c>div+div{border-left:1px solid #e8eeea}
@media(max-width:820px){.sm-c>div+div{border-left:0;border-top:1px solid #e8eeea}}
.sm h4{margin:0 0 10px;font-size:.72rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#5c6c63}
.sm-r{display:grid;grid-template-columns:48px minmax(0,1fr) 48px;align-items:center;gap:10px;margin:0;padding:6px 0;border-bottom:1px solid #f0f4f1;font-size:.84rem;font-variant-numeric:tabular-nums}
.sm-r:last-child{border-bottom:0}
.sm-r b{font-size:.95rem;font-weight:700;color:#14241c;text-align:center}.sm-r b.g{color:#12684a}
.sm-r .m{min-width:0}.sm-r .m span{display:block;text-align:center;font-size:.76rem;color:#5c6c63;margin-bottom:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sm-bar{display:flex;gap:3px;height:6px}.sm-bar i{display:block;height:100%;border-radius:3px;background:#12684a}.sm-bar i.v{background:#b9c8bf}
.sm-bar>div{flex:1;display:flex;background:#eef2ef;border-radius:3px;overflow:hidden}.sm-bar>div:first-child{justify-content:flex-end}
.sm-t{list-style:none;margin:0;padding:0}.sm-t li{display:grid;grid-template-columns:54px 24px minmax(0,1fr);gap:6px;align-items:baseline;padding:5px 0;border-bottom:1px dashed #e3ebe6;font-size:.84rem;color:#27443a}
.sm-t li time{font-weight:700;color:#5c6c63;font-variant-numeric:tabular-nums}.sm-t li.f{display:block;text-align:center;color:#5c6c63;font-size:.76rem;font-weight:600;border-bottom:0;padding:7px 0}
.sm-t li small{color:#6b7b72}.sm-t em{font-style:normal;font-weight:700;color:#12684a}
.sm-pk{padding:14px 18px 6px;border-top:1px solid #e8eeea}
.sm-res{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 12px}
.sm-chip{display:inline-block;padding:5px 12px;border-radius:999px;background:#12684a;color:#fff;font-size:.82rem;font-weight:700}.sm-chip.n{background:#eef6f1;color:#27443a;font-weight:600}
.sm-g{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(300px,100%),1fr));gap:8px 14px;margin-bottom:10px}
.sm-p{display:grid;grid-template-columns:26px minmax(0,1fr);gap:10px;align-items:start;padding:9px 12px;border-radius:12px;background:#f6f8f7;border:1px solid #e3ebe6}
.sm-p .k{width:24px;height:24px;border-radius:50%;display:grid;place-items:center;font-weight:800;font-size:.85rem;color:#fff;background:#8aa096}
.sm-p.ok{background:#eaf7ef;border-color:#bfe3cc}.sm-p.ok .k{background:#16a34a}.sm-p.no{background:#fdeeee;border-color:#f1c4c4}.sm-p.no .k{background:#dc2626}
.sm-p b{display:block;font-size:.86rem;color:#14241c;line-height:1.3}.sm-p b span{font-weight:600;color:#12684a}.sm-p.no b span{color:#b91c1c}
.sm-p small{display:block;margin-top:2px;font-size:.76rem;line-height:1.4;color:#5c6c63;font-variant-numeric:tabular-nums}
.sm-p b,.sm-p small{overflow-wrap:anywhere}
.sm-pie{padding:10px 18px 14px;border-top:1px solid #e8eeea;font-size:.76rem;line-height:1.5;color:#6b7b72}
.sm-mc{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:.8rem;color:#27443a;margin-top:4px}.sm-mc span b{color:#14241c}
@media(max-width:640px){.sm-m .n{font-size:2.1rem}.sm-h{flex-direction:column;align-items:flex-start}.sm-h small{text-align:left}}
.bx{font-family:'Inter',system-ui,sans-serif;color:#14241c;font-variant-numeric:tabular-nums}
.bx *{box-sizing:border-box}
.bx-top{border-radius:16px;overflow:hidden;background:#0d3a2b;color:#fff}
.bx-m{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);align-items:center;gap:14px;padding:18px 20px 12px}
.bx-e{display:flex;align-items:center;gap:12px;min-width:0;font-size:1.05rem;font-weight:700;line-height:1.2}.bx-e.v{flex-direction:row-reverse;text-align:right}
.bx-e img{flex:none;width:44px;height:44px;object-fit:contain}
.bx-n{font-size:2.7rem;font-weight:800;line-height:1;text-align:center;white-space:nowrap}.bx-n i{font-style:normal;color:#7fa593;padding:0 .2em}
.bx-n small{display:block;margin-top:6px;font-size:.72rem;font-weight:600;color:#a3c4b4}
.bx-g{display:grid;grid-template-columns:1fr 1fr;gap:20px;padding:0 20px 14px;font-size:.8rem;line-height:1.5;color:#d4e6dd}.bx-g div:last-child{text-align:right}
.bx h4{display:flex;align-items:center;gap:8px;margin:18px 0 6px;padding:0;font-size:.95rem;font-weight:700;letter-spacing:0;color:#14241c}.bx h4 img{width:22px;height:22px;margin-right:8px;object-fit:contain;vertical-align:-5px}.bx:last-child{padding-bottom:16px}
.bx-w{overflow-x:auto;border:1px solid #d9e4dd;border-radius:12px;background:#fff}
.bx table{width:100%;margin:0 !important;border-collapse:collapse;border:0 !important;font-size:.84rem;color:#14241c}
.bx :is(th,td){padding:7px 10px !important;border:0 !important;border-bottom:1px solid #eaf0ec !important;text-align:center;white-space:nowrap}
.bx tr:last-child>td{border-bottom:0 !important}
.bx thead th{background:#eef4f0;font-size:.72rem;font-weight:700;color:#4d5f55 !important}
.bx :is(th,td).i{text-align:left}.bx td.i b{font-weight:600}.bx td.i small{margin-left:7px;font-size:.72rem;color:#6b7b72}
.bx :is(th,td).i{position:sticky;left:0;background:#fff}.bx thead th.i{background:#eef4f0}.bx tr.t td.i{background:#f5f8f6}
.bx td.c{color:#a9b8b0}.bx td.f{font-weight:800}.bx td.g{font-weight:800;color:#12684a}
.bx tr.t td{background:#f5f8f6;font-weight:800}.bx tr.s td{background:#eef4f0;text-align:left;font-size:.72rem;font-weight:700;color:#4d5f55}
.bx .am,.bx .ro{display:inline-block;width:9px;height:13px;margin:0 1px;border-radius:2px;background:#f5c518;vertical-align:-1px}.bx .ro{background:#dc2626}
.bx-nota{margin:10px 2px 0;font-size:.78rem;line-height:1.45;color:#5c6c63}
.bx>.sm-t{padding:4px 16px;border:1px solid #d9e4dd;border-radius:12px;background:#fff}
.bx>:is(.sm-pk,.sm-pie){margin:0;padding:6px 0 10px;border:0}.bx>.sm-pk h4{display:none}
.bx-c{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:6px 14px;margin:8px 0;padding:12px 18px;border-radius:14px;background:#0d3a2b;color:#fff;font:600 .9rem/1.3 'Inter',system-ui,sans-serif}
.bx-c b{font-size:1.25rem;font-weight:800;white-space:nowrap}.bx-c small{font-size:.8rem;color:#a3c4b4}
div[role="dialog"]:has(.bx){background:#f7faf8 !important}div[role="dialog"]:has(.bx) :is([role="tab"],[role="tab"] p,h2,[data-testid="stDialogHeader"] *){color:#14241c}
@media(max-width:640px){.bx-m{gap:8px;padding:14px 12px 10px}.bx-e{flex-direction:column !important;text-align:center !important;gap:6px;font-size:.85rem}.bx-n{font-size:2.1rem}.bx-g{padding:0 12px 12px;gap:12px;font-size:.74rem}.bx :is(th,td){padding:7px 7px !important}}
</style>"""


def _n(x):
    return f"{x:g}" if isinstance(x, float) else str(int(x))


def _texto_picks(pk):
    if pk["real"] is None:
        return f'Terminó {pk["marcador"]}. ' if pk.get("marcador") else ""
    return f'En el partido simulado: {_n(float(pk["real"]))} {_e(pk["unidad"])}. '


def _guion(sim):
    p, S, ev = sim["p"], sim["S"], sim["ev"]
    pr = sim["pr"]
    rl, rv = pr["rl"], pr["rv"]
    gl, gv = int(S["gol"][0, 0]), int(S["gol"][0, 1])
    frases = []
    goles = [e for e in ev if e[1] in ("gol", "penal_gol")]
    if goles:
        et, tipo, i, extra = goles[0]
        frases.append(f'{rl if i == 0 else rv} abrió el marcador al {et[1]}' + (" de penal" if tipo == "penal_gol" else ""))
        marc = [0, 0]
        ganaba_alguna_vez = [False, False]
        for _, _, i, _ in goles:
            marc[i] += 1
            ganaba_alguna_vez[0] |= marc[0] > marc[1]
            ganaba_alguna_vez[1] |= marc[1] > marc[0]
        if gl < gv and ganaba_alguna_vez[0]:
            frases.append(f"{rl} llegó a ir ganando y lo perdió")
        elif gv < gl and ganaba_alguna_vez[1]:
            frases.append(f"{rv} llegó a ir ganando y lo perdió")
        elif gl == gv and (ganaba_alguna_vez[0] or ganaba_alguna_vez[1]) and gl > 0:
            frases.append("el empate llegó tras ir por detrás")
    else:
        frases.append("no hubo goles")
    rojas = [e for e in ev if e[1] in ("roja", "doble")]
    if rojas:
        frases.append("expulsión de " + " y ".join(f'{(rl, rv)[e[2]]} al {e[0][1]}' for e in rojas))
    pres = S["pres"][0]
    if pres.sum() > 0:
        pos = 100 * pres[0] / pres.sum()
        if abs(pos - 50) >= 8:
            frases.append(f'{rl if pos > 50 else rv} llevó el peso del partido')
    texto = "; ".join(frases)
    return texto[:1].upper() + texto[1:] + "."


def _linea_tiempo(sim):
    ev, pr, jug = sim["ev"], sim["pr"], sim["jug"]
    rl, rv = pr["rl"], pr["rv"]
    ab = (rl, rv)
    nom = {}
    if jug:      # los nombres de jugadores, por minuto y tipo
        for et, tipo, i, quien, asist, extra in jug["notas"]:
            nom.setdefault((et, tipo, i), []).append((quien, asist))
    filas = []
    marc = [0, 0]
    visto = {}
    for et, tipo, i, extra in ev:
        if tipo == "aviso_añadido":
            continue
        if tipo == "fin_tiempo":
            filas.append(f'<li class="f">{"Descanso" if i == 1 else "Final"} · {extra[0]}–{extra[1]}</li>')
            continue
        quien = None
        if tipo in nom_tipos(nom):
            lista = nom.get((et, tipo, i)) or []
            n = visto.get((et, tipo, i), 0)
            visto[(et, tipo, i)] = n + 1
            quien = lista[n] if n < len(lista) else (None, None)
        nombre, asist = quien or (None, None)
        quien_txt = f' · <em>{_e(nombre)}</em>' if nombre else ""
        if tipo in ("gol", "penal_gol"):
            marc[i] += 1
            asist_txt = f' <small>(asist. {_e(asist)})</small>' if asist else ""
            filas.append(f'<li><time>{_e(et[1])}</time><span>⚽</span><span>Gol de <b>{_e(ab[i])}</b>{quien_txt}{" de penal" if tipo == "penal_gol" else ""}{asist_txt} · {marc[0]}–{marc[1]}</span></li>')
        elif tipo == "anulado":
            filas.append(f'<li><time>{_e(et[1])}</time><span>🚫</span><span>Gol anulado a <b>{_e(ab[i])}</b> <small>(fuera de juego o VAR)</small></span></li>')
        elif tipo in ("penal_para", "penal_fuera"):
            filas.append(f'<li><time>{_e(et[1])}</time><span>❌</span><span>Penal {"atajado" if tipo == "penal_para" else "fallado"} por <b>{_e(ab[i])}</b></span></li>')
        elif tipo == "am":
            filas.append(f'<li><time>{_e(et[1])}</time><span>🟨</span><span>Amarilla para <b>{_e(ab[i])}</b>{quien_txt}</span></li>')
        elif tipo == "doble":
            filas.append(f'<li><time>{_e(et[1])}</time><span>🟥</span><span>Expulsado por doble amarilla en <b>{_e(ab[i])}</b>{quien_txt}</span></li>')
        elif tipo == "roja":
            filas.append(f'<li><time>{_e(et[1])}</time><span>🟥</span><span>Roja directa para <b>{_e(ab[i])}</b>{quien_txt}</span></li>')
    return "".join(filas)


def nom_tipos(nom):
    return {k[1] for k in nom}


def _stats(sim):
    S, pr = sim["S"], sim["pr"]
    g = lambda c: (int(S[c][0, 0]), int(S[c][0, 1]))      # noqa: E731
    tj = (int((S["yel"] + S["red"])[0, 0]), int((S["yel"] + S["red"])[0, 1]))
    pres = S["pres"][0]
    pos = (0, 0)
    if pres.sum() > 0:
        a = int(round(min(max(50 + 0.9 * (100 * pres[0] / pres.sum() - 50), 25), 75)))
        pos = (a, 100 - a)
    filas = [("Goles", g("gol")), ("Goles 1.er tiempo", g("g1")), ("Remates", g("tiros")), ("A puerta", g("sot")),
             ("Bloqueados", g("bloq")), ("Paradas del portero", (int(S["par"][0, 1]), int(S["par"][0, 0]))), ("Córners", g("cor")),
             ("Faltas", g("fal")), ("Amarillas", g("yel")), ("Rojas", g("red")), ("Tarjetas (amarillas + rojas)", tj),
             ("Fueras de juego", g("off")), ("Penales", g("pen")), ("Posesión estimada", pos)]
    out = ""
    for rot, (a, b) in filas:
        tot = (a + b) or 1
        pa, pb = (100 * a / tot, 100 * b / tot) if rot != "Posesión estimada" else (a, b)
        mejor, peor = a > b, b > a
        sufijo = "%" if rot == "Posesión estimada" else ""
        out += (f'<div class="sm-r"><b{" class=g" if mejor else ""}>{a}{sufijo}</b><div class="m"><span>{rot}</span>'
                f'<div class="sm-bar"><div><i style="width:{pa:.0f}%"></i></div><div><i class="v" style="width:{pb:.0f}%;margin:0"></i></div></div></div>'
                f'<b{" class=g" if peor else ""}>{b}{sufijo}</b></div>')
    return out


def _caja_picks(sim):
    picks, pj = sim["picks"], sim["pj"]
    todos = [(pk["ok"], pk) for pk in picks]
    jug_ok = [x["ok"] for x in pj]
    decididos = [ok for ok, _ in todos if ok is not None] + jug_ok
    cumplidos = sum(bool(o) for o in decididos)
    esperado = sum(pk["mc"] for pk in picks if pk["ok"] is not None) + sum(x["p"] for x in pj)
    if not decididos:
        return '<div class="sm-pk"><h4>¿Se cumplen los picks?</h4>Este partido no tiene picks que comprobar.</div>'
    chips = (f'<span class="sm-chip">{cumplidos} de {len(decididos)} picks cumplidos</span>'
             f'<span class="sm-chip n">Lo normal: {esperado:.1f} de {len(decididos)}</span>')
    celdas, n_mc = "", f'{sim["n_mc"]:,}'.replace(",", ".")
    for ok, pk in todos:
        clase = "ok" if ok else "no" if ok is not None else ""
        marca = "✓" if ok else "✗" if ok is not None else "↺"
        estado = "" if ok is not None else " · empate: se devuelve"
        celdas += (f'<div class="sm-p {clase}"><div class="k">{marca}</div><div><b>{pk["icono"]} {_e(pk["titulo"])} · <span>{_e(pk["linea"])}</span></b>'
                   f'<small>{_texto_picks(pk)}Modelo: {pk["p"]:.0%} · En {n_mc} partidos simulados se cumple el {pk["mc"]:.0%}{estado}</small></div></div>')
    for x in pj:
        celdas += (f'<div class="sm-p {"ok" if x["ok"] else "no"}"><div class="k">{"✓" if x["ok"] else "✗"}</div><div><b>👤 {_e(x["nombre"])} · <span>{_e(x["texto"])}</span></b>'
                   f'<small>En el partido simulado hizo {x["real"]:g} · Modelo: {x["p"]:.0%}</small></div></div>')
    return f'<div class="sm-pk"><h4>¿Se cumplen los picks?</h4><div class="sm-res">{chips}</div><div class="sm-g">{celdas}</div></div>'


def _caja_resumen(sim):
    r, pr = sim["resumen"], sim["pr"]
    n_mc = f'{sim["n_mc"]:,}'.replace(",", ".")
    top = " · ".join(f'<b>{m}</b> {q:.0%}' for m, q in r["marcadores"])
    return (f'<div class="sm-pie"><div class="sm-mc"><span>{_e(pr["rl"])} gana <b>{r["ganal"]:.0%}</b> <small>(modelo {pr["p_l"]:.0%})</small></span>'
            f'<span>Empate <b>{r["empate"]:.0%}</b> <small>(modelo {pr["p_x"]:.0%})</small></span>'
            f'<span>{_e(pr["rv"])} gana <b>{r["ganav"]:.0%}</b> <small>(modelo {pr["p_v"]:.0%})</small></span>'
            f'<span>Goles <b>{r["goles"]:.1f}</b></span><span>Ambos anotan <b>{r["ambos"]:.0%}</b></span><span>Más de 2.5 <b>{r["mas25"]:.0%}</b></span></div>'
            f'<div class="sm-mc">Marcadores más repetidos: {top}</div>'
            f'Este es <b>un</b> partido posible, no una predicción: cada vez que lo simulas sale uno distinto. Los porcentajes salen de repetir el partido '
            f'{n_mc} veces con los mismos datos del análisis. La posesión y los fueras de juego son estimaciones (el análisis no los pronostica).'
            + (f' Sin datos de {", ".join(sim["ent"]["sin_datos"])} de estos equipos: se usaron valores típicos de la liga.' if sim["ent"].get("sin_datos") else "")
            + (" Sin plantillas: los sucesos van sin nombres de jugadores." if not sim["jug"] else "") + '</div>')


def html(sim):
    """La caja del partido simulado, en HTML."""
    p, pr, S = sim["p"], sim["pr"], sim["S"]
    gl, gv = int(S["gol"][0, 0]), int(S["gol"][0, 1])
    h1 = (int(S["g1"][0, 0]), int(S["g1"][0, 1]))
    nl, nv = (p["local"].get("nombre") or pr["rl"]), (p["visita"].get("nombre") or pr["rv"])
    añ = f'Añadido: 1.er t. +{int(S["add1"][0])}\' · 2.º t. +{int(S["add2"][0])}\''
    return (f'<div class="sm"><div class="sm-h"><b>🎲 Partido simulado</b><small>Simulación #{sim["semilla"] % 9000 + 1000} · {añ}</small></div>'
            f'<div class="sm-m"><div class="e l">{_e(nl)}</div><div class="n">{gl}<i>–</i>{gv}</div><div class="e v">{_e(nv)}</div></div>'
            f'<div class="sm-ht">Descanso {h1[0]}–{h1[1]}</div><div class="sm-guion">{_e(_guion(sim))}</div>'
            f'<div class="sm-c"><div><h4>Estadísticas del partido</h4>{_stats(sim)}</div><div><h4>Minuto a minuto</h4><ul class="sm-t">{_linea_tiempo(sim)}</ul></div></div>'
            f'{_caja_picks(sim)}{_caja_resumen(sim)}</div>')


# ---------------------------------------------------------------------------
# Box score: la ventana que se abre al apretar «Simular partido»
# ---------------------------------------------------------------------------
_PUESTO = {"Portero": "POR", "Defensa": "DEF", "Medio": "MED", "Delantero": "DEL"}


def _img(eq):
    url = str(eq.get("logo") or "")
    return f'<img src="{_e(url)}" alt="">' if url.startswith("https://") else ""


def _nombres(sim):
    p, pr = sim["p"], sim["pr"]
    return p["local"].get("nombre") or pr["rl"], p["visita"].get("nombre") or pr["rv"]


def _goleadores(sim, i):
    """«Nombre 12', 45+1' (p)» de los goles de un equipo, uno por línea."""
    if not sim["jug"]:
        mins = [et[1] for et, tipo, k, _ in sim["ev"] if k == i and tipo in ("gol", "penal_gol")]
        return "⚽ " + ", ".join(mins) if mins else ""
    quien = {}
    for et, tipo, k, nombre, _, _ in sim["jug"]["notas"]:
        if k == i and tipo in ("gol", "penal_gol"):
            quien.setdefault(nombre or "Gol", []).append(et[1] + (" (p)" if tipo == "penal_gol" else ""))
    return "<br>".join(f'⚽ {_e(n)} {", ".join(m)}' for n, m in quien.items())


def _box_marcador(sim):
    p, S = sim["p"], sim["S"]
    nl, nv = _nombres(sim)
    gl, gv = (int(x) for x in S["gol"][0])
    a, b = _goleadores(sim, 0), _goleadores(sim, 1)
    goles = f'<div class="bx-g"><div>{a}</div><div>{b}</div></div>' if a or b else ""
    return (f'<div class="bx"><div class="bx-top"><div class="bx-m"><div class="bx-e">{_img(p["local"])}<span>{_e(nl)}</span></div>'
            f'<div class="bx-n">{gl}<i>–</i>{gv}<small>Final simulado</small></div>'
            f'<div class="bx-e v">{_img(p["visita"])}<span>{_e(nv)}</span></div></div>{goles}</div></div>')


def _box_equipos(sim):
    """Goles por tiempo y estadísticas de los dos equipos."""
    S, pr, (nl, nv) = sim["S"], sim["pr"], _nombres(sim)
    filas = ""
    for i, eq in enumerate((nl, nv)):
        g1, g = int(S["g1"][0, i]), int(S["gol"][0, i])
        filas += f'<tr><td class="i"><b>{_e(eq)}</b></td><td>{g1}</td><td>{g - g1}</td><td class="f">{g}</td></tr>'
    out = ('<div class="bx"><h4>Goles por tiempo</h4><div class="bx-w"><table><thead><tr><th class="i">Equipo</th><th>1.er tiempo</th><th>2.º tiempo</th>'
           f'<th>Final</th></tr></thead><tbody>{filas}</tbody></table></div>')
    d = lambda c: (int(S[c][0, 0]), int(S[c][0, 1]))      # noqa: E731
    pres, pos = S["pres"][0], None
    if pres.sum() > 0:
        a = int(round(min(max(50 + 0.9 * (100 * pres[0] / pres.sum() - 50), 25), 75)))
        pos = (a, 100 - a)
    cuerpo = ""
    for rot, par, u in (("Posesión estimada", pos, "%"), ("Remates", d("tiros"), ""), ("Remates a puerta", d("sot"), ""), ("Remates bloqueados", d("bloq"), ""),
                        ("Paradas del portero", d("par")[::-1], ""), ("Córners", d("cor"), ""), ("Fueras de juego", d("off"), ""), ("Faltas", d("fal"), ""),
                        ("Tarjetas amarillas", d("yel"), ""), ("Tarjetas rojas", d("red"), ""), ("Penales", d("pen"), "")):
        if par:
            a, b = par
            cuerpo += (f'<tr><td class="i">{rot}</td><td{" class=g" if a > b else ""}>{a}{u}</td><td{" class=g" if b > a else ""}>{b}{u}</td></tr>')
    return out + (f'<h4>Estadísticas de equipo</h4><div class="bx-w"><table><thead><tr><th class="i">Estadística</th><th>{_e(pr["rl"])}</th><th>{_e(pr["rv"])}</th></tr></thead>'
                  f'<tbody>{cuerpo}</tbody></table></div></div>')


def _box_jugadores(sim, i):
    """Tabla de un equipo: una fila por jugador (titulares y los suplentes que hicieron algo) y el total del equipo."""
    S, jug, eq = sim["S"], sim["jug"], sim["p"]["local" if i == 0 else "visita"]
    cab = f'<div class="bx"><h4>{_img(eq)}{_e(_nombres(sim)[i])}</h4>'
    if not jug:
        return cab + '<div class="bx-nota">El análisis no trae jugadores de los dos equipos, así que no hay detalle por jugador.</div></div>'
    campos = ("goles", "asist", "tiros", "tp", "paradas")

    def celda(v, fuerte=False):
        return f'<td class="{"c" if not v else "g" if fuerte else ""}">{v}</td>'

    def fila(x):
        c = jug["cuenta"][i][str(x["jid"])]
        cartas = '<i class="am"></i>' * c["amarilla"] + '<i class="ro"></i>' * c["roja"]
        puesto = _PUESTO.get(x.get("grupo"), "")
        paradas = celda(c["paradas"]) if x.get("grupo") == "Portero" else '<td class="c">–</td>'
        return (f'<tr><td class="i"><b>{_e(x["nombre"])}</b><small>{puesto}</small></td>{celda(c["goles"], True)}{celda(c["asist"], True)}{celda(c["tiros"])}{celda(c["tp"])}'
                f'{paradas}<td{"" if cartas else " class=c"}>{cartas or "–"}</td></tr>')
    plantel = jug["filas"][i]
    hizo = lambda x: any(jug["cuenta"][i][str(x["jid"])][k] for k in (*campos, "amarilla", "roja"))      # noqa: E731
    titulares = [x for x in plantel if x.get("once")]
    suplentes = [x for x in plantel if not x.get("once") and hizo(x)]
    cuerpo = "".join(map(fila, titulares))
    if suplentes:
        cuerpo += '<tr class="s"><td colspan="7">Suplentes</td></tr>' + "".join(map(fila, suplentes))
    asist = sum(c["asist"] for c in jug["cuenta"][i].values())
    tot = (int(S["gol"][0, i]), asist, int(S["tiros"][0, i]), int(S["sot"][0, i]), int(S["par"][0, 1 - i]), int(S["yel"][0, i] + S["red"][0, i]))
    cuerpo += '<tr class="t"><td class="i">Total del equipo</td>' + "".join(f"<td>{v}</td>" for v in tot) + "</tr>"
    return (f'{cab}<div class="bx-w"><table><thead><tr><th class="i">Jugador</th><th>Goles</th><th>Asist.</th><th>Remates</th><th>A puerta</th><th>Paradas</th><th>Tarjetas</th>'
            f'</tr></thead><tbody>{cuerpo}</tbody></table></div></div>')


def _aciertos(sim):
    """(picks cumplidos, picks que se pudieron comprobar)"""
    oks = [pk["ok"] for pk in sim["picks"] if pk["ok"] is not None] + [x["ok"] for x in sim["pj"]]
    return sum(map(bool, oks)), len(oks)


def _ventana(sim, otra):
    """Lo que va dentro de la ventana."""
    import streamlit as st
    pid = sim["p"]["id"]
    pinta = lambda h: st.markdown(h, unsafe_allow_html=True)      # noqa: E731
    pinta(_CSS + _box_marcador(sim))
    k, n = _aciertos(sim)
    nombres = (["Jugadores"] if sim["jug"] else []) + ["Equipos", "Minuto a minuto", f"Picks ({k} de {n})" if n else "Picks"]      # sin plantillas, sin pestaña
    *t_box, t_eq, t_min, t_pk = st.tabs(nombres)
    if t_box:
        with t_box[0]:
            pinta(_box_jugadores(sim, 0) + _box_jugadores(sim, 1))
    with t_eq:
        pinta(_box_equipos(sim))
    with t_min:
        pinta(f'<div class="bx"><ul class="sm-t">{_linea_tiempo(sim)}</ul></div>')
    with t_pk:
        pinta(f'<div class="bx">{_caja_picks(sim)}{_caja_resumen(sim)}</div>')
    if otra is not None and st.button("🎲 Simular otro partido", key=f"fut_px_sim_otro_v_{pid}", use_container_width=True,
                                      help="Juega otro partido distinto con los mismos datos del análisis."):
        otra(pid)
        st.rerun()      # cierra esta ventana; al redibujarse la página se abre la del partido nuevo


def _abrir(sim, otra):
    """Abre el box score en una ventana. Si en este momento no se puede (ya hay otra abierta), lo dibuja en la página."""
    import streamlit as st
    try:
        st.dialog("Partido simulado", width="large")(_ventana)(sim, otra)
    except st.errors.StreamlitAPIException:
        st.markdown(_CSS + _box_marcador(sim) + _box_jugadores(sim, 0) + _box_jugadores(sim, 1) + _box_equipos(sim), unsafe_allow_html=True)


def caja(sim, otra=None):
    """Abre el box score del partido recién simulado (una vez por simulación) y deja en la página el marcador con los botones para volver a
    verlo o jugar otro. `otra(pid)` cambia la semilla."""
    import streamlit as st
    pid, pr = sim["p"]["id"], sim["pr"]
    gl, gv = (int(x) for x in sim["S"]["gol"][0])
    k, n = _aciertos(sim)
    st.markdown(f'{_CSS}<div class="bx-c"><small>Partido simulado</small><b>{_e(pr["rl"])} {gl} – {gv} {_e(pr["rv"])}</b>'
                + (f"<small>{k} de {n} picks cumplidos</small>" if n else "") + "</div>", unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    ver = c1.button("📋 Ver box score", key=f"fut_px_sim_box_{pid}", use_container_width=True)
    if otra is not None:
        c2.button("🎲 Simular otro partido", key=f"fut_px_sim_otro_{pid}", on_click=otra, args=(pid,), use_container_width=True,
                  help="Juega otro partido distinto con los mismos datos del análisis.")
    vista = f"fut_px_sim_vista_{pid}"
    if ver or st.session_state.get(vista) != sim["semilla"]:
        st.session_state[vista] = sim["semilla"]
        _abrir(sim, otra)
