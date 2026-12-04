"""Ficha de un jugador de fútbol: la misma tarjeta de línea y tendencia de la NBA (ficha_linea.render) con estadísticas de fútbol.

Uso (en football_lineas._seccion_jugador):  ficha(mundo, jug)
"""
from html import escape as _e
from statistics import mean

import pandas as pd
import streamlit as st

import ficha_linea
import football_lineas as fl
import football_modelo as fm
import football_proximos as fp
import football_rostros as rostros

# estadística del selector -> (dato de cada partido, nombre completo)
_STATS = {"Tiros": ("tiros", "Tiros"), "A puerta": ("tp", "Tiros a puerta"), "Goles": ("goles", "Goles"), "Asist.": ("asist", "Asistencias"),
          "G+A": ("ga", "Goles + asistencias"), "Paradas": ("paradas", "Paradas"), "Goles rec.": ("goles_rec", "Goles recibidos"),
          "Faltas": ("faltas", "Faltas cometidas"), "Recibidas": ("faltas_rec", "Faltas recibidas"), "Tarjetas": ("tarjetas", "Tarjetas"),
          "Offside": ("fuera_juego", "Fueras de juego")}
_PORTERIA, _ATAQUE = ("Paradas", "Goles rec."), ("Tiros", "A puerta", "Goles", "Asist.", "G+A")
_JUEGO = ("Faltas", "Recibidas", "Tarjetas", "Offside")
_PUESTOS = {"Portero": "Porteros", "Defensa": "Defensas", "Mediocampista": "Mediocampistas", "Delantero": "Delanteros", "": "Sin posición"}
_SIM = "según la app: lo que suele hacer de titular, su puesto, la sede y el próximo rival si juega hoy o mañana."

_CSS = """<style>
/* los retratos son cuadrados y con la cara más grande que las fotos de la NBA: aquí se ve entera y se desvanecen solo los hombros */
.fl .fl-foto:is([src*="player-portraits"],[src^="data:image/webp"]){top:4px;right:6px;height:176px;opacity:1;--m:linear-gradient(90deg,transparent,#000 14%,#000 86%,transparent),linear-gradient(180deg,#000 74%,transparent 95%);-webkit-mask-image:var(--m) !important;mask-image:var(--m) !important}
.fl:has([src*="player-portraits"],[src^="data:image/webp"]) :is(.fl-nombre,.fl-ctx){padding-right:196px}
@media(min-width:641px){.fl:has([src*="player-portraits"],[src^="data:image/webp"]) .fl-fila{margin-top:100px !important}}
@media(max-width:640px){.fl .fl-foto:is([src*="player-portraits"],[src^="data:image/webp"]){top:8px;right:-10px;height:104px}.fl:has([src*="player-portraits"],[src^="data:image/webp"]) :is(.fl-nombre,.fl-ctx){padding-right:92px}}
.fl .fl-b .tt:has(.tt-d){width:214px}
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
</style>"""


def _partidos(df, jid):
    """Los partidos del jugador, del más antiguo al más reciente, sin los que ESPN publicó sin estadísticas."""
    suyo = df[df.propio]
    tiros = suyo.groupby("evento").tiros.sum()
    if tiros.any():
        suyo = suyo[suyo.evento.isin(tiros[tiros > 0].index)]
    d = suyo[suyo.jid.astype(str) == jid].sort_values("fecha")
    return d.assign(tarjetas=d.amarillas + d.rojas), suyo


def _detalle(r, stats, equipo):
    """Lo que se ve al pasar por una barra, y los datos con que se filtran los partidos. `equipo`: lo que hizo todo su equipo en cada uno."""
    total = equipo.loc[r.evento]
    det = {"rival": r.opp, "sede": "Local" if r.local else "Visita", "fecha": "" if pd.isna(r.fecha) else f"{r.fecha:%Y-%m-%d}",
           "rol": "Titular" if r.titular else "Suplente", "aviso": "Expulsado" if r.rojas else "",
           "datos": {s: getattr(r, _STATS[s][0]) for s in stats if s != "G+A"},
           "notas": {s: f"Su equipo hizo {total[_STATS[s][0]]:g}" for s in ("Tiros", "A puerta", "Faltas")}}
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


def _autoanalisis(series, nombre, ventana):
    """La mejor línea de cada estadística en los partidos elegidos."""
    filas = []
    for s, v in series.items():
        v = v[-ventana:]
        if len(v) >= 3:
            p = fl._mejor_lado_f(v, [], "linea", max(0.5, fl.fe._medio(mean(v))))
            filas.append((_STATS[s][1], p, round(100 * p["pct"])))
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


def ficha(mundo, jug):
    """Dibuja la ficha del jugador elegido en el buscador."""
    st.markdown(fl._AUTO_CSS + "\n" + rostros.CSS + _CSS, unsafe_allow_html=True)
    nombre = jug["nombre"]
    try:
        with ficha_linea.cargando():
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
    detalles, contexto = zip(*(_detalle(r, series, equipo) for r in d.itertuples()))
    escudos = dict(zip(d.opp_abbr, d.opp_id))
    proximo = None
    if px:
        escudos[px["rival"]] = px["rival_id"]
        proximo = {"rival": px["rival"], "sede": "vs" if px["sede"] == "home" else "@", **bajas,
                   "concede": {s: {"valor": (factores[_STATS[s][0]] - 1) * 100, "rel": True} for s in ("Tiros", "Faltas") if _STATS[s][0] in factores}}

    clave = f"ff_j{jug['jid']}"
    if st.session_state.get("ff_jug_stat") in series:      # al cambiar de jugador sigue la misma estadística
        st.session_state.setdefault(f"{clave}_stat", st.session_state["ff_jug_stat"])
    ficha_linea.render(
        nombre=nombre, foto_url=foto or ficha_linea.SILUETA, logo_equipo=jug["logo"],
        contexto=" · ".join(x for x in (jug["equipo"], fl.posicion(jug["pos"]), fp._nombre_corto(jug["liga_n"])) if x),
        series=series, nombres={s: n for s, (_, n) in _STATS.items()}, key=clave, ultimos=20, ventanas=(5, 10, 15, 20), historico=series,
        rivales=[(f"{'vs' if r.local else '@'} {r.opp_abbr}", r.opp) for r in d.itertuples()],
        escudo=lambda abbr: fl.URL_ESCUDO.format(id=escudos[abbr]) if abbr in escudos else "",
        simulacion=_simulacion(d, suyo, grupo, factores, bool(px) and px["sede"] == "home"),
        detalles=list(detalles), partidos=list(contexto), proximo=proximo,
        deporte={"grupos": (principales, ("Faltas y tarjetas", juego)), "simulacion": _SIM, "temporada": f"Últ. {len(d)}"})
    st.session_state["ff_jug_stat"] = st.session_state.get(f"{clave}_stat")

    if st.toggle("🤖 Autoanálisis de todas sus estadísticas", key="ff_jug_auto"):
        _autoanalisis(series, nombre, st.session_state.get(f"{clave}_vent", 10))
    _plantel(mundo, jug)
    with st.expander("🔧 Diagnóstico de datos"):
        st.write(f"Partidos del equipo: {diag['partidos']}. Resúmenes leídos: {diag['resumenes_ok']}. Filas jugador-partido: {diag['filas']}.")
        st.write("Datos que trae ESPN por jugador: " + (", ".join(diag["datos_espn"]) or "ninguno"))
        if diag["fallos"]:
            st.write("Fallos: " + "; ".join(diag["fallos"]))
