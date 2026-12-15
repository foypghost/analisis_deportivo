"""Fútbol · Próximos: los filtros (ligas, equipo, orden) responden más rápido sin cambiar lo que se ve (14 dic 2026). Cada clic volvía
a leer ~1.300 fechas del calendario de FotMob, a comparar todos los nombres de equipos entre sí y a pedirle a ESPN la lista de equipos
de Egipto, que ESPN no tiene (404)."""
import inspect
import time

import pandas as pd

import football_lineas as fl
import football_proximos as fp


def test_las_fechas_se_leen_igual_que_antes_y_se_recuerdan():
    fp._utc_memo.cache_clear()
    for txt in ("2026-12-15T20:00Z", "2026-12-15T20:00:00+01:00", "2026-12-15 20:00"):
        assert fp._utc(txt) == pd.to_datetime(txt, utc=True) and str(fp._utc(txt).tz) == "UTC"
    assert pd.isna(fp._utc("", True)) and pd.isna(fp._utc(None)) and pd.isna(pd.to_datetime(None, utc=True))
    for _ in range(2):   # un error no se guarda: vuelve a avisar igual que antes
        try:
            fp._utc("no es una fecha")
            raise AssertionError("debía fallar como pd.to_datetime")
        except ValueError:
            pass
    antes = fp._utc_memo.cache_info().hits
    fp._utc("2026-12-15T20:00Z")
    assert fp._utc_memo.cache_info().hits == antes + 1


def test_el_calendario_y_el_menu_leen_las_fechas_con_memoria():
    for fn in (fp._evento_fotmob, fp._cartelera_fotmob, fp._partidos_de_todas, fp._ya_empezados, fp._partidos_en_vivo,
               fp._panel_competiciones, fp._equipos_del_dia):
        assert "pd.to_datetime" not in inspect.getsource(fn), fn.__name__
    assert "_utc(p[\"fecha\"]).tz_convert(ZONA)" in inspect.getsource(fp.proximos_todas)


def _equipos():
    return [{"nombres": ["Manchester United", "Man United", "Manchester United", "Manchester"], "espn_id": "1"},
            {"nombres": ["Manchester City", "Man City", "Manchester City", "Manchester"], "espn_id": "2"},
            {"nombres": ["Brighton & Hove Albion", "Brighton", "Brighton", None], "espn_id": "3"},
            {"nombres": ["Nottingham Forest", "Nottm Forest", "Nottingham Forest", "Nottingham"], "espn_id": "4"},
            {"nombres": ["Wolverhampton Wanderers", "Wolves", "Wolverhampton", "Wolverhampton"], "espn_id": "5"},
            {"nombres": ["Otro FC", "", "Otro", None], "espn_id": "6"}]


def test_el_emparejamiento_recordado_da_lo_mismo_que_el_de_siempre():
    nombres = ["Man United", "Man City", "Brighton", "Nott'm Forest", "Wolves", "Leeds"]
    espn = _equipos()
    antes = fl._emparejar(nombres, espn)
    assert {k: id(v) for k, v in fp._emparejar(nombres, espn).items()} == {k: id(v) for k, v in antes.items()}
    assert len(antes) == 5 and "Leeds" not in antes
    hits = fp._emparejar_memo.cache_info().hits
    otra = _equipos()   # mismos nombres, otros partidos del día: devuelve SUS equipos, ya sin comparar de nuevo
    casado = fp._emparejar(nombres, otra)
    assert fp._emparejar_memo.cache_info().hits == hits + 1
    assert {k: v["espn_id"] for k, v in casado.items()} == {k: v["espn_id"] for k, v in antes.items()}
    assert all(any(v is e for e in otra) for v in casado.values())


def test_una_lista_de_equipos_que_falla_no_se_vuelve_a_pedir_en_cada_clic():
    pedidas, originales = [], (fl._equipos_espn, fl._equipos_liga)

    def equipos_espn(codigo):
        pedidas.append(codigo)
        if codigo == "egy.1":
            raise RuntimeError("404 Client Error: Not Found")
        return []
    fl._equipos_espn, fl._equipos_liga = equipos_espn, lambda nombres, liga: []
    fp._SIN_EQUIPOS.pop("egy.1", None)
    try:
        def partidos():
            return [{"local": {"espn_id": "", "fm_id": "1", "nombres": ["Al Ahly"], "abbr": "AHL"},
                     "visita": {"espn_id": "", "fm_id": "2", "nombres": ["Zamalek"], "abbr": "ZAM"}}]
        for _ in range(3):
            ps = fp._asignar(partidos(), ["Al Ahly", "Zamalek"], "egy.1")
        assert pedidas.count("egy.1") == 1
        assert ps[0]["local"]["nombre"] == "Al Ahly" and ps[0]["visita"]["abbr"] == "ZAM"   # el calendario sale igual
        fp._SIN_EQUIPOS["egy.1"] = time.time() - 601     # pasados 10 minutos se vuelve a probar
        fp._asignar(partidos(), ["Al Ahly", "Zamalek"], "egy.1")
        assert pedidas.count("egy.1") == 2
        for _ in range(2):   # una que responde se sigue pidiendo como siempre (la guarda la caché de Streamlit)
            fp._asignar(partidos(), ["Al Ahly", "Zamalek"], "eng.1")
        assert pedidas.count("eng.1") >= 2
    finally:
        fl._equipos_espn, fl._equipos_liga = originales
        fp._SIN_EQUIPOS.pop("egy.1", None)
