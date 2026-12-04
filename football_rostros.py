"""Caras de los futbolistas, todas con el mismo encuadre.

football_rostros.csv dice qué foto es de cada jugador: número de ESPN y número de la foto («s» de 365Scores, «e» de EA FC).
Se pone al día una vez por temporada con:  python actualizar_rostros.py
"""
import base64
import csv
import io
from pathlib import Path
from urllib.parse import quote

import numpy as np
import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageFilter

ARCHIVO = Path(__file__).with_name("football_rostros.csv")
_FOTO = {"s": "https://imagecache.365scores.com/image/upload/f_jpg,w_150,h_150,c_thumb,g_face,z_0.75/Athletes/{}",
         "e": "https://ratings-images-prod.pulse.ea.com/FC25/full/player-portraits/p{}.png"}


def leer():
    """{número de ESPN: número de la foto}"""
    with open(ARCHIVO, encoding="utf-8", newline="") as f:
        return dict(csv.reader(f))


def direccion(foto):
    return _FOTO[foto[0]].format(foto[1:])


def caras():
    """{número de ESPN: dirección de la cara}"""
    return {jid: direccion(foto) for jid, foto in leer().items()}


def _sin_fondo(im):
    """Quita el fondo blanco de un retrato: solo lo blanco que toca el borde de arriba o los lados (una camiseta blanca se queda)."""
    a = np.asarray(im.convert("RGB"), np.float32)
    claro = a.min(2)
    alto, ancho = claro.shape
    g = Image.new("L", (ancho + 2, alto + 1), 255)
    g.paste(Image.fromarray(np.where(claro >= 243, 255, 0).astype("uint8")), (1, 1))
    ImageDraw.floodfill(g, (0, 0), 128)
    fondo = np.asarray(g.crop((1, 1, ancho + 1, alto + 1))) == 128
    orilla = np.asarray(Image.fromarray((fondo * 255).astype("uint8")).filter(ImageFilter.MaxFilter(5))) > 0
    alfa = np.where(fondo, 0, np.where(orilla, np.clip((252 - claro) / 70, 0, 1), 1)).astype(np.float32)
    visible = np.maximum(alfa[..., None], .02)
    color = np.where(alfa[..., None] > .02, (a - (1 - alfa[..., None]) * 255) / visible, a)      # sin el blanco que se mezcló en la orilla
    return Image.fromarray(np.dstack([np.clip(color, 0, 255), alfa * 255]).astype("uint8"), "RGBA")


@st.cache_data(ttl=86400, max_entries=200, show_spinner=False)
def _recortada(url):
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (futbol-app)"}, timeout=8)
    r.raise_for_status()
    b = io.BytesIO()
    _sin_fondo(Image.open(io.BytesIO(r.content))).save(b, "WEBP", quality=88)
    return "data:image/webp;base64," + base64.b64encode(b.getvalue()).decode()


def grande(url):
    """La foto del jugador para su ficha, sin fondo. "" si no tiene o no se pudo bajar."""
    if "365scores" not in url:
        return url
    try:
        return _recortada(url.replace("w_150,h_150", "w_300,h_300").replace("z_0.75", "z_0.5"))
    except Exception:  # noqa: BLE001 - la cara es un extra: sin ella queda la silueta
        return ""


_SILUETA = quote("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100' fill='#9dbbac'><circle cx='50' cy='41' r='17'/>"
                 "<path d='M16 100c0-24 15-36 34-36s34 12 34 36z'/></svg>")
# al multiplicar, el fondo blanco de la foto toma el color del círculo
CSS = ("<style>.ro{position:relative;isolation:isolate;display:block;flex:none;overflow:hidden;border-radius:50%;background:#e6eeea center/100% no-repeat}"
       ".ro img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;mix-blend-mode:multiply}"
       ".ro-sin{background-image:url(\"data:image/svg+xml," + _SILUETA + "\")}</style>\n")      # el salto deja pegar otro <style> detrás


def circulo(url):
    """La cara dentro de un círculo (o una silueta). El tamaño se lo da quien lo usa."""
    return f'<span class="ro"><img src="{url}" alt=""></span>' if url else '<span class="ro ro-sin"></span>'
