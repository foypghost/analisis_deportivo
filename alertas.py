"""Alertas de tus favoritos: partido por empezar, cambio de estado de lesión y movimiento de línea.

Uso (en app.py, dentro del menú lateral):
    alertas.panel()

Cómo funciona
  · Un fragmento revisa los favoritos cada 30 s en TODAS las secciones (no hace falta estar en Inicio).
  · DURANTE EL PARTIDO (solo partidos de tus favoritos): empezó · final apretado en el último cuarto · tiempo extra · terminó
    (con el resultado frente al handicap y el total) · la proyección en vivo supera o queda bajo el total de la línea · medio tiempo.
  · MÁS ALERTAS NBA: línea publicada · baja importante en tu equipo o en el rival (por promedio de puntos) · lesión de última hora
    · rachas de tu equipo · hitos de tus jugadores en vivo (20/30/40/50 pts, doble y triple-doble, 5 triples) · back-to-back.
  · MIS REGLAS (reglas.py): condiciones que creas tú, p. ej. «Curry supera 4.5 triples en 4 de sus últimos 5». Avisan al cambiar de estado.
  · Qué cuenta como favorito: tus equipos, y los jugadores (y sus equipos para los avisos de partido y de línea).
  · Los avisos nuevos viajan al navegador, donde movimiento.py los muestra como aviso en pantalla + sonido + notificación del
    sistema (si diste permiso). El navegador recuerda cuáles ya mostró, así que nunca se repiten.
  · Lo que ya se «vio» (estado de lesiones, línea de referencia de cada partido) se guarda en alertas_estado.json. La primera
    vez solo se toma como punto de partida: no avisa de lo que ya estaba así.
  · Ajustes en alertas_config.json.
  · Los avisos que escribes tú en la sección «🔔 Avisos» los detecta avisos.py por su cuenta; aquí solo se muestran en pantalla. La página
    los pide cada 2 s por su cuenta (_JS_CANAL), también mientras carga algo o con la pestaña en segundo plano.
"""
import json
import os
import re
import time

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import avisos
import favoritos
import favoritos_datos as fd
import movimiento
import nba
import reglas

_CARPETA = os.path.dirname(os.path.abspath(__file__))
ARCHIVO_CONFIG = os.path.join(_CARPETA, "alertas_config.json")
ARCHIVO_ESTADO = os.path.join(_CARPETA, "alertas_estado.json")
CONFIG_BASE = {"partido": True, "lesion": True, "linea": True, "minutos": 30, "umbral": 1.0,
               "v_inicio": True, "v_parejo": True, "v_ot": True, "v_final": True, "v_proy": True,
               "parejo_dif": 5, "proy_margen": 6.0,
               "x_publicada": True, "x_bajas": True, "x_racha": True, "x_hitos": True, "x_medio": False, "bajas_pts": 12.0, "x_reglas": True}
LIVE_KEYS = ("v_inicio", "v_parejo", "v_ot", "v_final", "v_proy", "x_medio")
EXTRA_KEYS = ("x_publicada", "x_bajas", "x_racha", "x_hitos", "x_reglas")
RACHA_G, RACHA_P = (5, 7, 10, 15), (4, 6, 8, 10)   # victorias / derrotas seguidas que merecen aviso
BAJAS_HORIZONTE_MIN = 36 * 60          # se vigilan las bajas del rival desde 36 h antes del partido
ULTIMA_HORA_MIN = 120                  # una lesión a <= 2 h del partido se marca como «de última hora»
HITOS_PTS = ((20, 1), (30, 3), (40, 5), (50, 7))   # (puntos, prioridad)
HITO_TRIPLES = 5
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
    cfg["bajas_pts"] = float(min(30.0, max(3.0, cfg["bajas_pts"])))
    return cfg


def hay_alertas(cfg) -> bool:
    return any(cfg[k] for k in ("partido", "lesion", "linea") + LIVE_KEYS + EXTRA_KEYS)


# ---------------------------------------------------------------- lógica (funciones puras: fáciles de probar)
def alerta(tipo, emoji, titulo, texto, ident, **extra) -> dict:
    """`texto` es el resumen en una línea (respaldo y cuerpo de la notificación del sistema). `extra` trae lo estructurado
    del aviso v2 que dibuja movimiento.py: kicker, titulo2, sub, equipos, jugador, chips, movs, lineas, nivel, icono."""
    base = {"id": ident, "tipo": tipo, "emoji": emoji, "titulo": titulo, "texto": texto}
    if extra:
        base.update(extra, v=2)
    return base


def equipo_datos(abrev, nombre=None, fav=False) -> dict:
    return {"abrev": str(abrev or "?"), "nombre": nombre or str(abrev or "?"), "url": fd.escudo(abrev), "color": fd.color(abrev), "fav": bool(fav)}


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


def _momento(j) -> str:
    """«4.º cuarto, 5:32»."""
    return avisos.cuarto(j["periodo"], _fmt_reloj(j.get("reloj"))) if j["periodo"] else ""


def _aviso_vivo(j, objetivos, clave, *, emoji, kicker, titulo2, lineas, chips=(), nivel="info", sonido="alerta", reloj=True, **extra):
    L, V = j["local"], j["visita"]
    loc = equipo_datos(L["abrev"], L["nombre"], fav=L["id"] in objetivos)
    vis = equipo_datos(V["abrev"], V["nombre"], fav=V["id"] in objetivos)
    fav = loc if loc["fav"] else vis
    marcador = f'{V["abrev"]} {V["puntos"]:.0f} – {L["puntos"]:.0f} {L["abrev"]}'
    loc["p"], vis["p"] = int(L["puntos"]), int(V["puntos"])
    momento = _momento(j) if reloj else "descanso" if clave == "medio" else "final" if clave == "final" else ""
    return alerta("vivo", emoji, kicker, f'{vis["abrev"]} @ {loc["abrev"]}: {titulo2}. {marcador}.', f'vivo:{j["id"]}:{clave}',
                  kicker=kicker, titulo2=titulo2, nivel=nivel, equipos=[vis, loc], reloj=momento,
                  chips=list(chips), lineas=lineas, icono=fav["url"], sonido=sonido,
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

            # medio tiempo
            medio = per == 2 and ((j.get("reloj") is not None and j["reloj"] <= 0) or "half" in str(j.get("detalle", "")).lower())
            if cfg["x_medio"] and medio and "medio" not in vistos:
                vistos.append("medio")
                lider = L if pl > pv else V if pv > pl else None
                frases = [f'{lider["nombre"]} gana por {_pts(dif)} al descanso.' if lider else "Están empatados al descanso."]
                chips = []
                if lt:
                    proy = nba.analisis_vivo(j).get("proy_total")
                    if proy is not None:
                        frases.append(f"Con el ritmo de la primera mitad, el total terminaría cerca de {proy:.0f} (línea {lt:g}).")
                        chips = [{"k": "Línea", "t": f"{lt:g}"}, {"k": "Proyección", "t": f"{proy:.0f}"}]
                avisos.append(_aviso_vivo(j, objetivos, "medio", emoji="⏸️", kicker="Medio tiempo", titulo2="Llegó el descanso", lineas=frases, chips=chips,
                                          reloj=False, sonido="click"))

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


# ---------------------------------------------------------------- más alertas NBA
def _ent(x) -> int:
    """Entero inicial de un valor de ESPN: '12' -> 12, '3-7' -> 3, '--' -> 0."""
    m = re.match(r"\s*(\d+)", str(x))
    return int(m.group(1)) if m else 0


def dias_descanso(fecha_ultimo, fecha_prox):
    """Días SIN partido entre el último juego y el próximo (0 = back-to-back), por fecha en hora del este; None si falta dato."""
    try:
        a = pd.to_datetime(fecha_ultimo, utc=True).tz_convert(ET).date()
        b = pd.to_datetime(fecha_prox, utc=True).tz_convert(ET).date()
        return (b - a).days - 1
    except Exception:  # noqa: BLE001
        return None


def _num(x) -> str:
    return "–" if x is None else f"{x:g}"


def texto_descanso(n) -> str:
    return "Back-to-back" if n == 0 else f"{n} día" + ("" if n == 1 else "s")


def stats_boxscore(resumen) -> dict:
    """{id_jugador: {nombre, equipo_id, PTS, REB, AST, STL, BLK, 3PM, MIN}} del resumen de ESPN (quien no jugó no aparece)."""
    out = {}
    for blk in ((resumen or {}).get("boxscore") or {}).get("players", []):
        tid = str((blk.get("team") or {}).get("id", ""))
        for tabla in blk.get("statistics") or []:
            etq = [str(e).upper() for e in (tabla.get("labels") or tabla.get("names") or [])]
            for at in tabla.get("athletes", []):
                if at.get("didNotPlay"):
                    continue
                a_ = at.get("athlete") or {}
                pid = str(a_.get("id", ""))
                fila = dict(zip(etq, at.get("stats", [])))
                if pid:
                    out[pid] = {"nombre": a_.get("displayName", "?"), "equipo_id": tid, "PTS": _ent(fila.get("PTS")), "REB": _ent(fila.get("REB")),
                                "AST": _ent(fila.get("AST")), "STL": _ent(fila.get("STL")), "BLK": _ent(fila.get("BLK")),
                                "3PM": _ent(fila.get("3PT")), "MIN": str(fila.get("MIN", "--"))}
    return out


def hitos_alcanzados(s) -> list[tuple]:
    """[(clave, texto, prioridad)] de lo que ya logró el jugador: 20/30/40/50 pts, doble-doble, triple-doble, 5 triples."""
    h = [(f"pts{n}", f"{n} puntos", p) for n, p in HITOS_PTS if s["PTS"] >= n]
    cats = sum(1 for k in ("PTS", "REB", "AST", "STL", "BLK") if s[k] >= 10)
    if cats >= 3:
        h.append(("td", "un triple-doble", 8))
    if cats >= 2:
        h.append(("dd", "un doble-doble", 4))
    if s["3PM"] >= HITO_TRIPLES:
        h.append(("3pm", f"{HITO_TRIPLES} triples", 2))
    return h


def _aviso_racha(eq, cal, racha, quienes):
    res, n = racha[0], int(racha[1:] or 0)
    if not ((res == "G" and n in RACHA_G) or (res == "P" and n in RACHA_P)):
        return None
    gana = res == "G"
    d = equipo_datos(eq.get("abrev"), eq.get("nombre"), fav=True)
    titulo2 = f'{d["nombre"]} suma {n} victorias seguidas' if gana else f'{d["nombre"]} acumula {n} derrotas seguidas'
    ult = (cal.get("forma") or [None])[0]
    lineas = []
    if ult:
        lineas.append(f'Último resultado: {"ganó" if ult["res"] == "G" else "perdió"} {ult["pf"]}–{ult["pc"]} {"vs" if ult["local"] else "@"} {ult["rival"]}.')
    lineas.append(f'Lo ves porque sigues a {", ".join(dict.fromkeys(quienes))}.')
    return alerta("racha", "🔥" if gana else "🧊", "Racha de tu equipo", f"{titulo2}.", f'racha:{eq.get("id")}:{racha}',
                  kicker="Racha de tu equipo", titulo2=titulo2, nivel="sube" if gana else "baja", equipos=[d], chips=[{"k": "Racha", "t": racha}],
                  lineas=lineas, icono=d["url"], sonido="ok", cuerpo=f"{titulo2}. " + " ".join(lineas))


def _aviso_publicada(prox, lin, local, visita, vis_d, loc_d, mio, hora, duelo):
    frases = []
    fav = explicar_favorito(lin.get("spread_local"), local, visita)
    if fav:
        frases.append(fav)
    if lin.get("total") is not None:
        frases.append(f'Se esperan unos {lin["total"]:g} puntos entre los dos equipos.')
    frases.append("Te lo avisamos porque antes no estaba publicada.")
    chips = ([{"k": "Handicap", "t": str(lin["txt"])}] if lin.get("txt") else []) + ([{"k": "Total", "t": f'{lin["total"]:g}'}] if lin.get("total") is not None else [])
    return alerta("linea", "📋", "Línea publicada", f"{duelo}: ya salió la línea" + (f" ({lin['txt']})" if lin.get("txt") else ""), f'pub:{prox["evento"]}',
                  kicker="Línea publicada", titulo2="Ya salió la línea del partido", nivel="info", equipos=[vis_d, loc_d], sede="@",
                  reloj=hora, chips=chips, lineas=frases, icono=mio["url"], sonido="linea",
                  cuerpo=f'{vis_d["nombre"]} @ {loc_d["nombre"]}: ya salió la línea. ' + " ".join(frases))


def _tablero_ok(fecha_iso) -> bool:
    """¿Se pudo leer el marcador del día? Así «sin línea» significa que ESPN no la ha publicado, no que falló la consulta."""
    try:
        nba.scoreboard(pd.to_datetime(fecha_iso, utc=True).tz_convert(ET).strftime("%Y%m%d"))
        return True
    except Exception:  # noqa: BLE001
        return False


def avisos_bajas(cfg, objetivos, rivales, est_baj, ahora) -> list[dict]:
    """Cambios de estado de lesión de jugadores IMPORTANTES (promedian >= bajas_pts) de tus equipos y de sus próximos rivales.
    Los jugadores favoritos ya tienen su propio aviso. La primera vez que se ve un jugador solo se toma como punto de partida."""
    les = fd.lesiones()
    if les is None:
        return []
    favs = set(favoritos.jugadores())
    interes = {tid: ("tuyo", None) for tid in objetivos}
    for rid, ctx in rivales.items():
        interes.setdefault(rid, ("rival", ctx))
    mapa = fd.mapa_equipos()
    cand = {pid: (x["estado"], x["equipo_id"], x) for pid, x in les.items() if x["equipo_id"] in interes and pid not in favs}
    for pid, reg in est_baj.items():                                  # estaba en el reporte y ya no: quedó disponible
        if pid not in cand and reg.get("t") in interes and pid not in favs:
            cand[pid] = ("", reg["t"], None)
    avisos = []
    for pid, (actual, tid, x) in cand.items():
        reg = est_baj.get(pid)
        nombre = (x or {}).get("nombre") or (reg or {}).get("n", "?")
        est_baj[pid] = {"e": actual, "t": tid, "n": nombre, "ts": ahora}
        if reg is None:
            continue
        texto = cambio_lesion(reg["e"], actual)
        if not texto:
            continue
        forma = fd.forma_jugador_segura(pid)
        pts = (forma or {}).get("pts")
        if pts is None or pts < cfg["bajas_pts"]:
            continue
        rol, ctx = interes[tid]
        eq = mapa.get(tid, {})
        eq_d = equipo_datos(eq.get("abrev"), eq.get("nombre"), fav=(rol == "tuyo"))
        et_n, frase = explicar_estado(actual)
        et_p = explicar_estado(reg["e"])[0] if reg["e"] else "Sin reporte"
        nivel_n = fd.nivel_lesion(actual) if actual else "ok"
        chips = [{"k": "Antes", "t": et_p, "c": fd.nivel_lesion(reg["e"]) if reg["e"] else "ok"}, {"k": "Ahora", "t": et_n, "c": nivel_n}]
        if x and x.get("lesion"):
            chips.append({"k": "Lesión", "t": x["lesion"]})
        if x and x.get("regreso"):
            chips.append({"k": "Regreso est.", "t": x["regreso"]})
        lineas = [frase, f'Promedia {pts:.1f} pts, {_num(forma["reb"])} reb y {_num(forma["ast"])} ast en sus últimos {forma["n"]} partidos.']
        if rol == "rival":
            lineas.append(f'{ctx["mio"]} juega contra {eq.get("nombre", "este equipo")} {ctx["hora"]}.')
        lineas.append("Una baja así puede mover la línea.")
        kicker = "Lesión en tu equipo" if rol == "tuyo" else "Lesión en el rival"
        avisos.append(alerta("lesion", "🩹", kicker, f'{nombre} ({eq.get("abrev", "?")}): {texto}', f"baja:{pid}:{ahora}",
                             kicker=kicker, nivel=nivel_n, titulo2=f"{et_p} → {et_n}", chips=chips, lineas=lineas, icono=fd.foto(pid),
                             jugador={"nombre": nombre, "foto": fd.foto(pid), "equipo": eq_d, "sub": f'{eq.get("nombre", "")} · {pts:.1f} pts por partido'},
                             cuerpo=f"{nombre} ({eq.get('nombre', '')}): {et_p} → {et_n}. " + " ".join(lineas)))
    for pid in [p for p, r in est_baj.items() if ahora - r.get("ts", 0) > 7 * 86400]:   # olvida lo que no se ve hace una semana
        est_baj.pop(pid, None)
    return avisos


def avisos_hitos(juegos, cfg, est_vivo, ahora) -> list[dict]:
    """Hitos de tus jugadores favoritos MIENTRAS juegan. Avisa una vez por hito; si ya van por encima de varios, un solo aviso con el mayor."""
    favs = favoritos.jugadores()
    if not favs:
        return []
    info = fd.jugadores_info()
    equipo_de = {pid: (fd.equipo_de_jugador(pid) or {}).get("id") for pid in favs}
    avisos = []
    for j in juegos:
        if j["estado"] != "in":
            continue
        ids = (j["local"]["id"], j["visita"]["id"])
        mios = [pid for pid in favs if equipo_de.get(pid) in ids]
        if not mios:
            continue
        try:
            box = stats_boxscore(nba.resumen(j["id"]))
        except Exception:  # noqa: BLE001
            continue
        g = est_vivo.setdefault(j["id"], {"vistos": [], "live": False, "proy_lado": None, "proy_n": 0})
        g["t"], g["live"] = ahora, True
        hechos = g.setdefault("hitos", {})
        for pid in mios:
            s = box.get(pid)
            if not s:
                continue
            vistos = hechos.setdefault(pid, [])
            nuevos = [h for h in hitos_alcanzados(s) if h[0] not in vistos]
            if not nuevos:
                continue
            vistos.extend(h[0] for h in nuevos)
            top = max(nuevos, key=lambda h: h[2])
            L, V = j["local"], j["visita"]
            nombre = info.get(pid, {}).get("nombre") or s["nombre"]
            propio = L if L["id"] == s["equipo_id"] else V
            marcador = f'{V["abrev"]} {V["puntos"]:.0f} – {L["puntos"]:.0f} {L["abrev"]}'
            chips = [{"k": "PTS", "t": str(s["PTS"])}, {"k": "REB", "t": str(s["REB"])}, {"k": "AST", "t": str(s["AST"])}]
            if s["3PM"]:
                chips.append({"k": "Triples", "t": str(s["3PM"])})
            lineas = [f'Va {s["PTS"]} pts, {s["REB"]} reb y {s["AST"]} ast en {s["MIN"]} min.', f"Marcador: {marcador}."]
            lados = [{**equipo_datos(x["abrev"], x["nombre"], fav=x is propio), "p": int(x["puntos"])} for x in (V, L)]
            grande = top[2] >= 5
            avisos.append(alerta("hito", "⭐", "Hito de tu jugador", f'{nombre} ya lleva {top[1]}. {marcador}.', f'hito:{j["id"]}:{pid}:{top[0]}',
                                 kicker="Hito de tu jugador", titulo2=f"Ya lleva {top[1]}", nivel="marcador", chips=chips, equipos=lados,
                                 reloj=_momento(j),
                                 jugador={"nombre": nombre, "foto": fd.foto(pid), "equipo": equipo_datos(propio["abrev"], propio["nombre"], fav=True)},
                                 icono=fd.foto(pid), sonido="gol" if grande else "ok", confeti=grande,
                                 cuerpo=f'{nombre} ya lleva {top[1]} ({s["PTS"]} pts, {s["REB"]} reb, {s["AST"]} ast). {marcador}.'))
    return avisos


def revisar(cfg, ahora=None) -> list[dict]:
    """Calcula los avisos NUEVOS y actualiza el estado en disco. No toca la interfaz."""
    ahora = ahora or int(time.time())
    estado = _leer_json(ARCHIVO_ESTADO, {})
    est_les, est_lin = estado.get("lesiones", {}), estado.get("lineas", {})
    est_vivo = estado.get("vivo") if isinstance(estado.get("vivo"), dict) else {}
    est_sin, est_baj, est_rach = (estado.get(k) if isinstance(estado.get(k), dict) else {} for k in ("sin_linea", "bajas", "rachas"))
    est_reglas = estado.get("reglas") if isinstance(estado.get("reglas"), dict) else {}
    rivales = {}                                                       # {id del rival: contexto} para vigilar sus bajas
    avisos, mapa = [], fd.mapa_equipos()
    objetivos = _objetivos()
    fd.precargar(list(objetivos), favoritos.jugadores())   # pide todo a la vez; el resto sale de la caché

    # --- partido por empezar y movimiento de línea (por equipo; un partido entre dos favoritos avisa una sola vez)
    vistos_evento = set()
    for tid, quienes in objetivos.items():
        cal = fd.calendario_seguro(tid)
        racha = cal.get("racha") or ""
        if racha:                                                      # rachas: avisa al llegar a 5/7/10/15 victorias o 4/6/8/10 derrotas
            antes = est_rach.get(tid)
            est_rach[tid] = racha
            if antes is not None and antes != racha and cfg["x_racha"]:
                av = _aviso_racha(mapa.get(tid, {}), cal, racha, quienes)
                if av:
                    avisos.append(av)
        prox = cal.get("proximo")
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
        if prox.get("estado") == "pre" and 0 <= mins <= BAJAS_HORIZONTE_MIN and prox.get("rival_id"):
            rivales.setdefault(prox["rival_id"], {"mio": eq.get("nombre", "Tu equipo"), "hora": hora})

        # línea publicada: solo si la vimos SIN línea antes (y la consulta funcionó), así no avisa de líneas que ya estaban
        if prox.get("estado") == "pre" and -5 <= mins <= HORIZONTE_LINEA_MIN:
            if lin is None:
                if _tablero_ok(prox["fecha"]):
                    est_sin[prox["evento"]] = ahora
            elif prox["evento"] in est_sin:
                est_sin.pop(prox["evento"], None)
                if cfg["x_publicada"]:
                    avisos.append(_aviso_publicada(prox, lin, local, visita, vis_d, loc_d, mio, hora, duelo))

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
            if cal.get("forma"):
                desc = dias_descanso(cal["forma"][0].get("fecha"), prox["fecha"])
                if desc is not None:
                    chips.append({"k": "Descanso", "t": texto_descanso(desc)})
                    if desc == 0:
                        frases.append(f'Es el segundo partido de {mio["nombre"]} en dos noches (back-to-back).')
            cuenta = fd.cuenta_regresiva(mins)
            avisos.append(alerta("partido", "🏀", "Tu favorito juega pronto",
                                 f'{duelo} {cuenta} ({siguiendo}){extra}', f'ini:{prox["evento"]}',
                                 kicker="Partido por empezar", titulo2=f"Empieza {cuenta}", nivel="info", equipos=[vis_d, loc_d], sede="@",
                                 reloj=hora, chips=chips, lineas=frases, icono=mio["url"],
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
                                         reloj=hora, movs=movs, icono=mio["url"], sonido="linea",
                                         lineas=[f'Te avisamos porque cambió {_pts(cfg["umbral"])} o más desde la última referencia.'],
                                         cuerpo=f'{vis_d["nombre"]} @ {loc_d["nombre"]}: ' + " ".join(f'{m["etiqueta"]} {m["de"]} → {m["a"]}. {m["texto"]}' for m in movs)))
                    est_lin[prox["evento"]] = actual                   # nueva referencia: el siguiente aviso mide desde aquí

    # --- bajas importantes de tus equipos y de sus rivales
    if objetivos and cfg["x_bajas"]:
        try:
            avisos += avisos_bajas(cfg, objetivos, rivales, est_baj, ahora)
        except Exception:  # noqa: BLE001
            pass

    # --- reglas propias del usuario (no dependen de tus favoritos)
    if cfg["x_reglas"]:
        try:
            avisos += reglas.avisos_reglas(est_reglas, ahora)
        except Exception:  # noqa: BLE001 - una regla con problemas no debe frenar las demás alertas
            pass

    # --- durante el partido (marcador, hitos de jugadores)
    if objetivos and (any(cfg[k] for k in LIVE_KEYS) or cfg["x_hitos"]):
        try:
            juegos_fav = _juegos_favoritos(objetivos)
            if any(cfg[k] for k in LIVE_KEYS):
                avisos += avisos_vivo(juegos_fav, cfg, objetivos, est_vivo, ahora)
            if cfg["x_hitos"]:
                avisos += avisos_hitos(juegos_fav, cfg, est_vivo, ahora)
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
                    frases_les, kicker_les, sonido_les = [frase], "Estado de lesión", "alerta"
                    px = fd.calendario_seguro(eqj["id"]).get("proximo") if eqj else None
                    if px and px.get("estado") == "pre":                  # ¿el partido de su equipo es inminente?
                        m2 = fd.cuando(px["fecha"])[1]
                        if m2 is not None and 0 <= m2 <= ULTIMA_HORA_MIN:
                            kicker_les = "Lesión de última hora"
                            frases_les.append(f'El partido de {eqj["nombre"]} empieza {fd.cuenta_regresiva(m2)}.')
                    if x.get("lesion"):
                        chips.append({"k": "Lesión", "t": x["lesion"]})
                    if x.get("regreso"):
                        chips.append({"k": "Regreso est.", "t": x["regreso"]})
                    avisos.append(alerta("lesion", "🩹", "Cambió el estado de lesión", f'{nombre}: {texto}' + (f" ({det})" if det else ""),
                                         f"les:{pid}:{ahora}", kicker=kicker_les, nivel=nivel_n, titulo2=f"{et_p} → {et_n}", sonido=sonido_les,
                                         jugador={"nombre": nombre, "foto": fd.foto(pid), "equipo": eq_d, "sub": eqj["nombre"] if eqj else ""},
                                         chips=chips, lineas=frases_les, icono=fd.foto(pid),
                                         cuerpo=f"{nombre}: {et_p} → {et_n}. " + " ".join(frases_les) + (f" {det}." if det else "")))
                    est_les[pid] = actual

    # limpiar referencias de partidos que ya pasaron (el diccionario no crece sin límite)
    if len(est_lin) > 80:
        est_lin = dict(list(est_lin.items())[-60:])
    est_vivo = {k: v for k, v in est_vivo.items() if ahora - v.get("t", 0) < VIVO_GUARDAR_DIAS * 86400}
    if len(est_vivo) > 60:
        est_vivo = dict(sorted(est_vivo.items(), key=lambda kv: kv[1].get("t", 0))[-60:])
    if len(est_sin) > 60:
        est_sin = dict(sorted(est_sin.items(), key=lambda kv: kv[1])[-60:])
    if len(est_baj) > 500:
        est_baj = dict(sorted(est_baj.items(), key=lambda kv: kv[1].get("ts", 0))[-400:])
    _escribir_json(ARCHIVO_ESTADO, {"lesiones": est_les, "lineas": est_lin, "vivo": est_vivo, "sin_linea": est_sin, "bajas": est_baj, "rachas": est_rach, "reglas": est_reglas})
    return avisos


# ---------------------------------------------------------------- entrega al navegador
def _enviar(lista):
    """Pasa los avisos a movimiento.py (ya instalado en la página). Reintenta unos segundos si aún no está listo."""
    if not lista:
        return
    carga = json.dumps(avisos.con_voz(lista), ensure_ascii=True).replace("</", "<\\/")
    movimiento.script(
        "<script>(function(){var A=" + carga + ",n=0;(function t(){var p=window.parent&&window.parent.__pl;"
        "if(p&&p.alertas){p.alertas(A);return}if(n++<25)setTimeout(t,400)})()})()</script>")


avisos.difundir([])                                                    # crea la carpeta que publica declare_component
_CANAL = components.declare_component("canal_avisos", path=str(avisos.CANAL))
_JS_CANAL = """<script>(function () {
  const P = window.parent;
  if (P.__slCanal) return;
  // Todo corre en la página principal (este marco desaparece) y en un Worker: el navegador no lo frena con la pestaña en segundo plano.
  function instalar(ruta, desde) {
    window.__slCanal = true;
    const trabajo = `onmessage = e => { let antes = '';
      const ver = async () => { try { const r = await fetch(e.data + '?t=' + Date.now(), { cache: 'no-store' }), t = r.ok ? await r.text() : antes;
        if (t !== antes) { antes = t; postMessage(t); } } catch (x) {} setTimeout(ver, 2000); }; ver(); }`;
    const w = new Worker(URL.createObjectURL(new Blob([trabajo], { type: 'text/javascript' })));
    w.onmessage = e => { let a = []; try { a = JSON.parse(e.data); } catch (x) { return; }
      a = a.filter(x => x.ts > desde).reverse(); if (a.length && window.__pl) window.__pl.alertas(a); };
    w.postMessage(new URL(ruta, location.origin + location.pathname).href);
  }
  const s = P.document.createElement('script');
  s.textContent = '(' + instalar.toString() + ')(__RUTA__, __DESDE__);';
  P.document.head.appendChild(s);
})()</script>"""

_BOTON_NOTIF = """
<style>:root{--ac:#8B8FFF}
body{margin:0;overflow:hidden;font-family:Inter,system-ui,sans-serif}
button{width:100%;padding:.5rem .6rem;border-radius:10px;border:1px solid rgba(255,255,255,.18);background:rgba(255,255,255,.08);color:#E8EAFF;font-weight:600;font-size:.8rem;
  cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;transition:background .2s,border-color .2s,color .2s}
button:hover:not(:disabled){background:rgba(255,255,255,.14);border-color:var(--ac);color:#fff}
button:disabled{opacity:.65;cursor:default}
button:focus-visible{outline:2px solid var(--ac);outline-offset:1px}</style>
<button id="b" type="button">🔔 Activar avisos del navegador</button>
<script>
(function(){var P=window.parent,b=document.getElementById('b');
try{var c=P.getComputedStyle(P.document.documentElement).getPropertyValue('--pl-sport').trim();if(c)document.documentElement.style.setProperty('--ac',c)}catch(e){}
function pintar(){var N=P&&P.Notification;b.title='';
  if(!N){b.textContent='🔕 Este navegador no admite notificaciones';b.disabled=true;return}
  if(N.permission==='granted'){b.textContent='✅ Avisos del navegador activados';}
  else if(N.permission==='denied'){b.textContent='🚫 Avisos bloqueados';b.title='Actívalos en el candado de la barra de direcciones';b.disabled=true;}
  else{b.textContent='🔔 Activar avisos del navegador';}
  if(!b.title)b.title=b.textContent;}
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
           "proy_margen": float(st.session_state.get("al_proy_margen", 6.0)),
           "x_publicada": st.session_state.get("al_x_publicada", True), "x_bajas": st.session_state.get("al_x_bajas", True),
           "x_racha": st.session_state.get("al_x_racha", True), "x_hitos": st.session_state.get("al_x_hitos", True),
           "x_medio": st.session_state.get("al_x_medio", False), "bajas_pts": float(st.session_state.get("al_bajas_pts", 12)),
           "x_reglas": st.session_state.get("al_x_reglas", True)}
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
                             chips=[{"k": "Handicap", "t": "LAL -3.5"}, {"k": "Total", "t": "221.5"}],
                             lineas=["Con el mouse encima no se cierra."]))
    # Revisa solo con su temporizador, no al abrir una página ni con cada clic: la página entera esperaba esas consultas. Como cada clic
    # reinicia el temporizador, si pasan 90 s sin revisar sí se hace.
    ahora = time.time()
    con_la_pagina = st.session_state.pop("al_pagina", False)
    toca = not con_la_pagina or ahora - st.session_state.setdefault("al_rev", ahora) > 90
    if toca and hay_alertas(cfg) and (favoritos.hay_favoritos() or reglas.hay_activas()):
        st.session_state["al_rev"] = ahora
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
    elif favoritos.hay_favoritos() or reglas.hay_activas():
        st.caption("Vigilando tus favoritos y reglas… aquí aparecerán los avisos.")
    else:
        st.caption("Agrega favoritos en Inicio o crea reglas en NBA → Jugadores → 🔔 Reglas para recibir avisos.")


@st.fragment(run_every=10)
def _mostrar_avisos():
    """Respaldo de _JS_CANAL: los avisos escritos por ti desde la última vez. El navegador no repite los que ya mostró."""
    visto = st.session_state.setdefault("av_visto", time.time())
    nuevos = avisos.desde(visto)
    if nuevos:
        st.session_state["av_visto"] = nuevos[-1]["ts"]
        _enviar(nuevos)


_RE_ORDEN = re.compile(r"(off|on):([0-9a-f]{8}):\d+")


def _orden():
    """Lo que pide un aviso en pantalla (movimiento.py): «off:regla:hora» lo pone en pausa («Desactivar este aviso»), «on:regla:hora» lo
    vuelve a activar («Deshacer»). La hora hace que el mismo clic dos veces sea un cambio para Streamlit."""
    m = _RE_ORDEN.fullmatch(st.session_state.get("av_orden") or "")
    if m:
        avisos.cambiar(m[2], m[1] == "on")


@st.fragment
def _ordenes():
    """Campo escondido (movimiento.py lo oculta y lo llena): por aquí vuelven a Python los clics en los avisos en pantalla. Va en su propio
    fragmento: el clic no vuelve a ejecutar la página. La lista de «🔔 Avisos» se pone al día sola (cada 20 s)."""
    st.text_input("Orden de los avisos", key="av_orden", on_change=_orden, label_visibility="collapsed")


def _esc(t):
    from html import escape
    return escape(str(t))


def panel():
    """Panel «🔔 Alertas» del menú lateral + vigilancia en segundo plano (cada 30 s)."""
    cfg = cargar_config()
    avisos.vigilar()
    desde = st.session_state.setdefault("av_desde", time.time())       # fijo en la sesión: el marco no cambia en cada ejecución
    with st.sidebar:
        movimiento.script(_JS_CANAL.replace("__RUTA__", json.dumps(f"component/{_CANAL.name}/avisos.json")).replace("__DESDE__", str(desde)))
        _mostrar_avisos()
        _ordenes()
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
        st.caption("Más alertas NBA")
        st.toggle("Línea publicada", cfg["x_publicada"], key="al_x_publicada", on_change=_guardar_config,
                  help="Avisa cuando ESPN publica la línea de un partido de tus favoritos que antes no la tenía.")
        st.toggle("Baja importante (tu equipo o el rival)", cfg["x_bajas"], key="al_x_bajas", on_change=_guardar_config,
                  help="Cambios de lesión de jugadores que promedian muchos puntos, en tus equipos y en sus próximos rivales (desde 36 h antes).")
        st.slider("Importante = promedia … pts o más", 5, 25, int(cfg["bajas_pts"]), key="al_bajas_pts", on_change=_guardar_config,
                  disabled=not st.session_state.get("al_x_bajas", cfg["x_bajas"]))
        st.toggle("Rachas de tu equipo", cfg["x_racha"], key="al_x_racha", on_change=_guardar_config,
                  help="Avisa al llegar a 5, 7, 10 o 15 victorias seguidas, o a 4, 6, 8 o 10 derrotas seguidas.")
        st.toggle("Hitos de tus jugadores en vivo", cfg["x_hitos"], key="al_x_hitos", on_change=_guardar_config,
                  help="20, 30, 40 y 50 puntos, doble-doble, triple-doble y 5 triples.")
        st.toggle("Medio tiempo", cfg["x_medio"], key="al_x_medio", on_change=_guardar_config)
        st.toggle("Mis reglas", cfg["x_reglas"], key="al_x_reglas", on_change=_guardar_config,
                  help="Las condiciones que creas en NBA → Jugadores → 🔔 Reglas (p. ej. «Curry supera 4.5 triples en 4 de sus últimos 5»).")
        movimiento.marco(_BOTON_NOTIF, 44)
        st.button("Probar un aviso", on_click=_probar, use_container_width=True, key="al_probar")
        st.caption("El sonido se silencia con 🔊 en el panel flotante. Estas alertas suenan sin voz: la voz solo lee los avisos que creas en 🔔 Avisos. "
                   "Las notificaciones del sistema funcionan en el navegador de escritorio.")
        st.session_state["al_pagina"] = True
        _vigilar()
