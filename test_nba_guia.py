"""Pruebas de nba_guia y de las líneas de jugadores de nba_cuotas, sin red. Ejecutar:  python test_nba_guia.py  (o con pytest)."""
from datetime import date

import nba_cuotas as C
import nba_guia as G


def _tiro(equipo, x, y, puntos, dentro=True, quien=("1",)):
    return {"type": {"text": "Jump Shot"}, "text": "makes shot" + (" (B assists)" if len(quien) > 1 else ""), "shootingPlay": True,
            "scoringPlay": dentro, "pointsAttempted": puntos, "team": {"id": equipo}, "coordinate": {"x": x, "y": y},
            "period": {"number": 1}, "clock": {"displayValue": "5:00"}, "participants": [{"athlete": {"id": i}} for i in quien]}


def test_tiros_por_zona_y_asistencias():
    r = G.resumir_jugadas([_tiro("2", 25, 1, 2), _tiro("2", 14, 14, 2, False), _tiro("2", 48, 0, 3), _tiro("2", 25, 26, 3, quien=("7", "8")),
                           dict(_tiro("2", 25, 14, 1), type={"text": "Free Throw - 1 of 2"}), _tiro("2", -214748340, -214748365, 2)])
    assert r["z"] == {"2": {"pintura": [1, 1], "media": [1, 0], "esquina": [1, 1], "frente": [1, 1]}}
    assert r["a"] == {"8": {"7": 1}}
    assert r["c"] is None                                   # sin último cuarto no hay cierre


def _q4(reloj, tipo, ids, local=100, visita=98):
    return {"type": {"text": tipo}, "text": "", "period": {"number": 4}, "clock": {"displayValue": reloj}, "homeScore": local,
            "awayScore": visita, "participants": [{"athlete": {"id": i}} for i in ids]}


def test_quienes_cierran():
    jugadas = [_q4("11:00", "Jump Shot", ["1"]), _q4("8:00", "Substitution", ["3", "2"]),      # 3 entra por 2, que estaba desde el inicio
               _q4("4:00", "Substitution", ["2", "1"]), _q4("1:00", "Substitution", ["5", "3"]), _q4("20.5", "Jump Shot", ["2"])]
    assert G.resumir_jugadas(jugadas)["c"] == ["2", "3"]     # 1 salió a falta de 4:00 y 5 solo jugó el último minuto
    assert G.resumir_jugadas([dict(p, homeScore=120) for p in jugadas])["c"] is None     # paliza


def _equipo(**k):
    return dict({"fga": 80, "fgm": 40, "tpm": 10, "fta": 20, "oreb": 10, "dreb": 30, "tov": 12}, **k)


def test_equipo_y_cruce():
    serie = [{"pf": 110, "pc": 100, "ortg": 115.0, "drtg": 105.0, "ritmo": 98.0}] * 6
    js = [{"team_id": t, "id": f"{t}{i}", "Jugador": f"J{t}{i}", "Titular": i < 5, "MIN": 24, "PTS": 10} for t in ("1", "2") for i in range(8)]
    cajas = [{"equipos": {"1": _equipo(), "2": _equipo(fgm=32, oreb=6)}, "jugadores": js}] * 6
    jug = [{"z": {"1": {"pintura": [30, 20]}, "2": {"pintura": [20, 10]}}, "c": ["10", "11"]}] * 6
    a, b = G.equipo(serie, cajas, jug, "1"), G.equipo(serie, cajas, jug, "2")
    assert round(a["net"], 1) == 10 and round(a["banca"]) == 30 and round(a["f"]["efg"], 2) == 56.25 and round(a["fr"]["efg"], 2) == 46.25
    assert round(a["z"]["pintura"]) == 40 and round(a["zr"]["pintura"]) == 20
    assert a["cierre"] == {"n": 6, "g": 6, "p": 0, "jug": [("J10", 6), ("J11", 6)]} and b["cierre"] is None
    tiro = G.cruce(a, b, "f", "fr", G.FACTORES)[0]
    assert tiro[1] > tiro[2]                                # el equipo 1 tira mejor
    assert G.equipo(serie[:3], cajas[:3], jug[:3], "1")["net"] is None       # pocos partidos: sin dato, no un número engañoso


def test_duelos_clave():
    base = {"pintura": 48.0, "media": 10.0, "esquina": 9.0, "frente": 24.0}
    a = {"z": dict(base, frente=30.0), "zr": dict(base)}
    b = {"z": dict(base), "zr": dict(base, frente=30.0)}
    d = G.duelos_clave(a, b)
    assert len(d) == 1 and d[0]["lado"] == "l" and d[0]["zona"] == "Triple de frente" and not d[0]["choque"]
    assert G.duelos_clave(a, {"z": dict(base), "zr": dict(base, frente=18.0)})[0]["choque"]
    assert G.duelos_clave({"z": {}, "zr": {}}, b) == []


def test_factores_decisivos():
    a = {"f": {"efg": 58.0, "tov": 12.0, "orb": 25.0, "ftr": 25.0}, "fr": {"efg": 52.0, "tov": 13.0, "orb": 25.0, "ftr": 25.0}}
    b = {"f": {"efg": 52.0, "tov": 13.0, "orb": 25.0, "ftr": 25.0}, "fr": {"efg": 56.0, "tov": 12.0, "orb": 25.0, "ftr": 25.0}}
    d = G.decisivos(a, b, [("local", 2.4), ("bajas", -3.0), ("cansancio", 0.1)])
    assert [x[0] for x in d] == ["efg", "bajas", "local"] and d[0][1] > 0 > d[1][1]        # el local tira mejor, pero le faltan jugadores
    assert G.decisivos({"f": {}, "fr": {}}, b, [("local", 2.4)]) == [("local", 2.4, None, None)]


def test_numeros_que_enganan():
    a = {"t3": (42.0, 36.0), "t3r": (30.0, 36.0), "cierre": {"n": 8, "g": 7, "p": 1, "jug": []}}
    b = {"t3": (36.0, 36.5), "t3r": None, "cierre": None}
    t = G.trampas(("AAA", "BBB"), (a, b), (20, 20), ((), ()), 0.1)
    assert len(t) == 3 and any("42%" in x for x in t) and any("parece mejor" in x for x in t) and any("7 de 8" in x for x in t)
    assert G.trampas(("AAA", "BBB"), (b, b), (20, 20)) == []
    assert len(G.trampas(("AAA", "BBB"), (a, b), (8, 8), (["Uno"], ()), 0.4)) == 4


def test_momento_de_la_temporada():
    assert G.momento(date(2026, 11, 5), 8)[0] == "Inicio de temporada"
    assert G.momento(date(2026, 12, 20), 28)[0] == "Media temporada"
    assert G.momento(date(2027, 2, 3), 50)[0] == "Mercado de traspasos"
    assert G.momento(date(2027, 3, 20), 70)[0] == "Tramo final"
    assert G.momento(date(2027, 5, 2), 82)[0] == "Playoffs y play-in"
    assert "sin mucho en juego" in G.objetivo(14, date(2027, 3, 20)) and G.objetivo(None, date(2027, 3, 20)) == ""


def test_lineas_de_jugadores():
    def x(tipo, valor, cuota, jid="55"):
        return {"type": {"name": tipo}, "athlete": {"$ref": f"http://x/athletes/{jid}?lang=en"}, "current": {"target": {"value": valor}},
                "odds": {"decimal": {"value": cuota}}}
    r = C._lineas_jugadores([x("Total Points", 20.5, "1.87"), x("Total Points", 20.5, "1.93"), x("Rebounds Milestones", 2.0, "1.58"),
                             x("Total Assists", 4.5, "1.80"), x("Total Points", None, "1.80", "56")])
    assert r == {"55": {"PTS": {"linea": 20.5, "mas": 1.87, "menos": 1.93}}}       # una línea sin su par no se usa
    assert C._lineas_jugadores(None) == {}


if __name__ == "__main__":
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_"):
            f()
            print("ok", nombre)
