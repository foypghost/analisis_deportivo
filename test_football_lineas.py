"""Fútbol · Líneas: cálculo de las series y dibujo de la tarjeta (con una pantalla falsa, sin Streamlit)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import ficha_linea as fl  # noqa: E402
import football_extra as fx  # noqa: E402
import football_lineas as fli  # noqa: E402


def _partidos():
    nan = np.nan
    return pd.DataFrame({
        "Date": pd.to_datetime(["2026-01-15", "2026-01-01", "2026-01-08"]),      # a propósito desordenadas
        "Temporada": ["2526"] * 3,
        "HomeTeam": ["Arsenal", "Arsenal", "Chelsea"], "AwayTeam": ["Dover", "Brighton", "Arsenal"],
        "FTHG": [1, 2, 0], "FTAG": [1, 1, 3],
        "HTHG": [nan, 1, 0], "HTAG": [0, 0, 2],
        "HC": [8, 6, 5], "AC": [2, 4, 7], "HY": [2, 1, 3], "AY": [2, 2, 0]})


def _t():
    return fx.largo_ext(_partidos())


def test_largo_ext_trae_amarillas_del_rival():
    t = _t().set_index(["Equipo", "Rival"])
    assert t.loc[("Arsenal", "Brighton"), "AmarillasRival"] == 2      # AY del partido 1


def test_partido_suma_los_dos_equipos_en_orden_cronologico():
    s, r = fli.series_equipo(_t(), "Arsenal", fli.PARTIDO)
    assert s["Goles"] == [3, 3, 2] and s["Córners"] == [10, 12, 10] and s["Amarillas"] == [3, 3, 4]
    assert r["Goles"] == [("BRI", "Brighton"), ("CHE", "Chelsea"), ("DOV", "Dover")]


def test_partido_ignora_los_partidos_sin_dato_y_oculta_mercados_vacios():
    s, r = fli.series_equipo(_t(), "Arsenal", fli.PARTIDO)
    assert s["Goles 1T"] == [1, 2] and len(r["Goles 1T"]) == 2       # al 3.º le falta HTHG
    assert "Tiros a puerta" not in s and "Faltas" not in s            # no hay tiros ni faltas en estos datos


def test_equipo_usa_solo_las_cifras_del_equipo():
    s, _ = fli.series_equipo(_t(), "Arsenal", fli.EQUIPO)
    assert s["Goles"] == [2, 3, 1] and s["Goles recibidos"] == [1, 0, 1]
    assert s["Córners"] == [6, 7, 8] and s["Amarillas"] == [1, 0, 2]   # local, visita, local


def test_filtros_condicion_ultimos_y_rival():
    t = _t()
    assert fli.series_equipo(t, "Arsenal", fli.PARTIDO, condicion=fli.LOCAL)[0]["Goles"] == [3, 2]
    assert fli.series_equipo(t, "Arsenal", fli.PARTIDO, condicion=fli.VISITA)[0]["Goles"] == [3]
    assert fli.series_equipo(t, "Arsenal", fli.PARTIDO, ultimos=2)[0]["Goles"] == [3, 2]
    s, r = fli.series_equipo(t, "Arsenal", fli.PARTIDO, rival="Brighton")
    assert s["Goles"] == [3] and r["Goles"] == [("BRI", "Brighton")]


def test_equipo_sin_partidos_devuelve_vacio():
    assert fli.series_equipo(_t(), "Nadie", fli.PARTIDO) == ({}, {})
    assert fli.series_equipo(_t(), "Arsenal", fli.PARTIDO, rival="Nadie") == ({}, {})


# ------------------------------------------------------------------ ficha_linea.render con pantalla falsa
class _Col:
    def radio(self, etiqueta, opciones, **k):
        return opciones[k.get("index", 0)]

    def number_input(self, etiqueta, *a, **k):
        return k["value"] if "value" in k else a[2]


class _Pantalla:
    def __init__(self):
        self.html, self.avisos = [], []

    def columns(self, spec, **k):
        return [_Col() for _ in range(len(spec) if isinstance(spec, (list, tuple)) else spec)]

    def markdown(self, texto, **k):
        self.html.append(texto)

    def caption(self, texto, **k):
        self.avisos.append(texto)

    info = caption


def _dibujar(monkeypatch, **kw):
    pantalla = _Pantalla()
    monkeypatch.setattr(fl, "st", pantalla)
    monkeypatch.setattr(fl.estilos, "cargar", lambda *a: None)
    fl.render(**kw)
    return "".join(pantalla.html), pantalla


def test_tarjeta_futbol_linea_termina_en_medio(monkeypatch):
    html, _ = _dibujar(monkeypatch, nombre="Arsenal", foto_url=None, contexto="ambos equipos",
                       series={"Goles": [3, 1, 2, 4, 2, 3]}, key="k", medios=True)
    assert 'class="fl-linea">2.5<' in html            # mediana 2.5 -> línea 2.5
    assert "<b>50%</b>" in html and "3 de 6" in html
    assert "<img" not in html                         # sin foto no hay <img>


def test_tarjeta_etiquetas_cortas_y_nombre_completo(monkeypatch):
    series = {"Goles": [3, 1, 2]}
    rivales = {"Goles": [("BRI", "Brighton"), ("CHE", "Chelsea"), ("DOV", "Dover")]}
    html, _ = _dibujar(monkeypatch, nombre="Arsenal", foto_url=None, contexto="x", series=series,
                       rivales=rivales, key="k", medios=True)
    assert 'title="Brighton"' in html and "<span>BRI</span>" in html


def test_tarjeta_rivales_desalineados_no_dibujan_etiquetas(monkeypatch):
    html, _ = _dibujar(monkeypatch, nombre="X", foto_url=None, contexto="x", series={"Goles": [3, 1, 2]},
                       rivales=["solo uno"], key="k")
    assert "fl-riv" not in html


def test_tarjeta_nba_sigue_igual(monkeypatch):
    html, _ = _dibujar(monkeypatch, nombre="Kevin Durant", foto_url="https://a.espncdn.com/x.png", contexto="HOU",
                       series={"PTS": [20, 25, 30, 18]}, rivales=["LAL", "DEN", "BOS", "MIA"], key="k")
    assert 'class="fl-linea">22.5<' in html and "<img" in html and "<span>LAL</span>" in html


def test_tarjeta_sin_series_avisa(monkeypatch):
    _, pantalla = _dibujar(monkeypatch, nombre="X", foto_url=None, contexto="x", series={}, key="k")
    assert pantalla.avisos and not pantalla.html


def test_minutos_segun_cambios_y_expulsion():
    def jugada(reloj, tipo):
        return {"clock": {"displayValue": reloj}, tipo: True}
    assert fli._tramo({"starter": True}) == [0, 90, False]
    assert fli._tramo({"starter": True, "subbedOut": True, "plays": [jugada("55'", "yellowCard"), jugada("64'", "substitution")]}) == [0, 64, False]
    assert fli._tramo({"subbedIn": True, "plays": [jugada("90'+2'", "substitution")]}) == [90, 91, False]
    assert fli._tramo({"subbedIn": True, "subbedOut": True, "plays": [jugada("46'", "substitution"), jugada("80'", "substitution")]}) == [46, 80, False]
    assert fli._tramo({"starter": True, "plays": [jugada("44'", "redCard")]}) == [0, 44, True]
    assert fli._tramo({"subbedIn": True}) is None


def test_selector_busca_por_otros_nombres_y_en_espanol():
    eq = {"nombre": "Ath Madrid", "_nacional": False, "abbr": "ATM", "alias": ["Atlético Madrid", "Atlético"]}
    alias = fli._alias_busqueda(eq).split("|")
    assert "Atlético Madrid" in alias and "ATM" in alias and "Atlético de Madrid Atleti" in alias
    assert "Spain" in fli._alias_busqueda({"nombre": "España", "_nacional": True, "abbr": "ESP"}).split("|")
    # un alias en español no se pega a otro club que solo comparte una palabra
    assert "Inter de Milán" not in fli._alias_busqueda({"nombre": "Inter Turku", "_nacional": False, "abbr": "INT"})


def test_selector_logo_en_corto():
    assert fli._logo_compacto({"logo": "https://a.espncdn.com/i/teamlogos/soccer/500/359.png"}) == "e:359.png"
    assert fli._logo_compacto({"logo": "https://images.fotmob.com/image_resources/logo/teamlogo/10156.png"}) == "f:10156.png"
    assert fli._logo_compacto({"logo": "https://flagcdn.com/w160/es.png"}) == "b:es.png"
    assert fli._logo_compacto({"logo": "data:image/svg+xml;base64,AAAA"}) == ""        # insignia: el selector dibuja las iniciales
    assert fli._logo_compacto({"logo": 'https://x.com/a"b.png'}) == ""                 # URL rara: no entra


def test_selector_elegir_al_visitante_como_local_los_intercambia():
    import types
    ss = {"fe_a": "arsenal", "fe_b": "chelsea", "ff_selector": {"local": "chelsea"}}
    st_real, fli.st = fli.st, types.SimpleNamespace(session_state=ss)
    try:
        _intercambios(ss)
    finally:
        fli.st = st_real


def _intercambios(ss):
    fli._elegido_selector("local")
    assert (ss["fe_a"], ss["fe_b"]) == ("chelsea", "arsenal")
    ss["ff_selector"] = {"visita": ""}            # «Quitar el equipo visitante»
    fli._elegido_selector("visita")
    assert ss["fe_b"] is None
    ss["ff_selector"] = {"local": None}           # el evento era del otro campo: no toca nada
    fli._elegido_selector("local")
    assert ss["fe_a"] == "chelsea"
    ss.update(fe_b="arsenal")
    fli._intercambiar_selector()
    assert (ss["fe_a"], ss["fe_b"]) == ("arsenal", "chelsea")


def test_ligas_de_fotmob_en_formato_football_data():
    import football_espn
    bloque = {"partidos": [("2026-12-12T14:00:00Z", "Dinamo Zagreb", "10156", "Hajduk Split", "10155", 2.0, 1.0, "999")],
              "equipos": {}, "temporadas": []}
    fila = football_espn._filas_fotmob(bloque, "europea")[0]
    assert fila["HomeTeam"] == "Dinamo Zagreb" and fila["FTHG"] == 2 and fila["FTAG"] == 1
    assert fila["Temporada"] == "2026/27" and fila["EventoESPN"] == "fm999"
    assert np.isnan(fila["HC"]) and np.isnan(fila["HTHG"])        # FotMob no trae córners ni el 1.er tiempo: «sin datos»
    assert football_espn._filas_fotmob(bloque, "anual")[0]["Temporada"] == "2026"
    assert "cro.1" in football_espn.FOTMOB and "Premier Liga (Rusia)" in football_espn.LIGAS_ESPN

