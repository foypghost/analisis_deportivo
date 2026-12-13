"""Ficha de un jugador de fútbol: la misma tarjeta de línea y tendencia de la NBA (ficha_linea.render) con estadísticas de fútbol.

Uso (en football_lineas._seccion_jugador):  ficha(mundo, jug)
"""
import contextlib
from html import escape as _e
from statistics import mean

import pandas as pd
import streamlit as st

import ficha_linea
import football_lineas as fl
import football_modelo as fm
import football_proximos as fp
import football_recientes as fr
import football_rostros as rostros

# estadística del selector -> (dato de cada partido, nombre completo)
_STATS = {"Tiros": ("tiros", "Tiros"), "A puerta": ("tp", "Tiros a puerta"), "Goles": ("goles", "Goles"), "Asist.": ("asist", "Asistencias"),
          "G+A": ("ga", "Goles + asistencias"), "Paradas": ("paradas", "Paradas"), "Goles rec.": ("goles_rec", "Goles recibidos"),
          "Faltas": ("faltas", "Faltas cometidas"), "Recibidas": ("faltas_rec", "Faltas recibidas"), "Tarjetas": ("tarjetas", "Tarjetas"),
          "Offside": ("fuera_juego", "Fueras de juego")}
_PORTERIA, _ATAQUE = ("Paradas", "Goles rec."), ("Tiros", "A puerta", "Goles", "Asist.", "G+A")
_JUEGO = ("Faltas", "Recibidas", "Tarjetas", "Offside")
_PUESTOS = {"Portero": "Porteros", "Defensa": "Defensas", "Mediocampista": "Mediocampistas", "Delantero": "Delanteros", "": "Sin posición"}
# lo que se lee en el recuadro de cada barra: (nombre, dato, color). Los que llevan color son las partes de la estadística elegida
_TIROS, _PUERTA, _GOLES, _PASES = (("Tiros", "tiros", ""), ("A puerta", "tp", ""), ("Goles", "goles", ""), ("Pases para tiro", "pases", ""))
_AREA, _ARCO = (("Dentro del área", "area", ""), ("De cabeza", "cabeza", "")), ("Tiros a su arco", "arco", "")
_FALTAS = {"Faltas": "Faltas cometidas", "Recibidas": "Faltas recibidas", "Tarjetas": "Tarjetas", "Offside": "Fueras de juego"}
_TABLAS = {"Tiros": (("A puerta", "tp", "d2"), ("Fuera", "fuera", "d3"), ("Bloqueados", "bloq", "tl"), *_AREA, _GOLES, _PASES),
           "A puerta": (_TIROS, *_AREA, _GOLES, _PASES), "Goles": (_TIROS, _PUERTA, *_AREA, _PASES), "Asist.": (_PASES, _TIROS, _PUERTA, _GOLES),
           "G+A": (("Goles", "goles", "d2"), ("Asistencias", "asist", "d3"), _TIROS, _PUERTA, _PASES),
           "Paradas": (_ARCO, ("Goles recibidos", "goles_rec", "")), "Goles rec.": (_ARCO, ("Paradas", "paradas", "")),
           **{s: tuple((n, _STATS[x][0], "") for x, n in _FALTAS.items() if x != s) for s in _FALTAS}}
_TIEMPOS, _EN_TIEMPO = ("Ambos", "1.º", "2.º"), ("1.er tiempo", "2.º tiempo")
_SUMAN, _CAMBIO = ("Tiros", "A puerta", "Goles", "Asist.", "G+A", "Faltas", "Tarjetas"), ("Suma su cambio", "Solo lo suyo")
_SIM = "según la app: lo que suele hacer de titular, su puesto, la sede y el próximo rival si juega hoy o mañana. No cuenta a su cambio."

_CSS = """<style>
/* los retratos son cuadrados y con la cara más grande que las fotos de la NBA: aquí se ve entera y se desvanecen solo los hombros */
.fl .fl-foto:is([src*="player-portraits"],[src^="data:image/webp"]){top:4px;right:6px;height:176px;opacity:1;--m:linear-gradient(90deg,transparent,#000 14%,#000 86%,transparent),linear-gradient(180deg,#000 74%,transparent 95%);-webkit-mask-image:var(--m) !important;mask-image:var(--m) !important}
.fl:has([src*="player-portraits"],[src^="data:image/webp"]) :is(.fl-nombre,.fl-ctx){padding-right:196px}
@media(min-width:641px){.fl:has([src*="player-portraits"],[src^="data:image/webp"]) .fl-fila{margin-top:100px !important}}
@media(max-width:640px){.fl .fl-foto:is([src*="player-portraits"],[src^="data:image/webp"]){top:8px;right:-10px;height:104px}.fl:has([src*="player-portraits"],[src^="data:image/webp"]) :is(.fl-nombre,.fl-ctx){padding-right:92px}}
.fl .fl-b .tt:has(.tt-d,.tt-t){width:218px}
.fl .tt .tt-m small{letter-spacing:.02em}.fl .tt .tt-m b{font-size:.95rem}
.fl .tt .tt-p.tt-t{gap:2px;margin-top:.4rem;padding-top:.35rem}.fl .tt .tt-p.tt-t div{grid-template-columns:8px 1fr 1rem 1rem 1.8rem;column-gap:7px}.fl .tt .tt-p.tt-t em{text-align:right}
.fl .tt .tt-p.tt-t .cab :is(em,b){font-size:.6rem;font-weight:700;color:rgba(255,255,255,.5)}
.fl .tt .tt-p.tt-t [class^="d3"]+[class^="tl"]{margin-bottom:4px}
.fl .rl{position:absolute;inset:0 0 auto;border-radius:inherit;background:repeating-linear-gradient(-45deg,rgba(255,255,255,.34) 0 3px,transparent 3px 7px)}
.fl .fl-res-nota .rl{position:static;display:inline-block;width:11px;height:11px;border-radius:3px;vertical-align:-1px;background-color:rgba(255,255,255,.16)}
.fl .tt .tt-q.tt-d{grid-template-columns:repeat(3,1fr);margin-top:.55rem}
.fl .tt .tt-d small{letter-spacing:.02em}.fl .tt .tt-d .cero b{color:rgba(255,255,255,.38)}
[class*="st-key-ff_plg"]{display:grid !important;grid-template-columns:repeat(auto-fill,minmax(104px,1fr));gap:18px 10px !important;margin:6px 0 14px}
[class*="st-key-ff_plg"] > *{width:auto !important}[class*="st-key-ff_plg"] [data-testid="stMarkdownContainer"]{margin-bottom:0 !important}
[class*="st-key-ff_plg"] > :first-child{grid-column:1/-1}
.pl-g{padding-bottom:8px;border-bottom:1px solid #d5e2db;font:700 1rem/1.3 'Inter',system-ui,sans-serif;color:#12684a}
[class*="st-key-ff_pl_c"]{position:relative;gap:0 !important}
.pl{display:flex;flex-direction:column;align-items:center;gap:8px;text-align:center;font:600 .82rem/1.25 'Inter',system-ui,sans-serif;color:#14241c}
.pl .ro{width:72px;height:72px}
[class*="st-key-ff_pl_c"]:hover .ro,[class*="st-key-ff_pl_c"]:has(button:focus-visible) .ro{box-shadow:0 0 0 3px #12684a}
[class*="st-key-ff_pl_b"]{position:absolute !important;inset:0;width:100% !important;height:100% !important}
[class*="st-key-ff_pl_b"] :is(.stButton,button){width:100% !important;height:100% !important;min-height:0 !important}
[class*="st-key-ff_pl_b"] button{opacity:0 !important;cursor:pointer;transform:none !important}
/* ---- dentro de la tarjeta del buscador (.st-key-ff_jug_todo, football_buscador._CSS): la ficha y su esqueleto sin caja propia ---- */
.st-key-ff_jug_todo [class*="st-key-ff_j"][class*="_caja"]{margin:0;padding:20px 0 0;overflow:visible;border:0;border-radius:0;background:none;box-shadow:none}
.st-key-ff_jug_todo [class*="st-key-ff_j"][class*="_caja"]::before{content:none}
.st-key-ff_jug_todo .fl-sk{margin:0;padding:20px 0 0;border:0;border-radius:0;background:none;box-shadow:none}
.st-key-ff_jug_todo [data-testid="stCaptionContainer"]{margin-top:10px;color:rgba(226,232,255,.5) !important}
/* controles: opciones en «botonera» que llena su recuadro (sin el circulito, que en esta versión de Streamlit va junto al texto) */
.st-key-ff_jug_todo [data-testid="stElementContainer"]:has([data-testid="stRadio"]),.st-key-ff_jug_todo [data-testid="stRadio"],
  .st-key-ff_jug_todo [data-testid="stRadio"] [role="radiogroup"]{width:100% !important}
.st-key-ff_jug_todo [data-testid="stRadio"] [role="radiogroup"]{display:flex !important;flex-wrap:wrap}
.st-key-ff_jug_todo [data-testid="stRadio"] [role="radiogroup"]>*{flex:1 1 auto}
.st-key-ff_jug_todo.st-key-ff_jug_todo.st-key-ff_jug_todo [data-testid="stRadio"] [role="radiogroup"] label{flex:1 1 auto;justify-content:center;padding:0 .55rem !important}
.st-key-ff_jug_todo [data-testid="stRadio"] [role="radiogroup"]>:not(label) label{width:100%;box-sizing:border-box}
.st-key-ff_jug_todo [data-testid="stRadio"] [role="radiogroup"] label :is(div,span):not([data-testid="stMarkdownContainer"]):not(:has([data-testid="stMarkdownContainer"],input)):not([data-testid="stMarkdownContainer"] *){display:none !important}
/* línea: sin las flechitas propias del campo (ya están «−» y «+» al lado), y todo de la misma altura */
.st-key-ff_jug_todo [data-testid="stNumberInput"] :is([data-testid="stNumberInputStepDown"],[data-testid="stNumberInputStepUp"]){display:none !important}
.st-key-ff_jug_todo [data-testid="stNumberInputContainer"]{box-sizing:border-box;min-height:42px}
.st-key-ff_jug_todo.st-key-ff_jug_todo [class*="_linea_"]:is([class*="_menos"],[class*="_mas"]){margin-bottom:0}
.st-key-ff_jug_todo.st-key-ff_jug_todo.st-key-ff_jug_todo [class*="_linea_"]:is([class*="_menos"],[class*="_mas"]) button{min-height:42px !important;height:42px;padding:0 !important}
/* campo y botones de la línea siempre en una fila (en el celular Streamlit los apilaba uno sobre otro) */
.st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] [class*="_linea_"][class*="_menos"]):not(:has([class*="_lado"])){flex-wrap:nowrap !important}
.st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] [class*="_linea_"][class*="_menos"]):not(:has([class*="_lado"]))>[data-testid="stColumn"]{
  flex:1 1 0 !important;width:auto !important;min-width:0 !important}
.st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] [class*="_linea_"][class*="_menos"]):not(:has([class*="_lado"]))>[data-testid="stColumn"]:first-child{flex-grow:2.2 !important}
/* los botones con ayuda van dentro de dos capas de 20 px de alto: sin esto el botón se sale por abajo y queda desalineado */
.st-key-ff_jug_todo [class*="st-key-ff_j"]:is([class*="_menos"],[class*="_mas"],[class*="_ig"]) :is(.stTooltipIcon,.stTooltipHoverTarget){height:auto !important;width:100%}
/* selectores (sede, rol, resultado, si lo cambian) y botón «Historia»: el mismo cristal oscuro que la cuota */
.st-key-ff_jug_todo [data-testid="stSelectbox"]>div:last-child{box-sizing:border-box;min-height:42px;border:1px solid rgba(255,255,255,.22) !important;
  border-radius:14px !important;background:rgba(255,255,255,.04) !important;transition:border-color .2s ease,box-shadow .2s ease}
.st-key-ff_jug_todo [data-testid="stSelectbox"]>div:last-child *{border:0 !important;background:transparent !important;box-shadow:none !important;outline:0 !important}
.st-key-ff_jug_todo [data-testid="stSelectbox"]>div:last-child :is(input,div,span){min-height:0;color:#eef0ff !important;-webkit-text-fill-color:#eef0ff !important;font-weight:600}
.st-key-ff_jug_todo [data-testid="stSelectbox"]>div:last-child svg{fill:rgba(255,255,255,.7) !important;color:rgba(255,255,255,.7) !important}
.st-key-ff_jug_todo [data-testid="stSelectbox"]>div:last-child:hover{border-color:rgba(165,180,252,.65) !important}
.st-key-ff_jug_todo [data-testid="stSelectbox"]>div:last-child:focus-within{border-color:#a5b4fc !important;box-shadow:0 0 0 3px rgba(165,180,252,.28),0 0 18px rgba(139,92,246,.35)}
.st-key-ff_jug_todo [class*="st-key-ff_j"][class*="_ig"] button{min-height:42px;border:1px solid rgba(255,255,255,.22) !important;border-radius:14px !important;
  background:rgba(255,255,255,.04) !important;box-shadow:none !important;transform:none !important;transition:border-color .2s ease,background .2s ease}
.st-key-ff_jug_todo [class*="st-key-ff_j"][class*="_ig"] button *{color:#eef0ff !important;-webkit-text-fill-color:#eef0ff !important;font-weight:700 !important}
.st-key-ff_jug_todo [class*="st-key-ff_j"][class*="_ig"] button:hover{border-color:rgba(165,180,252,.65) !important;background:rgba(255,255,255,.08) !important}
/* tarjeta angosta (se mide la tarjeta, no la pantalla: con o sin barra lateral): lado, línea, cuota, historia y los filtros de a dos
   por fila; más angosta todavía, cada grupo de opciones a lo ancho. Los huecos vacíos no ocupan lugar. */
@container ffjug (max-width:720px){
  .st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] :is([class*="_lado"],[class*="_f_"])){flex-flow:row wrap !important;gap:.75rem !important}
  .st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] :is([class*="_lado"],[class*="_f_"]))>[data-testid="stColumn"]{
    flex:1 1 calc(50% - .375rem) !important;width:calc(50% - .375rem) !important;min-width:calc(50% - .375rem) !important}
  .st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] :is([class*="_lado"],[class*="_f_"]))
    >[data-testid="stColumn"]:not(:has([data-testid="stElementContainer"])){display:none}}
@container ffjug (max-width:620px){
  .st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] :is([class*="_stat_"],[class*="_vent"])){flex-flow:row wrap !important;gap:.75rem !important}
  .st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] :is([class*="_stat_"],[class*="_vent"]))>[data-testid="stColumn"]{
    flex:1 1 100% !important;width:100% !important;min-width:100% !important}
  .st-key-ff_jug_todo [data-testid="stHorizontalBlock"]:has(>[data-testid="stColumn"] :is([class*="_stat_"],[class*="_vent"]))
    >[data-testid="stColumn"]:not(:has([data-testid="stElementContainer"])){display:none}
  .st-key-ff_jug_todo.st-key-ff_jug_todo.st-key-ff_jug_todo [data-testid="stRadio"] [role="radiogroup"] label{padding:0 .4rem !important}
  .st-key-ff_jug_todo.st-key-ff_jug_todo.st-key-ff_jug_todo [data-testid="stRadio"] [role="radiogroup"] label p{font-size:.76rem !important}
  .st-key-ff_jug_todo [data-testid="stSelectbox"]>div:last-child :is(input,div,span){font-size:.84rem !important}
  .st-key-ff_jug_todo [data-testid="stSelectbox"]>div:last-child input{padding-right:0 !important}}
</style>"""


def _partidos(df, jid):
    """Los partidos del jugador, del más antiguo al más reciente, sin los que ESPN publicó sin estadísticas."""
    suyo = df[df.propio]
    tiros = suyo.groupby("evento").tiros.sum()
    if tiros.any():
        suyo = suyo[suyo.evento.isin(tiros[tiros > 0].index)]
    d = suyo[suyo.jid.astype(str) == jid].sort_values("fecha")
    return d, suyo


def _mitades(r):
    """({dato: [1.er tiempo, 2.º tiempo]}, [minutos jugados en cada uno]) de un partido. Sin minutos conocidos, (None, None)."""
    t = dict(r.tiempos)
    for suma, a, b in (("ga", "goles", "asist"), ("arco", "paradas", "goles_rec")):
        if a in t and b in t:
            t[suma] = [x + y for x, y in zip(t[a], t[b])]
    if pd.isna(r.minutos):
        return t, (None, None)
    primero = max(int(min(45, r.entra + r.minutos) - min(45, r.entra)), 0)
    return t, (primero, int(r.minutos) - primero)


def _un_tiempo(d, stats, k):
    """{estadística: [(posición del partido en `d`, lo que hizo, minutos)]} contando solo el tiempo `k` (0 o 1). Sin los partidos en que no
    jugó ese tiempo ni los que ESPN no separa."""
    partidos = [_mitades(r) for r in d.itertuples()]
    pide = {"Goles": "ga", "Asist.": "ga"}      # los mismos partidos que «G+A», cuya barra se parte en goles y asistencias
    filas = {s: [(i, t[_STATS[s][0]][k], m[k]) for i, (t, m) in enumerate(partidos) if pide.get(s, _STATS[s][0]) in t and m[k] != 0] for s in stats}
    return {s: f for s, f in filas.items() if f}


def _por_tiempos(r, stats):
    """(cuadros de cada tiempo, tabla) de cada estadística en un partido. Vacíos si ESPN no lo narró."""
    (t, minutos), cuadros, tablas = _mitades(r), {}, {}
    jugo = ["" if m is None else f"en {m} min" if m else "no jugó" for m in minutos]
    for s in stats if t else ():
        dato = _STATS[s][0]
        if dato in t:
            cuadros[s] = list(zip(_EN_TIEMPO, t[dato], jugo))
        tablas[s] = [(n, c, *t.get(d, ("–", "–")), getattr(r, d) if hasattr(r, d) else sum(t[d])) for n, d, c in _TABLAS[s]
                     if (d in t or hasattr(r, d)) and (d != "cabeza" or sum(t[d]))]
    return cuadros, tablas


def _descansos(team_id, d):
    """{partido: días de descanso con que llegó el equipo}, contando todas las competiciones. Sin los parones de más de dos semanas."""
    dias = [e["fecha"].normalize() for e in fr.jugados(team_id, pd.Timestamp.now(tz="UTC")) or []]
    previo = {r.evento: max((x for x in dias if x < r.fecha.normalize()), default=None) for r in d.itertuples() if pd.notna(r.fecha)}
    libres = {ev: (f - previo[ev]).days - 1 for ev, f in zip(d.evento, d.fecha.dt.normalize()) if previo.get(ev) is not None}
    return {ev: n for ev, n in libres.items() if n <= 14}


def _con_cambio(s, valor, cambio, k):
    """Lo que hizo el jugador más lo que hizo quien entró por él (None si no lo cambiaron), en el partido o solo en el tiempo `k`.
    Así paga bet365 con «Suplente+», y solo en las estadísticas de _SUMAN."""
    if cambio is None or s not in _SUMAN:
        return valor
    dato = _STATS[s][0]
    return valor + (getattr(cambio, dato) if k < 0 else _mitades(cambio)[0].get(dato, (0, 0))[k])


def _datos_cambio(c, k):
    """Lo que hizo quien entró por el jugador en cada estadística de _SUMAN (en el partido, o solo en el tiempo `k`). {} si no lo cambiaron.
    Así el recuadro de cada barra dice si con su cambio la línea se ganaba, aunque el filtro esté en «Solo lo suyo»."""
    return {} if c is None else {s: _con_cambio(s, 0, c, k) for s in _SUMAN}


def _detalle(r, stats, equipo, descansos, rojas):
    """Lo que se ve al pasar por una barra, y los datos con que se filtran los partidos. `equipo`: lo que hizo todo su equipo en cada uno;
    `rojas`: {(partido, es de su equipo): minuto de la primera expulsión}."""
    total = equipo.loc[r.evento]
    det = {"rival": r.opp, "sede": "Local" if r.local else "Visita", "fecha": "" if pd.isna(r.fecha) else f"{r.fecha:%Y-%m-%d}",
           "rol": "Titular" if r.titular else "Suplente", "aviso": "Expulsado" if r.rojas else "", "info": [],
           "datos": {s: getattr(r, _STATS[s][0]) for s in stats if s != "G+A"}, "notas": {}}
    det["tiempos"], det["tabla"] = _por_tiempos(r, stats)
    for s in ("Tiros", "A puerta", "Faltas"):
        suyos, todos = getattr(r, _STATS[s][0]), total[_STATS[s][0]]
        det["notas"][s] = f"El {100 * suyos / todos:.0f}% de los {todos:g} de su equipo" if suyos else f"Su equipo hizo {todos:g}"
    if r.evento in descansos:
        n = descansos[r.evento]
        det["info"].append(f"{n} día{'s' if n != 1 else ''} de descanso")
    for propio, quien in ((True, "Su equipo"), (False, "Rival")):
        minuto = rojas.get((r.evento, propio))
        if minuto and minuto < 85 and not (propio and r.rojas):
            det["info"].append(f"{quien} con 10 desde el {minuto:g}'")
    ctx = {"local": bool(r.local), "titular": bool(r.titular), "min": None if pd.isna(r.minutos) else int(r.minutos)}
    if pd.notna(r.gf) and pd.notna(r.gc):
        gano = None if r.gf == r.gc else bool(r.gf > r.gc)
        det.update(gano=gano, resultado=f"{'Empate' if gano is None else 'Victoria' if gano else 'Derrota'} {r.gf:g}–{r.gc:g}")
        ctx.update(gano=gano, empato=gano is None)
    return det, ctx


def _proximo(jug):
    """(próximo partido si es hoy o mañana, cuánto le hacen a ese rival, bajas de los dos). Todo vacío si no hay o ESPN no responde."""
    px = fl._proximos_de(jug["liga"], [{"id": 1, "espn_id": jug["team_id"]}]).get(1)
    if not px:
        return None, {}, {}
    factores, bajas = {}, {}
    try:
        factores = fp._factores_rival(fl._cargar_jugadores(jug["liga"], px["rival_id"])[0])
        for clave, equipo in (("bajas", px["rival_id"]), ("bajas_equipo", jug["team_id"])):
            bajas[clave] = [{**b, "Estado": fp._estado_es(b["Estado"])} for b in fp._bajas_espn(jug["liga"], equipo) if b["jid"] != jug["jid"]]
    except Exception:  # noqa: BLE001 - el rival es un extra: sin él la ficha sale igual
        pass
    return px, factores, bajas


def _simulacion(d, suyo, grupo, factores, casa):
    """Función (estadística, línea, más) -> % de que la cumpla según football_modelo. None en las que el modelo no calcula."""
    tit = d[d.titular]
    ultimos = suyo.drop_duplicates("evento").sort_values("fecha").evento.tail(6)
    fijo = float(ultimos.isin(tit.evento).mean())

    def pct(stat, linea, mas):
        dato = _STATS[stat][0]
        if dato not in fm.STATS_JUGADOR or len(tit) < 5:
            return None
        p = fm.prob_jugador(dato, tit[dato].tolist(), grupo, linea, factores.get(dato, 1.0), casa=casa, fijo=fijo)
        return None if p is None else 100 * (p if mas else 1 - p)
    return pct


def _autoanalisis(series, nombres, nombre, ventana):
    """La mejor línea de cada estadística en los partidos elegidos."""
    filas = []
    for s, v in series.items():
        v = v[-ventana:]
        if len(v) >= 3:
            p = fl._mejor_lado_f(v, [], "linea", max(0.5, fl.fe._medio(mean(v))))
            filas.append((nombres[s], p, round(100 * p["pct"])))
    if not filas:
        st.info("Hacen falta al menos 3 partidos para el autoanálisis.")
        return
    filas.sort(key=lambda f: -f[1]["score"])
    st.markdown(f"**{nombre} cumple {sum(f[2] >= 70 for f in filas)} de {len(filas)} estadísticas con 70% o más**")
    st.markdown('<div class="fa-grid">' + "".join(
        f'<div class="fa-card" style="--d:{i * 70}ms"><div class="fa-mk">{_e(m)}</div><div class="fa-pick">{_e(fl._txt_pick(p))}</div>'
        f'<div class="fa-pct">{pct}%</div><div class="fa-sub">{p["k"]} de {p["n"]} partidos</div><div class="fa-bar"><i style="width:{pct}%"></i></div></div>'
        for i, (m, p, pct) in enumerate(filas[:6])) + "</div>", unsafe_allow_html=True)
    st.caption("La línea de cada estadística es la que deja a su promedio en el límite. Son frecuencias históricas, no una predicción.")


def _elegir(j):
    st.session_state["ff_jug_sel"] = (j["jid"], j["team_id"])


def _plantel(mundo, jug):
    """Las caras de sus compañeros, por posición: al tocar una se abre su ficha."""
    otros = [j for j in mundo if j["team_id"] == jug["team_id"] and j["liga"] == jug["liga"] and j["jid"] != jug["jid"]]
    if not otros or not st.toggle(f"Ver a sus compañeros de {jug['equipo']}", key="ff_plantel_ver"):
        return
    for puesto, titulo in _PUESTOS.items():
        grupo = [j for j in otros if fl.posicion(j["pos"]) == puesto]
        if not grupo:
            continue
        with st.container(key=f"ff_plg{titulo[:3]}"):
            st.markdown(f'<div class="pl-g">{titulo}</div>', unsafe_allow_html=True)
            for j in grupo:
                with st.container(key=f"ff_pl_c{j['jid']}"):
                    st.markdown(f'<div class="pl">{rostros.circulo(j["foto"])}<div>{_e(j["nombre"])}</div></div>', unsafe_allow_html=True)
                    st.button(f"Ver a {j['nombre']}", key=f"ff_pl_b{j['jid']}", on_click=_elegir, args=(j,), use_container_width=True)


def ficha(mundo, jug, tarjeta=None):
    """Dibuja la ficha del jugador elegido en el buscador. `tarjeta`: el contenedor del buscador (football_lineas._seccion_jugador);
    la carga y la ficha van dentro, debajo del buscador, como una sola tarjeta. Los avisos y lo demás quedan fuera, debajo."""
    tarjeta = tarjeta or contextlib.nullcontext()
    st.markdown(fl._AUTO_CSS + "\n" + rostros.CSS + _CSS, unsafe_allow_html=True)
    nombre = jug["nombre"]
    try:
        with tarjeta, ficha_linea.cargando():
            df, diag = fl._cargar_jugadores(jug["liga"], jug["team_id"])
            px, factores, bajas = _proximo(jug)
            foto = rostros.grande(jug["foto"])
    except Exception as ex:  # noqa: BLE001
        st.error(f"No se pudieron cargar las estadísticas de {nombre}: {str(ex)[:300]}")
        return
    d, suyo = _partidos(df, jug["jid"])
    if not len(d):
        st.warning(f"ESPN no trae partidos de {nombre} con {jug['equipo']} en esta liga (puede ser un fichaje reciente o no haber jugado).")
        _plantel(mundo, jug)
        return
    puestos = d.grupo.dropna()
    grupo = puestos.mode().iat[0] if len(puestos) else fl._grupo_pos(jug["pos"])
    principales, juego = (("Portería", _PORTERIA), _JUEGO[:3]) if grupo == "Portero" else (("Ataque", _ATAQUE), _JUEGO)
    # si en todo el equipo una estadística está siempre en cero, es que ESPN no la trae en esa liga
    series = {s: d[_STATS[s][0]].tolist() for s in principales[1] + juego if s == "Tarjetas" or suyo[_STATS[s][0]].any()}
    equipo = suyo.groupby("evento")[["tiros", "tp", "faltas"]].sum()
    rojas = df.assign(expulsado=df.expulsado.astype(float)).groupby(["evento", "propio"]).expulsado.min().dropna().to_dict()
    descansos = _descansos(jug["team_id"], d)
    detalles, contexto = zip(*(_detalle(r, series, equipo, descansos, rojas) for r in d.itertuples()))
    escudos = dict(zip(d.opp_abbr, d.opp_id))
    proximo = None
    if px:
        escudos[px["rival"]] = px["rival_id"]
        proximo = {"rival": px["rival"], "sede": "vs" if px["sede"] == "home" else "@", **bajas,
                   "concede": {s: {"valor": (factores[_STATS[s][0]] - 1) * 100, "rel": True} for s in ("Tiros", "Faltas") if _STATS[s][0] in factores}}

    clave = f"ff_j{jug['jid']}"
    if st.session_state.get("ff_jug_stat") in series:      # al cambiar de jugador sigue la misma estadística
        st.session_state.setdefault(f"{clave}_stat", st.session_state["ff_jug_stat"])
    nombres, rivales = {s: n for s, (_, n) in _STATS.items()}, [(f"{'vs' if r.local else '@'} {r.opp_abbr}", r.opp) for r in d.itertuples()]
    deporte = {"grupos": (principales, ("Faltas y tarjetas", juego)), "simulacion": _SIM, "temporada": f"Últ. {len(d)}", "rejilla": True}
    simulacion = _simulacion(d, suyo, grupo, factores, bool(px) and px["sede"] == "home")
    en_cancha = {(r.evento, str(r.jid)): r for r in suyo.itertuples()}
    cambios = [en_cancha.get((r.evento, r.cambio)) for r in d.itertuples()]
    detalles = [{**det, "cambio": c.jugador if c else "", "cambio_datos": _datos_cambio(c, -1)} for det, c in zip(detalles, cambios)]
    filas, k = {s: [(i, v, None) for i, v in enumerate(vals)] for s, vals in series.items()}, -1
    if any(d.tiempos):
        deporte["control"] = lambda: st.radio("Tiempo", _TIEMPOS, horizontal=True, key="ff_jug_tiempo")
        k = _TIEMPOS.index(st.session_state.get("ff_jug_tiempo", "Ambos")) - 1
        del_tiempo = _un_tiempo(d, series, k) if k >= 0 else {}
        if del_tiempo:
            filas = del_tiempo
            elegida = st.session_state.get(f"{clave}_stat")
            elegida = elegida if elegida in filas else next(iter(filas))
            completo = series[elegida]
            nombres = {s: f"{n}, {_EN_TIEMPO[k]}" for s, n in nombres.items()}
            rivales = {s: [rivales[i] for i, _, _ in f] for s, f in filas.items()}
            detalles = [{**detalles[i], "minutos": contexto[i]["min"], "cambio_datos": _datos_cambio(cambios[i], k),
                         "notas": {elegida: f"en el {_EN_TIEMPO[k]}, de {completo[i]:g} en todo el partido"}} for i, _, _ in filas[elegida]]
            contexto = [{**contexto[i], "min": m} for i, _, m in filas[elegida]]
            deporte.update(tramo=f"_{k + 1}t", temporada=f"Últ. {len(detalles)}")
            simulacion = None        # el modelo calcula el partido completo
            if proximo:
                proximo["concede"] = {}
        elif k >= 0:
            with tarjeta:
                st.info(f"{nombre} no tiene partidos con datos del {_EN_TIEMPO[k]}. Se muestra el partido completo.")
            k = -1
    propias = series = {s: [v for _, v, _ in f] for s, f in filas.items()}
    if any(cambios):
        deporte["filtro"] = lambda: st.selectbox("Si lo cambian", _CAMBIO, key="ff_jug_cambio", help=(
            "«Suma su cambio» agrega lo que hizo quien entró en su lugar, como paga bet365 con «Suplente+». Solo vale para «Más de»."))
        if st.session_state.get("ff_jug_cambio", _CAMBIO[0]) == _CAMBIO[0] and st.session_state.get(f"{clave}_lado") != "Menos de":
            series = {s: [_con_cambio(s, v, cambios[i], k) for i, v, _ in f] for s, f in filas.items()}
            deporte["propias"] = {s: propias[s] for s in _SUMAN if s in propias}
    with tarjeta:
        ficha_linea.render(
            nombre=nombre, foto_url=foto or ficha_linea.SILUETA, logo_equipo=jug["logo"],
            contexto=" · ".join(x for x in (jug["equipo"], fl.posicion(jug["pos"]), fp._nombre_corto(jug["liga_n"])) if x),
            series=series, nombres=nombres, key=clave, ultimos=20, ventanas=(5, 10, 15, 20), historico=series, rivales=rivales,
            escudo=lambda abbr: fl.URL_ESCUDO.format(id=escudos[abbr]) if abbr in escudos else "",
            simulacion=simulacion, detalles=list(detalles), partidos=list(contexto), proximo=proximo, deporte=deporte)
    st.session_state["ff_jug_stat"] = st.session_state.get(f"{clave}_stat")

    if st.toggle("🤖 Autoanálisis de todas sus estadísticas", key="ff_jug_auto"):
        _autoanalisis(propias, nombres, nombre, st.session_state.get(f"{clave}_vent", 10))
    _plantel(mundo, jug)
    with st.expander("🔧 Diagnóstico de datos"):
        st.write(f"Partidos del equipo: {diag['partidos']}. Resúmenes leídos: {diag['resumenes_ok']}. Filas jugador-partido: {diag['filas']}.")
        st.write("Datos que trae ESPN por jugador: " + (", ".join(diag["datos_espn"]) or "ninguno"))
        if diag["fallos"]:
            st.write("Fallos: " + "; ".join(diag["fallos"]))
