"""Banner «VS»: genera la imagen de un partido (736 × 187 px, y al doble para HD) con solo indicar los dos equipos.

Archivo independiente: solo usa Pillow (Streamlit ya lo instala) y requests. No toca ninguno de tus módulos.

Los logos NO vienen incluidos en el archivo: se descargan al generar la imagen desde el mismo servidor de escudos de ESPN
que ya usa tu app (https://a.espncdn.com/i/teamlogos/nba/500/<sigla>.png) y se guardan en la carpeta logos_cache/ junto a
este archivo para no repetir la descarga. Si un logo no se puede bajar, ese equipo se dibuja con una insignia de color con
sus iniciales: la imagen nunca falla.

Uso rápido
    import banner_vs

    png = banner_vs.banner("CHA", "CHI")                    # bytes PNG de 1472 × 374 (HD)
    png = banner_vs.banner("Lakers", "Celtics", hd=False)   # 736 × 187 exacto
    banner_vs.render("CHA", "CHI")                          # la muestra en la página
    banner_vs.panel()                                       # panel con selectores de equipo y botones de descarga

    python banner_vs.py CHA CHI                             # desde la terminal: guarda los dos PNG en la carpeta actual

Los equipos se pueden escribir como sigla («CHA», «GSW»), ciudad o apodo («Hornets») o nombre completo («Chicago Bulls»).
Para otras ligas (fútbol, etc.) pasa un diccionario en vez de un texto:
    {"nombre": "Colo-Colo", "logo": "https://…/escudo.png", "color": "#111111", "color2": "#ffffff"}
(«logo» puede ser una URL o los bytes de la imagen). Si tu app ya tiene una función sigla → URL de escudo, pásala con
escudo=favoritos_datos.escudo y se usará en lugar de la dirección de ESPN.

Fuentes: usa Poppins si está en la carpeta fuentes/ (o instalada); si no, Montserrat, Segoe UI, Arial o DejaVu, lo que haya.
"""
from __future__ import annotations

import hashlib
import io
import re
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ANCHO, ALTO = 736, 187          # tamaño final (el HD es el doble: 1472 × 374)
S = 4                           # el dibujo se hace 4 veces más grande y luego se reduce: bordes suaves
CARPETA = Path(__file__).resolve().parent
CACHE_LOGOS = CARPETA / "logos_cache"
URL_LOGO = "https://a.espncdn.com/i/teamlogos/nba/500/{sigla}.png"

# sigla de ESPN: (ciudad, apodo, color principal, color secundario)
NBA = {
    "ATL": ("Atlanta", "Hawks", "#E03A3E", "#26282A"),
    "BOS": ("Boston", "Celtics", "#007A33", "#BA9653"),
    "BKN": ("Brooklyn", "Nets", "#6B6F78", "#FFFFFF"),
    "CHA": ("Charlotte", "Hornets", "#00788C", "#1D1160"),
    "CHI": ("Chicago", "Bulls", "#CE1141", "#000000"),
    "CLE": ("Cleveland", "Cavaliers", "#860038", "#FDBB30"),
    "DAL": ("Dallas", "Mavericks", "#00538C", "#002B5E"),
    "DEN": ("Denver", "Nuggets", "#0E2240", "#FEC524"),
    "DET": ("Detroit", "Pistons", "#C8102E", "#1D42BA"),
    "GS": ("Golden State", "Warriors", "#1D428A", "#FFC72C"),
    "HOU": ("Houston", "Rockets", "#CE1141", "#000000"),
    "IND": ("Indiana", "Pacers", "#002D62", "#FDBB30"),
    "LAC": ("Los Angeles", "Clippers", "#C8102E", "#1D428A"),
    "LAL": ("Los Angeles", "Lakers", "#552583", "#FDB927"),
    "MEM": ("Memphis", "Grizzlies", "#5D76A9", "#12173F"),
    "MIA": ("Miami", "Heat", "#98002E", "#F9A01B"),
    "MIL": ("Milwaukee", "Bucks", "#00471B", "#EEE1C6"),
    "MIN": ("Minnesota", "Timberwolves", "#0C2340", "#236192"),
    "NO": ("New Orleans", "Pelicans", "#0C2340", "#C8102E"),
    "NY": ("New York", "Knicks", "#006BB6", "#F58426"),
    "OKC": ("Oklahoma City", "Thunder", "#007AC1", "#EF3B24"),
    "ORL": ("Orlando", "Magic", "#0077C0", "#C4CED4"),
    "PHI": ("Philadelphia", "76ers", "#006BB6", "#ED174C"),
    "PHX": ("Phoenix", "Suns", "#E56020", "#1D1160"),
    "POR": ("Portland", "Trail Blazers", "#E03A3E", "#000000"),
    "SAC": ("Sacramento", "Kings", "#5A2D81", "#63727A"),
    "SA": ("San Antonio", "Spurs", "#8A9099", "#000000"),
    "TOR": ("Toronto", "Raptors", "#CE1141", "#000000"),
    "UTAH": ("Utah", "Jazz", "#3B5BA5", "#F9A01B"),
    "WSH": ("Washington", "Wizards", "#E31837", "#002B5C"),
}
# otras siglas habituales -> la de ESPN
ALIAS = {"GSW": "GS", "NOP": "NO", "NOH": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH",
         "PHO": "PHX", "BRK": "BKN", "CHO": "CHA"}


# ---------------------------------------------------------------- equipos
def _norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


def _hex(c) -> tuple:
    c = str(c).lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _lum(c) -> float:
    return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255


def _mezcla(c, otro, t) -> tuple:
    return tuple(int(c[i] + (otro[i] - c[i]) * t) for i in range(3))


def _vivo(c1, c2) -> tuple:
    """Color para los resplandores: el principal, salvo que sea casi negro (entonces el secundario o uno aclarado)."""
    if _lum(c1) >= 0.18:
        return c1
    if _lum(c2) >= 0.18:
        return c2
    return _mezcla(c1, (255, 255, 255), 0.45)


def _iniciales(nombre: str) -> str:
    palabras = re.findall(r"[A-Za-zÀ-ÿ0-9]+", nombre)
    if len(palabras) >= 2:
        return "".join(p[0] for p in palabras)[:3].upper()
    return (palabras[0] if palabras else "?")[:3].upper()


def _desde_sigla(sig: str) -> dict:
    ciudad, apodo, c1, c2 = NBA[sig]
    return dict(sigla=sig, ciudad=ciudad, apodo=apodo, c1=_hex(c1), c2=_hex(c2), logo=None, nba=True)


def equipo(x) -> dict:
    """Normaliza un equipo (sigla, nombre o diccionario) a {sigla, ciudad, apodo, c1, c2, logo, nba}. ValueError si no se reconoce."""
    if isinstance(x, dict):
        sig = str(x.get("sigla") or "").upper()
        sig = ALIAS.get(sig, sig)
        base = NBA.get(sig)
        nombre = str(x.get("nombre") or "").strip()
        ciudad = x.get("ciudad") or (base[0] if base else nombre)
        apodo = x.get("apodo") if x.get("apodo") is not None else (base[1] if base else "")
        if not (ciudad or apodo):
            raise ValueError("El equipo necesita al menos «nombre» (o «ciudad»/«apodo»).")
        c1 = x.get("color") or (base[2] if base else "#4F46E5")
        c2 = x.get("color2") or (base[3] if base else "#1E1B4B")
        return dict(sigla=sig or _iniciales(f"{ciudad} {apodo}".strip()), ciudad=str(ciudad), apodo=str(apodo),
                    c1=_hex(c1), c2=_hex(c2), logo=x.get("logo"), nba=bool(base))
    s = str(x).strip()
    up = ALIAS.get(s.upper(), s.upper())
    if up in NBA:
        return _desde_sigla(up)
    n = _norm(s)
    cand = [k for k, (ci, ap, _, _) in NBA.items() if n and n in (_norm(ci + ap), _norm(ap), _norm(ci))]
    if len(cand) == 1:
        return _desde_sigla(cand[0])
    if len(cand) > 1:
        raise ValueError(f"«{s}» es ambiguo ({', '.join(cand)}): usa la sigla.")
    raise ValueError(f"No reconozco el equipo «{s}». Usa la sigla (CHA), el nombre (Charlotte Hornets) o un diccionario.")


# ---------------------------------------------------------------- logos
def _abrir(datos: bytes):
    try:
        im = Image.open(io.BytesIO(datos))
        im.load()
        return im.convert("RGBA")
    except Exception:  # noqa: BLE001
        return None


def _descargar(url: str):
    """Bytes de la imagen de `url` (con copia en logos_cache/), o None si no se pudo bajar."""
    ruta = CACHE_LOGOS / f"{hashlib.sha1(url.encode()).hexdigest()[:16]}.png"
    try:
        if ruta.is_file():
            return ruta.read_bytes()
    except OSError:
        pass
    try:
        import requests
        r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0 (banner-vs)"})
        r.raise_for_status()
        datos = r.content
    except Exception:  # noqa: BLE001
        return None
    if _abrir(datos) is None:
        return None
    try:
        CACHE_LOGOS.mkdir(exist_ok=True)
        ruta.write_bytes(datos)
    except OSError:
        pass
    return datos


def _logo(eq: dict, escudo=None):
    """Imagen RGBA del logo del equipo, o None. Orden: logo del propio equipo, función escudo(sigla), servidor de ESPN (NBA)."""
    fuente = eq.get("logo")
    if isinstance(fuente, (bytes, bytearray)):
        return _abrir(bytes(fuente))
    if isinstance(fuente, Image.Image):
        return fuente.convert("RGBA")
    url = fuente if isinstance(fuente, str) and fuente.startswith(("http://", "https://")) else None
    if url is None and escudo is not None:
        try:
            url = escudo(eq["sigla"])
        except Exception:  # noqa: BLE001
            url = None
    if url is None and eq.get("nba"):
        url = URL_LOGO.format(sigla=eq["sigla"].lower())
    if not url:
        return None
    datos = _descargar(url)
    return _abrir(datos) if datos else None


def logos_ok(a, b, escudo=None) -> tuple:
    """(logo de A disponible, logo de B disponible)."""
    return _logo(equipo(a), escudo) is not None, _logo(equipo(b), escudo) is not None


# ---------------------------------------------------------------- dibujo
_FAMILIAS = {
    "fuerte": ["Poppins-ExtraBold.ttf", "Montserrat-ExtraBold.ttf", "seguibl.ttf", "arialbd.ttf", "Arial Bold.ttf",
               "DejaVuSans-Bold.ttf"],
    "semi": ["Poppins-SemiBold.ttf", "Montserrat-SemiBold.ttf", "segoeuib.ttf", "arialbd.ttf", "Arial Bold.ttf",
             "DejaVuSans-Bold.ttf"],
}


@lru_cache(maxsize=64)
def _fuente(familia: str, px: int):
    nombres = _FAMILIAS[familia]
    for n in nombres:                                   # 1) carpeta fuentes/ junto a este archivo
        p = CARPETA / "fuentes" / n
        if p.is_file():
            return ImageFont.truetype(str(p), px)
    for n in nombres:                                   # 2) Pillow busca en las carpetas de fuentes del sistema
        try:
            return ImageFont.truetype(n, px)
        except OSError:
            continue
    try:
        return ImageFont.load_default(px)
    except TypeError:
        return ImageFont.load_default()


class _Lienzo:
    def __init__(self, w: int, h: int):
        self.img = ImageOps.colorize(Image.linear_gradient("L").resize((w, h)), (20, 26, 54), (11, 16, 32)).convert("RGBA")

    @property
    def d(self):
        return ImageDraw.Draw(self.img)

    def pegar(self, capa):
        self.img = Image.alpha_composite(self.img, capa)

    def capa(self, fn):
        """Dibuja con transparencia real: las formas van en una capa aparte que luego se mezcla."""
        o = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        fn(ImageDraw.Draw(o))
        self.pegar(o)


def _brillo(size, cx, cy, r, color, alpha):
    capa = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(capa).ellipse([cx - r, cy - r, cx + r, cy + r], fill=tuple(color) + (alpha,))
    return capa.filter(ImageFilter.GaussianBlur(70))


def _ancho(d, txt, f, track):
    return sum(d.textlength(ch, font=f) for ch in txt) + track * S * max(len(txt) - 1, 0)


def _texto(lz, x, y, txt, f, fill, track=0):
    d = lz.d
    if not track:
        d.text((x * S, y * S), txt, font=f, fill=fill, anchor="mm")
        return
    cx = x * S - _ancho(d, txt, f, track) / 2
    for ch in txt:
        d.text((cx, y * S), ch, font=f, fill=fill, anchor="lm")
        cx += d.textlength(ch, font=f) + track * S


def _ajustado(lz, txt, familia, px, ancho_max, track):
    """Fuente más grande (hasta px) con la que el texto cabe en ancho_max."""
    while px > 9:
        f = _fuente(familia, int(px * S))
        if _ancho(lz.d, txt, f, track) <= ancho_max * S:
            return f
        px -= 1
    return _fuente(familia, 9 * S)


def _insignia(lz, cx, cy, r, color, logo, sigla):
    size = lz.img.size
    x0, y0, x1, y1 = int((cx - r) * S), int((cy - r) * S), int((cx + r) * S), int((cy + r) * S)
    sh = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([x0, y0 + 6 * S, x1, y1 + 6 * S], fill=tuple(color) + (170,))
    lz.pegar(sh.filter(ImageFilter.GaussianBlur(10 * S)))
    mascara = Image.new("L", size, 0)
    ImageDraw.Draw(mascara).ellipse([x0, y0, x1, y1], fill=255)
    if logo is not None:
        placa = Image.new("RGBA", size, (0, 0, 0, 0))
        placa.paste(Image.new("RGBA", size, (240, 243, 251, 255)), (0, 0), mascara)
        lz.pegar(placa)
        caja = logo.split()[3].getbbox()                 # recorta el margen transparente para aprovechar el círculo
        if caja:
            logo = logo.crop(caja)
        lado = 2 * r * 0.70 * S
        k = min(lado / logo.width, lado / logo.height)
        lg = logo.resize((max(1, int(logo.width * k)), max(1, int(logo.height * k))), Image.LANCZOS)
        capa = Image.new("RGBA", size, (0, 0, 0, 0))
        capa.paste(lg, (int(cx * S - lg.width / 2), int(cy * S - lg.height / 2)), lg)
        lz.pegar(capa)
    else:                                                # sin logo: círculo con degradado y las iniciales
        oscuro = _mezcla(color, (0, 0, 0), 0.55)
        grad = Image.new("RGBA", size, (0, 0, 0, 0))
        gp, tot = grad.load(), (x1 - x0) + (y1 - y0)
        for y in range(y0, y1):
            for x in range(x0, x1):
                gp[x, y] = _mezcla(color, oscuro, ((x - x0) + (y - y0)) / tot) + (255,)
        cir = Image.new("RGBA", size, (0, 0, 0, 0))
        cir.paste(grad, (0, 0), mascara)
        lz.pegar(cir)
        _texto(lz, cx, cy + 1, sigla[:4], _ajustado(lz, sigla[:4], "fuerte", 25, 2 * r * 0.8, 1), (255, 255, 255), track=1)
    lz.capa(lambda o: (o.ellipse([x0, y0, x1, y1], outline=(255, 255, 255, 90), width=3 * S // 2),
                       o.ellipse([x0 + 4 * S, y0 + 4 * S, x1 - 4 * S, y1 - 4 * S], outline=(255, 255, 255, 40), width=S)))


def _dibujar(a: dict, b: dict, etiqueta: str, subtitulo: str, logo_a, logo_b, hd: bool) -> bytes:
    W, H = ANCHO, ALTO
    w, h = W * S, H * S
    lz = _Lienzo(w, h)
    va, vb = _vivo(a["c1"], a["c2"]), _vivo(b["c1"], b["c2"])
    lz.pegar(_brillo((w, h), 60 * S, 100 * S, 170 * S, va, 120))
    lz.pegar(_brillo((w, h), 676 * S, 100 * S, 170 * S, vb, 125))
    lz.pegar(_brillo((w, h), 368 * S, 0, 150 * S, (90, 80, 200), 70))

    d = lz.d
    for x in range(w):                                   # franja superior: color de A -> color de B
        d.rectangle([x, 0, x, 4 * S], fill=_mezcla(va, vb, x / w))

    for cx, eq, logo, vivo in ((122, a, logo_a, va), (614, b, logo_b, vb)):
        _insignia(lz, cx, 80, 36, vivo, logo, eq["sigla"])
        ciudad, apodo = eq["ciudad"].upper(), eq["apodo"].upper()
        if apodo:
            _texto(lz, cx, 132, ciudad, _ajustado(lz, ciudad, "fuerte", 23, 215, 1.5), (255, 255, 255), track=1.5)
            _texto(lz, cx, 153, apodo, _ajustado(lz, apodo, "semi", 13, 215, 4), (235, 238, 250), track=4)
        else:
            _texto(lz, cx, 138, ciudad, _ajustado(lz, ciudad, "fuerte", 23, 215, 1.5), (255, 255, 255), track=1.5)

    if etiqueta:                                         # píldora de arriba (HOY, MAÑANA, 21:30…)
        et = etiqueta.upper()
        f_et = _fuente("fuerte", 12 * S)
        tw = _ancho(lz.d, et, f_et, 2) / S
        pw = tw + 40
        x0, y0 = (W / 2 - pw / 2) * S, 26 * S
        lz.capa(lambda o: (o.rounded_rectangle([x0, y0, x0 + pw * S, y0 + 24 * S], radius=12 * S, fill=(255, 255, 255, 28),
                                               outline=(255, 255, 255, 95), width=S),
                           o.ellipse([x0 + 11 * S, y0 + 9.5 * S, x0 + 16 * S, y0 + 14.5 * S], fill=(239, 68, 68, 255))))
        _texto(lz, W / 2 + 6, 38, et, f_et, (255, 255, 255), track=2)

    f_vs = _fuente("fuerte", 62 * S)                     # VS con degradado vertical blanco -> lavanda
    mascara = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mascara).text((W / 2 * S, 92 * S), "VS", font=f_vs, fill=255, anchor="mm")
    y0, y1 = 58 * S, 128 * S
    base = Image.new("RGB", (w, h), (170, 185, 255))
    base.paste(ImageOps.colorize(Image.linear_gradient("L").resize((w, y1 - y0)), (255, 255, 255), (170, 185, 255)), (0, y0))
    capa_vs = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    capa_vs.paste(base.convert("RGBA"), (0, 0), mascara)
    lz.pegar(capa_vs)

    if subtitulo:
        _texto(lz, W / 2, 148, subtitulo.upper(), _fuente("semi", 12 * S), (190, 198, 235), track=5)
    lz.capa(lambda o: o.rectangle([60 * S, (H - 12) * S, (W - 60) * S, (H - 12) * S + S // 2], fill=(255, 255, 255, 30)))

    final = lz.img.convert("RGB").resize((W * 2, H * 2) if hd else (W, H), Image.LANCZOS)
    salida = io.BytesIO()
    final.save(salida, format="PNG", optimize=True)
    return salida.getvalue()


# ---------------------------------------------------------------- API
_MEMO: dict = {}


def _firma(e: dict):
    lg = e["logo"]
    return (e["sigla"], e["ciudad"], e["apodo"], e["c1"], e["c2"],
            lg if isinstance(lg, str) else (len(lg) if isinstance(lg, (bytes, bytearray)) else None))


def banner(a="CHA", b="CHI", etiqueta="HOY", subtitulo="NBA", hd=True, escudo=None) -> bytes:
    """PNG (bytes) del banner «A vs B». hd=True: 1472 × 374; hd=False: 736 × 187 exacto.

    a, b       sigla, nombre o diccionario (ver arriba). A va a la izquierda y B a la derecha.
    etiqueta   texto de la píldora de arriba (por defecto «HOY»); "" la quita.
    subtitulo  texto pequeño bajo el VS (por defecto «NBA»); "" lo quita.
    escudo     función opcional sigla -> URL del logo (por ejemplo favoritos_datos.escudo).
    Lanza ValueError si un equipo no se reconoce.
    """
    ea, eb = equipo(a), equipo(b)
    la, lb = _logo(ea, escudo), _logo(eb, escudo)
    clave = (_firma(ea), _firma(eb), etiqueta, subtitulo, bool(hd), la is not None, lb is not None)
    if clave not in _MEMO:
        if len(_MEMO) > 32:
            _MEMO.clear()
        _MEMO[clave] = _dibujar(ea, eb, etiqueta or "", subtitulo or "", la, lb, bool(hd))
    return _MEMO[clave]


def render(a="CHA", b="CHI", etiqueta="HOY", subtitulo="NBA", ancho=736, centrado=False, escudo=None) -> None:
    """Muestra el banner en la página de Streamlit (máximo `ancho` px; en pantallas angostas se encoge solo)."""
    import base64

    import streamlit as st
    try:
        png = banner(a, b, etiqueta, subtitulo, hd=True, escudo=escudo)
    except ValueError as e:
        st.error(str(e))
        return
    uri = "data:image/png;base64," + base64.b64encode(png).decode()
    lado = "auto" if centrado else "0"
    st.markdown(
        f'<img src="{uri}" alt="{equipo(a)["ciudad"]} vs {equipo(b)["ciudad"]}" '
        f'style="display:block;width:100%;max-width:{int(ancho)}px;height:auto;margin:0 {lado} 1rem {lado};'
        f'border-radius:16px;box-shadow:0 14px 30px -16px rgba(10,14,32,.6)">',
        unsafe_allow_html=True)


def panel(titulo="🖼️ Crear banner VS", expandido=False, escudo=None, key="bvs") -> None:
    """Panel listo para poner en cualquier página: eliges los dos equipos, ves la imagen y la descargas (HD o 736 × 187)."""
    import streamlit as st
    siglas = list(NBA)

    def etq(s):
        return f"{NBA[s][0]} {NBA[s][1]} ({s})"

    with st.expander(titulo, expanded=expandido):
        c1, c2 = st.columns(2)
        a = c1.selectbox("Equipo A (izquierda)", siglas, index=siglas.index("CHA"), format_func=etq, key=f"{key}_a")
        b = c2.selectbox("Equipo B (derecha)", siglas, index=siglas.index("CHI"), format_func=etq, key=f"{key}_b")
        c3, c4 = st.columns(2)
        etiqueta = c3.text_input("Etiqueta de arriba (vacío = sin etiqueta)", "HOY", key=f"{key}_etq")
        subtitulo = c4.text_input("Texto bajo el VS (vacío = sin texto)", "NBA", key=f"{key}_sub")
        if a == b:
            st.warning("Elige dos equipos distintos.")
            return
        with st.spinner("Generando la imagen…"):
            hd = banner(a, b, etiqueta, subtitulo, hd=True, escudo=escudo)
            normal = banner(a, b, etiqueta, subtitulo, hd=False, escudo=escudo)
            oka, okb = logos_ok(a, b, escudo)
        if not (oka and okb):
            faltan = " y ".join(s for s, ok in ((a, oka), (b, okb)) if not ok)
            st.caption(f"⚠️ No se pudo descargar el logo de {faltan}: se dibujó una insignia con sus iniciales. "
                       "Revisa tu conexión y vuelve a elegir el equipo.")
        st.image(hd, width=ANCHO)
        d1, d2 = st.columns(2)
        d1.download_button(f"⬇️ HD ({ANCHO * 2}×{ALTO * 2})", hd, file_name=f"{a}_vs_{b}_{ANCHO * 2}x{ALTO * 2}.png",
                           mime="image/png", use_container_width=True, key=f"{key}_dl_hd")
        d2.download_button(f"⬇️ Normal ({ANCHO}×{ALTO})", normal, file_name=f"{a}_vs_{b}_{ANCHO}x{ALTO}.png",
                           mime="image/png", use_container_width=True, key=f"{key}_dl_1x")


if __name__ == "__main__":
    ea, eb = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else ("CHA", "CHI")
    for hd, sufijo in ((True, f"{ANCHO * 2}x{ALTO * 2}"), (False, f"{ANCHO}x{ALTO}")):
        nombre = f"{ea}_vs_{eb}_{sufijo}.png"
        Path(nombre).write_bytes(banner(ea, eb, hd=hd))
        print("guardado", nombre)
