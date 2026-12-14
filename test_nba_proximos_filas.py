"""NBA · Próximos: el análisis de cada partido va a la página solo cuando se abre (14 dic 2026: «Hoy» pesaba 1,5 MB porque iban
los análisis de todos los partidos escondidos en sus filas cerradas)."""
import inspect

from streamlit.testing.v1 import AppTest

import nba_hoy as H


def _fila():
    import streamlit as st

    import nba_hoy
    armados = st.session_state.setdefault("armados", [])
    nba_hoy._fila_desplegable(7, '<div class="px">LAL vs BOS</div>',
                              lambda: armados.append(1) or '<div class="pr">ANALISIS COMPLETO</div>')


def test_el_analisis_solo_se_arma_y_se_manda_al_abrir_el_partido():
    at = AppTest.from_function(_fila, default_timeout=60)
    at.run()

    def texto():
        return " ".join(m.value for m in at.markdown)
    assert not at.exception and "LAL vs BOS" in texto() and "ANALISIS COMPLETO" not in texto()
    assert at.session_state["armados"] == []                              # cerrado: ni siquiera se arma
    at.button(key="nba_px_ab_7").click().run()
    assert not at.exception and "ANALISIS COMPLETO" in texto() and '<details class="gm" open>' in texto()
    assert at.session_state["armados"] == [1]
    at.button(key="nba_px_ab_7").click().run()
    assert "ANALISIS COMPLETO" not in texto() and '<details class="gm">' in texto()


def _fila_sin_pronostico():
    import nba_hoy
    nba_hoy._fila_desplegable("9", '<div class="px">NYK vs MIA</div>', "")


def test_abierto_desde_antes_y_sin_pronostico_dice_que_no_hay_datos():
    at = AppTest.from_function(_fila, default_timeout=60)
    at.session_state["nba_prox_abiertos"] = {"7"}
    at.run()
    assert "ANALISIS COMPLETO" in " ".join(m.value for m in at.markdown)      # sigue abierto al volver: se arma al dibujar
    at = AppTest.from_function(_fila_sin_pronostico, default_timeout=60)
    at.session_state["nba_prox_abiertos"] = {"9"}
    at.run()
    assert not at.exception and "Sin datos suficientes para proyectar" in " ".join(m.value for m in at.markdown)


def _vivo():
    import nba_hoy
    nba_hoy._vivo_fila("5", "20261214", {}, None, {"id": "5"}, lambda: '<div class="pr">ANALISIS EN VIVO</div>')


def test_la_fila_en_vivo_tambien_arma_el_analisis_solo_al_abrirla():
    originales = H.nba.scoreboard, H._html_vivo
    H.nba.scoreboard = lambda fecha: [{"id": "5", "estado": "in"}]
    H._html_vivo = lambda j, logos, pr=None: '<div class="px">LAL 50 - 48 BOS</div>'
    try:
        at = AppTest.from_function(_vivo, default_timeout=60)
        at.run()

        def texto():
            return " ".join(m.value for m in at.markdown)
        assert not at.exception and "LAL 50 - 48 BOS" in texto() and "ANALISIS EN VIVO" not in texto()
        assert at.button(key="nba_box_btn_5").label == "📋 Box en vivo"             # el box sigue igual
        at.button(key="nba_px_ab_5").click().run()
        assert not at.exception and "ANALISIS EN VIVO" in texto() and "LAL 50 - 48 BOS" in texto()
    finally:
        H.nba.scoreboard, H._html_vivo = originales


def test_el_analisis_en_vivo_se_arma_una_sola_vez():
    llamadas = []
    f = H._una_vez(lambda: llamadas.append(1) or "html")
    assert f() == "html" and f() == "html" and llamadas == [1]


def test_la_lista_ya_no_esconde_los_analisis_en_las_filas():
    fuente = inspect.getsource(H._proximos_cuerpo) + inspect.getsource(H._vivo_fila)
    assert '<div class="gm-b">{cuerpo}</div></details>' not in fuente
    assert "_fila_desplegable" in fuente
