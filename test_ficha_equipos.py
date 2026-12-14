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


def test_las_cifras_dicen_de_que_son():
    """14 dic 2026: los recuadros de cifras (promedio, ponderado, tendencia…) no decían de qué eran. Ahora llevan un título con el mercado
    y la ventana, y bajo cada cifra una línea corta con qué es. En los de sí/no, cifras que sirven (últimos 5, racha, ponderado en %,
    tendencia) en vez del promedio de una serie de +1 / −1; y sin el «· −1» en los rivales ni el «promedio +0.6» en local/visita."""
    original, fe._nombre_rival = fe._nombre_rival, lambda g: g["rival"]
    eq = {"nombre": "Arsenal", "logo": "", "color": "#ef0107"}
    sedes = ["home", "away"] * 5
    juegos = [{"etq": f"vs R{i}", "rival": f"Rival {i}", "sede": s, "x": v, "goles": t, "pf": t, "pc": 0}
              for i, (s, v, t) in enumerate(zip(sedes, [-1, 1, -1, 1, 1, 1, 1, 1, 1, 1], [1, 3, 1, 4, 2, 4, 2, 2, 6, 5]))]
    try:
        sino = fe._tarjeta(eq, juegos, fe.Mercado("x", "ganador", sino="si"), 0, "Más de", "Ambos anotan o +2.5 goles")
        total = fe._tarjeta(eq, juegos, fe.Mercado("goles"), 2.5, "Más de", "Total de goles del partido (más/menos)")
    finally:
        fe._nombre_rival = original
    assert '<div class="fl-sub">Cifras · Ambos anotan o +2.5 goles · últimos 10 partidos</div>' in sino
    assert '<div class="fl-sub">Cifras · Total de goles del partido · últimos 10 partidos</div>' in total
    assert "<small>Últimos 5</small><b class=\"pos\">5 de 5</b><em>veces que se cumplió</em>" in sino
    assert "<small>Racha actual</small><b class=\"pos\">7 seguidas</b><em>cumpliéndose</em>" in sino
    assert "<small>Tendencia</small><b class=\"\">↑ 100%</b><em>últimos 3 · antes 71%</em>" in sino
    assert "Margen medio" not in sino and "Línea justa" not in sino and "promedio +" not in sino and "· -1" not in sino
    assert "se cumplió 3 de 5" in sino                                        # local/visita, sin el promedio de +1 / −1
    assert "<em>por partido</em>" in total and "<em>de más de 2.5</em>" in total and "<em>por partido, sobre o bajo línea 2.5</em>" in total
    assert "@ Rival 7 · 2</span>" in total and "20% · promedio 2.4" in total    # en los de número, el valor y el promedio siguen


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
    hoy = fe._html_hoy({"hoy": None, "bajas": lista, "fuentes": fuentes}, [])
    assert "Bukayo Saka · baja, vuelve el 27 dic</span>" in hoy and 'class="chip dud"' in hoy
    assert '<small class="fl-fuente">Según Fantasy Premier League, FotMob y ESPN</small>' in hoy
    assert "sin lesionados ni sancionados según FotMob." in fe._html_hoy({"hoy": None, "bajas": [], "fuentes": ("FotMob",)}, [])
    assert "ESPN no reporta lesionados." in fe._html_hoy({"hoy": None, "bajas": []}, [])          # la NBA, como siempre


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
