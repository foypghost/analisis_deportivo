"""Fútbol · Líneas: el mismo cuadro que la NBA (escudos y tarjetas con una barra por partido).

Reutiliza las tarjetas y los cálculos de ficha_equipos.py (NBA), así que se ven y se calculan igual.
Datos: los partidos de la liga ya cargada (football-data.co.uk, `liga.t`). Escudos: ESPN, cruzados por nombre; si un
equipo no aparece allí, se dibuja una insignia con sus iniciales.

Se usa desde football.py:  football_lineas.render(liga)
"""
import base64
import requests
from urllib.parse import quote
import difflib
import math
import re
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from html import escape as _e
from statistics import mean, median

import pandas as pd
import streamlit as st

import diag
import estilos
import confederaciones
import ficha_equipos as fe
import football_bajas
import football_espn
import football_recientes as fr
import football_rostros
import football_historia
import football_tarjeta
import football_tiempos
import selecciones
from common import get_json, normalizar

# ---------------------------------------------------------------------------
# Mercados (un Mercado por entrada; ficha_equipos._tarjeta decide tipo de tarjeta, textos y colores)
# ---------------------------------------------------------------------------
_O = fe.Mercado
_TIEMPO = {1: "1.er", 2: "2.º"}

def _sino(clave, tag, grande, verbo, ayuda):
    """Mercado de sí/no (como «Ambos anotan» en las casas de apuestas). Cada barra vale +1 si se cumplió y −1 si no. En la ficha de cada
    barra se lee «Sí» / «No» (si se dio lo que pregunta el mercado): en los de «No» (`grande` «No»), cumplir es que NO se dio."""
    return fe.Mercado(clave, "ganador", tag=tag, grande=grande, verbo=verbo, sino="no" if grande == "No" else "si",
                      ayuda=f"{ayuda} Cada barra vale +1 si se cumplió y −1 si no (verde = se cumplió).")


def _mas(clave, que):
    """Mercado «más X que el rival»: la barra es la diferencia contra el rival (verde = tuvo más)."""
    return fe.Mercado(clave, "ganador", tag=f"MÁS {que.upper()}", grande="Más", verbo=f"Tuvo más {que} que el rival en", ayuda=(
        f"Mide cuántas veces el equipo tuvo más {que} que su rival (verde = tuvo más; un empate no cuenta). "
        "El número de cada barra es la diferencia contra el rival."))


MERCADOS_F = {
    "⚽ Goles": {
        "Total de goles del partido (más/menos)": _O("total"),
        "Goles del equipo (más/menos)": _O("pf"),
        "Goles del rival (más/menos)": _O("pc"),
        **{f"Goles del partido en el {o} tiempo (más/menos)": _O(f"t{k}") for k, o in _TIEMPO.items()},
        **{f"Goles del equipo en el {o} tiempo (más/menos)": _O(f"p{k}") for k, o in _TIEMPO.items()},
        **{f"Goles del rival en el {o} tiempo (más/menos)": _O(f"pc{k}") for k, o in _TIEMPO.items()},
        "Ambos anotan: Sí": _sino("btts_si", "AMBOS ANOTAN", "Sí", "Ambos anotaron en", "Mide cuántas veces los dos equipos anotaron al menos un gol."),
        "Ambos anotan: No": _sino("btts_no", "AMBOS ANOTAN", "No", "Alguno no anotó en", "Mide cuántas veces al menos uno de los dos equipos se quedó sin anotar."),
        "Ambos anotan o +2.5 goles": _sino("btts_o25", "AMBOS ANOTAN O +2.5", "Sí", "Anotaron los dos o hubo más de 2.5 goles en",
                                           "Mide cuántas veces anotaron los dos equipos O el partido tuvo 3 goles o más (cuenta un 2-1, un 4-0 o un 1-1; no cuenta un 1-0 ni un 0-0)."),
        "El equipo anota (+0.5 gol)": _sino("anota", "EL EQUIPO ANOTA", "+0.5", "Anotó al menos 1 gol en", "Mide cuántas veces el equipo anotó al menos un gol."),
        "El rival anota (+0.5 gol)": _sino("rival_anota", "EL RIVAL ANOTA", "+0.5", "El rival anotó en", "Mide cuántas veces el rival anotó al menos un gol contra el equipo."),
        "Portería a cero (el rival no anota)": _sino("porteria_cero", "PORTERÍA A CERO", "Sí", "Dejó la portería a cero en", "Mide cuántas veces el equipo no recibió goles."),
        "Gana sin recibir gol": _sino("gana_cero", "GANA A CERO", "Sí", "Ganó sin recibir gol en", "Mide cuántas veces el equipo ganó y además dejó su portería a cero."),
        "Total de goles impar": _sino("impar", "GOLES TOTALES", "Impar", "Total impar en", "Mide cuántas veces el total de goles del partido fue impar (1, 3, 5...)."),
        "Total de goles par": _sino("par", "GOLES TOTALES", "Par", "Total par en", "Mide cuántas veces el total de goles del partido fue par (0, 2, 4...)."),
        "Hay goles (no termina 0-0)": _sino("hay_gol", "HAY GOLES", "Sí", "Hubo goles en", "Mide cuántas veces el partido NO terminó 0-0."),
        "Hay gol en el 1.er tiempo": _sino("hay_gol_1t", "GOL 1.er T", "Sí", "Hubo gol en el 1.er tiempo en", "Mide cuántas veces el 1.er tiempo NO terminó 0-0."),
        "Hay gol en el 2.º tiempo": _sino("hay_gol_2t", "GOL 2.º T", "Sí", "Hubo gol en el 2.º tiempo en", "Mide cuántas veces hubo al menos un gol en el 2.º tiempo."),
    },
    "🆚 Resultado": {
        "Gana el equipo (1X2)": fe.Mercado("ganador", "ganador", dato="margen", ayuda=(
            "Mide cuántas veces ganó el equipo (verde = victoria; un empate no cuenta como victoria). "
            "«En casa» y «De visita» muestran su récord según la sede. El número de cada barra es la diferencia de goles.")),
        "Empata (X)": _sino("empate", "EMPATE", "Sí", "Empató en", "Mide cuántas veces el partido terminó empatado."),
        "Pierde el equipo": _sino("pierde", "DERROTA", "Sí", "Perdió en", "Mide cuántas veces el equipo perdió."),
        "Doble oportunidad: gana o empata (no pierde)": _sino("no_pierde", "NO PIERDE", "Sí", "No perdió en", "Mide cuántas veces el equipo ganó o empató (en cualquier sede)."),
        "Doble oportunidad local (1X): no pierde de local": _sino("dc_1x", "LOCAL O EMPATE", "1X", "No perdió de local en", "Mide cuántas veces el equipo ganó o empató jugando de local (solo cuentan sus partidos de local)."),
        "Doble oportunidad visita (X2): no pierde de visita": _sino("dc_x2", "VISITA O EMPATE", "X2", "No perdió de visita en", "Mide cuántas veces el equipo ganó o empató jugando de visita (solo cuentan sus partidos de visita)."),
        "Doble oportunidad: gana o pierde (sin empate)": _sino("no_empata", "SIN EMPATE", "12", "No empató en", "Mide cuántas veces el partido tuvo ganador (sin empate)."),
        "Gana por 2 o más goles": _sino("gana_2", "GANA POR 2+", "Sí", "Ganó por 2 o más goles en", "Mide cuántas veces el equipo ganó con una diferencia de 2 goles o más."),
        "Gana por 1 gol exacto": _sino("gana_1", "GANA POR 1", "Sí", "Ganó por un solo gol en", "Mide cuántas veces el equipo ganó por exactamente 1 gol."),
        "Pierde por 2 o más goles": _sino("pierde_2", "PIERDE POR 2+", "Sí", "Perdió por 2 o más goles en", "Mide cuántas veces el equipo perdió con una diferencia de 2 goles o más."),
        "Hándicap de goles": fe.Mercado("margen", "handicap", rango=6.0),
    },
    "⏱️ Tiempos": {
        **{f"Total de goles del {o} tiempo": _O(f"t{k}") for k, o in _TIEMPO.items()},
        **{f"Goles del equipo en el {o} tiempo": _O(f"p{k}") for k, o in _TIEMPO.items()},
        **{f"Goles del rival en el {o} tiempo": _O(f"pc{k}") for k, o in _TIEMPO.items()},
        **{f"Ganador del {o} tiempo": fe._ganar_periodo(f"g{k}", "tiempo") for k, o in _TIEMPO.items()},
        **{f"Hándicap del {o} tiempo": fe.Mercado(f"hg{k}", "handicap", dato=f"g{k}", rango=3.0) for k, o in _TIEMPO.items()},
        "Empata el 1.er tiempo": _sino("empate_1t", "EMPATE 1.er T", "Sí", "Empató el 1.er tiempo en", "Mide cuántas veces el 1.er tiempo terminó empatado."),
        "Ambos anotan en el 1.er tiempo": _sino("btts_1t", "AMBOS ANOTAN 1.er T", "Sí", "Ambos anotaron en el 1.er tiempo en", "Mide cuántas veces los dos anotaron antes del descanso."),
        "Ambos anotan en el 2.º tiempo": _sino("btts_2t", "AMBOS ANOTAN 2.º T", "Sí", "Ambos anotaron en el 2.º tiempo en", "Mide cuántas veces los dos anotaron en el 2.º tiempo."),
        "Más goles en el 2.º tiempo que en el 1.º": _sino("mas_goles_2t", "MITAD CON MÁS GOLES", "2.º T", "Hubo más goles en el 2.º tiempo en", "Mide cuántas veces el 2.º tiempo tuvo más goles que el 1.º (empate = no)."),
        "Más goles en el 1.er tiempo que en el 2.º": _sino("mas_goles_1t", "MITAD CON MÁS GOLES", "1.er T", "Hubo más goles en el 1.er tiempo en", "Mide cuántas veces el 1.er tiempo tuvo más goles que el 2.º (empate = no)."),
        "El equipo anota en ambos tiempos": _sino("anota_ambos_t", "ANOTA EN AMBOS T", "Sí", "Anotó en los dos tiempos en", "Mide cuántas veces el equipo anotó en el 1.º y en el 2.º tiempo."),
        "El equipo gana ambos tiempos": _sino("gana_ambos_t", "GANA AMBOS T", "Sí", "Ganó los dos tiempos en", "Mide cuántas veces el equipo ganó el 1.º y el 2.º tiempo."),
        "El equipo anota en el 1.er tiempo (+0.5 gol)": _sino("anota_1t", "ANOTA 1.er T", "+0.5", "Anotó en el 1.er tiempo en", "Mide cuántas veces el equipo anotó antes del descanso."),
        "El equipo anota en el 2.º tiempo (+0.5 gol)": _sino("anota_2t", "ANOTA 2.º T", "+0.5", "Anotó en el 2.º tiempo en", "Mide cuántas veces el equipo anotó después del descanso."),
        "Hay gol en el 1.er tiempo": _sino("hay_gol_1t", "GOL 1.er T", "Sí", "Hubo gol en el 1.er tiempo en", "Mide cuántas veces el 1.er tiempo NO terminó 0-0."),
        "Hay gol en el 2.º tiempo": _sino("hay_gol_2t", "GOL 2.º T", "Sí", "Hubo gol en el 2.º tiempo en", "Mide cuántas veces hubo al menos un gol en el 2.º tiempo."),
        "Gana al descanso y gana el partido": _sino("ht_ft", "DESCANSO/FINAL", "G/G", "Ganó al descanso y al final en", "Mide cuántas veces el equipo iba ganando al descanso y terminó ganando."),
        "Pierde al descanso y remonta (gana)": _sino("remonta", "REMONTADA", "Sí", "Remontó (perdía al descanso y ganó) en", "Mide cuántas veces el equipo perdía al descanso y terminó ganando."),
        "Gana al descanso y no gana el partido": _sino("pierde_ventaja", "PIERDE LA VENTAJA", "Sí", "Perdió la ventaja del descanso en", "Mide cuántas veces el equipo iba ganando al descanso y terminó empatando o perdiendo."),
    },
    "🎯 Tiros y córners": {
        "Tiros del equipo": _O("tiros"), "Tiros del rival": _O("tiros_riv"), "Tiros totales del partido": _O("tiros_tot"),
        "Tiros a puerta del equipo": _O("tp"), "Tiros a puerta del rival": _O("tp_riv"), "Tiros a puerta totales del partido": _O("tp_tot"),
        "Córners del equipo": _O("corners"), "Córners del rival": _O("corners_riv"), "Córners totales del partido": _O("corners_tot"),
        "Córners del equipo en el 1.er tiempo": _O("corners_1t"), "Córners del rival en el 1.er tiempo": _O("corners_1t_riv"),
        "Córners totales del 1.er tiempo": _O("corners_1t_tot"),
        "Córners del equipo en el 2.º tiempo": _O("corners_2t"), "Córners del rival en el 2.º tiempo": _O("corners_2t_riv"),
        "Córners totales del 2.º tiempo": _O("corners_2t_tot"),
        "Tiros fuera de puerta del equipo": _O("tf"), "Tiros fuera de puerta del rival": _O("tf_riv"),
        "Tiros fuera de puerta totales del partido": _O("tf_tot"),
        "Más córners que el rival": _mas("corners_m", "córners"),
        "Más tiros que el rival": _mas("tiros_m", "tiros"),
        "Más tiros a puerta que el rival": _mas("tp_m", "tiros a puerta"),
        "Hándicap de córners": fe.Mercado("hc_corners", "handicap", dato="corners_m", rango=8.0),
        "Hándicap de tiros a puerta": fe.Mercado("hc_tp", "handicap", dato="tp_m", rango=6.0),
        "Hándicap de tiros": fe.Mercado("hc_tiros", "handicap", dato="tiros_m", rango=12.0),
    },
    "🟨 Disciplina": {
        "Faltas del equipo": _O("faltas"), "Faltas del rival": _O("faltas_riv"), "Faltas totales del partido": _O("faltas_tot"),
        "Tarjetas amarillas del equipo": _O("amarillas"), "Tarjetas amarillas del rival": _O("amarillas_riv"),
        "Tarjetas amarillas totales del partido": _O("amarillas_tot"),
        "Tarjetas rojas del equipo": _O("rojas"), "Tarjetas rojas del rival": _O("rojas_riv"),
        "Tarjetas rojas totales del partido": _O("rojas_tot"),
        "Tarjetas (amarillas + rojas) del equipo": _O("tarjetas"), "Tarjetas (amarillas + rojas) del rival": _O("tarjetas_riv"),
        "Tarjetas (amarillas + rojas) totales del partido": _O("tarjetas_tot"),
        "Más faltas que el rival": _mas("faltas_m", "faltas"),
        "Más tarjetas amarillas que el rival": _mas("amarillas_m", "tarjetas amarillas"),
        "Hándicap de faltas": fe.Mercado("hc_faltas", "handicap", dato="faltas_m", rango=10.0),
        "Hay tarjeta roja en el partido": _sino("rojas_partido", "TARJETA ROJA", "Sí", "Hubo roja en", "Mide cuántas veces se mostró al menos una tarjeta roja en el partido."),
        "Puntos de tarjetas del equipo (amarilla 10, roja 25)": _O("pts_tarj"),
        "Puntos de tarjetas del partido (amarilla 10, roja 25)": _O("pts_tarj_tot"),
        "Fueras de juego del equipo": _O("fj"), "Fueras de juego del rival": _O("fj_riv"),
        "Fueras de juego totales del partido": _O("fj_tot"),
    },
}
MERCADOS = {nombre: m for grupo in MERCADOS_F.values() for nombre, m in grupo.items()}
# Mercados que, en vez de «Línea» y «Más de / Menos de», llevan un selector «Sí / No»: {clave del «Sí»: mercado del «No»}.
# El «No» no está en el desplegable: se usa cuando se elige «No» en el selector.
_CON_SI_NO = {"btts_o25": _sino("btts_o25_no", "AMBOS ANOTAN O +2.5", "No", "No se dio (ni anotaron los dos ni hubo más de 2.5 goles) en",
                                "Mide cuántas veces NO anotaron los dos equipos Y el partido tuvo 2 goles o menos (por ejemplo 1-0, 0-0 o 2-0).")}
# Las selecciones tienen todos los mercados: su tabla de resultados solo trae el marcador, pero cada partido se completa con lo que
# publica ESPN (goles de cada tiempo siempre; tiros, córners y tarjetas en Mundial, Nations League, eliminatorias UEFA…). Ver _con_espn_seleccion
GRUPOS_SELECCIONES = tuple(MERCADOS_F)
TOP_ELO = 32                                         # escudos de la pestaña «Mejores por Elo»; las demás se ven por región o en la búsqueda
MEJORES = "⭐ Mejores por Elo"

# Columna de la tabla por equipo (liga.t) que alimenta cada dato de la tarjeta
CAMPOS = {"pf": "GF", "pc": "GC", "total": "Total", "margen": "Margen", "tiros": "Tiros", "tiros_riv": "TirosRival", "tp": "TP",
          "tp_riv": "TPRival", "corners": "Corners", "corners_riv": "CornersRival", "corners_tot": "CornersTotal",
          "corners_1t": "Corners1T", "corners_1t_riv": "Corners1TRival", "corners_1t_tot": "Corners1TTotal",
          "corners_2t": "Corners2T", "corners_2t_riv": "Corners2TRival", "corners_2t_tot": "Corners2TTotal",
          "faltas": "Faltas", "amarillas": "Amarillas", "rojas": "Rojas", "t1": "Goles1T", "t2": "Goles2T",
          "faltas_riv": "FaltasRival", "amarillas_riv": "AmarillasRival", "rojas_riv": "RojasRival",
          "fj": "FueraJuego", "fj_riv": "FueraJuegoRival", "tp_1t": "TP1T", "tp_2t": "TP2T", "tp_1t_riv": "TP1TRival", "tp_2t_riv": "TP2TRival",
          "xg": "xG", "xg_riv": "xGRival"}   # goles esperados: solo para la ficha de cada barra (no hay mercado de xG)

# Qué cuenta el número de cada barra, para la ficha que sale al pasar el mouse («11 tiros a puerta · entre los dos»): prefijo del dato
# -> (singular, plural). Los goles van aparte: su dato no lleva prefijo («total», «pf», «pc1»…) -> (de quién, tiempo).
_UNIDADES = (("tp", "tiro a puerta", "tiros a puerta"), ("tf", "tiro fuera", "tiros fuera"), ("tiros", "tiro", "tiros"),
             ("corners", "córner", "córners"), ("faltas", "falta", "faltas"), ("amarillas", "amarilla", "amarillas"),
             ("rojas", "roja", "rojas"), ("tarjetas", "tarjeta", "tarjetas"), ("pts_tarj", "punto de tarjetas", "puntos de tarjetas"),
             ("fj", "fuera de juego", "fueras de juego"))
_UNIDAD_GOLES = {"total": ("tot", ""), "t1": ("tot", "1.er tiempo"), "t2": ("tot", "2.º tiempo"), "pf": ("eq", ""),
                 "p1": ("eq", "1.er tiempo"), "p2": ("eq", "2.º tiempo"), "pc": ("riv", ""), "pc1": ("riv", "1.er tiempo"),
                 "pc2": ("riv", "2.º tiempo")}

# Lo de cada tiempo para la ficha que sale al pasar el mouse por una barra: dato de la tarjeta -> (lo del 1.er tiempo, lo del 2.º), cada uno
# la suma de esas claves (las del partido suman los dos equipos). Los goles por tiempo vienen de la liga (football-data) y de ESPN.
_TIEMPOS = {"tp": (("tp_1t",), ("tp_2t",)), "tp_riv": (("tp_1t_riv",), ("tp_2t_riv",)),
            "tp_tot": (("tp_1t", "tp_1t_riv"), ("tp_2t", "tp_2t_riv")),
            "corners": (("corners_1t",), ("corners_2t",)), "corners_riv": (("corners_1t_riv",), ("corners_2t_riv",)),
            "corners_tot": (("corners_1t_tot",), ("corners_2t_tot",)),
            "pf": (("p1",), ("p2",)), "pc": (("pc1",), ("pc2",)), "total": (("t1",), ("t2",))}
# Goles de la prórroga (partidos de copa): cuentan en el marcador final pero no en el 2.º tiempo, así que la ficha los muestra aparte
_PRORROGA = {"pf": ("p_pro",), "pc": ("pc_pro",), "total": ("p_pro", "pc_pro")}


# ---------------------------------------------------------------------------
# Equipos y escudos
# ---------------------------------------------------------------------------
ESPN_LIGA = {
    "Premier League (Inglaterra)": "eng.1", "La Liga (España)": "esp.1", "Bundesliga (Alemania)": "ger.1", "Serie A (Italia)": "ita.1",
    "Ligue 1 (Francia)": "fra.1", "Eredivisie (Países Bajos)": "ned.1", "Primeira Liga (Portugal)": "por.1",
    "Premiership (Escocia)": "sco.1", "Championship (Inglaterra, 2ª)": "eng.2", "Segunda División (España)": "esp.2",
    "2. Bundesliga (Alemania)": "ger.2", "Serie B (Italia)": "ita.2", "Ligue 2 (Francia)": "fra.2", "Pro League (Bélgica)": "bel.1",
    "Süper Lig (Turquía)": "tur.1", "Super League (Grecia)": "gre.1", "Liga Argentina": "arg.1", "Brasileirão (Brasil)": "bra.1",
    "MLS (EE.UU.)": "usa.1", "Liga MX (México)": "mex.1",
    "League One (Inglaterra, 3ª)": "eng.3", "League Two (Inglaterra, 4ª)": "eng.4", "Championship (Escocia, 2ª)": "sco.2",
    "Bundesliga (Austria)": "aut.1", "Superliga (Dinamarca)": "den.1", "Super League (Suiza)": "sui.1",
    "Eliteserien (Noruega)": "nor.1", "Allsvenskan (Suecia)": "swe.1", "Ekstraklasa (Polonia)": "pol.1",
    "Liga I (Rumania)": "rou.1", "Premier Liga (Rusia)": "rus.1", "J1 League (Japón)": "jpn.1",
    "Super League (China)": "chn.1", "Premier Division (Irlanda)": "irl.1", "Veikkausliiga (Finlandia)": "fin.1",
}
# Ligas armadas con ESPN (Chile, Israel, Colombia…): su código ya es el de ESPN
ESPN_LIGA.update({nombre: cod for nombre, (cod, _tipo) in football_espn.LIGAS_ESPN.items()})
ESPN_EQUIPOS = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/teams"

# Nombres de football-data.co.uk (normalizados) que ESPN escribe distinto
ALIAS = {
    "man united": "manchester united", "man city": "manchester city", "nottm forest": "nottingham forest",
    "tottenham": "tottenham hotspur", "wolves": "wolverhampton wanderers", "newcastle": "newcastle united",
    "west ham": "west ham united", "brighton": "brighton and hove albion", "leeds": "leeds united", "leicester": "leicester city",
    "norwich": "norwich city", "west brom": "west bromwich albion", "qpr": "queens park rangers", "hull": "hull city",
    "stoke": "stoke city", "swansea": "swansea city", "cardiff": "cardiff city", "birmingham": "birmingham city",
    "derby": "derby county", "preston": "preston north end", "sheffield weds": "sheffield wednesday", "oxford": "oxford united",
    "luton": "luton town", "ath madrid": "atletico madrid", "ath bilbao": "athletic club", "betis": "real betis",
    "sociedad": "real sociedad", "vallecano": "rayo vallecano", "espanol": "espanyol", "celta": "celta vigo",
    "la coruna": "deportivo la coruna",
    "mgladbach": "borussia monchengladbach", "ein frankfurt": "eintracht frankfurt", "leverkusen": "bayer leverkusen",
    "dortmund": "borussia dortmund", "fc koln": "koln", "hertha": "hertha berlin", "hoffenheim": "tsg hoffenheim",
    "wolfsburg": "vfl wolfsburg", "bochum": "vfl bochum", "stuttgart": "vfb stuttgart", "freiburg": "sc freiburg",
    "inter": "internazionale", "milan": "ac milan", "paris sg": "paris saint germain", "st etienne": "saint etienne",
    "sp lisbon": "sporting cp", "sp braga": "braga", "porto": "fc porto", "psv": "psv eindhoven", "az": "az alkmaar",
    "nijmegen": "nec nijmegen", "zwolle": "pec zwolle", "waalwijk": "rkc waalwijk", "sittard": "fortuna sittard",
    "los angeles galaxy": "la galaxy", "aarhus": "agf", "fc copenhagen": "kobenhavn", "hamkam": "hamarkameratene",
    "buyuksehyr": "basaksehir",
}
UMBRAL_NOMBRE = 0.78

# Segunda división de cada liga: ESPN solo lista los equipos de la temporada actual, así que los que descendieron
# (o ascendieron) se buscan también aquí.
LIGA_VECINA = {"eng.1": ["eng.2"], "esp.1": ["esp.2"], "ger.1": ["ger.2"], "ita.1": ["ita.2"], "fra.1": ["fra.2"],
               "eng.2": ["eng.1", "eng.3"], "esp.2": ["esp.1"], "ger.2": ["ger.1", "ger.3"], "ita.2": ["ita.1"], "fra.2": ["fra.1"],
               "ger.3": ["ger.2"], "eng.3": ["eng.2", "eng.4"], "eng.4": ["eng.3"], "sco.1": ["sco.2"], "sco.2": ["sco.1"],
               "chi.1": ["chi.2"], "chi.2": ["chi.1"], "bra.1": ["bra.2"], "bra.2": ["bra.1"], "mex.1": ["mex.2"], "mex.2": ["mex.1"],
               "ned.1": ["ned.2"], "ned.2": ["ned.1"], "arg.1": ["arg.2"], "eng.5": ["eng.4"],
               "uru.1": ["uru.2"], "uru.2": ["uru.1"]}

# Escudos fijos por nombre (el de football-data.co.uk, normalizado) -> (abreviatura, id del equipo en ESPN).
# Sirve de respaldo cuando ESPN no devuelve el equipo. Para añadir otro: busca su id en espn.com y agrégalo aquí.
ESCUDO_FIJO = {"west ham": ("WHU", 371), "burnley": ("BUR", 379), "wolves": ("WOL", 380)}
URL_ESCUDO = "https://a.espncdn.com/i/teamlogos/soccer/500/{id}.png"
PALETA_INSIGNIA = ["#1d4ed8", "#b91c1c", "#15803d", "#a16207", "#7e22ce", "#0e7490", "#be185d", "#374151"]


def _n(s):
    return normalizar(s).replace("'", "")


def _puntaje(a, b):
    """Parecido entre dos nombres ya normalizados (0-1). «man united» encaja con «manchester united»."""
    if a == b:
        return 1.0
    ta, tb = a.split(), b.split()
    if ta and all(any(y.startswith(x) for y in tb) for x in ta):
        return 0.92
    if tb and all(any(x.startswith(y) for x in ta) for y in tb):
        return 0.85
    return difflib.SequenceMatcher(None, a, b).ratio()


def _emparejar(nombres, espn):
    """{nombre de football-data: equipo de ESPN}. Cada equipo de ESPN se usa una sola vez (gana el mejor parecido)."""
    pares = []
    for nombre in nombres:
        n = _n(nombre)
        n = ALIAS.get(n, n)
        for i, e in enumerate(espn):
            mejor = max((_puntaje(n, _n(x)) for x in e["nombres"] if x), default=0.0)
            if mejor >= UMBRAL_NOMBRE:
                pares.append((mejor, nombre, i))
    pares.sort(reverse=True)
    res, usados = {}, set()
    for _, nombre, i in pares:
        if nombre not in res and i not in usados:
            res[nombre] = espn[i]
            usados.add(i)
    return res


@st.cache_data(ttl=86400, show_spinner=False, max_entries=150)
def _equipos_espn(liga):
    """Equipos de una liga de ESPN. Si falla LANZA error, así Streamlit no guarda un resultado vacío en caché."""
    js = get_json(ESPN_EQUIPOS.format(liga=liga), params={"limit": 100})
    out = []
    for t in js["sports"][0]["leagues"][0]["teams"]:
        t = t.get("team", t)
        logos = t.get("logos") or []
        out.append({"nombres": [t.get(k) for k in ("displayName", "shortDisplayName", "name", "location")],
                    "abbr": t.get("abbreviation", ""), "espn_id": t.get("id"), "logo": logos[0].get("href", "") if logos else "",
                    "color": t.get("color"), "alternateColor": t.get("alternateColor")})
    if not out:
        raise RuntimeError("ESPN no devolvió equipos")
    return out


def _insignia(nombre, color):
    """Escudo de reemplazo: círculo de color con las iniciales (para equipos sin escudo en ESPN)."""
    ini = "".join(w[0] for w in re.findall(r"[^\W_]+", nombre)[:3]).upper() or "?"
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="48" fill="' + color + '"/>'
           '<text x="50" y="62" font-family="Arial,sans-serif" font-size="34" font-weight="700" text-anchor="middle" fill="#fff">'
           + _e(ini) + "</text></svg>")
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


@st.cache_data(ttl=3600, show_spinner=False, max_entries=150)
def _equipos_liga(nombres, liga_espn):
    """Lista de equipos [{id, nombre, abbr, logo, color, espn_id, alias}]. El escudo sale de ESPN; si ESPN no tiene el equipo (o ya no cubre
    la liga), de FotMob; y si tampoco, una insignia con las iniciales. `alias` son los otros nombres del equipo en ESPN o FotMob
    («Manchester United» para «Man United»): el buscador los usa."""
    espn = []
    for codigo in ([liga_espn] + LIGA_VECINA.get(liga_espn, [])) if liga_espn else []:
        try:
            espn += _equipos_espn(codigo)
        except Exception:  # noqa: BLE001
            continue
    asignado = _emparejar(nombres, espn)
    sin_escudo = tuple(n for n in nombres if not (asignado.get(n) or {}).get("logo") and _n(n) not in ESCUDO_FIJO)
    fotmob = _escudos_fotmob(liga_espn, sin_escudo) if sin_escudo else {}
    out, vistos = [], set()
    for nombre in nombres:
        e = asignado.get(nombre)
        ident = re.sub(r"[^a-z0-9]", "", _n(nombre)) or "eq"
        while ident in vistos:
            ident += "x"
        vistos.add(ident)
        base = PALETA_INSIGNIA[zlib.crc32(nombre.encode()) % len(PALETA_INSIGNIA)]
        color = fe._color_equipo(e) if e else "#16a34a"
        nombre_fm, id_fm = fotmob.get(nombre, (None, None))
        logo = (e or {}).get("logo") or (football_espn.ESCUDO_FOTMOB.format(id=id_fm) if id_fm else "") or _insignia(nombre, base)
        abbr = (e or {}).get("abbr") or _n(nombre)[:3].upper()
        espn_id = (e or {}).get("espn_id")
        fijo = ESCUDO_FIJO.get(_n(nombre))
        if fijo:   # escudo fijo: manda sobre lo que devuelva ESPN
            abbr, logo, espn_id = fijo[0], URL_ESCUDO.format(id=fijo[1]), fijo[1]
        alias = [x for x in dict.fromkeys([*((e or {}).get("nombres") or [])[:2], nombre_fm]) if x and _n(x) != _n(nombre)]
        out.append({"id": ident, "nombre": nombre, "abbr": abbr, "logo": logo, "color": color, "espn_id": espn_id, "alias": alias})
    return out


def _escudos_fotmob(liga_espn, nombres):
    """{nombre: (nombre en FotMob, número del equipo en FotMob)} de los equipos que ESPN no trae. Cada equipo de FotMob se usa una sola vez
    (gana el nombre más parecido). {} si la liga no está en FotMob o FotMob no responde."""
    lid = football_espn.FOTMOB.get(liga_espn) or football_bajas.LIGAS.get(liga_espn)
    if not lid:
        return {}
    try:
        fm = football_espn.equipos_fotmob(lid)
    except Exception:  # noqa: BLE001
        return {}
    pares = sorted(((football_bajas._parecido(n, x), n, x) for n in nombres for x in fm), reverse=True)
    res, usados = {}, set()
    for p, n, x in pares:
        if p < 0.85:
            break
        if n not in res and x not in usados:
            res[n] = (x, fm[x])
            usados.add(x)
    return res


@st.cache_data(ttl=3600, show_spinner=False, max_entries=150)
def _equipos_selecciones(nombres):
    """Selecciones nacionales [{id, nombre, abbr, logo, color}] con su bandera (si no está en la tabla, insignia)."""
    out, vistos = [], set()
    for nombre in nombres:
        ident = re.sub(r"[^a-z0-9]", "", _n(nombre)) or "eq"
        while ident in vistos:
            ident += "x"
        vistos.add(ident)
        base = PALETA_INSIGNIA[zlib.crc32(nombre.encode()) % len(PALETA_INSIGNIA)]
        out.append({"id": ident, "nombre": nombre, "abbr": selecciones.codigo(nombre) or _n(nombre)[:3].upper(),
                    "logo": selecciones.bandera(nombre) or _insignia(nombre, base), "color": "#16a34a"})
    return out


def _elegir_otro(clave, widget, ids, regiones=None):
    """Callback de «Buscar otro país»: lo elegido pasa a ser el Equipo A o B (igual que tocar su escudo)."""
    nombre = st.session_state.get(widget)
    if not nombre or nombre == "—":
        return
    if clave == "fe_b" and ids[nombre] == st.session_state.get("fe_a"):
        return   # A y B no pueden ser el mismo equipo
    fe._elegir(clave, ids[nombre])
    if regiones and nombre in regiones:   # la región mostrada pasa a ser la del país elegido
        st.session_state["ff_conf_" + clave[-1]] = regiones[nombre]


def _css_escudos(equipos):
    """Igual que ficha_equipos._css_escudos, pero también acepta las insignias (data:image/svg+xml)."""
    reglas = []
    for e in equipos:
        url = str(e.get("logo", ""))
        if not (url.startswith("https://") or url.startswith("data:image/svg+xml;base64,")) or any(c in url for c in "\"'()<> "):
            continue
        for lado in ("a", "b"):
            reglas.append(f'.st-key-fe_{lado}_{e["id"]} button[data-testid^="stBaseButton"] {{ background-image: url("{url}") !important; }}')
    return "<style>" + estilos.css("escudos") + "\n".join(reglas) + "</style>"


# ---------------------------------------------------------------------------
# Series de partidos
# ---------------------------------------------------------------------------
def _de_sede(d, sede):
    """Filtra por sede: «Local» o «Visita» (sin los partidos en cancha neutral). Sin sede devuelve todo."""
    if not sede or d.empty:
        return d
    neutral = d["Neutral"].fillna(False).astype(bool) if "Neutral" in d.columns else False
    return d[(d.Condicion == sede) & ~neutral]


_TEMPORADAS_H2H = 6   # en «Enfrentamientos directos» se buscan los cruces en hasta las últimas 6 temporadas de la liga


@st.cache_data(ttl=3600, show_spinner=False, max_entries=150)
def _tabla_historica(liga_n):
    """Tabla de partidos por equipo con MÁS historia que la cargada en pantalla (que por defecto son 2 temporadas), solo para buscar
    enfrentamientos directos. Liga americana: todo el archivo; liga europea: las últimas temporadas disponibles. None si no se puede."""
    import football as _fb   # aquí dentro: football importa football_lineas
    try:
        if liga_n in _fb.LIGAS_AMERICA:
            base = _fb._america_df(_fb.LIGAS_AMERICA[liga_n])
            if base is None or base.empty:
                return None
            ult = sorted(base["Temporada"].unique(), reverse=True)[:_TEMPORADAS_H2H]
            return _fb.partidos_por_equipo(base[base["Temporada"].isin(ult)].copy())
        if liga_n in _fb.LIGAS_ESPN:   # ESPN: se usa todo lo descargado (algo más de dos temporadas)
            base = _fb._espn_df(liga_n)
            return None if base is None or base.empty else _fb.partidos_por_equipo(base.copy())
        if liga_n in _fb.LIGAS:
            temps = list(_fb.TEMPORADAS)[:_TEMPORADAS_H2H]

            def bajar(tn):
                try:
                    d = _fb._bajar_temporada(_fb.TEMPORADAS[tn], _fb.LIGAS[liga_n])
                    return d.assign(Temporada=tn) if d is not None and not d.empty else None
                except Exception:  # noqa: BLE001
                    return None
            with ThreadPoolExecutor(min(len(temps), 6)) as ex:
                frames = [d for d in ex.map(bajar, temps) if d is not None]
            if not frames:
                return None
            return _fb.partidos_por_equipo(pd.concat(frames, ignore_index=True).sort_values("Date").reset_index(drop=True))
    except Exception:  # noqa: BLE001
        return None
    return None


# ---------------------------------------------------------------------------
# Tarjeta: la MISMA de la NBA (ficha_equipos._tarjeta: mismo diseño, colores y bloques) alimentada con datos de fútbol
# ---------------------------------------------------------------------------
def _registrar_campos_futbol():
    """Le dice a la tarjeta de la NBA qué dato del rival equivale a «lo que permite» en cada mercado de fútbol."""
    sim, esp = football_tarjeta._SIMETRICOS, football_tarjeta._ESPEJO
    for m in MERCADOS.values():
        c = m.campo
        if c in sim:
            fe.CAMPOS_EXTRA[c] = (c, 1, "comun")             # dato del partido entero: se mira cómo salen los partidos del rival
        elif c in esp:
            fe.CAMPOS_EXTRA[c] = (esp[c], 1, "ataca" if c in ("pc", "pc1", "pc2") else "permite")
        elif c in ("margen", "g1", "g2") or c.endswith("_m"):
            fe.CAMPOS_EXTRA[c] = (c, -1, "permite")          # una diferencia a favor del equipo es una en contra del rival


_registrar_campos_futbol()


def _dias_jugados(eq):
    """Fechas de TODOS los partidos del club, amistosos incluidos: no salen en las barras, pero para el descanso también cuentan."""
    try:
        return [e["fecha"].date() for e in fr.jugados(eq.get("espn_id"), pd.Timestamp.now(tz="UTC")) or []]
    except Exception:  # noqa: BLE001
        return []


def _ctx_futbol(serie, bajas, proximo, h2h, jugados=()):
    """Bloque «Próximo partido y bajas» con el formato de la NBA: {"hoy": {...}, "bajas": [...]} o None si no hay nada que mostrar.
    `jugados` = fechas de todos los partidos del equipo (ver _dias_jugados); sin ellas, las de la serie."""
    hoy = None
    if proximo and proximo.get("fecha") is not None:
        desc, g7 = None, 0
        if not h2h:   # con enfrentamientos directos la serie no es la agenda real del equipo
            dias = [d for d in jugados or [g["dia"] for g in serie if g.get("dia") is not None] if d < proximo["fecha"]]
            if dias:
                desc = (proximo["fecha"] - max(dias)).days - 1
                g7 = sum(1 for d in dias if (proximo["fecha"] - d).days <= 7)
        hoy = {"desc": desc, "b2b": desc == 0, "g7": g7, "cuando": str(proximo.get("cuando", "")),
               "etq": f'{"vs" if proximo.get("sede") == "home" else "@"} {proximo.get("rival", "?")}', "sede": proximo.get("sede"),
               "rival": proximo.get("rival_nombre") or ""}
    if hoy is None and bajas is None:
        return None
    return {"hoy": hoy, "bajas": bajas, "fuentes": getattr(bajas, "fuentes", ())}


def _rival_futbol(m, rival, proximo):
    """Bloque «El rival» (formato NBA). None si este mercado no tiene dato equivalente del rival."""
    if not rival or m.campo not in fe.CAMPOS_EXTRA:
        return None
    eq_r, serie_r = rival
    if not serie_r:
        return None
    abbr_r = eq_r.get("abbr") or eq_r["nombre"][:3].upper()
    juega = bool(proximo and eq_r.get("espn_id") and str(proximo.get("rival_id")) == str(eq_r.get("espn_id")))
    sede = ("away" if proximo.get("sede") == "home" else "home") if juega else None
    return {"nombre": eq_r["nombre"], "abbr": abbr_r, "juegos": serie_r, "sede": sede}


def _contexto_equipo(serie):
    """«Cómo llega el equipo»: goles a favor y en contra, resultados y portería a cero, con la misma cuadrícula de las cifras."""
    cm = [g for g in serie if g.get("pf") is not None and g.get("pc") is not None]
    if not cm:
        return ""
    n = len(cm)
    gan = sum(g["pf"] > g["pc"] for g in cm)
    emp = sum(g["pf"] == g["pc"] for g in cm)
    per, cero = n - gan - emp, sum(g["pc"] == 0 for g in cm)
    return fe._seccion("Cómo llega el equipo", f"En {'estos' if n != 1 else 'este'} {n} partido{'s' if n != 1 else ''}, sea cual sea la línea") + fe._cuadros([
        ("⚽ Goles a favor", f'{mean(g["pf"] for g in cm):.1f}', "marca por partido", "", "Promedio de goles anotados en estos partidos."),
        ("🧤 Goles en contra", f'{mean(g["pc"] for g in cm):.1f}', "recibe por partido", "", "Promedio de goles recibidos en estos partidos."),
        ("📊 Resultados", f'<i class="g">{gan} G</i><i class="e">{emp} E</i><i class="p">{per} P</i>', f"ganó {gan}, empató {emp} y perdió {per}", "res", "Ganados, empatados y perdidos."),
        ("🧱 Portería a cero", f"{cero} de {n}", f"partidos sin recibir goles ({round(100 * cero / n)}%)", "", "Partidos en que no recibió goles.")])


def _con_escudos(serie, catalogo):
    """La serie con el escudo de cada rival (`rival_logo`) para dibujarlo bajo su barra: el que trajo ESPN y, si no vino
    (partidos de football-data o de selecciones), el del equipo del catálogo de la liga con ese nombre o alias."""
    por_nombre = {}
    for e in catalogo or []:
        if e.get("logo"):
            for x in (e.get("nombre"), *(e.get("alias") or [])):
                if x:
                    por_nombre.setdefault(_n(x), e["logo"])
    return [g if g.get("rival_logo") else dict(g, rival_logo=por_nombre.get(_n(g.get("rival") or ""), "")) for g in serie]


def _con_tiempos(serie, campo):
    """La serie con lo de cada tiempo del dato de la tarjeta (`tiempos`: [1.er tiempo, 2.º] y, si hubo goles en la prórroga, [.., prórroga];
    None si ese partido no lo trae), para la ficha de cada barra. Si el dato no se mide por tiempos o ningún partido lo trae, la serie
    tal cual: así la ficha no repite «Sin detalle por tiempo» en todas las barras."""
    if campo not in _TIEMPOS:
        return serie

    def suma(g, claves):
        vals = [g.get(k) for k in claves]
        return None if any(v is None for v in vals) else fe._limpio(sum(vals))
    out = []
    for g in serie:
        t = [suma(g, c) for c in _TIEMPOS[campo]]
        pro = suma(g, _PRORROGA[campo]) if campo in _PRORROGA and None not in t else None
        out.append(dict(g, tiempos=None if None in t else t + [pro] if pro else t))
    return out if any(g["tiempos"] for g in out) else serie


def _unidad(campo):
    """(singular, plural, de quién: "tot" | "eq" | "riv", tiempo) de lo que cuenta un dato de más/menos; None si no está en la lista."""
    if campo in _UNIDAD_GOLES:
        return ("gol", "goles", *_UNIDAD_GOLES[campo])
    for pre, sing, plur in _UNIDADES:
        if campo == pre or campo.startswith(pre + "_"):
            resto = campo[len(pre):]
            return (sing, plur, "tot" if resto.endswith("_tot") else "riv" if "_riv" in resto else "eq",
                    "1.er tiempo" if "_1t" in resto else "2.º tiempo" if "_2t" in resto else "")
    return None


# Mercados del descanso: se pagan con el marcador del 1.er tiempo (y el final), así que la ficha muestra primero el del 1.er tiempo
_DEL_DESCANSO = {"ht_ft", "remonta", "pierde_ventaja"}


def _mitad(campo):
    """1 o 2 si el mercado es de un solo tiempo (goles, ganador o hándicap del tiempo, córners del 1.er tiempo, «hay gol en el 2.º»…)
    o del descanso; None si es del partido entero. La ficha de cada barra muestra primero el marcador de ese tiempo."""
    if campo in _DEL_DESCANSO:
        return 1
    if re.fullmatch(r"(t|p|pc|g|hg)[12]", campo):
        return int(campo[-1])
    m = re.search(r"_([12])t(?:_|$)", campo)
    return int(m.group(1)) if m else None


def _con_ficha(serie, eq, m):
    """La serie con lo que pide la ficha de cada barra: el equipo de la tarjeta (`eq_abbr`, `eq_logo`: el marcador lleva el escudo de los
    dos); de qué tiempo es el mercado (`mitad`: 1 o 2), y en los de más/menos, qué cuenta el número (`unidad`: singular y plural con el
    tiempo, p. ej. «goles en el 1.er tiempo», y de quién: «entre ARS y RMA», «de ARS»)."""
    cosa = _unidad(m.campo) or (("gol", "goles") if m.campo in ("margen", "g1", "g2") else ("", ""))      # lo que cuentan las cifras de la tarjeta
    u = _unidad(m.campo) if m.tipo == "over" else None
    mitad = _mitad(m.campo)
    abbr = eq.get("abbr") or _n(eq.get("nombre") or "")[:3].upper()
    out = []
    for g in serie:
        extra = {"eq_abbr": abbr, "eq_logo": eq.get("logo") or "", "cosa": cosa[:2]}
        if mitad:
            extra["mitad"] = mitad
        if u:
            sing, plur, quien, tiempo = u
            ra = g.get("rival_abbr")
            de = {"tot": f"entre {abbr} y {ra}" if ra else "entre los dos", "eq": f"de {abbr}", "riv": f"de {ra or 'el rival'}"}[quien]
            en = f" en el {tiempo}" if tiempo else ""
            extra["unidad"] = (sing + en, plur + en, de)
        out.append(dict(g, **extra))
    return out


def _tarjeta_futbol(eq, serie, m, umbral, lado, etiqueta, hand, h2h, rival, bajas, proximo, catalogo=None, jugados=()):
    serie = _con_ficha(_con_tiempos(_con_escudos(serie, catalogo), m.campo), eq, m)
    eq2 = dict(eq, logo=eq.get("logo") or "")
    return fe._tarjeta(eq2, serie, m, umbral, lado, etiqueta, hand=hand, h2h=h2h, ctx=_ctx_futbol(serie, bajas, proximo, h2h, jugados),
                       rival=_rival_futbol(m, rival, proximo), equipo=_contexto_equipo(serie))


def _ventana(t, equipo, n, rival=None, sede=None):
    """Últimos n partidos OFICIALES del equipo (opcionalmente solo contra `rival` y/o solo de local o de visita), del más antiguo al más
    reciente. Sin tabla (t=None, p. ej. equipos de ligas distintas) no hay partidos."""
    if t is None:
        return pd.DataFrame()
    d = t[t.Equipo == equipo]
    if "Amistoso" in d.columns:   # selecciones
        d = d[~d.Amistoso]
    if rival:
        d = d[d.Rival == rival]
    return _de_sede(d, sede).sort_values("Date").tail(n)


def _recientes(t, eq, n, liga_espn, sede=None):
    """Últimos n partidos oficiales del equipo en TODAS las competiciones (ESPN), sin amistosos. Si ESPN no responde o trae menos de n,
    completa (o reemplaza) con los partidos de liga de football-data. Devuelve (DataFrame, ¿se usó ESPN?)."""
    base = _ventana(t, eq["nombre"], n, sede=sede)
    try:
        d = fr.ultimos(eq.get("espn_id"), eq["nombre"], n, liga_espn, sede, solo_oficiales=True)
    except Exception:  # noqa: BLE001
        d = pd.DataFrame()
    if d.empty:
        return base, False
    if len(d) < n:   # ESPN trae pocos: se completan con partidos de liga anteriores al primero de ESPN
        antes = _de_sede(t[(t.Equipo == eq["nombre"]) & (t.Date < d.Date.min())], sede).sort_values("Date").tail(n - len(d))
        d = pd.concat([antes, d], ignore_index=True)
    return d.tail(n), True


_ANIOS_SELECCIONES = 3   # temporadas de ESPN que se leen de una selección: las mismas que trae su tabla de resultados (este año y 2 más)
# Lo que una selección toma de ESPN; la fecha, el rival, la sede y el marcador siguen siendo los de la tabla de resultados
_DE_ESPN = tuple(dict.fromkeys([c for c in CAMPOS.values() if c not in ("GF", "GC", "Total", "Margen")]
                               + ["GF1T", "GC1T", "GF2T", "GC2T", "GFPro", "GCPro", "Goles1T", "Goles2T"]))


def _id_espn_seleccion(nombre):
    """Número de ESPN de una selección (nombre en español, como en la tabla de resultados); None si no se encuentra."""
    try:
        ids = fr.ids_selecciones()
    except Exception:  # noqa: BLE001
        ids = None
    if not ids:
        return None
    en = _INGLES_DE.get(nombre, nombre)
    return ids["nombre"].get(en.lower()) or ids["nombre"].get(nombre.lower()) or ids["codigo"].get(selecciones.codigo(nombre) or "")


def _con_espn_seleccion(d, eq):
    """(los partidos `d` de una selección, de su tabla de resultados, con lo que ESPN trae de cada uno; ¿respondió ESPN?).

    La tabla solo trae el marcador: de ESPN salen los goles de cada tiempo, los tiros, córners, tarjetas… Cada partido se empareja con
    el de ESPN del mismo marcador y fecha (±2 días: la tabla va en hora local y ESPN en UTC), el más cercano primero. La fecha, el rival
    y la sede siguen siendo los de la tabla: ESPN no marca como cancha neutral los partidos del Mundial. Sin pareja, el partido queda
    como estaba (solo el marcador). `d` ya viene sin amistosos: los de ESPN tampoco se bajan."""
    i = _id_espn_seleccion(eq["nombre"]) if d is not None and not d.empty else None
    if not i:
        return d, False
    try:
        desde = d.Date.min() - pd.Timedelta(days=2)
        ev = fr.jugados(i, pd.Timestamp.now(tz="UTC"), _ANIOS_SELECCIONES) or []
        k = sum(e["fecha"].tz_localize(None) >= desde for e in ev if fr.es_oficial(e))
        x = fr.ultimos(i, eq["nombre"], k, "selecciones", anios=_ANIOS_SELECCIONES, solo_oficiales=True) if k else pd.DataFrame()
    except Exception:  # noqa: BLE001
        return d, False
    if x.empty:
        return d, bool(ev)
    textos = [c for c in ("TorneoSlug", "Torneo", "Penales") if c in x.columns]   # el torneo y los penales, para la ficha de cada barra
    dos = pd.Timedelta(days=2)
    pares = sorted((abs(a - b), ia, ib) for ia, (a, gf, gc) in enumerate(zip(d.Date, d.GF, d.GC))
                   for ib, (b, gf2, gc2) in enumerate(zip(x.Date, x.GF, x.GC)) if gf == gf2 and gc == gc2 and abs(a - b) <= dos)
    cols = [c for c in _DE_ESPN if c in x.columns]
    d = d.copy()
    for c in cols:
        d[c] = pd.to_numeric(d[c], errors="coerce") if c in d.columns else float("nan")
    for c in textos:
        d[c] = None
    pos, pos_t = [d.columns.get_loc(c) for c in cols], [d.columns.get_loc(c) for c in textos]
    usados_a, usados_b = set(), set()
    for _, ia, ib in pares:
        if ia not in usados_a and ib not in usados_b:
            usados_a.add(ia)
            usados_b.add(ib)
            d.iloc[ia, pos] = pd.to_numeric(x.iloc[ib][cols], errors="coerce").to_numpy(dtype=float)
            for p, c in zip(pos_t, textos):
                d.iat[ia, p] = x.iloc[ib][c]
    return d, True


def _derivados(r):
    """Datos que no son una columna de la tabla: los sí/no (+1 se cumplió, −1 no) y las sumas y diferencias contra el rival."""
    def v(c):
        x = r.get(c)
        return None if x is None or pd.isna(x) else float(x)

    sn = lambda cond: 1.0 if cond else -1.0   # noqa: E731
    gf, gc = v("GF"), v("GC")
    d = {}
    if gf is not None and gc is not None:
        d.update({"btts_si": sn(gf > 0 and gc > 0), "btts_no": sn(not (gf > 0 and gc > 0)), "anota": sn(gf > 0), "rival_anota": sn(gc > 0),
                  "porteria_cero": sn(gc == 0), "gana_cero": sn(gf > gc and gc == 0), "impar": sn((gf + gc) % 2 == 1),
                  "par": sn((gf + gc) % 2 == 0), "empate": sn(gf == gc), "pierde": sn(gf < gc), "no_pierde": sn(gf >= gc),
                  "no_empata": sn(gf != gc), "gana_2": sn(gf - gc >= 2), "gana_1": sn(gf - gc == 1),
                  "pierde_2": sn(gc - gf >= 2), "hay_gol": sn(gf + gc > 0),
                  "btts_o25": sn((gf > 0 and gc > 0) or gf + gc > 2.5),
                  "btts_o25_no": sn(not ((gf > 0 and gc > 0) or gf + gc > 2.5))})
        d.update({"gana": sn(gf > gc), "no_gana": sn(gf <= gc)})           # espejo de «pierde» y «no pierde» (lo que logra el rival)
        nt = r.get("Neutral")
        neutral = bool(nt) if nt is not None and not pd.isna(nt) else False   # NaN = no es cancha neutral
        if not neutral and r.get("Condicion") == "Local":      # 1X: solo partidos de local (el resto no cuenta, no se rellena)
            d["dc_1x"] = sn(gf >= gc)
            d["dc_x2_riv"] = sn(gf <= gc)    # en casa, el rival de visita «no pierde» (X2) cuando el equipo no gana
        elif not neutral and r.get("Condicion") == "Visita":   # X2: solo partidos de visita
            d["dc_x2"] = sn(gf >= gc)
            d["dc_1x_riv"] = sn(gf <= gc)    # de visita, el rival local «no pierde» (1X) cuando el equipo no gana
        gf1, gc1 = v("GF1T"), v("GC1T")
        if gf1 is not None and gc1 is not None:
            # ESPN da el 2.º tiempo aparte: en un partido con prórroga, «final − 1.er tiempo» sumaría los goles del alargue
            gf2, gc2 = (v("GF2T"), v("GC2T")) if v("GF2T") is not None and v("GC2T") is not None else (gf - gf1, gc - gc1)
            gf90, gc90 = gf1 + gf2, gc1 + gc2   # el resultado a los 90 minutos, con el que se pagan los mercados de descanso/final
            d.update({"empate_1t": sn(gf1 == gc1), "btts_1t": sn(gf1 > 0 and gc1 > 0), "btts_2t": sn(gf2 > 0 and gc2 > 0),
                      "mas_goles_2t": sn(gf2 + gc2 > gf1 + gc1), "mas_goles_1t": sn(gf1 + gc1 > gf2 + gc2),
                      "anota_ambos_t": sn(gf1 > 0 and gf2 > 0), "gana_ambos_t": sn(gf1 > gc1 and gf2 > gc2),
                      "pc1": gc1, "pc2": gc2, "anota_1t": sn(gf1 > 0), "anota_2t": sn(gf2 > 0),
                      "hay_gol_1t": sn(gf1 + gc1 > 0), "hay_gol_2t": sn(gf2 + gc2 > 0),
                      "ht_ft": sn(gf1 > gc1 and gf90 > gc90), "remonta": sn(gf1 < gc1 and gf90 > gc90),
                      "pierde_ventaja": sn(gf1 > gc1 and gf90 <= gc90)})
    for clave, (a, b) in {"tiros": ("Tiros", "TirosRival"), "tp": ("TP", "TPRival"), "corners": ("Corners", "CornersRival"),
                          "faltas": ("Faltas", "FaltasRival"), "amarillas": ("Amarillas", "AmarillasRival"),
                          "fj": ("FueraJuego", "FueraJuegoRival")}.items():
        x, y = v(a), v(b)
        if x is not None and y is not None:
            d[f"{clave}_tot"] = x + y
            if clave in ("tiros", "tp", "corners", "faltas", "amarillas"):
                d[f"{clave}_m"] = x - y
    ti, tp_, ti_r, tp_r = v("Tiros"), v("TP"), v("TirosRival"), v("TPRival")   # tiros fuera de puerta = tiros − tiros a puerta
    if ti is not None and tp_ is not None:
        d["tf"] = max(ti - tp_, 0.0)
    if ti_r is not None and tp_r is not None:
        d["tf_riv"] = max(ti_r - tp_r, 0.0)
    if "tf" in d and "tf_riv" in d:
        d["tf_tot"] = d["tf"] + d["tf_riv"]
    ya, yr, ra, rr = v("Amarillas"), v("AmarillasRival"), v("Rojas"), v("RojasRival")
    if ya is not None and ra is not None:
        d["tarjetas"] = ya + ra
    if yr is not None and rr is not None:
        d["tarjetas_riv"] = yr + rr
    if "tarjetas" in d and "tarjetas_riv" in d:
        d["tarjetas_tot"] = d["tarjetas"] + d["tarjetas_riv"]
    if ra is not None and rr is not None:
        d["rojas_tot"] = ra + rr
    if ya is not None and ra is not None:
        d["pts_tarj"] = 10 * ya + 25 * ra
        if yr is not None and rr is not None:
            d["pts_tarj_tot"] = 10 * (ya + yr) + 25 * (ra + rr)
    if ra is not None and rr is not None:
        d["rojas_partido"] = sn(ra + rr > 0)
    return d


# Nombre en español del torneo de cada partido (ESPN lo da en inglés) para la ficha de cada barra. Los que no están aquí salen de las
# listas de ligas de esta página y, si tampoco, con el nombre de ESPN.
_TORNEOS_ES = {
    "uefa.champions": "Champions League", "uefa.europa": "Europa League", "uefa.europa.conf": "Conference League",
    "uefa.super_cup": "Supercopa de Europa", "fifa.cwc": "Mundial de Clubes", "fifa.intercontinental_cup": "Copa Intercontinental",
    "conmebol.libertadores": "Copa Libertadores", "conmebol.sudamericana": "Copa Sudamericana", "conmebol.recopa": "Recopa Sudamericana",
    "concacaf.champions": "Concachampions", "concacaf.leagues.cup": "Leagues Cup",
    "esp.1": "LaLiga", "eng.1": "Premier League", "ita.1": "Serie A", "ger.1": "Bundesliga", "fra.1": "Ligue 1",
    "ned.1": "Eredivisie", "por.1": "Primeira Liga", "eng.2": "Championship", "esp.2": "LaLiga 2",
    "esp.copa_del_rey": "Copa del Rey", "esp.super_cup": "Supercopa de España", "eng.fa": "FA Cup", "eng.league_cup": "Copa de la Liga",
    "eng.charity": "Community Shield", "ita.coppa_italia": "Coppa Italia", "ita.super_cup": "Supercopa de Italia",
    "ger.dfb_pokal": "Copa de Alemania", "ger.super_cup": "Supercopa de Alemania", "fra.coupe_de_france": "Copa de Francia",
    "fra.super_cup": "Supercopa de Francia", "por.taca.portugal": "Copa de Portugal", "ned.cup": "Copa de Países Bajos",
    "fifa.world": "Mundial", "uefa.euro": "Eurocopa", "uefa.nations": "Nations League", "conmebol.america": "Copa América",
    "concacaf.gold": "Copa Oro", "concacaf.nations.league": "Liga de Naciones Concacaf", "caf.nations": "Copa África",
    "afc.asian.cup": "Copa Asiática", "fifa.arab_cup": "Copa Árabe",
}


def _nombre_torneo(slug, nombre):
    """Nombre corto del torneo de un partido: «Champions League», «LaLiga», «Eliminatorias», «Amistoso»… ("" si no se sabe)."""
    slug = slug if isinstance(slug, str) else ""
    nombre = nombre if isinstance(nombre, str) else ""
    if slug in _TORNEOS_ES:
        return _TORNEOS_ES[slug]
    if slug.startswith("fifa.worldq"):
        return "Eliminatorias"
    if slug and not fr.es_oficial({"slug": slug}):
        return "Amistoso"
    for nom, s in ESPN_LIGA.items():
        if s == slug:
            return nom
    for nom, (s, _tipo) in football_espn.TODAS.items():
        if s == slug:
            return nom
    return nombre.strip()


def _serie(d, abbr):
    """Convierte la ventana (DataFrame) en la lista de partidos que entienden las tarjetas de ficha_equipos."""
    out = []
    for r in d.to_dict("records"):
        ra = r.get("RivalAbbr")
        ra = ra if isinstance(ra, str) and ra else abbr.get(r["Rival"], r["Rival"][:3].upper())
        local = r["Condicion"] == "Local"
        neutral = bool(r.get("Neutral"))   # cancha neutral (selecciones): ni local ni visita
        logo = r.get("RivalLogo")   # escudo del rival tal como lo trae ESPN ("" o NaN si el partido vino de otra fuente)
        g = {"fecha": r["Date"].isoformat(), "dia": r["Date"].date(), "rival": r["Rival"], "ot": False,
             "sede": "neutral" if neutral else "home" if local else "away",
             "rival_abbr": ra, "rival_logo": logo if isinstance(logo, str) else "",
             "etq": f'{"vs" if local or neutral else "@"} {ra}'}
        datos = {k: r.get(col) for k, col in CAMPOS.items()}
        datos.update(_derivados(r))
        gf1, gc1 = r.get("GF1T"), r.get("GC1T")
        if pd.notna(gf1) and pd.notna(gc1):
            gf2, gc2 = r.get("GF2T"), r.get("GC2T")
            if pd.isna(gf2) or pd.isna(gc2):     # la liga (football-data) no trae el 2.º tiempo: es el final menos el 1.º
                gf2, gc2 = r["GF"] - gf1, r["GC"] - gc1
            datos["p1"], datos["g1"] = gf1, gf1 - gc1
            datos["p2"], datos["g2"] = gf2, gf2 - gc2
            datos["p_pro"], datos["pc_pro"] = r.get("GFPro"), r.get("GCPro")   # prórroga (solo ESPN; NaN = no se sabe o no hubo)
        for k, v in datos.items():
            if pd.notna(v):
                g[k] = fe._limpio(float(v))
        g["pf"], g["pc"] = int(r["GF"]), int(r["GC"])
        torneo = _nombre_torneo(r.get("TorneoSlug"), r.get("Torneo"))   # solo los partidos de ESPN lo traen
        if torneo:
            g["torneo"] = torneo
        if str(r.get("Penales")) == "True":
            g["penales"] = True
        desc = r.get("Descanso")
        g["desc"] = None if pd.isna(desc) else int(desc)
        out.append(g)
    return out


# ---------------------------------------------------------------------------
# Autoanálisis: qué líneas cumple cada equipo y si también las cumplieron sus rivales
# ---------------------------------------------------------------------------
# dato del equipo -> el mismo dato pero del rival en esos mismos partidos
_CONTRARIO = {"pf": "pc", "tiros": "tiros_riv", "tp": "tp_riv", "tf": "tf_riv", "corners": "corners_riv", "faltas": "faltas_riv", "fj": "fj_riv",
              "amarillas": "amarillas_riv", "rojas": "rojas_riv", "tarjetas": "tarjetas_riv", "p1": "pc1", "p2": "pc2",
              "anota": "rival_anota"}
_DEL_PARTIDO = {"total", "t1", "t2", "pts_tarj_tot"}   # además de todo lo que termina en «_tot»: una sola línea para los dos equipos
_NO_TOP = {"btts_no", "par", "pierde"}                 # complementarios de otro mercado: no se repiten en las tarjetas «mejores líneas»
_AUTO_CSS = """<style>
.fa-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px;margin:8px 0 14px}
.fa-card{position:relative;background:#fff;color:#1f2a24;border:1px solid #dbe5de;border-radius:16px;padding:14px 14px 12px;overflow:hidden;
  box-shadow:0 1px 2px rgba(16,40,28,.06),0 8px 24px -12px rgba(16,40,28,.25);animation:faUp .55s cubic-bezier(.2,.7,.2,1) backwards;
  animation-delay:var(--d,0ms);transition:transform .25s ease,box-shadow .25s ease,border-color .25s ease}
.fa-card:hover{border-color:#16a34a;box-shadow:0 18px 34px -14px rgba(16,40,28,.4)}
.fa-card::before{content:"";position:absolute;left:0;top:0;bottom:0;width:5px;background:var(--c,#16a34a)}
.fa-top{display:flex;align-items:center;gap:8px;font-size:12px;font-weight:700;margin-bottom:6px}
.fa-who{padding:2px 8px;border-radius:999px;color:#fff;font-size:11px;font-weight:700}
.fa-mk{font-size:13px;opacity:.8;line-height:1.25}
.fa-pick{font-size:17px;font-weight:800;margin:3px 0 6px;line-height:1.15}
.fa-pct{font-size:26px;font-weight:800;line-height:1;color:#15803d}
.fa-sub{font-size:11px;opacity:.75;margin-top:4px}
.fa-bar{height:7px;border-radius:5px;background:#e6ede8;margin-top:8px;overflow:hidden}
.fa-bar i{display:block;height:100%;border-radius:5px;background:linear-gradient(90deg,#16a34a,#0f6b32);transform-origin:left;animation:faGrow .9s cubic-bezier(.2,.7,.2,1) .2s both}
.fa-riv{display:inline-block;margin-top:6px;padding:2px 8px;border-radius:8px;font-size:11px;font-weight:700}
.fa-ok{background:#dcfce7;color:#166534}.fa-mal{background:#fef3c7;color:#92400e}.fa-na{background:#e5e7eb;color:#374151}
.fa-ver{display:flex;align-items:center;gap:12px;background:#fff;color:#1f2a24;border:1px solid #dbe5de;border-radius:16px;padding:14px 16px;margin:6px 0 12px;
  box-shadow:0 8px 24px -14px rgba(16,40,28,.3);animation:faUp .5s ease backwards}
.fa-ver b{font-size:18px}
.st-key-ff_auto_btn button,.st-key-ff_auto_off button{background:linear-gradient(135deg,#15803d,#0f6b32) !important;color:#fff !important;border:0 !important;
  border-radius:12px !important;font-weight:700;box-shadow:0 8px 18px -8px rgba(15,107,50,.8);transition:transform .18s ease,filter .18s ease,box-shadow .18s ease}
.st-key-ff_auto_btn button:hover,.st-key-ff_auto_off button:hover{transform:translateY(-2px);filter:brightness(1.08)}
.st-key-ff_auto_btn button:active,.st-key-ff_auto_off button:active{transform:scale(.96)}
@keyframes faUp{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes faGrow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@media (prefers-reduced-motion:reduce){*{animation:none !important;transition:none !important}}
</style>"""


def _color_eq(nombre):
    return PALETA_INSIGNIA[zlib.crc32(nombre.encode()) % len(PALETA_INSIGNIA)]


def _pred(tipo, lado, linea):
    """La condición de «cumplir» según el tipo de mercado: Más/Menos de una línea, o Sí/No (un dato > 0 se cumplió)."""
    if tipo == "linea":
        return (lambda x: x > linea) if lado == "Más de" else (lambda x: x < linea)
    return (lambda x: x > 0) if lado == "Sí" else (lambda x: x <= 0)


def _mejor_lado_f(v, h, tipo, linea):
    """Mejor lado de un equipo en esa línea. La puntuación está suavizada (3/3 no vale más que 17/20) y mezcla recientes y cruces."""
    lados = ("Más de", "Menos de") if tipo == "linea" else ("Sí", "No")
    mejor = None
    for lado in lados:
        ok = _pred(tipo, lado, linea)
        k = sum(ok(x) for x in v)
        sr = (k + 1) / (len(v) + 2)
        kh = sum(ok(x) for x in h)
        sh = (kh + 1) / (len(h) + 2) if len(h) >= 2 else None
        c = {"lado": lado, "linea": linea, "k": k, "n": len(v), "pct": k / len(v), "kh": kh, "nh": len(h),
             "hpct": kh / len(h) if len(h) >= 2 else None, "score": sr if sh is None else (sr + sh) / 2, "ok": ok}
        if mejor is None or c["score"] > mejor["score"]:
            mejor = c
    return mejor


def _contra(p, serie, clave):
    """¿Cumplieron lo mismo los rivales de ese equipo en esos partidos? (mismo lado y misma línea). None si el mercado no tiene versión del rival."""
    cont = _CONTRARIO.get(clave)
    if not cont:
        return None
    vr = fe._valores(serie, cont)
    if len(vr) < 3:
        return None
    k = sum(p["ok"](x) for x in vr)
    return {"k": k, "n": len(vr), "pct": k / len(vr)}


def _auto_filas(grupos, sa, sb, ha, hb, minimo=3):
    """Una fila por línea (mercado). Con sb=None es el análisis individual de un equipo; con sb compara a los dos."""
    filas = []
    for grupo, mercados in grupos.items():
        for nombre, m in mercados.items():
            if m.tipo == "handicap":
                continue   # los hándicaps ya los cubren «Gana el equipo» y los «más X que el rival»
            clave = m.campo
            va = fe._valores(sa, clave)
            vb = fe._valores(sb, clave) if sb is not None else None
            if len(va) < minimo or (vb is not None and len(vb) < minimo):
                continue
            partido = clave in _DEL_PARTIDO or clave.endswith("_tot")
            tipo = "sino" if m.tipo == "ganador" else "linea"   # «ganador» = sí/no (dato > 0 se cumplió); lo demás, más/menos de una línea
            if tipo == "sino":
                la = lb = None
            elif partido and vb is not None:
                la = lb = max(0.5, fe._medio((mean(va) + mean(vb)) / 2))
            else:
                la = max(0.5, fe._medio(mean(va)))
                lb = max(0.5, fe._medio(mean(vb))) if vb is not None else None
            pa = _mejor_lado_f(va, fe._valores(ha, clave) if ha else [], tipo, la)
            pa["riv"] = _contra(pa, sa, clave)
            fila = {"grupo": grupo, "mercado": nombre, "clave": clave, "pa": pa, "ganador": None}
            if vb is not None:
                pb = _mejor_lado_f(vb, fe._valores(hb, clave) if hb else [], tipo, lb)
                pb["riv"] = _contra(pb, sb, clave)
                dif = pa["score"] - pb["score"]
                fila.update({"pb": pb, "ganador": "A" if dif > 0.05 else "B" if dif < -0.05 else "="})
            filas.append(fila)
    return filas


def _txt_pick(p):
    return p["lado"] if p["linea"] is None else f"{p['lado']} {p['linea']:g}"


def _txt_k(p):
    return f"{p['k']}/{p['n']}" + ("" if p["hpct"] is None else f" · cruces {p['kh']}/{p['nh']}")


def _veredicto(p):
    """Individual: ¿el equipo la cumple y los rivales no?"""
    riv = p.get("riv")
    if p["pct"] < 0.7:
        return "➖ Sin ventaja clara"
    if riv is None:
        return "✅ La cumple (sin dato del rival)"
    if riv["pct"] < 0.5:
        return "✅ La cumple y sus rivales NO"
    return "⚠️ La cumple, pero sus rivales también"


def _tarjetas_top(candidatos, color_de):
    medallas = ["🥇", "🥈", "🥉", "④", "⑤", "⑥"]
    out = []
    for i, (nombre_eq, merc, p) in enumerate(candidatos):
        pct = round(100 * p["pct"])
        riv = p.get("riv")
        if riv is None:
            chip = '<span class="fa-riv fa-na">Rivales: sin dato</span>'
        else:
            rp = round(100 * riv["pct"])
            chip = f'<span class="fa-riv {"fa-ok" if riv["pct"] < 0.5 else "fa-mal"}">Rivales en esos partidos: {rp}% ({riv["k"]}/{riv["n"]})</span>'
        out.append(
            f'<div class="fa-card" style="--c:{color_de(nombre_eq)};--d:{i * 70}ms"><div class="fa-top"><span style="font-size:18px">{medallas[i]}</span>'
            f'<span class="fa-who" style="background:{color_de(nombre_eq)}">{_e(nombre_eq)}</span></div>'
            f'<div class="fa-mk">{_e(merc)}</div><div class="fa-pick">{_e(_txt_pick(p))}</div>'
            f'<div class="fa-pct">{pct}%</div><div class="fa-sub">{_e(_txt_k(p))}</div>'
            f'<div class="fa-bar"><i style="width:{pct}%"></i></div>{chip}</div>')
    return '<div class="fa-grid">' + "".join(out) + "</div>"


def _top(filas, lados):
    """Las 6 mejores líneas (equipo, mercado, pick) por puntuación, una por equipo y mercado."""
    cand = [(f[l]["score"], f[l]["n"], nom, f["mercado"], f[l]) for f in filas if f["clave"] not in _NO_TOP for l, nom in lados]
    cand.sort(key=lambda t: (-t[0], -t[1]))
    vistos, top = set(), []
    for _s, _n, nom, merc, p in cand:
        if (nom, merc) in vistos:
            continue
        vistos.add((nom, merc))
        top.append((nom, merc, p))
        if len(top) == 6:
            break
    return top


def _autoanalisis_ui(eq_a, eq_b, grupos, sa, sb, ha, hb, base_txt):
    filas = _auto_filas(grupos, sa, sb, ha, hb)
    if not filas:
        st.info("No hay datos suficientes (mínimo 3 partidos con ese dato) para el autoanálisis. Prueba con otra sede o más partidos.")
        return
    na = eq_a["nombre"]
    ca = _color_eq(na)
    st.markdown(_AUTO_CSS, unsafe_allow_html=True)
    if eq_b is None:
        # ---------- Individual: el equipo y sus rivales ----------
        fuertes = [f for f in filas if f["pa"]["pct"] >= 0.7]
        solo = [f for f in fuertes if f["pa"].get("riv") and f["pa"]["riv"]["pct"] < 0.5]
        st.markdown(f'<div class="fa-ver"><span style="font-size:26px">📊</span><div><b><span style="color:{ca}">{_e(na)}</span> cumple '
                    f'{len(fuertes)} de {len(filas)} líneas con 70% o más</b><br><span style="font-size:12px;opacity:.75">'
                    f'En {len(solo)} de ellas sus rivales no la cumplieron (menos de 50%) · base: {base_txt}</span></div></div>', unsafe_allow_html=True)
        st.markdown("**Mejores líneas del equipo y qué hicieron sus rivales**")
        st.markdown(_tarjetas_top(_top(filas, [("pa", na)]), lambda _n: ca), unsafe_allow_html=True)
        tabla = []
        for f in filas:
            p, riv = f["pa"], f["pa"].get("riv")
            tabla.append({"Tipo": f["grupo"], "Línea (mercado)": f["mercado"], "Apuesta": _txt_pick(p), f"{na} (partidos)": _txt_k(p),
                          f"{na} %": round(100 * p["pct"]), "Rivales %": None if riv is None else round(100 * riv["pct"]),
                          "Veredicto": _veredicto(p)})
        st.markdown("**Línea por línea**")
        st.dataframe(pd.DataFrame(tabla), hide_index=True, use_container_width=True, column_config={
            f"{na} %": st.column_config.ProgressColumn(f"{na} %", min_value=0, max_value=100, format="%d%%"),
            "Rivales %": st.column_config.ProgressColumn("Rivales %", min_value=0, max_value=100, format="%d%%",
                                                         help="Cuántas veces sus rivales cumplieron la MISMA línea y lado en esos mismos partidos.")})
        st.caption("«Rivales %» mide el mismo dato pero del rival de cada partido (por ejemplo, los córners que sacaron los rivales de este equipo). "
                   "Solo existe para mercados con versión del rival: goles, tiros, córners, faltas y tarjetas. "
                   "Son frecuencias históricas, no una predicción.")
        return

    # ---------- Dos equipos: quién tiene las mejores estadísticas en cada línea ----------
    nb = eq_b["nombre"]
    cb = _color_eq(nb)
    ga, gb = sum(f["ganador"] == "A" for f in filas), sum(f["ganador"] == "B" for f in filas)
    if ga == gb:
        ver = f"Parejo: {ga} líneas para cada uno"
    else:
        lider, c, g = (na, ca, ga) if ga > gb else (nb, cb, gb)
        ver = f'Mejores estadísticas: <span style="color:{c}">{_e(lider)}</span> en {g} de {len(filas)} líneas'
    st.markdown(f'<div class="fa-ver"><span style="font-size:26px">🏆</span><div><b>{ver}</b><br><span style="font-size:12px;opacity:.75">'
                f'{_e(na)}: {ga} · {_e(nb)}: {gb} · parejo: {len(filas) - ga - gb} · base: {base_txt}</span></div></div>', unsafe_allow_html=True)
    st.markdown("**Mejores líneas de los dos equipos**")
    st.markdown(_tarjetas_top(_top(filas, [("pa", na), ("pb", nb)]), lambda n: ca if n == na else cb), unsafe_allow_html=True)
    tabla = []
    for f in filas:
        pa, pb = f["pa"], f["pb"]
        ra, rb = pa.get("riv"), pb.get("riv")
        tabla.append({"Tipo": f["grupo"], "Línea (mercado)": f["mercado"],
                      na: f"{_txt_pick(pa)} ({_txt_k(pa)})", f"{na} %": round(100 * pa["pct"]), f"Rivales de {na} %": None if ra is None else round(100 * ra["pct"]),
                      nb: f"{_txt_pick(pb)} ({_txt_k(pb)})", f"{nb} %": round(100 * pb["pct"]), f"Rivales de {nb} %": None if rb is None else round(100 * rb["pct"]),
                      "Mejor estadística": f"🏆 {na}" if f["ganador"] == "A" else f"🏆 {nb}" if f["ganador"] == "B" else "🤝 Parejo"})
    pc = lambda t: st.column_config.ProgressColumn(t, min_value=0, max_value=100, format="%d%%")   # noqa: E731
    st.markdown("**Línea por línea**")
    st.dataframe(pd.DataFrame(tabla), hide_index=True, use_container_width=True, column_config={
        f"{na} %": pc(f"{na} %"), f"{nb} %": pc(f"{nb} %"), f"Rivales de {na} %": pc(f"Rivales de {na} %"), f"Rivales de {nb} %": pc(f"Rivales de {nb} %")})
    st.caption("Para cada línea se toma la apuesta (Más/Menos o Sí/No) que mejor le funcionó a cada equipo y se compara. La puntuación mezcla sus partidos "
               "recientes y los cruces entre ambos, y penaliza las muestras pequeñas; «Parejo» = diferencia menor a 5 puntos. «Rivales de X %» es cuántas veces "
               "los rivales de X cumplieron esa misma línea contra él. Son frecuencias históricas, no una predicción.")


def _boton_auto(eq_a, eq_b, grupos, sa, sb, h2h, ventana, recientes, sede_a, sede_b, t, abbr):
    par = (eq_a["id"], eq_b["id"] if eq_b else None)
    b1, b2, _ = st.columns([2, 1, 3])
    texto = ":material/query_stats: Autoanálisis de todas las líneas" if eq_b else ":material/query_stats: Autoanálisis del equipo y sus rivales"
    if b1.button(texto, key="ff_auto_btn", use_container_width=True,
                 help="Revisa todas las líneas: si el equipo las cumple y si también las cumplieron sus rivales."
                      + (" Con dos equipos, además dice quién tiene las mejores estadísticas en cada línea." if eq_b else "")):
        st.session_state["ff_auto_par"] = par
    if st.session_state.get("ff_auto_par") == par and b2.button(":material/close: Ocultar", key="ff_auto_off", use_container_width=True):
        st.session_state["ff_auto_par"] = None
    if st.session_state.get("ff_auto_par") != par:
        return
    with st.spinner("Analizando todas las líneas..."):
        if eq_b is None:
            ra, rb, ha, hb = sa, None, None, None
            base = f"últimos {ventana} partidos"
        else:
            n_rec = ventana if isinstance(ventana, int) else 10
            ra = sa if not h2h else _serie(recientes(eq_a, n_rec, sede_a), abbr)
            rb = sb if not h2h else _serie(recientes(eq_b, n_rec, sede_b), abbr)
            ha = sa if h2h else _serie(_ventana(t, eq_a["nombre"], 25, eq_b["nombre"]), abbr)
            hb = sb if h2h else _serie(_ventana(t, eq_b["nombre"], 25, eq_a["nombre"]), abbr)
            base = f"últimos {n_rec} partidos de cada uno + cruces"
    st.markdown("#### Autoanálisis")
    _autoanalisis_ui(eq_a, eq_b, grupos, ra, rb, ha, hb, base)


# ---------------------------------------------------------------------------
# Modo jugador: estadísticas de UN jugador (ESPN, partido a partido) y cómo le fue contra el rival
# ---------------------------------------------------------------------------
ESPN_AGENDA = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/teams/{id}/schedule"
ESPN_RESUMEN = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/summary"
MAX_PJ = 30   # partidos de liga que se cargan por equipo (un resumen de ESPN por partido)

# clave -> (nombres posibles del dato en ESPN, etiqueta)
_STATS_J = {"tiros": (("totalShots", "shotsTotal", "shots"), "Tiros"), "tp": (("shotsOnTarget", "shotsOnGoal"), "Tiros a puerta"),
            "goles": (("totalGoals", "goals"), "Goles"), "asist": (("goalAssists", "assists"), "Asistencias"),
            "faltas": (("foulsCommitted", "fouls"), "Faltas cometidas"), "faltas_rec": (("foulsSuffered",), "Faltas recibidas"),
            "amarillas": (("yellowCards",), "Tarjetas amarillas"), "rojas": (("redCards",), "Tarjetas rojas"),
            "paradas": (("saves",), "Paradas"), "fuera_juego": (("offsides",), "Fueras de juego"),
            "goles_rec": (("goalsConceded",), "Goles recibidos")}


_CANCHA = quote("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 760 620'><linearGradient id='g' gradientUnits='userSpaceOnUse' x2='0' y2='330'>"
                "<stop stop-color='#0b6b3a' stop-opacity='.24'/><stop offset='1' stop-color='#0b6b3a' stop-opacity='0'/></linearGradient>"
                "<path fill='none' stroke='url(#g)' stroke-width='1.5' d='M470 0V620M220 60a250 250 0 1 0 500 0a250 250 0 1 0-500 0'/></svg>")
_FONDO_CSS = """<style>
/* ---- fondo: luz verde suave y el círculo central de la cancha asomando tras la cabecera ---- */
[data-testid="stMain"]{background:url("data:image/svg+xml,__CANCHA__") right top/760px 620px no-repeat,
  radial-gradient(70% 60% at 78% 0,rgba(22,163,74,.13),rgba(22,163,74,0) 70%),linear-gradient(180deg,#fbfdfc,#f0f5f3) !important}
@media (max-width:640px){[data-testid="stMain"]{background-size:0 0,auto,auto !important}}      /* en el celular la línea cruzaría el título */
[data-testid="stHeader"]{background:transparent !important}
</style>"""


def fondo_futbol():
    """Fondo de las pantallas de Fútbol (ver football.render)."""
    st.markdown(_FONDO_CSS.replace("__CANCHA__", _CANCHA), unsafe_allow_html=True)


_UA = {"User-Agent": "Mozilla/5.0 (futbol-app)"}


def _es_imagen(url):
    """True si la URL responde 200 con una imagen (la foto de ESPN no existe para todos los jugadores)."""
    try:
        r = requests.get(url, headers=_UA, timeout=6, stream=True)
        ok = r.status_code == 200 and r.headers.get("content-type", "").startswith("image")
        r.close()
        return ok
    except Exception:  # noqa: BLE001
        return False


@st.cache_data(ttl=86400, show_spinner=False, max_entries=150)
def _fotos_equipo(pares):
    """{jid: url} de las fotos de ESPN que sí existen para una lista de (jid, url) (se comprueban en paralelo)."""
    with ThreadPoolExecutor(max_workers=10) as pool:
        ok = list(pool.map(lambda p: _es_imagen(p[1]) if p[1] else False, pares))
    return {jid: url for (jid, url), v in zip(pares, ok) if v}


def _grupo_pos(pos):
    """Posición de ESPN (G, CD-L, LB, CM, AM, RF...) -> portero / defensa / medio / delantero. None si es suplente o no se sabe."""
    p = (pos or "").upper().strip()
    if not p or p in ("SUB", "S", "-"):
        return None
    if p == "G" or p.startswith("GK"):
        return "Portero"
    if p.startswith("CD") or p.endswith("B") or p in ("D", "SW", "WB"):
        return "Defensa"
    if "M" in p:
        return "Medio"
    return "Delantero"


def posicion(pos):
    """Posición escrita completa para mostrarla («M» -> «Mediocampista»). '' si no se sabe."""
    g = _grupo_pos(pos) or ""
    return "Mediocampista" if g == "Medio" else g


def _numero(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _stats_dict(lista):
    if isinstance(lista, dict):
        return {k: _numero(v) for k, v in lista.items() if _numero(v) is not None}
    d = {}
    for s in lista or []:
        if isinstance(s, dict) and s.get("name") is not None:
            v = _numero(s.get("value", s.get("displayValue")))
            if v is not None:
                d[s["name"]] = v
    return d


def _tramo(p):
    """[minuto en que entró, minuto en que salió (sobre 90), si salió expulsado], según los cambios y la roja que trae ESPN.
    None si falta el minuto de un cambio."""
    def de(tipo):
        relojes = [str((x.get("clock") or {}).get("displayValue") or "") for x in p.get("plays") or [] if x.get(tipo)]
        return sorted(int(m.group()) for m in (re.search(r"\d+", r) for r in relojes) if m)
    suplente, cambiado, cambios = not p.get("starter"), bool(p.get("subbedOut")), de("substitution")
    if len(cambios) < suplente + cambiado:
        return None
    entra, sale, roja = cambios[0] if suplente else 0, cambios[-1] if cambiado else 90, min(de("redCard"), default=999)
    return [entra, max(min(sale, roja), entra + 1), roja <= sale]


def _parse_resumen(js):
    """{id del equipo: [jugadores que jugaron con sus estadísticas]} a partir del resumen de un partido de ESPN."""
    out, equipos = {}, (js or {}).get("rosters") or []
    hay_cambios = any(p.get("subbedIn") for ro in equipos for p in ro.get("roster") or [])      # sin ningún cambio, es que ESPN no los anotó
    for ro in equipos:
        tid = str((ro.get("team") or {}).get("id", ""))
        jug = []
        for p in ro.get("roster") or []:
            at = p.get("athlete") or {}
            if not at.get("id"):
                continue
            s = _stats_dict(p.get("stats"))
            pos = (p.get("position") or {}).get("abbreviation") or (at.get("position") or {}).get("abbreviation") or ""
            titular = bool(p.get("starter"))
            jugo = titular or bool(p.get("subbedIn")) or (s.get("appearances") or 0) > 0
            if jugo:
                jug.append({"id": str(at["id"]), "nombre": at.get("displayName") or at.get("shortName") or "?", "pos": pos, "titular": titular, "stats": s,
                            "tramo": _tramo(p) if hay_cambios else None,
                            "cambio": ((p.get("subbedOutFor") or {}).get("athlete") or {}).get("id") if p.get("subbedOut") else None})
        out[tid] = jug
    football_tiempos.repartir(js or {}, out)
    return out


def _puntos(x):
    sc = x.get("score") if isinstance(x, dict) else x
    if isinstance(sc, dict):
        sc = sc.get("value", sc.get("displayValue"))
    return _numero(sc)


def _agenda_reciente(team_id, n):
    """Últimos `n` partidos oficiales del equipo en cualquier competición (cada uno con la suya en «slug»), del más antiguo al más reciente."""
    eventos = []
    for e in [x for x in fr.jugados(team_id, pd.Timestamp.now(tz="UTC")) or [] if fr.es_oficial(x)][-n:]:
        casa = e["local"]["id"] == str(team_id)
        otro, gf, gc = (e["visita"], e["gl"], e["gv"]) if casa else (e["local"], e["gv"], e["gl"])
        eventos.append({"id": e["id"], "slug": e["slug"], "fecha": e["fecha"], "local": casa, "opp_id": otro["id"], "opp": otro["nombre"],
                        "opp_abbr": otro["abbr"], "gf": float(gf), "gc": float(gc)})
    return eventos


def _agenda_equipo(liga, team_id):
    """Últimos partidos terminados del equipo en esa liga (la temporada actual y la anterior)."""
    eventos, vistos, temporada = [], set(), None
    for e in fr.de_liga(team_id, liga, MAX_PJ):
        casa = e["local"]["id"] == str(team_id)
        otro, gf, gc = (e["visita"], e["gl"], e["gv"]) if casa else (e["local"], e["gv"], e["gl"])
        eventos.append({"id": e["id"], "fecha": e["fecha"], "local": casa, "opp_id": otro["id"], "opp": otro["nombre"],
                        "opp_abbr": otro["abbr"], "gf": float(gf), "gc": float(gc)})
    if eventos:
        return eventos
    # respaldo: la agenda propia de la liga
    for intento in range(2):
        params = {} if intento == 0 else {"season": (temporada or 0) - 1}
        if intento and not temporada:
            break
        js = get_json(ESPN_AGENDA.format(liga=liga, id=team_id), params=params)
        if intento == 0:
            try:
                temporada = int((js.get("requestedSeason") or js.get("season") or {}).get("year"))
            except (TypeError, ValueError):
                temporada = None
        for ev in js.get("events") or []:
            comp = (ev.get("competitions") or [{}])[0]
            tipo = ((comp.get("status") or ev.get("status") or {}).get("type") or {})
            if not tipo.get("completed") or ev.get("id") in vistos:
                continue
            comps = comp.get("competitors") or []
            yo = next((c for c in comps if str((c.get("team") or {}).get("id")) == str(team_id)), None)
            otro = next((c for c in comps if c is not yo), None)
            if not yo or not otro:
                continue
            vistos.add(ev.get("id"))
            eq = otro.get("team") or {}
            eventos.append({"id": ev.get("id"), "fecha": pd.to_datetime(ev.get("date"), errors="coerce", utc=True), "local": yo.get("homeAway") == "home",
                            "opp_id": str(eq.get("id")), "opp": eq.get("displayName") or eq.get("name") or "?", "opp_abbr": eq.get("abbreviation") or "",
                            "gf": _puntos(yo), "gc": _puntos(otro)})
        if len(eventos) >= MAX_PJ:
            break
    eventos.sort(key=lambda e: (e["fecha"] is pd.NaT, e["fecha"]))
    return eventos[-MAX_PJ:]


@st.cache_data(ttl=3600, show_spinner=False, max_entries=60)   # cada equipo ~1-2 MB en memoria: con 150 llegaba a cientos de MB
def _cargar_jugadores(liga, team_id, recientes=0):
    """DataFrame con una fila por jugador y partido (los del equipo: propio=True; los rivales de esos partidos: propio=False) + diagnóstico.
    Con `recientes`, en vez de los de esa liga, los últimos N partidos oficiales del equipo en todas las competiciones.
    Si ESPN no responde LANZA error, así Streamlit no guarda un resultado vacío en caché."""
    eventos = _agenda_reciente(team_id, recientes) if recientes else _agenda_equipo(liga, team_id)
    if not eventos:
        raise RuntimeError("ESPN no devolvió partidos terminados de este equipo en la liga")

    def uno(e):
        r = fr.resumen({"slug": liga, **e})
        return e, r[1] if r else "ESPN no respondió"

    with ThreadPoolExecutor(max_workers=10) as pool:
        res = list(pool.map(uno, eventos))
    filas, ok, fallos, nombres = [], 0, [], set()
    for e, ros in res:
        if not isinstance(ros, dict) or not ros:
            fallos.append(ros if isinstance(ros, str) else "sin alineaciones")
            continue
        ok += 1
        for tid, jug in ros.items():
            for p in jug:
                s = p["stats"]
                nombres.update(s)
                v = {}
                for k, (nom, _etq) in _STATS_J.items():
                    v[k] = next((s[n] for n in nom if n in s), 0.0)
                v["ga"], v["tarjetas"] = v["goles"] + v["asist"], v["amarillas"] + v["rojas"]
                entra, sale, roja = p.get("tramo") or (None, None, False)
                filas.append({"fecha": e["fecha"], "evento": e["id"], "propio": tid == str(team_id), "opp_id": e["opp_id"], "opp": e["opp"],
                              "opp_abbr": e["opp_abbr"] or e["opp"][:3].upper(), "local": e["local"], "gf": e["gf"], "gc": e["gc"], "jid": p["id"], "jugador": p["nombre"],
                              "pos": p["pos"], "grupo": _grupo_pos(p["pos"]), "titular": p["titular"],
                              "minutos": None if entra is None else sale - entra, "entra": entra, "expulsado": sale if roja else None,
                              "tiempos": football_tiempos.validos(p.get("t"), v), "cambio": str(p.get("cambio") or ""), **v})
    if not filas:
        raise RuntimeError(f"ESPN no trajo estadísticas por jugador ({len(eventos)} partidos; fallos: {'; '.join(sorted(set(fallos)))[:200] or 'sin datos'})")
    diag = {"partidos": len(eventos), "resumenes_ok": ok, "filas": len(filas), "datos_espn": sorted(nombres)[:40], "fallos": sorted(set(fallos))[:3]}
    return pd.DataFrame(filas), diag


def _a_medio(clave):
    """Callback: si la línea escrita no termina en .5 (p. ej. 1.0 o 1.3), la deja en el .5 de abajo+1 (1.0 -> 1.5)."""
    v = st.session_state.get(clave)
    if v is not None and v % 1 != 0.5:
        st.session_state[clave] = min(max(math.floor(v) + 0.5, 0.5), 99.5)


def _input_linea(contenedor, sugerida, clave):
    """Selector de línea que siempre queda en .5 (0.5, 1.5, 2.5...), también si se escribe a mano."""
    _a_medio(clave)   # por si quedó guardado un valor entero de antes
    inicial = min(max(math.floor(sugerida) + 0.5, 0.5), 99.5)
    return contenedor.number_input("Línea", 0.5, 99.5, float(inicial), 1.0, format="%.1f", key=clave, on_change=_a_medio, args=(clave,))


ESPN_PLANTILLA = "https://site.api.espn.com/apis/site/v2/sports/soccer/{liga}/teams/{id}/roster"
FOTO_ESPN = "https://a.espncdn.com/i/headshots/soccer/players/full/{id}.png"   # cara del jugador si la plantilla no trae la suya


def _atletas(js):
    """Lista plana de jugadores de la respuesta de plantilla de ESPN (acepta la lista plana o agrupada por posición)."""
    out = []
    for a in js.get("athletes") or []:
        out += a.get("items") or [a] if isinstance(a, dict) and "items" in a else [a]
    return [a for a in out if isinstance(a, dict) and a.get("id")]


_LETRAS = str.maketrans({"ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ı": "i", "ß": "ss", "æ": "ae", "Æ": "Ae", "œ": "oe", "þ": "th", "ð": "d"})


def texto_busqueda(s):
    """Texto para comparar al buscar: sin tildes ni signos y con un espacio delante, para encontrar el comienzo de cada palabra."""
    return " " + " ".join(re.sub(r"[^a-z0-9]+", " ", _n(str(s).translate(_LETRAS))).split())


@st.cache_resource(ttl=86400, show_spinner=False)   # compartida y de solo lectura: copiar miles de jugadores en cada clic es lento
def _jugadores_mundo():
    """Todos los jugadores de las plantillas de todas las ligas de ESPN_LIGA:
    [{jid, nombre, pos, equipo, liga_n, liga, team_id, logo, foto, busca}]. Se guarda 24 h (son unas cientos de peticiones la primera vez)."""
    tareas = []
    for liga_n, codigo in ESPN_LIGA.items():
        try:
            tareas += [(liga_n, codigo, e) for e in _equipos_espn(codigo) if e.get("espn_id")]
        except Exception:  # noqa: BLE001
            continue

    def uno(t):
        liga_n, codigo, e = t
        try:
            js = get_json(ESPN_PLANTILLA.format(liga=codigo, id=e["espn_id"]))
        except Exception:  # noqa: BLE001
            return []
        eq = next((n for n in e["nombres"] if n), "?")
        return [{"jid": str(a["id"]), "nombre": a.get("displayName") or a.get("fullName") or "?",
                 "pos": ((a.get("position") or {}).get("abbreviation") or ""), "equipo": eq, "liga_n": liga_n,
                 "liga": codigo, "team_id": str(e["espn_id"]), "logo": e.get("logo") or "",
                 "nac": a.get("dateOfBirth"),
                 "foto": (a.get("headshot") or {}).get("href") or ""} for a in _atletas(js)]

    with ThreadPoolExecutor(max_workers=16) as pool:
        filas = [j for lista in pool.map(uno, tareas) for j in lista]
    if not filas:
        raise RuntimeError("ESPN no devolvió plantillas")
    vistos, out, caras = set(), [], football_rostros.caras()
    for j in sorted(filas, key=lambda j: _n(j["nombre"])):
        if (j["jid"], j["team_id"]) not in vistos:
            vistos.add((j["jid"], j["team_id"]))
            out.append({**j, "busca": (texto_busqueda(j["nombre"]), texto_busqueda(f"{j['equipo']} {j['liga_n']}")),
                        "foto": caras.get(j["jid"]) or j["foto"]})
    return out


# Botón «Ver» de los picks de jugadores de Próximos (football_analisis._url_jugador): ?fjug=jugador-equipo-dato-línea (dato = columna de
# football_jugador._STATS, p. ej. «tiros»; el equipo puede faltar)
RE_JUGADOR = re.compile(r"(\d{1,12})-(\d{0,12})-([a-z_]{1,12})-(\d{1,2}\.5)")


def _abrir_jugador(mundo, stats):
    """Deja abierto el jugador con la estadística y la línea que trae la dirección (?fjug=…), en «Más de», el partido completo y solo lo
    suyo (como cuenta el pick). `stats` = {dato: nombre en la ficha}. Se lee una vez por sesión; al cambiar de jugador se quita."""
    ss, qp = st.session_state, st.query_params
    m = RE_JUGADOR.fullmatch(qp.get("fjug") or "")
    if not m or m[3] not in stats:
        return
    jid, tid, dato, linea = m.groups()
    if ss.get("fut_jug_url_leida"):
        if (ss.get("ff_jug_sel") or (None,))[0] != jid:
            del qp["fjug"]
        return
    ss["fut_jug_url_leida"] = True
    j = next((j for j in mundo if j["jid"] == jid and j["team_id"] == tid), None) or next((j for j in mundo if j["jid"] == jid), None)
    if j is None:
        return
    stat, clave = stats[dato], f"ff_j{jid}"
    ss.update({"ff_jug_sel": (j["jid"], j["team_id"]), "ff_jug_stat": stat, f"{clave}_stat": stat, f"{clave}_linea_{stat}": float(linea),
               f"{clave}_lado": "Más de", "ff_jug_tiempo": "Ambos", "ff_jug_cambio": "Solo lo suyo"})


def _seccion_jugador():
    try:
        with st.spinner("Cargando las plantillas de todas las ligas (la primera vez tarda un poco)..."):
            mundo = _jugadores_mundo()
    except Exception as ex:  # noqa: BLE001
        st.error(f"No se pudo cargar la lista de jugadores: {str(ex)[:300]}")
        return
    import football_buscador   # aquí dentro para no crear una importación circular
    import football_jugador
    _abrir_jugador(mundo, {dato: nombre for nombre, (dato, _) in football_jugador._STATS.items()})
    tarjeta = st.container(key="ff_jug_todo")   # buscador arriba y ficha debajo: una sola tarjeta (estilos en football_buscador._CSS)
    with tarjeta:
        jug = football_buscador.buscador(mundo)
    if jug is not None:
        football_jugador.ficha(mundo, jug, tarjeta)


# ---------------------------------------------------------------------------
# Pantalla
# ---------------------------------------------------------------------------
def render_jugador(liga):
    """Pestaña «Jugador»: estadísticas de un jugador y cómo le fue contra el rival. Se usa desde football.py igual que render()."""
    render(liga, jugador=True)


def _proximos_de(liga_espn, eqs):
    """{id del equipo: próximo partido} dentro de hoy y mañana, según el calendario de ESPN (el mismo de la pestaña Próximos).

    Cada valor: {cuando: «hoy»/«mañana», rival, rival_nombre, rival_id, sede: «home»/«away», fecha}. Vacío si no hay dato o ESPN no responde."""
    if not liga_espn:
        return {}
    try:
        import football_proximos as fp   # aquí dentro: football_proximos importa football_lineas
        from datetime import timedelta
        hoy = fp._hoy()
        crudo = fp._calendario(liga_espn, tuple(f"{hoy + timedelta(days=k):%Y%m%d}" for k in (-1, 0, 1)))
        out = {}
        for p in sorted((p for p in crudo if p["estado"] == "pre" and p["fecha"]), key=lambda p: p["fecha"]):
            dia = pd.to_datetime(p["fecha"], utc=True).tz_convert(fp.ZONA).date()
            if dia < hoy:
                continue
            cuando = "hoy" if dia == hoy else "mañana" if dia == hoy + timedelta(days=1) else f"{dia:%d/%m}"
            for lado, otro, sede in (("local", "visita", "home"), ("visita", "local", "away")):
                for e in eqs:
                    if e and str(e.get("espn_id")) == p[lado]["espn_id"] and e["id"] not in out:
                        out[e["id"]] = {"cuando": cuando, "rival": p[otro]["abbr"], "rival_nombre": next((x for x in p[otro].get("nombres") or [] if x), ""),
                                        "rival_id": p[otro]["espn_id"], "sede": sede, "fecha": dia}
        return out
    except Exception:  # noqa: BLE001
        return {}


_PRECARGA: dict = {}
_PRECARGA_LOCK = threading.Lock()


def _precargar_liga(equipos, liga_espn):
    """Al abrir una liga, baja EN SEGUNDO PLANO lo que cada equipo necesita (últimos partidos, bajas, calendario).
    Así, al tocar un escudo que no habías visto, todo ya está en memoria y la tarjeta aparece sin esperar la descarga."""
    if not liga_espn or not equipos:
        return
    ahora = time.time()
    with _PRECARGA_LOCK:
        if _PRECARGA.get(liga_espn, 0) > ahora:
            return
        _PRECARGA[liga_espn] = ahora + 600
    try:   # el hilo hereda el contexto de Streamlit para poder usar las funciones con caché sin avisos
        from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
        ctx = get_script_run_ctx()
    except Exception:  # noqa: BLE001
        add_script_run_ctx, ctx = None, None

    def entrar():
        if add_script_run_ctx and ctx:
            add_script_run_ctx(threading.current_thread(), ctx)

    def uno(eq):
        try:
            _bajas_de(liga_espn, eq, completo=False)
            fr.ultimos(eq.get("espn_id"), eq["nombre"], 10, liga_espn, solo_oficiales=True)   # como los pide la tarjeta
        except Exception:  # noqa: BLE001
            pass

    def tarea():
        entrar()
        try:
            _proximos_de(liga_espn, [])
            with ThreadPoolExecutor(4, initializer=entrar) as ex:
                list(ex.map(uno, [e for e in equipos if e.get("espn_id")]))
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=tarea, daemon=True).start()


class _Bajas(list):
    """Las bajas de un equipo, con `fuentes`: de dónde salieron (la tarjeta lo dice)."""
    fuentes = ()


def _bajas_de(liga_espn, eq, completo=True):
    """Lesionados, dudas y sancionados del equipo (para la tarjeta), de las fuentes más al día: el Fantasy oficial en la Premier, la
    página del equipo en FotMob y ESPN (ver football_bajas.del_equipo). 14 dic 2026: antes solo ESPN, que casi nunca las publica.
    Con `completo` False (la precarga por detrás de toda una liga) solo ESPN: no se piden a FotMob veinte páginas de golpe.
    None si ninguna fuente respondió."""
    if not liga_espn:
        return None
    espn_id = str(eq.get("espn_id") or "")
    espn = None
    if espn_id and not espn_id.startswith("fm"):
        try:
            import football_proximos   # aquí dentro: football_proximos importa football_lineas
            espn = football_proximos._bajas_espn(liga_espn, espn_id)
        except Exception:  # noqa: BLE001
            espn = None
    if not completo:
        return espn
    nombres = [eq.get("nombre"), *(eq.get("alias") or [])]
    fm_id = espn_id[2:] if espn_id.startswith("fm") else None
    if not fm_id:
        casados = _escudos_fotmob(liga_espn, tuple(n for n in nombres if n))
        fm_id = next((casados[n][1] for n in nombres if n in casados), None)
    lista, fuentes = football_bajas.del_equipo(nombres, liga_espn, fm_id, espn)
    if lista is None:
        return None
    out = _Bajas(lista)
    out.fuentes = fuentes
    return out


SIN_VISITANTE = "— Sin equipo visitante —"


def _hilo_con_ctx():
    """Función para `initializer` de un ThreadPoolExecutor: el hilo hereda el contexto de Streamlit (así las funciones con caché
    funcionan sin avisos). None si no se puede."""
    try:
        from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
        ctx = get_script_run_ctx()
    except Exception:  # noqa: BLE001
        return None
    if ctx is None:
        return None
    return lambda: add_script_run_ctx(threading.current_thread(), ctx)


def _equipos_de(clave, lg):
    """Equipos de una liga o de las selecciones, con escudo/bandera: [{id, nombre, abbr, logo, color, espn_id}]."""
    t = lg.t
    nombres = tuple(sorted(t.Equipo.unique()))
    if lg.codigo == "INT":
        return _equipos_selecciones(nombres)
    todos = _equipos_liga(nombres, ESPN_LIGA.get(clave))
    # los equipos de la temporada más reciente cargada (los que se pueden querer analizar hoy)
    actuales = set(t.loc[t.Temporada == t.loc[t.Date.idxmax(), "Temporada"], "Equipo"])
    return [e for e in todos if e["nombre"] in actuales] if len(actuales) >= 4 else todos


def _catalogo(unis, actual):
    """(lista con TODOS los equipos y selecciones, {liga: contexto}). Cada equipo lleva `_u` (su liga), `_etq` (texto del buscador)
    y `_nacional`. Los de la liga elegida van primero y conservan su id (la pestaña Próximos los usa); el resto recibe un id único."""
    claves = list(unis)

    def uno(c):
        try:
            return _equipos_de(c, unis[c])
        except Exception:  # noqa: BLE001
            return []
    with ThreadPoolExecutor(8, initializer=_hilo_con_ctx()) as ex:
        listas = dict(zip(claves, ex.map(uno, claves)))
    todos, vistos, ctxs = [], set(), {}
    for c in ([actual] if actual in unis else []) + [c for c in claves if c != actual]:
        lg, nacional = unis[c], unis[c].codigo == "INT"
        ctxs[c] = {"t": lg.t, "nacional": nacional, "liga_espn": None if nacional else ESPN_LIGA.get(c), "equipos": []}
        for e in listas[c]:
            e = dict(e)
            while e["id"] in vistos:
                e["id"] += "x"
            vistos.add(e["id"])
            e["_u"], e["_nacional"] = c, nacional
            e["_etq"] = f"{e['nombre']} — " + ("Selección nacional" if nacional else c)
            todos.append(e)
            ctxs[c]["equipos"].append(e)
    return todos, ctxs


def _elegir_equipo(clave_id, widget):
    """Callback de los buscadores: lo elegido pasa a ser el equipo local (fe_a) o visitante (fe_b)."""
    ss = st.session_state
    ss[clave_id] = ss.get("ff_mapa", {}).get(ss.get(widget))   # None = «sin visitante»


def _buscadores_clasico(todos, actual):
    """Dos buscadores («Equipo local» y «Equipo visitante») con todos los clubes y selecciones. Devuelve por_id."""
    ss = st.session_state
    por_id = {e["id"]: e for e in todos}
    primero = next((e["id"] for e in todos if e["_u"] == actual), todos[0]["id"])
    ss.setdefault("fe_a", primero)
    ss.setdefault("fe_b", None)
    if ss["fe_a"] not in por_id:   # p. ej. quedó guardado un equipo de otra liga o de la NBA
        ss["fe_a"] = primero
    local = por_id[ss["fe_a"]]
    b = por_id.get(ss["fe_b"])
    if b is None or b["id"] == local["id"] or b["_nacional"] != local["_nacional"]:   # no se mezclan clubes con selecciones
        ss["fe_b"] = None
    ss["ff_mapa"] = {e["_etq"]: e["id"] for e in todos}
    etq_de = {e["id"]: e["_etq"] for e in todos}
    opciones_b = [SIN_VISITANTE] + [e["_etq"] for e in todos if e["_nacional"] == local["_nacional"] and e["id"] != local["id"]]
    for clave_id, widget, defecto in (("fe_a", "ff_local", None), ("fe_b", "ff_visita", SIN_VISITANTE)):
        etq = etq_de.get(ss[clave_id], defecto)
        if ss.get(widget) != etq:   # lo que manda es fe_a / fe_b (los cambia el callback o la pestaña Próximos)
            ss[widget] = etq
    c1, c2 = st.columns(2)
    c1.selectbox("Equipo local", [e["_etq"] for e in todos], key="ff_local", on_change=_elegir_equipo, args=("fe_a", "ff_local"),
                 help="Escribe el nombre para buscar entre todos los clubes de las ligas y las selecciones nacionales.")
    c2.selectbox("Equipo visitante", opciones_b, key="ff_visita", on_change=_elegir_equipo,
                 args=("fe_b", "ff_visita"), help="Si el local es un club, aquí salen los demás clubes; si es una selección, las demás selecciones.")
    return por_id


_RE_EMOJI = re.compile(r"^[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF]\uFE0F?\s*")


def sin_emoji(texto):
    """El texto sin el emoji del principio («🟨 Disciplina» -> «Disciplina»). Solo para mostrarlo: el valor elegido sigue siendo el de
    siempre (las claves de session_state, ENLACES y la dirección no cambian)."""
    return _RE_EMOJI.sub("", str(texto))


# Página «Líneas de equipos»: cabecera con el botón de actualizar, selectores de equipo, categorías como pestañas con subrayado y el resto de
# opciones como controles segmentados grises (el elegido en blanco). Un solo acento, el verde de la marca, y sin emojis. Se inyecta solo
# aquí: los radios de las demás páginas siguen con el estilo general (diseno.py, efectos.py, pulido.py).
_CSS_LINEAS = """
.flx-cab{padding:2px 0 0;margin-bottom:14px}
.flx-tit{font-family:'Plus Jakarta Sans','Inter',system-ui,sans-serif;font-size:1.9rem;font-weight:700;line-height:1.15;letter-spacing:-.025em;color:#14241c}
[data-testid="stMain"] .st-key-f_actualizar button{min-height:40px !important;border:1px solid #d6e0da !important;border-radius:10px !important;background:#fff !important;
  color:#34443b !important;box-shadow:none !important}
[data-testid="stMain"] .st-key-f_actualizar button p{font-size:.84rem !important;font-weight:600 !important;white-space:nowrap}
@media(min-width:641px){
  [data-testid="stMain"] [data-testid="stHorizontalBlock"]:has(.st-key-f_actualizar)>[data-testid="stColumn"]:first-child{flex:1 1 0 !important;width:auto !important;min-width:0 !important}
  [data-testid="stMain"] [data-testid="stHorizontalBlock"]:has(.st-key-f_actualizar)>[data-testid="stColumn"]:last-child{flex:0 0 172px !important;width:172px !important;
    min-width:172px !important}}
[data-testid="stMain"] .st-key-f_actualizar button:hover{border-color:#12684a !important;background:#fff !important;color:#12684a !important}
[data-testid="stMain"] .st-key-f_actualizar button:focus-visible{outline:2px solid #12684a !important;outline-offset:2px}
/* etiquetas de los campos: pequeñas, en versalitas y gris */
[data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no,[class*="st-key-ff_mercado_"],[class*="st-key-ff_l5_"],
  [class*="st-key-ff_l_"]) [data-testid="stWidgetLabel"] p{margin:0 0 2px !important;font-size:.7rem !important;font-weight:600 !important;letter-spacing:.07em;
  text-transform:uppercase;color:#5c6c63 !important}
/* selector de equipos: su panel queda por encima de lo que sigue (cada bloque de la página tiene su propia capa por la animación de entrada) */
[data-testid="stMain"] .st-key-ff_selector{position:relative;z-index:60 !important}
/* radios de esta página: sin el circulito; el input oculto de cada opción queda dentro de su opción (en móvil no ensancha la página) */
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel,.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no)
  [data-testid="stRadioOption"]>div>div:not([data-testid="stMarkdownContainer"]){display:none !important}
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel,.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no)
  :is([role="radiogroup"],[data-testid="stRadioOption"]){position:relative !important}
/* lo elegido en pestañas y botones lleva el degradado del panel lateral (azul noche con brillo índigo, marca.py) */
[data-testid="stMain"]{--flx-deg:linear-gradient(135deg,#14103F 0%,#241C66 52%,#4F46E5 100%);--flx-noche:#14103F}
/* categorías (Goles, Resultado, Tiempos…): pestañas de texto con una raya en degradado bajo la elegida. Al elegir otra, la raya se desliza
   hasta ella (posicionamiento por ancla; en navegadores sin él, crece desde el centro de la nueva) y el texto cambia de color con suavidad.
   La elegida se remarca con un trazo y no con otro peso de letra: así las pestañas no se mueven al cambiar */
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"]{display:flex !important;flex-wrap:wrap !important;gap:0 28px !important;
  width:100% !important;padding:0 !important;border:0 !important;border-bottom:1px solid #e1e8e4 !important;border-radius:0 !important;background:none !important;
  box-shadow:none !important}
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"] label{margin:0 0 -1px !important;padding:11px 0 12px !important;border:0 !important;
  border-bottom:2px solid transparent !important;border-radius:0 !important;background:var(--flx-deg) center bottom/0% 3px no-repeat border-box !important;
  box-shadow:none !important;transform:none !important;animation:none !important;transition:background-size .45s cubic-bezier(.22,1,.36,1) !important}
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"] label p{font-size:.93rem !important;font-weight:500 !important;
  color:#5c6c63 !important;white-space:nowrap;-webkit-text-stroke:.35px transparent;transition:color .3s ease,-webkit-text-stroke-color .3s ease}
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"] label:hover p{color:#14241c !important}
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"] label:has(input:checked){
  background:var(--flx-deg) center bottom/100% 3px no-repeat border-box !important}   /* el fondo entero: pulido.py le quita la imagen a la elegida */
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"] label:has(input:checked) p{color:var(--flx-noche) !important;
  -webkit-text-stroke-color:var(--flx-noche)}
@supports (anchor-name:--a) and (position-anchor:--a){
  [data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"] label:has(input:checked){background:transparent !important;
    anchor-name:--flx-pestana}
  [data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"]::after{content:"";position:absolute;z-index:1;
    position-anchor:--flx-pestana;left:anchor(left);right:anchor(right);bottom:anchor(bottom);height:3px;border-radius:3px 3px 0 0;background:var(--flx-deg);
    box-shadow:0 3px 12px -3px rgba(79,70,229,.6);pointer-events:none;
    transition:left .5s cubic-bezier(.22,1,.36,1),right .5s cubic-bezier(.22,1,.36,1)}
}
/* partidos, sede y apuesta: control segmentado gris; el elegido con el degradado y el texto blanco */
[data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"]{display:inline-flex !important;flex-wrap:wrap !important;
  gap:2px !important;width:fit-content !important;max-width:100%;padding:3px !important;border:0 !important;border-radius:10px !important;background:#edf1ee !important;
  box-shadow:none !important}
[data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"] label{margin:0 !important;padding:7px 16px !important;
  border:0 !important;border-radius:8px !important;background:transparent !important;box-shadow:none !important;transform:none !important;animation:none !important;
  transition:box-shadow .2s ease}
[data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"] label p{font-size:.86rem !important;
  font-weight:500 !important;color:#5c6c63 !important;white-space:nowrap}
[data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"] label:hover p{color:#14241c !important}
[data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"] label:has(input:checked){background:var(--flx-deg) !important;
  box-shadow:0 6px 14px -7px rgba(20,16,63,.6),inset 0 1px 0 rgba(255,255,255,.14) !important}
[data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"] label:has(input:checked) p{color:#fff !important;
  font-weight:600 !important}
[data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel,.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no)
  [role="radiogroup"] label:has(input:focus-visible){outline:2px solid #4F46E5 !important;outline-offset:2px}
/* mercado y línea: campos blancos con borde fino; al enfocarlos, el borde verde (y sin el contorno general dentro del campo) */
[data-testid="stMain"] [class*="st-key-ff_mercado_"] :is(.react-aria-ComboBox>[role="group"],[data-baseweb="select"]>div),
[data-testid="stMain"] :is([class*="st-key-ff_l5_"],[class*="st-key-ff_l_"]) [data-testid="stNumberInputContainer"]{min-height:46px;border:1px solid #dfe7e2 !important;
  border-radius:10px !important;background:#fff !important;box-shadow:none !important}
[data-testid="stMain"] [class*="st-key-ff_mercado_"] :is(.react-aria-ComboBox>[role="group"],[data-baseweb="select"]>div):hover,
[data-testid="stMain"] :is([class*="st-key-ff_l5_"],[class*="st-key-ff_l_"]) [data-testid="stNumberInputContainer"]:hover{border-color:#b9c9c0 !important}
[data-testid="stMain"] [class*="st-key-ff_mercado_"] :is(.react-aria-ComboBox>[role="group"],[data-baseweb="select"]>div):focus-within,
[data-testid="stMain"] :is([class*="st-key-ff_l5_"],[class*="st-key-ff_l_"]) [data-testid="stNumberInputContainer"]:focus-within{border-color:#12684a !important;
  box-shadow:0 0 0 3px rgba(18,104,74,.12) !important}
[data-testid="stMain"] :is([class*="st-key-ff_mercado_"],[class*="st-key-ff_l5_"],[class*="st-key-ff_l_"]) :is(input,button){outline:none !important}
[data-testid="stMain"] [class*="st-key-ff_mercado_"] input{padding-left:14px !important;background:transparent !important;font-size:.93rem !important;font-weight:500;
  color:#14241c !important;cursor:pointer}
[data-testid="stMain"] [class*="st-key-ff_mercado_"] .react-aria-ComboBox button{padding:0 12px !important;background:transparent !important;color:#8a968f !important}
[data-testid="stMain"] [class*="st-key-ff_mercado_"] .react-aria-ComboBox button:hover{color:#14241c !important}
[data-testid="stMain"] [class*="st-key-ff_mercado_"] [data-baseweb="select"] *{font-size:.93rem;color:#14241c}
/* lista del mercado (va fuera de la página, por eso no lleva stMain): panel blanco con borde fino. Al bajar con las flechas (o pasar el
   ratón) la opción activa se pinta de verde claro con una raya verde a la izquierda; la elegida va en verde con una marca a la derecha */
html body [data-testid="stSelectboxVirtualDropdown"]{background:#fff !important;background-color:#fff !important;border:1px solid #dfe7e2 !important;border-radius:12px !important;
  box-shadow:0 18px 38px -16px rgba(20,36,28,.3),0 2px 6px rgba(20,36,28,.06) !important}
html body [data-testid="stSelectboxVirtualDropdown"] [role="listbox"]{padding:4px !important}
html body [data-testid="stSelectboxVirtualDropdown"] [role="option"]{margin:1px 0;padding:0 36px 0 6px !important;border:0 !important;border-radius:8px;box-shadow:none !important;cursor:pointer;
  transition:background-color .12s ease}
html body [data-testid="stSelectboxVirtualDropdown"] [role="option"] [data-item-hl]{font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif !important;font-size:.9rem !important;font-weight:500 !important;
  color:#34443b !important}
html body [data-testid="stSelectboxVirtualDropdown"] [role="option"]:is([data-hovered="true"],:hover){background:#f3f6f4 !important;background-color:#f3f6f4 !important}
html body [data-testid="stSelectboxVirtualDropdown"] [role="option"][data-focused="true"]{background:#e4f0e9 !important;background-color:#e4f0e9 !important;box-shadow:inset 3px 0 0 #12684a !important}
html body [data-testid="stSelectboxVirtualDropdown"] [role="option"][data-focused="true"] [data-item-hl]{color:#14241c !important}
html body [data-testid="stSelectboxVirtualDropdown"] [role="option"][data-selected="true"],html body [data-testid="stSelectboxVirtualDropdown"] [role="option"][data-selected="true"] [data-item-hl]{font-weight:600 !important;color:#12684a !important}
html body [data-testid="stSelectboxVirtualDropdown"] [role="option"][data-selected="true"]::after{content:"";position:absolute;top:50%;right:16px;width:5px;height:10px;margin-top:-7px;
  border-right:2px solid #12684a;border-bottom:2px solid #12684a;transform:rotate(45deg)}
[data-testid="stMain"] :is([class*="st-key-ff_l5_"],[class*="st-key-ff_l_"]) [data-testid="stNumberInputField"]{padding-left:14px !important;background:transparent !important;
  font-size:.95rem !important;font-weight:600;color:#14241c !important;font-variant-numeric:tabular-nums}
[data-testid="stMain"] :is([class*="st-key-ff_l5_"],[class*="st-key-ff_l_"]) :is([data-testid="stNumberInputStepDown"],[data-testid="stNumberInputStepUp"]){
  margin:6px 3px;border-radius:7px !important;background:transparent !important;color:#5c6c63 !important}
[data-testid="stMain"] :is([class*="st-key-ff_l5_"],[class*="st-key-ff_l_"]) :is([data-testid="stNumberInputStepDown"],[data-testid="stNumberInputStepUp"]):hover{
  background:#edf1ee !important;color:#14241c !important}
@media(max-width:640px){.flx-tit{font-size:1.55rem}
  [data-testid="stMain"] :is(.st-key-ff_grupo_mercado,.st-key-ff_grupo_mercado_sel) [role="radiogroup"]{flex-wrap:nowrap !important;gap:0 22px !important;overflow-x:auto;
    scrollbar-width:none}
  [data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"]{display:flex !important;width:100% !important}
  [data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no),
  [data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [data-testid="stRadio"]{width:100% !important}
  [data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"]>div{flex:1 1 auto}
  [data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"] label{display:flex !important;width:100%;
    justify-content:center;padding:8px 12px !important}
  [data-testid="stMain"] :is(.st-key-ff_ventana,[class*="st-key-ff_sede_"],.st-key-ff_lado,.st-key-ff_si_no) [role="radiogroup"] label>div{justify-content:center}}
"""


def _url_escudo(e):
    """URL del escudo apta para meterla en CSS; None si no es segura."""
    url = str((e or {}).get("logo", ""))
    ok = url.startswith("https://") or url.startswith("data:image/svg+xml;base64,")
    return url if ok and not any(c in url for c in "\"'()<> ") else None


# ---------------------------------------------------------------------------
# Selector de equipos: un componente propio (st.components.v2) con los dos campos, «Equipo local» y «Equipo visitante». Todo el filtrado
# se hace en el navegador: los resultados cambian con cada letra, sin esperar al servidor.
#   · Busca por el nombre de la tabla, por el completo de ESPN o FotMob («Man United» -> «Manchester United»), por la abreviatura, por el
#     nombre en español de algunos clubes («Estrella Roja», «Bayern Múnich») y por la liga o el país («chile»). Sin tildes y aceptando
#     alguna letra mal puesta («barcelna»).
#   · Cada fila dice de qué liga es el equipo: así se distinguen «Liverpool» (Inglaterra) y «Liverpool» (Uruguay).
#   · Teclado: ↑ ↓ para moverse, Enter para elegir, Esc para cerrar. Elegir como local al que ya es visitante los intercambia.
# ---------------------------------------------------------------------------
_PREFIJOS_LOGO = (("e:", "https://a.espncdn.com/i/teamlogos/soccer/500/"), ("f:", football_espn.ESCUDO_FOTMOB.split("{")[0]),
                  ("b:", "https://flagcdn.com/w160/"))

# Nombres en español (o apodos) de clubes conocidos, para el buscador: nombre normalizado del equipo (o uno de sus alias) -> otros nombres
_ALIAS_ES = {
    "bayern munich": "Bayern Múnich", "napoli": "Nápoles", "marseille": "Olympique de Marsella", "lyon": "Olympique de Lyon",
    "paris sg": "PSG Paris Saint-Germain", "paris saint germain": "PSG", "ath madrid": "Atlético de Madrid Atleti",
    "atletico madrid": "Atlético de Madrid Atleti", "ath bilbao": "Athletic de Bilbao", "athletic club": "Athletic de Bilbao",
    "sp lisbon": "Sporting de Lisboa", "sporting cp": "Sporting de Lisboa", "porto": "Oporto", "fc porto": "Oporto",
    "benfica": "Benfica de Lisboa", "inter": "Inter de Milán", "internazionale": "Inter de Milán", "milan": "Milán", "ac milan": "Milán",
    "juventus": "Juve", "tottenham": "Spurs", "tottenham hotspur": "Spurs", "wolves": "Wolverhampton", "mgladbach": "Gladbach",
    "borussia monchengladbach": "Gladbach", "crvena zvezda": "Estrella Roja de Belgrado", "fk crvena zvezda": "Estrella Roja de Belgrado",
    "red star belgrade": "Estrella Roja de Belgrado", "partizan beograd": "Partizán de Belgrado", "partizan": "Partizán de Belgrado",
    "sparta prague": "Sparta de Praga", "slavia prague": "Slavia de Praga", "dynamo kyiv": "Dinamo de Kiev",
    "shakhtar donetsk": "Shajtar Donetsk", "zenit": "Zenit de San Petersburgo", "zenit st petersburg": "Zenit de San Petersburgo",
    "spartak moscow": "Spartak de Moscú", "cska moscow": "CSKA de Moscú", "dinamo zagreb": "Dinamo de Zagreb", "hajduk split": "Hajduk",
    "al ahly sc": "Al Ahly de El Cairo", "al ahly": "Al Ahly de El Cairo", "zamalek": "Zamalek de El Cairo", "zamalek sc": "Zamalek de El Cairo",
    "celtic": "Celtic de Glasgow", "rangers": "Rangers de Glasgow", "ajax": "Ajax de Ámsterdam", "psv eindhoven": "PSV",
}
_INGLES_DE = {es: en for en, (es, _iso, _cod) in selecciones.PAISES.items()}   # selecciones: también se encuentran por su nombre en inglés


def _liga_visible(e):
    return "Selecciones nacionales" if e["_nacional"] else sin_emoji(e["_u"])


# país (como va entre paréntesis en el nombre de las ligas) -> código de su bandera en flagcdn
_ISO_PAIS = {es: iso for es, iso, _cod in selecciones.PAISES.values()}
_ISO_PAIS.update({"EE.UU.": "us", "Rep. Checa": "cz", "Emiratos Árabes": "ae", "Rumania": "ro"})


def _bandera_liga(liga):
    """La bandera de una liga en el selector de equipos (código de flagcdn), sacada del país de su nombre: «La Liga (España)» -> «es»,
    «Championship (Inglaterra, 2ª)» -> «gb-eng», «Liga Argentina» -> «ar»; «mundo» para las selecciones y "" si no se sabe."""
    if liga == "Selecciones nacionales":
        return "mundo"
    m = re.search(r"\(([^,)]+)", liga)
    if m and m.group(1).strip() in _ISO_PAIS:
        return _ISO_PAIS[m.group(1).strip()]
    return next((iso for pais, iso in _ISO_PAIS.items() if re.search(r"\b" + re.escape(pais) + r"\b", liga)), "")


def _logo_compacto(e):
    """El escudo en corto para el selector («e:359.png» = ESPN, «f:…» = FotMob, «b:es.png» = bandera; "" = iniciales): la lista tiene más
    de mil equipos y así pesa la mitad."""
    url = _url_escudo(e) or ""
    if url.startswith("data:"):
        return ""
    for corto, largo in _PREFIJOS_LOGO:
        if url.startswith(largo):
            return corto + url[len(largo):]
    return url


def _alias_busqueda(e):
    """Los otros nombres por los que se puede buscar un equipo, separados por «|»."""
    n = _n(e["nombre"])
    otros = [*(e.get("alias") or []), ALIAS.get(n, ""), _INGLES_DE.get(e["nombre"], "") if e["_nacional"] else "", e.get("abbr") or ""]
    otros += [_ALIAS_ES[x] for x in dict.fromkeys([n, *(_n(a) for a in otros if a)]) if x in _ALIAS_ES]
    return "|".join(dict.fromkeys(x for x in otros if x and _n(x) != n))


def _elegido_selector(evento):
    """Callback del selector: el equipo elegido pasa a ser el local (fe_a) o el visitante (fe_b; "" = sin visitante)."""
    ss = st.session_state
    v = (ss.get("ff_selector") or {}).get(evento)
    if v is None:
        return
    v = str(v) or None
    if evento == "visita":
        ss["fe_b"] = v
    elif v:
        if v == ss.get("fe_b"):   # el visitante pasa a local: se intercambian
            ss["fe_b"] = ss.get("fe_a")
        ss["fe_a"] = v


def _intercambiar_selector():
    ss = st.session_state
    if ss.get("fe_b"):
        ss["fe_a"], ss["fe_b"] = ss["fe_b"], ss["fe_a"]


def _nada():
    """Callback vacío: el evento solo pide volver a dibujar la página (p. ej. para traer las ligas que terminaron de cargar)."""


_CSS_SELECTOR = r"""
.tp{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);column-gap:12px;align-items:end;
  font-family:'Plus Jakarta Sans','Inter',system-ui,-apple-system,'Segoe UI',sans-serif;color:#14241c;-webkit-font-smoothing:antialiased}
.tp *{box-sizing:border-box}
.tp-col{position:relative;min-width:0}
.tp-rot{margin:0 0 6px;font-size:.7rem;font-weight:600;line-height:1.3;letter-spacing:.07em;text-transform:uppercase;color:#5c6c63}
.tp-btn{all:unset;box-sizing:border-box;display:flex;align-items:center;gap:12px;width:100%;min-height:58px;padding:9px 14px;
  border:1px solid #dfe7e2;border-radius:10px;background:#fff;cursor:pointer;transition:border-color .15s,box-shadow .15s}
.tp-btn:hover{border-color:#b9c9c0}
.tp-btn:focus-visible{outline:2px solid #12684a;outline-offset:2px}
.tp-col.abierto .tp-btn{border-color:#12684a;box-shadow:0 0 0 3px rgba(18,104,74,.12)}
.tp-esc,.tp-esc-f{display:grid;place-items:center;overflow:hidden}
.tp-esc{flex:0 0 34px;width:34px;height:34px}
.tp-esc-f{flex:0 0 26px;width:26px;height:26px}
.tp-esc img,.tp-esc-f img{width:100%;height:100%;object-fit:contain}
.tp .ini{border-radius:50%;background:#edf1ee;color:#34443b;font-size:.66rem;font-weight:700;letter-spacing:.02em}
.tp-esc.ini{font-size:.76rem}
.tp-esc.vacio{border:1px dashed #c9d5ce;border-radius:50%;color:#8a968f}
.tp-tx{flex:1 1 auto;min-width:0;display:flex;flex-direction:column;gap:1px}
.tp-nom,.tp-lg{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.tp-btn .tp-nom{font-size:.98rem;font-weight:600;line-height:1.3}
.tp-btn .tp-lg{font-size:.76rem;line-height:1.3;color:#8a968f}
.tp-btn.vacio .tp-nom{font-weight:500;color:#5c6c63}
.tp-flecha{flex:0 0 18px;width:18px;height:18px;color:#8a968f;transition:transform .15s}
.tp-col.abierto>.tp-btn .tp-flecha,.tp-liga[aria-expanded="true"] .tp-flecha{transform:rotate(180deg)}
.tp-cambiar{all:unset;box-sizing:border-box;display:grid;place-items:center;width:36px;height:36px;margin-bottom:11px;border:1px solid #dfe7e2;
  border-radius:50%;background:#fff;color:#5c6c63;cursor:pointer;transition:border-color .15s,color .15s}
.tp-cambiar:hover{border-color:#12684a;color:#12684a}
.tp-cambiar:focus-visible{outline:2px solid #12684a;outline-offset:2px}
.tp-cambiar[hidden]{display:grid;visibility:hidden}
.tp-cambiar svg{width:16px;height:16px}
.tp-panel{position:absolute;z-index:1000;top:calc(100% + 6px);left:0;right:0;min-width:300px;padding:10px;border:1px solid #e1e8e4;
  border-radius:12px;background:#fff;box-shadow:0 18px 40px -12px rgba(20,36,28,.24),0 2px 6px rgba(20,36,28,.06)}
.tp-panel[hidden]{display:none}
/* el panel y la lista de ligas se abren con un leve deslizamiento */
@keyframes tp-abre{from{opacity:0;transform:translateY(-4px) scale(.985)}to{opacity:1;transform:none}}
.tp-panel{transform-origin:top center;animation:tp-abre .18s cubic-bezier(.22,1,.36,1)}
.tp-filtros{display:flex;gap:8px}
.tp-buscar{flex:1 1 auto;min-width:0;display:flex;align-items:center;gap:8px;height:40px;padding:0 8px 0 11px;border:1px solid #e1e8e4;
  border-radius:9px;background:#f6f8f7;cursor:text;transition:border-color .15s,background .15s,box-shadow .15s}
.tp-buscar:focus-within{border-color:#12684a;background:#fff;box-shadow:0 0 0 3px rgba(18,104,74,.10)}
.tp-buscar>svg{flex:0 0 16px;width:16px;height:16px;color:#8a968f}
.tp-buscar input{all:unset;flex:1 1 auto;min-width:0;font-size:.92rem;line-height:1.4;color:#14241c}
.tp-buscar input::placeholder{color:#8a968f;opacity:1}
.tp-borrar{all:unset;display:grid;place-items:center;flex:0 0 24px;width:24px;height:24px;border-radius:50%;color:#5c6c63;cursor:pointer}
.tp-borrar[hidden]{display:none}
.tp-borrar:hover{background:#e7ece9;color:#14241c}
.tp-borrar svg{width:14px;height:14px}
.tp-ligas{position:relative;display:flex;flex:0 1 auto;min-width:0;max-width:46%}
.tp-liga{all:unset;box-sizing:border-box;flex:1 1 auto;min-width:0;display:flex;align-items:center;gap:8px;height:40px;padding:0 9px 0 10px;
  border:1px solid #e1e8e4;border-radius:9px;background:#fff;font-size:.84rem;line-height:1.2;color:#34443b;cursor:pointer;
  transition:border-color .15s,box-shadow .15s}
.tp-liga:hover{border-color:#b9c9c0}
.tp-liga:focus-visible,.tp-liga[aria-expanded="true"]{outline:none;border-color:#12684a;box-shadow:0 0 0 3px rgba(18,104,74,.10)}
.tp-liga-tx{flex:1 1 auto;min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.tp-liga .tp-flecha{flex:0 0 16px;width:16px;height:16px}
/* bandera de cada liga (flagcdn) o un ícono para «Todas las ligas» y las selecciones */
.tp-bd{flex:0 0 20px;display:grid;place-items:center;width:20px;height:15px;overflow:hidden;border-radius:3px;background:#edf1ee;
  box-shadow:0 0 0 1px rgba(20,36,28,.12)}
.tp-bd img{width:100%;height:100%;object-fit:cover}
.tp-bd.ic{height:18px;border-radius:0;background:none;box-shadow:none;color:#5c6c63}
.tp-bd.ic svg{width:18px;height:18px}
/* la de Suiza es cuadrada: en el recuadro de 4:3 se recortaba y la cruz se deformaba */
.tp-bd.cuad{flex-basis:15px;width:15px;margin:0 2.5px}
.tp-ligas-lista{position:absolute;z-index:5;top:calc(100% + 6px);right:0;width:max(100%,290px);max-height:min(340px,50vh);padding:5px;overflow-y:auto;
  overscroll-behavior:contain;border:1px solid #e1e8e4;border-radius:12px;background:#fff;outline:none;transform-origin:top right;
  box-shadow:0 18px 40px -12px rgba(20,36,28,.28),0 2px 6px rgba(20,36,28,.06);scrollbar-width:thin;scrollbar-color:#cfd9d3 transparent;
  animation:tp-abre .16s cubic-bezier(.22,1,.36,1)}
.tp-ligas-lista[hidden]{display:none}
.tp-lop{display:flex;align-items:center;gap:10px;min-height:36px;padding:6px 9px;border-radius:8px;font-size:.86rem;line-height:1.3;color:#34443b;
  cursor:pointer}
.tp-lop.activo{background:#f2f5f3}
.tp-lop.sel{font-weight:600;color:#12684a}
.tp-lop-tx{flex:1 1 auto;min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.tp-lop-n{flex:0 0 auto;font-size:.74rem;color:#8a968f;font-variant-numeric:tabular-nums}
.tp-lop .tp-ok{flex:0 0 16px;width:16px;height:16px}
.tp-lop-sep{height:1px;margin:4px 8px;background:#edf1ee}
@media (prefers-reduced-motion:reduce){.tp-panel,.tp-ligas-lista{animation:none}}
.tp-meta{display:flex;justify-content:space-between;gap:10px;margin:9px 4px 3px;font-size:.74rem;line-height:1.4;color:#8a968f}
.tp-meta .carga{color:#a37a34}
.tp-lista{max-height:min(360px,52vh);margin:0 -4px;padding:0 4px;overflow-y:auto;overscroll-behavior:contain;scrollbar-width:thin;
  scrollbar-color:#cfd9d3 transparent}
.tp-cab{position:sticky;top:0;z-index:1;padding:10px 8px 5px;background:#fff;font-size:.66rem;font-weight:700;letter-spacing:.08em;
  text-transform:uppercase;color:#8a968f}
.tp-cab{display:flex;align-items:center;gap:7px}
.tp-cab .tp-bd{flex-basis:16px;width:16px;height:12px;border-radius:2px}
.tp-cab .tp-bd.ic{height:15px}
.tp-cab .tp-bd.ic svg{width:15px;height:15px}
.tp-cab .tp-bd.cuad{flex-basis:12px;width:12px;margin:0 2px}
.tp-fila{display:flex;align-items:center;gap:11px;min-height:42px;padding:6px 8px;border-radius:8px;cursor:pointer}
.tp-fila.activo{background:#f2f5f3}
.tp-fila .tp-nom{font-size:.9rem;font-weight:500;line-height:1.35;color:#14241c}
.tp-fila .tp-lg{font-size:.74rem;line-height:1.35;color:#8a968f}
.tp-fila mark{background:none;color:inherit;font-weight:700}
.tp-fila.sel .tp-nom{font-weight:600}
.tp-ok{flex:0 0 18px;width:18px;height:18px;color:#12684a}
.tp-nota{flex:0 0 auto;font-size:.72rem;color:#8a968f}
.tp-quitar .tp-nom{color:#b42318}
.tp-quitar .tp-esc-f{color:#b42318}
.tp-quitar .tp-esc-f svg{width:18px;height:18px}
.tp-vacio{padding:26px 12px;text-align:center;font-size:.86rem;line-height:1.5;color:#5c6c63}
.tp-vacio b{display:block;margin-bottom:3px;font-weight:600;color:#14241c}
.tp-pie{display:flex;gap:14px;margin:8px 4px 0;padding-top:8px;border-top:1px solid #edf1ee;font-size:.7rem;color:#8a968f}
.tp-pie kbd{display:inline-block;min-width:18px;margin-right:4px;padding:0 4px;border:1px solid #e1e8e4;border-radius:4px;background:#f6f8f7;
  font:inherit;font-size:.68rem;line-height:16px;text-align:center;color:#5c6c63}
@media (hover:none){.tp-pie{display:none}}
@media (max-width:640px){
  .tp{grid-template-columns:minmax(0,1fr);row-gap:10px}
  .tp-cambiar{justify-self:end;width:32px;height:32px;margin:-2px 2px -6px}
  .tp-cambiar[hidden]{display:none}
  .tp-panel{min-width:0}
  .tp-ligas{max-width:52%}
  .tp-ligas-lista{width:min(290px,calc(100vw - 56px))}
  .tp-pie{display:none}
}
"""

_JS_SELECTOR = r"""
const ESPN = "https://a.espncdn.com/combiner/i?img=/i/teamlogos/soccer/500/";
const ESPN_DIRECTO = "https://a.espncdn.com/i/teamlogos/soccer/500/";
const FOTMOB = "https://images.fotmob.com/image_resources/logo/teamlogo/";
const BANDERA = "https://flagcdn.com/w80/";
const BANDERA_CHICA = "https://flagcdn.com/w40/";
const CUADRADAS = new Set(["ch", "va"]);   // banderas cuadradas (Suiza, Vaticano): se muestran enteras, sin recortar   // las de las ligas: 20 px de ancho (40 para pantallas nítidas)
const LETRAS = {"ø": "o", "ł": "l", "đ": "d", "ð": "d", "ı": "i", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th", "ə": "e"};
const SOBRAN = new Set(["fc", "cf", "sc", "ac", "afc", "cd", "ca", "club", "de", "the", "fk", "nk", "sk", "if", "bk", "sv"]);
const MAX_RESULTADOS = 80;
const SVG = (d, extra) => `<svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true" ${extra || ""}>${d}</svg>`;
const ICONO = {
  flecha: SVG('<path d="M5.3 7.3a1 1 0 0 1 1.4 0L10 10.6l3.3-3.3a1 1 0 1 1 1.4 1.4l-4 4a1 1 0 0 1-1.4 0l-4-4a1 1 0 0 1 0-1.4z"/>', 'class="tp-flecha"'),
  lupa: SVG('<path fill-rule="evenodd" d="M8.5 3a5.5 5.5 0 1 0 3.4 9.8l3.4 3.4a1 1 0 0 0 1.4-1.4l-3.4-3.4A5.5 5.5 0 0 0 8.5 3zM5 8.5a3.5 3.5 0 1 1 7 0 3.5 3.5 0 0 1-7 0z"/>'),
  cruz: SVG('<path d="M5.3 5.3a1 1 0 0 1 1.4 0L10 8.6l3.3-3.3a1 1 0 1 1 1.4 1.4L11.4 10l3.3 3.3a1 1 0 0 1-1.4 1.4L10 11.4l-3.3 3.3a1 1 0 0 1-1.4-1.4L8.6 10 5.3 6.7a1 1 0 0 1 0-1.4z"/>'),
  ok: SVG('<path fill-rule="evenodd" d="M16.7 5.3a1 1 0 0 1 0 1.4l-8 8a1 1 0 0 1-1.4 0l-4-4a1 1 0 1 1 1.4-1.4L8 12.6l7.3-7.3a1 1 0 0 1 1.4 0z"/>', 'class="tp-ok"'),
  cambiar: SVG('<path d="M13.3 2.3a1 1 0 0 1 1.4 0l3 3a1 1 0 0 1 0 1.4l-3 3a1 1 0 1 1-1.4-1.4L14.6 7H6a1 1 0 0 1 0-2h8.6l-1.3-1.3a1 1 0 0 1 0-1.4zM6.7 10.3a1 1 0 0 1 0 1.4L5.4 13H14a1 1 0 1 1 0 2H5.4l1.3 1.3a1 1 0 1 1-1.4 1.4l-3-3a1 1 0 0 1 0-1.4l3-3a1 1 0 0 1 1.4 0z"/>'),
  mas: SVG('<path d="M10 4a1 1 0 0 1 1 1v4h4a1 1 0 1 1 0 2h-4v4a1 1 0 1 1-2 0v-4H5a1 1 0 1 1 0-2h4V5a1 1 0 0 1 1-1z"/>'),
  mundo: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="10" cy="10" r="7.25"/><path d="M2.75 10h14.5M10 2.75c1.9 2 2.85 4.42 2.85 7.25S11.9 15.25 10 17.25C8.1 15.25 7.15 12.83 7.15 10S8.1 4.75 10 2.75z"/></svg>',
  capas: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M10 2.75 2.75 6.5 10 10.25l7.25-3.75L10 2.75z"/><path d="m2.75 10 7.25 3.75L17.25 10"/><path d="m2.75 13.5 7.25 3.75 7.25-3.75"/></svg>',
};

function letra(ch) {
  const c0 = ch.toLowerCase();
  if ((c0 >= "a" && c0 <= "z") || (c0 >= "0" && c0 <= "9")) return c0;
  const c = (LETRAS[c0] || c0).normalize("NFD").replace(/[̀-ͯ]/g, "");
  return /^[a-z0-9]+$/.test(c) ? c : " ";
}

// el texto normalizado (minúsculas, sin tildes ni signos) y, por cada letra suya, la posición de la letra original
function conMapa(s) {
  const orig = Array.from(String(s || ""));
  let n = "";
  const mapa = [];
  orig.forEach((ch, i) => { for (const x of letra(ch)) { n += x; mapa.push(i); } });
  return { n, mapa, orig };
}
const norm = (s) => conMapa(s).n.replace(/\s+/g, " ").trim();
const palabras = (s) => norm(s).split(" ").filter(Boolean);

// ¿a y b se parecen con como mucho `max` letras de diferencia (cambiadas, de más o de menos)?
function casi(a, b, max) {
  if (Math.abs(a.length - b.length) > max) return false;
  let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const cur = [i];
    let menor = i;
    for (let j = 1; j <= b.length; j++) {
      cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      if (cur[j] < menor) menor = cur[j];
    }
    if (menor > max) return false;
    prev = cur;
  }
  return prev[b.length] <= max;
}

function puntosEn(t, lista, igual, empieza, contiene) {
  let mejor = 0;
  for (const w of lista) {
    const p = w === t ? igual : w.startsWith(t) ? empieza : (t.length >= 3 && w.includes(t)) ? contiene : 0;
    if (p > mejor) mejor = p;
  }
  return mejor;
}

// cuánto se parece un equipo a lo buscado (0 = no sale). El nombre y sus otros nombres (alias) pesan igual: a igual puntaje gana la
// liga que va antes en la lista (las grandes). La liga o el país solo cuentan con la palabra exacta («chile», «inglaterra»).
// `aprox` = aceptar palabras con alguna letra distinta (solo se usa si lo exacto no encontró nada).
function puntuar(eq, tokens, frase, aprox) {
  let total = 0;
  eq.porNombre = true;   // ¿todo lo buscado está en el nombre? (desempata: «real» -> Real Madrid antes que Betis, que es «Real Betis»)
  for (const t of tokens) {
    const pn = puntosEn(t, eq.nw, 10, 8, 4), pa = puntosEn(t, eq.aw, 10, 8, 3);
    let p = Math.max(pn, pa);
    if (pn < p) eq.porNombre = false;
    if (!p && eq.lw.includes(t)) p = 3;
    if (!p && aprox && t.length >= 4) {
      const max = t.length >= 7 ? 2 : 1;
      for (const w of eq.todas) {
        if (w.length >= 3 && (casi(t, w, max) || (w.length > t.length && casi(t, w.slice(0, t.length), max)))) { p = 2; break; }
      }
    }
    if (!p) return 0;
    total += p;
  }
  if (eq.nn === frase || eq.an.includes(frase)) total += 12;
  else if (eq.nn.startsWith(frase) || eq.an.some((a) => a.startsWith(frase))) total += 6;
  return total;
}

// el nombre con lo buscado en negrita (con nodos de texto: el nombre viene de fuera y no se mete como HTML)
function resaltar(nombre, tokens) {
  const { n, mapa, orig } = conMapa(nombre);
  const marca = new Array(orig.length).fill(false);
  for (const t of tokens) {
    let i = -1;
    for (let k = n.indexOf(t); k !== -1; k = n.indexOf(t, k + 1)) {
      if (k === 0 || n[k - 1] === " ") { i = k; break; }
      if (i === -1) i = k;
    }
    for (let j = i; i !== -1 && j < i + t.length; j++) marca[mapa[j]] = true;
  }
  const frag = document.createDocumentFragment();
  let buf = "", dentro = false;
  const volcar = () => {
    if (!buf) return;
    if (dentro) { const m = document.createElement("mark"); m.textContent = buf; frag.appendChild(m); }
    else frag.appendChild(document.createTextNode(buf));
    buf = "";
  };
  orig.forEach((ch, i) => { if (marca[i] !== dentro) { volcar(); dentro = marca[i]; } buf += ch; });
  volcar();
  return frag;
}

function siglas(nombre) {
  const ps = palabras(nombre).filter((w) => !SOBRAN.has(w));
  const a = ps[0] || "?";
  return (a[0] + (ps[1] ? ps[1][0] : a[1] || "")).toUpperCase();
}

function urlLogo(c) {
  if (!c) return "";
  const r = c.slice(2);
  if (c.startsWith("e:")) return ESPN + r + "&w=64&h=64";
  if (c.startsWith("f:")) return FOTMOB + r;
  if (c.startsWith("b:")) return BANDERA + r;
  return c.startsWith("https://") ? c : "";
}

function escudo(eq, clase) {
  const caja = document.createElement("span");
  caja.className = clase;
  const iniciales = () => { caja.replaceChildren(document.createTextNode(siglas(eq.nombre))); caja.classList.add("ini"); };
  const url = urlLogo(eq.logo);
  if (!url) { iniciales(); return caja; }
  const img = document.createElement("img");
  img.alt = "";
  img.loading = "lazy";
  img.decoding = "async";
  img.referrerPolicy = "no-referrer";
  img.onerror = () => {
    if (eq.logo.startsWith("e:") && !img.dataset.directo) { img.dataset.directo = "1"; img.src = ESPN_DIRECTO + eq.logo.slice(2); return; }
    iniciales();
  };
  img.src = url;
  caja.appendChild(img);
  return caja;
}

// la bandera de una liga (código de flagcdn: «es», «gb-eng»…) o un ícono: «todas» = todas las ligas; «mundo» o "" = selecciones o un país
// que no se sabe
function bandera(cod) {
  const s = document.createElement("span");
  s.className = "tp-bd";
  const icono = (svg) => { s.classList.add("ic"); s.innerHTML = svg; };
  if (cod === "todas") icono(ICONO.capas);
  else if (!cod || cod === "mundo") icono(ICONO.mundo);
  else {
    const img = document.createElement("img");
    img.alt = "";
    img.loading = "lazy";
    img.decoding = "async";
    img.referrerPolicy = "no-referrer";
    img.onerror = () => { img.remove(); icono(ICONO.mundo); };
    img.src = BANDERA_CHICA + cod + ".png";
    s.appendChild(img);
    if (CUADRADAS.has(cod)) s.classList.add("cuad");
  }
  return s;
}

function crear(raiz) {
  const S = { data: { local: null, visita: null, pendientes: [] }, equipos: [], porId: new Map(), ligas: [], firma: "",
              abierto: null, q: "", liga: "", activo: -1, items: [], refresco: 0, enviar: () => {},
              banderas: [], ligasAbierta: false, ligasVis: [], ligaItems: [], ligaActiva: -1, cuentaLiga: new Map(), tecleo: "", tecleoT: 0 };
  const caja = document.createElement("div");
  caja.className = "tp";
  caja.innerHTML = `
    <div class="tp-col" data-lado="local">
      <div class="tp-rot" id="tp-rot-local">Equipo local</div>
      <button type="button" class="tp-btn" aria-haspopup="listbox" aria-expanded="false" aria-describedby="tp-rot-local"></button>
    </div>
    <button type="button" class="tp-cambiar" title="Intercambiar local y visitante" aria-label="Intercambiar local y visitante" hidden>${ICONO.cambiar}</button>
    <div class="tp-col" data-lado="visita">
      <div class="tp-rot" id="tp-rot-visita">Equipo visitante</div>
      <button type="button" class="tp-btn" aria-haspopup="listbox" aria-expanded="false" aria-describedby="tp-rot-visita"></button>
    </div>
    <div class="tp-panel" hidden>
      <div class="tp-filtros">
        <label class="tp-buscar">${ICONO.lupa}<input type="text" placeholder="Buscar equipo, liga o país…" autocomplete="off"
          autocapitalize="off" spellcheck="false" aria-label="Buscar equipo" aria-controls="tp-lista" aria-autocomplete="list">
          <button type="button" class="tp-borrar" aria-label="Borrar la búsqueda" hidden>${ICONO.cruz}</button></label>
        <div class="tp-ligas">
          <button type="button" class="tp-liga" aria-haspopup="listbox" aria-expanded="false" aria-controls="tp-ligas-lista"></button>
          <div class="tp-ligas-lista" id="tp-ligas-lista" role="listbox" tabindex="-1" aria-label="Ligas" hidden></div>
        </div>
      </div>
      <div class="tp-meta" aria-live="polite"><span class="cuenta"></span><span class="carga"></span></div>
      <div class="tp-lista" id="tp-lista" role="listbox" aria-label="Equipos"></div>
      <div class="tp-pie"><span><kbd>↑</kbd><kbd>↓</kbd>moverse</span><span><kbd>Enter</kbd>elegir</span><span><kbd>Esc</kbd>cerrar</span></div>
    </div>`;
  raiz.appendChild(caja);
  const $ = (sel) => caja.querySelector(sel);
  const col = (lado) => $(`.tp-col[data-lado="${lado}"]`);
  const btn = (lado) => col(lado).querySelector(".tp-btn");
  const panel = $(".tp-panel"), input = $(".tp-buscar input"), borrar = $(".tp-borrar"), selLiga = $(".tp-liga"), lista = $(".tp-lista");
  const cambiar = $(".tp-cambiar"), listaLigas = $(".tp-ligas-lista");
  S.caja = caja;

  function preparar(equipos, ligas) {
    const firma = `${equipos.length}|${ligas.length}|${(equipos[0] || [])[0]}|${(equipos[equipos.length - 1] || [])[0]}`;
    if (firma === S.firma) return;
    S.firma = firma;
    S.ligas = ligas;
    const lw = ligas.map(palabras);
    S.equipos = equipos.map(([id, nombre, liga, logo, alias, nac]) => {
      const nn = norm(nombre), nw = nn.split(" ").filter(Boolean);
      const ao = String(alias || "").split("|").filter((a) => norm(a)), an = ao.map(norm), aw = an.join(" ").split(" ").filter(Boolean);
      return { id: String(id), nombre: String(nombre), liga, logo: String(logo || ""), nac: !!nac, nn, nw, ao, an, aw, lw: lw[liga] || [],
               todas: nw.concat(aw) };
    });
    S.porId = new Map(S.equipos.map((e) => [e.id, e]));
  }

  function candidatos(lado) {
    if (lado === "local") return S.equipos;
    const loc = S.porId.get(S.data.local);
    return S.equipos.filter((e) => e.id !== S.data.local && (!loc || e.nac === loc.nac));   // no se mezclan clubes con selecciones
  }

  function pintarBotones() {
    for (const lado of ["local", "visita"]) {
      const b = btn(lado), eq = S.porId.get(S.data[lado] || "");
      b.replaceChildren();
      const tx = document.createElement("span");
      tx.className = "tp-tx";
      const nom = document.createElement("span");
      nom.className = "tp-nom";
      if (eq) {
        b.appendChild(escudo(eq, "tp-esc"));
        nom.textContent = eq.nombre;
        const lg = document.createElement("span");
        lg.className = "tp-lg";
        lg.textContent = S.ligas[eq.liga] || "";
        tx.append(nom, lg);
      } else {
        const v = document.createElement("span");
        v.className = "tp-esc vacio";
        v.innerHTML = ICONO.mas;
        b.appendChild(v);
        nom.textContent = "Elegir un equipo para comparar";
        tx.appendChild(nom);
      }
      b.classList.toggle("vacio", !eq);
      b.setAttribute("aria-label", (lado === "local" ? "Equipo local: " : "Equipo visitante: ") + (eq ? eq.nombre : "ninguno"));
      b.appendChild(tx);
      b.insertAdjacentHTML("beforeend", ICONO.flecha);
    }
    cambiar.hidden = !S.data.visita;
  }

  // filtro de liga: un botón con la bandera de la liga elegida y una lista propia (un <select> no puede llevar banderas) con la bandera,
  // el nombre y cuántos equipos tiene cada liga. Se maneja con el teclado como un <select>: flechas, Inicio/Fin, Enter, Esc y las letras
  function llenarLigas(lado) {
    const cuenta = new Map();
    for (const e of candidatos(lado)) cuenta.set(e.liga, (cuenta.get(e.liga) || 0) + 1);
    if (S.liga !== "" && !cuenta.has(+S.liga)) S.liga = "";
    S.cuentaLiga = cuenta;
    S.ligasVis = [""].concat(S.ligas.map((_, i) => i).filter((i) => cuenta.has(i)).map(String));
    pintarLiga();
    if (S.ligasAbierta) { pintarListaLigas(); marcarLiga(Math.min(S.ligaActiva, S.ligaItems.length - 1)); }
  }

  const nombreLiga = (v) => (v === "" ? "Todas las ligas" : S.ligas[+v] || "");
  const codLiga = (v) => (v === "" ? "todas" : S.banderas[+v] || "");

  function pintarLiga() {
    const tx = document.createElement("span");
    tx.className = "tp-liga-tx";
    tx.textContent = nombreLiga(S.liga);
    selLiga.replaceChildren(bandera(codLiga(S.liga)), tx);
    selLiga.insertAdjacentHTML("beforeend", ICONO.flecha);
    selLiga.setAttribute("aria-label", "Filtrar por liga: " + nombreLiga(S.liga));
    selLiga.title = nombreLiga(S.liga);
  }

  function pintarListaLigas() {
    let total = 0;
    S.cuentaLiga.forEach((n) => { total += n; });
    const frag = document.createDocumentFragment();
    S.ligaItems = S.ligasVis.map((v, k) => {
      const o = document.createElement("div");
      const elegida = v === S.liga;
      o.className = "tp-lop" + (elegida ? " sel" : "");
      o.id = "tp-lop-" + k;
      o.dataset.v = v;
      o.setAttribute("role", "option");
      o.setAttribute("aria-selected", elegida ? "true" : "false");
      const tx = document.createElement("span");
      tx.className = "tp-lop-tx";
      tx.textContent = nombreLiga(v);
      o.append(bandera(codLiga(v)), tx);
      if (elegida) o.insertAdjacentHTML("beforeend", ICONO.ok);
      else {
        const n = document.createElement("span");
        n.className = "tp-lop-n";
        n.textContent = (v === "" ? total : S.cuentaLiga.get(+v) || 0).toLocaleString("es");
        o.appendChild(n);
      }
      frag.appendChild(o);
      if (v === "" && S.ligasVis.length > 1) {
        const sep = document.createElement("div");
        sep.className = "tp-lop-sep";
        sep.setAttribute("role", "presentation");
        frag.appendChild(sep);
      }
      return o;
    });
    listaLigas.replaceChildren(frag);
  }

  // centrar: true = la deja al medio de la lista (al abrirla); false = la trae a la vista si quedó fuera; sin nada = no desplaza
  function marcarLiga(i, centrar) {
    if (S.ligaItems[S.ligaActiva]) S.ligaItems[S.ligaActiva].classList.remove("activo");
    S.ligaActiva = i;
    const o = S.ligaItems[i];
    if (!o) { listaLigas.removeAttribute("aria-activedescendant"); return; }
    o.classList.add("activo");
    listaLigas.setAttribute("aria-activedescendant", o.id);
    if (centrar) listaLigas.scrollTop = Math.max(0, o.offsetTop - listaLigas.clientHeight / 2 + o.offsetHeight / 2);
    else if (centrar === false) o.scrollIntoView({ block: "nearest" });
  }

  function abrirLigas() {
    if (S.ligasAbierta) return;
    S.ligasAbierta = true;
    pintarListaLigas();
    listaLigas.hidden = false;
    selLiga.setAttribute("aria-expanded", "true");
    marcarLiga(Math.max(0, S.ligasVis.indexOf(S.liga)), true);
    listaLigas.focus({ preventScroll: true });
  }

  function cerrarLigas(foco) {
    if (!S.ligasAbierta) return;
    S.ligasAbierta = false;
    listaLigas.hidden = true;
    selLiga.setAttribute("aria-expanded", "false");
    if (foco) selLiga.focus({ preventScroll: true });
  }

  function elegirLiga(v) {
    cerrarLigas(false);
    if (v !== S.liga) { S.liga = v; pintarLiga(); pintarLista(false); }
    input.focus({ preventScroll: true });
  }

  function fila(clase, id) {
    const f = document.createElement("div");
    f.className = "tp-fila" + (clase ? " " + clase : "");
    f.setAttribute("role", "option");
    f.id = "tp-op-" + S.items.length;
    f.dataset.id = id;
    S.items.push(f);
    return f;
  }

  function pintarLista(conservar) {
    const lado = S.abierto;
    if (!lado) return;
    const tokens = palabras(S.q), frase = tokens.join(" ");
    let cands = candidatos(lado);
    if (S.liga !== "") cands = cands.filter((e) => e.liga === +S.liga);
    const elegido = S.data[lado];
    const frag = document.createDocumentFragment();
    const scroll = lista.scrollTop;
    S.items = [];
    let total, grupos = 0;
    if (tokens.length) {
      let r = [];
      for (const e of cands) { const p = puntuar(e, tokens, frase, false); if (p) r.push([p, e, e.porNombre]); }
      S.aprox = !r.length;
      if (S.aprox) for (const e of cands) { const p = puntuar(e, tokens, frase, true); if (p) r.push([p, e, e.porNombre]); }
      r.sort((a, b) => b[0] - a[0] || a[1].liga - b[1].liga || b[2] - a[2] || a[1].nn.localeCompare(b[1].nn));
      total = r.length;
      for (const [, e, porNombre] of r.slice(0, MAX_RESULTADOS)) frag.appendChild(filaEquipo(e, tokens, porNombre ? true : comoSeLlama(e, tokens), elegido, lado));
    } else {
      total = cands.length;
      if (lado === "visita" && S.data.visita) {
        const f = fila("tp-quitar", "");
        const ic = document.createElement("span");
        ic.className = "tp-esc-f";
        ic.innerHTML = ICONO.cruz;
        const tx = document.createElement("span");
        tx.className = "tp-tx";
        tx.innerHTML = '<span class="tp-nom">Quitar el equipo visitante</span>';
        f.append(ic, tx);
        frag.appendChild(f);
      }
      const ref = S.porId.get(S.data.local);
      const porLiga = new Map();
      for (const e of cands) { if (!porLiga.has(e.liga)) porLiga.set(e.liga, []); porLiga.get(e.liga).push(e); }
      const orden = [...porLiga.keys()].sort((a, b) => (ref ? (b === ref.liga) - (a === ref.liga) : 0) || a - b);
      grupos = orden.length;
      for (const g of orden) {
        if (S.liga === "") {
          const c = document.createElement("div");
          c.className = "tp-cab";
          c.append(bandera(S.banderas[g] || ""), document.createTextNode(S.ligas[g]));
          frag.appendChild(c);
        }
        for (const e of porLiga.get(g).sort((a, b) => a.nn.localeCompare(b.nn))) frag.appendChild(filaEquipo(e, null, false, elegido, lado));
      }
    }
    if (!S.items.length) {
      const v = document.createElement("div");
      v.className = "tp-vacio";
      const b = document.createElement("b");
      b.textContent = tokens.length ? `No hay equipos con «${S.q.trim()}».` : "No hay equipos en esta liga.";
      v.append(b, document.createTextNode(S.liga !== "" ? "Prueba con «Todas las ligas»." : "Revisa cómo se escribe o busca por la liga o el país."));
      frag.appendChild(v);
    }
    lista.replaceChildren(frag);
    const cuenta = $(".tp-meta .cuenta");
    if (tokens.length) {
      cuenta.textContent = !total ? "" : (total === 1 ? "1 equipo" : total > MAX_RESULTADOS
        ? `${total} equipos · se muestran los ${MAX_RESULTADOS} más parecidos` : `${total} equipos`) + (S.aprox ? " con un nombre parecido" : "");
    } else {
      cuenta.textContent = `${total.toLocaleString("es")} equipos` + (grupos > 1 ? ` · ${grupos} ligas` : "");
    }
    const pend = S.data.pendientes || [];
    const carga = $(".tp-meta .carga");
    carga.textContent = pend.length ? `Cargando ${pend.length === 1 ? "1 liga más" : pend.length + " ligas más"}…` : "";
    carga.title = pend.join(" · ");
    if (conservar) {
      lista.scrollTop = scroll;
      marcar(Math.min(S.activo, S.items.length - 1), false);
    } else {
      lista.scrollTop = 0;
      const i = tokens.length ? 0 : S.items.findIndex((f) => f.dataset.id === (elegido || "\u0000"));
      marcar(i, true, true);
    }
  }

  function filaEquipo(e, tokens, conLiga, elegido, lado) {
    const f = fila(e.id === elegido ? "sel" : "", e.id);
    f.appendChild(escudo(e, "tp-esc-f"));
    const tx = document.createElement("span");
    tx.className = "tp-tx";
    const nom = document.createElement("span");
    nom.className = "tp-nom";
    nom.appendChild(tokens ? resaltar(e.nombre, tokens) : document.createTextNode(e.nombre));
    tx.appendChild(nom);
    if (conLiga) {   // true = la liga; un texto = el otro nombre con que se encontró y la liga («Real Betis · La Liga (España)»)
      const lg = document.createElement("span");
      lg.className = "tp-lg";
      lg.textContent = (typeof conLiga === "string" ? conLiga + " · " : "") + (S.ligas[e.liga] || "");
      tx.appendChild(lg);
    }
    f.appendChild(tx);
    if (e.id === elegido) {
      f.setAttribute("aria-selected", "true");
      f.insertAdjacentHTML("beforeend", ICONO.ok);
    } else if (lado === "local" && e.id === S.data.visita) {
      const n = document.createElement("span");
      n.className = "tp-nota";
      n.textContent = "Es el visitante · se intercambian";
      f.appendChild(n);
    }
    return f;
  }

  // el otro nombre (alias) que contiene lo buscado, para mostrarlo bajo el nombre; true si no hay uno que valga la pena
  function comoSeLlama(e, tokens) {
    const i = e.an.findIndex((a) => a.length > 3 && tokens.every((t) => a.split(" ").some((w) => w.startsWith(t) || (t.length >= 3 && w.includes(t)))));
    return i === -1 ? true : e.ao[i];
  }

  function marcar(i, desplazar, centrar) {
    if (S.items[S.activo]) S.items[S.activo].classList.remove("activo");
    S.activo = i;
    const f = S.items[i];
    if (!f) { input.removeAttribute("aria-activedescendant"); return; }
    f.classList.add("activo");
    input.setAttribute("aria-activedescendant", f.id);
    if (desplazar) {
      if (centrar) lista.scrollTop = Math.max(0, f.offsetTop - lista.clientHeight / 2 + f.offsetHeight / 2);
      else f.scrollIntoView({ block: "nearest" });
    }
  }

  function abrir(lado, texto) {
    if (S.abierto === lado) { cerrar(true); return; }
    if (S.abierto) cerrar(false);
    S.abierto = lado;
    S.q = texto || "";
    S.liga = "";
    col(lado).appendChild(panel);
    col(lado).classList.add("abierto");
    btn(lado).setAttribute("aria-expanded", "true");
    panel.hidden = false;
    input.value = S.q;
    borrar.hidden = !S.q;
    llenarLigas(lado);
    pintarLista(false);
    requestAnimationFrame(() => input.focus({ preventScroll: true }));
    if (window.matchMedia("(max-width: 640px)").matches) col(lado).scrollIntoView({ block: "start", behavior: "smooth" });
    if ((S.data.pendientes || []).length && Date.now() - S.refresco > 5000) {   // hay ligas cargándose: se piden de nuevo los equipos
      S.refresco = Date.now();
      S.enviar("refrescar", S.refresco);
    }
  }

  function cerrar(foco) {
    const lado = S.abierto;
    if (!lado) return;
    cerrarLigas(false);
    S.abierto = null;
    panel.hidden = true;
    col(lado).classList.remove("abierto");
    btn(lado).setAttribute("aria-expanded", "false");
    if (foco) btn(lado).focus({ preventScroll: true });
  }

  function elegir(lado, id) {
    const d = S.data;
    if (lado === "local") {
      if (!id || id === d.local) { cerrar(true); return; }
      const nuevo = S.porId.get(id), vis = S.porId.get(d.visita || "");
      if (id === d.visita) d.visita = d.local;                               // el visitante pasa a local: se intercambian
      else if (vis && nuevo && vis.nac !== nuevo.nac) d.visita = null;       // no se mezclan clubes con selecciones
      d.local = id;
    } else {
      if ((id || null) === (d.visita || null)) { cerrar(true); return; }
      d.visita = id || null;
    }
    cerrar(true);
    pintarBotones();
    S.enviar(lado, id || "");
  }

  function mover(paso) {
    if (!S.items.length) return;
    marcar(Math.max(0, Math.min(S.items.length - 1, (S.activo < 0 ? (paso > 0 ? -1 : 0) : S.activo) + paso)), true, false);
  }

  for (const lado of ["local", "visita"]) {
    const b = btn(lado);
    b.addEventListener("click", () => abrir(lado));
    b.addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); abrir(lado); }
      else if (ev.key.length === 1 && !ev.ctrlKey && !ev.metaKey && !ev.altKey && ev.key.trim()) { ev.preventDefault(); abrir(lado, ev.key); }
    });
  }
  cambiar.addEventListener("click", () => {
    const d = S.data;
    if (!d.visita) return;
    [d.local, d.visita] = [d.visita, d.local];
    cerrar(false);
    pintarBotones();
    S.enviar("intercambiar", Date.now());
  });
  input.addEventListener("input", () => { S.q = input.value; borrar.hidden = !S.q; pintarLista(false); });
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); mover(ev.key === "ArrowDown" ? 1 : -1); }
    else if (ev.key === "PageDown" || ev.key === "PageUp") { ev.preventDefault(); mover(ev.key === "PageDown" ? 8 : -8); }
    else if (ev.key === "Enter") {
      ev.preventDefault();
      const f = S.items[S.activo] || (S.items.length === 1 ? S.items[0] : null);
      if (f) elegir(S.abierto, f.dataset.id);
    } else if (ev.key === "Escape") { ev.preventDefault(); if (S.q) { input.value = S.q = ""; borrar.hidden = true; pintarLista(false); } else cerrar(true); }
  });
  caja.addEventListener("focusout", (ev) => { if (S.abierto && ev.relatedTarget && !caja.contains(ev.relatedTarget)) cerrar(false); });
  borrar.addEventListener("click", () => { input.value = S.q = ""; borrar.hidden = true; pintarLista(false); input.focus(); });
  selLiga.addEventListener("click", () => { if (S.ligasAbierta) cerrarLigas(true); else abrirLigas(); });
  selLiga.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); abrirLigas(); }
    else if (ev.key === "Escape") { ev.preventDefault(); cerrar(true); }
  });
  listaLigas.addEventListener("keydown", (ev) => {
    const n = S.ligaItems.length, i = S.ligaActiva;
    const ir = (k) => { ev.preventDefault(); marcarLiga(Math.max(0, Math.min(n - 1, k)), false); };
    if (ev.key === "ArrowDown") ir(i + 1);
    else if (ev.key === "ArrowUp") ir(i - 1);
    else if (ev.key === "Home") ir(0);
    else if (ev.key === "End") ir(n - 1);
    else if (ev.key === "PageDown") ir(i + 8);
    else if (ev.key === "PageUp") ir(i - 8);
    else if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); const o = S.ligaItems[i]; if (o) elegirLiga(o.dataset.v); }
    else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); cerrarLigas(true); }
    else if (ev.key === "Tab") cerrarLigas(false);
    else if (ev.key.length === 1 && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {   // escribir salta a la liga que empieza así
      ev.preventDefault();
      const ahora = Date.now();
      S.tecleo = (ahora - S.tecleoT < 800 ? S.tecleo : "") + ev.key;
      S.tecleoT = ahora;
      const q = norm(S.tecleo);
      const k = q ? S.ligaItems.findIndex((o) => norm(nombreLiga(o.dataset.v)).startsWith(q)) : -1;
      if (k !== -1) marcarLiga(k, false);
    }
  });
  listaLigas.addEventListener("mousemove", (ev) => {
    const o = ev.target.closest(".tp-lop");
    const i = o ? S.ligaItems.indexOf(o) : -1;
    if (i !== -1 && i !== S.ligaActiva) marcarLiga(i);
  });
  listaLigas.addEventListener("click", (ev) => { const o = ev.target.closest(".tp-lop"); if (o) elegirLiga(o.dataset.v); });
  listaLigas.addEventListener("focusout", (ev) => {
    if (S.ligasAbierta && ev.relatedTarget && !$(".tp-ligas").contains(ev.relatedTarget)) cerrarLigas(false);
  });
  lista.addEventListener("click", (ev) => { const f = ev.target.closest(".tp-fila"); if (f && S.abierto) elegir(S.abierto, f.dataset.id); });
  lista.addEventListener("mousemove", (ev) => {
    const f = ev.target.closest(".tp-fila");
    const i = f ? S.items.indexOf(f) : -1;
    if (i !== -1 && i !== S.activo) marcar(i, false);
  });
  // un clic en el panel fuera de los campos (las filas, la barra de desplazamiento de la lista, los títulos…) no mueve el foco: se queda en
  // el buscador. Antes, al apretar la barra de desplazamiento el foco se iba a la página y el panel se cerraba
  panel.addEventListener("mousedown", (ev) => { if (!ev.target.closest("input, button")) ev.preventDefault(); });
  panel.addEventListener("pointerdown", (ev) => { if (S.ligasAbierta && !ev.target.closest(".tp-ligas")) cerrarLigas(false); });
  const fuera = (ev) => {
    if (!caja.isConnected) { document.removeEventListener("pointerdown", fuera, true); return; }
    if (S.abierto && !ev.composedPath().includes(caja)) cerrar(false);
  };
  document.addEventListener("pointerdown", fuera, true);

  S.actualizar = (data) => {
    S.banderas = Array.isArray(data.banderas) ? data.banderas : [];
    preparar(Array.isArray(data.equipos) ? data.equipos : [], Array.isArray(data.ligas) ? data.ligas : []);
    S.data = { local: data.local == null ? null : String(data.local), visita: data.visita == null ? null : String(data.visita),
               pendientes: Array.isArray(data.pendientes) ? data.pendientes : [] };
    pintarBotones();
    if (S.abierto) { llenarLigas(S.abierto); pintarLista(true); }
  };
  return S;
}

export default function (component) {
  const { data, parentElement, setTriggerValue } = component;
  let S = parentElement.__tp;
  if (!S || !S.caja.isConnected) {
    S = crear(parentElement);
    parentElement.__tp = S;
  }
  S.enviar = setTriggerValue;
  S.actualizar(data || {});
}
"""

_SELECTOR: dict = {}


def _selector():
    """El componente del selector de equipos (se registra una vez por proceso). Lanza error si Streamlit no tiene componentes v2."""
    if "c" not in _SELECTOR:
        import streamlit.components.v2 as cv2
        _SELECTOR["c"] = cv2.component("scoreline_selector_equipos", css=_CSS_SELECTOR, js=_JS_SELECTOR)
    return _SELECTOR["c"]


def _buscadores(todos, actual, pendientes=()):
    """«Equipo local» y «Equipo visitante» (ver el componente arriba). `pendientes` = ligas que aún se están cargando: el selector lo dice
    y, al abrirlo, vuelve a pedir la lista para que aparezcan sus equipos. Devuelve por_id."""
    try:
        comp = _selector()
    except Exception:  # noqa: BLE001 - Streamlit sin componentes v2: los desplegables de siempre
        return _buscadores_clasico(todos, actual)
    ss = st.session_state
    por_id = {e["id"]: e for e in todos}
    primero = next((e["id"] for e in todos if e["_u"] == actual), todos[0]["id"])
    if ss.get("fe_a") not in por_id:   # p. ej. quedó guardado un equipo de otra liga o de la NBA
        ss["fe_a"] = primero
    ss.setdefault("fe_b", None)
    local, b = por_id[ss["fe_a"]], por_id.get(ss["fe_b"])
    if b is None or b["id"] == local["id"] or b["_nacional"] != local["_nacional"]:   # no se mezclan clubes con selecciones
        ss["fe_b"] = None
    ligas, pos, filas = [], {}, []
    for e in todos:
        liga = _liga_visible(e)
        if liga not in pos:
            pos[liga] = len(ligas)
            ligas.append(liga)
        filas.append([e["id"], e["nombre"], pos[liga], _logo_compacto(e), _alias_busqueda(e), int(bool(e["_nacional"]))])
    comp(key="ff_selector", data={"equipos": filas, "ligas": ligas, "banderas": [_bandera_liga(x) for x in ligas], "local": ss["fe_a"], "visita": ss["fe_b"], "pendientes": list(pendientes)},
         on_local_change=partial(_elegido_selector, "local"), on_visita_change=partial(_elegido_selector, "visita"),
         on_intercambiar_change=_intercambiar_selector, on_refrescar_change=_nada)
    return por_id


# Botón «Ver» de los recuadros de picks de Próximos (football_analisis._url_lineas): ?lin=equipoA-equipoB-mercado[-mas|menos-línea]
ENLACES = {"tarjetas": ("🟨 Disciplina", "Tarjetas (amarillas + rojas) totales del partido"),
           "corners": ("🎯 Tiros y córners", "Córners totales del partido"),
           "total": ("⚽ Goles", "Total de goles del partido (más/menos)"),
           "equipo": ("⚽ Goles", "Goles del equipo (más/menos)"),
           "ambossi": ("⚽ Goles", "Ambos anotan: Sí"),
           "ambosno": ("⚽ Goles", "Ambos anotan: No"),
           "primertiempo": ("⏱️ Tiempos", "Total de goles del 1.er tiempo"),
           "dclocal": ("🆚 Resultado", "Doble oportunidad local (1X): no pierde de local"),
           "dcvisita": ("🆚 Resultado", "Doble oportunidad visita (X2): no pierde de visita"),      # la visita va de Equipo A
           "sinempate": ("🆚 Resultado", "Doble oportunidad: gana o pierde (sin empate)"),
           "ganador": ("🆚 Resultado", "Gana el equipo (1X2)"),       # empate no válido: el equipo del pick va de Equipo A
           "tp": ("🎯 Tiros y córners", "Tiros a puerta totales del partido"),
           "tiros": ("🎯 Tiros y córners", "Tiros totales del partido"),
           "faltas": ("🟨 Disciplina", "Faltas totales del partido"),
           "tarjetaseq": ("🟨 Disciplina", "Tarjetas (amarillas + rojas) del equipo"),
           "tpeq": ("🎯 Tiros y córners", "Tiros a puerta del equipo"),
           "tiroseq": ("🎯 Tiros y córners", "Tiros del equipo"),      # en los tres de un equipo, el equipo del pick va de Equipo A
           # «Ver» de las tablas de rachas de Próximos: el equipo en racha va de Equipo A
           "nopierde": ("🆚 Resultado", "Doble oportunidad: gana o empata (no pierde)"),
           "pierde": ("🆚 Resultado", "Pierde el equipo"),
           "cero": ("⚽ Goles", "Portería a cero (el rival no anota)")}
# ?lin=equipoA-equipoB-mercado[-mas|menos-línea][-uN]: «-uN» = cuántos partidos mirar («Últimos N»; sin él, 20)
RE_ENLACE = re.compile(r"([a-z0-9]{1,60})-([a-z0-9]{1,60})-([a-z]{1,12})(?:-(mas|menos)-(\d{1,2}\.5))?(?:-u(5|10|15|20|25))?")


def _abrir_enlace(por_id):
    """Deja puestos los dos equipos, el mercado, la línea y el lado que trae la dirección (?lin=…): es el botón «Ver» de los recuadros
    de picks de Próximos. Se lee una vez por sesión, antes de dibujar los selectores; al cambiar de equipos se quita de la dirección."""
    ss, qp = st.session_state, st.query_params
    m = RE_ENLACE.fullmatch(qp.get("lin") or "")
    if not m or m[3] not in ENLACES:
        return
    ida, idb, que, lado, linea, ultimos = m.groups()
    if ss.get("fut_lin_url_leida"):
        if (ss.get("fe_a"), ss.get("fe_b")) != (ida, idb):
            del qp["lin"]
        return
    ss["fut_lin_url_leida"] = True
    if ida == idb or ida not in por_id or idb not in por_id or por_id[ida]["_nacional"] != por_id[idb]["_nacional"]:
        return
    ss["fe_a"], ss["fe_b"] = ida, idb
    # los recuadros cuentan los últimos 20 partidos de cada equipo (football_analisis._HIST_N); las rachas piden los que la cubren
    ss["ff_ventana"] = int(ultimos) if ultimos else 20
    grupo, mercado = ENLACES[que]
    nacional = por_id[ida]["_nacional"]
    ss["ff_grupo_mercado_sel" if nacional else "ff_grupo_mercado"] = grupo
    ss[f"ff_mercado_{grupo}"] = mercado
    if linea and MERCADOS[mercado].tipo not in ("ganador", "handicap"):
        ss[f"ff_l5_{MERCADOS[mercado].clave}_{ida}_{idb}"] = float(linea)
        ss["ff_lado"] = "Más de" if lado == "mas" else "Menos de"


def render(liga, jugador=False):
    """`liga` = la Liga cargada por football.py.
    `jugador=True` muestra la pantalla de un jugador en vez de la de equipos (ver render_jugador)."""
    modo_jugador = jugador
    if jugador:
        _seccion_jugador()   # buscador de todos los jugadores: no usa Equipo A/B ni la liga cargada
        return
    import football as _fb   # aquí dentro: football importa football_lineas
    st.markdown(f"<style>{_CSS_LINEAS}</style>", unsafe_allow_html=True)
    c_tit, c_act = st.columns([5, 1.3], vertical_alignment="bottom")
    c_tit.markdown('<div class="flx-cab"><div class="flx-tit" role="heading" aria-level="1">Líneas de equipos</div></div>',
                   unsafe_allow_html=True)
    c_act.button(":material/refresh: Actualizar datos", on_click=_fb._actualizar, use_container_width=True, key="f_actualizar",
                 help=_fb.AYUDA_ACTUALIZAR)
    actual = st.session_state.get("f_liga")
    with st.spinner("Cargando equipos y selecciones de todas las ligas..."):
        try:
            unis = _fb.universos(actual, liga)
        except Exception:  # noqa: BLE001
            unis = {actual: liga}
        todos, ctxs = _catalogo(unis, actual)
    if not todos:
        st.error("No se pudo cargar ningún equipo.")
        return
    abbr = {e["nombre"]: e["abbr"] for e in todos}
    diag.marca("Lista de equipos (todas las ligas y selecciones)")
    st.markdown(_css_escudos([]), unsafe_allow_html=True)   # estilos base de las tarjetas
    _abrir_enlace({e["id"]: e for e in todos})
    try:   # ligas de ESPN/FotMob que todavía se están bajando: el selector lo dice y las trae al abrirlo
        pendientes = [sin_emoji(c) for c in _fb.espn_sin_probar(list(_fb.LIGAS_ESPN)) if c not in unis]
    except Exception:  # noqa: BLE001
        pendientes = []
    por_id = _buscadores(todos, actual, pendientes)
    diag.marca("Buscadores de equipos")
    ida, idb = st.session_state["fe_a"], st.session_state["fe_b"]
    eq_a, eq_b = por_id[ida], (por_id[idb] if idb else None)
    ctx_a, ctx_b = ctxs[eq_a["_u"]], (ctxs[eq_b["_u"]] if eq_b else None)
    nacional = ctx_a["nacional"]                      # los dos son del mismo tipo (clubes o selecciones)
    misma = eq_b is None or eq_a["_u"] == eq_b["_u"]   # mismo campeonato: solo así hay enfrentamientos directos en la tabla
    t = ctx_a["t"]
    t_h2h = t if misma else None
    grupos_f = {k: v for k, v in MERCADOS_F.items() if not nacional or k in GRUPOS_SELECCIONES}
    grupo = st.radio("Tipo de mercado", list(grupos_f), horizontal=True, key="ff_grupo_mercado_sel" if nacional else "ff_grupo_mercado",
                     label_visibility="collapsed", format_func=sin_emoji)
    opciones_m = list(grupos_f[grupo])   # en el orden definido (los sí/no van juntos), no alfabético
    if st.session_state.get(f"ff_mercado_{grupo}") not in opciones_m:
        st.session_state.pop(f"ff_mercado_{grupo}", None)
    mercado = st.selectbox("Mercado", opciones_m, key=f"ff_mercado_{grupo}")
    ventanas = [5, 10, 15, 20, 25] + (["h2h"] if idb and misma else [])
    ventana = st.radio("Partidos a analizar", ventanas, index=1, horizontal=True, key="ff_ventana",
                       format_func=lambda v: "Enfrentamientos directos" if v == "h2h" else f"Últimos {v}",
                       help="Solo partidos oficiales: liga, copas y torneos internacionales. Los amistosos no cuentan.")
    h2h = ventana == "h2h"
    if idb:   # los dos equipos de local, o los dos de visita
        sedes = {"Todos los partidos": (None, None), "🏠 A y B de local": ("Local", "Local"),
                 "✈️ A y B de visita": ("Visita", "Visita")}
    else:
        sedes = {"Todos los partidos": (None, None), "🏠 Solo de local": ("Local", None), "✈️ Solo de visita": ("Visita", None)}
    sede_a, sede_b = sedes[st.radio("Sede de los partidos", list(sedes), horizontal=True, key=f"ff_sede_{'par' if idb else 'uno'}",
                                    format_func=sin_emoji,
                                    help="Filtra los partidos analizados: por ejemplo, cómo rinde un equipo solo cuando juega en casa. "
                                         "Se toman los últimos N de esa sede (sin los de cancha neutral).")]

    # 1X / X2 solo miden partidos de una sede: la ventana toma los últimos N DE ESA SEDE (así «Últimos 25» trae 25 partidos
    # de local, y no los 12 o 13 que fueron de local dentro de los últimos 25).
    clave_dc = MERCADOS[mercado].clave
    if clave_dc in ("dc_1x", "dc_x2") and not h2h:
        forzada = "Local" if clave_dc == "dc_1x" else "Visita"
        sede_a, sede_b = forzada, (forzada if idb else None)
        st.caption(f"Este mercado solo cuenta partidos de {forzada.lower()}: se toman los últimos "
                   f"{ventana} partidos de {forzada.lower()} de cada equipo (se ignora la sede elegida arriba).")

    if h2h and misma and not ctx_a["nacional"]:
        # Los cruces entre dos equipos son pocos por temporada: se buscan en un historial más largo que el cargado arriba.
        with st.spinner("Buscando enfrentamientos directos en temporadas anteriores..."):
            hist = _tabla_historica(eq_a["_u"])
        if hist is not None:
            t = t_h2h = hist
    diag.marca("Mercado, ventana y sede")
    n = 25 if h2h else ventana
    espn_ok = False

    def recientes(eq, k, sede=None):
        nonlocal espn_ok
        cx = ctxs[eq["_u"]]   # cada equipo usa los datos y la liga de ESPN de SU campeonato
        if cx["nacional"]:
            d, ok = _con_espn_seleccion(_ventana(cx["t"], eq["nombre"], k, sede=sede), eq)
            espn_ok = espn_ok or ok
            return d
        d, ok = _recientes(cx["t"], eq, k, cx["liga_espn"], sede)
        espn_ok = espn_ok or ok
        return d

    with st.spinner("Cargando últimos partidos de todas las competiciones..."):
        if not h2h and idb:   # los dos equipos se descargan a la vez, no uno detrás de otro
            with ThreadPoolExecutor(2) as ex:
                fa, fb = ex.submit(recientes, eq_a, n, sede_a), ex.submit(recientes, eq_b, n, sede_b)
                da, db = fa.result(), fb.result()
        else:
            da = _ventana(t, eq_a["nombre"], n, eq_b["nombre"], sede_a) if h2h else recientes(eq_a, n, sede_a)
            db = (_ventana(t, eq_b["nombre"], n, eq_a["nombre"], sede_b) if h2h else recientes(eq_b, n, sede_b)) if idb else None
            if h2h and nacional:   # los cruces de selecciones también se completan con ESPN (los de sus últimos 3 años)
                da, espn_ok = _con_espn_seleccion(da, eq_a)
                db = _con_espn_seleccion(db, eq_b)[0] if db is not None else None
    diag.marca("Partidos recientes (ESPN o caché)")
    diag.nota("Ajustes", f"liga ESPN = {ctx_a['liga_espn']} · ventana = {ventana} · sede A = {sede_a} · ESPN respondió = {espn_ok}")
    diag.nota(f"Equipo A ({eq_a['nombre']})", diag.resumen(da))
    if idb:
        diag.nota(f"Equipo B ({eq_b['nombre']})", diag.resumen(db))
    for eq_ in (eq_a, eq_b):   # con la pantalla ya servida, se adelanta en segundo plano lo que se pedirá después
        cx = ctxs[eq_["_u"]] if eq_ else None
        if cx and cx["liga_espn"]:
            _precargar_liga(cx["equipos"], cx["liga_espn"])   # todos los equipos de esa liga: elegir otro equipo es instantáneo
            if not h2h:
                fr.precalentar(eq_.get("espn_id"), eq_["nombre"], cx["liga_espn"])   # y el resto de ventanas (5…25)
    sa, sb = _serie(da, abbr), (_serie(db, abbr) if idb else [])
    diag.marca("Preparar series")
    if not sa:
        if h2h and nacional:
            st.info("Estas selecciones no se han enfrentado en partidos oficiales en los últimos tres años (los amistosos no cuentan).")
        elif h2h:
            st.info("No hay enfrentamientos directos entre estos equipos en las últimas temporadas disponibles de esta liga "
                    "(por ejemplo, si juegan en grupos distintos o uno ascendió hace poco).")
        else:
            st.warning("No hay partidos oficiales terminados para el Equipo A" + (f" jugando de {sede_a.lower()}" if sede_a else "")
                       + " en las temporadas cargadas.")
        return

    # 14 dic 2026: ya no se dice cuál fue el último partido cargado; solo se avisa si ESPN no respondió (faltan datos). Los cruces
    # directos de clubes no usan ESPN: ahí no se avisa
    if not espn_ok and (nacional or not h2h):
        st.caption("ESPN no respondió: solo el marcador final de cada partido." if nacional else
                   "ESPN no respondió: solo partidos de liga (football-data.co.uk), sin Champions ni copas.")
    if h2h:
        u = sa[-1]
        st.caption(f"Último cruce: {u['dia']:%d/%m/%Y} · {eq_a['abbr']} {u['pf']} – {u['rival_abbr']} {u['pc']}"
                   f" ({'ganó' if u['pf'] > u['pc'] else 'empató' if u['pf'] == u['pc'] else 'perdió'} {eq_a['abbr']}, "
                   f"{'local' if u['sede'] == 'home' else 'cancha neutral' if u['sede'] == 'neutral' else 'visita'}).")
    m = MERCADOS[mercado]
    con_si_no = m.clave in _CON_SI_NO
    if con_si_no and st.session_state.get("ff_si_no") == "No":
        m = _CON_SI_NO[m.clave]      # mismo mercado pero contando las veces que NO se dio
    clave = m.campo
    medianas = [median([g[clave] for g in s if g.get(clave) is not None]) for s in (sa, sb) if any(g.get(clave) is not None for g in s)]
    if not medianas:
        st.warning("ESPN no publica este dato para estos partidos (por ejemplo, los córners de cada tiempo solo vienen en los partidos "
                   "con narración jugada a jugada; la liga de Uruguay y muchas eliminatorias de selecciones no traen "
                   "estadísticas). Prueba otro mercado." if espn_ok else
                   "ESPN no respondió y los datos de respaldo no traen este mercado. Prueba otro mercado o vuelve a intentar en unos minutos.")
        return
    if m.tipo == "handicap":
        sugerida = -fe._medio(medianas[0] if len(medianas) == 1 else (medianas[0] - medianas[1]) / 2)
    else:
        sugerida = fe._medio(mean(medianas))

    l1, l2 = st.columns(2)
    if m.tipo == "ganador":
        linea, lado = 0.0, "Más de"      # en estos mercados «Más de» = se cumplió (la barra vale +1) y la tarjeta ya sabe qué es «No»
        if con_si_no:
            l2.radio("Apuesta", ["Sí", "No"], horizontal=True, key="ff_si_no")
        l1.caption(m.ayuda)
    elif m.tipo == "handicap":
        linea = l1.number_input(f"Hándicap de {eq_a['nombre']}", -m.rango, m.rango, float(min(max(sugerida, -m.rango), m.rango)), 0.5,
                                format="%+.1f", key=f"ff_l_{m.clave}_{ida}_{idb}",
                                help="Ej.: -1.5 = debe ganar por 2 o más goles. +0.5 = no puede perder.")
        lado = "Más de"
    else:
        linea = _input_linea(l1, sugerida, f"ff_l5_{m.clave}_{ida}_{idb}")
        lado = l2.radio("Apuesta", ["Más de", "Menos de"], horizontal=True, key="ff_lado")

    estilos.cargar("ficha_linea", "equipos")   # primero la base (.fl), luego lo propio de equipos
    modo = m.tipo
    linea_b = -linea if modo == "handicap" else linea   # solo el hándicap se invierte para el Equipo B
    cards = [(eq_a, sa, linea, sede_a, (eq_b, sb) if idb else None)] + ([(eq_b, sb, linea_b, sede_b, (eq_a, sa))] if idb else [])
    if idb and not h2h and clave_dc in ("dc_1x", "dc_x2"):
        # Panel del rival: 1X de A (en casa) se compara con lo que logran los rivales de B CUANDO B JUEGA DE VISITA (y al revés en X2),
        # así que el rival se carga con la sede contraria a la del mercado.
        opuesta = "Visita" if clave_dc == "dc_1x" else "Local"
        riv_a, riv_b = _serie(recientes(eq_a, ventana, opuesta), abbr), _serie(recientes(eq_b, ventana, opuesta), abbr)
        cards = [(eq_a, sa, linea, sede_a, (eq_b, riv_b)), (eq_b, sb, linea_b, sede_b, (eq_a, riv_a))]
    st.markdown(f"<style>{fe._CSS_MEJORAS}</style>", unsafe_allow_html=True)   # retoques de la tarjeta de la NBA (una vez por pantalla)
    proximos = {}
    if not h2h:
        for u in dict.fromkeys(e["_u"] for e in (eq_a, eq_b) if e):
            proximos.update(_proximos_de(ctxs[u]["liga_espn"], [e for e in (eq_a, eq_b) if e and e["_u"] == u]))
    for col_i, (col, (eq, serie, ln, sede, rival)) in enumerate(zip(st.columns(len(cards)), cards)):
        umbral = -ln if modo == "handicap" else abs(ln)
        # la sede elegida se ve en el encabezado de la tarjeta: «Tiros a puerta del equipo · 🏠 de local · últimos 5 partidos»
        etiqueta = mercado if clave_dc in ("dc_1x", "dc_x2") and not h2h else mercado + {"Local": " · 🏠 de local", "Visita": " · ✈️ de visita"}.get(sede, "")
        px = proximos.get(eq["id"])
        try:
            html = _tarjeta_futbol(eq, serie, m, umbral, lado, etiqueta, ln, h2h, None if h2h else rival,
                                   _bajas_de(ctxs[eq["_u"]]["liga_espn"], eq), px, catalogo=todos, jugados=_dias_jugados(eq) if px else ())
        except Exception as e:  # noqa: BLE001  (un dato raro no debe dejar la pantalla sin análisis)
            col.error(f"No se pudo dibujar la tarjeta de {eq['nombre']}: {e!r}")
            col.markdown(fe._tarjeta(eq, serie, m, umbral, lado, etiqueta, hand=ln, h2h=h2h), unsafe_allow_html=True)
            continue
        with col:   # 📸 imagen para historias (mismo diseño que en Jugadores y NBA)
            football_historia.boton(f"ff_{eq['id']}_{col_i}", eq, serie, m, umbral, lado, mercado, sede, hand=ln, h2h=h2h,
                                    proximo=px, catalogo=todos)
        col.markdown(html, unsafe_allow_html=True)

    _boton_auto(eq_a, eq_b, grupos_f, sa, sb, h2h, ventana, recientes, sede_a, sede_b, t_h2h, abbr)

    st.caption("La frecuencia es histórica (cuántas veces cumplieron la línea), no una predicción del partido. "
               "El hándicap del Equipo B es el opuesto al del A. Verde más intenso = superó la línea por más margen. "
               + ("Las banderas vienen de flagcdn.com; si un país no está en la tabla, se muestra una insignia con sus iniciales." if nacional else
                  "Los escudos vienen de ESPN; si un equipo no aparece allí, se muestra una insignia con sus iniciales."))
