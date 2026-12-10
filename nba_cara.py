"""Cara a cara de jugadores de la NBA: duelo entre 2 a 4 jugadores y lista de partidos de cada uno.

Todo el diseño de la pestaña «Cara a cara y partidos» de nba_jugadores vive aquí (los estilos, en nba_cara.css); los datos
(historiales, promedios, filtros) siguen saliendo de nba_jugadores.
"""
from __future__ import annotations

from html import escape as _e
from pathlib import Path

import streamlit as st

import nba_h2h_jugadores as h
import nba_jugadores as jg

# Un bloque por tema: (título, [(estadística, nombre, ¿más es mejor?)])
GRUPOS = [
    ("Ataque", [("PTS", "Puntos", True), ("AST", "Asistencias", True), ("3PM", "Triples", True), ("MIN", "Minutos", True)]),
    ("Rebote y defensa", [("REB", "Rebotes", True), ("STL", "Robos", True), ("BLK", "Tapones", True), ("TO", "Pérdidas", False)]),
    ("Puntería", [("FG%", "Tiros de campo", True), ("3P%", "Triples", True), ("FT%", "Tiros libres", True)]),
    ("Combinadas", [("P+R+A", "Pts + reb + ast", True), ("PTS+REB", "Pts + reb", True), ("PTS+AST", "Pts + ast", True),
                    ("REB+AST", "Reb + ast", True)]),
]
# Las que cuentan para el marcador del duelo: sin combinadas (repiten) ni minutos (no es rendimiento)
_MARCADOR = [("PTS", True), ("REB", True), ("AST", True), ("3PM", True), ("STL", True), ("BLK", True), ("TO", False),
             ("FG%", True), ("3P%", True), ("FT%", True)]
_TIROS = {"FG%": "FG", "3P%": "3PT", "FT%": "FT"}
TODOS, RIVALES, JUNTOS, MISMO = "Todos sus partidos", "Cuando se enfrentaron", "Jugando juntos", "En el mismo partido"
_MAX_COLUMNAS = 30      # partidos que dibuja el gráfico
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def css():
    """Los estilos van en su propio bloque: la app oculta los bloques que traen <style>."""
    st.markdown(f"<style>{Path(__file__).with_name('nba_cara.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Piezas
# ---------------------------------------------------------------------------
def _plural(n, uno, varios=None):
    return f"{n} {uno if n == 1 else varios or uno + 's'}"


def _corto(nombre):
    """Apellido (con su Jr./II si lo lleva) para los espacios chicos."""
    p = str(nombre).split()
    if len(p) > 2 and p[-1].rstrip(".").lower() in ("jr", "sr", "ii", "iii", "iv"):
        return " ".join(p[-2:])
    return p[-1] if p else "?"


def _avatar(j):
    ini = "".join(x[0] for x in str(j["nombre"]).split()[:2])
    return f'<span class="cc-av" style="--c:{j["color"]}">{_e(ini)}<img src="{jg._foto(j["id"])}" alt=""></span>'


def _escudo(abbr, clase=""):
    url = jg._url_escudo_nba(abbr)
    return f'<img class="{clase}" src="{url}" alt="">' if url else ""


def _fecha(texto):
    """('6', 'dic', '26') de '2026-12-06'."""
    try:
        a, m, d = str(texto).split("-")
        return str(int(d)), _MESES[int(m) - 1], a[2:]
    except (ValueError, IndexError):
        return "–", "", ""


def _media(juegos, clave):
    if clave in _TIROS:
        return jg._porcentaje(juegos, _TIROS[clave])
    vals = [g[clave] for g in juegos if g and g.get(clave) is not None]
    return h._promedio(vals) if vals else None


def _txt(v, clave=""):
    return "–" if v is None else h._fmt(v) + ("%" if clave in _TIROS else "")


def _mejor(valores, mas=True):
    """Índice del que gana (comparando lo que se ve, con un decimal); None si empatan o falta con quién comparar."""
    vs = [None if v is None else round(v, 1) for v in valores]
    hay = [v for v in vs if v is not None]
    if len(hay) < 2:
        return None
    top = max(hay) if mas else min(hay)
    return vs.index(top) if hay.count(top) == 1 else None


def _ficha(j):
    return _e(" · ".join(x for x in (jg.EQUIPOS_NBA.get(j["equipo"], j["equipo"]), jg._bio_texto(j["id"])) if x))


def _pintar(html):
    st.markdown(f'<div class="cc">{html}</div>', unsafe_allow_html=True)


def _vacio(titulo, texto):
    _pintar(f'<div class="cc-vacio"><b>{_e(titulo)}</b>{_e(texto)}</div>')


# ---------------------------------------------------------------------------
# El duelo
# ---------------------------------------------------------------------------
def _portada(js, series):
    gana = [0] * len(js)
    for clave, mas in _MARCADOR:
        i = _mejor([_media(s, clave) for s in series], mas)
        if i is not None:
            gana[i] += 1
    bloques = []
    for j, s, g in zip(js, series, gana):
        tri = "".join(f"<div><b>{_txt(_media(s, c))}</b><small>{n}</small></div>" for c, n in (("PTS", "puntos"), ("REB", "rebotes"), ("AST", "asist.")))
        extra = f'<div class="cc-gan">Lidera <b>{_plural(g, "estadística")}</b></div>' if len(js) > 2 else ""
        bloques.append(f'<div class="cc-j" style="--c:{j["color"]}"><div class="cc-f">{_escudo(j["equipo"], "lg")}<img class="ft" src="{jg._foto(j["id"])}" alt=""></div>'
                       f'<div class="cc-n">{_e(j["nombre"])}</div><div class="cc-m">{_ficha(j)}</div><div class="cc-tri">{tri}</div>{extra}</div>')
    if len(js) == 2:
        i, emp = _mejor(gana), len(_MARCADOR) - sum(gana)
        quien = "Duelo igualado" if i is None else f"Ventaja para {_corto(js[i]['nombre'])}"
        nota = f"estadísticas ganadas de {len(_MARCADOR)}" + (f" ({_plural(emp, 'empate')})" if emp else "")
        bloques.insert(1, f'<div class="cc-vs"><div class="p"><span class="{"d" if i == 1 else ""}">{gana[0]}</span><i></i>'
                          f'<span class="{"d" if i == 0 else ""}">{gana[1]}</span></div><strong>{_e(quien)}</strong><small>{nota}</small></div>')
    return f'<div class="cc-hero n{len(js)}" style="--c1:{js[0]["color"]};--c2:{js[-1]["color"]}">{"".join(bloques)}</div>'


def _fila_duelo(js, vals, clave, nombre, mas):
    w, tope = _mejor(vals, mas), max([v for v in vals if v is not None] + [.1])
    ancho = [0 if v is None else round(100 * v / tope) for v in vals]
    cls = ["w" if w == i else "" for i in range(len(js))]
    nota = "" if mas else "<small>menos es mejor</small>"
    if len(js) == 2:
        barra = [f'<div class="cc-b {"i" if i == 0 else ""} {cls[i]}" style="--c:{js[i]["color"]}"><i style="width:{ancho[i]}%"></i></div>' for i in (0, 1)]
        return (f'<div class="cc-d"><b class="{cls[0]}">{_txt(vals[0], clave)}</b>{barra[0]}<span>{_e(nombre)}{nota}</span>'
                f'{barra[1]}<b class="{cls[1]}">{_txt(vals[1], clave)}</b></div>')
    lineas = "".join(f'<div class="{cls[i]}"><em>{_e(_corto(j["nombre"]))}</em><div class="cc-b {cls[i]}" style="--c:{j["color"]}"><i style="width:{ancho[i]}%"></i></div>'
                     f'<b>{_txt(vals[i], clave)}</b></div>' for i, j in enumerate(js))
    return f'<div class="cc-x"><span>{_e(nombre)} {nota}</span>{lineas}</div>'


def _comparacion(js, series):
    tarjetas = ""
    for titulo, filas in GRUPOS:
        html = ""
        for clave, nombre, mas in filas:
            vals = [_media(s, clave) for s in series]
            if any(v is not None for v in vals):
                html += _fila_duelo(js, vals, clave, nombre, mas)
        if html:
            tarjetas += f'<div class="cc-k"><div class="cc-h"><b>{titulo}</b></div>{html}</div>'
    return f'<div class="cc-g">{tarjetas}</div>'


def _partido_a_partido(js, series, clave, mas, mismo):
    """Gráfico de la estadística elegida, del partido más antiguo (izquierda) al último (derecha)."""
    ganadas, hay = jg._victorias(series, clave, mas), max(len(s) for s in series)
    comparables = sum(1 for k in range(hay) if sum(1 for s in series if k < len(s) and s[k].get(clave) is not None) > 1)
    kpis = ""
    for j, s, g in zip(js, series, ganadas):
        vals = [x[clave] for x in s if x.get(clave) is not None]
        rango = f"Entre {min(vals):g} y {max(vals):g}" if vals else "Sin partidos"
        if comparables:
            rango += f" · gana {g} de {comparables}"
        kpis += (f'<div style="--c:{j["color"]}">{_avatar(j)}<div class="n"><b>{_e(j["nombre"])}</b><small>{rango}</small></div>'
                 f'<div class="v"><b>{_txt(_media(s, clave))}</b><small>promedio</small></div></div>')
    n = min(hay, _MAX_COLUMNAS)
    tope = max([x[clave] for s in series for x in s[:n] if x.get(clave) is not None] + [1])
    cols = ""
    for k in reversed(range(n)):
        juegos = [s[k] if k < len(s) else None for s in series]
        vals = [x.get(clave) if x else None for x in juegos]
        w, barras = _mejor(vals, mas), ""
        for i, (j, x, v) in enumerate(zip(js, juegos, vals)):
            if v is None:
                barras += "<span></span>"
                continue
            d, m, _ = _fecha(x["fecha"])
            tip = f'{j["nombre"]}: {v:g} · {d} {m} · {"en casa contra" if x.get("sede") == "Local" else "de visita a"} {x.get("rival_nombre") or x.get("rival")}'
            barras += f'<span class="{"w" if w == i else ""}" style="--c:{j["color"]}" title="{_e(tip)}">{v:g}<i style="height:{round(80 * v / tope)}%"></i></span>'
        if mismo:
            d, m, _ = _fecha(next(x["fecha"] for x in juegos if x))
            pie = f"{d} {m}"
        else:
            pie = "Último" if k == 0 else f"−{k}"
        cols += f'<div class="cc-c"><div>{barras}</div><small>{pie}</small></div>'
    nota = ("Cada grupo es el mismo partido." if mismo else
            "Cada grupo compara sus partidos en orden, con el último de cada uno a la derecha (−1 es el anterior), aunque sean de fechas distintas.")
    if hay > n:
        nota += f" El gráfico muestra los {n} más recientes; los promedios cuentan todos."
    return (f'<div class="cc-k"><div class="cc-kp">{kpis}</div><div class="cc-gr"><div class="cc-cs" style="--b:{26 if len(js) < 3 else 18}px;--w:{30 * len(js) + 10 if len(js) < 3 else 22 * len(js) + 4}px">{cols}</div></div>'
            f'<div class="cc-pie">El color intenso marca quién gana cada partido. {nota}</div></div>')


def _coincidieron(js, historiales):
    """Partidos oficiales en los que estuvieron todos, con lo que hizo cada uno (los 6 más recientes)."""
    comunes = jg._solo_mismo_partido(historiales)
    if not comunes[0]:
        return ('<div class="cc-k"><div class="cc-h"><b>Cuando coincidieron</b></div><div class="cc-pie" style="margin:0">No han jugado el mismo partido '
                'en las temporadas elegidas. Agrega más temporadas arriba para buscar más atrás.</div></div>')
    por_evento = [{g["event"]: g for g in s} for s in comunes]
    tarjetas = ""
    for g0 in comunes[0][:6]:
        juegos = [d[g0["event"]] for d in por_evento]
        d, m, a = _fecha(g0["fecha"])
        juntos = len({x.get("rival_id") for x in juegos}) == 1
        mios, suyos = jg._marcador(g0)
        marcador = "" if mios is None else f'{"Ganaron" if juntos else _corto(js[0]["nombre"]) + " ganó"} {mios}–{suyos}'
        if marcador and not g0.get("gano_equipo"):
            marcador = marcador.replace("Ganaron", "Perdieron").replace(" ganó", " perdió")
        filas = "".join(
            f'<div class="f">{_avatar(j)}<span>{_e(_corto(j["nombre"]))}</span><em><b>{_txt(x.get("PTS"))}</b> pts · <b>{_txt(x.get("REB"))}</b> reb · '
            f'<b>{_txt(x.get("AST"))}</b> ast</em></div>' for j, x in zip(js, juegos))
        tarjetas += f'<div><div class="t"><span>{d} {m} 20{a} · {"compañeros" if juntos else "rivales"}</span><b>{_e(marcador)}</b></div>{filas}</div>'
    n = len(comunes[0])
    return (f'<div class="cc-k"><div class="cc-h"><b>Cuando coincidieron</b><span>{_plural(n, "partido")} en las temporadas elegidas{" · los 6 últimos" if n > 6 else ""}</span></div>'
            f'<div class="cc-en">{tarjetas}</div></div>')


def _botonera(etiqueta, opciones, key, formato, inicial, segmentado=False):
    """Grupo de botones de una sola opción; siempre hay una elegida (tocar la activa no la quita)."""
    if st.session_state.get(key) not in opciones:
        st.session_state[key] = inicial
    f = getattr(st, "segmented_control" if segmentado else "pills", None)
    if not f:       # Streamlit antiguo
        return st.radio(etiqueta, opciones, key=key, format_func=formato, horizontal=True)
    sel = f(etiqueta, opciones, key=key, format_func=formato)
    return inicial if sel is None else sel      # 0 («Todos») es una elección válida


@st.fragment
def duelo(js, historiales):
    """Pestaña «Cara a cara». js = [{id, nombre, equipo, color}]. Es un fragmento: cambiar un filtro no recarga la página."""
    siglas = set(jg.EQUIPOS_NBA) | {str(g["rival"]).upper() for s in historiales for g in s if g.get("rival")}
    equipos = [""] + sorted(siglas, key=lambda a: jg.EQUIPOS_NBA.get(a, a))
    if st.session_state.get("cc_rival") not in equipos:
        st.session_state["cc_rival"] = ""
    with st.container(key="cc_controles"):
        c1, c2, c3, c4 = st.columns([2.4, 1.4, 1.3, 1], vertical_alignment="bottom")
        with c1:
            ventana = _botonera("Últimos partidos", jg.VENTANAS, "cc_ventana", lambda v: "Todos" if v == 0 else str(v), jg.VENTANA_PRINCIPAL, True)
        cuales = c2.selectbox("Qué partidos", [TODOS, RIVALES, JUNTOS, MISMO], key="cc_cuales")
        rival = c3.selectbox("Contra el equipo", equipos, key="cc_rival", format_func=lambda a: jg.EQUIPOS_NBA.get(a, a) if a else "Cualquiera")
    filtrados = jg._solo_contra(historiales, rival)
    if cuales == MISMO:
        filtrados = jg._solo_mismo_partido(filtrados)
    series = jg._filtrar_historiales(filtrados, ventana, cuales == JUNTOS, cuales == RIVALES)
    if not any(series):
        _vacio("No hay partidos con esos filtros", "Prueba con «Todos sus partidos», quita el equipo rival o agrega más temporadas arriba.")
        return
    _pintar(_portada(js, series) + _comparacion(js, series))
    _pintar('<div class="cc-h" style="margin:10px 0 0"><b style="font-size:1.25rem">Partido a partido</b></div>')
    clave = _botonera("Estadística", jg._claves(), "cc_stat", lambda c: jg.NOMBRES[c], "PTS")
    mas = clave != "TO"
    _pintar(_partido_a_partido(js, series, clave, mas, cuales != TODOS) + _coincidieron(js, historiales))
    filtro = " · ".join(t for t in (f"vs {rival}" if rival else "", "" if cuales == TODOS else cuales) if t)
    with c4:        # al final: la imagen lleva la estadística elegida más abajo
        jg._boton_historia_comparacion("jug_cmp", [j["nombre"] for j in js], series, clave, [j["id"] for j in js], [j["equipo"] for j in js], mas, ventana, filtro)


# ---------------------------------------------------------------------------
# Partidos de un jugador
# ---------------------------------------------------------------------------
_NUMEROS = [("REB", "reb", "x"), ("AST", "ast", "x"), ("STL", "rob", ""), ("BLK", "tap", ""), ("TO", "pérd", ""), ("PF", "faltas", ""), ("MIN", "min", "")]
_DE_TIRO = [("FG", "tiros"), ("3PT", "triples"), ("FT", "libres")]


def _fila_partido(g):
    d, m, a = _fecha(g.get("fecha"))
    gano, (mios, suyos) = bool(g.get("gano_equipo")), jg._marcador(g)
    res = ("Ganó" if gano else "Perdió") + ("" if mios is None else f" {mios}–{suyos}")
    play = ' <span class="cc-tag">Playoffs</span>' if g.get("fase") == "Playoffs" else ""
    celdas = "".join(f'<div class="{cl}{"" if g[c] else " o"}"><b>{h._fmt(g[c])}</b><small>{n}</small></div>' for c, n, cl in _NUMEROS if g.get(c) is not None)
    celdas += "".join(f'<div><b>{_e(str(g[c]).replace("-", "/"))}</b><small>{n}</small></div>' for c, n in _DE_TIRO if g.get(c))
    return (f'<div class="cc-p" style="--r:{"#15803d" if gano else "#dc2626"}"><div class="fe"><b>{d}</b><small>{m} {a}</small></div>'
            f'<div class="ri">{_escudo(g.get("rival"))}<div><b>{_e(g.get("rival_nombre") or jg.EQUIPOS_NBA.get(g.get("rival"), "Rival"))}</b>'
            f'<small><strong>{res}</strong> · {"casa" if g.get("sede") == "Local" else "fuera"}{play}</small></div></div>'
            f'<div class="pt"><b>{_txt(g.get("PTS"))}</b><small>puntos</small></div><div class="es">{celdas}</div></div>')


def partidos(j, hist):
    """Pestaña de un jugador: su ficha con el promedio reciente y una tarjeta por partido."""
    if not hist:
        _vacio("Sin partidos", f"{j['nombre']} no jugó en las temporadas elegidas.")
        return
    n = min(jg.VENTANA_PRINCIPAL, len(hist))
    rec, mas = hist[:n], hist[n:n + 20]
    ganados = sum(1 for g in rec if g.get("gano_equipo"))
    tri = "".join(f"<div><b>{_txt(_media(rec, c), c)}</b><small>{t}</small><small>{_txt(_media(hist, c), c)} en total</small></div>"
                  for c, t in (("PTS", "puntos"), ("REB", "rebotes"), ("AST", "asistencias"), ("FG%", "tiro"), ("MIN", "minutos")) if _media(rec, c) is not None)
    cab = (f'<div class="cc-pj" style="--c:{j["color"]}"><img class="ft" src="{jg._foto(j["id"])}" alt=""><div class="tx"><div class="cc-n">{_e(j["nombre"])}</div>'
           f'<div class="cc-m">{_ficha(j)}</div><div class="cc-m">Promedio de {"su último partido" if n == 1 else f"sus últimos {n} partidos"} · '
           f'su equipo ganó {ganados} y perdió {n - ganados}</div></div><div class="tri">{tri}</div></div>')
    lista = f'<div class="cc-ps">{"".join(map(_fila_partido, rec))}</div>'
    if mas:
        lista += f'<details><summary>Ver {_plural(len(mas), "partido")} más</summary><div class="cc-ps">{"".join(map(_fila_partido, mas))}</div></details>'
    _pintar(cab + lista)


def pestanas(js, historiales):
    """Zona completa: el cara a cara (si hay dos o más) y los partidos de cada jugador."""
    with st.container(key="cc_zona"):
        if len(js) == 1:
            partidos(js[0], historiales[0])
            return
        primera, *resto = st.tabs(["⚔️ Cara a cara"] + [j["nombre"] for j in js])
        with primera:
            duelo(js, historiales)
        for t, j, s in zip(resto, js, historiales):
            with t:
                partidos(j, s)
