"""Pruebas de las ligas que se leen de FotMob (Hungría, Israel, Rep. Checa, Polonia…): escudos de los recuadros y tarjetas y córners
leídos de la página de cada partido."""
import pandas as pd

import football_analisis as fa
import football_espn as fe


def _pagina(stats=None, eventos=None):
    """Lo mínimo de la página de un partido de FotMob (pageProps) para stats_de_pagina."""
    grupos = [{"key": "top_stats", "stats": [{"key": k, "stats": v} for k, v in (stats or {}).items()]}]
    return {"content": {"stats": {"Periods": {"All": {"stats": grupos}}}, "matchFacts": {"events": {"events": eventos or []}}}}


def _carta(tipo, local, jugador="X"):
    return {"type": "Card", "card": tipo, "isHome": local, "player": {"id": 1, "name": jugador} if jugador else None, "nameStr": jugador}


def test_escudos_distintos_sin_id_de_espn():
    """En las ligas de FotMob los dos equipos vienen sin id de ESPN: el escudo de la visita pisaba al del local (salían iguales)."""
    p = {"local": {"espn_id": "", "fm_id": "8222", "abbr": "FER", "nombre": "Ferencváros", "logo": "https://img/8222.png"},
         "visita": {"espn_id": "", "fm_id": "355346", "abbr": "PAC", "nombre": "Puskás FC Academy", "logo": "https://img/355346.png"}}
    pr = {"rl": "FER", "rv": "PAC"}
    assert "8222.png" in fa._esc(p, pr, "FER") and "355346.png" in fa._esc(p, pr, "PAC")
    assert "8222.png" in fa.cabecera(p, "15:30").split("PAC")[0]
    # sin id de FotMob tampoco se pisan (se distinguen por el lado), y con id de ESPN se usa ese
    sin = {k: {**v, "fm_id": ""} for k, v in p.items()}
    assert "8222.png" in fa._esc(sin, pr, "FER") and "355346.png" in fa._esc(sin, pr, "PAC")
    con = {"local": {**p["local"], "espn_id": "123"}, "visita": {**p["visita"], "espn_id": "456"}}
    assert fa._ids(pr, con) == {"FER": "123", "PAC": "456"}
    # el enlace a «Jugador» no recibe la clave de FotMob como si fuera un id de ESPN
    assert "-fm" not in (fa._url_jugador({"k": "123", "stat": "tiros", "linea": 1.5}, fa._ids(pr, p)["FER"]) or "")


def test_stats_de_la_pagina_de_un_partido():
    pp = _pagina({"total_shots": [14, 8], "ShotsOnTarget": [5, 3], "corners": [5, 3], "BallPossesion": [47, 53]},
                 [{"type": "Goal", "isHome": True}, _carta("Yellow", True), _carta("Yellow", False), _carta("YellowRed", False),
                  _carta("Red", True, "Y"), _carta("Yellow", True, None)])     # la última es del cuerpo técnico: no cuenta
    s = fe.stats_de_pagina(pp)
    assert s["S"] == (14, 8) and s["ST"] == (5, 3) and s["C"] == (5, 3) and "F" not in s
    assert s["Y"] == (1, 2) and s["R"] == (1, 1)        # la doble amarilla suma una amarilla y una roja
    # sin eventos narrados, las tarjetas salen de las estadísticas (si las trae); sin nada, no se inventan ceros
    assert fe.stats_de_pagina(_pagina({"yellow_cards": [2, 1], "red_cards": [0, 0], "fouls": [10, 11]}))["Y"] == (2, 1)
    assert "Y" not in fe.stats_de_pagina(_pagina({"corners": [4, 2]}, [{"type": "Half"}]))
    # partido narrado sin tarjetas: cero
    assert fe.stats_de_pagina(_pagina({}, [{"type": "Substitution", "isHome": True}]))["Y"] == (0, 0)


def _fila(fecha, cond, rival, gf, gc, **extra):
    return {"Date": pd.Timestamp(fecha), "Condicion": cond, "Equipo": "Ferencváros", "Rival": rival, "GF": gf, "GC": gc,
            "Corners": float("nan"), "CornersRival": float("nan"), "Amarillas": float("nan"), "AmarillasRival": float("nan"),
            "Rojas": float("nan"), "RojasRival": float("nan"), "CornersTotal": float("nan"), **extra}


def test_cada_fila_se_empareja_con_su_partido_de_fotmob():
    jugados = [(pd.Timestamp("2026-12-06 17:00"), "Kispest Honvéd", "Ferencváros", 0.0, 3.0, "11"),
               (pd.Timestamp("2026-12-06 15:00"), "Paksi SE", "Újpest", 0.0, 3.0, "12"),     # mismo día y marcador: decide el nombre
               (pd.Timestamp("2026-11-29 18:00"), "Ferencváros", "Zalaegerszeg", 1.0, 0.0, "13")]
    assert fe._partido_de(_fila("2026-12-06", "Visita", "Kispest Honvéd", 3, 0), jugados) == "11"
    assert fe._partido_de(_fila("2026-11-30", "Local", "Zalaegerszeg", 1, 0), jugados) == "13"     # ±1 día (hora local)
    assert fe._partido_de(_fila("2026-11-29", "Local", "Zalaegerszeg", 2, 0), jugados) is None     # otro marcador: no es ese
    assert fe._partido_de(_fila("2026-12-06", "Local", "Otro", 0, 3), jugados) is None             # mal lado: no se adivina


def test_completar_stats_solo_lo_que_falta_y_del_lado_correcto():
    filas = [_fila("2026-11-01", "Local", "Viejo", 1, 1), _fila("2026-11-29", "Local", "Zalaegerszeg", 1, 0),
             _fila("2026-12-06", "Visita", "Kispest Honvéd", 3, 0, Corners=7.0)]
    jugados = [(pd.Timestamp("2026-11-29 18:00"), "Ferencváros", "Zalaegerszeg", 1.0, 0.0, "13"),
               (pd.Timestamp("2026-12-06 17:00"), "Kispest Honvéd", "Ferencváros", 0.0, 3.0, "11")]
    leidas = {"13": {"C": (13.0, 1.0), "Y": (3.0, 2.0), "R": (0.0, 0.0)}, "11": {"C": (5.0, 4.0), "Y": (1.0, 2.0), "R": (1.0, 0.0)}}
    pedidos = []
    viejos = fe._jugados_fotmob, fe.stats_partido_fotmob
    try:
        fe._jugados_fotmob = lambda lid, desde: jugados
        fe.stats_partido_fotmob = lambda mid: pedidos.append(mid) or leidas.get(mid)
        out = fe.completar_stats_fotmob("hun.1", filas, n=2)
    finally:
        fe._jugados_fotmob, fe.stats_partido_fotmob = viejos
    assert sorted(pedidos) == ["11", "13"] and len(out) == 3 and out[0] is filas[0]       # solo los `n` más recientes
    assert out[1]["Corners"] == 13 and out[1]["CornersRival"] == 1 and out[1]["CornersTotal"] == 14
    assert fa._val(out[1], "Tarjetas") == 3 and fa._val(out[1], "TarjetasRival") == 2
    assert out[2]["Corners"] == 7 and out[2]["CornersRival"] == 5          # de visita: el suyo es el segundo; el que ya traía, igual
    assert fa._val(out[2], "Tarjetas") == 2 and fa._val(out[2], "TarjetasRival") == 2
    assert pd.isna(filas[1]["Corners"])                                     # copias: las filas originales no cambian
    assert fe.completar_stats_fotmob("eng.1", filas) == filas               # una liga que no es de FotMob: tal cual


def test_el_analisis_usa_fotmob_si_el_equipo_no_tiene_id_de_espn():
    h = [_fila(f"2026-{m:02d}-10", "Local", "R", 1, 0) for m in range(1, 13)]
    llena = [{**r, "Corners": 5.0, "CornersRival": 4.0, "Amarillas": 2.0, "AmarillasRival": 1.0} for r in h]
    viejo = fe.completar_stats_fotmob
    try:
        fe.completar_stats_fotmob = lambda slug, filas, n=20: llena
        filas, fuente = fa._hist_estadisticas(h, {"espn_id": "", "nombre": "Ferencváros"}, "hun.1")
        assert fuente == "fotmob" and filas is llena
        assert fa._hist_estadisticas(h, {"espn_id": "", "nombre": "X"}, "eng.1") == (h, "liga")    # liga de ESPN sin id: como antes
        fe.completar_stats_fotmob = lambda slug, filas, n=20: filas                                  # FotMob no trajo nada
        assert fa._hist_estadisticas(h, {"espn_id": "", "nombre": "X"}, "hun.1") == (h, "liga")
    finally:
        fe.completar_stats_fotmob = viejo
    assert fa.fuente_stats("liga", "fotmob") == "fotmob" and fa.fuente_stats("espn", "fotmob") == "espn" and fa.fuente_stats("liga", "liga") == "liga"
    assert fe.es_fotmob("hun.1") and fe.es_fotmob("pol.1") and not fe.es_fotmob("eng.1") and not fe.es_fotmob("")
