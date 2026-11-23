"""Alertas de tus favoritos: partido por empezar, cambio de estado de lesión y movimiento de línea.

Uso (en app.py, dentro del menú lateral):
    alertas.panel()

Cómo funciona
  · Un fragmento revisa los favoritos cada 30 s en TODAS las secciones (no hace falta estar en Inicio).
  · DURANTE EL PARTIDO (solo partidos de tus favoritos): empezó · final apretado en el último cuarto · tiempo extra · terminó
    (con el resultado frente al handicap y el total) · la proyección en vivo supera o queda bajo el total de la línea.
  · Qué cuenta como favorito: tus equipos, y los jugadores (y sus equipos para los avisos de partido y de línea).
  · Los avisos nuevos viajan al navegador, donde movimiento.py los muestra como aviso en pantalla + sonido + notificación del
    sistema (si diste permiso). El navegador recuerda cuáles ya mostró, así que nunca se repiten.
  · Lo que ya se «vio» (estado de lesiones, línea de referencia de cada partido) se guarda en alertas_estado.json. La primera
    vez solo se toma como punto de partida: no avisa de lo que ya estaba así.
  · Ajustes en alertas_config.json.
"""
import json
import os
import time

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import favoritos
import favoritos_datos as fd
import nba

_CARPETA = os.path.dirname(os.path.abspath(__file__))
ARCHIVO_CONFIG = os.path.join(_CARPETA, "alertas_config.json")
ARCHIVO_ESTADO = os.path.join(_CARPETA, "alertas_estado.json")
CONFIG_BASE = {"partido": True, "lesion": True, "linea": True, "minutos": 30, "umbral": 1.0,
               "v_inicio": True, "v_parejo": True, "v_ot": True, "v_final": True, "v_proy": True,
               "parejo_dif": 5, "proy_margen": 6.0}
LIVE_KEYS = ("v_inicio", "v_parejo", "v_ot", "v_final", "v_proy")
ET = "America/New_York"                # ESPN agrupa el marcador por día en hora del este
INICIO_MAX_MIN = 4                     # «empezó» solo si van <= 4 min jugados (no avisa de un partido que ya va por la mitad)
RECIENTE_MIN = 270                     # un final solo se avisa si el partido empezó hace <= 4,5 h (o si lo vimos en vivo)
PROY_MIN_JUGADOS, PROY_MAX_JUGADOS = 12, 42   # antes la proyección es muy inestable; al final ya no hay nada que proyectar
PROY_MAX_AVISOS = 3                    # tope de avisos de proyección por partido
VIVO_GUARDAR_DIAS = 3
HORIZONTE_LINEA_MIN = 48 * 60          # solo se vigila la línea de partidos que empiezan en las próximas 48 h
MAX_HISTORIAL = 12


# ---------------------------------------------------------------- archivos
def _leer_json(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, type(defecto)) else defecto
    except (OSError, ValueError):
        return defecto


def _escribir_json(ruta, datos):
    try:
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
    except OSError:
        pass


def cargar_config() -> dict:
    cfg = {**CONFIG_BASE, **_leer_json(ARCHIVO_CONFIG, {})}
    cfg["minutos"] = int(min(180, max(5, cfg["minutos"])))
    cfg["umbral"] = float(min(10.0, max(0.5, cfg["umbral"])))
    cfg["parejo_dif"] = int(min(15, max(1, cfg["parejo_dif"])))
    cfg["proy_margen"] = float(min(20.0, max(3.0, cfg["proy_margen"])))
    return cfg


def hay_alertas(cfg) -> bool:
    return any(cfg[k] for k in ("partido", "lesion", "linea") + LIVE_KEYS)


# ---------------------------------------------------------------- lógica (funciones puras: fáciles de probar)
def alerta(tipo, emoji, titulo, texto, ident, **extra) -> dict:
    """`texto` es el resumen en una línea (respaldo y cuerpo de la notificación del sistema). `extra` trae lo estructurado
    del aviso v2 que dibuja movimiento.py: kicker, titulo2, sub, equipos, jugador, chips, movs, lineas, nivel, icono."""
    base = {"id": ident, "tipo": tipo, "emoji": emoji, "titulo": titulo, "texto": texto}
    if extra:
        base.update(extra, v=2)
    return base


def equipo_datos(abrev, nombre=None, fav=False) -> dict:
    return {"abrev": str(abrev or "?"), "nombre": nombre or str(abrev or "?"), "url": fd.escudo(abrev), "fav": bool(fav)}


def explicar_estado(estado):
    """(etiqueta, frase que explica qué significa para el próximo partido). Estado vacío = ya no figura en el reporte."""
    e = str(estado or "").lower()
    if not estado:
        return "Disponible", "Ya no figura en el reporte de lesiones: queda disponible para jugar."
    nivel = fd.nivel_lesion(estado)
    if nivel == "out":
        return "Fuera", "No jugará el próximo partido."
    if nivel == "dudoso":
        return "Dudoso", "Es poco probable que juegue; lo más normal es que se quede fuera."
    if nivel == "probable":
        return "Probable", "Lo más probable es que juegue."
    if "day" in e:
        return "Día a día", "Su participación se decide el mismo día del partido."
    return "En duda", "Es una incógnita: se confirma poco antes del partido."


def _pts(x) -> str:
    """'1 pt' / '3.5 pts' (en singular solo cuando es exactamente 1)."""
    return f"{x:g} pt" if abs(x) == 1 else f"{x:g} pts"


def _favorito(spread_local, local, visita):
    """(equipo favorito, puntos de ventaja esperada) según el handicap del local; (None, 0) si está parejo o no hay dato."""
    if spread_local is None or spread_local == 0:
        return None, 0.0
    return (local, abs(spread_local)) if spread_local < 0 else (visita, abs(spread_local))


def explicar_favorito(spread_local, local, visita):
    """Frase sobre quién es favorito según el handicap; '' si no hay dato."""
    if spread_local is None:
        return ""
    fav, pts = _favorito(spread_local, local, visita)
    return f"El mercado ve a {fav} como favorito por {_pts(pts)}." if fav else "El mercado lo ve parejo."


def explicar_handicap(a, b, local, visita):
    """Explica en palabras qué cambió al pasar el handicap del local de `a` a `b`."""
    fa, pa = _favorito(a, local, visita)
    fb, pb = _favorito(b, local, visita)
    if fa is None and fb is None:
        return "El partido sigue parejo."
    if fa is None:
        return f"{fb} pasa a ser favorito por {_pts(pb)}."
    if fb is None:
        return f"{fa} deja de ser favorito: el partido queda parejo."
    if fa != fb:
        return f"Cambio de favorito: ahora lo es {fb} (por {_pts(pb)}); antes lo era {fa}."
    if pb > pa:
        return f"{fb} es más favorito: su ventaja esperada pasa de {pa:g} a {_pts(pb)}."
    return f"{fb} es menos favorito: su ventaja esperada baja de {pa:g} a {_pts(pb)}."


def movimientos_linea(ref, actual, umbral, local, visita) -> list[dict]:
    """Cada mercado que se movió >= umbral, ya explicado. Mismo criterio que movimiento_linea()."""
    out = []
    for clave in ("spread", "total"):
        x, y = ref.get(clave), actual.get(clave)
        if x is None or y is None or abs(y - x) < umbral:
            continue
        d = round(y - x, 2)
        sube = d > 0
        if clave == "spread":
            sube = d < 0        # handicap más negativo = el equipo es más favorito: ▲ significa «gana fuerza», como dice la frase
            et, de, a_txt, txt = f"Handicap {local}", f"{x:+g}", f"{y:+g}", explicar_handicap(x, y, local, visita)
        else:
            et, de, a_txt = "Total de puntos", f"{x:g}", f"{y:g}"
            txt = f"El mercado espera {'más' if d > 0 else 'menos'} puntos en el partido ({abs(d):g} {'más' if d > 0 else 'menos'})."
        out.append({"etiqueta": et, "de": de, "a": a_txt, "delta": f"{abs(d):g}", "sube": sube, "texto": txt})
    return out


def cambio_lesion(prev, actual):
    """Texto del cambio de estado, o None si no hay cambio. '' = sin reporte."""
    if prev == actual:
        return None
    a = actual or "sin reporte"
    if not actual:
        return "ya no figura en el reporte de lesiones"
    if not prev:
        return f"ahora figura como {actual}"
    return f"{prev} → {a}"


def movimiento_linea(ref, actual, umbral):
    """Texto si la línea se movió >= umbral respecto de la de referencia (handicap del local o total); si no, None.
    `ref` y `actual` son dicts {spread, total}."""
    partes = []
    for clave, etiqueta in (("spread", "Handicap local"), ("total", "Total")):
        a, b = ref.get(clave), actual.get(clave)
        if a is not None and b is not None and abs(b - a) >= umbral:
            partes.append(f"{etiqueta} {a:+g} → {b:+g}" if clave == "spread" else f"{etiqueta} {a:g} → {b:g}")
    return " · ".join(partes) or None


def _objetivos():
    """Equipos a vigilar: favoritos directos + el equipo de cada jugador favorito. {id_equipo: [quién lo pidió]}."""
    mapa = fd.mapa_equipos()
    out = {}
    for tid in favoritos.equipos():
        if tid in mapa:
            out.setdefault(tid, []).append(mapa[tid]["nombre"])
    info = fd.jugadores_info()
    for pid in favoritos.jugadores():
        eq = fd.equipo_de_jugador(pid)
        if eq:
            out.setdefault(eq["id"], []).append(info.get(pid, {}).get("nombre", f"Jugador {pid}"))
    return out


# ---------------------------------------------------------------- durante el partido
def _fmt_reloj(seg) -> str:
    if seg is None:
        return ""
    seg = max(0, int(seg))
    return f"{seg // 60}:{seg % 60:02d}"


def resultado_handicap(txt, margen_local, local, visita):
    """Quién cubrió el handicap: (abrev, margen de cobertura) · (None, 0.0) si fue exacto · None si no hay dato."""
    s = fd.spread_local(txt, local)
    if s is None:
        return None
    cubre = margen_local + s
    if cubre > 0:
        return local, round(cubre, 2)
    if cubre < 0:
        return visita, round(-cubre, 2)
    return None, 0.0


def resultado_total(total_pts, linea):
    """('over' | 'under' | 'push', diferencia absoluta) del total jugado frente a la línea."""
    d = round(total_pts - linea, 2)
    return ("over" if d > 0 else "under" if d < 0 else "push"), abs(d)


def _min_desde_inicio(j):
    try:
        return (pd.Timestamp.now(tz="UTC") - pd.to_datetime(j["fecha"], utc=True)).total_seconds() / 60
    except Exception:  # noqa: BLE001
        return None


def _juegos_favoritos(objetivos) -> list[dict]:
    """Partidos de hoy (y de ayer hasta las 6 a. m. ET, por los que cruzan la medianoche) donde juega algún favorito."""
    et = pd.Timestamp.now(tz=ET)
    dias = [et.strftime("%Y%m%d")] + ([(et - pd.Timedelta(days=1)).strftime("%Y%m%d")] if et.hour < 6 else [])
    vistos, out = set(), []
    for dia in dias:
        try:
            juegos = nba.scoreboard(dia)
        except Exception:  # noqa: BLE001
            continue
        for j in juegos:
            if j["id"] not in vistos and (j["local"]["id"] in objetivos or j["visita"]["id"] in objetivos):
                vistos.add(j["id"])
                out.append(j)
    return out


def _aviso_vivo(j, objetivos, clave, *, emoji, kicker, titulo2, lineas, chips=(), nivel="info", sonido="alerta", reloj=True, **extra):
    L, V = j["local"], j["visita"]
    loc = equipo_datos(L["abrev"], L["nombre"], fav=L["id"] in objetivos)
    vis = equipo_datos(V["abrev"], V["nombre"], fav=V["id"] in objetivos)
    fav = loc if loc["fav"] else vis
    marcador = f'{V["abrev"]} {V["puntos"]:.0f} – {L["puntos"]:.0f} {L["abrev"]}'
    fila = [{"k": "Marcador", "t": marcador}] + ([{"k": "Reloj", "t": j["detalle"]}] if reloj and j.get("detalle") else [])
    return alerta("vivo", emoji, kicker, f'{vis["abrev"]} @ {loc["abrev"]}: {titulo2}. {marcador}.', f'vivo:{j["id"]}:{clave}',
                  kicker=kicker, titulo2=titulo2, nivel=nivel, equipos=[vis, loc], sede="@", sub=f'{vis["nombre"]} @ {loc["nombre"]}',
                  chips=fila + list(chips), lineas=lineas, icono=fav["url"], sonido=sonido,
                  cuerpo=f'{vis["nombre"]} @ {loc["nombre"]}: {titulo2}. {marcador}. ' + " ".join(lineas), **extra)


def avisos_vivo(juegos, cfg, objetivos, est_vivo, ahora) -> list[dict]:
    """Avisos nuevos de los partidos en juego o recién terminados. `est_vivo` guarda qué se avisó de cada partido (se modifica)."""
    avisos = []
    for j in juegos:
        if j["estado"] not in ("in", "post"):
            continue
        g = est_vivo.setdefault(j["id"], {"vistos": [], "live": False, "proy_lado": None, "proy_n": 0})
        g["t"] = ahora
        vistos = g["vistos"]
        L, V = j["local"], j["visita"]
        pl, pv = L["puntos"], V["puntos"]
        dif = abs(pl - pv)
        quienes = list(dict.fromkeys(objetivos.get(V["id"], []) + objetivos.get(L["id"], [])))
        spread = fd.spread_local(j.get("linea_txt"), L["abrev"])
        lt = j.get("linea_total")

        if j["estado"] == "in":
            g["live"] = True
            per = j["periodo"]
            jug = nba.minutos_jugados(per, j["reloj"]) if per > 0 and j.get("reloj") is not None else None

            # 1) empezó el partido
            if cfg["v_inicio"] and per == 1 and jug is not None and jug <= INICIO_MAX_MIN and "inicio" not in vistos:
                vistos.append("inicio")
                frases = [f'Lo ves porque sigues a {", ".join(quienes)}.']
                fav_txt = explicar_favorito(spread, L["abrev"], V["abrev"])
                if fav_txt:
                    frases.append(fav_txt)
                if lt is not None:
                    frases.append(f"La línea espera unos {lt:g} puntos entre los dos equipos.")
                chips = ([{"k": "Handicap", "t": str(j["linea_txt"])}] if j.get("linea_txt") else []) + ([{"k": "Total", "t": f"{lt:g}"}] if lt is not None else [])
                avisos.append(_aviso_vivo(j, objetivos, "inicio", emoji="🏀", kicker="Empezó el partido", titulo2="Ya se está jugando",
                                          lineas=frases, chips=chips, sonido="ok"))

            # 2) último cuarto con diferencia corta
            if cfg["v_parejo"] and per == 4 and dif <= cfg["parejo_dif"] and "parejo" not in vistos:
                vistos.append("parejo")
                lider = L if pl > pv else V if pv > pl else None
                frases = [f'{lider["nombre"]} va ganando por {dif:.0f}.' if lider else "El partido está empatado."]
                if j.get("reloj") is not None:
                    frases.append(f'Quedan {_fmt_reloj(j["reloj"])} del último cuarto.')
                avisos.append(_aviso_vivo(j, objetivos, "parejo", emoji="🔥", kicker="Final apretado", nivel="marcador",
                                          titulo2=(f"Último cuarto a {_pts(dif)}" if dif else "Último cuarto empatado"), lineas=frases))

            # 3) tiempo extra (uno por cada prórroga)
            if cfg["v_ot"] and per >= 5 and f"ot{per - 4}" not in vistos:
                vistos.append(f"ot{per - 4}")
                n = per - 4
                frases = ["El tiempo extra cuenta para el handicap y para el total de la línea."]
                if j.get("reloj") is not None:
                    frases.insert(0, f'Quedan {_fmt_reloj(j["reloj"])} de este tiempo extra.')
                avisos.append(_aviso_vivo(j, objetivos, f"ot{n}", emoji="⏱️", kicker="Tiempo extra", nivel="marcador",
                                          titulo2=("Se fue a tiempo extra" if n == 1 else f"{n}.º tiempo extra"), lineas=frases))

            # 5) proyección vs total (con histéresis: avisa al cruzar el margen y no vuelve a avisar hasta volver a la zona neutra)
            if cfg["v_proy"] and lt:
                an = nba.analisis_vivo(j)
                proy, jugados = an.get("proy_total"), an.get("jugados")
                if proy is not None and jugados is not None and PROY_MIN_JUGADOS <= jugados <= PROY_MAX_JUGADOS:
                    d, m = proy - lt, cfg["proy_margen"]
                    if abs(d) < m / 2:
                        g["proy_lado"] = None
                    lado = "sobre" if d >= m else "bajo" if d <= -m else None
                    if lado and lado != g["proy_lado"] and g["proy_n"] < PROY_MAX_AVISOS:
                        g["proy_lado"] = lado
                        g["proy_n"] += 1
                        sobre = lado == "sobre"
                        frases = [f'Con el ritmo actual terminaría cerca de {proy:.0f} pts, {abs(d):.0f} {"por encima" if sobre else "por debajo"} de la línea ({lt:g}).']
                        if an.get("ritmo48"):
                            frases.append(f'Ritmo actual: {an["ritmo48"]:.0f} pts cada 48 min.')
                        frases.append("Es una estimación según el ritmo del partido, no un resultado seguro.")
                        chips = [{"k": "Línea", "t": f"{lt:g}"}, {"k": "Proyección", "t": f"{proy:.0f}"}, {"k": "Diferencia", "t": f"{d:+.0f}"}]
                        avisos.append(_aviso_vivo(j, objetivos, f'proy{g["proy_n"]}', emoji="📊", kicker="Proyección vs línea",
                                                  nivel="sube" if sobre else "baja", chips=chips, lineas=frases,
                                                  titulo2="La proyección supera el total" if sobre else "La proyección queda bajo el total"))

        # 4) terminó (solo si lo vimos en vivo o empezó hace poco: así no avisa de partidos de ayer)
        elif cfg["v_final"] and "final" not in vistos:
            desde = _min_desde_inicio(j)
            if g["live"] or (desde is not None and desde <= RECIENTE_MIN):
                vistos.append("final")
                gana = L if pl > pv else V
                fav_l, fav_v = L["id"] in objetivos, V["id"] in objetivos
                frases, chips = [], []
                uno = fav_l != fav_v                                   # exactamente uno de los dos es favorito tuyo
                mio = (L if fav_l else V) if uno else None
                if uno:
                    frases.append(f'{mio["nombre"]} {"ganó" if mio is gana else "perdió"} por {_pts(dif)}.')
                rh = resultado_handicap(j.get("linea_txt"), pl - pv, L["abrev"], V["abrev"]) if j.get("linea_txt") else None
                if rh:
                    eq, mg = rh
                    frases.append(f'Handicap {j["linea_txt"]}: ' + (f"{eq} cubrió por {_pts(mg)} de margen." if eq else "quedó exacto (se devuelve)."))
                    chips.append({"k": "Handicap", "t": f"{eq} cubrió" if eq else "Exacto"})
                if lt is not None:
                    tipo, dd = resultado_total(pl + pv, lt)
                    frases.append({"over": f"Total {lt:g}: terminó en {pl + pv:.0f}, {_pts(dd)} por encima de la línea (Over).",
                                   "under": f"Total {lt:g}: terminó en {pl + pv:.0f}, {_pts(dd)} por debajo de la línea (Under).",
                                   "push": f"Total {lt:g}: terminó exacto en {pl + pv:.0f} (se devuelve)."}[tipo])
                    chips.append({"k": "Total", "t": f'{pl + pv:.0f} · {tipo.capitalize()}'})
                if not frases:
                    frases.append("Partido finalizado.")
                gano_fav = uno and mio is gana
                avisos.append(_aviso_vivo(j, objetivos, "final", emoji="🏁", kicker="Terminó el partido", reloj=False, chips=chips, lineas=frases,
                                          titulo2=f'{gana["nombre"]} ganó {max(pl, pv):.0f}–{min(pl, pv):.0f}' + (" en tiempo extra" if j["periodo"] >= 5 else ""),
                                          nivel=("sube" if gano_fav else "baja") if uno else "info", sonido="gol" if gano_fav else "ok",
                                          confeti=bool(gano_fav)))
    return avisos


def revisar(cfg, ahora=None) -> list[dict]:
    """Calcula los avisos NUEVOS y actualiza el estado en disco. No toca la interfaz."""
    ahora = ahora or int(time.time())
    estado = _leer_json(ARCHIVO_ESTADO, {})
    est_les, est_lin = estado.get("lesiones", {}), estado.get("lineas", {})
    est_vivo = estado.get("vivo") if isinstance(estado.get("vivo"), dict) else {}
    avisos, mapa = [], fd.mapa_equipos()
    objetivos = _objetivos()
    fd.precargar(list(objetivos), favoritos.jugadores())   # pide todo a la vez; el resto sale de la caché

    # --- partido por empezar y movimiento de línea (por equipo; un partido entre dos favoritos avisa una sola vez)
    vistos_evento = set()
    for tid, quienes in objetivos.items():
        prox = fd.calendario_seguro(tid).get("proximo")
        if not prox or prox["evento"] in vistos_evento:
            continue
        vistos_evento.add(prox["evento"])
        _, mins = fd.cuando(prox["fecha"])
        if mins is None:
            continue
        eq = mapa.get(tid, {})
        local, visita = (eq.get("abrev", "?"), prox["rival"]) if prox["local"] else (prox["rival"], eq.get("abrev", "?"))
        duelo = f"{visita} @ {local}"
        mio = equipo_datos(eq.get("abrev", "?"), eq.get("nombre"), fav=True)
        rival = equipo_datos(prox["rival"], prox["rival_nombre"] or prox["rival"])
        loc_d, vis_d = (mio, rival) if prox["local"] else (rival, mio)
        hora = fd.cuando(prox["fecha"])[0]
        lin = fd.linea(prox["evento"], prox["fecha"]) if -5 <= mins <= HORIZONTE_LINEA_MIN else None

        if cfg["partido"] and prox.get("estado") == "pre" and 0 <= mins <= cfg["minutos"]:
            extra = ""
            if lin:
                extra = " · " + " · ".join(x for x in (str(lin["txt"]) if lin.get("txt") else "",
                                                       f'total {lin["total"]:g}' if lin.get("total") is not None else "") if x)
            siguiendo = ", ".join(dict.fromkeys(quienes))
            frases = [f"Lo ves porque sigues a {siguiendo}."]
            if lin:
                fav = explicar_favorito(lin.get("spread_local"), local, visita)
                if fav:
                    frases.append(fav)
                if lin.get("total") is not None:
                    frases.append(f'Se esperan unos {lin["total"]:g} puntos entre los dos equipos.')
            chips = ([{"k": "Handicap", "t": str(lin["txt"])}] if lin and lin.get("txt") else []) + \
                    ([{"k": "Total", "t": f'{lin["total"]:g}'}] if lin and lin.get("total") is not None else [])
            cuenta = fd.cuenta_regresiva(mins)
            avisos.append(alerta("partido", "🏀", "Tu favorito juega pronto",
                                 f'{duelo} {cuenta} ({siguiendo}){extra}', f'ini:{prox["evento"]}',
                                 kicker="Partido por empezar", titulo2=f"Empieza {cuenta}", nivel="info", equipos=[vis_d, loc_d], sede="@",
                                 sub=f'{vis_d["nombre"]} @ {loc_d["nombre"]} · {hora}', chips=chips, lineas=frases, icono=mio["url"],
                                 cuerpo=f'{vis_d["nombre"]} @ {loc_d["nombre"]} empieza {cuenta} ({hora}). ' + " ".join(frases)))

        if cfg["linea"] and lin and prox.get("estado") == "pre":
            actual = {"spread": lin.get("spread_local"), "total": lin.get("total")}
            ref = est_lin.get(prox["evento"])
            if ref is None:
                est_lin[prox["evento"]] = actual                       # punto de partida: no avisa
            else:
                texto = movimiento_linea(ref, actual, cfg["umbral"])
                if texto:
                    movs = movimientos_linea(ref, actual, cfg["umbral"], local, visita)
                    signos = {m["sube"] for m in movs}
                    nivel = ("sube" if True in signos else "baja") if len(signos) == 1 else "info"
                    avisos.append(alerta("linea", "📈", "Se movió la línea", f"{duelo}: {texto}", f'lin:{prox["evento"]}:{ahora}',
                                         kicker="Línea movida", titulo2="El mercado ajustó la línea", nivel=nivel, equipos=[vis_d, loc_d], sede="@",
                                         sub=f'{vis_d["nombre"]} @ {loc_d["nombre"]} · {hora}', movs=movs, icono=mio["url"],
                                         lineas=[f'Te avisamos porque cambió {_pts(cfg["umbral"])} o más desde la última referencia.'],
                                         cuerpo=f'{vis_d["nombre"]} @ {loc_d["nombre"]}: ' + " ".join(f'{m["etiqueta"]} {m["de"]} → {m["a"]}. {m["texto"]}' for m in movs)))
                    est_lin[prox["evento"]] = actual                   # nueva referencia: el siguiente aviso mide desde aquí

    # --- durante el partido
    if objetivos and any(cfg[k] for k in LIVE_KEYS):
        try:
            avisos += avisos_vivo(_juegos_favoritos(objetivos), cfg, objetivos, est_vivo, ahora)
        except Exception:  # noqa: BLE001 - un fallo aquí no debe impedir los avisos de lesiones y líneas
            pass

    # --- lesiones de jugadores favoritos
    if cfg["lesion"] and favoritos.jugadores():
        les = fd.lesiones()
        if les is not None:                                            # None = no se pudo leer: no se compara (evita falsos «ya no figura»)
            info = fd.jugadores_info()
            for pid in favoritos.jugadores():
                actual = (les.get(pid) or {}).get("estado", "")
                if pid not in est_les:
                    est_les[pid] = actual                              # punto de partida
                    continue
                texto = cambio_lesion(est_les[pid], actual)
                if texto:
                    nombre = info.get(pid, {}).get("nombre", f"Jugador {pid}")
                    x = les.get(pid) or {}
                    det = " · ".join(v for v in (x.get("lesion"), f'regreso est. {x["regreso"]}' if x.get("regreso") else "") if v)
                    et_n, frase = explicar_estado(actual)
                    et_p = explicar_estado(est_les[pid])[0] if est_les[pid] else "Sin reporte"
                    nivel_n = fd.nivel_lesion(actual) if actual else "ok"
                    nivel_p = fd.nivel_lesion(est_les[pid]) if est_les[pid] else "ok"
                    eqj = fd.equipo_de_jugador(pid)
                    eq_d = equipo_datos(eqj["abrev"], eqj["nombre"], fav=True) if eqj else None
                    chips = [{"k": "Antes", "t": et_p, "c": nivel_p}, {"k": "Ahora", "t": et_n, "c": nivel_n}]
                    if x.get("lesion"):
                        chips.append({"k": "Lesión", "t": x["lesion"]})
                    if x.get("regreso"):
                        chips.append({"k": "Regreso est.", "t": x["regreso"]})
                    avisos.append(alerta("lesion", "🩹", "Cambió el estado de lesión", f'{nombre}: {texto}' + (f" ({det})" if det else ""),
                                         f"les:{pid}:{ahora}", kicker="Estado de lesión", nivel=nivel_n, titulo2=f"{et_p} → {et_n}",
                                         jugador={"nombre": nombre, "foto": fd.foto(pid), "equipo": eq_d, "sub": eqj["nombre"] if eqj else ""},
                                         chips=chips, lineas=[frase], icono=fd.foto(pid),
                                         cuerpo=f"{nombre}: {et_p} → {et_n}. {frase}" + (f" {det}." if det else "")))
                    est_les[pid] = actual

    # limpiar referencias de partidos que ya pasaron (el diccionario no crece sin límite)
    if len(est_lin) > 80:
        est_lin = dict(list(est_lin.items())[-60:])
    est_vivo = {k: v for k, v in est_vivo.items() if ahora - v.get("t", 0) < VIVO_GUARDAR_DIAS * 86400}
    if len(est_vivo) > 60:
        est_vivo = dict(sorted(est_vivo.items(), key=lambda kv: kv[1].get("t", 0))[-60:])
    _escribir_json(ARCHIVO_ESTADO, {"lesiones": est_les, "lineas": est_lin, "vivo": est_vivo})
    return avisos


# ---------------------------------------------------------------- entrega al navegador
def _enviar(avisos):
    """Pasa los avisos a movimiento.py (ya instalado en la página). Reintenta unos segundos si aún no está listo."""
    if not avisos:
        return
    carga = json.dumps(avisos, ensure_ascii=True).replace("</", "<\\/")
    components.html(
        "<script>(function(){var A=" + carga + ",n=0;(function t(){var p=window.parent&&window.parent.__pl;"
        "if(p&&p.alertas){p.alertas(A);return}if(n++<25)setTimeout(t,400)})()})()</script>", height=0)


_BOTON_NOTIF = """
<style>body{margin:0;font-family:Inter,system-ui,sans-serif}
button{width:100%;padding:.5rem .7rem;border-radius:10px;border:1px solid #D9DFEA;background:#fff;color:#0F172A;font-weight:600;font-size:.85rem;cursor:pointer}
button:hover{border-color:#4F46E5;color:#3730A3}</style>
<button id="b" type="button">🔔 Activar avisos del navegador</button>
<script>
(function(){var P=window.parent,b=document.getElementById('b');
function pintar(){var N=P&&P.Notification;
  if(!N){b.textContent='🔕 Este navegador no admite notificaciones';b.disabled=true;return}
  if(N.permission==='granted'){b.textContent='✅ Avisos del navegador activados';}
  else if(N.permission==='denied'){b.textContent='🚫 Bloqueados: actívalos en el candado de la barra de direcciones';b.disabled=true;}
  else{b.textContent='🔔 Activar avisos del navegador';}}
b.onclick=function(){var N=P.Notification;if(!N)return;
  (N.requestPermission()||Promise.resolve()).then(function(){pintar();
    if(N.permission==='granted'&&P.__pl&&P.__pl.alertas){P.__pl.alertas([{id:'prueba:'+Date.now(),emoji:'🔔',titulo:'Avisos activados',texto:'Así te llegarán las alertas de tus favoritos.',tipo:'prueba'}])}});};
pintar();})();
</script>
"""


def _guardar_config():
    cfg = {"partido": st.session_state.get("al_partido", True), "lesion": st.session_state.get("al_lesion", True),
           "linea": st.session_state.get("al_linea", True), "minutos": int(st.session_state.get("al_minutos", 30)),
           "umbral": float(st.session_state.get("al_umbral", 1.0)),
           "v_inicio": st.session_state.get("al_v_inicio", True), "v_parejo": st.session_state.get("al_v_parejo", True),
           "v_ot": st.session_state.get("al_v_ot", True), "v_final": st.session_state.get("al_v_final", True),
           "v_proy": st.session_state.get("al_v_proy", True), "parejo_dif": int(st.session_state.get("al_parejo_dif", 5)),
           "proy_margen": float(st.session_state.get("al_proy_margen", 6.0))}
    _escribir_json(ARCHIVO_CONFIG, cfg)


def _probar():
    st.session_state["al_prueba"] = True


@st.fragment(run_every=30)
def _vigilar():
    cfg = cargar_config()
    hist = st.session_state.setdefault("al_hist", [])
    nuevos = []
    if st.session_state.pop("al_prueba", False):
        nuevos.append(alerta("prueba", "🔔", "Aviso de prueba", "Así se verá y sonará una alerta de tus favoritos.", f"prueba:{int(time.time() * 1000)}",
                             kicker="Aviso de prueba", titulo2="Así te llegarán las alertas", nivel="info", sede="@",
                             equipos=[equipo_datos("BOS", "Boston Celtics"), equipo_datos("LAL", "Los Angeles Lakers", fav=True)],
                             sub="Ejemplo con dos equipos (★ = tu favorito)", chips=[{"k": "Handicap", "t": "LAL -3.5"}, {"k": "Total", "t": "221.5"}],
                             lineas=["Pasa el mouse por encima para pausar el tiempo y usa la ✕ para cerrarlo cuando quieras."]))
    # La primera pasada de la sesión no revisa: así no frena el arranque de la página. Revisa desde el minuto siguiente.
    primera = not st.session_state.get("al_listo")
    st.session_state["al_listo"] = True
    if hay_alertas(cfg) and favoritos.hay_favoritos() and not primera:
        try:
            nuevos += revisar(cfg)
        except Exception:  # noqa: BLE001 - una falla de red no debe romper el menú
            pass
    if nuevos:
        _enviar(nuevos)
        hora = time.strftime("%H:%M")
        hist[:0] = [{**a, "hora": hora} for a in nuevos]
        del hist[MAX_HISTORIAL:]
    if hist:
        st.caption("Últimos avisos")
        for a in hist[:6]:
            st.markdown(f'<div style="font-size:.8rem;line-height:1.35;margin:.15rem 0">{a["emoji"]} <b>{a["hora"]}</b> · {_esc(a["texto"])}</div>',
                        unsafe_allow_html=True)
    elif favoritos.hay_favoritos():
        st.caption("Vigilando tus favoritos… aquí aparecerán los avisos.")
    else:
        st.caption("Agrega favoritos en Inicio para recibir avisos.")


def _esc(t):
    from html import escape
    return escape(str(t))


def panel():
    """Panel «🔔 Alertas» del menú lateral + vigilancia en segundo plano (cada 30 s)."""
    cfg = cargar_config()
    with st.sidebar.expander("🔔 Alertas de favoritos"):
        st.toggle("Partido por empezar", cfg["partido"], key="al_partido", on_change=_guardar_config)
        st.slider("Avisar con … min de anticipación", 10, 120, cfg["minutos"], step=5, key="al_minutos",
                  on_change=_guardar_config, disabled=not st.session_state.get("al_partido", cfg["partido"]))
        st.toggle("Cambio de estado de lesión", cfg["lesion"], key="al_lesion", on_change=_guardar_config)
        st.toggle("Movimiento de la línea", cfg["linea"], key="al_linea", on_change=_guardar_config)
        st.slider("Mover la línea al menos …", 0.5, 5.0, float(min(5.0, cfg["umbral"])), step=0.5, key="al_umbral", on_change=_guardar_config,
                  disabled=not st.session_state.get("al_linea", cfg["linea"]), help="Puntos de diferencia en el handicap o en el total.")
        st.caption("Durante el partido")
        st.toggle("Empezó el partido", cfg["v_inicio"], key="al_v_inicio", on_change=_guardar_config)
        st.toggle("Final apretado (último cuarto)", cfg["v_parejo"], key="al_v_parejo", on_change=_guardar_config)
        st.slider("Apretado = diferencia de … pts o menos", 1, 15, cfg["parejo_dif"], key="al_parejo_dif", on_change=_guardar_config,
                  disabled=not st.session_state.get("al_v_parejo", cfg["v_parejo"]))
        st.toggle("Tiempo extra", cfg["v_ot"], key="al_v_ot", on_change=_guardar_config)
        st.toggle("Terminó (con el resultado)", cfg["v_final"], key="al_v_final", on_change=_guardar_config,
                  help="Incluye si cubrió el handicap y si pasó o no el total de la línea.")
        st.toggle("Proyección vs total de la línea", cfg["v_proy"], key="al_v_proy", on_change=_guardar_config,
                  help="Estimación según el ritmo del partido. Avisa entre el minuto 12 y el 42 de juego, máximo 3 veces por partido.")
        st.slider("Avisar si la proyección difiere … pts de la línea", 3, 20, int(cfg["proy_margen"]), key="al_proy_margen", on_change=_guardar_config,
                  disabled=not st.session_state.get("al_v_proy", cfg["v_proy"]))
        components.html(_BOTON_NOTIF, height=44)
        st.button("Probar un aviso", on_click=_probar, use_container_width=True, key="al_probar")
        st.caption("El sonido se silencia con 🔊 en el panel flotante. Las notificaciones del sistema funcionan en el navegador de escritorio.")
        _vigilar()
