"""Pruebas del emparejado de jugadores con su retrato (football_rostros.retrato)."""
import football_rostros as ro


def _lista(monkeypatch):
    datos = {"1995-02-24": [("1", ["jacob", "murphy"]), ("2", ["josh", "murphy"])],
             "2001-01-04": [("3", ["alejandro", "baena", "rodriguez"])],
             "1995 christie": [("4", ["ryan", "christie"])],
             "1999 garcia": [("5", ["luis", "garcia"]), ("6", ["luis", "garcia", "perez"])]}
    monkeypatch.setattr(ro, "_indice", lambda: datos)


def _n(*a):
    return ro.retrato(*a).rpartition("/p")[2].replace(".png", "")


def test_mismo_dia_y_nombre(monkeypatch):
    _lista(monkeypatch)
    assert _n(" josh murphy", "1995-02-24T08:00Z") == "2" and _n(" jacob murphy", "1995-02-24") == "1"     # gemelos
    assert _n(" alex baena", "2001-01-04") == "3"                                                            # apellido e inicial
    assert _n(" otro baena", "2001-01-04") == ""


def test_fecha_distinta_solo_si_es_el_unico(monkeypatch):
    _lista(monkeypatch)
    assert _n(" ryan christie", "1995-02-22") == "4"
    assert _n(" luis garcia", "1999-05-05") == ""
    assert _n(" ryan christie", None) == _n("", "1995-02-24") == ""
