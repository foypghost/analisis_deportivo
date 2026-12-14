"""Pruebas de iconos.py: cada emoji del código tiene su ícono de línea, y las tablas muestran texto plano."""
import glob
import json
import os
import re

import pandas as pd

import iconos

_AQUI = os.path.dirname(os.path.abspath(__file__))

# Emojis de verdad (los que el navegador pinta en color): caras, objetos, símbolos con presentación de emoji…
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬅-⭕⏩-⏺⌚⌛ℹ↩〰〽]")
# Símbolos de texto que se dejan como están (son glifos de la letra, del color del texto) y las banderas de países
_TEXTO = set("✓✗✕✔✖★☆✦✧➜➤❯❮")
_BANDERA = re.compile("[\U0001F1E6-\U0001F1FF]")


def test_cada_emoji_del_codigo_tiene_icono():
    """Si alguien agrega un emoji nuevo a la app, tiene que sumarlo a iconos.MAPA (si no, se vería en color)."""
    faltan = {}
    for ruta in sorted(glob.glob(os.path.join(_AQUI, "*.py"))):
        nombre = os.path.basename(ruta)
        if nombre.startswith("test_") or nombre == "iconos.py":
            continue
        with open(ruta, encoding="utf-8") as f:
            for i, linea in enumerate(f, 1):
                if linea.lstrip().startswith("#"):
                    continue
                for e in _EMOJI.findall(_BANDERA.sub("", linea)):
                    if e not in _TEXTO and e not in iconos.MAPA:
                        faltan.setdefault(e, f"{nombre}:{i}")
    assert not faltan, f"emojis sin ícono en iconos.MAPA: {faltan}"


def test_nombres_de_iconos_y_tonos():
    for e, (nombre, tono) in iconos.MAPA.items():
        assert "️" not in e, e
        assert re.fullmatch(r"[a-z0-9_]+", nombre), (e, nombre)
        assert tono in ("", "ve", "ro", "am", "ne"), (e, tono)
    assert iconos.MAPA["🔴"] == ("_punto", "ro") and iconos.MAPA["🟨"] == ("_tarjeta", "am")


def test_texto_plano():
    tp = iconos.texto_plano
    assert tp("🔴 En vivo") == "● En vivo"
    assert tp("🎯 Líneas") == "Líneas"
    assert tp("⚠️ Sin datos") == "Sin datos"
    assert tp("Hola ⏱️ mundo") == "Hola mundo"
    assert tp("✅") == "✓" and tp("❌ Falló") == "✗ Falló"
    assert tp("🟡 Lenta") == "● Lenta"
    assert tp("Sin emoji · ▲ Más 2.5") == "Sin emoji · ▲ Más 2.5"
    assert tp("🇪🇸 La Liga") == "🇪🇸 La Liga"     # las banderas de país se quedan
    assert tp(3) == 3 and tp(None) is None


def test_tabla_plana_solo_cambia_lo_que_se_ve():
    df = pd.DataFrame({"Estado": ["🔴 En vivo", "Final"], "📊 Puntos": [1, 2], "Liga": ["NBA", "NBA"]})
    plana, kw = iconos.tabla_plana(df, {"column_config": {"📊 Puntos": "x"}, "column_order": ["Estado", "📊 Puntos"]})
    assert list(plana["Estado"]) == ["● En vivo", "Final"]
    assert list(plana.columns) == ["Estado", "Puntos", "Liga"]
    assert kw["column_config"] == {"Puntos": "x"} and kw["column_order"] == ["Estado", "Puntos"]
    assert list(df["Estado"]) == ["🔴 En vivo", "Final"] and "📊 Puntos" in df.columns    # el original no se toca
    limpio = pd.DataFrame({"a": ["x", "y"], "b": [1, 2]})
    assert iconos.tabla_plana(limpio, {})[0] is limpio            # sin emojis: la misma tabla, sin copiarla
    assert iconos.tabla_plana([1, 2], {"k": 1}) == ([1, 2], {"k": 1})


def test_script_completo():
    s = iconos._SCRIPT
    assert s.lstrip().startswith("<script>") and s.rstrip().endswith("</script>")
    assert "__MAPA__" not in s and "__CSS__" not in s and "__V__" not in s
    assert json.dumps({k: list(v) for k, v in iconos.MAPA.items()}) in s
    assert "createElement('sl-i')" in s and "MutationObserver" in s and "contentDocument" in s
    assert re.search(r"V = \d+;", s)


def test_tablas_grandes_de_diseno_sin_emojis():
    """diseno.py: las tablas que siguen en la cuadrícula de Streamlit (canvas) pasan por texto_plano, y la columna
    Resultado se sigue coloreando con ✓/✗ (antes miraba ✅/❌)."""
    import diseno
    df = pd.DataFrame({"Resultado": ["✅ Ganó", "❌ Perdió"], "Estado": ["🟡 Lenta", "ok"]})
    plana, _ = diseno._sin_emojis(df, {})
    assert list(plana["Resultado"]) == ["✓ Ganó", "✗ Perdió"] and list(plana["Estado"]) == ["● Lenta", "ok"]
    estilos = diseno._estilos_de_tabla(plana)
    assert estilos.loc[0, "Resultado"] == diseno.COLOR_GANADO and estilos.loc[1, "Resultado"] == diseno.COLOR_PERDIDO
    assert diseno._sin_emojis("no es tabla", {"a": 1}) == ("no es tabla", {"a": 1})


def test_app_instala_los_iconos():
    with open(os.path.join(_AQUI, "app.py"), encoding="utf-8") as f:
        app = f.read()
    assert "import iconos" in app and "iconos.aplicar()" in app
