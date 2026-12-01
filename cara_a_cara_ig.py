"""Imagen «Cara a cara» (1080 × 1920) del H2H entre dos jugadores, para historias de Instagram.

La usa nba_h2h_jugadores.py: junto al resumen aparece el botón «📸 Historia». Al pulsarlo se abre una ventana con la
imagen y el botón para descargarla.

Reutiliza el lienzo, la paleta, las fuentes y el logo de historia_ig.py, que debe estar en la misma carpeta.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import streamlit as st
from PIL import Image, ImageChops, ImageDraw

import historia_ig as hi

W, H, S = hi.W, hi.H, hi.S
VERDE, VERDE_A = hi.VERDE, hi.VERDE_A
CLARO, APAGADO, LILA, VIOLETA = hi.CLARO, hi.APAGADO, hi.LILA, hi.VIOLETA


@dataclass
class Duelo:
    """Todo lo que lleva la imagen (ya calculado por la pantalla de H2H, así coincide con lo que ves)."""
    nombre_a: str
    nombre_b: str
    n: int                                   # partidos analizados
    filas: list                              # [(etiqueta, promedio A, promedio B, ¿más alto es mejor?)]
    gana_a: int                              # partidos en que A anotó más puntos
    gana_b: int
    empates: int = 0
    equipo_a: str = ""                       # sigla («OKC»)
    equipo_b: str = ""
    foto_a: str = ""
    foto_b: str = ""
    logo_a: str = ""                         # escudo del equipo
    logo_b: str = ""
    modo: str = "Enfrentados"                # «Enfrentados» / «Compañeros» / «Todos»
    temporadas: str = ""                     # «2024-25, 2025-26»
    pts_a: float | None = None               # puntos por partido de cada uno
    pts_b: float | None = None
    nota: str = field(default="")            # frase extra opcional (récord juntos, victorias de cada equipo…)


def _ganador(va, vb, mas_es_mejor=True):
    """'a', 'b' o None (empate o dato faltante)."""
    if va is None or vb is None or va == vb:
        return None
    return "a" if (va > vb) == mas_es_mejor else "b"


def _fmt(v):
    if v is None:
        return "–"
    v = round(float(v), 1)
    return str(int(v)) if v.is_integer() else f"{v:.1f}"


def _foto(L, im, cx, y, ancho, alto):
    """Foto del jugador (o silueta si no hay) centrada en cx, pegada al borde inferior de su caja y con el pie fundido."""
    if im is None:
        im = Image.new("RGBA", (L.r(ancho), L.r(alto)), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        c = (255, 255, 255, 70)
        d.ellipse([L.r(ancho / 2 - 75), L.r(alto * .10), L.r(ancho / 2 + 75), L.r(alto * .10 + 150)], fill=c)
        d.ellipse([L.r(ancho / 2 - 150), L.r(alto * .10 + 175), L.r(ancho / 2 + 150), L.r(alto * .10 + 175 + 330)], fill=c)
        w, h = ancho, alto
    else:
        esc = min(ancho / im.width, alto / im.height)
        w, h = im.width * esc, im.height * esc
        im = im.resize((max(L.r(w), 1), max(L.r(h), 1)), Image.LANCZOS)
    ph = im.height
    col = Image.new("L", (1, ph))
    for yy in range(ph):                     # opaca hasta el 55 % y se desvanece hasta el borde inferior
        t = yy / max(ph - 1, 1)
        col.putpixel((0, yy), 255 if t < .55 else int(255 * max(0.0, 1 - (t - .55) / .45)))
    im.putalpha(ImageChops.multiply(im.getchannel("A"), col.resize(im.size)))
    L.pegar(im, cx - w / 2, y + (alto - h))


def generar(d: Duelo) -> bytes:
    """PNG de 1080 × 1920 con el cara a cara."""
    L = hi._Lienzo()
    L.fondo()

    # --- logo de la app, centrado arriba (igual que en las historias de una estadística)
    marca = hi._logo_marca()
    y_logo, alto_logo = 104, 0
    if marca is not None:
        ancho_logo = 330
        alto_logo = round(ancho_logo * marca.height / marca.width)
        m = marca.resize((L.r(ancho_logo), L.r(alto_logo)), Image.LANCZOS)
        L.pegar(m, (W - ancho_logo) / 2, y_logo)
    y = y_logo + alto_logo + 26 if marca is not None else 124

    # --- etiqueta «CARA A CARA · ENFRENTADOS»
    t_chip = f"CARA A CARA  ·  {d.modo.upper()}"
    w_chip = L.pastilla(0, 0, t_chip, 26, None, pad=28, alto=54, dibujar=False)
    L.pastilla((W - w_chip) / 2, y, t_chip, 26, (*VIOLETA, 255), (255, 255, 255, 255), pad=28, alto=54)
    y += 54 + 22

    # --- fotos, VS y nombres
    cx_a, cx_b, alto_f = 300, 780, 330
    for cx, url in ((cx_a, d.foto_a), (cx_b, d.foto_b)):
        _foto(L, hi._abrir(url) if url else None, cx, y, 440, alto_f)
    cy_vs = y + 175
    L.d.ellipse([L.r(540 - 54), L.r(cy_vs - 54 + 4), L.r(540 + 54), L.r(cy_vs + 54 + 4)], fill=(2, 6, 23, 90))
    L.d.ellipse([L.r(540 - 52), L.r(cy_vs - 52), L.r(540 + 52), L.r(cy_vs + 52)], fill=(*VIOLETA, 255),
                outline=(255, 255, 255, 90), width=L.r(3))
    L.texto(540, cy_vs + 2, "VS", 42, (255, 255, 255), ancla="mm")

    y_n = y + alto_f + 14
    px_nombre = min(L.ajustado(n_.upper(), 450, 40, 24) for n_ in (d.nombre_a, d.nombre_b))   # mismo tamaño para los dos
    for cx, nombre, eq, logo_url in ((cx_a, d.nombre_a, d.equipo_a, d.logo_a), (cx_b, d.nombre_b, d.equipo_b, d.logo_b)):
        L.texto(cx, y_n, nombre.upper(), px_nombre, CLARO, ancla="mt")
        if eq:
            lg = hi._abrir(logo_url) if logo_url else None
            w_p = L.pastilla(0, 0, eq, 24, None, logo=lg, dibujar=False)
            L.pastilla(cx - w_p / 2, y_n + 58, eq, 24, (255, 255, 255, 30), CLARO, logo=lg)
    y = y_n + 58 + 24 * 1.9 + 30

    # --- panel: ¿quién anota más?
    py0, py1 = y, y + 250
    L.rect((60, py0, W - 60, py1), fill=(255, 255, 255, 18), radio=36, borde=(165, 180, 252, 70), ancho=2)
    etq = f"ANOTA MÁS PUNTOS  ·  {d.n} PARTIDO{'S' if d.n != 1 else ''}"
    L.texto(540, py0 + 38, etq, L.ajustado(etq, W - 220, 24, 16), APAGADO, ancla="mm")
    col_a = VERDE if d.gana_a > d.gana_b else CLARO
    col_b = VERDE if d.gana_b > d.gana_a else CLARO
    L.texto(cx_a, py0 + 130, str(d.gana_a), 124, col_a, ancla="mm")
    L.texto(cx_b, py0 + 130, str(d.gana_b), 124, col_b, ancla="mm")
    L.texto(540, py0 + 128, "–", 80, APAGADO, ancla="mm")
    if d.pts_a is not None and d.pts_b is not None:
        L.texto(cx_a, py0 + 214, f"{_fmt(d.pts_a)} pts por partido", 24, APAGADO, negrita=False, ancla="mm")
        L.texto(cx_b, py0 + 214, f"{_fmt(d.pts_b)} pts por partido", 24, APAGADO, negrita=False, ancla="mm")
    if d.empates:
        L.texto(540, py0 + 214, f"{d.empates} empate{'s' if d.empates != 1 else ''}", 20, APAGADO, negrita=False, ancla="mm")
    y = py1 + 26

    # --- tabla de promedios: barras que crecen desde el centro, la mejor en verde
    filas = d.filas
    limite = H - 70 - 90                                          # deja sitio al pie de la tarjeta
    pie_alto = 62 if (d.nota or d.temporadas) else 20
    disp = limite - pie_alto - y - 78
    alto_fila = max(48, min(80, disp / max(len(filas), 1)))
    ty1 = y + 78 + alto_fila * len(filas) + 10
    L.rect((60, y, W - 60, ty1), fill=(255, 255, 255, 14), radio=36, borde=(165, 180, 252, 45), ancho=2)
    L.texto(540, y + 40, "PROMEDIOS EN ESTOS PARTIDOS", 24, APAGADO, ancla="mm")
    ry = y + 70
    largo_max = 330
    for etiqueta, va, vb, mejor in filas:
        g = _ganador(va, vb, mejor)
        mx = max(abs(va or 0), abs(vb or 0)) or 1
        L.texto(540, ry + 14, etiqueta.upper(), 20, APAGADO, negrita=False, ancla="mm")
        by0, by1 = ry + 30, ry + 30 + min(30, alto_fila - 40)
        for lado, v in (("a", va), ("b", vb)):
            if v is None:
                continue
            largo = max(abs(v) / mx * largo_max, 8)
            caja = (530 - largo, by0, 530, by1) if lado == "a" else (550, by0, 550 + largo, by1)
            if g == lado:
                # el extremo exterior de la barra es el más claro
                L.grad_rect(caja, *((VERDE, VERDE_A) if lado == "a" else (VERDE_A, VERDE)), 10, vertical=False)
            elif g is None:
                L.rect(caja, fill=(*LILA, 150), radio=10)
            else:
                L.rect(caja, fill=(255, 255, 255, 60), radio=10)
        py = (by0 + by1) / 2
        L.texto(100, py, _fmt(va), 32, VERDE if g == "a" else CLARO, ancla="lm")
        L.texto(W - 100, py, _fmt(vb), 32, VERDE if g == "b" else CLARO, ancla="rm")
        ry += alto_fila
    y = ty1 + 30

    # --- pie
    if d.nota:
        L.texto(540, y, d.nota, L.ajustado(d.nota, W - 160, 22, 15), CLARO, negrita=False, ancla="mm")
        y += 30
    if d.temporadas:
        L.texto(540, y, f"Temporadas {d.temporadas} · partidos que jugaron los dos", 20, (120, 134, 165), negrita=False, ancla="mm")

    salida = L.img.resize((W, H), Image.LANCZOS)
    buf = io.BytesIO()
    salida.save(buf, "PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------- botón y ventana
def nombre_archivo(d: Duelo) -> str:
    return f"cara_a_cara_{hi._slug(d.nombre_a)}_vs_{hi._slug(d.nombre_b)}.png"


def _contenido(key, png, archivo, d):
    c_img, c_acc = st.columns([1, 1.15], gap="large")
    with c_img:
        st.image(png, width=300)
    with c_acc:
        st.markdown(f"**{d.nombre_a} vs {d.nombre_b}**  \n{d.modo} · {d.n} partidos")
        st.caption("Formato 1080 × 1920 (9:16), listo para subir a historias. El contenido importante queda dentro de la "
                   "zona segura de Instagram.")
        st.download_button("⬇️ Descargar imagen (PNG)", png, file_name=archivo, mime="image/png", key=f"{key}_ig_dl",
                           type="primary", use_container_width=True)


def boton(key, d: Duelo):
    """Botón «📸 Historia» del cara a cara: crea la imagen y la muestra en una ventana con su botón de descarga."""
    if not st.button("📸 Historia", key=f"{key}_ig", use_container_width=True,
                     help="Crea una imagen vertical (1080 × 1920) de este cara a cara para subir a historias de Instagram."):
        return
    try:
        with st.spinner("Creando la imagen…"):
            png = generar(d)
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo crear la imagen ({type(e).__name__}: {e}).")
        return
    archivo = nombre_archivo(d)
    if hi._dialogo:
        hi._dialogo("📸 Historia de Instagram", width="large")(_contenido)(key, png, archivo, d)
    else:   # Streamlit antiguo sin diálogos: se muestra debajo
        _contenido(key, png, archivo, d)
