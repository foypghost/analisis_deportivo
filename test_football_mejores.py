"""Fútbol · «Mejores líneas»: cuántas veces acierta cada línea en los partidos guardados y si es rentable."""
import json
import re

import pandas as pd

import football_mejores as m

_CUOTAS = {"ml": {"local": 1.95, "empate": 3.85, "visita": 3.6}, "over": 1.61, "under": 2.3}


def _partido(gl, gv, **otros):
    return {"hora": "2026-12-10T17:00:00-03:00", "liga": "Serie A (Italia)", "espn": "ita.1", "linea": 2.5, "cuotas": _CUOTAS,
            "local": {"nombre": "Lecce"}, "visita": {"nombre": "Inter"}, "m": {"corners": {"mas": .5, "menos": .5, "esperado": 10.0}},
            "fin": {"p90": [gl, gv], "min": [10] * (gl + gv), "corners": 11}, **otros}


def _lineas(d):
    return {(t, x): (ok, c) for t, x, ok, c, _ in m.lineas_partido(d)}


def test_mide_cada_linea_del_partido_con_su_cuota():
    r = _lineas(_partido(2, 0))
    assert r["Ganador", "Gana el local"] == (True, 1.95) and r["Ganador", "Empate"] == (False, 3.85)      # las cuotas reales de la casa
    assert r["Goles", "Más de 2.5 goles"] == (False, 1.61) and r["Goles", "Menos de 2.5 goles"] == (True, 2.3)
    ok, cuota = r["Doble oportunidad", "Local o empate (1X)"]
    inv = [1 / 1.95, 1 / 3.85, 1 / 3.6]
    assert ok and abs(cuota - 1 / ((inv[0] + inv[1]) / sum(inv) * 1.05)) < 1e-9                             # la misma cuenta que el recuadro
    assert not r["Doble oportunidad", "Visita o empate (X2)"][0] and r["Doble oportunidad", "Sin empate (12)"][0]
    assert r["Ambos anotan", "Ambos anotan: No"][0] and r["Goles de un equipo", "Local con más de 1.5 goles"][0]
    assert r["Goles de un equipo", "Visita con menos de 0.5 goles"][0] and r["Goles del 1.er tiempo", "Más de 1.5 goles al descanso"][0]
    assert r["Córners", "Más de 10.5 córners"][0] and not r["Córners", "Menos de 10.5 córners"][0]
    assert all(c >= 1.01 for _, c in r.values())
    que = {x: q for _, x, _, _, q in m.lineas_partido(_partido(2, 0))}
    assert que["Más de 10.5 córners"] == "11 córners" and que["Más de 0.5 goles al descanso"] == "2 goles al descanso" and que["Local o empate (1X)"] == ""
    assert not any(t in ("Tarjetas", "Remates") for t, _ in r)                                                # sin pronóstico ni dato, no se miden


def test_lo_que_no_se_puede_medir_no_cuenta():
    empate = _lineas(_partido(1, 1))
    assert empate["Doble oportunidad", "Local o empate (1X)"][0] and empate["Doble oportunidad", "Visita o empate (X2)"][0]
    assert not any(t == "Empate no válido" for t, _ in empate)                                                # empate: se devuelve lo apostado
    assert m.lineas_partido(_partido(1, 0, fin={"nota": "Aplazado"})) == [] and m.lineas_partido(_partido(1, 0, fin=None)) == []
    sin = _lineas(_partido(1, 0, cuotas=None))
    assert sin and {t for t, _ in sin} == {"Córners"}                                                         # sin cuotas de la casa, solo los conteos
    assert "Goles del 1.er tiempo" not in {t for t, _ in _lineas(_partido(1, 0, fin={"p90": [1, 0]}))}
    assert {t for t, _ in _lineas(_partido(1, 0, linea=2.25, m={}))} == {"Ganador", "Doble oportunidad", "Empate no válido"}


def _js(bien, mal, cuota=1.5, tabla="Doble oportunidad", linea="Local o empate (1X)", liga="Serie A (Italia)", dia="2026-12-10"):
    uno = {"tabla": tabla, "linea": linea, "cuota": cuota, "liga": liga, "espn": "ita.1", "hora": f"{dia}T17:00:00-03:00", "partido": "Lecce 1–5 Inter", "dia": dia}
    return [{**uno, "ok": True}] * bien + [{**uno, "ok": False}] * mal


def test_cuenta_aciertos_y_si_es_rentable():
    c = m.contar(_js(80, 20))["Doble oportunidad", "Local o empate (1X)"]
    assert (c["b"], c["n"], round(c["u"], 6)) == (80, 100, 20.0) and m.veredicto(c) == ("si", "Rentable")
    assert abs(m._pide(c) - 1 / 1.5) < 1e-9
    poco = m.contar(_js(68, 32))["Doble oportunidad", "Local o empate (1X)"]                                  # +2: lo mueve la suerte
    assert round(poco["u"], 6) == 2.0 and m.veredicto(poco) == ("poco", "Rentable por poco")
    assert m.veredicto(m.contar(_js(60, 40))["Doble oportunidad", "Local o empate (1X)"]) == ("no", "No rentable")
    # acierta lo fácil y falla lo que paga: el acierto que pide sale de lo que pagó al acertar, y siempre dice lo mismo que la ganancia
    mezcla = m.contar(_js(9, 1, 1.05) + _js(1, 9, 5.0))["Doble oportunidad", "Local o empate (1X)"]
    assert mezcla["u"] < 0 and m._tasa(mezcla) < m._pide(mezcla)
    nunca = m.contar(_js(0, 25))["Doble oportunidad", "Local o empate (1X)"]
    assert m._pide(nunca) is None and "0%" in m.html({("Goles", "Más de 4.5 goles"): nunca}, 25, None)


def test_juntar_los_dias_da_lo_mismo_que_contarlo_todo():
    a = _js(5, 3, 1.3) + _js(2, 2, 1.45, "Goles", "Más de 2.5 goles", "LaLiga (España)")
    b = _js(4, 1, 2.2, dia="2026-12-11") + _js(1, 0, 1.5, "Córners", "Más de 9.5 córners", dia="2026-12-11")
    junto, todo = m.juntar([m.contar(a), m.contar(b)]), m.contar(a + b)
    assert junto.keys() == todo.keys()
    for k in todo:
        for campo in ("n", "b", "ult"):
            assert junto[k][campo] == todo[k][campo]
        assert abs(junto[k]["u"] - todo[k]["u"]) < 1e-9 and abs(junto[k]["v"] - todo[k]["v"]) < 1e-9
        assert junto[k]["ligas"].keys() == todo[k]["ligas"].keys() and junto[k]["bandas"].keys() == todo[k]["bandas"].keys()
    assert {k: t[:2] for k, t in junto["Doble oportunidad", "Local o empate (1X)"]["bandas"].items()} == {1: [5, 8], 4: [4, 5]}


def _texto(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_las_listas_van_de_la_mejor_a_la_peor_y_separan_las_cuotas_estimadas():
    js = (_js(80, 20) + _js(90, 10, 1.05, linea="Visita o empate (X2)") + _js(50, 50, 1.7, "Goles", "Más de 2.5 goles")
          + _js(70, 30, 1.6, "Córners", "Más de 9.5 córners") + _js(5, 0, 1.4, "Goles", "Más de 1.5 goles"))
    html = m.html(m.contar(js), 100, "2026-12-04")
    t = _texto(html)
    assert t.index("Doble oportunidad local (1X) 80 de 100") < t.index("Doble oportunidad visita (X2) 90 de 100") < t.index("Más de 2.5 goles 50 de 100")
    assert "De 3 líneas, 1 gana." in t and "necesita 67% 80% Rentable +20.0 u" in t
    assert t.index("Resultado y goles") < t.index("Córners, tarjetas y remates") < t.index("Más de 9.5 córners 70 de 100")      # aparte
    assert "compárala con la de tu casa" in t
    assert "Con menos de 20 partidos todavía: Más de 1.5 goles (5 de 5)" in t and "Cuenta 100 partidos con resultado y cuota desde el 4 de diciembre" in t
    assert ("Acierta 80 de 100 partidos, más o menos 8 de cada 10. Como paga 1.50 de media, necesita acertar el 67% para no perder y acierta el 80%: gana dinero . "
            "De cada 100 apostados vuelven 120.") in t
    acierto = _texto(m.html(m.contar(js), 100, None, orden="Más aciertos"))
    assert acierto.index("Doble oportunidad visita (X2) 90") < acierto.index("Doble oportunidad local (1X) 80")
    uno = _texto(m.html(m.contar(js), 100, None, mercado="Goles"))
    assert "Más de 2.5 goles" in uno and "Doble oportunidad" not in uno and "córners" not in uno
    assert m.html({}, 0, None) == "" and m.html(m.contar(js), 100, None, mercado="Tarjetas") == ""
    assert "&lt;b&gt;" in m.html(m.contar([{**j, "partido": "<b>x"} for j in _js(20, 0)]), 20, None)


def test_dice_donde_acierta_mas_y_donde_menos():
    ligas = ("LaLiga (España)", 18, 2), ("Serie A (Italia)", 15, 5), ("Premier League (Inglaterra)", 8, 12), ("Ligue 1 (Francia)", 5, 0)
    js = [j for liga, bien, mal in ligas for j in _js(bien, mal, 1.5, liga=liga)] + _js(1, 2, 2.4, liga="")
    js[-1] = {**js[-1], "ok": True, "que": "D&#x27;Ambrosio: 3"}      # lo que pasó, escapado como sale de la tabla guardada
    t = _texto(m.html(m.contar(js), 68, None))
    assert "Donde más acierta es en LaLiga (18 de 20, 90%) y donde menos, en Premier League (8 de 20, 40%)." in t      # Ligue 1, con 5, no se compara
    por_liga = t[t.index("Por liga"):]
    assert por_liga.index("LaLiga 90% 18 de 20 +7.0 u") < por_liga.index("Serie A 75% 15 de 20 +2.5 u") < por_liga.index("Premier League 40% 8 de 20 −8.0 u")
    assert "Ligue 1" not in por_liga and "1.37 a 1.55 71% 46 de 65 +4.0 u Más de 2.00 67% 2 de 3 +1.8 u" in t
    assert "✓ Lecce 1–5 Inter D&#x27;Ambrosio: 3" in t
    justo = _texto(m.html(m.contar(_js(143, 57, 1.41)), 200, None))      # 71.5 % y 70.9 %: con decimales, para que no diga 71 % y 71 %… ni al revés
    assert "gana, pero por muy poco . De cada 100 apostados vuelven 100.8, y con estos partidos todavía puede ser suerte." in justo
    assert m._iguales(489 / 684, 0.712) == ("71.5%", "71.2%") and m._iguales(0.78, 0.716) == ("78%", "72%") and m._iguales(0, None) == ("0%", "")


def test_destaca_la_que_mas_acierta_la_que_mas_gana_y_la_que_mas_pierde():
    js = (_js(90, 10, 1.05) + _js(80, 20, 1.5, linea="Visita o empate (X2)") + _js(50, 50, 1.7, "Goles", "Más de 2.5 goles") + _js(45, 55, 1.9, "Goles", "Menos de 2.5 goles"))
    t = _texto(m.html(m.contar(js), 100, None))
    assert "La que más acierta Doble oportunidad local (1X) 90% 90 de 100 Aun así pierde 5.5 u: acierta mucho, pero solo paga 1.05." in t
    assert "La que más gana Doble oportunidad visita (X2) 80% 80 de 100 Gana 20.0 u pagando 1.50. De cada 100 apostados vuelven 120." in t
    assert "La que más pierde Más de 2.5 goles 50% 50 de 100 Pierde 15.0 u. Necesita acertar el 59% para no perder." in t
    poco = _texto(m.html(m.contar(_js(90, 10, 1.05) + _js(68, 32, 1.5, linea="Visita o empate (X2)") + js[-200:]), 100, None))
    assert "La que más gana Doble oportunidad visita (X2) 68% 68 de 100 Gana 2.0 u pagando 1.50: muy poco para esos partidos, puede ser suerte." in poco
    assert "La que más acierta" not in m.html(m.contar(js), 100, None, mercado="Goles") and "En qué acierta más la app" not in t


def test_los_picks_dicen_en_que_mercado_se_acierta_mas():
    js = (_js(40, 20, 1.45, "Jugadores", "Jugador con 2+ tiros") + _js(12, 3, 1.4, "Jugadores", "Jugador con 1+ falta") + _js(30, 30, 1.45, "Córners", "Más de 9.5 córners")
          + _js(9, 1, 1.45, "Hándicap", "Hándicap +1"))
    t = _texto(m.html(m.contar(js), 145, None, picks=True))
    assert "En qué acierta más la app Donde más acierta es en Jugadores: 52 de 75 (69%). Donde menos, en Córners: 30 de 60 (50%)." in t      # Hándicap, con 10, no
    assert t.index("En qué acierta más la app") < t.index("Línea por línea") and "Con menos de 20 picks todavía: Jugador con 1+ falta (12 de 15)" in t
    assert "En qué acierta más la app" not in m.html(m.contar(js), 145, None, picks=True, mercado="Córners")


def test_las_que_pasan_de_diez_van_detras_de_ver_mas():
    js = [j for i in range(13) for j in _js(20 + i, 10, 1.5, "Goles", f"Línea {i}")]
    html = m.html(m.contar(js), 30, None)
    assert "Ver 3 líneas más" in html and html.index("Línea 3<") < html.index("Ver 3 líneas más") < html.index("Línea 2<")
    assert "Ver 3" not in m.html(m.contar(js), 30, None, mercado="Goles")                                     # un solo mercado: se ve entero


def test_un_dia_que_no_cambio_no_se_vuelve_a_leer():
    leidos, version = [], {"2026-11-03": 1, "2026-11-04": 1}
    dias = {"2026-11-03": {"1": _partido(2, 0)}, "2026-11-04": {"2": _partido(0, 1), "3": _partido(1, 1, espn="hon.1")}}      # hon.1: liga quitada
    originales = m.freg.dias_lineas, m.freg.leer_lineas, m.fp._version_lineas
    m.freg.dias_lineas = lambda: ["2026-11-05", "2026-11-04", "2026-11-03"]
    m.freg.leer_lineas = lambda d: leidos.append(d) or json.loads(json.dumps(dias[d]))
    m.fp._version_lineas = version.get
    try:
        cuentas, total, desde = m.cuenta_todos("2026-11-04")                  # el día siguiente a hoy no cuenta
        c = cuentas["Doble oportunidad", "Local o empate (1X)"]
        assert (c["b"], c["n"], total, desde) == (1, 2, 2, "2026-11-03") and leidos == ["2026-11-03", "2026-11-04"]
        assert [p for _, _, p, _ in c["ult"]] == ["Lecce 2–0 Inter", "Lecce 0–1 Inter"]
        m.cuenta_todos("2026-11-04")
        assert len(leidos) == 2
        version["2026-11-04"], dias["2026-11-04"]["2"] = 2, _partido(3, 1)     # llegó un resultado: solo se relee ese día
        assert m.cuenta_todos("2026-11-04")[0]["Doble oportunidad", "Local o empate (1X)"]["b"] == 2 and leidos[2:] == ["2026-11-04"]
    finally:
        m.freg.dias_lineas, m.freg.leer_lineas, m.fp._version_lineas = originales


def test_los_picks_son_los_mismos_de_lineas_guardadas():
    js = _js(8, 2) + [{**_js(1, 0)[0], "pick": False}, {**_js(1, 0)[0], "cuota": None}]
    originales = m.fp._jugadas, m.freg.leer_lineas, m.freg.cargar
    pedidos = []
    m.fp._jugadas = lambda dia, ps, reg, dias=7: pedidos.append((dia, dias)) or js
    m.freg.leer_lineas, m.freg.cargar = lambda d: {}, lambda: {}
    try:
        cuentas, total, desde = m.cuenta_picks("2026-12-18")
        assert total == 10 and desde == "2026-12-10" and pedidos == [("2026-12-18", None)]      # todos los días, sin los «sin pick»
        assert cuentas["Doble oportunidad", "Local o empate (1X)"]["n"] == 10
    finally:
        m.fp._jugadas, m.freg.leer_lineas, m.freg.cargar = originales


def _pagina():
    import football_mejores
    football_mejores.panel()


def test_la_pestana_abre_por_equipos_y_solo_cuenta_lo_demas_si_se_pide():
    from streamlit.testing.v1 import AppTest
    hoy = f"{m.fp._hoy():%Y-%m-%d}"
    cuentas, buscados, pedidos = m.contar(_js(80, 20) + _js(70, 30, 1.6, "Córners", "Más de 9.5 córners")), [], []
    originales = m.freg.dias_lineas, m.fp._con_resultados, m.cuenta_todos, m.cuenta_picks, m.freg.resolver_y_guardar, m.freg.cargar, m.freq.vista
    dias = [f"{pd.Timestamp(hoy) + pd.Timedelta(days=k):%Y-%m-%d}" for k in (1, 0, -1, -2, -3)]
    m.freg.dias_lineas, m.fp._con_resultados = lambda: dias, lambda d: buscados.append(d) or {}
    m.cuenta_todos = lambda h: pedidos.append("todos") or (cuentas, 100, hoy)
    m.freq.vista = lambda h: m.st.markdown(f"registro por equipos hasta {h}")
    m.cuenta_picks = lambda h: pedidos.append(h) or (m.contar(_js(30, 5, 1.45, "Jugadores", "Jugador con 2+ tiros")), 35, hoy)
    m.freg.resolver_y_guardar, m.freg.cargar = lambda r, forzar=False: r, lambda: {}
    try:
        at = AppTest.from_function(_pagina, default_timeout=60)
        at.run()
        assert not at.exception and buscados == dias[1:4] and pedidos == []
        assert at.radio[0].value == m.EQUIPOS and any(x.value == f"registro por equipos hasta {hoy}" for x in at.markdown)      # lo primero, los equipos
        at.radio[0].set_value(m.TODOS).run()
        assert not at.exception and pedidos == ["todos"]
        assert any("Doble oportunidad local (1X)" in x.value for x in at.markdown)
        assert at.selectbox[0].options == ["Todos", "Doble oportunidad", "Córners"]
        at.selectbox[0].set_value("Córners").run()
        assert not at.exception and not any("Doble oportunidad local" in x.value for x in at.markdown)
        at.radio[0].set_value(m.PICKS).run()
        assert not at.exception and pedidos == ["todos", "todos", hoy] and any("Jugador con 2+ tiros" in x.value for x in at.markdown)
        m.cuenta_picks = lambda h: 1 / 0                                      # si falla, se avisa sin romper la página
        at.run()
        assert not at.exception and "No se pudo armar" in at.warning[0].value
        m.freq.vista = lambda h: 1 / 0
        at.radio[0].set_value(m.EQUIPOS).run()
        assert not at.exception and "registro por equipos" in at.warning[0].value
        m.freg.dias_lineas = lambda: []                                       # sin nada guardado, los equipos salen igual (con los partidos de su liga)
        m.freq.vista = lambda h: m.st.markdown("registro")
        at.run()
        assert not at.exception and any(x.value == "registro" for x in at.markdown)
    finally:
        m.freg.dias_lineas, m.fp._con_resultados, m.cuenta_todos, m.cuenta_picks, m.freg.resolver_y_guardar, m.freg.cargar, m.freq.vista = originales


def test_el_historial_tiene_la_tercera_pestana():
    import inspect
    assert [v.split(" ", 1)[1] for v in m.fp._VISTAS_HIST] == ["Pronósticos por partido", "Líneas guardadas", "Mejores líneas"]
    assert "football_mejores.panel()" in inspect.getsource(m.fp.proximos_todas)
