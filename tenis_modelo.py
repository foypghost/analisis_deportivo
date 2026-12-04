"""Tenis · modelo de los partidos (sin Streamlit ni internet).

    Estado      calificación de cada jugador: nivel general, por superficie, por games, saque y resto
    Mercados    de la probabilidad de ganar el partido salen TODOS los mercados (sets, games, hándicap, 1.er set, tie-break),
                contando punto a punto quién saca; así nunca se contradicen entre ellos

Lo usan tenis_datos.py (datos), tenis_analisis.py (tarjeta) y tenis_proximos.py (pantalla).

Ajustado con los partidos de 2021 a 2024 y medido en los de 2025 y 2026, que no había visto: acierta el ganador en el 67 % de los
partidos ATP (73 % a 5 sets) y el 66 % de los WTA. ACIERTO guarda cuánto acertaron los picks de cada mercado en esa misma prueba.
"""
import math
from datetime import date
from functools import lru_cache

import numpy as np

SUPERFICIES = ("Dura", "Arcilla", "Césped")

# Peso de cada factor: nivel, nivel en la superficie, puntos del ranking, games, games en la superficie, saque y resto,
# vuelta tras más de 45 días sin jugar y partidos en los últimos 14 días. El cara a cara y la edad no mejoraban el acierto.
FACTORES = ("elo", "elos", "pts", "gm", "gms", "sr", "pausa", "carga")
PESOS = {"ATP": (0.0921, 0.3127, 0.2304, -0.3463, 0.6849, 0.6704, -0.2477, 0.1125),
         "WTA": (0.4552, 0.2659, 0.2132, 0.764, 0.4232, 0.2279, -0.3374, 0.211)}
CINCO_SETS = 1.25              # a 5 sets el favorito gana más a menudo
DIA = {"ATP": 0.08, "WTA": 0.09}   # cuánto cambia de un día a otro la diferencia entre dos jugadores (en puntos de saque)
PESO_SAQUE = 0.9
MIN_PARTIDOS = 8               # con menos partidos de alguno de los dos no se ofrecen picks
ACIERTO = {}                   # {(circuito, mercado): (picks, prometido, acertado)}; lo llena tenis_datos con la base


# ---------------------------------------------------------------------------
# Calificaciones
# ---------------------------------------------------------------------------
_NUEVO = (0.0, 0, 0.0, 0.0, 0.0, 0)       # general: nivel, partidos, games, saque, resto, partidos con datos de saque


class Estado:
    """Lo que se sabe de cada jugador después del último partido contado. `j[clave]` = lista:

    0 nivel · 1 partidos · 2 margen de games · 3 saque · 4 resto · 5 partidos con saque · 6 [nivel por superficie] · 7 [partidos] ·
    8 [games] · 9 última fecha (ordinal) · 10 [fechas recientes] · 11 ranking · 12 puntos"""

    def __init__(self, datos=None):
        datos = datos or {}
        self.j = datos.get("j") or {}
        self.base = datos.get("base") or {s: [0.0, 0.0] for s in SUPERFICIES}      # puntos ganados con el saque por superficie
        self.torneo = datos.get("torneo") or {}                                    # y cuánto se aparta cada torneo

    def datos(self):
        r = lambda x: [r(y) for y in x] if isinstance(x, list) else round(x, 4) if isinstance(x, float) else x   # noqa: E731
        return {"j": {k: r(v) for k, v in self.j.items()}, "base": {k: r(v) for k, v in self.base.items()},
                "torneo": {k: r(v) for k, v in self.torneo.items()}}

    def jugador(self, k, rank=None):
        x = self.j.get(k)
        if x is None:
            x = self.j[k] = self._nuevo(rank)
        return x

    @staticmethod
    def _nuevo(rank=None):
        n = 1500 + (90 * (math.log(150) - math.log(min(rank, 1500))) if rank else 0)
        return [n, 0, 0.0, 0.0, 0.0, 0, [None] * 3, [0] * 3, [0.0] * 3, 0, [], rank, None]

    def media_saque(self, sup, torneo):
        b = self.base[sup]
        return (b[0] / b[1] if b[1] else 0.62) + (self.torneo.get(torneo) or (0.0, 0))[0]

    def factores(self, a, b, sup, dia, pts=(None, None)):
        """Ventaja de A sobre B en cada factor, antes de jugar."""
        s = SUPERFICIES.index(sup)
        A, B = self.j.get(a) or self._nuevo(), self.j.get(b) or self._nuevo()
        ns = lambda x: x[6][s] if x[6][s] is not None else x[0]                      # noqa: E731
        lp = lambda x, p: math.log(min(max(p or x[12] or 5, 2), 15000))              # noqa: E731
        pausa = lambda x: 1.0 if not x[9] or dia - x[9] > 45 else 0.0                # noqa: E731
        carga = lambda x: sum(dia - q <= 14 for q in x[10])                          # noqa: E731
        return ((A[0] - B[0]) / 400, (ns(A) - ns(B)) / 400, lp(A, pts[0]) - lp(B, pts[1]), A[2] - B[2], A[8][s] - B[8][s],
                10 * (A[3] + A[4] - B[3] - B[4]), pausa(A) - pausa(B), (carga(A) - carga(B)) / 5)

    def nivel_saque(self, a, b, sup, torneo):
        """Puntos que se ganan con el saque en este partido (promedio de los dos)."""
        A, B = self.j.get(a) or self._nuevo(), self.j.get(b) or self._nuevo()
        return self.media_saque(sup, torneo) + PESO_SAQUE * ((A[3] - B[4]) + (B[3] - A[4])) / 2

    def avanza(self, w, l, sup, dia, sets, completo, torneo="", saque=None, rank=(None, None), pts=(None, None)):  # noqa: E741
        """Cuenta un partido: gana `w`, pierde `l`. `sets` = ((games w, games l), …); `saque` = (puntos w, ganados w, puntos l, ganados l)."""
        s = SUPERFICIES.index(sup)
        W, L = self.jugador(w, rank[0]), self.jugador(l, rank[1])
        for x, r, p in ((W, rank[0], pts[0]), (L, rank[1], pts[1])):
            x[11], x[12] = r or x[11], p or x[12]
        if not sets:          # no se presentó
            return
        for x in (W, L):
            if x[6][s] is None:
                x[6][s] = x[0]
        peso = 1.0 if completo else 0.5
        for i, c in ((0, None), (6, s)):                    # nivel general y en la superficie
            a, b = (W[0], L[0]) if c is None else (W[6][s], L[6][s])
            e = peso * (1 - 1 / (1 + 10 ** ((b - a) / 400)))
            na, nb = (W[1], L[1]) if c is None else (W[7][s], L[7][s])
            da, db = 250 / (na + 5) ** 0.4 * e, 250 / (nb + 5) ** 0.4 * e
            if c is None:
                W[0] += da
                L[0] -= db
            else:
                W[6][s] += da
                L[6][s] -= db
        gw, gl = sum(x for x, _ in sets), sum(y for _, y in sets)
        if gw + gl >= 8:
            m = math.log((gw + 1) / (gl + 1))
            e = m - (W[2] - L[2])
            W[2] += max(0.12, 0.5 / (W[1] + 2)) * e * 0.5
            L[2] -= max(0.12, 0.5 / (L[1] + 2)) * e * 0.5
            e = m - (W[8][s] - L[8][s])
            W[8][s] += max(0.12, 0.5 / (W[7][s] + 2)) * e * 0.5
            L[8][s] -= max(0.12, 0.5 / (L[7][s] + 2)) * e * 0.5
        if saque and saque[0] > 20 and saque[2] > 20:
            a, b = saque[1] / saque[0], saque[3] / saque[2]
            t = self.torneo.setdefault(torneo, [0.0, 0])
            mu = self.base[sup][0] / self.base[sup][1] if self.base[sup][1] else 0.62
            for p, q, v in ((W, L, a), (L, W, b)):
                e = v - (mu + t[0] + p[3] - q[4])
                k1, k2 = max(0.06, 0.5 / (p[5] + 4)), max(0.06, 0.5 / (q[5] + 4))
                p[3] += k1 * e
                q[4] -= k2 * e
            self.base[sup][0] += a + b
            self.base[sup][1] += 2
            r = (a + b) / 2 - mu - (W[3] + L[3] - W[4] - L[4]) / 2
            t[1] += 1
            t[0] += (r - t[0]) / min(t[1] + 40, 300)
            W[5] += 1
            L[5] += 1
        for x in (W, L):
            x[1] += 1
            x[7][s] += 1
            x[9] = max(x[9], dia)
            x[10] = [q for q in x[10] if dia - q <= 14][-11:] + [dia]


def prob_ganar(tour, factores, mejor):
    z = sum(a * b for a, b in zip(PESOS[tour], factores)) * (CINCO_SETS if mejor == 5 else 1)
    return 1 / (1 + math.exp(-z))


# ---------------------------------------------------------------------------
# Del punto al partido
# ---------------------------------------------------------------------------
def _game(p):
    """Probabilidad de ganar un game sacando, si se gana cada punto con probabilidad p."""
    q = 1 - p
    return p ** 4 * (1 + 4 * q + 10 * q * q) + 20 * (p * q) ** 3 * p * p / (1 - 2 * p * q)


def _tiebreak(pa, pb, a_saca):
    w, d = pa * (1 - pb), (1 - pa) * pb
    prob = {(6, 6): w / (w + d)}
    for i in range(6, -1, -1):
        for j in range(6, -1, -1):
            if (i, j) == (6, 6):
                continue
            saca = a_saca if ((i + j + 1) // 2) % 2 == 0 else not a_saca
            p = pa if saca else 1 - pb
            prob[i, j] = p * (1.0 if i == 6 else prob[i + 1, j]) + (1 - p) * (0.0 if j == 6 else prob[i, j + 1])
    return prob[0, 0]


def _set(pa, pb, a_saca):
    """{(games A, games B): probabilidad} de un set."""
    ha, hb = _game(pa), _game(pb)
    vivo, fin = {(0, 0): 1.0}, {}
    for n in range(12):
        p = ha if (a_saca if n % 2 == 0 else not a_saca) else 1 - hb
        sig = {}
        for (i, j), x in vivo.items():
            for (u, v), q in (((i + 1, j), p), ((i, j + 1), 1 - p)):
                d = fin if max(u, v) == 7 or (max(u, v) == 6 and min(u, v) <= 4) else sig
                d[u, v] = d.get((u, v), 0.0) + x * q
        vivo = sig
    t = _tiebreak(pa, pb, a_saca)
    fin[7, 6], fin[6, 7] = vivo[6, 6] * t, vivo[6, 6] * (1 - t)
    return fin


def _partido(pa, pb, mejor):
    """Reparto de probabilidad por (sets A, sets B) y games de cada uno, resultado del 1.er set y partido sin tie-break."""
    k, g = mejor // 2 + 1, 7 * mejor + 1
    S = {s: _set(pa, pb, s) for s in (True, False)}
    res = np.zeros((2 * k, g, g))                       # fila: k-0, k-1 … (gana A) … 1-k, 0-k (gana B)
    sin_tb = 0.0
    for con_tb in (True, False):
        vivo = {}
        for s in (True, False):
            m = np.zeros((g, g))
            m[0, 0] = 0.5
            vivo[0, 0, s] = m
        for _ in range(mejor):
            sig = {}
            for (a, b, s), m in vivo.items():
                for (i, j), p in S[s].items():
                    if not con_tb and i + j == 13:
                        continue
                    a2, b2 = (a + 1, b) if i > j else (a, b + 1)
                    r = np.zeros_like(m)
                    r[i:, j:] = m[:g - i, :g - j] * p
                    if k in (a2, b2):
                        if con_tb:
                            res[b2 if a2 == k else 2 * k - 1 - a2] += r
                        else:
                            sin_tb += r.sum()
                    else:
                        c = (a2, b2, s if (i + j) % 2 == 0 else not s)
                        sig[c] = sig[c] + r if c in sig else r
            vivo = sig
    uno = np.zeros((8, 8))
    for s in (True, False):
        for (i, j), p in S[s].items():
            uno[i, j] += p / 2
    return res, uno, 1 - sin_tb


_DIFS = np.round(np.arange(-0.5, 0.5001, 0.025), 3)


@lru_cache(maxsize=24)
def _tabla(s100, mejor):
    """Todos los partidos posibles con ese nivel de saque, de muy favorito B a muy favorito A."""
    R, U, T = [], [], []
    for d in _DIFS:
        pa, pb = (min(max(s100 / 100 + x * d / 2, 0.2), 0.95) for x in (1, -1))
        r, u, t = _partido(pa, pb, mejor)
        R.append(r.astype(np.float32))
        U.append(u)
        T.append(t)
    return np.array(R), np.array(U), np.array(T)


class Mercados:
    """Probabilidad de cada mercado de un partido entre A y B. Se piden con `p(clave)`:

        ("gana", "a") · ("set1", "a") · ("sets", "a", 1.5)  hándicap de sets · ("games", "a", -3.5)  hándicap de games
        ("total", "mas", 21.5) · ("jug", "a", "menos", 12.5)  games de un jugador · ("tsets", "mas", 2.5) · ("tb", "si")
        ("total1", "mas", 9.5)  games del 1.er set"""

    def __init__(self, tour, p_a, saque, mejor=3):
        self.mejor, self.k = mejor, mejor // 2 + 1
        R, U, T = _tabla(int(round(min(max(saque, 0.46), 0.78) * 100)), mejor)
        gana = R[:, :self.k].sum((1, 2, 3))

        def pesos(d):      # un día bueno o malo mueve la diferencia entre los dos
            w = np.exp(-0.5 * ((_DIFS - d) / DIA[tour]) ** 2)
            return w / w.sum()
        lo, hi = -0.5, 0.5
        for _ in range(30):
            m = (lo + hi) / 2
            lo, hi = (m, hi) if pesos(m) @ gana < p_a else (lo, m)
        w = pesos((lo + hi) / 2)
        self.r, self.uno, self.tb = np.tensordot(w, R, 1), np.tensordot(w, U, 1), float(w @ T)
        self.r /= self.r.sum()
        self.j = self.r.sum(0)
        i = np.arange(self.j.shape[0])
        self._tot, self._dif = np.add.outer(i, i), np.subtract.outer(i, i)

    def sets(self):
        """[(sets A, sets B, probabilidad)], del 2-0 al 0-2."""
        k = self.k
        return [((k, n) if n < k else (2 * k - 1 - n, k)) + (float(self.r[n].sum()),) for n in range(2 * k)]

    def _mascara(self, c):
        """Casillas (games A, games B) donde se cumple un mercado de games."""
        if c[0] == "total":
            return self._tot > c[2] if c[1] == "mas" else self._tot < c[2]
        if c[0] == "games":
            return (self._dif if c[1] == "a" else -self._dif) + c[2] > 0
        g = np.arange(self.j.shape[0])
        g = np.broadcast_to(g[:, None] if c[1] == "a" else g[None, :], self.j.shape)      # ("jug", lado, más/menos, línea)
        return g > c[3] if c[2] == "mas" else g < c[3]

    def p(self, c):
        t = c[0]
        if t in ("total", "games", "jug"):
            return float(self.j[self._mascara(c)].sum())
        if t == "gana":
            q = float(self.r[:self.k].sum())
            return q if c[1] == "a" else 1 - q
        if t == "set1":
            q = float(np.tril(self.uno, -1).sum())
            return q if c[1] == "a" else 1 - q
        if t == "sets":
            return sum(q for a, b, q in self.sets() if (a - b if c[1] == "a" else b - a) + c[2] > 0)
        if t == "tsets":
            return sum(q for a, b, q in self.sets() if (a + b > c[2]) == (c[1] == "mas"))
        if t == "tb":
            return self.tb if c[1] == "si" else 1 - self.tb
        if t == "total1":
            q = float(sum(self.uno[i, j] for i in range(8) for j in range(8) if i + j > c[2]))
            return q if c[1] == "mas" else 1 - q
        raise ValueError(c)

    def juntos(self, c1, c2):
        """Probabilidad de que se den a la vez dos mercados de games."""
        return float(self.j[self._mascara(c1) & self._mascara(c2)].sum())

    def esperado(self):
        """(games de A, games de B) que se esperan de media."""
        g = np.arange(self.j.shape[0])
        return float(self.j.sum(1) @ g), float(self.j.sum(0) @ g)

    def marcador(self):
        """Marcador simulado: el resultado en sets más probable del que es favorito."""
        k = self.k
        gana_a = self.p(("gana", "a")) >= 0.5
        return max((x for x in self.sets() if (x[0] == k) == gana_a), key=lambda x: x[2])


def cumple(c, sets):
    """¿Se cumplió el mercado `c` con ese resultado? `sets` = ((games A, games B), …) del partido completo."""
    sets = [tuple(s) for s in sets]
    ga, gb = sum(a for a, _ in sets), sum(b for _, b in sets)
    sa = sum(a > b for a, b in sets)
    sb = len(sets) - sa
    t = c[0]
    if t == "gana":
        return (sa > sb) == (c[1] == "a")
    if t == "set1":
        return (sets[0][0] > sets[0][1]) == (c[1] == "a")
    if t == "sets":
        return (sa - sb if c[1] == "a" else sb - sa) + c[2] > 0
    if t == "games":
        return (ga - gb if c[1] == "a" else gb - ga) + c[2] > 0
    if t == "tb":
        return any(a + b == 13 for a, b in sets) == (c[1] == "si")
    valor, lado, linea = {"total": (ga + gb, c[1], c[2]), "tsets": (len(sets), c[1], c[2]), "total1": (sum(sets[0]), c[1], c[2]),
                          "jug": (ga if c[1] == "a" else gb, c[2], c[-1])}[t]
    return valor > linea if lado == "mas" else valor < linea


def ordinal(f):
    return f.toordinal() if isinstance(f, date) else int(f)


# ---------------------------------------------------------------------------
# Picks
# ---------------------------------------------------------------------------
P_MIN, CUOTA_MIN, MARGEN = 0.75, 1.20, 1.05     # los mismos mínimos que en fútbol


def cuota(p):
    """Cuota estimada: la que pagaría una casa con su margen habitual."""
    return 1 / (max(min(p, 0.99), 0.01) * MARGEN)


def elige(m, claves):
    """El mercado con más probabilidad entre `claves` que llega al mínimo y cuya cuota estimada no se queda corta. None si no hay."""
    ok = [(m.p(c), c) for c in claves]
    ok = [(p, c) for p, c in ok if round(p * 100) >= round(P_MIN * 100) and round(cuota(p), 2) >= CUOTA_MIN]
    return max(ok, key=lambda x: x[0]) if ok else None


COMBI_MIN, COMBI_MAX = 1.35, 1.50               # cuota de la combinada, igual que en la NBA
_PATA_MIN, _PATA_MAX = 1.12, 1.28               # cuota de cada una de sus dos líneas


def combinada(m):
    """Un hándicap de games y un total del mismo partido: los dos que más probablemente se den a la vez con una cuota de 1.50 como máximo."""
    op = lineas(m)
    patas = [[(c, m.p(c)) for c in op[k]] for k in ("hcp", "total")]
    patas = [[(c, cuota(p)) for c, p in L if _PATA_MIN <= cuota(p) <= _PATA_MAX] for L in patas]
    mejor = None
    for c1, q1 in patas[0]:
        for c2, q2 in patas[1]:
            if COMBI_MIN <= q1 * q2 <= COMBI_MAX:
                p = m.juntos(c1, c2)
                if mejor is None or p > mejor["p"]:
                    mejor = {"p": p, "cuota": q1 * q2, "claves": [c1, c2], "cuotas": [q1, q2]}
    return mejor


def lineas(m):
    """{mercado: claves posibles} de un partido."""
    g = range(2, 12 if m.mejor == 3 else 18)
    base = 12 if m.mejor == 3 else 18
    return {"hcp": [("games", l, s * (x + 0.5)) for l in "ab" for s in (1, -1) for x in g],
            "total": [("total", s, x + 0.5) for s in ("mas", "menos") for x in range(base + 2, base * 3 + 6)],
            "jug": [("jug", l, s, x + 0.5) for l in "ab" for s in ("mas", "menos") for x in range(3, 9 * m.k)],
            "sets": [("sets", l, s * x) for l in "ab" for s in (1, -1) for x in ([1.5] if m.mejor == 3 else [1.5, 2.5])]
            + [("tsets", s, x) for s in ("mas", "menos") for x in ([2.5] if m.mejor == 3 else [3.5, 4.5])],
            "gana": [("gana", l) for l in "ab"], "set1": [("set1", l) for l in "ab"], "tb": [("tb", s) for s in ("si", "no")],
            "total1": [("total1", s, x) for s in ("mas", "menos") for x in (7.5, 8.5, 9.5, 10.5, 12.5)]}
