"""Pruebas del modelo de fútbol (football_modelo y las líneas de football_analisis), sin red.

Ejecutar:  python test_football_modelo.py  (o con pytest)."""
import re

import pandas as pd

import football_analisis as fa
import football_modelo as fm

LIGA = {"Tarjetas": 2.2, "Faltas": 12.0, "Corners": 5.0, "Tiros": 12.5, "TP": 4.4, "arbitros": {"Duro": 0.2}}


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


def test_los_goles_esperados_no_exageran():
    def total(goles):      # A y B, con partidos de muchos goles en una liga de 2.5
        filas = [{"Equipo": e, "Date": pd.Timestamp("2026-08-01") + pd.Timedelta(days=i), "GF": g, "GC": g, "Condicion": "Local" if i % 2 else "Visita"}
                 for e, g in (("A", goles), ("B", goles), *[(f"E{k}", 1.25) for k in range(18)]) for i in range(20)]
        return sum(fm.goles_esperados(pd.DataFrame(filas), "A", "B")[:2])
    assert 1.5 < total(0.5) < total(1.25) < total(2.5) < 4.5      # en sus partidos hay 1, 2.5 y 5 goles


def test_el_contexto_mueve_las_tarjetas():
    def n(**k):
        return fm.conteo_esperado("tarjetas", _filas(), _filas(), LIGA, k.pop("margen", 0.5), 2.6, **k)
    assert n(derbi=True) > n() > n(margen=2.0)                                  # más en un derbi, menos en un partido desigual
    assert n(arbitro=0.2) > n() > n(arbitro=-0.2)
    assert fm.conteo_esperado("tarjetas", _filas(am=3), _filas(am=3), LIGA) > fm.conteo_esperado("tarjetas", _filas(am=1), _filas(am=1), LIGA)
    assert fm.conteo_esperado("corners", _filas(), _filas(), {"arbitros": {}}) is None      # liga sin ese dato


def test_los_picks_pagan_dentro_del_rango():
    """Todos los picks (tarjetas, córners, goles, goles de un equipo y ambos anotan) pagan entre 1.37 y 1.55 y llegan al 60 %."""
    vistos = 0
    for ll, lv in ((1.3, 1.2), (2.4, 0.7), (0.8, 1.9), (1.6, 1.4), (1.9, 0.9)):
        pr = _pr(ll, lv)
        picks = [fa.linea_conteo(pr, k) for k in fa._CONTEOS]
        picks = [a for a in picks if a["es_pick"]] + [a for a in (fa.pick_equipo(pr),) if a] + [a for a in (fa.pick_ambos(pr),) if a["es_pick"]]
        a, motivo = fa.pick_total(pr)
        picks += [] if motivo else [a]
        vistos += len(picks)
        for a in picks:
            assert fa._llega(a["p"]) and fa._CUOTA_MIN <= round(a["cuota"], 2) <= fa._CUOTA_MAX
            assert a["etq"] in (("Alta", "alta"), ("Media", "media"))      # alta desde el 66 %, media desde el 60 %
    assert vistos >= 10


def test_sin_linea_dentro_del_rango_se_ve_la_mas_cercana_sin_pick():
    """El recuadro de goles nunca queda vacío: sin ninguna línea que pague entre 1.37 y 1.55, se muestra la que más se acerca, sin pick."""
    for total in (2.2, 2.6, 3.0, 3.4, 3.8, 4.5):
        pr = _pr(total / 2 + .3, total / 2 - .3)
        a, motivo = fa.pick_total(pr)
        assert a is not None
        en_rango = fa._CUOTA_MIN <= round(a["cuota"], 2) <= fa._CUOTA_MAX
        assert (motivo == "") == (en_rango and fa._llega(a["p"]))
        if motivo:
            assert motivo == fa._SIN_PICK and "1.37 y 1.55" in motivo


def test_se_elige_la_mas_probable_de_las_que_pagan_en_el_rango():
    def ops(p):      # «Más de 7.5» con probabilidad p; un escalón más fácil (paga 1.25: fuera); al otro lado, una que paga 1.53
        return [{"mas": mas, "v": v, "p": q, "cuota": 1 / (q * 1.05)} for mas, v, q in ((True, 7.5, p), (True, 6.5, .76), (False, 12.5, .623))]
    assert fa._elegir({}, "corners", ops(.68))["v"] == 7.5           # paga 1.40: la más probable dentro del rango
    assert fa._elegir({}, "corners", ops(.72))["v"] == 12.5          # paga 1.32: queda fuera y se elige la otra
    assert fa._elegir({}, "corners", [o for o in ops(.72) if o["v"] != 12.5]) is None     # ninguna dentro: sin pick
    vistas = {}
    assert [fa._elegir({"vistas": vistas}, "corners", ops(p))["v"] for p in (.66, .615)] == [7.5, 7.5]   # la ya mostrada se mantiene
    assert fa._elegir({}, "corners", ops(.615))["v"] == 12.5                                             # sin nada mostrado, la más probable


def test_goles_de_un_equipo():
    pr = _pr(2.2, 0.7)
    a = fa.pick_equipo(pr)
    esperada = fa._p_equipo(pr["m"], a["v"], a["eq"] == "AAA")
    assert abs(a["p"] - (esperada if a["mas"] else 1 - esperada)) < 1e-9
    assert abs(fa._p_equipo(pr["m"], 0.5, False) - (1 - fa.math.exp(-0.7))) < 1e-3
    assert fa._explica({"eq": "AAA", "v": 1.5, "mas": True}) == "Se cumple si AAA marca 2 goles o más"
    assert fa._explica({"eq": "AAA", "v": 1.5, "mas": False}) == "Se cumple si AAA marca 1 gol o menos"
    assert fa._explica({"eq": "AAA", "v": 0.5, "mas": False}) == "Se cumple si AAA no marca"


def test_la_linea_mostrada_no_salta_por_centimos():
    """Al Nassr - Al Qadsiah: con una décima más de córners esperados pasaba de «Más de…» a «Menos de…»."""
    real, vistas = fm.conteo_esperado, {}

    def linea(esperado, **k):
        fm.conteo_esperado = lambda *a, **kw: esperado
        try:
            a = fa.linea_conteo(_pr(**k), "corners")
        finally:
            fm.conteo_esperado = real
        return a["mas"], a["v"]
    assert linea(10.15) == (False, 11.5) and linea(10.2) == (True, 8.5)             # sin memoria, salta
    assert [linea(x, vistas=vistas) for x in (10.15, 10.2, 10.3, 10.1)] == [(False, 11.5)] * 4
    assert linea(12.5, vistas=vistas) != (False, 11.5)                              # el pronóstico cambió de verdad


def test_el_historial_no_cambia_el_porcentaje():
    a, b = _pr(1.3, 1.2), _pr(1.3, 1.2, h_l=_filas(gf=5), h_v=_filas(gf=5))
    assert fa.pick_equipo(a)["p"] == fa.pick_equipo(b)["p"]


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


def test_con_la_alineacion_oficial_solo_cuentan_los_titulares():
    import football_proximos as fp
    df = pd.DataFrame([{"jid": j, "jugador": j, "evento": str(i), "fecha": i, "propio": True, "titular": j != "c" or i < 7, "grupo": "Delantero",
                        "tiros": 3, "tp": 0, "faltas": 0, "faltas_rec": 0, "paradas": 0, "goles": 0, "asist": 0} for i in range(10) for j in "abc"])

    def quienes(**k):
        return {c["k"] for c in fp._picks_equipo(df, [{"jid": "b", "Jugador": "b", "Estado": "Out"}], {}, **k)}
    assert quienes() == {"a"}                              # b es baja y c no viene siendo titular
    assert quienes(once={"b", "c"}) == {"b", "c"}          # la alineación manda


def test_las_lineas_de_jugadores_vienen_en_racha():
    import football_cuotas_jug as cj
    import football_proximos as fp

    def item(mercado, jid, cuota, minimo=None):
        return {"type": {"name": mercado}, "athlete": {"$ref": f"http://x/athletes/{jid}?lang=en"},
                "current": {"over": {"decimal": cuota}, **({"target": {"value": minimo}} if minimo else {})}}
    lineas = cj.leer([item("Shots Milestones", 1, 1.2, 2.0), item("Fouls Milestones", 1, 1.3, 1.0), item("Anytime Goalscorer", 1, 2.5),
                      item("Shots Milestones", 2, 1.2, 1.0), item("Correct Score", 1, 9.0), {"type": {"name": "Shots Milestones"}}])
    assert lineas == {"1": {"tiros": {1.5: 1.2}, "faltas_rec": {0.5: 1.3}, "goles": {0.5: 2.5}}, "2": {"tiros": {0.5: 1.2}}}
    df = pd.DataFrame([{"jid": j, "jugador": j, "evento": str(i), "fecha": i, "propio": True, "titular": True, "grupo": "Delantero",
                        "tiros": 3 if j == "1" or i < 8 else 0, "tp": 0, "faltas": 0, "faltas_rec": i % 2, "paradas": 0, "goles": 0, "asist": 0}
                       for i in range(10) for j in "12"])
    picks = fp._picks_equipo(df, [], {}, lineas=lineas)
    assert [(c["k"], c["stat"], c["linea"], c["cuota"], c["racha"]) for c in picks] == [("1", "tiros", 1.5, 1.2, 10)]     # el 2 cortó la racha
    assert {c["linea"] for c in fp._picks_equipo(df, [], {})} == {1.5}              # sin la casa: la línea habitual más alta que cumple


def test_alineacion_oficial_de_espn():
    import football_proximos as fp
    def js(n):
        return {"rosters": [{"team": {"id": t}, "roster": [{"starter": i < n, "athlete": {"id": i}} for i in range(20)]} for t in (1, 2)]}
    original, ahora, pedidos = fp.get_json, pd.Timestamp.now(tz="UTC"), []
    p = {"id": "9", "estado": "pre", "fecha": str(ahora + pd.Timedelta(minutes=40))}
    try:
        fp.get_json = lambda *a, **k: pedidos.append(1) or js(11)
        assert {k: len(v) for k, v in fp._titulares(p).items()} == {"1": 11, "2": 11}
        assert fp._titulares({**p, "fecha": str(ahora + pd.Timedelta(hours=5))}) == {} and len(pedidos) == 1     # aún no sale: no se pide
        fp.get_json = lambda *a, **k: js(0)
        assert fp._titulares(p) == {}
    finally:
        fp.get_json = original


def test_las_estadisticas_a_cero_de_espn_son_sin_dato():
    """Ligas como la 5.ª inglesa: «0 córners», «0 faltas» y los goles contados como remates."""
    import football_espn as fe
    def partido(**st):
        def lado(casa, goles):
            return {"homeAway": casa, "score": str(goles), "team": {"id": casa, "displayName": casa},
                    "statistics": [{"name": k, "displayValue": str(v)} for k, v in st.items()]}
        return fe._partidos_de({"events": [{"id": 1, "date": "2026-12-01T20:00Z", "competitions": [
            {"status": {"type": {"completed": True}}, "competitors": [lado("home", 2), lado("away", 1)]}]}]}, "europea")[0]
    malo, bueno = partido(totalShots=2, shotsOnTarget=2, wonCorners=0, foulsCommitted=0), partido(totalShots=12, wonCorners=5, foulsCommitted=9)
    assert pd.isna(malo["HS"]) and pd.isna(malo["HC"]) and malo["FTHG"] == 2 and bueno["HS"] == 12 and bueno["HC"] == 5


def _carta(quien, eq, roja=False):
    return {"team": {"id": eq}, "type": {"text": "Red Card" if roja else "Yellow Card"}, "yellowCard": not roja, "redCard": roja,
            "athletesInvolved": [{"displayName": quien}] if quien else []}


def test_tarjetas_de_los_eventos_de_espn():
    import football_espn as fe
    t = fe.tarjetas_de([_carta("A", "1"), _carta("A", "1", True), _carta("B", "1", True), _carta("C", "2"), _carta("", "2"),
                        {"scoringPlay": True, "team": {"id": "2"}}])
    assert t == {"1": [2, 2], "2": [1, 0]}        # A: doble amarilla (2 amarillas y la roja); B: roja directa; la del técnico no cuenta
    assert fe.tarjetas_de([_carta("", "1"), _carta("", "2", True)]) == {"1": [1, 0], "2": [0, 1]}      # sin nombres: se cuentan todas
    assert fe.tarjetas_de([{"scoringPlay": True}]) is None and fe.tarjetas_de(None) is None


def test_las_tarjetas_del_equipo_salen_de_los_eventos():
    """La estadística de ESPN no cuenta las amarillas del expulsado por doble amarilla (PSG: decía 1 amarilla y 1 roja; fueron 3 y 1)."""
    import football_espn as fe
    import football_recientes as fr
    det = [_carta("Sigur", "home"), _carta("Mayulu", "away"), _carta("Mayulu", "away", True), _carta("Diallo", "home"), _carta("Beraldo", "away")]

    def lado(casa, am, ro):
        st = {"totalShots": 10, "wonCorners": 4, "foulsCommitted": 10, "yellowCards": am, "redCards": ro}
        return {"homeAway": casa, "score": "1", "team": {"id": casa, "displayName": casa}, "statistics": [{"name": k, "displayValue": str(v)} for k, v in st.items()]}
    fila = fe._partidos_de({"events": [{"id": 1, "date": "2026-12-04T20:00Z", "competitions": [
        {"status": {"type": {"completed": True}}, "competitors": [lado("home", 2, 0), lado("away", 1, 1)], "details": det}]}]}, "europea")[0]
    assert (fila["HY"], fila["HR"], fila["AY"], fila["AR"]) == (2, 0, 3, 1)
    # el resumen trae las tarjetas en las jugadas clave, con el jugador en «participants» (y su «details» solo trae goles y rojas)
    claves = [{"type": x["type"], "team": x["team"], "participants": [{"athlete": a} for a in x["athletesInvolved"]]} for x in det]

    def resumen(eventos, am_local=2):
        return {"header": {"competitions": [{"details": [{"redCard": True, "team": {"id": "away"}}]}]}, "keyEvents": eventos,
                "boxscore": {"teams": [{"team": {"id": t}, "statistics": [{"name": "yellowCards", "value": y}, {"name": "redCards", "value": r},
                                                                         {"name": "wonCorners", "value": 5}, {"name": "foulsCommitted", "value": 9}]}
                                       for t, y, r in (("home", am_local, 0), ("away", 1, 1))]}}
    st = fr._leer_stats(resumen(claves))
    assert (st["away"]["Amarillas"], st["away"]["Rojas"], st["home"]["Amarillas"]) == (3, 1, 2)
    st = fr._leer_stats(resumen(claves[:2], am_local=4))         # a las jugadas les faltan tarjetas: queda la estadística
    assert (st["away"]["Amarillas"], st["home"]["Amarillas"]) == (1, 4)


def test_tiros_a_puerta_y_corners_por_tiempo_de_la_narracion():
    """14 dic 2026: la narración de ESPN nombra al equipo sin su número; los tiros a puerta de cada tiempo son los atajados más los goles
    (sin autogoles) y solo valen si suman lo mismo que la estadística oficial."""
    import football_lineas as fl
    import football_recientes as fr

    def jugada(tipo, equipo, tiempo):
        return {"play": {"type": {"type": tipo}, "team": {"displayName": equipo}, "period": {"number": tiempo}}}
    narracion = ([jugada("shot-on-target", "Cruz Azul", 1)] * 3 + [jugada("goal---header", "Cruz Azul", 1), jugada("own-goal", "Cruz Azul", 2)]
                 + [jugada("shot-on-target", "Cruz Azul", 2)] * 4 + [jugada("shot-on-target", "Guadalajara", 1), jugada("goal", "Guadalajara", 1),
                 jugada("penalty---scored", "Guadalajara", 2), jugada("shot-off-target", "Guadalajara", 2), jugada("corner-awarded", "Guadalajara", 2)])

    def resumen(tp_caz):
        return {"commentary": narracion, "boxscore": {"teams": [
            {"team": {"id": i, "displayName": n}, "statistics": [{"name": "shotsOnTarget", "value": tp}, {"name": "wonCorners", "value": c},
                                                                 {"name": "foulsCommitted", "value": 9}]}
            for i, n, tp, c in (("218", "Cruz Azul", tp_caz, 0), ("219", "Guadalajara", 3, 1))]}}
    st = fr._leer_stats(resumen(8))
    assert (st["218"]["TP1T"], st["218"]["TP2T"], st["219"]["TP1T"], st["219"]["TP2T"]) == (4, 4, 2, 1)
    assert (st["219"]["Corners1T"], st["219"]["Corners2T"]) == (0, 1)            # también los córners, reconocidos por el nombre
    assert "TP1T" not in fr._leer_stats(resumen(9))["218"]                        # a la narración le falta un tiro: sin dato por tiempo
    serie = [{"tp_1t": 4.0, "tp_2t": 4.0, "tp_1t_riv": 2.0, "tp_2t_riv": 1.0}, {"tp_1t": 3.0}]
    assert [g["tiempos"] for g in fl._con_tiempos(serie, "tp_tot")] == [[6, 5], None]
    assert [g["tiempos"] for g in fl._con_tiempos(serie, "tp")] == [[4, 4], None]
    assert fl._con_tiempos(serie, "faltas") is serie                              # las faltas no se miden por tiempo
    assert fl._con_tiempos(serie[1:], "tp") == serie[1:] and "tiempos" not in fl._con_tiempos(serie[1:], "tp")[0]   # ninguno lo trae


def test_goles_esperados_y_lo_que_cuenta_cada_barra():
    """14 dic 2026: los goles esperados (xG) de los dos equipos salen de una sola petición (los del equipo y los que concedió) y cada
    barra sabe qué cuenta («tiros a puerta · entre los dos»), con el escudo y la sigla del equipo de la tarjeta para el marcador."""
    import ficha_equipos as fe
    import football_lineas as fl
    import football_recientes as fr
    js = {"splits": {"categories": [{"name": "goalKeeping", "stats": [{"name": "expectedGoalsConceded", "value": 0.823}]},
                                    {"name": "offensive", "stats": [{"name": "expectedGoals", "value": 1.758}, {"name": "shotsOnTarget", "value": 8}]}]}}
    assert fr._leer_xg(js, "218", "219") == {"218": 1.76, "219": 0.82}
    assert fr._leer_xg({"splits": {"categories": []}}, "218", "219") == {} and fr._leer_xg(None, "1", "2") == {}
    e = {"slug": "mex.1", "id": "9", "fecha": None}
    assert fr._clave_resumen(e)[-1] == fr._VERSION_RESUMEN               # `estadisticas_ya` y `resumen` usan la misma clave
    assert fl._unidad("tp_tot") == ("tiro a puerta", "tiros a puerta", "tot", "")
    assert fl._unidad("corners_1t_riv") == ("córner", "córners", "riv", "1.er tiempo")
    assert fl._unidad("pc2") == ("gol", "goles", "riv", "2.º tiempo") and fl._unidad("tiros") == ("tiro", "tiros", "eq", "")
    assert fl._unidad("pts_tarj_tot")[:3] == ("punto de tarjetas", "puntos de tarjetas", "tot") and fl._unidad("margen") is None
    eq = {"nombre": "Guadalajara", "abbr": "GDL", "logo": "https://a.espncdn.com/gdl.png"}
    serie = [{"rival_abbr": "CAZ", "tp_tot": 11}]
    g = fl._con_ficha(serie, eq, fe.Mercado("tp_riv"))[0]
    assert (g["eq_abbr"], g["eq_logo"], g["unidad"]) == ("GDL", eq["logo"], ("tiro a puerta", "tiros a puerta", "de CAZ"))
    assert fl._con_ficha(serie, eq, fe.Mercado("tp_tot"))[0]["unidad"][2] == "entre GDL y CAZ"
    assert fl._con_ficha([{}], eq, fe.Mercado("tp_tot"))[0]["unidad"][2] == "entre los dos"              # sin la sigla del rival
    assert "unidad" not in fl._con_ficha(serie, eq, fe.Mercado("margen", "handicap"))[0]        # una diferencia no lleva unidad
    # 14 dic 2026: en un mercado de un tiempo el texto lo dice claro («goles en el 1.er tiempo · entre GDL y CAZ») y la ficha sabe de
    # qué tiempo es (`mitad`), para mostrar primero el marcador de ese tiempo
    g = fl._con_ficha(serie, eq, fe.Mercado("t1"))[0]
    assert g["unidad"] == ("gol en el 1.er tiempo", "goles en el 1.er tiempo", "entre GDL y CAZ") and g["mitad"] == 1
    g = fl._con_ficha(serie, eq, fe.Mercado("corners_2t"))[0]
    assert g["unidad"] == ("córner en el 2.º tiempo", "córners en el 2.º tiempo", "de GDL") and g["mitad"] == 2
    assert [fl._mitad(c) for c in ("t1", "pc2", "g1", "corners_1t_tot", "hay_gol_2t", "btts_1t", "ht_ft", "remonta")] == [1, 2, 1, 1, 2, 1, 1, 1]
    assert [fl._mitad(c) for c in ("total", "pf", "tp_tot", "anota_ambos_t", "gana_ambos_t", "margen", "corners")] == [None] * 7
    assert "mitad" not in fl._con_ficha(serie, eq, fe.Mercado("tp_tot"))[0]
    assert fl._con_ficha(serie, eq, fe.Mercado("hg1", "handicap", dato="g1"))[0]["mitad"] == 1      # hándicap del 1.er tiempo



def test_las_ligas_del_selector_llevan_su_bandera():
    """14 dic 2026: la lista de ligas del buscador de equipos lleva la bandera de cada país (flagcdn), sacada del nombre de la liga."""
    import re
    import football_espn
    import football_lineas as fl
    assert [fl._bandera_liga(x) for x in ("La Liga (España)", "Championship (Inglaterra, 2ª)", "Premiership (Escocia)", "Liga Argentina",
                                          "MLS (EE.UU.)", "Chance Liga (Rep. Checa)", "Selecciones nacionales", "Liga X")] == [
        "es", "gb-eng", "gb-sct", "ar", "us", "cz", "mundo", ""]
    src = open("football.py", encoding="utf-8").read()   # las ligas de football-data (sin importar football: necesita Streamlit)
    ligas = re.findall(r'"([^"]+)":\s*"[A-Z]{1,3}[0-9]?"', src[src.index("LIGAS = {"):src.index("LIGAS_ESPN =")])
    assert len(ligas) > 25 and "Liga Argentina" in ligas
    assert [x for x in [*ligas, *football_espn.LIGAS_ESPN] if not fl._bandera_liga(x)] == []        # todas las ligas tienen bandera

def test_goles_de_cada_tiempo_de_espn():
    """14 dic 2026: los partidos de ESPN (todas las competiciones) traían los goles del descanso vacíos y los mercados de «Tiempos» decían
    que no había datos. Ahora salen del marcador de cada tiempo o de las jugadas con gol, solo si suman el resultado final; la prórroga
    va aparte (no es del 2.º tiempo) y los mercados de descanso/final se miden a los 90 minutos."""
    import ficha_equipos as fe
    import football_lineas as fl
    import football_recientes as fr

    def resumen(final, tiempos=None, goles=()):
        """`final` = {id: goles}; `tiempos` = {id: goles de cada tiempo}; `goles` = jugadas con gol (equipo, tiempo[, penales])."""
        comp = [{"id": t, "score": str(g), **({"linescores": [{"displayValue": str(x)} for x in tiempos[t]]} if tiempos else {})}
                for t, g in final.items()]
        ke = [{"scoringPlay": True, "team": {"id": t}, "period": {"number": p}, "shootout": bool(pen)} for t, p, *pen in goles]
        return {"header": {"competitions": [{"competitors": comp}]}, "keyEvents": ke}
    ok = {"1": [1.0, 2.0, 0.0], "2": [1.0, 0.0, 0.0]}
    assert fr._goles_por_tiempo(resumen({"1": 3, "2": 1}, {"1": [1, 2], "2": [1, 0]})) == ok
    # sin marcador por tiempo: las jugadas con gol (un autogol viene con el equipo al que favorece)
    assert fr._goles_por_tiempo(resumen({"1": 3, "2": 1}, goles=[("1", 1), ("2", 1), ("1", 2), ("1", 2)])) == ok
    # prórroga (3.º y 4.º) aparte; los penales (5.º o «shootout») no son goles
    pro = {"1": [0.0, 1.0, 1.0], "2": [1.0, 0.0, 0.0]}
    assert fr._goles_por_tiempo(resumen({"1": 2, "2": 1}, {"1": [0, 1, 0, 1, 4], "2": [1, 0, 0, 0, 3]})) == pro
    assert fr._goles_por_tiempo(resumen({"1": 2, "2": 1}, goles=[("2", 1), ("1", 2), ("1", 4), ("1", 5, 1), ("2", 5, 1)])) == pro
    # si nada suma el resultado, sin dato (nunca un número a medias)
    assert fr._goles_por_tiempo(resumen({"1": 3, "2": 1}, {"1": [1, 1], "2": [1, 0]}, [("1", 1)])) == {}
    assert fr._goles_por_tiempo(resumen({"1": 1, "2": 0}, goles=[("1", None)])) == {}
    assert fr._goles_por_tiempo({}) == {}
    # quedan aunque el partido no traiga estadísticas (ESPN las publica a cero y se borran)
    js = {**resumen({"1": 3, "2": 1}, {"1": [1, 2], "2": [1, 0]}),
          "boxscore": {"teams": [{"team": {"id": t}, "statistics": [{"name": "wonCorners", "value": 0}]} for t in ("1", "2")]}}
    st = fr._leer_stats(js)
    assert (st["1"], st["2"]) == ({"G1T": 1.0, "G2T": 2.0, "GPro": 0.0}, {"G1T": 1.0, "G2T": 0.0, "GPro": 0.0})
    assert fr._VERSION_RESUMEN >= 8                                       # los resúmenes guardados sin esto se vuelven a pedir

    # en la tabla: perdía 0-1 al descanso, 1-1 a los 90 y ganó 2-1 en la prórroga
    fila = {"Date": pd.Timestamp("2026-12-01"), "Rival": "Boca", "Condicion": "Local", "GF": 2, "GC": 1, "GF1T": 0, "GC1T": 1,
            "GF2T": 1, "GC2T": 0, "GFPro": 1, "GCPro": 0, "Goles1T": 1, "Goles2T": 1, "Total": 3}
    g = fl._serie(pd.DataFrame([fila]), {})[0]
    assert (g["p1"], g["p2"], g["pc1"], g["pc2"], g["t1"], g["t2"], g["g2"]) == (0, 1, 1, 0, 1, 1, 1)   # el 2.º tiempo sin la prórroga
    assert (g["remonta"], g["ht_ft"], g["pierde_ventaja"]) == (-1, -1, -1)                            # a los 90 no ganó
    assert [x["tiempos"] for x in fl._con_tiempos([g], "pf")] == [[0, 1, 1]]                          # 1.º + 2.º + prórroga = 2
    assert [x["tiempos"] for x in fl._con_tiempos([g], "total")] == [[1, 1, 1]]
    assert [x["tiempos"] for x in fl._con_tiempos([g], "pc")] == [[1, 0]]                             # el rival no anotó en la prórroga
    tip = fe._tip_barra({**g, "tiempos": [0, 1, 1]}, 2, True, 0, str, 0, 1)
    assert 'class="fx-tip-h tres"' in tip and "<small>Prórroga</small><b>1</b>" in tip
    assert 'class="fx-tip-h"' in fe._tip_barra({**g, "tiempos": [0, 1]}, 1, True, 0, str, 0, 1)
    # la liga (football-data) no trae el 2.º tiempo aparte: es el final menos el 1.º, como antes
    liga = {k: v for k, v in fila.items() if k not in ("GF2T", "GC2T", "GFPro", "GCPro")}
    g = fl._serie(pd.DataFrame([{**liga, "Goles2T": 2}]), {})[0]
    assert (g["p2"], g["pc2"], g["remonta"], "p_pro" in g) == (2, 0, 1, False)


def test_la_ficha_de_cada_barra_lleva_el_torneo_en_espanol():
    """14 dic 2026: el torneo de cada partido (ESPN lo da en inglés) va en español en la ficha de cada barra, y también si se definió por
    penales (el marcador queda empatado)."""
    import football_lineas as fl
    assert fl._nombre_torneo("uefa.champions", "UEFA Champions League") == "Champions League"
    assert fl._nombre_torneo("esp.1", "LALIGA") == "LaLiga" and fl._nombre_torneo("fifa.worldq.conmebol", "WCQ - CONMEBOL") == "Eliminatorias"
    assert fl._nombre_torneo("club.friendly", "Club Friendly") == "Amistoso" == fl._nombre_torneo("esp.joan_gamper", "Trofeo Joan Gamper")
    assert fl._nombre_torneo("chi.1", "Chilean Primera") == "Primera División (Chile)"                 # de las listas de ligas de la página
    assert fl._nombre_torneo("xyz.1", " Liga Rara ") == "Liga Rara" and fl._nombre_torneo(float("nan"), None) == ""
    fila = {"Date": pd.Timestamp("2026-12-09"), "Rival": "Real Madrid", "Condicion": "Local", "GF": 2, "GC": 2, "Total": 4,
            "TorneoSlug": "uefa.champions", "Torneo": "UEFA Champions League", "Penales": True}
    g = fl._serie(pd.DataFrame([fila]), {})[0]
    assert g["torneo"] == "Champions League" and g["penales"] is True
    sin = fl._serie(pd.DataFrame([{**fila, "TorneoSlug": float("nan"), "Torneo": float("nan"), "Penales": float("nan")}]), {})[0]
    assert "torneo" not in sin and "penales" not in sin                                              # partidos de football-data


def test_las_selecciones_se_completan_con_espn():
    """14 dic 2026: las selecciones solo traían el marcador final (tabla de resultados). Ahora cada partido se completa con el de ESPN del
    mismo marcador y fecha (±2 días): goles de cada tiempo, tiros… La fecha, el rival y la sede siguen siendo los de la tabla (ESPN no
    marca como neutral los partidos del Mundial) y, si las dos fuentes no dan el mismo marcador, el partido queda como estaba."""
    from unittest.mock import patch
    import football_lineas as fl
    import football_recientes as fr

    # el número de ESPN de cada selección: por su nombre en inglés o, si ESPN la llama distinto, por su código (si no se repite)
    listas = {"fifa.friendly": [{"id": "202", "displayName": "Argentina", "abbreviation": "ARG"},
                                {"id": "450", "displayName": "Czechia", "abbreviation": "CZE"},
                                {"id": "1", "displayName": "Uno", "abbreviation": "DUP"}, {"id": "2", "displayName": "Dos", "abbreviation": "DUP"}]}

    def get_json(url, **k):
        return {"sports": [{"leagues": [{"teams": [{"team": t} for t in listas.get(url.split("/soccer/")[1].split("/")[0], [])]}]}]}
    fr._cache.pop(("sel_ids",), None)
    try:
        with patch.object(fr, "get_json", get_json):
            ids = fr.ids_selecciones()
            assert ids["codigo"] == {"ARG": "202", "CZE": "450"} and ids["nombre"]["czechia"] == "450"
            assert (fl._id_espn_seleccion("Argentina"), fl._id_espn_seleccion("Chequia"), fl._id_espn_seleccion("Padania")) == ("202", "450", None)
    finally:
        fr._cache.pop(("sel_ids",), None)
    assert fl.GRUPOS_SELECCIONES == tuple(fl.MERCADOS_F)                  # todos los mercados, como los clubes

    def fila(dia, rival, gf, gc, neutral=False):
        return {"Date": pd.Timestamp(dia), "Equipo": "Argentina", "Rival": rival, "Condicion": "Local", "Neutral": neutral, "GF": gf, "GC": gc,
                "GF1T": float("nan"), "GC1T": float("nan"), "Total": gf + gc, "Margen": gf - gc}
    tabla = pd.DataFrame([fila("2026-07-03", "Cabo Verde", 3, 2, True), fila("2026-09-30", "Bolivia", 4, 0),   # la tabla trae el 4-0 dos veces
                          fila("2026-10-01", "Bolivia", 4, 0), fila("2026-11-13", "Uruguay", 1, 2)])
    espn = pd.DataFrame([{"Date": pd.Timestamp(d), "GF": gf, "GC": gc, "GF1T": a, "GC1T": b, "GF2T": gf - a, "GC2T": gc - b, "GFPro": 0.0,
                          "GCPro": 0.0, "Goles1T": a + b, "Goles2T": gf + gc - a - b, "Tiros": 14.0, "TirosRival": 6.0,
                          "TorneoSlug": slug, "Torneo": "x", "Penales": False}
                         for d, gf, gc, a, b, slug in (("2026-07-03 22:00", 3, 2, 2.0, 1.0, "fifa.world"),
                                                       ("2026-10-01 23:30", 4, 0, 1.0, 0.0, "fifa.worldq.conmebol"),
                                                       ("2026-11-13 23:00", 1, 1, 0.0, 1.0, "fifa.friendly"))])   # otro marcador vs Uruguay
    eventos = [{"fecha": d.tz_localize("UTC"), "slug": s} for d, s in zip(espn.Date, espn.TorneoSlug)]
    with patch.object(fl, "_id_espn_seleccion", lambda n: "202"), patch.object(fr, "jugados", lambda *a, **k: eventos), \
            patch.object(fr, "ultimos", lambda *a, **k: espn):
        d, ok = fl._con_espn_seleccion(tabla, {"nombre": "Argentina"})
    assert ok and list(d.GF1T.fillna(-1)) == [2, -1, 1, -1] and list(d.Tiros.fillna(-1)) == [14, -1, 14, -1]
    assert list(d.Neutral) == [True, False, False, False] and list(d.Rival) == list(tabla.Rival)        # la tabla manda en la sede y el rival
    s = fl._serie(d, {})
    assert (s[0]["sede"], s[0]["p1"], s[0]["p2"], s[0]["t1"], s[2]["p1"]) == ("neutral", 2, 1, 3, 1) and "p1" not in s[3]
    assert [x.get("torneo") for x in s] == ["Mundial", None, "Eliminatorias", None]                  # el torneo, solo de los emparejados
    with patch.object(fl, "_id_espn_seleccion", lambda n: "202"), patch.object(fr, "jugados", lambda *a, **k: None):
        assert fl._con_espn_seleccion(tabla, {"nombre": "Argentina"})[1] is False                      # ESPN no responde: como antes
    with patch.object(fl, "_id_espn_seleccion", lambda n: None):
        d, ok = fl._con_espn_seleccion(tabla, {"nombre": "Padania"})
        assert d is tabla and not ok                                                                  # sin número de ESPN: como antes


def test_los_amistosos_no_salen_en_las_barras():
    """19 dic 2026: las barras de «Líneas» solo cuentan partidos oficiales. Se quitan ANTES de tomar los últimos N (así «Últimos 10» siguen
    siendo 10), pero el descanso sí los tiene en cuenta: un amistoso también se juega."""
    from unittest.mock import patch
    import football as fb
    import football_lineas as fl
    import football_recientes as fr

    # clubes: la agenda de ESPN
    def ev(dia, slug, local="359", neutral=False):
        eq = {"359": {"id": "359", "nombre": "Arsenal", "abbr": "ARS"}, "9": {"id": "9", "nombre": "Otro", "abbr": "OTR"}}
        return {"id": dia, "fecha": pd.Timestamp(dia, tz="UTC"), "slug": slug, "torneo": slug, "neutral": neutral, "penales": False, "gl": 1, "gv": 0,
                "local": eq[local], "visita": eq["9" if local == "359" else "359"]}
    agenda = [ev("2026-08-09", "friendly.emirates_cup"), ev("2026-08-12", "club.friendly"), ev("2026-08-16", "eng.charity", neutral=True),
              ev("2026-08-21", "eng.1"), ev("2026-08-25", "uefa.champions", "9"), ev("2026-08-28", "club.friendly"), ev("2026-08-31", "eng.1")]
    arsenal = {"espn_id": "359", "nombre": "Arsenal"}
    with patch.object(fr, "_cache", {}), patch.object(fr, "jugados", lambda *a, **k: agenda), patch.object(fr, "_stats_partido", lambda e: {}):
        liga = pd.DataFrame(columns=["Date", "Equipo", "Rival", "Condicion", "Neutral"])
        d, ok = fl._recientes(liga, arsenal, 10, "eng.1")
        assert ok and list(d.TorneoSlug) == ["eng.charity", "eng.1", "uefa.champions", "eng.1"]
        assert list(d.Descanso) == [3, 4, 3, 2]                                  # el último descansó 2 días: jugó un amistoso el 28
        d = fl._recientes(liga, arsenal, 3, "eng.1")[0]
        assert [str(x.date()) for x in d.Date] == ["2026-08-21", "2026-08-25", "2026-08-31"]      # 3 pedidos, 3 oficiales
        assert len(fr.ultimos("359", "Arsenal", 10, "eng.1")) == 7               # lo que usa el análisis sigue igual: con los amistosos
        assert len(fl._dias_jugados(arsenal)) == 7
    px = {"fecha": pd.Timestamp("2026-09-02").date(), "rival": "OTR", "sede": "home"}
    serie = [{"dia": pd.Timestamp("2026-08-25").date()}]
    hoy = fl._ctx_futbol(serie, None, px, False, [e["fecha"].date() for e in agenda])["hoy"]
    assert (hoy["desc"], hoy["g7"]) == (1, 2)                                    # el 31 y el amistoso del 28
    assert fl._ctx_futbol(serie, None, px, False)["hoy"]["desc"] == 7            # sin la agenda, con la serie

    # selecciones: la tabla de resultados trae el nombre del torneo
    juegos = [("2026-03-01", "Friendly"), ("2026-03-05", "FIFA World Cup qualification"), ("2026-03-09", "FIFA Series"),
              ("2026-06-12", "FIFA World Cup"), ("2026-06-20", "Kirin Cup"), ("2026-06-25", "Copa América")]
    df = pd.DataFrame([{"Date": pd.Timestamp(d), "Temporada": "2026", "HomeTeam": "Chile", "AwayTeam": "Japón", "FTHG": 1, "FTAG": 0, "Torneo": t,
                        "Neutral": False, **{f"{p}{c}": float("nan") for p in "HA" for c in ("S", "ST", "C", "F", "Y", "R")},
                        "HTHG": float("nan"), "HTAG": float("nan")} for d, t in juegos])
    t = fb.partidos_por_equipo(df)
    assert [str(x.date()) for x in fl._ventana(t, "Chile", 2).Date] == ["2026-06-12", "2026-06-25"]
    assert len(fl._ventana(t, "Japón", 25, "Chile")) == 3 and len(t) == 12       # también en los enfrentamientos directos; la tabla, completa
    assert list(fl._ventana(t, "Chile", 25).Descanso.fillna(-1)) == [3, -1, 4]   # el 25 de junio: 4 días desde la Copa Kirin
    assert "Amistoso" not in fb.partidos_por_equipo(df.drop(columns="Torneo")).columns          # las ligas no tienen amistosos


def test_el_pick_de_tarjetas_cuenta_las_rojas():
    assert fm.dato({"Amarillas": 3, "Rojas": 1}, "Tarjetas") == 4 and fm.dato({"AmarillasRival": 2, "RojasRival": float("nan")}, "TarjetasRival") == 2
    assert fm.dato({"Tarjetas": 5, "Amarillas": 1}, "Tarjetas") == 5 and fm.dato({}, "Tarjetas") is None
    con_rojas = [{**r, "Rojas": 1, "RojasRival": 1} for r in _filas()]
    assert fm.conteo_esperado("tarjetas", con_rojas, con_rojas, LIGA) > fm.conteo_esperado("tarjetas", _filas(), _filas(), LIGA)
    t = pd.DataFrame([{**r, "Arbitro": None, "Temporada": "26/27"} for r in con_rojas] * 5)
    assert abs(fm.promedios_conteo(t)["Tarjetas"] - 3) < 1e-9          # 2 amarillas y 1 roja por equipo
    pr = _pr(h_l=con_rojas, h_v=con_rojas)
    assert fa.linea_conteo(pr, "tarjetas")["esperado"] > fa.linea_conteo(_pr(), "tarjetas")["esperado"]
    p = {"local": {"espn_id": "1"}, "visita": {"espn_id": "2"}}
    tile = fa._recuadro_conteo(p, pr, "tarjetas")
    assert "Tarjetas esperadas" in tile and "tarjetas o " in tile and "(amarillas y rojas)" in tile and "amarillas o" not in tile


def test_en_vivo_lo_que_ya_paso_corrige_lo_que_falta():
    """Chelsea - Liverpool: se esperaban 5 tarjetas y al descanso ya iban 4. «Menos de 5.5» no puede seguir con lo de antes del partido."""
    q = [fm.parte_que_queda("tarjetas", m, t) for m, t in ((0, 1), (20, 1), (47, 1), (45, 2), (70, 2), (95, 2))]
    assert q[0] == 1 and q == sorted(q, reverse=True) and abs(q[3] - 0.6) < 1e-9 and 0 < q[5] < 0.02      # en el 90'+5' aún queda algo
    assert fm.parte_que_queda("tarjetas", 45, 2) > fm.parte_que_queda("corners", 45, 2)       # las tarjetas caen más en el segundo tiempo
    assert abs(fm.prob_mas_en_vivo("tarjetas", 5.0, 0, 1.0, 5.5) - fm.prob_mas("tarjetas", 5.0, 5.5)) < 1e-9     # al empezar: lo de antes
    descanso = fm.parte_que_queda("tarjetas", 45, 2)
    menos = 1 - fm.prob_mas_en_vivo("tarjetas", 5.0, 4, descanso, 5.5)
    assert menos < 0.3 < 1 - fm.prob_mas("tarjetas", 5.0, 5.5)
    # 4 tarjetas en un tiempo dicen que el partido viene caliente: en lo que falta se esperan más que lo de antes
    assert fm.prob_mas_en_vivo("tarjetas", 5.0, 4, descanso, 5.5) > fm.prob_mas("tarjetas", 5.0 * descanso, 1.5)
    assert fm.prob_mas_en_vivo("tarjetas", 5.0, 6, descanso, 5.5) == 1.0                       # ya se pasó la línea
    assert fm.prob_mas_en_vivo("corners", 10.0, 6, fm.parte_que_queda("corners", 95, 2), 9.5) < 0.01


def _lado_espn(casa, goles, **st):
    return {"homeAway": casa, "score": str(goles), "team": {"id": casa, "displayName": casa, "abbreviation": casa[:3].upper()},
            "statistics": [{"name": k, "displayValue": str(v)} for k, v in st.items()]}


def test_en_juego_lee_el_marcador_de_espn():
    import football_proximos as fp

    def vivo(reloj="67'", periodo=2, nombre="STATUS_SECOND_HALF", estado="in", det=(), **st):
        st = st or {"wonCorners": 3, "foulsCommitted": 9, "yellowCards": 2, "redCards": 0}
        return fp._en_juego({"details": list(det)}, {"period": periodo, "displayClock": reloj, "type": {"state": estado, "name": nombre}},
                            _lado_espn("home", 1, **st), _lado_espn("away", 0, **st))
    assert vivo() == {"min": 67, "tiempo": 2, "cuando": "67'", "goles": [1, 0], "corners": 6, "tarjetas": 4, "tarjetas_eq": [2, 2],
                      "tiros": None, "tp": None, "faltas": 18}
    remates = vivo(wonCorners=3, foulsCommitted=9, totalShots=7, shotsOnTarget=2)
    assert (remates["tiros"], remates["tp"], remates["faltas"]) == (14, 4, 18)
    assert vivo(wonCorners=3, foulsCommitted=9, totalShots=7, shotsOnTarget=0)["tp"] is None      # a cero: ESPN no los tiene
    # marcador del descanso, para la línea del 1.er tiempo: en el descanso, el de ahora; en el 2.º, el de los goles hasta el 45'+
    assert vivo("45'", 1, "STATUS_HALFTIME")["goles_1t"] == [1, 0] and "goles_1t" not in vivo("30'", 1, "STATUS_FIRST_HALF")

    def gol(minuto):
        return {"scoringPlay": True, "clock": {"displayValue": minuto}, "team": {"id": "home"}}
    assert vivo(det=[gol("45'+2'")])["goles_1t"] == [1, 0] and vivo(det=[gol("50'")])["goles_1t"] == [0, 0]
    assert "goles_1t" not in vivo()                                     # ESPN no trae el gol: no se sabe
    assert vivo("45'+2'", 1, "STATUS_FIRST_HALF")["min"] == 47
    assert {k: vivo("45'", 1, "STATUS_HALFTIME")[k] for k in ("min", "tiempo", "cuando")} == {"min": 45, "tiempo": 2, "cuando": "Descanso"}
    # la doble amarilla: la estadística de ESPN dice 1 amarilla y 1 roja; fueron 2 amarillas y la roja
    assert vivo(det=[_carta("A", "home"), _carta("A", "home", True)], wonCorners=2, foulsCommitted=5, yellowCards=1, redCards=1)["tarjetas"] == 4
    # las de cada equipo suman lo mismo que las del partido: la doble amarilla del local son 3
    cada = vivo(det=[_carta("A", "home"), _carta("A", "home", True), _carta("B", "away")], wonCorners=2, foulsCommitted=5, yellowCards=1)
    assert cada["tarjetas_eq"] == [3, 1] and cada["tarjetas"] == 4
    sin = vivo(wonCorners=0, foulsCommitted=0, yellowCards=0)       # ESPN no tiene estadísticas de este partido: no son ceros
    assert sin["corners"] is None and sin["tarjetas"] is None and sin["tarjetas_eq"] is None and sin["goles"] == [1, 0]
    assert vivo(det=[_carta("B", "away")], wonCorners=0, foulsCommitted=0)["tarjetas"] == 1          # pero las tarjetas de los eventos sí
    assert vivo(estado="post") is None and vivo("105'", 3) is None and vivo("") is None              # terminado, prórroga, sin reloj
    ev = {"id": 5, "date": "2026-12-05T20:00Z", "competitions": [{"status": {"period": 1, "displayClock": "12'", "type": {"state": "in"}},
                                                                   "competitors": [_lado_espn("home", 0), _lado_espn("away", 0)]}]}
    assert fp._leer_evento(ev)["vivo"]["cuando"] == "12'"


def test_los_recuadros_en_vivo():
    import football_proximos as fp
    pr = _pr()
    a = fa.linea_conteo(pr, "tarjetas")
    base = {"local": {"espn_id": "1"}, "visita": {"espn_id": "2"}}
    antes = fa._recuadro_conteo({**base, "estado": "pre"}, pr, "tarjetas")

    def tile(cuando="45'", **v):
        return fa._recuadro_conteo({**base, "estado": "in", "vivo": {"min": 45, "tiempo": 2, "cuando": cuando, "goles": [0, 0], **v}}, pr, "tarjetas")
    t = tile("Descanso", tarjetas=1)
    assert "pr-vivo" not in antes and "Descanso · va 1 tarjeta" in t and f'antes {a["p"]:.0%}' in t and "Ahora " in t
    # lo que se guarda y lo que leen los avisos sigue igual: la línea y el % de antes del partido
    assert fp._RE_RECUADRO.findall(t) == fp._RE_RECUADRO.findall(antes)
    assert fp._RE_DATOS.search(t).groups() == fp._RE_DATOS.search(antes).groups()
    lejos = tile(tarjetas=9)          # más que cualquier línea
    assert ("✓ Ya se cumplió" if a["mas"] else "✗ Ya no se cumple") in lejos and "van 9 tarjetas" in lejos
    assert "ESPN no da las tarjetas de este partido" in tile(tarjetas=None) and "Ahora" not in tile(tarjetas=None)
    # goles: con el marcador de ahora y lo que falta
    f = {"local": {"nombre": "Barcelona", "abbr": "BAR", "logo": "", "fd": "Barcelona", "id": None},
         "visita": {"nombre": "Celta", "abbr": "CEL", "logo": "", "fd": "Celta", "id": None}}
    d = {**f, "sim": {"ll": 1.3, "lv": .6}, "m": {}}
    sin = fp._hacer_tabla(d)
    assert "pr-vivo" not in sin and "Ambos anotan: No" in sin
    p = {"local": {**f["local"], "espn_id": "l"}, "visita": {**f["visita"], "espn_id": "v"}, "estado": "in"}

    def tabla(goles, m=60):
        return fa.recuadros_guardados({**p, "vivo": {"min": m, "tiempo": 2, "cuando": f"{m}'", "goles": goles, "corners": None, "tarjetas": None}},
                                      fp._completar({"lam_l": 1.3, "lam_v": .6}), {})
    t = tabla([1, 0])
    assert "BAR 1–0 CEL" in t and t.count("pr-vivo") >= 2
    assert "✗ Ya no se cumple" in tabla([1, 1])          # «Ambos anotan: No» con los dos ya marcando


def test_tarjetas_de_un_equipo():
    """Reemplaza a «goles de un equipo» (5 dic 2026): el total de tarjetas del partido, repartido según lo que recibe cada uno y lo que
    provoca su rival en los demás. Solo sale si es pick."""
    duro = [{**r, "Amarillas": 3, "AmarillasRival": 1} for r in _filas()]          # recibe 3 por partido y sus rivales 1
    tranquilo = [{**r, "Amarillas": 1, "AmarillasRival": 1} for r in _filas()]      # recibe 1 y sus rivales 1
    s = fm.reparto(duro, tranquilo, "Tarjetas", 2.2)
    assert 0.55 < s < 0.65 and abs(fm.reparto(_filas(), _filas(), "Tarjetas", 2.2) - 0.5) < 1e-9
    assert fm.reparto(duro, [{**r, "AmarillasRival": 3} for r in tranquilo], "Tarjetas", 2.2) > s      # su rival provoca más tarjetas
    pr = _pr(h_l=duro, h_v=tranquilo)
    total = fa.linea_conteo(pr, "tarjetas")["esperado"]
    a = fa.linea_tarjetas_equipo(pr)
    assert a["p"] >= .6 and 1.37 <= round(a["cuota"], 2) <= 1.55
    assert min(abs(a["esperado"] - total * s), abs(a["esperado"] - total * (1 - s))) < 1e-9
    assert a["filas"][0][0] == f'Lo cumplió {a["eq"]}' and a["filas"][1][0].startswith("Rivales de ")
    assert fa.linea_tarjetas_equipo(_pr(h_l=_filas(n=5), h_v=_filas())) is None          # sin 8 partidos con tarjetas de cada uno
    # el recuadro, antes y en vivo
    p = {"local": {"espn_id": "1"}, "visita": {"espn_id": "2"}}
    pr["marcador_sim"] = fa.marcador_simulado(pr)
    html = fa._recuadros(p, pr)
    assert "Pick tarjetas de un equipo" in html and "goles de un equipo" not in html and f'Tarjetas esperadas de {a["eq"]}' in html

    def franja(**v):
        vivo = {"min": 45, "tiempo": 2, "cuando": "Descanso", "goles": [0, 0], "corners": None, "tarjetas": 2, **v}
        t = fa._recuadros({**p, "estado": "in", "vivo": vivo}, pr)
        return t[t.index("Pick tarjetas de un equipo"):].split('<div class="pr-t')[0]
    n = [2, 0][a["eq"] != "AAA"]
    assert f'Descanso · {a["eq"]} {fa._van(n, "tarjeta", "tarjetas")}' in franja(tarjetas_eq=[2, 0])
    assert "ESPN no da las tarjetas de este partido" in franja()


def test_resultado_doble_oportunidad_o_empate_no_valido():
    """Más líneas (5 dic 2026), medidas con 2.750 partidos pasados: el recuadro de resultado elige entre 1X, X2, 12 y empate no válido el
    más probable que paga entre 1.37 y 1.55, con el 1X2 calibrado (13 dic 2026). Si «gana o empata» del favorito paga muy poco, queda
    «alguno de los dos gana» si paga dentro del rango."""
    def k(ll, lv):
        a = fa.pick_resultado(_pr(ll, lv))
        return a and (a["k"], a["eq"])
    assert [k(1.1, 1.0), k(1.0, 1.1), k(0.9, 0.8), k(1.5, 1.1), k(1.1, 1.5), k(1.3, .6)] == [
        ("1X", "AAA"), ("12", ""), ("X2", "BBB"), ("L", "AAA"), ("V", "BBB"), ("12", "")]
    a = fa.pick_resultado(_pr(1.1, 1.0))
    assert a["p"] >= .6 and 1.37 <= round(a["cuota"], 2) <= 1.55 and a["filas"][0][:2] == ("No perdió AAA", "20 de 20")
    dnb = fa.pick_resultado(_pr(1.5, 1.1, h_l=_filas(gf=2, gc=1)[:5] + _filas()))
    assert dnb["filas"][0][:2] == ("Ganó AAA (sin contar empates)", "5 de 5")          # los empates no cuentan
    # con cuotas de las casas, la cuota sale de su 1X2 sin margen (la de la matriz pagaba de más)
    casas = fa.anclar({**_pr(1.1, 1.0), "m": fa._matriz(1.1, 1.0)}, {"cuotas": {"ml": {"local": 2.5, "empate": 3.1, "visita": 3.0}}})
    b = fa.pick_resultado(casas)
    l, e, v = casas["ml_casas"]
    assert abs(l + e + v - 1) < 1e-9 and abs(l - (1 / 2.5) / (1 / 2.5 + 1 / 3.1 + 1 / 3.0)) < 1e-9
    assert casas["l_casas"] and b["k"] == "1X" and abs(b["cuota"] - 1 / ((l + e) * fa._COMISION)) < 1e-9
    assert fa.anclar(_pr(1.1, 1.0), {"cuotas": {"ml": {"local": 2.5, "empate": None, "visita": 3.0}}})["ml_casas"] is None


def test_remates_de_un_equipo_y_resultado_calibrados():
    """13 dic 2026, medido con 8.749 partidos pasados de 19 ligas: los remates de un equipo prometían 68 % y acertaban el 63–65 % (el local
    remata más, las diferencias son más marcadas y cada equipo varía más que el total), y el 1X2 daba pocos empates y se quedaba corto con el
    favorito."""
    filas_l = [{"Condicion": "Local", "Tiros": 15.0, "TirosRival": 10.0}] * 10
    filas_v = [{"Condicion": "Visita", "Tiros": 15.0, "TirosRival": 10.0}] * 10
    igual = [{"Condicion": c, "Tiros": 12.0, "TirosRival": 12.0} for c in ("Local", "Visita")] * 5
    assert abs(fm.reparto(igual, igual, "Tiros", 12.0) - 0.54) < 1e-9            # parejos: el local hace el 54 %
    assert abs(fm.reparto(igual, igual, "TP", 4.0) - 0.5) < 1e-9                 # los demás conteos, como antes
    s_t, s_c = fm.reparto(filas_l, filas_v, "Tiros", 12.0), fm.reparto(filas_l, filas_v, "Corners", 12.0)
    assert s_c == 0.5 and s_t == 0.54
    def eq(propios, rival, cond):      # remates y remates a puerta con los mismos números: el de remates a puerta no se corrige
        return [{"Condicion": cond, "Tiros": propios, "TirosRival": rival, "TP": propios, "TPRival": rival}] * 10
    for (a, b), (c, d) in (((14.0, 11.0), (11.0, 14.0)), ((18.0, 8.0), (8.0, 18.0)), ((10.0, 13.0), (13.0, 10.0))):
        antes, ahora = fm.reparto(eq(a, b, "Local"), eq(c, d, "Visita"), "TP", 12.0), fm.reparto(eq(a, b, "Local"), eq(c, d, "Visita"), "Tiros", 12.0)
        assert abs(ahora - min(max(0.54 + 1.9 * (antes - 0.5), 0.15), 0.85)) < 1e-9 and abs(ahora - 0.5) > abs(antes - 0.5)
    assert fm.disp_equipo("tiros") == 0.05 and fm.disp_equipo("tp") == fm._CONTEO["tp"]["disp"]
    assert fm.prob_mas_equipo("tp", 4.0, 3.5) == fm.prob_mas("tp", 4.0, 3.5)
    assert 0.5 < fm.prob_mas_equipo("tiros", 12.0, 9.5) < fm.prob_mas("tiros", 12.0, 9.5)     # más variación: menos seguro
    assert abs(fm.prob_mas_en_vivo("tiros", 12.0, 0, 1.0, 9.5, fm.disp_equipo("tiros")) - fm.prob_mas_equipo("tiros", 12.0, 9.5)) < 1e-9
    # 1X2: suma 1, más empates y el favorito un poco más claro
    for trio in ((0.45, 0.27, 0.28), (0.7, 0.2, 0.1), (0.2, 0.25, 0.55)):
        l, e, v = fa.uno_x_dos_calibrado(*trio)
        assert abs(l + e + v - 1) < 1e-9 and min(l, e, v) > 0
    l, e, v = fa.uno_x_dos_calibrado(0.45, 0.24, 0.31)
    assert e > 0.24
    assert fa.uno_x_dos_calibrado(0.62, 0.22, 0.16)[2] < 0.16
    r = fa._p_resultados(fa._matriz(1.4, 1.0))
    l, e, v = fa.uno_x_dos_calibrado(*fa._uno_x_dos(fa._matriz(1.4, 1.0)))
    assert abs(r["1X"] - (l + e)) < 1e-9 and abs(r["L"] - l / (l + v)) < 1e-9


def test_los_recuadros_nuevos_y_como_se_marcan():
    """Goles del 1.er tiempo, remates, remates a puerta y faltas: solo con pick. Al terminar se marcan como los demás y entran en el registro."""
    import football_proximos as fp
    f = {"local": {"nombre": "Barcelona", "abbr": "BAR", "logo": "", "fd": "Barcelona", "id": None},
         "visita": {"nombre": "Celta", "abbr": "CEL", "logo": "", "fd": "Celta", "id": None}}
    m = {"tp": {"esperado": 9.0}, "tiros": {"esperado": 24.0}, "faltas": {"esperado": 22.0}, "corners": {"esperado": 10.0}}
    html = fp._hacer_tabla({**f, "sim": {"ll": 1.5, "lv": 1.1}, "m": m})
    recuadros = {rot: re.sub(r"<[^>]+>", "", val).strip() for rot, val in fp._RE_RECUADRO.findall(html)}
    assert {k: recuadros.get(k) for k in ("Pick empate no válido", "Pick goles 1.er tiempo", "🎯 Pick remates a puerta", "👟 Pick remates",
                                          "🦵 Pick faltas")} == {"Pick empate no válido": "BAR gana", "Pick goles 1.er tiempo": "▲ Más 0.5",
                                                                 "🎯 Pick remates a puerta": "▲ Más 7.5", "👟 Pick remates": "▼ Menos 26.5",
                                                                 "🦵 Pick faltas": "▲ Más 19.5"}
    assert "Se cumple si BAR gana; si empatan, se devuelve lo apostado" in html and "Goles esperados al descanso" in html
    sin = fp._hacer_tabla({**f, "sim": {"ll": 1.5, "lv": 1.1}, "m": {"tp": {"esperado": 1.5}}})      # ninguna línea paga lo suficiente
    assert "remates a puerta" not in sin
    lineas = []
    marcado = fp._marcar_lineas(html, {**f, "fin": {"p90": [1, 0], "min": [30], "tp": 9, "tiros": 20, "faltas": 25, "corners": 8}}, lineas=lineas)
    assert marcado.count("✓") >= 5 and "Al descanso, 1 gol" in marcado and "Hubo 9 remates a puerta" in marcado and "Hubo 20 remates" in marcado
    por_tabla = {x["tabla"]: x for x in lineas}
    assert {"Empate no válido", "Goles del 1.er tiempo", "Remates a puerta", "Remates", "Faltas"} <= set(por_tabla)
    assert por_tabla["Empate no válido"]["dice"].startswith("Se cumple si el equipo elegido gana") and por_tabla["Remates"]["linea"] == "Menos de 26.5 remates"
    lineas = []
    empate = fp._marcar_lineas(html, {**f, "fin": {"p90": [1, 1], "min": [50, 60]}}, lineas=lineas)
    assert "Terminó 1–1: se devuelve" in empate and "✗ Al descanso, 0 goles" in empate
    assert "Empate no válido" not in {x["tabla"] for x in lineas}                          # devuelta: ni acierto ni fallo
    # los avisos siguen leyendo solo tarjetas, córners y goles
    import avisos
    assert {x["stat"] for x in avisos.picks_de_tabla(html, ("BAR", "CEL"))} <= {"tarjetas", "corners", "goles"}


def test_boton_cuota_2():
    """«Cuota ~1.45 | Cuota ~2» (5 dic 2026): en ~2, la línea más probable de remates a puerta, córners y faltas que paga entre 1.80 y 2.25
    con al menos 47 %. Va en su propio bloque: no se mezcla con los recuadros de siempre ni con sus estadísticas."""
    import football_proximos as fp
    f = {"local": {"nombre": "Barcelona", "abbr": "BAR", "logo": "", "fd": "Barcelona", "id": None, "espn_id": "l"},
         "visita": {"nombre": "Celta", "abbr": "CEL", "logo": "", "fd": "Celta", "id": None, "espn_id": "v"}}
    esperados = {"tp": 8.5, "corners": 10.5, "faltas": 22.0, "tiros": 24.0}

    def preparar(esp):
        pr = fp._completar({"lam_l": 1.5, "lam_v": 1.1})
        pr["rl"], pr["rv"] = fa._siglas(f)
        fa.anclar(pr, f).update(h_l=[], h_v=[], h2h=[], esperados=esp, vistas={})
        pr["marcador_sim"] = fa.marcador_simulado(pr)
        return pr

    def la_mejor(clave, e):
        ops = [(x, mas, q) for x in fa._CONTEOS[clave]["lineas"] for mas, q in ((True, fm.prob_mas(clave, e, x)), (False, 1 - fm.prob_mas(clave, e, x)))]
        x, mas, _ = max((o for o in ops if 1.80 <= round(1 / (o[2] * fa._COMISION), 2) <= 2.25 and o[2] >= 0.47), key=lambda o: o[2])
        return f'{"▲ Más" if mas else "▼ Menos"} {x:g}'
    pr = preparar(esperados)
    antes = fa._recuadros(f, pr)
    html = fa._bloque_c2(f, pr)
    assert "Cuota ~1.45" in html and "Cuota ~2" in html and html.startswith('<details class="fx-c2">')
    recuadros = {rot: re.sub(r"<[^>]+>", "", val).strip() for rot, val in fp._RE_RECUADRO.findall(html)}
    assert recuadros == {"🎯 Pick remates a puerta": la_mejor("tp", esperados["tp"]), "🚩 Pick córners": la_mejor("corners", esperados["corners"]),
                         "🦵 Pick faltas": la_mejor("faltas", esperados["faltas"])}
    datos = fp._RE_DATOS.findall(html)
    assert len(datos) == 3 and all(1.80 <= float(c) <= 2.25 and int(p) >= 47 for p, _, c in datos)
    assert fa._recuadros(f, pr) == antes                    # los de siempre no cambian
    assert '<div class="pr-tiles">' not in html             # fuera de la tabla que se guarda para estadísticas y avisos
    marcado = fp._marcar_lineas(html, {**f, "fin": {"p90": [1, 0], "tp": 9, "faltas": 25, "corners": 8}})
    assert "Hubo 9 remates a puerta" in marcado and "Hubo 8 córners" in marcado and "Hubo 25 faltas" in marcado
    # 10 córners esperados: la mejor del rango es menos de 9.5 con 46,6 % (se vería «47 %») a cuota 2.04, la zona que menos acertó: no entra
    assert "Pick córners" not in fa._bloque_c2(f, preparar({"corners": 10.0}))
    vacio = fa._bloque_c2(f, preparar({}))
    assert "Hoy ninguna línea de remates a puerta, córners o faltas paga entre 1.80 y 2.25" in vacio and "pr-t " not in vacio


def test_los_recuadros_nuevos_en_vivo():
    import football_proximos as fp
    f = {"local": {"nombre": "Barcelona", "abbr": "BAR", "logo": "", "fd": "Barcelona", "id": None, "espn_id": "l"},
         "visita": {"nombre": "Celta", "abbr": "CEL", "logo": "", "fd": "Celta", "id": None, "espn_id": "v"}, "estado": "in"}

    def tabla(**v):
        vivo = {"min": 60, "tiempo": 2, "cuando": "60'", "goles": [1, 1], "corners": None, "tarjetas": None, **v}
        return fa.recuadros_guardados({**f, "vivo": vivo}, fp._completar({"lam_l": 1.5, "lam_v": 1.1}), {"faltas": 22.0})

    def franja(html, rot):
        return html[html.index(f"<small>{rot}</small>"):].split('<div class="pr-t')[0]
    t = tabla(faltas=12, goles_1t=[1, 0])
    assert "Ahora " in franja(t, "Pick empate no válido") and "BAR 1–1 CEL" in franja(t, "Pick empate no válido")
    assert "al descanso 1–0" in franja(t, "Pick goles 1.er tiempo") and "✓ Ya se cumplió" in franja(t, "Pick goles 1.er tiempo")
    assert "van 12 faltas" in franja(t, "🦵 Pick faltas") and "Ahora " in franja(t, "🦵 Pick faltas")
    assert "ESPN no da el marcador del descanso" in tabla()
    assert "ESPN no da las faltas de este partido" in tabla()
    primero = tabla(min=30, tiempo=1, cuando="30'", goles=[0, 0])
    assert "Ahora " in franja(primero, "Pick goles 1.er tiempo")
    # empate no válido: con 1–1 en el 60' la probabilidad cuenta sin el empate, como antes del partido
    q = fm.parte_que_queda("goles", 60, 2)
    mm = fa._matriz(1.5 * q, 1.1 * q)
    gana, empata = fa._suma(mm, lambda i, j: i > j), fa._suma(mm, lambda i, j: i == j)
    assert f"Ahora {gana / (1 - empata):.0%}" in franja(t, "Pick empate no válido")


def test_el_analisis_en_vivo_se_pone_al_dia():
    """Cada 30 s, el marcador nuevo (el mismo que pide «En vivo») con las cuotas y líneas de antes del partido; terminado, no se pide más."""
    import types
    from datetime import date
    import football_proximos as fp
    p = {"id": "9", "estado": "in", "local": {"abbr": "CHE", "fd": "Chelsea"}, "visita": {"abbr": "LIV", "fd": "Liverpool"},
         "linea_total": 2.5, "cuotas": {"ml": {"local": 2.1}}, "vivo": {"min": 20}}
    espn, pedidos, hoy = {"estado": "in", "vivo": {"min": 67}, "fin": None}, [], date(2026, 12, 5)

    def calendarios(dias, liga="all", bajar=None):
        pedidos.append((dias[0], liga, bajar is fp._dia_vivo))
        return {"eng.1": [{"id": "9", "linea_total": None, "cuotas": None, "local": {"abbr": "CHE"}, **espn}]} if dias == ("20261205",) else {}
    originales = fp._calendarios, fp.st
    fp._calendarios, fp.st = calendarios, types.SimpleNamespace(session_state={})
    try:
        ahora = fp._al_dia(p, "eng.1", hoy)
        assert ahora["vivo"] == {"min": 67} and ahora["linea_total"] == 2.5 and ahora["cuotas"] == p["cuotas"] and ahora["local"]["fd"] == "Chelsea"
        assert pedidos == [("20261204", "all", False), ("20261205", "all", False), ("20261205", "all", True)]    # solo se refresca su día
        espn.update(estado="post", vivo=None, fin={"p90": [2, 1]})
        assert fp._al_dia(p, "eng.1", hoy)["fin"] == {"p90": [2, 1]}
        n = len(pedidos)
        assert fp._al_dia(p, "eng.1", hoy)["estado"] == "post" and len(pedidos) == n          # ya terminó: no se vuelve a pedir
        fp._calendarios = lambda *a, **k: (_ for _ in ()).throw(OSError("sin red"))
        assert fp._al_dia({**p, "id": "8"}, "eng.1", hoy)["vivo"] == {"min": 20}               # ESPN no responde: queda como estaba
    finally:
        fp._calendarios, fp.st = originales


def test_el_analisis_en_vivo_se_calcula_una_vez():
    """Las vueltas de cada 30 s solo redibujan: el análisis se guarda en la sesión y al cerrarlo se olvida. Terminado, cada línea con lo que pasó."""
    import types
    import football_proximos as fp
    dibujos, calculos = [], []

    class Caja:
        def markdown(self, html, **k):
            dibujos.append(html)

        def warning(self, txt):
            dibujos.append(txt)
    f = {"p": {"id": "9"}, "liga": "Premier", "espn": "eng.1", "t": None}
    originales = fp._al_dia, fp._abrir_analisis, fp._vista_analisis, fp.st
    fp.st = types.SimpleNamespace(session_state={"fut_px_abiertos": {"9"}}, container=lambda key: Caja())
    fp._al_dia = lambda p, espn, dia: {**p, "vivo": {"min": 67}}
    fp._abrir_analisis = lambda p, *a: calculos.append(p) or {"pr": 1}
    fp._vista_analisis = lambda p, pr: ("", f'{pr["pr"]} {p["vivo"]["min"]}')
    try:
        for _ in range(3):
            fp._analisis_en_vivo(f, True, None)
        assert len(calculos) == 1 and calculos[0]["vivo"] == {"min": 67} and dibujos == ["1 67", "1 67"]
        fp._alternar_abierto("9")             # cerrar: se olvida
        assert not fp.st.session_state["fut_px_pr_vivo"] and not fp.st.session_state["fut_px_abiertos"]
        fp._abrir_analisis = lambda p, *a: calculos.append(p)     # no se pudo analizar: se avisa sin reintentar cada 30 s
        for _ in range(2):
            fp._analisis_en_vivo(f, True, None)
        assert len(calculos) == 2 and dibujos[-1].startswith("No se pudo analizar")
    finally:
        fp._al_dia, fp._abrir_analisis, fp._vista_analisis, fp.st = originales
    fila = {"local": {"nombre": "Barcelona", "abbr": "BAR", "logo": "", "fd": "Barcelona", "id": None},
            "visita": {"nombre": "Celta", "abbr": "CEL", "logo": "", "fd": "Celta", "id": None}}
    tabla, original = fp._hacer_tabla({**fila, "sim": {"ll": 1.3, "lv": .6}, "m": {}}), fp.fa.pronostico_html
    fp.fa.pronostico_html = lambda p, pr: tabla
    try:
        assert "✓ Terminó 2–0" in fp._vista_analisis({**fila, "estado": "post", "fin": {"p90": [2, 0]}}, {})[1]
        assert "pr-fin" not in fp._vista_analisis({**fila, "estado": "in", "fin": None}, {})[1]
    finally:
        fp.fa.pronostico_html = original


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


def test_lo_mas_seguro_contra_este_rival():
    """«⭐ Lo más seguro contra este rival» (13 dic 2026): de los picks del partido, el más probable con el % del modelo corregido por lo que
    acierta cada mercado (el historial se muestra, pero no cambia el %: medido, empeoraba la elección); en jugadores, la confianza junta el
    modelo (vale 20 partidos) con sus últimos partidos y los que jugó contra este rival. Va fuera de la tabla de recuadros: no cambia lo que
    se guarda ni lo que leen los avisos."""
    import football_proximos as fp
    filas = [("En partidos de AAA", "18 de 20", []), ("En partidos de BBB", "19 de 20", []), ("Cara a cara", "2 de 4"),
             ("Árbitro: X", "10% más tarjetas"), ("Gana AAA", "45%"), ("Fuente", "ESPN · todas las competiciones")]
    ev = fa._evidencias(filas)
    assert ev == [("En partidos de AAA", 18, 20), ("En partidos de BBB", 19, 20), ("Cara a cara", 2, 4)]
    assert abs(fa._confianza(0.7, ev) - (20 * 0.7 + 18 + 19 + 1) / (20 + 20 + 20 + 2)) < 1e-9
    # el historial de A es malo y el de B muy bueno, pero no cambia el %: arriba queda A, que es la que el modelo ve más probable
    a = fa._candidato("🚩 Córners del partido", "Más de 8.5", {"p": .70, "cuota": 1.40, "filas": [("En partidos de AAA", "5 de 20"),
                                                                                              ("En partidos de BBB", "6 de 20")]}, "?lin=a", "corners")
    b = fa._candidato("⚽ Goles del partido", "Más de 1.5", {"p": .64, "cuota": 1.50, "filas": [("En partidos de AAA", "19 de 20"),
                                                                                         ("En partidos de BBB", "18 de 20")]}, "?lin=b", "total")
    assert abs(a["conf"] - .696) < 1e-9 and a["evid"] == [("En partidos de AAA", 5, 20), ("En partidos de BBB", 6, 20)]
    # «ambos anotan» acierta algo menos de lo que dice el modelo; los remates a puerta del partido, algo más
    c = fa._candidato("⚽ Ambos anotan", "Sí", {"p": .705, "cuota": 1.40, "filas": []}, "", "ambos")
    r = fa._candidato("🎯 Remates a puerta del partido", "Más de 8.5", {"p": .688, "cuota": 1.40, "filas": []}, "", "tp")
    vistas = {}
    assert fa._el_mejor([a, b, c], lambda c: [c["mercado"], c["linea"]], vistas, "_segura") is a and vistas["_segura"] == ["🚩 Córners del partido", "Más de 8.5"]
    assert fa._el_mejor([a, b, c, r], lambda c: [c["mercado"], c["linea"]], {}, "_segura") is r
    casi = {**b, "conf": a["conf"] + 0.004}       # otro con el mismo % a la vista (70 %): no salta
    assert fa._el_mejor([a, casi], lambda c: [c["mercado"], c["linea"]], vistas, "_segura") is a
    mas = {**b, "conf": a["conf"] + 0.01}         # uno que ya se ve con más (71 %): pasa arriba
    assert fa._el_mejor([a, mas], lambda c: [c["mercado"], c["linea"]], vistas, "_segura") is mas and vistas["_segura"] == [b["mercado"], b["linea"]]
    # jugadores: el que es duda no entra; contra este rival pesa lo que hizo ante él
    def jug(nombre, k, conf, hit, rival, riesgo=False, cuota=1.45):
        return {"nombre": nombre, "k": k, "stat": "tiros", "texto": "tiros", "linea": 1.5, "conf": conf, "hit": hit, "rival": rival,
                "racha": 6, "fr": 1.12, "riesgo": riesgo, "cuota": cuota}
    pr = _pr(h_l=_filas(gf=2, gc=1), h_v=_filas(gf=1, gc=2))
    pr.update(vistas={}, fotos={}, con_picks=True, picks_l=[jug("Duda", "1", .80, "12/12", None, riesgo=True), jug("Uno", "2", .70, "9/12", (0, 3)),
                                                            jug("Fácil", "4", .90, "12/12", (3, 3), cuota=None)],   # cuota ~1.00: no entra
              picks_v=[jug("Otro", "3", .66, "11/12", (3, 3))])
    pr["marcador_sim"] = fa.marcador_simulado(pr)
    p = {"id": "x", "local": {"espn_id": "10", "nombre": "A", "abbr": "AAA", "logo": ""}, "visita": {"espn_id": "20", "nombre": "B", "abbr": "BBB", "logo": ""}}
    cands = []
    tiles = fa._recuadros(p, pr, cands)
    assert cands and all(c["p"] >= .6 and 1.37 <= round(c["cuota"], 2) <= 1.55 for c in cands)
    assert all(c["clave"] in fa._SESGO_MERCADO for c in cands)       # cada recuadro dice su mercado
    assert tiles == fa._recuadros(p, pr)                  # los recuadros no cambian
    html = fa._html_segura(p, pr, cands)
    mejor = max(cands, key=lambda c: c["conf"])
    assert "Lo más seguro contra este rival" in html and html.count('class="fx-seg-c"') == 2
    assert "<i>probabilidad</i>" in html and "<i>confianza</i>" in html      # la del partido es un %; la del jugador, con sus partidos
    assert f'{mejor["linea"]}<i>{mejor["mercado"]}</i>' in html.replace("&amp;", "&")
    assert "Otro · 2+ tiros" in html and "Ante AAA <b>3 de 3</b>" in html and "AAA permite <b>+12% de tiros</b>" in html
    assert "Duda" not in html and "Fácil" not in html and "cuota 1.45 en" in html
    solo = fa._html_segura(p, {**pr, "vistas": {}, "picks_l": [jug("Fácil", "4", .90, "12/12", (3, 3), cuota=None)], "picks_v": []}, cands)
    assert "Ningún pick de jugador paga entre 1.37 y 1.55" in solo and "Fácil · 2+ tiros" in solo
    assert not fp._RE_RECUADRO.findall(html) and not fp._RE_JUGADOR.findall(html) and "pr-tiles" not in html
    vacio = fa._html_segura(p, {**pr, "picks_l": [], "picks_v": [], "en_camino": True}, [])
    assert "Hoy ninguna línea del partido paga entre 1.37 y 1.55" in vacio and "Cargando los jugadores" in vacio


def test_ligas_que_espn_ya_no_cubre_salen_de_fotmob():
    """14 dic 2026: ESPN dejó de cubrir Israel, República Checa, Polonia y Hungría (responde error). «Próximos» las muestra con el
    calendario de FotMob (sin cuotas ni id de ESPN: rachas y simulación salen del historial de la liga) y el historial de pronósticos
    resuelve esos partidos con el resultado de FotMob, en vez de darlos por anulados."""
    import football_espn
    import football_proximos as fp
    import football_registro as freg
    assert fp._DE_FOTMOB == {"isr.1", "cze.1", "pol.1", "hun.1", "egy.1", "den.cup"}
    assert football_espn.FOTMOB["egy.1"] == 519 and football_espn.CALENDARIO_FOTMOB["den.cup"] == 242      # Egipto y la copa danesa
    assert fp.EXTRA_COMPETICIONES["Betano Pokalen (Dinamarca)"] == "den.cup" and fp.COPA_LIGAS["den.cup"] == ["Superliga (Dinamarca)"]
    assert football_espn.LIGAS_ESPN["NB I (Hungría)"] == ("hun.1", "europea") and football_espn.FOTMOB["hun.1"] == 212
    assert fp._PAIS_ISO["hun"] == "hu"

    def partido(i, fecha, local, visita, empezado=False, goles=None, anulado=False, aplazado=False):
        return {"id": i, "fecha": fecha, "local": local, "visita": visita, "empezado": empezado, "terminado": goles is not None,
                "anulado": anulado, "aplazado": aplazado, "goles": goles}
    partidos = [partido("1", "2026-12-14T18:00:00.000Z", ("Hapoel Haifa", "101"), ("Hapoel Beer Sheva", "102")),
                partido("2", "2026-12-13T12:00:00Z", ("Sigma Olomouc", "201"), ("Slovácko", "202"), True, (1.0, 2.0)),
                partido("3", "2026-12-14T16:00:00Z", ("FC Zlín", "203"), ("Viktoria Plzeň", "204"), anulado=True, aplazado=True),
                partido("4", "2026-12-20T18:00:00Z", ("Teplice", "205"), ("Sparta Prague", "206"))]
    antes = football_espn.partidos_fotmob
    football_espn.partidos_fotmob = lambda cod: partidos if cod == "isr.1" else []
    try:
        res = fp._cartelera_fotmob(("20261213", "20261214"), {"isr.1", "cze.1", "eng.1"})
        assert list(res) == ["isr.1"] and [p["id"] for p in res["isr.1"]] == ["fm1", "fm2", "fm3"]   # el del 20 no es de esos días
        assert freg._marcador_fotmob("isr.1", "fm2") == {"estado": "post", "completed": True, "nombre": "", "gl": 1.0, "gv": 2.0}
        assert freg._marcador_fotmob("isr.1", "fm3")["nombre"] == "STATUS_POSTPONED"
        assert freg._marcador_fotmob("isr.1", "fm1")["estado"] == "pre" and freg._marcador_fotmob("isr.1", "fm9") is None
    finally:
        football_espn.partidos_fotmob = antes
    ahora = pd.Timestamp("2026-12-14 07:00", tz="UTC")
    p1, p2, p3 = (fp._evento_fotmob(x, "isr.1", ahora) for x in partidos[:3])
    assert p1["estado"] == "pre" and p1["fin"] is None and p1["linea_total"] is None and p1["comp"] == "isr.1"
    assert (p1["local"]["abbr"], p1["visita"]["abbr"]) == ("HHA", "HBS")      # con 3 letras los dos serían «HAP»
    assert p1["local"]["espn_id"] == "" and p1["local"]["fm_id"] == "101" and "101" in p1["local"]["logo"]
    assert all(v is None for v in (*p1["cuotas"]["ml"].values(), p1["cuotas"]["over"], p1["cuotas"]["under"]))
    assert p2["estado"] == "post" and p2["fin"] == {"gl": 1, "gv": 2, "p90": [1, 2]} and (p2["gl"], p2["gv"]) == (1.0, 2.0)
    assert p3["estado"] == "post" and p3["fin"] == {"nota": "Aplazado"}
    assert fp._evento_fotmob(partidos[0], "isr.1", pd.Timestamp("2026-12-14 18:05", tz="UTC"))["estado"] == "in"   # ya debió empezar
    assert [fp._siglas_fm(x) for x in ("Teplice", "Puskás FC Academy", "FC Zlín", "Maccabi Tel Aviv")] == ["TEP", "PAC", "ZLI", "MTA"]
    # los equipos sin id de ESPN se reconocen por el de FotMob: dos equipos sin id no se confunden al emparejar
    assert fp._clave_eq(p1["local"]) != fp._clave_eq(p1["visita"]) and fp._clave_eq({"espn_id": "86"}) == "86"
