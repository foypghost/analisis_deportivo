"""Pruebas del buscador de jugadores (football_buscador.buscar)."""
import football_buscador as fb
import football_lineas as fl


def _j(nombre, equipo, liga_n):
    return {"nombre": nombre, "equipo": equipo, "liga_n": liga_n, "busca": (fl.texto_busqueda(nombre), fl.texto_busqueda(f"{equipo} {liga_n}"))}


MUNDO = [_j("Chelsea Pérez", "Grau", "Liga 1 (Perú)"), _j("Cole Palmer", "Chelsea", "Premier League (Inglaterra)"),
         _j("Martin Ødegaard", "Arsenal", "Premier League (Inglaterra)"), _j("Luis Martínez", "Grau", "Liga 1 (Perú)"),
         _j("Emiliano Martínez", "Chelsea", "Premier League (Inglaterra)")]


def _nombres(texto):
    return [j["nombre"] for j in fb.buscar(MUNDO, texto)]


def test_sin_tildes_ni_letras_raras():
    assert _nombres("odegaard") == ["Martin Ødegaard"]
    assert _nombres("MARTÍNEZ") == ["Emiliano Martínez", "Luis Martínez"]      # a igual parecido, primero la liga principal


def test_nombre_y_equipo_en_cualquier_orden():
    assert _nombres("martinez grau") == _nombres("grau martinez") == ["Luis Martínez"]
    assert _nombres("chelsea")[0] == "Chelsea Pérez"                            # el nombre pesa más que el equipo


def test_vacio_y_sin_resultados():
    assert _nombres("  ") == _nombres("zzz") == _nombres("!!") == []
