"""NBA · Próximos: cada pick de equipo (hándicap y total) lleva un botón «Ver» que abre sus estadísticas en Líneas, con los dos equipos, el
mercado y la línea ya puestos (18 dic 2026)."""
import html as h
import re
import types
import urllib.parse

import ficha_equipos as fe
import nba_hoy as H
import nba_panel

_J = {"id": "1", "fecha": "2026-12-18T01:00Z", "linea_total": 221.5, "cuotas": None,
      "local": {"id": "24", "abrev": "SA", "nombre": "San Antonio Spurs"}, "visita": {"id": "4", "abrev": "CHI", "nombre": "Chicago Bulls"}}
_PR = {"margen": 10.4, "p_local": .8, "pts_l": 116, "pts_v": 106, "total": 222.0, "bajas_l": [], "bajas_v": []}


def _pick(**k):
    return {"p": .81, "cuota": 1.45, "min": 1.4, "filas": [], "etq": ("Alta", "alta"), **k}


def _tabla(principal=None, favorito=None, descartado=None, total=None, pr=_PR):
    """La tabla de un partido con estos picks (lo demás del análisis, vacío)."""
    falsas = {"_lectura_handicap": lambda pr, j: {"ab": "SA", "v": -9.5, "fav": "SA", "dog": "CHI"}, "_alt_handicap": lambda pr, j: principal,
              "_alt_handicap_fav": lambda pr, j: favorito, "_fav_descartado": lambda pr, j: descartado, "_alt_total": lambda pr, lt: total,
              "_hist_total": lambda *a: [], "_html_mejor_jugador": lambda *a: "", "_html_rachas": lambda *a: "", "_html_contexto": lambda *a: "", "_plegar_sim": lambda x: "",
              "sj": types.SimpleNamespace(html=lambda *a: "")}
    antes = {k: getattr(H, k) for k in falsas}
    try:
        for k, v in falsas.items():
            setattr(H, k, v)
        return H._html_pron(_J, pr)
    finally:
        for k, v in antes.items():
            setattr(H, k, v)


def _enlaces(html):
    """{título del recuadro: lo que lleva su botón «Ver» en ?lin=}."""
    out = {}
    for rot, url in re.findall(r'<small>([^<]*)</small><b>(?:(?!</b>).)*</b><a class="nb-ver" href="([^"]+)" target="_blank"', html):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(h.unescape(url)).query))
        assert (q["s"], q["sl_nba_g"], q["sl_nba_v"]) == (H.NBA, nba_panel.G_EQUIPOS, nba_panel.LINEAS)
        out[rot] = q["lin"]
    return out


def test_cada_pick_de_equipo_lleva_ver():
    html = _tabla(_pick(ab="CHI", v=22.5), None, (_pick(ab="SA", v=-2.5, p=.7), ["Sin baja dudosa"]), _pick(mas=True, v=212.5, tot_mezcla=221.0))
    # en «Líneas» se escribe el hándicap del local (SA): CHI +22.5 es SA −22.5
    assert _enlaces(html) == {"Pick hándicap": "24-4-handicap-menos-22.5", "Favorito sin pick": "24-4-handicap-menos-2.5", "Pick total": "24-4-total-mas-212.5"}
    html = _tabla(_pick(ab="SA", v=3.5), _pick(ab="CHI", v=-1.5), None, _pick(mas=False, v=230.5, tot_mezcla=221.0))
    assert _enlaces(html) == {"Pick hándicap": "24-4-handicap-mas-3.5", "Pick favorito": "24-4-handicap-mas-1.5", "Pick total": "24-4-total-menos-230.5"}


def test_los_recuadros_sin_pick_tambien_abren_su_linea():
    ver = _enlaces(_tabla(pr={**_PR, "total": 240.0}))
    assert ver == {"Nuestro hándicap": "24-4-handicap-menos-10.5", "Total sin pick": "24-4-total-mas-221.5"}
    assert "Nuestro hándicap" not in _enlaces(_tabla(pr={**_PR, "margen": 0.0}))      # «Parejo» no tiene línea que mostrar


def test_sin_equipos_validos_no_hay_boton():
    assert H._url_lineas({"local": {"id": "x"}, "visita": {"id": "4"}}, "total", True, 220.5) is None
    assert "nb-ver" not in H._html_recuadro("med", "Pick total", "▲ Más 212.5", "") and "pr-nv" not in H._html_recuadro("med", "Pick total", "", "")


def test_las_lineas_guardadas_se_leen_igual_con_el_boton():
    html = _tabla(_pick(ab="CHI", v=22.5), None, (_pick(ab="SA", v=-2.5, p=.7), ["Sin baja dudosa"]), _pick(mas=True, v=212.5, tot_mezcla=221.0))
    sin = re.sub(r'<a class="nb-ver".*?</a>', "", html)
    r = {"final": (120, 101), "ab_l": "SA", "ab_v": "CHI", "ok_alt_hand": True, "ok_alt_total": True, "linea_total": 221.5}
    con_b, sin_b = [], []
    marcada = H._marcar_resultados(html, r, bets_out=con_b)
    H._marcar_resultados(sin, r, bets_out=sin_b)
    assert con_b == sin_b and len(con_b) == 3
    assert marcada.count('class="nb-ver"') == 3


def _abrir(lin, ss=None):
    """ficha_equipos._abrir_enlace con una sesión y una dirección de mentira. Devuelve (session_state, query_params)."""
    ss, qp = {} if ss is None else ss, {"lin": lin}
    original, fe.st = fe.st, types.SimpleNamespace(session_state=ss, query_params=qp)
    try:
        fe._abrir_enlace({"24": {}, "4": {}})
    finally:
        fe.st = original
    return ss, qp


def test_lineas_abre_lo_que_trae_el_boton_ver():
    ss, _ = _abrir("24-4-handicap-menos-22.5")
    assert (ss["fe_a"], ss["fe_b"], ss["fe_grupo_mercado"], ss["fe_mercado_🆚 Resultado"]) == ("24", "4", "🆚 Resultado", "Hándicap")
    assert ss["fe_lh_margen_24_4"] == "-22.5" and ss["fe_ventana"] == H._HIST_N      # los mismos partidos que cuenta el recuadro
    ss, _ = _abrir("24-4-total-mas-212.5")
    assert (ss["fe_mercado_🏀 Puntos"], ss["fe_l5_total_24_4"], ss["fe_lado"], ss["fe_ventana"]) == ("Total de puntos (over/under)", 212.5, "Más de", 10)
    assert _abrir("24-4-total-menos-230.5")[0]["fe_lado"] == "Menos de"
    for malo in ("24-4-total-mas-212", "24-24-total-mas-212.5", "24-99-total-mas-212.5", "24-4-corners-mas-8.5", "<b>-4-total-mas-212.5", ""):
        assert not any(k != "fe_url_leida" for k in _abrir(malo)[0])
    # se lee una sola vez; al cambiar de equipos se quita de la dirección
    ss, qp = _abrir("24-4-total-mas-212.5", {"fe_url_leida": True, "fe_a": "24", "fe_b": "4", "fe_lado": "Menos de"})
    assert qp and ss["fe_lado"] == "Menos de"
    assert not _abrir("24-4-total-mas-212.5", {"fe_url_leida": True, "fe_a": "4", "fe_b": "24"})[1]


def test_los_mercados_del_boton_existen():
    for grupo, mercado, ultimos in fe.ENLACES.values():
        assert mercado in fe.GRUPOS_MERCADO[grupo] and ultimos in (5, 10, 15, 20, 25)
