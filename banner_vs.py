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

Tenis: pagina() trae también jugadores ATP y WTA del ranking de ESPN (foto en el círculo; si no hay foto, la bandera; si no, iniciales):
    banner_vs.banner(banner_vs.jugador_tenis("atp", "3782"), banner_vs.jugador_manual("Nicolás Jarry", "CHI"))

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
        base = None if (x.get("futbol") or x.get("externo")) else NBA.get(sig)   # fútbol: «CHI» o «MIA» no son equipos de la NBA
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


# ---------------------------------------------------------------- tenis (ranking de ESPN)
URL_RANKING = "https://site.api.espn.com/apis/site/v2/sports/tennis/{tour}/rankings"
URL_FOTO_TENIS = "https://a.espncdn.com/i/headshots/tennis/players/full/{id}.png"
URL_BANDERA = "https://a.espncdn.com/i/teamlogos/countries/500/{pais}.png"
TOURS = {"atp": "ATP (hombres)", "wta": "WTA (mujeres)"}
# colores por país (bandera): se usan como colores del jugador
PAISES = {
    "ESP": ("#C60B1E", "#FFC400"), "USA": ("#B22234", "#3C3B6E"), "SRB": ("#C6363C", "#0C4076"), "ITA": ("#009246", "#CE2B37"),
    "GER": ("#DD0000", "#FFCE00"), "FRA": ("#0055A4", "#EF4135"), "GBR": ("#012169", "#C8102E"), "RUS": ("#0039A6", "#D52B1E"),
    "GRE": ("#0D5EAF", "#FFFFFF"), "DEN": ("#C8102E", "#FFFFFF"), "NOR": ("#BA0C2F", "#00205B"), "POL": ("#DC143C", "#FFFFFF"),
    "CAN": ("#D80621", "#FFFFFF"), "AUS": ("#012169", "#E4002B"), "ARG": ("#74ACDF", "#F6B40E"), "CHI": ("#D52B1E", "#0039A6"),
    "BRA": ("#009C3B", "#FFDF00"), "JPN": ("#BC002D", "#FFFFFF"), "CZE": ("#11457E", "#D7141A"), "KAZ": ("#00AFCA", "#FEC50C"),
    "BLR": ("#C8313E", "#4AA657"), "TUN": ("#E70013", "#FFFFFF"), "CHN": ("#DE2910", "#FFDE00"), "SUI": ("#D52B1E", "#FFFFFF"),
    "AUT": ("#ED2939", "#FFFFFF"), "BUL": ("#00966E", "#D62612"), "CRO": ("#171796", "#FF0000"), "NED": ("#21468B", "#AE1C28"),
    "BEL": ("#000000", "#FAE042"), "SWE": ("#006AA7", "#FECC02"), "UKR": ("#0057B7", "#FFD700"), "ROU": ("#002B7F", "#FCD116"),
    "COL": ("#FCD116", "#003893"), "MEX": ("#006847", "#CE1126"), "PER": ("#D91023", "#FFFFFF"), "HUN": ("#CD2A3E", "#436F4D"),
    "LAT": ("#9E3039", "#FFFFFF"), "CAN ": ("#D80621", "#FFFFFF"), "TPE": ("#FE0000", "#000095"), "IND": ("#FF9933", "#138808"),
}
_PALETA = [("#1D4ED8", "#0B1B4D"), ("#B91C1C", "#3B0A0A"), ("#047857", "#052E22"), ("#7C3AED", "#2E1065"),
           ("#C2410C", "#431407"), ("#0E7490", "#082F3A"), ("#BE185D", "#500724"), ("#4D7C0F", "#1A2E05")]
# Respaldo sin conexión (sin foto): nombre, país
RESPALDO_TENIS = {
    "atp": [("Jannik Sinner", "ITA"), ("Carlos Alcaraz", "ESP"), ("Novak Djokovic", "SRB"), ("Alexander Zverev", "GER"),
            ("Daniil Medvedev", "RUS"), ("Taylor Fritz", "USA"), ("Casper Ruud", "NOR"), ("Alex de Minaur", "AUS"),
            ("Andrey Rublev", "RUS"), ("Holger Rune", "DEN"), ("Stefanos Tsitsipas", "GRE"), ("Ben Shelton", "USA"),
            ("Tommy Paul", "USA"), ("Jack Draper", "GBR"), ("Lorenzo Musetti", "ITA"), ("Nicolás Jarry", "CHI"),
            ("Alejandro Tabilo", "CHI")],
    "wta": [("Aryna Sabalenka", "BLR"), ("Iga Swiatek", "POL"), ("Coco Gauff", "USA"), ("Elena Rybakina", "KAZ"),
            ("Jessica Pegula", "USA"), ("Jasmine Paolini", "ITA"), ("Madison Keys", "USA"), ("Mirra Andreeva", "RUS"),
            ("Qinwen Zheng", "CHN"), ("Emma Navarro", "USA"), ("Amanda Anisimova", "USA"), ("Naomi Osaka", "JPN"),
            ("Ons Jabeur", "TUN"), ("Marketa Vondrousova", "CZE")],
}


def _nombre_tenis(nombre: str) -> tuple:
    """«Carlos Alcaraz» -> (apellido grande «Alcaraz», nombre pequeño «Carlos»); «Alex de Minaur» -> («de Minaur», «Alex»)."""
    p = nombre.split()
    return (nombre, "") if len(p) < 2 else (" ".join(p[1:]), p[0])


def _jugador(pid, nombre, pais, foto=None) -> dict:
    pais = (pais or "").upper()[:3]
    if pais in PAISES:
        c1, c2 = PAISES[pais]
    else:
        c1, c2 = _PALETA[int(hashlib.sha1(nombre.encode()).hexdigest(), 16) % len(_PALETA)]
    ciudad, apodo = _nombre_tenis(nombre)
    return dict(id=str(pid), nombre=nombre, sigla=_iniciales(nombre), slug=_norm(ciudad)[:18] or "jugador", pais=pais,
                ciudad=ciudad, apodo=apodo, color=c1, color2=c2, foto=True, externo=True,
                logo=foto or (URL_FOTO_TENIS.format(id=pid) if str(pid).isdigit() else None),
                logo_alt=URL_BANDERA.format(pais=pais.lower()) if pais else None)


def jugador_manual(nombre: str, pais: str = "") -> dict:
    """Jugador escrito a mano (sin foto): bandera si das el país (sigla de 3 letras, p. ej. «CHI»), si no, iniciales."""
    nombre = " ".join(str(nombre).split())
    if not nombre:
        raise ValueError("Escribe el nombre del jugador.")
    return _jugador("m_" + _norm(nombre), nombre, pais)


_MEMO_TENIS: dict = {}


def jugadores_tenis(tour: str) -> tuple:
    """({id: jugador}, en_linea) con el ranking de ESPN del circuito («atp» o «wta»); copia en logos_cache/ por 1 día."""
    t = _MEMO_TENIS.get(tour)
    if t and time.time() - t[0] < VIGENCIA:
        return t[1]
    res = _jugadores_tenis(tour)
    if res[1]:
        _MEMO_TENIS[tour] = (time.time(), res)
    return res


def _jugadores_tenis(tour: str) -> tuple:
    ruta = CACHE_LOGOS / f"tenis_{tour}.json"
    datos = None
    try:
        if ruta.is_file() and time.time() - ruta.stat().st_mtime < 86400:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        datos = None
    if datos is None:
        try:
            import requests
            r = requests.get(URL_RANKING.format(tour=tour), params={"limit": 200}, timeout=8,
                             headers={"User-Agent": "Mozilla/5.0 (banner-vs)"})
            r.raise_for_status()
            datos = r.json()
            try:
                CACHE_LOGOS.mkdir(exist_ok=True)
                ruta.write_text(json.dumps(datos), encoding="utf-8")
            except OSError:
                pass
        except Exception:  # noqa: BLE001
            try:
                datos = json.loads(ruta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                datos = None
    out, vistos = [], set()

    def recorrer(x):
        if isinstance(x, dict):
            a = x.get("athlete")
            if isinstance(a, dict) and a.get("id"):
                yield x, a
            for v in x.values():
                yield from recorrer(v)
        elif isinstance(x, list):
            for v in x:
                yield from recorrer(v)

    try:
        for fila, a in recorrer(datos):
            pid = str(a["id"])
            nombre = a.get("displayName") or a.get("fullName") or a.get("shortName")
            if not nombre or pid in vistos:
                continue
            vistos.add(pid)
            flag = a.get("flag") or {}
            href = flag.get("href") if isinstance(flag, dict) else None
            m = re.search(r"/([a-z]{2,3})\.png", href or "")
            pais = m.group(1) if m else ""
            foto = a.get("headshot", {}).get("href") if isinstance(a.get("headshot"), dict) else None
            rk = fila.get("current") if isinstance(fila.get("current"), int) else 10 ** 6
            out.append((rk, _jugador(pid, nombre, pais, foto)))
    except (TypeError, KeyError, AttributeError):
        out = []
    if not out:
        return {j["id"]: j for j in (_jugador(f"r_{tour}_{i}", n, c) for i, (n, c) in enumerate(RESPALDO_TENIS[tour]))}, False
    out.sort(key=lambda t: t[0])
    return {j["id"]: j for _, j in out}, True


def jugador_tenis(tour: str, id_jugador) -> dict:
    """Diccionario listo para banner() de un jugador del ranking ATP/WTA de ESPN. KeyError si no está en el ranking."""
    return jugadores_tenis(tour)[0][str(id_jugador)]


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
    for u in (url, eq.get("logo_alt")):                  # tenis: foto del jugador y, si no baja, su bandera
        if not u:
            continue
        datos = _descargar(u)
        im = _abrir(datos) if datos else None
        if im is not None:
            if eq.get("foto"):
                im.info["foto"] = True                   # se dibuja a pantalla completa dentro del círculo
            return im
    return None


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
    if logo is not None and logo.info.get("foto"):       # foto o bandera: recortada en el círculo, sobre el color del jugador
        n = max(2, int(2 * r * s))
        lado = min(logo.size)
        x0c = (logo.width - lado) // 2
        cuadro = logo.crop((x0c, 0, x0c + lado, lado)).resize((n, n), Image.LANCZOS)
        base = ImageOps.colorize(Image.linear_gradient("L").resize((n, n)), color, _mezcla(color, (0, 0, 0), 0.55)).convert("RGBA")
        base.alpha_composite(cuadro)
        cir = lz.vacia()
        cir.paste(base, (int(x0), int(y0)))
        sin = lz.vacia()
        sin.paste(cir, (0, 0), mascara)
        lz.pegar(sin)
    elif logo is not None:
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
TAMANOS = {"plantilla": (736, 1298), "tiktok": (1080, 1920), "cuadrado": (1080, 1080), "banner": (ANCHO, ALTO)}
FORMATOS = {"plantilla": "Plantilla L'ELITE vertical (736 × 1298)",
            "tiktok": "TikTok / Reels vertical (1080 × 1920)", "cuadrado": "Cuadrado Instagram / X (1080 × 1080)",
            "banner": "Banner horizontal (736 × 187, HD 1472 × 374)"}

# Plantilla: foto de fondo vertical 736 × 1298 (con el logo L'ELITE, la cancha y el @usuario ya incluidos) y, encima, la franja
# del banner en la misma posición de siempre. Guarda tu imagen como plantillas/fondo.png (o .jpg / .jpeg / .webp).
PLANTILLA_Y = 476                # y (px) donde empieza la franja del banner (alto 187)
CARPETA_PLANTILLAS = CARPETA / "plantillas"


def _fondo_plantilla(deporte=None):
    """(imagen 736 × 1298, encontrada). Busca plantillas/fondo_<deporte>.* («nba», «futbol», «tenis»); si no existe, plantillas/fondo.*;
    si tampoco, un degradado oscuro para que nunca falle."""
    W, H = TAMANOS["plantilla"]
    nombres = [f"fondo_{deporte}.{e}" for e in ("png", "jpg", "jpeg", "webp")] if deporte else []
    nombres += [f"fondo.{e}" for e in ("png", "jpg", "jpeg", "webp")]
    for n in nombres:
        p = CARPETA_PLANTILLAS / n
        if p.is_file():
            try:
                im = Image.open(p)
                im.load()
                return ImageOps.fit(im.convert("RGB"), (W, H), Image.LANCZOS), True
            except Exception:  # noqa: BLE001
                continue
    grad = Image.linear_gradient("L").resize((W, H))
    return ImageOps.colorize(grad, (20, 26, 54), (11, 16, 32)).convert("RGB"), False


USUARIO = "@L_ELITEEEE"          # texto sobre la cancha (cámbialo aquí)
USUARIO_Y = 1025                  # centro vertical del texto
LOGO_CAJA = (374, 298, 250, 215)  # logo: centro x, centro y, ancho y alto máximos (plantillas/logo.png, PNG con transparencia)


def _fuente_serif(px: int):
    for n in ("DejaVuSerif.ttf", "georgia.ttf", "times.ttf", "Times New Roman.ttf", "LiberationSerif-Regular.ttf"):
        try:
            return ImageFont.truetype(n, px)
        except OSError:
            continue
    return _fuente("semi", px)


def _marca_plantilla(fondo) -> None:
    """Dibuja sobre el fondo el logo (plantillas/logo.png, si existe) y el @usuario con letras espaciadas."""
    W = fondo.width
    for n in ("logo.png", "logo.webp", "logo.jpg", "logo.jpeg"):
        p = CARPETA_PLANTILLAS / n
        if p.is_file():
            try:
                lg = Image.open(p).convert("RGBA")
                if lg.split()[3].getextrema()[0] == 255:   # logo blanco sobre fondo negro, sin transparencia: lo negro pasa a transparente
                    lum = lg.convert("L").point(lambda v: 0 if v < 40 else min(255, int((v - 40) * 255 / 175)))
                    lg = Image.merge("RGBA", (*Image.new("RGB", lg.size, (244, 241, 234)).split(), lum))
                caja = lg.split()[3].getbbox()
                if caja:
                    lg = lg.crop(caja)
                cx, cy, mw, mh = LOGO_CAJA
                k = min(mw / lg.width, mh / lg.height)
                lg = lg.resize((max(1, int(lg.width * k)), max(1, int(lg.height * k))), Image.LANCZOS)
                fondo.paste(lg, (int(cx - lg.width / 2), int(cy - lg.height / 2)), lg)
            except Exception:  # noqa: BLE001
                pass
            break
    if USUARIO:
        capa = Image.new("RGBA", fondo.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(capa)
        f, track = _fuente_serif(44), 9
        total = sum(d.textlength(ch, font=f) for ch in USUARIO) + track * (len(USUARIO) - 1)
        x = (W - total) / 2
        for ch in USUARIO:
            d.text((x + 2, USUARIO_Y + 2), ch, font=f, fill=(0, 0, 0, 90), anchor="lm")
            d.text((x, USUARIO_Y), ch, font=f, fill=(255, 255, 255, 235), anchor="lm")
            x += d.textlength(ch, font=f) + track
        fondo.paste(capa, (0, 0), capa)


# ---- Texto libre sobre la imagen (todo editable desde la página: tamaño, letras, fondo, negrita, cursiva, posición) ----
# Desde código se pasa un diccionario con estas claves (las que falten toman el valor de TEXTO_DEF).
TEXTO_DEF = dict(tam=50, color="#FFFFFF", fondo="cajas", fondo_color="#000000", fondo_alpha=92, negrita=True, cursiva=False,
                 fuente="moderna", sombra=True, x=368, y=880)
# «Estilos rápidos»: solo cambian colores y fondo; tamaño, posición y letra se quedan como estén.
PRESETS_TEXTO = {
    "blanco": dict(color="#000000", fondo="cajas", fondo_color="#FFFFFF", fondo_alpha=100, sombra=False),
    "negro": dict(color="#FFFFFF", fondo="cajas", fondo_color="#000000", fondo_alpha=92, sombra=False),
    "verde": dict(color="#FFFFFF", fondo="cajas", fondo_color="#4ADE80", fondo_alpha=100, sombra=False),
    "vidrio": dict(color="#FFFFFF", fondo="cajas", fondo_color="#000000", fondo_alpha=47, sombra=False),
    "sin": dict(color="#FFFFFF", fondo="ninguno", sombra=True),
}
NOMBRES_PRESET = {"blanco": "⬜ Blanco", "negro": "⬛ Negro", "verde": "🟩 Verde", "vidrio": "🔲 Translúcido", "sin": "✨ Sin fondo"}
FONDOS_TEXTO = {"cajas": "Una cajita por línea", "bloque": "Un solo recuadro", "ninguno": "Sin fondo"}
FUENTES_TEXTO = {"moderna": "Moderna", "clasica": "Clásica (serif)", "impacto": "Impacto"}
POS_TEXTO = {"arriba": ("⬆ Arriba", 770), "centro": ("🎯 Centro", 880), "abajo": ("⬇ Abajo", 1160)}

# Archivos de letra por familia y estilo (negrita, cursiva). Se buscan en fuentes/, junto a este archivo y en el sistema.
# Si falta la variante pedida (p. ej. cursiva), se usa la normal y la cursiva/negrita se simula.
_TEXTO_FUENTES = {
    "moderna": {
        (False, False): ["Poppins-Medium.ttf", "Montserrat-Medium.ttf", "segoeui.ttf", "arial.ttf", "DejaVuSans.ttf",
                         "LiberationSans-Regular.ttf"],
        (True, False): ["Poppins-ExtraBold.ttf", "Poppins-Bold.ttf", "Montserrat-ExtraBold.ttf", "seguibl.ttf", "arialbd.ttf",
                        "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"],
        (False, True): ["Poppins-MediumItalic.ttf", "Montserrat-MediumItalic.ttf", "segoeuii.ttf", "ariali.ttf",
                        "DejaVuSans-Oblique.ttf", "LiberationSans-Italic.ttf"],
        (True, True): ["Poppins-ExtraBoldItalic.ttf", "Poppins-BoldItalic.ttf", "Montserrat-ExtraBoldItalic.ttf", "seguibli.ttf",
                       "arialbi.ttf", "DejaVuSans-BoldOblique.ttf", "LiberationSans-BoldItalic.ttf"],
    },
    "clasica": {
        (False, False): ["georgia.ttf", "times.ttf", "DejaVuSerif.ttf", "LiberationSerif-Regular.ttf"],
        (True, False): ["georgiab.ttf", "timesbd.ttf", "DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf"],
        (False, True): ["georgiai.ttf", "timesi.ttf", "DejaVuSerif-Italic.ttf", "LiberationSerif-Italic.ttf"],
        (True, True): ["georgiaz.ttf", "timesbi.ttf", "DejaVuSerif-BoldItalic.ttf", "LiberationSerif-BoldItalic.ttf"],
    },
}
_ANTON = ["Anton-Regular.ttf", "impact.ttf", "Impact.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
_TEXTO_FUENTES["impacto"] = {(b, i): _ANTON for b in (False, True) for i in (False, True)}


@lru_cache(maxsize=64)
def _fuente_texto(familia: str, negrita: bool, cursiva: bool, px: int):
    """(fuente, negrita_simulada, cursiva_simulada) para el estilo pedido."""
    tabla = _TEXTO_FUENTES.get(familia, _TEXTO_FUENTES["moderna"])

    def buscar(b, i):
        for n in tabla[(b, i)]:
            for base in (CARPETA / "fuentes", CARPETA):
                p = base / n
                if p.is_file():
                    return ImageFont.truetype(str(p), px)
            try:
                return ImageFont.truetype(n, px)
            except OSError:
                continue
        return None

    for b, i in ((negrita, cursiva), (negrita, False), (False, cursiva), (False, False)):
        f = buscar(b, i)
        if f is not None:
            # «Impacto» ya es muy gruesa: la negrita no se simula encima
            return f, bool(negrita and not b and familia != "impacto"), bool(cursiva and not i)
    return _fuente("fuerte", px), False, bool(cursiva)


def _pintar_linea(capa, cx, cy, ln, f, fill, neg_falsa, cur_falsa, px_s, sombra) -> None:
    """Una línea de texto centrada en (cx, cy) de `capa` (coordenadas ya a escala S), con negrita/cursiva simuladas si hace falta."""
    tw = ImageDraw.Draw(capa).textlength(ln, font=f)
    aw, ah = int(tw + px_s * 1.2), int(px_s * 1.8)
    tmp = Image.new("RGBA", (aw, ah), (0, 0, 0, 0))
    dt = ImageDraw.Draw(tmp)
    sw = max(1, int(px_s * 0.03)) if neg_falsa else 0
    mid = (aw / 2, ah / 2)
    if sombra:
        sc = (0, 0, 0, 150)
        dt.text((mid[0] + px_s * 0.06, mid[1] + px_s * 0.06), ln, font=f, fill=sc, anchor="mm", stroke_width=sw, stroke_fill=sc)
    dt.text(mid, ln, font=f, fill=fill, anchor="mm", stroke_width=sw, stroke_fill=fill)
    if cur_falsa:                                        # cursiva simulada: se inclina la línea hacia la derecha
        k = 0.2
        tmp = tmp.transform(tmp.size, Image.AFFINE, (1, k, -k * ah / 2, 0, 1, 0), resample=Image.BICUBIC)
    capa.alpha_composite(tmp, (int(cx - aw / 2), int(cy - ah / 2)))


def _texto_plantilla(fondo, texto, cfg=None) -> None:
    """Texto libre sobre la imagen. `cfg` (ver TEXTO_DEF): tam, color, fondo («cajas», «bloque», «ninguno»), fondo_color,
    fondo_alpha (0-100), negrita, cursiva, fuente, sombra, x e y (px; centro del texto sobre la imagen de 736 × 1298)."""
    texto = (texto or "").strip()
    if not texto:
        return
    c = dict(TEXTO_DEF)
    c.update(cfg or {})
    W, S = fondo.width, 3
    px = max(12, min(200, int(c["tam"])))
    familia, neg, cur = str(c["fuente"]), bool(c["negrita"]), bool(c["cursiva"])
    d0 = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    while True:                                          # si una palabra sola no cabe en el ancho, se achica
        padx = px * 0.44
        ancho_max = W - 40 - 2 * padx
        f, neg_f, cur_f = _fuente_texto(familia, neg, cur, int(round(px * S)))
        if px <= 12 or all(d0.textlength(p, font=f) <= ancho_max * S for p in texto.split()):
            break
        px -= 2
    pady = px * 0.18
    lineas = []
    for par in texto.split("\n"):
        actual = ""
        for p in par.split():
            prueba = f"{actual} {p}".strip()
            if actual and d0.textlength(prueba, font=f) > ancho_max * S:
                lineas.append(actual)
                actual = p
            else:
                actual = prueba
        if actual:
            lineas.append(actual)
    lineas = lineas[:10]
    if not lineas:
        return
    n, modo = len(lineas), c["fondo"]
    lh = px * 1.2
    bh, gap = lh + 2 * pady, 5
    tws = [d0.textlength(ln, font=f) / S for ln in lineas]
    total = {"cajas": n * bh + (n - 1) * gap, "bloque": n * lh + 2 * pady}.get(modo, n * lh)
    mx = px * 0.5 + 8                                    # margen para sombra, cursiva y bordes
    ancho_blq = max(tws) + 2 * padx
    capa = Image.new("RGBA", (int((ancho_blq + 2 * mx) * S), int((total + 2 * mx) * S)), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    cx = capa.width / 2
    bg = _hex(c["fondo_color"]) + (int(255 * max(0, min(100, c["fondo_alpha"])) / 100),)
    tx = _hex(c["color"]) + (255,)
    if modo == "bloque":
        d.rounded_rectangle([cx - ancho_blq * S / 2, mx * S, cx + ancho_blq * S / 2, (mx + total) * S],
                            radius=bh * 0.28 * S, fill=bg)
    for i, ln in enumerate(lineas):
        if modo == "cajas":
            y0 = mx + i * (bh + gap)
            ancho_b = tws[i] + 2 * padx
            d.rounded_rectangle([cx - ancho_b * S / 2, y0 * S, cx + ancho_b * S / 2, (y0 + bh) * S], radius=bh * 0.28 * S, fill=bg)
            cy = y0 + bh / 2
        elif modo == "bloque":
            cy = mx + pady + i * lh + lh / 2
        else:
            cy = mx + i * lh + lh / 2
        _pintar_linea(capa, cx, (cy + px * 0.03) * S, ln, f, tx, neg_f, cur_f, px * S, bool(c["sombra"]) and modo == "ninguno")
    # se reduce con alfa premultiplicada para que los bordes no queden con un halo oscuro
    capa = capa.convert("RGBa").resize((capa.width // S, capa.height // S), Image.LANCZOS).convert("RGBA")
    fondo.paste(capa, (int(c["x"] - capa.width / 2), int(c["y"] - capa.height / 2)), capa)


def plantilla_ok(deporte=None) -> bool:
    return _fondo_plantilla(deporte)[1]


def _componer_plantilla(a, b, etiqueta, subtitulo, escudo, deporte=None, texto="", texto_cfg=None) -> bytes:
    """Fondo de la plantilla + franja VS (la versión horizontal normal, 736 × 187) pegada en PLANTILLA_Y."""
    franja = Image.open(io.BytesIO(banner(a, b, etiqueta, subtitulo, formato="banner", hd=False, escudo=escudo,
                                          compacto=False))).convert("RGB")
    fondo, _ = _fondo_plantilla(deporte)
    _marca_plantilla(fondo)
    _texto_plantilla(fondo, texto, texto_cfg)
    fondo.paste(franja, (0, PLANTILLA_Y))
    buf = io.BytesIO()
    fondo.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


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
           compacto=False, ancho=None, deporte=None, texto="", texto_cfg=None) -> bytes:
    """PNG (bytes) del banner «A vs B». `deporte` ("nba", "futbol", "tenis") elige el fondo del formato «plantilla».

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
    if formato == "plantilla":
        clave = (_firma(ea), _firma(eb), etiqueta, subtitulo, formato, la is not None, lb is not None, deporte,
                 plantilla_ok(deporte), texto, tuple(sorted((texto_cfg or {}).items())))
        if clave not in _MEMO:
            if len(_MEMO) > 12:
                _MEMO.clear()
            _MEMO[clave] = _componer_plantilla(a, b, etiqueta, subtitulo, escudo, deporte, texto, texto_cfg)
        return _MEMO[clave]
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


def _lado_tenis(st, col, key, lado, titulo, tour_def, id_def):
    """Circuito + jugador de un lado del banner de tenis (o un nombre escrito a mano). Devuelve (jugador, tour, en_linea) o None."""
    ss = st.session_state
    kt, kj, kn, kp = f"{key}_t{lado}_tour", f"{key}_t{lado}_jug", f"{key}_t{lado}_nom", f"{key}_t{lado}_pais"
    ss.setdefault(kt, tour_def)
    tour = col.radio(f"Circuito ({titulo})", list(TOURS), format_func=TOURS.get, horizontal=True, key=kt)
    jugadores, en_linea = jugadores_tenis(tour)
    OTRO = "__otro__"
    opciones = list(jugadores) + [OTRO]
    if ss.get(kj) not in opciones:
        ss[kj] = id_def if id_def in jugadores else opciones[0]
    sel = col.selectbox(f"Jugador {titulo}", opciones, key=kj,
                        format_func=lambda i: "✍️ Escribir otro jugador…" if i == OTRO else jugadores[i]["nombre"])
    if sel != OTRO:
        return jugadores[sel], tour, en_linea
    n1, n2 = col.columns([3, 1])
    nombre = n1.text_input("Nombre del jugador", key=kn, max_chars=30, placeholder="Nombre Apellido")
    pais = n2.text_input("País", key=kp, max_chars=3, placeholder="CHI", help="Sigla de 3 letras: pone su bandera. Vacío = iniciales.")
    if not nombre.strip():
        return None
    return jugador_manual(nombre, pais), tour, en_linea


def pagina(escudo=None, key="bvs") -> None:
    """Página completa del generador: eliges deporte, equipos y formato, ves la vista previa y descargas el PNG listo para publicar."""
    import streamlit as st
    ss = st.session_state
    siglas = sorted(NBA, key=lambda s: NBA[s][0] + NBA[s][1])

    def etq(s):
        return f"{NBA[s][0]} {NBA[s][1]} ({s})"

    st.title("🎬 Generador de banners")
    st.caption("Elige el deporte, los dos equipos y el formato: se genera la imagen con los logos oficiales, lista para TikTok, Reels o Instagram.")
    deporte = st.radio("Deporte", ["🏀 NBA", "⚽ Fútbol", "🎾 Tenis"], horizontal=True, key=f"{key}_dep")
    tenis = deporte.endswith("Tenis")
    futbol = deporte.endswith("Fútbol") or tenis          # «futbol» = equipos externos (diccionarios); tenis los arma distinto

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
    elif tenis:
        def _intercambiar_t():
            for suf in ("tour", "jug", "nom", "pais"):
                ss[f"{key}_ta_{suf}"], ss[f"{key}_tb_{suf}"] = ss.get(f"{key}_tb_{suf}"), ss.get(f"{key}_ta_{suf}")

        with st.spinner("Cargando jugadores…"):
            ra = _lado_tenis(st, c1, key, "a", "A (arriba / izquierda)", "atp", "")
            rb = _lado_tenis(st, c2, key, "b", "B (abajo / derecha)", "atp", "")
        cx.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
        cx.button("⇄", on_click=_intercambiar_t, help="Intercambiar jugadores", key=f"{key}_sw_t", use_container_width=True)
        if ra is None or rb is None:
            st.info("Escribe el nombre del jugador para generar el banner.")
            return
        (a, tour_a, on_a), (b, tour_b, on_b) = ra, rb
        en_linea = on_a and on_b
        if not en_linea:
            st.caption("⚠️ No se pudo leer el ranking de ESPN (sin conexión): se muestran algunos jugadores destacados, sin foto. "
                       "Con «Escribir otro jugador…» puedes poner a cualquiera.")
        if st.button("🔄 Actualizar jugadores", key=f"{key}_upd_t", help="Vuelve a pedir a ESPN el ranking."):
            _MEMO_TENIS.clear()
            try:
                for f in CACHE_LOGOS.glob("tenis_*.json"):
                    f.unlink()
            except OSError:
                pass
            st.rerun()
        a_id, b_id = a["id"], b["id"]
        sub_def = TOURS[tour_a].split()[0] if tour_a == tour_b else ""
        sub_key = f"{key}_sub_t_{tour_a}_{tour_b}"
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
                              help="Por ejemplo: NBA · 9:30 PM, LALIGA, ATP · ROLAND GARROS.")
    texto, cfg_t = "", None
    if formato == "plantilla":
        kt = lambda n: f"{key}_tx_{n}"                       # noqa: E731  (claves de los controles del texto)
        for n, v in (("tam", TEXTO_DEF["tam"]), ("color", TEXTO_DEF["color"]), ("fuente", TEXTO_DEF["fuente"]),
                     ("neg", TEXTO_DEF["negrita"]), ("cur", TEXTO_DEF["cursiva"]), ("som", TEXTO_DEF["sombra"]),
                     ("fondo", TEXTO_DEF["fondo"]), ("fcolor", TEXTO_DEF["fondo_color"]), ("falpha", TEXTO_DEF["fondo_alpha"]),
                     ("x", TEXTO_DEF["x"]), ("y", TEXTO_DEF["y"])):
            ss.setdefault(kt(n), v)
        PW, PH = TAMANOS["plantilla"]

        def _preset(nombre):
            m = {"color": "color", "fondo": "fondo", "fondo_color": "fcolor", "fondo_alpha": "falpha", "sombra": "som"}
            for k, v in PRESETS_TEXTO[nombre].items():
                ss[kt(m[k])] = v

        def _mover(dx, dy):
            ss[kt("x")] = max(0, min(PW, ss[kt("x")] + dx))
            ss[kt("y")] = max(0, min(PH, ss[kt("y")] + dy))

        def _ir(x=None, y=None):
            if x is not None:
                ss[kt("x")] = x
            if y is not None:
                ss[kt("y")] = y

        texto = st.text_area("Texto sobre la imagen (vacío = sin texto)", "", max_chars=200, height=90, key=f"{key}_txt",
                             placeholder="Por ejemplo: Hoy se juega el clásico 🔥\nEscribe en varias líneas si quieres.",
                             help="Aparece sobre la imagen. Abajo puedes cambiar su tamaño, letras, fondo y posición.")
        if texto.strip():
            st.caption("Estilos rápidos")
            for col, nombre in zip(st.columns(len(PRESETS_TEXTO)), PRESETS_TEXTO):
                col.button(NOMBRES_PRESET[nombre], on_click=_preset, args=(nombre,), key=f"{key}_pre_{nombre}",
                           use_container_width=True)
            with st.expander("🎨 Personalizar el texto", expanded=True):
                e1, e2, e3 = st.columns(3)
                e1.slider("Tamaño", 16, 140, key=kt("tam"))
                e2.selectbox("Tipo de letra", list(FUENTES_TEXTO), format_func=FUENTES_TEXTO.get, key=kt("fuente"))
                e3.color_picker("Color de las letras", key=kt("color"))
                s1, s2, s3 = st.columns(3)
                s1.toggle("**Negrita**", key=kt("neg"))
                s2.toggle("*Cursiva*", key=kt("cur"))
                if ss[kt("fondo")] == "ninguno":
                    s3.toggle("Sombra", key=kt("som"))
                st.radio("Fondo del texto", list(FONDOS_TEXTO), format_func=FONDOS_TEXTO.get, horizontal=True, key=kt("fondo"))
                if ss[kt("fondo")] != "ninguno":
                    f1, f2 = st.columns([1, 2])
                    f1.color_picker("Color del fondo", key=kt("fcolor"))
                    f2.slider("Opacidad del fondo (%)", 0, 100, key=kt("falpha"))
                st.markdown("**Posición** (centro del texto sobre la imagen)")
                p1, p2 = st.columns(2)
                p1.slider("Horizontal (← →)", 0, PW, step=2, key=kt("x"))
                p2.slider("Vertical (↑ ↓)", 0, PH, step=2, key=kt("y"))
                for col, (lbl, dx, dy) in zip(st.columns(4), (("◀ 10 px", -10, 0), ("▶ 10 px", 10, 0), ("▲ 10 px", 0, -10), ("▼ 10 px", 0, 10))):
                    col.button(lbl, on_click=_mover, args=(dx, dy), key=f"{key}_mv_{lbl}", use_container_width=True)
                q = st.columns(4)
                q[0].button("↔ Centrar", on_click=_ir, kwargs=dict(x=PW // 2), key=f"{key}_ctr_x", use_container_width=True,
                            help="Centra el texto de lado a lado.")
                for col, (k, (lbl, yy)) in zip(q[1:], POS_TEXTO.items()):
                    col.button(lbl, on_click=_ir, kwargs=dict(y=yy), key=f"{key}_pos_{k}", use_container_width=True)
            cfg_t = dict(tam=ss[kt("tam")], color=ss[kt("color")], fuente=ss[kt("fuente")], negrita=ss[kt("neg")],
                         cursiva=ss[kt("cur")], sombra=ss[kt("som")], fondo=ss[kt("fondo")], fondo_color=ss[kt("fcolor")],
                         fondo_alpha=ss[kt("falpha")], x=ss[kt("x")], y=ss[kt("y")])
    if a_id == b_id:
        st.warning("Elige dos equipos distintos.")
        return

    with st.spinner("Generando la imagen…"):
        dep = "tenis" if tenis else ("futbol" if futbol else "nba")
        png = banner(a, b, etiqueta, subtitulo, formato=formato, escudo=None if futbol else escudo, deporte=dep,
                     texto=texto, texto_cfg=cfg_t)
        oka, okb = logos_ok(a, b, None if futbol else escudo)
    if not (oka and okb):
        nom = (lambda e: e["nombre"]) if futbol else (lambda e: e["sigla"])
        faltan = " y ".join(nom(equipo(x)) for x, ok in ((a, oka), (b, okb)) if not ok)
        st.caption(f"⚠️ No se pudo descargar el logo de {faltan}: se dibujó una insignia con sus iniciales. "
                   "Revisa la conexión y vuelve a elegir el equipo.")
    w, h = TAMANOS[formato]
    if formato == "plantilla" and not plantilla_ok(dep):
        st.warning(f"Falta la imagen de fondo de este deporte: guárdala como **plantillas/fondo_{dep}.png** "
                   "(o una general como plantillas/fondo.png). Mientras tanto se usa un fondo oscuro.")
    vertical = formato in ("tiktok", "plantilla")
    izq, der, _ = st.columns([2, 3, 2]) if vertical else (None, st.container(), None)
    (der if vertical else st).image(png, use_container_width=not vertical)
    suf = f"{w * 2}x{h * 2}" if formato == "banner" else f"{w}x{h}"
    ida = a.get("slug") or a["sigla"] if futbol else a
    idb = b.get("slug") or b["sigla"] if futbol else b
    st.download_button(f"⬇️ Descargar PNG ({suf})", png, file_name=f"{ida}_vs_{idb}_{formato}.png", mime="image/png",
                       type="primary", key=f"{key}_dl")


if __name__ == "__main__":
    ea, eb = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else ("CHA", "CHI")
    fm = sys.argv[3] if len(sys.argv) >= 4 else "tiktok"
    nombre = f"{ea}_vs_{eb}_{fm}.png"
    Path(nombre).write_bytes(banner(ea, eb, formato=fm))
    print("guardado", nombre)
