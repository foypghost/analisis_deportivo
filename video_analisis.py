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

import memoria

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

# Voces neuronales de edge-tts. Las tres primeras van con un ritmo más rápido y tono más alto: el estilo de «locutor» de Reels/TikTok.
VOCES = {"Locutor deportivo · México (enérgico)": "es-MX-JorgeNeural",
         "Narradora viral · México (enérgica)": "es-MX-DaliaNeural",
         "Locutor · Estados Unidos (latino)": "es-US-AlonsoNeural",
         "Locutor · Argentina": "es-AR-TomasNeural",
         "Locutor · Colombia": "es-CO-GonzaloNeural",
         "Hombre · España": "es-ES-AlvaroNeural",
         "Hombre · Chile": "es-CL-LorenzoNeural", "Mujer · Chile": "es-CL-CatalinaNeural"}
# (ritmo, tono) que se le pide a edge-tts para cada voz; las que no están aquí hablan normal.
AJUSTE_VOZ = {"es-MX-JorgeNeural": ("+6%", "+0Hz"), "es-MX-DaliaNeural": ("+6%", "+0Hz"), "es-US-AlonsoNeural": ("+4%", "+0Hz"),
              "es-AR-TomasNeural": ("+4%", "+0Hz"), "es-CO-GonzaloNeural": ("+4%", "+0Hz")}

# ----------------------------------------------------------------------------------------------------------------------
# Fuentes y piezas de dibujo (todas con caché: un fotograma solo pega capas ya dibujadas)
# ----------------------------------------------------------------------------------------------------------------------
_FUENTES = {
    # Anton: títulos y números grandes (condensada, de impacto). Poppins: texto corrido. Van en la carpeta «fuentes» (licencia OFL).
    400: ["fuentes/Poppins-Regular.ttf", "fuentes/Inter-Regular.ttf", "/usr/share/fonts/truetype/google-fonts/Poppins-Regular.ttf",
          "/usr/share/fonts/opentype/inter/Inter-Regular.otf", "segoeui.ttf", "arial.ttf", "DejaVuSans.ttf",
          "/System/Library/Fonts/Helvetica.ttc"],
    600: ["fuentes/Poppins-Bold.ttf", "fuentes/Inter-SemiBold.ttf", "/usr/share/fonts/truetype/google-fonts/Poppins-Bold.ttf",
          "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf", "seguisb.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf",
          "/System/Library/Fonts/Helvetica.ttc"],
    800: ["fuentes/Anton-Regular.ttf", "fuentes/Inter-ExtraBold.ttf", "/usr/share/fonts/truetype/google-fonts/ofl/anton/Anton-Regular.ttf",
          "/usr/share/fonts/opentype/inter/Inter-ExtraBold.otf", "seguibl.ttf", "segoeuib.ttf", "arialbd.ttf",
          "DejaVuSans-Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"],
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
    if len(fill) > 3 and fill[3] >= 200 and h >= 70:      # vidrio: brillo suave arriba que se apaga hacia abajo
        gr = Image.linear_gradient("L").resize((w * S, h * S)).transpose(Image.FLIP_TOP_BOTTOM).point(lambda v: int(v * 0.13))
        luz = Image.new("RGBA", (w * S, h * S), (255, 255, 255, 0))
        luz.putalpha(ImageChops.multiply(gr, m))
        capa.alpha_composite(luz)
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


_LOGO_RUTAS = ("logo_scoreline.png", "logo_scoreline.webp", "logo_scoreline.jpg", "assets/logo_scoreline.png", "static/logo_scoreline.png",
               "logo.png", "assets/logo.png", "static/logo.png", "../logo_scoreline.png", "../logo.png", "../assets/logo.png")


@lru_cache(maxsize=8)
def _logo(ancho):
    """Logo de la app (PNG transparente) escalado a `ancho`; None si el archivo no está junto al módulo."""
    for r in _LOGO_RUTAS:
        ruta = _AQUI / r
        if ruta.exists():
            try:
                im = Image.open(ruta).convert("RGBA")
                return im.resize((ancho, max(1, round(im.height * ancho / im.width))), Image.LANCZOS)
            except Exception:  # noqa: BLE001
                continue
    return None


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


def _cuota(txt):
    """'1.36' o '1,36' -> 1.36 ; vacío o menor o igual a 1 -> None."""
    m = re.search(r"\d+(?:[.,]\d+)?", str(txt or ""))
    if not m:
        return None
    v = float(m.group(0).replace(",", "."))
    return v if v > 1.0 else None


def cuota_combinada(picks):
    """Cuota total (producto) si hay 2 o más selecciones y todas tienen cuota; si no, None."""
    cs = [_cuota(p.get("cuota")) for p in picks if str(p.get("seleccion") or "").strip() or str(p.get("linea") or "").strip()]
    if len(cs) < 2 or not all(cs):
        return None
    tot = 1.0
    for x in cs:
        tot *= x
    return tot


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
        self.max_s = float(d.get("max_s") or 30)
        self.narrar = bool(d.get("narrar"))
        self.recortados = 0
        self.cuota_total = cuota_combinada(self.picks)
        self.cuotas_txt = " × ".join(f"{_cuota(p['cuota']):.2f}" for p in self.picks) if self.cuota_total else ""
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


def _combo(c, im, y, h, t, t0):
    """Tarjeta «CUOTA TOTAL» de la combinada: producto de las cuotas, con el número contando hasta el valor final."""
    k = _out(_ent(t, t0, 0.5))
    if k <= 0 or not c.cuota_total:
        return
    x, w = c.P, c.W - 2 * c.P
    yy = int(y + 30 * (1 - k))
    fondo = _mezcla(C["panel"], C["verde"], 0.12)
    _tarjeta(im, x, yy, w, h, k, 30, fill=fondo, borde=_mezcla(C["linea"], C["verde"], 0.65), barra=C["verde"])
    num = f"{c.cuota_total:.2f}"
    px = int(h * 0.56)
    kk = _out(_ent(t, t0 + 0.1, 0.9))
    capa_num = _txt(_num_anim(num, kk), 800, px, C["verde"])
    _pega(im, capa_num, x + w - 44, yy + h / 2, k, "r", "m")
    ancho_izq = w - 44 - 44 - (_ancho(num, 800, px) + 30)
    _pega(im, _txt("CUOTA TOTAL", 800, 32, C["verde"], 5), x + 44, yy + h * 0.33, k, "l", "m")
    n = len(c.picks)
    sub = f"Combinada de {n} selecciones · {c.cuotas_txt}"
    if _ancho(sub, 400, 26) > ancho_izq:
        sub = f"Combinada de {n} selecciones"
    _pega(im, _txt(sub, 400, 26, C["suave"]), x + 44, yy + h * 0.69, k, "l", "m")


def _intro(c, im, t):
    W, H = c.W, c.H
    lg = _logo(int(W * 0.52))
    if lg is not None:
        yl = H * 0.115
        _pega(im, lg, W / 2, yl, 1.0, "m", "m")   # el logo se ve desde el primer fotograma
        yk = yl + lg.height / 2 + 46
    else:
        yk = H * 0.10
    k = 0.4 + 0.6 * _out(_ent(t, 0.0, 0.5))
    _pega(im, _txt("ANÁLISIS NBA", 600, 30, C["suave"], 8), W / 2, yk, k, "m")
    cy = H * 0.31
    if c.vis and c.loc:
        tam = int(min(300, H * 0.16))
        for lado, cx, t0 in (("v", W * 0.26, 0.1), ("l", W * 0.74, 0.3)):
            e = c.vis if lado == "v" else c.loc
            kk = _ent(t, t0, 0.6)
            capa = _escala(c.insignia(lado, tam), 0.55 + 0.45 * _back(kk))
            _pega(im, capa, cx, cy, _out(kk * 2), "m", "m")
            ka = _out(_ent(t, t0 + 0.2, 0.4))
            ny = cy + tam / 2 + 54 + 14 * (1 - ka)
            nom = _wrap(e["nombre"], 800, 46, W * 0.40, 2)
            for i, ln in enumerate(nom):
                _pega(im, _txt(ln, 800, 46, C["texto"]), cx, ny + i * 56, ka, "m")
            _pega(im, _txt("VISITA" if lado == "v" else "LOCAL", 600, 22, e["color"], 5), cx, ny + len(nom) * 56 + 8, ka, "m")
        ka = _out(_ent(t, 0.3, 0.4))
        _pega(im, _txt("@", 800, 84, C["suave"]), W / 2, cy, ka, "m", "m")
        y_titulo = H * 0.585
    else:
        y_titulo = H * 0.30
    kt = _out(_ent(t, 0.6, 0.5))
    if c.vis and c.loc:
        _pega(im, Image.new("RGBA", (int(W * 0.18 * kt) + 2, 4), C["lila"] + (255,)), W / 2, y_titulo - 36, kt, "m")
    titulo = c.titulo or ("Análisis del partido" if c.vis and c.loc else "Mi análisis")
    lineas = _wrap(titulo, 800, 66, W - 2 * c.P, 3)
    for i, ln in enumerate(lineas):
        _pega(im, _txt(ln, 800, 66, C["texto"]), W / 2, y_titulo + i * 78 + 16 * (1 - kt), kt, "m")
    y = y_titulo + len(lineas) * 78 + 10
    if c.detalle:
        _pega(im, _txt(c.detalle, 400, 34, C["suave"]), W / 2, y, kt, "m")
    mercados = list(dict.fromkeys(p["mercado"] for p in c.picks))
    if mercados:
        pills = [_pill(m.upper(), MERCADOS.get(m, C["suave"]), 24) for m in mercados]
        tot = sum(p.width for p in pills) + 16 * (len(pills) - 1)
        x = W / 2 - tot / 2
        km = _out(_ent(t, 0.95, 0.5))
        for p in pills:
            _pega(im, p, x, H * 0.80 + 16 * (1 - km), km)
            x += p.width + 16


def _picks(c, im, t):
    W, H, P = c.W, c.H, c.P
    dyn = getattr(c, "dyn", False)       # estilo dinámico: más compacto, deja libre la zona de subtítulos
    if dyn:
        kh = _out(_ent(t, 0.0, 0.4))
        _pega(im, _txt("LA JUGADA", 800, int(W * 0.085), C["texto"]), W / 2, H * 0.125 - 14 * (1 - kh), kh, "m", "m")
    else:
        _cabecera(c, im, t, "LA JUGADA", "Selecciones")
    n = len(c.picks)
    combo = bool(c.cuota_total)
    h_combo = int(H * (0.085 if dyn else 0.095))
    y0, gap = int(H * (0.175 if dyn else 0.19)), (22 if dyn else 26)
    y1 = int(H * 0.665) - ((h_combo + 28) if combo else 0) if dyn else int(H * (0.70 if combo else 0.80))
    ch = int(min(330 if dyn else 400, (y1 - y0 - (n - 1) * gap) / n))
    w = W - 2 * P
    for i, p in enumerate(c.picks):
        t0 = 0.3 + 0.3 * i
        k = _out(_ent(t, t0, 0.5))
        x, y = P, y0 + i * (ch + gap) + 54 * (1 - k)
        col = MERCADOS.get(p["mercado"], C["suave"])
        _tarjeta(im, x, int(y), w, ch, k, 30, barra=col)
        pm = _pill(p["mercado"].upper(), col, 22)
        _pega(im, pm, x + 44, y + ch * 0.12, k)
        compacto = ch < 260          # tarjetas pequeñas: la cuota va junto a la etiqueta del mercado
        linea = p["linea"]
        num_sz = 124 if ch >= 340 else 100 if ch >= 260 else 80
        ancho_num = 0
        if linea:
            kk = _out(_ent(t, t0 + 0.15, 0.8))
            unidad = "pts" if p["mercado"] == "Total" else ""
            wu = _ancho(" " + unidad, 600, 34) + 8 if unidad else 0
            ancho_num = _ancho(linea, 800, num_sz) + wu + 8
            yb = y + ch * (0.80 if ch < 200 else 0.66)
            xr = x + w - 44
            if unidad:
                _pega_base(im, unidad, 600, 34, C["suave"], xr, yb, k, "r")
            _pega_base(im, _num_anim(linea, kk), 800, num_sz, col if p["mercado"] != "Handicap" else C["texto"],
                       xr - wu, yb, k, "r")
        elif p["mercado"] == "Moneyline":
            _pega(im, _txt("GANA", 800, 64, col), x + w - 44, y + ch * 0.5, k, "r", "m")
            ancho_num = _ancho("GANA", 800, 64) + 8
        if p["cuota"]:
            pc = _pill("CUOTA " + p["cuota"], C["suave"], 20, 20, 9, 2)
            if compacto:
                _pega(im, pc, x + 44 + pm.width + 14, y + ch * 0.12 + (pm.height - pc.height) / 2, k)
            else:
                _pega(im, pc, x + w - 44, y + ch - 26, k, "r", "b")
        lado, eq = c.equipo_de(p["seleccion"])
        off = 0
        if eq:
            dia = int(min(110, ch * 0.34))
            _pega(im, _escala(c.insignia(lado, dia), 1.0), x + 44 + dia / 2 + 6, y + ch * (0.68 if ch < 200 else 0.60), k, "m", "m")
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
        ytxt = y + ch * (0.68 if ch < 200 else 0.60) - alto / 2
        for j, ln in enumerate(lineas):
            _pega(im, _txt(ln, 800, sz, C["texto"]), x + 44 + off, ytxt + j * int(sz * 1.15), k)
    y_fin = y0 + n * ch + (n - 1) * gap
    t_c = 0.3 + 0.3 * n + 0.1
    if combo:
        _combo(c, im, y_fin + 28, h_combo, t, t_c)
    if c.confianza and not (dyn and H < 1800):   # en 4:5 dinámico no hay sitio: quedaría pegada a los subtítulos
        yb = y_fin + (28 + h_combo if combo else 0) + 50
        t_e = t_c + (0.45 if combo else 0.0)
        kc = _out(_ent(t, t_e, 0.5))
        _pega(im, _txt("CONFIANZA", 600, 22, C["suave"], 6), W / 2, yb - 6 * (1 - kc), kc, "m")
        tam, sep = 52, 14
        x = W / 2 - (5 * tam + 4 * sep) / 2
        for i in range(5):
            ke = _out(_ent(t, t_e + 0.1 + 0.08 * i, 0.4))
            _pega(im, _escala(_estrella(tam, i < c.confianza, C["ambar"]), 0.6 + 0.4 * _back(ke)), x + i * (tam + sep) + tam / 2,
                  yb + 60, ke, "m", "m")


def _t_voz(txt):
    """Segundos que tarda una voz en leer el texto (≈ 2.8 palabras por segundo)."""
    return 0.4 + len(str(txt).split()) / 2.8


def _peso(p, corto, voz=False):
    """Segundos que un punto está en pantalla: lo que tarda en leerse (o en decirse, si hay voz, ya con un leve aceleramiento)."""
    if voz:
        return max(1.9, _t_voz(p) / 1.12)
    n = len(p.split())
    return max(1.9, n / 4.2 + 0.7) if corto else max(2.0, n / 3.4 + 0.8)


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
        self.pesos = [_peso(p, c.max_s <= 40, c.narrar) for p in puntos]
        self.t_rev = []
        self.ajustar(self.dur_min())

    def dur_min(self):
        return 0.4 + sum(self.pesos) + 0.9

    def ajustar(self, dur):
        disp, tot, acc = max(1.0, dur - 1.3), sum(self.pesos), 0.4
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
    n = len(c.picks)
    for i, p in enumerate(c.picks):
        k = _out(_ent(t, 0.2 + 0.15 * i, 0.4))
        y = y0 + i * (rh + gap) + 30 * (1 - k)
        col = MERCADOS.get(p["mercado"], C["suave"])
        _tarjeta(im, P, int(y), w, rh, k, 24, barra=col)
        pill = _pill(p["mercado"].upper(), col, 20, 18, 8, 2)
        _pega(im, pill, P + 38, y + rh / 2, k, "l", "m")
        x_sel = P + 38 + pill.width + 22
        linea = (p["linea"] + (" pts" if p["mercado"] == "Total" and p["linea"] else "")).strip()
        wl = _ancho(linea, 800, 52) + 40 if linea else 0
        sel = _wrap(p["seleccion"], 800, 40, w - (x_sel - P) - wl - 30, 1)
        if sel:
            _pega(im, _txt(sel[0], 800, 40, C["texto"]), x_sel, y + rh / 2, k, "l", "m")
        if linea:
            _pega(im, _txt(linea, 800, 52, col if p["mercado"] != "Handicap" else C["texto"]), P + w - 38, y + rh / 2, k, "r", "m")
    yb = y0 + n * (rh + gap) + 22
    if c.cuota_total:
        _combo(c, im, yb, 150, t, 0.2 + 0.15 * n + 0.05)
        yb += 150 + 30
    kd = _out(_ent(t, 0.2 + 0.15 * n + 0.3, 0.5))
    _pega(im, Image.new("RGBA", (w, 2), C["linea"] + (255,)), P, yb, kd)
    for i, (s, sz, col) in enumerate([("Análisis estadístico, no una garantía.", 34, C["cuerpo"]),
                                      ("Solo +18 · Juega con responsabilidad", 30, C["suave"])]):
        _pega(im, _txt(s, 400, sz, col), W / 2, yb + 44 + i * 50, kd, "m")
    if c.firma:
        kf = _out(_ent(t, 0.2 + 0.15 * n + 0.5, 0.5))
        _pega(im, _txt(c.firma, 800, 54, C["texto"]), W / 2, yb + 44 + 100 + 70 + 14 * (1 - kf), kf, "m")


def _marco(c, im, g, escena=""):
    """Barra de progreso inferior y logo de la app (se dibuja encima de todas las escenas)."""
    W, H = c.W, c.H
    d = ImageDraw.Draw(im)
    d.rectangle([0, H - 6, W, H], fill=(24, 30, 62))
    d.rectangle([0, H - 6, int(W * _cl(g / c.total)), H], fill=c.acento)
    if escena == "intro":
        return
    lg = _logo(230)
    if lg is not None:
        _pega(im, lg, W / 2, H - 52, 0.9, "m", "m")
    else:
        _pega(im, _txt("ANÁLISIS DEPORTIVO", 600, 20, C["suave"], 5), W / 2, H - 44, 0.65, "m")


class _Esc:
    def __init__(self, nombre, dur, narracion, fn, pagina=None):
        self.nombre, self.base, self.min, self.dur = nombre, dur, dur, dur
        self.narr, self.fn, self.pagina = narracion, fn, pagina
        self.audio, self.dur_a = None, None

    def fijar(self, dur):
        self.dur = dur
        if self.pagina:
            self.pagina.ajustar(dur)


def _elegir_puntos(c, corto, presupuesto):
    """Reparte los puntos de la explicación en pantallas sin pasar del tiempo disponible.
    Devuelve (pantallas, cuántos puntos quedaron fuera). En modo corto hay una sola pantalla."""
    area = c.H * 0.90 - c.H * 0.19
    tw = c.W - 2 * c.P - 40 - 60 - 24 - 40
    max_l = max(2, int((area - 60) / _Pagina.LH))
    grupos, act, alto, coste, usados = [], [], 0, 0.0, 0
    for p in c.puntos:
        h = len(_wrap(p, 400, _Pagina.FS, tw, max_l)) * _Pagina.LH + 56 + 22
        nueva = bool(act) and alto + h > area
        if nueva and corto:
            break
        extra = _peso(p, corto, c.narrar) + (1.3 if nueva or (not act and not grupos) else 0.0)
        if usados >= 1 and coste + extra > presupuesto:
            break
        if nueva:
            grupos.append(act)
            act, alto = [], 0
        act.append(p)
        alto += h
        coste += extra
        usados += 1
    if act:
        grupos.append(act)
    return grupos, len(c.puntos) - usados


def _armar_escenas(c):
    corto = c.max_s <= 40
    esc = []
    narr = f"Análisis. {c.vis['nombre']} visita a {c.loc['nombre']}." if c.vis and c.loc else "Análisis."
    if c.titulo and not corto:
        narr += " " + c.titulo + "."
    d_intro = 2.8 if corto else 3.4
    if c.narrar:
        d_intro = max(d_intro, _t_voz(narr) / 1.12 + 0.7)
    esc.append(_Esc("intro", d_intro, narr, _intro))
    if c.picks:
        frases = []
        for p in c.picks:
            m, s, lin = p["mercado"], p["seleccion"], _hablar(p["linea"])
            if m == "Total":
                lin_t = re.sub(r"^[+\-−–]\s*", "", p["linea"])          # fuera del f-string: compatible con Python 3.11
                frases.append(f"Total: {s} {_hablar(lin_t)}")
            elif m == "Handicap":
                frases.append(f"Handicap: {s} {lin}")
            else:
                frases.append(f"{m}: {s} {lin}".strip())
        narr_p = ". ".join(frases) + "."
        if c.cuota_total:
            narr_p += " Cuota total " + _hablar(f"{c.cuota_total:.2f}") + "."
        n = len(c.picks)
        d = 0.3 + 0.3 * n + (0.5 if c.cuota_total else 0) + (0.4 if c.confianza else 0) + (1.7 if corto else 2.6)
        if c.narrar:
            d = max(d, _t_voz(narr_p) / 1.12 + 0.7)
        esc.append(_Esc("picks", d, narr_p, _picks))
    txt_res = "Análisis estadístico, no una garantía. Juega con responsabilidad." if corto else \
        "Resumen. Esto es un análisis estadístico, no una garantía. Juega con responsabilidad."
    d_res = (3.0 if corto else 3.6) if c.picks else 0.0
    if c.picks and c.narrar:
        d_res = max(d_res, _t_voz(txt_res) / 1.12 + 0.7)
    c.recortados = 0
    if c.puntos:
        fijo = sum(e.base for e in esc) + d_res
        grupos, c.recortados = _elegir_puntos(c, corto, max(4.0, c.max_s - fijo))
        ini = 0
        for i, g in enumerate(grupos):
            pg = _Pagina(c, g, ini, i, len(grupos))
            ini += len(g)
            esc.append(_Esc(f"expl{i}", pg.dur_min(), " ".join(x.rstrip(".") + "." for x in g), pg.dibujar, pg))
    if c.picks:
        esc.append(_Esc("resumen", d_res, txt_res, _resumen))
    return esc


def _cuadro(c, e, t, g):
    im = c.bg(g)
    e.fn(c, im, t)
    if t > e.dur - 0.4:  # cada escena se desvanece hacia el fondo; la siguiente nace desde él
        k = _cl((t - (e.dur - 0.4)) / 0.4)
        im = Image.blend(im, c.bg(g), k * k)
    _marco(c, im, g, e.nombre)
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
                ritmo, tono = AJUSTE_VOZ.get(voz, ("+0%", "+0Hz"))
                asyncio.run(edge_tts.Communicate(texto, voz, rate=ritmo, pitch=tono).save(str(ruta)))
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
           "-an", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
           "-crf", "21", "-maxrate", "9M", "-bufsize", "18M", "-r", str(FPS), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(tmp)]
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


def _acelerar(ff, ruta, factor, destino):
    _correr([ff, "-y", "-loglevel", "error", "-i", str(ruta), "-filter:a", f"atempo={factor:.3f}", "-c:a", "aac", "-b:a", "160k",
             str(destino)], "acelerar voz")


def crear_video(datos, narrar=False, voz="es-MX-JorgeNeural", progreso=None):
    """Genera el MP4. Devuelve {bytes, duracion, narracion (motor o None), avisos [texto]}.
    `datos["max_s"]` fija la duración máxima (30 s por defecto). `progreso(fracción, texto)` es opcional."""
    if datos.get("estilo", "dinamico") == "dinamico":
        import video_pro
        return video_pro.crear_video(datos, narrar, voz, progreso)
    ff = buscar_ffmpeg()
    if not ff:
        raise RuntimeError("No se encontró ffmpeg. Instálalo en el sistema o ejecuta:  pip install imageio-ffmpeg")
    c = _Ctx({**datos, "narrar": narrar})
    if not c.picks and not c.puntos:
        raise RuntimeError("Escribe al menos una selección (con su línea) o la explicación.")
    esc = _armar_escenas(c)
    avisos, motor = [], None
    if c.recortados:
        avisos.append(f"Para que el video dure como máximo {c.max_s:.0f} s se usaron los primeros {len(c.puntos) - c.recortados} "
                      f"puntos de la explicación; quedaron fuera {c.recortados}. Pon arriba los más importantes.")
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
                e.audio, e.dur_a = ruta, dur_a
            if ok:
                def total_con(f):
                    return sum(max(e.base, 0.2 + e.dur_a / f + 0.5) for e in esc)
                f = 1.0
                while f < 1.3 and total_con(f) > c.max_s + 0.1:
                    f = round(f + 0.05, 2)
                if f > 1.0:  # la voz es más larga que el tiempo máximo: se acelera un poco, igual para todas las escenas
                    say(0.04, "Ajustando la voz al tiempo máximo…")
                    for i, e in enumerate(esc):
                        nuevo_a = tmp / f"a{i}f.m4a"
                        _acelerar(ff, e.audio, f, nuevo_a)
                        e.audio, e.dur_a = nuevo_a, _duracion(ff, nuevo_a) or e.dur_a / f
                for e in esc:
                    e.min = max(e.base, 0.2 + e.dur_a + 0.5)
                if sum(e.min for e in esc) > c.max_s + 0.5:
                    avisos.append(f"La voz no cabe en {c.max_s:.0f} s ni acelerándola un 30 %: el video dura "
                                  f"{sum(e.min for e in esc):.0f} s. Acorta la explicación.")
            else:
                motor = None
                for e in esc:
                    e.audio = None
        for e in esc:
            e.fijar(e.min)
        c.total = sum(e.dur for e in esc)
        total_frames, hechos, g0, piezas = c.total * FPS, 0.0, 0.0, []
        for i, e in enumerate(esc):
            base = hechos

            def avance(f, base=base, e=e, i=i):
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
        memoria.soltar_imagenes()   # las capas guardadas para dibujar el video pesan cientos de MB: no se quedan en memoria


def duracion_estimada(datos):
    """{dur, usados, total}: segundos del video sin voz y cuántos puntos de la explicación entran."""
    try:
        if datos.get("estilo", "dinamico") == "dinamico":
            import video_pro
            return video_pro.duracion_estimada(datos)
        c = _Ctx(datos)
        esc = _armar_escenas(c)
        return {"dur": sum(e.min for e in esc), "usados": len(c.puntos) - c.recortados, "total": len(c.puntos)}
    except Exception:  # noqa: BLE001
        return None


def fotogramas(datos):
    """Tres o cuatro fotogramas clave en PNG, para revisar el diseño sin generar el video."""
    if datos.get("estilo", "dinamico") == "dinamico":
        import video_pro
        return video_pro.fotogramas(datos)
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


def _jugadores_lista(tid):
    """Jugadores del plantel con promedios [{id, nombre, ppg, mpg}], de más a menos minutos. Vacío si ESPN no responde."""
    try:
        import nba_equipos
        pl, pr = nba_equipos._plantel(tid), nba_equipos._promedios_plantel(tid)
        out = []
        for j in pl.get("jugadores", []):
            p = pr.get(j["id"], {}) or {}
            out.append({"id": j["id"], "nombre": j["nombre"], "ppg": p.get("PTS"), "mpg": p.get("MIN")})
        return sorted(out, key=lambda x: -(x["mpg"] or 0))
    except Exception:  # noqa: BLE001
        return []


if st is not None:
    _jugadores_lista = st.cache_data(ttl=3600, show_spinner=False)(_jugadores_lista)


def _info_equipo(eq):
    return {"nombre": eq["nombre"], "abbr": eq.get("abbr", ""), "color": eq.get("color"), "logo": _bajar_logo(eq["escudo"])}


def render():
    st.title("Video de análisis")
    st.caption("Escribe la jugada y la explicación: la app arma un video vertical listo para compartir.")
    estilo_txt = st.radio("Estilo del video", ["Dinámico · tipo TikTok (música y efectos)", "Clásico · sobrio"], horizontal=True,
                          key="vid_estilo")
    estilo = "dinamico" if estilo_txt.startswith("Din") else "clasico"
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
    jugador_datos = None
    ops_eq = [x for x in (vis, loc) if x]
    for i in range(n):
        a, b, cc, d = st.columns([1.3, 2.3, 1, 1])
        jug_sel, elegido, manual = None, None, None
        m = a.selectbox("Mercado", list(MERCADOS), index=list(MERCADOS).index(por_defecto[i]), key=f"vid_m{i}")
        if m in ("Handicap", "Moneyline") and ops_eq:
            sel = b.selectbox("Equipo", ops_eq, key=f"vid_s{i}_{m}_{zlib.crc32('|'.join(ops_eq).encode())}")
        elif m == "Total":
            sel = b.selectbox("Lado", ["Más de", "Menos de"], key=f"vid_s{i}_{m}")
        elif m == "Jugador" and ops_eq:
            lista = [dict(j, equipo=eq_n) for eq_n in ops_eq for j in _jugadores_lista(por_nombre[eq_n]["id"])]
            manual = "— Escribir a mano —"
            nombres = [manual] + [f"{j['nombre']} · {por_nombre[j['equipo']].get('abbr', '')}" for j in lista]
            elegido = b.selectbox("Jugador", nombres, key=f"vid_s{i}_{m}_pl_{zlib.crc32('|'.join(ops_eq).encode())}")
            if elegido != manual:
                jug_sel = lista[nombres.index(elegido) - 1]
                sel = jug_sel["nombre"]
            else:
                sel = b.text_input("Nombre del jugador", key=f"vid_s{i}_{m}", placeholder="Ej.: Jayson Tatum")
        else:
            sel = b.text_input("Selección", key=f"vid_s{i}_{m}", placeholder="Ej.: Equipo o jugador")
        ph = {"Handicap": "-4.5", "Total": "215.5", "Jugador": "27.5 pts"}.get(m, "")
        linea = cc.text_input("Línea", key=f"vid_l{i}", placeholder=ph, help="Escríbela como quieras verla: +215.5, -4.5, 27.5 pts…")
        cuota = d.text_input("Cuota", key=f"vid_c{i}", placeholder="opcional")
        picks.append({"mercado": m, "seleccion": sel, "linea": linea, "cuota": cuota})
        if m == "Jugador" and sel and jugador_datos is None:
            js = jug_sel if (ops_eq and elegido != manual) else None
            col_eq = por_nombre[js["equipo"]].get("color") if js else None
            jugador_datos = {"nombre": sel, "linea": linea, "color": _vivo(_hex(col_eq)) if col_eq else C["lila"],
                             "foto": _bajar_logo(f"https://a.espncdn.com/i/headshots/nba/players/full/{js['id']}.png") if js else None,
                             "ppg": js["ppg"] if js else None, "mpg": js["mpg"] if js else None}
    cc = cuota_combinada(picks)
    if cc:
        st.success(f"Cuota total de la combinada: **{cc:.2f}** (sale en el video)")
    elif n >= 2:
        st.caption("Escribe la cuota de cada selección y el video mostrará la cuota total de la combinada.")

    fa, fc, fb = st.columns([1.7, 1.1, 1])
    completo = fc.toggle("Texto completo", False, key="vid_completo",
                         help="Apagado: 4 puntos clave, ideal para un video de 30 s. Encendido: todos los puntos del análisis.")
    viral = fc.toggle("⚡ Modo viral (textos cortos)", True, key="vid_viral",
                      help="Frases de 6 a 9 palabras, con jugadores en pantalla y más efectos de sonido. Pensado para TikTok y Reels.")
    hoy_et = pd.Timestamp.now(tz="America/New_York").date()
    fecha = fb.date_input("Fecha del partido", value=hoy_et, key="vid_fecha", help="Sirve para calcular el descanso de cada equipo.")
    listo = bool(vis and loc and vis != loc and vis in por_nombre and loc in por_nombre)
    if fa.button("🧠 Analizar el partido con datos reales", key="vid_auto", disabled=not listo,
                 help="Lee rendimiento reciente, bajas, rotaciones, descanso y mide tu handicap y total contra una proyección."):
        with st.spinner("Leyendo rendimiento reciente, lesiones y rotaciones…"):
            try:
                import analisis_auto
                r = analisis_auto.generar(por_nombre[vis], por_nombre[loc], picks, fecha)
                if completo:
                    st.session_state["vid_expl"] = r["texto"]
                elif viral and estilo == "dinamico" and r.get("texto_viral"):
                    st.session_state["vid_expl"] = r["texto_viral"]
                else:
                    st.session_state["vid_expl"] = r["texto_claves"] if estilo == "dinamico" else r["texto_corto"]
                st.session_state["vid_gancho"] = r.get("gancho") or ""
                st.session_state["vid_cierre"] = r.get("cierre") or ""
                st.session_state["vid_datos_al"] = r.get("datos_al") or ""
                st.session_state["vid_voz_map"] = r.get("voz_map") or {}
                st.session_state["vid_gancho_alt"] = r.get("gancho_alt") or ""
                st.session_state["vid_jug_auto"] = r.get("jugadores") or []
                if r.get("proyeccion"):
                    pr_ = r["proyeccion"]
                    st.session_state["vid_pv"], st.session_state["vid_pl"] = int(pr_["pts_v"]), int(pr_["pts_l"])
                    st.session_state["vid_prob"] = float(pr_["prob_l"])
                st.session_state["vid_avisos_auto"] = r["avisos"]
            except Exception as e:  # noqa: BLE001
                st.session_state["vid_avisos_auto"] = [f"No se pudo generar el análisis: {e}"]
    if not listo:
        fa.caption("Elige visita y local (equipos distintos) para activar el análisis automático.")

    with st.expander("📊 Marcador esperado y probabilidad (para las animaciones)", expanded=False):
        st.caption("El análisis automático los rellena. Si los dejas en 0, el video no muestra el marcador ni el medidor de probabilidad.")
        q1, q2, q3 = st.columns(3)
        pts_v = q1.number_input("Puntos esperados · visita", 0, 250, key="vid_pv")
        pts_l = q2.number_input("Puntos esperados · local", 0, 250, key="vid_pl")
        prob_l = q3.number_input("Probabilidad de ganar del local (%)", 0.0, 100.0, step=1.0, key="vid_prob",
                                 help="0 = se calcula con la diferencia de puntos.")
    expl = st.text_area("Explicación", key="vid_expl", height=260,
                        placeholder="Un punto por línea. Ej.:\nEl equipo viene 7-3 contra el handicap en sus últimos 10.\n"
                                    "El rival juega el segundo día de un back-to-back.\nLas dos defensas están en el top 10, por eso el total.")
    for av in st.session_state.get("vid_avisos_auto", []):
        st.info(av)
    st.caption("Cada línea se vuelve un punto que aparece en pantalla. Si escribes un párrafo, se parte por oraciones.")
    if st.session_state.get("vid_datos_al"):
        st.caption(f"📡 Datos de ESPN al {st.session_state['vid_datos_al']} (último partido jugado). Las bajas se leen en el momento de pulsar 🧠: "
                   "confírmalas antes de publicar.")

    # ---- gancho y jugadores que salen en el video
    gancho = cierre = ""
    jugadores = []
    with st.expander("👤 Jugadores y gancho de la portada", expanded=False):
        gancho = st.text_input("Frase de gancho (portada)", key="vid_gancho",
                               placeholder="Ej.: Celtics contra Hawks: los números hablan",
                               help="Es lo primero que se ve y se oye. Vacío = «Esta noche, X contra Y».")
        cierre = st.text_input("Frase de cierre", key="vid_cierre", placeholder="Ej.: Mi lectura: tiene respaldo. ¿Tú qué ves?",
                               help="Lo último que se dice. Vacío = «¿X o Y? Comenta.».")
        auto = st.session_state.get("vid_jug_auto") or []
        if not auto:
            st.caption("Pulsa 🧠 Analizar el partido: se añaden solas la figura de cada equipo y las bajas clave, con su foto.")
        for i, j in enumerate(auto):
            etiqueta = (f"{'🚑 Baja' if j['rol'] == 'baja' else '⭐ Figura'} · {j['nombre']} ({j['equipo']}"
                        + (f", {j['ppg']:g} pts)" if j.get("ppg") else ")"))
            if st.checkbox(etiqueta, True, key=f"vid_jug_{i}_{j['nombre']}"):
                url = f"https://a.espncdn.com/i/headshots/nba/players/full/{j['id']}.png" if j.get("id") else None
                jugadores.append({**j, "foto": _bajar_logo(url) if url else None})
        if auto:
            st.caption("Si ESPN no tiene la foto, el jugador sale con sus iniciales. Quita la marca de quien no quieras mostrar.")

    c5, c6, c7 = st.columns([2.2, 1.4, 1.6])
    formato = c5.selectbox("Formato", list(FORMATOS), key="vid_formato")
    confianza = c6.slider("Confianza", 0, 5, 0, key="vid_conf", help="0 = no mostrar estrellas.")
    firma = c7.text_input("Tu canal o firma", key="vid_firma", placeholder="@tucanal")
    dur_max = st.select_slider("Duración máxima del video", options=[15, 20, 30, 45, 60], value=30, key="vid_dur",
                               format_func=lambda v: f"{v} s", help="30 s o menos funciona mejor para enganchar en TikTok y Reels.")
    cine = st.toggle("🎬 Efectos de cine (resplandor, grano, color)", True, key="vid_cine",
                     help="Da el acabado de motion graphics. Si lo apagas, el video se genera más rápido pero se ve más plano.")
    narrar = st.toggle("🎙️ Narrar la explicación con voz", False, key="vid_narrar",
                       help="Lee en voz alta cada escena. Necesita el paquete edge-tts (o gTTS) y conexión a internet.")
    voz = list(VOCES)[0]
    if narrar:
        voz = st.selectbox("Voz", list(VOCES), key="vid_voz")
        if not narracion_disponible():
            st.warning("Para la voz instala un paquete:  `pip install edge-tts`  (recomendado) o  `pip install gTTS`.  "
                       "Sin él, el video sale mudo.")

    proyeccion = {"pts_v": pts_v, "pts_l": pts_l, "prob_l": prob_l or None} if pts_v > 0 and pts_l > 0 else None
    datos = {"estilo": estilo, "proyeccion": proyeccion, "jugador": jugador_datos, "max_s": dur_max, "cine": cine, "narrar": narrar, "titulo": titulo, "detalle": detalle, "formato": FORMATOS[formato], "picks": picks, "explicacion": expl,
             "confianza": confianza, "firma": firma, "jugadores": jugadores, "gancho": gancho, "cierre": cierre, "viral": viral, "fecha_datos": st.session_state.get("vid_datos_al", ""), "voz_map": st.session_state.get("vid_voz_map") or {}, "gancho_alt": st.session_state.get("vid_gancho_alt", ""),
             "visita": _info_equipo(por_nombre[vis]) if vis in por_nombre else None,
             "local": _info_equipo(por_nombre[loc]) if loc in por_nombre else None}

    est = duracion_estimada(datos)
    if est:
        msg = f"Duración estimada: ~{est['dur']:.0f} s (máximo {dur_max} s)"
        if est["total"] > est["usados"]:
            msg += f" · entran {est['usados']} de {est['total']} puntos de la explicación: pon arriba los más importantes."
        st.caption(msg)
    b1, b2, _ = st.columns([1.3, 1.3, 3])
    if b2.button("👁️ Vista previa", key="vid_prev", use_container_width=True, help="Muestra fotogramas clave sin generar el video."):
        try:
            imgs = fotogramas(datos)
            for k in range(0, len(imgs), 4):
                fila = imgs[k:k + 4]
                for col, (nombre, png) in zip(st.columns(4), fila):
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
