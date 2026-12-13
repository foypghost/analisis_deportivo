"""Estilo «dinámico» del video de análisis (tipo TikTok): cortes rápidos, efectos, subtítulos, música y sonidos.

Qué trae
  · Fondo diagonal con los colores de cada equipo, que late con el ritmo de la música.
  · Escenas de 2 a 4 s con barrido de transición, golpes de pantalla, números que cuentan y un medidor de probabilidad:
      portada · favorito · marcador esperado + probabilidad · jugador · claves del análisis · la jugada (+ cuota total) · cierre.
  · Subtítulos grandes que cambian cada pocas palabras (se ven aunque no haya voz).
  · Música de fondo a volumen medio-bajo y efectos de sonido (whoosh, golpes, ticks), generados con numpy: no hace falta
    ningún archivo ni licencia. Si pones `musica.mp3` junto a este archivo, usa esa canción en su lugar.
  · Voz opcional (edge-tts / gTTS): la música baja sola mientras habla.

Todo se codifica con ffmpeg a 1080 px y 30 fps (H.264 + AAC). Se usa desde `video_analisis` (estilo «Dinámico»).
"""
from __future__ import annotations

import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

import memoria
import video_analisis as V
import video_fx as FX
from video_analisis import C, FPS, _cl, _ent, _out, _back, _pega, _pill, _txt, _wrap

try:
    import numpy as np
except Exception:  # noqa: BLE001
    np = None

MARCA = "ScoreLine"
BPM = 104.0
BEAT = 60.0 / BPM
TRANS = 0.24          # duración del barrido entre escenas (más corto = más ágil)
SR = 44100
_AQUI = Path(__file__).resolve().parent


# ----------------------------------------------------------------------------------------------------------------------
# Contexto: fondo diagonal y datos extra (proyección, jugador)
# ----------------------------------------------------------------------------------------------------------------------
def _apodo(nombre):
    n = str(nombre)
    return "Trail Blazers" if n.endswith("Trail Blazers") else n.split()[-1]


class _CtxP(V._Ctx):
    def __init__(self, d):
        self.dyn = True
        self.cine = bool(d.get("cine", True))
        super().__init__(d)
        self.nv = _apodo(self.vis["nombre"]) if self.vis else ""
        self.nl = _apodo(self.loc["nombre"]) if self.loc else ""
        self.proy = self._proyeccion(d.get("proyeccion"))
        self.jugador = d.get("jugador") or None
        self.jugadores = [j for j in (d.get("jugadores") or []) if j and j.get("nombre")]
        self.gancho = (d.get("gancho") or "").strip()
        self.cierre = (d.get("cierre") or "").strip()
        self.gancho_alt = (d.get("gancho_alt") or "").strip()
        self.fecha_datos = (d.get("fecha_datos") or "").strip()
        self.voz_map = {re.sub(r"\s+", " ", str(k).strip().rstrip(".")).lower(): vv for k, vv in (d.get("voz_map") or {}).items()}
        self._fotos = {}
        self.fondo_luz = ImageEnhance.Brightness(self.fondo).enhance(1.45)

    def _proyeccion(self, p):
        if not p or not (self.vis and self.loc):
            return None
        try:
            pv, pl = float(p.get("pts_v") or 0), float(p.get("pts_l") or 0)
            if pv <= 0 or pl <= 0:
                return None
            prob_l = p.get("prob_l")
            if prob_l in (None, ""):
                prob_l = 100 * 0.5 * (1 + math.erf(((pl - pv) / 12.0) / math.sqrt(2)))
            prob_l = max(1.0, min(99.0, float(prob_l)))
        except (TypeError, ValueError):
            return None
        fav = "l" if prob_l >= 50 else "v"
        pf = prob_l if fav == "l" else 100 - prob_l
        return dict(pv=int(round(pv)), pl=int(round(pl)), prob_l=prob_l, fav=fav, prob_fav=int(round(pf)), parejo=pf < 55)

    def _fondo(self, ca, cb):
        self.fx_ca, self.fx_cb = tuple(ca), tuple(cb)
        self.arena = np is not None
        if not self.arena:
            return self._fondo_v1(ca, cb)
        self.pad = 220
        sv = (self.vis or {}).get("abbr") or "NBA"
        sl = (self.loc or {}).get("abbr") or "NBA"
        self.luces = FX.Luces(self.W, self.H, self.fx_ca, self.fx_cb)
        return FX.fondo_arena(self.W, self.H, self.pad, self.fx_ca, self.fx_cb, sv, sl, lambda px: V._f(800, px))

    def bg(self, g):
        if not self.arena:
            return self.bg_v1(g)
        W, H = self.W, self.H
        z = 1.0 + 0.085 * (0.5 - 0.5 * math.cos(g * 0.32))               # empuje lento de cámara
        cw, ch = int(W * z), int(H * z)
        fx, fy = self.pad + W - cw, self.pad + H - ch
        ox = int(fx * (0.5 + 0.5 * math.sin(g * 0.21)))
        oy = int(fy * (0.5 + 0.5 * math.sin(g * 0.17 + 1.0)))
        im = self.fondo.crop((ox, oy, ox + cw, oy + ch)).resize((W, H), Image.BILINEAR)
        pulso = max(0.0, math.cos(math.pi * ((g / BEAT) % 1.0))) ** 10
        if pulso > 0.03:
            im = ImageChops.add(im, Image.new("RGB", (W, H), (int(16 * pulso),) * 3))
        return self.luces.aplicar(im, g)

    def _fondo_v1(self, ca, cb):
        bw, bh = self.W + self.pad, self.H + self.pad
        navy = (8, 11, 26)
        a, b = V._mezcla(navy, ca, 0.62), V._mezcla(navy, cb, 0.62)
        base = Image.new("RGB", (bw, bh), b)
        m = Image.new("L", (bw, bh), 0)
        ImageDraw.Draw(m).polygon([(0, 0), (bw * 0.66, 0), (bw * 0.30, bh), (0, bh)], fill=255)
        base.paste(Image.new("RGB", (bw, bh), a), (0, 0), m.filter(ImageFilter.GaussianBlur(28)))
        sombra = Image.linear_gradient("L").resize((bw, bh)).point(lambda v: int(v * 0.66))
        base.paste(Image.new("RGB", (bw, bh), navy), (0, 0), sombra)
        ov = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.line([(bw * 0.66, 0), (bw * 0.30, bh)], fill=(255, 255, 255, 90), width=6)
        ov = ov.filter(ImageFilter.GaussianBlur(3))
        d = ImageDraw.Draw(ov)
        for y in range(0, bh, 110):
            d.line([(0, y), (bw, y)], fill=(255, 255, 255, 7), width=2)
        base = Image.alpha_composite(base.convert("RGBA"), ov).convert("RGB")
        vm = Image.new("L", (bw // 4, bh // 4), 0)
        ImageDraw.Draw(vm).ellipse([-bw // 14, -bh // 14, bw // 4 + bw // 14, bh // 4 + bh // 14], fill=255)
        vm = vm.filter(ImageFilter.GaussianBlur(50)).resize((bw, bh), Image.BILINEAR)
        base.paste(Image.new("RGB", (bw, bh), (4, 6, 14)), (0, 0), ImageChops.invert(vm).point(lambda v: int(v * 0.6)))
        return base

    def bg_v1(self, g):
        ox = int((1 - math.cos(g * 0.5)) / 2 * self.pad)
        oy = int((1 - math.cos(g * 0.3 + 1.0)) / 2 * self.pad)
        box = (ox, oy, ox + self.W, oy + self.H)
        im = self.fondo.crop(box)
        pulso = max(0.0, math.cos(math.pi * ((g / BEAT) % 1.0))) ** 10    # late con cada golpe de bombo
        if pulso > 0.03:
            im = Image.blend(im, self.fondo_luz.crop(box), 0.17 * pulso)
        return im


# ----------------------------------------------------------------------------------------------------------------------
# Piezas de dibujo
# ----------------------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=500)
def _txt_t(s, peso, px, fill, trazo=5):
    """Texto con borde oscuro (para subtítulos legibles sobre cualquier fondo)."""
    f = V._f(peso, px)
    asc, desc = f.getmetrics()
    w, h = int(math.ceil(f.getlength(s))) + 2 * trazo + 8, asc + desc + 2 * trazo + 8
    im = Image.new("RGBA", (w, h), tuple(fill) + (0,))
    ImageDraw.Draw(im).text((trazo + 4, trazo + 4), s, font=f, fill=tuple(fill) + (255,), stroke_width=trazo,
                            stroke_fill=(6, 8, 20, 255))
    return im


@lru_cache(maxsize=150)
def _capa_subs(palabras, px, maxw):
    f = V._f(800, px)
    esp = f.getlength(" ") + 6
    lineas, act, w = [], [], 0.0
    for p in palabras:
        wp = f.getlength(p)
        if act and w + esp + wp > maxw:
            lineas.append(act)
            act, w = [p], wp
        else:
            w += (esp if act else 0) + wp
            act.append(p)
    if act:
        lineas.append(act)
    lh, tr = int(px * 1.22), max(4, px // 10)
    anchos = [sum(f.getlength(p) for p in l) + esp * (len(l) - 1) for l in lineas]
    capa = Image.new("RGBA", (int(max(anchos)) + 2 * tr + 24, lh * len(lineas) + 2 * tr + 16), (0, 0, 0, 0))
    for i, l in enumerate(lineas):
        x = (capa.width - anchos[i]) / 2
        for p in l:
            col = C["ambar"] if re.search(r"[\d%]", p) else (255, 255, 255)
            capa.alpha_composite(_txt_t(p, 800, px, col, tr), (int(x - tr - 4), i * lh + 4))
            x += f.getlength(p) + esp
    return capa


@lru_cache(maxsize=8)
def _sello(txt):
    t = _txt(txt, 800, 60, (255, 255, 255), 4)
    w, h = t.width + 60, t.height + 30
    capa = V._card(w, h, 18, (8, 12, 30, 245), (255, 255, 255, 255), 5).copy()
    capa.alpha_composite(t, ((w - t.width) // 2, (h - t.height) // 2))
    return capa


@lru_cache(maxsize=16)
def _glow(d, col):
    S = 4
    m = Image.new("L", (d // S, d // S), 0)
    ImageDraw.Draw(m).ellipse([d // S * 0.12, d // S * 0.12, d // S * 0.88, d // S * 0.88], fill=200)
    m = m.filter(ImageFilter.GaussianBlur(d // S * 0.14)).resize((d, d), Image.BILINEAR)
    capa = Image.new("RGBA", (d, d), tuple(col) + (0,))
    capa.putalpha(m)
    return capa


@lru_cache(maxsize=8)
def _balon(d):
    S = 3
    N = d * S
    im = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    dr.ellipse([0, 0, N - 1, N - 1], fill=(240, 120, 40, 255))
    lin = (60, 25, 10, 255)
    w = max(3, N // 28)
    dr.line([(N / 2, 0), (N / 2, N)], fill=lin, width=w)
    dr.line([(0, N / 2), (N, N / 2)], fill=lin, width=w)
    dr.arc([-N * 0.62, 0, N * 0.38, N], -90, 90, fill=lin, width=w)
    dr.arc([N * 0.62, 0, N * 1.62, N], 90, 270, fill=lin, width=w)
    dr.ellipse([0, 0, N - 1, N - 1], outline=lin, width=w)
    return im.resize((d, d), Image.LANCZOS)


def _gauge(im, cx, cy, r, frac, a):
    """Medidor semicircular (como el de «prob. de victoria»): arco gris de fondo y arco claro hasta `frac`."""
    S, pad = 2, 40
    ancho = int(r * 0.17)
    cw, ch = (2 * r + 2 * pad) * S, (r + pad + ancho) * S
    capa = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    box = [pad * S, pad * S, (pad + 2 * r) * S, (pad + 2 * r) * S]
    d.arc(box, 180, 360, fill=(46, 56, 98, 255), width=ancho * S)
    c0 = (pad + r) * S
    rm = (r - ancho / 2) * S

    def punta(ang, col):
        x, y = c0 + rm * math.cos(math.radians(ang)), c0 + rm * math.sin(math.radians(ang))
        d.ellipse([x - ancho * S / 2, y - ancho * S / 2, x + ancho * S / 2, y + ancho * S / 2], fill=col)
    punta(180, (46, 56, 98, 255))
    punta(360, (46, 56, 98, 255))
    if frac > 0.004:
        d.arc(box, 180, 180 + 180 * frac, fill=(244, 246, 255, 255), width=ancho * S)
        punta(180, (244, 246, 255, 255))
        punta(180 + 180 * frac, (244, 246, 255, 255))
    capa = capa.resize((cw // S, ch // S), Image.LANCZOS)
    _pega(im, capa, cx - pad - r, cy - pad - r, a)


def _digitos(val, k, t):
    if k <= 0:
        return "--"
    if k >= 1:
        return str(val)
    return str(max(0, int(val * _out(k)) + ((int(t * FPS) * 37) % 7) - 3))


def _equipo(c, im, t, lado, cx, cy, tam, t0, esc=1.0, a=1.0, nombre=True):
    W = c.W
    e = c.vis if lado == "v" else c.loc
    kk = _ent(t, t0, 0.55)
    _pega(im, V._escala(c.insignia(lado, tam), (0.4 + 0.6 * _back(kk)) * esc), cx, cy, _out(kk * 2) * a, "m", "m")
    if nombre:
        ka = _out(_ent(t, t0 + 0.2, 0.4))
        lineas = _wrap(e["nombre"], 800, 48, W * 0.42, 2)
        ny = cy + tam * esc / 2 + 70
        for i, l in enumerate(lineas):
            _pega(im, _txt(l, 800, 48, C["texto"]), cx, ny + i * 58 + 12 * (1 - ka), ka * a, "m")
        _pega(im, _txt("VISITA" if lado == "v" else "LOCAL", 600, 22, e["color"], 5), cx, ny + len(lineas) * 58 + 6, ka * a, "m")


def _texto_color(im, texto, x, y, ancho, px, a=1.0, peso=600):
    """Párrafo donde los números y porcentajes salen en ámbar. Devuelve el alto usado."""
    f = V._f(peso, px)
    esp = f.getlength(" ")
    lineas, act, w = [], [], 0.0
    for p in texto.split():
        wp = f.getlength(p)
        if act and w + esp + wp > ancho:
            lineas.append(act)
            act, w = [p], wp
        else:
            w += (esp if act else 0) + wp
            act.append(p)
    if act:
        lineas.append(act)
    lh = int(px * 1.34)
    for i, l in enumerate(lineas):
        xx = x
        for p in l:
            col = C["ambar"] if re.search(r"[\d%]", p) else C["texto"]
            _pega(im, _txt(p, peso, px, col), xx, y + i * lh, a)
            xx += f.getlength(p) + esp
    return len(lineas) * lh


def _lineas_texto(texto, peso, px, ancho):
    return _wrap(texto, peso, px, ancho)


# ----------------------------------------------------------------------------------------------------------------------
# Escenas (c, im, t, e) -> dibujan sobre `im`
# ----------------------------------------------------------------------------------------------------------------------
# ----------------------------------------------------------------------------------------------------------------------
# Efectos de animación: titular palabra por palabra, chispas, confeti y transiciones
# ----------------------------------------------------------------------------------------------------------------------
def _titular(c, im, t, texto, cx, y0, sz, ancho, t0=0.04, paso=0.085):
    """Titular en tipografía cinética: cada palabra entra de golpe, grande y se asienta. Números en ámbar, «ojo» en rojo."""
    pal = str(texto).split()
    if not pal:
        return 0
    esp = V._ancho(" ", 800, sz)
    lineas, cur, w = [], [], 0.0
    for p in pal:
        wp = V._ancho(p, 800, sz)
        if cur and w + esp + wp > ancho:
            lineas.append(cur)
            cur, w = [], 0.0
        cur.append((p, wp))
        w += wp + (esp if len(cur) > 1 else 0)
    if cur:
        lineas.append(cur)
    i = 0
    for r, ln in enumerate(lineas):
        tot = sum(wp for _, wp in ln) + esp * (len(ln) - 1)
        x = cx - tot / 2
        for p, wp in ln:
            k = _ent(t, t0 + paso * i, 0.24)
            i += 1
            if k > 0:
                limpia = p.lower().strip("¿?!.,:;")
                col = C["ambar"] if re.search(r"\\d", p) else C["rojo"] if limpia in ("ojo", "cuidado") else C["texto"]
                _pega(im, V._escala(_txt(p, 800, sz, col), 1.0 + 0.8 * (1 - _back(k))), x + wp / 2, y0 + r * sz * 1.1, _out(k * 3), "m", "m")
            x += wp + esp
    return len(lineas)


def _chispas(im, t, t0, x, y, cols, n=34, vel=560, dur=1.0, tam=8, grav=700, seed=1):
    """Ráfaga de chispas que sale de un punto (sello, VS…) y cae con gravedad."""
    dt = t - t0
    if dt < 0 or dt > dur:
        return
    rnd = random.Random(seed)
    d = ImageDraw.Draw(im)
    k = dt / dur
    for i in range(n):
        ang, v = rnd.uniform(0, 2 * math.pi), rnd.uniform(0.35, 1.0) * vel
        px = x + math.cos(ang) * v * dt * (1 - 0.35 * k)
        py = y + math.sin(ang) * v * dt * (1 - 0.35 * k) + 0.5 * grav * dt * dt
        r = max(1, int(tam * rnd.uniform(0.5, 1.0) * (1 - k)))
        d.ellipse([px - r, py - r, px + r, py + r], fill=tuple(cols[i % len(cols)]))


def _confeti(im, t, t0, W, H, cols, n=46, dur=2.2, seed=4):
    """Lluvia de confeti desde arriba: festeja el cierre y la cuota total."""
    dt = t - t0
    if dt < 0 or dt > dur:
        return
    rnd = random.Random(seed)
    d = ImageDraw.Draw(im)
    for i in range(n):
        x0, v, w_ = rnd.uniform(0.04, 0.96) * W, rnd.uniform(520, 980), rnd.uniform(0.5, 2.0)
        ph = rnd.uniform(0, 6.28)
        y = -40 + v * dt - 0.5 * 120 * dt * dt
        x = x0 + 46 * math.sin(dt * 3.2 * w_ + ph)
        if y < -20 or y > H + 20:
            continue
        a, b = rnd.randint(8, 16), rnd.randint(14, 26)
        sq = abs(math.sin(dt * 7 * w_ + ph))               # el confeti «gira»: se achata y se estira
        d.rectangle([x - a * (0.3 + 0.7 * sq) / 2, y - b / 2, x + a * (0.3 + 0.7 * sq) / 2, y + b / 2], fill=tuple(cols[i % len(cols)]))


def _anillo(im, t, t0, cx, cy, r0, col, ciclo=1.5, anillos=2, grosor=4):
    """Ondas que salen de un ícono, como un latido."""
    d = ImageDraw.Draw(im)
    for j in range(anillos):
        ph = ((t - t0 - j * ciclo / anillos) % ciclo) / ciclo
        if t - t0 - j * ciclo / anillos < 0:
            continue
        rr = int(r0 * (1.0 + 0.7 * ph))
        a = (1 - ph) ** 1.5
        cc = tuple(int(C["fondo"][i] + (col[i] - C["fondo"][i]) * a * 0.8) for i in range(3))
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=cc, width=grosor)


def _glitch(c, im, fondo, t):
    """Transición «glitch»: franjas desplazadas y color separado que se asientan."""
    k = _out(t / TRANS)
    s_ = 1 - k
    W, H = im.size
    rnd = random.Random(int(t * FPS) + 11)
    out = im.copy()
    for _ in range(9):
        y0, h = rnd.randrange(0, H - 140), rnd.randrange(24, 140)
        out.paste(ImageChops.offset(im.crop((0, y0, W, y0 + h)), int(rnd.uniform(-1, 1) * 110 * s_), 0), (0, y0))
    r, g_, b = out.split()
    sh = int(20 * s_) + 1
    out = Image.merge("RGB", (ImageChops.offset(r, sh, 0), g_, ImageChops.offset(b, -sh, 0)))
    return ImageChops.add(out, Image.new("RGB", out.size, (int(55 * s_),) * 3))


def _zoomflash(c, im, fondo, t):
    """Transición «zoom»: llega con la imagen grande, se asienta y deja un destello blanco."""
    k = _out(t / TRANS)
    W, H = im.size
    z = 1 + 0.22 * (1 - k) ** 2
    cw, chh = int(W / z), int(H / z)
    im2 = im.crop(((W - cw) // 2, (H - chh) // 2, (W + cw) // 2, (H + chh) // 2)).resize((W, H), Image.BILINEAR)
    return ImageChops.add(im2, Image.new("RGB", (W, H), (int(150 * (1 - k)),) * 3))


def _s_hook(c, im, t, e):
    W, H = c.W, c.H
    if c.vis and c.loc:
        k = _ent(t, 0.0, 0.42)
        if c.gancho:                      # el gancho entra palabra por palabra: es lo primero que se lee y se oye
            nl_ = _titular(c, im, t, c.gancho.rstrip("."), W / 2, H * 0.13, int(W * 0.092), W - 2 * c.P)
            kb = _out(_ent(t, 0.04 + 0.085 * len(c.gancho.split()), 0.4))
            _pega(im, Image.new("RGBA", (int(W * 0.22 * kb) + 2, 6), C["lila"] + (255,)), W / 2, H * 0.13 + nl_ * W * 0.092 * 1.1 + 24, kb, "m")
        else:
            tit = _txt("ESTA NOCHE", 800, int(W * 0.125), C["texto"])
            _pega(im, V._escala(tit, 1.4 - 0.4 * _back(k)), W / 2, H * 0.20, _out(k * 3), "m", "m")
            kb = _out(_ent(t, 0.25, 0.5))
            _pega(im, Image.new("RGBA", (int(W * 0.22 * kb) + 2, 6), C["lila"] + (255,)), W / 2, H * 0.255, kb, "m")
            _pega(im, _txt("NBA · ANÁLISIS DEL PARTIDO", 600, 28, C["suave"], 6), W / 2, H * 0.285, kb, "m")
        tam, cy = int(min(300, H * 0.15)), H * 0.43
        _equipo(c, im, t, "v", W * 0.26, cy, tam, 0.3)
        _equipo(c, im, t, "l", W * 0.74, cy, tam, 0.45)
        kv = _ent(t, 0.6, 0.4)
        _pega(im, V._escala(_txt("VS", 800, 90, C["ambar"]), 0.5 + 0.5 * _back(kv)), W / 2, cy, _out(kv * 2), "m", "m")
        if c.detalle:
            kd = _out(_ent(t, 0.9, 0.4))
            _pega(im, _pill(c.detalle.upper(), C["lila"], 26), W / 2, H * 0.63 + 14 * (1 - kd), kd, "m")
    else:
        k = _ent(t, 0.0, 0.42)
        for i, ln in enumerate(_wrap(c.titulo or "Análisis de hoy", 800, int(W * 0.1), W - 2 * c.P, 3)):
            _pega(im, V._escala(_txt(ln, 800, int(W * 0.1), C["texto"]), 1.3 - 0.3 * _back(k)), W / 2,
                  H * 0.26 + i * int(W * 0.12), _out(k * 3), "m", "m")


def _s_fav(c, im, t, e):
    W, H, p = c.W, c.H, c.proy
    tam, cy = int(min(300, H * 0.15)), H * 0.42
    kz = _out(_ent(t, 0.2, 0.5))
    for lado, cx in (("v", W * 0.26), ("l", W * 0.74)):
        es_fav = lado == p["fav"] and not p["parejo"]
        esc = 1.0 if p["parejo"] else (1 + 0.18 * kz if es_fav else 1 - 0.14 * kz)
        a = 1.0 if (es_fav or p["parejo"]) else 1 - 0.45 * kz
        _equipo(c, im, t, lado, cx, cy, tam, 0.0, esc, a, nombre=False)
        ka = _out(_ent(t, 0.1, 0.4))
        _pega(im, _txt((c.nv if lado == "v" else c.nl).upper(), 800, 46, C["texto"]), cx, cy - tam * 0.72 - 20, ka * a, "m")
    ks = _ent(t, 0.85, 0.35)
    if ks > 0:
        capa = V._escala(_sello("PAREJO" if p["parejo"] else "FAVORITO"), 1.7 - 0.7 * _out(ks)).rotate(-9, expand=True, resample=Image.BICUBIC)
        cxs = W / 2 if p["parejo"] else (W * 0.74 if p["fav"] == "l" else W * 0.26)
        _pega(im, capa, cxs, cy + tam * 0.62, _out(ks * 2.5), "m", "m")
        _chispas(im, t, 1.05, cxs, cy + tam * 0.62, [C["ambar"], (255, 255, 255), C["lila"]], n=28, vel=460, seed=7)
    kb = _out(_ent(t, 1.15, 0.45))
    if kb > 0:
        lg = V._logo(int(W * 0.26))
        w, h = (lg.width if lg else 260) + 230, (lg.height if lg else 70) + 44
        x, y = (W - w) / 2, H * 0.60 + 14 * (1 - kb)
        _pega(im, V._card(w, h, h // 2, (8, 12, 30, 235), (78, 90, 150, 255), 2), x, y, kb)
        _pega(im, _txt("SEGÚN", 800, 28, C["suave"], 5), x + 42, y + h / 2, kb, "l", "m")
        if lg:
            _pega(im, lg, x + w - 34, y + h / 2, kb, "r", "m")
        else:
            _pega(im, _txt(MARCA.upper(), 800, 32, C["texto"], 3), x + w - 34, y + h / 2, kb, "r", "m")


def _s_marc(c, im, t, e):
    W, H, P, p = c.W, c.H, c.P, c.proy
    kp = _out(_ent(t, 0.0, 0.4))
    x, y, w, h = P, int(H * 0.16 + 20 * (1 - kp)), W - 2 * P, int(H * 0.215)
    V._tarjeta(im, x, y, w, h, kp, 30, fill=(10, 14, 34), borde=(78, 90, 150))
    _pega(im, _txt("PUNTOS ESPERADOS", 600, 26, C["suave"], 6), W / 2, y + 30, kp, "m")
    _pega(im, Image.new("RGBA", (3, int(h * 0.62)), (60, 72, 120, 255)), W / 2, y + h * 0.42, kp, "m", "m")
    kk = _ent(t, 0.3, 1.0)
    for lado, cx, val in (("v", x + w * 0.25, p["pv"]), ("l", x + w * 0.75, p["pl"])):
        _pega(im, c.insignia(lado, 78), cx, y + h * 0.31, kp, "m", "m")
        _pega(im, _txt(_digitos(val, kk, t), 800, int(H * 0.075), C["ambar"]), cx, y + h * 0.69, kp, "m", "m")
    tg = 1.7
    kg = _out(_ent(t, tg, 0.4))
    if kg > 0:
        r = min(int(W * 0.31), int(H * 0.19))
        cy = y + h + 30 + r
        kf = _out(_ent(t, tg + 0.1, 1.1))
        _gauge(im, W / 2, cy, r, p["prob_fav"] / 100 * kf, kg)
        _pega(im, _txt(f"{int(round(p['prob_fav'] * kf))}%", 800, int(W * 0.15), C["texto"]), W / 2, cy - r * 0.22, kg, "m", "m")
        _pega(im, _txt("PROB. DE VICTORIA", 600, 24, C["suave"], 5), W / 2, cy + r * 0.10, kg, "m")
        _pega(im, _txt((c.nl if p["fav"] == "l" else c.nv).upper(), 800, 40, C["texto"]), W / 2, cy + r * 0.10 + 52, kg, "m")


def _foto(c, datos, alto):
    clave = (id(datos), alto)
    if clave not in c._fotos:
        try:
            im = Image.open(V.io.BytesIO(datos)).convert("RGBA")
            bb = im.getchannel("A").getbbox()
            if bb:
                im = im.crop(bb)
            c._fotos[clave] = im.resize((max(1, int(im.width * alto / im.height)), alto), Image.LANCZOS)
        except Exception:  # noqa: BLE001
            c._fotos[clave] = None
    return c._fotos[clave]


def _s_jug(c, im, t, e):
    W, H, j = c.W, c.H, c.jugador
    col = tuple(j.get("color") or C["lila"])
    k = _out(_ent(t, 0.0, 0.5))
    _pega(im, _glow(int(W * 0.95), col), W / 2, H * 0.33, k * 0.9, "m", "m")
    foto = _foto(c, j["foto"], int(H * 0.36)) if j.get("foto") else None
    base = H * 0.50 + 80 * (1 - k)
    if foto:
        _pega(im, foto, W / 2, base, k, "m", "b")
    else:
        d = int(H * 0.22)
        ini = "".join(w[0] for w in str(j["nombre"]).split()[:2]).upper()
        _pega(im, V._escala(V._insignia(d, col, None, ini), 1.0), W / 2, base - d / 2, k, "m", "m")
    ape = " ".join(str(j["nombre"]).split()[1:]) or str(j["nombre"])
    kn = _out(_ent(t, 0.35, 0.4))
    nom = _txt(ape.upper(), 800, 66, C["texto"])
    w, h = nom.width + 110, 104
    x, y = (W - w) / 2, H * 0.525 + 20 * (1 - kn)
    V._tarjeta(im, int(x), int(y), w, h, kn, 22, fill=(10, 14, 34), borde=col, barra=col)
    _pega(im, nom, W / 2 + 6, y + h / 2, kn, "m", "m")
    kp = _out(_ent(t, 0.6, 0.4))
    pills = []
    if j.get("linea"):
        pills.append(_pill("LÍNEA " + str(j["linea"]).upper(), C["ambar"], 30, 28, 14, 3))
    if j.get("ppg") is not None:
        extra = f" · {j['mpg']:.0f} MIN" if j.get("mpg") else ""
        pills.append(_pill(f"PROMEDIA {j['ppg']:.1f} PTS{extra}", C["azul"], 26, 24, 12, 3))
    yy = H * 0.605 + 16 * (1 - kp)
    for pl in pills:
        _pega(im, pl, W / 2, yy, kp, "m")
        yy += pl.height + 16


# ----------------------------------------------------------------------------------------------------------------------
# Jugadores: duelo de figuras y baja clave
# ----------------------------------------------------------------------------------------------------------------------
def _ape_j(nombre):
    p = str(nombre).split()
    if len(p) >= 3 and p[-1].lower().strip(".") in ("jr", "sr", "ii", "iii", "iv"):
        return " ".join(p[-2:])
    return p[-1] if p else str(nombre)


def _col_j(c, j):
    e = c.vis if j.get("lado") == "v" else c.loc
    return tuple((e or {}).get("color") or C["lila"])


@lru_cache(maxsize=32)
def _foto_baja(datos_id, ancho_max, alto, datos):
    """Foto en blanco y negro con un velo rojo: el jugador «apagado»."""
    try:
        im = Image.open(V.io.BytesIO(datos)).convert("RGBA")
        bb = im.getchannel("A").getbbox()
        if bb:
            im = im.crop(bb)
        im = im.resize((max(1, int(im.width * alto / im.height)), alto), Image.LANCZOS)
        a = im.getchannel("A")
        gris = ImageEnhance.Brightness(im.convert("L").convert("RGB")).enhance(0.8)
        rojo = Image.new("RGB", gris.size, (200, 30, 50))
        out = Image.blend(gris, rojo, 0.28).convert("RGBA")
        out.putalpha(a)
        return out
    except Exception:  # noqa: BLE001
        return None


def _retrato(c, j, alto, col, apagado=False):
    """Foto del jugador (o sus iniciales si no hay foto)."""
    if j.get("foto"):
        f = _foto_baja(id(j["foto"]), 0, alto, j["foto"]) if apagado else _foto(c, j["foto"], alto)
        if f is not None:
            return f
    d = int(alto * 0.8)
    ini = "".join(w[0] for w in str(j["nombre"]).split()[:2]).upper()
    return V._insignia(d, col, None, ini)


def _s_duelo(c, im, t, e):
    """Las dos figuras cara a cara, con sus puntos por partido contando."""
    W, H = c.W, c.H
    a, b = e.data["a"], e.data["b"]
    k0 = _out(_ent(t, 0.0, 0.4))
    _pega(im, _pill("LAS FIGURAS", C["ambar"], 24), W / 2, H * 0.135 - 10 * (1 - k0), k0, "m")
    for j, cx, sg in ((a, W * 0.27, -1), (b, W * 0.73, 1)):
        col = _col_j(c, j)
        k = _out(_ent(t, 0.05, 0.55))
        kb = _back(_ent(t, 0.05, 0.55))
        _pega(im, _glow(int(W * 0.66), col), cx, H * 0.31, k * 0.9, "m", "m")
        ret = _retrato(c, j, int(H * 0.27), col)
        _pega(im, V._escala(ret, 1.0 + 0.05 * _ent(t, 0.0, 2.4)), cx + sg * (1 - kb) * W * 0.45, H * 0.465, k, "m", "b")
        kn = _out(_ent(t, 0.45, 0.35))
        ape = _ape_j(j["nombre"]).upper()
        sz = 46
        while sz > 28 and V._ancho(ape, 800, sz) > W * 0.40 - 60:
            sz -= 2
        nom = _txt(ape, 800, sz, C["texto"])
        w, h = int(W * 0.40), 88
        yy = int(H * 0.485 + 24 * (1 - kn))
        V._tarjeta(im, int(cx - w / 2), yy, w, h, kn, 20, fill=(10, 14, 34), borde=col, barra=col)
        _pega(im, nom, cx + 6, yy + h / 2, kn, "m", "m")
        ks = _out(_ent(t, 0.7, 0.5))
        val = int(round(float(j.get("ppg") or 0)))
        _pega(im, _txt(_digitos(val, ks, t), 800, 130, C["ambar"], 7), cx, H * 0.595 + 14 * (1 - ks), ks, "m", "m")
        _pega(im, _txt("PTS POR PARTIDO", 600, 22, C["suave"], 4), cx, H * 0.648, ks, "m", "m")
        _pega(im, _txt(str(j.get("equipo", "")).upper(), 800, 24, col, 4), cx, H * 0.683, ks, "m", "m")
    kv = _back(_ent(t, 0.55, 0.45))
    _pega(im, V._escala(_txt("VS", 800, 96, C["ambar"], 7), 0.3 + 0.7 * kv), W / 2, H * 0.33, _out(kv * 2), "m", "m")
    _chispas(im, t, 0.95, W / 2, H * 0.33, [C["ambar"], (255, 255, 255), _col_j(c, a), _col_j(c, b)], n=36, seed=5)


@lru_cache(maxsize=8)
def _sello_rojo(txt):
    t = _txt(txt, 800, 92, (255, 255, 255), 5)
    w, h = t.width + 80, t.height + 36
    capa = V._card(w, h, 16, (200, 28, 52, 235), (255, 255, 255, 255), 6).copy()
    capa.alpha_composite(t, ((w - t.width) // 2, (h - t.height) // 2))
    return capa.rotate(12, expand=True, resample=Image.BICUBIC)


def _s_baja(c, im, t, e):
    """Una baja clave: foto apagada, sello rojo que cae de golpe y los puntos que se pierden."""
    W, H = c.W, c.H
    j = e.data["j"]
    col = C["rojo"]
    k0 = _out(_ent(t, 0.0, 0.4))
    k = _out(_ent(t, 0.0, 0.5))
    _pega(im, _glow(int(W * 0.95), col), W / 2, H * 0.34, k * 0.85, "m", "m")
    ret = _retrato(c, j, int(H * 0.32), _col_j(c, j), apagado=True)
    _pega(im, V._escala(ret, 1.0 + 0.07 * _ent(t, 0.0, 2.4)), W / 2, H * 0.52 + 70 * (1 - k), k, "m", "b")
    _pega(im, _pill(f"BAJA CLAVE · {str(j.get('equipo', '')).upper()}".strip(" ·"), col, 24), W / 2, H * 0.135 - 10 * (1 - k0), k0, "m")
    # sello: entra grande y se estampa
    ts = _ent(t, 0.5, 0.18)
    if ts > 0:
        esc = 1.0 + 1.5 * (1 - _out(ts))
        txt = "FUERA" if j.get("fuera") else "DUDA"
        _pega(im, V._escala(_sello_rojo(txt), esc), W / 2, H * 0.43, min(1.0, ts * 3), "m", "m")
    _chispas(im, t, 0.62, W / 2, H * 0.43, [C["rojo"], (255, 255, 255), C["ambar"]], n=40, seed=3)
    kn = _out(_ent(t, 0.35, 0.4))
    ape = _ape_j(j["nombre"]).upper()
    nom = _txt(ape, 800, 64, C["texto"])
    w, h = nom.width + 110, 102
    y = H * 0.545 + 20 * (1 - kn)
    V._tarjeta(im, int((W - w) / 2), int(y), w, h, kn, 22, fill=(10, 14, 34), borde=col, barra=col)
    _pega(im, nom, W / 2 + 6, y + h / 2, kn, "m", "m")
    if j.get("ppg"):
        kp = _out(_ent(t, 0.8, 0.5))
        val = int(round(float(j["ppg"])))
        _pega(im, _txt("-" + _digitos(val, kp, t), 800, 150, col, 8), W / 2, H * 0.655 + 14 * (1 - kp), kp, "m", "m")
        _pega(im, _txt("PUNTOS MENOS POR PARTIDO", 600, 26, C["suave"], 4), W / 2, H * 0.705, kp, "m", "m")


# ----------------------------------------------------------------------------------------------------------------------
# Íconos grandes para las escenas de claves (dibujados con Pillow, sin archivos): menos texto, más imagen
# ----------------------------------------------------------------------------------------------------------------------
def _tipo_icono(titulo):
    n = V._norm(titulo)
    for clave, tipo in (("baja", "baja"), ("lesion", "baja"), ("rotacion", "baja"), ("ultimo", "forma"), ("forma", "forma"),
                        ("racha", "forma"), ("temporada", "forma"), ("cansancio", "descanso"), ("descanso", "descanso"),
                        ("handicap", "handicap"), ("total", "total"), ("proyec", "objetivo"), ("moneyline", "handicap"),
                        ("cara", "duelo"), ("h2h", "duelo"), ("casa", "duelo"), ("defensa", "duelo"), ("ataque", "objetivo")):
        if clave in n:
            return tipo
    return "estrella"


@lru_cache(maxsize=32)
def _icono(tipo, d, col):
    """Insignia circular con un dibujo grande de la clave (cruz, llama, luna, balanza, medidor, diana, duelo, estrella)."""
    S = 3
    N = d * S
    im = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    m = Image.new("L", (N, N), 0)
    ImageDraw.Draw(m).ellipse([N * 0.2, N * 0.2, N * 0.8, N * 0.8], fill=190)
    m = m.filter(ImageFilter.GaussianBlur(N * 0.06))
    g = Image.new("RGBA", (N, N), tuple(col) + (0,))
    g.putalpha(m)
    im.alpha_composite(g)
    dr = ImageDraw.Draw(im)
    pad = int(N * 0.16)
    dr.ellipse([pad, pad, N - pad, N - pad], fill=(10, 14, 34, 255), outline=tuple(col) + (255,), width=int(N * 0.018))
    blanco, c = (255, 255, 255, 255), tuple(col) + (255,)
    cx = cy = N / 2
    r = N * 0.20
    w = int(N * 0.05)
    if tipo == "baja":      # cruz médica con una raya de «fuera»
        a, b = r * 0.36, r * 1.0
        dr.polygon([(cx - a, cy - b), (cx + a, cy - b), (cx + a, cy - a), (cx + b, cy - a), (cx + b, cy + a), (cx + a, cy + a),
                    (cx + a, cy + b), (cx - a, cy + b), (cx - a, cy + a), (cx - b, cy + a), (cx - b, cy - a), (cx - a, cy - a)], fill=c)
        dr.line([(cx - r * 1.25, cy + r * 1.25), (cx + r * 1.25, cy - r * 1.25)], fill=blanco, width=int(w * 1.1))
    elif tipo == "forma":   # flecha de racha al alza
        pts = [(cx - r * 1.2, cy + r * 0.9), (cx - r * 0.35, cy + r * 0.1), (cx + r * 0.1, cy + r * 0.5), (cx + r * 1.15, cy - r * 0.7)]
        dr.line(pts, fill=c, width=int(w * 1.3), joint="curve")
        x2, y2 = pts[-1]
        dr.polygon([(x2 + r * 0.25, y2 - r * 0.25), (x2 - r * 0.55, y2 - r * 0.15), (x2 + r * 0.15, y2 + r * 0.55)], fill=c)
        for i, h in enumerate((0.45, 0.8, 1.15)):
            x = cx - r * 1.1 + i * r * 0.55
            dr.rounded_rectangle([x, cy + r * 1.3 - h * r, x + r * 0.32, cy + r * 1.3], int(r * 0.08), fill=blanco)
    elif tipo == "descanso":   # luna
        dr.ellipse([cx - r * 1.05, cy - r * 1.05, cx + r * 1.05, cy + r * 1.05], fill=c)
        dr.ellipse([cx - r * 0.45, cy - r * 1.3, cx + r * 1.45, cy + r * 0.7], fill=(10, 14, 34, 255))
        for dx, dy, k in ((0.7, 0.95, 0.12), (1.05, 0.45, 0.08)):
            dr.ellipse([cx + r * dx - r * k, cy + r * dy - r * k, cx + r * dx + r * k, cy + r * dy + r * k], fill=blanco)
    elif tipo == "handicap":   # balanza
        dr.line([(cx, cy - r * 1.1), (cx, cy + r * 1.1)], fill=blanco, width=w)
        dr.line([(cx - r * 1.2, cy - r * 0.7), (cx + r * 1.2, cy - r * 0.7)], fill=blanco, width=w)
        for sx in (-1, 1):
            x = cx + sx * r * 1.2
            dr.line([(x, cy - r * 0.7), (x - r * 0.5, cy + r * 0.3)], fill=c, width=int(w * 0.5))
            dr.line([(x, cy - r * 0.7), (x + r * 0.5, cy + r * 0.3)], fill=c, width=int(w * 0.5))
            dr.pieslice([x - r * 0.55, cy - r * 0.05, x + r * 0.55, cy + r * 0.75], 0, 180, fill=c)
        dr.rounded_rectangle([cx - r * 0.6, cy + r * 1.05, cx + r * 0.6, cy + r * 1.25], int(r * 0.08), fill=blanco)
    elif tipo == "total":   # medidor / marcador
        dr.arc([cx - r * 1.3, cy - r * 1.1, cx + r * 1.3, cy + r * 1.5], 180, 360, fill=blanco, width=int(w * 1.1))
        dr.arc([cx - r * 1.3, cy - r * 1.1, cx + r * 1.3, cy + r * 1.5], 250, 330, fill=c, width=int(w * 1.1))
        dr.line([(cx, cy + r * 0.2), (cx + r * 0.7, cy - r * 0.65)], fill=c, width=int(w * 0.9))
        dr.ellipse([cx - r * 0.2, cy, cx + r * 0.2, cy + r * 0.4], fill=blanco)
    elif tipo == "objetivo":   # diana
        for k, f in ((1.25, blanco), (0.9, (10, 14, 34, 255)), (0.6, c), (0.28, blanco)):
            dr.ellipse([cx - r * k, cy - r * k, cx + r * k, cy + r * k], fill=f)
        dr.line([(cx, cy), (cx + r * 1.3, cy - r * 1.3)], fill=blanco, width=int(w * 0.6))
    elif tipo == "duelo":   # dos escudos enfrentados
        for sx, cc in ((-1, blanco), (1, c)):
            x = cx + sx * r * 0.62
            dr.polygon([(x - r * 0.55, cy - r * 0.9), (x + r * 0.55, cy - r * 0.9), (x + r * 0.55, cy + r * 0.1),
                        (x, cy + r * 1.05), (x - r * 0.55, cy + r * 0.1)], fill=cc)
    else:   # estrella
        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * math.pi / 5
            rr = r * 1.3 if i % 2 == 0 else r * 0.55
            pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
        dr.polygon(pts, fill=c)
    return im.resize((d, d), Image.LANCZOS)



def _s_clave(c, im, t, e):
    W, H, P = c.W, c.H, c.P
    d = e.data
    col = d["color"]
    k = _ent(t, 0.0, 0.4)
    alto = H >= 1800        # en 4:5 no cabe el ícono grande: se usa el diseño compacto de antes
    _pega(im, _pill(f"CLAVE {d['idx']} / {d['n']}", col, 24), W / 2, H * 0.135 - 10 * (1 - _out(k)), _out(k * 2), "m")
    y_tit = H * 0.20
    if alto:
        di = int(W * 0.36)
        ki = _out(_ent(t, 0.0, 0.5))
        ic = _icono(_tipo_icono(d["titulo"]), di, tuple(col))
        flota = 6 * math.sin(t * 3.2)
        _anillo(im, t, 0.25, W // 2, int(H * 0.275), int(di * 0.34), tuple(col))
        _pega(im, V._escala(ic, 0.6 + 0.4 * _back(_ent(t, 0.0, 0.5))), W / 2, H * 0.275 + flota, _out(ki * 3), "m", "m")
        y_tit = H * 0.395
    sz = int(W * 0.105)
    while sz > 54:
        lineas = _wrap(d["titulo"], 800, sz, W - 2 * P, 2)
        if len(lineas) <= 2 and all(V._ancho(l, 800, sz) <= W - 2 * P for l in lineas):
            break
        sz -= 6
    lineas = _wrap(d["titulo"], 800, sz, W - 2 * P, 2)
    for i, ln in enumerate(lineas):
        _pega(im, V._escala(_txt(ln, 800, sz, C["texto"]), 1.35 - 0.35 * _back(k)), W / 2, y_tit + i * int(sz * 1.12),
              _out(k * 3), "m", "m")
    yb = y_tit + len(lineas) * int(sz * 1.12) + 6
    kb = _out(_ent(t, 0.2, 0.45))
    _pega(im, Image.new("RGBA", (int(W * 0.2 * kb) + 2, 6), tuple(col) + (255,)), W / 2, yb, kb, "m")
    kc = _out(_ent(t, 0.3, 0.5))
    px = (56 if len(d["detalle"]) <= 60 else 44) if alto else 52
    ancho = W - 2 * P - 100
    detalle = d["detalle"]
    if alto and len(detalle) > 110:      # menos texto: la idea ya la cuenta el ícono
        detalle = detalle[:107].rsplit(" ", 1)[0] + "…"
    nl = len(_wrap(detalle, 600, px, ancho))
    ch = int(nl * px * 1.34 + 90)
    y = int((yb + 40 if alto else H * 0.34) + 40 * (1 - kc))
    V._tarjeta(im, P, y, W - 2 * P, ch, kc, 28, fill=(14, 19, 44), borde=V._mezcla(C["linea"], col, 0.55), barra=col)
    _texto_color(im, detalle, P + 56, y + 44, ancho, px, kc)


def _s_picks(c, im, t, e):
    V._picks(c, im, t)
    if c.cuota_total and e.shakes:                       # al aparecer la cuota total, lluvia de confeti
        _confeti(im, t, e.shakes[0], c.W, c.H, [C["verde"], C["ambar"], (255, 255, 255), C["lila"]], n=30, seed=9)


def _s_cta(c, im, t, e):
    W, H, P = c.W, c.H, c.P
    k = _ent(t, 0.0, 0.4)
    sl = V._escala
    off = 0.0
    _confeti(im, t, 0.15, W, H, [C["verde"], C["ambar"], (255, 255, 255), c.fx_ca if getattr(c, "arena", False) else C["lila"]], n=30, seed=13)
    if c.vis and c.loc:
        sz = int(W * 0.11)
        off = max(0.0, H * 0.165 + sz * 1.1 + sz * 0.6 + 100 - H * 0.345)     # en formatos bajos (4:5) baja todo lo de debajo
        _pega(im, sl(_txt("¿" + c.nv.upper(), 800, sz, c.vis["color"]), 1.35 - 0.35 * _back(k)), W / 2, H * 0.165, _out(k * 3), "m", "m")
        k2 = _ent(t, 0.15, 0.4)
        _pega(im, sl(_txt("O " + c.nl.upper() + "?", 800, sz, c.loc["color"]), 1.35 - 0.35 * _back(k2)), W / 2, H * 0.165 + sz * 1.1,
              _out(k2 * 3), "m", "m")
        k3 = _ent(t, 0.3, 0.5)
        tam, cy = 170, H * 0.345 + off
        _pega(im, sl(c.insignia("v", tam), 0.4 + 0.6 * _back(k3)), W * 0.24, cy, _out(k3 * 2), "m", "m")
        _pega(im, sl(c.insignia("l", tam), 0.4 + 0.6 * _back(k3)), W * 0.76, cy, _out(k3 * 2), "m", "m")
        _pega(im, sl(_balon(110), 0.4 + 0.6 * _back(k3)), W / 2, cy, _out(k3 * 2), "m", "m")
    else:
        _pega(im, sl(_txt("¿Y TÚ QUÉ OPINAS?", 800, int(W * 0.095), C["texto"]), 1.3 - 0.3 * _back(k)), W / 2, H * 0.2, _out(k * 3), "m", "m")
    kp = _out(_ent(t, 0.5, 0.4))
    pulso = 1 + 0.025 * math.sin(t * 7)
    pill = _pill("COMENTA Y SÍGUEME PARA MÁS", C["texto"], 28, 34, 18, 3, True)
    _pega(im, sl(pill, pulso), W / 2, H * 0.455 + off + 14 * (1 - kp), kp, "m", "m")
    kl = _out(_ent(t, 0.8, 0.5))
    lg = V._logo(int(W * 0.62))
    if lg:
        _pega(im, lg, W / 2, H * 0.55 + off + 14 * (1 - kl), kl, "m", "m")
    else:
        _pega(im, _txt(MARCA.upper(), 800, 90, C["texto"], 4), W / 2, H * 0.55 + off, kl, "m", "m")
    if c.firma:
        _pega(im, _pill(c.firma, C["lila"], 30, 30, 14, 3), W / 2, H * 0.625 + off, kl, "m")
    for i, s in enumerate((["Datos de ESPN al " + c.fecha_datos + "."] if c.fecha_datos else []) + ["Análisis estadístico, no una garantía.", "Solo +18 · Juega con responsabilidad"]):
        _pega(im, _txt(s, 400, 26, C["suave"]), W / 2, H * 0.665 + off + i * 36, kl, "m")


# ----------------------------------------------------------------------------------------------------------------------
# Escenas: texto, tiempos y efectos
# ----------------------------------------------------------------------------------------------------------------------
class _EscP(V._Esc):
    def __init__(self, nombre, base, fn, narr, caption, sfx=(), shakes=(), **data):
        super().__init__(nombre, base, narr, fn)
        self.caption, self.sfx, self.shakes, self.data, self.chunks = caption, list(sfx), list(shakes), data, []


def _voz_texto(s):
    s = str(s)
    s = re.sub(r"(?<=\d)\.5(?!\d)", " y medio", s)                       # 8.5 -> «8 y medio» (suena natural)
    s = re.sub(r"(\d+)\.(\d+)", r"\1 coma \2", s)                        # 3.6 -> «3 coma 6»
    s = re.sub(r"(\d+)-(\d+)", r"\1 a \2", s)
    s = s.replace("%", " por ciento").replace("·", ",")
    return _hablar_pts(s)


def _hablar_pts(s):
    return V._hablar(s)


# ----------------------------------------------------------------------------------------------------------------------
# Voz: guion hablado y toma continua
# ----------------------------------------------------------------------------------------------------------------------
def _limpio_voz(t):
    """Texto listo para que lo lea una voz: marca con pronunciación, sin símbolos raros y siempre con punto final."""
    t = re.sub(r"\bScore\s?Line\b", "Scor Láin", str(t), flags=re.I)
    t = re.sub(r"\bJr\.", "junior", t)
    t = t.replace("back-to-back", "back to back").replace("·", ",").replace("…", "")
    t = re.sub(r"\s+", " ", t).strip(" ,;")
    return t if not t or t[-1] in ".?!" else t + "."


def _hablado(c, e, k):
    """Reescribe lo que se NARRA (no lo que se lee en pantalla) como lo diría una persona: con conectores y ritmo."""
    n, d, t = e.nombre, (e.data or {}), (e.narr or "")
    try:
        if n == "baja":
            j = d["j"]
            ape, eq = _ape_j(j["nombre"]), str(j.get("equipo", ""))
            pts = int(round(float(j["ppg"]))) if j.get("ppg") else None
            if k == 0:
                pre_b = "Y aquí está: " if re.search(r"baja|detalle", c.gancho or "", re.I) else "Ojo con esto: "
                t = (f"{pre_b}{ape} no juega" if j.get("fuera") else f"{pre_b}{ape} es duda") + (f" en {eq}" if eq else "")
                t += f", y se van {pts} puntos por partido." if pts else "."
            else:
                t = f"Y por el otro lado, {ape} " + ("tampoco juega" if j.get("fuera") else "también es duda") + (f": {pts} puntos menos." if pts else ".")
        elif n == "duelo":
            a, b = d["a"], d["b"]
            pa, pb = int(round(float(a.get("ppg") or 0))), int(round(float(b.get("ppg") or 0)))
            t = (f"Y mira quiénes mandan esta noche: {_ape_j(a['nombre'])}, con {pa} puntos por partido, y {_ape_j(b['nombre'])}, con {pb}." if pa and pb
                 else f"Las figuras de la noche: {_ape_j(a['nombre'])} y {_ape_j(b['nombre'])}.")
        elif n == "fav":
            cap = e.caption or ""
            if "favorito a " in cap:
                t = f"Y nuestro cálculo da favorito a {cap.split('favorito a ')[-1].rstrip('.')}."
            elif "parejo" in cap:
                t = "Y ojo, que es un partido parejo."
        elif n == "marc":
            m = re.match(r"Marcador esperado: (\d+) a (\d+)\. (.+), (\d+) por ciento para ganar\.", t)
            if m:
                t = f"Esperamos un {m.group(1)} a {m.group(2)}, y {m.group(3)} tiene {m.group(4)} por ciento de probabilidad."
        elif n == "clave":
            tit = V._norm(d.get("titulo", ""))
            pre = ("Mirando la forma, " if "forma" in tit else "Ahora sí, tu jugada: " if "handicap" in tit else
                   "Y en el total: " if "total" in tit else "Ojo con el descanso: " if "descanso" in tit else
                   "Mira la defensa: " if "defensa" in tit else "Y el ataque: " if "ataque" in tit else
                   "Y en casa y fuera: " if "casa" in tit else "Y ojo con el cara a cara: " if "cara" in tit else "")
            curada = c.voz_map.get(re.sub(r"\s+", " ", str(d.get("detalle", "")).strip().rstrip(".")).lower())
            if curada:                                # versión hablada escrita a propósito: se dice tal cual, sin recortes
                return _limpio_voz(_voz_texto(curada))
            cuerpo = _voz_texto(d.get("detalle", t))
            if pre and ": " in cuerpo[:40]:
                cuerpo = cuerpo.replace(": ", ", ", 1)
            t = pre + cuerpo
            fr, acum = [], 0
            for f_ in _dividir_frases(t):          # se dicen las primeras frases hasta ~18 palabras; el veredicto lo da el cierre
                if fr and acum + len(f_.split()) > 18:
                    break
                fr.append(f_)
                acum += len(f_.split())
            t = " ".join(fr)
        elif n == "picks":
            t = t.replace("La jugada: ", "Entonces, la jugada es: ", 1)
            t = re.sub(r"\bHandicap\s+", "", t)                       # corto: el handicap ya se explicó en su clave
            for full, short in ((c.vis or {}).get("nombre"), c.nv), ((c.loc or {}).get("nombre"), c.nl):
                if full:
                    t = t.replace(full, short)
        elif n == "hook":
            t = _voz_texto(t)
    except Exception:  # noqa: BLE001
        pass
    return _limpio_voz(t)


def _dividir_frases(txt):
    return [x for x in re.split(r"(?<=[.!?])\s+", str(txt).strip()) if x.strip()]


def _huecos(ff, ruta, dur):
    """Silencios de un audio: [(inicio, fin)]."""
    r = subprocess.run([ff, "-hide_banner", "-nostats", "-i", str(ruta), "-af", "silencedetect=noise=-36dB:d=0.12", "-f", "null", "-"],
                       capture_output=True, text=True)
    ini, out = None, []
    for ln in r.stderr.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", ln)
        if m:
            ini = max(0.0, float(m.group(1)))
            continue
        m = re.search(r"silence_end: ([\d.]+)", ln)
        if m and ini is not None:
            out.append((ini, float(m.group(1))))
            ini = None
    if ini is not None:
        out.append((ini, dur))
    return out


def _cortes(ff, ruta, textos, dur):
    """(inicio_del_habla, fin_del_habla, [instantes en que termina cada escena menos la última]) dentro de una toma continua.
    Si la voz hizo una pausa clara por cada frase, se corta en esas pausas; si no, se reparte por letras y se ajusta al silencio más cercano."""
    huecos = _huecos(ff, ruta, dur)
    ini = huecos[0][1] if huecos and huecos[0][0] <= 0.08 else 0.0
    fin = huecos[-1][0] if huecos and huecos[-1][1] >= dur - 0.08 and huecos[-1][0] > ini else dur
    internos = [(a, b) for a, b in huecos if a > ini + 0.05 and b < fin - 0.05]
    frases = [len(_dividir_frases(t)) or 1 for t in textos]
    S = sum(frases)
    cortes, cum = [], 0
    if S > 1 and len(internos) >= S - 1:
        largos = sorted(sorted(internos, key=lambda h: h[1] - h[0], reverse=True)[:S - 1])      # los S-1 silencios más largos, en orden
        for f in frases[:-1]:
            cum += f
            a, b = largos[cum - 1]
            cortes.append((a + b) / 2)
        return ini, fin, cortes
    pesos = [len(re.sub(r"\W", "", t)) or 1 for t in textos]
    tot, acu, prev = sum(pesos), 0, ini
    for p in pesos[:-1]:
        acu += p
        est = ini + (fin - ini) * acu / tot
        cand = sorted((abs((a + b) / 2 - est), (a + b) / 2) for a, b in internos if (a + b) / 2 > prev + 0.4)
        cc = cand[0][1] if cand and cand[0][0] <= 0.9 else est
        cortes.append(cc)
        prev = cc
    return ini, fin, cortes


def _masterizar(ff, entrada, salida):
    """Da cuerpo y nivel parejo a la voz: quita graves y agudos sobrantes, realza la presencia, comprime y sube a un nivel fijo."""
    r = subprocess.run([ff, "-hide_banner", "-nostats", "-i", str(entrada), "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"mean_volume: (-?[\d.]+) dB", r.stderr)
    ganancia = max(-6.0, min(18.0, -20.0 - float(m.group(1)))) if m else 0.0
    cadena = ("highpass=f=75,lowpass=f=12500,equalizer=f=220:t=q:w=1:g=1.5,equalizer=f=3200:t=q:w=1.2:g=2,"
              "acompressor=threshold=-22dB:ratio=2.5:attack=8:release=90:makeup=1,"
              f"volume={ganancia:.1f}dB,alimiter=limit=0.9")
    V._correr([ff, "-y", "-loglevel", "error", "-i", str(entrada), "-af", cadena, "-ar", "44100", "-ac", "2", str(salida)], "masterizar la voz")


def _acelerar_wav(ff, ruta, factor, destino):
    """Acelera un audio sin cambiar el tono y lo deja en WAV (PCM): es el formato que se vuelve a leer sin problemas al mezclar."""
    V._correr([ff, "-y", "-loglevel", "error", "-i", str(ruta), "-filter:a", f"atempo={factor:.3f}", "-c:a", "pcm_s16le",
               "-ar", "44100", "-ac", "2", str(destino)], "acelerar voz")


def _voz_continua(ff, tmp, esc, voz, c, avisos, say):
    """Una sola toma de voz para todo el video (entonación y respiración continuas), cortada por escenas en las pausas.
    Devuelve (ok, motor). Si algo falla, el llamador usa la voz por escenas."""
    con_voz = [e for e in esc if (e.narr or "").strip()]
    if not con_voz:
        return False, None
    k = {}
    for e in con_voz:
        i = k.get(e.nombre, 0)
        k[e.nombre] = i + 1
        e.narr_voz = _hablado(c, e, i)
    textos = [e.narr_voz for e in con_voz]
    toma = tmp / "toma.mp3"
    motor = V._tts(" ".join(textos), toma, voz)
    dur = V._duracion(ff, toma) if motor else None
    if not motor or not dur or dur < 2:
        return False, None
    ini, fin, cortes = _cortes(ff, toma, textos, dur)
    maestra = tmp / "toma_m.wav"
    _masterizar(ff, toma, maestra)
    lim = [max(0.0, ini - 0.05)] + cortes + [min(dur, fin + 0.25)]
    segs = []
    for i, e in enumerate(con_voz):
        a, b = lim[i], lim[i + 1]
        if b - a < 0.4:
            return False, None
        ruta = tmp / f"seg{i}.wav"
        fade = f"afade=t=in:d=0.012,afade=t=out:st={max(0.0, b - a - 0.012):.3f}:d=0.012"
        V._correr([ff, "-y", "-loglevel", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(maestra), "-af", fade, str(ruta)], "cortar la voz")
        if not V._duracion(ff, ruta):
            return False, None
        segs.append((e, ruta, b - a))
    anim = lambda e: getattr(e, "anim", e.base)
    f = 1.0
    while f < 1.25 and sum(max(anim(e), d / f + 0.05) for e, _, d in segs) + sum(anim(e) for e in esc if e not in con_voz) > c.max_s + 0.1:
        f = round(f + 0.05, 2)
    if f > 1.0:
        say(0.04, "Ajustando la voz al tiempo máximo…")
    for i, (e, ruta, d) in enumerate(segs):
        if f > 1.0:
            nuevo = tmp / f"seg{i}f.wav"
            _acelerar_wav(ff, ruta, f, nuevo)
            ruta, d = nuevo, V._duracion(ff, nuevo) or d / f
        e.audio, e.dur_a, e.lead = ruta, d, 0.0
        e.min = max(anim(e), d + 0.05)
    for e in esc:
        if e not in con_voz:
            e.min = anim(e)
    if sum(e.min for e in esc) > c.max_s + 0.5:
        avisos.append(f"La voz no cabe en {c.max_s:.0f} s: el video dura {sum(e.min for e in esc):.0f} s. Acorta la explicación.")
    return True, motor


def _dur_est(base, narr, caption, narrar):
    if narrar:
        palabras = len(str(narr).split())
        return max(base, 0.15 + palabras / 2.9 + 0.3 * len(_dividir_frases(narr)))
    return max(base, 0.3 + len(caption.split()) / 3.3 + 0.3)


def _color_clave(titulo):
    n = V._norm(titulo)
    for clave, col in (("baja", C["rojo"]), ("ultimo", C["verde"]), ("forma", C["verde"]), ("temporada", C["verde"]),
                       ("cansancio", C["ambar"]), ("descanso", C["ambar"]), ("handicap", C["lila"]), ("total", C["ambar"]),
                       ("proyec", C["azul"]), ("moneyline", C["verde"]), ("defensa", C["azul"]), ("ataque", C["azul"]),
                       ("casa", C["verde"]), ("cara", C["lila"])):
        if clave in n:
            return col
    return C["lila"]


def _claves(c):
    out = []
    for i, p in enumerate(c.puntos[:9]):
        p = p.strip().rstrip(".")
        m = re.match(r"^([^:]{3,34}):\s*(.+)$", p)
        if m and len(m.group(1).split()) <= 5:
            titulo, detalle = m.group(1).strip(), m.group(2).strip()
        else:
            titulo, detalle = f"Clave {i + 1}", p
        if len(detalle) > 150:
            detalle = detalle[:147].rsplit(" ", 1)[0] + "…"
        out.append((titulo.upper(), detalle))
    return out


def _armar(c, narrar):
    """Elige y ordena las escenas para que el video no pase de `c.max_s` segundos."""
    nv, nl, p = c.nv, c.nl, c.proy
    marca = MARCA
    obl, opc = {}, []

    # portada
    cap = f"Esta noche, {nv} contra {nl}:" if c.vis and c.loc else (c.titulo or "Análisis de hoy")
    if c.gancho:
        cap = c.gancho
    obl["hook"] = _EscP("hook", 2.0, _s_hook, c.gancho or (f"Esta noche, {nv} contra {nl}." if c.vis and c.loc else cap), cap,
                        [(0, "drop"), (0.02, "crowd"), (0.05, "hit"), (0.3, "pop"), (0.45, "pop"), (0.62, "hit")], [0.05, 0.62])
    # la jugada
    if c.picks:
        frases, vis_txt = [], []
        for pk in c.picks:
            m, s, lin = pk["mercado"], pk["seleccion"], pk["linea"]
            if m == "Total":
                num = re.sub(r"^[+\-−–]\s*", "", lin)
                frases.append(f"Total {s.lower()} {num}")
                vis_txt.append(f"Total {s.lower()} {num}")
            else:
                frases.append(f"{m} {s} {lin}".strip())
                vis_txt.append(f"{s} {lin}".strip())
        n = len(c.picks)
        narr = "La jugada: " + ", ".join(_voz_texto(f) for f in frases) + "."
        cap = "La jugada: " + ", ".join(vis_txt)
        if c.cuota_total:
            narr += f" Cuota total, {_voz_texto(f'{c.cuota_total:.2f}')}."
            cap += f". Cuota total {c.cuota_total:.2f}"
        tc = 0.3 + 0.3 * n + 0.1
        sfx = [(0, "whoosh")] + [(0.3 + 0.3 * i, "pop") for i in range(n)]
        if c.cuota_total:
            sfx += [(tc + 0.1 + 0.07 * i, "tick") for i in range(12)] + [(tc + 0.95, "hit"), (tc + 1.0, "ding")]
        obl["picks"] = _EscP("picks", 3.0 + 0.3 * n + (0.5 if c.cuota_total else 0) + (0.4 if c.confianza else 0), _s_picks,
                             narr, cap, sfx, [tc + 1.0] if c.cuota_total else [])
    # cierre
    cap = f"¿{nv} o {nl}? Comenta." if c.vis and c.loc else "¿Y tú qué opinas? Escríbelo en los comentarios."
    if c.cierre:
        cap = c.cierre
    obl["cta"] = _EscP("cta", 2.6, _s_cta, _voz_texto(cap), cap, [(0, "whoosh"), (0.1, "hit"), (0.15, "crowd"), (0.5, "pop")], [0.1])

    # opcionales, por prioridad
    if p:
        fav = c.nl if p["fav"] == "l" else c.nv
        cap = f"Partido parejo, según {marca}." if p["parejo"] else f"{marca} ve favorito a {fav}."
        opc.append(("fav", _EscP("fav", 2.0, _s_fav, cap, cap, [(0, "whoosh"), (0.2, "pop"), (0.9, "hit")], [0.9])))
        pf, pd_ = (p["pl"], p["pv"]) if p["fav"] == "l" else (p["pv"], p["pl"])
        cap = f"Marcador: {pf} a {pd_}. {fav}, {p['prob_fav']}%."
        narr = f"Marcador esperado: {pf} a {pd_}. {fav}, {p['prob_fav']} por ciento para ganar."
        sfx = [(0, "whoosh")] + [(0.3 + 0.07 * i, "tick") for i in range(14)] + [(0.9, "riser"), (1.35, "hit"), (1.7, "whoosh")] + \
              [(1.8 + 0.09 * i, "tick") for i in range(12)] + [(3.0, "hit")]
        opc.append(("marc", _EscP("marc", 4.0, _s_marc, narr, cap, sfx, [1.35, 3.0])))
    cl = _claves(c)
    bajas_j = [j for j in c.jugadores if j.get("rol") == "baja"][:2]
    figuras = {j.get("lado"): j for j in c.jugadores if j.get("rol") == "figura"}
    if bajas_j:                                   # la baja ya sale como escena propia: no se repite como clave de texto
        cl = [x for x in cl if not V._norm(x[0]).startswith("baja")]
    for i, j in enumerate(bajas_j):
        ape = _ape_j(j["nombre"])
        cap = f"{ape} {'fuera' if j.get('fuera') else 'en duda'}" + (f": -{int(round(float(j['ppg'])))} puntos." if j.get("ppg") else ".")
        narr = f"{ape} {'no juega' if j.get('fuera') else 'es duda'}." + (f" Se van {int(round(float(j['ppg'])))} puntos por partido." if j.get("ppg") else "")
        opc.append((f"baja{i}", _EscP("baja", 2.3, _s_baja, _voz_texto(narr), cap, [(0, "whoosh"), (0.28, "alarm"), (0.5, "stamp")], [0.5], j=j)))
    if "v" in figuras and "l" in figuras:
        a_, b_ = figuras["v"], figuras["l"]
        cap = f"{_ape_j(a_['nombre'])} contra {_ape_j(b_['nombre'])}."
        opc.append(("duelo", _EscP("duelo", 2.5, _s_duelo, _voz_texto(f"Las figuras: {cap}"), cap,
                                   [(0, "whoosh"), (0.25, "swish"), (0.45, "swish"), (0.95, "hit"), (1.15, "pop"), (1.35, "pop")], [0.95], a=a_, b=b_)))
    sfx_clave = {"baja": "alarm", "forma": "swish", "ultimo": "swish", "descanso": "tick", "handicap": "ding", "total": "ding"}
    if cl:
        titulo, detalle = cl[0]
        ex = sfx_clave.get(next((k for k in sfx_clave if k in V._norm(titulo)), ""), "pop")
        opc.append(("clave0", _EscP("clave", 2.3, _s_clave, _voz_texto(detalle), detalle, [(0, "whoosh"), (0.08, "hit"), (0.4, ex)],
                                    [0.08], titulo=titulo, detalle=detalle, color=_color_clave(titulo), idx=1, n=len(cl))))
    if c.jugador:
        j = c.jugador
        ape = " ".join(str(j["nombre"]).split()[1:]) or str(j["nombre"])
        cap = f"{ape}: {j.get('linea') or ''}".strip()
        if j.get("ppg") is not None:
            cap += f". Promedia {j['ppg']:.1f} puntos."
        opc.append(("jug", _EscP("jug", 2.6, _s_jug, _voz_texto(cap), cap, [(0, "whoosh"), (0.25, "pop"), (0.55, "hit")], [0.55])))
    for i, (titulo, detalle) in enumerate(cl[1:], start=2):
        ex = sfx_clave.get(next((k for k in sfx_clave if k in V._norm(titulo)), ""), "pop")
        opc.append((f"clave{i - 1}", _EscP("clave", 2.3, _s_clave, _voz_texto(detalle), detalle,
                                            [(0, "whoosh"), (0.08, "hit"), (0.4, ex)], [0.08], titulo=titulo,
                                            detalle=detalle, color=_color_clave(titulo), idx=i, n=len(cl))))

    def est(e):
        return _dur_est(e.base, _hablado(c, e, 0) if narrar else e.narr, e.caption, narrar)

    def _prio(kv):
        k, e = kv
        if k.startswith("clave"):                    # tus jugadas (handicap, total) son lo que más importa: van antes que la forma
            n = V._norm((e.data or {}).get("titulo", ""))
            base = (2.0 if any(x in n for x in ("handicap", "total", "moneyline")) else 3.3 if any(x in n for x in ("defensa", "ataque")) else
                    3.5 if "forma" in n else 3.6 if "casa" in n else 3.8 if "cara" in n else 3.7)
            return base + 0.01 * int(re.sub(r"\D", "", k) or 0)
        return {"fav": 0, "baja0": 1, "duelo": 3, "baja1": 6, "marc": 7, "jug": 8}.get(k, 9)
    opc.sort(key=_prio)

    def esencial(kv):                                  # tu handicap, tu total y tu moneyline son la razón del video
        k, e = kv
        return k.startswith("clave") and any(x in V._norm((e.data or {}).get("titulo", "")) for x in ("handicap", "total", "moneyline"))

    total = sum(est(e) for e in obl.values())
    elegidas = []
    for clave, e in opc:                               # 1) primero tus jugadas, si caben
        if esencial((clave, e)) and total + est(e) <= c.max_s:
            elegidas.append(clave)
            total += est(e)
    for clave, e in opc:                               # 2) luego lo demás, por prioridad
        if clave in elegidas or esencial((clave, e)):
            continue
        if total + est(e) <= c.max_s:
            elegidas.append(clave)
            total += est(e)
    claves_usadas = sum(1 for k in elegidas if k.startswith("clave"))
    c.recortados = len(cl) - claves_usadas
    c.puntos_usados = claves_usadas
    orden = ["hook", "baja", "duelo", "fav", "marc", "jug", "claves", "picks", "cta"]
    esc = []
    mapa = dict(opc)
    for o in orden:
        if o == "claves":
            esc += [mapa[k] for k in sorted(k for k in elegidas if k.startswith("clave"))]
        elif o == "baja":
            esc += [mapa[k] for k in sorted(k for k in elegidas if k.startswith("baja"))]
        elif o in obl:
            esc.append(obl[o])
        elif o in elegidas:
            esc.append(mapa[o])
    # el gancho no puede prometer algo que el video no muestre (si la baja o el cansancio no cupieron, se cambia por uno neutro)
    if c.gancho:
        promete_baja = re.search(r"baja", c.gancho, re.I) and not any(e.nombre == "baja" for e in esc)
        promete_cans = re.search(r"cansancio|c[oó]mo llegan", c.gancho, re.I) and not any(
            "descanso" in V._norm((e.data or {}).get("titulo", "")) for e in esc if e.nombre == "clave")
        if promete_baja or promete_cans:
            c.gancho = c.gancho_alt or ((c.gancho.split(":")[0] + ": ¿sale o no sale?") if ":" in c.gancho else "Ojo con esto: ¿sale o no sale?")
            obl["hook"].caption = obl["hook"].narr = c.gancho
    for i, e in enumerate(esc):
        e.anim = e.base
        e.base = e.min = est(e)
        e.idx = i                                         # decide el tipo de transición de entrada (barrido, glitch o zoom)
        if i % 3 == 1:                                    # la transición «glitch» suena a glitch
            e.sfx = [(tt, "glitch" if (nn == "whoosh" and tt == 0) else nn) for tt, nn in e.sfx]
    return esc


def _trocear(texto, ini, fin):
    """Parte el subtítulo en trozos de 2 a 4 palabras (cortando en la puntuación) repartidos entre `ini` y `fin`."""
    trozos, act = [], []
    for p in texto.split():
        act.append(p)
        if len(act) >= 3 or (len(act) >= 2 and re.search(r"[,.:;?!]$", p)):
            trozos.append(act)
            act = []
    if act:
        if trozos and len(act) == 1 and len(trozos[-1]) < 5:
            trozos[-1] += act
        else:
            trozos.append(act)
    pesos = [sum(len(w) + 2 for w in tr) for tr in trozos]
    tot, t0, out = float(sum(pesos)) or 1.0, ini, []
    for tr, w in zip(trozos, pesos):
        t1 = t0 + (fin - ini) * w / tot
        out.append((t0, t1, tuple(x.upper() for x in tr)))
        t0 = t1
    return out


def _fijar(c, esc):
    for e in esc:
        e.fijar(e.min)
        lead = getattr(e, "lead", 0.3)
        a = max(0.05, lead) if e.audio else 0.25
        b = (lead + (e.dur_a or 0)) if e.audio else e.dur - 0.2
        e.chunks = _trocear(e.caption, a, max(a + 0.5, b))
    c.total = sum(e.dur for e in esc)


# ----------------------------------------------------------------------------------------------------------------------
# Cuadro final: escena + golpes + barrido + HUD + subtítulos
# ----------------------------------------------------------------------------------------------------------------------
def _hud(c, im):
    W, H = c.W, c.H
    w, h = int(W * 0.66), int(H * 0.036)
    x, y = (W - w) // 2, int(H * 0.04)
    _pega(im, V._card(w, h, h // 2, (8, 12, 30, 225), (78, 90, 150, 255), 2), x, y)
    txt = "NBA · " + (c.detalle.upper() if c.detalle else "ESTA NOCHE")
    sz = 24
    while sz > 16 and V._ancho(txt, 800, sz, 3) > w - 2.9 * h:
        sz -= 2
    _pega(im, _txt(txt, 800, sz, C["texto"], 3), W / 2, y + h / 2, 1, "m", "m")
    if c.vis and c.loc:
        for lado, cx in (("v", x + h * 0.78), ("l", x + w - h * 0.78)):
            _pega(im, c.insignia(lado, int(h * 0.62)), cx, y + h / 2, 1, "m", "m")


def _progreso(c, im, g):
    """Barra fina bajo la cabecera que se llena a lo largo del video: retiene la atención hasta el final."""
    tot = getattr(c, "total", 0) or 0
    if tot <= 0:
        return
    W, H = c.W, c.H
    w, x, y = int(W * 0.66), (W - int(W * 0.66)) // 2, int(H * 0.04) + int(H * 0.036) + 12
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([x, y, x + w, y + 6], 3, fill=(36, 44, 80))
    ww = int(w * max(0.0, min(1.0, g / tot)))
    if ww > 6:
        col = c.fx_ca if getattr(c, "arena", False) else C["ambar"]
        d.rounded_rectangle([x, y, x + ww, y + 6], 3, fill=tuple(col) if max(col) > 120 else C["ambar"])


def _subs(c, im, e, t):
    for a, b, palabras in e.chunks:
        if a <= t < b:
            capa = _capa_subs(palabras, int(c.W * 0.046), int(c.W * 0.86))
            sc = 0.9 + 0.1 * _out(_ent(t, a, 0.12))
            _pega(im, V._escala(capa, sc) if sc < 0.995 else capa, c.W / 2, c.H * (0.745 if c.H >= 1800 else 0.79), 1, "m", "m")
            return


def _barrido(c, im, fondo, t):
    d = TRANS
    k = _out(t / d)
    W, H = c.W, c.H
    sl, ancho = H * 0.30, W * 0.30
    x = -ancho + k * (W + ancho + sl)
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).polygon([(0, 0), (x, 0), (x - sl, H), (0, H)], fill=255)
    im = Image.composite(im, fondo, m)
    ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(ov).polygon([(x, 0), (x + ancho, 0), (x + ancho - sl, H), (x - sl, H)], fill=(255, 255, 255, int(170 * (1 - k * 0.6))))
    return Image.alpha_composite(im.convert("RGBA"), ov.filter(ImageFilter.GaussianBlur(6))).convert("RGB")


def _cuadro(c, e, t, g):
    fondo = c.bg(g)
    im = fondo.copy()
    e.fn(c, im, t, e)
    amp, dx, dy = 0.0, 0, 0
    for ts in e.shakes:
        if 0 <= t - ts < 0.5:
            a = 14 * math.exp(-(t - ts) * 10)
            dx += int(a * math.cos((t - ts) * 70))
            dy += int(a * 0.7 * math.sin((t - ts) * 83))
            amp += a
    if amp > 1.5:                                   # empujón de cámara en cada golpe
        z = 1.0 + min(0.045, 0.0032 * amp)
        cw, chh = int(c.W / z), int(c.H / z)
        x0, y0 = (c.W - cw) // 2, (c.H - chh) // 2
        im = im.crop((x0, y0, x0 + cw, y0 + chh)).resize((c.W, c.H), Image.BILINEAR)
    if amp > 0.8:
        im = ImageChops.offset(im, dx, dy)
    if t < TRANS:
        im = (_barrido, _glitch, _zoomflash)[getattr(e, "idx", 0) % 3](c, im, fondo, t)
    _hud(c, im)
    _progreso(c, im, g)
    _subs(c, im, e, t)
    if e.nombre != "cta":
        lg = V._logo(int(c.W * (0.42 if e.nombre == "hook" else 0.26)))
        if lg is not None:
            _pega(im, lg, c.W / 2, c.H * 0.865, 0.92, "m", "m")
    if getattr(c, "arena", False):
        FX.marco(im, t, c.fx_ca, c.fx_cb)
        if c.cine:
            im = FX.post(im, g, amp)
    return im


# ----------------------------------------------------------------------------------------------------------------------
# Música y efectos de sonido (numpy)
# ----------------------------------------------------------------------------------------------------------------------
def _filtrar(x, lo=None, hi=None):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    m = np.ones_like(f)
    if lo:
        m = m / (1 + (lo / np.maximum(f, 1e-3)) ** 4)
    if hi:
        m = m / (1 + (f / hi) ** 4)
    return np.fft.irfft(X * m, len(x))


def _poner(buf, x, t, g=1.0):
    i = int(t * SR)
    if i < 0 or i >= len(buf):
        return
    j = min(len(buf), i + len(x))
    buf[i:j] += x[:j - i] * g


@lru_cache(maxsize=1)
def _sonidos():
    rng = np.random.default_rng(11)
    s = {}
    n = int(0.3 * SR)
    t = np.arange(n) / SR
    fase = 2 * np.pi * np.cumsum(45 + 120 * np.exp(-t * 30)) / SR
    s["kick"] = np.sin(fase) * np.exp(-t * 11)
    n = int(0.2 * SR)
    t = np.arange(n) / SR
    s["clap"] = _filtrar(rng.standard_normal(n), 900, 7000) * np.exp(-t * 28) * 0.6
    n = int(0.07 * SR)
    t = np.arange(n) / SR
    s["hat"] = _filtrar(rng.standard_normal(n), 6000) * np.exp(-t * 90) * 0.5
    # efectos
    n = int(0.5 * SR)
    t = np.arange(n) / SR
    u = t / t[-1]
    env = np.sin(np.pi * u ** 0.7) ** 2
    ruido = _filtrar(rng.standard_normal(n), 500, 7000) * env
    barrido = np.sin(2 * np.pi * np.cumsum(260 * np.exp(1.7 * u)) / SR) * env * 0.25
    w = ruido + barrido
    s["whoosh"] = w / np.max(np.abs(w)) * 0.8
    n = int(0.7 * SR)
    t = np.arange(n) / SR
    fase = 2 * np.pi * np.cumsum(38 + 100 * np.exp(-t * 20)) / SR
    golpe = np.sin(fase) * np.exp(-t * 6.5) + _filtrar(rng.standard_normal(n), None, 900) * np.exp(-t * 28) * 0.7
    s["hit"] = golpe / np.max(np.abs(golpe)) * 0.95
    n = int(0.04 * SR)
    t = np.arange(n) / SR
    s["tick"] = np.sin(2 * np.pi * 1900 * t) * np.exp(-t * 110) * 0.45
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    s["pop"] = np.sin(2 * np.pi * np.cumsum(520 + 900 * t / t[-1]) / SR) * np.exp(-t * 32) * 0.6
    n = int(0.8 * SR)
    t = np.arange(n) / SR
    u = t / t[-1]
    r = _filtrar(rng.standard_normal(n), 1500, 9000) * u ** 2 * 0.5 + np.sin(2 * np.pi * np.cumsum(180 + 1700 * u ** 2) / SR) * u ** 2 * 0.25
    s["riser"] = r / np.max(np.abs(r)) * 0.6
    # swish de red de básquet: ruido agudo que sube y cae, con un golpecito suave al final
    n = int(0.34 * SR)
    t = np.arange(n) / SR
    u = t / t[-1]
    sw = _filtrar(rng.standard_normal(n), 1800, 9500) * np.sin(np.pi * u ** 0.55) ** 2
    sw[int(0.22 * SR):] += np.sin(2 * np.pi * 150 * t[int(0.22 * SR):]) * np.exp(-(t[int(0.22 * SR):] - 0.22) * 45) * 0.5 * np.max(np.abs(sw))
    s["swish"] = sw / np.max(np.abs(sw)) * 0.7
    # glitch: ruido «roto» que tartamudea
    n = int(0.30 * SR)
    t = np.arange(n) / SR
    gl = np.round(rng.standard_normal(n) * 5) / 5 * ((np.sin(2 * np.pi * 34 * t) > 0).astype(float)) * np.exp(-t * 8)
    gl = _filtrar(gl, 300, 7500)
    s["glitch"] = gl / np.max(np.abs(gl)) * 0.7
    # alarma de baja: dos tonos alternados con un borde áspero
    n = int(0.46 * SR)
    t = np.arange(n) / SR
    f = np.where((t * 7.0) % 1.0 < 0.5, 880.0, 660.0)
    fase = 2 * np.pi * np.cumsum(f) / SR
    al = (np.sin(fase) * 0.6 + np.sign(np.sin(fase)) * 0.18) * np.minimum(1, t * 90) * np.minimum(1, (t[-1] - t) * 30)
    s["alarm"] = _filtrar(al, 300, 4200) * 0.55
    # sello: golpe grave + clic metálico
    n = int(0.45 * SR)
    t = np.arange(n) / SR
    st_ = np.sin(2 * np.pi * np.cumsum(70 + 160 * np.exp(-t * 40)) / SR) * np.exp(-t * 9)
    st_ += _filtrar(rng.standard_normal(n), 2500, 9000) * np.exp(-t * 70) * 0.6
    s["stamp"] = np.tanh(st_ * 1.6) / np.max(np.abs(np.tanh(st_ * 1.6))) * 0.95
    # campanita de cuota (ding)
    n = int(1.1 * SR)
    t = np.arange(n) / SR
    dg = sum(a * np.sin(2 * np.pi * fq * t) * np.exp(-t * k) for fq, a, k in ((1318.5, 1.0, 5.0), (1975.5, 0.5, 7.0), (2637.0, 0.25, 9.0)))
    s["ding"] = dg / np.max(np.abs(dg)) * 0.55
    # público: ruido de banda media con ataque lento y «palmas» al azar
    n = int(1.7 * SR)
    t = np.arange(n) / SR
    mod = np.convolve(rng.random(n), np.ones(int(0.012 * SR)) / int(0.012 * SR), "same")
    cr = _filtrar(rng.standard_normal(n), 350, 3800) * (0.55 + 0.9 * mod) * np.minimum(1, t / 0.5) * np.exp(-np.maximum(0, t - 0.7) * 2.2)
    s["crowd"] = cr / np.max(np.abs(cr)) * 0.5
    # caída de graves para abrir el video
    n = int(0.9 * SR)
    t = np.arange(n) / SR
    dp = np.sin(2 * np.pi * np.cumsum(95 * np.exp(-t * 2.2) + 30) / SR) * np.exp(-t * 3.2)
    dp += _filtrar(rng.standard_normal(n), None, 700) * np.exp(-t * 14) * 0.5
    s["drop"] = np.tanh(dp * 1.8) / np.max(np.abs(np.tanh(dp * 1.8))) * 0.95
    return s


def _musica(dur):
    """Pista instrumental de ~104 BPM (Am - F - C - G): bombo, palmas, hi-hat, bajo, acordes y arpegio."""
    s = _sonidos()
    n = int((dur + 0.5) * SR)
    out = np.zeros(n)
    acordes = [(55.0, (220.0, 261.63, 329.63)), (43.65, (174.61, 220.0, 261.63)),
               (65.41, (261.63, 329.63, 392.0)), (49.0, (196.0, 246.94, 293.66))]
    compas = 4 * BEAT
    for b in range(int(dur / compas) + 2):
        t0 = b * compas
        raiz, notas = acordes[b % 4]
        for i in range(4):
            tb = t0 + i * BEAT
            if tb > 0.5:
                _poner(out, s["kick"], tb, 0.95)
            if i in (1, 3):
                _poner(out, s["clap"], tb, 0.32)
            _poner(out, s["hat"], tb + BEAT / 2, 0.26)
        for i, on in enumerate((1, 0, 0, 1, 0, 1, 0, 0)):
            if on:
                tn = t0 + i * BEAT / 2
                m = int(0.26 * SR)
                tt = np.arange(m) / SR
                _poner(out, (np.sin(2 * np.pi * raiz * tt) + 0.35 * np.sin(4 * np.pi * raiz * tt)) * np.exp(-tt * 6) * np.minimum(1, tt * 200), tn, 0.55)
        m = int(compas * SR)
        tt = np.arange(m) / SR
        pad = sum(np.sin(2 * np.pi * f * tt) for f in notas) * np.minimum(1, tt / 0.25) * np.minimum(1, (compas - tt) / 0.2)
        _poner(out, pad, t0, 0.07)
        for i in range(8):
            f = notas[(0, 1, 2, 1, 0, 1, 2, 1)[i]] * 2
            m = int(0.22 * SR)
            tt = np.arange(m) / SR
            _poner(out, np.sin(2 * np.pi * f * tt) * np.exp(-tt * 16) * np.minimum(1, tt * 300), t0 + i * BEAT / 2, 0.08)
    out = _filtrar(out, 35, 7500)          # sin agudos ásperos: suena más «cálida» y se queda de fondo
    out *= 0.8 / max(1e-6, np.max(np.abs(out)))
    nf, no = int(0.15 * SR), int(1.0 * SR)
    fin = min(n, int(dur * SR) + int(0.3 * SR))
    out[:nf] *= np.linspace(0, 1, nf)
    out[fin - no:fin] *= np.linspace(1, 0, no)
    out[fin:] = 0
    return out


def _escribir_wav(ruta, x):
    x = np.clip(x, -1, 1)
    est = np.column_stack([x, x]).ravel()
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((est * 32767).astype("<i2").tobytes())


def _sfx_pista(dur, esc):
    s = _sonidos()
    buf = np.zeros(int((dur + 0.5) * SR))
    g0 = 0.0
    for e in esc:
        for t, k in e.sfx:
            if t < e.dur - 0.05:
                _poner(buf, s[k], g0 + t, 0.9)
        g0 += e.dur
    return buf


def _musica_usuario():
    for r in ("musica.mp3", "musica.wav", "musica.m4a", "assets/musica.mp3", "static/musica.mp3"):
        if (_AQUI / r).exists():
            return _AQUI / r
    return None


# ----------------------------------------------------------------------------------------------------------------------
# Ensamblado
# ----------------------------------------------------------------------------------------------------------------------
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


def _mezclar(ff, tmp, video, esc, total, hay_voz, avisos):
    """Pone música + efectos + voz (si hay) al video ya unido. Devuelve la ruta del MP4 final."""
    musica_u = _musica_usuario()
    entradas, filtros = ["-i", str(video)], []
    idx = 1
    if musica_u:
        entradas += ["-stream_loop", "-1", "-i", str(musica_u)]
    elif np is not None:
        _escribir_wav(tmp / "musica.wav", _musica(total))
        entradas += ["-i", str(tmp / "musica.wav")]
    else:
        avisos.append("Falta numpy para generar la música: instálalo (pip install numpy) o pon un archivo musica.mp3 junto al módulo.")
        idx = 0
    tiene_musica = idx == 1
    if tiene_musica:
        gm = 0.30 if musica_u else (0.45 if hay_voz else 0.72)
        filtros.append(f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={gm},afade=t=in:d=0.3,"
                       f"afade=t=out:st={max(0.0, total - 1.0):.2f}:d=1.0[m]")
    sfx_i = None
    if np is not None:
        _escribir_wav(tmp / "sfx.wav", _sfx_pista(total, esc))
        entradas += ["-i", str(tmp / "sfx.wav")]
        sfx_i = len([a for a in entradas if a == "-i"]) - 1
        filtros.append(f"[{sfx_i}:a]aformat=sample_rates=44100:channel_layouts=stereo,volume=0.45[x]")
    voces = []
    g0 = 0.0
    for e in esc:
        if e.audio:
            entradas += ["-i", str(e.audio)]
            vi = len([a for a in entradas if a == "-i"]) - 1
            ms = int((g0 + getattr(e, "lead", 0.3)) * 1000)
            vol = 1.0 if getattr(e, "lead", 0.3) == 0.0 else 1.7      # la toma continua ya sale masterizada a nivel fijo
            filtros.append(f"[{vi}:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={vol},adelay={ms}|{ms}[v{len(voces)}]")
            voces.append(f"[v{len(voces)}]")
        g0 += e.dur
    partes = []
    if voces:
        mix = "".join(voces) + f"amix=inputs={len(voces)}:normalize=0:duration=longest"
        if tiene_musica:   # la música baja sola mientras habla la voz
            filtros.append(mix + ",asplit=2[vzA][vzB]")
            filtros.append("[m][vzA]sidechaincompress=threshold=0.015:ratio=12:attack=15:release=400:makeup=1[md]")
            partes.append("[md]")
        else:
            filtros.append(mix + "[vzB]")
        if sfx_i is not None:
            partes.append("[x]")
        partes.append("[vzB]")
    else:
        if tiene_musica:
            partes.append("[m]")
        if sfx_i is not None:
            partes.append("[x]")
    if not partes:
        return video
    filtros = [f for f in filtros if f]
    filtros.append("".join(partes) + f"amix=inputs={len(partes)}:normalize=0,alimiter=limit=0.92,atrim=0:{total:.3f}[a]")
    salida = tmp / "final.mp4"
    part = Path(str(salida) + ".part.mp4")
    V._correr([ff, "-y", "-loglevel", "error", *entradas, "-filter_complex", ";".join(filtros), "-map", "0:v", "-map", "[a]",
               "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", "-movflags", "+faststart", str(part)], "audio")
    os.replace(part, salida)
    return salida


def crear_video(datos, narrar=False, voz="es-MX-JorgeNeural", progreso=None):
    ff = V.buscar_ffmpeg()
    if not ff:
        raise RuntimeError("No se encontró ffmpeg. Instálalo en el sistema o ejecuta:  pip install imageio-ffmpeg")
    c = _CtxP({**datos, "narrar": narrar})
    if not (c.picks or c.puntos or c.proy):
        raise RuntimeError("Escribe al menos una selección (con su línea) o la explicación.")
    esc = _armar(c, narrar)
    avisos, motor = [], None
    if c.recortados:
        avisos.append(f"Para que el video dure como máximo {c.max_s:.0f} s se usaron {c.puntos_usados} de {c.puntos_usados + c.recortados} "
                      f"claves del análisis; se dejaron las de menor prioridad (tu jugada siempre entra).")
    say = progreso or (lambda f, t: None)
    tmp = Path(tempfile.mkdtemp(prefix="video_pro_"))
    try:
        if narrar:
            say(0.02, "Generando la voz…")
            ok, motor = False, None
            try:
                ok, motor = _voz_continua(ff, tmp, esc, voz, c, avisos, say)
            except Exception:  # noqa: BLE001
                ok, motor = False, None
            if not ok:                      # plan B: una voz por escena (suena más cortada, pero funciona siempre)
                for e in esc:
                    e.audio, e.dur_a = None, None
                    if hasattr(e, "lead"):
                        del e.lead
                ok = True
                for i, e in enumerate(esc):
                    ruta = tmp / f"a{i}.mp3"
                    m = V._tts(getattr(e, "narr_voz", None) or _limpio_voz(e.narr), ruta, voz)
                    dur_a = V._duracion(ff, ruta) if m else None
                    if not m or not dur_a:
                        ok = False
                        avisos.append("No se pudo generar la voz (" + (V._tts.error or "instala edge-tts o gTTS y revisa tu internet") +
                                      "). El video sale sin narración.")
                        break
                    motor = m
                    e.audio, e.dur_a = ruta, dur_a
                if ok:
                    def total_con(f):
                        return sum(max(e.base, 0.3 + e.dur_a / f + 0.4) for e in esc)
                    f = 1.0
                    while f < 1.3 and total_con(f) > c.max_s + 0.1:
                        f = round(f + 0.05, 2)
                    if f > 1.0:
                        say(0.04, "Ajustando la voz al tiempo máximo…")
                        for i, e in enumerate(esc):
                            nuevo = tmp / f"a{i}f.m4a"
                            V._acelerar(ff, e.audio, f, nuevo)
                            e.audio, e.dur_a = nuevo, V._duracion(ff, nuevo) or e.dur_a / f
                    for e in esc:
                        e.min = max(e.base, 0.3 + e.dur_a + 0.4)
                    if sum(e.min for e in esc) > c.max_s + 0.5:
                        avisos.append(f"La voz no cabe en {c.max_s:.0f} s ni acelerándola un 30 %: el video dura "
                                      f"{sum(e.min for e in esc):.0f} s. Acorta la explicación.")
                else:
                    motor = None
                    for e in esc:
                        e.audio = None
        _fijar(c, esc)
        total_frames, hechos, g0, piezas = c.total * FPS, 0.0, 0.0, []
        for i, e in enumerate(esc):
            base = hechos

            def avance(f, base=base, e=e, i=i):
                say(0.06 + 0.84 * (base + f * e.dur * FPS) / total_frames, f"Dibujando escena {i + 1} de {len(esc)}…")
            ruta = tmp / f"s{i}.mp4"
            _render_escena(ff, c, e, g0, ruta, avance)
            piezas.append(ruta)
            hechos += e.dur * FPS
            g0 += e.dur
        say(0.92, "Uniendo escenas…")
        lista = tmp / "lista.txt"
        lista.write_text("".join(f"file '{p.as_posix()}'\n" for p in piezas), encoding="utf-8")
        unido = tmp / "unido.mp4"
        part = Path(str(unido) + ".part.mp4")
        V._correr([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(part)], "unir")
        os.replace(part, unido)
        say(0.95, "Mezclando música y efectos…")
        try:
            final = _mezclar(ff, tmp, unido, esc, c.total, bool(motor), avisos)
        except Exception as ex:  # noqa: BLE001
            try:
                for e in esc:
                    e.audio = None
                final = _mezclar(ff, tmp, unido, esc, c.total, False, avisos)
                avisos.append(f"No se pudo mezclar la voz ({str(ex)[:120]}). El video sale con música y efectos, sin narración.")
                motor = None
            except Exception as ex2:  # noqa: BLE001
                avisos.append(f"No se pudo mezclar el audio ({str(ex2)[:160]}). El video sale sin sonido.")
                final = unido
                motor = None
        datos_mp4 = Path(final).read_bytes()
        say(1.0, "Listo")
        return {"bytes": datos_mp4, "duracion": c.total, "narracion": motor, "avisos": avisos}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        memoria.soltar_imagenes()   # las capas guardadas para dibujar el video pesan cientos de MB: no se quedan en memoria


def duracion_estimada(datos):
    try:
        c = _CtxP({**datos})
        esc = _armar(c, bool(datos.get("narrar")))
        return {"dur": sum(e.min for e in esc), "usados": c.puntos_usados, "total": c.puntos_usados + c.recortados}
    except Exception:  # noqa: BLE001
        return None


_T_PREVIA = {"hook": 1.6, "fav": 1.7, "marc": 3.5, "jug": 2.0, "clave": 1.9, "cta": 2.2, "baja": 1.6, "duelo": 1.7}


def fotogramas(datos):
    """Un fotograma de cada tipo de escena (portada, favorito, marcador, jugador, clave, jugada, cierre)."""
    c = _CtxP({**datos})
    esc = _armar(c, False)
    _fijar(c, esc)
    out, vistos, g = [], set(), 0.0
    for e in esc:
        if e.nombre not in vistos:
            vistos.add(e.nombre)
            t = min(e.dur - 0.15, _T_PREVIA.get(e.nombre, e.dur - 0.7))
            buf = V.io.BytesIO()
            _cuadro(c, e, t, g + t).save(buf, "PNG")
            out.append((e.nombre, buf.getvalue()))
        g += e.dur
    return out
