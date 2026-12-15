"""Avisos escritos por el usuario (avisos.py): entender la frase, contar, no repetir y enviar al celular. Sin internet."""
import importlib
import json
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

_TMP = tempfile.mkdtemp(prefix="avisos_prueba_")
os.environ["AVISOS_DIR"] = _TMP          # nunca la carpeta real de la app
import avisos as A  # noqa: E402

A = importlib.reload(A)                  # por si otra prueba ya lo había importado con la carpeta real
EQ = {"tipo": "equipo", "id": "1", "nombre": "Colo Colo", "dep": "f", "eid": "1", "equipo": "", "foto": "", "eids": ["1"]}
JUG = {"tipo": "jugador", "id": "10", "nombre": "Brayan Cortés", "dep": "f", "eid": "1", "equipo": "Colo Colo", "foto": "", "eids": ["1"]}


def _limpio():
    assert A._DIR == Path(_TMP)
    A._RUTA.unlink(missing_ok=True)
    A._datos = None
    for x in (A._antes, A._bajas, A._fotos, A._seguidos, A._memoria, A._cola):
        x.clear()


def _partido(estado="in", goles=0, saves=0, amarillas=0):
    j = {"10": {"nombre": "Brayan Cortés", "corto": "B. Cortés", "eid": "1", "pos": "G", "st": {"saves": saves, "totalGoals": 0, "yellowCards": 0, "redCards": 0}},
         "11": {"nombre": "Arturo Vidal", "corto": "A. Vidal", "eid": "1", "pos": "M", "st": {"totalGoals": goles, "yellowCards": amarillas, "redCards": 0}}}
    e = [{"id": i, "nombre": n, "abrev": n[:3], "logo": "", "marcador": float(g), "st": {"marcador": float(g)}} for i, n, g in (("1", "Colo Colo", goles), ("2", "Cobresal", 0))]
    return {"id": "99", "dep": "f", "estado": estado, "fase": "", "periodo": 1, "minuto": "30'", "equipos": e, "jug": j, "inicio": time.time()}


def _en_juego(ver):
    """El tablero y el detalle del partido salen de ver(), no de ESPN."""
    return patch.multiple(A, tablero=lambda dep, vence=0: [_partido()] if dep == "f" else [], leer=lambda dep, ev: ver())


def _regla(frase, cand=None, partido=None):
    e = A.entender(frase)
    r, motivo = A.armar(frase, e["partes"][0], cand, partido, e["rol"])
    assert r, motivo
    return r


def test_entiende_la_frase():
    for frase, partes, sujeto in (
            ("Courtois lleva 1 atajada, 2 atajadas", [("atajadas", [1, 2])], "courtois"),
            ("si un arquero lleva 1 atajada", [("atajadas", [1])], ""),
            ("tarjetas en general", [("tarjetas", 1)], ""),
            ("si Vidal hizo un remate", [("remates", 1)], "vidal"),
            ("Colo Colo remate al arco", [("arco", 1)], "colo colo"),
            ("cada 5 puntos de LeBron James", [("puntos", 5)], "lebron james"),
            ("más de 2.5 goles en el partido del Barça", [("goles", [3])], "barca"),
            ("Haaland 2 remates y 1 gol", [("remates", [2]), ("goles", [1])], "haaland"),
            ("si Matías Rojas hace 2 remates", [("remates", [2])], "matias rojas"),
            ("3 córners de Las Palmas", [("corners", [3])], "las palmas"),
            ("cuando marque Haaland", [("goles", 1)], "haaland"),
            ("cuando empiece el partido de la U", [("inicio", 1)], "la u")):
        e = A.entender(frase)
        assert [(p["stat"], p.get("marcas") or p["cada"]) for p in e["partes"]] == partes, (frase, e)
        assert e["sujeto"] == sujeto and not e["error"], (frase, e)


def test_dice_lo_que_no_entiende():
    assert A.entender("hola")["error"]
    assert "primer tiempo" in A.entender("remates de Vidal en el primer tiempo")["error"]
    assert A.armar("", {"stat": "corners", "cada": 1}, JUG)[0] is None          # los córners son del equipo
    assert A.armar("", {"stat": "puntos", "cada": 1}, EQ)[0] is None            # en fútbol no hay puntos


def test_avisa_una_sola_vez_por_marca():
    _limpio()
    r, visto = _regla("Cortés lleva 1 atajada, 3 atajadas", JUG), {}
    assert [len(A.evaluar(r, _partido(saves=n), visto)) for n in (0, 1, 1, 2, 3, 3, 4)] == [0, 1, 0, 0, 1, 0, 0]
    assert not A.evaluar(r, _partido(saves=2), visto) and not A.evaluar(r, _partido(saves=3), visto)      # ESPN corrigió: no se repite


def test_cada_vez_y_quien_fue():
    _limpio()
    r, visto = _regla("tarjetas de Colo Colo", EQ), {}
    A.evaluar(r, _partido(), visto)
    a, = A.evaluar(r, _partido(amarillas=1), visto)
    assert a["titulo"] == "🟨 Tarjeta para Arturo Vidal" and "Colo Colo 0-0 Cobresal" in a["texto"]
    assert len(a["titulo"]) <= 45 and len(a["texto"]) <= 110


def test_el_titulo_cabe_en_el_celular():
    _limpio()
    p = _partido(saves=2)
    p["jug"]["10"].update(nombre="Brayan Alejandro Cortés Fernández", corto="B. Cortés")
    a, = A.evaluar(_regla("Cortés lleva 2 atajadas", {**JUG, "nombre": "Brayan Alejandro Cortés Fernández"}), p, {})
    assert a["titulo"] == "🧤 B. Cortés lleva 2 atajadas"


def test_gol_anulado():
    _limpio()
    r, visto = _regla("gol de Colo Colo", EQ), {}
    assert A.evaluar(r, _partido(goles=1), visto)[0]["titulo"] == "⚽ Gol de Arturo Vidal"
    assert not A.evaluar(r, _partido(goles=0), visto)               # una lectura suelta puede ser un error de ESPN
    assert "anulado" in A.evaluar(r, _partido(goles=0), visto)[0]["titulo"]
    assert len(A.evaluar(r, _partido(goles=1), visto)) == 1         # el siguiente gol sí se avisa


def test_sin_dato_no_es_cero():
    _limpio()
    r = _regla("córners de Colo Colo", EQ)
    assert A.contadores(r, _partido())[0]["valor"] is None and not A.evaluar(r, _partido(), {})


def test_lo_que_ya_paso_no_se_avisa():
    _limpio()
    ahora = {"p": _partido(saves=2)}
    with _en_juego(lambda: ahora["p"]):
        assert A.crear(_regla("cada atajada de Cortés", JUG))[0]
        A.vuelta()
        assert not A.datos()["ultimos"]
        ahora["p"] = _partido(saves=3)
        A.vuelta()
        A._datos = None                   # se reinicia el servidor: se lee lo guardado y no se repite nada
        A.vuelta()
        assert [a["texto"].split(" · ")[0] for a in A.datos()["ultimos"]] == ["Lleva 3"]


def test_llega_a_la_pagina_al_momento():
    _limpio()
    ahora = {"p": _partido(saves=0)}
    with _en_juego(lambda: ahora["p"]):
        assert A.crear(_regla("cada atajada de Cortés", JUG))[0]
        ahora["p"] = _partido(saves=1)
        A.vuelta()
    a, = json.loads((A.CANAL / "avisos.json").read_text(encoding="utf-8"))
    assert (a["kicker"], a["titulo2"], a["reloj"], [x["p"] for x in a["equipos"]]) == ("Brayan Cortés", "Atajada", "30'", [0, 0])


def test_la_voz_dice_el_aviso_solo_si_la_eliges():
    _limpio()
    ahora = {"p": _partido(saves=0)}
    with _en_juego(lambda: ahora["p"]):
        assert A.crear(_regla("cada atajada de Cortés", JUG))[0]
        ahora["p"] = _partido(saves=1)
        A.vuelta()
        a, = json.loads((A.CANAL / "avisos.json").read_text(encoding="utf-8"))
        assert "voz" not in a and A.con_voz([a]) == [a]
        A.usar_voz(True)
        A.difundir(A.datos()["ultimos"])
    a, = json.loads((A.CANAL / "avisos.json").read_text(encoding="utf-8"))
    assert a["voz"] == "Brayan Cortés, 1 atajada."              # solo el jugador y lo que lleva: sin equipos, marcador ni minuto
    A._datos = None                       # se reinicia el servidor: la elección se queda
    assert A.datos()["voz"]


def test_lo_que_dice_la_voz():
    assert A._para_decir("🩹 Dudoso → Fuera · LAL -3.5 a +2.5, 45'+2' y 12 pts") == "Dudoso a Fuera, LAL menos 3,5 a más 2,5, minuto 45 más 2 y 12 puntos"
    assert A._para_decir("3.er cuarto, 5:32. 4.º cuarto, 0:41. 2.ª prórroga, 1:05") == "Tercer cuarto, quedan 5 minutos. Cuarto cuarto, quedan 41 segundos. Segunda prórroga, queda 1 minuto"
    regla = {"kicker": "Regla cumplida", "titulo2": "Regla cumplida", "jugador": {"nombre": "Stephen Curry"},
             "lineas": ["Stephen Curry superó 4.5 triples en 4 de sus últimos 5 partidos.", "Tu regla pedía 4."]}
    assert A.texto_voz(regla) == "Regla cumplida. Stephen Curry superó 4,5 triples en 4 de sus últimos 5 partidos."
    lesion = {"kicker": "Estado de lesión", "titulo2": "Dudoso → Fuera", "jugador": {"nombre": "LeBron James"}, "lineas": ["No jugará el próximo partido."]}
    assert A.texto_voz(lesion) == "Estado de lesión. LeBron James: Dudoso a Fuera. No jugará el próximo partido."
    partido = {"kicker": "Partido por empezar", "titulo2": "Empieza en 30 min", "lineas": ["Lo ves porque sigues a Lakers."],
               "equipos": [{"nombre": "Boston Celtics", "p": None}, {"nombre": "Los Angeles Lakers"}]}
    assert A.texto_voz(partido) == "Partido por empezar. Empieza en 30 minutos."
    hito = {"kicker": "Hito de tu jugador", "titulo2": "Ya lleva 20 puntos", "jugador": {"nombre": "VJ Edgecombe"}, "reloj": "3.er cuarto, 5:30",
            "lineas": ["Marcador: ATL 62 – 75 PHI."], "equipos": [{"nombre": "Atlanta Hawks", "p": 62}, {"nombre": "Philadelphia 76ers", "p": 75}]}
    assert A.texto_voz(hito) == "Hito de tu jugador. VJ Edgecombe: Ya lleva 20 puntos."
    assert A.texto_voz({"decir": "VJ Edgecombe, 15 puntos", "reloj": "3.er cuarto, 5:30", "equipos": hito["equipos"]}) == "VJ Edgecombe, 15 puntos."
    linea = {"kicker": "Línea movida", "titulo2": "El mercado ajustó la línea", "lineas": ["Te avisamos porque cambió 1 pt."],
             "movs": [{"texto": "LAL es más favorito: su ventaja esperada pasa de 3.5 a 5 pts."}]}
    assert A.texto_voz(linea) == "Línea movida. El mercado ajustó la línea. LAL es más favorito: su ventaja esperada pasa de 3,5 a 5 puntos."


def test_momento_de_la_nba():
    assert [A.cuarto(4, "5:32"), A.cuarto(3, fin=True), A.cuarto(5, "2:10"), A.cuarto(6, fin=True)] == ["4.º cuarto, 5:32", "fin del 3.er cuarto", "prórroga, 2:10", "fin de la 2.ª prórroga"]


def test_aviso_de_un_solo_partido_termina_con_el():
    _limpio()
    estado = {"x": "in"}
    with _en_juego(lambda: _partido(estado["x"])):
        r = _regla("tarjetas en general", partido=_partido())
        assert A.crear(r)[0] and not A.crear(_regla("tarjetas en general", partido=_partido()))[0]       # repetido
        A.vuelta()
        assert r["activa"]
        estado["x"] = "post"
        A.vuelta()
        assert not r["activa"] and A.como_va(r)[0] == "fin"


def _con_corners(p, local, visita):
    for e, n in zip(p["equipos"], (local, visita)):
        e["st"]["wonCorners"] = float(n)
    return p


def test_corners_totales():
    """«córners totales» no dejaba crear el aviso (buscaba un equipo llamado «totales»): son los de los dos equipos del partido."""
    e = A.entender("córners totales")
    assert ([(p["stat"], p.get("cada")) for p in e["partes"]], e["sujeto"], e["rol"]) == ([("corners", 1)], "", "partido")
    e = A.entender("más de 8.5 córners totales del Chelsea")
    assert (e["partes"], e["sujeto"], e["rol"]) == ([{"stat": "corners", "marcas": [9]}], "chelsea", "partido")
    r = _regla("córners totales", partido=_partido())
    assert (r["alcance"], A.describir(r), A.describir(r, corto=True)) == ("partido", "Cada córner en Colo Colo – Cobresal", "Cada córner del partido")
    _limpio()
    visto = {}
    A.evaluar(r, _con_corners(_partido(), 2, 1), visto)
    a, = A.evaluar(r, _con_corners(_partido(), 2, 2), visto)
    # el aviso es del partido (el total), no de un equipo: antes decía «Córner para Cobresal · Lleva 2» y la voz «Cobresal, 2 córners»
    assert (a["titulo"], a["titulo2"], a["kicker"], a["lineas"], a["decir"]) == (
        "📐 Córner · van 4 en el partido", "Van 4 córners", "En el partido", ["Col 2 – 2 Cob · córner para Cobresal"], "Córner. Van 4 en el partido")
    assert a["general"] and not any(x["fav"] for x in a["equipos"]) and a["icono"] == ""
    a, = A.evaluar(r, _con_corners(_partido(), 3, 3), visto)                  # los dos equipos en la misma lectura: un solo aviso
    assert (a["titulo"], a["lineas"], a["decir"]) == ("📐 Van 6 córners en el partido", ["Col 3 – 3 Cob"], "Van 6 córners en el partido")
    assert A.cuenta(r, _con_corners(_partido(), 2, 2)) == "Van 4 (2–2)"
    eq = _regla("cada córner de Colo Colo", EQ, partido=_partido())             # el de un equipo sigue siendo de ese equipo
    visto = {"1": 2}
    a, = A.evaluar(eq, _con_corners(_partido(), 3, 3), visto)
    assert (a["titulo"], a["lineas"]) == ("📐 Córner para Colo Colo", ["Lleva 3"]) and "general" not in a
    total = _regla("9 córners totales", partido=_partido())
    assert A.describir(total, corto=True) == "El partido llega a 9 córners"


def test_se_desactiva_desde_el_aviso_en_pantalla():
    """«Desactivar este aviso» en la tarjeta (movimiento.py): el clic vuelve por el campo escondido de alertas.py y pone la regla en pausa;
    «Deshacer» la vuelve a activar. Nada más: ni borrar ni tocar un aviso que no existe."""
    import inspect
    import types

    import alertas
    import movimiento
    _limpio()
    r = _regla("córners totales", partido=_partido())
    with _en_juego(lambda: _partido()):
        assert A.crear(r)[0]
    a, = A.evaluar(r, _con_corners(_partido(), 2, 2), {"1": 2, "2": 1})
    assert a["regla"] == r["id"] and a["regla_txt"] == "Cada córner en Colo Colo – Cobresal"
    original = alertas.st
    try:
        for orden, activa in (("off", False), ("on", True), ("off", False)):
            alertas.st = types.SimpleNamespace(session_state={"av_orden": f"{orden}:{r['id']}:{time.time_ns()}"})
            alertas._orden()
            assert A.datos()["reglas"][0]["activa"] is activa
        for malo in ("", "off:zz", f"borrar:{r['id']}:1", "on:00000000:1"):
            alertas.st = types.SimpleNamespace(session_state={"av_orden": malo})
            alertas._orden()
        assert A.datos()["reglas"][0]["activa"] is False and len(A.datos()["reglas"]) == 1
        assert A.cambiar("00000000", True) is False
    finally:
        alertas.st = original
    # la página y el script hablan del mismo campo
    assert "'.st-key-av_orden input'" in movimiento._JS and ".st-key-av_orden {" in movimiento._CSS and 'key="av_orden"' in inspect.getsource(alertas)


def test_cada_uno_hasta_llegar_a_un_numero():
    """«Cada córner hasta 9»: avisa cada córner y, cuando el total llega a 9, lo dice y deja de avisar."""
    e = A.entender("cada córner del partido hasta llegar a 9")
    assert (e["partes"], e["sujeto"], e["rol"]) == ([{"stat": "corners", "cada": 1, "hasta": 9}], "", "partido")
    assert A.entender("córners totales hasta 10")["partes"] == [{"stat": "corners", "cada": 1, "hasta": 10}]
    assert A.entender("cada 2 remates de Vidal hasta 6")["partes"] == [{"stat": "remates", "cada": 2, "hasta": 6}]
    r, _m = A.armar("córners", {"stat": "corners", "cada": 1, "hasta": 9}, None, _partido(), "partido")
    assert A.describir(r, corto=True) == "Cada córner del partido, hasta llegar a 9"
    assert A.describir(r) == "Cada córner en Colo Colo – Cobresal, hasta llegar a 9"
    _limpio()
    visto = {"1": 4, "2": 3}                                                  # así lo deja crear() con el partido ya en juego
    salen = [A.evaluar(r, _con_corners(_partido(), a, b), visto) for a, b in ((5, 3), (5, 4), (6, 4))]
    assert [len(x) for x in salen] == [1, 1, 0]
    assert salen[0][0]["lineas"] == ["Col 5 – 3 Cob · córner para Colo Colo"]
    assert salen[1][0]["lineas"] == ["🏁 Llegó a 9 córners: no te aviso más", "Col 5 – 4 Cob · córner para Cobresal"]
    assert salen[1][0]["decir"] == "Córner. Van 9 en el partido. Llegó a 9 córners: no te aviso más"
    assert A.cuenta(r, _con_corners(_partido(), 5, 3)) == "Van 8 (5–3) · hasta 9"
    assert A.cuenta(r, _con_corners(_partido(), 5, 4)) == "Van 9 (5–4) · ✓ llegó a 9"
    with _en_juego(lambda: _partido()):                                       # «cada córner» a secas es otro aviso
        assert A.crear(r)[0] and not A.repetido(A.armar("córners", {"stat": "corners", "cada": 1}, None, _partido(), "partido")[0])


def test_la_voz_solo_lee_los_avisos_de_esta_seccion():
    _limpio()
    A.usar_voz(True)
    aviso = {"id": "av:1", "tipo": "aviso", "decir": "Brayan Cortés, 1 atajada"}
    otros = [{"id": "les:1", "tipo": "lesion", "kicker": "Estado de lesión", "titulo2": "Dudoso → Fuera"},
             {"id": "regla:1", "tipo": "regla", "kicker": "Regla cumplida", "titulo2": "Regla cumplida"}]
    con = A.con_voz([aviso] + otros)
    assert con[0]["voz"] == "Brayan Cortés, 1 atajada." and con[1:] == otros


def test_vigila_los_picks_del_analisis():
    """Un pick del análisis: avisa a falta de 1 y al pasar la línea, diciendo si se ganó o se perdió."""
    _limpio()
    p = _partido()
    mas, _ = A.regla_pick({"stat": "corners", "mas": True, "linea": 8.5, "lado": None}, p)
    assert (mas["marcas"], mas["alcance"], A.describir(mas, corto=True)) == ([8, 9], "partido", "Pick Más 8.5 córners")
    visto = {}
    salen = [A.evaluar(mas, _con_corners(_partido(), a, b), visto) for a, b in ((4, 3), (5, 3), (5, 4))]
    assert [len(x) for x in salen] == [0, 1, 1]
    assert salen[1][0]["lineas"][0] == "⏳ Pick Más 8.5 córners: falta 1" and salen[2][0]["lineas"][0] == "✓ Pick Más 8.5 córners: cumplido"
    assert salen[2][0]["decir"] == "Van 9 córners. Pick Más 8.5 córners: cumplido"
    assert A.cuenta(mas, _con_corners(_partido(), 4, 3)) == "Van 7 (4–3) · faltan 2"
    menos, _ = A.regla_pick({"stat": "tarjetas", "mas": False, "linea": 1.5, "lado": 0}, p)
    assert (menos["alcance"], menos["eid"], A.describir(menos, corto=True)) == ("equipo", "1", "Pick Menos 1.5 tarjetas de Colo Colo")
    visto = {}
    salen = [A.evaluar(menos, _partido(amarillas=n), visto) for n in (0, 1, 2)]
    assert [x[0]["lineas"][0] for x in salen[1:]] == ["⚠️ Pick Menos 1.5 tarjetas: al límite", "✗ Pick Menos 1.5 tarjetas: perdido"]
    assert A.cuenta(menos, _partido(amarillas=0)) == "Lleva 0 · margen de 1"
    with _en_juego(lambda: _partido()):                                       # la pantalla lo marca «ya lo vigilas» y no lo ofrece otra vez
        assert not A.repetido(menos) and A.crear(menos)[0] and A.repetido(menos) and not A.repetido(mas)
        assert A.crear(menos) == (False, "Ya tienes un aviso igual.")


def test_lee_los_picks_de_los_recuadros():
    tabla = ('<div class="pr-t med"><small>🚩 Pick córners</small><b>▲ Más 8.5</b><em></em></div>'
             '<div class="pr-t "><small>Total · sin pick</small><b>▼ Menos 2.5</b><em></em></div>'
             '<div class="pr-t med pr-cv"><small>Pick goles de un equipo</small><b><img class="pr-esc" src="https://x/y.png">CEL ▼ Menos 1.5</b>'
             '<a class="pr-ver" href="?s=x">Ver</a><em></em></div>'
             '<div class="pr-t med"><small>Pick ambos anotan</small><b>Ambos anotan: No</b><em></em></div>'
             '<div class="pr-t med"><small>🟨 Pick tarjetas</small><b>▼ Menos 4.5</b><span class="pr-fin si">✓ Hubo 3 tarjetas</span><em></em></div>'
             '<div class="pr-t med pr-cv"><small>🟨 Pick tarjetas de un equipo</small><b><img class="pr-esc" src="https://x/y.png">BAR ▲ Más 1.5</b>'
             '<a class="pr-ver" href="?s=x">Ver</a><em></em></div>')
    assert A.picks_de_tabla(tabla, ("BAR", "CEL")) == [{"stat": "corners", "mas": True, "linea": 8.5, "lado": None},
                                                       {"stat": "goles", "mas": False, "linea": 1.5, "lado": 1},
                                                       {"stat": "tarjetas", "mas": False, "linea": 4.5, "lado": None},
                                                       {"stat": "tarjetas", "mas": True, "linea": 1.5, "lado": 0}]


def test_que_mercados_tiene_el_partido():
    p = _con_corners(_partido(amarillas=1), 3, 2)
    m = {x["stat"]: x["valores"] for x in A.mercados(p)}
    assert list(m) == list(A.MERCADOS["f"]) and m["corners"] == [3, 2] and m["tarjetas"] == [1, None]
    assert m["faltas"] == [None, None]          # ESPN no lo publica en este partido: la pantalla no lo ofrece


class _Respuesta:
    def __init__(self, codigo):
        self.status_code = codigo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise A.requests.HTTPError(str(self.status_code), response=self)


def test_celular_solo_si_lo_activas():
    _limpio()
    enviados, aviso = [], {"ts": time.time(), "titulo": "🧤 Atajada", "texto": "x", "icono": ""}
    with patch.object(A.requests, "post", lambda url, json, timeout: enviados.append(json) or _Respuesta(200)):
        A._cola.append(aviso)
        A._enviar_cola()
        assert not enviados
        A.usar_celular(True)
        A._cola.append(aviso)
        A._enviar_cola()
    assert enviados[0]["topic"] == A.datos()["canal"] and enviados[0]["priority"] == 4 and not A._cola


def test_si_espn_pide_parar_no_se_insiste():
    llamadas = []
    with patch.object(A._web, "get", lambda *a, **k: llamadas.append(1) or _Respuesta(429)):
        for _ in range(3):
            try:
                A._pedir("x")
                raise AssertionError("debía fallar")
            except (A.requests.HTTPError, RuntimeError):
                pass
    A._pausa["espn"] = 0
    assert len(llamadas) == 1


def test_resumen_del_dia_una_sola_vez():
    _limpio()
    enviados, pedidos = [], []
    hoy = f"{A.pd.Timestamp.now(tz=A.ZONA):%Y-%m-%d}"
    listo = {"texto": None}
    falso = type("fp", (), {"resumen_celular": staticmethod(lambda dia: pedidos.append(dia) or (listo["texto"] if dia == hoy else None)),
                            "_fecha_larga": staticmethod(lambda f: "Viernes 4 de diciembre")})

    def ronda():
        A._cierre["t"] = 0
        A.cerrar_dia()
        A.vuelta()
    with patch.dict("sys.modules", football_proximos=falso), patch.object(A.requests, "post", lambda url, json, timeout: enviados.append(json) or _Respuesta(200)):
        ronda()
        assert not pedidos                              # sin el celular activado no se busca nada
        A.usar_celular(True)
        ronda()
        assert len(pedidos) == 2 and not enviados       # aún queda algún partido
        listo["texto"] = "En racha\nMás de 1.5 goles: 8 seguidas"
        ronda()
        A._datos = None                                 # se reinicia el servidor: no se repite
        ronda()
        A.cerrar_dia()                                  # antes de 15 minutos no se vuelve a mirar
    assert [(x["title"], x["message"]) for x in enviados] == [("⚽ Líneas del viernes 4 de diciembre", listo["texto"])]


def _pagina_con_un_toque(n):
    """Dibuja la lista de partidos de «Con un toque» con `n` partidos (para AppTest: todo lo que usa va aquí dentro)."""
    import time
    import avisos_pagina as ap
    juegos = [{"id": str(i), "dep": "f", "estado": "pre", "fase": "", "periodo": 0, "minuto": "", "inicio": time.time() + 3600,
               "liga": {"nombre": "Liga de prueba"},
               "equipos": [{"id": f"a{i}", "nombre": f"Local {i}", "abrev": "LOC", "logo": "", "marcador": 0.0, "st": {}},
                           {"id": f"b{i}", "nombre": f"Visita {i}", "abrev": "VIS", "logo": "", "marcador": 0.0, "st": {}}]}
              for i in range(n)]
    ap._partido_elegido(juegos)


def test_la_lista_de_con_un_toque_se_dibuja_con_pocos_y_con_muchos_partidos():
    """14 dic 2026: con 8 partidos o menos la lista se pedía con height=None, que Streamlit ya no acepta: «Crear un aviso» se caía con
    StreamlitInvalidHeightError. Con más de 8, la lista va en un cuadro de 440 px que se desplaza."""
    from streamlit.testing.v1 import AppTest
    for n in (3, 12):
        at = AppTest.from_function(_pagina_con_un_toque, args=(n,)).run(timeout=60)
        assert not at.exception, [x.message for x in at.exception]
        assert sum(b.label.startswith("Elegir ") for b in at.button) == n


def test_de_un_nombre_solo_se_ofrece_lo_que_se_puede_vigilar():
    """14 dic 2026: escribir solo «Arturo Vidal» o «Curry» y apretar Enter ofrece lo que se puede vigilar de él: en fútbol remates, remates
    al arco, tarjetas… (córners, del equipo); en la NBA puntos, rebotes, asistencias, triples…"""
    e = A.entender("Arturo Vidal")
    assert e["error"] and not e["partes"] and e["sujeto"] == "arturo vidal"     # sin nada que contar: la pantalla ofrece qué vigilar
    assert A.entender("Curry 20")["sujeto"] == "curry"
    nba_j, nba_e = {**JUG, "dep": "n", "nombre": "Stephen Curry"}, {**EQ, "dep": "n", "nombre": "Warriors"}
    for c in (JUG, {**JUG, "pos": "G"}, EQ, nba_j, nba_e):
        ops = A.sugeridas(c)
        assert ops and len(set(ops)) == len(ops)
        for k in ops:                                    # todo lo que se ofrece se puede crear (nada de «se cuentan por equipo»)
            assert A.armar("", {"stat": k, "cada": 1}, c)[0], (c["dep"], c["tipo"], k)
    assert "atajadas" not in A.sugeridas(JUG) and A.sugeridas({**JUG, "pos": "G"})[0] == "atajadas"
    assert {"remates", "arco", "tarjetas"} <= set(A.sugeridas(JUG)) and "corners" in A.sugeridas(EQ)
    assert {"puntos", "rebotes", "asistencias", "triples"} <= set(A.sugeridas(nba_j))
    item = {"type": "player", "sport": "soccer", "id": "5", "displayName": "Thibaut Courtois", "position": {"abbreviation": "G"}, "teamRelationships": []}
    assert A._candidato(item)["pos"] == "G"


def _pagina_escribiendo():
    import avisos_pagina as ap
    ap._escribir()


def test_al_escribir_un_nombre_se_elige_que_vigilar_y_se_crea_el_aviso():
    from streamlit.testing.v1 import AppTest
    _limpio()
    arquero = {**JUG, "pos": "G"}
    with _en_juego(lambda: _partido(saves=3)), patch.multiple(A, buscar=lambda s: [arquero], completar=lambda c: dict(c)):
        at = AppTest.from_function(_pagina_escribiendo).run(timeout=60)
        at.text_input(key="av_texto").input("Brayan Cortés").run(timeout=60)
        assert not at.exception, [x.message for x in at.exception]
        html = " ".join(m.value for m in at.markdown)
        assert "Brayan Cortés · Colo Colo" in html and "Jugando ahora" in html
        que = at.button_group(key="av_s_f_10")
        assert que.options[0].endswith("Atajadas · 3") and que.options[1].endswith("Remates")   # con lo que lleva en el partido en juego
        que.set_value("atajadas").run(timeout=60)
        at.button_group(key="av_s_cuando_10_atajadas").set_value("marca").run(timeout=60)
        assert at.number_input(key="av_s_n_10_atajadas").value == 4                    # ya lleva 3: el siguiente
        at.button(key="av_s_crear").click().run(timeout=60)
        assert not at.exception, [x.message for x in at.exception]
    r = A.datos()["reglas"][-1]
    assert (r["stat"], r["alcance"], r["pid"], r["marcas"], r["nombre"]) == ("atajadas", "jugador", "10", [4], "Brayan Cortés")
    assert at.text_input(key="av_texto").value == ""                                    # el cuadro queda listo para otro


def test_un_nombre_que_espn_no_conoce_lo_dice():
    from streamlit.testing.v1 import AppTest
    _limpio()
    with patch.multiple(A, buscar=lambda s: []):
        at = AppTest.from_function(_pagina_escribiendo).run(timeout=60)
        at.text_input(key="av_texto").input("Fulanito Pérez").run(timeout=60)
    assert not at.exception and "No encontré a «fulanito perez»" in at.warning[0].value
