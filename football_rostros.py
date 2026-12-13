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


def _caja(x, r):
    """Suma de cada ventana de (2r+1) × (2r+1) píxeles, con imágenes integrales (x: alto × ancho × canales)."""
    p = np.pad(x, ((r + 1, r), (r + 1, r), (0, 0)))
    c = p.cumsum(0).cumsum(1)
    k = 2 * r + 1
    return c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]


def _sin_fondo(im, tol=26):
    """Quita el fondo de un retrato (blanco, gris claro o con degradado suave): solo lo que se parece al color del borde y está
    conectado a él, así una camiseta blanca se queda. Luego limpia las motas y los flecos que deja el JPEG, suaviza el contorno y
    separa del fondo los píxeles de la orilla que quedaron mezclados con él (el halo claro del pelo, las orejas y el cuello)."""
    rgb = im.convert("RGB")
    a = np.asarray(rgb, np.float32)
    alto, ancho = a.shape[:2]
    borde = np.concatenate([a[0], a[:, 0], a[:, -1]])
    bg = np.median(borde, axis=0)                                   # color del fondo, medido en el borde de arriba y los lados
    # Marco del color del fondo alrededor (arriba y lados; abajo no): desde ahí se inunda todo lo parecido que lo toque.
    g = Image.new("RGB", (ancho + 2, alto + 1), tuple(int(v) for v in bg))
    g.paste(rgb, (1, 1))
    marca = (255, 0, 255)
    ImageDraw.floodfill(g, (0, 0), marca, thresh=tol)
    fondo = (np.asarray(g.crop((1, 1, ancho + 1, alto + 1))) == marca).all(2)
    # La figura: se quitan las motas sueltas (apertura) y se le come ~1 px de contorno, que es donde queda el halo claro del JPEG.
    fig = Image.fromarray((~fondo * 255).astype("uint8"))
    fig = fig.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))      # apertura: fuera flecos y motas finas
    fig = fig.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.0))  # contorno un poco más adentro y suave
    alfa = np.clip((np.asarray(fig, np.float32) / 255 - .15) / .7, 0, 1)
    # Orilla (hasta 6 px de la figura junto al fondo): cada píxel es una mezcla del color de la figura de al lado (el promedio de lo
    # que hay cerca, bien adentro y distinto del fondo) y del fondo. Cuánto tiene de figura se mide proyectando sobre la recta
    # fondo -> figura. Se fía del todo en los 2 primeros px y nada desde el 6.º, así los brillos de la piel cerca del borde (la luz
    # de estudio en una oreja) no se vuelven transparentes. Una camiseta blanca contra el fondo blanco no se puede separar: queda igual.
    fondo_img = Image.fromarray((fondo * 255).astype("uint8"))
    orilla = np.asarray(fondo_img.filter(ImageFilter.MaxFilter(13)), bool) & ~fondo
    firme = (~orilla & ~fondo & (np.sqrt(((a - bg) ** 2).sum(2)) > 60)).astype(np.float32)[..., None]
    suma, cuenta = _caja(a * firme, 6), _caja(firme, 6)
    d = np.where(cuenta > 0, suma / np.maximum(cuenta, 1e-6), a) - bg
    largo2 = (d ** 2).sum(2)
    parte = np.clip(((a - bg) * d).sum(2) / np.maximum(largo2, 1e-6), 0, 1)
    anillos = sum(np.asarray(fondo_img.filter(ImageFilter.MaxFilter(2 * k + 1)), bool) for k in range(1, 7))   # 6 en el 1.er px, 1 en el 6.º
    confianza = np.clip((5 - anillos) / 4, 0, 1)
    alfa = np.where(orilla & (largo2 > 60 ** 2), np.minimum(alfa, parte + (1 - parte) * confianza), alfa)
    alfa = np.where(alfa < .06, 0, alfa)
    # Color de la orilla sin el fondo que se mezcló en ella.
    visible = np.maximum(alfa[..., None], .02)
    color = np.where(alfa[..., None] > .02, (a - (1 - alfa[..., None]) * bg) / visible, a)
    return Image.fromarray(np.dstack([np.clip(color, 0, 255), alfa * 255]).astype("uint8"), "RGBA")


def _transparente(im):
    """True si la imagen ya trae su propio recorte: el borde de arriba y los lados es (casi) transparente."""
    if im.mode not in ("RGBA", "LA", "PA"):
        return False
    al = np.asarray(im.convert("RGBA"))[..., 3]
    borde = np.concatenate([al[0], al[:, 0], al[:, -1]])
    return float(borde.mean()) < 40


@st.cache_data(ttl=86400, max_entries=200, show_spinner=False)
def _recortada(url, version=4):      # `version`: súbela al cambiar el recorte, así no se sirven las fotos viejas guardadas en caché
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (futbol-app)"}, timeout=8)
    r.raise_for_status()
    im = Image.open(io.BytesIO(r.content))
    # Si 365Scores la entrega con su recorte original (PNG con transparencia) se usa tal cual: es perfecto y no toca la camiseta.
    # Solo si viene con fondo opaco se intenta quitarlo a mano (_sin_fondo).
    im = im.convert("RGBA") if _transparente(im) else _sin_fondo(im)
    b = io.BytesIO()
    im.save(b, "WEBP", quality=88)
    return "data:image/webp;base64," + base64.b64encode(b.getvalue()).decode()


def grande(url):
    """La foto del jugador para su ficha, sin fondo. "" si no tiene o no se pudo bajar."""
    if "365scores" not in url:
        return url
    try:      # f_png en vez de f_jpg: así conserva la transparencia original de la foto
        return _recortada(url.replace("w_150,h_150", "w_300,h_300").replace("z_0.75", "z_0.5").replace("f_jpg", "f_png"))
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
