"""Box en vivo de un partido de la NBA o de fútbol, como el marcador de un buscador.

Arriba, la competición y el reloj; luego los dos equipos con el marcador, y los cuartos (NBA) o los goles y las rojas (fútbol).
Debajo, una pestaña por equipo con la tabla de sus jugadores y otra con las estadísticas de los dos.

Todo sale del resumen del partido de ESPN: un solo pedido, guardado 20 s. Lo que ESPN no trae no se muestra; no se inventa nada.
`leer_nba` y `leer_futbol` no usan Streamlit (se pueden probar sin pantalla); `mostrar` dibuja.
"""
import html
import re

import streamlit as st

from common import get_json

NBA_RESUMEN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
FUT_RESUMEN = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/summary"

_e = html.escape

# (clave de ESPN, encabezado, qué es)
COLS_NBA = [("minutes", "MIN", "Minutos"), ("points", "PTS", "Puntos"),
            ("fieldGoalsMade-fieldGoalsAttempted", "TC", "Tiros de campo (anotados-intentos)"),
            ("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "3P", "Triples (anotados-intentos)"),
            ("freeThrowsMade-freeThrowsAttempted", "TL", "Tiros libres (anotados-intentos)"),
            ("rebounds", "REB", "Rebotes"), ("assists", "AST", "Asistencias"), ("steals", "ROB", "Robos"), ("blocks", "TAP", "Tapones"),
            ("turnovers", "PER", "Pérdidas"), ("fouls", "FAL", "Faltas personales"), ("plusMinus", "+/-", "Más/menos con él en cancha")]
COLS_FUT = [("totalGoals", "G", "Goles"), ("goalAssists", "A", "Asistencias"), ("totalShots", "TIR", "Tiros"),
            ("shotsOnTarget", "PUE", "Tiros a puerta"), ("foulsCommitted", "FC", "Faltas cometidas"), ("foulsSuffered", "FR", "Faltas recibidas"),
            ("offsides", "FJ", "Fueras de juego"), ("yellowCards", "TA", "Tarjetas amarillas"), ("redCards", "TR", "Tarjetas rojas"),
            ("saves", "ATA", "Atajadas")]
_LIDERES_NBA = ("points", "rebounds", "assists")      # en negrita el más alto de su equipo
_LIDERES_FUT = ("totalGoals", "goalAssists", "totalShots", "shotsOnTarget")

# estadísticas de equipo: (clave, etiqueta, ¿menos es mejor?)
_EQ_NBA = [("fieldGoalsMade-fieldGoalsAttempted", "Tiros de campo", False), ("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "Triples", False),
           ("freeThrowsMade-freeThrowsAttempted", "Tiros libres", False), ("totalRebounds", "Rebotes", False),
           ("offensiveRebounds", "Rebotes ofensivos", False), ("assists", "Asistencias", False), ("steals", "Robos", False),
           ("blocks", "Tapones", False), ("totalTurnovers", "Pérdidas", True), ("fouls", "Faltas", True),
           ("pointsInPaint", "Puntos en la pintura", False), ("fastBreakPoints", "Puntos de contraataque", False),
           ("largestLead", "Mayor ventaja", False)]
_PCT_NBA = {"fieldGoalsMade-fieldGoalsAttempted": "fieldGoalPct", "threePointFieldGoalsMade-threePointFieldGoalsAttempted": "threePointFieldGoalPct",
            "freeThrowsMade-freeThrowsAttempted": "freeThrowPct"}
_EQ_FUT = [("possessionPct", "Posesión", False), ("totalShots", "Tiros", False), ("shotsOnTarget", "Tiros a puerta", False),
           ("wonCorners", "Córners", False), ("foulsCommitted", "Faltas", True), ("yellowCards", "Amarillas", True),
           ("redCards", "Rojas", True), ("offsides", "Fueras de juego", True), ("saves", "Atajadas", None),
           ("totalPasses", "Pases", False), ("pases_pct", "Precisión de pase", False)]      # None: ningún lado es «mejor»

_POS_NBA = {"PG": "B", "G": "B", "SG": "E", "GF": "E", "SF": "A", "F": "A", "PF": "AP", "FC": "AP", "C": "P"}
_RAZONES = {"COACH'S DECISION": "decisión del técnico", "DNP-COACH'S DECISION": "decisión del técnico"}
_RONDAS = (("quarterfinal", "Cuartos de final"), ("semifinal", "Semifinal"), ("championship", "Final"), ("round of 16", "Octavos de final"),
           ("round of 32", "Dieciseisavos de final"), ("final", "Final"))


# ---------------------------------------------------------------------------------------------------------------- lectura
def _num(txt):
    """'40-88' -> 40.0; '42.6' -> 42.6; '+9' -> 9.0; None si no hay número."""
    m = re.search(r"-?\d+(?:\.\d+)?", str(txt or ""))
    return float(m.group()) if m else None


def _logo(tm):
    url = next((x.get("href") for x in tm.get("logos") or [] if x.get("href")), None) or tm.get("logo") or ""
    return url if str(url).startswith("https://") and not any(c in url for c in "\"'<> ") else ""


def _cabecera(s):
    """(competición, estado de ESPN, {home/away: equipo}) del encabezado del resumen."""
    c = ((s.get("header") or {}).get("competitions") or [{}])[0]
    eqs = {}
    for t in c.get("competitors") or []:
        tm = t.get("team") or {}
        rec = next((r.get("summary") or r.get("displayValue") for r in t.get("record") or t.get("records") or []
                    if r.get("type") in ("total", None)), None)
        eqs[t.get("homeAway")] = {"id": str(tm.get("id") or ""), "abrev": tm.get("abbreviation") or "", "logo": _logo(tm),
                                  "nombre": tm.get("displayName") or tm.get("name") or "?", "corto": tm.get("name") or tm.get("displayName") or "?",
                                  "marcador": t.get("score"), "record": rec, "gano": t.get("winner"),
                                  "parciales": [x.get("displayValue") for x in t.get("linescores") or []]}
    return c, eqs


def _nota(c):
    """La ronda o fase del partido («Cuartos de final»), si ESPN la publica; '' si no."""
    for n in c.get("notes") or []:
        if n.get("type") == "event-ingest-note":
            continue
        txt = str(n.get("headline") or n.get("text") or "")
        for clave, es in _RONDAS:
            if clave in txt.lower():
                return es
        return txt.split(" - ")[-1].strip()
    return ""


def _reloj_nba(c):
    """('C4 - 5:37', en juego) / ('Descanso', True) / ('Final', False)."""
    est = c.get("status") or {}
    tipo = est.get("type") or {}
    per = int(est.get("period") or 0)
    nom = f"C{per}" if per <= 4 else "TP" if per == 5 else f"TP{per - 4}"
    if tipo.get("state") == "post":
        return ("Final (TP)" if per > 4 or "OT" in str(tipo.get("shortDetail") or "") else "Final"), False
    if tipo.get("state") != "in":
        return "Por empezar", False
    if tipo.get("name") == "STATUS_HALFTIME":
        return "Descanso", True
    if tipo.get("name") == "STATUS_END_PERIOD":
        return f"Fin del {nom}", True
    reloj = est.get("displayClock")
    return (f"{nom} - {reloj}" if per and reloj else str(tipo.get("shortDetail") or "En juego")), True


def _reloj_fut(c):
    """("67'", en juego) / ('Descanso', True) / ('Final', False)."""
    est = c.get("status") or {}
    tipo = est.get("type") or {}
    corto = str(tipo.get("shortDetail") or "")
    if tipo.get("state") == "post":
        return {"AET": "Final (prórroga)", "FT-Pens": "Final (penales)"}.get(corto, "Final"), False
    if tipo.get("state") != "in":
        return "Por empezar", False
    if tipo.get("name") == "STATUS_HALFTIME" or corto == "HT":
        return "Descanso", True
    if "SHOOTOUT" in str(tipo.get("name") or ""):
        return "Penales", True
    return str(est.get("displayClock") or corto or "En juego"), True


def _comparar(a, b, menos_mejor):
    """Qué lado resaltar en las estadísticas de equipo: -1 izquierda, 1 derecha, 0 ninguno."""
    if a is None or b is None or a == b or menos_mejor is None:
        return 0
    return (-1 if a < b else 1) if menos_mejor else (-1 if a > b else 1)


def leer_nba(s):
    """El box de un resumen de ESPN de la NBA, o None si no trae los equipos. Local a la izquierda, como en el resto de la app."""
    c, eqs = _cabecera(s)
    if "home" not in eqs or "away" not in eqs:
        return None
    izq, der = eqs["home"], eqs["away"]
    reloj, vivo = _reloj_nba(c)
    nota = _nota(c)
    notas_txt = " ".join(str(n.get("headline") or n.get("text") or "") for n in c.get("notes") or [])
    tipo_temp = ((s.get("header") or {}).get("season") or {}).get("type")
    comp = "NBA Cup" if "cup" in notas_txt.lower() else "Playoffs NBA" if tipo_temp == 3 else "NBA"
    for blk in (s.get("boxscore") or {}).get("players") or []:
        tid = str((blk.get("team") or {}).get("id") or "")
        eq = izq if tid == izq["id"] else der if tid == der["id"] else None
        g = (blk.get("statistics") or [{}])[0]
        claves = g.get("keys") or []
        if eq is None or not claves:
            continue
        jug, fuera = [], []
        for a in g.get("athletes") or []:
            at = a.get("athlete") or {}
            nombre = at.get("displayName") or at.get("shortName") or "?"
            if a.get("didNotPlay") or not a.get("stats"):
                razon = str(a.get("reason") or "").strip()
                fuera.append((at.get("shortName") or nombre, _RAZONES.get(razon.upper(), razon.lower())))
                continue
            pos = str((at.get("position") or {}).get("abbreviation") or "").upper().replace("-", "")
            jug.append({"nombre": nombre, "dorsal": str(at.get("jersey") or ""), "pos": _POS_NBA.get(pos, pos),
                        "titular": bool(a.get("starter")), "en_cancha": bool(a.get("active")) if vivo else False,
                        "datos": dict(zip(claves, a.get("stats") or [])), "marcas": ["Expulsado"] if a.get("ejected") else []})
        eq["jugadores"], eq["no_jugaron"] = jug, fuera
        eq["totales"] = dict(zip(claves, g.get("totals") or [])) or None
    stats = []
    por_eq = {str((t.get("team") or {}).get("id") or ""): {x.get("name"): x.get("displayValue") for x in t.get("statistics") or []}
              for t in (s.get("boxscore") or {}).get("teams") or []}
    a_, b_ = por_eq.get(izq["id"], {}), por_eq.get(der["id"], {})
    for clave, etq, menos in _EQ_NBA:
        if a_.get(clave) in (None, "") or b_.get(clave) in (None, ""):
            continue
        ta, tb = str(a_[clave]), str(b_[clave])
        if clave in _PCT_NBA and a_.get(_PCT_NBA[clave]) and b_.get(_PCT_NBA[clave]):
            ta, tb = f"{ta} ({a_[_PCT_NBA[clave]]}%)", f"{tb} ({b_[_PCT_NBA[clave]]}%)"
        na, nb = _num(a_[clave]), _num(b_[clave])
        stats.append((etq, ta, tb, na, nb, _comparar(na, nb, menos)))
    n = max(len(izq["parciales"]), len(der["parciales"]))
    return {"deporte": "nba", "comp": comp, "nota": nota, "reloj": reloj, "vivo": vivo, "equipos": [izq, der],
            "etq_parciales": [str(k + 1) if k < 4 else "TP" if k == 4 else f"TP{k - 3}" for k in range(n)],
            "cols": COLS_NBA, "lideres": _LIDERES_NBA, "stats": stats}


def _pos_fut(abbr):
    a = str(abbr or "").upper().split("-")[0]
    if a in ("G", "GK"):
        return "POR"
    if a in ("CD", "CB", "LB", "RB", "D", "SW", "LWB", "RWB", "WB"):
        return "DEF"
    if a in ("CM", "LM", "RM", "DM", "AM", "M", "CDM", "CAM"):
        return "MED"
    if a in ("CF", "F", "ST", "LW", "RW", "S", "FW"):
        return "DEL"
    return ""


def _tarjetas_fut(plays):
    """Las amarillas y rojas del jugador, con su minuto. (Los goles no salen de aquí: ESPN pega la jugada del gol también a quien
    dio la asistencia, así que se toman de la lista de goles del partido.)"""
    out = []
    for p in plays or []:
        m = str((p.get("clock") or {}).get("displayValue") or "")
        if p.get("redCard"):
            out.append(("roja", m))
        elif p.get("yellowCard"):
            out.append(("amarilla", m))
    return out


def leer_futbol(s):
    """El box de un resumen de ESPN de fútbol, o None si no trae los equipos. Local a la izquierda."""
    c, eqs = _cabecera(s)
    if "home" not in eqs or "away" not in eqs:
        return None
    izq, der = eqs["home"], eqs["away"]
    for eq in (izq, der):
        eq["corto"] = eq["nombre"]
        eq["goles"], eq["rojas"] = [], []
        gep = re.fullmatch(r"(\d+)-(\d+)-(\d+)", str(eq.get("record") or ""))      # en fútbol ESPN da ganados-empatados-perdidos
        eq["record_txt"] = f"{gep[1]}G {gep[2]}E {gep[3]}P" if gep else ""
    reloj, vivo = _reloj_fut(c)
    del_jugador = {}      # id del jugador -> sus goles, autogoles y asistencias, con el minuto
    for d in c.get("details") or []:      # goles y rojas, del lado del equipo al que le cuentan (un autogol va para el rival)
        if d.get("shootout"):
            continue
        tid = str((d.get("team") or {}).get("id") or "")
        eq = izq if tid == izq["id"] else der if tid == der["id"] else None
        atl = [x.get("athlete") or {} for x in d.get("participants") or d.get("athletesInvolved") or []]
        quien = str((atl[0].get("shortName") or atl[0].get("displayName") or "") if atl else "")
        minuto = str((d.get("clock") or {}).get("displayValue") or "")
        if eq is None or not quien:
            continue
        if d.get("scoringPlay"):
            eq["goles"].append(f"{quien} {minuto}" + (" (en contra)" if d.get("ownGoal") else " (penal)" if d.get("penaltyKick") else ""))
            del_jugador.setdefault(str(atl[0].get("id")), []).append(("ag", f"autogol {minuto}") if d.get("ownGoal") else ("gol", f"⚽ {minuto}"))
            if len(atl) > 1 and not d.get("ownGoal"):
                del_jugador.setdefault(str(atl[1].get("id")), []).append(("asis", f"asist. {minuto}"))
        elif d.get("redCard"):
            eq["rojas"].append(f"{quien} {minuto}")
    for r in s.get("rosters") or []:
        tid = str((r.get("team") or {}).get("id") or "")
        eq = izq if tid == izq["id"] else der if tid == der["id"] else None
        if eq is None:
            continue
        jug, sin_jugar = [], []
        for a in r.get("roster") or []:
            at = a.get("athlete") or {}
            nombre = at.get("displayName") or at.get("shortName") or "?"
            if not a.get("starter") and not a.get("subbedIn"):
                sin_jugar.append(at.get("shortName") or nombre)
                continue
            marcas = del_jugador.get(str(at.get("id")), []) + _tarjetas_fut(a.get("plays"))
            cambio = next((str((p.get("clock") or {}).get("displayValue") or "") for p in a.get("plays") or [] if p.get("substitution")), "")
            if a.get("subbedIn"):
                marcas.append(("entra", f"▲ {cambio}".strip()))
            elif a.get("subbedOut"):
                marcas.append(("sale", f"▼ {cambio}".strip()))
            jug.append({"nombre": nombre, "dorsal": str(a.get("jersey") or at.get("jersey") or ""),
                        "pos": _pos_fut((a.get("position") or {}).get("abbreviation")) or _pos_fut((at.get("position") or {}).get("abbreviation")),
                        "titular": bool(a.get("starter")), "en_cancha": False,
                        "datos": {x.get("name"): x.get("displayValue") for x in a.get("stats") or []}, "marcas": marcas})
        eq["jugadores"], eq["no_jugaron"], eq["totales"] = jug, [(n, "") for n in sin_jugar], None
        eq["formacion"] = r.get("formation") or ""
    por_eq = {str((t.get("team") or {}).get("id") or ""): {x.get("name"): x.get("displayValue") for x in t.get("statistics") or []}
              for t in (s.get("boxscore") or {}).get("teams") or []}
    a_, b_ = por_eq.get(izq["id"], {}), por_eq.get(der["id"], {})
    for d_ in (a_, b_):
        tot, ok = _num(d_.get("totalPasses")), _num(d_.get("accuratePasses"))
        if tot and ok is not None:
            d_["pases_pct"] = f"{100 * ok / tot:.0f}%"
        if d_.get("possessionPct") not in (None, ""):
            d_["possessionPct"] = f"{_num(d_['possessionPct']):.0f}%"
    stats = []
    for clave, etq, menos in _EQ_FUT:
        if a_.get(clave) in (None, "") or b_.get(clave) in (None, ""):
            continue
        na, nb = _num(a_[clave]), _num(b_[clave])
        stats.append((etq, str(a_[clave]), str(b_[clave]), na, nb, _comparar(na, nb, menos)))
    return {"deporte": "futbol", "comp": (s.get("header") or {}).get("league", {}).get("name") or c.get("altGameNote") or "Fútbol",
            "nota": _nota(c), "reloj": reloj, "vivo": vivo, "equipos": [izq, der], "etq_parciales": [],
            "cols": COLS_FUT, "lideres": _LIDERES_FUT, "stats": stats}


# ---------------------------------------------------------------------------------------------------------------- dibujo
CSS = """
[class*="st-key-bxv_sel_"] [data-testid="stMarkdownContainer"]{container-type:normal !important}
.bxv{--ac:#4f46e5;--tx:#1e1b4b;--su:#64748b;--li:#e6e8f2;background:#fff;border:1px solid var(--li);border-radius:16px;
  padding:16px 20px 12px;color:var(--tx);box-shadow:0 1px 2px rgba(15,23,42,.04),0 16px 30px -26px rgba(30,41,90,.45)}
.bxv.futbol{--ac:#12684a}
.bxv-top{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:.86rem}
.bxv-comp{font-weight:700;color:var(--ac)}
.bxv-reloj{display:inline-flex;align-items:center;gap:7px;font-weight:800;font-variant-numeric:tabular-nums;color:var(--su)}
.bxv-reloj.vivo{color:#15803d}
.bxv-reloj.vivo i{width:8px;height:8px;border-radius:50%;background:#16a34a;box-shadow:0 0 0 0 rgba(22,163,74,.55);animation:bxv-pulso 1.6s infinite}
@keyframes bxv-pulso{70%{box-shadow:0 0 0 7px rgba(22,163,74,0)}100%{box-shadow:0 0 0 0 rgba(22,163,74,0)}}
@media (prefers-reduced-motion:reduce){.bxv-reloj.vivo i{animation:none}}
.bxv-marc{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:8px;margin:10px 0 4px}
.bxv-eq{display:grid;justify-items:center;gap:3px;text-align:center;min-width:0}
.bxv-eq img{width:64px;height:64px;object-fit:contain}
.bxv-eq b{font-size:1.15rem;font-weight:600;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bxv-eq small{font-size:.8rem;color:var(--su);font-variant-numeric:tabular-nums}
.bxv-pts{display:grid;grid-template-columns:auto auto auto;align-items:center;column-gap:clamp(14px,6vw,64px);justify-items:center}
.bxv-pts span{font-size:clamp(2rem,6vw,2.9rem);font-weight:500;line-height:1;font-variant-numeric:tabular-nums}
.bxv-pts span.pierde{color:#94a3b8}
.bxv-pts .sep{font-size:1.6rem;color:#94a3b8}
.bxv-pts em{grid-column:1/-1;margin-top:10px;font-style:normal;font-size:.9rem;color:var(--su)}
.bxv-goles{display:grid;grid-template-columns:1fr 1fr;gap:4px 24px;margin:2px 0 6px;font-size:.78rem;color:var(--su)}
.bxv-goles div{display:grid;gap:2px;align-content:start}
.bxv-goles div:first-child{text-align:center}.bxv-goles div:last-child{text-align:center}
.bxv-goles .r::before{content:"";display:inline-block;width:8px;height:11px;margin-right:5px;border-radius:2px;background:#dc2626;vertical-align:-1px}
.bxv table,.bxv-tab table{display:table;margin:0;border:none !important;background:transparent}
.bxv table tr,.bxv-tab table tr{border:none !important;background:transparent}
.bxv table th,.bxv table td,.bxv-tab table th,.bxv-tab table td{border:none !important}
.bxv-q{width:100%;margin-top:12px !important;border-collapse:collapse;font-size:.86rem;font-variant-numeric:tabular-nums}
.bxv .bxv-q th{padding:8px 4px 4px;font-weight:500;color:var(--su);text-align:center;border-top:1px solid var(--li) !important;background:transparent}
.bxv-q td{padding:4px;text-align:center}
.bxv-q th:first-child,.bxv-q td:first-child{text-align:left;width:auto}
.bxv-q th:not(:first-child),.bxv-q td:not(:first-child){width:42px}
.bxv-q td.t{font-weight:700}
.bxv-tab{overflow-x:auto;border:1px solid #e6e8f2;border-radius:14px;background:#fff}
.bxv-j{width:100%;border-collapse:collapse;font-size:.9rem;color:#1e1b4b;font-variant-numeric:tabular-nums}
.bxv-tab .bxv-j th{position:sticky;top:0;padding:10px 7px;font-weight:500;color:#64748b;text-align:center;white-space:nowrap;background:#fff;
  border-bottom:1px solid #e6e8f2 !important}
.bxv-tab .bxv-j td{padding:9px 7px;text-align:center;white-space:nowrap;border-bottom:1px solid #f0f2f8 !important}
.bxv-j th.n,.bxv-j td.n{position:sticky;left:0;z-index:1;text-align:left;background:#fff;min-width:170px;max-width:230px}
.bxv-j th.n{z-index:2}
.bxv-j .nc{display:flex;align-items:center;gap:6px;overflow:hidden}
.bxv-j .dor{flex:none;min-width:1.6em;color:#64748b;text-align:right;font-size:.82rem}
.bxv-j .nom{overflow:hidden;text-overflow:ellipsis}
.bxv-j .pos{flex:none;color:#64748b}
.bxv-j .cc{flex:none;width:7px;height:7px;border-radius:50%;background:#16a34a}
.bxv-j .sc{flex:none;width:7px}
.bxv-j td.l{font-weight:800}
.bxv-j td.c0{color:#a3acbf}
.bxv-j tr.grupo td{padding:6px 10px;font-size:.72rem;font-weight:700;letter-spacing:.04em;color:#64748b;text-align:left;background:#f7f8fc;position:static}
.bxv-tab .bxv-j tr.tot td{font-weight:800;border-bottom:none !important;background:#f7f8fc}
.bxv-j tr.tot td.n{background:#f7f8fc}
.bxv-j .mk{flex:none;padding:1px 6px;border-radius:6px;font-size:.7rem;font-weight:700;color:#334155;background:#eef1f7}
.bxv-j .mk.gol{color:#14532d;background:#dcfce7}.bxv-j .mk.ag{color:#7f1d1d;background:#fee2e2}
.bxv-j .mk.amarilla::before,.bxv-j .mk.roja::before{content:"";display:inline-block;width:7px;height:10px;margin-right:4px;border-radius:2px;vertical-align:-1px}
.bxv-j .mk.amarilla::before{background:#facc15}.bxv-j .mk.roja::before{background:#dc2626}
.bxv-j .mk.entra{color:#15803d}.bxv-j .mk.sale{color:#b91c1c}
.bxv-pie{margin:8px 4px 0;font-size:.78rem;color:#64748b}
.bxv-st{display:grid;gap:12px;padding:14px 18px 16px;border:1px solid #e6e8f2;border-radius:14px;background:#fff;color:#1e1b4b}
.bxv-st .cab{display:flex;justify-content:space-between;font-size:.82rem;font-weight:700;color:#64748b}
.bxv-st .cab span{display:inline-flex;align-items:center;gap:6px}
.bxv-st .cab img{width:22px;height:22px;object-fit:contain}
.bxv-st .f{display:grid;grid-template-columns:1fr auto 1fr;align-items:baseline;gap:4px 10px;font-size:.88rem;font-variant-numeric:tabular-nums}
.bxv-st .f span{text-align:center;color:#64748b;font-size:.82rem}
.bxv-st .f b{font-weight:600}.bxv-st .f b.der{text-align:right}
.bxv-st .f b.mejor{font-weight:800;color:var(--ac,#4f46e5)}
.bxv-st .barra{grid-column:1/-1;display:flex;gap:3px;height:6px}
.bxv-st .barra i{border-radius:3px;background:#cbd2e1}
.bxv-st .barra i.mejor{background:var(--ac,#4f46e5)}
.bxv-st.futbol{--ac:#12684a}
@media (max-width:560px){.bxv{padding:14px 12px 10px}.bxv-eq img{width:48px;height:48px}.bxv-eq b{font-size:1rem}
  .bxv-j{font-size:.84rem}.bxv-j th.n,.bxv-j td.n{min-width:140px;max-width:160px}}
"""


def _cabecera_html(d):
    izq, der = d["equipos"]
    reloj = f'<span class="bxv-reloj{" vivo" if d["vivo"] else ""}">{"<i></i>" if d["vivo"] else ""}{_e(d["reloj"])}</span>'
    pa, pb = _num(izq.get("marcador")), _num(der.get("marcador"))

    def eq(e):
        img = f'<img src="{_e(e["logo"])}" alt="">' if e.get("logo") else ""
        if d["deporte"] == "futbol":
            rec = f'<small>{_e(e["record_txt"])}</small>' if e.get("record_txt") else ""
        else:
            rec = f'<small>({_e(" - ".join(str(e["record"]).split("-")))})</small>' if e.get("record") else ""
        return f'<div class="bxv-eq">{img}<b title="{_e(e["nombre"])}">{_e(e["corto"])}</b>{rec}</div>'

    def pts(v, otro):
        clase = " pierde" if not d["vivo"] and v is not None and otro is not None and v < otro else ""
        return f'<span class="{clase.strip()}">{"–" if v is None else f"{v:g}"}</span>'

    nota = f'<em>{_e(d["nota"])}</em>' if d.get("nota") else ""
    out = (f'<div class="bxv-top"><span class="bxv-comp">{_e(d["comp"])}</span>{reloj}</div>'
           f'<div class="bxv-marc">{eq(izq)}<div class="bxv-pts">{pts(pa, pb)}<span class="sep">-</span>{pts(pb, pa)}{nota}</div>{eq(der)}</div>')
    if d["deporte"] == "futbol" and any(e.get("goles") or e.get("rojas") for e in d["equipos"]):
        out += '<div class="bxv-goles">' + "".join(
            "<div>" + "".join(f"<span>{_e(g)}</span>" for g in e.get("goles") or []) + "".join(f'<span class="r">{_e(r)}</span>' for r in e.get("rojas") or []) + "</div>"
            for e in d["equipos"]) + "</div>"
    if d["etq_parciales"]:
        cab = "".join(f"<th>{_e(t)}</th>" for t in d["etq_parciales"])
        filas = "".join(f'<tr><td>{_e(e["corto"])}</td>'
                        + "".join(f"<td>{_e(str(x))}</td>" for x in (e["parciales"] + [""] * len(d["etq_parciales"]))[:len(d["etq_parciales"])])
                        + f'<td class="t">{_e(str(e.get("marcador") or ""))}</td></tr>' for e in d["equipos"])
        out += f'<table class="bxv-q"><thead><tr><th>Equipo</th>{cab}<th>T</th></tr></thead><tbody>{filas}</tbody></table>'
    return f'<div class="bxv {d["deporte"]}">{out}</div>'


def _tabla_html(d, eq):
    """Tabla de los jugadores de un equipo: titulares, banca (o los que entraron) y, en la NBA, el total del equipo."""
    cols = [c for c in d["cols"] if any(j["datos"].get(c[0]) not in (None, "") for j in eq.get("jugadores") or [])]
    if not eq.get("jugadores"):
        return '<div class="bxv-pie">ESPN todavía no publica los jugadores de este partido.</div>'
    lider = {}
    for c in d["lideres"]:
        vals = [_num(j["datos"].get(c)) or 0 for j in eq["jugadores"]]
        if vals and max(vals) > 0:
            lider[c] = max(vals)
    cab = '<th class="n">Jugador</th>' + "".join(f'<th title="{_e(t)}">{_e(h)}</th>' for _, h, t in cols)

    def fila(j):
        marcas = "".join(f'<span class="mk {c}">{_e(t)}</span>' for c, t in (m if isinstance(m, tuple) else ("", m) for m in j["marcas"]))
        punto = '<i class="cc" title="En cancha"></i>' if j["en_cancha"] else '<i class="sc"></i>' if d["vivo"] and d["deporte"] == "nba" else ""
        pos = f'<span class="pos">· {_e(j["pos"])}</span>' if j["pos"] else ""
        celdas = ""
        for c, _, _ in cols:
            v = j["datos"].get(c)
            n = _num(v)
            clase = "l" if c in lider and n == lider[c] else "c0" if n == 0 and "-" not in str(v)[1:] else ""
            celdas += f'<td class="{clase}">{"–" if v in (None, "") else _e(str(v))}</td>'
        return (f'<tr><td class="n"><div class="nc">{punto}<span class="dor">{_e(j["dorsal"])}</span>'
                f'<span class="nom" title="{_e(j["nombre"])}">{_e(j["nombre"])}</span>{pos}{marcas}</div></td>{celdas}</tr>')

    tit = [j for j in eq["jugadores"] if j["titular"]]
    banca = [j for j in eq["jugadores"] if not j["titular"]]
    ancho = len(cols) + 1
    filas = "".join(fila(j) for j in tit)
    if banca:
        filas += f'<tr class="grupo"><td colspan="{ancho}">{"Banca" if d["deporte"] == "nba" else "Entraron"}</td></tr>' + "".join(fila(j) for j in banca)
    if eq.get("totales"):
        filas += '<tr class="tot"><td class="n">Total</td>' + "".join(f'<td>{_e(str(eq["totales"].get(c) or ""))}</td>' for c, _, _ in cols) + "</tr>"
    pie = []
    if eq.get("formacion"):
        pie.append(f"Formación {_e(eq['formacion'])}")
    if eq.get("no_jugaron"):
        nombres = ", ".join(f"{n} ({r})" if r else n for n, r in eq["no_jugaron"])
        pie.append(f"{'No jugaron' if d['deporte'] == 'nba' else 'Sin jugar'}: {_e(nombres)}")
    if d["vivo"] and d["deporte"] == "nba" and any(j["en_cancha"] for j in eq["jugadores"]):
        pie.append('<i style="display:inline-block;width:7px;height:7px;border-radius:50%;background:#16a34a"></i> en cancha ahora')
    return (f'<div class="bxv-tab"><table class="bxv-j"><thead><tr>{cab}</tr></thead><tbody>{filas}</tbody></table></div>'
            + (f'<div class="bxv-pie">{" · ".join(pie)}</div>' if pie else ""))


def _stats_html(d):
    """Las estadísticas de los dos equipos, una fila por dato, con una barra partida y el mejor lado resaltado."""
    if not d["stats"]:
        return '<div class="bxv-pie">ESPN todavía no publica las estadísticas de equipo de este partido.</div>'
    izq, der = d["equipos"]

    def lado(e):
        img = f'<img src="{_e(e["logo"])}" alt="">' if e.get("logo") else ""
        return f"<span>{img}{_e(e['abrev'] or e['corto'])}</span>"

    filas = ""
    for etq, ta, tb, na, nb, mejor in d["stats"]:
        tot = (na or 0) + (nb or 0)
        pa = 50 if not tot else max(4, min(96, 100 * (na or 0) / tot))
        filas += (f'<div class="f"><b class="{"mejor" if mejor < 0 else ""}">{_e(ta)}</b><span>{_e(etq)}</span>'
                  f'<b class="der{" mejor" if mejor > 0 else ""}">{_e(tb)}</b>'
                  f'<div class="barra"><i class="{"mejor" if mejor < 0 else ""}" style="flex:{pa:.0f}"></i>'
                  f'<i class="{"mejor" if mejor > 0 else ""}" style="flex:{100 - pa:.0f}"></i></div></div>')
    return f'<div class="bxv-st {d["deporte"]}"><div class="cab">{lado(izq)}{lado(der)}</div>{filas}</div>'


def mostrar(d, key):
    """Dibuja el box: cabecera, selector (un equipo, el otro o las estadísticas) y lo elegido. `key` lo distingue de otros boxes."""
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)     # aparte: la app esconde los bloques que traen <style>
    st.markdown(_cabecera_html(d), unsafe_allow_html=True)
    izq, der = d["equipos"]
    opciones = [izq["corto"], der["corto"], "Estadísticas"]
    if izq["corto"] == der["corto"]:
        opciones[:2] = [izq["nombre"], der["nombre"]]
    clave = f"bxv_sel_{key}"
    if st.session_state.get(clave) not in opciones + [None]:
        st.session_state.pop(clave, None)
    if hasattr(st, "segmented_control"):
        sel = st.segmented_control("Ver", opciones, default=opciones[0], key=clave, label_visibility="collapsed")
    else:
        sel = st.radio("Ver", opciones, horizontal=True, key=clave, label_visibility="collapsed")
    sel = sel or opciones[0]
    if sel == opciones[2]:
        st.markdown(_stats_html(d), unsafe_allow_html=True)
    else:
        st.markdown(_tabla_html(d, izq if sel == opciones[0] else der), unsafe_allow_html=True)


@st.cache_data(ttl=20, show_spinner=False, max_entries=64)
def _resumen(url, evento):
    return get_json(url, params={"event": str(evento)}, retries=0)


def _con_aviso(url, evento, lector, key, competicion=None):
    try:
        d = lector(_resumen(url, evento))
    except Exception:  # noqa: BLE001 - ESPN caído o sin permiso: se avisa y no se reintenta solo
        st.caption("ESPN no respondió con el box de este partido. Prueba de nuevo en un momento.")
        return
    if d is None:
        st.caption("ESPN todavía no publica el box de este partido.")
        return
    if competicion:
        d["comp"] = competicion
    mostrar(d, key)


def nba(evento, key):
    """Box de un partido de la NBA (id de ESPN)."""
    _con_aviso(NBA_RESUMEN, evento, leer_nba, key)


def futbol(liga, evento, key, competicion=None):
    """Box de un partido de fútbol: `liga` es el código de ESPN (p. ej. «fra.1»), `evento` el id del partido y `competicion` el
    nombre que se muestra arriba (si no, el de ESPN)."""
    if not re.fullmatch(r"[a-z0-9._]+", str(liga or "")):
        st.caption("No se reconoce la competición de este partido.")
        return
    _con_aviso(FUT_RESUMEN.format(liga=liga), evento, leer_futbol, key, competicion)
