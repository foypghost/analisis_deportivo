"""Caras de los futbolistas: los retratos de EA FC, todos con la cara en el mismo sitio y sin fondo.

football_rostros.csv dice qué retrato es de cada jugador (nacimiento, número del retrato y nombre). Se actualiza una vez por
temporada con:  python football_rostros.py
"""
import base64
import csv
import io
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image

_ARCHIVO = Path(__file__).with_name("football_rostros.csv")
_UA = {"User-Agent": "Mozilla/5.0 (futbol-app)"}
RETRATO = "https://ratings-images-prod.pulse.ea.com/FC25/full/player-portraits/p{id}.png"   # 512 × 512, unos 350 KB
_LISTA = "https://drop-api.ea.com/rating/ea-sports-fc"
_LADO = 120          # px de la cara chica

_minis = {}          # {dirección de la foto: cara chica lista para un <img>, o "" si no existe}
_pausa = [0.0]       # si rechazan una petición, no se pide nada más hasta esta hora


@lru_cache(maxsize=1)
def _indice():
    """Los jugadores por día de nacimiento («2007-07-13») y por año y palabra del nombre («2007 yamal»)."""
    out = defaultdict(list)
    with open(_ARCHIVO, encoding="utf-8", newline="") as f:
        for nac, i, nombre in csv.reader(f):
            suyo = nombre.split()
            for clave in (nac, *(f"{nac[:4]} {x}" for x in suyo)):
                out[clave].append((i, suyo))
    return out


def retrato(nombre, nacimiento):
    """Dirección del retrato del jugador, o "" si no está en la lista. `nombre` ya normalizado (football_lineas.texto_busqueda).

    Tiene que haber nacido ese día y coincidir en dos palabras del nombre, o en el apellido y la inicial («Alex Baena» y «Alejandro
    Baena»). Si la fecha no calza, vale el único nacido ese año con el nombre completo igual."""
    p, nac = nombre.split(), str(nacimiento or "")[:10]
    if not p or not nac:
        return ""
    mejor, puntos = "", 1
    for i, suyo in _indice().get(nac, ()):
        comun = len({x for x in p if x in suyo})
        if comun == 1 and (len(p) == 1 or (p[-1] in suyo and p[0][0] == suyo[0][0])):
            comun = 1.5      # los gemelos comparten día y apellido: gana el del nombre completo
        if comun > puntos:
            mejor, puntos = i, comun
    if not mejor and len(p) > 1:
        iguales = [i for i, suyo in _indice().get(f"{nac[:4]} {p[-1]}", ()) if set(p) <= set(suyo)]
        mejor = iguales[0] if len(iguales) == 1 else ""
    return RETRATO.format(id=mejor) if mejor else ""


def _bajar(url):
    if time.time() < _pausa[0]:
        return
    try:
        r = requests.get(url, headers=_UA, timeout=8)
        if r.status_code == 404 or (r.status_code == 403 and "xml" in r.headers.get("content-type", "")):
            _minis[url] = ""             # ese retrato no existe: el almacén de EA contesta 403 con un XML en vez de 404
        elif r.status_code in (403, 429):
            _pausa[0] = time.time() + 3600
        elif r.ok:
            im = Image.open(io.BytesIO(r.content)).convert("RGBA")
            borde = (im.width - im.height) // 2          # las de ESPN son más anchas que altas: queda el centro
            im = im.crop((borde, 0, im.width - borde, im.height)).resize((_LADO, _LADO), Image.LANCZOS)
            b = io.BytesIO()
            im.save(b, "WEBP", quality=82)
            _minis[url] = "data:image/webp;base64," + base64.b64encode(b.getvalue()).decode()
    except Exception:  # noqa: BLE001 - la cara es un extra: sin ella queda la silueta
        pass


def faltan(urls):
    """Las fotos de esa lista cuya cara chica todavía no está en memoria."""
    return [u for u in dict.fromkeys(urls) if u and u not in _minis]


def bajar(urls):
    """Baja (a la vez) las caras chicas que falten. Después, cada una está en mini(url)."""
    with ThreadPoolExecutor(10) as ex:
        list(ex.map(_bajar, faltan(urls)))


def mini(url):
    return _minis.get(url, "")


_SILUETA = quote("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100' fill='#9dbbac'><circle cx='50' cy='41' r='17'/>"
                 "<path d='M16 100c0-24 15-36 34-36s34 12 34 36z'/></svg>")
CSS = ("<style>.ro{position:relative;display:block;flex:none;overflow:hidden;border-radius:50%;background:#dfece5 center/100% no-repeat}"
       ".ro img{position:absolute;inset:0;width:100%;height:100%}"
       ".ro-sin{background-image:url(\"data:image/svg+xml," + _SILUETA + "\")}</style>\n")      # el salto deja pegar otro <style> detrás


def circulo(url):
    """La cara dentro de un círculo (o una silueta). El tamaño se lo da quien lo usa."""
    cara = mini(url)
    return f'<span class="ro"><img src="{cara}" alt=""></span>' if cara else '<span class="ro ro-sin"></span>'


def _actualizar():
    """Descarga la lista completa (unas 180 peticiones, despacio) y la guarda en football_rostros.csv."""
    from datetime import datetime
    from football_lineas import texto_busqueda
    filas, desde, total = [], 0, 1
    while desde < total:
        r = requests.get(_LISTA, params={"locale": "en", "limit": 100, "offset": desde}, headers=_UA, timeout=25)
        r.raise_for_status()
        js = r.json()
        total = js["totalItems"]
        for j in js["items"]:
            if (j.get("gender") or {}).get("id") == 0 and j.get("birthdate"):
                nombre = texto_busqueda(" ".join(j.get(k) or "" for k in ("firstName", "lastName", "commonName"))).split()
                filas.append((f"{datetime.strptime(j['birthdate'].split()[0], '%m/%d/%Y'):%Y-%m-%d}", j["id"], " ".join(dict.fromkeys(nombre))))
        desde += 100
        time.sleep(0.4)
    with open(_ARCHIVO, "w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows(sorted(filas))
    print(len(filas), "jugadores guardados en", _ARCHIVO.name)


if __name__ == "__main__":
    _actualizar()
