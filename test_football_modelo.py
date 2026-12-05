"""Pruebas del modelo de fútbol (football_modelo y las líneas de football_analisis), sin red.

Ejecutar:  python test_football_modelo.py  (o con pytest)."""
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
    df = pd.DataFrame([{"jid": j, "jugador": j, "evento": str(i), "fecha": i, "propio": True, "titular": j != "c" or i < 9, "grupo": "Delantero",
                        "tiros": 3, "tp": 0, "faltas": 0, "faltas_rec": 0, "paradas": 0, "goles": 0, "asist": 0} for i in range(10) for j in "abc"])

    def quienes(**k):
        return {c["k"] for c in fp._picks_equipo(df, [{"jid": "b", "Jugador": "b", "Estado": "Out"}], {}, **k)[0]}
    assert quienes() == {"a"}                              # b es baja y c no fue titular en el último partido
    assert quienes(once={"b", "c"}) == {"b", "c"}          # la alineación manda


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
    """5.ª inglesa, 2.ª de Argentina y 2.ª de India: «0 córners», «0 faltas» y los goles contados como remates."""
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
    assert vivo() == {"min": 67, "tiempo": 2, "cuando": "67'", "goles": [1, 0], "corners": 6, "tarjetas": 4}
    assert vivo("45'+2'", 1, "STATUS_FIRST_HALF")["min"] == 47
    assert {k: vivo("45'", 1, "STATUS_HALFTIME")[k] for k in ("min", "tiempo", "cuando")} == {"min": 45, "tiempo": 2, "cuando": "Descanso"}
    # la doble amarilla: la estadística de ESPN dice 1 amarilla y 1 roja; fueron 2 amarillas y la roja
    assert vivo(det=[_carta("A", "home"), _carta("A", "home", True)], wonCorners=2, foulsCommitted=5, yellowCards=1, redCards=1)["tarjetas"] == 4
    sin = vivo(wonCorners=0, foulsCommitted=0, yellowCards=0)       # ESPN no tiene estadísticas de este partido: no son ceros
    assert sin["corners"] is None and sin["tarjetas"] is None and sin["goles"] == [1, 0]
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
