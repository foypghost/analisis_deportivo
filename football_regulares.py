"""Fútbol · el registro por equipos de «Mejores líneas» (19 dic 2026, a pedido del usuario: «si un equipo es regular en remates totales o goles,
quiero que el sistema lo tenga registrado por equipos y no en general»).

De cada equipo se llevan sus últimos partidos, uno por uno: goles, remates, remates a puerta, córners y tarjetas, suyos y del rival. Salen de
dos sitios, que aquí se juntan:
  · las temporadas de su liga, las mismas con las que trabaja el análisis (no se descarga nada distinto);
  · los partidos que guarda la app (historial_futbol/lineas): al terminar, cada uno se suma al registro de sus dos equipos. Trae las copas,
    los días que la liga aún no publica y los remates, córners y tarjetas de las ligas que no los dan.

En qué es regular un equipo. De cada dato se busca la línea que cumplió en al menos 3 de cada 4 partidos y que más se sale de lo normal en su
liga, con un mínimo de 6 puntos: «más de 0.5 goles» lo cumplen casi todos y no dice nada de nadie.

Lo que se espera no es lo que salió. Medido con dos temporadas de 34 ligas (19 dic 2026): una línea que salió 18 de 20 se cumplió en el partido
siguiente cerca del 80 % de las veces, no el 90 %. Por eso se mezcla con lo normal de la liga (`peso`: cuántos partidos «vale» la liga en cada
dato; los remates de un equipo se repiten mucho, las tarjetas y los goles poco). Con esa cuenta, las líneas que pasan esta regla se cumplieron en el
partido siguiente el 78 % de las veces; se esperaba el 78 % y lo normal en sus ligas era el 69 %.

Uso desde football_mejores.py:  football_regulares.vista(hoy)
"""
import logging
import math
import re
import time
from datetime import datetime, timezone
from functools import partial
from html import escape as _e
from typing import NamedTuple

import numpy as np
import pandas as pd
import streamlit as st

import football_analisis as fa
import football_espn
import football_lineas as fl
import football_proximos as fp
import football_recientes as fr
import football_registro as freg

log = logging.getLogger(__name__)

_N = 20                    # partidos que se miran de cada equipo
_GUARDA = 30               # los que se tienen a mano: si a alguno le falta un dato, se usa el anterior
_MIN = 10                  # con menos partidos no se dice que un equipo es regular
_CUMPLE, _ESPERA_MIN, _EXTRA_MIN = .75, .70, .06      # para llamarla regular: lo que cumplió, lo que se espera y cuánto se sale de lo normal
_A_LA_VISTA, _DETRAS = 10, 20        # equipos de la lista, y los que salen con «Ver más»
TODAS = "Todas"
ORDENES = ("Más regulares", "Más aciertos")

# ---------------------------------------------------------------------------
# Los datos de un partido, vistos desde un equipo. X: una fila por partido con estas columnas
# ---------------------------------------------------------------------------
_COLS = ("GF", "GC", "G1T", "Tiros", "TirosRival", "TP", "TPRival", "Corners", "CornersRival", "Tarjetas", "TarjetasRival")
_CUOTAS = ("CuotaL", "CuotaE", "CuotaV", "CuotaMas25", "CuotaMenos25")
_I = {c: i for i, c in enumerate(_COLS)}


def _suma(*cols):
    return lambda X: X[:, [_I[c] for c in cols]].sum(1)


def _si(cond):
    """1 si se cumple, 0 si no, y sin dato si no se sabe el marcador."""
    return lambda X: np.where(np.isnan(X[:, 0] + X[:, 1]), np.nan, cond(X[:, 0], X[:, 1]).astype(float))


class _Dato(NamedTuple):
    mercado: str          # el filtro «Estadística»
    titulo: str
    valor: object         # X -> cuánto hubo en cada partido
    lineas: tuple
    peso: int             # partidos que vale lo normal de la liga al calcular lo que se espera
    textos: tuple         # (cómo se lee el «más», cómo se lee el «menos»); {} = la línea
    normal: tuple         # lo que pasa normalmente con el «más» de cada línea, para las ligas que no traen el dato (19 ligas, 2 temporadas)


def _mm(texto):
    """(«Más de {} …», «Menos de {} …»)."""
    return tuple((t[0].upper() + t[1:]) for t in (texto.format(k) for k in ("más de {}", "menos de {}")))


def _medios(a, b):
    return tuple(x + .5 for x in range(a, b))


DATOS = {
    "tiros_eq": _Dato("Remates", "Remates suyos", _suma("Tiros"), _medios(5, 22), 15, _mm("{} remates suyos"),
                      (.94, .90, .84, .78, .71, .64, .56, .48, .41, .34, .28, .22, .18, .14, .11, .08, .07)),
    "tiros": _Dato("Remates", "Remates del partido", _suma("Tiros", "TirosRival"), _medios(16, 36), 30, _mm("{} remates en el partido"),
                   (.94, .91, .87, .84, .79, .74, .69, .62, .56, .49, .42, .36, .31, .25, .21, .17, .13, .10, .08, .06)),
    "tp_eq": _Dato("Remates a puerta", "Remates a puerta suyos", _suma("TP"), _medios(1, 9), 20, _mm("{} remates a puerta suyos"),
                   (.90, .75, .59, .42, .28, .18, .11, .06)),
    "tp": _Dato("Remates a puerta", "Remates a puerta del partido", _suma("TP", "TPRival"), _medios(4, 14), 60, _mm("{} remates a puerta en el partido"),
                (.91, .84, .74, .62, .49, .37, .26, .18, .12, .07)),
    "goles_eq": _Dato("Goles", "Goles suyos", _suma("GF"), _medios(0, 3), 30, _mm("{} goles suyos"), (.74, .40, .17)),
    "recibe": _Dato("Goles", "Goles que recibe", _suma("GC"), _medios(0, 3), 60, _mm("{} goles en contra"), (.74, .40, .17)),
    "goles": _Dato("Goles", "Goles del partido", _suma("GF", "GC"), _medios(0, 5), 100, _mm("{} goles en el partido"), (.93, .76, .53, .30, .15)),
    "g1": _Dato("Goles", "Goles al descanso", _suma("G1T"), _medios(0, 2), 200, _mm("{} goles al descanso"), (.71, .35)),
    "corners_eq": _Dato("Córners", "Córners suyos", _suma("Corners"), _medios(1, 10), 30, _mm("{} córners suyos"),
                        (.91, .79, .65, .51, .37, .25, .17, .11, .07)),
    "corners": _Dato("Córners", "Córners del partido", _suma("Corners", "CornersRival"), _medios(5, 15), 100, _mm("{} córners en el partido"),
                     (.91, .84, .74, .63, .51, .40, .29, .21, .14, .09)),
    "tarjetas_eq": _Dato("Tarjetas", "Tarjetas suyas", _suma("Tarjetas"), _medios(0, 5), 60, _mm("{} tarjetas suyas"), (.89, .63, .35, .16, .06)),
    "tarjetas": _Dato("Tarjetas", "Tarjetas del partido", _suma("Tarjetas", "TarjetasRival"), _medios(1, 9), 100, _mm("{} tarjetas en el partido"),
                      (.91, .78, .60, .42, .27, .15, .08, .04)),
    "gana": _Dato("Resultado", "Gana", _si(lambda a, b: a > b), (.5,), 20, ("Gana", None), (.37,)),
    "no_pierde": _Dato("Resultado", "Gana o empata", _si(lambda a, b: a >= b), (.5,), 20, ("Gana o empata", None), (.63,)),
    "ambos": _Dato("Resultado", "Ambos anotan", _si(lambda a, b: (a > 0) & (b > 0)), (.5,), 200, ("Ambos anotan: Sí", "Ambos anotan: No"), (.55,)),
}
MERCADOS = ("Goles", "Remates", "Remates a puerta", "Córners", "Tarjetas", "Resultado")


def texto(dato, lado, x):
    """Cómo se lee esa línea: «Más de 12.5 remates suyos». `lado`: 0 = más, 1 = menos."""
    return DATOS[dato].textos[lado].format(f"{x:g}")


# ---------------------------------------------------------------------------
# El registro de un equipo
# ---------------------------------------------------------------------------
class Registro(NamedTuple):
    """Los últimos partidos de un equipo, del más viejo al más reciente."""
    fechas: list
    rivales: list
    casa: np.ndarray
    X: np.ndarray         # _COLS
    C: np.ndarray         # _CUOTAS del partido
    torneos: list         # "" si es de su liga


def _de_tabla(t, filas):
    """Registro con esas filas (posiciones) de una tabla de partidos por equipo (football.partidos_por_equipo)."""
    d = t.iloc[filas]
    n = len(d)

    def col(c):
        return pd.to_numeric(d[c], errors="coerce").to_numpy(float) if c in d.columns else np.full(n, np.nan)
    especial = {"G1T": lambda: col("GF1T") + col("GC1T"), "Tarjetas": lambda: col("Amarillas") + col("Rojas"),
                "TarjetasRival": lambda: col("AmarillasRival") + col("RojasRival")}
    X = np.column_stack([especial.get(c, partial(col, c))() for c in _COLS])
    if "GFPro" in d.columns:      # los de ESPN suman la prórroga: las líneas son a los 90 minutos
        X[:, 0] -= np.nan_to_num(col("GFPro"))
        X[:, 1] -= np.nan_to_num(col("GCPro"))
    torneos = [str(x or "") for x in d["Torneo"]] if "Torneo" in d.columns else [""] * n
    return Registro([pd.Timestamp(f).to_pydatetime().replace(hour=0, minute=0, second=0, microsecond=0) for f in d["Date"]], [str(x) for x in d["Rival"]],
                    (d["Condicion"] == "Local").to_numpy(bool), X, np.column_stack([col(c) for c in _CUOTAS]), torneos)


def juntar(reg, guardados):
    """El registro con los partidos que guardó la app: completa el dato que falte de los que ya estaban (mismo equipo, ±1 día: la fecha de
    cada fuente va en otra hora) y añade los que no estaban."""
    if not guardados:
        return reg
    X, C, filas = reg.X.copy(), reg.C.copy(), []
    for g in guardados:
        j = next((i for i, f in enumerate(reg.fechas) if abs((f - g["fecha"]).days) <= 1), None)
        if j is None:
            if not any(abs((f["fecha"] - g["fecha"]).days) <= 1 for f in filas):
                filas.append(g)
            continue
        for M, v in ((X, g["x"]), (C, g["c"])):
            M[j] = np.where(np.isnan(M[j]), v, M[j])
    fechas, rivales, torneos = (a + [g[k] for g in filas] for a, k in ((reg.fechas, "fecha"), (reg.rivales, "rival"), (reg.torneos, "torneo")))
    if filas:
        X, C = np.vstack([X, *(g["x"] for g in filas)]), np.vstack([C, *(g["c"] for g in filas)])
    casa = np.append(reg.casa, [g["casa"] for g in filas]).astype(bool)
    orden = sorted(range(len(fechas)), key=fechas.__getitem__)[-_GUARDA:]
    return Registro([fechas[i] for i in orden], [rivales[i] for i in orden], casa[orden], X[orden], C[orden], [torneos[i] for i in orden])


_RE_ESPN = re.compile(r"/teamlogos/soccer/\d+/(\d+)\.png")


@st.cache_resource(max_entries=1000, show_spinner=False)      # uno por día guardado: solo se rehace el que cambió. Nadie lo modifica
def _guardados_dia(dia_txt, version):
    """Los partidos terminados de un día, dos veces: uno por equipo, con sus números delante. `version`: cuándo se escribió su archivo."""
    out, nada = [], (np.nan, np.nan)
    for d in freg.leer_lineas(dia_txt).values():
        fin = d.get("fin") or {}
        if not fin.get("p90") or not d.get("hora") or not (d.get("local") and d.get("visita")):
            continue
        fecha = datetime.fromisoformat(d["hora"]).astimezone(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
        pares = [fin["p90"]] + [fin.get(k) or nada for k in ("tiros_eq", "tp_eq", "corners_eq", "tarjetas_eq")]
        g1 = sum(m <= 45 for m in fin["min"]) if "min" in fin else np.nan
        cuotas = d.get("cuotas") or {}
        ml, de25 = cuotas.get("ml") or {}, d.get("linea") == 2.5
        c = np.array([ml.get("local") or np.nan, ml.get("empate") or np.nan, ml.get("visita") or np.nan,
                      (de25 and cuotas.get("over")) or np.nan, (de25 and cuotas.get("under")) or np.nan], float)
        for i, (yo, rival) in enumerate(((d["local"], d["visita"]), (d["visita"], d["local"]))):
            x = [p[k] for p in pares for k in (i, 1 - i)]
            espn = _RE_ESPN.search(yo.get("logo") or "")
            out.append({"liga": d.get("espn") or "", "nombre": yo.get("nombre"), "espn_id": espn.group(1) if espn else None, "fecha": fecha,
                        "rival": rival.get("nombre") or "?", "casa": i == 0, "x": np.array(x[:2] + [g1] + x[2:], float), "c": c,
                        "torneo": fp._nombre_corto(d.get("liga") or "")})
    return out


def _guardados(hoy):
    """({("e", id de ESPN) o ("n", liga, nombre): [partidos]}, versión) de todo lo que tiene guardado la app."""
    minuto = int(time.time() // 60)
    versiones = tuple((d, fp._version_lineas(d) or minuto) for d in sorted(freg.dias_lineas()) if d <= hoy)
    return _indice(versiones), hash(versiones)


@st.cache_resource(max_entries=3, show_spinner=False)
def _indice(versiones):
    out = {}
    for d, v in versiones:
        for g in _guardados_dia(d, v):
            for clave in ([("e", g["espn_id"])] if g["espn_id"] else []) + [("n", g["liga"], g["nombre"])]:
                out.setdefault(clave, []).append(g)
    return out


def _suyos(indice, equipo, liga_espn):
    """Los partidos guardados de ese equipo: por su id de ESPN (también en copas) y, si no lo tiene, por su nombre dentro de su liga."""
    suyos = indice.get(("e", str(equipo.get("espn_id")))) or indice.get(("n", liga_espn, equipo["nombre"])) or []
    return [{**g, "torneo": ""} if g["liga"] == liga_espn else g for g in suyos]


# ---------------------------------------------------------------------------
# En qué es regular
# ---------------------------------------------------------------------------
def normales(t):
    """{dato: con qué frecuencia se da el «más» de cada línea en esa liga}. Los datos que la liga no trae, con lo normal de las demás."""
    X, out = _de_tabla(t, np.arange(len(t))).X, {}
    for k, d in DATOS.items():
        v = d.valor(X)
        v = v[~np.isnan(v)]
        out[k] = (v[:, None] > np.array(d.lineas)).mean(0) if len(v) >= 100 else np.array(d.normal)
    return out


class Linea(NamedTuple):
    dato: str
    lado: int             # 0 = más, 1 = menos
    i: int                # cuál de las líneas del dato
    k: int                # veces que la cumplió
    n: int                # de cuántos partidos
    normal: float         # con qué frecuencia se da en su liga
    p: float              # lo que se espera en su próximo partido

    @property
    def x(self):
        return DATOS[self.dato].lineas[self.i]

    @property
    def texto(self):
        return texto(self.dato, self.lado, self.x)

    @property
    def extra(self):
        """Cuánto se sale de lo normal: lo que ordena «Más regulares»."""
        return self.p - self.normal


def lineas(reg, dato, normal):
    """[Linea] de ese dato en los últimos _N partidos que lo traen: cada línea, por arriba y por abajo. [] si no hay ninguno."""
    d = DATOS[dato]
    v = d.valor(reg.X)
    v = v[~np.isnan(v)][-_N:]
    n, out = len(v), []
    if not n:
        return out
    arriba = (v[:, None] > np.array(d.lineas)).sum(0).tolist()
    for i, mas in enumerate(arriba):
        for lado, k, q in ((0, mas, float(normal[i])), (1, n - mas, 1 - float(normal[i]))):
            if d.textos[lado]:
                out.append(Linea(dato, lado, i, k, n, q, (k + d.peso * q) / (n + d.peso)))
    return out


def _es_regular(x):
    return x.n >= _MIN and x.k / x.n >= _CUMPLE and x.p >= _ESPERA_MIN and x.extra >= _EXTRA_MIN


def mejor(ls):
    """La línea en que más se sale de lo normal entre las que cumple casi siempre; None si en ese dato no es regular."""
    return max((x for x in ls if _es_regular(x)), key=lambda x: (x.extra, x.k), default=None)


class Equipo(NamedTuple):
    clave: str            # «liga|nombre»
    nombre: str
    liga: str
    logo: str
    espn_id: str
    liga_espn: str
    reg: Registro
    mejores: tuple        # la mejor línea de cada dato en que es regular, de la que más se sale de lo normal a la que menos


def _mejores(reg, normal):
    return tuple(sorted((x for x in (mejor(lineas(reg, k, normal[k])) for k in DATOS) if x), key=lambda x: -x.extra))


def armar(clave, t, equipos, liga_espn, indice):
    """(lo normal en esa liga, [Equipo]) con el registro de cada uno. `equipos`: los de fl._equipos_liga; solo entran los de esta temporada."""
    normal, sitio, out = normales(t), t.reset_index(drop=True).groupby("Equipo").indices, []
    for e in equipos:
        filas = sitio.get(e["nombre"])
        if filas is None:
            continue
        reg = juntar(_de_tabla(t, filas[-_GUARDA:]), _suyos(indice, e, liga_espn))
        out.append(Equipo(f"{clave}|{e['nombre']}", e["nombre"], clave, fp._logo_ok(e.get("logo")), str(e.get("espn_id") or ""), liga_espn or "", reg, _mejores(reg, normal)))
    return normal, out


_LISTAS: dict = {}        # liga -> (firma, lo que devolvió armar): lo comparten todas las visitas y solo se rehace si hay partidos nuevos
_VISTA: dict = {}         # liga -> (versión de lo guardado, cuándo se miró si hay algo nuevo): cambiar de filtro no vuelve a mirarlas todas
_REVISAR = 300            # segundos


def _liga(clave, indice, version):
    """El registro de una liga, armado una sola vez mientras no lleguen partidos. None si su historial no se puede cargar."""
    import football as fb   # aquí dentro: football importa football_proximos
    lg = fb.liga_espn_lista(clave, prioridad=False) if clave in football_espn.TODAS else fp._preparar(clave)
    if lg is None:
        return None
    firma = (version, len(lg.t), str(lg.t.Date.max()), float(lg.t.GF.sum()))
    if _LISTAS.get(clave, (None,))[0] != firma:
        codigo = fl.ESPN_LIGA.get(clave)
        _LISTAS[clave] = firma, armar(clave, lg.t, fl._equipos_liga(fp._actuales(lg.t), codigo), codigo, indice)
    _VISTA[clave] = version, time.time()
    return _LISTAS[clave][1]


def todas(hoy):
    """({liga: lo que devuelve armar}, [ligas que siguen cargando o rehaciéndose]). No hace esperar: lo que falta llega por detrás, y de una liga
    que se está rehaciendo porque llegó un resultado se enseña lo de hace un momento."""
    import football as fb
    indice, version = _guardados(hoy)
    claves = [*fb.LIGAS, *fb.LIGAS_AMERICA] + [c for c in football_espn.LIGAS_ESPN if fb.liga_espn_lista(c, prioridad=False) is not None]
    ahora, tareas = time.time(), {}
    for c in claves:
        v, cuando = _VISTA.get(c, (None, 0))
        if c not in _LISTAS or v != version or ahora - cuando > _REVISAR:
            tareas["equipos", c] = partial(_liga, c, indice, version)
    faltan = fp._lo_que_este(tareas, .8 if _LISTAS else 4)[1] if tareas else []
    return {c: _LISTAS[c][1] for c in claves if c in _LISTAS}, [c for _, c in faltan]


def con_estadisticas(e, normal):
    """El mismo equipo con los remates, córners y tarjetas que su liga no trae, leídos de ESPN o FotMob (solo al abrir su registro: son unas
    20 páginas, y quedan recordadas). Si no se pueden leer, vuelve como estaba."""
    if np.isfinite(DATOS["corners"].valor(e.reg.X)).sum() >= _MIN or not e.liga_espn:
        return e
    try:
        fotmob = football_espn.es_fotmob(e.liga_espn)      # primero FotMob: en esas ligas ESPN puede tener al equipo, pero no publica sus remates
        if fotmob:
            import football as fb
            filas = fa.filas_equipo(fb._liga_defecto(e.liga).t, e.nombre, _GUARDA)
            d = pd.DataFrame(football_espn.completar_stats_fotmob(e.liga_espn, filas, _N))
        elif e.espn_id:
            d = fr.ultimos(e.espn_id, e.nombre, _N, e.liga_espn, solo_oficiales=True)      # sin amistosos, como en «Líneas»
        else:
            return e
        if not len(d):
            return e
        if "TorneoSlug" in d.columns:      # el de su propia liga no se escribe; los demás, con su nombre en español
            d = d.assign(Torneo=["" if s == e.liga_espn else fl._nombre_torneo(s, t) for s, t in zip(d["TorneoSlug"], d["Torneo"])])
        reg = _de_tabla(d, np.arange(len(d))[-_GUARDA:])
        # de lo que ya tenía: las cuotas, que solo las trae la tabla de la liga, y con FotMob, que no lee las copas, también los partidos guardados
        r, nada = e.reg, np.full(len(_COLS), np.nan)
        reg = juntar(reg, [{"fecha": f, "rival": r.rivales[i], "casa": r.casa[i], "x": r.X[i] if fotmob else nada, "c": r.C[i], "torneo": r.torneos[i]}
                           for i, f in enumerate(r.fechas) if fotmob or any(abs((f - g).days) <= 1 for g in reg.fechas)])
        return e._replace(reg=reg, mejores=_mejores(reg, normal)) if len(reg.fechas) >= min(_MIN, len(e.reg.fechas)) else e
    except Exception:  # noqa: BLE001
        log.exception("registro por equipos: no se pudieron leer las estadísticas de %s", e.nombre)
        return e


# ---------------------------------------------------------------------------
# Lo que se ve
# ---------------------------------------------------------------------------
CSS = """
.lg.ml.rg .lg-r summary,.rg-h{grid-template-columns:28px minmax(170px,1fr) minmax(230px,1.35fr) 72px 72px 10px}
.rg-h{display:grid;gap:0 14px;padding:0 17px 2px;font-size:.72rem;color:#5c6c63}.rg-h span:nth-child(n+4){text-align:right}
.rg .lg-l img,.rg-esc{width:30px;height:30px;border-radius:0;box-shadow:none;object-fit:contain}
.rg .ml-bar b{font-size:.88rem;font-weight:700;line-height:1.3}
.rg-p{display:flex;flex-direction:column;text-align:right;font-size:1.2rem;font-weight:800;line-height:1.2;letter-spacing:-.02em}
.rg-p small{font-size:.74rem;font-weight:400;letter-spacing:0;color:#5c6c63;white-space:nowrap}.rg-p.q{color:#12684a}
/* tabla de líneas de un equipo */
.rg-t{flex-basis:100%;min-width:0;font-family:'Inter',system-ui,sans-serif;font-variant-numeric:tabular-nums;color:#14241c}
.rg-t>div{display:grid;grid-template-columns:minmax(0,2.4fr) minmax(40px,1fr) 62px 62px 66px;align-items:center;gap:0 12px;padding:8px 0;border-top:1px solid #edf2ef;font-size:.82rem;line-height:1.3}
.rg-t>div.c{padding:2px 0 5px;border-top:0;font-size:.72rem;color:#5c6c63}
.rg-t>div>b{grid-area:1/1;font-weight:700}.rg-t>div>small{grid-area:2/1;font-size:.73rem;color:#5c6c63}.rg-t>div:not(.c)>i,.rg-t>div:not(.c)>em{grid-row:1/3}
.rg-t i{position:relative;display:block;height:7px;border-radius:99px;background:#eef3f0}.rg-t i i{position:absolute;inset:0 auto 0 0;background:#1c8a63}
.rg-t .no i i{background:#a9bab1}.rg-t i u{position:absolute;top:-3px;bottom:-3px;width:2px;margin-left:-1px;border-radius:1px;background:#14241c;opacity:.6}
.rg-t .c i{background:none}.rg-t em{font-style:normal;text-align:right;white-space:nowrap}.rg-t em.f{font-weight:800}.rg-t em small{display:block;font-size:.73rem;font-weight:400;color:#5c6c63}
.rg-t em.q{font-weight:800;color:#12684a}.rg-t .c em{font-weight:400 !important;color:#5c6c63 !important}
/* los más regulares de cada estadística, y las estadísticas de un equipo */
.rg-g{container-type:inline-size;margin:0 0 22px;font-family:'Inter',system-ui,sans-serif;color:#14241c;font-variant-numeric:tabular-nums}
.rg-g>div{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.rg-g.dos>div{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.rg-g section{min-width:0;padding:13px 16px 8px;border:1px solid #e1e8e4;border-radius:14px;background:#fff}
.rg-g section>p{display:flex;justify-content:space-between;align-items:baseline;gap:10px;margin:0 0 6px !important;font-size:.9rem !important;font-weight:800;line-height:1.35}
.rg-g section>p small{font-size:.74rem;font-weight:400;color:#5c6c63;text-align:right}
.rg-m{display:grid;grid-template-columns:24px minmax(0,1fr) auto;align-items:center;gap:10px;padding:8px 0;border-top:1px solid #edf2ef}
.rg-m img{width:24px;height:24px;object-fit:contain}.rg-m b{display:block;font-size:.84rem;font-weight:700;line-height:1.3}
.rg-m small{display:block;font-size:.75rem;line-height:1.35;color:#5c6c63}.rg-m em{font-style:normal;text-align:right;font-size:.95rem;font-weight:800;color:#12684a}
.rg-m em small{font-weight:400}
.rg-g .rg-t{margin-top:2px}.rg-g .rg-t>div{grid-template-columns:minmax(0,2.4fr) minmax(30px,.8fr) 56px 58px 62px;gap:0 10px}
.rg-no{margin:6px 0 8px !important;font-size:.8rem !important;line-height:1.5;color:#5c6c63}
/* cabecera y partido a partido */
.rg-c{display:flex;align-items:center;gap:14px;margin:4px 0 14px;font-family:'Inter',system-ui,sans-serif;color:#14241c}
.rg-c img{width:52px;height:52px;object-fit:contain}.rg-c b{display:block;font-size:1.25rem;font-weight:800;line-height:1.25}.rg-c small{font-size:.82rem;line-height:1.45;color:#5c6c63}
.rg-j{container-type:inline-size;margin:0 0 18px;padding:12px 16px 6px;border:1px solid #e1e8e4;border-radius:14px;background:#fff;font-family:'Inter',system-ui,sans-serif;
  font-variant-numeric:tabular-nums;color:#14241c}
.rg-j>div{display:grid;grid-template-columns:72px minmax(0,1fr) repeat(5,78px);align-items:center;gap:8px;padding:8px 0;border-top:1px solid #edf2ef;font-size:.82rem;line-height:1.3}
.rg-j>div.c{padding:0 0 6px;border-top:0;font-size:.72rem;color:#5c6c63}.rg-j span:nth-child(n+3){text-align:right;white-space:nowrap}
.rg-j>div:not(.c)>span:first-child{color:#5c6c63}.rg-j small{font-size:.74rem;color:#5c6c63}
.rg-j .rg-f{display:none}.rg-j .g,.rg-j .p,.rg-j .e{font-weight:800}.rg-j .g{color:#12684a}.rg-j .p{color:#b42318}
@container (max-width:900px){.rg-g>div{grid-template-columns:repeat(2,minmax(0,1fr))}.rg-g.dos>div{grid-template-columns:minmax(0,1fr)}}
@container (max-width:600px){.rg-g>div{grid-template-columns:minmax(0,1fr)}
  .rg .rg-h{display:none}.lg.ml.rg .lg-r summary{grid-template:"n l p q" auto "n b b b" auto/26px minmax(0,1fr) auto auto;gap:8px 12px}
  .rg .lg-l{gap:8px}.rg .lg-l img{width:26px;height:26px}.rg .lg-l b{white-space:normal;line-height:1.25}.rg .ml-bar{grid-area:b}.rg-p{grid-area:p;font-size:1.05rem}.rg-p.q{grid-area:q}
  .rg-t>div,.rg-g .rg-t>div{grid-template-columns:minmax(0,1fr) 54px 58px 60px;gap:3px 6px}.rg-t>div>i{display:none}.rg-t>div:not(.c)>em{grid-row:1}.rg-t>div>small{grid-area:2/1/3/5}
  .rg-j{padding:12px 12px 6px}.rg-j>div{grid-template-columns:minmax(0,1fr) repeat(5,41px);gap:5px;font-size:.76rem}.rg-j>div>span:first-child{display:none}.rg-j>div.c{font-size:.62rem}
  .rg-j .rg-f,.rg-j small{display:block}}
@media (max-width:640px){.st-key-fut_rg_filtros [data-testid="stHorizontalBlock"]{flex-flow:row wrap !important;gap:10px !important}
  .st-key-fut_rg_filtros [data-testid="stColumn"]{flex:1 1 calc(50% - 5px) !important;min-width:calc(50% - 5px) !important;width:calc(50% - 5px) !important}}
"""


def _pct(p):
    return f"{p:.0%}"


def _cuota(p):
    """Lo mínimo que tendría que pagar esa línea para no perder, redondeado hacia arriba."""
    return f"{math.ceil(round(100 / p, 6)) / 100:.2f}" if p > 0 else "—"


def _ultimos(reg, linea):
    """[(acertó, posición en el registro, valor)] de los partidos que cuenta esa línea, del más viejo al más reciente."""
    v = DATOS[linea.dato].valor(reg.X)
    return [((v[i] > linea.x) != bool(linea.lado), i, v[i]) for i in np.flatnonzero(~np.isnan(v))[-_N:]]


def _sedes(reg, linea):
    """«9 de 10 en casa, 8 de 10 fuera, 5 de los últimos 5»."""
    u = _ultimos(reg, linea)
    partes = []
    for donde, quiere in (("en casa", True), ("fuera", False)):
        de_ahi = [ok for ok, i, _ in u if bool(reg.casa[i]) == quiere]
        if de_ahi:
            partes.append(f"{sum(de_ahi)} de {len(de_ahi)} {donde}")
    return ", ".join(partes + [f"{sum(ok for ok, _, _ in u[-5:])} de los últimos {min(5, len(u))}"])


def _tabla(reg, ls, regulares=None):
    """Las líneas de un equipo, una por fila. Las que no están en `regulares` van en gris."""
    filas = "".join(f'<div{"" if regulares is None or x in regulares else " class=no"}><b>{_e(x.texto)}</b><small>{_sedes(reg, x)}</small>'
                    f'<i><i style="width:{100 * x.k / x.n:.0f}%"></i><u style="left:{100 * x.normal:.0f}%"></u></i><em class="f">{_pct(x.k / x.n)}<small>{x.k} de {x.n}</small></em>'
                    f'<em class="q">{_pct(x.p)}</em><em>{_cuota(x.p)}</em></div>' for x in ls)
    return f'<div class="rg-t"><div class="c"><span>Línea</span><i></i><em>Cumplió</em><em>Se espera</em><em>Cuota mín.</em></div>{filas}</div>'


def _chips(e, linea):
    """Los últimos 5 partidos de esa línea, el más reciente primero, con lo que hubo en cada uno."""
    out = []
    for ok, i, v in reversed(_ultimos(e.reg, linea)[-5:]):
        marcador = DATOS[linea.dato].mercado == "Resultado"
        hubo = f"{e.reg.X[i, 0]:.0f}–{e.reg.X[i, 1]:.0f}" if marcador else f"{v:.0f}"
        out.append(f'<span class="lg-m {"si" if ok else "no"}">{"✓" if ok else "✗"} {"vs" if e.reg.casa[i] else "en"} {_e(e.reg.rivales[i])} <b>{hubo}</b></span>')
    return "".join(out)


def _frase(e, x):
    """Qué significa esa línea para ese equipo, en palabras."""
    return (f'<div class="ml-t"><b>{_e(e.nombre)}: {_e(x.texto[0].lower() + x.texto[1:])} en {x.k} de sus últimos {x.n} partidos.</b> En su liga eso pasa en el {_pct(x.normal)} de los '
            f'partidos, así que es algo propio de este equipo. Para el próximo se espera cerca del <b class="si">{_pct(x.p)}</b>: vale la pena si tu casa paga {_cuota(x.p)} o más.</div>')


def _escudo(e):
    return f'<img src="{_e(e.logo)}" alt="" loading="lazy">' if e.logo else '<span class="lg-sb"></span>'


def _corta(liga):
    return liga.replace(" (", ", ").rstrip(")")


def _fila(i, e, x):
    otras = [y for y in e.mejores if y != x]
    return (f'<details class="lg-r"><summary><span class="lg-n">{i + 1}</span><span class="lg-l">{_escudo(e)}<span><b>{_e(e.nombre)}</b><small>{_e(_corta(e.liga))}</small></span></span>'
            f'<span class="ml-bar"><b>{_e(x.texto)}</b><span class="lg-bar"><i class="si" style="width:{100 * x.k / x.n:.0f}%"></i><u style="left:{100 * x.normal:.0f}%"></u></span>'
            f'<small>normal en su liga, {_pct(x.normal)}</small></span><span class="rg-p">{_pct(x.k / x.n)}<small>{x.k} de {x.n}</small></span>'
            f'<span class="rg-p q">{_pct(x.p)}<small>se espera</small></span></summary><div class="lg-d">{_frase(e, x)}{_tabla(e.reg, [x, *otras][:7])}'
            f'<span class="lg-dt">Los últimos partidos con «{_e(x.texto)}», el más reciente primero</span>{_chips(e, x)}</div></details>')


def elegir(listas, mercado=TODAS, liga=TODAS, orden=ORDENES[0]):
    """[(Equipo, su mejor línea en ese mercado)], del más regular al que menos. Los que no son regulares en nada no salen."""
    out = []
    for c, (_, equipos) in listas.items():
        if liga in (TODAS, c):
            for e in equipos:
                x = next((x for x in e.mejores if mercado in (TODAS, DATOS[x.dato].mercado)), None)
                if x:
                    out.append((e, x))
    return sorted(out, key=(lambda z: (-z[1].k / z[1].n, -z[1].p, z[0].nombre)) if orden == ORDENES[1] else (lambda z: (-z[1].extra, -z[1].p, z[0].nombre)))


def _por_estadistica(listas, liga):
    """Los 3 equipos más regulares de cada estadística."""
    cajas = []
    for m in MERCADOS:
        top = elegir(listas, m, liga)[:3]
        if top:
            cajas.append(f'<section><p>{m}</p>' + "".join(
                f'<div class="rg-m">{_escudo(e)}<span><b>{_e(e.nombre)}</b><small>{_e(x.texto)}</small></span><em>{_pct(x.k / x.n)}<small>{x.k} de {x.n}</small></em></div>' for e, x in top) + "</section>")
    return f'<div class="cr-sec"><div class="cr-sec-t">Los más regulares en cada estadística</div></div><div class="rg-g"><div>{"".join(cajas)}</div></div>' if len(cajas) > 1 else ""


_LEER = ('<div class="ml-h"><b>Cómo leerlo.</b> Cada equipo tiene su propio registro, con sus últimos {n} partidos oficiales. El primer porcentaje es cuántas veces cumplió la línea; la raya de la '
         'barra, lo <b>normal en su liga</b>: si la pasa de largo, es algo propio de ese equipo. <b>Se espera</b> es lo probable en su próximo partido, y <b>cuota mínima</b>, lo menos '
         'que tendría que pagar tu casa para que valga la pena.{mas}</div>')
_NOTA = ('<div class="ra-n">«Se espera» baja del porcentaje a propósito: medido con dos temporadas de 34 ligas, lo que salió 18 de 20 se repitió en el partido siguiente cerca del 80% de las '
         'veces. Los remates de un equipo son lo que más se repite; las tarjetas y los goles, lo que menos. No cuenta las bajas ni el rival de turno.</div>')


def html_lista(listas, mercado=TODAS, liga=TODAS, orden=ORDENES[0]):
    """La lista de equipos, del más regular al que menos. "" si no hay ninguno."""
    filas = elegir(listas, mercado, liga, orden)
    if not filas:
        return ""
    total = sum(len(equipos) for c, (_, equipos) in listas.items() if liga in (TODAS, c))
    que = "en algo" if mercado == TODAS else f"en {mercado.lower()}"
    hechas = [_fila(i, e, x) for i, (e, x) in enumerate(filas[:_A_LA_VISTA + _DETRAS])]
    cab = '<div class="rg-h"><span></span><span>Equipo</span><span>En qué es regular</span><span>Cumplió</span><span>Próximo</span><span></span></div>'
    resto = hechas[_A_LA_VISTA:]
    sobran = len(filas) - len(hechas)
    return (_LEER.format(n=_N, mas=" Toca un equipo para ver el detalle.") + (_por_estadistica(listas, liga) if mercado == TODAS else "")
            + f'<div class="cr-sec"><div class="cr-sec-t">Equipo por equipo</div><div class="cr-sec-s">{len(filas)} de {fp._pl(total, "equipo es regular", "equipos son regulares")} {que}. '
              'Cada uno, con la línea en que más se sale de lo normal.</div></div>'
            + f'<div class="lg ml rg">{cab}{"".join(hechas[:_A_LA_VISTA])}</div>'
            + (f'<details class="ml-o"><summary>Ver {fp._pl(len(resto), "equipo más", "equipos más")}</summary><div class="lg ml rg">{"".join(resto)}</div></details>' if resto else "")
            + (f'<div class="lg-pocas">Hay {sobran} más: elige una liga o busca el equipo por su nombre.</div>' if sobran > 0 else "") + _NOTA)


def _escalera(ls):
    """(las líneas que se enseñan de un dato, la regular o None): la mejor con la anterior y la siguiente. Si en ese dato no es regular, las del
    lado que más cumple, alrededor de la que se espera en 7 de cada 10."""
    m = mejor(ls)
    centro = m or min(ls, key=lambda x: (abs(x.p - _ESPERA_MIN), -x.extra))
    lado = sorted((x for x in ls if x.lado == centro.lado), key=lambda x: x.i)
    j = lado.index(centro)
    a = max(0, min(j - 1, len(lado) - 3))
    return lado[a:a + 3], m


def _dinero(e):
    """«¿Habría dado dinero?»: gana, gana o empata y más/menos de 2.5 goles en sus últimos partidos, con las cuotas de la casa. "" sin cuotas."""
    cajas = {"Gana": [], "Gana o empata": [], "Más de 2.5 goles en el partido": [], "Menos de 2.5 goles en el partido": []}
    for x, c, casa in list(zip(e.reg.X, e.reg.C, e.reg.casa))[-_N:]:
        a, b = x[0], x[1]
        if np.isnan(a + b):
            continue
        ml = fa._ml_sin_margen({"ml": {"local": float(c[0]), "empate": float(c[1]), "visita": float(c[2])}}) if np.isfinite(c[:3]).all() else None
        if ml:
            cajas["Gana"].append((a > b, c[0 if casa else 2]))
            cajas["Gana o empata"].append((a >= b, max(1 / (fa._resultados_de(*ml)["1X" if casa else "X2"] * fa._COMISION), 1.01)))
        for k, ok, cuota in (("Más de 2.5 goles en el partido", a + b > 2.5, c[3]), ("Menos de 2.5 goles en el partido", a + b < 2.5, c[4])):
            if np.isfinite(cuota):
                cajas[k].append((ok, cuota))
    filas = ""
    for k, v in cajas.items():
        if len(v) >= _MIN:
            u, b = sum(c - 1 if ok else -1 for ok, c in v), sum(ok for ok, _ in v)
            filas += (f'<div{"" if u > 0 else " class=no"}><span>{k}</span><i><i style="width:{100 * b / len(v):.0f}%"></i></i><b>{_pct(b / len(v))}</b><em>{b} de {len(v)}</em>'
                      f'<u>{f"{round(u, 1) + 0.0:+.1f}".replace("-", "−")} u</u></div>')
    return (f'<section><p>¿Habría dado dinero? <small>con las cuotas de la casa, 1 u cada vez</small></p><div class="ml-c"><div class="c"><span>Línea</span><i></i><b>Acierta</b><em>Veces</em>'
            f'<u>Ganancia</u></div>{filas}</div></section>') if filas else ""


def _partidos(e):
    """El partido a partido: fecha, rival, marcador y, en cada casilla, lo suyo y lo del rival."""
    def par(x, i):
        return "—" if np.isnan(x[i] + x[i + 1]) else f"{x[i]:.0f}–{x[i + 1]:.0f}"
    filas = []
    for i in range(len(e.reg.fechas) - 1, max(-1, len(e.reg.fechas) - 1 - _N), -1):
        x, f = e.reg.X[i], e.reg.fechas[i]
        res = "g" if x[0] > x[1] else "p" if x[0] < x[1] else "e"
        torneo = f' <small>{_e(e.reg.torneos[i])}</small>' if e.reg.torneos[i] else ""
        filas.append(f'<div><span>{f:%d/%m/%y}</span><span>{"vs" if e.reg.casa[i] else "en"} {_e(e.reg.rivales[i])}{torneo}<small class="rg-f">{f:%d/%m}</small></span><span class="{res}">{par(x, 0)}</span>'
                     f'<span>{par(x, _I["Tiros"])}</span><span>{par(x, _I["TP"])}</span><span>{par(x, _I["Corners"])}</span><span>{par(x, _I["Tarjetas"])}</span></div>')
    return ('<div class="cr-sec"><div class="cr-sec-t">Partido a partido</div><div class="cr-sec-s">En cada casilla, lo suyo y lo del rival. «vs» es en casa y «en», fuera.</div></div>'
            '<div class="rg-j"><div class="c"><span>Fecha</span><span>Rival</span><span>Goles</span><span>Remates</span><span>A puerta</span><span>Córners</span><span>Tarjetas</span></div>'
            + "".join(filas) + "</div>")


def html_equipo(e, normal, mercado=TODAS):
    """El registro completo de un equipo: en qué es regular, cada estadística con sus líneas y sus partidos uno por uno."""
    cajas, sin_dato, res = [], [], []
    for k, d in DATOS.items():
        if mercado not in (TODAS, d.mercado):
            continue
        v = d.valor(e.reg.X)
        v, ls = v[~np.isnan(v)][-_N:], lineas(e.reg, k, normal[k])
        if len(v) < 5:
            sin_dato.append(d.titulo.lower())
            continue
        unas, m = _escalera(ls)
        if d.mercado == "Resultado":      # una línea cada uno: van juntos en una tarjeta
            res += unas
            continue
        media = f"{v.mean():.1f} por partido, entre {v.min():.0f} y {v.max():.0f}"
        cajas.append((m is None, -(m.extra if m else 0), f'<section><p>{d.titulo}<small>{media}</small></p>{_tabla(e.reg, unas, (m,) if m else ())}'
                      + ("" if m else '<p class="rg-no">Aquí es como los demás de su liga.</p>') + "</section>"))
    if res:
        buenas = [x for x in res if _es_regular(x)]
        cajas.append((not buenas, -max((x.extra for x in buenas), default=0), f'<section><p>Resultado<small>en {res[0].n} partidos</small></p>{_tabla(e.reg, res, buenas)}</section>'))
    cajas = [c for _, _, c in sorted(cajas, key=lambda c: c[:2])]
    regs = [x for x in e.mejores if mercado in (TODAS, DATOS[x.dato].mercado)]
    que = "" if mercado == TODAS else f" en {mercado.lower()}"
    ultimo = e.reg.fechas[-1]
    cab = (f'<div class="rg-c">{_escudo(e) if e.logo else ""}<span><b>{_e(e.nombre)}</b><small>{_e(_corta(e.liga))}. Sus últimos {min(_N, len(e.reg.fechas))} partidos, el más reciente el '
           f'{ultimo.day} de {fp._MESES_ES[ultimo.month - 1]}.</small></span></div>')
    if regs:
        arriba = f'<div class="cr-sec"><div class="cr-sec-t">En qué es regular{que}</div></div><div class="rg-g dos"><section class="rg-1">{_tabla(e.reg, regs)}</section></div>'
    else:
        arriba = f'<div class="lg-pocas">No es regular{que or " en nada"}: en ninguna línea cumple 3 de cada 4 partidos y a la vez se sale claramente de lo normal en su liga.</div>'
    dinero = _dinero(e) if mercado in (TODAS, "Resultado", "Goles") else ""
    nota = f'<div class="lg-pocas">Sin datos suficientes todavía: {", ".join(sin_dato)}.</div>' if sin_dato else ""
    return (_LEER.format(n=_N, mas="") + cab + arriba
            + (f'<div class="cr-sec ml-s"><div class="cr-sec-t">Cada estadística</div><div class="cr-sec-s">En verde, la línea en que es regular; en gris, las de al lado.</div></div>'
               f'<div class="rg-g dos"><div>{"".join(cajas)}{dinero}</div></div>' if cajas or dinero else "") + nota + _partidos(e) + _NOTA)


def vista(hoy):
    """Los controles y la lista. Se llama dentro del fragmento de football_mejores: elegir no vuelve a dibujar la página."""
    with st.spinner("Armando el registro de cada equipo…"):
        listas, faltan = todas(hoy)
    if not listas:
        if faltan:
            st.info("Cargando los partidos de cada liga. Aparecen solos en unos segundos.")
            fp._esperar_datos([lambda: any(("equipos", c) in fp._TAREAS for c in faltan)])
        else:
            st.warning("No se pudieron cargar los partidos de las ligas. Prueba de nuevo en un momento.")
        return
    por_clave = {e.clave: e for _, equipos in listas.values() for e in equipos}
    c_eq, c_dato, c_liga, c_orden = st.container(key="fut_rg_filtros").columns([1.7, 1.1, 1.5, 1.1], vertical_alignment="bottom")
    elegido = c_eq.selectbox("Equipo", sorted(por_clave, key=lambda k: (por_clave[k].nombre.lower(), k)), index=None, placeholder="Escribe uno", key="fut_rg_equipo",
                             format_func=lambda k: f"{por_clave[k].nombre} · {_corta(por_clave[k].liga)}" if k in por_clave else k)
    mercado = c_dato.selectbox("Estadística", (TODAS, *MERCADOS), key="fut_rg_dato")
    liga = c_liga.selectbox("Liga", (TODAS, *sorted(listas)), key="fut_rg_liga", disabled=bool(elegido))
    orden = c_orden.selectbox("Ordenar por", ORDENES, key="fut_rg_orden", disabled=bool(elegido))
    e = por_clave.get(elegido)
    if e:
        normal = listas[e.liga][0]
        with st.spinner(f"Abriendo el registro de {e.nombre}…"):
            e = con_estadisticas(e, normal)
        cuerpo, caja = html_equipo(e, normal, mercado), f"eq_{re.sub(r'[^a-z0-9]', '', fl._n(e.clave))}_{mercado}"
    else:
        cuerpo, caja = html_lista(listas, mercado, liga, orden), f"{mercado}_{sorted(listas).index(liga) + 1 if liga != TODAS else 0}_{ORDENES.index(orden)}"
    if cuerpo:
        # cada lista, en su propio bloque: si no, al cambiar de filtro quedaba abierta la fila del mismo puesto
        with st.container(key="fut_rg_" + re.sub(r"\W", "", fl._n(caja))):
            st.markdown(cuerpo, unsafe_allow_html=True)
    else:
        st.info(f"Ningún equipo de esa liga es regular{'' if mercado == TODAS else ' en ' + mercado.lower()} todavía.")
    if faltan:
        nuevas = [fp._nombre_corto(c) for c in faltan if c not in listas]
        if nuevas:
            st.caption("Cargando " + ", ".join(nuevas[:6]) + ("…" if len(nuevas) > 6 else ".") + " Sus equipos se suman solos en unos segundos.")
        fp._esperar_datos([lambda: any(("equipos", c) in fp._TAREAS for c in faltan)])
