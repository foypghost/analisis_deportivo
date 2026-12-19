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


def test_en_los_mercados_de_si_o_no_la_ficha_dice_si_o_no():
    """14 dic 2026: en «Ambos anotan o +2.5 goles» y los demás mercados de sí/no la ficha de la barra decía «+1» / «−1». Ahora dice «Sí»
    (verde, se cumplió) o «No» (rojo); en los de «No» («Ambos anotan: No») cumplir es que NO se dio: «No» en verde."""
    import re
    import football_lineas as fl
    original, fe._nombre_rival = fe._nombre_rival, lambda g: g["rival"]
    g = {"rival": "Manchester City", "rival_abbr": "MNC", "sede": "home", "pf": 2, "pc": 2, "eq_abbr": "ARS", "torneo": "Premier League"}
    signo = lambda v: format(v, "+g")   # noqa: E731
    try:
        si = fe._tip_barra(g, 1, True, 1, signo, 3, 10, "Ambos anotan o +2.5 goles", "si")
        no = fe._tip_barra(g, -1, False, -1, signo, 3, 10, "Ambos anotan o +2.5 goles", "si")
        al_reves = fe._tip_barra(g, 1, True, 1, signo, 3, 10, "Ambos anotan: No", "no")
        margen = fe._tip_barra(g, 1, True, 1, signo, 3, 10, "Gana el equipo (1X2)")
        # y la propia barra: «Sí» / «No» en vez de «+1» / «−1» (también lo que lee un lector de pantalla); en 1X2, la diferencia
        from types import SimpleNamespace
        est = SimpleNamespace(lo=-1, hi=1, cumple=[True, False], margenes=[1, -1], escala=1)
        juegos = [{**g, "etq": "vs MNC"}, {**g, "etq": "@ LIV", "sede": "away"}]
        barras = fe._html_barras(juegos, [1, -1], est, 0, True, "Ambos anotan o +2.5 goles", "si")
        barras_no = fe._html_barras(juegos, [1, -1], est, 0, True, "Ambos anotan: No", "no")
        barras_1x2 = fe._html_barras(juegos, [1, -1], est, 0, True, "Gana el equipo (1X2)")
    finally:
        fe._nombre_rival = original
    assert '<b class="fx-tip-v">Sí</b><span class="fx-tip-u"><small>Ambos anotan o +2.5 goles</small>' in si and "fx-tip-si" in si
    assert '<b class="fx-tip-v">No</b>' in no and "fx-tip-no" in no and "+1" not in si + no and "-1" not in no
    assert '<b class="fx-tip-v">No</b><span class="fx-tip-u"><small>Ambos anotan</small>' in al_reves and "fx-tip-si" in al_reves
    assert '<b class="fx-tip-v">+1</b>' in margen                     # la diferencia de goles (1X2) sigue siendo un número
    sin_ficha = [re.sub(r'<span class="fx-tip.*', "", x) for x in barras.split('<div class="fl-b ')[1:]]
    assert [x.split('">', 1)[1][:2] for x in sin_ficha] == ["Sí", "No"] and 'aria-label="vs MNC: Sí"' in barras
    assert 'aria-label="@ LIV: No"' in barras and "+1" not in "".join(sin_ficha) and "-1" not in "".join(sin_ficha)
    assert 'aria-label="vs MNC: No"' in barras_no and 'aria-label="@ LIV: Sí"' in barras_no        # «Ambos anotan: No» cumplido = No
    assert 'aria-label="vs MNC: +1"' in barras_1x2 and 'aria-label="@ LIV: -1"' in barras_1x2
    m = fl.MERCADOS
    assert (m["Ambos anotan o +2.5 goles"].sino, m["Ambos anotan: No"].sino, fl._CON_SI_NO["btts_o25"].sino) == ("si", "no", "no")
    assert m["Total de goles impar"].sino == "si" and m["Gana el equipo (1X2)"].sino == "" and m["Más córners que el rival"].sino == ""


def _tarjeta_de_prueba(mercado, umbral, lado, etiqueta, vals=(1, 3, 1, 4, 2, 4, 2, 2, 6, 5), cosa=("gol", "goles"), **kw):
    original, fe._nombre_rival = fe._nombre_rival, lambda g: g["rival"]
    eq = {"nombre": "Arsenal", "logo": "", "color": "#ef0107"}
    juegos = [{"etq": f"vs R{i}", "rival": f"Rival {i}", "sede": ("home", "away")[i % 2], "x": v, "pf": 1, "pc": 0, "cosa": cosa} for i, v in enumerate(vals)]
    try:
        return fe._tarjeta(eq, juegos, mercado, umbral, lado, etiqueta, **kw)
    finally:
        fe._nombre_rival = original


def _texto(html):
    import re
    from html import unescape
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).replace(" :", ":").replace(" .", ".").replace(" ,", ",").strip()


def test_las_cifras_se_entienden_solas():
    """19 dic 2026: «que el que analice no tenga que buscar en otra aplicación para entender lo que entrega el sistema». Una lectura en
    palabras, lo esencial (ya se cumplió, probabilidad y cuota mínima) y seis cifras con su unidad y qué significan."""
    html = _tarjeta_de_prueba(fe.Mercado("x"), 2.5, "Más de", "Total de goles del partido (más/menos)")
    t = _texto(html)
    assert "Qué dicen los números Total de goles del partido, últimos 10 partidos" in t
    assert "Salen 3.0 goles de media por partido, 0.5 más que la línea de 2.5. Va en subida: 4.3 en los últimos 3 partidos y 2.4 en los 7 anteriores." in t
    assert "Ya se cumplió 50% 5 de 10 partidos" in t
    est = fe._estadisticas([1, 3, 1, 4, 2, 4, 2, 2, 6, 5], 2.5, "Más de", "over")
    assert f"Probabilidad estimada {est.prob}% de más de 2.5 goles Cuota mínima {100 / est.prob:.2f} si tu casa paga menos, no compensa" in t
    assert f"La estimación para el próximo ({est.prob}%) es más alta que las veces que ya se cumplió (50%) porque cuando se cumple es por más margen que cuando falla." in t
    for frase in ("Promedio 3.0 goles por partido", "Promedio reciente 3.3 lo último pesa más", "Frente a la línea +0.5 goles por encima de 2.5",
                  "Tendencia ↑ +1.9 4.3 en los últimos 3, antes 2.4", "Variación ± 1.7 de 1 a 6 goles, según el partido",
                  "Línea pareja 3.5 ahí sería mitad y mitad; 2.5 es más fácil"):
        assert frase in t, frase
    menos = _texto(_tarjeta_de_prueba(fe.Mercado("x"), 2.5, "Menos de", "Total de goles del partido (más/menos)"))
    assert "Frente a la línea +0.5 goles por encima de 2.5" in menos and "3.5 ahí sería mitad y mitad; 2.5 es más difícil" in menos
    assert '<b class="neg">+0.5</b>' in _tarjeta_de_prueba(fe.Mercado("x"), 2.5, "Menos de", "Goles")      # en «Menos de», estar por encima va en contra
    assert html.count('class="eq-g n3"') == 1 and html.count('class="eq-g n6"') == 1                      # filas completas: ningún hueco


def test_handicap_ganador_y_si_o_no_hablan_de_lo_suyo():
    margen = (-1, 2, 0, 1, 3, -2, 1, 2, 1, 0)
    h = _texto(_tarjeta_de_prueba(fe.Mercado("x", "handicap"), 1.5, "Más de", "Hándicap de goles", margen, hand=-1.5))
    assert "Su diferencia media con el rival es de +0.7 goles por partido; con el hándicap de -1.5 queda en -0.8." in h
    assert "de cubrir el -1.5" in h and "Frente al hándicap -0.8 goles, ya sumado el -1.5" in h and "Diferencia media +0.7 goles por partido" in h
    assert "de -2 a +3 goles, según el partido" in h and "Hándicap parejo" in h and "-1.5 es más difícil" in h
    assert "V vs Rival 9 empató" in h and "L vs Rival 0 perdió por 1" in h and "L vs Rival 8 ganó por 1" in h      # en palabras, no «+0 goles»
    assert "diferencia media" in h and "+0.0" not in h and "-0.0" not in h
    g = _texto(_tarjeta_de_prueba(fe.Mercado("x", "ganador"), 0, "Más de", "Gana el equipo (1X2)", margen))
    assert "de ganar" in g and "Racha actual 1 seguido sin cumplirse" in g and "Frente a" not in g and "con ese hándicap sería mitad y mitad" in g
    c = _texto(_tarjeta_de_prueba(fe.Mercado("x", "ganador", tag="MÁS CÓRNERS"), 0, "Más de", "Más córners que el rival", margen, ("córner", "córners")))
    assert "de tener más córners que el rival" in c and "L vs Rival 0 1 córner menos" in c and "V vs Rival 9 igual que el rival" in c
    sino = _texto(_tarjeta_de_prueba(fe.Mercado("x", "ganador", sino="si"), 0, "Más de", "Ambos anotan o +2.5 goles", (-1, 1, -1, 1, 1, 1, 1, 1, 1, 1)))
    assert "Se cumplió en 8 de 10 partidos (80%) y en 5 de los últimos 5. Lleva 7 seguidos cumpliéndose." in sino
    assert "Últimos 5 5 de 5 veces que se cumplió Racha actual 7 seguidos cumpliéndose" in sino and "Tendencia ↑ 100% en los últimos 3, antes 71%" in sino
    assert "Cuota mínima" not in sino and "Promedio" not in sino and "promedio" not in sino                # el promedio de +1 / −1 no dice nada
    assert "La raya" not in sino and "la línea," not in sino                                             # ni hay línea que explicar


def test_local_visita_y_los_fallos_van_en_columnas():
    html = _tarjeta_de_prueba(fe.Mercado("x"), 2.5, "Más de", "Goles", ctx={"hoy": {"etq": "@ MAN", "cuando": "mañana", "desc": 6, "g7": 1, "b2b": False,
                                                                                     "sede": "away", "rival": "Manchester United"}, "bajas": None})
    t = _texto(html)
    assert "se cumplió no se cumplió la línea, 2.5 L de local V de visita" in t                           # qué es cada cosa, bajo las barras
    assert "Local y visita Se cumple más de visita: 80% contra 20%" in t
    assert "De local 1 de 5 se cumplió el 20%, promedio 2.4 goles" in t and "De visita próximo partido 4 de 5 se cumplió el 80%, promedio 3.6 goles" in t
    assert "Cuándo no se cumplió 5 de 10 partidos, del más reciente al más antiguo V vs Rival 7 2 goles L vs Rival 6 2 goles" in t
    assert "L vs Rival 0 1 gol" in t                                                                        # «1 gol», no «1 goles»
    assert "Próximo partido" in t and "Cuándo Mañana de visita contra Manchester United Descanso 6 días desde su último partido Carga 1 partido en los 7 días anteriores" in t
    orden = [t.index(x) for x in ("Qué dicen los números", "Local y visita", "Próximo partido Con", "Bajas y dudas", "Cuándo no se cumplió")]
    assert orden == sorted(orden)                            # las cifras primero y las listas al final: dos equipos lado a lado quedan parejos
    assert "grid-template-rows:subgrid" in fe._CSS_MEJORAS                                               # rótulos, números y notas, a la misma altura


def test_el_rival_va_con_el_mismo_formato_y_visto_desde_el():
    """19 dic 2026: el bloque del rival usaba siglas, repetía el próximo partido y decía «vs» jugando de visita. Ahora: una conclusión, qué se
    midió en palabras, cuatro cifras y sus partidos en que no se dio."""
    def rival(vals, campo="x", **kw):
        return {"nombre": "Man United", "abbr": "MAN", "sede": "home", **kw,
                "juegos": [{"rival": f"Rival {i}", "sede": ("home", "away")[i % 2], campo: v, "pf": 1, "pc": 0} for i, v in enumerate(vals)]}
    fe.CAMPOS_EXTRA.update(x=("x", 1, "comun"), y=("y", -1, "permite"))
    try:
        html = _tarjeta_de_prueba(fe.Mercado("x"), 2.5, "Más de", "Total de goles del partido (más/menos)", rival=rival((3, 4, 5, 2, 3)))
        t = _texto(html)
        eq, est = {"nombre": "Arsenal"}, fe._estadisticas([2, 3, 4, 1], 1.5, "Más de", "handicap")
        h = _texto(" ".join(fe._html_permite(est, fe.Mercado("y", "handicap"), 1.5, "Más de", rival((-2, 0, 3, 5), "y"), "Hándicap de goles", -1.5, ("gol", "goles"), eq["nombre"])))
        pocos = _texto(" ".join(fe._html_permite(est, fe.Mercado("x"), 1.5, "Más de", rival((1, 2)), "Goles")))
    finally:
        del fe.CAMPOS_EXTRA["x"], fe.CAMPOS_EXTRA["y"]
    assert "El rival: Man United A favor Arsenal la cumple en el 50% de sus partidos y los de Man United van en la misma dirección." in t
    assert "En los partidos de Man United salen 3.4 goles de media, y 4 de 5 fueron de más de 2.5." in t
    assert ("Se dio en sus partidos 80% 4 de 5 partidos Promedio 3.4 goles por partido De local 3 de 3 se dio el 100%, así juega el próximo "
            "De visita 1 de 2 se dio el 50%") in t
    assert "Partidos de Man United en que no se dio 1 de 5 partidos, del más reciente al más antiguo V vs Rival 3 2 goles" in t
    assert "MAN" not in t and "Próximo partido" not in t                                                 # ni siglas ni el próximo partido repetido
    # en un hándicap la diferencia se cuenta desde el rival: perdió por 2 = quien lo enfrentó cubrió el -1.5
    assert "Los rivales de Man United habrían cubierto el -1.5 en 1 de 4 partidos." in h and "Diferencia media +1.5 goles por partido" in h
    assert "L vs Rival 2 ganó por 3 V vs Rival 1 empató" in h and "Se contradicen: Arsenal suele cumplirla, pero los de Man United van en contra." in h
    assert pocos == "El rival: Man United No hay datos suficientes de Man United para esta estadística."


def test_dice_por_que_la_estimacion_no_es_lo_mismo_que_el_acierto():
    def por_que(vals, linea, lado="Más de"):
        return fe._por_que(fe._estadisticas(vals, linea, lado, "over"))
    assert "porque lo más reciente va a favor" in por_que([1, 1, 2, 1, 2, 3, 2, 3, 4, 3], 2.5)
    assert "porque cuando se cumple es por más margen que cuando falla" in por_que([9, 2, 8, 2, 9, 2, 2, 8, 2, 9], 2.5)
    assert "porque 10 partidos son pocos para darlo por hecho" in por_que([3, 4, 3, 5, 4, 3, 4, 5, 3, 4], 2.5)
    assert "va en línea con las veces que ya se cumplió (50%)" in por_que([1, 4, 1, 4, 1, 4, 1, 4, 4, 1], 2.5)


def test_la_probabilidad_no_promete_de_mas():
    """Con pocos partidos la distribución normal exagera: se acerca al 50 % según cuántos partidos hay (ver _PRUDENCIA)."""
    vals = [3, 4, 3, 5, 4, 3, 4, 5, 3, 4]
    est = fe._estadisticas(vals, 2.5, "Más de", "over")
    assert 80 <= est.prob <= 90                                                                          # antes decía 97 %
    assert est.prob + fe._estadisticas(vals, 2.5, "Menos de", "over").prob == 100
    assert fe._estadisticas(vals[-5:], 2.5, "Más de", "over").prob < est.prob < fe._estadisticas(vals * 2, 2.5, "Más de", "over").prob


def test_bajas_de_un_equipo_de_las_fuentes_al_dia():
    """14 dic 2026: Líneas decía «ESPN no reporta lesionados» con Saka y Zubimendi lesionados. Ahora junta el Fantasy oficial de la
    Premier (al momento, con el % de que juegue cada duda), la página del equipo en FotMob y ESPN, sin repetir jugadores, y la tarjeta
    dice de dónde salen."""
    import football_bajas as fb
    fpl = {"equipos": {1: "Arsenal", 2: "Man City"}, "jugadores": [
        {"id": 7, "team": 1, "first_name": "Bukayo", "second_name": "Saka", "web_name": "Saka", "known_name": None, "status": "i",
         "news": "Thigh injury - Expected back 27 Dec", "chance_of_playing_next_round": 0},
        {"id": 36, "team": 1, "first_name": "Martín", "second_name": "Zubimendi", "web_name": "Zubimendi", "known_name": None, "status": "d",
         "news": "Hamstring injury - 75% chance of playing", "chance_of_playing_next_round": 75},
        {"id": 11, "team": 1, "first_name": "Gabriel", "second_name": "Martinelli", "web_name": "Martinelli", "known_name": None,
         "status": "u", "news": "Has joined Al Hilal permanently", "chance_of_playing_next_round": 0},       # se fue: no es baja
        {"id": 50, "team": 2, "first_name": "Mateo", "second_name": "Kovačić", "web_name": "Kovačić", "known_name": None, "status": "d",
         "news": "Unspecified injury - 75% chance of playing", "chance_of_playing_next_round": 75}]}
    fotmob = [fb._ausente({"id": 1, "name": "Bukayo Saka", "unavailability": {"type": "injury", "expectedReturn": "Late December 2026"}}),
              fb._ausente({"id": 2, "name": "Ben White", "unavailability": {"type": "injury", "expectedReturn": "Early January 2027"}})]
    antes = fb._fpl, fb._ausentes_equipo
    fb._fpl, fb._ausentes_equipo = (lambda: fpl), (lambda equipo: fotmob)
    try:
        lista, fuentes = fb.del_equipo(["Arsenal"], "eng.1", 9825, [])
        city, _ = fb.del_equipo(["Man City", "Manchester City"], "eng.1", None, None)
        liga, fuentes_liga = fb.del_equipo(["Real Madrid"], "esp.1", 8633, None)
        nada = fb.del_equipo(["Real Madrid"], "esp.1", None, None)
    finally:
        fb._fpl, fb._ausentes_equipo = antes
    assert fuentes == ("Fantasy Premier League", "FotMob", "ESPN")
    assert [(b["Jugador"], b["Estado"], b["Etiqueta"]) for b in lista] == [
        ("Bukayo Saka", "Out", "baja, vuelve el 27 dic"), ("Martín Zubimendi", "Questionable", "duda, 75 % de jugar"),
        ("Ben White", "Out", "baja, vuelve a principios de enero")]                     # Saka de FotMob no se repite
    assert lista[0]["Lesión"].startswith("Lesión (muslo) · Thigh injury") and "isquiotibiales" in lista[1]["Lesión"]
    assert [b["Jugador"] for b in city] == ["Mateo Kovačić"]                            # «Man City» del Fantasy, por su alias
    assert fuentes_liga == ("FotMob",) and len(liga) == 2 and nada == (None, ())        # fuera de la Premier, solo FotMob
    assert fb._con_etiqueta({"Jugador": "X", "Estado": "Day-To-Day", "Lesión": "Ankle"})["Etiqueta"] == "duda"   # las de ESPN
    hoy = fe._html_bajas({"hoy": None, "bajas": lista, "fuentes": fuentes}, [])
    assert "<b>Bukayo Saka</b><em>baja, vuelve el 27 dic</em>" in hoy and 'class="eq-f duda"' in hoy
    assert "2 no juegan y 1 en duda, según Fantasy Premier League, FotMob y ESPN" in hoy
    assert "en duda, día a día" in fe._html_bajas({"hoy": None, "bajas": [{"Jugador": "X", "Estado": "Day-To-Day"}]}, [])     # la NBA, en español
    assert "Sin lesionados ni sancionados según FotMob." in fe._html_bajas({"hoy": None, "bajas": [], "fuentes": ("FotMob",)}, [])
    assert "Sin lesionados ni sancionados según ESPN." in fe._html_bajas({"hoy": None, "bajas": []}, [])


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
