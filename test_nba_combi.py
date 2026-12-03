"""Pruebas de nba_combi, sin red. Ejecutar:  python test_nba_combi.py  (o con pytest)."""
import nba_combi as K


def _pick(nombre, linea, conf=0.72, casa=True, stat="REB", prom=8.0):
    return ("1", "AAA", {"nombre": nombre, "k": nombre.lower(), "stat": stat, "linea": linea, "conf": conf, "prom": prom,
                         "ana": {"p_juega": 1.0}, "casa": {"linea": linea + 2, "mas": 1.9, "menos": 1.9} if casa else None})


def _cuota(casa, s, linea):
    return {0: 1.9, 1: 1.55, 2: 1.3, 3: 1.15, 4: 1.07}.get(casa["linea"] - linea, 1.01)


def test_cuota_total_y_un_jugador_una_vez():
    r = K.armar([_pick("Uno", 5.5), _pick("Dos", 6.5), _pick("Tres", 4.5)], _cuota)
    assert K.CUOTA_MIN <= r["cuota"] <= K.CUOTA_MAX
    nombres = [x["jug"] for x in r["jug"]]
    assert len(nombres) == len(set(nombres)) == 2
    assert all(x["linea"] <= x["recomendada"] and x["cuota"] >= 1.05 for x in r["jug"])      # nunca más difícil que la recomendada


def test_sin_linea_de_la_casa_no_hay_combinada():
    assert K.armar([_pick("Uno", 5.5, casa=False), _pick("Dos", 6.5, casa=False)], _cuota) is None
    assert K.armar([_pick("Uno", 5.5), _pick("Dos", 6.5, casa=False)], _cuota) is None       # con uno solo no es combinada
    assert K.armar([], _cuota) is None


def test_usa_el_precio_real_si_la_linea_es_la_de_la_casa():
    a, b = _pick("Uno", 5.5), _pick("Dos", 6.5)
    for x in (a, b):
        x[2]["casa"] = {"linea": x[2]["linea"], "mas": 1.2, "menos": 4.0}
    r = K.armar([a, b], lambda *_: 1.01)
    assert r["cuota"] == 1.44 and [x["linea"] for x in r["jug"]] == [5.5, 6.5]


def test_resultado():
    def co(*res):
        return {"cuota": 1.44, "jug": [{"res": x, "cuota": 1.2} for x in res]}
    assert K.resultado(co("ok", "ok")) == (True, 1.44)
    assert K.resultado(co("ok", "no")) == (False, 1.44)
    assert K.resultado(co("ok", "dnp")) == (True, 1.2)          # quien no juega se anula y la cuota baja
    assert K.resultado(co("dnp", "no")) == (False, 1.44)
    assert K.resultado(co("dnp", "dnp")) is None
    assert K.resultado(co("ok", None)) is None and K.resultado(None) is None


if __name__ == "__main__":
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_"):
            f()
            print("ok", nombre)
