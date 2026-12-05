"""«Mejores picks de jugadores» de la NBA (5 dic 2026): cuota de ~1.50 o más y la línea superada en 4 de sus últimos 5 partidos."""
import nba_hoy as H


def _pick(nombre, stat, conf, vals, linea=10.5):
    return {"nombre": nombre, "k": nombre.lower(), "jid": "1", "stat": stat, "conf": conf, "linea": linea, "prom": linea + 2,
            "cuota_est": 1.52, "linea_est": True, "razones": [], "ana": {"vals": vals}}


def _cand(med, nombre="Jugador De Prueba"):
    """Un candidato como los que arma _picks_equipo, sin nada que mueva su promedio."""
    return {"nombre": nombre, "k": nombre.lower(), "jid": "77", "stat": "PTS", "riesgo": False, "faltan": [], "asist": None,
            "m": {"med": {"PTS": med}, "x": {"PTS": {}}, "pf": 112.0},
            "ana": {"n": 10, "vals": [20] * 10, "evts": list(range(10)), "mpg": 32, "cv_min": 0.1, "titular": True, "p_juega": 1.0, "p_pal": 0.0}}


def test_la_linea_del_pick_paga_al_menos_1_48():
    """Casa: 19.5 puntos a 1.87. 17+ pagaría ~1.39 (antes se elegía); ahora el pick es 18+ a ~1.50."""
    props = {"77": {"PTS": {"linea": 19.5, "mas": 1.87, "menos": 1.95}}}
    paga = H._mu_casa(props["77"]["PTS"], "PTS")
    assert H._cuota_linea(paga, "PTS", 16.5) < 1.48 <= H._cuota_linea(paga, "PTS", 17.5)
    for med in (21.0, 25.0):
        (c,) = H._cerrar_picks([_cand(med)], None, props)
        assert c["linea"] == 17.5 and c["cuota_est"] >= H._CUOTA_MIN_JUG == 1.48 and c["conf"] >= H._MJ_MIN == 0.58


def test_el_ranking_pide_racha_y_porcentaje():
    racha = [5, 12, 14, 11, 13, 15]              # superó 10.5 en 5 de los últimos 5
    cuatro = [12, 12, 9, 12, 12, 12]             # 4 de 5
    tres = [12, 9, 12, 9, 12, 12]                # 3 de 5: no entra aunque tenga más %
    picks = [_pick("Uno", "PTS", 0.66, tres), _pick("Dos", "REB", 0.59, cuatro), _pick("Tres", "AST", 0.57, racha),
             _pick("Cuatro", "PTS", 0.62, racha)]
    assert [c["nombre"] for c in H._ranking_mj(picks)] == ["Cuatro", "Dos"]


def test_de_cada_jugador_entra_su_estadistica_en_racha():
    picks = [_pick("Uno", "PTS", 0.70, [12, 9, 9, 12, 12, 12]), _pick("Uno", "REB", 0.60, [12, 12, 12, 12, 12])]
    assert [(c["nombre"], c["stat"]) for c in H._ranking_mj(picks)] == [("Uno", "REB")]


def test_el_recuadro_explica_la_regla():
    html = H._html_mejor_jugador([("AAA", None, [_pick("Dos", "REB", 0.59, [12, 12, 9, 12, 12, 12])]), ("BBB", None, [])])
    assert "Dos" in html and "4 de los últimos 5" in html and "59%" in html
    vacio = H._html_mejor_jugador([("AAA", None, [_pick("Uno", "PTS", 0.70, [9, 9, 12, 12, 12])]), ("BBB", None, [])])
    assert "Uno" not in vacio and "cuota de 1.48 o más" in vacio and "4 de sus últimos 5" in vacio
