"""Fútbol · «Líneas guardadas»: lo guardado se ve igual que en la cartelera, y las ligas que más aciertan."""
import json
import re
from datetime import date

import pandas as pd

import football_proximos as fp


def _fila():
    def equipo(nombre, abbr):
        return {"nombre": nombre, "abbr": abbr, "logo": "https://a.espncdn.com/x.png", "fd": nombre, "id": None}
    return {"liga": "LaLiga (España)", "espn": "esp.1", "hora": pd.Timestamp("2026-12-05 20:00", tz=fp.ZONA), "t": None,
            "p": {"id": "7", "estado": "pre", "local": equipo("Barcelona", "BAR"), "visita": {**equipo("Celta", "CEL"), "estimado": True}},
            "sim": {"p_l": .82, "p_x": .11, "p_v": .07, "ll": 2.9, "lv": .8, "total": 3.7, "o25": .76, "btts": .52, "top": [(.1, 2, 0)]},
            "m": {"corners": {"mas": .6, "menos": .4, "esperado": 10.2}}, "x": {"fj": {"mas": .55, "menos": .45, "tipico": 4}}}


def test_un_partido_guardado_se_ve_igual_que_en_la_cartelera():
    f, guardado, originales = _fila(), {}, (fp.freg.leer_lineas, fp.freg.guardar_lineas)
    fp.freg.leer_lineas = lambda dia: {}
    fp.freg.guardar_lineas = lambda dia, partidos: guardado.update(json.loads(json.dumps(partidos))) or True
    try:
        fp._guardar_lineas_dia(date(2026, 12, 5), [f])
    finally:
        fp.freg.leer_lineas, fp.freg.guardar_lineas = originales
    g = fp._desde_snap("7", guardado["7"])

    def tarjeta(x):
        return fp._fila_cartelera(x["p"], x["hora"].strftime("%H:%M"), x["liga"], x["espn"], x["sim"])
    assert "82%" in tarjeta(g) and tarjeta(g) == tarjeta(f)
    assert fp._resumen_html([g]) == fp._resumen_html([f])
    assert all(fp._mercados_html([g], mas) == fp._mercados_html([f], mas) for mas in (True, False)) and "Fueras de juego" in fp._mercados_html([g])
    assert tarjeta(g) in fp._lineas_pagina("2026-12-05", [g])


def _terminado(goles, periodo=2, nombre="STATUS_FULL_TIME", completo=True, stats=True, cartas=None, **otras):
    """Partido terminado como lo manda ESPN. `goles` = [(minuto, es del local)]; `cartas`, sus tarjetas (si no, una amarilla del local)."""
    def lado(local):
        datos = {"wonCorners": 5, "totalShots": 12, "shotsOnTarget": 4, "foulsCommitted": 11, **otras} if stats else {}
        return {"team": {"id": str(int(local))}, "score": str(sum(x == local for _, x in goles)),
                "statistics": [{"name": k, "displayValue": str(v)} for k, v in datos.items()]}
    detalles = [{"scoringPlay": True, "clock": {"displayValue": m}, "team": {"id": str(int(x))}} for m, x in goles]
    detalles += [{"yellowCard": True, "clock": {"displayValue": "20'"}, "team": {"id": "1"}}] if cartas is None else cartas
    return fp._final({"details": detalles}, {"period": periodo, "type": {"state": "post", "completed": completo, "name": nombre}}, lado(True), lado(False))


def test_resultado_de_un_partido_terminado():
    assert _terminado([("11'", True), ("45'+2'", False), ("90'+4'", True)]) == {
        "gl": 2, "gv": 1, "min": [11, 45, 90], "p90": [2, 1], "corners": 10, "tiros": 24, "tp": 8, "faltas": 22, "tarjetas": 1, "v": 2,
        "tarjetas_eq": [1, 0], "atajadas": 5}
    assert _terminado([("11'", True)], stats=False) == {"gl": 1, "gv": 0, "min": [11], "p90": [1, 0]}
    assert _terminado([("11'", True)], wonCorners=0, foulsCommitted=0) == _terminado([("11'", True)], stats=False)       # ESPN pone a cero lo que no tiene
    assert "tp" not in _terminado([("11'", True)], shotsOnTarget=0) and "atajadas" not in _terminado([("11'", True)], shotsOnTarget=0)
    assert _terminado([], nombre="STATUS_POSTPONED", completo=False) == {"nota": "Aplazado"}


def _carta(minuto, quien, eq, roja=False):
    return {"clock": {"displayValue": minuto}, "team": {"id": eq}, "type": {"text": "Red Card" if roja else "Yellow Card"},
            "yellowCard": not roja, "redCard": roja, "athletesInvolved": [{"displayName": quien}] if quien else []}


def test_cuenta_todas_las_tarjetas_que_mostro_el_arbitro():
    """Toulouse - PSG (4 de diciembre de 2026): decía «Hubo 4 tarjetas» y fueron 6. Mayulu vio la amarilla, la segunda amarilla y la roja,
    pero ESPN solo anota la primera amarilla y la roja. La del cuerpo técnico (evento sin jugador) no cuenta, como en football-data."""
    cartas = [_carta("45'+2'", "Niko Sigur", "1"), _carta("56'", "Senny Mayulu", "0"), _carta("64'", "Senny Mayulu", "0", roja=True),
              _carta("70'", "Ismail Diallo", "1"), _carta("90'", "Lucas Beraldo", "0"), _carta("80'", "", "1")]
    fin = _terminado([], cartas=cartas)
    assert fin["tarjetas"] == 6 and fin["v"] == 2
    tile = '<div class="pr-t med"><small>🟨 Pick tarjetas</small><b>▼ Menos 3.5</b><em></em></div>'
    assert "✗ Hubo 6 tarjetas" in fp._marcar_lineas(tile, {**_fila()["p"], "fin": fin})
    assert _terminado([], cartas=[_carta("10'", "A", "1", roja=True)])["tarjetas"] == 1       # roja directa: una tarjeta
    assert _terminado([], cartas=[_carta("10'", "A", "1")], yellowCards=2)["tarjetas"] == 4    # a los eventos les faltan: la cifra de ESPN
    assert "tarjetas" not in _terminado([], cartas=[])                                             # sin el detalle de ESPN no se sabe


def test_los_resultados_guardados_que_solo_contaban_amarillas_se_corrigen():
    viejo = {"gl": 0, "gv": 0, "p90": [0, 0], "corners": 9, "tarjetas": 4}
    dia = {"9": {"hora": "2026-12-04T20:00:00+00:00", "fin": viejo}, "8": {"hora": "2026-12-04T20:00:00+00:00", "fin": viejo},
           "7": {"hora": "2026-12-04T18:00:00+00:00", "fin": {"gl": 1, "gv": 0, "p90": [1, 0]}}}
    guardado, pedidos = {}, []
    originales = fp.freg.leer_lineas, fp.freg.guardar_lineas, fp._cartelera
    fp.freg.leer_lineas = lambda d: json.loads(json.dumps(dia))
    fp.freg.guardar_lineas = lambda d, ps: guardado.update(json.loads(json.dumps(ps))) or True
    fp._cartelera = lambda dias: pedidos.append(dias) or [("Ligue 1", "fra.1", {"id": "9", "fin": {**viejo, "tarjetas": 6, "v": 2}}),
                                                            ("Ligue 1", "fra.1", {"id": "8", "fin": {"gl": 0, "gv": 0, "p90": [0, 0]}})]
    try:
        todo = fp._con_resultados("2026-12-04")
        assert todo["9"]["fin"]["tarjetas"] == 6 and set(guardado) == {"9", "8"} and len(pedidos) == 1
        assert "tarjetas" not in todo["8"]["fin"] and todo["8"]["fin"]["corners"] == 9      # ESPN ya no trae su detalle: sin número
        assert todo["7"] == dia["7"]
        fp.freg.leer_lineas = lambda d: todo
        assert fp._con_resultados("2026-12-04") == todo and len(pedidos) == 1              # ya corregidos: no se vuelve a preguntar
    finally:
        fp.freg.leer_lineas, fp.freg.guardar_lineas, fp._cartelera = originales


def test_con_prorroga_las_lineas_se_miran_a_los_90_minutos():
    fin = _terminado([("11'", True), ("80'", False), ("105'", True)], periodo=4)
    assert fin == {"gl": 2, "gv": 1, "prorroga": True, "min": [11, 80], "p90": [1, 1]}
    assert [ok for _, ok in fp._aciertos({**_fila()["p"], "fin": fin}, _fila()["sim"])] == [False, False, True]


def test_marca_las_lineas_del_analisis_guardado():
    def marca(rotulo, linea):
        html = fp._marcar_lineas(f'<div class="pr-t med"><small>{rotulo}</small><b>{linea}</b><em></em></div>', p)
        return "✓" if "✓" in html else "✗" if "✗" in html else ""
    p = {**_fila()["p"], "fin": {"gl": 2, "gv": 1, "p90": [2, 1], "corners": 10}}
    assert marca("Pick total", "▲ Más 2.5") == "✓" and marca("🚩 Pick córners", "▼ Menos 9.5") == "✗"
    assert marca("Pick hándicap", "<img src='x'>CEL +0.5") == "✗" and marca("Pick hándicap", "<img src='x'>BAR -0.5") == "✓"
    assert marca("Pick ambos anotan", "Ambos anotan: Sí") == "✓"
    assert marca("Pick goles de un equipo", "<img src='x'>BAR ▲ Más 1.5") == "✓" and marca("Pick goles de un equipo", "CEL ▼ Menos 0.5") == "✗"
    assert marca("🟨 Pick tarjetas", "▲ Más 3.5") == marca("Mejores picks de jugadores", "Por % de acierto") == ""      # sin dato no se marca


def test_la_tabla_de_la_simulacion_queda_guardada_y_marcada():
    f, guardado, originales = _fila(), {}, (fp.freg.leer_lineas, fp.freg.guardar_lineas)
    fp.freg.leer_lineas = lambda dia: {}
    fp.freg.guardar_lineas = lambda dia, partidos: guardado.update(json.loads(json.dumps(partidos))) or True
    try:
        fp._guardar_lineas_dia(date(2026, 12, 6), [f])
    finally:
        fp.freg.leer_lineas, fp.freg.guardar_lineas = originales
    d = guardado["7"]
    tabla = fp._tabla_guardada(d)
    assert len(d["tabla"]) < 1500 and tabla == fp._hacer_tabla(d) and "córners" in tabla and "total" in tabla.lower() and "tarjetas" not in tabla
    marcada = fp._marcar_lineas(tabla, {**f["p"], "fin": {"gl": 3, "gv": 0, "p90": [3, 0], "corners": 9}})
    assert "Hubo 9 córners" in marcada and "Hubo 3 goles" in marcada


def test_marca_lo_que_hizo_cada_jugador_sumando_a_su_cambio():
    def pick(k, stat, linea):
        return {"nombre": f"Jugador {k}", "k": k, "stat": stat, "texto": stat, "linea": linea, "real": None, "ok": None}
    e = {"id": "7", "liga_espn": "esp.1", "local": {"espn_id": "1"}, "visita": {"espn_id": "2"}, "jug_ok": True, "picks_v": [],
         "picks_l": [pick("10", "tiros", 3.5), pick("11", "faltas_rec", 0.5), pick("12", "tiros", 0.5)]}
    jugo = [{"id": "10", "cambio": "20", "stats": {"totalShots": 3.0}}, {"id": "11", "cambio": "20", "stats": {}},
            {"id": "20", "cambio": None, "stats": {"totalShots": 1.0, "foulsSuffered": 4.0}}]
    originales = fp.freg.get_json, fp.freg.fl._parse_resumen
    fp.freg.get_json, fp.freg.fl._parse_resumen = lambda *a, **k: {}, lambda js: {"1": jugo}
    try:
        assert fp.freg._resolver_jugadores(e)
    finally:
        fp.freg.get_json, fp.freg.fl._parse_resumen = originales
    html = "".join(f'<span class="mj-n">{x["nombre"]}</span><span class="mj-s"><i class="mj-ab">BAR</i>{fp.fa._minimo(x)}</span>' for x in e["picks_l"])
    marcas = fp._marcar_lineas(html, {}, e)
    assert "✓ Tuvo 4 con su cambio" in marcas and "✗ Tuvo 0<" in marcas and ">No jugó<" in marcas


def test_dice_las_lineas_que_van_en_racha_y_las_que_mas_aciertan():
    def partido(hora, goles):
        return {"espn": "esp.1", "hora": f"2026-12-03T{hora}:00-03:00", "local": _fila()["p"]["local"], "visita": _fila()["p"]["visita"],
                "fin": {"p90": goles, "corners": 9}}
    tabla = ('<div class="pr-t med"><small>Pick total</small><b>▼ Menos 4.5</b><em></em></div>'
             '<div class="pr-t med"><small>🚩 córners · sin pick</small><b>▲ Más 9.5</b><em></em></div>')
    # a las 18:00 hubo un fallo y un acierto a la vez: la racha empieza después, aunque el acierto esté guardado detrás
    dia = {str(i): partido(h, g) for i, (h, g) in enumerate([("17:00", [4, 1]), ("18:00", [5, 0]), ("18:00", [1, 0]), *[(f"{19 + k}:00", [1, 1]) for k in range(5)]])}
    originales = fp.freg.dias_lineas, fp._tabla_vista
    fp.freg.dias_lineas, fp._tabla_vista = lambda: ["2026-12-04", "2026-12-03"], lambda pid, d: tabla
    try:
        html = fp._rachas_html("2026-12-03", dia, {})
        assert fp._rachas_html("2026-12-03", {"0": {**dia["0"], "fin": None}}, {}) == ""      # sin resultados no se dice nada
    finally:
        fp.freg.dias_lineas, fp._tabla_vista = originales
    assert "La que más acierta es menos de 4.5 goles (6 de 8)" in html and "La racha más larga es de menos de 4.5 goles, con 5 seguidas" in html
    corners = html.index('ra-g"><span>Córners')
    assert html.index('ra-g"><span>Goles') < corners                  # la tabla que más acierta va primero
    goles = html[html.index('ra-f"><span>Menos de 4.5 goles'):corners]
    assert '<span class="x">5</span>' in goles and '<span class="x">6 de 8</span>' in goles and "75%" in goles
    assert "Barcelona 4–1 Celta" in goles and "5 goles" in goles and goles.count('"ra-p"') == 8      # de qué partidos sale


def test_las_lineas_que_mejor_van_no_llevan_jugadores():
    """14 dic 2026, a pedido del usuario: «Las líneas que mejor van» ya no muestra el grupo «Jugadores» (ni lo nombra en el resumen),
    aunque sea el que más acierta. El resto de los grupos sigue igual."""
    def jugada(tabla, linea, k, ok=True):
        return {"tabla": tabla, "linea": linea, "ok": ok, "que": "", "p": .7, "dice": "", "cuota": 1.4, "pick": True, "dia": "2026-12-03",
                "hora": f"2026-12-03T{10 + k}:00:00-03:00", "partido": "Barcelona 1–0 Celta", "liga": "La Liga", "espn": "esp.1"}
    semana = {"Jugador con 1+ tiro": [jugada("Jugadores", "Jugador con 1+ tiro", k) for k in range(8)],
              "Menos de 4.5 goles": [jugada("Goles", "Menos de 4.5 goles", k, k != 0) for k in range(6)]}
    original = fp._semana
    fp._semana = lambda *a: semana
    try:
        html = fp._rachas_html("2026-12-03", {}, {})
        fp._semana = lambda *a: {"Jugador con 1+ tiro": semana["Jugador con 1+ tiro"]}
        assert fp._rachas_html("2026-12-03", {}, {}) == ""                # solo con jugadores no queda nada que mostrar
    finally:
        fp._semana = original
    assert "Jugador" not in html and 'ra-g"><span>Goles' in html
    assert "La que más acierta es menos de 4.5 goles (5 de 6)" in html


def test_las_ligas_quitadas_no_salen_ni_cuentan():
    """Las ocho que se quitaron el 12 dic 2026 (y la Copa de Bolivia): ni en la cartelera ni en las rachas, aunque sus partidos sigan guardados."""
    quitadas = {"hon.1", "per.1", "gua.1", "arg.2", "crc.1", "bol.1", "bol.copa", "ind.1", "ind.2"}
    codigos = set(fp._competiciones().values())
    assert not quitadas & (codigos | set(fp._LIGA_ID.values()) | set(fp.football_bajas.LIGAS))
    nombres = set(fp._competiciones())
    assert all(liga in nombres for ligas in fp.COPA_LIGAS.values() for liga in ligas)      # ninguna copa depende de una liga que ya no está
    originales = fp.freg.dias_lineas, fp._lineas_jugadas
    fp.freg.dias_lineas = lambda: ["2026-12-04"]
    fp._lineas_jugadas = lambda *a: [{"espn": "per.1", "ok": True}, {"espn": "esp.1", "ok": True}, {"espn": "", "ok": True}]
    try:
        assert [j["espn"] for j in fp._jugadas("2026-12-04", {}, {})] == ["esp.1", ""]
    finally:
        fp.freg.dias_lineas, fp._lineas_jugadas = originales


def test_dice_en_que_ligas_se_acierta_mas():
    def picks(liga, espn, bien, mal, tabla="Goles", pick=True):
        uno = {"liga": liga, "espn": espn, "tabla": tabla, "linea": "x", "cuota": 1.5, "pick": pick, "partido": "A 1–0 B", "dia": "2026-11-28"}
        return [{**uno, "ok": True}] * bien + [{**uno, "ok": False}] * mal
    premier, liga = "Premier League (Inglaterra)", "LaLiga (España)"
    jugadas = (picks(premier, "eng.1", 4, 2) + picks(premier, "eng.1", 8, 2, "Córners") + picks(liga, "esp.1", 6, 6)
               + picks(liga, "esp.1", 10, 0, pick=False)                    # «sin pick»: no cuentan
               + picks("Serie A (Italia)", "ita.1", 7, 3) + picks("Ligue 1 (Francia)", "fra.1", 3, 0) + picks("", "", 5, 0))
    html = fp._ligas_html_de(jugadas)
    assert html.index("<b>Premier League</b>") < html.index("<b>Serie A</b>") < html.index("<b>LaLiga</b>")     # 75 %, 70 %, 50 %
    assert "Con todo lo guardado desde el 28 de noviembre, la que más acierta es Premier League: 12 de 16 (75%)" in html
    assert "La que menos, LaLiga: 6 de 12 (50%)" in html
    assert "Inglaterra, 12 de 16 picks" in html and "flagcdn.com/w40/gb-eng.png" in html
    assert "+2.0 u" in html and "−3.0 u" in html                         # 12 × 0.5 − 4 y 6 × 0.5 − 6, a cuota 1.5
    premier_html = html[:html.index("<b>Serie A</b>")]
    assert premier_html.index("Córners<b>8 de 10") < premier_html.index("Goles<b>4 de 6")      # sus mercados, del que más acierta
    assert 'class="si" style="width:75.0%"' in premier_html and 'left:66.7%' in premier_html     # supera lo que pide la cuota 1.5
    assert html.count('class="lg-r') == 3 and "Ligue 1 (3 de 3)" in html                          # con menos de 10, aparte
    assert fp._ligas_html_de(picks(liga, "esp.1", 10, 0, pick=False)) == ""

    pedidos, originales = [], (fp._jugadas, fp._rachas_html)
    fp._jugadas = lambda dia, ps, reg, dias=7: pedidos.append(dias) or jugadas
    fp._rachas_html = lambda *a: 1 / 0                                     # si falla un resumen, el otro se ve igual
    try:
        assert fp._resumen_dia("2026-12-05", {}, {}) == html and pedidos == [None]          # todos los días guardados
    finally:
        fp._jugadas, fp._rachas_html = originales


def _pagina_pronosticos():
    import football_registro
    football_registro.panel_historial()


def test_pronosticos_por_partido_arma_solo_la_tarjeta_que_se_abre():
    """Antes iban las 20 tarjetas (unos 60 KB cada una) dentro de los expansores cerrados, en cada clic."""
    from streamlit.testing.v1 import AppTest
    reg = {f"esp.1:{i}": {"id": str(i), "liga_espn": "esp.1", "liga": "LaLiga", "fecha": f"2026-12-0{i + 1}T20:00:00+00:00",
                          "local": {"nombre": f"Local {i}"}, "visita": {"nombre": f"Visita {i}"}, "visto": 0} for i in range(3)}
    leidas, originales = [], (fp.freg.cargar, fp.freg.resolver_y_guardar, fp.freg._leer_vista)
    fp.freg.cargar, fp.freg.resolver_y_guardar = lambda: reg, lambda r, forzar=False: r
    fp.freg._leer_vista = lambda clave: leidas.append(clave) or {"cab": "", "html": "<p>La tarjeta guardada</p>"}
    try:
        at = AppTest.from_function(_pagina_pronosticos, default_timeout=60)
        at.run()
        assert not at.exception and leidas == [] and "Local 2" in at.expander[0].label        # cerrados: no se lee ninguna tarjeta
        assert any(m.value.startswith("<style>") and ".hr-b{" in m.value for m in at.markdown)   # la franja, con sus estilos aparte
        at.session_state["fut_hist_exp_esp.1_1"] = True
        at.run()
        assert not at.exception and leidas == ["esp.1:1"] and any("La tarjeta guardada" in m.value for m in at.markdown)
    finally:
        fp.freg.cargar, fp.freg.resolver_y_guardar, fp.freg._leer_vista = originales


def _pagina_lineas():
    import football_proximos
    football_proximos._historial_lineas()


def test_lineas_guardadas_muestra_solo_las_ligas_que_mas_aciertan():
    """14 dic 2026: la página se pegaba con «Las líneas que mejor van», «Líneas del día», «Más mercados» y los partidos con sus recuadros.
    Queda solo «Las ligas que más aciertan», con todo lo guardado: sin elegir día."""
    from streamlit.testing.v1 import AppTest
    hoy = fp._hoy()
    dias = [f"{hoy + pd.Timedelta(days=k):%Y-%m-%d}" for k in (1, 0, -1, -2, -3)]      # mañana, hoy y tres días antes
    uno = {"liga": "LaLiga (España)", "espn": "esp.1", "tabla": "Goles", "linea": "Menos de 4.5 goles", "cuota": 1.5, "pick": True,
           "partido": "Barcelona 2–0 Celta", "dia": dias[-1]}
    jugadas, pedidos, buscados = [{**uno, "ok": k < 8} for k in range(10)], [], []
    originales = (fp.freg.dias_lineas, fp.freg.cargar, fp.freg.resolver_y_guardar, fp._con_resultados, fp._jugadas)
    fp.freg.dias_lineas, fp.freg.cargar = lambda: dias, lambda: {}
    fp.freg.resolver_y_guardar = lambda r, forzar=False: r
    fp._con_resultados = lambda dia: buscados.append(dia) or {}
    fp._jugadas = lambda dia, ps, reg, n=7: pedidos.append((dia, n)) or jugadas
    try:
        at = AppTest.from_function(_pagina_lineas, default_timeout=60)
        at.run()
        textos = [m.value for m in at.markdown]
        assert not at.exception and not at.selectbox and not at.multiselect and not at.button
        assert any("Las ligas que más aciertan" in t and "8 de 10" in t for t in textos)
        assert pedidos == [(dias[1], None)] and buscados == [dias[2], dias[3], dias[1]]      # resultados: los 2 días antes de hoy y hoy
        assert not any("Las líneas que mejor van" in t or 'class="pxr' in t or "pr-tiles" in t for t in textos)
        jugadas.clear()
        at.run()
        assert not at.exception and "Todavía no hay picks con resultado" in at.info[0].value
        fp._jugadas = lambda *a, **k: 1 / 0                                  # si falla, se avisa sin romper la página
        at.run()
        assert not at.exception and "No se pudo armar" in at.warning[0].value
    finally:
        fp.freg.dias_lineas, fp.freg.cargar, fp.freg.resolver_y_guardar, fp._con_resultados, fp._jugadas = originales


def test_las_ligas_cuentan_todos_los_dias_sin_volver_a_leerlos():
    """Con todos los días guardados, un día cuyo archivo no cambió sale de la caché: no se vuelve a leer del disco en cada clic."""
    leidos, version = [], {"2026-11-02": 1}
    originales = (fp.freg.dias_lineas, fp.freg.leer_lineas, fp._version_lineas)
    fp.freg.dias_lineas = lambda: ["2026-11-04", "2026-11-03", "2026-11-02", "2026-09-01"]
    fp.freg.leer_lineas = lambda d: leidos.append(d) or {}
    fp._version_lineas = lambda d: version.get(d)
    try:
        fp._jugadas("2026-11-03", {}, {}, None)
        assert sorted(leidos) == ["2026-09-01", "2026-11-02"]          # todos hasta ese día (no el siguiente); el del día ya viene dado
        leidos.clear()
        fp._jugadas("2026-11-03", {}, {}, None)
        assert leidos == ["2026-09-01"]                                 # el que no cambió, de la caché; sin saber si cambió, se lee
        version["2026-11-02"], leidos[:] = 2, []
        fp._jugadas("2026-11-03", {}, {}, None)
        assert sorted(leidos) == ["2026-09-01", "2026-11-02"]          # llegaron resultados: se vuelve a leer
        leidos.clear()
        fp._jugadas("2026-11-03", {}, {})
        assert leidos == []                                             # «Las líneas que mejor van» sigue con los 7 días
    finally:
        fp.freg.dias_lineas, fp.freg.leer_lineas, fp._version_lineas = originales


def _eq(i, nombre):
    return {"espn_id": str(i) if i else None, "abbr": nombre[:3].upper(), "nombres": ["", nombre],
            "logo": f"https://a.espncdn.com/i/teamlogos/soccer/500/{i}.png" if i else "javascript:alert(1)"}


def _partido(pid, hora, local, visita):
    return {"id": pid, "fecha": pd.Timestamp(f"{fp._hoy()} {hora}", tz=fp.ZONA).tz_convert("UTC").isoformat(), "estado": "pre",
            "local": local, "visita": visita, "linea_total": None, "linea_txt": "", "cuotas": None, "gl": None, "gv": None, "reloj": "",
            "detalle": "", "fin": None, "vivo": None}


_LIGA = {v: k for k, v in fp._competiciones().items()}
_CRUDOS = [(_LIGA.get("esp.1", "esp.1"), "esp.1", _partido("901", "16:00", _eq(83, "Barcelona"), _eq(243, "Sevilla"))),
           (_LIGA.get("eng.1", "eng.1"), "eng.1", _partido("903", "12:30", _eq(359, "Arsenal"), _eq(363, "Chelsea"))),
           (_LIGA.get("esp.copa_del_rey", "esp.copa_del_rey"), "esp.copa_del_rey",
            _partido("905", "21:00", _eq(None, "Racing Ferrol"), _eq(83, "Barcelona")))]


def test_equipos_del_dia_y_sus_partidos():
    eqs = fp._equipos_del_dia(_CRUDOS)
    assert len(eqs) == 5 and eqs["83"]["nombre"] == "Barcelona" and eqs["83"]["n"] == 2 and f"{eqs['83']['hora']:%H:%M}" == "16:00"
    assert eqs["n:Racing Ferrol"]["logo"] == "" and eqs["359"]["logo"].endswith("/359.png")      # sin id de ESPN: su nombre; logo raro: fuera
    assert eqs["83"]["rival"] == "Sevilla" and eqs["83"]["liga"] == fp._nombre_corto(_CRUDOS[0][0])   # lo que dice el buscador: su primer partido
    assert eqs["83"]["bandera"] == "https://flagcdn.com/w40/es.png" and eqs["359"]["abbr"] == "ARS"
    assert [p["id"] for _, _, p in fp._del_equipo(_CRUDOS, "83")] == ["901", "905"]                # sus partidos de todas las competiciones
    assert fp._del_equipo(_CRUDOS, "94") == []


def test_lo_elegido_en_el_buscador_se_guarda_antes_de_dibujar():
    import types
    original = fp.st
    try:
        fp.st = types.SimpleNamespace(session_state={"fut_px_buscador": {"elegido": {"id": "83", "n": 1}}})
        fp._eq_buscado("fut_px_equipo_20261205")
        assert fp.st.session_state["fut_px_equipo_20261205"] == "83"
        assert fp.st.session_state["fut_px_ir_eq"] == {"id": "83", "desde": "fut_px_equipo_20261205"}   # y pide ir a su partido
        fp.st.session_state["fut_px_buscador"] = {"elegido": {"id": None, "n": 2}}          # la ✕ del buscador
        fp._eq_buscado("fut_px_equipo_20261205")
        assert fp.st.session_state["fut_px_equipo_20261205"] is None and "fut_px_ir_eq" not in fp.st.session_state
        fp.st.session_state = {"fut_px_buscador": {"elegido": None}, "fut_px_equipo_20261205": "359"}   # sin evento: no toca nada
        fp._eq_buscado("fut_px_equipo_20261205")
        assert fp.st.session_state["fut_px_equipo_20261205"] == "359" and "fut_px_ir_eq" not in fp.st.session_state
        fp.st.session_state = {"k_fav": "85"}                                                  # sin componentes: el desplegable
        fp._fav_tocado("k", "k_fav")
        assert fp.st.session_state["k"] == "85" and fp.st.session_state["fut_px_ir_eq"]["id"] == "85"
    finally:
        fp.st = original


def test_el_buscador_pone_los_nombres_como_texto():
    """Los nombres vienen de ESPN: el JS del buscador nunca los mete como HTML."""
    assert "innerHTML = LUPA" in fp._BQ_JS and fp._BQ_JS.count("innerHTML") == 3      # solo el ícono de la lupa, que es nuestro
    assert "insertAdjacentHTML" not in fp._BQ_JS and "outerHTML" not in fp._BQ_JS


def _evento_espn(eid, inicio, estado, liga, rival_id, rival, local=True):
    """Un partido del calendario de un equipo (Barcelona) tal como lo manda ESPN."""
    yo = {"homeAway": "home" if local else "away", "team": {"id": "83", "displayName": "Barcelona"}}
    otro = {"homeAway": "away" if local else "home", "team": {"id": rival_id, "displayName": rival}}
    return {"id": eid, "date": inicio.tz_convert("UTC").strftime("%Y-%m-%dT%H:%MZ"),
            "league": {"slug": liga, "abbreviation": liga.upper(), "name": liga},
            "competitions": [{"status": {"type": {"state": estado}}, "competitors": [yo, otro]}]}


def test_el_calendario_de_un_favorito_dice_si_juega_ahora_y_cual_es_el_proximo():
    import time
    import types
    import requests
    hoy = date(2026, 12, 5)
    assert [fp._dia_corto(date(2026, 12, d), hoy) for d in (5, 6, 8)] == ["Hoy", "Mañana", "Mar 8 dic"]
    assert fp._cuando_txt(pd.Timestamp("2026-12-08 21:00", tz=fp.ZONA), hoy) == "el martes 8 de diciembre a las 21:00"
    assert fp._cuando_txt(pd.Timestamp("2026-12-06 09:30", tz=fp.ZONA), hoy) == "mañana a las 09:30"
    ahora = pd.Timestamp.now(tz=fp.ZONA).floor("min")
    eventos = [_evento_espn("1", ahora - pd.Timedelta(days=4), "post", "esp.1", "243", "Sevilla"),
               _evento_espn("3", ahora + pd.Timedelta(days=3), "pre", "uefa.champions", "382", "Manchester City", local=False),
               _evento_espn("2", ahora - pd.Timedelta(hours=1), "in", "esp.1", "85", "Celta Vigo"),
               {"id": "4", "date": "sin fecha", "competitions": [{}]}]                       # roto: se salta
    pedidos, respuesta = [], {"events": eventos}

    def falso(url, params=None, timeout=20, retries=2):
        pedidos.append((url, params, retries))
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta
    originales = fp.get_json, dict(fp._AGENDAS), list(fp._AGENDA_PAUSA)
    fp.get_json = falso
    fp._AGENDAS.clear()
    fp._AGENDA_PAUSA[0] = 0.0
    try:
        ag = fp._agenda_fav("83")
        assert pedidos == [(fp.ESPN_AGENDA_EQ.format(id="83"), {"fixture": "true"}, 0)]
        assert [x["rival"] for x in ag] == ["Sevilla", "Celta Vigo", "Manchester City"]       # del más cercano al más lejano
        assert ag[1]["liga"] == fp._nombre_corto(_LIGA["esp.1"]) and ag[1]["espn"] == "esp.1"
        assert fp._agenda_fav("83") is ag and len(pedidos) == 1                                # guardado: no se vuelve a pedir
        vivo, prox = fp._en_agenda(ag)
        assert vivo["rival"] == "Celta Vigo" and prox["rival"] == "Manchester City"            # el terminado no cuenta
        assert fp._en_agenda(ag, ahora + pd.Timedelta(hours=1.9))[0] is not None              # ESPN lo da en juego: hasta 3 h
        assert fp._en_agenda(ag, ahora + pd.Timedelta(hours=2.1))[0] is None
        sin_marcar = [{**ag[1], "estado": "pre"}]                                              # ESPN aún no lo marcaba: 2 h 15 min
        assert fp._en_agenda(sin_marcar, ahora + pd.Timedelta(hours=1))[0] is not None
        assert fp._en_agenda(sin_marcar, ahora + pd.Timedelta(hours=1.5))[0] is None
        # en Favoritos: «En vivo», o la fecha y la hora del próximo; si juega en la pestaña abierta, su hora
        d = fp._dato_eq("83", {"nombre": "Barcelona", "hora": None, "vivo": None, "prox": prox})
        assert d["estado"] == "prox" and d["rival"] == "Manchester City" and d["a_las"] == f"{prox['ini']:%H:%M}"
        assert d["cuando"] == fp._dia_corto(prox["ini"].date()) and d["detalle"].startswith("Próximo partido: ")
        assert fp._dato_eq("83", {"nombre": "Barcelona", "hora": None, "vivo": vivo, "prox": prox})["estado"] == "vivo"
        assert "estado" not in fp._dato_eq("83", {"nombre": "Barcelona", "hora": ahora, "vivo": vivo, "prox": prox})
        assert fp._aviso_no_juega({"nombre": "Barcelona", "prox": prox}, False) == \
            f"Barcelona no juega este día. Próximo partido: {fp._cuando_txt(prox['ini'])}, contra Manchester City ({prox['liga']})."
        assert fp._aviso_no_juega({"nombre": "Barcelona"}, True) == "Barcelona no juega en este momento. Elige otro equipo o toca «Ver todas»."
        respuesta = requests.HTTPError(response=types.SimpleNamespace(status_code=429))       # ESPN pide parar: 30 min sin preguntar
        try:
            fp._agenda_fav("86")
            raise AssertionError("debía fallar")
        except requests.HTTPError:
            pass
        assert fp._AGENDA_PAUSA[0] > time.time() + 1700 and len(pedidos) == 2
        try:
            fp._agenda_fav("94")
            raise AssertionError("debía fallar")
        except RuntimeError:
            pass
        assert len(pedidos) == 2 and fp._agenda_fav("83") is ag                                # lo ya guardado sigue sirviendo
    finally:
        fp.get_json = originales[0]
        fp._AGENDAS.clear()
        fp._AGENDAS.update(originales[1])
        fp._AGENDA_PAUSA[:] = originales[2]


def test_los_favoritos_se_guardan_y_vuelven():
    import tempfile
    import types
    from pathlib import Path
    originales = (fp.st, fp.freg._DIR, fp.freg._restaurar, fp.rgh.encolar)
    subidos = []
    with tempfile.TemporaryDirectory() as tmp:
        fp.st, fp.freg._DIR = types.SimpleNamespace(session_state={}), Path(tmp)
        fp.freg._restaurar, fp.rgh.encolar = lambda: None, lambda ruta, base: subidos.append(ruta.name)
        try:
            eqs = fp._equipos_del_dia(_CRUDOS)
            assert fp.favoritos() == []
            fp._alternar_fav(eqs["83"])
            fp._alternar_fav(eqs["359"])
            assert [f["nombre"] for f in fp.favoritos()] == ["Barcelona", "Arsenal"] and subidos == ["favoritos_equipos.json"] * 2
            fp.st.session_state = {}                                   # otra sesión (o la app reiniciada): los lee del archivo
            assert fp.favoritos() == [{"id": "83", "nombre": "Barcelona", "logo": eqs["83"]["logo"]},
                                      {"id": "359", "nombre": "Arsenal", "logo": eqs["359"]["logo"]}]
            fp._alternar_fav(eqs["83"])                                # tocarlo otra vez lo quita
            fp.st.session_state = {}
            assert [f["id"] for f in fp.favoritos()] == ["359"]
            fp.st.session_state["fut_px_favoritos"] = {"quitar": {"id": "359", "n": 1}}    # la ✕ del botón «Favoritos»
            fp._fav_quitado()
            fp.st.session_state = {}
            assert fp.favoritos() == [] and len(subidos) == 4
            fp._alternar_fav(eqs["359"])
            (Path(tmp) / "favoritos_equipos.json").write_text("{roto", encoding="utf-8")
            fp.st.session_state = {}
            assert fp.favoritos() == []                                # archivo dañado: sin favoritos, sin romper la página
        finally:
            fp.st, fp.freg._DIR, fp.freg._restaurar, fp.rgh.encolar = originales


def _pagina_proximos():
    import football_proximos
    football_proximos.proximos_todas()


def test_elegir_un_equipo_deja_solo_sus_partidos_con_la_simulacion_abierta():
    import sys
    import tempfile
    import types
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    falso = types.SimpleNamespace(espn_sin_probar=lambda claves: [], _liga_defecto=lambda c: None, _actualizar=lambda: None)
    originales = (sys.modules.get("football"), fp._partidos_de_todas, fp._lo_que_este, fp._mapas, fp._guardar_lineas_seguro,
                  fp._exportar_auto, fp.freg._DIR, fp.freg._restaurar, fp.rgh.encolar)
    componente = fp._componente_buscador, fp._componente_favoritos
    with tempfile.TemporaryDirectory() as tmp:
        sys.modules["football"] = falso                                # sin el módulo real: no arranca descargas
        fp._partidos_de_todas = lambda dia: [(n, e, {**p, "local": dict(p["local"]), "visita": dict(p["visita"])}) for n, e, p in _CRUDOS]
        fp._lo_que_este, fp._mapas = lambda tareas, espera: ({c: None for c in tareas}, []), lambda cargadas: ({}, {}, False)
        fp._guardar_lineas_seguro = fp._exportar_auto = lambda *a: None
        fp.freg._DIR, fp.freg._restaurar, fp.rgh.encolar = Path(tmp), lambda: None, lambda ruta, base: None
        try:
            at = AppTest.from_function(_pagina_proximos, default_timeout=60)
            at.session_state["fut_prox_dia"] = "Hoy"
            clave = f"fut_px_equipo_{fp._hoy():%Y%m%d}"
            titulo = lambda: next(m.value for m in at.markdown if "Próximos partidos" in m.value)               # noqa: E731
            se_ve = lambda nombre: any(nombre in m.value for m in at.markdown)                                 # noqa: E731
            at.run()
            assert not at.exception and "3 partidos" in titulo() and se_ve("Arsenal") and at.session_state[clave] is None
            at.session_state["fut_px_abiertos"] = {"903"}              # uno abierto a mano antes de buscar
            at.session_state[clave] = "83"                             # lo que deja el buscador al elegir
            at.run()
            assert not at.exception and "los 2 partidos de Barcelona" in titulo() and se_ve("Sevilla") and not se_ve("Arsenal")
            assert at.session_state["fut_px_abiertos"] == {"901", "903", "905"}       # los suyos se abren solos
            assert at.button(key="fut_px_fav_btn").label == "Añadir a favoritos"
            at.button(key="fut_px_fav_btn").click().run()
            assert at.button(key="fut_px_fav_btn").label == "Quitar de favoritos"
            assert json.loads((Path(tmp) / "favoritos_equipos.json").read_text(encoding="utf-8"))[0]["nombre"] == "Barcelona"
            at.button(key="fut_px_comp_limpiar").click().run()        # «Ver todas»
            assert not at.exception and at.session_state[clave] is None and "3 partidos" in titulo()
            assert at.session_state["fut_px_abiertos"] == {"903"}      # se cierra lo que se abrió solo; lo abierto a mano sigue
            assert se_ve("Arsenal")
            fp._componente_buscador = fp._componente_favoritos = lambda: None   # Streamlit sin componentes v2: lista y desplegable simples
            at.run()
            assert not at.exception and at.selectbox(key=f"{clave}_lista").value is None
            assert at.session_state[f"{clave}_fav"] is None            # el desplegable de favoritos (con Barcelona) se dibujó
            at.selectbox(key=f"{clave}_lista").set_value("359").run()
            assert not at.exception and at.session_state[clave] == "359" and "el partido de Arsenal" in titulo()
        finally:
            (football, fp._partidos_de_todas, fp._lo_que_este, fp._mapas, fp._guardar_lineas_seguro, fp._exportar_auto, fp.freg._DIR,
             fp.freg._restaurar, fp.rgh.encolar) = originales
            fp._componente_buscador, fp._componente_favoritos = componente
            if football is None:
                sys.modules.pop("football", None)
            else:
                sys.modules["football"] = football


def test_tocar_un_favorito_lleva_a_su_partido_en_vivo_o_avisa_el_proximo():
    import sys
    import tempfile
    import types
    from datetime import timedelta
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    hoy, ahora = fp._hoy(), pd.Timestamp.now(tz=fp.ZONA).floor("min")
    manana = hoy + timedelta(days=1)
    vivo = {**_partido("961", "00:00", _eq(4930, "Ñublense"), _eq(4931, "Huachipato")), "estado": "in", "gl": 1.0, "gv": 0.0,
            "reloj": "67'", "detalle": "67'", "fecha": (ahora - pd.Timedelta(hours=1)).tz_convert("UTC").isoformat()}
    celta = {**_partido("951", "20:00", _eq(85, "Celta Vigo"), _eq(2922, "Getafe")),
             "fecha": pd.Timestamp(f"{manana} 20:00", tz=fp.ZONA).tz_convert("UTC").isoformat()}
    prox = {"ini": pd.Timestamp(f"{hoy + timedelta(days=3)} 21:00", tz=fp.ZONA), "estado": "pre", "rival": "Sevilla", "liga": "LaLiga",
            "espn": "esp.1"}

    def copia(xs):
        return [(n, e, {**p, "local": dict(p["local"]), "visita": dict(p["visita"])}) for n, e, p in xs]
    falso = types.SimpleNamespace(espn_sin_probar=lambda claves: [], _liga_defecto=lambda c: None, _actualizar=lambda: None)
    nombres = ("_partidos_de_todas", "_partidos_en_vivo", "_agenda_fav", "_lo_que_este", "_mapas", "_guardar_lineas_seguro", "_exportar_auto")
    originales = (sys.modules.get("football"), {k: getattr(fp, k) for k in nombres}, fp.freg._DIR, fp.freg._restaurar, fp.rgh.encolar)
    with tempfile.TemporaryDirectory() as tmp:
        sys.modules["football"] = falso                                # sin el módulo real: no arranca descargas
        fp._partidos_de_todas = lambda dia: copia(_CRUDOS if dia == hoy else [(_LIGA.get("esp.1", "esp.1"), "esp.1", celta)] if dia == manana else [])
        fp._partidos_en_vivo = lambda dia: copia([(_LIGA.get("chi.1", "chi.1"), "chi.1", vivo)])
        fp._agenda_fav = lambda i: {"94": [prox]}.get(i, [])
        fp._lo_que_este = lambda tareas, espera: ({c: fn() if isinstance(c, tuple) else None for c, fn in tareas.items()}, [])
        fp._mapas = lambda cargadas: ({}, {}, False)
        fp._guardar_lineas_seguro = fp._exportar_auto = lambda *a: None
        fp.freg._DIR, fp.freg._restaurar, fp.rgh.encolar = Path(tmp), lambda: None, lambda ruta, base: None
        (Path(tmp) / "favoritos_equipos.json").write_text(json.dumps([{"id": i, "nombre": n, "logo": ""} for i, n in (
            ("4930", "Ñublense"), ("85", "Celta Vigo"), ("94", "Valencia"))]), encoding="utf-8")
        fp._COMPS.clear()                                              # los componentes se registran en esta app de prueba
        try:
            at = AppTest.from_function(_pagina_proximos, default_timeout=60)
            at.session_state["fut_prox_dia"] = "Hoy"
            at.run()
            assert not at.exception
            titulo = lambda: next(m.value for m in at.markdown if "Próximos partidos" in m.value)               # noqa: E731

            def tocar(id_eq):   # lo que deja «★ Favoritos» al tocar un equipo (ver _eq_buscado)
                clave = fp._clave_equipo(at.session_state["fut_prox_dia"])
                at.session_state[clave] = id_eq
                at.session_state["fut_px_ir_eq"] = {"id": id_eq, "desde": clave}
                at.run()
                assert not at.exception
                return clave
            desde = tocar("4930")                                      # está jugando: a «En vivo», con su partido
            assert at.session_state["fut_prox_dia"] == "🔴 En vivo" and at.session_state[desde] is None   # «Hoy» queda con todos
            assert at.session_state[f"fut_px_equipo_{hoy:%Y%m%d}v"] == "4930" and "el partido de Ñublense" in titulo()
            tocar("85")                                                # juega mañana: a «Mañana»
            assert at.session_state["fut_prox_dia"] == "Mañana" and at.session_state[f"fut_px_equipo_{manana:%Y%m%d}"] == "85"
            assert "el partido de Celta Vigo" in titulo()
            tocar("94")                                                # no juega hoy ni mañana: se queda y avisa su próximo partido
            assert at.session_state["fut_prox_dia"] == "Mañana" and at.session_state[f"fut_px_equipo_{manana:%Y%m%d}"] == "94"
            assert (f"Valencia no juega este día. Próximo partido: {fp._cuando_txt(prox['ini'])}, contra Sevilla (LaLiga)."
                    in [i.value for i in at.info])
        finally:
            football, funciones, fp.freg._DIR, fp.freg._restaurar, fp.rgh.encolar = originales
            for k, v in funciones.items():
                setattr(fp, k, v)
            fp._COMPS.clear()
            if football is None:
                sys.modules.pop("football", None)
            else:
                sys.modules["football"] = football


def test_el_resumen_del_celular_espera_al_ultimo_partido():
    def dia(hace_h, fin):
        hora = (pd.Timestamp.now(tz=fp.ZONA) - pd.Timedelta(hours=hace_h)).isoformat()
        return {str(i): {"espn": "esp.1", "hora": hora, "local": _fila()["p"]["local"], "visita": _fila()["p"]["visita"],
                         "fin": {"p90": [1, 0]} if i < 6 or fin else None} for i in range(7)}
    tabla = '<div class="pr-t med"><small>Pick total</small><b>▼ Menos 4.5</b><em></em></div>'
    originales = fp.freg.leer_lineas, fp.freg.dias_lineas, fp.freg.cargar, fp._con_resultados, fp._tabla_vista
    fp.freg.dias_lineas, fp.freg.cargar, fp._tabla_vista = lambda: ["2026-11-20"], dict, lambda pid, d: tabla
    textos = []
    try:
        for hace_h, fin in ((1, True), (2, False), (2, True), (4, False), (13, True)):      # en juego · falta uno · todos · ESPN no trae uno · ya es tarde
            fp.freg.leer_lineas = fp._con_resultados = lambda d, ps=dia(hace_h, fin): ps
            textos.append(fp.resumen_celular("2026-11-20"))
    finally:
        fp.freg.leer_lineas, fp.freg.dias_lineas, fp.freg.cargar, fp._con_resultados, fp._tabla_vista = originales
    assert [x is None for x in textos] == [True, True, False, False, True]
    assert textos[2] == "En racha\nMenos de 4.5 goles: 7 seguidas\n\nLas que más aciertan\nMenos de 4.5 goles: 100% (7 de 7)"


def test_la_tabla_lleva_las_tarjetas_de_un_equipo_en_vez_de_los_goles_de_un_equipo():
    """5 dic 2026: «goles de un equipo» se cambió por «tarjetas de un equipo», la línea más pareja (67 %, entre el 66 y el 70 % en cada
    liga). Las tablas guardadas antes con «goles de un equipo» se siguen marcando."""
    f, lineas = _fila(), []
    m = {"tarjetas": {"esperado": 4.5, "eq": [1.6, 2.9]}}
    html = fp._hacer_tabla({"local": f["p"]["local"], "visita": f["p"]["visita"], "sim": {**f["sim"], "ll": 1.3, "lv": .6}, "m": m})
    assert "Pick tarjetas de un equipo" in html and "goles de un equipo" not in html and "hándicap" not in html.lower()
    marcado = fp._marcar_lineas(html, {**f["p"], "fin": {"p90": [3, 1], "tarjetas": 5, "tarjetas_eq": [2, 3]}}, lineas=lineas)
    assert "✓ Recibió 3 tarjetas" in marcado
    x = next(x for x in lineas if x["tabla"] == "Tarjetas de un equipo")
    assert x["p"] >= .6 and 1.37 <= x["cuota"] <= 1.55       # cuota ≈ 1.40–1.50
    assert x["linea"] == "Equipo con menos de 3.5 tarjetas" and x["dice"].startswith("Se cumple si el equipo elegido recibe 3 tarjetas o menos")
    assert "Pick tarjetas de un equipo" not in fp._hacer_tabla({"local": f["p"]["local"], "visita": f["p"]["visita"], "sim": f["sim"], "m": {}})
    viejo = '<div class="pr-t med"><small>Pick goles de un equipo</small><b>BAR ▲ Más 1.5</b><em></em></div>'
    assert "✓ Marcó 3 goles" in fp._marcar_lineas(viejo, {**f["p"], "fin": {"p90": [3, 1]}})


def test_la_tabla_de_un_partido_con_pick_de_ambos_anotan():
    f = _fila()
    d = {"local": f["p"]["local"], "visita": f["p"]["visita"], "sim": {"ll": 1.3, "lv": .6}, "m": {}}      # «No» al 67 %: paga 1.42
    html = fp._hacer_tabla(d)
    assert "Pick ambos anotan" in html and "Ambos anotan: No" in html and "<i>Cuota estimada</i>" in html
    assert "✓ Terminó 2–0" in fp._marcar_lineas(html, {**f["p"], "fin": {"p90": [2, 0]}})
    sin = fp._hacer_tabla({**d, "sim": {"ll": 2.0, "lv": 2.56}})      # «Sí» al 75 %: paga 1.27, fuera del rango, ya no es pick
    assert "Pick ambos anotan" not in sin


def _enlaces(html):
    """{título del recuadro: lo que lleva su botón «Ver» en ?lin=} de una tabla de recuadros."""
    import html as h
    import urllib.parse
    out = {}
    for rot, url in re.findall(r'<small>([^<]*)</small><b>(?:(?!</b>).)*</b><a class="pr-ver" href="([^"]+)"', html):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(h.unescape(url)).query))
        assert (q["s"], q["sl_f_g"], q["sl_f_v"]) == ("⚽ Fútbol", "🛡️ Equipos", "🎯 Líneas")
        out[rot] = q["lin"]
    return out


def test_cada_recuadro_lleva_ver_que_abre_su_linea_en_lineas():
    """Botón «Ver» (5 dic 2026), como el de la NBA: abre Fútbol → Líneas con los dos equipos, el mercado, el lado y la línea del recuadro.
    En «goles de un equipo» el equipo del pick va primero. Las líneas guardadas se siguen leyendo igual con el botón."""
    f = _fila()
    d = {"local": f["p"]["local"], "visita": f["p"]["visita"], "sim": {"ll": 1.3, "lv": .6},
         "m": {"corners": {"esperado": 10.2}, "tarjetas": {"esperado": 4.5, "eq": [1.6, 2.9]}}}
    con = {**d, "local": {**d["local"], "id": "barcelona"}, "visita": {**d["visita"], "id": "celta"}}
    html, sin_ids = fp._hacer_tabla(con), fp._hacer_tabla(d)
    assert "pr-ver" not in sin_ids                                  # sin el equipo en «Líneas» no hay botón
    ver = _enlaces(html)
    assert ver["Pick ambos anotan"] == "barcelona-celta-ambosno"
    assert re.fullmatch(r"barcelona-celta-total-(mas|menos)-\d\.5", ver.get("Pick total") or ver["Total · sin pick"])
    assert re.fullmatch(r"barcelona-celta-corners-(mas|menos)-\d{1,2}\.5", next(v for k, v in ver.items() if "córners" in k))
    assert ver["🟨 Pick tarjetas de un equipo"] == "celta-barcelona-tarjetaseq-menos-3.5"      # pick de la visita: CEL va de Equipo A
    fin = {**f["p"], "fin": {"p90": [2, 0], "corners": 9, "tarjetas": 4, "tarjetas_eq": [1, 3]}}
    a, b = [], []
    fp._marcar_lineas(html, fin, lineas=a)
    fp._marcar_lineas(sin_ids, fin, lineas=b)
    assert a == b and len(a) == 6           # con el 1X2 calibrado (13 dic 2026) entra también «sin empate»: 2-0, se cumple
    assert next(x for x in a if x["tabla"] == "Doble oportunidad")["ok"] is True

    # pick de la visita: CEL va de Equipo A
    p = {"local": {"id": "barcelona"}, "visita": {"id": "celta"}}
    pr = {"rl": "BAR", "rv": "CEL"}
    url = fp.fa._url_lineas(p, pr, "equipo", {"eq": "CEL", "mas": False, "v": 2.5})
    assert url and "lin=celta-barcelona-equipo-menos-2.5" in url
    assert "lin=barcelona-celta-tarjetas-menos-4.5" in fp.fa._url_lineas(p, pr, "tarjetas", {"mas": False, "v": 4.5})
    assert fp.fa._url_lineas({"local": {"id": "barcelona"}, "visita": {}}, pr, "total", {"mas": True, "v": 2.5}) is None


def _abrir(lin, ss=None, por_id=None):
    """football_lineas._abrir_enlace con una sesión y una dirección de mentira. Devuelve (session_state, query_params)."""
    import types
    import football_lineas as fl
    ss = {} if ss is None else ss
    qp = {"lin": lin}
    por_id = por_id or {"barcelona": {"_nacional": False}, "celta": {"_nacional": False}, "espana": {"_nacional": True}, "francia": {"_nacional": True}}
    original, fl.st = fl.st, types.SimpleNamespace(session_state=ss, query_params=qp)
    try:
        fl._abrir_enlace(por_id)
    finally:
        fl.st = original
    return ss, qp


def test_lineas_abre_lo_que_trae_el_boton_ver():
    ss, qp = _abrir("barcelona-celta-tarjetas-menos-4.5")
    assert (ss["fe_a"], ss["fe_b"], ss["ff_grupo_mercado"]) == ("barcelona", "celta", "🟨 Disciplina")
    assert ss["ff_mercado_🟨 Disciplina"] == "Tarjetas (amarillas + rojas) totales del partido"
    assert ss["ff_l5_tarjetas_tot_barcelona_celta"] == 4.5 and ss["ff_lado"] == "Menos de"
    assert ss["ff_ventana"] == 20      # los mismos partidos que cuenta el recuadro
    ss, _ = _abrir("celta-barcelona-equipo-mas-1.5")
    assert (ss["fe_a"], ss["ff_mercado_⚽ Goles"], ss["ff_l5_pf_celta_barcelona"], ss["ff_lado"]) == (
        "celta", "Goles del equipo (más/menos)", 1.5, "Más de")
    ss, _ = _abrir("barcelona-celta-ambossi")
    assert ss["ff_mercado_⚽ Goles"] == "Ambos anotan: Sí" and "ff_lado" not in ss
    ss, _ = _abrir("espana-francia-corners-mas-8.5")              # 14 dic 2026: las selecciones ya traen córners (ESPN), como los clubes
    assert (ss["fe_a"], ss["fe_b"], ss["ff_grupo_mercado_sel"], ss["ff_mercado_🎯 Tiros y córners"], ss["ff_l5_corners_tot_espana_francia"]) == (
        "espana", "francia", "🎯 Tiros y córners", "Córners totales del partido", 8.5)
    ss, _ = _abrir("espana-francia-total-mas-2.5")
    assert ss["ff_grupo_mercado_sel"] == "⚽ Goles" and ss["ff_l5_total_espana_francia"] == 2.5
    for malo in ("barcelona-celta-tarjetas-menos-4", "barcelona-celta-handicap-mas-1.5", "barcelona-noexiste-total-mas-2.5",
                 "barcelona-espana-total-mas-2.5", "<script>-celta-total-mas-2.5"):
        assert not any(k.startswith(("fe_", "ff_")) for k in _abrir(malo)[0])
    # se lee una sola vez; al cambiar de equipos se quita de la dirección
    ss, qp = _abrir("barcelona-celta-total-mas-2.5", {"fut_lin_url_leida": True, "fe_a": "barcelona", "fe_b": "celta", "ff_lado": "Menos de"})
    assert qp and ss["ff_lado"] == "Menos de"
    assert not _abrir("barcelona-celta-total-mas-2.5", {"fut_lin_url_leida": True, "fe_a": "celta", "fe_b": None})[1]


def test_ver_de_los_recuadros_nuevos():
    """Resultado, 1.er tiempo, remates y faltas (5 dic 2026) también llevan «Ver». En X2 y en el empate no válido de la visita, la visita
    va de Equipo A (sus récords de no perder de visita y de ganar)."""
    f = _fila()
    eqs = {"local": {**f["p"]["local"], "id": "barcelona"}, "visita": {**f["p"]["visita"], "id": "celta"}}
    m = {"tp": {"esperado": 9.0}, "tiros": {"esperado": 24.0}, "faltas": {"esperado": 22.0}}
    ver = _enlaces(fp._hacer_tabla({**eqs, "sim": {"ll": 1.5, "lv": 1.1}, "m": m}))
    assert {k: ver.get(k) for k in ("Pick empate no válido", "Pick goles 1.er tiempo", "🎯 Pick remates a puerta", "👟 Pick remates", "🦵 Pick faltas")} == {
        "Pick empate no válido": "barcelona-celta-ganador", "Pick goles 1.er tiempo": "barcelona-celta-primertiempo-mas-0.5",
        "🎯 Pick remates a puerta": "barcelona-celta-tp-mas-7.5", "👟 Pick remates": "barcelona-celta-tiros-menos-26.5",
        "🦵 Pick faltas": "barcelona-celta-faltas-mas-19.5"}

    def resultado(ll, lv):
        return _enlaces(fp._hacer_tabla({**eqs, "sim": {"ll": ll, "lv": lv}, "m": {}})).get("Pick doble oportunidad") or \
            _enlaces(fp._hacer_tabla({**eqs, "sim": {"ll": ll, "lv": lv}, "m": {}})).get("Pick empate no válido")
    assert [resultado(1.1, 1.0), resultado(1.0, 1.1), resultado(0.9, 0.8), resultado(1.1, 1.5)] == [
        "barcelona-celta-dclocal", "celta-barcelona-dcvisita", "barcelona-celta-sinempate", "celta-barcelona-ganador"]
    # cada enlace abre un mercado que existe en «Líneas», dentro de su grupo
    assert all(mercado in fp.fa.fl.MERCADOS_F[grupo] for grupo, mercado in fp.fa.fl.ENLACES.values())
    ss, _ = _abrir("barcelona-celta-primertiempo-mas-0.5")
    assert (ss["ff_grupo_mercado"], ss["ff_mercado_⏱️ Tiempos"], ss["ff_l5_t1_barcelona_celta"], ss["ff_lado"]) == (
        "⏱️ Tiempos", "Total de goles del 1.er tiempo", 0.5, "Más de")
    ss, _ = _abrir("celta-barcelona-dcvisita")
    assert (ss["fe_a"], ss["ff_mercado_🆚 Resultado"]) == ("celta", "Doble oportunidad visita (X2): no pierde de visita")
    ss, _ = _abrir("celta-barcelona-tarjetaseq-menos-3.5")
    assert (ss["ff_mercado_🟨 Disciplina"], ss["ff_l5_tarjetas_celta_barcelona"], ss["ff_lado"]) == (
        "Tarjetas (amarillas + rojas) del equipo", 3.5, "Menos de")


def test_cada_jugador_lleva_ver_que_abre_su_ficha():
    """«Ver» en «Mejores picks de jugadores» (5 dic 2026): abre Fútbol → Jugador con él, su estadística y la línea del pick."""
    import html as h
    import urllib.parse
    picks = [{"nombre": "Lamine Yamal", "k": "123", "stat": "tiros", "texto": "tiros", "linea": 1.5, "conf": .7, "riesgo": False, "hit": "9/12"},
             {"nombre": "Joan García", "k": "456", "stat": "paradas", "texto": "paradas", "linea": 2.5, "conf": .64, "riesgo": False, "hit": "8/12"}]
    p = {"local": {"espn_id": "83", "logo": ""}, "visita": {"espn_id": "85", "logo": ""}}
    pr = {"rl": "BAR", "rv": "CEL", "picks_l": picks, "picks_v": [], "fotos": {}}
    html = fp.fa._mejores_jugadores(p, pr)
    urls = [dict(urllib.parse.parse_qsl(urllib.parse.urlparse(h.unescape(u)).query)) for u in re.findall(r'class="mj-ver" href="([^"]+)"', html)]
    assert [(u["s"], u["sl_f_v"], u["fjug"]) for u in urls] == [("⚽ Fútbol", "🧍 Jugador", "123-83-tiros-1.5"), ("⚽ Fútbol", "🧍 Jugador", "456-83-paradas-2.5")]
    assert [m[0] for m in fp._RE_JUGADOR.findall(html)] == ["Lamine Yamal", "Joan García"]      # las líneas guardadas se siguen leyendo
    assert "fjug=123--tiros-1.5" in fp.fa._url_jugador(picks[0], "l")                               # sin el id de ESPN del equipo
    assert fp.fa._url_jugador({**picks[0], "k": "x1"}, "83") is None


def _abrir_jug(fjug, ss=None):
    import types
    import football_jugador as fj
    import football_lineas as fl
    ss = {} if ss is None else ss
    qp = {"fjug": fjug}
    mundo = [{"jid": "123", "team_id": "99"}, {"jid": "123", "team_id": "83"}, {"jid": "7", "team_id": "83"}]
    original, fl.st = fl.st, types.SimpleNamespace(session_state=ss, query_params=qp)
    try:
        fl._abrir_jugador(mundo, {dato: nombre for nombre, (dato, _) in fj._STATS.items()})
    finally:
        fl.st = original
    return ss, qp


def test_jugador_abre_lo_que_trae_el_boton_ver():
    ss, qp = _abrir_jug("123-83-tiros-1.5")
    assert ss["ff_jug_sel"] == ("123", "83") and ss["ff_j123_stat"] == ss["ff_jug_stat"] == "Tiros"
    assert (ss["ff_j123_linea_Tiros"], ss["ff_j123_lado"], ss["ff_jug_tiempo"], ss["ff_jug_cambio"]) == (1.5, "Más de", "Ambos", "Solo lo suyo")
    assert _abrir_jug("123--paradas-2.5")[0]["ff_jug_sel"] == ("123", "99")          # sin equipo: el primero con ese id
    assert _abrir_jug("123-83-tp-0.5")[0]["ff_j123_stat"] == "A puerta"
    for malo in ("123-83-tiros-1", "123-83-noexiste-1.5", "999-83-tiros-1.5", "x-83-tiros-1.5"):
        assert "ff_jug_sel" not in _abrir_jug(malo)[0]
    ss, qp = _abrir_jug("123-83-tiros-1.5", {"fut_jug_url_leida": True, "ff_jug_sel": ("123", "83")})
    assert qp and "ff_j123_stat" not in ss                                                 # se lee una sola vez
    assert not _abrir_jug("123-83-tiros-1.5", {"fut_jug_url_leida": True, "ff_jug_sel": ("7", "83")})[1]   # cambió de jugador

def test_rachas_de_los_equipos_del_dia():
    """«Rachas de equipos»: la línea que cada equipo viene cumpliendo, sin repetir la que otra más fuerte ya dice."""
    dias = pd.date_range("2026-09-01", periods=10, freq="7D")
    t = pd.DataFrame([{"Equipo": "Rayo", "Date": d, "GF": 2, "GC": 1, "Condicion": "Local" if i % 2 else "Visita"} for i, d in enumerate(dias)]
                     + [{"Equipo": "Celta", "Date": d, "GF": int(i < 5), "GC": 0, "Condicion": "Visita" if i % 2 else "Local"} for i, d in enumerate(dias)])

    def fila(liga, espn, celta_estimado=False):
        def equipo(nombre, abbr):
            return {"nombre": nombre, "abbr": abbr, "logo": "https://a.espncdn.com/x.png", "fd": nombre}
        return {"liga": liga, "espn": espn, "t": t, "clave_t": ("prueba rachas", len(t)), "hora": pd.Timestamp("2026-12-13 18:00", tz=fp.ZONA),
                "p": {"id": espn, "local": equipo("Rayo", "RAY"), "visita": {**equipo("Celta", "CEL"), "estimado": celta_estimado}}}
    r = fp._rachas_equipos([fila("LaLiga (España)", "esp.1"), fila("Champions League", "uefa.champions")])
    assert [(x["lado"], fp._num_racha(x)) for x in r["gana"]] == [("l", "10+")]        # el torneo internacional no cuenta
    assert "g1" not in r and r["g2"][0]["lado"] == "l"                              # «marca gol» ya lo dice «marca 2 o más»
    assert [x["lado"] for x in r["invicto"]] == ["v"] and r["sin_ganar"][0]["n"] == 5  # Celta: 5 empates al final, ninguna derrota
    assert "invicto" not in fp._rachas_equipos([fila("LaLiga (España)", "esp.1", celta_estimado=True)])
    html = fp._rachas_eq_html(r)
    assert "Rachas de equipos" in html and ">10+<" in html and "Gana" in html and "Rayo" in html and "contra Celta, 18:00" in html
    assert fp._rachas_eq_html({}) == "" and fp._rachas_equipos([{"t": None}]) == {}
    tablas = fp._rachas_tablas_html(fp._orden_lineas(r))
    assert 'title="En racha"' in tablas and "Favorito" not in tablas and "Portería a cero" in tablas


def test_las_rachas_cuentan_todos_los_partidos_oficiales():
    """Las rachas cuentan TODOS los partidos oficiales (agenda de ESPN), no solo los de liga: un 1-0 de Europa League corta «más de 1.5
    goles» (con solo la liga, Leverkusen salía con 17 en vez de 7). Los amistosos no cuentan; la racha de solo local o solo visita no va
    en la tabla (Bremen salía con «10+» de local cuando llevaba 3); los córners del partido de copa salen de ESPN y, si ESPN tampoco los
    tiene, la racha se corta ahí. Mientras ESPN no entrega los partidos, el equipo espera (y se piden por detrás)."""
    from unittest.mock import patch
    import football_analisis as fa
    import football_recientes as fr
    hora = pd.Timestamp("2026-12-13 18:00", tz=fp.ZONA)

    def ev(i, slug, gl, gv, local="1", visita="9"):
        return {"id": f"{local}-{visita}-{i}", "fecha": pd.Timestamp("2026-09-01 18:00", tz="UTC") + pd.Timedelta(days=7 * i), "slug": slug,
                "torneo": slug, "neutral": False, "penales": False, "gl": gl, "gv": gv,
                "local": {"id": local, "abbr": "", "nombre": "Local", "logo": ""}, "visita": {"id": visita, "abbr": "", "nombre": "Rival", "logo": ""}}
    marcadores = [("ger.1", 2, 1)] * 6 + [("ger.1", 3, 1), ("uefa.europa", 1, 0), ("ger.1", 2, 1), ("ger.1", 3, 0), ("uefa.europa", 2, 2),
                                         ("ger.1", 1, 1), ("ger.1", 4, 0), ("club.friendly", 0, 0)]
    uno = [ev(i, s, a, b) for i, (s, a, b) in enumerate(marcadores)]
    # «Dos»: pierde 1-2 todas las de visita (3 goles) y empata 0-0 todas las de local; la última, un 0-0 en casa
    dos = [ev(i, "ger.1", 2, 1, local="8", visita="2") if i % 2 == 0 else ev(i, "ger.1", 0, 0, local="2", visita="8") for i in range(14)]
    t = pd.DataFrame([{"Equipo": "Uno", "Date": e["fecha"].tz_convert(None).normalize(), "GF": e["gl"], "GC": e["gv"], "Condicion": "Local",
                       "Corners": 6, "CornersRival": 5} for e in uno if e["slug"] == "ger.1"])
    stats = {"1-9-10": {"1": {"Corners": 7.0}, "9": {"Corners": 5.0}}}     # el 2-2 de Europa: 12 córners (ESPN); el 1-0, sin el dato
    f = {"liga": "Bundesliga (Alemania)", "espn": "ger.1", "t": t, "clave_t": ("prueba oficiales", len(t)), "hora": hora,
         "p": {"id": "p1", "fecha": hora.tz_convert("UTC").isoformat(),
               "local": {"nombre": "Uno", "fd": "Uno", "espn_id": "1"}, "visita": {"nombre": "Dos", "fd": "Dos", "espn_id": "2"}}}
    hay, pedidos = {"ag": False}, []
    with patch.object(fr, "_vale", lambda clave: hay["ag"] or clave[0] != "ag"), \
            patch.object(fr, "_por_detras", lambda clave, fn: pedidos.append(clave) or True), \
            patch.object(fr, "_agenda", lambda espn_id, anio: {"1": uno, "2": dos}[str(espn_id)] if anio == 2026 else []), \
            patch.object(fr, "_stats_partido", lambda e: stats.get(e["id"], {})):
        faltan = []
        assert fp._rachas_equipos([f], faltan) == {} and faltan == ["Uno", "Dos"]       # aún no llegan: se piden por detrás
        assert ("ag", "1", 2026) in pedidos and ("ag", "2", 2025) in pedidos
        hay["ag"] = True
        faltan = []
        r = fp._rachas_equipos([f], faltan)
        ofi = fa.rachas_oficiales(f["p"]["visita"], pd.to_datetime(f["p"]["fecha"], utc=True), [], False)
    assert not faltan

    def de(k):
        return [(x["lado"], fp._num_racha(x)) for x in r.get(k, [])]
    assert de("m15") == [("l", "5")]                         # cortada por el 1-0 de Europa League; el 0-0 amistoso no cuenta
    assert de("g1") == [("l", "13+")] and de("invicto") == [("l", "13+")]     # los 13 oficiales, sin el amistoso
    assert de("c10") == [("l", "5")]                         # el 2-2 de Europa (12 córners de ESPN) sigue; el 1-0, sin dato, la corta
    assert "m25" not in r and "t5" not in r                  # «Dos» solo la cumple de visita: no va; tarjetas, la liga no las trae
    assert (7, "con más de 2.5 goles en el partido", "de visita") in ofi       # en el análisis sí, dicho como «de visita»


def test_ver_de_las_rachas_abre_lineas_con_la_racha():
    """Cada fila de «Rachas de equipos» lleva «Ver»: abre «Líneas» con el equipo en racha de Equipo A, su rival de hoy de Equipo B, el
    mercado y la línea de la racha, y los últimos partidos que la cubren más el que la cortó. Sin el equipo en «Líneas», el botón apagado."""
    from urllib.parse import parse_qs, urlparse
    hora = pd.Timestamp("2026-12-13 18:00", tz=fp.ZONA)
    f = {"liga": "LaLiga (España)", "espn": "esp.1", "hora": hora,
         "p": {"id": "p1", "local": {"nombre": "Barcelona", "abbr": "BAR", "logo": "", "id": "barcelona"},
               "visita": {"nombre": "Celta", "abbr": "CEL", "logo": "", "id": "celta"}}}

    def lin(lado, k, n, tope=False):
        url = fp._url_racha({"f": f, "lado": lado, "n": n, "tope": tope, "sede": ""}, k)
        return url and parse_qs(urlparse(url).query)["lin"][0]
    assert lin("v", "m15", 7) == "celta-barcelona-total-mas-1.5-u10"          # el equipo en racha va de Equipo A; 7 seguidos + el que la cortó
    assert lin("l", "g1", 18) == "barcelona-celta-equipo-mas-0.5-u20" and lin("v", "c10", 4) == "celta-barcelona-corners-mas-9.5-u5"
    assert lin("l", "invicto", 13, tope=True) == "barcelona-celta-nopierde-u25"  # «13+»: los 25 que se pueden ver
    ss, _ = _abrir(lin("v", "m15", 7))
    assert (ss["fe_a"], ss["fe_b"], ss["ff_l5_total_celta_barcelona"], ss["ff_lado"], ss["ff_ventana"]) == ("celta", "barcelona", 1.5, "Más de", 10)
    ss, _ = _abrir(lin("l", "invicto", 13, tope=True))
    assert ss["ff_mercado_🆚 Resultado"] == "Doble oportunidad: gana o empata (no pierde)" and ss["ff_ventana"] == 25 and "ff_lado" not in ss
    assert _abrir(lin("l", "cero", 6))[0]["ff_mercado_⚽ Goles"] == "Portería a cero (el rival no anota)"
    sin = {**f, "p": {**f["p"], "visita": {**f["p"]["visita"], "id": None}}}        # Celta no está en «Líneas»
    assert fp._url_racha({"f": sin, "lado": "l", "n": 5, "tope": False, "sede": ""}, "m15") is None
    # la cartelera se armó antes que la lista de «Líneas»: el id se busca al dibujar el botón
    tarde = {**f, "p": {**f["p"], "visita": {**f["p"]["visita"], "id": None, "espn_id": 85}}}
    from unittest import mock
    with mock.patch.dict(fp._MAPAS, {"espn": {"85": "celta"}}):
        assert "lin=barcelona-celta-total-mas-1.5-u10" in fp._url_racha({"f": tarde, "lado": "l", "n": 7, "tope": False, "sede": ""}, "m15")
    tabla = fp._rachas_tablas_html([("m15", [{"f": f, "lado": "v", "n": 7, "tope": False, "sede": ""},
                                             {"f": sin, "lado": "l", "n": 5, "tope": False, "sede": ""}])])
    assert tabla.count('class="cr-ver"') == 1 and 'class="cr-ver off"' in tabla and "lin=celta-barcelona-total-mas-1.5-u10" in tabla


def test_los_titulos_se_muestran_sin_emoji():
    """Al mostrar el análisis se quita el emoji del principio de los títulos de los recuadros y de las secciones, y el de las rachas. Lo
    guardado no cambia, y los ✓/✗ de los resultados y las tarjetas del árbitro siguen."""
    html = ('<div class="pr-t med pr-cv"><small>🟨 Pick tarjetas</small><b>▼ Menos 3.5</b><span class="pr-fin si">✓ Hubo 3 tarjetas</span><em></em></div>'
            '<details class="plg "><summary>🛡️ Emparejamientos probables</summary><span>🟨 4 🟥 1</span></details>'
            '<span class="mj-x" style="display:block">🔥 5 seguidos · cumplido en 9 de 10</span><span class="pr-fin rac lig">🔥 Racha general 6 seguidas</span>')
    v = fp._sin_iconos(html)
    assert "<small>Pick tarjetas</small>" in v and "<summary>Emparejamientos probables</summary>" in v
    assert '">5 seguidos' in v and '">Racha general' in v
    assert "✓ Hubo 3 tarjetas" in v and "🟨 4 🟥 1" in v
    assert fp._RE_RECUADRO.search(html)[1] == "🟨 Pick tarjetas" and fp._sin_iconos(v) == v


def test_los_recuadros_con_resultado_o_racha_siguen_verdes_en_el_analisis():
    """14 dic 2026: la cartelera pinta claro el recuadro de una línea que acertó, falló o va en racha (.pr-t:has(>.pr-fin…)). En el análisis
    (tarjetas verdes) cada uno de esos fondos tiene su regla con el fondo verde, igual o más específica: sin ella, los de «Racha en la liga»
    salían casi blancos."""
    claras = set(re.findall(r"(?m)^\.pr-t:has\(>([.\w-]+)\)\{background:#", fp._CSS_CARTELERA))
    claras |= set(re.findall(r"\}\.pr-t:has\(>([.\w-]+)\)\{background:#", fp._CSS_CARTELERA))
    assert {".pr-fin.si", ".pr-fin.no", ".pr-fin.rac", ".pr-fin.rac.lig"} <= claras
    verdes = set()
    for sel, cuerpo in re.findall(r"(?m)^:is\(\.cr-ana,\.pxr-tab\) \.pr-t([^{]*)\{([^}]*)\}", fp._CSS_TARJETAS):
        if "background:var(--k-bg)" in cuerpo:
            verdes |= set(re.findall(r":has\(>([.\w-]+)\)", sel))
    assert claras <= verdes, claras - verdes


# ---------------------------------------------------------------------------
# «⭐ Lo más seguro contra este rival» en el Historial (14 dic 2026)
# ---------------------------------------------------------------------------
_EQ_SEG = {"local": {"nombre": "Guadalajara", "abbr": "GDL", "espn_id": "219"}, "visita": {"nombre": "Cruz Azul", "abbr": "CAZ", "espn_id": "218"}}
_TABLA_SEG = ('<div class="pr-t med"><small>🟨 Pick tarjetas</small><b>▲ Más 3.5</b><a class="pr-ver" href="?lin=1-2-tarjetas-mas-3.5" title="Ver">Ver</a>'
              '<span>Prob</span></div>'
              '<div class="pr-t med"><small>🎯 Pick remates a puerta</small><b>▼ Menos 10.5</b><a class="pr-ver" href="?lin=1-2-tp-menos-10.5" title="Ver">Ver</a></div>'
              '<div class="pr-t med"><small>Pick empate no válido</small><b><img class="pr-esc" src="x.png" alt="">GDL gana</b></div>')


def _caja_seg(linea=("Menos de 10.5", "🎯 Remates a puerta del partido", 70), jugador=("Andrés Gudiño · 2+ paradas", 83)):
    """El cuadro «Lo más seguro» tal como queda en la tarjeta guardada; sin `jugador`, el aviso de que ninguno paga lo pedido."""
    def caja(rot, tit, sub, pc):
        return (f'<div class="fx-seg-c"><small>{rot}</small><div class="fx-seg-l"><span class="fx-seg-cara"><img src="c.png"></span><strong>{tit}<i>{sub}</i></strong>'
                f'<span class="fx-seg-pc"><b>{pc}%</b><i>confianza</i></span></div><div class="fx-seg-f"></div></div>')
    j = (caja("Jugador", jugador[0], "CAZ · contra GDL", jugador[1]) if jugador else
         '<div class="fx-seg-c"><small>Jugador</small><span class="fx-seg-v">Ningún pick de jugador paga entre 1.37 y 1.55.</span></div>')
    return f'<div class="fx-seg"><div class="fx-seg-g">{caja("Línea del partido", *linea)}{j}</div></div>'


def _entrada_seg(**extra):
    pk = {"nombre": "Andrés Gudiño", "k": "224752", "stat": "paradas", "texto": "paradas", "linea": 1.5, "conf": 0.78, "ok": None, "real": None}
    return {"id": "401938872", "liga_espn": "mex.1", "dia": "2026-12-13", "fecha": "2026-12-14T02:07Z", **_EQ_SEG,
            "final": {"gl": 2, "gv": 1}, "picks_l": [], "picks_v": [pk], "jug_ok": False,
            "lineas": {"_segura": ["🎯 Remates a puerta del partido", "Menos de 10.5"], "_segura_j": ["224752", "paradas", 1.5]}, **extra}


def _con_stubs(prueba, vista="", fin=None):
    """Corre `prueba` con la tarjeta guardada `vista` y los resultados del día `fin` (sin disco ni red)."""
    originales = fp.freg._leer_vista, fp._con_resultados
    fp.freg._leer_vista = lambda clave: {"html": vista}
    fp._con_resultados = lambda dia: {"401938872": {"fin": fin}} if fin else {}
    try:
        return prueba()
    finally:
        fp.freg._leer_vista, fp._con_resultados = originales


def test_lo_mas_seguro_guarda_el_recuadro_de_su_linea():
    pr = {"segura": {"linea": {"mercado": "🎯 Remates a puerta del partido", "linea": "Menos de 10.5", "conf": 0.7, "ver": "?lin=1-2-tp-menos-10.5"},
                     "jugador": None}}
    fp.fa._recuadro_de_la_segura(pr, _TABLA_SEG)
    assert (pr["segura"]["linea"]["rot"], pr["segura"]["linea"]["val"]) == ("🎯 Pick remates a puerta", "▼ Menos 10.5")
    s = fp.freg._segura(pr["segura"])
    assert s["linea"]["ok"] is None and s["linea"]["real"] is None and s["jugador"] is None
    assert fp.freg._segura({"linea": None, "jugador": None}) is None and fp.freg._segura(None) is None


def test_lo_mas_seguro_encuentra_el_recuadro_por_su_tipo_y_su_linea():
    assert fp._rot_de_mercado("🎯 Remates a puerta del partido", "Menos de 10.5") == "pick remates a puerta"
    assert fp._rot_de_mercado("⚽ Goles del partido", "Más de 2.5") == "pick total"
    assert fp._rot_de_mercado("⏱️ Goles del 1.er tiempo", "Más de 0.5") == "pick goles 1.er tiempo"
    assert fp._rot_de_mercado("🆚 Resultado del partido", "GDL gana (empate no válido)") == "pick empate no válido"
    assert fp._rot_de_mercado("🆚 Resultado del partido", "GDL o empate") == "pick doble oportunidad"
    assert fp._rot_de_mercado("👟 Remates de Cruz Azul", "Más de 11.5") == "pick remates totales de un equipo"
    assert fp._rot_de_mercado("🟨 Tarjetas de Cruz Azul", "Menos de 2.5") == "pick tarjetas de un equipo"
    assert fp._recuadro_de(_TABLA_SEG, "🎯 Remates a puerta del partido", "Menos de 10.5") == ("🎯 Pick remates a puerta", "▼ Menos 10.5")
    assert fp._recuadro_de(_TABLA_SEG, "🎯 Remates a puerta del partido", "Menos de 9.5") is None       # otra línea: no es ese recuadro
    assert fp._recuadro_de(_TABLA_SEG, "🎯 Remates a puerta del partido", "Más de 10.5") is None
    assert fp._recuadro_de(_TABLA_SEG, "🆚 Resultado del partido", "GDL gana (empate no válido)")[0] == "Pick empate no válido"


def test_lo_mas_seguro_se_marca_al_terminar_el_partido():
    e = _entrada_seg()
    e["segura"] = {"linea": {"mercado": "🎯 Remates a puerta del partido", "linea": "Menos de 10.5", "conf": 0.7, "rot": "🎯 Pick remates a puerta",
                             "val": "▼ Menos 10.5", "ok": None, "real": None}, "jugador": None}
    reg = {"mex.1:401938872": e}
    assert _con_stubs(lambda: fp.resolver_segura(reg), fin={"p90": [2, 1], "tp": 9, "tp_eq": [5, 4]})
    x = e["segura"]["linea"]
    assert x["ok"] is True and x["real"].startswith("Hubo 9 remates a puerta en total") and not x["nulo"]
    assert fp.freg.texto_segura("linea", x, e)[0] is True
    assert not _con_stubs(lambda: fp.resolver_segura(reg), fin={"p90": [2, 1], "tp": 12})      # ya marcada: no se vuelve a tocar
    # en la tarjeta guardada, lo que pasó va dentro del cuadro, bajo «Línea del partido»
    marcada = fp._marcar_segura(_caja_seg(), e)
    assert '<small>Línea del partido</small><span class="fx-seg-r si">✓ Acertó · Hubo 9 remates a puerta' in marcada
    assert '<small>Jugador</small><div' in marcada                       # el jugador no estaba en «segura»: sin marca


def test_lo_mas_seguro_empate_no_valido_y_sin_dato():
    e = _entrada_seg(final={"gl": 1, "gv": 1})
    e["segura"] = {"linea": {"mercado": "🆚 Resultado del partido", "linea": "GDL gana (empate no válido)", "rot": "Pick empate no válido",
                             "val": '<img class="pr-esc" src="x.png" alt="">GDL gana', "ok": None, "real": None}, "jugador": None}
    assert _con_stubs(lambda: fp.resolver_segura({"k": e}))
    assert e["segura"]["linea"]["ok"] is None and e["segura"]["linea"]["nulo"] and "se devuelve" in e["segura"]["linea"]["real"]
    assert fp.freg.texto_segura("linea", e["segura"]["linea"], e) == (None, "Terminó 1–1: se devuelve")
    # remates a puerta sin el dato: se espera; pasados 3 días, queda «sin dato» y no cuenta
    e2 = _entrada_seg(dia=f"{pd.Timestamp.now(tz=fp.ZONA):%Y-%m-%d}")
    e2["segura"] = {"linea": {"rot": "🎯 Pick remates a puerta", "val": "▼ Menos 10.5", "ok": None, "real": None}, "jugador": None}
    assert not _con_stubs(lambda: fp.resolver_segura({"k": e2})) and fp.freg.texto_segura("linea", e2["segura"]["linea"], e2) is None
    e2["dia"] = "2026-12-01"
    assert _con_stubs(lambda: fp.resolver_segura({"k": e2})) and e2["segura"]["linea"]["nd"]
    assert fp.freg.texto_segura("linea", e2["segura"]["linea"], e2) == (None, "Sin dato para comprobarla")


def test_lo_mas_seguro_se_rellena_en_los_guardados_desde_el_13_dic():
    vista = _caja_seg() + f'<div class="pr-tiles">{_TABLA_SEG}</div><div class="cx cxp"></div>'
    e = _entrada_seg()
    assert _con_stubs(lambda: fp.resolver_segura({"mex.1:401938872": e}), vista, fin={"p90": [2, 1], "tp": 11})
    lin, jug = e["segura"]["linea"], e["segura"]["jugador"]
    assert (lin["rot"], lin["conf"], lin["ok"]) == ("🎯 Pick remates a puerta", 0.7, False)
    assert (jug["nombre"], jug["minimo"], jug["lado"], jug["conf"]) == ("Andrés Gudiño", "2+ paradas", "v", 0.83)
    # el registro recordaba un jugador de una vista anterior, pero el cuadro guardado no mostró ninguno: no se inventa
    e = _entrada_seg()
    _con_stubs(lambda: fp.resolver_segura({"mex.1:401938872": e}), _caja_seg(jugador=None))
    assert e["segura"]["jugador"] is None and e["segura"]["linea"]["linea"] == "Menos de 10.5"
    # los de antes del 13 dic no se tocan
    viejo = _entrada_seg(dia="2026-12-12")
    assert not _con_stubs(lambda: fp.resolver_segura({"k": viejo}), vista) and "segura" not in viejo


def test_lo_mas_seguro_resuelve_su_jugador_con_los_demas():
    e = _entrada_seg(picks_v=[])
    e["segura"] = {"linea": None, "jugador": {"nombre": "Andrés Gudiño", "k": "224752", "stat": "paradas", "linea": 1.5, "lado": "v",
                                              "conf": 0.83, "ok": None, "real": None}}
    originales = fp.freg.get_json, fp.freg.fl._parse_resumen
    fp.freg.get_json = lambda *a, **k: {}
    fp.freg.fl._parse_resumen = lambda js: {"218": [{"id": "224752", "stats": {"saves": 4.0}}], "219": []}
    try:
        assert fp.freg._resolver_jugadores(e)
    finally:
        fp.freg.get_json, fp.freg.fl._parse_resumen = originales
    x = e["segura"]["jugador"]
    assert (x["ok"], x["real"]) == (True, 4.0)
    assert fp.freg.texto_segura("jugador", x, e) == (True, "Acertó · tuvo 4")


def test_el_historial_ya_no_lleva_las_tablas_de_resumen():
    """14 dic 2026, a pedido del usuario: fuera «Acierto del modelo», «Picks de jugadores según su confianza» y las dos tablas de
    «⭐ Lo más seguro contra este rival» (y el interruptor de los guardados tarde, que solo servía para esas cuentas)."""
    import inspect
    fuente = inspect.getsource(fp.freg)
    for titulo in ('"##### Acierto del modelo"', '"##### Picks de jugadores según su confianza"',
                   '"##### ⭐ Lo más seguro contra este rival"', '"fut_hist_tarde"'):
        assert titulo not in fuente, titulo
    for nombre in ("_tabla_mercados", "_tabla_confianza", "_tabla_segura", "_lista_segura", "_seccion_segura"):
        assert not hasattr(fp.freg, nombre), nombre
    assert callable(fp.freg.texto_segura)      # la marca de «Lo más seguro» en la tarjeta de cada partido sigue


def test_el_historial_de_tenis_ya_no_lleva_acierto_del_modelo():
    """14 dic 2026, a pedido del usuario: el Historial de tenis tampoco lleva la tabla «Acierto del modelo»."""
    import inspect
    import tenis_registro
    assert '"##### Acierto del modelo"' not in inspect.getsource(tenis_registro)
    assert not hasattr(tenis_registro, "_aciertos") and callable(tenis_registro.panel)
