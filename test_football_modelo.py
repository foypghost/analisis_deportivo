"""Pruebas del modelo de fútbol (football_modelo y las líneas de football_analisis), sin red.

Ejecutar:  python test_football_modelo.py  (o con pytest)."""
import pandas as pd

import football_analisis as fa
import football_modelo as fm

LIGA = {"Amarillas": 2.1, "Faltas": 12.0, "Corners": 5.0, "Tiros": 12.5, "TP": 4.4, "arbitros": {"Duro": 0.2}}


def _filas(n=20, am=2, co=5, gf=1, gc=1):
    return [{"Date": pd.Timestamp("2026-08-01") + pd.Timedelta(days=7 * i), "Condicion": "Local" if i % 2 else "Visita", "Rival": "X",
             "GF": gf, "GC": gc, "Amarillas": am, "AmarillasRival": am, "Faltas": 12, "FaltasRival": 12, "Corners": co, "CornersRival": co,
             "Tiros": 12, "TirosRival": 13, "TP": 4, "TPRival": 5} for i in range(n)]


def _pr(ll=1.5, lv=1.1, **k):
    pr = {"m": fa._matriz(ll, lv), "total": ll + lv, "margen": ll - lv, "ll": ll, "lv": lv, "rl": "AAA", "rv": "BBB", "h_l": _filas(),
          "h_v": _filas(), "h2h": [], "liga_ct": LIGA, "derbi": False}
    return fa.anclar({**pr, **k}, {})


def test_probabilidades_coherentes():
    for k in fm._CONTEO:
        p = [fm.prob_mas(k, 9.0, x) for x in (4.5, 8.5, 12.5)]
        assert 1 > p[0] > p[1] > p[2] > 0
    assert abs(fm.prob_mas("faltas", 24.0, 0.5) - 1) < 1e-6


def test_el_contexto_mueve_las_tarjetas():
    def n(**k):
        return fm.conteo_esperado("tarjetas", _filas(), _filas(), LIGA, k.pop("margen", 0.5), 2.6, **k)
    assert n(derbi=True) > n() > n(margen=2.0)                                  # más en un derbi, menos en un partido desigual
    assert n(arbitro=0.2) > n() > n(arbitro=-0.2)
    assert fm.conteo_esperado("tarjetas", _filas(am=3), _filas(am=3), LIGA) > fm.conteo_esperado("tarjetas", _filas(am=1), _filas(am=1), LIGA)
    assert fm.conteo_esperado("corners", _filas(), _filas(), {"arbitros": {}}) is None      # liga sin ese dato


def test_los_picks_cumplen_el_minimo():
    for ll, lv in ((1.3, 1.2), (2.4, 0.7), (0.8, 1.9)):
        pr = _pr(ll, lv)
        picks = [fa.linea_conteo(pr, k) for k in fa._CONTEOS]
        picks = [a for a in picks if a["es_pick"]] + [a for a in (fa.picks_partido(pr, "AAA", "BBB")[0],) if a]
        tipo, a = fa.pick_total(pr, 2.5)
        picks += [a] if tipo == "pick" else []
        assert picks
        for a in picks:
            assert fa._llega(a["p"]) and round(a["cuota"], 2) >= fa._CUOTA_MIN


def test_la_linea_mostrada_no_salta_por_centimos():
    """Al Nassr - Al Qadsiah: con 10.35 córners esperados salía «Más de 7.5» y con 10.45, «Menos de 12.5»."""
    real, vistas = fm.conteo_esperado, {}

    def linea(esperado, **k):
        fm.conteo_esperado = lambda *a, **kw: esperado
        try:
            a = fa.linea_conteo(_pr(**k), "corners")
        finally:
            fm.conteo_esperado = real
        return a["mas"], a["v"]
    assert linea(10.35) == (True, 7.5) and linea(10.45) == (False, 12.5)            # sin memoria, salta
    assert [linea(x, vistas=vistas) for x in (10.35, 10.45, 10.60, 10.30)] == [(True, 7.5)] * 4
    assert linea(12.5, vistas=vistas) != (True, 7.5)                                # el pronóstico cambió de verdad


def test_el_historial_no_cambia_el_porcentaje():
    a, b = _pr(), _pr(h_l=_filas(gf=5), h_v=_filas(gf=5))
    assert fa.picks_partido(a, "AAA", "BBB")[0]["p"] == fa.picks_partido(b, "AAA", "BBB")[0]["p"]


def test_arbitro_en_la_tarjeta():
    sin, con = fa.linea_conteo(_pr(), "tarjetas"), fa.linea_conteo(_pr(arbitro="Duro"), "tarjetas")
    assert con["esperado"] > sin["esperado"]
    assert any(f[0] == "Árbitro: Duro" and "más tarjetas" in f[1] for f in con["filas"])


def test_jugadores():
    racha = [2, 3, 2, 2, 3, 2, 2, 2]
    p = fm.prob_jugador("tiros", racha, "Defensa", 1.5)
    assert p < fm.prob_jugador("tiros", racha, "Delantero", 1.5) < 0.9          # 8 de 8 no es una certeza, y menos en un defensa
    assert fm.prob_jugador("tiros", racha, "Delantero", 1.5, fijo=0.5) < fm.prob_jugador("tiros", racha, "Delantero", 1.5)
    assert fm.prob_jugador("paradas", racha, "Delantero", 1.5) is None and fm.prob_jugador("tiros", racha, "Portero", 0.5) is None
    assert fm.factor_rival("tiros", [20] * 12) > 1 > fm.factor_rival("tiros", [8] * 12)


def test_la_copia_diaria_de_lineas_se_puede_escribir():
    import football_proximos as fp
    eq = {"nombre": "Colo Colo", "abbr": "CC", "logo": "", "id": "1"}
    fila = {"liga": "Primera", "espn": "chi.1", "hora": pd.Timestamp("2026-12-04 20:00", tz="UTC"), "x": None, "t": None,
            "p": {"id": "9", "local": eq, "visita": {**eq, "nombre": "Cobresal", "id": "2"}}, "sim": None,
            "m": {k: {"mas": 0.6, "menos": 0.4} for k in (*fp._CONTEO_DIA, "g1", "g2")}}
    csv = fp._lineas_csv([fila])
    assert "% Más de 9.5 córners" in csv and "60" in csv and "Cobresal" in csv
    assert "Más mercados" in fp._lineas_pagina("2026-12-04", [fila])


if __name__ == "__main__":
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_"):
            f()
            print("ok", nombre)
