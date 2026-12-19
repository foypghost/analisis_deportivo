"""Fútbol: misma estructura que la NBA, en un solo archivo.

Un grupo (Equipos) con sus vistas. Datos: football-data.co.uk (resultados, tiros, córners, tarjetas) y ESPN
(marcadores en vivo). Los datos se cargan una vez por selección de liga y temporadas.
"""
import io
import math
import re
import threading
import time
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

import confederaciones
import football_espn
import pulido
import selecciones
from common import (COLOR_A, COLOR_B, COLOR_NEG, COLOR_NEUTRO, COLOR_POS, ZONA, get_bytes, get_json,
                    num, racha_resultado)

# ================================================================ constantes
LIGAS = {
    "Premier League (Inglaterra)": "E0", "La Liga (España)": "SP1", "Bundesliga (Alemania)": "D1",
    "Serie A (Italia)": "I1", "Ligue 1 (Francia)": "F1", "Eredivisie (Países Bajos)": "N1",
    "Primeira Liga (Portugal)": "P1", "Premiership (Escocia)": "SC0",
    "Championship (Inglaterra, 2ª)": "E1", "Segunda División (España)": "SP2", "2. Bundesliga (Alemania)": "D2",
    "Serie B (Italia)": "I2", "Ligue 2 (Francia)": "F2", "Pro League (Bélgica)": "B1",
    "Süper Lig (Turquía)": "T1", "Super League (Grecia)": "G1",
    "League One (Inglaterra, 3ª)": "E2", "League Two (Inglaterra, 4ª)": "E3", "Championship (Escocia, 2ª)": "SC1",
}
SELECCIONES = "🌍 Selecciones nacionales"   # opción extra del selector de liga (no es una liga de football-data)
URL_SELECCIONES = "https://raw.githubusercontent.com/martj42/international_results/master/results.csv"
DESDE_SELECCIONES = 2010   # se descarga desde aquí: sirve para calcular el Elo con historia y elegir los años a analizar
LIGAS_AMERICA = {"Liga Argentina": "ARG", "Brasileirão (Brasil)": "BRA", "MLS (EE.UU.)": "USA", "Liga MX (México)": "MEX",
                 # más ligas populares (archivos /new/ de football-data.co.uk: solo resultados, sin tiros ni córners)
                 "Bundesliga (Austria)": "AUT", "Superliga (Dinamarca)": "DNK", "Super League (Suiza)": "SWZ",
                 "Eliteserien (Noruega)": "NOR", "Allsvenskan (Suecia)": "SWE", "Ekstraklasa (Polonia)": "POL",
                 "Liga I (Rumania)": "ROU", "J1 League (Japón)": "JPN",   # Rusia pasó a ESPN (football_espn.LIGAS_ESPN)
                 "Super League (China)": "CHN", "Premier Division (Irlanda)": "IRL", "Veikkausliiga (Finlandia)": "FIN"}
# Ligas que football-data.co.uk no trae (Chile, Israel, Colombia, Arabia Saudita…): se arman con los marcadores de ESPN
LIGAS_ESPN = {nombre: cod for nombre, (cod, _tipo) in football_espn.LIGAS_ESPN.items()}
TEMPORADAS = {"2026/27": "2627", "2025/26": "2526", "2024/25": "2425", "2023/24": "2324",
              "2022/23": "2223", "2021/22": "2122", "2020/21": "2021", "2019/20": "1920"}
BASE_URL = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"
URL_NEW = "https://www.football-data.co.uk/new/{code}.csv"
NUM = ["FTHG", "FTAG", "HTHG", "HTAG", "HS", "AS", "HST", "AST", "HC", "AC", "HF", "AF", "HY", "AY", "HR", "AR"]

# Códigos de liga de ESPN para el marcador en vivo
LIGAS_VIVO = {
    "Primera División de Chile": "chi.1", "Premier League": "eng.1", "La Liga": "esp.1",
    "Bundesliga": "ger.1", "Serie A": "ita.1", "Ligue 1": "fra.1", "Eredivisie": "ned.1", "Primeira Liga": "por.1",
    "Champions League": "uefa.champions", "Europa League": "uefa.europa", "Conference League": "uefa.europa.conf",
    "Copa del Rey": "esp.copa_del_rey", "Coppa Italia": "ita.coppa_italia", "DFB-Pokal": "ger.dfb_pokal",
    "FA Cup": "eng.fa", "Carabao Cup": "eng.league_cup", "Coupe de France": "fra.coupe_de_france",
    "Copa Libertadores": "conmebol.libertadores", "Copa Sudamericana": "conmebol.sudamericana",
    "MLS": "usa.1", "Liga Argentina": "arg.1", "Brasileirão": "bra.1", "Liga MX": "mex.1",
    "Primera A (Colombia)": "col.1", "Ligat ha'Al (Israel)": "isr.1", "Saudi Pro League": "ksa.1",
    "Copa Chile": "chi.copa_chi", "Copa do Brasil": "bra.copa_do_brazil", "Copa Argentina": "arg.copa",
    "AFC Champions League": "afc.champions", "Supercopa de España": "esp.super_cup",
    "Mundial de Clubes": "fifa.cwc", "Mundial (selecciones)": "fifa.world", "Amistosos de selecciones": "fifa.friendly",
}
ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/scoreboard"

# Etiquetas de las vistas (un solo lugar para editar nombres)
G_EQUIPOS = "🛡️ Equipos"
LINEAS, PROXIMOS, JUGADOR = "🎯 Líneas", "📅 Próximos", "🧍 Jugador"

Liga = namedtuple("Liga", "df t rat hist codigo")  # partidos, partidos por equipo, Elo, historial de Elo, código de liga


# ================================================================ datos
_MEMO: dict = {}
_MEMO_LOCK = threading.Lock()
_CERROJOS: dict = {}


VIEJO_MEMO = 1800   # segundos extra en que un dato vencido aún se sirve al instante mientras se renueva por detrás
MAX_MEMO = 260      # datos guardados como máximo (con todas las ligas de «Próximos» son unos 150): cada combinación de temporadas suma uno


def _guardar_memo(clave, ttl, valor):
    """Guarda `clave` y borra lo que ya venció del todo y, si aún sobran, lo que vence antes: la memoria no crece sin parar."""
    ahora = time.time()
    with _MEMO_LOCK:
        for k in [k for k, v in _MEMO.items() if ahora > v[0] + VIEJO_MEMO]:
            del _MEMO[k]
        _MEMO[clave] = (ahora + ttl, valor)
        for k in sorted(_MEMO, key=lambda k: _MEMO[k][0])[:max(len(_MEMO) - MAX_MEMO, 0)]:
            del _MEMO[k]


def _renovar_memo(clave, ttl, fn):
    """Recalcula `clave` en segundo plano (una sola vez a la vez); si falla, se queda el dato anterior."""
    with _MEMO_LOCK:
        cerrojo = _CERROJOS.setdefault(clave, threading.Lock())
    if not cerrojo.acquire(blocking=False):
        return

    def tarea():
        try:
            valor, guardar = fn()
            if guardar:
                _guardar_memo(clave, ttl, valor)
        except Exception:  # noqa: BLE001
            pass
        finally:
            cerrojo.release()
    threading.Thread(target=tarea, daemon=True).start()


def _memo(clave, ttl, fn, viejo=True):
    """Recuerda en memoria lo que devuelve fn() = (valor, guardar). Se comparte entre sesiones y NO se copia en cada clic
    (st.cache_data copia y vuelve a «hashear» los DataFrame grandes en cada interacción: eso hacía lenta la pantalla).
    Solo se guarda si guardar=True (un fallo pasajero no se queda una hora). Una sola sesión arma cada clave a la vez.
    viejo=True: si el dato venció hace poco se devuelve igual AL INSTANTE y se renueva por detrás (nadie espera)."""
    ahora = time.time()
    with _MEMO_LOCK:
        hit = _MEMO.get(clave)
    if hit:
        if ahora < hit[0]:
            return hit[1]
        if viejo and ahora < hit[0] + VIEJO_MEMO:
            _renovar_memo(clave, ttl, fn)
            return hit[1]
    with _MEMO_LOCK:
        cerrojo = _CERROJOS.setdefault(clave, threading.Lock())
    with cerrojo:
        with _MEMO_LOCK:
            hit = _MEMO.get(clave)
        if hit and time.time() < hit[0]:
            return hit[1]
        valor, guardar = fn()
        if guardar:
            _guardar_memo(clave, ttl, valor)
        return valor


def limpiar(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(subset=["HomeTeam", "AwayTeam", "FTHG", "FTAG"]).copy()
    df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
    for c in NUM:
        if c not in df.columns:
            df[c] = np.nan
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["Date"]).sort_values("Date").reset_index(drop=True)


def _bajar_temporada(season: str, league: str) -> pd.DataFrame:
    status, contenido = get_bytes(BASE_URL.format(season=season, league=league))
    if status == 404:
        return pd.DataFrame()
    return limpiar(pd.read_csv(io.StringIO(contenido.decode("latin-1"))))


descargar = st.cache_data(ttl=3600, show_spinner=False, max_entries=60)(_bajar_temporada)


def _bajar_america(codigo: str) -> pd.DataFrame:
    """Archivos /new/: todas las temporadas en un CSV (sin tiros ni córners)."""
    status, contenido = get_bytes(URL_NEW.format(code=codigo))
    if status == 404:
        return pd.DataFrame()
    raw = pd.read_csv(io.StringIO(contenido.decode("latin-1")))
    raw = raw.rename(columns={"Home": "HomeTeam", "Away": "AwayTeam", "HG": "FTHG", "AG": "FTAG"})
    if "HomeTeam" not in raw.columns or "FTHG" not in raw.columns:
        return pd.DataFrame()
    raw["Temporada"] = raw["Season"].astype(str) if "Season" in raw.columns else "Todas"
    return limpiar(raw)


descargar_america = st.cache_data(ttl=3600, show_spinner=False, max_entries=20)(_bajar_america)


def _bajar_selecciones() -> pd.DataFrame:
    """Resultados de selecciones nacionales (martj42/international_results). No trae tiros, córners ni tarjetas."""
    status, contenido = get_bytes(URL_SELECCIONES)
    if status == 404:
        return pd.DataFrame()
    raw = pd.read_csv(io.StringIO(contenido.decode("utf-8")))
    raw = raw.rename(columns={"date": "Date", "home_team": "HomeTeam", "away_team": "AwayTeam", "home_score": "FTHG",
                              "away_score": "FTAG", "tournament": "Torneo"})
    raw["Date"] = pd.to_datetime(raw["Date"], errors="coerce")
    raw = raw[raw["Date"].dt.year >= DESDE_SELECCIONES].copy()
    raw["Neutral"] = raw["neutral"].astype(str).str.upper().eq("TRUE")
    # confederación según el nombre original (en inglés), antes de traducir los nombres
    raw["ConfHome"], raw["ConfAway"] = raw["HomeTeam"].map(confederaciones.de), raw["AwayTeam"].map(confederaciones.de)
    raw["HomeTeam"], raw["AwayTeam"] = raw["HomeTeam"].map(selecciones.nombre), raw["AwayTeam"].map(selecciones.nombre)
    raw["Temporada"] = raw["Date"].dt.year.astype(str)
    return limpiar(raw)


descargar_selecciones = st.cache_data(ttl=3600, show_spinner=False, max_entries=2)(_bajar_selecciones)


def _cuota_previa(df: pd.DataFrame, *cols) -> pd.Series:
    """Primera columna de cuotas que exista (promedio del mercado antes del partido, si no Bet365/Pinnacle, si no las de cierre)."""
    out = pd.Series(np.nan, index=df.index)
    for c in cols:
        if c in df.columns:
            v = pd.to_numeric(df[c], errors="coerce")
            out = out.fillna(v.where(v > 1))
    return out


# Amistosos de selecciones, con su nombre en la tabla de resultados. Además de «Friendly», los torneos por invitación: ESPN los publica como
# amistosos (medido el 19 dic 2026 con las 126 selecciones que los jugaron) y los tres últimos, que ESPN no trae, son de la misma clase.
AMISTOSOS_SELECCIONES = {
    "Friendly", "FIFA Series", "CONCACAF Series", "Kirin Cup", "Unity Cup", "Canadian Shield", "Soccer Ashes", "Al Ain International Cup",
    "Jordan International Tournament", "Basra International Tournament", "The Kallang Football Series", "Tri-Nations Series", "Tri-Nations Cup",
    "South Asian Super Cup", "Morocco, Capital of African Football", "Diamond Jubilee International Football Tournament", "VFF Cup",
    "Merdeka Tournament", "Mapinduzi Cup", "MSG Prime Minister's Cup", "King's Cup", "Mukuru 4 Nations", "Outrigger Challenge Cup"}


def partidos_por_equipo(df: pd.DataFrame) -> pd.DataFrame:
    """Una fila por equipo y partido, con estadísticas y banderas para rachas y líneas.

    Las columnas Cuota* son las cuotas del PARTIDO (local / empate / visita y más-menos de 2.5), iguales en las dos filas: con ellas
    la prueba hacia atrás de «Próximos» se hace como en vivo, apoyada en las casas.
    Solo las selecciones traen `Amistoso` (las ligas no tienen amistosos)."""
    amistoso = {"Amistoso": df["Torneo"].isin(AMISTOSOS_SELECCIONES)} if "Torneo" in df.columns else {}
    cuotas = {"CuotaL": _cuota_previa(df, "AvgH", "B365H", "PSH", "AvgCH", "B365CH", "PSCH"),
              "CuotaE": _cuota_previa(df, "AvgD", "B365D", "PSD", "AvgCD", "B365CD", "PSCD"),
              "CuotaV": _cuota_previa(df, "AvgA", "B365A", "PSA", "AvgCA", "B365CA", "PSCA"),
              "CuotaMas25": _cuota_previa(df, "Avg>2.5", "B365>2.5", "P>2.5", "AvgC>2.5", "B365C>2.5", "PC>2.5"),
              "CuotaMenos25": _cuota_previa(df, "Avg<2.5", "B365<2.5", "P<2.5", "AvgC<2.5", "B365C<2.5", "PC<2.5")}

    def lado(local: bool) -> pd.DataFrame:
        p, q = ("H", "A") if local else ("A", "H")
        return pd.DataFrame({
            "Date": df["Date"], "Temporada": df["Temporada"],
            "Equipo": df["HomeTeam"] if local else df["AwayTeam"], "Rival": df["AwayTeam"] if local else df["HomeTeam"],
            "Condicion": "Local" if local else "Visita", "Neutral": df["Neutral"] if "Neutral" in df.columns else False,
            "Conf": df["ConfHome" if local else "ConfAway"] if "ConfHome" in df.columns else None,
            "GF": df[f"FT{p}G"], "GC": df[f"FT{q}G"], "GF1T": df[f"HT{p}G"], "GC1T": df[f"HT{q}G"],
            "Tiros": df[f"{p}S"], "TirosRival": df[f"{q}S"], "TP": df[f"{p}ST"], "TPRival": df[f"{q}ST"],
            "Corners": df[f"{p}C"], "CornersRival": df[f"{q}C"], "Faltas": df[f"{p}F"],
            "Amarillas": df[f"{p}Y"], "Rojas": df[f"{p}R"],
            "FaltasRival": df[f"{q}F"], "AmarillasRival": df[f"{q}Y"], "RojasRival": df[f"{q}R"],
            "Arbitro": df["Referee"].astype("string").str.strip() if "Referee" in df.columns else None, **cuotas, **amistoso})

    t = pd.concat([lado(True), lado(False)], ignore_index=True).sort_values(["Equipo", "Date"]).reset_index(drop=True)
    t["Resultado"] = np.where(t.GF > t.GC, "G", np.where(t.GF < t.GC, "P", "E"))
    t["Puntos"] = t["Resultado"].map({"G": 3, "E": 1, "P": 0})
    t["Gana"], t["Pierde"] = t.Resultado == "G", t.Resultado == "P"
    t["SinPerder"], t["SinGanar"] = t.Resultado != "P", t.Resultado != "G"
    t["ArcoEnCero"], t["Anota"], t["Concede"] = t.GC == 0, t.GF > 0, t.GC > 0
    t["Total"], t["Margen"] = t.GF + t.GC, t.GF - t.GC
    t["Over25"], t["BTTS"] = t.Total > 2.5, (t.GF > 0) & (t.GC > 0)
    t["BTTSn"] = t["BTTS"].astype(float)
    t["Goles1T"] = t.GF1T + t.GC1T
    t["Goles2T"] = t.Total - t.Goles1T
    t["CornersTotal"] = t.Corners + t.CornersRival
    dia = t["Date"].dt.normalize()
    desc = (dia - dia.groupby(t["Equipo"]).shift()).dt.days - 1
    t["Descanso"] = desc.where(desc <= 14).clip(lower=0)
    return t


# ================================================================ modelos
def _elo(df: pd.DataFrame, k: float = 20.0, ventaja: float = 60.0, regresion: float = 0.25):
    """Elo por equipo con multiplicador por diferencia de goles y regresión parcial entre temporadas."""
    rat, ult, hist = {}, {}, []
    for r in df.sort_values("Date").itertuples(index=False):
        h, a = r.HomeTeam, r.AwayTeam
        for tm in (h, a):
            if tm not in rat:
                rat[tm] = 1500.0
            elif regresion and ult.get(tm) != r.Temporada:
                rat[tm] = (1 - regresion) * rat[tm] + regresion * 1500.0
            ult[tm] = r.Temporada
        dif = rat[h] + (0.0 if getattr(r, "Neutral", False) else ventaja) - rat[a]
        esp = 1 / (1 + 10 ** (-dif / 400))
        res = 1.0 if r.FTHG > r.FTAG else 0.0 if r.FTHG < r.FTAG else 0.5
        delta = k * (math.log(abs(r.FTHG - r.FTAG) + 1) + 1) * (res - esp)
        rat[h], rat[a] = rat[h] + delta, rat[a] - delta
        hist += [(r.Date, h, rat[h]), (r.Date, a, rat[a])]
    return rat, pd.DataFrame(hist, columns=["Date", "Equipo", "Elo"])


calcular_elo = st.cache_data(show_spinner=False, max_entries=30)(_elo)


def _poisson(k: int, lam: float) -> float:
    return math.exp(-lam) * lam ** k / math.factorial(k)


def predecir(df: pd.DataFrame, local: str, visita: str, max_goles: int = 7):
    """Modelo Poisson con ataque y defensa local/visita. Devuelve (goles esperados local, visita, matriz de marcadores)."""
    pl, pv = df["FTHG"].mean(), df["FTAG"].mean()
    loc = df.groupby("HomeTeam").agg(gf=("FTHG", "mean"), gc=("FTAG", "mean"))
    vis = df.groupby("AwayTeam").agg(gf=("FTAG", "mean"), gc=("FTHG", "mean"))
    lam_l = (loc.gf[local] / pl) * (vis.gc[visita] / pl) * pl
    lam_v = (vis.gf[visita] / pv) * (loc.gc[local] / pv) * pv
    m = np.array([[_poisson(i, lam_l) * _poisson(j, lam_v) for j in range(max_goles + 1)] for i in range(max_goles + 1)])
    return lam_l, lam_v, m / m.sum()


def _resumen_modelo(m: np.ndarray) -> dict:
    n = m.shape[0]
    idx = np.add.outer(np.arange(n), np.arange(n))
    return {"L": np.tril(m, -1).sum(), "E": np.trace(m), "V": np.triu(m, 1).sum(),
            "o15": m[idx > 1.5].sum(), "o25": m[idx > 2.5].sum(), "o35": m[idx > 3.5].sum(), "btts": m[1:, 1:].sum()}


# ================================================================ vistas: Equipos
# ---------------------------------------------------------------- Líneas
def vista_lineas(liga):
    """Líneas de equipos con escudos, igual que la NBA (ver football_lineas.py)."""
    import football_lineas  # aquí dentro para no crear una importación circular
    football_lineas.render(liga)


def vista_proximos(liga):
    """Partidos de hoy y mañana con su pronóstico; «Analizar» lleva a «Líneas» con los dos equipos ya cargados."""
    import football_proximos
    football_proximos.proximos_todas()   # cartelera de todas las ligas: ya no se elige liga ni temporadas


def vista_jugador(liga):
    """Estadísticas de un jugador y cómo le fue contra el rival (ver football_lineas.render_jugador)."""
    import football_lineas  # aquí dentro para no crear una importación circular
    football_lineas.render_jugador(liga)


# ================================================================ en vivo
@st.cache_data(ttl=20, show_spinner=False, max_entries=150)
def marcador_en_vivo(liga: str) -> list[dict]:
    j = get_json(ESPN.format(liga=liga))
    out = []
    for e in j.get("events", []):
        comp = (e.get("competitions") or [{}])[0]
        est = e.get("status") or comp.get("status") or {}
        tipo = est.get("type") or {}
        cs = comp.get("competitors") or []
        loc = next((c for c in cs if c.get("homeAway") == "home"), None)
        vis = next((c for c in cs if c.get("homeAway") == "away"), None)
        if not loc or not vis:
            continue
        nombre = lambda c: (c.get("team") or {}).get("displayName") or "?"  # noqa: E731
        ids = {str((loc.get("team") or {}).get("id")): "L", str((vis.get("team") or {}).get("id")): "V"}
        eventos = []
        for d in comp.get("details") or []:
            tx = (d.get("type") or {}).get("text") or ""
            minuto = (d.get("clock") or {}).get("displayValue") or ""
            quien = ", ".join(a.get("displayName", "") for a in d.get("athletesInvolved", []))
            eventos.append((minuto, tx, quien, ids.get(str((d.get("team") or {}).get("id")), "")))
        out.append({"id": str(e.get("id") or ""), "estado": tipo.get("state", "pre"), "minuto": est.get("displayClock") or tipo.get("shortDetail") or "",
                    "detalle": tipo.get("shortDetail") or "", "fecha": e.get("date"),
                    "local": nombre(loc), "visita": nombre(vis),
                    "gl": num(loc.get("score")), "gv": num(vis.get("score")), "eventos": eventos})
    return out


def _avisar_marcadores(liga_n, partidos, filas):
    """Marca (invisible) el marcador de cada partido en vivo; movimiento.py detecta el cambio y celebra el gol.
    El id lleva liga y equipos para que no se confunda un partido con otro."""
    from html import escape
    marcas = []
    for p, fila in zip(partidos, filas):
        if p["estado"] != "in":
            continue
        ident = escape(f"{liga_n}|{p['local']}|{p['visita']}", quote=True)
        nombre = escape(f"{p['local']} vs {p['visita']}", quote=True)
        marcas.append(f'<span class="pl-hook" data-pl-score data-pl-id="{ident}" data-pl-nombre="{nombre}">{escape(fila["Marcador"])}</span>')
    if marcas:
        st.markdown("".join(marcas), unsafe_allow_html=True)


def live_panel():
    liga_n = st.selectbox("Liga", list(LIGAS_VIVO), key="f_live_liga")
    try:
        partidos = marcador_en_vivo(LIGAS_VIVO[liga_n])
    except Exception as e:  # noqa: BLE001
        st.error(f"No se pudo leer el marcador de ESPN: {e}")
        return
    if not partidos:
        st.info("No hay partidos de esta liga hoy.")
        return
    orden = {"in": 0, "pre": 1, "post": 2}
    partidos = sorted(partidos, key=lambda p: orden.get(p["estado"], 3))
    filas = []
    for p in partidos:
        det = p["minuto"] if p["estado"] == "in" else p["detalle"]
        if p["estado"] == "pre" and p["fecha"]:
            try:
                det = pd.to_datetime(p["fecha"], utc=True).tz_convert(ZONA).strftime("%d/%m %H:%M")
            except Exception:  # noqa: BLE001
                pass
        marc = f"{p['gl']:.0f} - {p['gv']:.0f}" if p["gl"] is not None and p["gv"] is not None else "-"
        filas.append({"Estado": {"in": "🔴 En vivo", "post": "Final", "pre": "Por jugar"}.get(p["estado"], p["estado"]),
                      "Detalle": det, "Local": p["local"], "Marcador": marc, "Visita": p["visita"]})
    vivo = sum(p["estado"] == "in" for p in partidos)
    st.caption(f"{vivo} en vivo · {len(partidos)} partidos · actualizado {pd.Timestamp.now(tz=ZONA).strftime('%H:%M:%S')}")
    st.dataframe(pd.DataFrame(filas), hide_index=True, use_container_width=True)
    _avisar_marcadores(liga_n, partidos, filas)   # movimiento.py: fanfarria, confeti y aviso cuando cambia un marcador
    con_box = [i for i, p in enumerate(partidos) if p["estado"] in ("in", "post") and p.get("id")]
    if con_box:      # box del partido elegido: marcador, goles, jugadores y estadísticas (se refresca con el panel)
        import box_vivo
        i = st.selectbox("Box del partido", con_box, key="f_live_box",
                         format_func=lambda i: f"{partidos[i]['local']} {filas[i]['Marcador']} {partidos[i]['visita']} — {filas[i]['Estado']}")
        box_vivo.futbol(LIGAS_VIVO[liga_n], partidos[i]["id"], f"centro_{partidos[i]['id']}", liga_n)
    con_ev = [i for i, p in enumerate(partidos) if p["eventos"]]
    if con_ev:
        i = st.selectbox("Ver goles y tarjetas", con_ev, key="f_live_ev",
                         format_func=lambda i: f"{partidos[i]['local']} {filas[i]['Marcador']} {partidos[i]['visita']}")
        for minuto, tx, quien, lado in partidos[i]["eventos"]:
            st.write(f"`{minuto}` {tx} — {quien} ({'local' if lado == 'L' else 'visita' if lado == 'V' else ''})")


# ================================================================ página
# Un solo lugar para añadir, quitar o reordenar vistas: grupo -> {etiqueta: función(liga)}.
VISTAS = {
    G_EQUIPOS: {LINEAS: vista_lineas, PROXIMOS: vista_proximos, JUGADOR: vista_jugador},
}
GRUPOS = {grupo: list(vistas) for grupo, vistas in VISTAS.items()}
GRUPOS_MENU = GRUPOS   # el menú lateral dibuja estas subsecciones


def _temporadas_por_defecto():
    """La temporada en curso y la anterior (las europeas empiezan en agosto), solo si existen en TEMPORADAS."""
    hoy = pd.Timestamp.today()
    ini = hoy.year if hoy.month >= 7 else hoy.year - 1
    etiquetas = [f"{a}/{(a + 1) % 100:02d}" for a in (ini, ini - 1)]
    return [e for e in etiquetas if e in TEMPORADAS] or list(TEMPORADAS)[:2]


_CLAVE_TS = "f_datos_ts"  # momento en que esta sesión cargó los datos de la liga


def _actualizar():
    """Callback del botón: vacía las cachés de datos y fuerza a recargar la liga."""
    for f in (descargar, descargar_america, descargar_selecciones, calcular_elo, marcador_en_vivo):
        f.clear()
    import football_recientes
    football_recientes.limpiar_cache()   # (los bloques de ESPN ya cerrados no cambian: no se vuelven a pedir)
    with _MEMO_LOCK:
        _MEMO.clear()
    st.session_state.pop(_CLAVE_TS, None)


AYUDA_ACTUALIZAR = "Vuelve a descargar los partidos y marcadores. Los archivos de football-data.co.uk se guardan 1 hora."


def _barra_datos():
    """Misma barra que la NBA: cuándo se cargaron los datos + botón para actualizarlos."""
    ts = st.session_state.get(_CLAVE_TS)
    _, c2 = st.columns([5, 2], vertical_alignment="center")   # solo el botón: sin el texto «Datos al…»
    c2.button(":material/refresh: Actualizar datos", on_click=_actualizar, use_container_width=True, key="f_actualizar",
              help=AYUDA_ACTUALIZAR)


def _cargar_selecciones(columna):
    """Selecciones nacionales: años y tipo de partido en la página. El Elo se calcula con todo el historial descargado
    (desde 2010), así el ranking es el de hoy aunque analices solo un año. Devuelve Liga o None si falla."""
    try:
        completo = _memo(("sel_raw",), 3600, lambda: (_bajar_selecciones(), True), viejo=False)
    except Exception as e:  # noqa: BLE001
        _barra_datos()
        st.error(f"No se pudieron descargar los resultados de selecciones: {e}")
        return None
    if completo.empty:
        _barra_datos()
        st.error("No hay resultados de selecciones disponibles ahora.")
        return None
    anios = sorted(completo["Temporada"].unique(), reverse=True)
    hoy = pd.Timestamp.today().year
    temps = columna.multiselect("Años", anios, default=[a for a in (str(hoy), str(hoy - 1), str(hoy - 2)) if a in anios] or anios[:3],
                                key="f_sel_anios")
    tipo = st.radio("Partidos", ["Todos", "Oficiales (sin amistosos)", "Solo amistosos"], horizontal=True, key="f_sel_tipo")
    if not temps:
        _barra_datos()
        st.info("Elige al menos un año arriba.")
        return None
    df = completo[completo["Temporada"].isin(temps)]
    if tipo.startswith("Oficiales"):
        df = df[df["Torneo"] != "Friendly"]
    elif tipo.startswith("Solo"):
        df = df[df["Torneo"] == "Friendly"]
    df = df.reset_index(drop=True)
    if df.empty:
        _barra_datos()
        st.error("No hay partidos con ese filtro.")
        return None
    rat, hist = _memo(("sel_elo",), 3600, lambda: (_elo(completo, 30.0, 100.0, 0.0), True))   # sin ventaja de local en cancha neutral ni regresión por año
    st.session_state.setdefault(_CLAVE_TS, pd.Timestamp.now(tz=ZONA))
    _barra_datos()
    st.caption("Selecciones nacionales: solo resultados (no trae tiros, córners ni tarjetas).")
    return _memo(("sel", tuple(temps), tipo), 3600, lambda: (Liga(df, partidos_por_equipo(df), rat, hist, "INT"), True))


def _liga_europa(liga_n, temps):
    """(Liga | None, avisos). Descarga las temporadas A LA VEZ y arma tabla por equipo + Elo; el conjunto se recuerda 1 hora."""
    def armar():
        def bajar(tn):
            try:
                d = _memo(("temp", TEMPORADAS[tn], LIGAS[liga_n]), 3600,
                          lambda: (_bajar_temporada(TEMPORADAS[tn], LIGAS[liga_n]), True), viejo=False)
                return tn, d, None
            except Exception as e:  # noqa: BLE001
                return tn, None, e
        frames, avisos, completo = [], [], True
        with ThreadPoolExecutor(max(1, min(len(temps), 8))) as ex:
            for tn, d, err in ex.map(bajar, temps):
                if err is not None:
                    avisos.append(f"No se pudo cargar {tn}: {err}")
                    completo = False
                elif d.empty:
                    avisos.append(f"No se pudo cargar {tn}: archivo no disponible aún")
                else:
                    frames.append(d.assign(Temporada=tn))
        if not frames:
            return (None, avisos), False
        df = pd.concat(frames, ignore_index=True).sort_values("Date").reset_index(drop=True)
        rat, hist = _elo(df)
        return (Liga(df, partidos_por_equipo(df), rat, hist, LIGAS[liga_n]), avisos), completo
    return _memo(("liga", liga_n, tuple(temps)), 3600, armar)


def _america_df(codigo):
    return _memo(("am", codigo), 3600, lambda: (_bajar_america(codigo), True), viejo=False)


def _liga_america(liga_n, temps):
    def armar():
        base = _america_df(LIGAS_AMERICA[liga_n])
        if base is None or base.empty:
            return (None, []), False
        df = base[base["Temporada"].isin(temps)].copy().sort_values("Date").reset_index(drop=True)
        if df.empty:
            return (None, []), False
        rat, hist = _elo(df)
        return (Liga(df, partidos_por_equipo(df), rat, hist, None), []), True
    return _memo(("liga", liga_n, tuple(temps)), 3600, armar)


def _espn_df(liga_n):
    """Partidos de una liga o torneo de ESPN (formato football-data, ya limpio). Se recuerda 1 hora."""
    cod, tipo = football_espn.TODAS[liga_n]
    return _memo(("espn", cod), 3600, lambda: (limpiar(football_espn.bajar_liga(cod, tipo)), True), viejo=True)


def _liga_espn(liga_n, temps):
    def armar():
        try:
            base = _espn_df(liga_n)
        except Exception as e:  # noqa: BLE001
            return (None, [f"No se pudo cargar {liga_n} desde ESPN: {e}"]), False
        if base is None or base.empty:
            return (None, [f"ESPN no tiene partidos recientes de {liga_n}."]), False
        df = base[base["Temporada"].isin(temps)].copy().sort_values("Date").reset_index(drop=True)
        if df.empty:
            return (None, []), False
        rat, hist = _elo(df)
        return (Liga(df, partidos_por_equipo(df), rat, hist, football_espn.TODAS[liga_n][0]), []), True
    return _memo(("liga", liga_n, tuple(temps)), 3600, armar)


def _temps_espn(liga_n):
    """Temporadas disponibles de una liga de ESPN (la más reciente primero); [] si no se pudo cargar."""
    try:
        base = _espn_df(liga_n)
    except Exception:  # noqa: BLE001
        return []
    return sorted(base["Temporada"].unique(), reverse=True) if base is not None and not base.empty else []


# ---- ligas de ESPN en segundo plano: NUNCA hacen esperar a la pantalla ----
# Cada liga de ESPN son 3 peticiones; con 40 ligas, cargarlas al abrir «Próximos» o «Líneas» haría esperar a la página (y ESPN
# bloquea la IP si se le pide todo a la vez). Por eso se cargan de una en una en un hilo aparte; mientras no estén listas, esas
# ligas simplemente no aparecen (o salen solo con calendario) y se suman solas al siguiente refresco.
# Los torneos internacionales (TORNEOS_ESPN) solo se cargan si la pantalla los pide, es decir, los días que tienen partidos.
_ESPN_LISTO: dict = {}          # liga -> (Liga o None, momento en que se cargó)
_ESPN_PRIORIDAD: list = []      # ligas que pidió la pantalla (van primero)
_ESPN_PEDIDA: dict = {}         # liga -> momento en que la pantalla la pidió por primera vez
_ESPN_ESPERA_MAX = 240          # si pasados estos segundos no hay resultado, la pantalla deja de decir «Descargando…»
_ESPN_LOCK = threading.Lock()
_ESPN_REFRESCO = 1800           # cada cuánto se renueva una liga ya cargada (segundos)


def _armar_espn_defecto(clave):
    temps = _temps_espn(clave)[:2]
    return _liga_espn(clave, tuple(temps))[0] if temps else None


def _hilo_espn():
    yo = threading.current_thread()
    while getattr(yo, "activo", True):   # un hilo de una versión anterior del módulo se apaga solo
        with _ESPN_LOCK:
            ahora = time.time()
            pend = [c for c in _ESPN_PRIORIDAD if c in football_espn.TODAS]
            ciclo = [*LIGAS_ESPN, *(c for c in football_espn.TORNEOS_ESPN if c in _ESPN_LISTO)]
            pend += [c for c in ciclo if c not in pend and (c not in _ESPN_LISTO or ahora - _ESPN_LISTO[c][1] > _ESPN_REFRESCO)]
            clave = pend[0] if pend else None
            if clave in _ESPN_PRIORIDAD:
                _ESPN_PRIORIDAD.remove(clave)
        if clave is None:
            time.sleep(30)
            continue
        try:
            lg = _armar_espn_defecto(clave)
        except Exception:  # noqa: BLE001
            lg = None
        with _ESPN_LOCK:
            viejo = _ESPN_LISTO.get(clave, (None, 0))[0]
            _ESPN_LISTO[clave] = (lg if lg is not None else viejo, time.time() if lg is not None else time.time() - _ESPN_REFRESCO + 300)
        time.sleep(1.0)   # respiro entre ligas: ESPN no ve ráfagas


def _lanzar_hilo_espn():
    """Streamlit vuelve a importar este archivo cuando cambia; el hilo viejo sigue vivo pero trabaja con las variables de la versión
    anterior, y el módulo nuevo se quedaba sin nadie que descargara. Por eso cada hilo anota a qué versión pertenece."""
    propio = None
    for h in threading.enumerate():
        if h.name != "ligas-espn":
            continue
        if getattr(h, "version", None) is _ESPN_LISTO:
            propio = h
        else:
            h.activo = False
    if propio is None:
        h = threading.Thread(target=_hilo_espn, daemon=True, name="ligas-espn")
        h.version = _ESPN_LISTO
        h.start()


def liga_espn_lista(clave, prioridad=True):
    """Liga de ESPN ya cargada o None (sin esperar). Si no está, la pone primera en la cola del hilo de fondo."""
    _lanzar_hilo_espn()
    with _ESPN_LOCK:
        hit = _ESPN_LISTO.get(clave)
        _ESPN_PEDIDA.setdefault(clave, time.time())
        if prioridad and (hit is None or hit[0] is None) and clave not in _ESPN_PRIORIDAD:
            _ESPN_PRIORIDAD.insert(0, clave)
    return hit[0] if hit else None


def espn_sin_probar(claves):
    """De esas ligas, las de ESPN que todavía no se intentaron bajar. Una que ya falló no cuenta: ESPN no sirve algunas (3. Liga…)."""
    ahora = time.time()
    with _ESPN_LOCK:
        return [c for c in claves if c in football_espn.TODAS and c not in _ESPN_LISTO
                and ahora - _ESPN_PEDIDA.get(c, ahora) < _ESPN_ESPERA_MAX]


def _liga_defecto(clave):
    """La liga (o las selecciones) con la configuración por defecto de la pantalla: temporada actual y anterior / últimos 3 años.
    Es la misma que arma _cargar_liga, así comparten memoria. None si no se puede cargar."""
    try:
        if clave == SELECCIONES:
            completo = _memo(("sel_raw",), 3600, lambda: (_bajar_selecciones(), True), viejo=False)
            if completo.empty:
                return None
            anios = sorted(completo["Temporada"].unique(), reverse=True)
            hoy = pd.Timestamp.today().year
            temps = [a for a in (str(hoy), str(hoy - 1), str(hoy - 2)) if a in anios] or anios[:3]
            df = completo[completo["Temporada"].isin(temps)].reset_index(drop=True)
            if df.empty:
                return None
            rat, hist = _memo(("sel_elo",), 3600, lambda: (_elo(completo, 30.0, 100.0, 0.0), True))
            return _memo(("sel", tuple(temps), "Todos"), 3600, lambda: (Liga(df, partidos_por_equipo(df), rat, hist, "INT"), True))
        if clave in LIGAS_AMERICA:
            base = _america_df(LIGAS_AMERICA[clave])
            if base is None or base.empty:
                return None
            return _liga_america(clave, tuple(sorted(base["Temporada"].unique(), reverse=True)[:2]))[0]
        if clave in football_espn.TODAS:
            return liga_espn_lista(clave)   # sin esperar: la carga va por detrás
        return _liga_europa(clave, tuple(_temporadas_por_defecto()))[0]
    except Exception:  # noqa: BLE001
        return None


def universos(actual_clave=None, actual_liga=None):
    """{nombre de liga: Liga} de TODAS las ligas y de las selecciones que se puedan cargar, en el orden del selector.
    Se cargan a la vez y quedan en memoria; la liga que el usuario tiene elegida entra con sus propios filtros."""
    claves = list(LIGAS) + list(LIGAS_AMERICA) + list(LIGAS_ESPN) + [SELECCIONES]

    def cargar(c):
        if c == actual_clave and actual_liga is not None:
            return actual_liga
        return liga_espn_lista(c, prioridad=False) if c in LIGAS_ESPN else _liga_defecto(c)
    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(cargar, claves))
    return {c: lg for c, lg in zip(claves, res) if lg is not None}


def _cargar_liga():
    """Selector de liga y temporadas dentro de la página (ya no en el menú lateral) + carga de datos.
    Devuelve Liga o None si falla."""
    c1, c2 = st.columns([2, 3], vertical_alignment="bottom")
    liga_n = c1.selectbox("Liga", list(LIGAS) + list(LIGAS_AMERICA) + list(LIGAS_ESPN) + [SELECCIONES], key="f_liga")
    if liga_n == SELECCIONES:
        return _cargar_selecciones(c2)
    america = liga_n in LIGAS_AMERICA
    de_espn = liga_n in LIGAS_ESPN
    if de_espn:
        with st.spinner(f"Descargando {liga_n} desde ESPN…"):
            opciones = _temps_espn(liga_n)
        if not opciones:
            st.error(f"No se pudo descargar {liga_n} desde ESPN.")
        temps = c2.multiselect("Temporadas", opciones, default=opciones[:2], key=f"f_temps_espn_{LIGAS_ESPN[liga_n]}")
    elif america:
        base_am = None
        try:
            base_am = _america_df(LIGAS_AMERICA[liga_n])
        except Exception as e:  # noqa: BLE001
            st.error(f"No se pudo descargar {liga_n}: {e}")
        opciones = sorted(base_am["Temporada"].unique(), reverse=True) if base_am is not None and not base_am.empty else []
        temps = c2.multiselect("Temporadas", opciones, default=opciones[:2], key=f"f_temps_{LIGAS_AMERICA[liga_n]}")
    else:
        temps = c2.multiselect("Temporadas", list(TEMPORADAS), default=_temporadas_por_defecto(), key="f_temps_eu")
    if not temps:
        _barra_datos()
        st.info("Elige al menos una temporada arriba.")
        return None

    liga, avisos = (_liga_espn if de_espn else _liga_america if america else _liga_europa)(liga_n, tuple(temps))
    for a in avisos:
        st.warning(a)
    if liga is None:
        _barra_datos()
        st.error("No hay datos para mostrar.")
        return None
    df = liga.df
    st.session_state.setdefault(_CLAVE_TS, pd.Timestamp.now(tz=ZONA))
    _barra_datos()
    return liga


def _cargar_liga_unica():
    """Para «Líneas»: sin selector de liga ni de temporadas. Se carga la liga principal con las temporadas por defecto; los equipos
    de las demás ligas y selecciones los trae el catálogo del propio buscador. El botón «Actualizar datos» lo pone la cabecera de
    «Líneas», al lado del título (football_lineas.render); aquí solo si algo falla."""
    liga_n = next(iter(LIGAS))
    st.session_state["f_liga"] = liga_n
    liga, avisos = _liga_europa(liga_n, tuple(_temporadas_por_defecto()))
    for a in avisos:
        st.warning(a)
    if liga is None:
        _barra_datos()
        st.error("No hay datos para mostrar.")
        return None
    st.session_state.setdefault(_CLAVE_TS, pd.Timestamp.now(tz=ZONA))
    return liga


def render():
    import diag
    import football_lineas  # aquí dentro para no crear una importación circular
    diag.iniciar()
    football_lineas.fondo_futbol()
    if st.session_state.pop("f_ir_a_lineas", False):   # lo pone el botón «Analizar» de Próximos
        st.session_state["sl_f_grupo"] = G_EQUIPOS
        st.session_state[f"sl_f_vista_{G_EQUIPOS}"] = LINEAS
    # El grupo y la vista se eligen en el menú lateral (marca.navegacion), que guarda lo elegido en session_state.
    grupo = st.session_state.get("sl_f_grupo")
    if grupo not in VISTAS:
        grupo = next(iter(VISTAS))
        st.session_state["sl_f_grupo"] = grupo
    nombre = st.session_state.get(f"sl_f_vista_{grupo}")
    if nombre not in VISTAS[grupo]:
        nombre = next(iter(VISTAS[grupo]))
        st.session_state[f"sl_f_vista_{grupo}"] = nombre
    pulido.cabecera("Fútbol", re.sub(r"^[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF]\uFE0F?\s*", "", nombre))   # migas de pan, sin el emoji
    if nombre not in (PROXIMOS, LINEAS):   # Próximos y Líneas tienen su propia cabecera, con el botón de actualizar junto al título
        st.divider()
    diag.marca("Cabecera, fondo y selector de vista")
    if nombre == JUGADOR:   # el buscador de jugadores no usa la liga ni las temporadas
        VISTAS[grupo][nombre](None)
        diag.marca("Buscador de jugadores")
        diag.panel()
        return
    if nombre == PROXIMOS:   # la cartelera junta todas las ligas: no hay selector de liga ni de temporadas
        VISTAS[grupo][nombre](None)
        diag.marca("Cartelera de todas las ligas")
        diag.panel()
        return
    liga = _cargar_liga_unica() if nombre == LINEAS else _cargar_liga()   # en Líneas no se elige liga: están todos los equipos
    diag.marca("Cargar liga y temporadas (datos + Elo)")
    if liga is not None:
        VISTAS[grupo][nombre](liga)
        diag.marca("Tarjetas, líneas y gráficos")
    diag.panel()



# ================================================================ calentamiento al arrancar
# Al arrancar el servidor (y luego cada 20 min) se cargan en segundo plano los datos de las ligas, para que al abrir
# Fútbol todo esté ya en memoria. La primera liga del selector se prepara a fondo (también los partidos recientes y las
# bajas de todos sus equipos); las demás solo con sus datos, escudos y marcadores.
def _calentar_una(liga_n, a_fondo):
    import football_lineas as fl
    liga, _avisos = _liga_europa(liga_n, tuple(_temporadas_por_defecto()))
    if liga is None:
        return
    t = liga.t
    liga_espn = fl.ESPN_LIGA.get(liga_n)
    todos = fl._equipos_liga(tuple(sorted(t.Equipo.unique())), liga_espn)   # misma llamada que hace la pantalla
    if not liga_espn:
        return
    if a_fondo:
        actuales = set(t.loc[t.Temporada == t.loc[t.Date.idxmax(), "Temporada"], "Equipo"])
        equipos = [e for e in todos if e["nombre"] in actuales] if len(actuales) >= 4 else todos
        fl._precargar_liga(equipos, liga_espn)


def _calentar_arranque():
    time.sleep(3)   # deja que termine de cargar la primera pantalla
    primera = True
    try:   # primero lo que se ve en «Próximos»: los partidos de hoy y sus ligas
        import football_proximos
        football_proximos.precalentar()
    except Exception:  # noqa: BLE001
        pass
    while True:
        for i, liga_n in enumerate(LIGAS):
            if i and not primera:
                break   # en las vueltas siguientes solo se mantiene fresca la liga principal
            try:
                _calentar_una(liga_n, a_fondo=(i == 0))
            except Exception:  # noqa: BLE001
                pass
        primera = False
        time.sleep(1200)


def _lanzar_calentamiento():
    if any(h.name == "calentamiento-futbol" for h in threading.enumerate()):
        return   # ya hay uno (p. ej. tras recargar el módulo)
    threading.Thread(target=_calentar_arranque, daemon=True, name="calentamiento-futbol").start()


_lanzar_calentamiento()
