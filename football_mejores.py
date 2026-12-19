"""Fútbol · «Mejores líneas»: la carpeta del Historial que dice, con todos los partidos guardados, cuántas veces acierta cada línea y si es
rentable o no (18 dic 2026, a pedido del usuario: «la línea de doble oportunidad local, cuántas veces acierta y si es rentable»).

Tres vistas, a elegir arriba:
  · «Por equipos» (la primera, 19 dic 2026): el registro de cada equipo y en qué es regular. Está en football_regulares.py.
  · «Todos los partidos»: cada línea en todos los partidos terminados, la recomendara la app o no.
  · «Picks de la app»: las veces que la app la dio como pick (lo mismo que cuenta «Líneas guardadas», por línea en vez de por liga).

No guarda nada nuevo: todo sale de lo que ya se guarda de cada partido (historial_futbol/lineas, un archivo por día que no se borra), así que
cuenta desde el primer día con cuotas y se pone al día sola cuando llegan los resultados.

De dónde sale la cuota de cada línea:
  · ganador (1X2) y el más/menos de goles de la línea de ESPN: la cuota real de la casa;
  · el resto de resultado y goles: deducida de esas dos, con el margen habitual (igual que los recuadros del análisis);
  · córners, tarjetas y remates: ESPN no da cuotas; se usa la que pagaría el pronóstico de la app, y van aparte para no mezclarlas.

Uso desde football_proximos.py:  football_mejores.panel()
"""
import logging
import math
import time
from html import escape as _e, unescape

import pandas as pd
import streamlit as st

import football_analisis as fa
import football_modelo as fm
import football_proximos as fp
import football_registro as freg
import football_regulares as freq

log = logging.getLogger(__name__)

_MIN = 20                # con menos partidos una línea no entra en la lista (5 de 5 no dice nada): va al final, aparte
_A_LA_VISTA = 10         # filas de cada lista; las demás, detrás de «Ver las otras…»
_MIN_EN_LIGA = 8         # partidos de una liga para compararla con las demás («Por liga»): con 5 de 5 no se sabe nada
_MIN_MERCADO = 50        # picks de un mercado para salir en «En qué acierta más la app»
_FORMATO = 2             # cambia cuando cambia lo que guarda la cuenta: lo que quedó en la caché con otra forma no sirve
_CUOTA_PISO = 1.01       # ninguna casa paga menos
_GOLES, _GOLES_1T, _GOLES_EQ = (1.5, 2.5, 3.5, 4.5), (0.5, 1.5), (0.5, 1.5)
_CONTEOS = (("corners", "Córners", "córners", (8.5, 9.5, 10.5)), ("tarjetas", "Tarjetas", "tarjetas", (3.5, 4.5, 5.5)),
            ("tp", "Remates a puerta", "remates a puerta", (7.5, 8.5, 9.5)), ("tiros", "Remates", "remates", (22.5, 24.5, 26.5)))
_SIN_CUOTA = tuple(c[1] for c in _CONTEOS)        # los mercados que van con la cuota del pronóstico
_NOMBRE = {("Doble oportunidad", "Local o empate (1X)"): "Doble oportunidad local (1X)",
           ("Doble oportunidad", "Visita o empate (X2)"): "Doble oportunidad visita (X2)",
           ("Doble oportunidad", "Sin empate (12)"): "Doble oportunidad sin empate (12)",
           ("Empate no válido", "Gana el local"): "Gana el local, empate no válido",
           ("Empate no válido", "Gana la visita"): "Gana la visita, empate no válido",
           ("Ganador", "Gana el local"): "Gana el local (1)", ("Ganador", "Empate"): "Empate (X)", ("Ganador", "Gana la visita"): "Gana la visita (2)"}
EQUIPOS, TODOS, PICKS = "Por equipos", "Todos los partidos", "Picks de la app"
_ORDENES = ("Más rentables", "Más aciertos")

CSS = """
.lg.ml .lg-r summary{grid-template-columns:28px minmax(200px,1.7fr) minmax(150px,1fr) 66px 128px 10px}
.ml-bar{display:flex;flex-direction:column;gap:5px;min-width:0}.ml-bar .lg-bar{display:block}
.ml-bar small{font-size:.72rem;line-height:1.2;color:#5c6c63}
.ml-v{justify-self:end;display:flex;flex-direction:column;align-items:flex-end;gap:2px;font-size:.74rem;color:#5c6c63;white-space:nowrap}
.ml-v small{font-size:.8rem;font-weight:700;color:#33443b}
.ml-v b{padding:3px 9px;border-radius:99px;font-size:.74rem;font-weight:800}
.ml-v.si b{background:#12684a;color:#fff}.ml-v.poco b{background:#e3f2ea;color:#12684a}.ml-v.no b{background:#fbe9e6;color:#b42318}
.ml-t{flex-basis:100%;margin:0 0 6px;max-width:84ch;font-size:.86rem;line-height:1.55;color:#33443b}
.ml-t b{font-weight:800;color:#14241c}.ml-t .si{color:#12684a}.ml-t .no{color:#b42318}
.lg-m.no{border-color:#f0d0ca;background:#fdf6f4}.lg-m.no b{color:#b42318}
/* tablas «dónde acierta más»: una fila por cuota, liga o mercado, con su barra */
.ml-2{flex-basis:100%;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px 34px;margin:4px 0 10px;font-family:'Inter',system-ui,sans-serif;color:#14241c;
  font-variant-numeric:tabular-nums}
.ml-c>p{margin:0 0 4px !important;font-size:.82rem !important;font-weight:800;line-height:1.35;color:#14241c}
.ml-c>p small{font-size:.74rem;font-weight:400;color:#5c6c63}
.ml-c>div{display:grid;grid-template-columns:minmax(0,2.2fr) minmax(34px,1fr) 42px 72px 58px;align-items:center;gap:8px;padding:6px 0;border-top:1px solid #edf2ef;font-size:.8rem;line-height:1.25}
.ml-c>div.c{padding:2px 0 5px;border-top:0;font-size:.7rem;color:#5c6c63}.ml-c>div.c>*{font-weight:400 !important;color:#5c6c63 !important}
.ml-c i{display:block;height:7px;border-radius:99px;background:#eef3f0}.ml-c .c i{background:none}
.ml-c i i{background:#1c8a63}.ml-c .no i i{background:#d0624f}
.ml-c b,.ml-c em,.ml-c u{text-align:right;font-style:normal;text-decoration:none;white-space:nowrap}
.ml-c b{font-weight:800}.ml-c em{color:#5c6c63}.ml-c u{font-weight:700;color:#12684a}.ml-c .no u{color:#b42318}
/* lo más destacado de cada lista */
.ml-k{container-type:inline-size;margin:0 0 12px;font-family:'Inter',system-ui,sans-serif;color:#14241c;font-variant-numeric:tabular-nums}
.ml-k>div{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.ml-k>.ml-c2{display:block;padding:14px 18px 8px;border:1px solid #e1e8e4;border-radius:14px;background:#fff}
.ml-k section{display:flex;flex-direction:column;gap:3px;min-width:0;padding:12px 16px 13px;border:1px solid #e1e8e4;border-radius:14px;background:#fff}
.ml-k section>small{font-size:.74rem;color:#5c6c63}.ml-k section>b{font-size:.94rem;font-weight:800;line-height:1.3}
.ml-k section>strong{font-size:1.5rem;font-weight:800;line-height:1.15;letter-spacing:-.02em;color:#12684a}.ml-k section.no>strong{color:#b42318}
.ml-k section>strong small{margin-left:7px;font-size:.78rem;font-weight:600;letter-spacing:0;color:#5c6c63}
.ml-k section>span{font-size:.8rem;line-height:1.45;color:#33443b}
.ml-h{max-width:96ch;margin:2px 0 20px;font-size:.84rem;line-height:1.6;color:#33443b}.ml-h b{font-weight:700;color:#14241c}
.ml-o>summary{width:max-content;max-width:100%;margin:2px 0 8px;padding:8px 14px;border:1px solid #cfdcd5;border-radius:99px;background:#fff;color:#12684a;
  font-family:'Inter',system-ui,sans-serif;font-size:.82rem;font-weight:700;cursor:pointer;list-style:none}
.ml-o>summary::-webkit-details-marker{display:none}.ml-o>summary:hover{border-color:#7fb39a}
.ml-o>summary:focus-visible{outline:2px solid #1c8a63;outline-offset:2px}
.ml-o[open]>summary{color:#5c6c63}
.cr-sec.ml-s{margin-top:26px}
@container (max-width:760px){.ml-2{grid-template-columns:minmax(0,1fr)}}
@container (max-width:600px){.lg.ml .lg-r summary{grid-template-columns:26px minmax(0,1fr) auto}.ml-bar{grid-area:b}
  .ml-v{grid-area:u}.lg.ml .lg-l b{white-space:normal;line-height:1.25}.lg.ml .lg-l small{white-space:normal}
  .ml-k>div{grid-template-columns:minmax(0,1fr);gap:8px}
  .ml-k section{display:grid;grid-template-columns:minmax(0,1fr) auto;column-gap:12px}.ml-k section>strong{grid-area:1/2/3/3;text-align:right}
  .ml-k section>strong small{display:block;margin:2px 0 0}.ml-k section>span{grid-column:1/3}.ml-c>div{grid-template-columns:minmax(0,1.6fr) minmax(20px,.6fr) 42px 72px 56px;gap:7px}}
"""


# ---------------------------------------------------------------------------
# Las líneas de un partido terminado
# ---------------------------------------------------------------------------
def _est(p):
    """La cuota estimada de algo con esa probabilidad, como en los recuadros (fa._COMISION)."""
    return max(1 / (max(p, 0.01) * fa._COMISION), _CUOTA_PISO)


def _mas_menos(tabla, texto, n, x, p_mas, reales=None, que=""):
    """«Más de x» y «Menos de x» de algo que acabó en `n`. `reales`: (cuota del más, cuota del menos) de la casa, si se saben. `que`: lo que
    pasó, si no se ve en el marcador («11 córners»)."""
    mas, menos = reales or (_est(p_mas), _est(1 - p_mas))
    return [(tabla, t[0].upper() + t[1:], ok, c, que) for t, ok, c in ((texto.format(f"más de {x:g}"), n > x, mas), (texto.format(f"menos de {x:g}"), n < x, menos))]


def lineas_partido(d):
    """[(mercado, línea, acertó, cuota, qué pasó)] de un partido guardado que ya terminó. Las que no tienen con qué medirse no salen: resultado y goles
    necesitan las cuotas de ESPN; los conteos, el pronóstico y el dato. El empate no válido no cuenta si empatan (se devuelve)."""
    fin, cuotas, out = d.get("fin") or {}, d.get("cuotas") or {}, []
    if not fin.get("p90"):
        return out
    a, b = fin["p90"]
    casas = fa._ml_sin_margen(cuotas)
    if casas:
        ml, r = cuotas["ml"], fa._resultados_de(*casas)
        out += [("Ganador", "Gana el local", a > b, ml["local"], ""), ("Ganador", "Empate", a == b, ml["empate"], ""),
                ("Ganador", "Gana la visita", b > a, ml["visita"], ""), ("Doble oportunidad", "Local o empate (1X)", a >= b, _est(r["1X"]), ""),
                ("Doble oportunidad", "Visita o empate (X2)", b >= a, _est(r["X2"]), ""), ("Doble oportunidad", "Sin empate (12)", a != b, _est(r["12"]), "")]
        if a != b:
            out += [("Empate no válido", "Gana el local", a > b, _est(r["L"]), ""), ("Empate no válido", "Gana la visita", b > a, _est(r["V"]), "")]
    total = fa._total_mercado(d.get("linea"), cuotas)
    margen = fa._margen_mercado(total, cuotas) if total else None
    if margen is not None:
        ll, lv = max((total + margen) / 2, 0.15), max((total - margen) / 2, 0.15)      # goles que esperan las casas de cada uno
        m = fa._matriz(ll, lv)
        for x in _GOLES:
            out += _mas_menos("Goles", "{} goles", a + b, x, fa._p_mas(m, x), (cuotas["over"], cuotas["under"]) if x == d["linea"] else None)
        ambos = fa._suma(m, lambda i, j: i > 0 and j > 0)
        out += [("Ambos anotan", "Ambos anotan: Sí", a > 0 and b > 0, _est(ambos), ""),
                ("Ambos anotan", "Ambos anotan: No", not (a > 0 and b > 0), _est(1 - ambos), "")]
        for quien, n, local in (("Local", a, True), ("Visita", b, False)):
            for x in _GOLES_EQ:
                out += _mas_menos("Goles de un equipo", quien + " con {} goles", n, x, fa._p_equipo(m, x, local))
        if "min" in fin:      # minutos de los goles: 45'+2' cuenta como 45
            s = fm._PRIMER_TIEMPO["goles"]
            m1, n = fa._matriz(ll * s, lv * s), sum(t <= 45 for t in fin["min"])
            for x in _GOLES_1T:
                out += _mas_menos("Goles del 1.er tiempo", "{} goles al descanso", n, x, fa._p_mas(m1, x), que=f'{fp._pl(n, "gol", "goles")} al descanso')
    for k, tabla, varios, lineas in _CONTEOS:
        esperado = ((d.get("m") or {}).get(k) or {}).get("esperado")
        if esperado and fin.get(k) is not None:
            for x in lineas:
                out += _mas_menos(tabla, "{} " + varios, fin[k], x, fm.prob_mas(k, esperado, x), que=f"{fin[k]} {varios}")
    return out


# ---------------------------------------------------------------------------
# La cuenta: {(mercado, línea): {n, b, u, v, ligas, bandas, ult}}. n veces, b aciertos, u unidades ganadas apostando 1 cada vez, v lo que esa
# ganancia puede moverse por suerte (varianza con la cuota justa: cuota − 1 por apuesta).
# ---------------------------------------------------------------------------
_N_ULT = 5


# tramos de cuota: hasta 1.20, hasta el mínimo de los picks, el rango de los picks, hasta 2.00 y más
_BORDES = (1.20, round(fa._CUOTA_MIN - 0.01, 2), fa._CUOTA_MAX, 2.00)
_BANDAS = (f"{_BORDES[0]:.2f} o menos", *(f"{a + 0.01:.2f} a {b:.2f}" for a, b in zip(_BORDES, _BORDES[1:])), f"Más de {_BORDES[-1]:.2f}")


def _banda(cuota):
    """El tramo de _BANDAS en que cae esa cuota."""
    return sum(round(cuota, 2) > x for x in _BORDES)


def _sumar(caja, clave, b, n, u):
    t = caja.setdefault(clave, [0, 0, 0.0])
    t[0] += b
    t[1] += n
    t[2] += u


def contar(jugadas):
    """La cuenta de cada línea. `jugadas`: dicts con tabla, linea, ok, cuota, liga, hora, partido y que (lo que pasó), de la más vieja a la más nueva."""
    out = {}
    for j in jugadas:
        c = out.setdefault((j["tabla"], j["linea"]), {"n": 0, "b": 0, "u": 0.0, "v": 0.0, "ligas": {}, "bandas": {}, "ult": []})
        ok, cuota = bool(j["ok"]), j["cuota"]
        u = cuota - 1 if ok else -1.0
        c["n"] += 1
        c["b"] += ok
        c["u"] += u
        c["v"] += cuota - 1
        _sumar(c["ligas"], j["liga"], ok, 1, u)
        _sumar(c["bandas"], _banda(cuota), ok, 1, u)
        c["ult"] = [*c["ult"], (j["hora"], ok, j["partido"], unescape(j.get("que") or ""))][-_N_ULT:]
    return out


def juntar(cuentas):
    """Una sola cuenta con las de varios días (del más viejo al más nuevo)."""
    out = {}
    for cuenta in cuentas:
        for clave, x in cuenta.items():
            c = out.setdefault(clave, {"n": 0, "b": 0, "u": 0.0, "v": 0.0, "ligas": {}, "bandas": {}, "ult": []})
            for k in ("n", "b", "u", "v"):
                c[k] += x[k]
            for k in ("ligas", "bandas"):
                for que, (b, n, u) in x[k].items():
                    _sumar(c[k], que, b, n, u)
            c["ult"] = (c["ult"] + x["ult"])[-_N_ULT:]
    return out


@st.cache_data(max_entries=1000, show_spinner=False)     # uno por día guardado: solo se rehace el que cambió
def _dia(dia_txt, version):
    """(cuenta de las líneas de ese día, partidos que entraron). `version`: cuándo se escribió su archivo (cambia al llegar resultados)."""
    vigentes, jugadas, partidos = {*fp._competiciones().values(), ""}, [], 0      # sin las ligas que ya se quitaron de la app, como en fp._jugadas
    for d in freg.leer_lineas(dia_txt).values():
        if not d.get("hora") or not d.get("local") or (d.get("espn") or "") not in vigentes:
            continue
        ls = lineas_partido(d)
        if ls:
            partidos += 1
            a, b = d["fin"]["p90"]
            base = {"hora": d["hora"], "liga": d.get("liga") or "", "partido": f"{d['local']['nombre']} {a}–{b} {d['visita']['nombre']}"}
            jugadas += [{**base, "tabla": t, "linea": x, "ok": ok, "cuota": c, "que": que} for t, x, ok, c, que in ls]
    return contar(sorted(jugadas, key=lambda j: pd.Timestamp(j["hora"]))), partidos


@st.cache_data(max_entries=4, show_spinner=False)
def _todos(versiones):
    """(cuenta de todos los días, partidos, primer día con alguno). `versiones`: ((día, versión), …) del más viejo al más nuevo."""
    dias = [(d, *_dia(d, v)) for d, v in versiones]
    return juntar(c for _, c, _ in dias), sum(n for _, _, n in dias), next((d for d, _, n in dias if n), None)


def cuenta_todos(hoy):
    """_todos() con lo guardado hasta `hoy`. Un día cuyo archivo no cambió no se vuelve a leer del disco."""
    minuto = int(time.time() // 60)      # sin saber cuándo se escribió el archivo, se rehace como mucho una vez por minuto
    return _todos(tuple((d, (_FORMATO, fp._version_lineas(d) or ("min", minuto))) for d in sorted(freg.dias_lineas()) if d <= hoy))


def cuenta_picks(hoy):
    """(cuenta de los picks que dio la app, cuántos, primer día): los mismos de «Líneas guardadas», sin los recuadros «sin pick»."""
    js = [j for j in fp._jugadas(hoy, freg.leer_lineas(hoy), freg.cargar(), None) if j.get("pick", True) and j.get("cuota") and j.get("linea")]
    return contar(js), len(js), min((j["dia"] for j in js if j.get("dia")), default=None)


# ---------------------------------------------------------------------------
# Lo que se ve
# ---------------------------------------------------------------------------
def _tasa(c):
    return c["b"] / c["n"]


def _pide(c):
    """El acierto que hace falta para no perder con lo que pagó al acertar (la media de esas cuotas). None si no acertó nunca. Con la media de
    todas las cuotas no sirve: en una línea que paga 1.10 en unos partidos y 4.00 en otros diría que gana cuando pierde."""
    return c["b"] / (c["n"] + c["u"]) if c["b"] else None


def veredicto(c):
    """("si" | "poco" | "no", texto). «Por poco»: gana, pero menos de lo que se mueve por pura suerte con esos partidos."""
    if c["u"] <= 0:
        return "no", "No rentable"
    return ("si", "Rentable") if c["u"] >= math.sqrt(c["v"]) else ("poco", "Rentable por poco")


def _u(x):
    return f"{round(x, 1) + 0.0:+.1f}".replace("-", "−")      # + 0.0: sin «−0.0»


def nombre(clave):
    return _NOMBRE.get(clave, clave[1])


def _iguales(a, b):
    """Los dos porcentajes como se leen: con un decimal si sin él se verían iguales (71.5% y 71.2%, no «71%» y «71%»)."""
    if b is None:
        return f"{a:.0%}", ""
    return (f"{a:.1%}", f"{b:.1%}") if f"{a:.0%}" == f"{b:.0%}" else (f"{a:.0%}", f"{b:.0%}")


def _vuelven(c):
    """Lo que vuelve de cada 100 apostados."""
    return f"{round(100 * (1 + c['u'] / c['n']), 1):g}"


def _de_diez(tasa):
    """«unos 7 de cada 10»."""
    x = round(10 * tasa)
    return "casi ninguno" if x == 0 else "casi todos" if x == 10 else f"más o menos {x} de cada 10"


def _tabla(titulo, que, filas, nota=""):
    """Una tabla «dónde acierta más»: rótulo, barra, % de acierto, veces y lo que deja. `filas`: [(rótulo, (aciertos, veces, unidades))]."""
    cuerpo = "".join(f'<div{"" if u > 0 else " class=no"}><span>{_e(rot)}</span><i><i style="width:{100 * b / n:.0f}%"></i></i><b>{b / n:.0%}</b><em>{b} de {n}</em><u>{_u(u)} u</u></div>'
                     for rot, (b, n, u) in filas)
    return (f'<div class="ml-c"><p>{titulo}{f" <small>{nota}</small>" if nota else ""}</p>'
            f'<div class="c"><span>{que}</span><i></i><b>Acierta</b><em>Veces</em><u>Ganancia</u></div>{cuerpo}</div>')


def _explica(c, varios, ligas):
    """Qué significa el resultado de esa línea, en palabras: cuánto acierta, si le alcanza con lo que paga y dónde acierta más y menos."""
    tasa, pide = _tasa(c), _pide(c)
    frase = f'<b>Acierta {c["b"]} de {c["n"]} {varios}, {_de_diez(tasa)}.</b> '
    if pide:
        a, p = _iguales(tasa, pide)
        gana, suerte = c["u"] > 0, abs(c["u"]) < math.sqrt(c["v"])
        frase += (f'Como paga {1 / pide:.2f} de media, necesita acertar el {p} para no perder y acierta el {a}: '
                  f'<b class="{"si" if gana else "no"}">{"gana" if gana else "pierde"}{", pero por muy poco" if suerte else " dinero"}</b>. '
                  f'De cada 100 apostados vuelven {_vuelven(c)}' + (f", y con estos {varios} todavía puede ser suerte." if suerte else "."))
    if len(ligas) > 1 and ligas[0][1][0] / ligas[0][1][1] > ligas[-1][1][0] / ligas[-1][1][1]:
        (l1, (b1, n1, _)), (l2, (b2, n2, _)) = ligas[0], ligas[-1]
        frase += f'<br>Donde más acierta es en <b class="si">{_e(l1)}</b> ({b1} de {n1}, {b1 / n1:.0%}) y donde menos, en <b class="no">{_e(l2)}</b> ({b2} de {n2}, {b2 / n2:.0%}).'
    return f'<div class="ml-t">{frase}</div>'


def _detalle(c, varios):
    """Lo que sale al tocar una línea: qué significa, su acierto según la cuota y por liga, y los últimos partidos con lo que pasó."""
    ligas = sorted(((fp._nombre_corto(liga), x) for liga, x in c["ligas"].items() if liga and x[1] >= _MIN_EN_LIGA), key=lambda x: (x[1][0] / x[1][1], x[1][1]), reverse=True)
    bandas = [(_BANDAS[k], c["bandas"][k]) for k in sorted(c["bandas"])]
    tablas = _tabla("Según la cuota", "Cuando paga", bandas) if len(bandas) > 1 else ""
    if len(ligas) > 1:
        corta = ligas if len(ligas) <= 7 else ligas[:4] + ligas[-3:]
        nota = f"las 4 mejores y las 3 peores de {len(ligas)}" if len(ligas) > 7 else f"con {_MIN_EN_LIGA} {varios} o más"
        tablas += _tabla("Por liga", "Liga", corta, nota)
    ultimos = "".join(f'<span class="lg-m {"si" if ok else "no"}">{"✓" if ok else "✗"} {_e(partido)}{f"<b>{_e(que)}</b>" if que else ""}</span>' for _, ok, partido, que in reversed(c["ult"]))
    return (f'<div class="lg-d">{_explica(c, varios, ligas)}' + (f'<div class="ml-2">{tablas}</div>' if tablas else "")
            + f'<span class="lg-dt">Los últimos {varios}, el más reciente primero</span>{ultimos}</div>')


def _fila(i, clave, c, varios):
    clase, texto = veredicto(c)
    pide = _pide(c)
    a, p = _iguales(_tasa(c), pide)
    raya = f'<u style="left:{pide * 100:.1f}%"></u>' if pide else ""
    return (f'<details class="lg-r{" top" if clase == "si" else ""}"><summary><span class="lg-n">{i + 1}</span>'
            f'<span class="lg-l"><span><b>{_e(nombre(clave))}</b><small>{c["b"]} de {c["n"]} {varios}{f", paga {1 / pide:.2f}" if pide else ""}</small></span></span>'
            f'<span class="ml-bar"><span class="lg-bar"><i class="{"no" if clase == "no" else "si"}" style="width:{_tasa(c) * 100:.1f}%"></i>{raya}</span>'
            f'{f"<small>necesita {p}</small>" if pide else ""}</span>'
            f'<span class="lg-p">{a}</span><span class="ml-v {clase}"><b>{texto}</b><small>{_u(c["u"])} u</small></span></summary>'
            f'{_detalle(c, varios)}</details>')


def _destacadas(grupo):
    """Las tres líneas que resumen una lista: la que más acierta, la que más gana y la que más pierde."""
    def tarjeta(rotulo, clave, c, frase, mal=False):
        return (f'<section{" class=no" if mal else ""}><small>{rotulo}</small><b>{_e(nombre(clave))}</b>'
                f'<strong>{_tasa(c):.0%}<small>{c["b"]} de {c["n"]}</small></strong><span>{frase}</span></section>')
    (k1, c1), (k2, c2), (k3, c3) = (max(grupo.items(), key=lambda x: (_tasa(x[1]), x[1]["n"])), max(grupo.items(), key=lambda x: x[1]["u"]),
                                    min(grupo.items(), key=lambda x: x[1]["u"]))
    paga = [1 / _pide(c) if _pide(c) else 0 for c in (c1, c2, c3)]
    f1 = (f"Y además gana {c1['u']:.1f} u: paga {paga[0]:.2f}." if c1["u"] > 0 else f"Aun así pierde {-c1['u']:.1f} u: acierta mucho, pero solo paga {paga[0]:.2f}.")
    f2 = (f"{'Gana' if c2['u'] > 0 else 'Pierde'} {abs(c2['u']):.1f} u pagando {paga[1]:.2f}"
          + (": muy poco para esos partidos, puede ser suerte." if veredicto(c2)[0] == "poco" else f". De cada 100 apostados vuelven {_vuelven(c2)}."))
    f3 = f"{'Gana' if c3['u'] > 0 else 'Pierde'} {abs(c3['u']):.1f} u. " + (f"Necesita acertar el {_iguales(_tasa(c3), _pide(c3))[1]} para no perder." if _pide(c3) else "No ha acertado ninguna vez.")
    return (f'<div class="ml-k"><div>{tarjeta("La que más acierta", k1, c1, f1)}{tarjeta("La que más gana" if c2["u"] > 0 else "La que menos pierde", k2, c2, f2)}'
            f'{tarjeta("La que más pierde" if c3["u"] <= 0 else "La que menos gana", k3, c3, f3, c3["u"] <= 0)}</div></div>')


def _por_mercado(cuentas):
    """«En qué acierta más la app»: cada mercado con todos sus picks juntos, del que más acierta al que menos. Solo tiene sentido con los picks:
    en «Todos los partidos» cada mercado junta el «más» y el «menos», y siempre daría la mitad."""
    por = {}
    for (mercado, _), c in cuentas.items():
        _sumar(por, mercado, c["b"], c["n"], c["u"])
    filas = sorted((x for x in por.items() if x[1][1] >= _MIN_MERCADO), key=lambda x: (x[1][0] / x[1][1], x[1][1]), reverse=True)
    if len(filas) < 2:
        return ""
    (m1, (b1, n1, _)), (m2, (b2, n2, _)) = filas[0], filas[-1]
    frase = f"Donde más acierta es en {m1}: {b1} de {n1} ({b1 / n1:.0%}). Donde menos, en {m2}: {b2} de {n2} ({b2 / n2:.0%})."
    mitad = (len(filas) + 1) // 2
    return (f'<div class="cr-sec"><div class="cr-sec-t">En qué acierta más la app</div><div class="cr-sec-s">{_e(frase)}</div></div>'
            f'<div class="ml-k"><div class="ml-c2"><div class="ml-2">{_tabla("Los que más acierta", "Mercado", filas[:mitad])}{_tabla("Los que menos", "Mercado", filas[mitad:])}</div></div></div>')


def _lista(cuentas, orden, varios, tope):
    """Las filas de una sección, de la mejor a la peor, con las que pasan de `tope` detrás de «Ver las otras…»."""
    clave = (lambda x: (_tasa(x[1]), x[1]["u"])) if orden == _ORDENES[1] else (lambda x: (x[1]["u"], _tasa(x[1])))
    filas = [_fila(i, k, c, varios) for i, (k, c) in enumerate(sorted(cuentas.items(), key=clave, reverse=True))]
    resto = filas[tope:]
    return (f'<div class="lg ml">{"".join(filas[:tope])}</div>'
            + (f'<details class="ml-o"><summary>Ver {fp._pl(len(resto), "línea más", "líneas más")}</summary><div class="lg ml">{"".join(resto)}</div></details>' if resto else ""))


def _fecha(dia_txt):
    d = pd.Timestamp(dia_txt)
    return f"{d.day} de {fp._MESES_ES[d.month - 1]}"


def html(cuentas, total, desde, picks=False, mercado=None, orden=_ORDENES[0]):
    """Las listas de «Mejores líneas». `total`: partidos (o picks) contados; `mercado`: solo ese. "" si no hay nada con resultado."""
    cuentas = {k: c for k, c in cuentas.items() if not mercado or k[0] == mercado}
    if not cuentas:
        return ""
    varios, bien = ("picks" if picks else "partidos"), {k: c for k, c in cuentas.items() if c["n"] >= _MIN}
    pocas = sorted(((k, c) for k, c in cuentas.items() if c["n"] < _MIN), key=lambda x: (-x[1]["n"], nombre(x[0])))
    if picks:
        secciones = [("Línea por línea", "Solo las veces que la app la recomendó, con su cuota estimada.", bien)]
    else:
        secciones = [("Resultado y goles", "Con las cuotas de la casa que publica ESPN; las que no trae, como la doble oportunidad, se deducen de ellas.", {k: c for k, c in bien.items() if k[0] not in _SIN_CUOTA}),
                     ("Córners, tarjetas y remates", "ESPN no da sus cuotas: se usa la que saldría del pronóstico de la app. Antes de apostar, compárala con la de tu casa.",
                      {k: c for k, c in bien.items() if k[0] in _SIN_CUOTA})]
    cuantos = f'{total} {varios} con resultado{"" if picks else " y cuota"}' + (f" desde el {_fecha(desde)}" if desde else "")
    out = [f'<div class="ml-h"><b>Cómo leerlo.</b> El porcentaje es cuántas veces acertó. La raya de la barra es lo que <b>necesita</b> acertar para no perder con lo que '
           f'paga: si la pasa, es rentable. <b>u</b> es lo que se habría ganado o perdido apostando 1 cada vez. Toca una línea para ver dónde acierta más. Cuenta {cuantos}.</div>']
    if picks and not mercado:
        out.append(_por_mercado(cuentas))
    for titulo, nota, grupo in secciones:
        if not grupo:
            continue
        ganan = sum(c["u"] > 0 for c in grupo.values())
        resumen = f'{nota} De {fp._pl(len(grupo), "línea", "líneas")}, {"ninguna gana" if not ganan else fp._pl(ganan, "gana", "ganan")}.'
        out.append(f'<div class="cr-sec{" ml-s" if len(out) > 1 else ""}"><div class="cr-sec-t">{titulo}</div><div class="cr-sec-s">{_e(resumen)}</div></div>'
                   + (_destacadas(grupo) if len(grupo) > 3 and not mercado else "") + _lista(grupo, orden, varios, len(grupo) if mercado else _A_LA_VISTA))
    if pocas:
        out.append(f'<div class="lg-pocas"><b>Con menos de {_MIN} {varios} todavía:</b> '
                   + ", ".join(f'{_e(nombre(k))} ({c["b"]} de {c["n"]})' for k, c in pocas[:40]) + (f' y {len(pocas) - 40} más' if len(pocas) > 40 else "") + "</div>")
    out.append(f'<div class="ra-n">«Rentable por poco»: gana, pero menos de lo que puede moverse por suerte con esos {varios}.</div>')
    return "".join(out)


def _mercados(cuentas):
    """Los mercados que hay, los de más partidos primero."""
    n = {}
    for (tabla, _), c in cuentas.items():
        n[tabla] = max(n.get(tabla, 0), c["n"])
    return sorted(n, key=lambda t: (t in _SIN_CUOTA, -n[t]))


@fp._fragmento
def _vista(hoy):
    """Los controles y las listas. En un fragmento: elegir otra cuenta, otro mercado u otro orden no vuelve a dibujar la página."""
    datos = st.radio("Qué se cuenta", (EQUIPOS, TODOS, PICKS), horizontal=True, key="fut_ml_datos")
    if datos == EQUIPOS:
        try:
            freq.vista(hoy)
        except Exception:  # noqa: BLE001
            log.exception("mejores líneas: no se pudo armar el registro por equipos")
            st.warning("No se pudo armar el registro por equipos. Prueba de nuevo en un momento.")
        return
    picks = datos == PICKS
    c_mercado, c_orden, _ = st.columns([1.3, 1.1, 1.6], vertical_alignment="bottom")
    try:
        if picks:
            with st.spinner("Contando los picks de la app…"):
                freg.resolver_y_guardar(freg.cargar())      # los jugadores que faltan por resolver
                cuentas, total, desde = cuenta_picks(hoy)
        else:
            cuentas, total, desde = cuenta_todos(hoy)
        mercados = ["Todos", *_mercados(cuentas)]
        mercado = c_mercado.selectbox("Mercado", mercados, key=f"fut_ml_mercado_{int(picks)}")
        orden = c_orden.selectbox("Ordenar por", _ORDENES, key="fut_ml_orden")
        listas = html(cuentas, total, desde, picks, None if mercado == "Todos" else mercado, orden)
    except Exception:  # noqa: BLE001
        log.exception("mejores líneas: no se pudo armar la carpeta")
        st.warning("No se pudo armar «Mejores líneas». Prueba de nuevo en un momento.")
        return
    if listas:
        # cada lista, en su propio bloque: si no, al cambiar de cuenta quedaba abierta la fila del mismo puesto
        with st.container(key=f"fut_ml_lista_{int(picks)}_{mercados.index(mercado)}_{_ORDENES.index(orden)}"):
            st.markdown(listas, unsafe_allow_html=True)
    else:
        st.info("Todavía no hay partidos terminados con cuotas guardadas. Se guardan solos cada vez que abres «Hoy» o «Mañana».")


def panel():
    """«📁 Mejores líneas», la tercera pestaña del Historial de fútbol."""
    dias, hoy = freg.dias_lineas(), f"{fp._hoy():%Y-%m-%d}"
    with st.spinner("Buscando los resultados…"):
        for d in [x for x in dias if x <= hoy][:fp._DIAS_RESULTADOS]:      # los que terminaron después de la última visita
            fp._con_resultados(d)
    st.markdown(f"<style>{CSS}{freq.CSS}</style>", unsafe_allow_html=True)      # aparte: la página oculta los bloques que llevan estilos
    _vista(hoy)
