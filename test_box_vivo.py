"""Pruebas del box en vivo (box_vivo): lectura del resumen de ESPN de la NBA y de fútbol, el reloj y el HTML. Sin red ni pantalla."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import box_vivo as bv  # noqa: E402


def _eq(ha, tid, nombre, corto, abrev, puntos, record, parciales):
    return {"homeAway": ha, "score": str(puntos), "winner": False, "record": [{"type": "total", "summary": record}],
            "linescores": [{"displayValue": str(x)} for x in parciales],
            "team": {"id": tid, "displayName": nombre, "name": corto, "abbreviation": abrev, "logos": [{"href": f"https://a.espncdn.com/{abrev}.png"}]}}


def _atleta(nombre, dorsal, pos, stats, titular=True, en_cancha=False, **k):
    return {"athlete": {"displayName": nombre, "shortName": nombre, "jersey": dorsal, "position": {"abbreviation": pos}},
            "starter": titular, "active": en_cancha, "stats": stats, **k}


def _nba(estado=None, notas=None):
    claves = ["minutes", "points", "rebounds", "assists", "plusMinus"]
    return {"header": {"season": {"type": 2}, "competitions": [{
        "status": estado or {"period": 4, "displayClock": "5:37", "type": {"state": "in", "name": "STATUS_IN_PROGRESS"}},
        "notes": notas if notas is not None else [{"type": "event", "headline": "Emirates NBA Cup - Quarterfinals"}],
        "competitors": [_eq("home", "24", "San Antonio Spurs", "Spurs", "SA", 108, "18-5", [34, 29, 37, 8]),
                        _eq("away", "6", "Dallas Mavericks", "Mavericks", "DAL", 105, "12-9", [33, 15, 38, 19])]}]},
        "boxscore": {
            "players": [{"team": {"id": "24"}, "statistics": [{"keys": claves, "totals": ["", "108", "40", "25", ""], "athletes": [
                _atleta("Victor Wembanyama", "1", "C", ["31", "36", "7", "1", "+13"], en_cancha=True),
                _atleta("De'Aaron Fox", "4", "G", ["29", "16", "9", "11", "+2"]),
                _atleta("Harrison Barnes", "40", "F", ["20", "6", "3", "0", "-1"], titular=False, en_cancha=True),
                {"athlete": {"displayName": "Kelly Olynyk", "shortName": "K. Olynyk"}, "didNotPlay": True, "reason": "COACH'S DECISION", "stats": []}]}]},
                {"team": {"id": "6"}, "statistics": [{"keys": claves, "athletes": [_atleta("Luka <Test>", "77", "PG", ["35", "30", "8", "9", "-3"])]}]}],
            "teams": [{"team": {"id": "24"}, "statistics": [{"name": "fieldGoalsMade-fieldGoalsAttempted", "displayValue": "40-80"},
                                                           {"name": "fieldGoalPct", "displayValue": "50"}, {"name": "totalTurnovers", "displayValue": "9"}]},
                      {"team": {"id": "6"}, "statistics": [{"name": "fieldGoalsMade-fieldGoalsAttempted", "displayValue": "38-85"},
                                                          {"name": "fieldGoalPct", "displayValue": "45"}, {"name": "totalTurnovers", "displayValue": "14"}]}]}}


def test_nba_en_vivo_lee_marcador_jugadores_y_equipos():
    d = bv.leer_nba(_nba())
    izq, der = d["equipos"]
    assert (izq["corto"], der["corto"]) == ("Spurs", "Mavericks")            # el local a la izquierda, como en el resto de la app
    assert d["reloj"] == "C4 - 5:37" and d["vivo"] and d["comp"] == "NBA Cup" and d["nota"] == "Cuartos de final"
    assert d["etq_parciales"] == ["1", "2", "3", "4"] and izq["parciales"] == ["34", "29", "37", "8"] and izq["record"] == "18-5"
    wemby, fox, barnes = izq["jugadores"]
    assert wemby["pos"] == "P" and fox["pos"] == "B" and wemby["en_cancha"] and not fox["en_cancha"]
    assert not barnes["titular"] and barnes["en_cancha"] and wemby["datos"]["points"] == "36"
    assert izq["no_jugaron"] == [("K. Olynyk", "decisión del técnico")] and izq["totales"]["points"] == "108"
    tiros, perdidas = d["stats"]
    assert tiros[:3] == ("Tiros de campo", "40-80 (50%)", "38-85 (45%)") and tiros[5] == -1     # más canastas: mejor el local
    assert perdidas[0] == "Pérdidas" and perdidas[5] == -1                                     # menos pérdidas: mejor el local


def test_nba_reloj_en_cada_momento():
    def reloj(est):
        return bv.leer_nba(_nba(est, []))["reloj"]
    assert reloj({"period": 2, "type": {"state": "in", "name": "STATUS_HALFTIME"}}) == "Descanso"
    assert reloj({"period": 1, "type": {"state": "in", "name": "STATUS_END_PERIOD"}}) == "Fin del C1"
    assert reloj({"period": 5, "displayClock": "2:00", "type": {"state": "in", "name": "STATUS_IN_PROGRESS"}}) == "TP - 2:00"
    assert reloj({"period": 5, "type": {"state": "post", "shortDetail": "Final/OT"}}) == "Final (TP)"
    fin = bv.leer_nba(_nba({"period": 4, "type": {"state": "post", "shortDetail": "Final"}}, []))
    assert fin["reloj"] == "Final" and not fin["vivo"] and fin["comp"] == "NBA" and fin["nota"] == ""
    assert not any(j["en_cancha"] for j in fin["equipos"][0]["jugadores"])       # terminado: nadie «en cancha»


def test_nba_sin_equipos_no_hay_box():
    assert bv.leer_nba({"header": {"competitions": [{"competitors": []}]}}) is None


def _futbol():
    psg = {"id": "160", "displayName": "Paris Saint-Germain", "shortName": "PSG"}
    return {"header": {"league": {"name": "French Ligue 1"}, "competitions": [{
        "status": {"displayClock": "67'", "type": {"state": "in", "name": "STATUS_SECOND_HALF", "shortDetail": "67'"}},
        "competitors": [_eq("home", "179", "Toulouse", "Toulouse", "TOU", 0, "4-5-4", [0]),
                        _eq("away", "160", "Paris Saint-Germain", "Paris Saint-Germain", "PSG", 2, "10-2-1", [2])],
        "details": [
            {"scoringPlay": True, "ownGoal": True, "clock": {"displayValue": "15'"}, "team": psg,
             "participants": [{"athlete": {"id": "1", "shortName": "M. McKenzie"}}]},
            {"scoringPlay": True, "clock": {"displayValue": "30'"}, "team": psg,
             "participants": [{"athlete": {"id": "2", "shortName": "F. Torres"}}, {"athlete": {"id": "3", "shortName": "N. Mendes"}}]},
            {"redCard": True, "clock": {"displayValue": "64'"}, "team": psg, "participants": [{"athlete": {"id": "4", "shortName": "S. Mayulu"}}]},
            {"scoringPlay": True, "shootout": True, "team": psg, "participants": [{"athlete": {"id": "2", "shortName": "F. Torres"}}]}]}]},
        "rosters": [
            {"team": {"id": "179"}, "formation": "4-4-2", "roster": [
                {"starter": True, "jersey": "3", "position": {"abbreviation": "CD-L"}, "athlete": {"id": "1", "displayName": "Mark McKenzie"},
                 "stats": [{"name": "totalGoals", "displayValue": "0"}, {"name": "foulsCommitted", "displayValue": "2"}]},
                {"starter": False, "subbedIn": False, "athlete": {"id": "9", "displayName": "Sin Jugar", "shortName": "S. Jugar"}, "stats": []}]},
            {"team": {"id": "160"}, "formation": "4-2-3-1", "roster": [
                {"starter": True, "subbedOut": True, "jersey": "7", "position": {"abbreviation": "CF"}, "athlete": {"id": "2", "displayName": "Ferran Torres"},
                 "plays": [{"scoringPlay": True, "clock": {"displayValue": "30'"}}, {"substitution": True, "clock": {"displayValue": "81'"}}],
                 "stats": [{"name": "totalGoals", "displayValue": "1"}, {"name": "totalShots", "displayValue": "3"}]},
                {"starter": True, "jersey": "25", "position": {"abbreviation": "LB"}, "athlete": {"id": "3", "displayName": "Nuno Mendes"},
                 "plays": [{"scoringPlay": True, "clock": {"displayValue": "30'"}}], "stats": [{"name": "goalAssists", "displayValue": "1"}]},
                {"starter": True, "jersey": "24", "position": {"abbreviation": "CM-R"}, "athlete": {"id": "4", "displayName": "Senny Mayulu"},
                 "plays": [{"yellowCard": True, "clock": {"displayValue": "56'"}}, {"redCard": True, "clock": {"displayValue": "64'"}}],
                 "stats": [{"name": "redCards", "displayValue": "1"}]},
                {"starter": False, "subbedIn": True, "jersey": "21", "position": {"abbreviation": "SUB"}, "athlete": {"id": "5", "displayName": "Lucas Hernández"},
                 "plays": [{"substitution": True, "clock": {"displayValue": "81'"}}], "stats": []}]}],
        "boxscore": {"teams": [
            {"team": {"id": "179"}, "statistics": [{"name": "possessionPct", "displayValue": "42.6"}, {"name": "saves", "displayValue": "4"},
                                                  {"name": "totalPasses", "displayValue": "463"}, {"name": "accuratePasses", "displayValue": "384"}]},
            {"team": {"id": "160"}, "statistics": [{"name": "possessionPct", "displayValue": "57.4"}, {"name": "saves", "displayValue": "2"},
                                                  {"name": "totalPasses", "displayValue": "639"}, {"name": "accuratePasses", "displayValue": "569"}]}]}}


def test_futbol_goles_asistencias_tarjetas_y_cambios():
    d = bv.leer_futbol(_futbol())
    tou, psg = d["equipos"]
    assert (tou["corto"], d["reloj"], d["vivo"], tou["record_txt"]) == ("Toulouse", "67'", True, "4G 5E 4P")
    assert psg["goles"] == ["M. McKenzie 15' (en contra)", "F. Torres 30'"] and psg["rojas"] == ["S. Mayulu 64'"]   # los penales de la tanda no
    assert tou["goles"] == [] and tou["no_jugaron"] == [("S. Jugar", "")] and tou["formacion"] == "4-4-2"
    mck = tou["jugadores"][0]
    assert mck["pos"] == "DEF" and mck["marcas"] == [("ag", "autogol 15'")]
    torres, mendes, mayulu, lucas = psg["jugadores"]
    assert torres["marcas"] == [("gol", "⚽ 30'"), ("sale", "▼ 81'")] and torres["pos"] == "DEL"
    assert mendes["marcas"] == [("asis", "asist. 30'")]            # dio el pase: no se le cuenta como gol
    assert mayulu["marcas"] == [("amarilla", "56'"), ("roja", "64'")] and mayulu["pos"] == "MED"
    assert lucas["marcas"] == [("entra", "▲ 81'")] and not lucas["titular"]
    stats = {s[0]: s for s in d["stats"]}
    assert stats["Posesión"][1:3] == ("43%", "57%") and stats["Precisión de pase"][1:3] == ("83%", "89%")
    assert stats["Atajadas"][5] == 0                                # más atajadas no es «mejor»: ningún lado resaltado


def test_futbol_reloj_descanso_y_final():
    s = _futbol()
    s["header"]["competitions"][0]["status"] = {"type": {"state": "in", "name": "STATUS_HALFTIME", "shortDetail": "HT"}}
    assert bv.leer_futbol(s)["reloj"] == "Descanso"
    s["header"]["competitions"][0]["status"] = {"type": {"state": "post", "shortDetail": "FT-Pens"}}
    assert bv.leer_futbol(s)["reloj"] == "Final (penales)" and not bv.leer_futbol(s)["vivo"]


def test_html_del_box():
    d = bv.leer_nba(_nba())
    cab = bv._cabecera_html(d)
    assert 'class="bxv-reloj vivo"><i></i>C4 - 5:37' in cab and "(18 - 5)" in cab and "<th>4</th><th>T</th>" in cab
    assert 'class="pierde"' not in cab                                  # en juego no se apaga el marcador de nadie
    tabla = bv._tabla_html(d, d["equipos"][0])
    assert '<i class="cc" title="En cancha"></i>' in tabla and ">Banca<" in tabla and 'class="tot"' in tabla
    assert '<td class="l">36</td>' in tabla                              # el máximo anotador de su equipo, en negrita
    assert "No jugaron: K. Olynyk (decisión del técnico)" in tabla
    assert "Luka &lt;Test&gt;" in bv._tabla_html(d, d["equipos"][1])     # los nombres se escapan
    assert '<b class="mejor">40-80 (50%)</b>' in bv._stats_html(d)
    fin = bv.leer_nba(_nba({"period": 4, "type": {"state": "post"}}, []))
    assert '<span class="pierde">105</span>' in bv._cabecera_html(fin)   # terminado: el que perdió, en gris
    f = bv.leer_futbol(_futbol())
    cab_f = bv._cabecera_html(f)
    assert "F. Torres 30&#x27;" in cab_f and '<span class="r">S. Mayulu 64&#x27;</span>' in cab_f and "bxv-q" not in cab_f
    assert '<span class="mk asis">asist. 30&#x27;</span>' in bv._tabla_html(f, f["equipos"][1])
