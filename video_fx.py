"""Capa de acabado «motion graphics» para el estilo dinámico del video (solo Pillow + numpy).

Qué agrega, y por qué se ve menos a diapositiva:
  · Fondo de arena: cancha en perspectiva con la pintura y la línea de tres pintadas con los colores de cada equipo, rayos de
    foco, siglas gigantes de los equipos al fondo y viñeta.
  · Luces vivas: un haz que barre la pantalla y partículas (bokeh) que suben despacio, con zoom suave de cámara.
  · Posproducción en cada fotograma: resplandor (bloom) sobre lo brillante, gradación de color con contraste, grano de película,
    aberración cromática y destello horizontal en cada golpe.
  · Marco de transmisión: esquinas animadas con el color de cada equipo.

Todo se calcula a baja resolución cuando se puede, para que el render no se alargue.
"""
from __future__ import annotations

import math
import random
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter

try:
    import numpy as np
except Exception:  # noqa: BLE001
    np = None


def _mezcla(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _coef_perspectiva(dst, src):
    """Coeficientes para Image.transform(PERSPECTIVE): lleva el cuadrilátero de salida `dst` al de entrada `src`."""
    A, B = [], []
    for (x, y), (u, v) in zip(dst, src):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        B.append(u)
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        B.append(v)
    return np.linalg.solve(np.array(A, float), np.array(B, float))


# ----------------------------------------------------------------------------------------------------------------------
# Cancha
# ----------------------------------------------------------------------------------------------------------------------
def _cancha_plana(ca, cb):
    """Media cancha vista desde arriba (30 px por pie). La línea de fondo queda arriba, el medio campo abajo."""
    CW, CH = 1500, 1410
    S = 1
    suelo = Image.new("RGBA", (CW, CH), (96, 62, 38, 255))
    d = ImageDraw.Draw(suelo)
    for x in range(0, CW, 125):                       # tablones
        d.line([(x, 0), (x, CH)], fill=(0, 0, 0, 38), width=3)
    pint = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    dp = ImageDraw.Draw(pint)
    dp.rectangle([510, 0, 990, 570], fill=tuple(ca) + (170,))                                   # pintura
    dp.pieslice([750 - 180, 570 - 180, 750 + 180, 570 + 180], 180, 360, fill=tuple(ca) + (170,))  # medio círculo
    dp.pieslice([750 - 120, 158 - 120, 750 + 120, 158 + 120], 0, 180, fill=tuple(cb) + (90,))
    suelo = Image.alpha_composite(suelo, pint)

    lineas = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    dl = ImageDraw.Draw(lineas)
    w = 9
    blanco = (255, 255, 255, 235)
    dl.rectangle([510, 0, 990, 570], outline=blanco, width=w)
    dl.arc([750 - 180, 570 - 180, 750 + 180, 570 + 180], 0, 360, fill=blanco, width=w)
    dl.arc([750 - 712, 158 - 712, 750 + 712, 158 + 712], 22, 158, fill=tuple(cb) + (255,), width=w + 3)
    dl.line([(90, 0), (90, 425)], fill=tuple(cb) + (255,), width=w + 3)
    dl.line([(1410, 0), (1410, 425)], fill=tuple(cb) + (255,), width=w + 3)
    dl.line([(660, 90), (840, 90)], fill=blanco, width=w)
    dl.ellipse([750 - 22, 158 - 22, 750 + 22, 158 + 22], outline=(255, 150, 60, 255), width=w)
    dl.arc([750 - 120, 158 - 120, 750 + 120, 158 + 120], 0, 180, fill=blanco, width=w)
    dl.line([(0, CH - 6), (CW, CH - 6)], fill=blanco, width=w)
    dl.arc([750 - 180, CH - 180, 750 + 180, CH + 180], 180, 360, fill=blanco, width=w)
    resp = lineas.filter(ImageFilter.GaussianBlur(14))            # resplandor de las líneas
    suelo = Image.alpha_composite(suelo, resp)
    suelo = Image.alpha_composite(suelo, lineas)
    return suelo


# ----------------------------------------------------------------------------------------------------------------------
# Fondo estático (se dibuja una vez)
# ----------------------------------------------------------------------------------------------------------------------
def fondo_arena(W, H, pad, ca, cb, sigla_v, sigla_l, fuente):
    """Imagen RGB de (W+pad) × (H+pad) con la arena de los dos equipos. `fuente(px)` devuelve la fuente de los títulos."""
    bw, bh = W + pad, H + pad
    navy = (6, 9, 22)
    # 1) base: degradado vertical con el color de cada equipo a un lado
    x = np.linspace(0, 1, bw, dtype=np.float32)[None, :, None]
    y = np.linspace(0, 1, bh, dtype=np.float32)[:, None, None]
    tint = np.array(ca, np.float32)[None, None, :] * (1 - x) + np.array(cb, np.float32)[None, None, :] * x
    arriba = np.clip(1.15 - y * 1.7, 0, 1)                         # el color se siente arriba y se apaga hacia abajo
    base = np.array(navy, np.float32)[None, None, :] + tint * (0.30 * arriba + 0.05)
    # 2) halo detrás del centro (donde van los escudos)
    cx, cy = 0.5, 0.30
    r2 = ((x - cx) / 0.55) ** 2 + ((y - cy) / 0.30) ** 2
    base += np.clip(1 - r2, 0, 1) ** 2 * np.array((28, 30, 44), np.float32)
    im = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB").convert("RGBA")

    # 3) siglas gigantes de cada equipo
    ov = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    f = fuente(int(bw * 0.52))
    for sig, col, px in ((sigla_v, ca, 0.27), (sigla_l, cb, 0.73)):
        d.text((bw * px, bh * 0.27), str(sig)[:3], font=f, fill=tuple(col) + (14,), anchor="mm",
               stroke_width=5, stroke_fill=tuple(col) + (70,))
    im = Image.alpha_composite(im, ov)

    # 4) cancha en perspectiva (mitad inferior)
    plano = _cancha_plana(ca, cb)
    top, ancho_top = bh * 0.47, bw * 0.46
    dst = [((bw - ancho_top) / 2, top), ((bw + ancho_top) / 2, top), (bw * 1.45, bh * 1.02), (-bw * 0.45, bh * 1.02)]
    src = [(0, 0), (plano.width, 0), (plano.width, plano.height), (0, plano.height)]
    co = _coef_perspectiva(dst, src)
    cancha = plano.transform((bw, bh), Image.PERSPECTIVE, tuple(co), Image.BICUBIC)
    rampa = np.clip((np.arange(bh, dtype=np.float32) - top) / (bh * 0.20), 0, 1) ** 1.3          # entra desde la niebla
    a = np.asarray(cancha.getchannel("A"), dtype=np.float32) * rampa[:, None]
    cancha.putalpha(Image.fromarray(a.astype(np.uint8), "L"))
    oscuro = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    oscuro.putalpha(Image.fromarray((np.clip(rampa, 0, 1) * 28).astype(np.uint8)[:, None].repeat(bw, 1), "L"))
    im = Image.alpha_composite(im, cancha)
    im = Image.alpha_composite(im, oscuro)

    # 5) rayos de foco
    luz = Image.new("RGB", (bw, bh), (0, 0, 0))
    dl = ImageDraw.Draw(luz)
    for i, (px, col) in enumerate(((0.12, ca), (0.36, ca), (0.64, cb), (0.88, cb))):
        x0 = bw * px
        dl.polygon([(x0 - 26, 0), (x0 + 26, 0), (x0 + (px - 0.5) * 380 + 330, bh * 0.66), (x0 + (px - 0.5) * 380 - 330, bh * 0.66)],
                   fill=_mezcla((0, 0, 0), col, 0.38))
    luz = luz.filter(ImageFilter.GaussianBlur(46))
    im = ImageChops.add(im.convert("RGB"), luz)

    # 6) viñeta
    vm = Image.new("L", (bw // 6, bh // 6), 0)
    ImageDraw.Draw(vm).ellipse([-bw // 18, -bh // 22, bw // 6 + bw // 18, bh // 6 + bh // 22], fill=255)
    vm = vm.filter(ImageFilter.GaussianBlur(26)).resize((bw, bh), Image.BILINEAR)
    im.paste(Image.new("RGB", (bw, bh), (2, 3, 9)), (0, 0), ImageChops.invert(vm).point(lambda v: int(v * 0.72)))
    return im


# ----------------------------------------------------------------------------------------------------------------------
# Capa animada sobre el fondo
# ----------------------------------------------------------------------------------------------------------------------
class Luces:
    """Haz que barre la pantalla y partículas que suben. Una instancia por video."""

    def __init__(self, W, H, ca, cb, n=34):
        self.W, self.H, self.ca, self.cb = W, H, ca, cb
        rnd = random.Random(7)
        self.p = [dict(x=rnd.random(), y=rnd.random(), v=rnd.uniform(0.012, 0.04), r=rnd.choice((2, 2, 3, 4, 6)),
                       c=rnd.choice((ca, cb, (255, 255, 255))), a=rnd.uniform(0.25, 0.8), ph=rnd.random() * 6.28) for _ in range(n)]

    def aplicar(self, im, g):
        W, H = self.W, self.H
        w4, h4 = W // 4, H // 4
        capa = Image.new("RGB", (w4, h4), (0, 0, 0))
        d = ImageDraw.Draw(capa)
        for q in self.p:
            yy = (q["y"] - g * q["v"]) % 1.0
            xx = q["x"] + 0.02 * math.sin(g * 0.8 + q["ph"])
            tw = 0.55 + 0.45 * math.sin(g * 2.2 + q["ph"])
            col = _mezcla((0, 0, 0), q["c"], q["a"] * tw)
            r = q["r"]
            d.ellipse([xx * w4 - r, yy * h4 - r, xx * w4 + r, yy * h4 + r], fill=col)
        # haz de luz diagonal que cruza cada ~5 s, alternando el color de los equipos (también a baja resolución)
        ciclo = g / 5.2
        k, n = ciclo % 1.0, int(ciclo)
        col = self.ca if n % 2 == 0 else self.cb
        haz = Image.new("RGB", (w4, h4), (0, 0, 0))
        x0 = (-0.45 + 1.9 * k) * w4
        ImageDraw.Draw(haz).polygon([(x0, 0), (x0 + w4 * 0.22, 0), (x0 + w4 * 0.22 - h4 * 0.42, h4), (x0 - h4 * 0.42, h4)],
                                    fill=_mezcla((0, 0, 0), _mezcla((255, 255, 255), col, 0.5), 0.24))
        capa = ImageChops.add(capa.filter(ImageFilter.GaussianBlur(1.1)), haz.filter(ImageFilter.GaussianBlur(5)))
        return ImageChops.add(im, capa.resize((W, H), Image.BILINEAR))


# ----------------------------------------------------------------------------------------------------------------------
# Posproducción
# ----------------------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _tablas():
    """Tabla de 768 valores para Image.point en RGB: curva en S (más contraste), luces cálidas y sombras algo frías."""
    t = []
    for canal in range(3):
        for v in range(256):
            x = v / 255
            cur = x * 0.55 + (x * x * (3 - 2 * x)) * 0.45
            if canal == 0:
                y = cur * 1.03 + 0.012
            elif canal == 1:
                y = cur
            else:
                y = cur * 0.99 + 0.022 * (1 - cur)
            t.append(int(max(0, min(1, y)) * 255 + 0.5))
    return t


@lru_cache(maxsize=1)
def _umbral():
    return [int(max(0, min(255, (v - 135) * 1.9))) for v in range(256)]


@lru_cache(maxsize=1)
def _suave():
    return [int(v * 0.6) for v in range(256)]


@lru_cache(maxsize=4)
def _grano(W, H):
    """Cinco cuadros de grano (gris medio ± ruido) para sumar con offset -128."""
    if np is None:
        return []
    rng = np.random.default_rng(11)
    out = []
    for _ in range(5):
        r = rng.integers(125, 132, (H // 3, W // 3), dtype=np.uint8)
        out.append(Image.fromarray(r, "L").resize((W, H), Image.BILINEAR).convert("RGB"))
    return out


def post(im, g, golpe=0.0):
    """Resplandor + gradación + grano (+ aberración cromática y destello si hay golpe). Devuelve una Image RGB."""
    W, H = im.size
    brillo = im.resize((W // 8, H // 8), Image.BILINEAR).point(_umbral() * 3).filter(ImageFilter.GaussianBlur(5))
    im = ImageChops.add(im, brillo.resize((W, H), Image.BILINEAR).point(_suave() * 3))     # bloom
    im = im.point(_tablas())                                                                # gradación
    if golpe > 1.0:
        k = max(1, int(golpe * 0.45))
        r, gg, b = im.split()
        im = Image.merge("RGB", (ImageChops.offset(r, k, 0), gg, ImageChops.offset(b, -k, 0)))   # aberración cromática
        f = min(1.0, golpe / 14)
        y0, y1 = int(H * 0.46) - 70, int(H * 0.46) + 70
        franja = Image.new("RGB", (W, y1 - y0), (0, 0, 0))
        dr = ImageDraw.Draw(franja)
        for yy in range(y1 - y0):
            v = int(150 * f * math.exp(-(((yy - 70) / 14.0) ** 2)))
            if v > 2:
                dr.line([(0, yy), (W, yy)], fill=(v, v, v))
        im.paste(ImageChops.add(im.crop((0, y0, W, y1)), franja), (0, y0))                  # destello anamórfico
    gr = _grano(W, H)
    if gr:
        im = ImageChops.add(im, gr[int(g * 30) % 5], 1.0, -128)
    return im


# ----------------------------------------------------------------------------------------------------------------------
# Marco de transmisión
# ----------------------------------------------------------------------------------------------------------------------
def marco(im, t, ca, cb):
    """Esquinas tipo transmisión deportiva que se dibujan al empezar cada escena."""
    W, H = im.size
    k = 1 - (1 - min(1.0, t / 0.5)) ** 3
    L = int(78 * k)
    if L < 4:
        return
    m, w = 46, 5
    d = ImageDraw.Draw(im)
    for (x, y, sx, sy, col) in ((m, int(H * 0.095), 1, 1, ca), (W - m, int(H * 0.095), -1, 1, cb),
                                (m, H - int(H * 0.04), 1, -1, ca), (W - m, H - int(H * 0.04), -1, -1, cb)):
        d.line([(x, y), (x + sx * L, y)], fill=tuple(col), width=w)
        d.line([(x, y), (x, y + sy * L)], fill=tuple(col), width=w)
