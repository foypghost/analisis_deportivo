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
        d = {"nombre": j["nombre"], "pos": j.get("pos", ""), "gp": gp, "mpg": p.get("MIN"), "ppg": p.get("PTS"),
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
# Texto
# ----------------------------------------------------------------------------------------------------------------------
def construir(vis, loc, picks, t, rat, hoy, les, plantillas, avisos=None, cortos=None):
    """Arma los puntos de la explicación. `plantillas` = {team_id: (plantel, promedios)}.
    Cada bloque es independiente: si falta un dato, ese punto no sale y se anota un aviso."""
    avisos = avisos if avisos is not None else []
    cortos = cortos if cortos is not None else {}
    pts = []
    fv = fl = None
    nv, nl = _corto(vis), _corto(loc)
    if t is not None and len(t):
        fv, fl = forma(t, vis["id"], hoy), forma(t, loc["id"], hoy)
    if fv is None or fl is None:
        avisos.append("No hay resultados de la temporada para uno de los equipos: solo se analizaron bajas y rotaciones.")
    rk = rangos(t, hoy) if fv and fl else {}

    # 1-2. Forma reciente
    for e, f, nombre in ((vis, fv, nv), (loc, fl, nl)):
        if not f:
            continue
        r = f"{nombre}: {f['g10']}-{f['p10']} en sus últimos {f['n10']}" if f["n10"] >= 5 else \
            f"{nombre}: {f['g']}-{f['p']} en la temporada"
        r += f" (racha de {_veces(f['racha'], 'victoria' if f['racha_gana'] else 'derrota', 'victorias' if f['racha_gana'] else 'derrotas')})" \
            if f["racha"] >= 3 else ""
        r += f", margen medio {_s(f['m10'] if f['n10'] >= 5 else f['m_temp'])}"
        if e["id"] in rk:
            a, d, n_eq = rk[e["id"]]
            r += f"; ataque #{a} ({_f(f['pf'])}) y defensa #{d} ({_f(f['pc'])})"
        pts.append(r + ".")

    if fv and fl:
        usa10 = fv["n10"] >= 5 and fl["n10"] >= 5
        cortos["forma"] = (f"{'Últimos 10' if usa10 else 'Temporada'}: " +
                           " · ".join(f"{nm} {f['g10' if usa10 else 'g']}-{f['p10' if usa10 else 'p']} ({_s(f['m10' if usa10 else 'm_temp'])})"
                                      for nm, f in ((nv, fv), (nl, fl))) + ".")
        raros = [f"{nm} {'en back-to-back' if f['b2b'] else 'con 3 partidos en 4 noches'}"
                 for nm, f in ((nv, fv), (nl, fl)) if f["b2b"] or f["tres4"]]
        if raros:
            cortos["descanso"] = "Cansancio: " + " y ".join(raros) + "."

    # 3. Local / visita
    if fv and fl and fv["Visita"]["n"] >= 3 and fl["Local"]["n"] >= 3:
        a, b = fv["Visita"], fl["Local"]
        pts.append(f"Como visita {nv} va {a['g']}-{a['n'] - a['g']} (margen {_s(a['m'])}); {nl} en casa va "
                   f"{b['g']}-{b['n'] - b['g']} (margen {_s(b['m'])}).")

    # 4. Descanso
    if fv and fl:
        pts.append(f"Descanso: {nv}, {_desc(fv)}; {nl}, {_desc(fl)}.")

    # 5. Cara a cara de esta temporada
    if fv is not None and t is not None:
        h = t[(t["EquipoId"] == vis["id"]) & (t["Rival"] == loc["nombre"]) & (t["Date"].dt.normalize() < hoy)]
        if len(h):
            r = h.sort_values("Date").iloc[-1]
            gan = nv if r["Gana"] else nl
            sede = nv if r["Condicion"] == "Local" else nl
            pts.append(f"Cara a cara esta temporada: ganaron los {gan} {int(max(r['PF'], r['PC']))}-{int(min(r['PF'], r['PC']))}"
                       f" (partido en casa de los {sede}).")

    # 6-7. Bajas
    js = {}
    for e, nombre in ((vis, nv), (loc, nl)):
        pl, pr = plantillas.get(e["id"], (None, None))
        if pl is None and les is None:
            continue
        js[e["id"]] = jugadores_equipo(pl, pr, les, e["nombre"])
        bajas, perdidos, clave = resumen_bajas(js[e["id"]])
        if not bajas:
            if les is not None:
                pts.append(f"Los {nombre} no tienen bajas reportadas por ESPN.")
            continue
        rel = [j for j in bajas if (j["mpg"] or 0) >= 15 or (j["ppg"] or 0) >= 8 or j["ppg"] is None][:1]
        if rel:
            partes = []
            for j in rel:
                st_ = "sin" if j["prob"] >= 0.75 else "con duda de"
                partes.append(f"{st_} {_jug(j['nombre'])}" + (f" ({j['ppg']:.1f} pts)" if j["ppg"] is not None else ""))
            cortos.setdefault("_bajas", []).append(f"{nombre} " + " y ".join(partes))
        top = "; ".join(_tag(j) for j in bajas[:4])
        extra = f" y {len(bajas) - 4} más" if len(bajas) > 4 else ""
        imp = f" En juego: unos {_f(perdidos, 0)} pts por partido de su ataque." if perdidos >= 8 else ""
        pts.append(f"Bajas de los {nombre}: {top}{extra}.{imp}")
    if les is None:
        avisos.append("No se pudo leer la lista de lesiones de ESPN: revisa las bajas antes de publicar.")

    if cortos.get("_bajas"):
        cortos["bajas"] = "Bajas: " + "; ".join(cortos.pop("_bajas")) + "."

    # 8. Rotación
    for e, nombre in ((vis, nv), (loc, nl)):
        if e["id"] not in js:
            continue
        cambios, prof = rotacion(js[e["id"]])
        if cambios:
            txt = ", ".join(f"sin {_jug(a['nombre'])} sube {_jug(b['nombre'])} ({b['mpg']:.0f} min)" for a, b in cambios[:2])
            pts.append(f"Rotación de los {nombre}: {txt}; quedan {prof} jugadores en rotación.")
        elif prof is not None and prof <= 7:
            pts.append(f"Rotación corta en los {nombre}: solo {prof} jugadores con 12 o más minutos.")

    # 9. Proyección y jugadas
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
        txt = f"Proyección: {fav} por {_f(abs(pr['margen']))} (≈ {_f(pr['pl'], 0)}-{_f(pr['pv'], 0)}), total cerca de {_f(pr['total'])}"
        pg = p_loc if gana_l else 1 - p_loc
        txt += f"; probabilidad de {fav}: {_f(pg * 100, 0)} %"
        pts.append(txt + ".")
        cortos["proy"] = f"Proyección: {fav} por {_f(abs(pr['margen']))}, total cerca de {_f(pr['total'])}."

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
                pts.append(f"Handicap {nombre} {val:+g}: la proyección da {_s(marg_eq)} y deja {_s(colchon)} pts de colchón; "
                           f"lo cubrió en {cubre} de sus últimos {len(f_eq['mar10'])}.")
                cortos["handicap"] = f"Handicap {nombre} {val:+g}: proyección {_s(marg_eq)}, colchón {_s(colchon)} pts."
                lecturas.append(("handicap", colchon))
            elif m == "Total" and val is not None:
                lt = abs(val)
                over = "menos" not in _norm(sel)
                ventaja = (pr["total"] - lt) if over else (lt - pr["total"])
                ov = [sum(1 for x in f["tot10"] if x > lt) for f in (fv, fl)]
                ns = [len(f["tot10"]) for f in (fv, fl)]
                lado = "Más" if over else "Menos"
                pts.append(f"Total {lado.lower()} de {lt:g}: proyección {_f(pr['total'])} ({_s(pr['total'] - lt)} vs la línea); "
                           f"se pasó en {ov[0]} de {ns[0]} de {nv} y {ov[1]} de {ns[1]} de {nl}.")
                cortos["total"] = f"Total {lado.lower()} de {lt:g}: proyección {_f(pr['total'])} ({_s(pr['total'] - lt)})."
                lecturas.append(("total", ventaja))
            elif m == "Moneyline":
                lado = _equipo_de(sel, vis, loc)
                if lado:
                    pg = p_loc if lado == "l" else 1 - p_loc
                    lecturas.append(("moneyline", (pg - 0.5) * 20))
                    cortos["moneyline"] = f"Moneyline {nl if lado == 'l' else nv}: {_f(pg * 100, 0)} % de probabilidad."
                    pts.append(f"Moneyline {nl if lado == 'l' else nv}: {_f(pg * 100, 0)} % de probabilidad según la proyección.")
        if lecturas:
            def juicio(v):
                return ("con respaldo claro" if v >= 3 else "con respaldo moderado" if v >= 1 else
                        "muy ajustado" if v > -1 else "en contra de los datos")
            pts.append("Lectura: " + ", ".join(f"{k} {juicio(v)}" for k, v in lecturas) + ".")
            if any(v <= -1 for _, v in lecturas):
                avisos.append("Alguna jugada queda en contra de la proyección: revisa o quita ese punto antes de publicar.")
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
            "texto_claves": "\n".join(elegir_claves(cortos)), "proyeccion": cortos.get("_proy"), "avisos": avisos}
