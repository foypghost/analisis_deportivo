"""Video de análisis: escribes la jugada (handicap, total...) y la explicación, y la app arma un video profesional en MP4.

Cómo funciona
  · Cada escena (portada del partido, selecciones, explicación punto por punto, resumen) se dibuja fotograma a fotograma con
    Pillow (que ya viene con Streamlit) y se codifica con ffmpeg a 1080 px, 30 fps, H.264 (se ve bien en WhatsApp,
    Instagram, TikTok y Telegram).
  · Opcional: narración con voz. Si está instalado `edge-tts` (o `gTTS`) la explicación se lee en voz alta y cada escena dura lo
    que dura su audio. Sin ellos el video sale mudo, con el texto en pantalla.

Requisitos
  · ffmpeg: o bien instalado en el sistema, o bien `pip install imageio-ffmpeg` (trae su propio ffmpeg).
  · Narración (opcional): `pip install edge-tts`  (voces neuronales, necesita internet)  o  `pip install gTTS`.

Uso desde Streamlit:   video_analisis.render()
Uso sin Streamlit:     video_analisis.crear_video(datos, narrar=False)   (ver el formato de `datos` en `_Ctx`)
"""
from __future__ import annotations

import asyncio
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
import zlib
from functools import lru_cache
from pathlib import Path

import pandas as pd
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

try:  # Streamlit solo hace falta para la pantalla; el render funciona sin él
    import streamlit as st
except Exception:  # noqa: BLE001
    st = None

FPS = 30
_AQUI = Path(__file__).resolve().parent

FORMATOS = {
    "Vertical 9:16 · Reels, TikTok, estados": (1080, 1920),
    "Vertical 4:5 · Instagram, Telegram": (1080, 1350),
}

C = dict(fondo=(11, 15, 32), panel=(20, 26, 51), panel2=(27, 34, 68), activo=(34, 43, 92), linea=(44, 54, 100),
         texto=(238, 240, 248), suave=(143, 151, 184), cuerpo=(201, 206, 230), azul=(58, 155, 232), lila=(124, 134, 216),
         verde=(95, 216, 164), ambar=(242, 193, 78), rojo=(240, 101, 122), naranja=(242, 112, 74))

MERCADOS = {"Handicap": C["lila"], "Total": C["ambar"], "Moneyline": C["verde"], "Jugador": C["azul"], "Otro": C["suave"]}

VOCES = {"Hombre · Chile": "es-CL-LorenzoNeural", "Mujer · Chile": "es-CL-CatalinaNeural",
         "Hombre · México": "es-MX-JorgeNeural", "Mujer · México": "es-MX-DaliaNeural",
         "Hombre · España": "es-ES-AlvaroNeural"}

# ----------------------------------------------------------------------------------------------------------------------
# Fuentes y piezas de dibujo (todas con caché: un fotograma solo pega capas ya dibujadas)
# ----------------------------------------------------------------------------------------------------------------------
_FUENTES = {
    400: ["fuentes/Inter-Regular.ttf", "/usr/share/fonts/opentype/inter/Inter-Regular.otf", "segoeui.ttf", "arial.ttf",
          "DejaVuSans.ttf", "/System/Library/Fonts/Helvetica.ttc"],
    600: ["fuentes/Inter-SemiBold.ttf", "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf", "seguisb.ttf", "arialbd.ttf",
          "DejaVuSans-Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"],
    800: ["fuentes/Inter-ExtraBold.ttf", "/usr/share/fonts/opentype/inter/Inter-ExtraBold.otf", "seguibl.ttf", "segoeuib.ttf",
          "arialbd.ttf", "DejaVuSans-Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"],
}


@lru_cache(maxsize=64)
def _f(peso, px):
    for cand in _FUENTES[peso]:
        ruta = cand if os.path.isabs(cand) else str(_AQUI / cand)
        for r in (ruta, cand):
            try:
                return ImageFont.truetype(r, px)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=px)
    except TypeError:  # Pillow antiguo
        return ImageFont.load_default()


def _ancho(s, peso, px, track=0):
    f = _f(peso, px)
    return f.getlength(s) + (track * len(s) if track else 0)


@lru_cache(maxsize=2000)
def _txt(s, peso, px, fill, track=0):
    """Capa RGBA con el texto. El fondo transparente lleva el color del texto: así los bordes no salen oscuros."""
    f = _f(peso, px)
    asc, desc = f.getmetrics()
    w, h = int(math.ceil(_ancho(s, peso, px, track))) + 8, asc + desc + 8
    im = Image.new("RGBA", (w, h), tuple(fill[:3]) + (0,))
    d = ImageDraw.Draw(im)
    if track:
        x = 4
        for ch in s:
            d.text((x, 4), ch, font=f, fill=fill)
            x += f.getlength(ch) + track
    else:
        d.text((4, 4), s, font=f, fill=fill)
    return im


def _wrap(s, peso, px, ancho, max_lineas=None):
    pal, lineas, act = str(s).split(), [], ""
    for p in pal:
        t = f"{act} {p}".strip()
        if _ancho(t, peso, px) > ancho and act:
            lineas.append(act)
            act = p
        else:
            act = t
    if act:
        lineas.append(act)
    if max_lineas and len(lineas) > max_lineas:
        lineas = lineas[:max_lineas]
        lineas[-1] = lineas[-1].rstrip(",.;:") + "…"
    return lineas


def _pega(im, capa, x, y, a=1.0, h="l", v="t"):
    if a <= 0.01:
        return
    w, hh = capa.size
    x -= w / 2 if h == "m" else (w if h == "r" else 0)
    y -= hh / 2 if v == "m" else (hh if v == "b" else 0)
    if a < 0.995:
        lut = [int(i * a) for i in range(256)]
        capa = capa.copy()
        capa.putalpha(capa.getchannel("A").point(lut))
    im.paste(capa, (int(round(x)), int(round(y))), capa)


def _pega_base(im, s, peso, px, fill, x, ybase, a=1.0, h="l", track=0):
    """Pega texto alineando la línea base en `ybase` (para poner dos tamaños distintos en la misma línea)."""
    asc = _f(peso, px).getmetrics()[0]
    _pega(im, _txt(s, peso, px, fill, track), x, ybase - asc - 4, a, h, "t")


@lru_cache(maxsize=256)
def _card(w, h, r, fill, borde=None, bw=2, barra=None, bar_w=10):
    S = 2
    m = Image.new("L", (w * S, h * S), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w * S - 1, h * S - 1], r * S, fill=255)
    capa = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    capa.paste(Image.new("RGBA", (w * S, h * S), tuple(fill)), (0, 0), m)
    if borde:
        ImageDraw.Draw(capa).rounded_rectangle([0, 0, w * S - 1, h * S - 1], r * S, outline=tuple(borde), width=bw * S)
    if barra:
        bm = Image.new("L", (w * S, h * S), 0)
        ImageDraw.Draw(bm).rectangle([0, 0, bar_w * S, h * S], fill=255)
        capa.paste(Image.new("RGBA", (w * S, h * S), tuple(barra) + (255,)), (0, 0), ImageChops.multiply(bm, m))
    return capa.resize((w, h), Image.LANCZOS)


@lru_cache(maxsize=64)
def _sombra(w, h, r):
    pad = 40
    m = Image.new("L", (w + 2 * pad, h + 2 * pad), 0)
    ImageDraw.Draw(m).rounded_rectangle([pad, pad + 14, pad + w, pad + h + 14], r, fill=120)
    m = m.filter(ImageFilter.GaussianBlur(18))
    capa = Image.new("RGBA", m.size, (0, 0, 0, 0))
    capa.putalpha(m)
    return capa


def _tarjeta(im, x, y, w, h, a=1.0, r=28, fill=None, borde=None, barra=None):
    _pega(im, _sombra(w, h, r), x - 40, y - 40, a)
    _pega(im, _card(w, h, r, tuple(fill or C["panel2"]) + (255,), tuple(borde or C["linea"]) + (255,), 2,
                    tuple(barra) if barra else None), x, y, a)


@lru_cache(maxsize=128)
def _pill(texto, color, px=24, pad_x=24, pad_y=11, track=3, lleno=False):
    t = _txt(texto, 800, px, tuple(color) if not lleno else (11, 15, 32), track)
    w, h = t.width + 2 * pad_x - 8, t.height + 2 * pad_y - 8
    fondo = tuple(color) + (255,) if lleno else tuple(color) + (46,)
    capa = _card(w, h, h // 2, fondo, None if lleno else tuple(color) + (170,), 2)
    capa = capa.copy()
    capa.alpha_composite(t, ((w - t.width) // 2, (h - t.height) // 2))
    return capa


@lru_cache(maxsize=16)
def _estrella(tam, llena, color):
    S = 4
    N = tam * S
    c = N / 2
    pts = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        rad = N * 0.48 if i % 2 == 0 else N * 0.20
        pts.append((c + rad * math.cos(ang), c + rad * math.sin(ang) + N * 0.02))
    capa = Image.new("RGBA", (N, N), tuple(color) + (0,))
    d = ImageDraw.Draw(capa)
    if llena:
        d.polygon(pts, fill=tuple(color) + (255,))
    else:
        d.polygon(pts, outline=tuple(color) + (150,), width=S * 2)
    return capa.resize((tam, tam), Image.LANCZOS)


def _insignia(tam, color, logo, ini):
    """Escudo circular blanco con anillo del color del equipo y un halo suave detrás."""
    S = 3
    N = tam * S
    capa = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    d.ellipse([0, 0, N - 1, N - 1], fill=tuple(color) + (255,))
    m = int(N * 0.045)
    d.ellipse([m, m, N - 1 - m, N - 1 - m], fill=(246, 247, 252, 255))
    ok = False
    if logo:
        try:
            img = Image.open(io.BytesIO(logo)).convert("RGBA")
            img.thumbnail((int(N * 0.62), int(N * 0.62)), Image.LANCZOS)
            capa.alpha_composite(img, ((N - img.width) // 2, (N - img.height) // 2))
            ok = True
        except Exception:  # noqa: BLE001
            ok = False
    if not ok:
        f = _f(800, int(tam * 0.36 * S))
        d.text((N / 2, N / 2), ini[:3], font=f, fill=tuple(color) + (255,), anchor="mm")
    capa = capa.resize((tam, tam), Image.LANCZOS)
    pad = tam // 3
    halo = Image.new("L", (tam + 2 * pad, tam + 2 * pad), 0)
    ImageDraw.Draw(halo).ellipse([pad, pad, pad + tam, pad + tam], fill=110)
    halo = halo.filter(ImageFilter.GaussianBlur(pad * 0.55))
    out = Image.new("RGBA", halo.size, tuple(color) + (0,))
    out.putalpha(halo)
    out.alpha_composite(capa, (pad, pad))
    return out


def _escala(capa, k):
    if abs(k - 1) < 0.01:
        return capa
    return capa.resize((max(1, int(capa.width * k)), max(1, int(capa.height * k))), Image.BILINEAR)


# ----------------------------------------------------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------------------------------------------------
def _cl(x):
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def _out(k):
    return 1 - (1 - _cl(k)) ** 3


def _back(k):
    k = _cl(k)
    c1 = 1.70158
    return 1 + (c1 + 1) * (k - 1) ** 3 + c1 * (k - 1) ** 2


def _ent(t, t0, d=0.5):
    return _cl((t - t0) / d)


def _norm(s):
    return " ".join(unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().split())


def _hex(c, defecto=(79, 70, 229)):
    if isinstance(c, (tuple, list)) and len(c) >= 3:
        return tuple(int(v) for v in c[:3])
    s = str(c or "").lstrip("#")
    try:
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return defecto


def _vivo(c):
    """Los colores muy oscuros (negro, azul marino) no se ven sobre fondo oscuro: se aclaran."""
    lum = 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
    if lum < 80:
        k = 0.5 if lum < 40 else 0.35
        return tuple(int(v + (255 - v) * k) for v in c)
    return tuple(c)


def _mezcla(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _num_anim(texto, k):
    """'+215.5' con k=0.5 -> '+107.8'. Con k>=1 devuelve el texto tal cual (sin tocar el formato que escribiste)."""
    if k >= 1:
        return texto
    m = re.search(r"(\d+)([.,](\d+))?", texto)
    if not m:
        return texto
    dec = len(m.group(3) or "")
    sep = "," if "," in m.group(0) else "."
    v = float(m.group(0).replace(",", ".")) * k
    return texto[:m.start()] + f"{v:.{dec}f}".replace(".", sep) + texto[m.end():]


def _hablar(s):
    """Prepara '+215.5' o '-4.5' para que la voz lo lea bien."""
    s = str(s)
    s = re.sub(r"(?<![\w])\+\s*", "más ", s)
    s = re.sub(r"(?<![\w])[-−–]\s*", "menos ", s)
    s = re.sub(r"(\d)[.,](\d)", r"\1 punto \2", s)
    return s.replace("pts", "puntos")


def partir_explicacion(txt):
    """Divide la explicación en puntos: uno por línea (con o sin guion/número). Un párrafo se parte por oraciones."""
    lineas = [re.sub(r"^\s*(?:[-•*·–]|\d+[.)])\s*", "", l).strip() for l in str(txt or "").splitlines()]
    lineas = [l for l in lineas if l]
    if len(lineas) == 1:
        oraciones = [s.strip() for s in re.split(r"(?<=[.!?])\s+", lineas[0]) if s.strip()]
        grupos = []
        for s in oraciones:
            if grupos and len(grupos[-1]) + len(s) < 150:
                grupos[-1] += " " + s
            else:
                grupos.append(s)
        lineas = grupos or lineas
    return lineas[:12]


# ----------------------------------------------------------------------------------------------------------------------
# Contexto del video: tamaño, equipos, selecciones y fondo
# ----------------------------------------------------------------------------------------------------------------------
class _Ctx:
    """`datos`: titulo, detalle, visita / local ({nombre, abbr, color, logo(bytes)} o None), picks
    [{mercado, seleccion, linea, cuota}], explicacion (texto), confianza (0-5), firma, formato (ancho, alto)."""

    def __init__(self, d):
        self.W, self.H = d.get("formato") or (1080, 1920)
        self.P = 72
        self.vis, self.loc = self._equipo(d.get("visita")), self._equipo(d.get("local"))
        self.titulo = (d.get("titulo") or "").strip()
        self.detalle = (d.get("detalle") or "").strip()
        self.picks = [dict(mercado=p.get("mercado") or "Otro", seleccion=str(p.get("seleccion") or "").strip(),
                           linea=str(p.get("linea") or "").strip(), cuota=str(p.get("cuota") or "").strip())
                      for p in d.get("picks", []) if str(p.get("seleccion") or "").strip() or str(p.get("linea") or "").strip()][:4]
        self.puntos = partir_explicacion(d.get("explicacion"))
        self.confianza = int(d.get("confianza") or 0)
        self.firma = (d.get("firma") or "").strip()
        self.total = 1.0
        self._insignias = {}
        ca = self.vis["color"] if self.vis else C["lila"]
        cb = self.loc["color"] if self.loc else C["naranja"]
        self.acento = C["lila"]
        self.pad = 120
        self.fondo = self._fondo(ca, cb)

    @staticmethod
    def _equipo(e):
        if not e or not e.get("nombre"):
            return None
        return dict(nombre=e["nombre"], abbr=e.get("abbr") or e["nombre"][:3].upper(), logo=e.get("logo"),
                    color=_vivo(_hex(e.get("color"))))

    def _fondo(self, ca, cb):
        bw, bh = self.W + self.pad, self.H + self.pad
        base = Image.new("RGB", (bw, bh), C["fondo"])
        g = Image.linear_gradient("L").resize((bw, bh))
        base.paste(Image.new("RGB", (bw, bh), (24, 30, 64)), (0, 0), g.point(lambda v: int(v * 0.6)))

        def glow(cx, cy, rad, col, alfa):
            pq = 4
            m = Image.new("L", (bw // pq, bh // pq), 0)
            ImageDraw.Draw(m).ellipse([(cx - rad) / pq, (cy - rad) / pq, (cx + rad) / pq, (cy + rad) / pq], fill=alfa)
            m = m.filter(ImageFilter.GaussianBlur(rad / pq * 0.5)).resize((bw, bh), Image.BILINEAR)
            base.paste(Image.new("RGB", (bw, bh), col), (0, 0), m)

        glow(bw * 0.05, bh * 0.10, bw * 0.75, ca, 105)
        glow(bw * 0.97, bh * 0.92, bw * 0.75, cb, 95)
        # rejilla diagonal muy tenue (recuerda las líneas de una cancha)
        ov = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        for x in range(-bh, bw, 96):
            d.line([(x, bh), (x + bh, 0)], fill=(255, 255, 255, 9), width=2)
        base = Image.alpha_composite(base.convert("RGBA"), ov).convert("RGB")
        # viñeta
        vm = Image.new("L", (bw // 4, bh // 4), 0)
        ImageDraw.Draw(vm).ellipse([-bw // 16, -bh // 16, bw // 4 + bw // 16, bh // 4 + bh // 16], fill=255)
        vm = vm.filter(ImageFilter.GaussianBlur(60)).resize((bw, bh), Image.BILINEAR)
        base.paste(Image.new("RGB", (bw, bh), (5, 7, 16)), (0, 0), ImageChops.invert(vm).point(lambda v: int(v * 0.55)))
        return base

    def bg(self, g):
        """Fondo con un desplazamiento lento y continuo a lo largo de todo el video."""
        ox = int((1 - math.cos(g * 0.33)) / 2 * self.pad)
        oy = int((1 - math.cos(g * 0.21 + 1.0)) / 2 * self.pad)
        return self.fondo.crop((ox, oy, ox + self.W, oy + self.H))

    def insignia(self, lado, tam):
        k = (lado, tam)
        if k not in self._insignias:
            e = self.vis if lado == "v" else self.loc
            self._insignias[k] = _insignia(tam, e["color"], e["logo"], e["abbr"])
        return self._insignias[k]

    def equipo_de(self, texto):
        """Devuelve ('v'|'l', equipo) si la selección es uno de los dos equipos del partido."""
        n = _norm(texto)
        for lado, e in (("v", self.vis), ("l", self.loc)):
            if e and n and (n == _norm(e["nombre"]) or n == _norm(e["abbr"])):
                return lado, e
        return None, None


# ----------------------------------------------------------------------------------------------------------------------
# Escenas
# ----------------------------------------------------------------------------------------------------------------------
def _cabecera(c, im, t, kicker, titulo, derecha=None):
    k = _out(_ent(t, 0.05, 0.6))
    y = c.H * 0.075
    _pega(im, _txt(kicker, 600, 28, C["suave"], 6), c.P, y - 16 * (1 - k), k)
    _pega(im, _txt(titulo, 800, 78, C["texto"]), c.P - 4, y + 38 - 16 * (1 - k), k)
    if derecha:
        _pega(im, _pill(derecha, C["lila"], 22), c.W - c.P, y + 6, k, "r")


def _intro(c, im, t):
    W, H = c.W, c.H
    k = _out(_ent(t, 0.05, 0.6))
    _pega(im, _txt("ANÁLISIS NBA", 600, 30, C["suave"], 8), W / 2, H * 0.10 - 18 * (1 - k), k, "m")
    cy = H * 0.31
    if c.vis and c.loc:
        tam = int(min(300, H * 0.16))
        for lado, cx, t0 in (("v", W * 0.26, 0.25), ("l", W * 0.74, 0.5)):
            e = c.vis if lado == "v" else c.loc
            kk = _ent(t, t0, 0.75)
            capa = _escala(c.insignia(lado, tam), 0.55 + 0.45 * _back(kk))
            _pega(im, capa, cx, cy, _out(kk * 2), "m", "m")
            ka = _out(_ent(t, t0 + 0.25, 0.5))
            ny = cy + tam / 2 + 54 + 14 * (1 - ka)
            for i, ln in enumerate(_wrap(e["nombre"], 800, 46, W * 0.40, 2)):
                _pega(im, _txt(ln, 800, 46, C["texto"]), cx, ny + i * 56, ka, "m")
            nl = len(_wrap(e["nombre"], 800, 46, W * 0.40, 2))
            _pega(im, _txt("VISITA" if lado == "v" else "LOCAL", 600, 22, e["color"], 5), cx, ny + nl * 56 + 8, ka, "m")
        ka = _out(_ent(t, 0.45, 0.5))
        _pega(im, _txt("@", 800, 84, C["suave"]), W / 2, cy, ka, "m", "m")
        y_titulo = H * 0.585
    else:
        y_titulo = H * 0.30
    kt = _out(_ent(t, 0.95, 0.6))
    if c.vis and c.loc:
        _pega(im, Image.new("RGBA", (int(W * 0.18 * kt) + 2, 4), C["lila"] + (255,)), W / 2, y_titulo - 36, kt, "m")
    titulo = c.titulo or ("Análisis del partido" if c.vis and c.loc else "Mi análisis")
    lineas = _wrap(titulo, 800, 66, W - 2 * c.P, 3)
    for i, ln in enumerate(lineas):
        _pega(im, _txt(ln, 800, 66, C["texto"]), W / 2, y_titulo + i * 78 + 16 * (1 - kt), kt, "m")
    y = y_titulo + len(lineas) * 78 + 10
    if c.detalle:
        _pega(im, _txt(c.detalle, 400, 34, C["suave"]), W / 2, y, kt, "m")
    # mercados que se analizan
    mercados = list(dict.fromkeys(p["mercado"] for p in c.picks))
    if mercados:
        pills = [_pill(m.upper(), MERCADOS.get(m, C["suave"]), 24) for m in mercados]
        tot = sum(p.width for p in pills) + 16 * (len(pills) - 1)
        x = W / 2 - tot / 2
        km = _out(_ent(t, 1.35, 0.6))
        for p in pills:
            _pega(im, p, x, H * 0.80 + 16 * (1 - km), km)
            x += p.width + 16


def _picks(c, im, t):
    W, H, P = c.W, c.H, c.P
    _cabecera(c, im, t, "LA JUGADA", "Selecciones")
    n = len(c.picks)
    y0, y1, gap = int(H * 0.19), int(H * 0.80), 26
    ch = int(min(400, (y1 - y0 - (n - 1) * gap) / n))
    w = W - 2 * P
    for i, p in enumerate(c.picks):
        t0 = 0.5 + 0.45 * i
        k = _out(_ent(t, t0, 0.6))
        x, y = P, y0 + i * (ch + gap) + 54 * (1 - k)
        col = MERCADOS.get(p["mercado"], C["suave"])
        _tarjeta(im, x, int(y), w, ch, k, 30, barra=col)
        _pega(im, _pill(p["mercado"].upper(), col, 22), x + 44, y + ch * 0.12, k)
        # número / línea a la derecha
        linea = p["linea"]
        num_sz = 124 if ch >= 340 else 100 if ch >= 260 else 80
        ancho_num, unidad = 0, ""
        if linea:
            kk = _out(_ent(t, t0 + 0.2, 1.0))
            unidad = "pts" if p["mercado"] == "Total" else ""
            wu = _ancho(" " + unidad, 600, 34) + 8 if unidad else 0
            ancho_num = _ancho(linea, 800, num_sz) + wu + 8
            yb = y + ch * 0.66
            xr = x + w - 44
            if unidad:
                _pega_base(im, unidad, 600, 34, C["suave"], xr, yb, k, "r")
            _pega_base(im, _num_anim(linea, kk), 800, num_sz, col if p["mercado"] != "Handicap" else C["texto"],
                       xr - wu, yb, k, "r")
        elif p["mercado"] == "Moneyline":
            _pega(im, _txt("GANA", 800, 64, col), x + w - 44, y + ch * 0.5, k, "r", "m")
            ancho_num = _ancho("GANA", 800, 64) + 8
        if p["cuota"]:
            _pega(im, _pill("CUOTA " + p["cuota"], C["suave"], 20, 20, 9, 2), x + w - 44, y + ch - 26, k, "r", "b")
        # selección (con escudo si es uno de los equipos)
        lado, eq = c.equipo_de(p["seleccion"])
        off = 0
        if eq:
            dia = int(min(110, ch * 0.34))
            _pega(im, _escala(c.insignia(lado, dia), 1.0), x + 44 + dia / 2 + 6, y + ch * 0.60, k, "m", "m")
            off = dia + 28
        maxw = w - 44 - off - ancho_num - 60
        sz = 66 if ch >= 340 else 56 if ch >= 260 else 48
        while sz > 32:
            lineas = _wrap(p["seleccion"], 800, sz, maxw, 3)
            if len(lineas) <= (2 if sz > 40 else 3) and all(_ancho(l, 800, sz) <= maxw for l in lineas):
                break
            sz -= 4
        lineas = _wrap(p["seleccion"], 800, sz, maxw, 3)
        alto = len(lineas) * int(sz * 1.15)
        ytxt = y + ch * 0.60 - alto / 2
        for j, ln in enumerate(lineas):
            _pega(im, _txt(ln, 800, sz, C["texto"]), x + 44 + off, ytxt + j * int(sz * 1.15), k)
    if c.confianza:
        kc = _out(_ent(t, 0.5 + 0.45 * n + 0.2, 0.6))
        yc = H * 0.855
        _pega(im, _txt("CONFIANZA", 600, 22, C["suave"], 6), W / 2, yc - 6 * (1 - kc), kc, "m")
        tam, sep = 52, 14
        x = W / 2 - (5 * tam + 4 * sep) / 2
        for i in range(5):
            ke = _out(_ent(t, 0.5 + 0.45 * n + 0.3 + 0.08 * i, 0.4))
            _pega(im, _escala(_estrella(tam, i < c.confianza, C["ambar"]), 0.6 + 0.4 * _back(ke)), x + i * (tam + sep) + tam / 2,
                  yc + 66, ke, "m", "m")


class _Pagina:
    """Una pantalla de la explicación: hasta unos cuantos puntos, cada uno aparece en su momento."""
    LH, FS = 64, 46

    def __init__(self, c, puntos, ini, i_pag, n_pag):
        self.c, self.ini, self.i_pag, self.n_pag = c, ini, i_pag, n_pag
        self.tw = c.W - 2 * c.P - 40 - 60 - 24 - 40
        self.items = []
        area = c.H * 0.90 - c.H * 0.19
        max_l = max(2, int((area - 60) / self.LH))
        for p in puntos:
            ls = _wrap(p, 400, self.FS, self.tw, max_l)
            self.items.append((p, ls, len(ls) * self.LH + 56))
        self.pesos = [max(2.0, len(p.split()) / 3.4 + 0.8) for p in puntos]
        self.t_rev = []
        self.ajustar(self.dur_min())

    def dur_min(self):
        return 0.5 + sum(self.pesos) + 1.2

    def ajustar(self, dur):
        disp, tot, acc = max(1.0, dur - 1.7), sum(self.pesos), 0.5
        self.t_rev = []
        for w in self.pesos:
            self.t_rev.append(acc)
            acc += disp * w / tot

    def dibujar(self, c, im, t):
        W, H, P = c.W, c.H, c.P
        _cabecera(c, im, t, "EL ANÁLISIS", "Por qué", f"{self.i_pag + 1} / {self.n_pag}" if self.n_pag > 1 else None)
        y = int(H * 0.19)
        act = max([i for i, tr in enumerate(self.t_rev) if t >= tr] or [-1])
        w = W - 2 * P
        for i, (texto, ls, h) in enumerate(self.items):
            k = _out(_ent(t, self.t_rev[i], 0.55))
            if k > 0:
                yy = y + 34 * (1 - k)
                activo = i == act
                _tarjeta(im, P, int(yy), w, h, k, 26, fill=C["activo"] if activo else C["panel"],
                         borde=C["lila"] if activo else C["linea"])
                cx, cy = P + 40 + 30, yy + 28 + 30
                _pega(im, _card(60, 60, 30, tuple(C["lila"] if activo else C["linea"]) + (255,)), cx, cy, k, "m", "m")
                _pega(im, _txt(str(self.ini + i + 1), 800, 30, C["fondo"] if activo else C["cuerpo"]), cx, cy, k, "m", "m")
                for j, ln in enumerate(ls):
                    _pega(im, _txt(ln, 400 if not activo else 600, self.FS, C["texto"] if activo else C["cuerpo"]),
                          P + 40 + 60 + 24, yy + 28 + j * self.LH, k)
            y += h + 22


def _resumen(c, im, t):
    W, H, P = c.W, c.H, c.P
    _cabecera(c, im, t, "RESUMEN", "La jugada")
    y0, rh, gap = int(H * 0.19), 118, 18
    w = W - 2 * P
    for i, p in enumerate(c.picks):
        k = _out(_ent(t, 0.35 + 0.2 * i, 0.5))
        y = y0 + i * (rh + gap) + 30 * (1 - k)
        col = MERCADOS.get(p["mercado"], C["suave"])
        _tarjeta(im, P, int(y), w, rh, k, 24, barra=col)
        _pega(im, _pill(p["mercado"].upper(), col, 20, 18, 8, 2), P + 38, y + rh / 2, k, "l", "m")
        x_sel = P + 38 + _pill(p["mercado"].upper(), col, 20, 18, 8, 2).width + 22
        linea = (p["linea"] + (" pts" if p["mercado"] == "Total" and p["linea"] else "")).strip()
        wl = _ancho(linea, 800, 52) + 40 if linea else 0
        sel = _wrap(p["seleccion"], 800, 40, w - (x_sel - P) - wl - 30, 1)
        if sel:
            _pega(im, _txt(sel[0], 800, 40, C["texto"]), x_sel, y + rh / 2, k, "l", "m")
        if linea:
            _pega(im, _txt(linea, 800, 52, col if p["mercado"] != "Handicap" else C["texto"]), P + w - 38, y + rh / 2, k, "r", "m")
    yb = y0 + len(c.picks) * (rh + gap) + 40
    kd = _out(_ent(t, 0.35 + 0.2 * len(c.picks) + 0.2, 0.6))
    _pega(im, Image.new("RGBA", (w, 2), C["linea"] + (255,)), P, yb, kd)
    for i, (s, sz, col) in enumerate([("Análisis estadístico, no una garantía.", 34, C["cuerpo"]),
                                      ("Solo +18 · Juega con responsabilidad", 30, C["suave"])]):
        _pega(im, _txt(s, 400, sz, col), W / 2, yb + 44 + i * 50, kd, "m")
    if c.firma:
        kf = _out(_ent(t, 1.4, 0.7))
        _pega(im, _txt(c.firma, 800, 54, C["texto"]), W / 2, H * 0.80 + 14 * (1 - kf), kf, "m")


def _marco(c, im, g):
    """Barra de progreso inferior y marca discreta (se dibuja encima de todas las escenas)."""
    W, H = c.W, c.H
    d = ImageDraw.Draw(im)
    d.rectangle([0, H - 6, W, H], fill=(24, 30, 62))
    d.rectangle([0, H - 6, int(W * _cl(g / c.total)), H], fill=c.acento)
    _pega(im, _txt("ANÁLISIS DEPORTIVO", 600, 20, C["suave"], 5), W / 2, H - 44, 0.65, "m")


class _Esc:
    def __init__(self, nombre, dur, narracion, fn, pagina=None):
        self.nombre, self.min, self.dur, self.narr, self.fn, self.pagina = nombre, dur, dur, narracion, fn, pagina
        self.audio = None

    def fijar(self, dur):
        self.dur = dur
        if self.pagina:
            self.pagina.ajustar(dur)


def _armar_escenas(c):
    esc = []
    if c.vis and c.loc:
        narr = f"Análisis. {c.vis['nombre']} visita a {c.loc['nombre']}."
    else:
        narr = "Análisis."
    if c.titulo:
        narr += " " + c.titulo + "."
    esc.append(_Esc("intro", 3.4, narr, _intro))
    if c.picks:
        frases = []
        for p in c.picks:
            m, s, lin = p["mercado"], p["seleccion"], _hablar(p["linea"])
            if m == "Total":
                frases.append(f"Total: {s} {lin} puntos")
            elif m == "Handicap":
                frases.append(f"Handicap: {s} {lin}")
            else:
                frases.append(f"{m}: {s} {lin}".strip())
        esc.append(_Esc("picks", 0.5 + 0.45 * len(c.picks) + 3.2, "La jugada. " + ". ".join(frases) + ".", _picks))
    if c.puntos:
        probe = _Pagina(c, [], 0, 0, 1)  # solo para conocer el alto disponible
        area, grupos, act, alto = c.H * 0.90 - c.H * 0.19, [], [], 0
        for p in c.puntos:
            h = len(_wrap(p, 400, _Pagina.FS, probe.tw, max(2, int((area - 60) / _Pagina.LH)))) * _Pagina.LH + 56 + 22
            if act and alto + h > area:
                grupos.append(act)
                act, alto = [], 0
            act.append(p)
            alto += h
        if act:
            grupos.append(act)
        ini = 0
        for i, g in enumerate(grupos):
            pg = _Pagina(c, g, ini, i, len(grupos))
            ini += len(g)
            esc.append(_Esc(f"expl{i}", pg.dur_min(), (" ".join(x.rstrip(".") + "." for x in g)), pg.dibujar, pg))
    if c.picks:
        esc.append(_Esc("resumen", 3.6, "Resumen. " + "Esto es un análisis estadístico, no una garantía. Juega con responsabilidad.", _resumen))
    return esc


def _cuadro(c, e, t, g):
    im = c.bg(g)
    if e.pagina:
        e.fn(c, im, t)
    else:
        e.fn(c, im, t)
    if t > e.dur - 0.4:  # cada escena se desvanece hacia el fondo; la siguiente nace desde él
        k = _cl((t - (e.dur - 0.4)) / 0.4)
        im = Image.blend(im, c.bg(g), k * k)
    _marco(c, im, g)
    return im


# ----------------------------------------------------------------------------------------------------------------------
# ffmpeg, narración y ensamblado
# ----------------------------------------------------------------------------------------------------------------------
def buscar_ffmpeg():
    ruta = shutil.which("ffmpeg")
    if ruta:
        return ruta
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None


def _duracion(ff, ruta):
    r = subprocess.run([ff, "-i", str(ruta)], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def narracion_disponible():
    import importlib.util
    return importlib.util.find_spec("edge_tts") is not None or importlib.util.find_spec("gtts") is not None


def _tts(texto, ruta, voz):
    """Genera un mp3 con la voz. Devuelve el nombre del motor usado o None (el motivo queda en _tts.error)."""
    _tts.error = ""
    try:
        import edge_tts

        errores = []

        def envoltura():  # hilo propio: no choca con el bucle de eventos de Streamlit
            try:
                asyncio.run(edge_tts.Communicate(texto, voz).save(str(ruta)))
            except Exception as e:  # noqa: BLE001
                errores.append(e)
        hilo = threading.Thread(target=envoltura)
        hilo.start()
        hilo.join(60)
        if errores:
            raise errores[0]
        if Path(ruta).exists() and Path(ruta).stat().st_size > 500:
            return "edge-tts"
    except ImportError:
        pass
    except Exception as e:  # noqa: BLE001
        _tts.error = f"edge-tts: {type(e).__name__}"
    try:
        from gtts import gTTS
        gTTS(texto, lang="es", tld="com.mx").save(str(ruta))
        if Path(ruta).exists() and Path(ruta).stat().st_size > 500:
            return "gTTS"
    except ImportError:
        pass
    except Exception as e:  # noqa: BLE001
        _tts.error += f" gTTS: {type(e).__name__}"
    return None


_tts.error = ""


def _correr(cmd, etiqueta):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg falló en «{etiqueta}»: {(r.stderr or '')[-400:]}")


def _render_escena(ff, c, e, g0, ruta, avance):
    n = int(round(e.dur * FPS))
    tmp = Path(str(ruta) + ".part.mp4")
    log = open(str(ruta) + ".log", "wb")
    cmd = [ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{c.W}x{c.H}", "-r", str(FPS), "-i", "-",
           "-an", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "18", "-r", str(FPS), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(tmp)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log)
    try:
        for i in range(n):
            t = i / FPS
            p.stdin.write(_cuadro(c, e, t, g0 + t).tobytes())
            if avance and i % 10 == 0:
                avance(i / n)
        p.stdin.close()
    except BrokenPipeError:
        pass
    p.wait()
    log.close()
    if p.returncode != 0:
        raise RuntimeError("ffmpeg no pudo codificar la escena: " + Path(str(ruta) + ".log").read_text(errors="ignore")[-400:])
    os.replace(tmp, ruta)


def crear_video(datos, narrar=False, voz="es-CL-LorenzoNeural", progreso=None):
    """Genera el MP4. Devuelve {bytes, duracion, narracion (motor o None), avisos [texto]}.
    `progreso(fracción, texto)` es opcional."""
    ff = buscar_ffmpeg()
    if not ff:
        raise RuntimeError("No se encontró ffmpeg. Instálalo en el sistema o ejecuta:  pip install imageio-ffmpeg")
    c = _Ctx(datos)
    if not c.picks and not c.puntos:
        raise RuntimeError("Escribe al menos una selección (con su línea) o la explicación.")
    esc = _armar_escenas(c)
    avisos, motor = [], None
    say = progreso or (lambda f, t: None)
    tmp = Path(tempfile.mkdtemp(prefix="video_analisis_"))
    try:
        if narrar:
            say(0.02, "Generando la voz…")
            ok = True
            for i, e in enumerate(esc):
                ruta = tmp / f"a{i}.mp3"
                m = _tts(e.narr, ruta, voz)
                dur_a = _duracion(ff, ruta) if m else None
                if not m or not dur_a:
                    ok = False
                    avisos.append("No se pudo generar la voz (" + (_tts.error or "instala edge-tts o gTTS y revisa tu internet") +
                                  "). El video sale sin narración.")
                    break
                motor = m
                e.audio, e.min = ruta, max(e.min, 0.3 + dur_a + 0.7)
            if not ok:
                motor = None
                for e in esc:
                    e.audio = None
        for e in esc:
            e.fijar(e.min)
        c.total = sum(e.dur for e in esc)
        total_frames, hechos, g0, piezas = c.total * FPS, 0.0, 0.0, []
        for i, e in enumerate(esc):
            base = hechos

            def avance(f, base=base, e=e):
                say(0.06 + 0.88 * (base + f * e.dur * FPS) / total_frames, f"Dibujando escena {i + 1} de {len(esc)}…")
            ruta = tmp / f"s{i}.mp4"
            _render_escena(ff, c, e, g0, ruta, avance)
            if e.audio:
                conv = tmp / f"s{i}a.mp4"
                part = Path(str(conv) + ".part.mp4")
                _correr([ff, "-y", "-loglevel", "error", "-i", str(ruta), "-i", str(e.audio), "-map", "0:v", "-map", "1:a",
                         "-c:v", "copy", "-af", "aformat=channel_layouts=stereo,aresample=44100,adelay=300|300,apad",
                         "-c:a", "aac", "-b:a", "160k", "-t", f"{e.dur:.3f}", str(part)], "voz")
                os.replace(part, conv)
                ruta = conv
            piezas.append(ruta)
            hechos += e.dur * FPS
            g0 += e.dur
        say(0.96, "Uniendo escenas…")
        lista = tmp / "lista.txt"
        lista.write_text("".join(f"file '{p.as_posix()}'\n" for p in piezas), encoding="utf-8")
        salida = tmp / "final.mp4"
        part = Path(str(salida) + ".part.mp4")
        _correr([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy",
                 "-movflags", "+faststart", str(part)], "unir")
        os.replace(part, salida)
        datos_mp4 = salida.read_bytes()
        say(1.0, "Listo")
        return {"bytes": datos_mp4, "duracion": c.total, "narracion": motor, "avisos": avisos}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def duracion_estimada(datos):
    """Segundos que durará el video sin voz (con voz depende del audio)."""
    try:
        return sum(e.min for e in _armar_escenas(_Ctx(datos)))
    except Exception:  # noqa: BLE001
        return None


def fotogramas(datos):
    """Tres o cuatro fotogramas clave en PNG, para revisar el diseño sin generar el video."""
    c = _Ctx(datos)
    esc = _armar_escenas(c)
    for e in esc:
        e.fijar(e.min)
    c.total = sum(e.dur for e in esc)
    out, g = [], 0.0
    for e in esc:
        t = min(e.dur - 0.5, 2.0 if e.nombre in ("intro", "resumen") else e.dur - 0.6)
        buf = io.BytesIO()
        _cuadro(c, e, t, g + t).save(buf, "PNG")
        out.append((e.nombre, buf.getvalue()))
        g += e.dur
        if e.nombre.startswith("expl") and e.nombre != "expl0":
            out.pop()  # una sola página de explicación en la vista previa
    return out


# ----------------------------------------------------------------------------------------------------------------------
# Pantalla de Streamlit
# ----------------------------------------------------------------------------------------------------------------------
try:
    from common import _session as _http
except Exception:  # noqa: BLE001
    import requests as _http


def _bajar_logo(url):
    try:
        r = _http.get(url, timeout=8)
        r.raise_for_status()
        return r.content
    except Exception:  # noqa: BLE001
        return None


if st is not None:
    _bajar_logo = st.cache_data(ttl=86400, show_spinner=False)(_bajar_logo)


def _equipos_lista():
    try:
        import nba_equipos
        return nba_equipos._equipos()
    except Exception:  # noqa: BLE001
        return []


def _info_equipo(eq):
    return {"nombre": eq["nombre"], "abbr": eq.get("abbr", ""), "color": eq.get("color"), "logo": _bajar_logo(eq["escudo"])}


def render():
    st.title("Video de análisis")
    st.caption("Escribe la jugada y la explicación: la app arma un video vertical listo para compartir.")
    ff = buscar_ffmpeg()
    if not ff:
        st.error("Falta ffmpeg para armar el video. Instálalo con  `pip install imageio-ffmpeg`  (o instala ffmpeg en el sistema) "
                 "y reinicia la app.")

    equipos = _equipos_lista()
    por_nombre = {e["nombre"]: e for e in equipos}
    ninguno = "— Sin equipo —"
    c1, c2 = st.columns(2)
    nom_v = c1.selectbox("Visita", [ninguno] + list(por_nombre), key="vid_vis")
    nom_l = c2.selectbox("Local", [ninguno] + list(por_nombre), key="vid_loc")
    vis = nom_v if nom_v != ninguno else None
    loc = nom_l if nom_l != ninguno else None
    c3, c4 = st.columns([3, 2])
    titulo = c3.text_input("Título (opcional)", key="vid_titulo", placeholder="Ej.: Análisis del handicap y el total")
    detalle = c4.text_input("Fecha y hora (opcional)", key="vid_detalle", placeholder="Ej.: dom 22 nov · 20:00")

    st.markdown("**Selecciones**")
    n = st.slider("Cuántas selecciones mostrar", 1, 4, 2, key="vid_n")
    por_defecto = ["Handicap", "Total", "Moneyline", "Jugador"]
    picks = []
    ops_eq = [x for x in (vis, loc) if x]
    for i in range(n):
        a, b, cc, d = st.columns([1.3, 2.3, 1, 1])
        m = a.selectbox("Mercado", list(MERCADOS), index=list(MERCADOS).index(por_defecto[i]), key=f"vid_m{i}")
        if m in ("Handicap", "Moneyline") and ops_eq:
            sel = b.selectbox("Equipo", ops_eq, key=f"vid_s{i}_{m}_{zlib.crc32('|'.join(ops_eq).encode())}")
        elif m == "Total":
            sel = b.selectbox("Lado", ["Más de", "Menos de"], key=f"vid_s{i}_{m}")
        else:
            sel = b.text_input("Selección", key=f"vid_s{i}_{m}", placeholder="Ej.: Equipo o jugador")
        ph = {"Handicap": "-4.5", "Total": "215.5", "Jugador": "27.5 pts"}.get(m, "")
        linea = cc.text_input("Línea", key=f"vid_l{i}", placeholder=ph, help="Escríbela como quieras verla: +215.5, -4.5, 27.5 pts…")
        cuota = d.text_input("Cuota", key=f"vid_c{i}", placeholder="opcional")
        picks.append({"mercado": m, "seleccion": sel, "linea": linea, "cuota": cuota})

    fa, fb = st.columns([2.2, 1])
    hoy_et = pd.Timestamp.now(tz="America/New_York").date()
    fecha = fb.date_input("Fecha del partido", value=hoy_et, key="vid_fecha", help="Sirve para calcular el descanso de cada equipo.")
    listo = bool(vis and loc and vis != loc and vis in por_nombre and loc in por_nombre)
    if fa.button("🧠 Analizar el partido con datos reales", key="vid_auto", disabled=not listo,
                 help="Lee rendimiento reciente, bajas, rotaciones, descanso y mide tu handicap y total contra una proyección."):
        with st.spinner("Leyendo rendimiento reciente, lesiones y rotaciones…"):
            try:
                import analisis_auto
                r = analisis_auto.generar(por_nombre[vis], por_nombre[loc], picks, fecha)
                st.session_state["vid_expl"] = r["texto"]
                st.session_state["vid_avisos_auto"] = r["avisos"]
            except Exception as e:  # noqa: BLE001
                st.session_state["vid_avisos_auto"] = [f"No se pudo generar el análisis: {e}"]
    if not listo:
        fa.caption("Elige visita y local (equipos distintos) para activar el análisis automático.")

    expl = st.text_area("Explicación", key="vid_expl", height=260,
                        placeholder="Un punto por línea. Ej.:\nEl equipo viene 7-3 contra el handicap en sus últimos 10.\n"
                                    "El rival juega el segundo día de un back-to-back.\nLas dos defensas están en el top 10, por eso el total.")
    for av in st.session_state.get("vid_avisos_auto", []):
        st.info(av)
    st.caption("Cada línea se vuelve un punto que aparece en pantalla. Si escribes un párrafo, se parte por oraciones.")

    c5, c6, c7 = st.columns([2.2, 1.4, 1.6])
    formato = c5.selectbox("Formato", list(FORMATOS), key="vid_formato")
    confianza = c6.slider("Confianza", 0, 5, 0, key="vid_conf", help="0 = no mostrar estrellas.")
    firma = c7.text_input("Tu canal o firma", key="vid_firma", placeholder="@tucanal")
    narrar = st.toggle("🎙️ Narrar la explicación con voz", False, key="vid_narrar",
                       help="Lee en voz alta cada escena. Necesita el paquete edge-tts (o gTTS) y conexión a internet.")
    voz = "Hombre · Chile"
    if narrar:
        voz = st.selectbox("Voz", list(VOCES), key="vid_voz")
        if not narracion_disponible():
            st.warning("Para la voz instala un paquete:  `pip install edge-tts`  (recomendado) o  `pip install gTTS`.  "
                       "Sin él, el video sale mudo.")

    datos = {"titulo": titulo, "detalle": detalle, "formato": FORMATOS[formato], "picks": picks, "explicacion": expl,
             "confianza": confianza, "firma": firma,
             "visita": _info_equipo(por_nombre[vis]) if vis in por_nombre else None,
             "local": _info_equipo(por_nombre[loc]) if loc in por_nombre else None}

    est = duracion_estimada(datos)
    if est:
        st.caption(f"Duración estimada: ~{est:.0f} s" + (" · para Reels, TikTok o estados conviene menos de 60 s: acorta o quita puntos."
                                                         if est > 60 else ""))
    b1, b2, _ = st.columns([1.3, 1.3, 3])
    if b2.button("👁️ Vista previa", key="vid_prev", use_container_width=True, help="Muestra fotogramas clave sin generar el video."):
        try:
            imgs = fotogramas(datos)
            for col, (nombre, png) in zip(st.columns(len(imgs)), imgs):
                col.image(png, use_container_width=True)
        except Exception as e:  # noqa: BLE001
            st.error(f"No se pudo dibujar la vista previa: {e}")
    if b1.button("🎬 Generar video", type="primary", key="vid_go", use_container_width=True, disabled=not ff):
        barra = st.progress(0.0, text="Preparando…")
        try:
            res = crear_video(datos, narrar=narrar, voz=VOCES[voz],
                              progreso=lambda f, t: barra.progress(min(1.0, f), text=t))
            nombre = "_".join(re.sub(r"\W+", "", (x or "")) for x in (vis, loc) if x) or "analisis"
            res["archivo"] = f"video_{nombre}.mp4"
            st.session_state["vid_resultado"] = res
        except Exception as e:  # noqa: BLE001
            st.session_state.pop("vid_resultado", None)
            st.error(str(e))
        barra.empty()

    res = st.session_state.get("vid_resultado")
    if res:
        st.success(f"Video listo · {res['duracion']:.0f} s" + (f" · voz con {res['narracion']}" if res["narracion"] else " · sin voz"))
        for a in res["avisos"]:
            st.warning(a)
        _, centro, _ = st.columns([1, 1.2, 1])
        with centro:
            st.video(res["bytes"], format="video/mp4")
        st.download_button("⬇️ Descargar MP4", res["bytes"], file_name=res.get("archivo", "video_analisis.mp4"), mime="video/mp4",
                           key="vid_dl")
