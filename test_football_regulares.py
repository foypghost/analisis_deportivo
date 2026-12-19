"""Fútbol · el registro por equipos de «Mejores líneas»: en qué es regular cada uno, con sus propios partidos."""
import re
from datetime import datetime, timedelta
from html import unescape

import numpy as np
import pandas as pd

import football as fb
import football_regulares as m

_LIGA = "Serie A (Italia)"
_HOY = datetime(2026, 12, 19)


def _texto(html):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def _tabla(remates=lambda equipo, i: 10 + i % 6, partidos=40):
    """Una liga de 6 equipos: cada semana se enfrentan por parejas. `remates(equipo, jornada)`: los que hace ese equipo ese día."""
    filas, equipos = [], ["Lecce", "Inter", "Roma", "Napoli", "Torino", "Genoa"]
    for i in range(partidos):
        giro = equipos[i % 6:] + equipos[:i % 6]
        for a, b in zip(giro[:3], giro[3:]):
            ra, rb = remates(a, i), remates(b, i)
            filas.append({"Date": _HOY - timedelta(days=7 * (partidos - i)), "HomeTeam": a, "AwayTeam": b, "FTHG": (i + 1) % 3, "FTAG": i % 2, "HTHG": i % 2, "HTAG": 0,
                          "HS": ra, "AS": rb, "HST": ra // 3, "AST": rb // 3, "HC": 4 + i % 4, "AC": 3 + i % 5, "HF": 10, "AF": 10, "HY": i % 4, "AY": 1, "HR": 0, "AR": i % 2,
                          "Temporada": "2026/27", "AvgH": 2.0, "AvgD": 3.5, "AvgA": 3.8, "Avg>2.5": 1.9, "Avg<2.5": 1.95})
    return fb.partidos_por_equipo(pd.DataFrame(filas))


_EQUIPOS = [{"nombre": n, "logo": f"https://a.espncdn.com/i/teamlogos/soccer/500/{100 + i}.png", "espn_id": 100 + i} for i, n in enumerate(("Lecce", "Inter", "Roma", "Napoli", "Torino", "Genoa"))]


def _regular(equipo, i):
    """El Inter siempre remata 18 o más; los demás, entre 6 y 15."""
    return 18 + i % 4 if equipo == "Inter" else 6 + (i * 7 + len(equipo)) % 10


def _armado(indice=None, remates=_regular):
    normal, equipos = m.armar(_LIGA, _tabla(remates), _EQUIPOS, "ita.1", indice or {})
    return normal, {e.nombre: e for e in equipos}


def _guardado(fecha, nombre="Inter", espn_id="101", liga="ita.1", goles=(3, 0), tiros=(25, 4), torneo="Copa Italia"):
    nan = np.nan
    x = np.array([*goles, nan, *tiros, 9, 1, nan, nan, nan, nan], float)
    return {"liga": liga, "nombre": nombre, "espn_id": espn_id, "fecha": fecha, "rival": "Milan", "casa": True, "x": x, "c": np.full(5, nan), "torneo": torneo}


def test_encuentra_en_que_es_regular_cada_equipo():
    normal, eq = _armado()
    x = eq["Inter"].mejores[0]
    # ni «más de 5.5», que la cumplen todos, ni «más de 16.5», que solo la cumple él pero en la que se espera menos de 7 de cada 10
    assert (x.dato, x.lado, x.k, x.n, x.texto) == ("tiros_eq", 0, 20, 20, "Más de 13.5 remates suyos") and abs(x.normal - 1 / 3) < 1e-9
    assert all(y.dato != "tiros_eq" or y.lado == 1 for n, e in eq.items() if n != "Inter" for y in e.mejores)
    assert all(y.k / y.n >= m._CUMPLE and y.p >= m._ESPERA_MIN and y.extra >= m._EXTRA_MIN and y.n >= m._MIN for e in eq.values() for y in e.mejores)


def test_lo_que_se_espera_se_acerca_a_lo_normal_de_la_liga():
    _, eq = _armado()
    x = eq["Inter"].mejores[0]
    assert abs(x.p - (20 + 15 * x.normal) / 35) < 1e-9 and x.p < x.k / x.n                       # 20 de 20 no es 100 %
    tarjetas = m.Linea("tarjetas", 0, 1, 18, 20, .5, 0)
    assert m.DATOS["tarjetas"].peso > m.DATOS["tiros_eq"].peso and tarjetas.x == 2.5              # lo que menos se repite pesa menos
    r = eq["Inter"].reg
    ls = m.lineas(r, "tiros_eq", np.full(17, .5))
    for x in ls:      # el «más» y el «menos» de cada línea se reparten los partidos, y lo que se espera
        otro = next(y for y in ls if y.i == x.i and y.lado != x.lado)
        assert x.k + otro.k == x.n and abs(x.p + otro.p - 1) < 1e-9


def test_con_pocos_partidos_no_se_dice_nada():
    _, equipos = m.armar(_LIGA, _tabla(_regular, partidos=m._MIN - 1), _EQUIPOS, "ita.1", {})
    assert len(equipos) == 6 and all(not e.mejores for e in equipos)
    assert m.elegir({_LIGA: ({}, equipos)}) == [] and m.html_lista({_LIGA: ({}, equipos)}) == ""


def test_los_partidos_que_guarda_la_app_se_suman_a_sus_equipos():
    t = _tabla(_regular)
    reg = m._de_tabla(t, t.reset_index(drop=True).groupby("Equipo").indices["Inter"][-30:])
    ultimo = reg.fechas[-1]
    copa, repetido = _guardado(ultimo + timedelta(days=3)), _guardado(ultimo + timedelta(days=1), goles=(9, 9))
    junto = m.juntar(reg, [repetido, copa])
    assert len(junto.fechas) == m._GUARDA and junto.fechas[-1] == copa["fecha"] and junto.fechas[-2] == ultimo
    assert junto.X[-1, 3] == 25 and junto.torneos[-1] == "Copa Italia" and junto.casa[-1]
    assert (junto.X[-2] == reg.X[-1]).all()                                                       # el mismo partido con la fecha de otra hora: no se repite ni se pisa
    sin = reg._replace(X=np.where(np.arange(len(m._COLS)) >= 3, np.nan, reg.X))                   # una liga sin remates: los pone el partido guardado
    lleno = m.juntar(sin, [repetido])
    assert lleno.X[-1, 3] == 25 and lleno.X[-1, 0] == reg.X[-1, 0] and np.isnan(lleno.X[-2, 3])
    assert m.juntar(reg, []) is reg and np.isfinite(reg.X).all()


def test_un_partido_guardado_se_reconoce_por_el_escudo_o_por_el_nombre():
    copa, liga = _guardado(_HOY, liga="ita.coppa_italia"), _guardado(_HOY, espn_id=None, torneo="Serie A")
    indice = {("e", "101"): [copa], ("n", "ita.1", "Inter"): [liga]}
    assert m._suyos(indice, _EQUIPOS[1], "ita.1")[0]["torneo"] == "Copa Italia"
    assert m._suyos(indice, {"nombre": "Inter", "espn_id": None}, "ita.1")[0]["torneo"] == ""    # de su liga: sin etiqueta
    assert m._suyos(indice, _EQUIPOS[0], "ita.1") == [] and m._suyos(indice, {"nombre": "Inter", "espn_id": None}, "eng.1") == []


def test_lee_los_partidos_terminados_del_historial():
    logo = "https://a.espncdn.com/i/teamlogos/soccer/500/{}.png".format
    base = {"hora": "2026-12-17T22:00:00-03:00", "liga": "Copa Italia", "espn": "ita.coppa_italia", "linea": 2.5, "local": {"nombre": "Lecce", "logo": logo(100)},
            "visita": {"nombre": "Inter", "logo": logo(101)}, "cuotas": {"ml": {"local": 3.0, "empate": 3.5, "visita": 2.1}, "over": 1.8, "under": 2.0}}
    fin = {"p90": [1, 2], "min": [10, 50, 80], "tiros_eq": [8, 15], "tp_eq": [3, 6], "corners_eq": [4, 7], "tarjetas_eq": [3, 1]}
    original = m.freg.leer_lineas
    m.freg.leer_lineas = lambda d: {"1": {**base, "fin": fin}, "2": {**base, "fin": {"nota": "Aplazado"}}, "3": base, "4": {**base, "linea": 3.0, "fin": {"p90": [0, 0]}}}
    try:
        lecce, inter, sin, _ = m._guardados_dia("2026-12-17", "prueba")
    finally:
        m.freg.leer_lineas = original
    assert lecce["espn_id"] == "100" and lecce["casa"] and not inter["casa"] and inter["rival"] == "Lecce" and lecce["fecha"] == datetime(2026, 12, 18)      # en hora universal
    assert lecce["x"].tolist() == [1, 2, 1, 8, 15, 3, 6, 4, 7, 3, 1] and inter["x"].tolist() == [2, 1, 1, 15, 8, 6, 3, 7, 4, 1, 3]
    assert lecce["c"].tolist() == [3.0, 3.5, 2.1, 1.8, 2.0]
    assert np.isnan(sin["x"][2:]).all() and np.isnan(sin["c"][3:]).all()                          # sin estadísticas, y con la línea de 3: no es la de 2.5


def test_una_liga_sin_remates_usa_lo_normal_de_las_demas():
    t = _tabla(_regular).assign(Tiros=np.nan, TirosRival=np.nan)
    normal = m.normales(t)
    assert tuple(normal["tiros_eq"]) == m.DATOS["tiros_eq"].normal and normal["goles"][1] != m.DATOS["goles"].normal[1]
    for d in m.DATOS.values():
        assert len(d.normal) == len(d.lineas) and all(a >= b for a, b in zip(d.normal, d.normal[1:])) and d.mercado in m.MERCADOS


def test_la_lista_va_del_mas_regular_al_que_menos_y_se_filtra():
    normal, eq = _armado()
    listas = {_LIGA: (normal, list(eq.values()))}
    filas = m.elegir(listas)
    assert filas[0][0].nombre == "Inter" and [x.extra for _, x in filas] == sorted((x.extra for _, x in filas), reverse=True)
    assert all(m.DATOS[x.dato].mercado == "Remates" for _, x in m.elegir(listas, "Remates")) and m.elegir(listas, liga="La Liga (España)") == []
    por = [x.k / x.n for _, x in m.elegir(listas, orden=m.ORDENES[1])]
    assert por == sorted(por, reverse=True)
    t, x = _texto(m.html_lista(listas)), filas[0][1]
    assert f"Inter Serie A, Italia {x.texto} normal en su liga, {x.normal:.0%} 100% 20 de 20 {x.p:.0%} se espera" in t
    assert f"Inter: más de {x.x:g} remates suyos en 20 de sus últimos 20 partidos." in t and f"vale la pena si tu casa paga {m._cuota(x.p)} o más" in t
    assert "Los más regulares en cada estadística" in t and "Los más regulares en cada estadística" not in _texto(m.html_lista(listas, "Remates"))


def test_el_registro_de_un_equipo_trae_sus_lineas_y_sus_partidos():
    normal, eq = _armado({("e", "101"): [_guardado(_HOY - timedelta(days=3), liga="ita.coppa_italia")]})
    e, x = eq["Inter"], eq["Inter"].mejores[0]
    t = _texto(m.html_equipo(e, normal))
    assert "Sus últimos 20 partidos, el más reciente el 16 de diciembre." in t and "vs Milan Copa Italia 16/12 3–0 25–4 9–1 — —" in t
    assert "Remates suyos" in t and "Córners del partido" in t and "Cada estadística" in t and "Partido a partido" in t
    sedes = m._sedes(e.reg, x)
    casa, fuera = re.match(r"(\d+) de \1 en casa, (\d+) de \2 fuera, 5 de los últimos 5$", sedes).groups()
    assert int(casa) + int(fuera) == 20
    solo = _texto(m.html_equipo(e, normal, "Córners"))
    assert "Córners suyos" in solo and "Remates suyos" not in solo and "No es regular en córners" in solo and "¿Habría dado dinero?" not in solo


def test_dice_si_habria_dado_dinero_con_las_cuotas_de_la_casa():
    reg = m.Registro([_HOY - timedelta(days=7 * i) for i in range(12)][::-1], ["Milan"] * 12, np.array([True, False] * 6),
                     np.tile([2., 0, 1, 10, 5, 4, 2, 5, 3, 1, 2], (12, 1)), np.tile([2.0, 3.5, 4.0, 1.9, np.nan], (12, 1)), [""] * 12)
    e = m.Equipo("x|Inter", "Inter", _LIGA, "", "", "", reg, ())
    t = _texto(m._dinero(e))
    assert "Gana 100% 12 de 12 +24.0 u" in t                                                       # 6 en casa a 2.0 y 6 fuera a 4.0
    assert "Más de 2.5 goles en el partido 0% 0 de 12 −12.0 u" in t and "Menos de 2.5" not in t
    assert m._dinero(e._replace(reg=reg._replace(C=np.full((12, 5), np.nan)))) == ""


def test_la_cuota_minima_se_redondea_hacia_arriba():
    assert (m._cuota(.5), m._cuota(.71), m._cuota(.8), m._cuota(1.0), m._cuota(0)) == ("2.00", "1.41", "1.25", "1.00", "—")


def test_al_abrir_un_equipo_se_piden_los_remates_que_su_liga_no_trae():
    normal, eq = _armado()
    e, pedidos, original = eq["Inter"], [], m.fr.ultimos
    sin = e._replace(reg=e.reg._replace(X=np.where(np.arange(len(m._COLS)) >= 3, np.nan, e.reg.X)), mejores=())
    t = _tabla(_regular)
    espn = t[t.Equipo == "Inter"].tail(20).assign(GFPro=0, GCPro=0, Torneo="Italian Serie A", TorneoSlug=["ita.1"] * 19 + ["uefa.champions"])
    m.fr.ultimos = lambda *a, **k: pedidos.append((a, k)) or espn
    try:
        assert m.con_estadisticas(e, normal) is e and pedidos == []                                # su liga ya los trae: no se pide nada
        lleno = m.con_estadisticas(sin, normal)
        assert pedidos == [(("101", "Inter", 20, "ita.1"), {"solo_oficiales": True})]              # los amistosos no cuentan
        assert lleno.mejores[0].dato == "tiros_eq" and np.isfinite(lleno.reg.C[:, 0]).all()
        assert lleno.reg.torneos == [""] * 19 + ["Champions League"]                               # solo se nombra el torneo que no es su liga
        m.fr.ultimos = lambda *a, **k: 1 / 0
        assert m.con_estadisticas(sin, normal) is sin                                              # si ESPN falla, queda como estaba
        m.fr.ultimos = lambda *a, **k: pd.DataFrame()
        assert m.con_estadisticas(sin, normal) is sin
    finally:
        m.fr.ultimos = original


def test_en_las_ligas_de_fotmob_los_remates_salen_de_fotmob():
    """Beitar Jerusalem (19 dic 2026): ESPN lo tiene, pero no publica sus remates; se le pedían a ESPN y quedaba sin ellos."""
    normal, eq = _armado({("e", "101"): [_guardado(_HOY - timedelta(days=3), liga="isr.cup")]})
    e, t, pedidos = eq["Inter"], _tabla(_regular), []
    sin = e._replace(liga_espn="isr.1", mejores=(), reg=e.reg._replace(X=np.where(np.arange(len(m._COLS)) >= 3, np.nan, e.reg.X)))
    originales = m.fr.ultimos, m.football_espn.completar_stats_fotmob, fb._liga_defecto
    m.fr.ultimos = lambda *a, **k: pedidos.append("espn") or pd.DataFrame()
    m.football_espn.completar_stats_fotmob = lambda slug, filas, n: pedidos.append(slug) or filas
    fb._liga_defecto = lambda c: type("Liga", (), {"t": t})
    try:
        lleno = m.con_estadisticas(sin, normal)
    finally:
        m.fr.ultimos, m.football_espn.completar_stats_fotmob, fb._liga_defecto = originales
    assert sin.espn_id == "101" and pedidos == ["isr.1"] and lleno.mejores[0].dato == "tiros_eq"
    assert lleno.reg.rivales[-1] == "Milan" and lleno.reg.torneos[-1] == "Copa Italia" and len(lleno.reg.fechas) == m._GUARDA      # la copa guardada sigue


def test_cambiar_de_filtro_no_vuelve_a_mirar_todas_las_ligas():
    armadas, listas, vista = [], dict(m._LISTAS), dict(m._VISTA)
    originales = m._guardados, m._liga, fb.LIGAS, fb.LIGAS_AMERICA, fb.liga_espn_lista
    version = [1]

    def liga(clave, indice, v):
        armadas.append(clave)
        m._LISTAS[clave], m._VISTA[clave] = (v, ("normal", [clave, v])), (v, m.time.time())
        return m._LISTAS[clave][1]
    m._LISTAS.clear(), m._VISTA.clear()
    m._guardados, m._liga = lambda hoy: ({}, version[0]), liga
    fb.LIGAS, fb.LIGAS_AMERICA, fb.liga_espn_lista = {"prueba A": "A"}, {"prueba B": "B"}, lambda c, prioridad=True: None
    try:
        assert list(m.todas("2026-12-19")[0]) == ["prueba A", "prueba B"] and sorted(armadas) == ["prueba A", "prueba B"]
        m.todas("2026-12-19")
        assert len(armadas) == 2
        version[0] = 2                                                                             # terminó un partido: se rehacen
        assert m.todas("2026-12-19") == ({"prueba A": ("normal", ["prueba A", 2]), "prueba B": ("normal", ["prueba B", 2])}, []) and len(armadas) == 4
    finally:
        m._guardados, m._liga, fb.LIGAS, fb.LIGAS_AMERICA, fb.liga_espn_lista = originales
        m._LISTAS.clear(), m._VISTA.clear()
        m._LISTAS.update(listas), m._VISTA.update(vista)


def _pagina():
    import football_regulares
    football_regulares.vista("2026-12-19")


def test_la_vista_filtra_y_abre_un_equipo():
    from streamlit.testing.v1 import AppTest
    normal, eq = _armado()
    original = m.todas
    m.todas = lambda hoy: ({_LIGA: (normal, list(eq.values()))}, [])
    try:
        at = AppTest.from_function(_pagina, default_timeout=60)
        at.run()
        assert not at.exception and [s.label for s in at.selectbox] == ["Equipo", "Estadística", "Liga", "Ordenar por"] and at.selectbox[0].value is None
        assert at.selectbox[0].options[0] == "Genoa · Serie A, Italia" and any("Equipo por equipo" in x.value for x in at.markdown)
        at.selectbox[1].set_value("Tarjetas").run()
        assert not at.exception and not any("remates suyos" in x.value for x in at.markdown)
        at.selectbox[1].set_value(m.TODAS).run()
        at.selectbox[0].set_value(f"{_LIGA}|Inter").run()
        assert not at.exception and any("Partido a partido" in x.value for x in at.markdown) and at.selectbox[2].disabled
        m.todas = lambda hoy: ({}, [])
        at.run()
        assert not at.exception and "No se pudieron cargar" in at.warning[0].value
    finally:
        m.todas = original
