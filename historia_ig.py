"""Imagen para historias de Instagram (1080 × 1920) con la estadística de un jugador.

Lo usa ficha_linea.py: junto a «Línea» y «Cuota» aparece el botón «📸 Historia». Al pulsarlo se abre una ventana con la
vista previa, el botón de descarga (PNG) y la opción de generar TODAS las estadísticas en un ZIP.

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

VERDE, ROJO, GRIS = (34, 197, 94), (248, 113, 113), (71, 85, 105)
VIOLETA, CLARO, APAGADO = (139, 92, 246), (241, 245, 249), (148, 163, 184)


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
    proximo: str = ""              # «vs MIA» del próximo rival, si se conoce
    sim: float | None = None       # % de la simulación, si hay
    resumen: tuple | None = None   # (promedio, mediana, mínimo, máximo, desviación)
    etiqueta: str = ""             # texto de la ventana: «últimos 10 partidos»


# ---------------------------------------------------------------------------------------------- recursos
@lru_cache(maxsize=None)
def _ruta_fuente(negrita):
    carpeta = os.path.join(_DIR, "fuentes")
    candidatas = [os.path.join(carpeta, r) if not os.path.isabs(r) and ":" not in r else r for r in _RUTAS[negrita]]
    patron = "*Bold*.[ot]tf" if negrita else "*Regular*.[ot]tf"
    candidatas = candidatas[:0] + [p for p in candidatas if p.startswith(carpeta)] + sorted(glob.glob(os.path.join(carpeta, patron))) \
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

    def fondo(self, color_a=None):
        # degradado vertical de tres tonos
        paradas = [(0.0, (11, 16, 32)), (0.55, (30, 27, 75)), (1.0, (43, 29, 102))]
        col = Image.new("RGB", (1, H))
        for y in range(H):
            t = y / (H - 1)
            for (t0, c0), (t1, c1) in zip(paradas, paradas[1:]):
                if t0 <= t <= t1:
                    u = (t - t0) / (t1 - t0)
                    col.putpixel((0, y), tuple(int(a + (b - a) * u) for a, b in zip(c0, c1)))
                    break
        self.img.paste(col.resize((W * S, H * S)))
        # dos luces suaves (se dibujan pequeñas y se agrandan: el desenfoque sale barato)
        luz = Image.new("RGBA", (W // 4, H // 4), (0, 0, 0, 0))
        ld = ImageDraw.Draw(luz)
        ld.ellipse([-60, 40, 230, 260], fill=(99, 102, 241, 120))
        ld.ellipse([120, 300, 340, 520], fill=(*(color_a or (139, 92, 246)), 90))
        luz = luz.filter(ImageFilter.GaussianBlur(32)).resize((W * S, H * S), Image.BICUBIC)
        self.img.paste(luz, (0, 0), luz)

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

    def pastilla(self, x, y, t, px, fill, color=CLARO, pad=22, alto=None, logo=None, borde=None):
        """Píldora con texto (y un escudo opcional a la izquierda). Devuelve su ancho."""
        alto = alto or px * 1.9
        lg = alto - 16 if logo is not None else 0
        w = self.ancho(t, px) + pad * 2 + (lg + 10 if logo is not None else 0)
        self.rect((x, y, x + w, y + alto), fill=fill, radio=alto / 2, borde=borde, ancho=2)
        tx = x + pad
        if logo is not None:
            ic = logo.resize((self.r(lg), self.r(lg)), Image.LANCZOS)
            self.img.paste(ic, (self.r(x + 10), self.r(y + 8)), ic)
            tx = x + pad + lg + 4
        self.texto(tx, y + alto / 2, t, px, color, ancla="lm")
        return w

    def pegar(self, im, x, y):
        self.img.paste(im, (self.r(x), self.r(y)), im)


def _slug(t):
    s = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "jugador"


def nombre_archivo(h):
    linea = f"{h.linea:g}".replace(".", "_")
    return f"{_slug(h.nombre)}_{_slug(h.stat)}_{'mas' if h.lado == 'Más de' else 'menos'}_{linea}.png"


# ---------------------------------------------------------------------------------------------- imagen
def generar(h: Historia) -> bytes:
    """PNG de 1080 × 1920 con la estadística elegida."""
    L = _Lienzo()
    mas = h.lado == "Más de"
    cumple = h.pct >= 50
    col_pct = VERDE if cumple else ROJO
    L.fondo()

    foto, logo = _abrir(h.foto_url) if h.foto_url else None, _abrir(h.logo_url) if h.logo_url else None

    # --- marca (arriba, dentro de la zona segura de Instagram)
    ancho_marca = L.ancho("SCORELINE", 34)
    xm = W / 2 - (ancho_marca + 44) / 2
    L.d.polygon([(L.r(xm + dx), L.r(112 + dy)) for dx, dy in ((14, 0), (0, 18), (9, 18), (4, 32), (24, 10), (14, 10), (20, 0))],
                fill=(250, 204, 21, 255))
    L.texto(xm + 44, 128, "SCORELINE", 34, (199, 210, 254), ancla="lm")

    # --- escudo grande y muy tenue detrás de la foto
    if logo is not None:
        marca = logo.resize((L.r(640), L.r(640)), Image.LANCZOS)
        marca.putalpha(marca.getchannel("A").point(lambda a: int(a * 0.10)))
        L.pegar(marca, (W - 640) / 2, 170)

    # --- foto del jugador, con el borde inferior fundido con el fondo
    FY, FW = 170, 680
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
        cx, cy = W / 2, FY + 230
        L.d.ellipse([L.r(cx - 120), L.r(cy - 230), L.r(cx + 120), L.r(cy + 10)], fill=(255, 255, 255, 38))
        L.d.pieslice([L.r(cx - 260), L.r(cy + 40), L.r(cx + 260), L.r(cy + 520)], 180, 360, fill=(255, 255, 255, 38))
        y_nombre = FY + 470

    # --- nombre
    nombre = h.nombre.upper()
    px = L.ajustado(nombre, 960, 104)
    L.texto(W / 2, y_nombre + 50, nombre, px, ancla="mm")

    # --- chips: equipo · estadística · próximo rival
    y_chips = y_nombre + 100
    fichas = []
    if h.sigla:
        fichas.append((h.sigla, (255, 255, 255, 30), CLARO, logo))
    fichas.append((NOMBRES_LARGOS.get(h.stat, h.stat).upper(), (*VIOLETA, 255), (255, 255, 255), None))
    if h.proximo:
        fichas.append((f"PRÓXIMO {h.proximo.upper()}", (255, 255, 255, 30), CLARO, None))
    px_chip = 26
    ancho_total = sum(L.ancho(t, px_chip) + 44 + (px_chip * 1.9 - 16 + 14 if lg is not None else 0) for t, _, _, lg in fichas) + 14 * (len(fichas) - 1)
    x = (W - ancho_total) / 2
    for t, fondo, color, lg in fichas:
        x += L.pastilla(x, y_chips, t, px_chip, fondo, color, logo=lg) + 14

    # --- panel principal: lado + línea + porcentaje
    py0 = y_chips + 100
    py1 = py0 + 300
    L.rect((60, py0, W - 60, py1), fill=(255, 255, 255, 18), radio=36, borde=(165, 180, 252, 70), ancho=2)
    ok_lado = VERDE if mas else (251, 146, 60)
    L.pastilla(100, py0 + 26, h.lado.upper(), 30, (*ok_lado, 255), (6, 20, 12), pad=26)
    L.texto(100, py0 + 150, f"{h.linea:g}", L.ajustado(f"{h.linea:g}", 420, 160, 90), CLARO, ancla="lm")
    L.texto(100, py1 - 56, NOMBRES_LARGOS.get(h.stat, h.stat).upper(), 28, APAGADO, ancla="ls")
    # derecha: porcentaje
    L.texto(W - 100, py0 + 42, "FRECUENCIA", 24, APAGADO, ancla="rm")
    L.texto(W - 100, py0 + 140, f"{h.pct}%", 140, col_pct, ancla="rm")
    sub = f"{h.k} de {h.n_validos} · {h.etiqueta}" if h.etiqueta else f"{h.k} de {h.n_validos} partidos"
    L.texto(W - 100, py0 + 224, sub, 26, CLARO, negrita=False, ancla="rm")
    if h.sim is not None:
        L.texto(W - 100, py0 + 258, f"Simulación {round(h.sim)}%", 26, (196, 181, 253), ancla="rm")
    # medidor
    L.rect((100, py1 - 22, W - 100, py1 - 14), fill=(255, 255, 255, 30), radio=4)
    L.rect((100, py1 - 22, 100 + (W - 200) * max(min(h.pct, 100), 0) / 100, py1 - 14), fill=(*col_pct, 255), radio=4)

    # --- gráfico de barras
    cy0 = py1 + 36
    cy1 = cy0 + 370
    L.rect((60, cy0, W - 60, cy1), fill=(255, 255, 255, 14), radio=36, borde=(165, 180, 252, 45), ancho=2)
    n = len(h.valores)
    L.texto(100, cy0 + 40, f"SUS ÚLTIMOS {n} PARTIDOS", 24, APAGADO, ancla="lm")
    L.texto(W - 100, cy0 + 40, ("SUPERÓ" if mas else "QUEDÓ BAJO") + f" LA LÍNEA {h.k}/{h.n_validos}", 24, col_pct, ancla="rm")
    base = cy1 - (66 if h.rivales else 30)
    alto_plot = 190
    tope = max(max(h.valores or [0]), h.linea, 1) * 1.08
    x0, x1 = 96, W - 96 - 70           # a la derecha queda sitio para el chip de la línea
    hueco = (x1 - x0) / max(n, 1)
    bw = min(hueco * 0.66, 70)
    px_val = 26 if n <= 10 else (22 if n <= 15 else 18)
    px_riv = 19 if n <= 10 else (17 if n <= 15 else 15)
    # línea punteada y su chip
    yl = base - h.linea / tope * alto_plot
    xx = 84
    while xx < W - 84 - 74:
        L.d.line([L.r(xx), L.r(yl), L.r(min(xx + 14, W - 158)), L.r(yl)], fill=(250, 204, 21, 230), width=L.r(3))
        xx += 24
    L.pastilla(W - 84 - 74, yl - 22, f"{h.linea:g}", 24, (250, 204, 21, 255), (30, 20, 0), pad=12, alto=44)

    for i, (v, e) in enumerate(zip(h.valores, h.estados)):
        cx = x0 + hueco * (i + .5)
        alt = max(v / tope * alto_plot, 5)
        col = {"ok": VERDE, "push": (250, 204, 21)}.get(e, GRIS)
        L.rect((cx - bw / 2, base - alt, cx + bw / 2, base), fill=(*col, 255), radio=min(bw / 4, 12))
        L.d.text((L.r(cx), L.r(base - alt - 8)), f"{v:g}", font=L.fuente(px_val), fill=CLARO, anchor="ms",
                 stroke_width=L.r(4), stroke_fill=(30, 27, 75, 255))
        if h.rivales:
            r = str(h.rivales[i]).replace("vs ", "").replace("@ ", "@").strip()
            L.texto(cx, base + 12, r, px_riv, APAGADO, negrita=False, ancla="ma")
    # --- resumen
    if h.resumen:
        mu, med, mn, mx, _sd = h.resumen
        ty0 = cy1 + 30
        celdas = [("PROMEDIO", f"{mu:.1f}", (mu > h.linea) == mas and mu != h.linea), ("MEDIANA", f"{med:g}", None),
                  ("MÍNIMO", f"{mn:g}", None), ("MÁXIMO", f"{mx:g}", None)]
        tw = (W - 120 - 3 * 18) / 4
        for i, (et, val, fav) in enumerate(celdas):
            xa = 60 + i * (tw + 18)
            L.rect((xa, ty0, xa + tw, ty0 + 112), fill=(255, 255, 255, 18), radio=24, borde=(165, 180, 252, 45), ancho=2)
            L.texto(xa + tw / 2, ty0 + 30, et, 20, APAGADO, ancla="mm")
            L.texto(xa + tw / 2, ty0 + 72, val, 46, (VERDE if fav else ROJO if fav is False else CLARO), ancla="mm")
        pie = ty0 + 112 + 38
    else:
        pie = cy1 + 50
    L.texto(W / 2, pie, "Frecuencia histórica, no una predicción del partido", 22, (100, 116, 139), negrita=False, ancla="mm")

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
