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
