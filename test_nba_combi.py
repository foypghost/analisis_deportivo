"""Pruebas de nba_combi, sin red. Ejecutar:  python test_nba_combi.py  (o con pytest)."""
import nba_combi as K

VENTAJAS = [{"tipo": "hand", "ab": "AAA", "v": v, "p": p, "cuota": c} for v, p, c in ((8.5, 0.74, 1.30), (11.5, 0.81, 1.20), (13.5, 0.85, 1.16),
                                                                                  (20.5, 0.93, 1.04))]
TOTALES = [{"tipo": "total", "mas": True, "v": v, "p": p, "cuota": c} for v, p, c in ((215.5, 0.79, 1.22), (212.5, 0.83, 1.17), (200.5, 0.95, 1.02))]


def test_cuota_total_y_una_linea_de_cada():
    r = K.armar(VENTAJAS, TOTALES)
    assert K.CUOTA_MIN <= r["cuota"] <= K.CUOTA_MAX
    assert [x["tipo"] for x in r["patas"]] == ["hand", "total"]
    assert (r["patas"][0]["v"], r["patas"][1]["v"]) == (13.5, 212.5)             # la más probable de las que cumplen


def test_sin_lineas_no_hay_combinada():
    assert K.armar([], TOTALES) is None and K.armar(VENTAJAS, []) is None
    assert K.armar(VENTAJAS[-1:], TOTALES) is None                               # paga tan poco que la casa no la ofrece


def test_resolver():
    def res(pl, pv, ab="AAA", mas=True):
        co = {"cuota": 1.36, "patas": [{"tipo": "hand", "ab": ab, "v": 13.5, "cuota": 1.16}, {"tipo": "total", "mas": mas, "v": 212.5, "cuota": 1.17}]}
        K.resolver(co, pl, pv, "AAA")
        return [x["res"] for x in co["patas"]], K.resultado(co)
    assert res(100, 113) == (["ok", "ok"], (True, 1.36))
    assert res(100, 114) == (["no", "ok"], (False, 1.36))
    assert res(114, 100, ab="BBB") == (["no", "ok"], (False, 1.36))              # la ventaja es de la visita
    assert res(100, 113, mas=False)[0] == ["ok", "no"]
    K.resolver(None, 100, 90, "AAA")


def test_resultado_de_las_guardadas_con_jugadores():
    def co(*res):
        return {"cuota": 1.44, "jug": [{"res": x, "cuota": 1.2} for x in res]}
    assert K.resultado(co("ok", "ok")) == (True, 1.44)
    assert K.resultado(co("ok", "no")) == (False, 1.44)
    assert K.resultado(co("ok", "dnp")) == (True, 1.2)          # quien no juega se anula y la cuota baja
    assert K.resultado(co("dnp", "dnp")) is None
    assert K.resultado(co("ok", None)) is None and K.resultado(None) is None


if __name__ == "__main__":
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_"):
            f()
            print("ok", nombre)
