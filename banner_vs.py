"""Generador de banners «VS» para publicar (TikTok, Instagram, X…): eliges los dos equipos y descargas la imagen.

Archivo independiente: solo usa Pillow y requests (Streamlit ya los trae). Los logos oficiales se bajan al generar desde el
mismo servidor de escudos de ESPN que usa tu app y se guardan en logos_cache/. Si un logo no baja, ese equipo sale con una
insignia con sus iniciales: la imagen nunca falla.

Formatos (parámetro formato):
    "tiktok"    1080 × 1920  vertical, con el contenido dentro de la zona segura de TikTok/Reels
    "cuadrado"  1080 × 1080  para Instagram / X
    "banner"    736 × 187    horizontal (hd=True lo entrega al doble: 1472 × 374)

Uso
    import banner_vs
    banner_vs.pagina()                                   # página completa del generador (selectores + vista previa + descarga)
    png = banner_vs.banner("CHA", "CHI", formato="tiktok")   # bytes PNG
    python banner_vs.py CHA CHI tiktok                   # desde la terminal

Fútbol: pagina() trae también un generador de fútbol (clubes y selecciones de ESPN, con escudo y colores). Desde código:
    banner_vs.banner(banner_vs.equipo_futbol("esp.1", "86"), banner_vs.equipo_futbol("esp.1", "83"), subtitulo="LALIGA")

Equipos: sigla («CHA»), apodo («Lakers») o nombre completo («Chicago Bulls»). Para otras ligas, un diccionario:
    {"nombre": "Colo-Colo", "logo": "https://…/escudo.png", "color": "#111111", "color2": "#ffffff"}
Si tu app ya tiene una función sigla → URL de escudo, pásala con escudo=… y se usará en lugar de la de ESPN.
Fuentes: Poppins si está en la carpeta fuentes/; si no, Montserrat, Segoe UI, Arial o DejaVu.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import time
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
        base = None if x.get("futbol") else NBA.get(sig)   # fútbol: «CHI» o «MIA» no son equipos de la NBA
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


# ---------------------------------------------------------------- fútbol (datos de ESPN)
URL_LIGA = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/teams"
URL_ESCUDO_FUTBOL = "https://a.espncdn.com/i/teamlogos/soccer/500/{id}.png"
LIGAS = {
    # Torneos de clubes de Europa (se actualizan solos con los equipos de la temporada en curso)
    "uefa.champions": "Champions League", "uefa.europa": "Europa League", "uefa.europa.conf": "Conference League",
    # Grandes ligas
    "esp.1": "LaLiga", "eng.1": "Premier League", "ita.1": "Serie A", "ger.1": "Bundesliga", "fra.1": "Ligue 1",
    # Otras ligas de Europa
    "por.1": "Liga Portugal", "ned.1": "Eredivisie", "bel.1": "Liga de Bélgica", "sco.1": "Premiership de Escocia",
    "tur.1": "Süper Lig (Turquía)", "gre.1": "Superliga de Grecia", "aut.1": "Bundesliga de Austria",
    "den.1": "Superliga de Dinamarca", "swe.1": "Allsvenskan (Suecia)", "nor.1": "Eliteserien (Noruega)",
    "eng.2": "Championship (Inglaterra)", "esp.2": "LaLiga 2", "ita.2": "Serie B", "ger.2": "2. Bundesliga", "fra.2": "Ligue 2",
    # América
    "chi.1": "Primera División de Chile", "arg.1": "Liga Profesional Argentina", "bra.1": "Brasileirão",
    "col.1": "Liga BetPlay (Colombia)", "uru.1": "Primera de Uruguay", "ecu.1": "LigaPro (Ecuador)",
    "par.1": "Primera de Paraguay", "per.1": "Liga 1 (Perú)", "bol.1": "Primera de Bolivia", "ven.1": "Liga FUTVE (Venezuela)",
    "mex.1": "Liga MX", "usa.1": "MLS",
    "conmebol.libertadores": "Copa Libertadores", "conmebol.sudamericana": "Copa Sudamericana",
    "concacaf.champions": "Concacaf Champions Cup",
    # Resto del mundo y selecciones
    "sau.1": "Saudi Pro League", "jpn.1": "J1 League (Japón)", "aus.1": "A-League (Australia)",
    "fifa.world": "Selecciones (Mundial)",
}
# Respaldo sin conexión: id de ESPN -> (nombre, abreviatura, color, color2). Si un id no baja, sale la insignia con iniciales.
RESPALDO = {
    "86": ("Real Madrid", "RMA", "#FFFFFF", "#00529F"), "83": ("Barcelona", "BAR", "#A50044", "#004D98"),
    "1068": ("Atlético Madrid", "ATM", "#CB3524", "#272E61"), "360": ("Manchester United", "MAN", "#DA291C", "#FBE122"),
    "382": ("Manchester City", "MCI", "#6CABDD", "#1C2C5B"), "364": ("Liverpool", "LIV", "#C8102E", "#00B2A9"),
    "359": ("Arsenal", "ARS", "#EF0107", "#063672"), "363": ("Chelsea", "CHE", "#034694", "#DBA111"),
    "367": ("Tottenham Hotspur", "TOT", "#132257", "#FFFFFF"), "132": ("Bayern Munich", "BAY", "#DC052D", "#0066B2"),
    "124": ("Borussia Dortmund", "BVB", "#FDE100", "#000000"), "160": ("Paris Saint-Germain", "PSG", "#004170", "#DA291C"),
    "111": ("Juventus", "JUV", "#000000", "#FFFFFF"), "110": ("Inter Milan", "INT", "#0068A8", "#000000"),
    "103": ("AC Milan", "MIL", "#FB090B", "#000000"), "114": ("Napoli", "NAP", "#12A0D7", "#003C82"),
    "1929": ("Benfica", "BEN", "#E20E0E", "#FFFFFF"), "437": ("Porto", "POR", "#003A7D", "#FFFFFF"),
    "139": ("Ajax", "AJA", "#D2122E", "#FFFFFF"), "5": ("Boca Juniors", "BOC", "#0A3A7C", "#F4C300"),
    "16": ("River Plate", "RIV", "#E30613", "#FFFFFF"), "819": ("Flamengo", "FLA", "#C3281C", "#000000"),
}


def _limpiar_color(c, defecto):
    c = str(c or "").lstrip("#")
    return "#" + c if re.fullmatch(r"[0-9a-fA-F]{6}", c) else defecto


def _partir_nombre(nombre: str) -> tuple:
    """«Real Madrid» -> («Real», «Madrid»); «FC Barcelona» -> («Barcelona», «»): el último término va en la segunda línea."""
    n = re.sub(r"^(FC|AFC|CF|SC)\s+|\s+(FC|AFC|CF|SC)$", "", nombre.strip()).strip() or nombre.strip()
    p = n.split()
    return (n, "") if len(p) < 2 else (" ".join(p[:-1]), p[-1])


def _equipo_de_espn(tid, nombre, abrev, color, color2, logo) -> dict:
    c1, c2 = _limpiar_color(color, "#4F46E5"), _limpiar_color(color2, "#1E1B4B")
    if _lum(_hex(c1)) > 0.85 and _lum(_hex(c2)) < 0.85:   # un escudo blanco como color principal da un fondo lavado: se usa el secundario
        c1, c2 = c2, c1
    ciudad, apodo = _partir_nombre(nombre)
    return dict(id=str(tid), nombre=nombre, sigla=str(abrev or _iniciales(nombre)).upper(), ciudad=ciudad, apodo=apodo,
                color=c1, color2=c2, logo=logo or URL_ESCUDO_FUTBOL.format(id=tid), futbol=True)


def _respaldo() -> dict:
    return {i: _equipo_de_espn(i, n, ab, c1, c2, None) for i, (n, ab, c1, c2) in sorted(RESPALDO.items(), key=lambda kv: kv[1][0])}


_MEMO_LIGAS: dict = {}
VIGENCIA = 6 * 3600          # en memoria: 6 h. En disco: 1 día. Pasado ese tiempo se vuelve a pedir a ESPN (plantillas de la temporada)


def actualizar_equipos() -> None:
    """Olvida las listas guardadas (memoria y logos_cache/liga_*.json): la próxima vez se piden de nuevo a ESPN."""
    _MEMO_LIGAS.clear()
    try:
        for f in CACHE_LOGOS.glob("liga_*.json"):
            f.unlink()
    except OSError:
        pass


def equipos_futbol(liga: str) -> tuple:
    """({id: equipo}, en_linea). Equipos de la liga desde ESPN (copia por 1 día en logos_cache/); sin conexión, un respaldo."""
    t = _MEMO_LIGAS.get(liga)
    if t and time.time() - t[0] < VIGENCIA:
        return t[1]
    res = _equipos_futbol(liga)
    if res[1]:
        _MEMO_LIGAS[liga] = (time.time(), res)
    return res


def _equipos_futbol(liga: str) -> tuple:
    ruta = CACHE_LOGOS / f"liga_{_norm(liga)}.json"
    datos = None
    try:
        if ruta.is_file() and time.time() - ruta.stat().st_mtime < 86400:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        datos = None
    if datos is None:
        try:
            import requests
            r = requests.get(URL_LIGA.format(liga=liga), params={"limit": 100}, timeout=8,
                             headers={"User-Agent": "Mozilla/5.0 (banner-vs)"})
            r.raise_for_status()
            datos = r.json()
            try:
                CACHE_LOGOS.mkdir(exist_ok=True)
                ruta.write_text(json.dumps(datos), encoding="utf-8")
            except OSError:
                pass
        except Exception:  # noqa: BLE001
            try:                                          # copia vieja antes que nada
                datos = json.loads(ruta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                datos = None
    out = {}
    try:
        for sp in datos["sports"]:
            for lg in sp["leagues"]:
                for t in lg["teams"]:
                    t = t["team"]
                    logos = t.get("logos") or []
                    out[str(t["id"])] = _equipo_de_espn(t["id"], t.get("displayName") or t.get("name"), t.get("abbreviation"),
                                                        t.get("color"), t.get("alternateColor"),
                                                        logos[0].get("href") if logos else None)
    except (TypeError, KeyError):
        out = {}
    if not out:
        return _respaldo(), False
    return dict(sorted(out.items(), key=lambda kv: _norm(kv[1]["nombre"]))), True


def equipo_futbol(liga: str, id_equipo) -> dict:
    """Diccionario listo para banner() de un club o selección de ESPN (ver LIGAS). KeyError si el id no está en esa liga."""
    return equipos_futbol(liga)[0][str(id_equipo)]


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


@lru_cache(maxsize=96)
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
    """Lienzo de W × H px dibujado a escala s (supersampling). Todas las coordenadas que se pasan están en px de SALIDA."""

    def __init__(self, w: int, h: int, s: int):
        self.w, self.h, self.s = w, h, s
        grad = Image.linear_gradient("L").resize((w * s, h * s))
        self.img = ImageOps.colorize(grad, (20, 26, 54), (11, 16, 32)).convert("RGBA")

    def pegar(self, capa):
        self.img = Image.alpha_composite(self.img, capa)

    def capa(self, fn):
        """Dibuja con transparencia real: las formas van en una capa aparte que luego se mezcla."""
        o = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        fn(ImageDraw.Draw(o), self.s)
        self.pegar(o)

    def vacia(self, modo="RGBA", color=(0, 0, 0, 0)):
        return Image.new(modo, self.img.size, color)

    def fuente(self, familia, px):
        return _fuente(familia, max(1, int(round(px * self.s))))

    def ancho(self, txt, f, track=0):
        d = ImageDraw.Draw(self.img)
        return sum(d.textlength(ch, font=f) for ch in txt) + track * self.s * max(len(txt) - 1, 0)

    def texto(self, x, y, txt, f, fill, track=0):
        d, s = ImageDraw.Draw(self.img), self.s
        if not track:
            d.text((x * s, y * s), txt, font=f, fill=fill, anchor="mm")
            return
        cx = x * s - self.ancho(txt, f, track) / 2
        for ch in txt:
            d.text((cx, y * s), ch, font=f, fill=fill, anchor="lm")
            cx += d.textlength(ch, font=f) + track * s

    def ajustado(self, txt, familia, px, ancho_max, track=0):
        """Fuente más grande (hasta px) con la que el texto cabe en ancho_max."""
        while px > 8:
            f = self.fuente(familia, px)
            if self.ancho(txt, f, track) <= ancho_max * self.s:
                return f
            px *= 0.94
        return self.fuente(familia, 8)


def _brillo(lz, cx, cy, r, color, alpha):
    capa = lz.vacia()
    s = lz.s
    ImageDraw.Draw(capa).ellipse([(cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s], fill=tuple(color) + (alpha,))
    lz.pegar(capa.filter(ImageFilter.GaussianBlur(r * s * 0.42)))


def _insignia(lz, cx, cy, r, color, logo, sigla):
    s = lz.s
    x0, y0, x1, y1 = (cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s
    sh = lz.vacia()
    ImageDraw.Draw(sh).ellipse([x0, y0 + r * .17 * s, x1, y1 + r * .17 * s], fill=tuple(color) + (170,))
    lz.pegar(sh.filter(ImageFilter.GaussianBlur(r * .28 * s)))
    mascara = lz.vacia("L", 0)
    ImageDraw.Draw(mascara).ellipse([x0, y0, x1, y1], fill=255)
    if logo is not None:
        placa = lz.vacia()
        placa.paste(Image.new("RGBA", lz.img.size, (240, 243, 251, 255)), (0, 0), mascara)
        lz.pegar(placa)
        caja = logo.split()[3].getbbox()                 # recorta el margen transparente para aprovechar el círculo
        if caja:
            logo = logo.crop(caja)
        lado = 2 * r * 0.70 * s
        k = min(lado / logo.width, lado / logo.height)
        lg = logo.resize((max(1, int(logo.width * k)), max(1, int(logo.height * k))), Image.LANCZOS)
        capa = lz.vacia()
        capa.paste(lg, (int(cx * s - lg.width / 2), int(cy * s - lg.height / 2)), lg)
        lz.pegar(capa)
    else:                                                # sin logo: círculo con degradado y las iniciales
        oscuro = _mezcla(color, (0, 0, 0), 0.55)
        n = max(2, int(2 * r * s))
        diag = ImageOps.colorize(Image.linear_gradient("L").resize((n, n)), color, oscuro).convert("RGBA")
        cir = lz.vacia()
        cir.paste(diag, (int(x0), int(y0)))
        sin = lz.vacia()
        sin.paste(cir, (0, 0), mascara)
        lz.pegar(sin)
        t = sigla[:4]
        lz.texto(cx, cy + r * .03, t, lz.ajustado(t, "fuerte", r * .7, 2 * r * .8, 1), (255, 255, 255), track=r * .03)
    lw = max(2, r * .07 * s)
    lz.capa(lambda o, s_: (o.ellipse([x0, y0, x1, y1], outline=(255, 255, 255, 90), width=int(lw)),
                           o.ellipse([x0 + lw * 1.5, y0 + lw * 1.5, x1 - lw * 1.5, y1 - lw * 1.5],
                                     outline=(255, 255, 255, 40), width=max(1, int(lw / 3)))))


def _pildora(lz, cx, cy, texto, px):
    f = lz.fuente("fuerte", px)
    tw = lz.ancho(texto, f, px * .16) / lz.s
    pw, ph = tw + px * 3.3, px * 2
    x0, y0 = (cx - pw / 2) * lz.s, (cy - ph / 2) * lz.s
    p = px * lz.s
    lz.capa(lambda o, s_: (o.rounded_rectangle([x0, y0, x0 + pw * s_, y0 + ph * s_], radius=ph * s_ / 2,
                                               fill=(255, 255, 255, 28), outline=(255, 255, 255, 95), width=max(1, int(p / 12))),
                           o.ellipse([x0 + p * .9, cy * s_ - p * .22, x0 + p * 1.33, cy * s_ + p * .22], fill=(239, 68, 68, 255))))
    lz.texto(cx + px * .5, cy, texto, f, (255, 255, 255), track=px * .16)


def _vs(lz, cx, cy, px):
    """«VS» con degradado vertical blanco → lavanda."""
    s = lz.s
    f = lz.fuente("fuerte", px)
    mascara = lz.vacia("L", 0)
    ImageDraw.Draw(mascara).text((cx * s, cy * s), "VS", font=f, fill=255, anchor="mm")
    y0, y1 = int((cy - px * .6) * s), int((cy + px * .6) * s)
    base = Image.new("RGB", lz.img.size, (170, 185, 255))
    base.paste(ImageOps.colorize(Image.linear_gradient("L").resize((lz.img.size[0], max(1, y1 - y0))), (255, 255, 255),
                                 (170, 185, 255)), (0, y0))
    capa = lz.vacia()
    capa.paste(base.convert("RGBA"), (0, 0), mascara)
    lz.pegar(capa)


def _equipo_txt(lz, cx, y_ciudad, y_apodo, eq, px_ciudad, px_apodo, ancho_max, track_ciudad, track_apodo):
    ciudad, apodo = eq["ciudad"].upper(), eq["apodo"].upper()
    if apodo:
        lz.texto(cx, y_ciudad, ciudad, lz.ajustado(ciudad, "fuerte", px_ciudad, ancho_max, track_ciudad), (255, 255, 255), track_ciudad)
        lz.texto(cx, y_apodo, apodo, lz.ajustado(apodo, "semi", px_apodo, ancho_max, track_apodo), (235, 238, 250), track_apodo)
    else:
        y = (y_ciudad + y_apodo) / 2 + px_apodo * .3
        lz.texto(cx, y, ciudad, lz.ajustado(ciudad, "fuerte", px_ciudad, ancho_max, track_ciudad), (255, 255, 255), track_ciudad)


def _barra(lz, va, vb, alto):
    d = ImageDraw.Draw(lz.img)
    w = lz.img.size[0]
    for x in range(w):                                   # franja superior: color de A → color de B
        d.line([(x, 0), (x, alto * lz.s)], fill=_mezcla(va, vb, x / w))


# Tamaños de salida (ancho, alto) y supersampling de cada formato
TAMANOS = {"tiktok": (1080, 1920), "cuadrado": (1080, 1080), "banner": (ANCHO, ALTO)}
FORMATOS = {"tiktok": "TikTok / Reels vertical (1080 × 1920)", "cuadrado": "Cuadrado Instagram / X (1080 × 1080)",
            "banner": "Banner horizontal (736 × 187, HD 1472 × 374)"}


def _dibujar(a, b, etiqueta, subtitulo, logo_a, logo_b, formato, hd, compacto=False, ancho=None) -> bytes:
    W, H = TAMANOS[formato]
    s = 4 if formato == "banner" else 2
    lz = _Lienzo(W, H, s)
    va, vb = _vivo(a["c1"], a["c2"]), _vivo(b["c1"], b["c2"])
    et, sub = (etiqueta or "").upper(), (subtitulo or "").upper()

    if formato == "banner":
        # compacto: los equipos se acercan al centro (quedan dentro de la zona segura de TikTok/Reels)
        xa, xb, aw = (243, 493, 146) if compacto else (122, 614, 215)   # compacto: cada equipo en el centro de su mitad de la zona segura
        if compacto:                                       # el color de cada equipo se centra exactamente detrás de él
            _brillo(lz, xa, 100, 165, va, 150)
            _brillo(lz, xb, 100, 165, vb, 155)
        else:
            _brillo(lz, xa - 62, 100, 170, va, 120)
            _brillo(lz, xb + 62, 100, 170, vb, 125)
        _brillo(lz, 368, 0, 150, (90, 80, 200), 70)
        _barra(lz, va, vb, 4)
        for cx, eq, logo, vivo in ((xa, a, logo_a, va), (xb, b, logo_b, vb)):
            _insignia(lz, cx, 80, 36, vivo, logo, eq["sigla"])
            _equipo_txt(lz, cx, 132, 153, eq, 23, 13, aw, 1.5, 4)
        if et:
            _pildora(lz, W / 2, 38, et, 12)
        _vs(lz, W / 2, 92, 54 if compacto else 62)
        if sub:
            lz.texto(W / 2, 148, sub, lz.fuente("semi", 12), (190, 198, 235), track=5)
        lz.capa(lambda o, s_: o.rectangle([60 * s_, (H - 12) * s_, (W - 60) * s_, (H - 12) * s_ + s_ // 2], fill=(255, 255, 255, 30)))

    elif formato == "cuadrado":
        _brillo(lz, 150, 450, 560, va, 125)
        _brillo(lz, 930, 450, 560, vb, 130)
        _brillo(lz, 540, 0, 420, (90, 80, 200), 70)
        _barra(lz, va, vb, 12)
        for cx, eq, logo, vivo in ((235, a, logo_a, va), (845, b, logo_b, vb)):
            _insignia(lz, cx, 450, 120, vivo, logo, eq["sigla"])
            _equipo_txt(lz, cx, 650, 718, eq, 58, 32, 440, 3, 9)
        if et:
            _pildora(lz, W / 2, 170, et, 36)
        _vs(lz, W / 2, 450, 125)
        if sub:
            lz.texto(W / 2, 560, sub, lz.fuente("semi", 34), (190, 198, 235), track=12)

    else:  # tiktok: todo el contenido queda entre y≈200 y y≈1540, fuera de la botonera de TikTok
        _brillo(lz, 540, 440, 800, va, 125)
        _brillo(lz, 540, 1480, 800, vb, 130)
        _brillo(lz, 540, 960, 520, (90, 80, 200), 60)
        _barra(lz, va, vb, 14)
        _pildora(lz, W / 2, 225, et, 44) if et else None
        _insignia(lz, 540, 450, 140, va, logo_a, a["sigla"])
        _equipo_txt(lz, 540, 650, 722, a, 80, 44, 940, 4, 12)
        _vs(lz, 540, 900, 210)
        if sub:
            lz.texto(540, 1020, sub, lz.fuente("semi", 38), (190, 198, 235), track=14)
        _insignia(lz, 540, 1200, 140, vb, logo_b, b["sigla"])
        _equipo_txt(lz, 540, 1400, 1472, b, 80, 44, 940, 4, 12)

    salida = (W * 2, H * 2) if (formato == "banner" and hd) else (W, H)
    if formato == "banner" and ancho:                     # ancho exacto pedido: se dibuja a 4x y se reduce una sola vez (nítido)
        salida = (int(ancho), max(1, round(H * int(ancho) / W)))
    final = lz.img.convert("RGB").resize(salida, Image.LANCZOS)
    buf = io.BytesIO()
    final.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------- API
_MEMO: dict = {}


def _firma(e: dict):
    lg = e["logo"]
    return (e["sigla"], e["ciudad"], e["apodo"], e["c1"], e["c2"],
            lg if isinstance(lg, str) else (len(lg) if isinstance(lg, (bytes, bytearray)) else None))


def banner(a="CHA", b="CHI", etiqueta="HOY", subtitulo="NBA", formato="tiktok", hd=True, escudo=None,
           compacto=False, ancho=None) -> bytes:
    """PNG (bytes) del banner «A vs B».

    a, b       sigla, nombre o diccionario (ver arriba). En el vertical, A va arriba y B abajo; en los demás, A a la izquierda.
    etiqueta   texto de la píldora superior (HOY, MAÑANA, 21:30…); "" la quita.
    subtitulo  texto pequeño bajo/entre el VS (p. ej. «NBA · 9:30 PM»); "" lo quita.
    formato    "tiktok" (1080×1920), "cuadrado" (1080×1080) o "banner" (736×187; con hd=True, 1472×374).
    escudo     función opcional sigla → URL del logo.
    compacto   solo en «banner»: acerca los equipos al centro (para fondos verticales con la botonera de TikTok).
    ancho      solo en «banner»: ancho exacto de salida en px (el alto sale proporcional); sustituye a hd.
    Lanza ValueError si un equipo no se reconoce.
    """
    if formato not in TAMANOS:
        raise ValueError(f"Formato desconocido «{formato}». Usa: {', '.join(TAMANOS)}.")
    ea, eb = equipo(a), equipo(b)
    la, lb = _logo(ea, escudo), _logo(eb, escudo)
    clave = (_firma(ea), _firma(eb), etiqueta, subtitulo, formato, bool(hd), la is not None, lb is not None,
             bool(compacto), ancho)
    if clave not in _MEMO:
        if len(_MEMO) > 12:
            _MEMO.clear()
        _MEMO[clave] = _dibujar(ea, eb, etiqueta or "", subtitulo or "", la, lb, formato, bool(hd),
                                bool(compacto), ancho)
    return _MEMO[clave]


def render(a="CHA", b="CHI", etiqueta="HOY", subtitulo="NBA", ancho=736, escudo=None) -> None:
    """Muestra un banner horizontal dentro de cualquier página (opcional; el generador completo es pagina())."""
    import streamlit as st
    try:
        st.image(banner(a, b, etiqueta, subtitulo, formato="banner", escudo=escudo), width=ancho)
    except ValueError as e:
        st.error(str(e))


def _lado_futbol(st, col, key, lado, titulo, liga_def, id_def):
    """Liga + equipo de un lado del banner de fútbol. Devuelve (equipo, liga, en_linea)."""
    ss = st.session_state
    kl, kt = f"{key}_f{lado}_liga", f"{key}_f{lado}_eq"
    ss.setdefault(kl, liga_def)
    liga = col.selectbox(f"Liga o torneo ({titulo})", list(LIGAS), format_func=LIGAS.get, key=kl)
    equipos, en_linea = equipos_futbol(liga)
    if ss.get(kt) not in equipos:                          # al cambiar de liga, el equipo anterior ya no existe
        ss[kt] = id_def if id_def in equipos else next(iter(equipos))
    tid = col.selectbox(f"Equipo {titulo}", list(equipos), format_func=lambda i: equipos[i]["nombre"], key=kt)
    return equipos[tid], liga, en_linea


def pagina(escudo=None, key="bvs") -> None:
    """Página completa del generador: eliges deporte, equipos y formato, ves la vista previa y descargas el PNG listo para publicar."""
    import streamlit as st
    ss = st.session_state
    siglas = sorted(NBA, key=lambda s: NBA[s][0] + NBA[s][1])

    def etq(s):
        return f"{NBA[s][0]} {NBA[s][1]} ({s})"

    st.title("🎬 Generador de banners")
    st.caption("Elige el deporte, los dos equipos y el formato: se genera la imagen con los logos oficiales, lista para TikTok, Reels o Instagram.")
    deporte = st.radio("Deporte", ["🏀 NBA", "⚽ Fútbol"], horizontal=True, key=f"{key}_dep")
    futbol = deporte.endswith("Fútbol")

    c1, cx, c2 = st.columns([5, 1.2, 5])
    if not futbol:
        ss.setdefault(f"{key}_a", "CHA")
        ss.setdefault(f"{key}_b", "CHI")

        def _intercambiar():
            ss[f"{key}_a"], ss[f"{key}_b"] = ss[f"{key}_b"], ss[f"{key}_a"]

        a = c1.selectbox("Equipo A (arriba / izquierda)", siglas, format_func=etq, key=f"{key}_a")
        cx.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
        cx.button("⇄", on_click=_intercambiar, help="Intercambiar equipos", key=f"{key}_sw", use_container_width=True)
        b = c2.selectbox("Equipo B (abajo / derecha)", siglas, format_func=etq, key=f"{key}_b")
        a_id, b_id, sub_def, sub_key = a, b, "NBA", f"{key}_sub_nba"
        en_linea = True
    else:
        def _intercambiar_f():
            for suf in ("liga", "eq"):
                ss[f"{key}_fa_{suf}"], ss[f"{key}_fb_{suf}"] = ss[f"{key}_fb_{suf}"], ss[f"{key}_fa_{suf}"]

        with st.spinner("Cargando equipos…"):
            a, liga_a, on_a = _lado_futbol(st, c1, key, "a", "A (arriba / izquierda)", "esp.1", "86")
            b, liga_b, on_b = _lado_futbol(st, c2, key, "b", "B (abajo / derecha)", "esp.1", "83")
        cx.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
        cx.button("⇄", on_click=_intercambiar_f, help="Intercambiar equipos", key=f"{key}_sw_f", use_container_width=True)
        en_linea = on_a and on_b
        if not en_linea:
            st.caption("⚠️ No se pudo leer la lista de equipos de esa liga desde ESPN (sin conexión, o ESPN no la tiene): "
                       "se muestran algunos clubes destacados.")
        if st.button("🔄 Actualizar equipos", key=f"{key}_upd", help="Vuelve a pedir a ESPN las plantillas de equipos de la temporada."):
            actualizar_equipos()
            st.rerun()
        a_id, b_id = (liga_a, a["id"]), (liga_b, b["id"])
        sub_def = LIGAS[liga_a] if liga_a == liga_b else ""
        sub_key = f"{key}_sub_f_{liga_a}_{liga_b}"

    formato = st.radio("Formato", list(FORMATOS), format_func=FORMATOS.get, horizontal=True, key=f"{key}_fmt")
    c3, c4 = st.columns(2)
    etiqueta = c3.text_input("Etiqueta superior (vacío = sin etiqueta)", "HOY", max_chars=18, key=f"{key}_etq",
                             help="Por ejemplo: HOY, MAÑANA, 21:30, PLAYOFFS, FINAL.")
    subtitulo = c4.text_input("Texto bajo el VS (vacío = sin texto)", sub_def, max_chars=30, key=sub_key,
                              help="Por ejemplo: NBA · 9:30 PM, LALIGA, CHAMPIONS LEAGUE.")
    if a_id == b_id:
        st.warning("Elige dos equipos distintos.")
        return

    with st.spinner("Generando la imagen…"):
        png = banner(a, b, etiqueta, subtitulo, formato=formato, escudo=None if futbol else escudo)
        oka, okb = logos_ok(a, b, None if futbol else escudo)
    if not (oka and okb):
        nom = (lambda e: e["nombre"]) if futbol else (lambda e: e["sigla"])
        faltan = " y ".join(nom(equipo(x)) for x, ok in ((a, oka), (b, okb)) if not ok)
        st.caption(f"⚠️ No se pudo descargar el logo de {faltan}: se dibujó una insignia con sus iniciales. "
                   "Revisa la conexión y vuelve a elegir el equipo.")
    w, h = TAMANOS[formato]
    izq, der, _ = st.columns([2, 3, 2]) if formato == "tiktok" else (None, st.container(), None)
    (der if formato == "tiktok" else st).image(png, use_container_width=(formato != "tiktok"))
    suf = f"{w * 2}x{h * 2}" if formato == "banner" else f"{w}x{h}"
    ida = a["sigla"] if futbol else a
    idb = b["sigla"] if futbol else b
    st.download_button(f"⬇️ Descargar PNG ({suf})", png, file_name=f"{ida}_vs_{idb}_{formato}.png", mime="image/png",
                       type="primary", key=f"{key}_dl")


if __name__ == "__main__":
    ea, eb = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else ("CHA", "CHI")
    fm = sys.argv[3] if len(sys.argv) >= 4 else "tiktok"
    nombre = f"{ea}_vs_{eb}_{fm}.png"
    Path(nombre).write_bytes(banner(ea, eb, formato=fm))
    print("guardado", nombre)
