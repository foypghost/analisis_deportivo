"""Fútbol · «Mejores líneas»: la carpeta del Historial que dice, con todos los partidos guardados, cuántas veces acierta cada línea y si es
rentable o no (18 dic 2026, a pedido del usuario: «la línea de doble oportunidad local, cuántas veces acierta y si es rentable»).

Dos cuentas, a elegir arriba:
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
from html import escape as _e

import pandas as pd
import streamlit as st

import football_analisis as fa
import football_modelo as fm
import football_proximos as fp
import football_registro as freg

log = logging.getLogger(__name__)

_MIN = 20                # con menos partidos una línea no entra en la lista (5 de 5 no dice nada): va al final, aparte
_A_LA_VISTA = 10         # filas de cada lista; las demás, detrás de «Ver las otras…»
_MIN_EN_LIGA = 8         # partidos de una liga para nombrarla en «Las ligas donde mejor va»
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
TODOS, PICKS = "Todos los partidos", "Picks de la app"
_ORDENES = ("Más rentables", "Más aciertos")

CSS = """
.lg.ml .lg-r summary{grid-template-columns:28px minmax(210px,1.8fr) minmax(90px,1fr) 56px 128px 10px}
.ml-v{justify-self:end;display:flex;flex-direction:column;align-items:flex-end;gap:2px;font-size:.74rem;color:#5c6c63;white-space:nowrap}
.ml-v small{font-size:.8rem;font-weight:700;color:#33443b}
.ml-v b{padding:3px 9px;border-radius:99px;font-size:.74rem;font-weight:800}
.ml-v.si b{background:#12684a;color:#fff}.ml-v.poco b{background:#e3f2ea;color:#12684a}.ml-v.no b{background:#fbe9e6;color:#b42318}
.ml-t{flex-basis:100%;margin:0 0 4px;max-width:78ch;font-size:.84rem;line-height:1.5;color:#33443b}
.lg-m.no{border-color:#f0d0ca;background:#fdf6f4}.lg-m.no b{color:#b42318}
.ml-o>summary{width:max-content;max-width:100%;margin:2px 0 8px;padding:8px 14px;border:1px solid #cfdcd5;border-radius:99px;background:#fff;color:#12684a;
  font-family:'Inter',system-ui,sans-serif;font-size:.82rem;font-weight:700;cursor:pointer;list-style:none}
.ml-o>summary::-webkit-details-marker{display:none}.ml-o>summary:hover{border-color:#7fb39a}
.ml-o>summary:focus-visible{outline:2px solid #1c8a63;outline-offset:2px}
.ml-o[open]>summary{color:#5c6c63}
.cr-sec.ml-s{margin-top:26px}
@container (max-width:600px){.lg.ml .lg-r summary{grid-template-columns:26px minmax(0,1fr) auto}
  .ml-v{grid-area:u}.lg.ml .lg-l b{white-space:normal;line-height:1.25}.lg.ml .lg-l small{white-space:normal}}
"""


# ---------------------------------------------------------------------------
# Las líneas de un partido terminado
# ---------------------------------------------------------------------------
def _est(p):
    """La cuota estimada de algo con esa probabilidad, como en los recuadros (fa._COMISION)."""
    return max(1 / (max(p, 0.01) * fa._COMISION), _CUOTA_PISO)


def _mas_menos(tabla, texto, n, x, p_mas, reales=None):
    """«Más de x» y «Menos de x» de algo que acabó en `n`. `reales`: (cuota del más, cuota del menos) de la casa, si se saben."""
    mas, menos = reales or (_est(p_mas), _est(1 - p_mas))
    return [(tabla, t[0].upper() + t[1:], ok, c) for t, ok, c in ((texto.format(f"más de {x:g}"), n > x, mas), (texto.format(f"menos de {x:g}"), n < x, menos))]


def lineas_partido(d):
    """[(mercado, línea, acertó, cuota)] de un partido guardado que ya terminó. Las que no tienen con qué medirse no salen: resultado y goles
    necesitan las cuotas de ESPN; los conteos, el pronóstico y el dato. El empate no válido no cuenta si empatan (se devuelve)."""
    fin, cuotas, out = d.get("fin") or {}, d.get("cuotas") or {}, []
    if not fin.get("p90"):
        return out
    a, b = fin["p90"]
    casas = fa._ml_sin_margen(cuotas)
    if casas:
        ml, r = cuotas["ml"], fa._resultados_de(*casas)
        out += [("Ganador", "Gana el local", a > b, ml["local"]), ("Ganador", "Empate", a == b, ml["empate"]), ("Ganador", "Gana la visita", b > a, ml["visita"]),
                ("Doble oportunidad", "Local o empate (1X)", a >= b, _est(r["1X"])), ("Doble oportunidad", "Visita o empate (X2)", b >= a, _est(r["X2"])),
                ("Doble oportunidad", "Sin empate (12)", a != b, _est(r["12"]))]
        if a != b:
            out += [("Empate no válido", "Gana el local", a > b, _est(r["L"])), ("Empate no válido", "Gana la visita", b > a, _est(r["V"]))]
    total = fa._total_mercado(d.get("linea"), cuotas)
    margen = fa._margen_mercado(total, cuotas) if total else None
    if margen is not None:
        ll, lv = max((total + margen) / 2, 0.15), max((total - margen) / 2, 0.15)      # goles que esperan las casas de cada uno
        m = fa._matriz(ll, lv)
        for x in _GOLES:
            out += _mas_menos("Goles", "{} goles", a + b, x, fa._p_mas(m, x), (cuotas["over"], cuotas["under"]) if x == d["linea"] else None)
        ambos = fa._suma(m, lambda i, j: i > 0 and j > 0)
        out += [("Ambos anotan", "Ambos anotan: Sí", a > 0 and b > 0, _est(ambos)), ("Ambos anotan", "Ambos anotan: No", not (a > 0 and b > 0), _est(1 - ambos))]
        for quien, n, local in (("Local", a, True), ("Visita", b, False)):
            for x in _GOLES_EQ:
                out += _mas_menos("Goles de un equipo", quien + " con {} goles", n, x, fa._p_equipo(m, x, local))
        if "min" in fin:      # minutos de los goles: 45'+2' cuenta como 45
            s = fm._PRIMER_TIEMPO["goles"]
            m1 = fa._matriz(ll * s, lv * s)
            for x in _GOLES_1T:
                out += _mas_menos("Goles del 1.er tiempo", "{} goles al descanso", sum(t <= 45 for t in fin["min"]), x, fa._p_mas(m1, x))
    for k, tabla, varios, lineas in _CONTEOS:
        esperado = ((d.get("m") or {}).get(k) or {}).get("esperado")
        if esperado and fin.get(k) is not None:
            for x in lineas:
                out += _mas_menos(tabla, "{} " + varios, fin[k], x, fm.prob_mas(k, esperado, x))
    return out


# ---------------------------------------------------------------------------
# La cuenta: {(mercado, línea): {n, b, u, v, ligas, bandas, ult}}. n veces, b aciertos, u unidades ganadas apostando 1 cada vez, v lo que esa
# ganancia puede moverse por suerte (varianza con la cuota justa: cuota − 1 por apuesta).
# ---------------------------------------------------------------------------
_N_ULT = 5


def _banda(cuota):
    """0: paga menos que el rango de los picks, 1: dentro, 2: más."""
    c = round(cuota, 2)
    return 0 if c < fa._CUOTA_MIN else 1 if c <= fa._CUOTA_MAX else 2


def _sumar(caja, clave, b, n, u):
    t = caja.setdefault(clave, [0, 0, 0.0])
    t[0] += b
    t[1] += n
    t[2] += u


def contar(jugadas):
    """La cuenta de cada línea. `jugadas`: dicts con tabla, linea, ok, cuota, liga, hora y partido, de la más vieja a la más nueva."""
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
        c["ult"] = [*c["ult"], (j["hora"], ok, j["partido"])][-_N_ULT:]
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
            jugadas += [{**base, "tabla": t, "linea": x, "ok": ok, "cuota": c} for t, x, ok, c in ls]
    return contar(sorted(jugadas, key=lambda j: pd.Timestamp(j["hora"]))), partidos


@st.cache_data(max_entries=4, show_spinner=False)
def _todos(versiones):
    """(cuenta de todos los días, partidos, primer día con alguno). `versiones`: ((día, versión), …) del más viejo al más nuevo."""
    dias = [(d, *_dia(d, v)) for d, v in versiones]
    return juntar(c for _, c, _ in dias), sum(n for _, _, n in dias), next((d for d, _, n in dias if n), None)


def cuenta_todos(hoy):
    """_todos() con lo guardado hasta `hoy`. Un día cuyo archivo no cambió no se vuelve a leer del disco."""
    minuto = int(time.time() // 60)      # sin saber cuándo se escribió el archivo, se rehace como mucho una vez por minuto
    return _todos(tuple((d, fp._version_lineas(d) or ("min", minuto)) for d in sorted(freg.dias_lineas()) if d <= hoy))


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


def _pastillas(titulo, filas):
    """Una tira de «rótulo · aciertos de veces · unidades», en verde lo que gana."""
    if not filas:
        return ""
    return (f'<span class="lg-dt">{titulo}</span>'
            + "".join(f'<span class="lg-m {"si" if u > 0 else "no"}">{_e(rot)}<b>{b} de {n}, {_u(u)} u</b></span>' for rot, (b, n, u) in filas))


def _detalle(c, varios):
    """Lo que sale al tocar una línea: qué habría pasado apostándola siempre, según lo que paga, sus mejores ligas y los últimos partidos."""
    n, u, pide = c["n"], c["u"], _pide(c)
    frase = (f'Apostando 1 a cada uno de los {n} {varios} habrías {"ganado" if u > 0 else "perdido"} {abs(u):.1f}: '
             f'de cada 100 apostados vuelven {100 * (1 + u / n):.1f}.')
    if pide:
        frase += f' Acierta el {_tasa(c):.1%} y, con lo que paga, hace falta el {pide:.1%} para no perder.'
    if abs(u) < math.sqrt(c["v"]):
        frase += " La diferencia es pequeña para estos partidos: todavía puede ser suerte."
    rotulos = (f"Menos de {fa._CUOTA_MIN:.2f}", f"De {fa._CUOTA_MIN:.2f} a {fa._CUOTA_MAX:.2f}", f"Más de {fa._CUOTA_MAX:.2f}")
    bandas = [(rotulos[k], c["bandas"][k]) for k in sorted(c["bandas"])]
    ligas = sorted(((fp._nombre_corto(liga), t) for liga, t in c["ligas"].items() if liga and t[1] >= _MIN_EN_LIGA and t[2] > 0), key=lambda x: -x[1][2])[:5]
    ultimos = "".join(f'<span class="lg-m {"si" if ok else "no"}">{"✓" if ok else "✗"} {_e(partido)}</span>' for _, ok, partido in reversed(c["ult"]))
    return (f'<div class="lg-d"><div class="ml-t">{frase}</div>' + (_pastillas("Según lo que paga", bandas) if len(bandas) > 1 else "")
            + _pastillas("Las ligas donde mejor va", ligas) + f'<span class="lg-dt">Los últimos {varios}</span>{ultimos}</div>')


def _fila(i, clave, c, varios):
    clase, texto = veredicto(c)
    tasa, pide = _tasa(c), _pide(c)
    raya = f'<u style="left:{pide * 100:.1f}%" title="Hace falta un {pide:.1%} para no perder"></u>' if pide else ""
    paga = f", paga {1 / pide:.2f}" if pide else ""
    return (f'<details class="lg-r{" top" if clase == "si" else ""}"><summary><span class="lg-n">{i + 1}</span>'
            f'<span class="lg-l"><span><b>{_e(nombre(clave))}</b><small>{c["b"]} de {c["n"]} {varios}{paga}</small></span></span>'
            f'<span class="lg-bar" role="img" aria-label="{tasa:.0%} de acierto"><i class="{"no" if clase == "no" else "si"}" style="width:{tasa * 100:.1f}%"></i>{raya}</span>'
            f'<span class="lg-p">{tasa:.0%}</span><span class="ml-v {clase}"><b>{texto}</b><small>{_u(c["u"])} u</small></span></summary>'
            f'{_detalle(c, varios)}</details>')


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
        secciones = [("Cómo va cada pick de la app", "Solo las veces que la app la recomendó, con su cuota estimada.", bien)]
    else:
        secciones = [("Resultado y goles", "Con las cuotas de la casa que publica ESPN; las que no trae, como la doble oportunidad, se deducen de ellas.", {k: c for k, c in bien.items() if k[0] not in _SIN_CUOTA}),
                     ("Córners, tarjetas y remates", "ESPN no da sus cuotas: se usa la que saldría del pronóstico de la app. Antes de apostar, compárala con la de tu casa.",
                      {k: c for k, c in bien.items() if k[0] in _SIN_CUOTA})]
    secciones = [s for s in secciones if s[2]]
    out = []
    for i, (titulo, nota, grupo) in enumerate(secciones):
        ganan = sum(c["u"] > 0 for c in grupo.values())
        mejor, c = max(grupo.items(), key=lambda x: x[1]["u"])
        resumen = (f'{nota} {fp._pl(ganan, "línea rentable", "líneas rentables")} de {len(grupo)}. '
                   f'La que más deja: {nombre(mejor)}, {c["b"]} de {c["n"]} ({_tasa(c):.0%}) y {_u(c["u"])} u.')
        out.append(f'<div class="cr-sec{" ml-s" if i else ""}"><div class="cr-sec-t">{titulo}</div><div class="cr-sec-s">{_e(resumen)}</div></div>'
                   + _lista(grupo, orden, varios, len(grupo) if mercado else _A_LA_VISTA))
    if pocas:
        out.append(f'<div class="lg-pocas"><b>Con menos de {_MIN} {varios} todavía:</b> '
                   + ", ".join(f'{_e(nombre(k))} ({c["b"]} de {c["n"]})' for k, c in pocas[:40]) + (f' y {len(pocas) - 40} más' if len(pocas) > 40 else "") + "</div>")
    cuantos = f'{total} {varios} con resultado{"" if picks else " y cuota"}' + (f" desde el {_fecha(desde)}" if desde else "")
    out.append(f'<div class="ra-n">Cuenta {cuantos}. «u» es lo que se habría ganado apostando 1 cada vez; «paga» es la cuota media de las que acertaron, y la raya '
               "de cada barra, el acierto que hace falta para no perder. «Rentable por poco»: gana, pero menos de lo que puede moverse por suerte con esos "
               f"{varios}. Toca una línea para ver el detalle.</div>")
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
    c_datos, c_mercado, c_orden = st.columns([2.2, 1.3, 1.1], vertical_alignment="bottom")
    datos = c_datos.radio("Qué se cuenta", (TODOS, PICKS), horizontal=True, key="fut_ml_datos")
    picks = datos == PICKS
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
    if not dias:
        st.info("Todavía no hay líneas guardadas. Se guardan solas cada vez que abres «Hoy» o «Mañana».")
        return
    with st.spinner("Buscando los resultados…"):
        for d in [x for x in dias if x <= hoy][:fp._DIAS_RESULTADOS]:      # los que terminaron después de la última visita
            fp._con_resultados(d)
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)      # aparte: la página oculta los bloques que llevan estilos
    _vista(hoy)
