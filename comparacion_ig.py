"""Imagen «Comparación» (1080 × 1920) de la tabla partido a partido de Jugadores, para historias de Instagram.

La usa nba_jugadores.py: junto a «Abrir tabla en grande» y dentro de esa ventana aparece el botón «📸 Historia».
Muestra los mismos números que las tarjetas (PROMEDIO · MEJOR · GANA) y las filas de la tabla, de 2 a 4 jugadores.

Reutiliza el lienzo, la paleta, las fuentes y el logo de historia_ig.py, que debe estar en la misma carpeta.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import streamlit as st
from PIL import Image, ImageChops, ImageDraw

import historia_ig as hi

W, H = hi.W, hi.H
VERDE, VERDE_A = hi.VERDE, hi.VERDE_A
CLARO, APAGADO, LILA, VIOLETA = hi.CLARO, hi.APAGADO, hi.LILA, hi.VIOLETA

_MAX_FILAS = 10                      # filas que caben en la imagen (las más recientes)


@dataclass
class Jugador:
    nombre: str
    equipo: str = ""                 # sigla («OKC»)
    foto: str = ""
    logo: str = ""                   # escudo del equipo
    prom: float | None = None
    mejor: float | None = None
    gana: int = 0                    # filas (partidos comparados) que gana
    color: str = "#6366f1"           # color del jugador en la app (hex)


@dataclass
class Comparacion:
    stat: str                        # «Puntos»
    jugadores: list                  # lista de Jugador (2 a 4)
    filas: list                      # por fila (partido 1 = el último): [(valor o None, «28 nov»), …] uno por jugador
    total_filas: int                 # filas totales de la tabla (puede ser mayor que las que se dibujan)
    mas_es_mejor: bool = True
    sufijo: str = ""                 # «%» en las estadísticas de porcentaje
    ventana: str = ""                # «Últimos 10 partidos»
    filtro: str = ""                 # «vs TOR · Jugando juntos»…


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


def _rgb(hexa):
    hexa = hexa.lstrip("#")
    return tuple(int(hexa[i:i + 2], 16) for i in (0, 2, 4))


def _v(v, sufijo):
    """Valor entero de una celda, como en la tabla de la app."""
    return "–" if v is None else f"{int(round(v))}{sufijo}"


def _p(v, sufijo):
    """Promedio con un decimal (sin .0)."""
    return "–" if v is None else f"{_fmt(v)}{sufijo}"


def generar(c: Comparacion) -> bytes:
    """PNG de 1080 × 1920 con la comparación."""
    L = hi._Lienzo()
    L.fondo()
    js = c.jugadores
    n = len(js)

    # --- logo de la app y etiqueta «COMPARACIÓN · PUNTOS»
    marca = hi._logo_marca()
    y_logo, alto_logo = 104, 0
    if marca is not None:
        ancho_logo = 330
        alto_logo = round(ancho_logo * marca.height / marca.width)
        m = marca.resize((L.r(ancho_logo), L.r(alto_logo)), Image.LANCZOS)
        L.pegar(m, (W - ancho_logo) / 2, y_logo)
    y = y_logo + alto_logo + 26 if marca is not None else 124
    t_chip = f"COMPARACIÓN  ·  {c.stat.upper()}"
    px_chip = L.ajustado(t_chip, W - 200, 26, 18)
    w_chip = L.pastilla(0, 0, t_chip, px_chip, None, pad=28, alto=54, dibujar=False)
    L.pastilla((W - w_chip) / 2, y, t_chip, px_chip, (*VIOLETA, 255), (255, 255, 255, 255), pad=28, alto=54)
    y += 54 + 14
    sub = " · ".join(t for t in (c.ventana, c.filtro) if t)
    if sub:
        L.texto(W / 2, y + 14, sub, L.ajustado(sub, W - 180, 22, 15), APAGADO, negrita=False, ancla="mm")
    y += 38

    # --- jugadores: foto, nombre, equipo, y tarjeta con PROMEDIO · MEJOR · GANA
    ancho_col = (W - 120) / n
    centros = [60 + ancho_col * (i + .5) for i in range(n)]
    ancho_f = min(440.0, ancho_col - 24)
    alto_f = 280 if n == 2 else 200
    for cx, j in zip(centros, js):
        _foto(L, hi._abrir(j.foto) if j.foto else None, cx, y, ancho_f, alto_f)
    if n == 2:
        cy_vs = y + alto_f * .55
        L.d.ellipse([L.r(540 - 46), L.r(cy_vs - 46 + 4), L.r(540 + 46), L.r(cy_vs + 46 + 4)], fill=(2, 6, 23, 90))
        L.d.ellipse([L.r(540 - 44), L.r(cy_vs - 44), L.r(540 + 44), L.r(cy_vs + 44)], fill=(*VIOLETA, 255),
                    outline=(255, 255, 255, 90), width=L.r(3))
        L.texto(540, cy_vs + 2, "VS", 36, (255, 255, 255), ancla="mm")
    y_n = y + alto_f + 12
    px_nombre = min(L.ajustado(j.nombre.upper(), ancho_col - 24, 38 if n == 2 else 28, 18) for j in js)
    topes = [g for g in (j.gana for j in js)]
    lider = topes.index(max(topes)) if max(topes) > 0 and topes.count(max(topes)) == 1 else None
    for i, (cx, j) in enumerate(zip(centros, js)):
        L.texto(cx, y_n, j.nombre.upper(), px_nombre, CLARO, ancla="mt")
        fila_p = []
        if j.equipo:
            lg = hi._abrir(j.logo) if j.logo else None
            fila_p.append((j.equipo, (255, 255, 255, 30), CLARO, lg))
        if lider == i:
            fila_p.append(("LÍDER", (*VERDE, 255), (6, 20, 12), None))
        px_p = 22 if n == 2 else 18
        ws = [L.pastilla(0, 0, t, px_p, None, logo=lg_, dibujar=False) for t, _, _, lg_ in fila_p]
        x = cx - (sum(ws) + 12 * (len(ws) - 1)) / 2
        for (t, fondo, color, lg_), w_ in zip(fila_p, ws):
            L.pastilla(x, y_n + 52 if n == 2 else y_n + 40, t, px_p, fondo, color, logo=lg_)
            x += w_ + 12
    y = y_n + (52 if n == 2 else 40) + px_p * 1.9 + 22

    # tarjetas de números
    alto_k = 116
    for cx, j in zip(centros, js):
        x0, x1 = cx - ancho_col / 2 + 8, cx + ancho_col / 2 - 8
        col = _rgb(j.color)
        L.rect((x0, y, x1, y + alto_k), fill=(255, 255, 255, 18), radio=26, borde=(*col, 150), ancho=2)
        cw = (x1 - x0) / 3
        celdas = (("PROMEDIO", _p(j.prom, c.sufijo), col), ("MEJOR", _v(j.mejor, c.sufijo), CLARO),
                  ("GANA", f"{j.gana}", CLARO))
        for k, (et, val, colv) in enumerate(celdas):
            cxk = x0 + cw * (k + .5)
            L.texto(cxk, y + 28, et, 15 if n == 2 else 12, APAGADO, ancla="mm")
            px_v = 44 if n == 2 else 30
            if et == "GANA":
                tot = f"/{c.total_filas}"
                wv, wt = L.ancho(val, px_v), L.ancho(tot, px_v * .5, False)
                xa = cxk - (wv + wt) / 2
                L.texto(xa, y + 78, val, px_v, colv, ancla="lm")
                L.texto(xa + wv + 2, y + 84, tot, px_v * .5, APAGADO, negrita=False, ancla="lm")
            else:
                L.texto(cxk, y + 78, val, L.ajustado(val, cw - 8, px_v, 18), colv, ancla="mm")
    y += alto_k + 26

    # --- tabla de filas: la mejor de cada fila en verde, empates en lila, el resto apagado
    filas = c.filas[:_MAX_FILAS]
    limite = H - 70 - 100
    disp = limite - y - 78 - 10
    alto_fila = max(44, min(70, disp / max(len(filas), 1)))
    ty1 = y + 78 + alto_fila * len(filas) + 10
    L.rect((60, y, W - 60, ty1), fill=(255, 255, 255, 14), radio=36, borde=(165, 180, 252, 45), ancho=2)
    titulo = f"PARTIDO A PARTIDO · {c.stat.upper()}"
    L.texto(540, y + 38, titulo, L.ajustado(titulo, W - 200, 24, 16), APAGADO, ancla="mm")
    todos = [v for f in filas for v, _ in f if v is not None]
    tope = max(todos + [1])
    ry = y + 66
    dibuja_fecha = alto_fila >= 56
    for k, fila in enumerate(filas):
        valores = [v for v, _ in fila]
        validos = [v for v in valores if v is not None]
        mejor = (max(validos) if c.mas_es_mejor else min(validos)) if len(validos) > 1 else None
        empate = mejor is not None and validos.count(mejor) > 1
        cy = ry + alto_fila / 2
        alto_b = min(26, alto_fila - 22)

        def _estado(v):
            if mejor is None or v is None:
                return None
            return "e" if (empate and v == mejor) else ("w" if v == mejor else "p")

        def _barra(caja, est, col_j, hacia_derecha):
            if est == "w":   # el extremo exterior de la barra es el más claro
                L.grad_rect(caja, *((VERDE, VERDE_A) if hacia_derecha is False else (VERDE_A, VERDE)), 9, vertical=False)
            elif est == "e":
                L.rect(caja, fill=(*LILA, 150), radio=9)
            else:
                L.rect(caja, fill=(*col_j, 120) if mejor is None else (255, 255, 255, 60), radio=9)

        if n == 2:
            largo_max = 290
            L.texto(540, cy, str(k + 1), 17, APAGADO, ancla="mm")
            for lado, (v, fecha), j in (("a", fila[0], js[0]), ("b", fila[1], js[1])):
                if v is None:
                    continue
                largo = max(abs(v) / tope * largo_max, 8)
                caja = (508 - largo, cy - alto_b / 2, 508, cy + alto_b / 2) if lado == "a" else \
                       (572, cy - alto_b / 2, 572 + largo, cy + alto_b / 2)
                _barra(caja, _estado(v), _rgb(j.color), lado == "b")
            for lado, (v, fecha) in (("a", fila[0]), ("b", fila[1])):
                est = _estado(v)
                colv = VERDE if est == "w" else CLARO
                x = 100 if lado == "a" else W - 100
                anc = "lm" if lado == "a" else "rm"
                yv = cy - (9 if (dibuja_fecha and fecha) else 0)
                L.texto(x, yv, _v(v, c.sufijo), 30, colv, ancla=anc)
                if dibuja_fecha and fecha:
                    L.texto(x, cy + 18, fecha, 15, APAGADO, negrita=False, ancla=anc)
        else:
            x_ini, x_fin = 130, W - 90
            ancho_c = (x_fin - x_ini) / n
            L.texto(92, cy, str(k + 1), 16, APAGADO, ancla="mm")
            for i, ((v, fecha), j) in enumerate(zip(fila, js)):
                if v is None:
                    continue
                xa = x_ini + ancho_c * i + 6
                largo_max = ancho_c - 12 - 52
                largo = max(abs(v) / tope * largo_max, 8)
                _barra((xa, cy - alto_b / 2, xa + largo, cy + alto_b / 2), _estado(v), _rgb(j.color), True)
                L.texto(xa + largo + 8, cy, _v(v, c.sufijo), 22, VERDE if _estado(v) == "w" else CLARO, ancla="lm")
        ry += alto_fila
    y = ty1 + 28

    # --- pie
    leyenda = "Fila 1 = último partido · verde = mejor de la fila · lila = empate"
    L.texto(540, y, leyenda, L.ajustado(leyenda, W - 160, 20, 14), (120, 134, 165), negrita=False, ancla="mm")
    if c.total_filas > len(filas):
        L.texto(540, y + 28, f"Se muestran los {len(filas)} más recientes de {c.total_filas} partidos", 18,
                (120, 134, 165), negrita=False, ancla="mm")

    salida = L.img.resize((W, H), Image.LANCZOS)
    buf = io.BytesIO()
    salida.save(buf, "PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------- botón y ventana
def nombre_archivo(c: Comparacion) -> str:
    nombres = "_vs_".join(hi._slug(j.nombre) for j in c.jugadores)
    return f"comparacion_{hi._slug(c.stat)}_{nombres}.png"


def _contenido(key, png, archivo, c):
    c_img, c_acc = st.columns([1, 1.15], gap="large")
    with c_img:
        st.image(png, width=300)
    with c_acc:
        st.markdown(f"**{' vs '.join(j.nombre for j in c.jugadores)}**  \n{c.stat} · {c.ventana}")
        st.caption("Formato 1080 × 1920 (9:16), listo para subir a historias. El contenido importante queda dentro de la "
                   "zona segura de Instagram.")
        st.download_button("⬇️ Descargar imagen (PNG)", png, file_name=archivo, mime="image/png", key=f"{key}_ig_dl",
                           type="primary", use_container_width=True)


def boton(key, c: Comparacion, en_ventana=False):
    """Botón «📸 Historia» de la comparación.

    En la pantalla principal abre una ventana con la imagen. Dentro de la ventana de la tabla grande (`en_ventana=True`)
    no se puede abrir otra ventana encima, así que la imagen se muestra ahí mismo, debajo del botón."""
    flag = f"{key}_ig_on"
    if en_ventana:
        if st.button("📸 Historia", key=f"{key}_ig", use_container_width=True,
                     help="Crea una imagen vertical (1080 × 1920) de esta comparación para subir a historias de Instagram."):
            st.session_state[flag] = True
        if not st.session_state.get(flag):
            return
        try:
            with st.spinner("Creando la imagen…"):
                png = generar(c)
        except Exception as e:  # noqa: BLE001
            st.session_state[flag] = False
            st.error(f"No se pudo crear la imagen ({type(e).__name__}: {e}).")
            return
        _contenido(key, png, nombre_archivo(c), c)
        if st.button("Ocultar imagen", key=f"{key}_ig_off"):
            st.session_state[flag] = False
            try:
                st.rerun(scope="fragment")     # solo se vuelve a dibujar la ventana, no se cierra
            except TypeError:                  # Streamlit antiguo sin «scope»
                st.rerun()
        return
    if not st.button("📸 Historia", key=f"{key}_ig", use_container_width=True,
                     help="Crea una imagen vertical (1080 × 1920) de esta comparación para subir a historias de Instagram."):
        return
    try:
        with st.spinner("Creando la imagen…"):
            png = generar(c)
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo crear la imagen ({type(e).__name__}: {e}).")
        return
    archivo = nombre_archivo(c)
    if hi._dialogo:
        hi._dialogo("📸 Historia de Instagram", width="large")(_contenido)(key, png, archivo, c)
    else:   # Streamlit antiguo sin diálogos: se muestra debajo
        _contenido(key, png, archivo, c)
