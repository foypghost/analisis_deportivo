"""Fútbol · botón «📸 Historia» de la tarjeta de un equipo.

Genera la misma imagen vertical (1080 × 1920) que Jugadores y que la NBA, con los números de la tarjeta de pantalla.
El dibujo vive en historia_ig.py; aquí solo se convierten los datos de football_lineas (serie de partidos, mercado, línea,
sede, próximo partido) en una `historia_ig.Historia`.

Uso (football_lineas.render, justo encima de cada tarjeta):

    football_historia.boton(f"ff_{eq['id']}_{i}", eq, serie, m, umbral, lado, mercado, sede, hand=ln, h2h=h2h,
                            proximo=proximos.get(eq["id"]), catalogo=todos)
"""
import re
from statistics import mean, median

import ficha_equipos as fe
import historia_ig
from common import normalizar

_DESCANSO_POCO = 3        # igual que football_tarjeta._POCO_DESCANSO
URL_ESCUDO = "https://a.espncdn.com/i/teamlogos/soccer/500/{id}.png"
_EMOJIS = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200d]")   # la fuente de la imagen no dibuja emojis


def _limpio(t):
    return re.sub(r"\s+", " ", _EMOJIS.sub("", str(t or ""))).strip()


def _https(url):
    url = str(url or "")
    return url if url.lower().startswith("https://") else ""


def _buscador_escudos(catalogo):
    """Devuelve f(nombre, abbr) -> URL https del escudo del rival ('' si no se encuentra). Primero por nombre, luego por siglas."""
    por_nombre, por_abbr = {}, {}
    for e in catalogo or []:
        logo = _https(e.get("logo"))
        if not logo:
            continue
        por_nombre.setdefault(normalizar(e.get("nombre", "")), logo)
        if e.get("abbr"):
            por_abbr.setdefault(str(e["abbr"]).upper(), logo)

    def buscar(nombre, abbr):
        return por_nombre.get(normalizar(nombre or "")) or por_abbr.get(str(abbr or "").upper(), "")
    return buscar


def historia(eq, serie, m, umbral, lado, mercado, sede=None, hand=None, h2h=False, proximo=None, catalogo=None):
    """Historia (imagen) con los mismos números que la tarjeta. None si el equipo no tiene datos de este mercado."""
    campo = getattr(m, "campo", None) or getattr(m, "clave", "")
    tipo = getattr(m, "tipo", "over") or "over"
    datos = [g for g in serie if g.get(campo) is not None]
    if not datos:
        return None
    vals = [float(g[campo]) for g in datos]
    sn = tipo == "ganador" and all(abs(abs(v) - 1) < 1e-9 for v in vals)          # mercado sí/no: +1 se cumplió, −1 no
    est = fe._estadisticas(vals, umbral, lado, tipo)
    n, k = est.n, est.k
    buscar = _buscador_escudos(catalogo)
    pesos = [0.9 ** (n - 1 - i) for i in range(n)]
    pond = round(100 * sum(p for p, c in zip(pesos, est.cumple) if c) / sum(pesos))
    por_sede = fe._por_sede(datos, vals, est.cumple)
    extra = {}
    if tipo == "ganador":
        extra = dict(tag=str(getattr(m, "tag", None) or "SE CUMPLE"), linea_txt=str(getattr(m, "grande", None) or "Sí"),
                     veredicto=f"{getattr(m, 'verbo', None) or 'Se cumplió en'} {k} de {n}" + ("" if getattr(m, "verbo", None) else " partidos"))
    elif tipo == "handicap":
        h = hand if hand is not None else -umbral
        extra = dict(tag="HÁNDICAP", linea_txt=f"{h:+g}", veredicto=f"Cubrió el hándicap en {k} de {n}")
    nombre_m = re.sub(r"\s*\((más|mas)/menos\)", "", _limpio(mercado))
    sede_txt = {"Local": " · de local", "Visita": " · de visita"}.get(sede, "")
    prox = ""
    prox_logo = ""
    if proximo and proximo.get("rival"):
        prox = f"{'vs' if proximo.get('sede') == 'home' else '@'} {proximo['rival']}"
        prox_logo = URL_ESCUDO.format(id=proximo["rival_id"]) if proximo.get("rival_id") else ""
    return historia_ig.Historia(
        nombre=eq["nombre"], stat=nombre_m, stat_txt=nombre_m, lado=lado, linea=umbral, valores=vals,
        estados=["ok" if c else "no" for c in est.cumple], pct=est.pct, k=k, n_validos=n,
        rivales=[g.get("etq", "") for g in datos],
        escudos=[_https(g.get("rival_logo")) or buscar(g.get("rival"), g.get("rival_abbr")) for g in datos],
        descansos=[g.get("desc") for g in datos], sede_l=[{"home": "vs", "away": "@"}.get(g.get("sede")) for g in datos],
        logo_url=_https(eq.get("logo")), sigla=eq.get("abbr", ""), equipo=True,
        proximo=prox, proximo_logo_url=prox_logo,
        resumen=None if sn else (mean(vals), median(vals), min(vals), max(vals), est.sd),
        etiqueta=(f"{n} enfrentamientos directos" if h2h else f"últimos {n} partidos") + sede_txt,
        pond=pond, rango=fe._wilson(k, n), piso=-1.3 if sn else est.lo, techo=1.3 if sn else est.hi,
        signo=tipo != "over" and not sn, si_no=sn,
        sedes=(por_sede.get("home"), por_sede.get("away")), sedes_txt=fe._frase_sedes(por_sede),
        btb_max=_DESCANSO_POCO, btb_txt="DESC", btb_ley=f"Poco descanso (≤{_DESCANSO_POCO} días)", **extra)


def boton(key, eq, serie, m, umbral, lado, mercado, sede=None, hand=None, h2h=False, proximo=None, catalogo=None):
    """Botón «📸 Historia» de una tarjeta de equipo de fútbol. Si algo falla al preparar la imagen, no se muestra y la página sigue."""
    try:
        h = historia(eq, serie, m, umbral, lado, mercado, sede, hand, h2h, proximo, catalogo)
    except Exception:  # noqa: BLE001
        h = None
    if h is not None:
        historia_ig.boton(key, h, etiqueta=":material/photo_camera: Historia")
