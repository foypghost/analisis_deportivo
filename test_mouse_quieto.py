"""Con el mouse apoyado en una tabla o tarjeta, nada se mueve debajo de él (18 dic 2026: las filas, las barras y las tarjetas de línea se
levantaban o inclinaban al pasar el mouse; en el borde quedaban fuera del mouse, bajaban, volvían a quedar dentro… y temblaban hasta
80 veces por segundo)."""
import pathlib
import re

import movimiento

AQUI = pathlib.Path(__file__).parent
_REGLA = re.compile(r"([^{}]*:hover[^{}]*)\{+([^{}]*)\}")
# no son tablas ni tarjetas de datos: el menú lateral y los botones (pulido.py ya los deja fijos con !important), el panel flotante y la portada
_LIBRES = re.compile(r"button|stBaseButton|stSidebar|\.pl-dock|\.hero-chips|stMetric|stNumberInput")


def _se_mueven(css):
    """Selectores que se corren de lugar ELLOS MISMOS al pasarles el mouse (lo que va dentro de otro elemento sí puede moverse: la zona
    que siente el mouse no cambia)."""
    out = []
    for sel, cuerpo in _REGLA.findall(css):
        if not re.search(r"transform:\s*[^;]*translate", cuerpo):
            continue
        for s in re.split(r",(?![^(]*\))", sel):
            if re.search(r":hover[^\s>+~]*$", s.strip()) and not re.search(r"::(before|after)$", s.strip()) and not _LIBRES.search(s):
                out.append(s.strip()[-90:])
    return out


def test_el_detector_distingue_lo_que_tiembla():
    assert _se_mueven(".fila:hover{border:0;transform:translateY(-2px)}") == [".fila:hover"]
    assert _se_mueven(".fila:hover { transform: translateY(-2px) scale(1.1); }") == [".fila:hover"]
    assert not _se_mueven(".fila:hover .logo{transform:translateY(-2px)}") and not _se_mueven(".fila:hover::after{transform:translateX(9px)}")
    assert not _se_mueven(".fila:hover{transform:scale(1.1)}") and not _se_mueven(".fila:hover{box-shadow:none}")


def test_ninguna_tabla_ni_tarjeta_se_corre_de_debajo_del_mouse():
    mal = {f.name: s for f in sorted(AQUI.glob("*.py")) if not f.name.startswith("test_") and (s := _se_mueven(f.read_text(encoding="utf-8")))}
    assert not mal, mal


def test_las_tarjetas_de_linea_no_se_inclinan_y_los_marcadores_se_miden_en_reposo():
    js = movimiento._JS
    assert "TILT = '.hoy-card';" in js
    assert "if (c) { sitio = c.getBoundingClientRect();" in js and "const r = sitio, x" in js      # nunca se mide ya inclinada
    assert re.search(r"on\(D, 'scroll', e => \{\s*soltar\(\);", js)
