"""NBA · Próximos: cada partido es un desplegable del navegador, que se abre y se cierra al instante sin ir al servidor (14 dic 2026:
con un botón que iba al servidor tardaba y a veces no se cerraba). El análisis ya armado para el historial se usa tal cual."""
import inspect

from streamlit.testing.v1 import AppTest

import nba_hoy as H


def _fila():
    import nba_hoy
    nba_hoy._fila_desplegable('<div class="px">LAL vs BOS</div>', '<div class="pr">ANALISIS COMPLETO</div>')


def test_el_partido_se_abre_y_se_cierra_en_el_navegador():
    at = AppTest.from_function(_fila, default_timeout=60)
    at.run()
    html = " ".join(m.value for m in at.markdown)
    assert not at.exception and len(at.button) == 0                      # ningún botón: no hay que esperar al servidor
    assert html == ('<details class="gm"><summary><div class="px">LAL vs BOS</div></summary>'
                    '<div class="gm-b"><div class="pr">ANALISIS COMPLETO</div></div></details>')


def _vivo():
    import nba_hoy
    nba_hoy._vivo_fila("5", "20261214", {}, None, {"id": "5"}, '<div class="pr">ANALISIS EN VIVO</div>')


def test_la_fila_en_vivo_lleva_el_marcador_y_el_analisis_en_el_desplegable():
    originales = H.nba.scoreboard, H._html_vivo
    H.nba.scoreboard = lambda fecha: [{"id": "5", "estado": "in"}]
    H._html_vivo = lambda j, logos, pr=None: '<div class="px">LAL 50 - 48 BOS</div>'
    try:
        at = AppTest.from_function(_vivo, default_timeout=60)
        at.run()
        html = " ".join(m.value for m in at.markdown)
        assert not at.exception
        assert ('<details class="gm"><summary><div class="px">LAL 50 - 48 BOS</div></summary>'
                '<div class="gm-b"><div class="pr">ANALISIS EN VIVO</div></div></details>') in html
        assert [b.key for b in at.button] == ["nba_box_btn_5"]              # solo el del box, que sigue igual
    finally:
        H.nba.scoreboard, H._html_vivo = originales


def test_el_analisis_del_historial_no_se_vuelve_a_armar():
    fuente = inspect.getsource(H._proximos_cuerpo)
    assert 'hecho = (vistas.get(j["id"]) or {}).get("pron")' in fuente
    assert 'cuerpo = hecho or (_html_pron(j, pr, logos) if pr else _SIN_PRON)' in fuente
    assert "st.fragment(_fila_desplegable)" not in fuente and "_fila_desplegable(_html_cab_prox(j, logos, pr, hora), cuerpo)" in fuente
    assert "Sin datos suficientes para proyectar" in H._SIN_PRON
