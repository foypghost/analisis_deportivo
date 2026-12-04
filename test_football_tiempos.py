"""Fútbol · reparto por tiempos de lo que hizo cada jugador (football_tiempos)."""
import football_tiempos as ft


def _jugada(tipo, texto, *nombres, tiempo=1):
    return {"text": texto, "play": {"type": {"type": tipo}, "period": {"number": tiempo}, "participants": [{"athlete": {"displayName": n}} for n in nombres]}}


def _repartido(*jugadas):
    equipos = {"1": [{"nombre": "Kane", "pos": "F"}, {"nombre": "Félix", "pos": "M"}], "2": [{"nombre": "Kobel", "pos": "G"}, {"nombre": "Can", "pos": "D"}]}
    ft.repartir({"commentary": list(jugadas)}, equipos)
    return {p["nombre"]: p.get("t") for jug in equipos.values() for p in jug}


def test_tiros_por_tiempo_con_su_resultado_y_zona():
    t = _repartido(
        _jugada("shot-on-target", "Attempt saved. Kane (Bayern) header from the centre of the box is saved. Assisted by Félix.", "Kane", "Félix"),
        _jugada("shot-blocked", "Attempt blocked. Kane (Bayern) right footed shot from outside the box is blocked.", "Kane", tiempo=2),
        _jugada("goal", "Goal! Kane (Bayern) from very close range. Assisted by Félix.", "Kane", "Félix", tiempo=2))
    assert t["Kane"] == {"tiros": [1, 2], "tp": [1, 1], "area": [1, 1], "cabeza": [1, 0], "bloq": [0, 1], "goles": [0, 1]}
    assert t["Félix"] == {"pases": [1, 1], "asist": [0, 1]}
    assert t["Kobel"] == {"paradas": [1, 0], "goles_rec": [0, 1]}


def test_la_falta_viene_dos_veces_y_manda_el_texto():
    tiro = _jugada("shot-off-target", "Attempt missed. Kane (Bayern) shot from outside the box.", "Kane")
    t = _repartido(tiro, _jugada("foul", "Foul by Can (Dortmund).", "Kobel", "Félix"),
                   _jugada("foul", "Felix (Bayern) wins a free kick in the defensive half.", "Kobel", "Félix"))
    assert t["Can"] == {"faltas": [1, 0]} and t["Félix"] == {"faltas_rec": [1, 0]} and t["Kobel"] == {}


def test_sin_narracion_no_hay_reparto():
    assert _repartido(_jugada("goal", "Goal! Kane", "Kane"))["Kane"] is None
    assert ft.validos(None, {}) == {}


def test_solo_vale_lo_que_suma_el_total_oficial():
    oficial = {d: 0 for d in ft._OFICIALES}
    bien = ft.validos({"tiros": [1, 2], "tp": [1, 0], "bloq": [0, 2], "faltas": [1, 0]}, {**oficial, "tiros": 3, "tp": 1, "faltas": 2})
    assert bien["tiros"] == [1, 2] and bien["bloq"] == [0, 2] and bien["goles"] == [0, 0] and "faltas" not in bien
    assert "tiros" not in ft.validos({"tiros": [1, 0]}, {**oficial, "tiros": 2})
    assert "fuera" not in ft.validos({"tiros": [1, 0]}, {**oficial, "tiros": 1, "tp": 1})
