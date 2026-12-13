"""Robot que visita la app como una persona, para que no se duerma y los datos queden cargados.

Uso: APP_URL=https://tu-app.streamlit.app python calienta.py
Para sumar o quitar pantallas, edita PANTALLAS.
"""
import os
import sys
import time
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

NBA, FUT, TEN = "🏀 NBA", "⚽ Fútbol", "🎾 Tenis"
PRO, LIN = "📅 Próximos", "🎯 Líneas"


def nba(vista, **mas):
    return {"s": NBA, "sl_nba_g": "🛡️ Equipos", "sl_nba_v": vista, **mas}


def futbol(vista, **mas):
    return {"s": FUT, "sl_f_g": "🛡️ Equipos", "sl_f_v": vista, **mas}


def tenis(vista, **mas):
    return {"s": TEN, "sl_t_g": "🎾 ATP y WTA", "sl_t_v": vista, **mas}


PANTALLAS = [  # las más usadas primero: si se acaba el tiempo, se saltan las últimas
    {},
    futbol(PRO), nba(PRO), tenis(PRO),
    futbol(PRO, d="Mañana"), nba(PRO, d="Mañana"), tenis(PRO, d="Mañana"),
    futbol(LIN), nba(LIN), tenis(LIN),
    {"s": "🔴 En vivo"},
]
TOTAL = 7 * 60      # segundos como máximo para toda la ronda
POR_PANTALLA = 75   # y para cada pantalla


def marco_de_la_app(pagina):
    """En Streamlit Cloud la app va dentro de un iframe; en tu PC, no."""
    for marco in pagina.frames:
        try:
            if marco.query_selector('[data-testid="stApp"]'):
                return marco
        except Exception:  # noqa: BLE001 - el marco se recargó mientras se miraba
            pass
    return None


def esperar_carga(pagina, limite):
    """Espera a que la app lleve 6 segundos seguidos sin estar ejecutando nada."""
    quieta_desde = None
    while time.time() < limite:
        despertar = pagina.get_by_role("button", name="Yes, get this app back up!")
        if despertar.count():
            print("   la app estaba dormida: despertándola")
            despertar.first.click()
        marco = marco_de_la_app(pagina)
        ocupada = (marco is None
                   or not marco.query_selector('[data-testid="stMainBlockContainer"] [data-testid="stElementContainer"]')
                   or marco.query_selector('[data-testid="stStatusWidget"]')
                   or marco.query_selector('[data-testid="stSpinner"]'))
        if ocupada:
            quieta_desde = None
        elif quieta_desde is None:
            quieta_desde = time.time()
        elif time.time() - quieta_desde >= 6:
            return True
        pagina.wait_for_timeout(1000)
    return False


def main():
    base = os.environ.get("APP_URL", "").strip().rstrip("/")
    if not base:
        sys.exit("Falta APP_URL (la dirección de tu app).")
    inicio, cargadas = time.time(), 0
    with sync_playwright() as p:
        navegador = p.chromium.launch()
        pagina = navegador.new_page()
        for parametros in PANTALLAS:
            if time.time() - inicio > TOTAL:
                print("Se acabó el tiempo de esta ronda.")
                break
            nombre = " / ".join(parametros.values()) or "Inicio"
            t = time.time()
            try:
                pagina.goto(f"{base}/?{urlencode(parametros)}", timeout=60_000)
                ok = esperar_carga(pagina, min(t + POR_PANTALLA, inicio + TOTAL))
            except Exception as e:  # noqa: BLE001 - una pantalla que falla no detiene las demás
                print("  ", str(e).splitlines()[0])
                ok = False
            cargadas += ok
            print(f"{'OK   ' if ok else 'LENTA'} {time.time() - t:5.1f}s  {nombre}", flush=True)
        navegador.close()
    if not cargadas:
        sys.exit("Ninguna pantalla cargó: revisa APP_URL y que la app sea pública.")


if __name__ == "__main__":
    main()
