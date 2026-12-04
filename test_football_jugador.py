"""Ficha del jugador de fútbol: las barras de un solo tiempo."""
from types import SimpleNamespace as N

import football_jugador as fj


class _D(list):
    def itertuples(self):
        return iter(self)


def _p(tiempos, entra=0, minutos=90):
    return N(tiempos=tiempos, entra=entra, minutos=minutos)


def test_un_tiempo_solo_cuenta_los_partidos_en_que_jugo_ese_tiempo():
    d = _D([_p({"tiros": [1, 3]}), _p({"tiros": [0, 2]}, entra=60, minutos=30), _p({}), _p({"tiros": [2, 0]}, minutos=45), _p({"tiros": [1, 1]}, None, None)])
    assert fj._un_tiempo(d, ["Tiros"], 0) == {"Tiros": [(0, 1, 45), (3, 2, 45), (4, 1, None)]}
    assert fj._un_tiempo(d, ["Tiros"], 1) == {"Tiros": [(0, 3, 45), (1, 2, 30), (4, 1, None)]}


def test_un_tiempo_goles_y_asistencias_usan_los_mismos_partidos():
    d = _D([_p({"goles": [1, 0]}), _p({"goles": [0, 1], "asist": [0, 1]})])
    r = fj._un_tiempo(d, ["Goles", "Asist.", "G+A", "Tiros"], 1)
    assert r == {"Goles": [(1, 1, 45)], "Asist.": [(1, 1, 45)], "G+A": [(1, 2, 45)]}
