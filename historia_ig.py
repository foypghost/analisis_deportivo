"""Imagen para historias de Instagram (1080 × 1920) con la estadística de un jugador.

Lo usa ficha_linea.py: junto a «Línea» y «Cuota» aparece el botón «📸 Historia». Al pulsarlo se abre una ventana con la
vista previa, el botón de descarga (PNG) y la opción de generar TODAS las estadísticas en un ZIP.

El diseño sigue el de la tarjeta de la app: barras en degradado (verde = cumple, rojo = no) con el valor y la diferencia
frente a la línea, escudo del rival en una chapa blanca bajo cada barra con su sede (L / V) y BTB, y casillas de resumen.

Fuentes: busca primero en una carpeta «fuentes/» junto a este archivo (Inter-Bold.ttf, Inter-Regular.ttf, o cualquier
*Bold*.ttf / *Regular*.ttf) y después en las del sistema (Inter, Poppins, DejaVu, Liberation, Arial). Si no hay ninguna,
usa la fuente interna de Pillow.
"""
import glob
import io
import os
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from functools import lru_cache

import streamlit as st
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H, S = 1080, 1920, 2          # lienzo de la historia y factor de suavizado (se dibuja al doble y se reduce)

_DIR = os.path.dirname(os.path.abspath(__file__))
_RUTAS = {
    True: ["Inter-Bold.ttf", "Montserrat-Bold.ttf", "Poppins-Bold.ttf", "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
           "/usr/share/fonts/truetype/google-fonts/Poppins-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
           "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
           "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"],
    False: ["Inter-Regular.ttf", "Montserrat-Regular.ttf", "Poppins-Regular.ttf", "/usr/share/fonts/opentype/inter/Inter-Medium.otf",
            "/usr/share/fonts/truetype/google-fonts/Poppins-Medium.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf",
            "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"],
}

NOMBRES_LARGOS = {"PTS": "Puntos", "REB": "Rebotes", "AST": "Asistencias", "3PM": "Triples", "STL": "Robos", "BLK": "Tapones",
                  "REB+AST": "Rebotes + asist.", "PTS+REB": "Puntos + rebotes", "PTS+AST": "Puntos + asist.", "P+R+A": "Pts + reb + ast"}

# Paleta de la app (la misma de la tarjeta de ficha_linea.py)
VERDE, ROJO = (74, 222, 128), (248, 113, 113)
VERDE_A, ROJO_A = (167, 243, 196), (252, 165, 165)          # parte alta de las barras (degradado hacia VERDE / ROJO)
VIOLETA, INDIGO, CIELO = (139, 92, 246), (99, 102, 241), (56, 189, 248)
CLARO, APAGADO, LILA = (241, 245, 249), (170, 182, 210), (165, 180, 252)
TINTA_VERDE, TINTA_ROJA = (5, 46, 22), (69, 10, 10)          # texto sobre las barras verdes / rojas

# Marcas L / V / BTB (tonos apagados, como en la tarjeta): (texto, relleno RGBA, borde RGBA)
MARCA_L = ((168, 213, 207), (125, 190, 180, 36), (125, 190, 180, 77))
MARCA_V = ((189, 185, 222), None, (180, 175, 225, 82))
MARCA_B = ((217, 200, 152), (214, 192, 140, 30), (214, 192, 140, 77))


UNIDADES = {"PTS": "pts", "REB": "reb", "AST": "ast", "3PM": "triples", "STL": "robos", "BLK": "tapones",
            "REB+AST": "r+a", "PTS+REB": "p+r", "PTS+AST": "p+a", "P+R+A": "pra"}


@dataclass
class Historia:
    """Todo lo que lleva la imagen (ya calculado por la tarjeta, así la imagen coincide con lo que ves en pantalla)."""
    nombre: str
    stat: str                      # clave: «PTS», «REB+AST»…
    lado: str                      # «Más de» / «Menos de»
    linea: float
    valores: list                  # del partido más antiguo al más reciente
    estados: list                  # «ok» / «push» / «no» por partido
    pct: int
    k: int                         # partidos que cumplieron la línea
    n_validos: int
    rivales: list = field(default_factory=list)   # «vs MIA» / «@ MIA», alineados con valores (o vacío)
    foto_url: str = ""
    logo_url: str = ""
    sigla: str = ""
    proximo: str = ""              # «@ NY» / «vs NY»: sede e iniciales del próximo rival, si se conoce
    proximo_logo_url: str = ""     # escudo del próximo rival
    sim: float | None = None       # % de la simulación, si hay
    resumen: tuple | None = None   # (promedio, mediana, mínimo, máximo, desviación)
    etiqueta: str = ""             # texto de la ventana: «últimos 10 partidos»
    escudos: list = field(default_factory=list)      # URL del escudo de cada rival, alineada con valores (o vacío)
    descansos: list = field(default_factory=list)    # días de descanso por partido (0 = back-to-back), alineada con valores
    pond: int | None = None        # % ponderado (más peso a lo reciente)
    rango: tuple | None = None     # rango probable del % (Wilson 95 %): (bajo, alto)


# ---------------------------------------------------------------------------------------------- recursos
@lru_cache(maxsize=None)
def _ruta_fuente(negrita):
    carpeta = os.path.join(_DIR, "fuentes")
    candidatas = [os.path.join(carpeta, r) if not os.path.isabs(r) and ":" not in r else r for r in _RUTAS[negrita]]
    patron = "*Bold*.[ot]tf" if negrita else "*Regular*.[ot]tf"
    candidatas = [p for p in candidatas if p.startswith(carpeta)] + sorted(glob.glob(os.path.join(carpeta, patron))) \
        + [p for p in candidatas if not p.startswith(carpeta)]
    return next((p for p in candidatas if os.path.isfile(p)), None)


@lru_cache(maxsize=64)
def _fuente(negrita, px):
    ruta = _ruta_fuente(negrita)
    try:
        if ruta:
            return ImageFont.truetype(ruta, px)
    except OSError:
        pass
    try:
        return ImageFont.load_default(px)        # Pillow ≥ 10.1
    except TypeError:
        return ImageFont.load_default()


@st.cache_data(ttl=86400, show_spinner=False)
def _bajar(url):
    """Bytes de una imagen https (foto o escudo). None si falla o no es https."""
    if not str(url or "").lower().startswith("https://"):
        return None
    try:
        import common
        _, datos = common.get_bytes(url, timeout=15)
        Image.open(io.BytesIO(datos)).verify()
        return datos or None
    except Exception:  # noqa: BLE001 - la imagen es un extra: sin ella la historia sale igual
        return None


@lru_cache(maxsize=1)
def _logo_marca():
    """Logo de la app (PNG transparente) recortado a su contenido, para centrarlo de verdad. None si no está el archivo.

    Busca «scoreline_logo_transparente.png» junto a este archivo (o en «assets/» / «fuentes/»)."""
    nombres = ("scoreline_logo_transparente.png", "scoreline_logo.png", "logo.png")
    for carpeta in (_DIR, os.path.join(_DIR, "assets"), os.path.join(_DIR, "fuentes")):
        for nombre in nombres:
            ruta = os.path.join(carpeta, nombre)
            if os.path.isfile(ruta):
                try:
                    im = Image.open(ruta).convert("RGBA")
                    return im.crop(im.getchannel("A").getbbox() or (0, 0, *im.size))
                except OSError:
                    pass
    return None


def _abrir(url):
    datos = _bajar(url)
    return Image.open(io.BytesIO(datos)).convert("RGBA") if datos else None


# ---------------------------------------------------------------------------------------------- lienzo
class _Lienzo:
    """Dibuja en coordenadas de 1080 × 1920 pero sobre un lienzo al doble de tamaño (bordes suaves)."""

    def __init__(self):
        self.img = Image.new("RGB", (W * S, H * S))
        self.d = ImageDraw.Draw(self.img, "RGBA")

    def r(self, v):
        return int(round(v * S))

    @staticmethod
    def _degradado_vertical(ancho, alto, paradas):
        col = Image.new("RGB", (1, alto))
        for y in range(alto):
            t = y / max(alto - 1, 1)
            for (t0, c0), (t1, c1) in zip(paradas, paradas[1:]):
                if t0 <= t <= t1:
                    u = (t - t0) / (t1 - t0)
                    col.putpixel((0, y), tuple(int(a + (b - a) * u) for a, b in zip(c0, c1)))
                    break
        return col.resize((ancho, alto))

    def fondo(self, caja=(36, 70, W - 36, H - 70), radio=56):
        """Fondo oscuro y, encima, la tarjeta de la app: degradado índigo, luces de color, filete superior y borde de cristal."""
        self.img.paste(self._degradado_vertical(W * S, H * S, [(0.0, (7, 9, 22)), (1.0, (12, 10, 32))]))
        x0, y0, x1, y1 = [self.r(v) for v in caja]
        cw, ch = x1 - x0, y1 - y0
        tarjeta = self._degradado_vertical(cw, ch, [(0.0, (15, 23, 42)), (0.55, (30, 27, 75)), (1.0, (43, 29, 102))])
        # luces: índigo arriba a la izquierda, violeta abajo a la derecha y un toque de cielo arriba a la derecha
        luz = Image.new("RGBA", (cw // (S * 4), ch // (S * 4)), (0, 0, 0, 0))
        ld = ImageDraw.Draw(luz)
        lw, lh = luz.size
        ld.ellipse([-lw * .45, -lh * .20, lw * .75, lh * .26], fill=(*INDIGO, 118))
        ld.ellipse([lw * .30, lh * .74, lw * 1.40, lh * 1.22], fill=(*VIOLETA, 96))
        ld.ellipse([lw * .55, -lh * .12, lw * 1.25, lh * .20], fill=(*CIELO, 36))
        luz = luz.filter(ImageFilter.GaussianBlur(lw * .07)).resize((cw, ch), Image.BICUBIC)
        tarjeta.paste(luz, (0, 0), luz)
        # filete de color en el borde superior (el mismo de la tarjeta de la app)
        alto_filete = self.r(7)
        filete = Image.new("RGB", (cw, alto_filete))
        fd = ImageDraw.Draw(filete)
        for x in range(cw):
            t = x / max(cw - 1, 1)
            a, b, u = (INDIGO, VIOLETA, t / .55) if t < .55 else (VIOLETA, CIELO, (t - .55) / .45)
            fd.line([(x, 0), (x, alto_filete)], fill=tuple(int(p + (q - p) * u) for p, q in zip(a, b)))
        tarjeta.paste(filete, (0, 0))
        mascara = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(mascara).rounded_rectangle([0, 0, cw - 1, ch - 1], radius=self.r(radio), fill=255)
        self.img.paste(tarjeta, (x0, y0), mascara)
        self.d.rounded_rectangle([x0, y0, x1 - 1, y1 - 1], radius=self.r(radio), outline=(*LILA, 64), width=self.r(2))

    def grad_rect(self, caja, c0, c1, radio=0, vertical=True):
        """Rectángulo redondeado con degradado de c0 a c1 (de arriba abajo, o de izquierda a derecha)."""
        x0, y0, x1, y1 = [self.r(v) for v in caja]
        w, h = x1 - x0, y1 - y0
        if w <= 0 or h <= 0:
            return
        g = Image.linear_gradient("L")
        g = (g if vertical else g.rotate(90, expand=True).transpose(Image.FLIP_LEFT_RIGHT)).resize((w, h))
        pieza = Image.composite(Image.new("RGB", (w, h), c1), Image.new("RGB", (w, h), c0), g)
        mascara = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mascara).rounded_rectangle([0, 0, w - 1, h - 1], radius=min(self.r(radio), w // 2, h // 2), fill=255)
        self.img.paste(pieza, (x0, y0), mascara)

    def chapa(self, cx, cy, d, logo):
        """Escudo sobre una chapa blanca redonda (como en la app). Sin escudo no dibuja nada."""
        if logo is None:
            return
        self.d.ellipse([self.r(cx - d / 2 + 1.5), self.r(cy - d / 2 + 3), self.r(cx + d / 2 + 1.5), self.r(cy + d / 2 + 3)], fill=(2, 6, 23, 70))
        self.d.ellipse([self.r(cx - d / 2), self.r(cy - d / 2), self.r(cx + d / 2), self.r(cy + d / 2)], fill=(255, 255, 255, 240))
        lado = d * .74
        ic = logo.resize((max(self.r(lado), 1), max(self.r(lado), 1)), Image.LANCZOS)
        self.img.paste(ic, (self.r(cx - lado / 2), self.r(cy - lado / 2)), ic)

    def rect(self, caja, fill=None, radio=0, borde=None, ancho=1):
        self.d.rounded_rectangle([self.r(v) for v in caja], radius=self.r(radio), fill=fill, outline=borde, width=self.r(ancho))

    def fuente(self, px, negrita=True):
        return _fuente(negrita, self.r(px))

    def ancho(self, t, px, negrita=True):
        return self.d.textlength(t, font=self.fuente(px, negrita)) / S

    def texto(self, x, y, t, px, fill=CLARO, negrita=True, ancla="la"):
        self.d.text((self.r(x), self.r(y)), t, font=self.fuente(px, negrita), fill=fill, anchor=ancla)

    def ajustado(self, t, max_w, px, minimo=40, negrita=True):
        """Reduce el tamaño hasta que el texto quepa en max_w."""
        while px > minimo and self.ancho(t, px, negrita) > max_w:
            px -= 2
        return px

    def pastilla(self, x, y, t, px, fill, color=CLARO, pad=22, alto=None, logo=None, borde=None, prefijo=None, dibujar=True):
        """Píldora con texto, un prefijo pequeño opcional («PRÓXIMO») y un escudo en chapa blanca. Devuelve su ancho."""
        alto = alto or px * 1.9
        d = alto - 14
        px_p = px * .76
        izq = pad - (8 if logo is not None else 0)
        w_p = self.ancho(prefijo, px_p) + 12 if prefijo else 0
        w_l = d + 10 if logo is not None else 0
        w = izq + w_p + w_l + self.ancho(t, px) + pad
        if not dibujar:
            return w
        self.rect((x, y, x + w, y + alto), fill=fill, radio=alto / 2, borde=borde, ancho=2)
        cx = x + izq
        if prefijo:
            self.texto(cx, y + alto / 2, prefijo, px_p, APAGADO, ancla="lm")
            cx += w_p
        if logo is not None:
            self.chapa(cx + d / 2, y + alto / 2, d, logo)
            cx += w_l
        self.texto(cx, y + alto / 2, t, px, color, ancla="lm")
        return w

    def marca(self, cx, y, texto, estilo, px=15, alto=22):
        """Etiqueta pequeña centrada en cx: L (local), V (visita) o BTB. Devuelve su ancho."""
        color, fondo, borde = estilo
        w = self.ancho(texto, px) + 14
        self.rect((cx - w / 2, y, cx + w / 2, y + alto), fill=fondo, radio=6, borde=borde, ancho=1.5)
        self.texto(cx, y + alto / 2 + 1, texto, px, color, ancla="mm")
        return w

    def pegar(self, im, x, y):
        self.img.paste(im, (self.r(x), self.r(y)), im)


def _slug(t):
    s = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "jugador"


def nombre_archivo(h):
    linea = f"{h.linea:g}".replace(".", "_")
    return f"{_slug(h.nombre)}_{_slug(h.stat)}_{'mas' if h.lado == 'Más de' else 'menos'}_{linea}.png"


def _dif(v):
    """Diferencia con la línea, como en la tarjeta: «+4.5» / «−2.5»."""
    return "0" if v == 0 else f"{v:+g}".replace("-", "−")


_RIVAL = re.compile(r"^(vs|@)\s*([A-Za-z]{2,5})$")


# ---------------------------------------------------------------------------------------------- imagen
def generar(h: Historia) -> bytes:
    """PNG de 1080 × 1920 con la estadística elegida."""
    L = _Lienzo()
    mas = h.lado == "Más de"
    cumple = h.pct >= 50
    col_pct, col_pct_a = (VERDE, VERDE_A) if cumple else (ROJO, ROJO_A)
    L.fondo()

    foto = _abrir(h.foto_url) if h.foto_url else None
    logo = _abrir(h.logo_url) if h.logo_url else None
    logo_prox = _abrir(h.proximo_logo_url) if h.proximo_logo_url else None

    # --- foto del jugador, con el borde inferior fundido con el fondo (sin escudo ni marca detrás)
    # --- logo de la app, centrado arriba
    marca = _logo_marca()
    y_logo, alto_logo = 104, 0
    if marca is not None:
        ancho_logo = 330
        alto_logo = round(ancho_logo * marca.height / marca.width)
        m = marca.resize((L.r(ancho_logo), L.r(alto_logo)), Image.LANCZOS)
        L.pegar(m, (W - ancho_logo) / 2, y_logo)
    FY, FW = (y_logo + alto_logo + 4, 570) if marca is not None else (110, 660)
    if foto is not None:
        fh = int(FW * foto.height / foto.width)
        g = foto.resize((L.r(FW), L.r(fh)), Image.LANCZOS)
        fade = Image.new("L", g.size, 255)
        fd = ImageDraw.Draw(fade)
        ini = int(g.height * 0.70)
        for yy in range(ini, g.height):
            fd.line([(0, yy), (g.width, yy)], fill=int(255 * (1 - (yy - ini) / (g.height - ini))))
        g.putalpha(ImageChops.multiply(g.getchannel("A"), fade))
        L.pegar(g, (W - FW) / 2, FY)
        y_nombre = FY + fh - 40
    else:  # silueta
        cx, cy = W / 2, FY + 210
        L.d.ellipse([L.r(cx - 110), L.r(cy - 210), L.r(cx + 110), L.r(cy + 10)], fill=(255, 255, 255, 38))
        L.d.pieslice([L.r(cx - 240), L.r(cy + 40), L.r(cx + 240), L.r(cy + 400)], 180, 360, fill=(255, 255, 255, 38))
        y_nombre = FY + 430

    # --- nombre
    nombre = h.nombre.upper()
    px = L.ajustado(nombre, 960, 100)
    L.texto(W / 2, y_nombre + 46, nombre, px, ancla="mm")

    # --- chips: equipo (con escudo) · estadística · próximo rival (con escudo e iniciales)
    y_chips = y_nombre + 96
    fichas = []     # (texto, fondo, color, escudo, prefijo)
    if h.sigla:
        fichas.append((h.sigla, (255, 255, 255, 30), CLARO, logo, None))
    fichas.append((NOMBRES_LARGOS.get(h.stat, h.stat).upper(), (*VIOLETA, 255), (255, 255, 255), None, None))
    if h.proximo:
        fichas.append((h.proximo.upper(), (255, 255, 255, 30), CLARO, logo_prox, "PRÓXIMO"))
    px_chip = 26
    anchos = [L.pastilla(0, 0, t, px_chip, None, logo=lg, prefijo=pf, dibujar=False) for t, _, _, lg, pf in fichas]
    x = (W - (sum(anchos) + 14 * (len(fichas) - 1))) / 2
    for (t, fondo, color, lg, pf), wch in zip(fichas, anchos):
        L.pastilla(x, y_chips, t, px_chip, fondo, color, logo=lg, prefijo=pf)
        x += wch + 14

    # --- panel principal: lado + línea | historial y simulación
    py0 = y_chips + 94
    py1 = py0 + 300
    L.rect((60, py0, W - 60, py1), fill=(255, 255, 255, 18), radio=36, borde=(165, 180, 252, 70), ancho=2)
    ok_lado = VERDE if mas else (251, 146, 60)
    L.pastilla(100, py0 + 20, h.lado.upper(), 30, (*ok_lado, 255), (6, 20, 12), pad=26)
    L.texto(100, py0 + 158, f"{h.linea:g}", L.ajustado(f"{h.linea:g}", 400, 140, 90), CLARO, ancla="lm")
    L.texto(100, py1 - 44, NOMBRES_LARGOS.get(h.stat, h.stat).upper(), 28, APAGADO, ancla="ls")
    base_pct = py0 + 150
    if h.sim is not None:
        txt_s = f"{round(h.sim)}%"
        px_s = 96
        ws = max(L.ancho(txt_s, px_s), L.ancho("SIMULACIÓN", 22))
        xs = W - 100 - ws                        # borde izquierdo del bloque de simulación
        L.rect((xs - 30, py0 + 38, xs - 28, base_pct), fill=(255, 255, 255, 36))
        L.texto(W - 100, py0 + 44, "SIMULACIÓN", 22, (*LILA,), ancla="rm")
        L.texto(W - 100, base_pct, txt_s, px_s, LILA, ancla="rs")
        x_hist = xs - 62
        px_h = 130                                  # el % del historial se achica si no cabe junto al número de la línea
        while px_h > 80 and x_hist - L.ancho(f"{h.pct}%", px_h) < 100 + L.ancho(f"{h.linea:g}", L.ajustado(f"{h.linea:g}", 400, 160, 90)) + 36:
            px_h -= 4
        L.texto(x_hist, py0 + 44, "HISTORIAL", 22, APAGADO, ancla="rm")
        L.texto(x_hist, base_pct, f"{h.pct}%", px_h, col_pct, ancla="rs")
    else:
        L.texto(W - 100, py0 + 44, "FRECUENCIA", 22, APAGADO, ancla="rm")
        L.texto(W - 100, base_pct, f"{h.pct}%", 118, col_pct, ancla="rs")
    sub = f"{h.k} de {h.n_validos} · {h.etiqueta}" if h.etiqueta else f"{h.k} de {h.n_validos} partidos"
    L.texto(W - 100, py0 + 190, sub, 25, CLARO, negrita=False, ancla="rm")
    extra = []
    if h.rango:
        extra.append(f"Rango probable {h.rango[0]}–{h.rango[1]}%")
    if h.pond is not None:
        extra.append(f"Reciente {h.pond}%")
    if extra:
        L.texto(W - 100, py0 + 226, "  ·  ".join(extra), 22, APAGADO, negrita=False, ancla="rm")
    # medidor
    L.rect((100, py1 - 24, W - 100, py1 - 16), fill=(255, 255, 255, 30), radio=4)
    L.grad_rect((100, py1 - 24, 100 + (W - 200) * max(min(h.pct, 100), 0) / 100, py1 - 16), col_pct_a, col_pct, radio=4, vertical=False)

    # --- gráfico de barras (como en la tarjeta de la app)
    cy0 = py1 + 30
    n = len(h.valores)
    x0, x1 = 100, W - 100 - 56          # a la derecha queda sitio para el chip de la línea
    hueco = (x1 - x0) / max(n, 1)
    bw = min(hueco * 0.70, 72)
    alto_plot = 235
    hay_riv = bool(h.rivales) and len(h.rivales) == n
    sedes = []
    if hay_riv:
        for r_ in h.rivales:
            m_ = _RIVAL.match(str(r_).strip())
            sedes.append(m_.group(1) if m_ else None)
    hay_sede = any(sedes)
    hay_btb = bool(h.descansos) and any(d == 0 for d in h.descansos[:n])
    d_esc = min(46, hueco * .80)
    px_riv = 19 if n <= 10 else (17 if n <= 15 else 15)
    siglas = []
    for r_ in (h.rivales if hay_riv else []):
        m_r = _RIVAL.match(str(r_).strip())
        siglas.append((m_r.group(2) if m_r else str(r_).replace("vs", "").replace("@", "")).strip().upper())
    px_riv_u = px_riv
    while px_riv_u > 13 and siglas and max(L.ancho(t_, px_riv_u) for t_ in siglas) > hueco - 8:
        px_riv_u -= 1
    apilar = hueco < 92                  # sin sitio para L y BTB lado a lado: BTB va debajo
    alto_marcas = (24 if (hay_sede or hay_btb) else 0) + (44 if (hay_btb and hay_sede and apilar) else 0)
    alto_riv = (14 + d_esc + 8 + px_riv_u + 8 + alto_marcas) if hay_riv else 24
    mostrar_eje = n >= 2 and hay_riv
    alto_eje = 46 if mostrar_eje else 0
    base = cy0 + 60 + 22 + alto_plot
    cy1 = base + alto_riv + alto_eje + 22
    L.rect((60, cy0, W - 60, cy1), fill=(255, 255, 255, 14), radio=36, borde=(165, 180, 252, 45), ancho=2)

    L.texto(100, cy0 + 42, f"SUS ÚLTIMOS {n} PARTIDOS", 22, APAGADO, ancla="lm")
    veredicto = f"{'SUPERÓ' if mas else 'QUEDÓ BAJO'} LA LÍNEA EN {h.k} DE {h.n_validos}"
    wv = L.ancho(veredicto, 22)
    L.texto(W - 100, cy0 + 42, veredicto, 22, col_pct, ancla="rm")
    if cumple:   # punto vivo, como en la app
        L.d.ellipse([L.r(W - 100 - wv - 30), L.r(cy0 + 35), L.r(W - 100 - wv - 16), L.r(cy0 + 49)], fill=(*col_pct, 255))

    tope = max(max(h.valores or [0]), h.linea, 1) * 1.08
    # línea punteada (detrás de las barras) y su chip lila
    yl = base - h.linea / tope * alto_plot
    xx = 84
    while xx < W - 84 - 58:
        L.d.line([L.r(xx), L.r(yl), L.r(min(xx + 14, W - 142)), L.r(yl)], fill=(*LILA, 190), width=L.r(3))
        xx += 24
    L.pastilla(W - 84 - 58, yl - 21, f"{h.linea:g}", 23, (*LILA, 245), (30, 27, 75), pad=12, alto=42)

    px_val = 30 if n <= 10 else (24 if n <= 15 else 19)
    px_dif = 19 if n <= 10 else (15 if n <= 15 else 12)
    for i, (v, e) in enumerate(zip(h.valores, h.estados)):
        cx = x0 + hueco * (i + .5)
        alt = max(v / tope * alto_plot, 5)
        top = base - alt
        radio = min(bw / 4, 14)
        if e == "ok":
            L.grad_rect((cx - bw / 2, top, cx + bw / 2, base), VERDE_A, VERDE, radio)
            tinta, tinta_d = TINTA_VERDE, (*TINTA_VERDE, 185)
        elif e == "push":
            L.rect((cx - bw / 2, top, cx + bw / 2, base), fill=(255, 255, 255, 40), radio=radio, borde=(255, 255, 255, 170), ancho=2)
            tinta, tinta_d = CLARO, (255, 255, 255, 180)
        else:
            L.grad_rect((cx - bw / 2, top, cx + bw / 2, base), ROJO_A, ROJO, radio)
            tinta, tinta_d = TINTA_ROJA, (*TINTA_ROJA, 200)
        pv = px_val                          # el texto se achica si no cabe en el ancho de la barra
        while pv > 14 and L.ancho(f"{v:g}", pv) > bw - 4:
            pv -= 1
        pd_ = px_dif
        while pd_ > 11 and L.ancho(_dif(v - h.linea), pd_) > bw - 2:
            pd_ -= 1
        dif_cabe = L.ancho(_dif(v - h.linea), pd_) <= bw - 2
        if dif_cabe and alt >= pv + pd_ + 26:      # cabe el valor y, debajo, la diferencia con la línea
            L.texto(cx, top + 10, f"{v:g}", pv, tinta, ancla="mt")
            L.texto(cx, top + 10 + pv + 3, _dif(v - h.linea), pd_, tinta_d, ancla="mt")
        elif alt >= pv + 16:                 # solo el valor, dentro
            L.texto(cx, top + 9, f"{v:g}", pv, tinta, ancla="mt")
        else:                                # barra baja: el valor va encima
            L.d.text((L.r(cx), L.r(top - 8)), f"{v:g}", font=L.fuente(pv), fill=CLARO, anchor="ms",
                     stroke_width=L.r(4), stroke_fill=(30, 27, 75, 255))

        if hay_riv:
            yr = base + 14
            url = h.escudos[i] if i < len(h.escudos) else ""
            esc = _abrir(url) if url else None
            if esc is not None:
                L.chapa(cx, yr + d_esc / 2, d_esc, esc)
                yt = yr + d_esc + 8
            else:
                yt = yr + 2
            m_r = _RIVAL.match(str(h.rivales[i]).strip())
            txt = (m_r.group(2) if m_r else str(h.rivales[i]).replace("vs", "").replace("@", "")).strip().upper()
            px_t = px_riv_u                  # misma letra para todos: solo las iniciales (la sede la dicen las marcas L / V)
            L.texto(cx, yt, txt, px_t, APAGADO, ancla="ma")
            ym = yt + px_riv_u + 10
            btb = i < len(h.descansos) and h.descansos[i] == 0
            sede = sedes[i]
            if sede and btb and not apilar:
                wl = L.ancho("L", 15) + 14
                wb = L.ancho("BTB", 15) + 14
                x_ini = cx - (wl + wb + 4) / 2
                L.marca(x_ini + wl / 2, ym, "L" if sede == "vs" else "V", MARCA_L if sede == "vs" else MARCA_V)
                L.marca(x_ini + wl + 4 + wb / 2, ym, "BTB", MARCA_B)
            else:
                if sede:
                    L.marca(cx, ym, "L" if sede == "vs" else "V", MARCA_L if sede == "vs" else MARCA_V)
                    ym += 26
                if btb:
                    L.marca(cx, ym, "BTB", MARCA_B)

    # --- eje del tiempo con la leyenda de las marcas
    if mostrar_eje:
        ye = cy1 - 22 - alto_eje / 2 + 6
        izq, der = "MÁS ANTIGUO", "MÁS RECIENTE"
        L.texto(100, ye, izq, 16, APAGADO, negrita=False, ancla="lm")
        L.texto(W - 100, ye, der, 16, APAGADO, negrita=False, ancla="rm")
        items = []
        if hay_sede:
            items += [("L", MARCA_L, "Local"), ("V", MARCA_V, "Visita")]
        if hay_btb:
            items.append(("BTB", MARCA_B, "Back-to-back"))
        anch = [L.ancho(m, 15) + 14 + 8 + L.ancho(t, 16, False) for m, _, t in items]
        total = sum(anch) + 22 * max(len(items) - 1, 0)
        xi = W / 2 - total / 2
        xl, xr = 100 + L.ancho(izq, 16, False) + 16, W - 100 - L.ancho(der, 16, False) - 16
        if items:
            L.d.line([L.r(xl), L.r(ye), L.r(xi - 16), L.r(ye)], fill=(255, 255, 255, 40), width=L.r(2))
            L.d.line([L.r(xi + total + 16), L.r(ye), L.r(xr), L.r(ye)], fill=(255, 255, 255, 40), width=L.r(2))
            for (m, est, t), a in zip(items, anch):
                wm = L.marca(xi + (L.ancho(m, 15) + 14) / 2, ye - 11, m, est)
                L.texto(xi + wm + 8, ye, t, 16, APAGADO, negrita=False, ancla="lm")
                xi += a + 22
        else:
            L.d.line([L.r(xl), L.r(ye), L.r(xr), L.r(ye)], fill=(255, 255, 255, 40), width=L.r(2))

    # --- resumen: casillas como las de la tarjeta (el promedio va en verde o rojo según favorezca al lado elegido)
    pie_y = cy1 + 24
    if h.resumen:
        mu, med, mn, mx, sd = h.resumen
        ty0 = cy1 + 22
        favor = (mu > h.linea) if mas else (mu < h.linea)
        celdas = [("PROMEDIO", f"{mu:.1f}", None if mu == h.linea else favor), ("MEDIANA", f"{med:g}", None),
                  ("MÍNIMO", f"{mn:g}", None), ("MÁXIMO", f"{mx:g}", None)]
        gap = 12
        tw = (W - 120 - gap * (len(celdas) - 1)) / len(celdas)
        for i, (et, val, fav) in enumerate(celdas):
            xa = 60 + i * (tw + gap)
            L.rect((xa, ty0, xa + tw, ty0 + 100), fill=(255, 255, 255, 16), radio=24)
            L.texto(xa + tw / 2, ty0 + 28, et, 17, APAGADO, ancla="mm")
            col_v = VERDE if fav else ROJO if fav is False else CLARO
            unidad = UNIDADES.get(h.stat, "") if not val.startswith("±") else ""
            wv_, wu_ = L.ancho(val, 42), (L.ancho(unidad, 20, False) + 8 if unidad else 0)
            xv = xa + tw / 2 - (wv_ + wu_) / 2            # número y unidad centrados como un solo bloque
            L.texto(xv, ty0 + 66, val, 42, col_v, ancla="lm")
            if unidad:
                L.texto(xv + wv_ + 8, ty0 + 74, unidad, 20, APAGADO, negrita=False, ancla="lm")
        pie_y = ty0 + 100 + 30
    L.texto(W / 2, pie_y, "Frecuencia histórica, no una predicción del partido", 20, (120, 134, 165), negrita=False, ancla="mm")

    salida = L.img.resize((W, H), Image.LANCZOS)
    buf = io.BytesIO()
    salida.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def zip_de(historias):
    """ZIP con una imagen por estadística."""
    buf = io.BytesIO()
    usados = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for h in historias:
            nombre = nombre_archivo(h)
            while nombre in usados:
                nombre = "2_" + nombre
            usados.add(nombre)
            z.writestr(nombre, generar(h))
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------- botón y ventana
_dialogo = getattr(st, "dialog", None) or getattr(st, "experimental_dialog", None)


def _contenido(key, png, archivo, historia, todas):
    c_img, c_acc = st.columns([1, 1.15], gap="large")
    with c_img:
        st.image(png, width=300)
    with c_acc:
        st.markdown(f"**{historia.nombre}** · {NOMBRES_LARGOS.get(historia.stat, historia.stat)}  \n"
                    f"{historia.lado} {historia.linea:g} · {historia.pct}%")
        st.caption("Formato 1080 × 1920 (9:16), listo para subir a historias. El contenido importante queda dentro de la "
                   "zona segura de Instagram.")
        st.download_button("⬇️ Descargar imagen (PNG)", png, file_name=archivo, mime="image/png", key=f"{key}_ig_dl",
                           type="primary", use_container_width=True)
        if todas is not None:
            st.divider()
            st.caption("Una imagen por estadística (con la línea y el lado que tienes puestos en cada una).")
            kz = f"{key}_ig_zip"
            if st.button("📦 Generar todas las estadísticas", key=f"{key}_ig_todas", use_container_width=True):
                with st.spinner("Generando imágenes…"):
                    st.session_state[kz] = zip_de(todas())
            if st.session_state.get(kz):
                st.download_button("⬇️ Descargar ZIP", st.session_state[kz], file_name=f"{_slug(historia.nombre)}_historias.zip",
                                   mime="application/zip", key=f"{key}_ig_dlz", use_container_width=True)


def boton(key, historia: Historia, todas=None):
    """Botón «📸 Historia». `todas` = función sin argumentos que devuelve la lista de Historia de todas las estadísticas."""
    if not st.button("📸 Historia", key=f"{key}_ig", use_container_width=True,
                     help="Crea una imagen vertical (1080 × 1920) de esta estadística para subir a historias de Instagram."):
        return
    st.session_state.pop(f"{key}_ig_zip", None)
    try:
        with st.spinner("Creando la imagen…"):
            png = generar(historia)
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo crear la imagen ({type(e).__name__}: {e}).")
        return
    archivo = nombre_archivo(historia)
    if _dialogo:
        _dialogo("📸 Historia de Instagram", width="large")(_contenido)(key, png, archivo, historia, todas)
    else:   # Streamlit antiguo sin diálogos: se muestra debajo
        _contenido(key, png, archivo, historia, todas)
