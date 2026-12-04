"""Fútbol · qué hizo cada jugador en el 1.er y en el 2.º tiempo, leído de la narración de ESPN (trae cada tiro, falta y tarjeta con su minuto).

La suma de los dos tiempos se compara con el total oficial del jugador: si no coincide, ese reparto no se muestra.
"""
import re

from common import normalizar

_FALTA = re.compile(r"^(?:Foul|Handball|Penalty conceded) by (.+?) \(")
_FALTA_REC = re.compile(r"^(?:Penalty .+?\. )?(.+?) (?:\(.+?\) wins a free kick|draws a foul)")
_OFFSIDE = re.compile(r"\. (.+?) is caught offside")
_LEJOS = re.compile(r"outside the box|long range|than \d+ yards|from a free kick")
_OFICIALES = ("tiros", "tp", "goles", "asist", "faltas", "faltas_rec", "tarjetas", "fuera_juego", "paradas", "goles_rec")


def repartir(js, equipos):
    """Añade a cada jugador de `equipos` (ver football_lineas._parse_resumen) "t": {dato: [1.er tiempo, 2.º tiempo]}, solo con lo que no es cero.
    Si ESPN no narró el partido, los deja sin "t"."""
    jugadas = [(x.get("text") or "", x["play"], str((x["play"].get("type") or {}).get("type") or "")) for x in js.get("commentary") or [] if x.get("play")]
    if not any(t.startswith("shot") for _, _, t in jugadas):
        return
    por_nombre, por_texto = {}, {}
    for tid, jug in equipos.items():
        for p in jug:
            p["t"] = {}
            por_nombre[p["nombre"]] = por_texto[normalizar(p["nombre"])] = (tid, p)
    porteros = {tid: [p for p in jug if p["pos"] == "G"] for tid, jug in equipos.items()}

    for texto, jugada, tipo in jugadas:
        tiempo = (jugada.get("period") or {}).get("number")
        if tiempo not in (1, 2):
            continue
        nombres = [(a.get("athlete") or {}).get("displayName") for a in jugada.get("participants") or []]
        autor, otro = (por_nombre.get(nombres[k]) if len(nombres) > k else None for k in (0, 1))

        def suma(quien, *datos):
            for d in datos if quien else ():
                quien[1]["t"].setdefault(d, [0, 0])[tiempo - 1] += 1

        def escrito(patron, si_no):      # en las faltas manda el texto: a veces los participantes vienen cambiados
            m = patron.search(texto)
            return (por_texto.get(normalizar(m.group(1))) or si_no) if m else None

        def portero(tid, dato):          # con dos porteros en el partido no se sabe a cuál le tocó
            if len(porteros.get(tid) or ()) == 1:
                suma((tid, porteros[tid][0]), dato)

        gol = tipo.startswith("goal") or tipo == "penalty---scored"
        if gol or tipo.startswith(("shot", "penalty---")):
            puerta = gol or tipo in ("shot-on-target", "penalty---saved")
            suma(autor, "tiros", "tp" if puerta else "bloq" if tipo == "shot-blocked" else "fuera", *(["goles"] if gol else []),
                 *([] if _LEJOS.search(texto) else ["area"]), *(["cabeza"] if "header" in texto else []))
            suma(otro, "pases", *(["asist"] if gol else []))
            rival = next((t for t in equipos if autor and t != autor[0]), None)
            if puerta:
                portero(rival, "goles_rec" if gol else "paradas")
        elif tipo == "own-goal" and autor:
            portero(autor[0], "goles_rec")
        elif tipo in ("yellow-card", "red-card"):
            suma(autor, "tarjetas")
        elif tipo == "offside":
            suma(escrito(_OFFSIDE, None), "fuera_juego")
        else:
            suma(escrito(_FALTA, autor), "faltas")
            suma(escrito(_FALTA_REC, otro), "faltas_rec")


def validos(t, oficial):
    """{dato: [1.er tiempo, 2.º tiempo]} con lo que coincide con los totales oficiales. {} si el partido no tiene narración."""
    if t is None:
        return {}
    bien = {d: t.get(d, [0, 0]) for d in _OFICIALES if sum(t.get(d, ())) == oficial[d]}
    if "tiros" in bien:
        bien.update({d: t.get(d, [0, 0]) for d in ("area", "cabeza", "pases")})
        if "tp" in bien:
            bien.update({d: t.get(d, [0, 0]) for d in ("fuera", "bloq")})
    return bien
