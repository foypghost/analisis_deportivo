"""Busca la foto de los jugadores de fútbol que todavía no tienen cara y las agrega a football_rostros.csv.

Uso, una vez por temporada (tarda unos 20 minutos):  python actualizar_rostros.py
"""
import csv
import re
import sys
import time
from collections import Counter, defaultdict
from difflib import SequenceMatcher

import requests

import football_lineas as fl
import football_rostros as rostros

_API = "https://webws.365scores.com/web/"
_FIJO = {"appTypeId": 5, "langId": 14, "timezoneName": "America/Lima", "userCountryId": 1}
_UA = {"User-Agent": "Mozilla/5.0 (futbol-app)"}
_OTRAS = re.compile(r"femen|mujer|wom|\bfem\b|\(f\)|damas|frauen|ladies|nwsl|damall|amistos|concacaf w", re.I)


def _pedir(ruta, **datos):
    r = requests.get(_API + ruta, params={**_FIJO, **datos}, headers=_UA, timeout=40)
    if r.status_code in (403, 429):
        sys.exit("365Scores rechazó la petición: inténtalo otro día.")
    time.sleep(0.4)
    return r.json() if r.ok else {}


def descargar():
    """Los planteles de las ligas masculinas de 365Scores: {número: (palabras del nombre, nacimiento, equipo, versión de la foto)}"""
    equipos, out = {}, {}
    for c in _pedir("competitions/", sports=1)["competitions"]:
        if c["hasStandings"] and c["competitorsType"] == 1 and not _OTRAS.search(c["name"]):
            for tabla in _pedir("standings/", competitions=c["id"]).get("standings") or []:
                equipos.update((f["competitor"]["id"], f["competitor"]["name"]) for f in tabla.get("rows") or [] if f.get("competitor"))
    ids = list(equipos)
    for i in range(0, len(ids), 12):
        for plantel in _pedir("squads/", competitors=",".join(map(str, ids[i:i + 12]))).get("squads") or []:
            for a in plantel["athletes"]:
                if a.get("gender", 1) == 1:
                    palabras = fl.texto_busqueda(f"{a['name']} {a.get('shortName') or ''}").split()
                    out[str(a["id"])] = (list(dict.fromkeys(palabras)), (a.get("birthdate") or "")[:10],
                                         equipos.get(plantel["competitorId"], ""), a.get("imageVersion", 1))
        print(f"{min(i + 12, len(ids))} de {len(ids)} equipos", end="\r")
    return out


def _por_fecha(p, nac, perfiles, indice):
    """El que nació ese día y coincide en dos palabras del nombre, o en el apellido y la inicial («Alex Baena» y «Alejandro Baena»).
    Si la fecha no calza, vale el único nacido ese año con el nombre completo igual."""
    mejor, puntos = "", 1
    for i in indice.get(nac, ()):
        suyo = perfiles[i][0]
        comun = len(set(p) & set(suyo))
        if comun == 1 and (len(p) == 1 or (p[-1] in suyo and p[0][0] == suyo[0][0])):
            comun = 1.5      # los gemelos comparten día y apellido: gana el del nombre completo
        if comun > puntos:
            mejor, puntos = i, comun
    if not mejor and len(p) > 1:
        iguales = [i for i in indice.get(f"{nac[:4]} {p[-1]}", ()) if set(p) <= set(perfiles[i][0])]
        mejor = iguales[0] if len(iguales) == 1 else ""
    return mejor


def _parecido(p, nac, suyo, su_nac):
    """Cuánto se parecen dos jugadores del mismo equipo (0 si no son el mismo)."""
    comun = len(set(p) & set(suyo))
    letras = SequenceMatcher(None, " ".join(sorted(p)), " ".join(sorted(suyo))).ratio()
    if nac and nac == su_nac and (comun or letras >= 0.55):
        return 2 + letras
    if comun >= 2 and (set(p) <= set(suyo) or set(suyo) <= set(p) or letras >= 0.8):
        return 1 + letras
    return letras if comun and len(p) > 1 and letras >= 0.88 else 0


def emparejar(mundo, perfiles):
    """{número de ESPN: número de 365Scores}. Primero por nacimiento y nombre; con esos se sabe qué equipo es cuál, y los que quedan
    se buscan dentro de su equipo (ESPN no trae la fecha de nacimiento de todos)."""
    indice = defaultdict(list)
    for i, (suyo, nac, _, _) in perfiles.items():
        if nac and suyo:
            for clave in (nac, *(f"{nac[:4]} {x}" for x in suyo)):
                indice[clave].append(i)
    jugadores, equipos = {}, defaultdict(set)
    for j in mundo:
        jugadores[j["jid"]] = (fl.texto_busqueda(j["nombre"]).split(), str(j["nac"] or "")[:10])
        equipos[j["jid"]].add(j["team_id"])
    dueno, votos, planteles = {}, defaultdict(Counter), defaultdict(list)
    for jid, (p, nac) in jugadores.items():
        i = _por_fecha(p, nac, perfiles, indice) if p and nac else ""
        if i:      # una foto es de un solo jugador: el que más se le parece
            dueno[i] = max(dueno.get(i, (0, "")), (_parecido(p, nac, *perfiles[i][:2]), jid))
    out = {jid: i for i, (_, jid) in dueno.items() if jid}
    for jid, i in out.items():
        for t in equipos[jid]:
            votos[t][perfiles[i][2]] += 1
    for i, perfil in perfiles.items():
        planteles[perfil[2]].append(i)
    usados = set(out.values())
    for jid, (p, nac) in jugadores.items():
        if jid in out or not p:
            continue
        suyos = {e for t in equipos[jid] for e, v in votos[t].items() if e and v >= min(3, sum(votos[t].values())) and v >= 0.15 * sum(votos[t].values())}
        hay = sorted(((_parecido(p, nac, *perfiles[i][:2]), i) for e in suyos for i in planteles[e] if i not in usados), reverse=True)[:2]
        if hay and hay[0][0] and (len(hay) == 1 or hay[0][0] - hay[1][0] > 0.1):      # si dos se parecen igual, no se elige ninguno
            out[jid] = hay[0][1]
            usados.add(hay[0][1])
    return out


def _existe(url):
    return requests.head(url, headers=_UA, timeout=20).ok


def agregar(nuevas, perfiles):
    """Suma al archivo las fotos que existen. La versión 1 es «sin foto»; en la 2 a veces falta y se comprueba."""
    caras = {**rostros.leer(), **{jid: f"s{i}" for jid, i in nuevas.items() if perfiles[i][3] != 1 and (perfiles[i][3] != 2 or _existe(rostros.direccion(f"s{i}")))}}
    with open(rostros.ARCHIVO, "w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows(sorted(caras.items(), key=lambda c: int(c[0])))
    return len(caras)


if __name__ == "__main__":
    perfiles = descargar()
    print("\nJugadores con cara:", agregar(emparejar(fl._jugadores_mundo(), perfiles), perfiles))
