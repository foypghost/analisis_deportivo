"""Generador de fondos verticales para publicar (TikTok, Reels, Shorts): NBA, tenis, fútbol y hockey.

Archivo independiente: usa Pillow y numpy (Streamlit ya los trae) y reutiliza la tipografía y el banner de banner_vs.py.
Todo se dibuja por código (cancha en perspectiva, grada con luces, haces de luz, viñeta y grano): no necesitas fotos.

Medidas
    "plantilla"  736 × 1298  (la de tu plantilla; con hd=True se entrega al doble: 1472 × 2596)
    "tiktok"     1080 × 1920

Qué resuelve respecto al fondo anterior
    · El deporte se ve: cancha de baloncesto / tenis / fútbol / hockey con su grada y su iluminación.
    · Los colores de los equipos (A a la izquierda, B a la derecha) tiñen el brillo del fondo y la cancha.
    · El banner VS (opcional) se pega en el centro tal cual (736 × 187 a escala), con una sombra suave por fuera.
    · Arriba hay título (competición) y fecha/hora; el logo y el @ llevan sombra suave.
    · El @ queda por encima de la botonera de TikTok. Viñeta y grano parejos en toda la imagen.

Uso
    import fondos
    fondos.pagina()                                         # página completa (selectores + vista previa + descarga)
    png = fondos.fondo("nba", "#00788C", "#CE1141", banner=banner_vs.banner("CHA", "CHI", formato="banner"),
                       titulo="NBA", fecha="MIÉ 26 NOV · 9:30 PM", handle="@tu_usuario", logo=open("logo.png","rb").read())
    python fondos.py hockey        # desde la terminal: guarda fondo_hockey.png
"""
from __future__ import annotations

import hashlib
import io
import math
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import banner_vs as bv

TAMANOS = {"plantilla": (736, 1298), "tiktok": (1080, 1920)}
NOMBRES_TAM = {"plantilla": "736 × 1298 (tu plantilla)", "tiktok": "1080 × 1920 (TikTok / Reels)"}
DEPORTES = {
    "nba": ("🏀 Baloncesto (NBA)", "NBA", "#00788C", "#CE1141"),
    "tenis": ("🎾 Tenis", "ATP", "#1E88E5", "#F59E0B"),
    "futbol": ("⚽ Fútbol", "FÚTBOL", "#16A34A", "#EF4444"),
    "hockey": ("🏒 Hockey", "NHL", "#2563EB", "#DC2626"),
}
PW, PH = 1500, 2100          # tamaño (en unidades) del plano de la cancha vista desde arriba
Y_HORIZONTE = 0.42           # altura del horizonte (fracción del alto)
Y_BANNER = 0.515             # centro del banner
Y_HANDLE = 0.715             # el @: por encima de la zona que tapa la interfaz de TikTok


# ------------------------------------------------------------------ utilidades
def _col(c) -> tuple:
    return tuple(int(v) for v in c[:3]) if isinstance(c, (tuple, list)) else bv._hex(c)


def _aclarar(c, t):
    return bv._mezcla(c, (255, 255, 255), t)


def _suave(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def _blur(im, r):
    """Desenfoque gaussiano rápido: reduce, difumina y vuelve a ampliar (el resultado es casi idéntico)."""
    f = 1
    while r / f > 6 and f < 8:
        f *= 2
    if f == 1:
        return im.filter(ImageFilter.GaussianBlur(max(r, 0.1)))
    w, h = im.size
    pq = im.resize((max(1, w // f), max(1, h // f)), Image.BILINEAR).filter(ImageFilter.GaussianBlur(r / f))
    return pq.resize((w, h), Image.BILINEAR)


def _gl(shape, cx, cy, sx, sy):
    """Mancha gaussiana (H × W, valores 0..1) centrada en (cx, cy) con desviaciones sx, sy."""
    H, W = shape
    g = 8
    h, w = max(2, H // g), max(2, W // g)
    xs, ys = (np.arange(w) + .5) * g, (np.arange(h) + .5) * g
    m = np.exp(-(((xs[None, :] - cx) / sx) ** 2 + ((ys[:, None] - cy) / sy) ** 2) / 2).astype(np.float32)
    return np.asarray(Image.fromarray(m).resize((W, H), Image.BILINEAR))


def _pantalla(C, color, a):
    """Mezcla «pantalla» (suma luz) de un color con intensidad a (H × W o H × 1)."""
    col = np.array(color, np.float32) / 255
    C[:] = 1 - (1 - C) * (1 - col * np.asarray(a, np.float32)[..., None])


def _tinte(C, color, a):
    col = np.array(color, np.float32) / 255
    a = np.asarray(a, np.float32)[..., None]
    C[:] = C * (1 - a) + col * a


def _pegar(C, capa):
    arr = np.asarray(capa, np.float32) / 255
    a = arr[..., 3:4]
    C[:] = C * (1 - a) + arr[..., :3] * a


def _puntos(C, pts, halo):
    """pts = [(x, y, radio, color, alpha)]: puntos de luz nítidos con un halo suave (bokeh)."""
    H, W, _ = C.shape
    capa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    for x, y, r, col, a in pts:
        d.ellipse([x - r, y - r, x + r, y + r], fill=tuple(col) + (int(a),))
    _pegar(C, _blur(capa, halo))
    _pegar(C, capa)


# ------------------------------------------------------------------ plano de la cancha (vista desde arriba)
class _P:
    """Plano de PW × PH unidades dibujado a escala q. Todas las coordenadas se dan en unidades del plano."""

    def __init__(self, q, fondo):
        self.q = q
        self.img = Image.new("RGB", (int(PW * q), int(PH * q)), fondo)
        self.d = ImageDraw.Draw(self.img, "RGBA")

    def _w(self, w):
        return max(1, int(round(w * self.q)))

    def _p(self, pts):
        return [(x * self.q, y * self.q) for x, y in pts]

    def rect(self, x0, y0, x1, y1, fill=None, line=None, w=0):
        q = self.q
        self.d.rectangle([x0 * q, y0 * q, x1 * q, y1 * q], fill=fill, outline=line, width=self._w(w) if line else 0)

    def rrect(self, x0, y0, x1, y1, r, fill=None, line=None, w=0):
        q = self.q
        self.d.rounded_rectangle([x0 * q, y0 * q, x1 * q, y1 * q], radius=r * q, fill=fill, outline=line,
                                 width=self._w(w) if line else 0)

    def oval(self, cx, cy, r, fill=None, line=None, w=0):
        q = self.q
        self.d.ellipse([(cx - r) * q, (cy - r) * q, (cx + r) * q, (cy + r) * q], fill=fill, outline=line,
                       width=self._w(w) if line else 0)

    def linea(self, pts, fill, w):
        self.d.line(self._p(pts), fill=fill, width=self._w(w), joint="curve")

    def arco(self, cx, cy, r, a0, a1, fill, w, n=72):
        """Arco de circunferencia entre los ángulos a0 y a1 (radianes; 0 = derecha, π/2 = abajo)."""
        self.linea([(cx + r * math.cos(a0 + (a1 - a0) * i / n), cy + r * math.sin(a0 + (a1 - a0) * i / n))
                    for i in range(n + 1)], fill, w)


BLANCO = (246, 246, 240)


def _parquet(p, x0, y0, x1, y1, base, rng, tablilla=26):
    x = x0
    while x < x1:
        y = y0
        while y < y1:
            largo = rng.randint(180, 520)
            t = rng.uniform(-9, 9)
            p.rect(x, y, x + tablilla, min(y + largo, y1), fill=tuple(max(0, min(255, int(c + t))) for c in base))
            y += largo
        x += tablilla
    costura = tuple(int(c * .85) for c in base)
    x = x0
    while x <= x1:
        p.linea([(x, y0), (x, y1)], costura, 1)
        x += tablilla


def _cancha_nba(ca, cb, rng):
    p = _P(Q, (0, 0, 0))
    X0, X1, Y0, Y1, cx = 250, 1250, 110, 1990, 750            # 20 unidades por pie
    _parquet(p, 0, 0, PW, PH, (112, 74, 42), rng)
    _parquet(p, X0, Y0, X1, Y1, (204, 150, 86), rng)
    for lado, color in ((1, ca), (-1, cb)):                   # A defiende el aro lejano, B el cercano
        bl = Y0 if lado == 1 else Y1
        pintura = bv._mezcla(color, (20, 20, 40), .12)
        p.rect(cx - 160, min(bl, bl + lado * 380), cx + 160, max(bl, bl + lado * 380), fill=pintura)
        yft = bl + lado * 380
        p.oval(cx, yft, 120, line=BLANCO, w=6)
        p.rect(cx - 160, min(bl, yft), cx + 160, max(bl, yft), line=BLANCO, w=6)
        cy = bl + lado * 105                                  # centro del aro
        phi0 = math.asin(440 / 475)
        p.linea([(cx + 475 * math.sin(-phi0 + 2 * phi0 * i / 60), cy + lado * 475 * math.cos(-phi0 + 2 * phi0 * i / 60))
                 for i in range(61)], BLANCO, 6)
        for sx in (X0 + 60, X1 - 60):
            p.linea([(sx, bl), (sx, cy + lado * 179)], BLANCO, 6)
        p.linea([(cx - 60, bl + lado * 80), (cx + 60, bl + lado * 80)], BLANCO, 7)
        p.oval(cx, cy, 17, line=(240, 96, 36), w=5)
        p.linea([(cx + 80 * math.sin(-math.pi / 2 + math.pi * i / 24), cy + lado * 80 * math.cos(-math.pi / 2 + math.pi * i / 24))
                 for i in range(25)], BLANCO, 5)
    p.rect(X0, Y0, X1, Y1, line=BLANCO, w=7)
    ym = (Y0 + Y1) / 2
    p.linea([(X0, ym), (X1, ym)], BLANCO, 7)
    p.oval(cx, ym, 120, fill=bv._mezcla(ca, cb, .5) + (70,), line=BLANCO, w=6)
    p.oval(cx, ym, 46, line=BLANCO, w=5)
    return p.img


def _cancha_tenis(ca, cb, rng):
    p = _P(Q, (22, 84, 72))
    X0, X1, Y0, Y1, cx = 390, 1110, 270, 1830, 750            # 20 unidades por pie
    p.rect(X0 - 140, Y0 - 140, X1 + 140, Y1 + 140, fill=(26, 96, 82))
    p.rect(X0, Y0, X1, Y1, fill=(38, 96, 178))
    ym = (Y0 + Y1) / 2
    p.rect(X0 + 90, ym - 420, X1 - 90, ym + 420, fill=(48, 110, 196))   # zona de saque, un poco más clara
    L, w = BLANCO, 6
    p.rect(X0, Y0, X1, Y1, line=L, w=w)
    p.linea([(X0 + 90, Y0), (X0 + 90, Y1)], L, w)
    p.linea([(X1 - 90, Y0), (X1 - 90, Y1)], L, w)
    for y in (ym - 420, ym + 420):
        p.linea([(X0 + 90, y), (X1 - 90, y)], L, w)
    p.linea([(cx, ym - 420), (cx, ym + 420)], L, w)
    for y, s in ((Y0, 1), (Y1, -1)):
        p.linea([(cx, y), (cx, y + s * 24)], L, w)
    p.rect(X0 - 40, ym + 5, X1 + 40, ym + 30, fill=(8, 24, 52, 120))   # sombra de la red
    p.rect(X0 - 40, ym - 7, X1 + 40, ym + 7, fill=(18, 22, 30))
    p.rect(X0 - 40, ym - 9, X1 + 40, ym - 3, fill=(235, 238, 242))
    for x in (X0 - 46, X1 + 46):
        p.oval(x, ym, 14, fill=(20, 24, 32))
    return p.img


def _cancha_futbol(ca, cb, rng):
    p = _P(Q, (30, 100, 50))
    X0, X1, Y0, Y1, cx = 172, 1328, 157, 1942, 750            # 17 unidades por metro
    paso = (Y1 - Y0) / 12
    for i in range(-3, 16):
        y = Y0 + i * paso
        p.rect(0, y, PW, y + paso, fill=(50, 142, 66) if i % 2 == 0 else (42, 126, 58))
    p.rect(0, 0, PW, Y0 - 10, fill=(0, 0, 0, 70))
    p.rect(0, Y1 + 10, PW, PH, fill=(0, 0, 0, 70))
    p.rect(0, Y0 - 10, X0 - 10, Y1 + 10, fill=(0, 0, 0, 70))
    p.rect(X1 + 10, Y0 - 10, PW, Y1 + 10, fill=(0, 0, 0, 70))
    L, w = BLANCO, 6
    p.rect(X0, Y0, X1, Y1, line=L, w=w)
    ym = (Y0 + Y1) / 2
    p.linea([(X0, ym), (X1, ym)], L, w)
    p.oval(cx, ym, 156, line=L, w=w)
    p.oval(cx, ym, 11, fill=L)
    for bl, s in ((Y0, 1), (Y1, -1)):
        p.rect(cx - 342, min(bl, bl + s * 280), cx + 342, max(bl, bl + s * 280), line=L, w=w)
        p.rect(cx - 155, min(bl, bl + s * 94), cx + 155, max(bl, bl + s * 94), line=L, w=w)
        p.oval(cx, bl + s * 187, 9, fill=L)
        ang = math.acos((280 - 187) / 156)
        a0 = (math.pi / 2 - ang) if s == 1 else (-math.pi / 2 - ang)
        p.arco(cx, bl + s * 187, 156, a0, a0 + 2 * ang, L, w)
        p.rect(cx - 62, min(bl, bl - s * 41), cx + 62, max(bl, bl - s * 41), fill=(255, 255, 255, 60), line=L, w=4)
    for x, y, a0 in ((X0, Y0, 0), (X1, Y0, math.pi / 2), (X1, Y1, math.pi), (X0, Y1, -math.pi / 2)):
        p.arco(x, y, 17, a0, a0 + math.pi / 2, L, 4, 12)
    return p.img


def _cancha_hockey(ca, cb, rng):
    p = _P(Q, (14, 20, 40))
    x0, x1, y0, y1, cx = 346, 1154, 100, 2000, 750            # 9,5 unidades por pie
    R = 266
    p.rrect(x0 - 34, y0 - 34, x1 + 34, y1 + 34, R + 34, fill=(236, 240, 246))
    p.rrect(x0 - 12, y0 - 12, x1 + 12, y1 + 12, R + 12, fill=(36, 48, 84))
    p.rrect(x0, y0, x1, y1, R, fill=(224, 237, 249))
    for _ in range(40):                                        # manchas suaves del hielo
        x, y, r = rng.uniform(x0, x1), rng.uniform(y0, y1), rng.uniform(60, 200)
        p.oval(x, y, r, fill=(255, 255, 255, 14) if rng.random() < .5 else (150, 180, 215, 12))
    for _ in range(260):                                       # marcas de patines
        x, y = rng.uniform(x0 + 30, x1 - 30), rng.uniform(y0 + 30, y1 - 30)
        a, l = rng.uniform(0, math.pi), rng.uniform(80, 360)
        p.linea([(x, y), (x + l * math.cos(a), y + l * math.sin(a))], (176, 200, 228, 90), 1.6)
    ROJO, AZUL = (205, 32, 54), (32, 78, 176)
    ym = (y0 + y1) / 2
    p.rect(x0, ym - 7, x1, ym + 7, fill=ROJO)
    p.oval(cx, ym, 142, line=AZUL, w=5)
    p.oval(cx, ym, 15, fill=AZUL)
    for y in (ym - 237, ym + 237):
        p.rect(x0, y - 7, x1, y + 7, fill=AZUL)
    for y in (y0 + 104, y1 - 104):
        p.rect(x0 + 40, y - 2, x1 - 40, y + 2, fill=ROJO)
    for yl, s in ((y0 + 104, 1), (y1 - 104, -1)):
        p.arco(cx, yl, 57, 0 if s == 1 else math.pi, math.pi if s == 1 else 2 * math.pi, ROJO, 3)
        p.rect(cx - 28, min(yl, yl - s * 38), cx + 28, max(yl, yl - s * 38), fill=(255, 255, 255, 120), line=ROJO, w=3)
        for dx in (-209, 209):
            fy = yl + s * 190
            p.oval(cx + dx, fy, 142, line=ROJO, w=4)
            p.oval(cx + dx, fy, 13, fill=ROJO)
    for dx in (-209, 209):
        for fy in (ym - 237 + 47, ym + 237 - 47):
            p.oval(cx + dx, fy, 13, fill=ROJO)
    return p.img


CANCHAS = {"nba": _cancha_nba, "tenis": _cancha_tenis, "futbol": _cancha_futbol, "hockey": _cancha_hockey}
Q = 1.5                      # escala de dibujo del plano (más alto = líneas más nítidas cerca de la cámara)
# media anchura del plano en el horizonte y en el borde inferior (fracción del ancho): cuánta perspectiva
PERSPECTIVA = {"nba": (.60, 1.55), "tenis": (.62, 1.45), "futbol": (.66, 1.55), "hockey": (.64, 1.5)}


# hasta qué punto del plano (en unidades) se usa: justo antes de la línea de fondo cercana, para que la cancha
# llegue hasta el borde inferior de la imagen y no sobre una franja vacía
CORTE = {"nba": 1950, "tenis": 1800, "futbol": 1910, "hockey": 1940}


def _coef(salida, entrada):
    A, B = [], []
    for (x, y), (u, v) in zip(salida, entrada):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        B.append(u)
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        B.append(v)
    return np.linalg.solve(np.array(A, float), np.array(B, float)).tolist()


def _proyectar(plano, W, H, yh, lejos, cerca):
    """Pega el plano en perspectiva: su borde lejano queda en el horizonte y el cercano en el borde inferior."""
    cx = W / 2
    yb = H * 1.01                                    # un pelo más allá del borde, para que no quede ninguna fila translúcida
    salida = [(cx - lejos * W, yh), (cx + lejos * W, yh), (cx + cerca * W, yb), (cx - cerca * W, yb)]
    entrada = [(0, 0), (plano.width, 0), (plano.width, plano.height), (0, plano.height)]
    return plano.convert("RGBA").transform((W, H), Image.PERSPECTIVE, _coef(salida, entrada), Image.BICUBIC)


# ------------------------------------------------------------------ ambiente (grada, luces)
def _publico(C, yh, banda, u, ca, cb, rng, n, cuerpo=1.0):
    H, W, _ = C.shape
    pts = []
    calidos = [(255, 240, 215), (255, 226, 170), (225, 236, 255)]
    for _ in range(n):
        t = rng.random()
        x, y = rng.uniform(0, W), yh - banda * (t ** 1.4) - rng.uniform(0, 2) * u
        r = rng.uniform(1.1, 3.4) * u * (1.2 - .6 * t) * cuerpo
        if rng.random() < .38:
            col = _aclarar(ca if rng.random() > x / W else cb, .35)
        else:
            col = rng.choice(calidos)
        pts.append((x, y, r, col, rng.uniform(55, 190) * (1 - .5 * t)))
    _puntos(C, pts, 2.2 * u)


def _haces(C, yh, ca, cb, rng, n, fuerza):
    H, W, _ = C.shape
    g = 4
    for _ in range(n):
        xt, w0 = rng.uniform(.05, .95) * W, rng.uniform(.015, .04) * W
        xb, wb = xt + rng.uniform(-.18, .18) * W, w0 + rng.uniform(.10, .20) * W
        m = Image.new("L", (W // g, H // g), 0)
        ImageDraw.Draw(m).polygon([((xt - w0 / 2) / g, 0), ((xt + w0 / 2) / g, 0), ((xb + wb / 2) / g, yh / g),
                                   ((xb - wb / 2) / g, yh / g)], fill=255)
        m = np.asarray(m.filter(ImageFilter.GaussianBlur(5)).resize((W, H), Image.BILINEAR), np.float32) / 255
        fade = np.clip(1 - np.arange(H, dtype=np.float32) / yh, 0, 1)[:, None] ** 1.1
        col = _aclarar(bv._mezcla(ca, cb, xt / W), .45)
        _pantalla(C, col, m * fade * fuerza)


def _ambiente(C, deporte, ca, cb, yh, u, rng):
    H, W, _ = C.shape
    sh = (H, W)
    ys = np.arange(H, dtype=np.float32)[:, None]
    _pantalla(C, ca, .55 * _gl(sh, 0, .30 * H, .55 * W, .26 * H))
    _pantalla(C, cb, .55 * _gl(sh, W, .30 * H, .55 * W, .26 * H))
    _pantalla(C, (90, 80, 200), .16 * _gl(sh, W / 2, 0, .5 * W, .12 * H))
    if deporte == "futbol":
        _haces(C, yh, ca, cb, rng, 3, .16)
        luces = []
        for fx in (.11, .89):
            cx, cy = fx * W, yh - .12 * H
            _pantalla(C, (255, 244, 222), .6 * _gl(sh, cx, cy, .13 * W, .04 * H))
            for i in range(3):
                for j in range(4):
                    luces.append((cx + (j - 1.5) * 17 * u, cy + (i - 1) * 15 * u, 5.2 * u, (255, 250, 238), 255))
        _puntos(C, luces, 5 * u)
        _publico(C, yh, .15 * H, u, ca, cb, rng, 1000)
    elif deporte == "tenis":
        _haces(C, yh, ca, cb, rng, 3, .10)
        a = _suave((ys - (yh - .06 * H)) / (.06 * H)) * (ys <= yh)          # muro oscuro del fondo de la pista
        _tinte(C, (10, 44, 52), a * .92)
        _publico(C, yh, .11 * H, u, ca, cb, rng, 380, .8)
        _tinte(C, (80, 170, 170), ((ys > yh - 2.2 * u) & (ys < yh)).astype(np.float32) * .45)
    elif deporte == "hockey":
        _haces(C, yh, (120, 170, 255), (255, 120, 130), rng, 5, .15)
        _publico(C, yh, .15 * H, u, ca, cb, rng, 900)
        cristal = _suave((ys - (yh - .035 * H)) / (.035 * H)) * (ys <= yh)
        _tinte(C, (170, 214, 245), cristal * .26)
        _tinte(C, (240, 248, 255), ((ys > yh - 2 * u) & (ys < yh)).astype(np.float32) * .55)
    else:  # nba
        _haces(C, yh, ca, cb, rng, 5, .20)
        _publico(C, yh, .16 * H, u, ca, cb, rng, 900)
    if deporte in ("nba", "futbol"):
        x = np.linspace(0, 1, W, dtype=np.float32)[None, :]                 # cinta LED de publicidad: color A → color B
        cinta = ((ys > yh - 9 * u) & (ys < yh - 3 * u)).astype(np.uint8) * 255
        cinta = np.repeat(cinta, W, 1)
        cinta = np.asarray(Image.fromarray(cinta).filter(ImageFilter.GaussianBlur(1.2 * u)), np.float32)[:, :, None][..., 0] / 255
        col = np.array(_aclarar(ca, .15), np.float32)[None, None, :] * (1 - x[..., None]) + \
            np.array(_aclarar(cb, .15), np.float32)[None, None, :] * x[..., None]
        C[:] = C * (1 - cinta[..., None] * .85) + col / 255 * cinta[..., None] * .85


# ------------------------------------------------------------------ composición
def _sombra_texto(lz, x, y, txt, f, color, track=0, op=1.0, sombra=.75, radio=5):
    """Texto con sombra suave y opacidad (el texto de Pillow sobre RGBA no mezcla la transparencia)."""
    base = lz.img
    lz.img = Image.new("RGBA", base.size, (0, 0, 0, 0))
    lz.texto(x, y, txt, f, tuple(color) + (255,), track)
    capa, lz.img = lz.img, base
    alfa = capa.getchannel("A")
    if sombra:
        sh = Image.new("RGBA", base.size, (0, 0, 0, 0))
        sh.putalpha(alfa.point(lambda v: int(v * sombra)))
        lz.pegar(_blur(sh, radio * lz.s))
    if op < 1:
        capa.putalpha(alfa.point(lambda v: int(v * op)))
    lz.pegar(capa)


def _poner_banner(lz, datos, cy, k, difuminar=False):
    """Pega el banner a todo el ancho, tal cual (736 × 187 a escala). difuminar=True suaviza sus bordes arriba y abajo."""
    ban = Image.open(io.BytesIO(datos)).convert("RGBA")
    W2 = lz.img.size[0]
    bh = max(2, round(ban.height * W2 / ban.width))
    ban = ban.resize((W2, bh), Image.LANCZOS)
    f = max(2, int(28 * k * lz.s)) if difuminar else 0                       # franja que se difumina arriba y abajo
    if f:
        col = np.ones(bh, np.float32)
        rampa = _suave(np.linspace(0, 1, f, dtype=np.float32))
        col[:f], col[-f:] = rampa, rampa[::-1]
        ban.putalpha(Image.fromarray((np.repeat(col[:, None], W2, 1) * 255).astype(np.uint8)))
    y0 = int(round(cy * lz.s - bh / 2))
    sh = Image.new("RGBA", lz.img.size, (0, 0, 0, 0))                        # sombra suave, solo por fuera del banner
    ImageDraw.Draw(sh).rectangle([0, y0 + f, W2, y0 + bh - f + 14 * k * lz.s], fill=(0, 0, 0, 150))
    lz.pegar(_blur(sh, 20 * k * lz.s))
    capa = Image.new("RGBA", lz.img.size, (0, 0, 0, 0))
    capa.paste(ban, (0, y0))
    lz.pegar(capa)


def _poner_logo(lz, datos, cx, cy, alto, ancho_max):
    try:
        lg = Image.open(io.BytesIO(datos)).convert("RGBA")
    except Exception:  # noqa: BLE001
        return
    caja = lg.getchannel("A").getbbox()
    if caja:
        lg = lg.crop(caja)
    s = lz.s
    r = min(alto * s / lg.height, ancho_max * s / lg.width)
    lg = lg.resize((max(1, int(lg.width * r)), max(1, int(lg.height * r))), Image.LANCZOS)
    capa = Image.new("RGBA", lz.img.size, (0, 0, 0, 0))
    capa.paste(lg, (int(cx * s - lg.width / 2), int(cy * s - lg.height / 2)))
    sh = Image.new("RGBA", lz.img.size, (0, 0, 0, 0))
    sh.putalpha(capa.getchannel("A").point(lambda v: int(v * .7)))
    lz.pegar(_blur(sh, 5 * s))
    lz.pegar(capa)


def _componer(deporte, ca, cb, banner, titulo, fecha, handle, logo, W, H, semilla) -> Image.Image:
    ss = 2
    W2, H2 = W * ss, H * ss
    k = W / 736
    u = k * ss
    rng = random.Random(semilla)
    yh = Y_HORIZONTE * H2

    C = np.empty((H2, W2, 3), np.float32)
    C[:] = (np.linspace(6, 11, H2, dtype=np.float32)[:, None, None] * np.array([1, 1.35, 2.7], np.float32)) / 255

    _ambiente(C, deporte, ca, cb, yh, u, rng)

    lejos, cerca = PERSPECTIVA[deporte]
    plano = CANCHAS[deporte](ca, cb, rng)
    plano = plano.crop((0, 0, plano.width, int(CORTE[deporte] * Q)))
    capa = _proyectar(plano, W2, H2, int(yh), lejos, cerca)
    _pegar(C, np.asarray(capa).astype(np.uint8))

    ys = np.arange(H2, dtype=np.float32)[:, None]
    bruma = (1 - _suave((ys - yh) / (.30 * H2))) * (ys >= yh) * .93           # la cancha emerge de la oscuridad
    _tinte(C, (7, 10, 22), bruma)
    sh = (H2, W2)
    brillo = {"nba": .26, "hockey": .22}.get(deporte, .11)
    _pantalla(C, (255, 248, 235), brillo * _gl(sh, W2 / 2, yh + .22 * H2, .62 * W2, .10 * H2))
    _pantalla(C, ca, .50 * _gl(sh, .02 * W2, yh + .28 * H2, .45 * W2, .20 * H2))   # los colores de los equipos
    _pantalla(C, cb, .50 * _gl(sh, .98 * W2, yh + .28 * H2, .45 * W2, .20 * H2))   # conectan fondo y banner

    x = np.linspace(-1, 1, W2, dtype=np.float32)[None, :]
    y = np.linspace(-1, 1, H2, dtype=np.float32)[:, None]
    vineta = .58 * _suave((np.sqrt(x * x + y * y) / 1.414 - .42) / .58)
    inf = .38 * _suave((ys - .78 * H2) / (.22 * H2))                          # oscurece la zona de la interfaz de TikTok
    _tinte(C, (3, 5, 12), np.clip(vineta + inf, 0, .85))
    _tinte(C, (3, 5, 12), .36 * _gl(sh, W2 / 2, Y_HANDLE * H2, .30 * W2, .024 * H2))   # el @ se lee sobre las líneas

    im = Image.fromarray((np.clip(C, 0, 1) * 255).astype(np.uint8)).convert("RGBA")
    lz = bv._Lienzo.__new__(bv._Lienzo)
    lz.w, lz.h, lz.s, lz.img = W, H, ss, im

    if banner:
        _poner_banner(lz, banner, Y_BANNER * H, k)

    y_logo, y_tit, y_fecha = (.105, .20, .25) if logo else (0, .15, .20)
    if logo:
        _poner_logo(lz, logo, W / 2, y_logo * H, .075 * H, .5 * W)
    if titulo:
        t = titulo.upper()
        _sombra_texto(lz, W / 2, y_tit * H, t, lz.ajustado(t, "fuerte", 46 * k, .86 * W, 9 * k), (255, 255, 255), 9 * k)
    if fecha:
        bv._pildora(lz, W / 2, y_fecha * H, fecha.upper(), 15 * k)
    if handle:
        _sombra_texto(lz, W / 2, Y_HANDLE * H, handle, lz.fuente("semi", 21 * k), (255, 255, 255), 2 * k, op=.92)

    out = np.asarray(lz.img.convert("RGB"), np.float32)
    grano = np.random.default_rng(semilla).normal(0, 4.2, (H2, W2, 1)).astype(np.float32)
    return Image.fromarray(np.clip(out + grano, 0, 255).astype(np.uint8))


# ------------------------------------------------------------------ API
_MEMO: dict = {}


def _h(b):
    return hashlib.sha1(b).hexdigest()[:12] if b else None


def fondo(deporte="nba", color_a="#00788C", color_b="#CE1141", banner=None, titulo="", fecha="", handle="",
          logo=None, tam="plantilla", hd=False, semilla=7) -> bytes:
    """PNG (bytes) del fondo vertical.

    deporte   "nba", "tenis", "futbol" o "hockey".
    color_a/b colores de los equipos (A a la izquierda, B a la derecha): hex «#00788C» o tupla (r, g, b).
    banner    bytes PNG del banner (p. ej. banner_vs.banner(..., formato="banner")) o None.
    titulo    texto grande de arriba (la competición); fecha: píldora de debajo (día y hora); handle: tu @.
    logo      bytes PNG del logo (fondo transparente) o None.
    tam       "plantilla" (736 × 1298) o "tiktok" (1080 × 1920); hd=True lo entrega al doble.
    semilla   cambia la distribución del público y las luces: otra semilla, otra variante.
    """
    if deporte not in CANCHAS:
        raise ValueError(f"Deporte desconocido «{deporte}». Usa: {', '.join(CANCHAS)}.")
    if tam not in TAMANOS:
        raise ValueError(f"Tamaño desconocido «{tam}». Usa: {', '.join(TAMANOS)}.")
    ca, cb = _col(color_a), _col(color_b)
    clave = (deporte, ca, cb, _h(banner), titulo, fecha, handle, _h(logo), tam, bool(hd), int(semilla))
    if clave not in _MEMO:
        if len(_MEMO) > 6:
            _MEMO.clear()
        W, H = TAMANOS[tam]
        img = _componer(deporte, ca, cb, banner, titulo or "", fecha or "", handle or "", logo, W, H, int(semilla))
        if not hd:
            img = img.resize((W, H), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=6)
        _MEMO[clave] = buf.getvalue()
    return _MEMO[clave]


def con_guias(png: bytes) -> bytes:
    """Copia del PNG con las zonas que tapa la interfaz de TikTok marcadas en rojo (solo para la vista previa)."""
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    w, h = im.size
    capa = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    rojo = (255, 40, 60, 70)
    d.rectangle([0, 0, w, .09 * h], fill=rojo)
    d.rectangle([0, .76 * h, w, h], fill=rojo)
    d.rectangle([.84 * w, .50 * h, w, .76 * h], fill=rojo)
    return _salida(Image.alpha_composite(im, capa).convert("RGB"))


def miniatura(png: bytes, ancho=320) -> tuple:
    """(9:16, 3:4) en pequeño: así se ve en el feed y recortada al centro como en la cuadrícula del perfil."""
    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = im.size
    chica = im.resize((ancho, round(ancho * h / w)), Image.LANCZOS)
    ch = round(w * 4 / 3)                                     # 3:4 es más ancha que 9:16: se recorta arriba y abajo
    y0 = (h - ch) // 2
    cuadr = im.crop((0, y0, w, y0 + ch)).resize((ancho, round(ancho * 4 / 3)), Image.LANCZOS)
    return _salida(chica), _salida(cuadr)


def _salida(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def pagina(escudo=None, key="fnd") -> None:
    """Página completa del generador: deporte, colores, banner, textos, vista previa y descarga."""
    import streamlit as st
    ss = st.session_state
    ss.setdefault(f"{key}_seed", 7)

    st.title("🖼️ Generador de fondos")
    st.caption("Fondo vertical para TikTok y Reels con cancha, grada y luces de cada deporte. Mide 736 × 1298 px, "
               "igual que tu plantilla, y deja el centro libre para el banner VS.")

    dep = st.radio("Deporte", list(DEPORTES), format_func=lambda d: DEPORTES[d][0], horizontal=True, key=f"{key}_dep")
    _, tit0, ca0, cb0 = DEPORTES[dep]
    tam = st.radio("Medidas", list(TAMANOS), format_func=NOMBRES_TAM.get, horizontal=True, key=f"{key}_tam")

    izq, der = st.columns([3, 2], gap="large")
    with izq:
        st.markdown("**Equipos y banner**")
        modo = st.radio("Banner en el centro", ["Generarlo aquí", "Subir mi PNG", "Sin banner"], horizontal=True,
                        key=f"{key}_modo", label_visibility="collapsed")
        etq = sub = ""
        nombres = (None, None)
        logos = (None, None)
        if modo == "Generarlo aquí":
            c1, c2 = st.columns(2)
            etq = c1.text_input("Etiqueta del banner", "HOY", max_chars=18, key=f"{key}_etq")
            sub = c2.text_input("Texto bajo el VS", tit0, max_chars=30, key=f"{key}_sub_{dep}")
        if dep == "nba" and modo != "Subir mi PNG":
            siglas = sorted(bv.NBA, key=lambda s: bv.NBA[s][0] + bv.NBA[s][1])
            fmt = lambda s: f"{bv.NBA[s][0]} {bv.NBA[s][1]} ({s})"  # noqa: E731
            c1, c2 = st.columns(2)
            a = c1.selectbox("Equipo A (izquierda)", siglas, index=siglas.index("CHA"), format_func=fmt, key=f"{key}_a")
            b = c2.selectbox("Equipo B (derecha)", siglas, index=siglas.index("CHI"), format_func=fmt, key=f"{key}_b")
            ea, eb = bv.equipo(a), bv.equipo(b)
            ca, cb = bv._vivo(ea["c1"], ea["c2"]), bv._vivo(eb["c1"], eb["c2"])
            nombres = (a, b)
        else:
            c1, c2 = st.columns(2)
            ca = _col(c1.color_picker("Color A (izquierda)", ca0, key=f"{key}_ca_{dep}"))
            cb = _col(c2.color_picker("Color B (derecha)", cb0, key=f"{key}_cb_{dep}"))
            if modo == "Generarlo aquí":
                n1 = c1.text_input("Nombre A", "Equipo A", key=f"{key}_na_{dep}")
                n2 = c2.text_input("Nombre B", "Equipo B", key=f"{key}_nb_{dep}")
                l1 = c1.file_uploader("Logo A (opcional)", ["png", "jpg", "jpeg", "webp"], key=f"{key}_la_{dep}")
                l2 = c2.file_uploader("Logo B (opcional)", ["png", "jpg", "jpeg", "webp"], key=f"{key}_lb_{dep}")
                logos = (l1.getvalue() if l1 else None, l2.getvalue() if l2 else None)
                nombres = (n1, n2)
        banner_png = None
        if modo == "Subir mi PNG":
            sb = st.file_uploader("Banner PNG (736 × 187 o 1472 × 374)", ["png"], key=f"{key}_banner")
            banner_png = sb.getvalue() if sb else None
        elif modo == "Generarlo aquí":
            try:
                if dep == "nba":
                    ta, tb = nombres
                    if ta == tb:
                        st.warning("Elige dos equipos distintos.")
                else:
                    ta = dict(nombre=nombres[0].strip() or "A", color="#%02x%02x%02x" % ca, logo=logos[0])
                    tb = dict(nombre=nombres[1].strip() or "B", color="#%02x%02x%02x" % cb, logo=logos[1])
                # banner original de 736 × 187, dibujado al ancho exacto con el que entra en el fondo (sin estirarlo)
                banner_png = bv.banner(ta, tb, etq, sub, formato="banner", escudo=escudo, ancho=TAMANOS[tam][0] * 2)
            except ValueError as e:
                st.error(str(e))

        st.markdown("**Textos y marca**")
        c1, c2 = st.columns(2)
        titulo = c1.text_input("Título (competición)", "", max_chars=24, placeholder=tit0, key=f"{key}_tit_{dep}")
        fecha = c2.text_input("Fecha y hora", "", max_chars=26, placeholder="MIÉ 26 NOV · 9:30 PM", key=f"{key}_fec")
        handle = c1.text_input("Tu @", "", max_chars=26, placeholder="@tu_usuario", key=f"{key}_hdl")
        lg = c2.file_uploader("Tu logo (PNG con fondo transparente)", ["png"], key=f"{key}_logo")

        st.markdown("**Salida**")
        c1, c2 = st.columns(2)
        hd = c1.checkbox("Entregar al doble (más nitidez)", False, key=f"{key}_hd",
                         help="736 × 1298 pasa a 1472 × 2596. Déjalo apagado si necesitas la medida exacta.")
        guias = c2.checkbox("Mostrar zona que tapa TikTok", False, key=f"{key}_gui",
                            help="Solo en la vista previa: lo que queda en rojo lo cubre la interfaz de la app.")
        mini = c2.checkbox("Ver como miniatura", False, key=f"{key}_mini",
                           help="Muestra cómo se ve en pequeño: en el feed (9:16) y en la cuadrícula del perfil (3:4, recortada arriba y abajo).")

        def _otra():
            ss[f"{key}_seed"] += 1
        st.button("🎲 Otra variante (grada y luces)", on_click=_otra, key=f"{key}_dado")

    with der:
        with st.spinner("Generando el fondo…"):
            png = fondo(dep, ca, cb, banner=banner_png, titulo=titulo, fecha=fecha, handle=handle,
                        logo=lg.getvalue() if lg else None, tam=tam, hd=hd, semilla=ss[f"{key}_seed"])
        st.image(con_guias(png) if guias else png, use_container_width=True)
        if mini:
            m1, m2 = miniatura(png)
            st.markdown("**Así se ve en pequeño**")
            cm1, cm2 = st.columns(2)
            cm1.image(m1, width=150, caption="Feed (9:16)")
            cm2.image(m2, width=150, caption="Perfil (3:4)")
        w, h = TAMANOS[tam]
        suf = f"{w * 2}x{h * 2}" if hd else f"{w}x{h}"
        st.download_button(f"⬇️ Descargar PNG ({suf})", png, file_name=f"fondo_{dep}_{tam}.png", mime="image/png",
                           type="primary", key=f"{key}_dl", use_container_width=True)


if __name__ == "__main__":
    dep = sys.argv[1] if len(sys.argv) >= 2 else "nba"
    nombre = f"fondo_{dep}.png"
    ban = bv.banner("CHA", "CHI", "HOY", "NBA", formato="banner", hd=True) if dep == "nba" else None
    Path(nombre).write_bytes(fondo(dep, *(DEPORTES[dep][2:]), banner=ban, titulo=DEPORTES[dep][1],
                                   fecha="MIÉ 26 NOV · 9:30 PM"))
    print("guardado", nombre)
