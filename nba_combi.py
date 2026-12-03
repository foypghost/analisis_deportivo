"""La combinada de cada partido NBA: dos de los jugadores recomendados, con una cuota total de 1.50 como máximo.

Parte de los mejores picks de jugadores del partido. Si la línea recomendada se pasa de cuota, usa una más fácil del mismo jugador.
Solo entran jugadores con línea publicada por la casa: de ahí sale la cuota. Aquí no hay Streamlit, red ni HTML (ver test_nba_combi.py).
"""
import itertools
import math

import nba_modelo_jug as mj

CUOTA_MIN, CUOTA_MAX = 1.35, 1.50      # en 188 partidos pasados acertó el 73 % (cuota media 1.43): por debajo de 1.35 se pierde
_PATA_MIN = 1.05         # una línea que paga menos que esto no aporta nada (y las casas casi nunca la ofrecen)
_P_MAX = 0.97            # ninguna línea puede prometer más


def _lineas(c, cuota):
    """[(línea, probabilidad, cuota)] de un pick: la recomendada y las más fáciles del mismo jugador."""
    casa, x, out = c.get("casa"), c["linea"], []
    while casa and x >= 0.5:
        paga = casa["mas"] if casa["linea"] == x else cuota(casa, c["stat"], x)
        if paga < _PATA_MIN:
            break
        p = c["conf"] if x == c["linea"] else min(mj.prob_sobre(c["prom"], c["stat"], x) * c["ana"]["p_juega"], _P_MAX)
        out.append((x, p, paga))
        x -= 1
    return out


def armar(picks, cuota):
    """La combinada con mejor relación entre probabilidad y cuota; None si ninguna queda entre CUOTA_MIN y CUOTA_MAX.

    `picks` = [(id del equipo, sigla, pick)], uno por jugador. `cuota(casa, estadística, línea)` = lo que pagaría la casa."""
    patas = [(i, *ln) for i, (_, _, c) in enumerate(picks) for ln in _lineas(c, cuota)]
    mejor = None
    for a, b in itertools.combinations(patas, 2):
        p, total = a[2] * b[2], a[3] * b[3]
        if a[0] != b[0] and CUOTA_MIN <= total <= CUOTA_MAX and (mejor is None or p * total > mejor[0] * mejor[1]):
            mejor = p, total, (a, b)
    if not mejor:
        return None
    jug = []
    for i, linea, p, paga in mejor[2]:
        tid, ab, c = picks[i]
        jug.append({"tid": str(tid), "ab": ab, "jug": c["nombre"], "k": c["k"], "stat": c["stat"], "linea": linea,
                    "recomendada": c["linea"], "p": round(p, 3), "cuota": round(paga, 2), "res": None, "real": None})
    return {"p": round(mejor[0], 3), "cuota": round(mejor[1], 2), "jug": jug}


def resultado(combi):
    """(¿se dio?, cuota cobrada) de una combinada ya jugada; None si falta algún resultado o no jugó nadie.

    El jugador que no juega se anula y la cuota baja a la de los demás, como hacen las casas."""
    jug = (combi or {}).get("jug") or []
    if any(x.get("res") == "no" for x in jug):
        return False, combi["cuota"]
    dados = [x for x in jug if x.get("res") == "ok"]
    if not dados or any(x.get("res") not in ("ok", "dnp") for x in jug):
        return None
    return True, combi["cuota"] if len(dados) == len(jug) else round(math.prod(x["cuota"] for x in dados), 2)
