"""La combinada de cada partido NBA: ventaja de un equipo + total de puntos, con una cuota total de 1.50 como máximo.

Parte del pick de hándicap y del pick de total del partido, con líneas más fáciles de los dos. No lleva jugadores: su línea más baja ya
paga cerca de 1.40, así que dos juntos siempre pasan de 1.50. Aquí no hay Streamlit, red ni HTML (ver test_nba_combi.py).
"""
import itertools
import math

CUOTA_MIN, CUOTA_MAX = 1.35, 1.50      # en 917 partidos pasados acertó el 71 % (cuota media 1.36)
_PATA_MIN, _PATA_MAX = 1.15, 1.26      # cuota de cada línea: más fáciles que esto las casas casi no las ofrecen


def armar(ventajas, totales):
    """La combinada más probable de una ventaja y un total; None si ninguna queda entre CUOTA_MIN y CUOTA_MAX.

    Cada línea es {"tipo": "hand" o "total", "p": probabilidad, "cuota": lo que paga, "v": línea, ...}."""
    mejor = None
    for patas in itertools.product(ventajas, totales):
        p, cuota = math.prod(x["p"] for x in patas), math.prod(x["cuota"] for x in patas)
        if (all(_PATA_MIN <= x["cuota"] <= _PATA_MAX for x in patas) and CUOTA_MIN <= cuota <= CUOTA_MAX
                and (mejor is None or p > mejor["p"])):
            mejor = {"p": p, "cuota": cuota, "patas": patas}
    return mejor and {"p": round(mejor["p"], 3), "cuota": round(mejor["cuota"], 2),
                      "patas": [dict(x, p=round(x["p"], 3), cuota=round(x["cuota"], 2), res=None, real=None) for x in mejor["patas"]]}


def resolver(combi, pl, pv, ab_l):
    """Anota qué líneas se dieron con el marcador final (local `ab_l` pl, visita pv)."""
    for x in (combi or {}).get("patas") or []:
        if x["tipo"] == "hand":
            x["real"] = pl - pv if x["ab"] == ab_l else pv - pl
            ok = x["real"] + x["v"] > 0
        else:
            x["real"] = pl + pv
            ok = (x["real"] > x["v"]) == x["mas"]
        x["res"] = "ok" if ok else "no"


def resultado(combi):
    """(¿se dio?, cuota cobrada) de una combinada ya jugada; None si falta algún resultado o no jugó nadie.

    Las guardadas antes eran de jugadores ("jug"): el que no juega se anula y la cuota baja a la de los demás, como hacen las casas."""
    patas = (combi or {}).get("patas") or (combi or {}).get("jug") or []
    if any(x.get("res") == "no" for x in patas):
        return False, combi["cuota"]
    dados = [x for x in patas if x.get("res") == "ok"]
    if not dados or any(x.get("res") not in ("ok", "dnp") for x in patas):
        return None
    return True, combi["cuota"] if len(dados) == len(patas) else round(math.prod(x["cuota"] for x in dados), 2)
