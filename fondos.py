"""Fondos verticales limpios para publicar: solo el fondo, sin equipos enfrentados, sin textos, sin logos.

Cada fondo es una vista cenital de la cancha (NBA, fútbol, tenis, hockey) dibujada con las medidas reglamentarias,
con los colores del equipo en el entorno, la pintura o las bandas. Sin brillos, partículas ni luces inventadas:
solo geometría, un poco de sombra y viñeta, para que se vea como una cancha de verdad y no como una imagen de IA.

Uso
    import fondos
    fondos.pagina()                                         # página completa (la usa app.py)
    png = fondos.fondo("nba", "#00788C", "#1D1160")         # bytes PNG
    python fondos.py nba "#00788C" "#1D1160"                # desde la terminal

Solo necesita Pillow. Para los equipos usa los datos de banner_vs.py (NBA y fútbol de ESPN).
"""
from __future__ import annotations

import io
import math
import random
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

import banner_vs as bv

TAMANOS = {"plantilla": (736, 1298), "tiktok": (1080, 1920)}
MEDIDAS = {"plantilla": "736 × 1298 (tu plantilla)", "tiktok": "1080 × 1920 (TikTok / Reels)"}
DEPORTES = {"nba": "🏀 NBA", "futbol": "⚽ Fútbol", "tenis": "🎾 Tenis", "hockey": "🏒 Hockey"}
ESTILOS = {"cancha": "Cancha con líneas", "color": "Solo color"}
SUPERFICIES = {  # (zona de juego, entorno)
    "Dura azul": ((58, 112, 170), (38, 76, 120)),
    "Dura verde": ((74, 139, 108), (52, 100, 76)),
    "Arcilla": ((196, 104, 64), (166, 84, 50)),
    "Césped": ((92, 146, 70), (70, 118, 52)),
}
NHL = {  # nombre: (color principal, color secundario)
    "Anaheim Ducks": ("#F47A38", "#B9975B"), "Boston Bruins": ("#FFB81C", "#000000"),
    "Buffalo Sabres": ("#002654", "#FCB514"), "Calgary Flames": ("#D2001C", "#FAAF19"),
    "Carolina Hurricanes": ("#CC0000", "#000000"), "Chicago Blackhawks": ("#CF0A2C", "#000000"),
    "Colorado Avalanche": ("#6F263D", "#236192"), "Columbus Blue Jackets": ("#002654", "#CE1126"),
    "Dallas Stars": ("#006847", "#8F8F8C"), "Detroit Red Wings": ("#CE1126", "#FFFFFF"),
    "Edmonton Oilers": ("#041E42", "#FF4C00"), "Florida Panthers": ("#041E42", "#C8102E"),
    "Los Angeles Kings": ("#111111", "#A2AAAD"), "Minnesota Wild": ("#154734", "#A6192E"),
    "Montréal Canadiens": ("#AF1E2D", "#192168"), "Nashville Predators": ("#FFB81C", "#041E42"),
    "New Jersey Devils": ("#CE1126", "#000000"), "New York Islanders": ("#00539B", "#F47D30"),
    "New York Rangers": ("#0038A8", "#CE1126"), "Ottawa Senators": ("#C52032", "#000000"),
    "Philadelphia Flyers": ("#F74902", "#000000"), "Pittsburgh Penguins": ("#FCB514", "#000000"),
    "San Jose Sharks": ("#006D75", "#000000"), "Seattle Kraken": ("#001628", "#99D9D9"),
    "St. Louis Blues": ("#002F87", "#FCB514"), "Tampa Bay Lightning": ("#002868", "#FFFFFF"),
    "Toronto Maple Leafs": ("#00205B", "#FFFFFF"), "Utah Mammoth": ("#6CACE4", "#010101"),
    "Vancouver Canucks": ("#00205B", "#00843D"), "Vegas Golden Knights": ("#B4975A", "#333F42"),
    "Washington Capitals": ("#041E42", "#C8102E"), "Winnipeg Jets": ("#041E42", "#004C97"),
}
NEUTRO = ((36, 46, 78), (14, 18, 34))
BLANCO = (247, 245, 238)


# ---------------------------------------------------------------- utilidades de color
def _base(c1, c2):
    """Par de colores (arriba, abajo) para el entorno: nunca blancos lavados ni negros sin vida."""
    a, b = bv._hex(c1), bv._hex(c2)
    if bv._lum(a) > 0.78:
        a, b = b, a
    if bv._lum(a) < 0.07 and 0.12 < bv._lum(b) < 0.8:
        a, b = b, a
    arriba = bv._mezcla(a, (0, 0, 0), 0.22)
    abajo = bv._mezcla(b if 0.04 < bv._lum(b) < 0.8 and b != a else a, (0, 0, 0), 0.62)
    return arriba, abajo


def _color_pintura(c1, c2):
    a, b = bv._hex(c1), bv._hex(c2)
    return b if bv._lum(a) > 0.8 and bv._lum(b) < 0.8 else a


# ---------------------------------------------------------------- pincel en unidades reales (pies o metros)
class _G:
    def __init__(self, img, cx, cy, k):
        self.d, self.cx, self.cy, self.k = ImageDraw.Draw(img), cx, cy, k

    def p(self, x, y):
        return (self.cx + x * self.k, self.cy + y * self.k)

    def _w(self, w):
        return max(1, round(w * self.k))

    def _box(self, x0, y0, x1, y1):
        a, b = self.p(x0, y0), self.p(x1, y1)
        return [min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]

    def rect(self, x0, y0, x1, y1, fill=None, outline=None, w=0):
        self.d.rectangle(self._box(x0, y0, x1, y1), fill=fill, outline=outline, width=self._w(w) if outline else 0)

    def rrect(self, x0, y0, x1, y1, r, fill=None, outline=None, w=0):
        self.d.rounded_rectangle(self._box(x0, y0, x1, y1), radius=r * self.k, fill=fill, outline=outline,
                                 width=self._w(w) if outline else 0)

    def line(self, pts, fill, w):
        self.d.line([self.p(*q) for q in pts], fill=fill, width=self._w(w))

    def circle(self, cx, cy, r, fill=None, outline=None, w=0):
        self.d.ellipse(self._box(cx - r, cy - r, cx + r, cy + r), fill=fill, outline=outline,
                       width=self._w(w) if outline else 0)

    def arc(self, cx, cy, r, a0, a1, fill, w):
        self.d.arc(self._box(cx - r, cy - r, cx + r, cy + r), a0, a1, fill=fill, width=self._w(w))

    def pie(self, cx, cy, r, a0, a1, fill, outline=None, w=0):
        self.d.pieslice(self._box(cx - r, cy - r, cx + r, cy + r), a0, a1, fill=fill, outline=outline,
                        width=self._w(w) if outline else 0)

    def dashed_arc(self, cx, cy, r, a0, a1, fill, w, paso=24):
        a = a0
        while a < a1:
            self.arc(cx, cy, r, a, min(a + paso / 2, a1), fill, w)
            a += paso


# ---------------------------------------------------------------- fondo y acabados
def _degradado(W, H, arriba, abajo):
    return ImageOps.colorize(Image.linear_gradient("L").resize((W, H)), arriba, abajo).convert("RGB")


def _sombra(img, g, x0, y0, x1, y1):
    """Sombra suave bajo la cancha: la separa del entorno sin inventar luces."""
    caja = g._box(x0, y0, x1, y1)
    m = Image.new("L", img.size, 0)
    off = g.k * 0.9
    ImageDraw.Draw(m).rectangle([caja[0], caja[1] + off, caja[2], caja[3] + off], fill=150)
    m = m.filter(ImageFilter.GaussianBlur(max(2, g.k * 1.6)))
    img.paste(Image.new("RGB", img.size, (0, 0, 0)), (0, 0), m)


def _vineta(img, fuerza=0.5):
    """Oscurece suavemente los bordes (como el falloff de una lente)."""
    m = Image.radial_gradient("L").resize(img.size, Image.BILINEAR)
    m = m.point(lambda v: int(((v / 255) ** 2.2) * 255 * fuerza))
    img.paste(Image.new("RGB", img.size, (0, 0, 0)), (0, 0), m)


# ---------------------------------------------------------------- NBA
def _parquet(g, x0, y0, x1, y1, rnd):
    """Tablones de arce: ancho fijo, largos y tono distintos, juntas finas."""
    ancho, x = 0.55, x0
    while x < x1:
        w = min(ancho, x1 - x)
        y = y0 - rnd.uniform(0, 7)
        while y < y1:
            largo = rnd.uniform(3.5, 8.5)
            ya, yb = max(y, y0), min(y + largo, y1)
            if yb > ya:
                t = rnd.randint(-8, 8)
                col = (206 + t, 160 + t, 100 + t)
                g.rect(x, ya, x + w, yb, fill=col, outline=(col[0] - 14, col[1] - 14, col[2] - 12), w=0.02)
            y += largo
        x += w


def _nba(img, c1, c2, rnd):
    W, H = img.size
    k = min(W * 0.94 / 58, H * 0.94 / 102)
    g = _G(img, W / 2, H / 2, k)
    pintura = _color_pintura(c1, c2)
    borde = bv._mezcla(bv._hex(c2) if c2 else pintura, (0, 0, 0), 0.25)
    _sombra(img, g, -29, -51, 29, 51)
    _parquet(g, -29, -51, 29, 51, rnd)
    g.rect(-29, -51, 29, 51, outline=borde, w=2.6)          # banda exterior con el color del equipo
    lw = 0.2
    g.circle(0, 0, 6, fill=pintura)
    g.rect(-25, -47, 25, 47, outline=BLANCO, w=lw)
    g.line([(-25, 0), (25, 0)], BLANCO, lw)
    g.circle(0, 0, 6, outline=BLANCO, w=lw)
    g.circle(0, 0, 2, outline=BLANCO, w=lw)
    for sg in (1, -1):                                       # 1 = aro de arriba, -1 = aro de abajo
        D = lambda d, sg=sg: sg * (d - 47)                   # noqa: E731  distancia desde la línea de fondo -> y
        g.circle(0, D(19), 6, fill=pintura)
        g.rect(-8, D(0), 8, D(19), fill=pintura)
        g.rect(-8, D(0), 8, D(19), outline=BLANCO, w=lw)
        solido, punteado = ((0, 180), (180, 360)) if sg == 1 else ((180, 360), (0, 180))
        g.arc(0, D(19), 6, *solido, BLANCO, lw)
        g.dashed_arc(0, D(19), 6, *punteado, BLANCO, lw)
        for dd in (7, 8.9, 11.9, 14.9):                      # marcas de la zona
            for sx in (-1, 1):
                g.line([(sx * 8, D(dd)), (sx * 9.2, D(dd))], BLANCO, lw)
        g.line([(-22, D(0)), (-22, D(14.2))], BLANCO, lw)    # triple: esquinas y arco
        g.line([(22, D(0)), (22, D(14.2))], BLANCO, lw)
        a0 = math.degrees(math.acos(22 / 23.75))
        ang = (a0, 180 - a0) if sg == 1 else (180 + a0, 360 - a0)
        g.arc(0, D(5.25), 23.75, *ang, BLANCO, lw)
        g.arc(0, D(5.25), 4, *((0, 180) if sg == 1 else (180, 360)), BLANCO, lw)
        g.line([(-3, D(4)), (3, D(4))], (70, 72, 78), 0.35)  # tablero y aro
        g.line([(0, D(4)), (0, D(4.5))], (70, 72, 78), 0.2)
        g.circle(0, D(5.25), 0.75, outline=(232, 98, 38), w=0.22)


# ---------------------------------------------------------------- fútbol
def _futbol(img, c1, c2, rnd):
    W, H = img.size
    k = min(W * 0.96 / 78, H * 0.95 / 115)
    g = _G(img, W / 2, H / 2, k)
    _sombra(img, g, -39, -57.5, 39, 57.5)
    n = 14
    alto = 115 / n
    for i in range(n):                                       # franjas de corte del césped
        col = (44, 122, 52) if i % 2 == 0 else (53, 137, 60)
        g.rect(-39, -57.5 + i * alto, 39, -57.5 + (i + 1) * alto + 0.05, fill=col)
    lw = 0.32
    g.rect(-34, -52.5, 34, 52.5, outline=BLANCO, w=lw)
    g.line([(-34, 0), (34, 0)], BLANCO, lw)
    g.circle(0, 0, 9.15, outline=BLANCO, w=lw)
    g.circle(0, 0, 0.45, fill=BLANCO)
    for sg in (1, -1):
        D = lambda d, sg=sg: sg * (d - 52.5)                 # noqa: E731  distancia a la línea de meta -> y
        g.rect(-20.16, D(0), 20.16, D(16.5), outline=BLANCO, w=lw)
        g.rect(-9.16, D(0), 9.16, D(5.5), outline=BLANCO, w=lw)
        g.circle(0, D(11), 0.4, fill=BLANCO)
        a = math.degrees(math.asin(5.5 / 9.15))
        g.arc(0, D(11), 9.15, *((a, 180 - a) if sg == 1 else (180 + a, 360 - a)), BLANCO, lw)
        g.rect(-3.66, min(D(0), D(-2.44)), 3.66, max(D(0), D(-2.44)), outline=(235, 235, 235), w=0.2)  # portería
    for (x, y), ang in {(-34, -52.5): (0, 90), (34, -52.5): (90, 180), (-34, 52.5): (270, 360), (34, 52.5): (180, 270)}.items():
        g.arc(x, y, 1, *ang, BLANCO, lw)


# ---------------------------------------------------------------- hockey
def _hockey(img, c1, c2, rnd):
    W, H = img.size
    k = min(W * 0.9 / 91, H * 0.95 / 206)
    g = _G(img, W / 2, H / 2, k)
    tablas = bv._mezcla(bv._hex(c2) if bv._lum(bv._hex(c2)) > 0.1 else bv._hex(c1), (0, 0, 0), 0.15)
    _sombra(img, g, -45.5, -103, 45.5, 103)
    g.rrect(-45.5, -103, 45.5, 103, 31, fill=tablas)          # bandas
    g.rrect(-42.5, -100, 42.5, 100, 28, fill=(232, 241, 247))  # hielo
    rojo, azul = (200, 38, 52), (32, 84, 168)
    g.circle(0, 0, 15, outline=azul, w=0.17)
    g.circle(0, 0, 1, fill=azul)
    g.line([(-42.5, 0), (42.5, 0)], rojo, 1.0)
    for sg in (1, -1):
        g.line([(-42.5, sg * 25), (42.5, sg * 25)], azul, 1.0)
        g.line([(-40.5, sg * 89), (40.5, sg * 89)], rojo, 0.17)
        for sx in (-22, 22):
            g.circle(sx, sg * 69, 15, outline=rojo, w=0.17)
            g.circle(sx, sg * 69, 1, fill=rojo)
            g.circle(sx, sg * 20, 1, fill=rojo)
        g.pie(0, sg * 89, 6, *((0, 180) if sg == -1 else (180, 360)), (170, 205, 236), outline=rojo, w=0.17)
        g.rect(-3, min(sg * 89, sg * 92), 3, max(sg * 89, sg * 92), outline=rojo, w=0.2)
    g.rrect(-42.5, -100, 42.5, 100, 28, outline=(255, 255, 255), w=0.4)


# ---------------------------------------------------------------- tenis
def _tenis(img, superficie, estilo):
    W, H = img.size
    interior, entorno = SUPERFICIES[superficie]
    img.paste(entorno, (0, 0, W, H))
    if estilo == "color":
        img.paste(interior, (0, 0, W, H))
        return
    k = min(W * 0.9 / 42, H * 0.95 / 84)
    g = _G(img, W / 2, H / 2, k)
    _sombra(img, g, -18, -39, 18, 39)
    g.rect(-18, -39, 18, 39, fill=interior)
    lw = 0.3
    g.rect(-18, -39, 18, 39, outline=BLANCO, w=lw)
    g.line([(-13.5, -39), (-13.5, 39)], BLANCO, lw)
    g.line([(13.5, -39), (13.5, 39)], BLANCO, lw)
    g.line([(-13.5, -21), (13.5, -21)], BLANCO, lw)
    g.line([(-13.5, 21), (13.5, 21)], BLANCO, lw)
    g.line([(0, -21), (0, 21)], BLANCO, lw)
    for sg in (1, -1):
        g.line([(0, sg * 39), (0, sg * 38)], BLANCO, lw)
    g.line([(-21, 0.5), (21, 0.5)], (20, 22, 28), 0.9)       # red: sombra, cuerpo y cinta
    g.line([(-21, 0), (21, 0)], (58, 60, 68), 0.7)
    g.line([(-21, -0.25), (21, -0.25)], BLANCO, 0.22)
    for sx in (-21, 21):
        g.circle(sx, 0, 0.6, fill=(40, 42, 48))


# ---------------------------------------------------------------- montaje
def _dibujar(deporte, c1, c2, estilo, tam, hd, superficie) -> bytes:
    W, H = TAMANOS[tam]
    mult = 2 if (hd and tam == "plantilla") else 1
    ss = 2
    w, h = W * mult * ss, H * mult * ss
    rnd = random.Random(7)
    if deporte == "tenis":
        img = Image.new("RGB", (w, h))
        _tenis(img, superficie, estilo)
    else:
        arriba, abajo = _base(c1, c2) if c1 else NEUTRO
        img = _degradado(w, h, arriba, abajo)
        if estilo == "cancha":
            {"nba": _nba, "futbol": _futbol, "hockey": _hockey}[deporte](img, c1 or "#4a5578", c2 or "#222a44", rnd)
    _vineta(img, 0.5)
    final = img.resize((W * mult, H * mult), Image.LANCZOS)
    buf = io.BytesIO()
    final.save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


@lru_cache(maxsize=6)
def _memo(deporte, c1, c2, estilo, tam, hd, superficie) -> bytes:
    return _dibujar(deporte, c1, c2, estilo, tam, hd, superficie)


def fondo(deporte="nba", c1=None, c2=None, estilo="cancha", tam="plantilla", hd=False, superficie="Dura azul") -> bytes:
    """PNG (bytes) del fondo vertical.

    deporte    "nba", "futbol", "tenis" o "hockey".
    c1, c2     colores del equipo («#RRGGBB»); sin ellos, un entorno azul oscuro neutro. El tenis usa «superficie».
    estilo     "cancha" (con las líneas de la cancha) o "color" (solo el color).
    tam        "plantilla" (736 × 1298) o "tiktok" (1080 × 1920).
    hd         solo en «plantilla»: entrega al doble (1472 × 2596).
    superficie solo en tenis: "Dura azul", "Dura verde", "Arcilla" o "Césped".
    """
    if deporte not in DEPORTES:
        raise ValueError(f"Deporte desconocido «{deporte}». Usa: {', '.join(DEPORTES)}.")
    if tam not in TAMANOS:
        raise ValueError(f"Tamaño desconocido «{tam}». Usa: {', '.join(TAMANOS)}.")
    return _memo(deporte, c1, c2, estilo, tam, bool(hd), superficie)


def _con_zona_tiktok(png: bytes) -> bytes:
    """Vista previa con las zonas que tapa la interfaz de TikTok / Reels (no se incluye en la descarga)."""
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    w, h = im.size
    capa = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    rojo = (239, 68, 68, 110)
    d.rectangle([0, 0, w, h * 0.104], fill=rojo)
    d.rectangle([0, h * 0.802, w, h], fill=rojo)
    d.rectangle([w * 0.89, h * 0.104, w, h * 0.802], fill=rojo)
    out = io.BytesIO()
    Image.alpha_composite(im, capa).convert("RGB").save(out, format="PNG")
    return out.getvalue()


# ---------------------------------------------------------------- página de Streamlit
def pagina(key="fnd") -> None:
    """Página del generador de fondos: deporte, equipo (o superficie), estilo y medidas; vista previa y descarga."""
    import streamlit as st

    st.title("🖼️ Fondos verticales")
    st.caption("Solo el fondo: la cancha vista desde arriba con los colores del equipo. Sin enfrentamientos, textos ni logos: "
               "encima pones tu banner.")
    izq, der = st.columns([1.25, 1], gap="large")

    with izq:
        deporte = st.radio("Deporte", list(DEPORTES), format_func=DEPORTES.get, horizontal=True, key=f"{key}_dep")
        c1 = c2 = None
        nombre = "neutro"
        superficie = "Dura azul"
        sin = "— Sin equipo (color neutro) —"

        if deporte == "nba":
            opciones = [sin] + sorted(bv.NBA, key=lambda s: bv.NBA[s][0] + bv.NBA[s][1])
            sel = st.selectbox("Equipo", opciones, key=f"{key}_nba",
                               format_func=lambda s: s if s == sin else f"{bv.NBA[s][0]} {bv.NBA[s][1]} ({s})")
            if sel != sin:
                c1, c2, nombre = bv.NBA[sel][2], bv.NBA[sel][3], sel
        elif deporte == "futbol":
            liga = st.selectbox("Liga o torneo", list(bv.LIGAS), format_func=bv.LIGAS.get, key=f"{key}_liga")
            equipos, en_linea = bv.equipos_futbol(liga)
            if not en_linea:
                st.caption("⚠️ No se pudo leer la lista de equipos de ESPN: se muestran algunos clubes destacados.")
            sel = st.selectbox("Equipo", [sin] + list(equipos), key=f"{key}_fut",
                               format_func=lambda i: i if i == sin else equipos[i]["nombre"])
            if sel != sin:
                c1, c2, nombre = equipos[sel]["color"], equipos[sel]["color2"], equipos[sel]["sigla"]
        elif deporte == "hockey":
            sel = st.selectbox("Equipo", [sin] + list(NHL), key=f"{key}_nhl", format_func=lambda s: s)
            if sel != sin:
                (c1, c2), nombre = NHL[sel], sel.split()[-1]
        else:
            superficie = st.radio("Superficie", list(SUPERFICIES), horizontal=True, key=f"{key}_sup")
            nombre = superficie.replace(" ", "_")

        estilo = st.radio("Estilo", list(ESTILOS), format_func=ESTILOS.get, horizontal=True, key=f"{key}_est",
                          help="«Cancha con líneas» dibuja la cancha completa. «Solo color» deja un fondo liso con el color del equipo.")
        tam = st.radio("Medidas", list(MEDIDAS), format_func=MEDIDAS.get, horizontal=True, key=f"{key}_tam")
        o1, o2 = st.columns(2)
        hd = o1.checkbox("Entregar al doble (más nitidez)", False, key=f"{key}_hd", disabled=(tam != "plantilla"),
                         help="Solo en 736 × 1298: entrega 1472 × 2596.")
        zona = o2.checkbox("Mostrar zona que tapa TikTok", False, key=f"{key}_zona",
                           help="Solo en la vista previa: la descarga sale limpia.")

    with st.spinner("Generando el fondo…"):
        png = fondo(deporte, c1, c2, estilo, tam, hd, superficie)

    with der:
        st.image(_con_zona_tiktok(png) if zona else png, use_container_width=True)
    w, h = TAMANOS[tam]
    if hd and tam == "plantilla":
        w, h = w * 2, h * 2
    with izq:
        st.download_button(f"⬇️ Descargar PNG ({w}×{h})", png, file_name=f"fondo_{deporte}_{nombre}_{tam}.png",
                           mime="image/png", type="primary", key=f"{key}_dl")


if __name__ == "__main__":
    dep = sys.argv[1] if len(sys.argv) >= 2 else "nba"
    col1 = sys.argv[2] if len(sys.argv) >= 3 else None
    col2 = sys.argv[3] if len(sys.argv) >= 4 else None
    nombre = f"fondo_{dep}.png"
    Path(nombre).write_bytes(fondo(dep, col1, col2))
    print("guardado", nombre)
