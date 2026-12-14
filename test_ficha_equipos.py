"""Pruebas de ficha_equipos.py (sin red ni Streamlit real).  Ejecutar:  python test_ficha_equipos.py   (o  pytest)"""
import sys
import types

try:
    import streamlit  # noqa: F401
except ImportError:   # sin Streamlit instalado se usan módulos vacíos: estas pruebas no dibujan nada
    for _m in ("streamlit", "ficha_linea", "nba", "nba_extra", "common"):
        sys.modules.setdefault(_m, types.ModuleType(_m))
    sys.modules["common"]._session = None
    sys.modules["common"].normalizar = lambda x: x
    sys.modules["streamlit"].cache_data = lambda **k: (lambda f: f)

import ficha_equipos as fe  # noqa: E402


def test_estadisticas_mas_de():
    est = fe._estadisticas([100, 110, 120], 105.5, "Más de", "over")
    assert (est.n, est.k, est.pct) == (3, 2, 67)
    assert est.cumple == [False, True, True]
    assert est.margenes == [-5.5, 4.5, 14.5]
    assert est.mu == 110 and est.tendencia is None      # menos de 6 partidos: sin tendencia


def test_estadisticas_menos_de_invierte_el_margen():
    est = fe._estadisticas([100, 110, 120], 105.5, "Menos de", "over")
    assert est.cumple == [True, False, False] and est.direc == -1
    assert est.margenes == [5.5, -4.5, -14.5]


def test_estadisticas_handicap_ignora_el_lado():
    est = fe._estadisticas([-3, 4, 10], 2.5, "Menos de", "handicap")   # umbral = margen necesario para cubrir
    assert est.cumple == [False, True, True] and est.direc == 1


def test_estadisticas_tendencia_y_probabilidad():
    est = fe._estadisticas([100, 101, 99, 100, 120, 125], 110.5, "Más de", "over")
    assert est.tendencia[0] == "↑" and est.prob is not None
    assert fe._estadisticas([100, 100, 100], 99.5, "Más de", "over").prob is None   # sin variación no hay probabilidad


def test_registro_de_mercados_es_coherente():
    claves = [m.clave for m in fe.MERCADOS.values()]
    assert len(claves) == len(set(claves)), "claves repetidas"
    for nombre, m in fe.MERCADOS.items():
        assert m.tipo in ("over", "handicap", "ganador"), nombre
        if m.tipo == "handicap":
            assert m.rango > 0, nombre
        if m.tipo == "ganador":
            assert m.ayuda and m.tag and m.verbo, nombre
    # los alias apuntan a datos que _serie_equipo sí calcula
    assert fe.MERCADOS["Hándicap del 1.er cuarto"].campo == "gq1"
    assert fe.MERCADOS["Hándicap del segundo tiempo"].campo == "gh2"
    assert fe.MERCADOS["Ganador (local o visita)"].campo == "margen"


def test_mercados_pedidos_existen():
    for nombre in ("Total de puntos del segundo tiempo (ambos equipos)", "Puntos del equipo en el primer tiempo",
                   "Puntos del equipo en el segundo tiempo", "Ganador del primer tiempo", "Ganador del segundo tiempo",
                   "Hándicap del primer tiempo", "Hándicap del 4.º cuarto", "Tiros libres intentados", "Rebotes ofensivos"):
        assert nombre in fe.MERCADOS, nombre


def test_stats_de_caja_trae_fta_y_oreb():
    caja = {"equipos": {"1": {"fta": 22, "oreb": 9, "tpm": 10, "fgm": 40, "ftm": 18}}, "cuartos": {"1": [30, 25, 20, 28]}}
    d = fe._stats_de_caja(caja)["1"]
    assert d["fta"] == 22 and d["oreb"] == 9 and d["q4"] == 28 and d["ftp"] == 81.8


def test_la_ficha_de_cada_barra_dice_cumple_sin_el_margen_y_lo_de_cada_tiempo():
    """14 dic 2026: la ficha que sale al pasar el mouse dice «Cumple» / «No cumple» en una pastilla (sin «−0.5 vs la línea») y, en
    fútbol, lo de cada tiempo: una barra partida en proporción y cuánto fue en cada uno. En la NBA, el resultado y las marcas."""
    original, fe._nombre_rival = fe._nombre_rival, lambda g: g["rival"]
    g = {"rival": "Cruz Azul", "sede": "away", "dia": None, "etq": "@ CAZ", "pf": 1, "pc": 2}
    try:
        tip = fe._tip_barra({**g, "tiempos": [6, 5]}, 11, False, -0.5, lambda v: format(v, "g"), 3, 19)
        sin = fe._tip_barra({**g, "tiempos": None}, 11, True, 0.5, str, 3, 19)
        cero = fe._tip_barra({**g, "tiempos": [0, 3]}, 3, True, 0, str, 0, 1)
        nba = fe._tip_barra({**g, "sede": "home", "desc": 0, "bajas": ["Trae Young"], "ot": True}, 110, True, 4.5, str, 3, 19,
                            "Puntos del equipo (más/menos)")
    finally:
        fe._nombre_rival = original
    assert "vs la línea" not in tip and "-0.5" not in tip and "−0.5" not in tip
    assert '<em class="fx-tip-r no">No cumple</em>' in tip and "@ Cruz Azul" in tip and "fx-tip-no" in tip
    assert "Visita" not in tip and "Local" not in tip and 'class="fx-tip-c"' not in tip   # la sede ya la dice la L / V de debajo de la barra
    assert '<i class="t0" style="flex-grow:0.545"></i><i class="t1" style="flex-grow:0.455"></i>' in tip   # 6 y 5 de 11
    assert "<small>1.er tiempo</small><b>6</b>" in tip and "<small>2.º tiempo</small><b>5</b>" in tip
    assert '<i class="t0"' not in cero and '<i class="t1" style="flex-grow:1.000"></i>' in cero        # un tiempo en cero no ocupa barra
    assert "Sin detalle por tiempo" in sin and "fx-tip-meta" not in sin                              # sin fecha ni torneo, sin esa línea
    assert '<em class="fx-tip-r ok">Cumple</em>' in nba and "fx-tip-h" not in nba and "Sin detalle" not in nba and "vs Cruz Azul" in nba
    assert '<span class="fx-tip-res pierde"><span>Perdió · tiempo extra</span><b>1 – 2</b></span>' in nba and 'class="fx-tip-s"' not in nba
    assert '<i class="a">Back-to-back</i><i class="r">Sin Trae Young</i>' in nba                      # mismos colores que los puntos
    assert '<span class="fx-tip-u"><small>Puntos del equipo</small></span>' in nba                    # sin unidad: el nombre del mercado


def test_la_ficha_de_futbol_lleva_torneo_fecha_y_el_marcador_con_escudos_y_goles_esperados():
    """14 dic 2026 (rediseño): cabecera con torneo y fecha («11 dic 2026»), el número con lo que cuenta («11 tiros a puerta · entre los
    dos») y el marcador como en las apps de resultados: escudo, sigla y goles esperados de cada equipo (el local a la izquierda), los
    goles del ganador destacados y cómo terminó (final, prórroga o penales)."""
    import datetime as dt
    original, fe._nombre_rival = fe._nombre_rival, lambda g: g["rival"]
    g = {"rival": "Cruz Azul", "rival_abbr": "CAZ", "rival_logo": "https://a.espncdn.com/caz.png", "sede": "away",
         "dia": dt.date(2026, 12, 11), "pf": 1, "pc": 2, "eq_abbr": "GDL", "eq_logo": "https://a.espncdn.com/gdl.png",
         "xg": 0.823, "xg_riv": 1.758, "unidad": ("tiro a puerta", "tiros a puerta", "entre los dos"), "tiempos": [6, 5],
         "torneo": "Liga MX"}
    try:
        tip = fe._tip_barra(g, 11, False, -0.5, lambda v: format(v, "g"), 9, 10)
        uno = fe._tip_barra({**g, "sede": "home", "xg": None, "torneo": None}, 1, True, 0.5, lambda v: format(v, "g"), 0, 10)
    finally:
        fe._nombre_rival = original
    assert tip.startswith('<span class="fx-tip der fx-tip-no" style="--i:9;--n:10">')
    assert '<span class="fx-tip-meta"><span>Liga MX</span><span>11 dic 2026</span></span>' in tip
    assert '<b class="fx-tip-v">11</b><span class="fx-tip-u"><b>tiros a puerta</b><small>entre los dos</small></span>' in tip
    # de visita: Cruz Azul (local) a la izquierda con su escudo; Guadalajara, el equipo de la tarjeta, a la derecha y resaltado
    assert ('<span class="fx-tip-eq "><span class="fx-tip-esc"><img src="https://a.espncdn.com/caz.png" alt=""></span><b>CAZ</b>'
            '<small>xG <b>1.76</b></small></span>') in tip
    assert ('<span class="fx-tip-eq yo"><span class="fx-tip-esc"><img src="https://a.espncdn.com/gdl.png" alt=""></span><b>GDL</b>'
            '<small>xG <b>0.82</b></small></span>') in tip
    assert '<b class="gana">2</b><i>–</i><b class="pierde">1</b></span><small>Final</small>' in tip
    assert tip.index("fx-tip-h") < tip.index("fx-tip-s")                                 # los tiempos, antes del marcador
    assert "<b>tiro a puerta</b>" in uno and '<b class="pierde">1</b><i>–</i><b class="gana">2</b>' in uno and "xG" not in uno
    assert uno.startswith('<span class="fx-tip izq fx-tip-si" style="--i:0;--n:10">')
    assert '<span class="fx-tip-meta"><span>11 dic 2026</span></span>' in uno                       # sin torneo, solo la fecha
    assert '<b class="empata">1</b><i>–</i><b class="empata">1</b></span><small>Penales</small>' in fe._marcador_tip(
        {**g, "pf": 1, "pc": 1, "penales": True})
    assert "<small>Prórroga</small>" in fe._marcador_tip({**g, "p_pro": 1.0, "pc_pro": 0.0})
    assert "<small>Final</small>" in fe._marcador_tip({**g, "p_pro": float("nan")})
    # 14 dic 2026: en un mercado de un tiempo manda ese tiempo: al medio su marcador; el final y los xG (del partido), aparte
    m1 = fe._marcador_tip({**g, "mitad": 1, "p1": 0, "pc1": 2.0})
    assert 'class="fx-tip-s mitad"' in m1 and "<small>xG" not in m1                           # los xG ya no van bajo cada equipo
    assert '<b class="gana">2</b><i>–</i><b class="pierde">0</b></span><small class="mitad">1.er tiempo</small>' in m1
    assert '<span class="fx-tip-fin"><span>Final <b>2 – 1</b></span><span>xG <b>1.76 – 0.82</b></span></span>' in m1
    assert "Final · penales <b>1 – 1</b>" in fe._marcador_tip({**g, "mitad": 1, "p1": 0, "pc1": 0, "penales": True, "pf": 1, "pc": 1})
    m2 = fe._marcador_tip({**g, "mitad": 2, "p2": 1, "pc2": 0})
    assert '<b class="pierde">0</b><i>–</i><b class="gana">1</b></span><small class="mitad">2.º tiempo</small>' in m2
    sin_mitad = fe._marcador_tip({**g, "mitad": 1})                  # el partido no trae los goles del tiempo: como uno del partido
    assert 'class="fx-tip-s"' in sin_mitad and "<small>Final</small>" in sin_mitad and "fx-tip-fin" not in sin_mitad
    sin_escudo = fe._marcador_tip({**g, "rival_logo": "", "unidad": None})
    assert '<span class="fx-tip-esc vacio" aria-hidden="true"></span><b>CAZ</b>' in sin_escudo      # un círculo guarda el lugar del escudo
    css = fe._CSS_MEJORAS
    assert ":where(.fx-tip)>span{display:block" in css and ".fx-tip>span{" not in css   # sin peso: no pisa el display de cada parte
    assert "brightness" not in css.split(".fx-tip{")[0].split("al pasar el mouse la barra")[1]    # la barra no aclara la ficha


def test_debajo_de_cada_barra_va_l_o_v():
    fila = fe._html_sedes_barras([{"sede": "home"}, {"sede": "away"}, {"sede": "neutral"}], " denso")
    assert fila.startswith('<div class="fx-sd denso"')
    assert ['<span class="l" title="Local"><b>L</b>', '<span class="v" title="Visita"><b>V</b>', '<span class="n" title="Cancha neutral"><b>N</b>'] == \
        [fila[i:fila.index("</span>", i)] for i in [k for k in range(len(fila)) if fila.startswith("<span", k)]]
    assert '.fl-b.loc::before' not in fe._CSS_MEJORAS and '.fx-sd' in fe._CSS_MEJORAS          # ya no va encima de la barra


if __name__ == "__main__":
    pruebas = [f for n, f in sorted(globals().items()) if n.startswith("test_")]
    for f in pruebas:
        f()
        print("ok ", f.__name__)
    print(f"{len(pruebas)} pruebas pasan")
