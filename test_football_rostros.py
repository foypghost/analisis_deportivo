"""Pruebas del emparejado de jugadores con su foto (actualizar_rostros) y del recorte del fondo (football_rostros)."""
import numpy as np
from PIL import Image

import actualizar_rostros as ar
import football_rostros as ro


def _emparejar(jugadores, perfiles):
    mundo = [{"jid": str(n), "nombre": nombre, "nac": nac, "team_id": equipo} for n, (nombre, nac, equipo) in enumerate(jugadores)]
    return ar.emparejar(mundo, {i: (nombre.split(), nac, equipo, 5) for i, (nombre, nac, equipo) in perfiles.items()})


def test_mismo_dia_y_nombre():
    perfiles = {"a": ("jacob murphy", "1995-02-24", "X"), "b": ("josh murphy", "1995-02-24", "Y"), "c": ("alejandro baena", "2001-01-04", "Z")}
    assert _emparejar([("Josh Murphy", "1995-02-24T08:00Z", "1"), ("Jacob Murphy", "1995-02-24", "2")], perfiles) == {"0": "b", "1": "a"}   # gemelos
    assert _emparejar([("Álex Baena", "2001-01-04", "1")], perfiles) == {"0": "c"}                                                          # apellido e inicial
    assert _emparejar([("Otro Baena", "2001-01-04", "1"), ("Álex Baena", "1999-01-04", "1"), ("", None, "1")], perfiles) == {}


def test_una_foto_es_de_un_solo_jugador():
    perfiles = {"a": ("anton miranchuk", "1995-10-17", "X")}
    assert _emparejar([("Alexey Miranchuk", "1995-10-17", "1"), ("Anton Miranchuk", "1995-10-17", "2")], perfiles) == {"1": "a"}


def test_sin_fecha_se_busca_en_su_equipo():
    perfiles = {"a": ("uno perez", "2000-01-01", "X"), "b": ("marc santos", "2010-11-09", "X"), "c": ("marc santos", "1990-01-01", "Y")}
    assert _emparejar([("Uno Pérez", "2000-01-01", "1"), ("Marc Santos Gavilán", None, "1")], perfiles) == {"0": "a", "1": "b"}


def test_el_fondo_se_quita_y_la_camiseta_blanca_no():
    im = Image.new("RGB", (60, 60), "white")
    im.paste((120, 30, 30), (15, 10, 45, 60))
    im.paste((255, 255, 255), (22, 40, 38, 60))      # camiseta blanca: toca el borde de abajo, no los lados
    alfa = np.asarray(ro._sin_fondo(im))[..., 3]
    assert alfa[5, 5] == alfa[50, 5] == 0 and alfa[50, 30] == alfa[25, 30] == 255
