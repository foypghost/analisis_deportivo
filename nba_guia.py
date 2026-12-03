"""Análisis del partido NBA en cinco partes: métricas avanzadas, táctica, contexto, plantilla y conclusión.

De aquí salen los números de los dos equipos: ritmo y puntos por 100 posesiones, los cuatro factores, desde dónde tira cada uno y qué
permite, cómo juega, la banca, quiénes cierran los partidos parejos, los factores que más pesan hoy y las rachas que engañan.

Solo cuentas sobre box scores y jugadas que la app ya descarga: aquí no hay Streamlit, red ni HTML (ver test_nba_guia.py).
Es información para leer el partido: medido en 917 partidos, nada de esto acierta más que la línea de las casas, que ya lo incluye,
así que no mueve los porcentajes. ESPN no publica quién defiende a quién ni el pick-and-roll: eso no se inventa.
"""
import math

_DEC = 0.95              # cada partido anterior pesa un 5 % menos (igual que en el pronóstico)
_MIN_JUEGOS = 5
ZONAS = (("pintura", "Pintura", 2), ("media", "Media distancia", 2), ("esquina", "Triple de esquina", 3), ("frente", "Triple de frente", 3))
FACTORES = (("efg", "Acierto de tiro (eFG%)", True), ("tov", "Pérdidas (TOV%)", False),
            ("orb", "Rebote ofensivo (ORB%)", True), ("ftr", "Libres por cada 100 tiros", True))


# --- Jugadas de un partido -----------------------------------------------------------------------------------------
def _seg(p):
    """Segundos que faltan en el cuarto: «5:04» → 304, «31.7» → 31.7."""
    try:
        m, _, s = str((p.get("clock") or {}).get("displayValue") or "").rpartition(":")
        return 60 * int(m or 0) + float(s)
    except ValueError:
        return None


def _ids(p):
    return [str(((x or {}).get("athlete") or {}).get("id") or "") for x in p.get("participants") or []]


def _asistencias(plays):
    """{pasador: {receptor: asistencias}}."""
    out = {}
    for p in plays:
        part = _ids(p)
        if not p.get("scoringPlay") or len(part) < 2 or "assist" not in str(p.get("text") or "").lower():
            continue
        rec, pas = part[:2]                             # el primero encesta, el segundo asiste
        if pas and rec and pas != rec:
            out.setdefault(pas, {})
            out[pas][rec] = out[pas].get(rec, 0) + 1
    return out


def _tiros(plays):
    """{equipo: {zona: [tiros, aciertos]}}. El aro está en x=25, y=0 (en pies)."""
    out = {}
    for p in plays:
        c, tid = p.get("coordinate") or {}, str((p.get("team") or {}).get("id") or "")
        if not p.get("shootingPlay") or not tid or "free throw" in str((p.get("type") or {}).get("text") or "").lower():
            continue
        try:
            x, y = abs(float(c["x"]) - 25), float(c["y"])
        except (KeyError, TypeError, ValueError):
            continue
        if x > 30 or not -6 <= y <= 94:                 # sin coordenada real
            continue
        if p.get("pointsAttempted") == 3:
            z = "esquina" if x >= 21 and y <= 9 else "frente"
        else:
            z = "pintura" if x <= 8 and y <= 14 else "media"
        t = out.setdefault(tid, {}).setdefault(z, [0, 0])
        t[0] += 1
        t[1] += bool(p.get("scoringPlay"))
    return out


def _cierran(plays):
    """Jugadores que estuvieron en cancha al menos la mitad de los últimos 5 minutos, si el partido llegó parejo (5 puntos o menos).

    None si no llegó parejo. ESPN no da el quinteto con que empieza el cuarto: quien aparece jugando o sale sin haber entrado ya estaba."""
    q4 = [(s, p) for p in plays if (p.get("period") or {}).get("number") == 4 and (s := _seg(p)) is not None]
    if not any(s <= 300 and abs((p.get("homeScore") or 0) - (p.get("awayScore") or 0)) <= 5 for s, p in q4):
        return None
    desde, jugado, fuera = {}, {}, set()
    for s, p in q4:
        tipo, part = str((p.get("type") or {}).get("text") or "").lower(), _ids(p)
        if "substitution" in tipo and len(part) >= 2:
            entra, sale = part[:2]
            jugado[sale] = jugado.get(sale, 0) + max(0, min(300, desde.pop(sale, 0 if sale in fuera else 720)) - min(300, s))
            fuera.add(sale)
            desde[entra] = s
        elif "technical" not in tipo and "ejection" not in tipo:
            for i in part:
                if i and i not in fuera:
                    desde.setdefault(i, 720)
    for i, s in desde.items():
        jugado[i] = jugado.get(i, 0) + min(300, s)
    return sorted(i for i, s in jugado.items() if i and s >= 150)


def resumir_jugadas(plays) -> dict:
    """Lo que se guarda de las jugadas de un partido terminado."""
    return {"a": _asistencias(plays), "z": _tiros(plays), "c": _cierran(plays)}


# --- Un equipo -----------------------------------------------------------------------------------------------------
def _f(v):
    return float(v) if isinstance(v, (int, float)) and v == v else 0.0


def _pond(vals):
    vals = [v for v in vals if v is not None]
    if len(vals) < _MIN_JUEGOS:
        return None
    w = [_DEC ** (len(vals) - 1 - i) for i in range(len(vals))]
    return sum(a * b for a, b in zip(vals, w)) / sum(w)


def _factores(a, b):
    """Los cuatro factores de `a` contra `b` (box score de equipo), en %; {} si falta algún dato."""
    if any(a.get(k) is None for k in ("fga", "fgm", "tpm", "fta", "oreb", "tov")) or b.get("dreb") is None or not a["fga"]:
        return {}
    pos = a["fga"] + 0.44 * a["fta"] + a["tov"]
    return {"efg": 100 * (a["fgm"] + 0.5 * a["tpm"]) / a["fga"], "tov": 100 * a["tov"] / pos,
            "orb": 100 * a["oreb"] / max(a["oreb"] + b["dreb"], 1), "ftr": 100 * a["fta"] / a["fga"]}


def _estilo(a):
    """Cómo juega `a` (box score de equipo): pases, triples, pintura, contraataque, robos y tapones; {} si falta algún dato."""
    if any(a.get(k) is None for k in ("fga", "fgm", "tpm", "tpa", "ftm", "fta", "ast", "paint", "fb", "stl", "blk")) or not a["fga"] or not a["fgm"]:
        return {}
    return {"ts": 50 * (2 * a["fgm"] + a["tpm"] + a["ftm"]) / (a["fga"] + 0.44 * a["fta"]), "ast": 100 * a["ast"] / a["fgm"],
            "tri": 100 * a["tpa"] / a["fga"], "paint": a["paint"], "fb": a["fb"], "stl": a["stl"], "blk": a["blk"]}


def _triples(cajas):
    """(acierto en triples de los últimos 5 partidos, el de toda la ventana) en %; None con pocos partidos."""
    v = [(a["tpm"], a["tpa"]) for a in cajas if a.get("tpa") and a.get("tpm") is not None]
    return tuple(100 * sum(m for m, _ in x) / sum(n for _, n in x) for x in (v[-5:], v)) if len(v) >= 12 else None


def equipo(serie, cajas, jugadas, tid) -> dict:
    """Los números de un equipo en la ventana; cada dato es None si no hay partidos suficientes.

    ritmo, ortg, drtg, net · f / fr = cuatro factores y estilo de juego, propios y lo que permite · z / zr = puntos por partido desde
    cada zona, propios y permitidos · s / sr = de cada 100 tiros, cuántos son desde cada zona · t3 / t3r = racha de triples propia y de sus
    rivales · banca = puntos de los suplentes · cierre = quiénes terminan los partidos parejos."""
    tid = str(tid)
    prop, conc, z, zr, s, sr, banca, nombres, veces = {}, {}, {}, {}, {}, {}, [], {}, {}
    mias, suyas = [], []
    parejos = ganados = 0
    for g, c, jg in zip(serie, cajas, jugadas):
        eq = (c or {}).get("equipos") or {}
        riv = next((k for k in eq if k != tid), None)
        if tid in eq and riv:
            mias.append(eq[tid])
            suyas.append(eq[riv])
            for dest, d in ((prop, {**_factores(eq[tid], eq[riv]), **_estilo(eq[tid])}), (conc, {**_factores(eq[riv], eq[tid]), **_estilo(eq[riv])})):
                for k, v in d.items():
                    dest.setdefault(k, []).append(v)
        mios = [x for x in (c or {}).get("jugadores") or [] if _f(x.get("MIN")) > 0 and str(x.get("team_id")) == tid]
        if len(mios) >= 5 and any(x.get("Titular") for x in mios):
            banca.append(sum(_f(x.get("PTS")) for x in mios if not x.get("Titular")))
        tiros = (jg or {}).get("z") or {}
        if tid in tiros and len(tiros) == 2:
            otro = next(k for k in tiros if k != tid)
            for k, _, pts in ZONAS:
                z.setdefault(k, []).append(pts * tiros[tid].get(k, (0, 0))[1])
                zr.setdefault(k, []).append(pts * tiros[otro].get(k, (0, 0))[1])
                for dest, e in ((s, tid), (sr, otro)):
                    dest.setdefault(k, []).append(100 * tiros[e].get(k, (0, 0))[0] / max(sum(n for n, _ in tiros[e].values()), 1))
        ids = {str(x.get("id")): x.get("Jugador", "") for x in mios}
        fin = [i for i in (jg or {}).get("c") or [] if i in ids]
        if fin:
            parejos += 1
            ganados += _f(g.get("pf")) > _f(g.get("pc"))
            for i in fin:
                veces[i], nombres[i] = veces.get(i, 0) + 1, ids[i]
    o, d = _pond([g.get("ortg") for g in serie]), _pond([g.get("drtg") for g in serie])
    prom = lambda dic: {k: _pond(v) for k, v in dic.items()}                                        # noqa: E731
    return {"ritmo": _pond([g.get("ritmo") for g in serie]), "ortg": o, "drtg": d, "net": None if None in (o, d) else o - d,
            "f": prom(prop), "fr": prom(conc), "z": prom(z), "zr": prom(zr), "s": prom(s), "sr": prom(sr), "banca": _pond(banca),
            "t3": _triples(mias), "t3r": _triples(suyas),
            "cierre": {"n": parejos, "g": ganados, "p": parejos - ganados,
                       "jug": [(nombres[i], n) for i, n in sorted(veces.items(), key=lambda x: -x[1])]} if parejos >= 3 else None}


def cruce(a, b, propio, concede, filas):
    """[(nombre, esperado del local, esperado de la visita, ¿más es mejor?)]: lo que hace cada uno con lo que el otro concede."""
    out = []
    for k, nombre, mas in filas:
        v = [a[propio].get(k), b[concede].get(k), b[propio].get(k), a[concede].get(k)]
        if None not in v:
            out.append((nombre, (v[0] + v[1]) / 2, (v[2] + v[3]) / 2, mas))
    return out


def duelos_clave(a, b, maximo=2) -> list:
    """Los cruces de zona donde más se juega el partido: [{lado: «l»/«v» que ataca, zona, hace, concede, choque}].

    Se compara con el promedio de los dos equipos (lo que anotan y lo que conceden desde esa zona). Ventaja = anota mucho desde ahí y
    el rival concede mucho; choque = anota mucho y el rival lo defiende muy bien."""
    out = []
    for k, nombre, _ in ZONAS:
        v = [a["z"].get(k), a["zr"].get(k), b["z"].get(k), b["zr"].get(k)]
        if None in v or sum(v) < 12:                     # menos de 3 puntos por partido desde ahí: no decide nada
            continue
        base = sum(v) / 4
        for lado, hace, concede in (("l", v[0], v[3]), ("v", v[2], v[1])):
            x, y = hace - base, concede - base
            if x >= max(1.0, 0.05 * base) and abs(y) >= max(1.0, 0.05 * base):
                out.append({"lado": lado, "zona": nombre, "hace": hace, "concede": concede, "choque": y < 0, "peso": x + abs(y)})
    por_zona = {}
    for d in sorted(out, key=lambda d: -d["peso"]):
        por_zona.setdefault(d["zona"], d)
    return list(por_zona.values())[:maximo]


# --- Conclusión -----------------------------------------------------------------------------------------------------
# puntos de margen que vale cada unidad de ventaja esperada en los cuatro factores (medido en 917 partidos)
_PUNTOS = {"efg": 1.81, "tov": -1.53, "orb": 0.66, "ftr": 0.2}


def decisivos(a, b, otros=(), maximo=3) -> list:
    """[(clave, puntos a favor del local, cifra del local, cifra de la visita)] de lo que más inclina el partido, de más a menos.

    `otros` = [(clave, puntos a favor del local)] de lo que no sale del juego: bajas, cansancio, localía."""
    out = [(k, p, None, None) for k, p in otros]
    fx = {n: (x, y) for n, x, y, _ in cruce(a, b, "f", "fr", FACTORES)}
    out += [(k, _PUNTOS[k] * (fx[n][0] - fx[n][1]), *fx[n]) for k, n, _ in FACTORES if n in fx]
    return sorted((x for x in out if abs(x[1]) >= 0.5), key=lambda x: -abs(x[1]))[:maximo]


def trampas(nombres, equipos, pj=(None, None), ausentes=((), ()), p_paliza=0.0, maximo=4) -> list:
    """Números que engañan en este partido, en texto. Medido en partidos pasados: ni las rachas de triples ni la de finales parejos se mantienen."""
    out = []
    for ab, e, n, aus in zip(nombres, equipos, pj, ausentes):
        for k, txt in (("t3", "{ab} acertó el {u:.0f}% de sus triples en los últimos 5 partidos y suele acertar el {m:.0f}%: {fin}"),
                       ("t3r", "Los rivales de {ab} acertaron el {u:.0f}% de triples en los últimos 5 partidos, cuando suelen acertar el {m:.0f}%: {fin}")):
            u, m = e.get(k) or (0, 0)
            if abs(u - m) >= 4:
                fin = "esa racha no suele durar" if k == "t3" else "su defensa parece " + ("mejor" if u < m else "peor") + " de lo que es"
                out.append((abs(u - m), txt.format(ab=ab, u=u, m=m, fin=fin)))
        c = e.get("cierre")
        if c and c["n"] >= 5 and not 0.25 < c["g"] / c["n"] < 0.75:
            out.append((4.5, f'{ab} ganó {c["g"]} de {c["n"]} finales parejos: con más partidos eso suele acercarse a la mitad'))
        if n is not None and n < 15:
            out.append((5, f"{ab} lleva solo {n} partidos: parte de sus números son de la temporada pasada"))
        if aus:
            out.append((9, f'Los números de {ab} incluyen partidos con {" y ".join(aus[:2])}, que hoy no {"juega" if len(aus) == 1 else "juegan"}'))
    if p_paliza >= 0.3:
        out.append((8, f"Hay un {p_paliza:.0%} de opciones de paliza: los titulares pueden jugar menos minutos"))
    return [t for _, t in sorted(out, key=lambda x: -x[0])[:maximo]]


# --- Momento de la temporada ----------------------------------------------------------------------------------------
def momento(dia, pj) -> tuple:
    """(etapa, qué suele pasar en ella) según la fecha y los partidos que lleva cada equipo."""
    if dia.month in (4, 5, 6) and (dia.month > 4 or dia.day >= 14):
        return "Playoffs y play-in", "rotaciones cortas y titulares con más minutos"
    if pj is not None and pj < 15:
        return "Inicio de temporada", "los entrenadores aún prueban rotaciones: los promedios dicen menos"
    if (dia.month == 1 and dia.day >= 20) or (dia.month == 2 and dia.day <= 12):
        return "Mercado de traspasos", "puede haber cambios de plantel y jugadores reservados"
    if dia.month in (3, 4):
        return "Tramo final", "pesa lo que se juega cada uno: posición, play-in o dar minutos a los jóvenes"
    return "Media temporada", "rotaciones ya definidas"


def objetivo(puesto, dia) -> str:
    """Qué pelea un equipo con ese puesto en su conferencia."""
    if not puesto:
        return ""
    zona = "puesto directo a playoffs" if puesto <= 6 else "zona de play-in" if puesto <= 10 else "fuera del play-in"
    if puesto > 12 and dia.month in (3, 4):
        zona += ", sin mucho en juego"
    return zona


def redondo(x, dec=1):
    """Número con un signo menos de verdad; «—» si no hay dato."""
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{dec}f}".replace("-", "−")
