"""Explicación automática del partido, con datos reales de ESPN (los mismos que ya usa la app).

Qué cruza
  · Rendimiento reciente: últimos 10 y racha, margen medio, ataque y defensa de la temporada, local/visita.
  · Descanso: back-to-back y 3 partidos en 4 noches (con los mismos ajustes que usa «Próximos»).
  · Bajas: lesionados de ESPN con lo que aportan (puntos y minutos) y si eran titulares.
  · Rotaciones: quién entra por cada titular que no juega y cuántos jugadores quedan en rotación.
  · Tu jugada: el handicap y el total se miden contra una proyección propia (Elo + rendimiento reciente).

Devuelve un punto por línea (el formato que espera el video) y una lista de avisos para ti (no van al video).
La lectura es estadística y referencial: ESPN puede tardar en actualizar una baja de último minuto.
"""
from __future__ import annotations

import math
import re
import unicodedata

import pandas as pd

ET = "America/New_York"
AJ_B2B, AJ_3EN4 = -1.3, -0.7      # puntos que se restan al equipo (igual que en «Próximos»)
LOCALIA = 2.5                      # ventaja de jugar en casa, en puntos de margen
SUFIJOS = {"jr.", "jr", "sr.", "sr", "ii", "iii", "iv", "v"}


# ----------------------------------------------------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------------------------------------------------
def _norm(s) -> str:
    return " ".join(unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
                    .replace(".", " ").replace("-", " ").replace("'", "").split())


def _corto(eq) -> str:
    """'Boston Celtics' -> 'Celtics', 'Portland Trail Blazers' -> 'Trail Blazers'."""
    n = eq["nombre"]
    if n.endswith("Trail Blazers"):
        return "Trail Blazers"
    return n.split()[-1]


def _jug(nombre) -> str:
    """'Jayson Tatum' -> 'J. Tatum'; 'Jaren Jackson Jr.' -> 'J. Jackson Jr.'."""
    p = str(nombre or "?").split()
    if len(p) < 2:
        return str(nombre)
    suf = p[-1] if p[-1].lower() in SUFIJOS else ""
    cuerpo = p[:-1] if suf else p
    if len(cuerpo) < 2:
        return str(nombre)
    return f"{cuerpo[0][0]}. {' '.join(cuerpo[1:])}" + (f" {suf}" if suf else "")


def _num(txt):
    """'+215.5' -> 215.5 ; '-4,5' -> -4.5 ; '27.5 pts' -> 27.5 ; sin número -> None. El signo se conserva."""
    m = re.search(r"([+\-−–]?)\s*(\d+(?:[.,]\d+)?)", str(txt or ""))
    if not m:
        return None
    v = float(m.group(2).replace(",", "."))
    return -v if m.group(1) in ("-", "−", "–") else v


def _signo(txt) -> bool:
    return bool(re.search(r"[+\-−–]\s*\d", str(txt or "")))


def _f(x, d=1):
    return f"{x:.{d}f}"


def _s(x, d=1):
    return f"{x:+.{d}f}"


def _veces(n, uno, varios):
    return f"{n} {uno if n == 1 else varios}"


def _equipo_de(texto, vis, loc):
    n = _norm(texto)
    for lado, e in (("v", vis), ("l", loc)):
        if n and n in (_norm(e["nombre"]), _norm(e["abbr"]), _norm(_corto(e))):
            return lado
    return None


# ----------------------------------------------------------------------------------------------------------------------
# Rendimiento reciente
# ----------------------------------------------------------------------------------------------------------------------
def forma(t: pd.DataFrame, tid: str, hoy: pd.Timestamp):
    """Resumen de un equipo con los partidos anteriores a `hoy`; None si no hay ninguno."""
    d = t[(t["EquipoId"] == tid) & (t["Date"].dt.normalize() < hoy)].sort_values("Date")
    n = len(d)
    if n == 0:
        return None
    u10 = d.tail(10)
    res = list(d["Gana"])
    racha = 1
    while racha < n and res[-1 - racha] == res[-1]:
        racha += 1
    dias = (hoy - d["Date"].dt.normalize()).dt.days
    desc = max(0, int(dias.iloc[-1]) - 1)
    out = {
        "n": n, "g": int(d["Gana"].sum()), "p": n - int(d["Gana"].sum()),
        "n10": len(u10), "g10": int(u10["Gana"].sum()), "p10": len(u10) - int(u10["Gana"].sum()),
        "racha": racha, "racha_gana": bool(res[-1]),
        "m_temp": float(d["Margen"].mean()), "m10": float(u10["Margen"].mean()),
        "pf": float(d["PF"].mean()), "pc": float(d["PC"].mean()),
        "pf10": float(u10["PF"].mean()), "pc10": float(u10["PC"].mean()),
        "tot10": u10["Total"].tolist(), "mar10": u10["Margen"].tolist(),
        "desc": desc, "b2b": desc == 0, "tres4": int(((dias > 0) & (dias <= 3)).sum()) >= 2,
        "ult": d.iloc[-1],
    }
    for cond in ("Local", "Visita"):
        c = d[d["Condicion"] == cond]
        out[cond] = {"n": len(c), "g": int(c["Gana"].sum()), "m": float(c["Margen"].mean()) if len(c) else 0.0}
    return out


def rangos(t: pd.DataFrame, hoy: pd.Timestamp):
    """Puesto de ataque (1 = más puntos) y de defensa (1 = menos puntos permitidos) de cada equipo."""
    d = t[t["Date"].dt.normalize() < hoy]
    m = d.groupby("EquipoId")[["PF", "PC"]].mean()
    if m.empty:
        return {}
    ata = m["PF"].rank(ascending=False, method="min").astype(int)
    de = m["PC"].rank(ascending=True, method="min").astype(int)
    return {tid: (int(ata[tid]), int(de[tid]), len(m)) for tid in m.index}


# ----------------------------------------------------------------------------------------------------------------------
# Bajas y rotación
# ----------------------------------------------------------------------------------------------------------------------
_ESTADOS = (("out", "fuera", 1.0), ("doubtful", "dudoso", 0.75), ("questionable", "en duda", 0.5),
            ("day", "en duda", 0.5), ("suspen", "suspendido", 1.0))


def _estado(txt):
    n = str(txt or "").lower()
    for clave, nombre, prob in _ESTADOS:
        if clave in n:
            return nombre, prob
    return (str(txt or "").lower() or "en duda"), 0.5


def jugadores_equipo(plantel: dict | None, prom: dict | None, les: pd.DataFrame | None, nombre_equipo: str):
    """Lista de jugadores con promedios y estado de lesión. Si falta algún dato, el campo queda en None."""
    lista = []
    por_nom = {}
    for j in (plantel or {}).get("jugadores", []):
        p = (prom or {}).get(j["id"], {}) or {}
        gp, gs = p.get("GP"), p.get("GS")
        d = {"id": j.get("id"), "nombre": j["nombre"], "pos": j.get("pos", ""), "gp": gp, "mpg": p.get("MIN"), "ppg": p.get("PTS"),
             "gs": (gs / gp) if gs is not None and gp else None, "estado": None, "prob": 0.0, "regreso": None,
             "lesion": None}
        lista.append(d)
        por_nom[_norm(j["nombre"])] = d
    if les is not None and not les.empty:
        for r in les[les["Equipo"] == nombre_equipo].to_dict("records"):
            est, prob = _estado(r.get("Estado"))
            d = por_nom.get(_norm(r.get("Jugador")))
            if d is None:  # lesionado que no aparece en el plantel (contrato dual, recién cortado, etc.)
                d = {"nombre": r.get("Jugador") or "?", "pos": r.get("Pos") or "", "gp": None, "mpg": None, "ppg": None,
                     "gs": None, "estado": None, "prob": 0.0, "regreso": None, "lesion": None}
                lista.append(d)
            d.update(estado=est, prob=prob, lesion=r.get("Lesión") if isinstance(r.get("Lesión"), str) else None)
            rg = r.get("Regreso estimado")
            d["regreso"] = rg if isinstance(rg, str) and 0 < len(rg) <= 14 else None
    return lista


def _tag(j):
    bits = []
    if j["ppg"] is not None and j["mpg"] is not None:
        bits.append(f"{j['ppg']:.1f} pts, {j['mpg']:.0f} min")
    return f"{_jug(j['nombre'])} ({j['estado']}" + (f" · {', '.join(bits)}" if bits else "") + ")"


def resumen_bajas(js: list[dict]):
    """(bajas ordenadas por importancia, puntos esperados que se pierden, ¿hay titulares afectados?)."""
    bajas = [j for j in js if j["estado"]]
    bajas.sort(key=lambda j: (-(j["mpg"] or 0), -(j["ppg"] or 0)))
    perdidos = sum(j["prob"] * (j["ppg"] or 0) for j in bajas)
    clave = [j for j in bajas if (j["mpg"] or 0) >= 24 or (j["gs"] or 0) >= 0.5]
    return bajas, perdidos, clave


def rotacion(js: list[dict]):
    """Titulares que no juegan y quién los reemplaza; ('texto', nº de jugadores en rotación sin los fuera)."""
    con_datos = [j for j in js if j["mpg"] is not None and (j["gp"] or 0) >= 2]
    if len(con_datos) < 8:
        return [], None
    titulares = sorted(con_datos, key=lambda j: (-(j["gs"] or 0), -(j["mpg"] or 0)))[:5]
    fuera = [j for j in con_datos if j["estado"] and j["prob"] >= 0.75]
    sanos = [j for j in con_datos if not (j["estado"] and j["prob"] >= 0.75)]
    cambios, usados = [], set()
    for tt in titulares:
        if tt in fuera:
            rel = [j for j in sanos if j not in titulares and id(j) not in usados]
            rel.sort(key=lambda j: -(j["mpg"] or 0))
            if rel:
                usados.add(id(rel[0]))
                cambios.append((tt, rel[0]))
    prof = sum(1 for j in sanos if (j["mpg"] or 0) >= 12)
    return cambios, prof


# ----------------------------------------------------------------------------------------------------------------------
# Proyección
# ----------------------------------------------------------------------------------------------------------------------
def _aj(f):
    return (AJ_B2B if f["b2b"] else 0.0) + (AJ_3EN4 if f["tres4"] else 0.0)


def proyectar(fl, fv, elo_margen=None):
    """Proyección de puntos y margen (local menos visita). Mezcla últimos 10 con la temporada y, si hay, Elo."""
    def mezcla(a10, a):
        return 0.6 * a10 + 0.4 * a

    pl = (mezcla(fl["pf10"], fl["pf"]) + mezcla(fv["pc10"], fv["pc"])) / 2 + _aj(fl) + LOCALIA / 2
    pv = (mezcla(fv["pf10"], fv["pf"]) + mezcla(fl["pc10"], fl["pc"])) / 2 + _aj(fv) - LOCALIA / 2
    total = pl + pv
    margen = pl - pv
    if elo_margen is not None:
        margen = 0.5 * margen + 0.5 * elo_margen
    return {"pl": (total + margen) / 2, "pv": (total - margen) / 2, "total": total, "margen": margen}


def _desc(f):
    s = "back-to-back" if f["b2b"] else _veces(f["desc"], "día de descanso", "días de descanso")
    return s + (" (3 partidos en 4 noches)" if f["tres4"] and not f["b2b"] else "")


# ----------------------------------------------------------------------------------------------------------------------
# Redacción: frases naturales para leer en voz alta
# ----------------------------------------------------------------------------------------------------------------------
# Reglas: cada punto es «Título: frase». Frases cortas, voz activa, números redondos y el significado de cada cifra
# («te sobran 7 puntos») en vez del dato crudo («+7.0»). Sin paréntesis, flechas ni siglas: así suena bien con voz y se lee bien en pantalla.
# Cada idea tiene varias formas de decirse; se elige una según el partido (siempre la misma para el mismo partido y día).
def _ape(nombre) -> str:
    """'Jayson Tatum' -> 'Tatum'; 'Jaren Jackson Jr.' -> 'Jackson Jr.' (el apellido suena mejor que «J. Tatum»)."""
    p = str(nombre or "?").split()
    if len(p) < 2:
        return str(nombre)
    if p[-1].lower() in SUFIJOS and len(p) >= 3:
        return f"{p[-2]} {p[-1]}"
    return p[-1]


def _n(x, d=0):
    """Número redondo y sin ceros inútiles: 7.0 -> '7', 7.5 -> '7.5', 14.46 -> '14'."""
    x = round(float(x), d)
    return str(int(x)) if x == int(x) else f"{x:.{d}f}"


def _pts(x):
    """'1 punto' / '7 puntos' / '4.5 puntos'."""
    v = abs(float(x))
    return f"{_n(v, 1)} punto" + ("" if v == 1 else "s")


def _ord(n, fem=False):
    return f"{int(n)}.{'ª' if fem else 'º'}"


def _tono(g, n):
    p = g / max(n, 1)
    return ("encendidos" if p >= 0.8 else "en buen momento" if p >= 0.6 else "irregulares" if p >= 0.45
            else "con altibajos" if p >= 0.3 else "en mal momento")


def _rango_txt(rk_eq):
    """Frase sobre el ataque o la defensa solo si destaca (o es muy flojo); si no, None. Sin ordinales («2.º»): la voz los lee mal."""
    if not rk_eq:
        return None
    a, d, n_eq = rk_eq

    def top(p, sust, plural):
        return f"tienen el mejor {sust} de la liga" if p == 1 else f"tienen uno de los {5 if p <= 5 else 10} mejores {plural} de la liga"
    if a <= 5 and a <= d:
        return top(a, "ataque", "ataques")
    if d <= 5:
        return top(d, "defensa", "defensas")
    if a <= 10:
        return top(a, "ataque", "ataques")
    if d >= n_eq - 4:
        return "tienen una defensa de las más flojas"
    return None


def _veredicto(v):
    return ("se ve muy sólido" if v >= 5 else "se ve sólido" if v >= 3 else "tiene respaldo" if v >= 1 else
            "queda muy ajustado" if v > -1 else "se ve cuesta arriba" if v > -3 else "va en contra de los números")


_MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _fecha_corta(ts):
    ts = pd.Timestamp(ts)
    return f"{ts.day} {_MESES[ts.month - 1]}"


_MESES_L = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _fecha_larga(ts):
    ts = pd.Timestamp(ts)
    return f"{ts.day} de {_MESES_L[ts.month - 1]}"


def _kv(s_):
    """Clave para emparejar el texto de pantalla con su versión hablada."""
    return re.sub(r"\s+", " ", str(s_).strip().rstrip(".")).lower()


def _viral(cortos, clave, titulo, pantalla, voz=None):
    """Guarda una línea corta para la pantalla y, aparte, cómo se dice en voz alta (más natural, con conectores)."""
    cortos[clave] = f"{titulo}: {pantalla}"
    if voz:
        cortos.setdefault("_voz", {})[_kv(pantalla)] = voz


def _sn(art):
    """'Los Celtics' -> 'Celtics' (para líneas cortas de video)."""
    return art[4:] if art.startswith("Los ") else art


def _min(art):
    """'Los Celtics' -> 'los Celtics' (para mitad de frase)."""
    return art[0].lower() + art[1:]


def construir(vis, loc, picks, t, rat, hoy, les, plantillas, avisos=None, cortos=None):
    """Arma los puntos de la explicación. `plantillas` = {team_id: (plantel, promedios)}.
    Cada bloque es independiente: si falta un dato, ese punto no sale y se anota un aviso.
    Devuelve los puntos completos («Título: frase»); las versiones cortas para el video quedan en `cortos`."""
    import random

    avisos = avisos if avisos is not None else []
    cortos = cortos if cortos is not None else {}
    rnd = random.Random(f"{vis.get('id')}-{loc.get('id')}-{pd.Timestamp(hoy).date()}")

    def elige(*opciones):
        return rnd.choice(opciones)

    pts = []
    fv = fl = None
    nv, nl = _corto(vis), _corto(loc)
    Lv, Ll = f"Los {nv}", f"Los {nl}"
    # el gancho gira en torno a TU jugada: es la pregunta que hace que la gente se quede hasta el final
    ph = next((p for p in picks if p.get("mercado") == "Handicap" and _num(p.get("linea")) is not None
               and _equipo_de(p.get("seleccion", ""), vis, loc)), None)
    pick_nm = lin_ph = None
    if ph:
        lado_ph = _equipo_de(ph["seleccion"], vis, loc)
        pick_nm = nv if lado_ph == "v" else nl
        lin_ph = f"{pick_nm} {_num(ph['linea']):+g}"
        cortos["_gancho"] = elige(f"{lin_ph}: ¿sale o no sale?", f"{lin_ph} esta noche: mira esto antes",
                                  f"Ojo con {lin_ph}: te cuento por qué")
    else:
        cortos["_gancho"] = elige(f"{nv} vs {nl}: mira esto antes del partido", f"{nv} contra {nl}: los números hablan",
                                  f"Ojo con {nv} y {nl} esta noche")
    if t is not None and len(t):
        fv, fl = forma(t, vis["id"], hoy), forma(t, loc["id"], hoy)
    if fv is None or fl is None:
        avisos.append("No hay resultados de la temporada para uno de los equipos: solo se analizaron bajas y rotaciones.")
    rk = rangos(t, hoy) if fv and fl else {}

    # ---------------------------------------------------------------- Forma
    if fv and fl:
        usa10 = fv["n10"] >= 5 and fl["n10"] >= 5
        k = "g10" if usa10 else "g"
        n_ = (lambda f: f["n10"]) if usa10 else (lambda f: f["n"])
        marco = "últimos " + str(fv["n10"]) if usa10 else "temporada"
        txt_tr = lambda f: f"{f[k]} {'triunfo' if f[k] == 1 else 'triunfos'} en sus {marco}" if usa10 else \
            f"{f[k]} {'triunfo' if f[k] == 1 else 'triunfos'} en {f['n']} partidos"
        mejor, peor = ((nv, fv, Lv), (nl, fl, Ll)) if (fv[k], fv["m10"]) >= (fl[k], fl["m10"]) else ((nl, fl, Ll), (nv, fv, Lv))
        _, fm, am = mejor
        _, fp, ap = peor
        if fm[k] - fp[k] >= 3:
            corto = elige(f"{am} llegan {_tono(fm[k], n_(fm))}: {txt_tr(fm)}. {ap}, bastante más flojos, con {fp[k]}.",
                          f"{am} vienen mucho mejor: {txt_tr(fm)}. {ap} solo suman {fp[k]}.")
        elif abs(fm[k] - fp[k]) <= 1:
            corto = elige(f"Parejos: {am} suman {fm[k]} triunfos y {ap}, {fp[k]}, en sus {marco if usa10 else 'partidos'}.",
                          f"Llegan igualados: {am} con {fm[k]} triunfos y {ap} con {fp[k]}.")
        else:
            corto = f"{am} llegan {_tono(fm[k], n_(fm))}: {txt_tr(fm)}. {ap} vienen con {fp[k]}."
        cortos["forma"] = "Forma: " + corto
        def _tr(f_, art_):
            g_, p_ = (f_["g10"], f_["p10"]) if usa10 else (f_["g"], f_["p"])
            x = f"{_sn(art_)} {g_}-{p_}"
            if f_["racha"] >= 3:
                x += f", {f_['racha']} {'victorias' if f_['racha_gana'] else 'derrotas'} seguidas"
            return x
        def _tv(f_, art_):
            g_, p_ = (f_["g10"], f_["p10"]) if usa10 else (f_["g"], f_["p"])
            x = f"{_sn(art_)} {'va' if not usa10 else 'viene'} {g_} y {p_}"
            if f_["racha"] >= 3:
                x += f", con {f_['racha']} {'victorias' if f_['racha_gana'] else 'derrotas'} seguidas"
            return x
        union = ", pero" if fm[k] - fp[k] >= 2 else ", y"
        _viral(cortos, "_v_forma", "La forma", f"{_tr(fm, am)}. {_tr(fp, ap)}.",
               f"Mirando la forma, {_tv(fm, am)}{union} {_tv(fp, ap).replace(' viene ', ' lleva ').replace(' va ', ' lleva ')}.")
        cortos["_datos_al"] = _fecha_corta(max(fv["ult"]["Date"], fl["ult"]["Date"]))
        for e, f, art in ((vis, fv, Lv), (loc, fl, Ll)):
            g, nn = (f["g10"], f["n10"]) if f["n10"] >= 5 else (f["g"], f["n"])
            base = f"{art} llegan {_tono(g, nn)}: {g} triunfos en sus últimos {nn}" if f["n10"] >= 5 else \
                f"{art} van {f['g']}-{f['p']} en la temporada"
            if f["racha"] >= 3:
                base += elige(f", con una racha de {f['racha']} {'victorias' if f['racha_gana'] else 'derrotas'} seguidas",
                              f" y vienen de {f['racha']} {'victorias' if f['racha_gana'] else 'derrotas'} al hilo")
            m = f["m10"] if f["n10"] >= 5 else f["m_temp"]
            extra = []
            if abs(m) >= 1:
                extra.append(f"{'ganan' if m > 0 else 'pierden'} por {_n(abs(m), 1)} puntos de media")
            rt = _rango_txt(rk.get(e["id"]))
            if rt:
                extra.append(rt)
            frase_ex = " y ".join(extra)
            pts.append("Forma: " + base + "." + ((" " + frase_ex[0].upper() + frase_ex[1:] + ".") if extra else ""))

    # ---------------------------------------------------------------- Defensa y ataque (lo más llamativo de los dos)
    if fv and fl and rk.get(vis["id"]) and rk.get(loc["id"]):
        cands = []
        for e_, f_, nm_ in ((vis, fv, nv), (loc, fl, nl)):
            a_, d_, n_eq = rk[e_["id"]]
            if d_ >= n_eq - 2:
                fr_ = "la peor defensa de la liga" if d_ == n_eq else "una de las 3 peores defensas"
                cands.append((n_eq - d_, "La defensa", f"{nm_} recibe {_n(f_['pc10'])}: {fr_}.",
                              f"Ojo con la defensa: {nm_} recibe {_n(f_['pc10'])} puntos por noche, {fr_}."))
            elif d_ <= 3:
                fr_ = "la mejor defensa de la liga" if d_ == 1 else "una de las 3 mejores defensas"
                cands.append((d_ - 1, "La defensa", f"{nm_} solo permite {_n(f_['pc10'])}: {fr_}.",
                              f"Ojo con la defensa: {nm_} solo permite {_n(f_['pc10'])} puntos por noche, {fr_}."))
            if a_ <= 3:
                fr_ = "el mejor ataque de la liga" if a_ == 1 else "uno de los 3 mejores ataques"
                cands.append((a_ - 1, "El ataque", f"{nm_} anota {_n(f_['pf10'])}: {fr_}.",
                              f"Y el ataque: {nm_} anota {_n(f_['pf10'])} puntos por noche, {fr_}."))
            elif a_ >= n_eq - 2:
                cands.append((n_eq - a_, "El ataque", f"{nm_} anota solo {_n(f_['pf10'])}: de los peores ataques.",
                              f"Y el ataque: {nm_} anota solo {_n(f_['pf10'])} puntos por noche, de los peores de la liga."))
        if cands:
            _, tit_, pant_, voz_ = min(cands, key=lambda x: x[0])
            _viral(cortos, "_v_defensa", tit_, pant_, voz_)

    # ---------------------------------------------------------------- Local y visita
    if fv and fl and fv["Visita"]["n"] >= 3 and fl["Local"]["n"] >= 3:
        a, b = fv["Visita"], fl["Local"]
        pa_, pb_ = a["g"] / a["n"], b["g"] / b["n"]
        if abs(pa_ - pb_) >= 0.3 or max(pa_, pb_) >= 0.8 or min(pa_, pb_) <= 0.2:
            _viral(cortos, "_v_casa", "En casa y fuera", f"{nl} en casa, {b['g']}-{b['n'] - b['g']}. {nv} fuera, {a['g']}-{a['n'] - a['g']}.",
                   f"En casa, {nl} va {b['g']} y {b['n'] - b['g']}; y {nv}, de visita, {a['g']} y {a['n'] - a['g']}.")
        pts.append("En casa y fuera: " + elige(
            f"{Lv} ganan {a['g']} de {a['n']} como visita y {_min(Ll)}, {b['g']} de {b['n']} en su cancha.",
            f"Fuera de casa, {Lv} ganan {a['g']} de {a['n']}; en su cancha, {Ll} ganan {b['g']} de {b['n']}."))

    # ---------------------------------------------------------------- Descanso
    if fv and fl:
        def piernas(f):
            if f["b2b"]:
                return "juegan por segunda noche seguida"
            if f["tres4"]:
                return "juegan su tercer partido en cuatro noches"
            return None
        pv_, pl_ = piernas(fv), piernas(fl)
        dv, dl = fv["desc"], fl["desc"]
        if pv_ or pl_:
            if pv_ and pl_:
                cortos["descanso"] = "Descanso: " + elige("Ninguno llega fresco: los dos vienen de jugar anoche.",
                                                          "Las piernas pesan en los dos lados: ambos llegan cansados.")
            else:
                cans, fres, f_f = (Lv, Ll, fl) if pv_ else (Ll, Lv, fv)
                frase = pv_ or pl_
                dd = f_f["desc"]
                descanso = f"{fres} llegan con {_veces(dd, 'día', 'días')} de descanso" if dd >= 1 else f"{fres} también jugaron ayer"
                cortos["descanso"] = "Descanso: " + elige(f"{cans} {frase}, y eso pesa. {descanso}.",
                                                          f"Ojo: {_min(cans)} {frase}. {descanso}.")
            if pv_ and pl_:
                _viral(cortos, "_v_descanso", "El descanso", "Los dos vienen de jugar anoche.", "Y ojo con el cansancio: los dos jugaron anoche, nadie llega fresco.")
            else:
                if "segunda" in frase:
                    _viral(cortos, "_v_descanso", "El descanso", f"{_sn(cans)} juega anoche y hoy: piernas cargadas.",
                           f"Y ojo con el cansancio: {_sn(cans)} juega anoche y hoy.")
                else:
                    _viral(cortos, "_v_descanso", "El descanso", f"{_sn(cans)}: 3 partidos en 4 noches.",
                           f"Y ojo con el cansancio: {_sn(cans)} juega su tercer partido en cuatro noches.")
            pts.append(cortos["descanso"])
        elif abs(dv - dl) >= 2:
            fres, d1, otro, d2 = (Lv, dv, Ll, dl) if dv > dl else (Ll, dl, Lv, dv)
            pts.append(f"Descanso: {fres} llegan más frescos, con {_veces(d1, 'día', 'días')} de descanso frente a {d2} de {otro.replace('Los ', 'los ')}.")

    # ---------------------------------------------------------------- Cara a cara
    if fv is not None and t is not None:
        h = t[(t["EquipoId"] == vis["id"]) & (t["Rival"] == loc["nombre"]) & (t["Date"].dt.normalize() < hoy)]
        if len(h):
            r = h.sort_values("Date").iloc[-1]
            gan = Lv if r["Gana"] else Ll
            sede = nv if r["Condicion"] == "Local" else nl
            _viral(cortos, "_v_cara", "Cara a cara", f"el {_fecha_corta(r['Date'])} ganó {_sn(gan)} {int(max(r['PF'], r['PC']))}-{int(min(r['PF'], r['PC']))}.",
                   f"Se vieron el {_fecha_larga(r['Date'])} y ganó {_sn(gan)}, {int(max(r['PF'], r['PC']))} a {int(min(r['PF'], r['PC']))}.")
            pts.append(f"Cara a cara: ya se vieron esta temporada y {gan.replace('Los ', 'los ')} se llevaron el duelo "
                       f"{int(max(r['PF'], r['PC']))} a {int(min(r['PF'], r['PC']))}, en casa de los {sede}.")

    # ---------------------------------------------------------------- Bajas
    js = {}
    frases_baja, partes_corto = [], []
    for e, nombre in ((vis, nv), (loc, nl)):
        pl, pr = plantillas.get(e["id"], (None, None))
        if pl is None and les is None:
            continue
        js[e["id"]] = jugadores_equipo(pl, pr, les, e["nombre"])
        bajas, perdidos, clave = resumen_bajas(js[e["id"]])
        art = f"Los {nombre}"
        if not bajas:
            if les is not None:
                pts.append(f"Bajas: {art} no reportan bajas, así que llegan con todo su plantel.")
            continue
        rel = [j for j in bajas if (j["mpg"] or 0) >= 15 or (j["ppg"] or 0) >= 8 or j["ppg"] is None][:1]
        for j in rel:
            fuera = j["prob"] >= 0.75
            ap = _ape(j["nombre"])
            pp = f"{_n(j['ppg'])} puntos por partido" if j["ppg"] is not None else None
            if fuera:
                f1 = elige(f"{art} no cuentan con {ap}" + (f", que promedia {pp}" if pp else ""),
                           f"{art} pierden a {ap}" + (f" y con él, {pp}" if pp else ""))
            else:
                f1 = elige(f"{ap} es duda para {art.replace('Los ', 'los ')}" + (f" y aporta {pp}" if pp else ""),
                           f"{art} no saben si tendrán a {ap}" + (f", de {pp}" if pp else ""))
            partes_corto.append((nombre, ap, fuera, j["ppg"]))
            frases_baja.append(f1)
        top = [j for j in bajas[:3]]
        otros = [j for j in top if not rel or j is not rel[0]]
        sufijo = ""
        if otros:
            sufijo = " También figuran " + ", ".join(f"{_ape(j['nombre'])} ({j['estado']})" for j in otros[:2]) + "."
        imp = f" Es un golpe: se van unos {_n(perdidos)} puntos del ataque." if perdidos >= 8 else ""
        if rel:
            pts.append("Bajas: " + frases_baja[-1] + "." + imp + sufijo)
        else:
            menor = top[0]
            pts.append("Bajas: " + (f"{art} no contarán con {_ape(menor['nombre'])}, una baja menor." if menor["prob"] >= 0.75
                                    else f"{_ape(menor['nombre'])} está en duda en {_min(art)}, aunque pesa poco en la rotación."))
    if les is None:
        avisos.append("No se pudo leer la lista de lesiones de ESPN: revisa las bajas antes de publicar.")
    if partes_corto:
        if len(partes_corto) == 2:
            (n1, a1, f1_, p1), (n2, a2, f2_, p2) = partes_corto
            x1 = f"{a1} no juega" if f1_ else f"{a1} es duda"
            x2 = f"{a2} no juega" if f2_ else f"{a2} es duda"
            cortos["bajas"] = "Bajas: " + elige(f"Los {n1} sin {a1}" + ("" if f1_ else " (duda)") + f" y los {n2} sin {a2}" + ("" if f2_ else " (duda)") + ".",
                                               f"{x1} en los {n1}; {x2} en los {n2}.")
        else:
            cortos["bajas"] = "Bajas: " + frases_baja[0] + "."
        def _bv(n_, a_, f_, p_, segundo=False):
            if f_ and p_:
                return f"{n_}, sin {a_}: {_n(p_)}." if segundo else f"Sin {a_}, {n_} pierde {_n(p_)} puntos."
            if f_:
                return f"{n_} sin {a_}."
            return f"{a_} es duda en {n_}."
        def _bvoz(n_, a_, f_, p_, segundo=False):
            if f_ and p_:
                return f"Y {n_} tampoco tiene a {a_}." if segundo else f"Sin {a_}, {n_} pierde {_n(p_)} puntos por noche."
            if f_:
                return f"{n_} no cuenta con {a_}."
            return f"{a_} es duda en {n_}."
        if len(partes_corto) == 2:
            _viral(cortos, "_v_bajas", "Bajas", _bv(*partes_corto[0]) + " " + _bv(*partes_corto[1], segundo=True),
                   _bvoz(*partes_corto[0]) + " " + _bvoz(*partes_corto[1], segundo=True))
        else:
            n0, a0, f0, p0 = partes_corto[0]
            cola_b = ""
            if pick_nm and f0:
                cola_b = " Ojo con eso." if n0 == pick_nm else f" Respira {pick_nm}."
            _viral(cortos, "_v_bajas", "Bajas", _bv(n0, a0, f0, p0) + cola_b, _bvoz(n0, a0, f0, p0) + cola_b)
    elif les is not None and js and not any(resumen_bajas(v)[0] for v in js.values()):
        cortos["bajas"] = "Bajas: sin bajas de peso, los dos equipos llegan completos."
        cortos["_v_bajas"] = "Bajas: Los dos llegan completos."

    # ---------------------------------------------------------------- Jugadores para el video (figura de cada equipo y bajas clave)
    figuras, caidos = [], []
    for lado, e_, nombre_ in (("v", vis, nv), ("l", loc, nl)):
        lst = js.get(e_["id"]) or []
        sanos = [j for j in lst if not j["estado"] and (j["ppg"] or 0) > 0 and (j["gp"] or 0) >= 3 and j.get("id")]
        if sanos:
            j = max(sanos, key=lambda x: x["ppg"])
            figuras.append(dict(id=j["id"], nombre=j["nombre"], lado=lado, equipo=nombre_, rol="figura", ppg=j["ppg"], mpg=j["mpg"]))
        graves = [j for j in resumen_bajas(lst)[0] if j.get("id") and ((j["ppg"] or 0) >= 8 or (j["mpg"] or 0) >= 20)][:1]
        for j in graves:
            caidos.append(dict(id=j["id"], nombre=j["nombre"], lado=lado, equipo=nombre_, rol="baja", ppg=j["ppg"], mpg=j["mpg"],
                               estado=j["estado"], fuera=j["prob"] >= 0.75))
    cortos["_jug"] = figuras + caidos

    # ---------------------------------------------------------------- Rotación
    for e, nombre in ((vis, nv), (loc, nl)):
        if e["id"] not in js:
            continue
        cambios, prof = rotacion(js[e["id"]])
        art = f"Los {nombre}"
        if cambios:
            a_, b_ = cambios[0]
            pts.append("Rotación: " + elige(
                f"sin {_ape(a_['nombre'])}, {_ape(b_['nombre'])} gana protagonismo en {art.replace('Los ', 'los ')}: ya juega unos {_n(b_['mpg'])} minutos.",
                f"{art} tendrán que reacomodarse: {_ape(b_['nombre'])}, de unos {_n(b_['mpg'])} minutos, ocupa el lugar de {_ape(a_['nombre'])}.")
                + (f" Quedan {prof} jugadores en rotación." if prof else ""))
        elif prof is not None and prof <= 7:
            pts.append(f"Rotación: {art} acortan el banco, con solo {prof} jugadores que pasan de 12 minutos.")

    # ---------------------------------------------------------------- Proyección y jugadas
    if fv and fl:
        elo_m = None
        if rat and vis["id"] in rat and loc["id"] in rat:
            elo_m = (rat[loc["id"]] - rat[vis["id"]] + 100.0) / 28.0
        pr = proyectar(fl, fv, elo_m)
        # probabilidad de ganar a partir del margen proyectado (desviación típica de un partido NBA ≈ 12 puntos);
        # así el favorito, el marcador y el porcentaje siempre cuentan la misma historia
        p_loc = 0.5 * (1 + math.erf((pr["margen"] / 12.0) / math.sqrt(2)))
        cortos["_proy"] = {"pts_v": round(pr["pv"]), "pts_l": round(pr["pl"]), "prob_l": round(p_loc * 100, 1),
                           "margen": round(pr["margen"], 1), "total": round(pr["total"], 1)}
        gana_l = pr["margen"] > 0
        fav, dog = (nl, nv) if gana_l else (nv, nl)
        pg = p_loc if gana_l else 1 - p_loc
        mg = abs(pr["margen"])
        if mg < 2:
            corto_p = elige(f"partido para decidirse al final: los {fav} tienen apenas {_n(pg * 100)} % de probabilidad.",
                            f"muy parejo, con ligera ventaja de los {fav}: {_n(pg * 100)} %.")
        else:
            corto_p = elige(f"los {fav} ganan por unos {_n(mg)} puntos, con {_n(pg * 100)} % de probabilidad.",
                            f"ventaja de los {fav}: ganan por {_n(mg)} y llegan con {_n(pg * 100)} % de probabilidad.")
        cortos["proy"] = "Proyección: " + corto_p
        pts.append("Proyección: " + elige(
            f"el cálculo da favoritos a los {fav}, por {_n(mg, 1)} puntos de diferencia y un marcador cercano al {_n(pr['pl'] if gana_l else pr['pv'])} a {_n(pr['pv'] if gana_l else pr['pl'])}.",
            f"los números ponen a los {fav} arriba por {_n(mg, 1)} puntos, más o menos {_n(pr['pl'] if gana_l else pr['pv'])} a {_n(pr['pv'] if gana_l else pr['pl'])}.")
            + f" Probabilidad de victoria: {_n(pg * 100)} %. Total esperado: {_n(pr['total'])} puntos.")

        lecturas = []
        for p in picks:
            m, sel, lin = p.get("mercado"), p.get("seleccion", ""), p.get("linea", "")
            val = _num(lin)
            if m == "Handicap" and val is not None:
                lado = _equipo_de(sel, vis, loc)
                if not lado:
                    continue
                if not _signo(lin):
                    avisos.append(f"El handicap «{lin}» no tiene signo: se tomó como +{abs(val):g}.")
                f_eq, nombre = (fv, nv) if lado == "v" else (fl, nl)
                marg_eq = -pr["margen"] if lado == "v" else pr["margen"]
                colchon = marg_eq + val
                cubre = sum(1 for x in f_eq["mar10"] if x + val > 0)
                linea_h = f"{nombre} {val:+g}"
                esp = (f"esperamos que ganen por {_n(abs(marg_eq), 1)}" if marg_eq >= 0
                       else f"esperamos que pierdan por {_n(abs(marg_eq), 1)}")
                if colchon >= 1:
                    cola = elige(f"así que te sobran {_pts(colchon)} de margen", f"y eso deja {_pts(colchon)} de colchón")
                elif colchon > -1:
                    cola = "un margen mínimo: no hay holgura"
                else:
                    cola = f"faltan {_pts(colchon)}"
                corto_h = f"{linea_h} {_veredicto(colchon)}: {esp}, {cola}."
                cortos["handicap"] = "Handicap: " + corto_h
                esp_v = (f"ganando por {_n(abs(marg_eq))}" if marg_eq >= 0.5 else f"perdiendo por {_n(abs(marg_eq))}" if marg_eq <= -0.5
                         else "en un partido cerrado")
                nn_ = _n(max(1, round(abs(colchon))))
                cola_h = f"sobran {nn_}" if colchon >= 1 else "muy justo" if colchon > -1 else f"faltan {nn_}"
                cola_hv = f"así que sobran {nn_} puntos" if colchon >= 1 else "y queda muy justo" if colchon > -1 else f"y le faltan {nn_} puntos"
                _viral(cortos, "_v_handicap", "Tu handicap", f"{linea_h}. Los vemos {esp_v}: {cola_h}.",
                       f"Ahora, tu jugada: {linea_h}. Los vemos {esp_v}, {cola_hv}.")
                pts.append("Handicap: " + corto_h[:-1] + f". Lo cubrió en {cubre} de sus últimos {len(f_eq['mar10'])} partidos.")
                lecturas.append(("el handicap", colchon))
            elif m == "Total" and val is not None:
                lt = abs(val)
                over = "menos" not in _norm(sel)
                ventaja = (pr["total"] - lt) if over else (lt - pr["total"])
                ov = [sum(1 for x in f["tot10"] if x > lt) for f in (fv, fl)]
                ns = [len(f["tot10"]) for f in (fv, fl)]
                lado = "Más" if over else "Menos"
                prom = f"el cálculo da {_n(pr['total'])} puntos"
                if ventaja >= 1:
                    cola = elige(f"hay {_pts(ventaja)} de colchón", f"te sobran {_pts(ventaja)}")
                elif ventaja > -1:
                    cola = "queda muy justo"
                else:
                    cola = f"faltan {_pts(ventaja)}"
                corto_t = f"{lado} de {lt:g} {_veredicto(ventaja)}: {prom}, {cola}."
                cortos["total"] = "Total: " + corto_t
                cola_t = (f"sobran {_n(max(1, round(ventaja)))}" if ventaja >= 1 else "muy justo" if ventaja > -1 else f"faltan {_n(round(-ventaja))}")
                cola_tv = f"así que sobran {_n(max(1, round(ventaja)))}" if ventaja >= 1 else "y queda muy justo" if ventaja > -1 else f"y le faltan {_n(round(-ventaja))}"
                _viral(cortos, "_v_total", "Tu total", f"{lado} de {lt:g}. El cálculo da {_n(pr['total'])}: {cola_t}.",
                       f"Y en el total: {lado.lower()} de {lt:g}. Nuestro cálculo da {_n(pr['total'])}, {cola_tv}.")
                pts.append("Total: " + corto_t[:-1] + f". Esa línea se pasó en {ov[0]} de {ns[0]} partidos de los {nv} y en {ov[1]} de {ns[1]} de los {nl}.")
                lecturas.append(("el total", ventaja))
            elif m == "Moneyline":
                lado = _equipo_de(sel, vis, loc)
                if lado:
                    pgm = p_loc if lado == "l" else 1 - p_loc
                    nm = nl if lado == "l" else nv
                    lecturas.append(("el moneyline", (pgm - 0.5) * 20))
                    txt_m = elige(f"los {nm} ganan según el cálculo, con {_n(pgm * 100)} % de probabilidad.",
                                  f"le damos {_n(pgm * 100)} % de probabilidad a los {nm}.")
                    cortos["moneyline"] = "Moneyline: " + txt_m
                    cortos["_v_moneyline"] = f"Tu moneyline: {nm} gana: {_n(pgm * 100)} %."
                    pts.append("Moneyline: " + txt_m)
        if lecturas:
            sol = [n for n, v in lecturas if v >= 3]
            jus = [n for n, v in lecturas if -1 < v < 3]
            mal = [n for n, v in lecturas if v <= -1]
            nm_ = lambda lst: " y ".join(x.replace("el ", "") for x in lst)
            cortos["_mal"] = bool(mal)
            if mal:
                cortos["_cierre"] = (f"Mi lectura: cuidado, {' y '.join(mal)} {'va' if len(mal) == 1 else 'van'} contra los números. ¿Tú qué ves?")
            elif len(sol) == len(lecturas):
                cortos["_cierre"] = elige("Mi lectura: los datos la respaldan. ¿Tú qué ves?", "Mi lectura: tiene respaldo. ¿La ves igual?")
            elif sol:
                cortos["_cierre"] = f"Mi lectura: {nm_(sol)} sólido, {nm_(jus)} más justo. ¿Tú qué ves?"
            else:
                cortos["_cierre"] = "Mi lectura: posible, pero con poco margen. ¿Tú qué ves?"
            if mal:
                res = f"cuidado, {' y '.join(mal)} {'va' if len(mal) == 1 else 'van'} en contra de los números."
                avisos.append("Alguna jugada queda en contra de la proyección: revisa o quita ese punto antes de publicar.")
            elif len(sol) == len(lecturas):
                res = elige("las jugadas tienen un respaldo claro en los datos.", "todo apunta en la misma dirección: los datos respaldan la jugada.")
            elif sol:
                res = f"{' y '.join(sol)} {'tiene' if len(sol) == 1 else 'tienen'} buen respaldo; {' y '.join(jus)} {'va' if len(jus) == 1 else 'van'} más justo."
            else:
                res = "la jugada es posible, pero con poco margen."
            pts.append("Resumen: " + res[0].upper() + res[1:])
    if pick_nm and lin_ph:
        hay_baja = any(j.get("rol") == "baja" for j in cortos.get("_jug", []))
        if hay_baja:
            cortos["_gancho"] = elige(f"{lin_ph}: hay una baja que cambia todo", f"Antes de {lin_ph}, mira esta baja",
                                      f"{lin_ph}: ojo con esta baja")
        elif cortos.get("_v_descanso"):
            cortos["_gancho"] = elige(f"{lin_ph}: ojo con cómo llegan estos dos", f"Antes de {lin_ph}, mira el cansancio")
        elif cortos.get("_mal"):
            cortos["_gancho"] = elige(f"{lin_ph}: los números dicen otra cosa", f"Ojo con {lin_ph}: no todo es lo que parece")
        else:
            cortos["_gancho"] = elige(f"{lin_ph}: ¿sale o no sale?", f"{lin_ph}: te cuento por qué")
        cortos["_gancho_alt"] = f"{lin_ph}: ¿sale o no sale?"          # si lo prometido no cabe en el video, se usa este
    return pts


def elegir_claves(cortos: dict, n: int = 5) -> list[str]:
    """Puntos para el video dinámico: bajas, forma, cansancio y luego tus jugadas (el marcador y la probabilidad van aparte)."""
    return [cortos[k] for k in ("bajas", "forma", "descanso", "handicap", "moneyline", "total") if cortos.get(k)][:n]


def elegir_cortos(cortos: dict, n: int = 4) -> list[str]:
    """Los n puntos más útiles para un video de 30 s: primero tus jugadas, luego bajas, forma y cansancio."""
    prioridad = ["handicap", "total", "moneyline", "bajas", "forma", "descanso", "proy"]
    orden_video = ["bajas", "forma", "descanso", "handicap", "moneyline", "total", "proy"]
    elegidos = [k for k in prioridad if cortos.get(k)][:n]
    return [cortos[k] for k in orden_video if k in elegidos]


def elegir_virales(cortos: dict, n: int = 6) -> list[str]:
    """Versión TikTok: líneas de unas 6 a 12 palabras. Primero el contexto (bajas, forma, lo que más llama la atención) y al final tu jugada."""
    prioridad = ["_v_handicap", "_v_total", "_v_moneyline", "_v_bajas", "_v_defensa", "_v_forma", "_v_casa", "_v_cara", "_v_descanso"]
    orden_video = ["_v_bajas", "_v_forma", "_v_defensa", "_v_casa", "_v_cara", "_v_descanso", "_v_handicap", "_v_moneyline", "_v_total"]
    elegidos = [k for k in prioridad if cortos.get(k)][:n]
    return [cortos[k] for k in orden_video if k in elegidos]


# ----------------------------------------------------------------------------------------------------------------------
# Entrada para la app (descarga los datos y llama a `construir`)
# ----------------------------------------------------------------------------------------------------------------------
def generar(vis: dict, loc: dict, picks: list[dict], fecha=None) -> dict:
    """vis / loc: dicts de nba_equipos._equipos() (id, nombre, abbr). Devuelve {texto, avisos}."""
    import nba
    import nba_equipos
    import nba_extra

    avisos: list[str] = []
    hoy = pd.Timestamp(fecha).normalize() if fecha else pd.Timestamp.now(tz=ET).tz_localize(None).normalize()

    t = rat = None
    try:
        g, t, rat, _, fallos = nba.cargar_liga([nba.temporada_actual()], False)
        if t is None:
            raise RuntimeError("sin datos")
        if fallos:
            avisos.append("Algunos datos de la temporada no se pudieron leer; los números pueden estar incompletos.")
        if len(t[t["Date"].dt.normalize() < hoy]) < 40:
            avisos.append("Todavía hay pocos partidos jugados: el rendimiento reciente es una muestra pequeña.")
    except Exception as e:  # noqa: BLE001
        avisos.append(f"No se pudieron leer los resultados de la temporada ({type(e).__name__}).")
        t = rat = None

    try:
        les = nba_extra.lesiones()
    except Exception:  # noqa: BLE001
        les = None

    plantillas = {}
    for e in (vis, loc):
        try:
            plantillas[e["id"]] = (nba_equipos._plantel(e["id"]), nba_equipos._promedios_plantel(e["id"]))
        except Exception:  # noqa: BLE001
            plantillas[e["id"]] = (None, None)
    if all(v[0] is None for v in plantillas.values()):
        avisos.append("No se pudo leer el plantel de ESPN: sin promedios de jugadores ni rotaciones.")

    cortos: dict = {}
    pts = construir(vis, loc, picks, t, rat, hoy, les, plantillas, avisos, cortos)
    avisos.append("La proyección usa el rendimiento reciente; ESPN puede tardar en reflejar una baja de último minuto. "
                  "Confirma las bajas antes de publicar.")
    return {"texto": "\n".join(pts[:12]), "texto_corto": "\n".join(elegir_cortos(cortos)),
            "texto_claves": "\n".join(elegir_claves(cortos)), "texto_viral": "\n".join(elegir_virales(cortos)),
            "gancho": cortos.get("_gancho"), "voz_map": cortos.get("_voz", {}), "gancho_alt": cortos.get("_gancho_alt"), "datos_al": cortos.get("_datos_al"), "cierre": cortos.get("_cierre"), "jugadores": cortos.get("_jug", []), "proyeccion": cortos.get("_proy"), "avisos": avisos}
