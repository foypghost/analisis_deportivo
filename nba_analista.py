"""Segunda opinión sobre los picks de jugadores: valor de la cuota y revisión con Claude.

La IA NO calcula probabilidades ni puede subir un %: solo aprueba o descarta un pick que el modelo ya eligió, con los datos
que se le pasan. Su veredicto se guarda en el historial para comprobar si los aprobados aciertan más que los descartados.

Necesita `pip install anthropic` y ANTHROPIC_API_KEY (variable de entorno o .streamlit/secrets.toml). Sin clave no hace nada.
"""
import json
import logging
import os

import streamlit as st

log = logging.getLogger(__name__)

MODELO = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")

PROMPT = """Eres un analista profesional de apuestas de jugadores NBA. Tu trabajo es encontrar por qué cada pick puede FALLAR.
Cada pick es «el jugador supera la línea». Recibes los datos de un partido en JSON.

Reglas:
1. Usa SOLO los datos recibidos. No uses nada que recuerdes de jugadores o equipos: los planteles y roles cambian.
2. No calcules ni propongas probabilidades nuevas. Solo decides "aprobar" o "descartar".
3. Una racha o un «cumplido en X de Y» no basta para aprobar: la línea de la casa ya la conoce.
4. El cara a cara con menos de 5 partidos no es evidencia.

Revisa en este orden:
- Minutos: ¿son estables? (variacion_minutos alta = riesgo). ¿Es titular? ¿Puede no jugar?
- Margen: compara "esperado" con "linea" y mira cuántos de los últimos partidos quedan justo por encima.
- Tendencia: ¿los últimos 5 valores bajan respecto a los anteriores?
- Contexto: riesgo de paliza, equipo sin descanso, factores en contra.
- Contradicciones: ¿la simulación queda bastante por debajo de la probabilidad del modelo?

Descarta si hay un riesgo concreto y visible en los datos, o dos o más señales débiles en contra. Aprueba solo si no lo hay.
Ante datos insuficientes, descarta.

Responde SOLO con JSON válido, sin texto adicional:
{"picks":[{"id":0,"veredicto":"aprobar","motivo":"frase de máximo 90 caracteres con el dato que decide"}]}"""


def valor(conf, cuota):
    """Ganancia esperada por cada 1 apostado (-0.10 = se pierde un 10 %); None sin cuota."""
    return conf * cuota - 1 if conf and cuota else None


def conviene(c) -> bool:
    """Solo con cuota real de la casa (una estimada no dice si hay valor) y ganancia esperada positiva."""
    v = valor(c.get("conf"), c.get("cuota_casa"))
    return v is not None and v > 0


def texto_valor(conf, cuota) -> str:
    """«Valor −11% · hace falta 67%»: lo que la cuota exige frente a lo que damos."""
    v = valor(conf, cuota)
    if v is None:
        return ""
    return f"Valor {v:+.0%} · para no perder hace falta {1 / cuota:.0%}".replace("-", "−")


def datos_pick(i, c, equipo, contexto) -> dict:
    """Lo que ve la IA de un pick (c = pick de nba_hoy._cerrar_picks)."""
    a = c.get("ana") or {}
    cuota = c.get("cuota_casa") or c.get("cuota_est")
    redondo = lambda x, n=2: None if x is None else round(float(x), n)     # noqa: E731
    return {"id": i, "jugador": c["nombre"], "equipo": equipo, "estadistica": c["stat"], "linea": c["linea"],
            "linea_es_estimada": bool(c.get("linea_est")), "cuota": redondo(cuota),
            "probabilidad_modelo": redondo(c["conf"]), "probabilidad_simulacion": redondo(c.get("p_sim")),
            "esperado": redondo(c.get("prom"), 1), "ultimos_partidos_antiguo_a_reciente": a.get("vals"),
            "minutos_promedio": redondo(a.get("mpg"), 1), "variacion_minutos": redondo(a.get("cv_min")),
            "titular": a.get("titular"), "probabilidad_de_jugar": redondo(a.get("p_juega")),
            "factores_de_hoy": [[t, redondo(d, 1)] for t, d in c.get("razones") or []],
            "equipo_sin_descanso": bool(contexto.get("b2b")), "riesgo_paliza": redondo(contexto.get("paliza"))}


def leer_respuesta(texto, n) -> dict:
    """{id: {"veredicto", "motivo"}}; ignora ids inventados y veredictos que no sean los dos permitidos."""
    ini, fin = texto.find("{"), texto.rfind("}")
    if ini < 0 or fin <= ini:
        raise ValueError("la respuesta no trae JSON")
    out = {}
    for p in json.loads(texto[ini:fin + 1]).get("picks") or []:
        if isinstance(p, dict) and type(p.get("id")) is int and 0 <= p["id"] < n and p.get("veredicto") in ("aprobar", "descartar"):
            out[p["id"]] = {"veredicto": p["veredicto"], "motivo": str(p.get("motivo") or "")[:120]}
    return out


def _clave_api():
    clave = os.environ.get("ANTHROPIC_API_KEY")
    if not clave:
        try:
            clave = st.secrets.get("ANTHROPIC_API_KEY")
        except Exception:  # noqa: BLE001 - sin archivo de secretos
            clave = None
    return clave


@st.cache_data(ttl=21600, show_spinner=False)
def _preguntar(firma, _datos, _clave):
    """Una llamada por partido; solo se repite si cambian los picks o sus líneas (`firma`). Los errores no se guardan."""
    import anthropic
    r = anthropic.Anthropic(api_key=_clave, timeout=45, max_retries=1).messages.create(
        model=MODELO, max_tokens=4000, system=PROMPT,
        messages=[{"role": "user", "content": json.dumps({"picks": _datos}, ensure_ascii=False)}])
    res = leer_respuesta("".join(b.text for b in r.content if getattr(b, "type", "") == "text"), len(_datos))
    if not res:
        raise ValueError("respuesta sin veredictos")
    return res


def anotar(evento, grupos) -> str:
    """Pone c["ia"] en cada pick. `grupos` = [(sigla, picks, contexto)]. Devuelve "" o el motivo del fallo."""
    clave = _clave_api()
    if not clave:
        return ""
    picks = [(ab, c, ctx) for ab, lista, ctx in grupos for c in lista]
    if not picks:
        return ""
    datos = [datos_pick(i, c, ab, ctx) for i, (ab, c, ctx) in enumerate(picks)]
    firma = json.dumps([str(evento), MODELO] + [[d["jugador"], d["estadistica"], d["linea"], d["probabilidad_de_jugar"]] for d in datos])
    try:
        res = _preguntar(firma, datos, clave)
    except Exception as e:  # noqa: BLE001 - la IA es un extra: sin ella la tarjeta sale igual
        log.warning("analista IA: %s", e)
        return f"{type(e).__name__}: {e}"
    for i, (_, c, _ctx) in enumerate(picks):
        if i in res:
            c["ia"] = res[i]
    return ""
