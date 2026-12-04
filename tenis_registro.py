"""Tenis · historial de pronósticos: se guardan al verlos y se corrigen solos cuando termina el partido.

Se conserva la última versión vista ANTES del partido. Si se abre por primera vez con el partido en juego queda marcado con «vivo» y no
cuenta en los aciertos. Nada se borra con el tiempo. Carpeta: .cache_picks/tenis/ (o TENIS_PICKS_DIR), con copia en GitHub (respaldo_github).
"""
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

import respaldo_github as rgh
import tenis_analisis as ta
import tenis_datos as td
import tenis_modelo as tm
from common import ZONA

log = logging.getLogger(__name__)
_DIR = Path(os.environ.get("TENIS_PICKS_DIR") or Path(__file__).parent / ".cache_picks" / "tenis")
_RUTA, _BAK, _VISTAS = _DIR / "picks.json", _DIR / "picks.bak.json", _DIR / "vistas"
_NUBE = rgh.Respaldo("historial_tenis", aparte=("vistas/",), cada=900)
_CANDADO = threading.Lock()
_ERR, _TS = "tn_pk_err", "tn_pk_ts"
_ESPERA_S, _DURA_H, _ANULAR_DIAS = 90, 1.0, 5
_NOMBRES = {"gana": "Ganador del partido", "hcp": "Pick hándicap", "total": "Pick total", "sets": "Pick sets", "jug": "Picks de jugadores", "combi": "Combinada"}


# ---------------------------------------------------------------------------
# Archivo
# ---------------------------------------------------------------------------
def _leer(ruta):
    d = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(d, dict):
        raise ValueError("el historial no es un diccionario")
    return d


def _escribir(ruta, datos):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ruta)


def _unir(reg, otro):
    """Añade a `reg` lo que le falta; si un partido está en los dos, gana el que ya tiene resultado."""
    for k, v in (otro or {}).items():
        if isinstance(v, dict) and (k not in reg or (_cerrado(v) and not _cerrado(reg[k]))):
            reg[k] = v
    return reg


def _cerrado(r):
    return bool(r.get("final") or r.get("anulado"))


def _fusionar(rel, datos):
    if rel == "picks.json":
        guardar(_unir(_leer(_RUTA), json.loads(datos)))
    return rel == "picks.json"


def cargar():
    """El historial guardado. Si el archivo está dañado se aparta una copia y se usa la anterior: nunca se empieza de cero en silencio."""
    if _NUBE.activo() and not _NUBE.estado()["restaurado"]:
        try:
            _NUBE.restaurar(_DIR, _fusionar)
        except Exception:  # noqa: BLE001
            log.exception("tenis: no se pudo traer el historial de GitHub")
    for ruta in (_RUTA, _BAK):
        try:
            if ruta.exists():
                return _leer(ruta)
        except Exception as e:  # noqa: BLE001
            log.exception("tenis: no se pudo leer %s", ruta)
            if ruta == _RUTA:
                os.replace(ruta, ruta.with_name(f"picks.danado-{time.strftime('%Y%m%d-%H%M%S')}.json"))
                st.session_state[_ERR] = f"el historial estaba dañado ({type(e).__name__}) y se usó la copia anterior"
    return {}


def guardar(reg):
    try:
        with _CANDADO:
            try:
                previo = _leer(_RUTA)
                _unir(reg, previo)
                _escribir(_BAK, previo)
            except Exception:  # noqa: BLE001 - todavía no hay archivo, o estaba dañado
                pass
            _escribir(_RUTA, reg)
        _NUBE.encolar(_RUTA, rel="picks.json")
        return True
    except Exception as e:  # noqa: BLE001
        log.exception("tenis: no se pudo guardar el historial")
        st.session_state[_ERR] = f"{type(e).__name__}: {e}"
        return False


def _vista(clave):
    ruta = _VISTAS / f"{clave}.json"
    try:
        return _leer(ruta) if _NUBE.traer(ruta, f"vistas/{clave}.json") else {}
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------------------
# Guardar y corregir
# ---------------------------------------------------------------------------
def _entrada(p, pr):
    picks = [{"m": k, "c": list(x["c"]), "p": round(x["p"], 4), "ok": None} for k, x in pr["picks"].items()]
    picks += [{"m": "jug", "c": list(x["c"]), "p": round(x["p"], 4), "ok": None} for x in pr.get("jug") or []]
    co = pr["combi"]
    return {"id": p["id"], "tour": p["tour"], "fecha": p["fecha"], "torneo": p["torneo"], "ronda": p["ronda"], "mejor": p["mejor"], "ab": pr["ab"],
            "a": p["a"]["nombre"], "b": p["b"]["nombre"], "p_a": round(pr["p_a"], 4), "picks": picks,
            "combi": co and {"claves": [list(c) for c in co["claves"]], "p": round(co["p"], 4), "cuota": round(co["cuota"], 2), "ok": None},
            "final": None, "gana": None, "anulado": None}


def registrar(vistos):
    """Guarda los partidos que se están mostrando: [(partido, análisis, cabecera html, cuerpo html)]."""
    reg, cambio, ahora = cargar(), False, datetime.now(timezone.utc)
    for p, pr, cab, html in vistos:
        clave = f"{p['tour']}-{p['id']}"
        previo = reg.get(clave)
        vivo = p["estado"] != "pre" or (p["hora"] and pd.Timestamp(p["fecha"]).to_pydatetime() <= ahora and p["estado"] == "post")
        if previo and (_cerrado(previo) or vivo):      # lo de antes del partido no se toca
            continue
        nuevo = _entrada(p, pr)
        if vivo:
            nuevo["vivo"] = True
        if previo == nuevo:
            continue
        reg[clave], cambio = nuevo, True
        try:
            _escribir(_VISTAS / f"{clave}.json", {"cab": cab, "html": html})
            _NUBE.encolar(_VISTAS / f"{clave}.json", rel=f"vistas/{clave}.json")
        except Exception:  # noqa: BLE001
            log.exception("tenis: no se pudo guardar la tarjeta %s", clave)
    return guardar(reg) if cambio else True


def _corregir(r, sets, gana):
    r["final"], r["gana"] = [list(s) for s in sets], gana
    for x in r["picks"]:
        x["ok"] = bool(tm.cumple(x["c"], sets))
    if r.get("combi"):
        r["combi"]["ok"] = all(tm.cumple(c, sets) for c in r["combi"]["claves"])


def resolver(reg, forzar=False):
    """Busca en ESPN el resultado de los partidos pendientes."""
    ahora = datetime.now(timezone.utc)
    if not forzar and time.time() - st.session_state.get(_TS, 0) < _ESPERA_S:
        return reg
    st.session_state[_TS] = time.time()
    dias, cambio = {}, False
    for k, r in reg.items():
        ini = pd.Timestamp(r["fecha"])
        if not _cerrado(r) and ahora > ini.to_pydatetime() + timedelta(hours=_DURA_H):
            dias.setdefault((r["tour"], f"{ini.tz_convert('America/New_York'):%Y%m%d}"), []).append(k)
    for (tour, dia), claves in sorted(dias.items(), reverse=True)[:20]:
        try:
            res = {p["id"]: p for p in td._calendario(tour, dia)}
        except Exception as e:  # noqa: BLE001
            log.warning("tenis: resultados de %s %s: %s", tour, dia, e)
            continue
        for k in claves:
            r, p = reg[k], res.get(reg[k]["id"])
            if p and p["estado"] == "post" and p["gana"]:
                if p["fin"] == "STATUS_FINAL" and p["sets"]:
                    _corregir(r, p["sets"], p["gana"])
                else:
                    r["anulado"] = "abandono: las casas suelen anular estas apuestas"
                cambio = True
            elif p and "CANCEL" in p["fin"] or ahora - pd.Timestamp(r["fecha"]).to_pydatetime() > timedelta(days=_ANULAR_DIAS):
                r["anulado"], cambio = "no se jugó", True
    if cambio:
        guardar(reg)
    return reg


# ---------------------------------------------------------------------------
# Pantalla «📊 Historial»
# ---------------------------------------------------------------------------
def _aciertos(cerrados):
    """[(mercado, aciertos, total, prometido)] de los partidos terminados."""
    L = {"gana": [((r["p_a"] >= 0.5) == (r["gana"] == "a"), max(r["p_a"], 1 - r["p_a"])) for r in cerrados]}
    for r in cerrados:
        for x in r["picks"]:
            L.setdefault(x["m"], []).append((x["ok"], x["p"]))
        if r.get("combi"):
            L.setdefault("combi", []).append((r["combi"]["ok"], r["combi"]["p"]))
    return [(_NOMBRES[k], sum(o for o, _ in L[k]), len(L[k]), sum(p for _, p in L[k]) / len(L[k])) for k in _NOMBRES if L.get(k)]


def _banda(r):
    ab, mejor = r["ab"], r["mejor"]
    if r.get("anulado"):
        return f'<div class="hr-b pend"><span>🚫 Anulado: {r["anulado"]}</span></div>'
    if not r.get("final"):
        return '<div class="hr-b pend"><span>⏳ Pendiente: cuando termine aquí aparece el resultado y qué picks se cumplieron</span></div>'
    chips = [("Ganador", (r["p_a"] >= 0.5) == (r["gana"] == "a"))] + [(ta.texto(x["c"], ab, mejor), x["ok"]) for x in r["picks"]]
    if r.get("combi"):
        chips.append(("Combinada", r["combi"]["ok"]))
    vistos, html = set(), ""
    for t, ok in chips:
        if t not in vistos:
            vistos.add(t)
            html += f'<span class="{"si" if ok else "no"}">{"✅" if ok else "❌"} {t}</span>'
    return (f'<div class="hr-b fin"><span class="hr-m"><small>Final</small>{ab["a"]} <b>{ta._marcador(r["final"])}</b> {ab["b"]}</span>'
            f'<span class="hr-ok">{html}</span></div>')


def panel():
    from football_registro import _CSS_BANDA      # misma franja de resultado que el historial de fútbol
    st.markdown(f"<style>{_CSS_BANDA}</style>", unsafe_allow_html=True)
    c1, c2 = st.columns([3, 1.3], vertical_alignment="bottom")
    tour = c1.selectbox("Circuito", ["Todos", *td.CIRCUITOS], key="tn_hist_tour")
    forzar = c2.button("🔄 Buscar resultados", key="tn_hist_buscar", use_container_width=True, help="Lee en ESPN los partidos que ya terminaron.")
    with st.spinner("Buscando resultados…"):
        reg = resolver(cargar(), forzar)
    if st.session_state.get(_ERR):
        st.warning(f"Aviso del historial: {st.session_state[_ERR]}")
    lista = sorted((r for r in reg.values() if tour in ("Todos", r["tour"])), key=lambda r: r["fecha"], reverse=True)
    if not lista:
        st.info("Todavía no hay partidos guardados. Se guardan solos al abrir «Hoy» o «Mañana»; cuando terminen, aquí verás si el modelo acertó.")
        return
    fin = [r for r in lista if r.get("final") and not r.get("vivo")]
    m1, m2, m3 = st.columns(3)
    m1.metric("Partidos guardados", len(lista))
    m2.metric("Con resultado", sum(bool(r.get("final")) for r in lista))
    m3.metric("Pendientes", sum(not _cerrado(r) for r in lista))
    if fin:
        st.markdown("##### Acierto del modelo")
        st.dataframe(pd.DataFrame([{"Mercado": n, "Aciertos": k, "Total": t, "Acertado": f"{k / t:.0%}", "Prometido": f"{q:.0%}"} for n, k, t, q in _aciertos(fin)]),
                     hide_index=True, use_container_width=True)
    st.markdown("##### Partidos")
    tope = st.slider("Partidos a mostrar", 5, 100, 20, 5, key="tn_hist_n") if len(lista) > 10 else len(lista)
    for r in lista[:tope]:
        clave, f = f"{r['tour']}-{r['id']}", pd.Timestamp(r["fecha"]).tz_convert(ZONA)
        ico = "🚫" if r.get("anulado") else "⏳" if not r.get("final") else "✅" if (r["p_a"] >= 0.5) == (r["gana"] == "a") else "❌"
        with st.expander(f"{ico} {r['a']} vs {r['b']} · {r['torneo']} · {f:%d/%m/%Y}" + (" · ⏱ guardado en juego" if r.get("vivo") else "")):
            st.markdown(_banda(r), unsafe_allow_html=True)
            v = _vista(clave)
            if v.get("html"):
                with st.container(key=f"ten_prox_fila_h_{clave.replace('-', '_')}"):
                    st.markdown(f'<details class="gm" open><summary>{v["cab"]}</summary><div class="gm-b">{v["html"]}</div></details>', unsafe_allow_html=True)
    st.download_button("⬇️ Descargar historial (JSON)", json.dumps(reg, ensure_ascii=False), file_name="historial_tenis.json", mime="application/json",
                       key="tn_hist_bajar")
