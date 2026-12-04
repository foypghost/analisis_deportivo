"""Tenis · tarjeta de análisis de cada próximo partido, con el mismo diseño que la de la NBA (nba_hoy.py).

    pronóstico → 4 recuadros (hándicap · total de games · sets · picks de cada jugador) → combinada → desplegables:
    contexto del partido · picks más seguros · simulación · acierto comprobado

Los cálculos son de tenis_modelo.py y los datos de tenis_datos.py; aquí solo se prepara y se dibuja. Si un dato no existe, la tarjeta lo dice.
"""
import math
from html import escape as _e

import pandas as pd

import football_analisis as fa
import nba_hoy as nh
import tenis_datos as td
import tenis_modelo as tm
from common import ZONA

_HIST = 15          # partidos del historial con los que se contrasta cada pick
_GRUPOS = (("Nivel de juego", (0, 1)), ("Dominio en los games", (3, 4)), ("Saque y resto", (5,)), ("Ranking", (2,)), ("Ritmo de competición", (6, 7)))
_NOMBRE_MERCADO = {"gana_total": "Quién gana el partido", "hcp": "Hándicap de games", "total": "Total de games", "jug": "Games de un jugador",
                   "sets": "Sets", "tb": "Tie-break", "total1": "Games del 1.er set", "combi": "Combinada del partido"}


# ---------------------------------------------------------------------------
# Preparación
# ---------------------------------------------------------------------------
def _apellido(d, k, j):
    """Apellido para mostrar. ESPN escribe algunos nombres al revés («Zhang Shuai»): manda el orden del historial."""
    n = d.nombres.get(k) or j["nombre"]
    partes = n.split()
    return " ".join(partes[1:]) if len(partes) > 1 else n


def _gira(c):
    """El mismo mercado visto desde el otro jugador."""
    return tuple({"a": "b", "b": "a"}.get(x, x) if i == 1 else x for i, x in enumerate(c)) if c[0] in ("gana", "set1", "sets", "games", "jug") else c


def preparar(d, p, rk, fotos=None):
    """Todo lo que necesita la tarjeta de un partido. `d` = tenis_datos.datos(circuito), `rk` = ranking de ESPN."""
    a, b = d.jugador(p["a"]["nombre"]), d.jugador(p["b"]["nombre"])
    sup, torneo = d.superficie(p["ev"])
    ini = pd.Timestamp(p["fecha"])
    hoy = ini.tz_convert(ZONA).date()
    (ra, pa), (rb, pb) = (rk.get(p[x]["id"], (None, None)) for x in "ab")
    f = d.estado.factores(a, b, sup or "Dura", hoy.toordinal(), (pa, pb))
    q = tm.prob_ganar(p["tour"], f, p["mejor"])
    m = tm.Mercados(p["tour"], q, d.estado.nivel_saque(a, b, sup or "Dura", torneo or p["torneo"]), p["mejor"])
    na, nb = (d.estado.j.get(k, [0, 0])[1] for k in (a, b))
    ha, hb = (d.partidos(k, hoy)[:60] for k in (a, b))
    ab_a, ab_b = _apellido(d, a, p["a"]), _apellido(d, b, p["b"])
    if ab_a == ab_b:
        ab_a, ab_b = p["a"]["nombre"], p["b"]["nombre"]
    pr = {"tour": p["tour"], "m": m, "p_a": q, "f": f, "sup": sup, "a": a, "b": b, "na": na, "nb": nb, "ha": ha, "hb": hb, "ab": {"a": ab_a, "b": ab_b},
          "rank": {"a": ra or _puesto(d, a), "b": rb or _puesto(d, b)}, "h2h": [x for x in ha if x["clave"] == b], "mejor": p["mejor"], "hoy": hoy,
          "agenda": {x: sorted((hoy - y).days for y in d.agenda.get(k, ()) if 0 < (hoy - y).days <= 15) for x, k in (("a", a), ("b", b))},
          "acierto": d.acierto, "fotos": fotos or {}}
    pr["h2h"] = [x for x in d.partidos(a, hoy) if x["clave"] == b]
    pr["motivo"] = ("Los sets de este torneo se juegan a 4 games: el modelo no está hecho para ese formato." if p["raro"] else
                    f"Hay muy pocos partidos de {ab_a if na < nb else ab_b} en el historial: todavía no se ofrecen picks." if min(na, nb) < tm.MIN_PARTIDOS else "")
    pr["picks"], pr["combi"] = {}, None
    if not pr["motivo"]:
        L = tm.lineas(m)
        for nombre, claves in (("hcp", L["hcp"]), ("total", L["total"]), ("sets", L["sets"] + L["gana"] + L["tb"])):
            x = tm.elige(m, claves)
            if x:
                pr["picks"][nombre] = {"p": x[0], "c": x[1]}
        pr["combi"] = tm.combinada(m)
        pr["jug"] = [{"p": x[0], "c": x[1], "lado": y} for y in "ab" for x in _picks_jugador(m, L, y)]
    return pr


def _puesto(d, k):
    r = (d.estado.j.get(k) or [None] * 13)[11]
    return int(r) if r else None


def _picks_jugador(m, L, lado):
    """Lo más seguro de un jugador: sus games, ganar un set y ganar el partido."""
    grupos = ([c for c in L["jug"] if c[1] == lado], [c for c in L["sets"] if c[0] == "sets" and c[1] == lado] + [("gana", lado)])
    return sorted((x for x in (tm.elige(m, g) for g in grupos) if x), key=lambda x: -x[0])


# ---------------------------------------------------------------------------
# Textos de cada mercado
# ---------------------------------------------------------------------------
def _n(x):
    return f"{x:+g}".replace("-", "−")


def texto(c, ab, mejor):
    """Nombre corto de un mercado: «Zhang +4.5 games», «Más de 20.5 games»…"""
    t, mas = c[0], {"mas": "Más", "menos": "Menos"}
    if t == "games":
        return f"{ab[c[1]]} {_n(c[2])} games"
    if t == "total":
        return f"{mas[c[1]]} de {c[2]:g} games"
    if t == "jug":
        return f"{ab[c[1]]}: {mas[c[2]].lower()} de {c[3]:g} games"
    if t == "sets":
        if c[2] == mejor // 2 + 0.5:
            return f"{ab[c[1]]} gana un set"
        return f"{ab[c[1]]} gana {mejor // 2 + 1}–0" if c[2] == -(mejor // 2 + 0.5) else f"{ab[c[1]]} {_n(c[2])} sets"
    if t == "tsets":
        return f"{mas[c[1]]} de {c[2]:g} sets"
    if t == "gana":
        return f"Gana {ab[c[1]]}"
    if t == "set1":
        return f"{ab[c[1]]} gana el 1.er set"
    if t == "tb":
        return "Hay tie-break" if c[1] == "si" else "Sin tie-break"
    return f"1.er set: {mas[c[1]].lower()} de {c[2]:g} games"


def explica(c, ab, mejor):
    """Cuándo se cumple, en palabras."""
    t = c[0]
    if t == "games":
        yo, el, n = ab[c[1]], ab["b" if c[1] == "a" else "a"], math.floor(abs(c[2]))
        return (f"Se cumple si {yo} suma más games que {el}, los mismos o hasta {n} menos" if c[2] > 0 else
                f"Se cumple si {yo} suma al menos {n + 1} games más que {el}")
    if t in ("total", "jug", "total1"):
        lado, x = (c[2], c[3]) if t == "jug" else (c[1], c[2])
        n = math.floor(x) + (lado == "mas")
        quien = {"total": "el partido tiene", "jug": f"{ab.get(c[1], '')} gana", "total1": "el primer set tiene"}[t]
        return f'Se cumple si {quien} {n} games o {"más" if lado == "mas" else "menos"}'
    if t == "sets":
        k = mejor // 2 + 1
        n = math.floor(abs(c[2]))
        if c[2] > 0:
            return f"Se cumple si {ab[c[1]]} gana o pierde por {n} set{'s' if n > 1 else ''}" if n < k - 1 or mejor == 5 and n < 2 else (
                f"Se cumple si {ab[c[1]]} no pierde {k}–0")
        return f"Se cumple si {ab[c[1]]} gana {k}–0" if n == k - 1 else f"Se cumple si {ab[c[1]]} gana por {n + 1} sets o más"
    if t == "tsets":
        n = math.floor(c[2])
        return f"Se cumple si se juegan {n + 1} sets o más" if c[1] == "mas" else f"Se cumple si se juegan {n} sets" + (" o menos" if n > mejor // 2 + 1 else "")
    if t == "tb":
        return "Se cumple si algún set llega a 6–6" if c[1] == "si" else "Se cumple si ningún set llega a 6–6"
    return f"Se cumple si {ab[c[1]]} gana el partido" if t == "gana" else f"Se cumple si {ab[c[1]]} gana el primer set"


def _marcador(sets):
    return " ".join(f"{a}-{b}" for a, b in sets)


def _cuantas(pr, c, lado, hist=None):
    """(cumplidas, partidos, fallos) de un mercado en los últimos partidos de un jugador con el mismo formato."""
    c = c if lado == "a" else _gira(c)
    h = [x for x in (pr["h" + lado] if hist is None else hist) if x["completo"] and x["mejor"] == pr["mejor"]][:_HIST]
    ok = [tm.cumple(c, x["sets"]) for x in h]
    return sum(ok), len(h), [x for x, y in zip(h, ok) if not y]


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------
_F = '[class*="st-key-ten_prox_fila_"]'
CSS = fa.CSS.replace("fut_prox", "ten_prox") + f"""
{_F} .px-lg{{overflow:hidden}}
{_F} .px.pm .px-lg img.tn{{width:100% !important}}
{_F} .px.pm .px-lg:has(img[src*="headshots"]) img{{width:66px !important;height:60px !important;max-width:none !important;object-fit:cover;object-position:top}}
{_F} .h2-lg img[src*="headshots"],{_F} .mj-ls img[src*="headshots"]{{object-fit:cover;object-position:top}}
{_F} .px.pm .px-eq small{{letter-spacing:.04em;text-transform:none;font-size:.7rem}}
{_F} .px-cen{{text-align:center}}
.tn-tor{{display:block;margin-top:5px;font-size:.62rem;font-weight:600;line-height:1.3;color:#64748b}}
.tn-viv{{display:block;margin-top:5px;font-size:.92rem;font-weight:800;color:#b91c1c;font-variant-numeric:tabular-nums;white-space:nowrap}}
.tn-cab{{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 10px;margin:20px 2px 8px}}
.tn-cab b{{font-size:1rem;font-weight:800;color:#0f172a}}.tn-cab span{{font-size:.76rem;color:#64748b}}
{_F} .cf-fo small{{font-size:.6rem}}
{_F} .cf-ma{{grid-template-columns:minmax(0,1fr)}}
.tn-su{{display:grid;grid-template-columns:4.2rem 1fr 1fr;align-items:center;gap:6px 12px;text-align:center}}
.tn-su>span{{padding:7px 0;border-top:1px solid #edf1f6}}.tn-su>.h{{padding:0 0 4px;border-top:0}}.tn-su>.n{{text-align:left;color:#334155}}
.tn-su>.hoy{{font-weight:700;color:#0f172a}}.tn-su small{{display:block;font-size:.68rem;font-weight:400;color:#64748b}}
.tn-fa{{display:grid;grid-template-columns:1fr auto;gap:2px 10px;padding:7px 0;border-top:1px solid #edf1f6}}.tn-fa:first-child{{border-top:0}}
.tn-fa b{{font-weight:700;color:#0f172a}}
.tn-tr{{grid-column:1/-1;position:relative;height:6px;border-radius:4px;background:#edf1f6}}
.tn-tr i{{position:absolute;top:0;height:100%;border-radius:4px;background:var(--c)}}.tn-tr::after{{content:"";position:absolute;left:50%;top:-2px;width:1px;height:10px;background:#94a3b8}}
@media (max-width:1150px){{{_F} .px.pm .px-eq{{flex-direction:column;align-items:center;gap:5px;text-align:center}}{_F} .px.pm .px-eq span{{align-items:center}}}}
@media (max-width:560px){{{_F} .px.pm .px-eq b{{font-size:.95rem;white-space:normal;line-height:1.15}}
.tn-tor{{max-width:104px}}}}
"""


def _logos(p, pr):
    """Foto del jugador o, si ESPN no la tiene, la bandera de su país."""
    f = (pr or {}).get("fotos") or {}
    return {p[x]["id"]: f.get(p[x]["id"]) or p[x]["bandera"] for x in "ab"}


def _ids(p, pr):
    return {pr["ab"][x]: p[x]["id"] for x in "ab"}


def cabecera(p, pr, hora, vivo=False):
    """Fila de arriba: los dos jugadores, «vs» y la hora (o el marcador si se está jugando)."""
    logos, ab, rk = _logos(p, pr), (pr or {}).get("ab") or {x: p[x]["nombre"] for x in "ab"}, (pr or {}).get("rank") or {}

    def eq(x, clase):
        rol = " · ".join(t for t in (f"#{rk[x]}" if rk.get(x) else "", p[x]["pais"]) if t) or "Sin ranking"
        return nh._eq_prox({"id": p[x]["id"], "abrev": ab[x], "nombre": p[x]["nombre"]}, logos, _e(rol), clase)
    medio = f'<span class="tn-viv">{_marcador(p["sets"]) or "Empezando"}</span>' if vivo else ""
    return (f'<div class="px pm">{eq("a", "loc")}<div class="px-cen"><span class="px-at">vs</span><span class="px-hora">{hora}</span>{medio}'
            f'<span class="tn-tor">{_e(td.ronda(p["ronda"]))}</span></div>{eq("b", "vis")}</div>')


def _cuerpo_pick(pr, c, q):
    """Interior de un recuadro: probabilidad, cuándo se cumple y cuántas veces se dio. Los partidos donde falló se ven al tocar la fila."""
    ab = pr["ab"]
    filas = ""
    h2h = [("Cara a cara", "a", pr["h2h"])] if pr["h2h"] else []
    for titulo, lado, hist in [(f"Últimos de {ab[x]}", x, None) for x in "ab"] + h2h:
        k, n, fallos = _cuantas(pr, c, lado, hist)
        if not n:
            continue
        cab = f'<i>{_e(titulo)}</i><span>{k} de {n}</span>'
        if not fallos:
            filas += f'<span class="pr-hf">{cab}</span>'
            continue
        det = "".join(f'<span class="pr-hf pr-hs"><i><span class="pr-vs">vs</span><span class="pr-rv">{_e(x["rival"].split()[-1])}</span>'
                      f'<span class="pr-fd">{x["fecha"]:%d/%m/%y}</span></i><span>{_marcador(x["sets"])}</span></span>' for x in fallos)
        filas += f'<details class="pr-hdx"><summary class="pr-hf">{cab}</summary><span class="pr-hdd">{det}</span></details>'
    etq = fa._etiqueta(q)
    return (f'<span class="pr-hp"><strong>{q:.0%}</strong><span class="pr-hp-t">de probabilidad</span></span>'
            f'<span class="pr-hcw"><span class="pr-hc {etq[1]}">Confianza {etq[0].lower()}</span></span>'
            f'<span class="pr-hbar"><i style="width:{q * 100:.0f}%"></i></span><span class="pr-hx">{_e(explica(c, ab, pr["mejor"]))}</span>'
            f'<span class="pr-hfs">{filas}<span class="pr-hf"><i>Cuota estimada</i><span>{tm.cuota(q):.2f}</span></span></span>')


def _recuadros(p, pr):
    tiles = []
    for k, nombre in (("hcp", "hándicap"), ("total", "total"), ("sets", "sets")):
        x = pr["picks"].get(k)
        if x:
            tiles.append(fa._tile("med", f"Pick {nombre}", _e(texto(x["c"], pr["ab"], pr["mejor"])), _cuerpo_pick(pr, x["c"], x["p"])))
            continue
        m = pr["m"]
        ga, gb = m.esperado()
        fav = "a" if ga >= gb else "b"
        sa, sb, q = m.marcador()
        val, sub = {"hcp": (f'{_e(pr["ab"][fav])} {_n(-max(round(abs(ga - gb) * 2) / 2, 0.5))}', "Diferencia de games que espera el modelo."),
                    "total": (f"{ga + gb:.0f} games", "Los que espera el modelo."),
                    "sets": (f'{_e(pr["ab"]["a" if sa > sb else "b"])} {max(sa, sb)}–{min(sa, sb)}', f"El resultado más probable ({q:.0%}).")}[k]
        motivo = pr["motivo"] or f"Ninguna línea llega al {tm.P_MIN:.0%} con una cuota estimada de {tm.CUOTA_MIN:.2f} o más."
        tiles.append(fa._tile("", f"{nombre.capitalize()} · sin pick", val, f'{sub}<span class="fx-por">{_e(motivo)}</span>'))
    tiles.append(fa._tile("med", "Mejores picks de jugadores", "Por % de acierto", _mejores(p, pr)))
    return "".join(tiles)


def _mejores(p, pr):
    logos, filas = _logos(p, pr), ""
    css = "display:block;font-size:.66rem;opacity:.8;line-height:1.3;white-space:normal;margin-top:1px"
    for x in sorted(pr.get("jug") or [], key=lambda x: -x["p"]):
        k, n, _ = _cuantas(pr, x["c"], x["lado"])
        j, url = p[x["lado"]], logos[p[x["lado"]]["id"]]
        t = texto(x["c"], {"a": "", "b": ""}, pr["mejor"]).lstrip(": ").strip()
        t = "Gana el partido" if x["c"][0] == "gana" else t[:1].upper() + t[1:]
        filas += (f'<span class="mj-f">{nh._cara_mj(j["nombre"], url if "headshots" in url else "")}<span class="mj-t"><span class="mj-n">{_e(j["nombre"])}</span>'
                  f'<span class="mj-s">{_e(t)}</span>' + (f'<span class="mj-x" style="{css}">Cumplido en {k} de {n}</span>' if n else "")
                  + f'</span><span class="mj-p {"alto" if x["p"] >= 0.9 else "med"}">{x["p"]:.0%}</span></span>')
    return f'<span class="mj-g"><span class="mj-c">{filas or "<span class=mj-v>Ningún jugador tiene un pick con suficiente confianza</span>"}</span></span>'


def _combinada(p, pr):
    co = pr["combi"]
    if not co:
        return ""
    logos, patas = _logos(p, pr), ""
    for c, q in zip(co["claves"], co["cuotas"]):
        ico = f'<img src="{_e(logos[p[c[1]]["id"]])}" alt="">' if c[0] == "games" and logos[p[c[1]]["id"]] else "▲" if c[1] == "mas" else "▼"
        det = explica(c, pr["ab"], pr["mejor"]).removeprefix("Se cumple si ")
        patas += (f'<span class="cb-j"><span class="cb-e">{ico}</span><span class="cb-n"><strong>{_e(texto(c, pr["ab"], pr["mejor"]))}</strong>'
                  f'{_e(det[:1].upper() + det[1:])}'
                  f'</span><span class="cb-c">{q:.2f}</span></span>')
    return (f'<div class="cb"><span class="cb-h">Combinada del partido<small>{co["p"]:.0%} de probabilidad</small></span>{patas}'
            f'<span class="cb-q">Cuota<strong>~{co["cuota"]:.2f}</strong></span><span class="cb-x">Cuota estimada. Las casas suelen pagar menos por combinar '
            f'jugadas del mismo partido: si pagan menos de {tm.COMBI_MIN:.2f}, mejor déjala.</span></div>')


# --- Contexto ------------------------------------------------------------------------------------------------------------
def _ctx_descanso(pr, eq):
    filas, dias = "", {}
    for x, lado in (("a", "l"), ("b", "v")):
        d = pr["agenda"][x]
        if not d:
            filas += f'<div class="cf-2"><div class="cf-f">{eq(x)}<span class="cf-s">Sin partidos en los últimos 15 días</span></div></div>'
            continue
        dias[x] = d[0] - 1
        cal = "".join(f'<i class="{"on" if k in d else ""}" title="{"Jugó" if k in d else "Sin partido"} {k} días antes"></i>' for k in range(15, 0, -1))
        filas += (f'<div class="cf-2 {lado}"><div class="cf-f">{eq(x)}<span class="cf-dn"><b>{dias[x]}</b>{"día" if dias[x] == 1 else "días"} de descanso</span></div>'
                  f'<div class="cf-cal">{cal}<i class="hoy" title="Este partido"></i></div>'
                  f'<div class="cf-s">{fa._plural(sum(k <= 7 for k in d), "partido")} en 7 días, {len(d)} en 15</div></div>')
    nota = "Cada cuadro es un día; los de color, días con partido."
    if pr["tour"] == "ATP":
        nota += " No cuenta los torneos challenger."
    return fa._tarjeta("Descanso y carga", filas, "Últimos 15 días", nota)


def _ctx_forma(pr, eq):
    filas = ""
    for x in "ab":
        u = [y for y in pr["h" + x] if y["sets"]][:5][::-1]
        if not u:
            filas += f'<div class="cf-2"><div class="cf-f">{eq(x)}<span class="cf-s">Sin partidos en el historial</span></div></div>'
            continue
        celdas = ""
        for r in u:
            s = sum(a > b for a, b in r["sets"])
            det = (f'{"Ganó" if r["gana"] else "Perdió"} {_marcador(r["sets"])}{"" if r["completo"] else " (por abandono)"} contra {r["rival"]}, '
                   f'{r["torneo"]}, {fa._fecha_corta(r["fecha"])}')
            celdas += f'<div class="{"g" if r["gana"] else "p"}" title="{_e(det)}"><b>{s}–{len(r["sets"]) - s}</b><small>{_e(r["rival"].split()[-1])}</small></div>'
        diez = pr["h" + x][:10]
        filas += (f'<div class="cf-2"><div class="cf-f">{eq(x)}<span class="cf-s">{sum(r["gana"] for r in diez)} de {len(diez)} ganados</span></div>'
                  f'<div class="cf-fo" style="grid-template-columns:repeat({len(u)},minmax(0,1fr))">{celdas}</div></div>')
    return fa._tarjeta("Forma actual", filas, "Últimos 5 partidos", "Sets ganados y perdidos. El más reciente, a la derecha.")


def _ctx_superficie(pr, eq):
    un_anio = pd.Timestamp(pr["hoy"]) - pd.Timedelta(days=365)
    celdas = f'<span class="h"></span><span class="h">{eq("a")}</span><span class="h">{eq("b")}</span>'
    for s in tm.SUPERFICIES:
        hoy = " hoy" if s == pr["sup"] else ""
        celdas += f'<span class="n{hoy}">{s}{"<small>hoy</small>" if hoy else ""}</span>'
        for x in "ab":
            h = [r for r in pr["h" + x] if r["sup"] == s and r["fecha"] >= un_anio]
            g = sum(r["gana"] for r in h)
            celdas += f'<span class="{hoy.strip()}">{g}–{len(h) - g}<small>{f"{g / len(h):.0%} ganados" if h else "no jugó"}</small></span>'
    nota = "Partidos ganados y perdidos en cada superficie." if pr["sup"] else "La superficie de este torneo no está confirmada: se calcula como pista dura."
    return fa._tarjeta("Superficie", f'<div class="tn-su">{celdas}</div>', "Último año", nota)


def _media(v):
    return sum(v) / len(v) if len(v) >= 4 else None


def _ctx_duelo(pr, eq):
    def datos(x):
        h = [r for r in pr["h" + x] if r["completo"]][:_HIST]
        st = [r["st"] for r in h if r["st"]]
        return {"sq": _media([s["yo"][3] / s["yo"][2] * 100 for s in st]), "rt": _media([(1 - s["el"][3] / s["el"][2]) * 100 for s in st]),
                "ace": _media([s["yo"][0] for s in st]), "df": _media([s["yo"][1] for s in st]), "br": _media([s["el"][4] for s in st]),
                "tot": _media([sum(a + b for a, b in r["sets"]) for r in h if r["mejor"] == 3]),
                "s1": _media([100.0 * (r["sets"][0][0] > r["sets"][0][1]) for r in h])}
    A, B = datos("a"), datos("b")
    filas, n = f'<div class="cf-f">{eq("a")}{eq("b")}</div>', 0
    for k, nombre, u, mas in (("sq", "Puntos ganados al saque", "%", True), ("rt", "Puntos ganados al resto", "%", True), ("ace", "Aces por partido", "", True),
                              ("df", "Dobles faltas", "", False), ("br", "Breaks por partido", "", True), ("s1", "Gana el 1.er set", "%", True),
                              ("tot", "Games por partido", "", None)):
        a, b = A[k], B[k]
        if a is None or b is None:
            continue
        n += 1
        g = ["", ""] if mas is None or abs(a - b) < 0.03 * (a + b) / 2 else [' class="g"', ""] if (a > b) == mas else ["", ' class="g"']
        fmt = lambda v: f"{v:.0f}%" if u else f"{v:.1f}"   # noqa: E731
        filas += f'<div><div class="cf-du"><b{g[0]}>{fmt(a)}</b><span>{nombre}</span><b{g[1]}>{fmt(b)}</b></div>{fa._barra(("l", a), ("v", b))}</div>'
    if not n:
        return fa._tarjeta("Duelo de estadísticas", '<div class="cf-s">Faltan estadísticas de alguno de los dos jugadores.</div>')
    nota = "" if None not in (A["sq"], B["sq"]) else " Los torneos menores no publican estadísticas de saque."
    return fa._tarjeta("Duelo de estadísticas", filas, f"Últimos {_HIST} partidos", "En negrita, el mejor de los dos." + nota)


def _ctx_cruces(pr, esc):
    ab, h = pr["ab"], pr["h2h"]
    if not h:
        return fa._tarjeta("Cara a cara", f'<div class="cf-s">{_e(ab["a"])} y {_e(ab["b"])} no se han enfrentado desde 2019.</div>', "Desde 2019")
    g = sum(x["gana"] for x in h)
    cab = (f'<div><div class="cf-hh"><div>{esc("a", "g")}<span><strong>{g}</strong><small>{_e(ab["a"])}</small></span></div><div class="m"></div>'
           f'<div>{esc("b", "g")}<span><strong>{len(h) - g}</strong><small>{_e(ab["b"])}</small></span></div></div>{fa._barra(("l", g), ("v", len(h) - g))}</div>')
    filas = "".join(f'<div class="cf-pa"><span title="{_e(x["torneo"])}">{fa._fecha_corta(x["fecha"])}<small>{_e(x["torneo"])}, {x["sup"].lower()}</small></span>'
                    f'<span class="cf-ma"><em class="g" style="text-align:right">{_e(ab["a" if x["gana"] else "b"])} '
                    f'{_marcador(x["sets"] if x["gana"] else [(b, a) for a, b in x["sets"]])}</em></span></div>' for x in h[:7])
    return fa._tarjeta("Cara a cara", f'{cab}<div style="margin-bottom:auto">{filas}</div>', fa._plural(len(h), "partido"),
                       "Se muestra quién ganó cada partido. No cambia el pronóstico: en las pruebas no mejoraba el acierto.")


def _ctx_motivos(pr):
    """Qué empuja el pronóstico hacia cada jugador: cuánto cambiaría el % si ese factor estuviera igualado."""
    filas = ""
    for nombre, ii in _GRUPOS:
        sin = [0.0 if i in ii else x for i, x in enumerate(pr["f"])]
        d = (pr["p_a"] - tm.prob_ganar(pr["tour"], sin, pr["mejor"])) * 100
        n = round(abs(d))
        ancho = min(abs(d) * 2, 50)
        lado = "l" if d > 0 else "v"
        a_favor = _e(pr["ab"]["a" if d > 0 else "b"]) + f" +{n}" if n else "Igualado"
        barra = f'<i class="{lado}" style="width:{ancho:.0f}%;{"right" if d > 0 else "left"}:50%"></i>' if n else ""
        filas += (f'<div class="tn-fa"><span>{nombre}</span><b>{a_favor}</b>'
                  f'<div class="tn-tr">{barra}</div></div>')
    return fa._tarjeta("Por qué este pronóstico", f"<div>{filas}</div>", "Puntos de probabilidad",
                       "Cuánto suma cada factor al porcentaje de ese jugador.")


def _contexto(p, pr):
    ids, logos = _ids(p, pr), _logos(p, pr)
    esc = lambda x, tam="s": nh._img_escudo(pr["ab"][x], ids, logos, tam)                          # noqa: E731
    eq = lambda x: f'<span class="cf-eq">{esc(x)}<b>{_e(pr["ab"][x])}</b></span>'                  # noqa: E731
    tarjetas = [_ctx_descanso(pr, eq), _ctx_forma(pr, eq), _ctx_superficie(pr, eq), _ctx_duelo(pr, eq), _ctx_cruces(pr, esc), _ctx_motivos(pr)]
    return nh._plegable("🧭 Contexto del partido", f'<div class="cx-grid cfg">{"".join(tarjetas)}</div>')


# --- Picks, simulación y acierto -----------------------------------------------------------------------------------------
def _html_picks(p, pr):
    m, ab, L = pr["m"], pr["ab"], tm.lineas(pr["m"])
    minimo = 0.70

    def mejor(claves):
        """La línea más útil de un mercado: la más difícil que conserva al menos el 80 %; si no hay, la más probable."""
        q = [(m.p(c), c) for c in claves]
        alto = [x for x in q if x[0] >= 0.80]
        return min(alto) if alto else max(q)

    def item(q, c, lado=None):
        k = [(x, *_cuantas(pr, c, x)[:2]) for x in ([lado] if lado else "ab")]
        pro = [f"{_e(explica(c, ab, pr['mejor']))}."] + [f"Se dio en {a} de los últimos {n} partidos de {_e(ab[x])}." for x, a, n in k if n]
        con = []
        if min(pr["na"], pr["nb"]) < 25:
            con.append("Hay pocos partidos de alguno de los dos en el historial.")
        if any(n >= 8 and a / n < q - 0.15 for _, a, n in k):
            con.append("En sus últimos partidos se dio menos de lo que espera el modelo.")
        con.append("Una lesión, un abandono o un mal día con el saque pueden arruinarlo.")
        ana = (f'<details class="pk-ana"><summary>🧠 Análisis del pick</summary><div class="an"><h5>Por qué es viable</h5><ul>'
               f'{"".join(f"<li>{x}</li>" for x in pro)}</ul><h5>Qué puede salir mal</h5><ul>{"".join(f"<li class=no>{x}</li>" for x in con)}</ul></div></details>')
        return (f'<div class="pk-it {"alto" if q >= 0.8 else "med"}"><span><b>{_e(texto(c, ab, pr["mejor"]))}</b>{ana}</span><span class="pk-rc">'
                f'<span class="pk-p">{q:.0%}</span><span class="pk-cu est">cuota <b>~{tm.cuota(q):.2f}</b></span></span></div>')

    def col(titulo, items, vacio="Sin picks con suficiente confianza."):
        return f'<div><div class="pk-tit">{titulo}</div>' + (f'<div class="pk-lista">{"".join(items)}</div>' if items else f'<div class="pk-vacio">{vacio}</div>') + "</div>"
    cols = ""
    for x in "ab":
        op = [mejor([c for c in L["jug"] if c[1] == x]), mejor([c for c in L["hcp"] if c[1] == x]),
              mejor([c for c in L["sets"] if c[0] == "sets" and c[1] == x]), (m.p(("gana", x)), ("gana", x)), (m.p(("set1", x)), ("set1", x))]
        cols += col(f"🎯 {_e(ab[x])}", [item(q, c, x) for q, c in sorted(op, key=lambda y: -y[0]) if q >= minimo])
    op = [mejor(L["total"]), mejor([c for c in L["sets"] if c[0] == "tsets"]), mejor(L["tb"]), mejor(L["total1"])]
    partido = [item(q, c) for q, c in sorted(op, key=lambda y: -y[0]) if q >= minimo]
    return nh._plegable("🎯 Picks más seguros", f'<div class="pk"><div class="pk-cols">{cols}</div><div style="margin-top:12px">'
                        f'{col("🎾 Mercados del partido", partido)}</div></div>', "pks")


def _html_simulacion(pr):
    m, ab = pr["m"], pr["ab"]
    marc = "".join(f'<div><b>{a}–{b}</b>{q:.0%}</div>' for a, b, q in m.sets())
    ga, gb = m.esperado()
    centro = math.floor(ga + gb) + 0.5
    tot = [f'<tr><td>{x:g} games</td><td>{m.p(("total", "mas", x)):.0%}</td><td>{m.p(("total", "menos", x)):.0%}</td></tr>' for x in (centro + k for k in (-4, -2, -1, 0, 1, 2, 4))]
    fav, otro = ("a", "b") if ga >= gb else ("b", "a")
    hcp = [f'<tr><td>{x:g}</td><td>{m.p(("games", fav, -x)):.0%}</td><td>{m.p(("games", otro, x)):.0%}</td></tr>' for x in (1.5, 2.5, 3.5, 4.5, 5.5, 6.5)]
    uno = sorted(((i, j, m.uno[i, j]) for i in range(8) for j in range(8) if m.uno[i, j] > 0), key=lambda x: -x[2])[:6]
    otros = [f"<tr><td>{n}</td><td>{q:.0%}</td></tr>" for n, q in ((f'{_e(ab["a"])} gana el 1.er set', m.p(("set1", "a"))), (f'{_e(ab["b"])} gana el 1.er set', m.p(("set1", "b"))),
                                                                   ("Hay tie-break", m.tb), ("Se llega al set decisivo", m.p(("tsets", "mas", pr["mejor"] - 0.5))))]
    cuerpo = (f'<div class="cx-h">Resultado en sets ({_e(ab["a"])} – {_e(ab["b"])})</div><div class="fx-marc">{marc}</div>'
              f'<div class="cx-h">1.er set: marcadores más probables</div><div class="fx-marc">{"".join(f"<div><b>{i}–{j}</b>{q:.0%}</div>" for i, j, q in uno)}</div>'
              + fa._tabla(["Total de games", "Más", "Menos"], tot)
              + '<div style="height:12px"></div>' + fa._tabla(["Hándicap de games", f"{_e(ab[fav])} −", f"{_e(ab[otro])} +"], hcp)
              + '<div style="height:12px"></div>' + fa._tabla(["Otros mercados", "Probabilidad"], otros))
    return fa._seccion("🎲 Simulación del partido", cuerpo, "Todos los porcentajes salen del mismo cálculo, punto a punto según quién saca.")


def _html_acierto(pr):
    filas = []
    for k, n in _NOMBRE_MERCADO.items():
        x = pr["acierto"].get(k)
        if x:
            total, prom = f"{x[0]:,}".replace(",", "."), "–" if x[1] is None else f"{x[1]:.0%}"
            filas.append(f'<tr><td>{n}</td><td>{total}</td><td>{prom}</td><td class="g">{x[2]:.0%}</td></tr>')
    return fa._seccion("✅ Acierto comprobado", fa._tabla(["Mercado", "Partidos", "Prometido", "Acertado"], filas),
                       f'Medido en partidos {pr["tour"]} de 2025 y 2026 que el modelo no usó para ajustarse. Las cuotas son estimadas: ESPN no publica las de tenis.')


def pronostico_html(p, pr):
    """Todo lo que se ve al abrir la tarjeta de un partido."""
    ab, q, m = pr["ab"], pr["p_a"], pr["m"]
    gana, x = "a" if q >= 0.5 else "b", max(q, 1 - q)
    sa, sb, _ = m.marcador()
    fuerza = "Muy parejo" if x < 0.56 else "Ligera ventaja" if x < 0.66 else "Ventaja clara" if x < 0.80 else "Amplia ventaja"
    secciones = _contexto(p, pr) + ("" if p["raro"] else _html_picks(p, pr) + _html_simulacion(pr)) + _html_acierto(pr)
    games = "" if p["raro"] else f"<span>{sum(m.esperado()):.0f} games esperados</span>"
    pts = ("–", "–") if p["raro"] else (sa, sb)
    return (f'<div class="pr"><div class="pr-marc">'
            f'<div class="pr-eq{" gana" if gana == "a" else ""}"><span class="pr-sg"><b>{_e(ab["a"])}</b></span><span class="pr-pts">{pts[0]}</span></div>'
            f'<div class="pr-mid">Pronóstico · sets<strong>Gana {_e(ab[gana])} · {x:.0%}</strong>{fuerza}</div>'
            f'<div class="pr-eq der{" gana" if gana == "b" else ""}"><span class="pr-pts">{pts[1]}</span><span class="pr-sg"><b>{_e(ab["b"])}</b></span></div></div>'
            f'<div class="pr-bar"><i style="width:{q * 100:.1f}%"></i><i class="v" style="flex:1"></i></div>'
            f'<div class="fx-leg"><span>{_e(ab["a"])} {q:.0%}</span>{games}<span>{_e(ab["b"])} {1 - q:.0%}</span></div>'
            f'<div class="pr-tiles">{_recuadros(p, pr)}</div>{_combinada(p, pr)}<div class="cx cxp">{secciones}</div></div>')
