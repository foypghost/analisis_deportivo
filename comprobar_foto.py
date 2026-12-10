"""Uso:  python comprobar_foto.py <número de la foto de 365Scores, sin la «s»>   (está en football_rostros.csv)
Dice si 365Scores entrega la foto con transparencia propia y guarda foto_f_png.png / foto_f_jpg.jpg para verlas."""
import io, sys
import numpy as np, requests
from PIL import Image

base = "https://imagecache.365scores.com/image/upload/{},w_300,h_300,c_thumb,g_face,z_0.5/Athletes/" + sys.argv[1]
for fmt, ext in (("f_png", "png"), ("f_jpg", "jpg")):
    r = requests.get(base.format(fmt), headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    im = Image.open(io.BytesIO(r.content))
    open(f"foto_{fmt}.{ext}", "wb").write(r.content)
    if im.mode in ("RGBA", "LA", "PA"):
        al = np.asarray(im.convert("RGBA"))[..., 3]
        print(fmt, "→ alfa mínimo", al.min(), "· borde de arriba, media", al[0].mean().round(1), "(0 = transparente)")
    else:
        print(fmt, "→ sin transparencia (fondo opaco)")
