"""Imagen para historias de Instagram (1080 × 1920) con la estadística de un jugador.

Lo usa ficha_linea.py: junto a «Línea» y «Cuota» aparece el botón «📸 Historia». Al pulsarlo se abre una ventana con la
vista previa, el botón de descarga (PNG) y la opción de generar TODAS las estadísticas en un ZIP.

El diseño sigue el de la tarjeta de la app: barras en degradado (verde = cumple, rojo = no) con el valor y la diferencia
frente a la línea, escudo del rival en una chapa blanca bajo cada barra con su sede (L / V) y BTB, y casillas de resumen.

Fuentes: busca primero en una carpeta «fuentes/» junto a este archivo (Inter-Bold.ttf, Inter-Regular.ttf, o cualquier
*Bold*.ttf / *Regular*.ttf) y después en las del sistema (Inter, Poppins, DejaVu, Liberation, Arial). Si no hay ninguna,
usa la fuente interna de Pillow.
"""
import base64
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
MARCA_O = ((205, 190, 255), (139, 92, 246, 46), (167, 139, 250, 120))     # tiempo extra (equipos)
MARCA_E = ((252, 180, 180), (248, 113, 113, 30), (248, 113, 113, 90))      # faltó una estrella (equipos)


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
    # --- solo para la ficha de EQUIPOS (ficha_equipos.py); en jugadores quedan con su valor por defecto ---
    equipo: bool = False           # True: en vez de la foto se dibuja el escudo grande del equipo
    stat_txt: str = ""             # nombre del mercado tal como se muestra («Puntos del equipo»)
    tag: str = ""                  # texto de la pastilla verde/naranja (por defecto, el lado: «MÁS DE»)
    linea_txt: str = ""            # texto grande de la línea (por defecto, el número; «Gana» o «+3.5» en otros mercados)
    veredicto: str = ""            # frase sobre las barras (por defecto «SUPERÓ LA LÍNEA EN k DE n»)
    piso: float = 0.0              # valor mínimo del eje de las barras (negativo en márgenes y hándicap)
    techo: float | None = None     # valor máximo del eje (por defecto se calcula)
    signo: bool = False            # mostrar +/− en los valores de las barras (márgenes)
    ots: list = field(default_factory=list)          # True si el partido fue a tiempo extra, alineada con valores
    bajas: list = field(default_factory=list)        # True si faltó una estrella, alineada con valores
    sedes: tuple | None = None     # ((k, n, promedio) de local, (k, n, promedio) de visita); None en una sede sin partidos
    sedes_txt: str = ""            # frase del bloque «Local vs visita»
    si_no: bool = False            # mercado sí/no (cada barra vale +1 / −1): barras sin números ni línea punteada
    btb_max: int = 0               # días de descanso o menos que se marcan (0 = solo back-to-back; en fútbol, 3)
    btb_txt: str = "BTB"           # texto de la marca de poco descanso
    btb_ley: str = "Back-to-back"  # y de su leyenda
    sede_l: list = field(default_factory=list)       # sede de cada partido: «vs» (local) / «@» (visita) / None (neutral); si se da, manda sobre `rivales`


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


@st.cache_data(ttl=86400, show_spinner=False, max_entries=80)
def _bajar(url):
    """Bytes de una imagen https o incrustada (foto o escudo). None si falla o es otra cosa."""
    if str(url or "").startswith("data:image/webp;base64,"):
        return base64.b64decode(url.partition(",")[2])
    if not str(url or "").lower().startswith("https://"):
        return None
    try:
        import common
        _, datos = common.get_bytes(url, timeout=15)
        Image.open(io.BytesIO(datos)).verify()
        return datos or None
    except Exception:  # noqa: BLE001 - la imagen es un extra: sin ella la historia sale igual
        return None


# Logo de la app incrustado: se usa si no hay ningún PNG de logo junto a este archivo.
_LOGO_B64 = (
    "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"
)


_LOGO = {}


def _logo_marca():
    """Logo de la app (PNG transparente) recortado a su contenido, para centrarlo de verdad. None si no se encuentra.

    Busca un PNG de logo («scoreline_logo_transparente.png», «logo.png»…, o cualquier *logo*.png / *scoreline*.png) junto a
    este archivo, en la carpeta de trabajo, en la carpeta superior y en «assets», «static», «img», «images» y «fuentes».
    Solo recuerda el resultado si lo encuentra, así que basta con copiar el archivo y volver a pulsar «Historia»."""
    if "im" in _LOGO:
        return _LOGO["im"]
    bases = []
    for b in (_DIR, os.getcwd(), os.path.dirname(_DIR)):
        for sub in ("", "assets", "static", "img", "images", "fuentes"):
            ruta = os.path.join(b, sub) if sub else b
            if ruta not in bases and os.path.isdir(ruta):
                bases.append(ruta)
    exactos = ("scoreline_logo_transparente.png", "scoreline_logo.png", "logo_scoreline.png", "logo.png")
    candidatos = [os.path.join(b, n) for b in bases for n in exactos]
    for b in bases:
        candidatos += sorted(glob.glob(os.path.join(b, "*[Ll]ogo*.png")) + glob.glob(os.path.join(b, "*[Ss]core[Ll]ine*.png")))
    for ruta in candidatos:
        if os.path.isfile(ruta):
            try:
                im = Image.open(ruta).convert("RGBA")
                caja = im.getchannel("A").getbbox()
                if caja is None:
                    continue
                _LOGO["im"] = im.crop(caja)
                return _LOGO["im"]
            except OSError:
                continue
    try:    # sin archivo: el logo incrustado
        im = Image.open(io.BytesIO(base64.b64decode(_LOGO_B64))).convert("RGBA")
        _LOGO["im"] = im.crop(im.getchannel("A").getbbox())
        return _LOGO["im"]
    except Exception:  # noqa: BLE001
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


def _nstat(h):
    return h.stat_txt or NOMBRES_LARGOS.get(h.stat, h.stat)


# Unidad de las fichas de equipo según el nombre del mercado (gana la primera palabra que aparezca, por eso el orden importa)
_UNIDADES_EQUIPO = (("%", "%"), ("puntos de tarjetas", "pts"), ("rend.", "pts"), ("ritmo", "pos."), ("triples", "triples"),
                    ("tiros libres", "TL"), ("tiros de 2", "dobles"), ("rebotes", "reb"), ("asistencias", "ast"), ("robos", "robos"),
                    ("tapones", "tapones"), ("pérdidas", "pérd."), ("faltas", "faltas"), ("tarjeta", "tarj."), ("fueras de juego", "f. juego"),
                    ("córners", "córners"), ("esquina", "córners"), ("tiro", "tiros"), ("gol", "goles"), ("puntos", "pts"))


def _unidad(h):
    """«pts», «goles», «córners»…: lo que miden el promedio, la mediana, el mínimo y el máximo."""
    if not h.equipo:
        return UNIDADES.get(h.stat, "")
    nombre = _nstat(h).lower()
    # sin palabra clave («Hándicap», «Ganador…»): goles en fútbol (marca poco descanso en días) y puntos en la NBA
    return next((u for clave, u in _UNIDADES_EQUIPO if clave in nombre), "goles" if h.btb_max else "pts")


def _fv(v, signo=False):
    """Valor de una barra: «12» o, con signo, «+12» / «−3»."""
    return f"{v:+g}".replace("-", "−") if signo and v != 0 else f"{v:g}"


def _dif(v):
    """Diferencia con la línea, como en la tarjeta: «+4.5» / «−2.5»."""
    return "0" if v == 0 else f"{v:+g}".replace("-", "−")


_RIVAL = re.compile(r"^(vs|@)\s*(\w{2,5})$")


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
    FY = y_logo + alto_logo + 4 if marca is not None else 110

    # ---------- medidas: se calculan antes de dibujar para que todo quepa dentro de la tarjeta sin apretarse
    # chips: si no caben en una fila con letra legible, pasan a dos filas (nunca se achican hasta no leerse)
    fichas = []     # (texto, fondo, color, escudo, prefijo)
    if h.sigla and not h.equipo:
        fichas.append((h.sigla, (255, 255, 255, 30), CLARO, logo, None))
    fichas.append((_nstat(h).upper(), (*VIOLETA, 255), (255, 255, 255), None, None))
    if h.proximo:
        fichas.append((h.proximo.upper(), (255, 255, 255, 30), CLARO, logo_prox, "PRÓXIMO"))

    def _ancho_fila(fila, px_):
        return sum(L.pastilla(0, 0, t, px_, None, logo=lg, prefijo=pf, dibujar=False) for t, _, _, lg, pf in fila) + 16 * (len(fila) - 1)

    px_chip = 26
    while px_chip > 22 and _ancho_fila(fichas, px_chip) > W - 140:
        px_chip -= 2
    filas_chips = [fichas]
    if _ancho_fila(fichas, px_chip) > W - 140 and len(fichas) > 1:
        px_chip = 24
        filas_chips = [fichas[:-1], fichas[-1:]]
    while px_chip > 16 and max(_ancho_fila(f_, px_chip) for f_ in filas_chips) > W - 140:
        px_chip -= 2
    paso_chips = round(px_chip * 1.9) + 14

    # columnas del gráfico: usan todo el ancho de la tabla (el valor de la línea va en el encabezado)
    n = len(h.valores)
    x0, x1 = 80, W - 80
    hueco = (x1 - x0) / max(n, 1)
    bw = min(hueco * 0.70, 72)
    hay_riv = bool(h.rivales) and len(h.rivales) == n
    sedes = []
    if hay_riv:
        for i_, r_ in enumerate(h.rivales):
            m_ = _RIVAL.match(str(r_).strip())
            sedes.append((h.sede_l[i_] if i_ < len(h.sede_l) else (m_.group(1) if m_ else None)) if h.sede_l else (m_.group(1) if m_ else None))
    hay_sede = any(sedes)
    pocos = [i < len(h.descansos) and h.descansos[i] is not None and h.descansos[i] <= h.btb_max for i in range(n)]
    hay_btb = any(pocos)
    d_esc = min(46, hueco * .80)
    px_riv = 19 if n <= 10 else (17 if n <= 15 else 15)
    siglas = []
    for r_ in (h.rivales if hay_riv else []):
        m_r = _RIVAL.match(str(r_).strip())
        siglas.append((m_r.group(2) if m_r else str(r_).replace("vs", "").replace("@", "")).strip().upper())
    px_riv_u = px_riv
    while px_riv_u > 11 and siglas and max(L.ancho(t_, px_riv_u) for t_ in siglas) > hueco - 7:
        px_riv_u -= 1

    # etiquetas bajo cada barra: si la columna es angosta se usa una versión corta (la leyenda muestra la misma)
    px_m = 15 if n <= 15 else 13
    cabe_m = lambda t_: L.ancho(t_, px_m) + 10 <= hueco - 5
    txt_btb = h.btb_txt if cabe_m(h.btb_txt) else {"BTB": "B2B", "DESC": "D"}.get(h.btb_txt, h.btb_txt[:2])
    txt_baja = "BAJA" if cabe_m("BAJA") else "BJ"
    ancho_par = L.ancho("V", px_m) + L.ancho(txt_btb, px_m) + 14 * 2 + 6
    apilar = ancho_par > hueco - 10                  # sin sitio para L y BTB lado a lado: BTB va debajo
    # equipos: además de L / V y BTB, marcas de tiempo extra («OT») y de estrella ausente («BAJA»), una debajo de otra
    extras = [[(t_, e_) for t_, e_, lista in (("OT", MARCA_O, h.ots), (txt_baja, MARCA_E, h.bajas))
               if h.equipo and i < len(lista) and lista[i]] for i in range(n)]
    hay_ot = any(i < len(h.ots) and h.ots[i] for i in range(n)) and h.equipo
    hay_baja = any(i < len(h.bajas) and h.bajas[i] for i in range(n)) and h.equipo
    PASO_M = 32
    filas_i = []
    for i in range(n):
        sd_, bt_ = bool(hay_sede and sedes[i]), pocos[i]
        filas_i.append((1 if (sd_ and bt_ and not apilar) else int(sd_) + int(bt_)) + len(extras[i]))
    mf = max(filas_i or [0]) if hay_riv else 0
    alto_marcas = (22 + PASO_M * (mf - 1)) if mf else 0
    alto_riv = (14 + d_esc + 10 + px_riv_u + 14 + alto_marcas) if hay_riv else 24

    # leyenda: en una o dos filas, con aire entre elementos
    items = []
    if hay_riv:
        if hay_sede:
            items += [("L", MARCA_L, "Local"), ("V", MARCA_V, "Visita")]
        if hay_btb:
            items.append((txt_btb, MARCA_B, h.btb_ley))
        if hay_ot:
            items.append(("OT", MARCA_O, "Tiempo extra"))
        if hay_baja:
            items.append((txt_baja, MARCA_E, "Faltó una estrella"))
    SEP_LEY = 26
    filas_ley = []
    for it in items:
        a_ = L.ancho(it[0], 15) + 14 + 8 + L.ancho(it[2], 17, False)
        if filas_ley and sum(w_ for _, w_ in filas_ley[-1]) + SEP_LEY * len(filas_ley[-1]) + a_ <= W - 180:
            filas_ley[-1].append((it, a_))
        else:
            filas_ley.append([(it, a_)])
    alto_eje = 18 + 34 * len(filas_ley) if filas_ley else 0

    hay_sedes_blq = bool(h.equipo and h.sedes and any(h.sedes))
    CAB_PANEL, CAB_GRAF = 318, 138
    # alto de todo lo que va debajo del nombre, sin contar las barras
    resto = (108 + paso_chips * len(filas_chips) + 10 + CAB_PANEL + 20 + CAB_GRAF + alto_riv + alto_eje + 16 + 20
             + ((40 + 118 + 20) if hay_sedes_blq else 0) + ((100 + 8) if h.resumen else 0) + 34)
    FIN = H - 86                                   # nada pasa de aquí (la tarjeta termina en H − 70)
    libre = FIN - FY - 8 - resto                   # se reparte entre las barras y la imagen de arriba
    arte_max = 414 if foto is not None else (230 if h.equipo else 360)
    alto_plot = int(max(170, min(250, libre - 190)))
    arte = int(max(100, min(arte_max, libre - alto_plot)))
    sobra = max(libre - alto_plot - arte, 0)
    extra_gap = min(sobra / 4, 40)                 # si sobra alto, se reparte como aire entre los bloques

    # --- foto del jugador (borde inferior fundido con el fondo), escudo del equipo o silueta
    if foto is not None:
        fh = arte + 40
        FW = fh * foto.width / foto.height
        if FW > 660:
            FW, fh = 660, 660 * foto.height / foto.width
        g = foto.resize((L.r(FW), L.r(fh)), Image.LANCZOS)
        fade = Image.new("L", g.size, 255)
        fd = ImageDraw.Draw(fade)
        ini = int(g.height * 0.70)
        for yy in range(ini, g.height):
            fd.line([(0, yy), (g.width, yy)], fill=int(255 * (1 - (yy - ini) / (g.height - ini))))
        g.putalpha(ImageChops.multiply(g.getchannel("A"), fade))
        L.pegar(g, (W - FW) / 2, FY)
    elif h.equipo:   # equipo: escudo grande sobre su chapa blanca (no hay foto)
        d_h = arte
        if logo is not None:
            L.chapa(W / 2, FY + 8 + d_h / 2, d_h, logo)
        else:   # sin escudo descargable: círculo con las iniciales
            ini = (h.sigla or "".join(w[0] for w in re.findall(r"[^\W_]+", h.nombre)[:3])).upper()[:4] or "?"
            cx_h, cy_h = W / 2, FY + 8 + d_h / 2
            L.d.ellipse([L.r(cx_h - d_h / 2), L.r(cy_h - d_h / 2), L.r(cx_h + d_h / 2), L.r(cy_h + d_h / 2)], fill=(255, 255, 255, 235))
            L.texto(cx_h, cy_h + 4, ini, L.ajustado(ini, d_h * .7, int(96 * d_h / 230), 30), (49, 46, 129), ancla="mm")
    else:  # silueta
        k_ = arte / 360
        cx, cy = W / 2, FY + 190 * k_
        L.d.ellipse([L.r(cx - 100 * k_), L.r(cy - 180 * k_), L.r(cx + 100 * k_), L.r(cy + 20 * k_)], fill=(255, 255, 255, 38))
        L.d.pieslice([L.r(cx - 210 * k_), L.r(cy + 40 * k_), L.r(cx + 210 * k_), L.r(cy + 300 * k_)], 180, 360, fill=(255, 255, 255, 38))
    y_nombre = FY + 8 + arte + sobra / 2 - extra_gap * 2 if sobra else FY + 8 + arte

    # --- nombre
    nombre = h.nombre.upper()
    px = L.ajustado(nombre, 940, 92)
    L.texto(W / 2, y_nombre + 52, nombre, px, ancla="mm")

    # --- chips: equipo (con escudo) · estadística · próximo rival (con escudo e iniciales)
    y_chips = y_nombre + 108
    for j_, fila in enumerate(filas_chips):
        x = (W - _ancho_fila(fila, px_chip)) / 2
        for t, fondo, color, lg, pf in fila:
            x += L.pastilla(x, y_chips + j_ * paso_chips, t, px_chip, fondo, color, logo=lg, prefijo=pf) + 16

    # --- panel principal: lado + línea | historial y simulación
    py0 = y_chips + paso_chips * len(filas_chips) + 10 + extra_gap
    py1 = py0 + CAB_PANEL
    L.rect((60, py0, W - 60, py1), fill=(255, 255, 255, 18), radio=36, borde=(165, 180, 252, 70), ancho=2)
    ok_lado = VERDE if mas else (251, 146, 60)
    lin_txt = h.linea_txt or f"{h.linea:g}"
    px_lin = L.ajustado(lin_txt, 360, 136, 80)
    L.pastilla(100, py0 + 24, (h.tag or h.lado).upper(), 28, (*ok_lado, 255), (6, 20, 12), pad=26)
    L.texto(100, py0 + 156, lin_txt, px_lin, CLARO, ancla="lm")
    nst = _nstat(h).upper()                          # tiene su propia fila a todo el ancho: ya no se corta
    px_nst = L.ajustado(nst, W - 200, 26, 16)
    L.texto(100, py1 - 48, nst, px_nst, APAGADO, ancla="ls")
    tope_der = (W - 100) - (100 + L.ancho(lin_txt, px_lin)) - 44     # ancho libre a la derecha del número grande
    base_pct = py0 + 142
    if h.sim is not None:
        txt_s = f"{round(h.sim)}%"
        px_s = 88
        ws = max(L.ancho(txt_s, px_s), L.ancho("SIMULACIÓN", 21))
        xs = W - 100 - ws                        # borde izquierdo del bloque de simulación
        L.rect((xs - 26, py0 + 34, xs - 24, base_pct), fill=(255, 255, 255, 36))
        L.texto(W - 100, py0 + 40, "SIMULACIÓN", 21, (*LILA,), ancla="rm")
        L.texto(W - 100, base_pct, txt_s, px_s, LILA, ancla="rs")
        x_hist = xs - 52
        px_h = 112                                  # el % del historial se achica si no cabe junto al número de la línea
        while px_h > 60 and L.ancho(f"{h.pct}%", px_h) > x_hist - (W - 100 - tope_der):
            px_h -= 4
        L.texto(x_hist, py0 + 40, "HISTORIAL", 21, APAGADO, ancla="rm")
        L.texto(x_hist, base_pct, f"{h.pct}%", px_h, col_pct, ancla="rs")
    else:
        L.texto(W - 100, py0 + 40, "FRECUENCIA", 21, APAGADO, ancla="rm")
        L.texto(W - 100, base_pct, f"{h.pct}%", 100, col_pct, ancla="rs")
    sub = f"{h.k} de {h.n_validos} · {h.etiqueta}" if h.etiqueta else f"{h.k} de {h.n_validos} partidos"
    lineas = [(sub, 24, CLARO)]
    if L.ancho(sub, 24, False) > tope_der and " · " in sub:
        lineas = [(t_, 24, CLARO) for t_ in sub.split(" · ", 1)]
    extra = []
    if h.rango:
        extra.append(f"Rango probable {h.rango[0]}–{h.rango[1]}%")
    if h.pond is not None:
        extra.append(f"Reciente {h.pond}%")
    if extra:
        junto = "  ·  ".join(extra)
        if len(lineas) > 1 or L.ancho(junto, 21, False) <= tope_der:     # como máximo 3 renglones
            lineas.append((junto, 21, APAGADO))
        else:
            lineas += [(t_, 21, APAGADO) for t_ in extra]
    paso_l = 34 if len(lineas) <= 2 else 29
    for j_, (t_, p_, c_) in enumerate(lineas):
        L.texto(W - 100, py0 + 174 + paso_l * j_, t_, L.ajustado(t_, tope_der, p_, 16, False), c_, negrita=False, ancla="rm")
    # medidor
    L.rect((100, py1 - 26, W - 100, py1 - 18), fill=(255, 255, 255, 30), radio=4)
    L.grad_rect((100, py1 - 26, 100 + (W - 200) * max(min(h.pct, 100), 0) / 100, py1 - 18), col_pct_a, col_pct, radio=4, vertical=False)

    # --- gráfico de barras (como en la tarjeta de la app)
    cy0 = py1 + 20 + extra_gap
    base = cy0 + CAB_GRAF + alto_plot
    cy1 = base + alto_riv + alto_eje + 16
    L.rect((60, cy0, W - 60, cy1), fill=(255, 255, 255, 14), radio=36, borde=(165, 180, 252, 45), ancho=2)

    # fila 1: título y valor de la línea · fila 2: veredicto y sentido del tiempo (así nunca chocan)
    directos = h.equipo and "directos" in h.etiqueta
    L.texto(92, cy0 + 40, f"{n} ENFRENTAMIENTOS DIRECTOS" if directos else f"SUS ÚLTIMOS {n} PARTIDOS", 23, APAGADO, ancla="lm")
    if not h.si_no:
        chip = f"LÍNEA  {_fv(h.linea, h.signo)}"
        wc = L.pastilla(0, 0, chip, 22, None, pad=16, alto=40, dibujar=False)
        L.pastilla(W - 92 - wc, cy0 + 20, chip, 22, (*LILA, 245), (30, 27, 75), pad=16, alto=40)
    veredicto = (h.veredicto or f"{'Superó' if mas else 'Quedó bajo'} la línea en {h.k} de {h.n_validos}").upper()
    orden = "ANTIGUO → RECIENTE" if n >= 2 and hay_riv else ""
    wo = L.ancho(orden, 16, False) if orden else 0
    xv_ = 92
    if cumple:   # punto vivo, como en la app
        L.d.ellipse([L.r(92), L.r(cy0 + 83), L.r(106), L.r(cy0 + 97)], fill=(*col_pct, 255))
        xv_ = 118
    L.texto(xv_, cy0 + 90, veredicto, L.ajustado(veredicto, W - 92 - wo - 24 - xv_, 22, 15), col_pct, ancla="lm")
    if orden:
        L.texto(W - 92, cy0 + 90, orden, 16, APAGADO, negrita=False, ancla="rm")

    piso = h.piso
    tope = h.techo if h.techo is not None else max(max(h.valores or [0]), h.linea, 1) * 1.08
    rango_y = max(tope - piso, 1e-9)
    # línea punteada (detrás de las barras) y su chip lila
    yl = base - (h.linea - piso) / rango_y * alto_plot
    if not h.si_no:
        xx = x0
        while xx < x1:
            L.d.line([L.r(xx), L.r(yl), L.r(min(xx + 14, x1)), L.r(yl)], fill=(*LILA, 190), width=L.r(3))
            xx += 24

    px_val = 30 if n <= 10 else (24 if n <= 15 else 19)
    px_dif = 19 if n <= 10 else (15 if n <= 15 else 12)
    for i, (v, e) in enumerate(zip(h.valores, h.estados)):
        cx = x0 + hueco * (i + .5)
        alt = max((v - piso) / rango_y * alto_plot, 5)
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
        if not h.si_no:
            pv = px_val                          # el texto se achica si no cabe en el ancho de la barra
            while pv > 12 and L.ancho(_fv(v, h.signo), pv) > bw - 6:
                pv -= 1
            pd_ = px_dif
            while pd_ > 11 and L.ancho(_dif(v - h.linea), pd_) > bw - 6:
                pd_ -= 1
            dif_cabe = L.ancho(_dif(v - h.linea), pd_) <= bw - 6
            if dif_cabe and alt >= pv + pd_ + 27:      # cabe el valor y, debajo, la diferencia con la línea
                L.texto(cx, top + 11, _fv(v, h.signo), pv, tinta, ancla="mt")
                L.texto(cx, top + 11 + pv + 6, _dif(v - h.linea), pd_, tinta_d, ancla="mt")
            elif alt >= pv + 18:                 # solo el valor, dentro
                L.texto(cx, top + 10, _fv(v, h.signo), pv, tinta, ancla="mt")
            else:                                # barra baja: el valor va encima
                L.d.text((L.r(cx), L.r(top - 8)), _fv(v, h.signo), font=L.fuente(pv), fill=CLARO, anchor="ms",
                         stroke_width=L.r(4), stroke_fill=(30, 27, 75, 255))

        if hay_riv:
            yr = base + 14
            url = h.escudos[i] if i < len(h.escudos) else ""
            esc = _abrir(url) if url else None
            if esc is not None:
                L.chapa(cx, yr + d_esc / 2, d_esc, esc)
                yt = yr + d_esc + 10
            else:
                yt = yr + 2
            L.texto(cx, yt, siglas[i], px_riv_u, APAGADO, ancla="ma")   # solo las iniciales (la sede la dicen las marcas L / V)
            ym = yt + px_riv_u + 14
            sede = sedes[i] if hay_sede else None
            pila = []
            if sede:
                pila.append(("L", MARCA_L) if sede == "vs" else ("V", MARCA_V))
            if pocos[i]:
                pila.append((txt_btb, MARCA_B))
            if len(pila) == 2 and not apilar:
                wl = L.ancho(pila[0][0], px_m) + 14
                wb = L.ancho(txt_btb, px_m) + 14
                x_ini = cx - (wl + wb + 6) / 2
                L.marca(x_ini + wl / 2, ym, *pila[0], px=px_m)
                L.marca(x_ini + wl + 6 + wb / 2, ym, *pila[1], px=px_m)
                ym += PASO_M
                pila = []
            for t_, e_ in pila + extras[i]:
                w_m = L.ancho(t_, px_m) + 14
                if w_m > hueco - 4:                # columna muy angosta: la etiqueta se ajusta para no tocar la vecina
                    px_a = L.ajustado(t_, hueco - 14, px_m, 9)
                    L.marca(cx, ym, t_, e_, px=px_a)
                else:
                    L.marca(cx, ym, t_, e_, px=px_m)
                ym += PASO_M

    # --- leyenda de las marcas
    if filas_ley:
        yley = base + alto_riv + 30
        L.rect((92, yley - 22, W - 92, yley - 21), fill=(255, 255, 255, 30))
        for fila in filas_ley:
            xi = (W - sum(a_ for _, a_ in fila) - SEP_LEY * (len(fila) - 1)) / 2
            for (m, est, t), a_ in fila:
                wm = L.marca(xi + (L.ancho(m, 15) + 14) / 2, yley - 11, m, est)
                L.texto(xi + wm + 8, yley, t, 17, APAGADO, negrita=False, ancla="lm")
                xi += a_ + SEP_LEY
            yley += 34

    # --- resumen: casillas como las de la tarjeta (el promedio va en verde o rojo según favorezca al lado elegido)
    y_sig = cy1 + 20 + extra_gap
    if hay_sedes_blq:
        L.texto(70, y_sig + 14, "LOCAL VS VISITA", 22, APAGADO, ancla="lm")
        if h.sedes_txt:
            L.texto(W - 70, y_sig + 14, h.sedes_txt, L.ajustado(h.sedes_txt, 650, 20, 14, False), CLARO, negrita=False, ancla="rm")
        pcts = [round(100 * d_[0] / d_[1]) if d_ else None for d_ in h.sedes]
        mejor = None
        if all(p_ is not None for p_ in pcts) and abs(pcts[0] - pcts[1]) >= 15:
            mejor = 0 if pcts[0] > pcts[1] else 1
        gap_s = 14
        tw_s = (W - 120 - gap_s) / 2
        ty_s = y_sig + 40
        for j, (et, d_) in enumerate((("LOCAL", h.sedes[0]), ("VISITA", h.sedes[1]))):
            xa = 60 + j * (tw_s + gap_s)
            pj = pcts[j]
            col_j = (VERDE if (pj or 0) >= 50 else ROJO)
            borde_j = (*col_j, 130) if mejor == j else (165, 180, 252, 40)
            L.rect((xa, ty_s, xa + tw_s, ty_s + 118), fill=(255, 255, 255, 16), radio=24, borde=borde_j, ancho=2)
            L.texto(xa + 26, ty_s + 30, et, 20, APAGADO, ancla="lm")
            if d_ is None:
                L.texto(xa + 26, ty_s + 84, "sin partidos", 26, APAGADO, negrita=False, ancla="lm")
                continue
            k_, n_, m_ = d_
            L.texto(xa + tw_s - 26, ty_s + 36, f"{k_}/{n_}", 46, CLARO, ancla="rm")
            L.rect((xa + 26, ty_s + 66, xa + tw_s - 26, ty_s + 73), fill=(255, 255, 255, 30), radio=4)
            L.grad_rect((xa + 26, ty_s + 66, xa + 26 + (tw_s - 52) * pj / 100, ty_s + 73),
                        VERDE_A if pj >= 50 else ROJO_A, col_j, radio=4, vertical=False)
            prom = f"{m_:+.1f}".replace("-", "−") if h.signo else f"{m_:.1f}"
            u_ = _unidad(h)
            prom += u_ if u_ == "%" else (f" {u_}" if u_ else "")
            L.texto(xa + 26, ty_s + 96, f"{pj}%" if h.si_no else f"{pj}% · promedio {prom}", 21, CLARO, negrita=False, ancla="lm")
            if n_ < 3:
                L.texto(xa + tw_s - 26, ty_s + 96, "pocos partidos", 18, (251, 191, 36), negrita=False, ancla="rm")
        y_sig = ty_s + 118 + 20
    pie_y = y_sig + 6
    if h.resumen:
        mu, med, mn, mx, sd = h.resumen
        ty0 = y_sig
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
            unidad = _unidad(h) if not val.startswith("±") else ""
            wv_, wu_ = L.ancho(val, 42), (L.ancho(unidad, 20, False) + 8 if unidad else 0)
            xv = xa + tw / 2 - (wv_ + wu_) / 2            # número y unidad centrados como un solo bloque
            L.texto(xv, ty0 + 66, val, 42, col_v, ancla="lm")
            if unidad:
                L.texto(xv + wv_ + 8, ty0 + 74, unidad, 20, APAGADO, negrita=False, ancla="lm")
        pie_y = ty0 + 100 + 24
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
        st.markdown(f"**{historia.nombre}** · {_nstat(historia)}  \n"
                    f"{historia.tag.capitalize() if historia.tag else historia.lado} "
                    f"{historia.linea_txt or format(historia.linea, 'g')} · {historia.pct}%")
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


def boton(key, historia: Historia, todas=None, etiqueta="📸 Historia"):
    """Botón «📸 Historia». `todas` = función sin argumentos que devuelve la lista de Historia de todas las estadísticas.
    `etiqueta` = texto del botón (fútbol · Líneas lo pone sin emoji, con un icono de Material)."""
    if not st.button(etiqueta, key=f"{key}_ig", use_container_width=True,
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
