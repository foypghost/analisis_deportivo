"""Capa de movimiento: animaciones, interacciones, sonidos y efectos de celebración. Va encima de pulido.py.

Uso en app.py (lo ÚLTIMO que se inyecta):
    movimiento.aplicar(estilo, indice_de_seccion)

Qué incluye
  VISUAL    aurora ambiental con el color del deporte · entrada escalonada al cambiar de sección · barra de carga superior
            · barra de progreso de scroll · pulso en el encabezado · subrayado animado en pestañas · «pop» al elegir opciones
  INTERACCIÓN  ondas (ripple) al pulsar · foco de luz que sigue al mouse en tarjetas y métricas · inclinación 3D en los
            marcadores · botón «subir» · panel flotante para silenciar el sonido y pasar al modo ligero
  SONIDO    sintetizado con Web Audio (cero archivos): clic, tictac suave, interruptor, confirmación y fanfarria de gol
  VOZ       si el aviso trae «voz» (lo pone avisos.con_voz cuando eliges la voz en 🔔 Avisos), la voz en español del navegador lo lee
            después del sonido. El botón 🔊 silencia las dos cosas.
  ALERTAS   alertas.py entrega aquí los avisos de favoritos: aviso en pantalla + sonido + notificación del sistema (sin repetir)
  EN VIVO   si cambia un marcador (.hoy-card) → destello, fanfarria, confeti y aviso. Para otros paneles marca el marcador con
            data-pl-score="" y data-pl-id="<id único del partido>" y funcionará igual.

Optimización
  · Todo lo animado usa solo transform y opacity (compositor de la GPU); la aurora usa degradados, no desenfoques costosos.
  · Un único script, instalado una sola vez (no se duplica en cada ejecución de Streamlit), con delegación de eventos, listeners
    pasivos y un solo requestAnimationFrame por movimiento del mouse.
  · Se pausa cuando la pestaña no está visible, se apaga con prefers-reduced-motion y en equipos débiles arranca en modo ligero.
  · Las tablas quedan fuera de TODOS los efectos (ni inclinación, ni ondas, ni sonidos, ni entrada animada). Tampoco se inclinan las
    tarjetas de línea (.fl): son tablas altas y en sus bordes temblaban hasta 30 veces por segundo.
"""
import streamlit as st

_CSS = """
<style>
html { scroll-behavior: smooth; }
/* la barra de Streamlit de arriba termina donde empieza la barra para bajar (el script mide su ancho): así no la tapa */
header[data-testid="stHeader"] { right: var(--pl-barra, 0px) !important; width: auto !important; }

/* ============ Aurora ambiental (la crea el script; degradados baratos, sin blur) ============ */
[data-testid="stAppViewContainer"] { position: relative; z-index: 1; }
#pl-aurora { position: fixed; inset: 0; z-index: 0; pointer-events: none; overflow: hidden; contain: strict; }
#pl-aurora i { position: absolute; width: 64vmax; height: 64vmax; border-radius: 50%; will-change: transform; }
#pl-aurora i:nth-child(1) { left: -22vmax; top: -30vmax;
  background: radial-gradient(circle, color-mix(in srgb, var(--pl-sport, #4F46E5) 26%, transparent), transparent 66%); animation: pl-aurora-a 42s ease-in-out infinite alternate; }
#pl-aurora i:nth-child(2) { right: -26vmax; bottom: -34vmax;
  background: radial-gradient(circle, rgba(79, 70, 229, .20), transparent 66%); animation: pl-aurora-b 52s ease-in-out infinite alternate; }
@keyframes pl-aurora-a { from { transform: translate3d(0, 0, 0) scale(1); } to { transform: translate3d(14vmax, 10vmax, 0) scale(1.18); } }
@keyframes pl-aurora-b { from { transform: translate3d(0, 0, 0) scale(1.1); } to { transform: translate3d(-12vmax, -8vmax, 0) scale(.92); } }
html.pl-pausa #pl-aurora i { animation-play-state: paused; }
html.pl-lite #pl-aurora { display: none; }

/* ============ Entrada escalonada: se repite SOLO al cambiar de sección (el nombre de la animación cambia). Las tablas no se animan. ============ */
@keyframes pl-in-__IDX__ { from { opacity: 0; transform: translate3d(0, 16px, 0); } to { opacity: 1; transform: none; } }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:not(:has(.tabla-wrap)):not(:has([data-testid="stDataFrame"])):not(:has([data-testid="stTable"])):not(:has(.tg-wrap)) {
  animation: pl-in-__IDX__ .55s cubic-bezier(.2, .7, .2, 1) both; }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:nth-child(2) { animation-delay: .05s; }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:nth-child(3) { animation-delay: .10s; }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:nth-child(4) { animation-delay: .15s; }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:nth-child(5) { animation-delay: .20s; }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:nth-child(n+6) { animation-delay: .25s; }
@keyframes pl-in-lado { from { opacity: 0; transform: translate3d(-12px, 0, 0); } to { opacity: 1; transform: none; } }
[data-testid="stSidebar"] div[role="radiogroup"] label { animation: pl-in-lado .45s cubic-bezier(.2, .7, .2, 1) both; }
[data-testid="stSidebar"] div[role="radiogroup"] label:nth-child(2) { animation-delay: .04s; }
[data-testid="stSidebar"] div[role="radiogroup"] label:nth-child(3) { animation-delay: .08s; }
[data-testid="stSidebar"] div[role="radiogroup"] label:nth-child(4) { animation-delay: .12s; }
[data-testid="stSidebar"] div[role="radiogroup"] label:nth-child(n+5) { animation-delay: .16s; }
html.pl-lite [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"],
html.pl-lite [data-testid="stSidebar"] div[role="radiogroup"] label { animation: none !important; }

/* ============ Barra de carga (arriba) y progreso de scroll (abajo) ============ */
#pl-load { position: fixed; top: 0; left: 0; right: 0; height: 3px; z-index: 1000001; pointer-events: none; opacity: 0; transition: opacity .25s ease; overflow: hidden; }
#pl-load::before { content: ""; position: absolute; top: 0; bottom: 0; left: 0; width: 38%;
  background: linear-gradient(90deg, transparent, var(--pl-acc, #4F46E5), var(--pl-sport, #F26B21), transparent); animation: pl-carga 1.1s ease-in-out infinite; }
html:has([data-test-script-state="running"]) #pl-load { opacity: 1; }
@keyframes pl-carga { from { transform: translate3d(-100%, 0, 0); } to { transform: translate3d(360%, 0, 0); } }
#pl-scroll { position: fixed; left: 0; right: 0; bottom: 0; height: 3px; z-index: 1000001; pointer-events: none; }
#pl-scroll i { display: block; height: 100%; width: 100%; transform-origin: 0 50%; transform: scaleX(0);
  background: linear-gradient(90deg, var(--pl-acc, #4F46E5), var(--pl-sport, #F26B21)); }

/* ============ Encabezado: punto que emite un pulso ============ */
.pl-punto { position: relative; }
.pl-punto::after { content: ""; position: absolute; inset: 0; border-radius: 50%; background: var(--pl-sport); animation: pl-ping 2.4s ease-out infinite; }
@keyframes pl-ping { 0% { transform: scale(1); opacity: .55; } 80%, 100% { transform: scale(3.4); opacity: 0; } }

/* ============ Opciones: «pop» al elegir; pestañas con subrayado que crece ============ */
@keyframes pl-pop { 0% { transform: scale(.94); } 55% { transform: scale(1.04); } 100% { transform: scale(1); } }
div[role="radiogroup"] label:has(input:checked) { animation: pl-pop .32s cubic-bezier(.3, 1.5, .5, 1); }
[data-testid="stMain"] button[data-baseweb="tab"] { position: relative; overflow: hidden; }
[data-testid="stMain"] button[data-baseweb="tab"][aria-selected="true"] { box-shadow: none !important; }
[data-testid="stMain"] button[data-baseweb="tab"]::after { content: ""; position: absolute; left: 12%; right: 12%; bottom: 0; height: 2px; border-radius: 2px;
  background: var(--pl-acc, #4F46E5); transform: scaleX(0); transition: transform .3s cubic-bezier(.2, .8, .2, 1); }
[data-testid="stMain"] button[data-baseweb="tab"][aria-selected="true"]::after { transform: scaleX(1); }
.stButton > button:active, .stDownloadButton > button:active { transform: scale(.96) !important; }
.stButton > button, .stDownloadButton > button, label[data-baseweb="radio"] { position: relative; overflow: hidden; }

/* ============ Onda al pulsar (la crea el script) ============ */
.pl-rip { position: absolute; border-radius: 50%; pointer-events: none; background: currentColor; opacity: .22; transform: scale(0); animation: pl-rip .6s ease-out forwards; }
@keyframes pl-rip { to { transform: scale(1); opacity: 0; } }

/* ============ Foco de luz que sigue al mouse (métricas y tarjetas) ============ */
[data-testid="stMetric"], .tarjeta { --mx: 50%; --my: 50%; }
[data-testid="stMetric"]::before, .tarjeta::before { display: block !important; content: ""; position: absolute; inset: 0; width: auto; height: auto; padding: 0; border-radius: inherit;
  pointer-events: none; opacity: 0; transition: opacity .25s ease; -webkit-mask: none; mask: none;
  background: radial-gradient(280px circle at var(--mx) var(--my), rgba(79, 70, 229, .16), transparent 62%); }
[data-testid="stMetric"]:hover::before, .tarjeta:hover::before { opacity: 1; }
[data-testid="stMetric"] > *, .tarjeta > * { position: relative; }
@keyframes pl-valor { from { opacity: 0; transform: translate3d(0, 8px, 0) scale(.96); } to { opacity: 1; transform: none; } }
[data-testid="stMetricValue"] { animation: pl-valor .55s cubic-bezier(.2, .8, .2, 1) both; }

/* ============ Marcadores: inclinación 3D (la mueve el script) y celebración de gol ============ */
.hoy-card, .fl, .tarjeta { transform-style: preserve-3d; backface-visibility: hidden; }
@keyframes pl-gol { 0% { box-shadow: 0 0 0 0 rgba(250, 204, 21, .85); } 100% { box-shadow: 0 0 0 26px rgba(250, 204, 21, 0); } }
.hoy-card.pl-gol { animation: pl-gol 1.1s ease-out 2; }
.hoy-marc.ef-flash { border-radius: 12px; }

/* ============ Panel flotante, avisos y confeti ============ */
.pl-dock { position: fixed; right: 16px; bottom: 18px; z-index: 1000002; display: flex; gap: 6px; padding: 5px; border-radius: 14px;
  background: rgba(255, 255, 255, .86); backdrop-filter: blur(10px); border: 1px solid var(--pl-linea, #E2E8F0); box-shadow: 0 10px 30px -10px rgba(15, 23, 42, .35);
  animation: pl-in-lado .6s cubic-bezier(.2, .7, .2, 1) 1s both; }
.pl-dock button { all: unset; box-sizing: border-box; width: 34px; height: 34px; display: grid; place-items: center; border-radius: 10px; cursor: pointer; font-size: 1rem;
  transition: background .15s ease, transform .15s ease, opacity .2s ease; }
.pl-dock button:hover { background: #EEF0FF; transform: translateY(-2px); }
.pl-dock button:active { transform: scale(.9); }
.pl-dock button:focus-visible { outline: 2px solid var(--pl-acc, #4F46E5); outline-offset: 1px; }
.pl-dock button.off { opacity: .45; filter: grayscale(1); }
.pl-dock button.sube { width: 0; opacity: 0; pointer-events: none; overflow: hidden; margin-left: -6px; }
.pl-dock button.sube.ver { width: 34px; opacity: 1; pointer-events: auto; margin-left: 0; }
/* Avisos: como el marcador de una transmisión. Franja con el color del equipo, lo que pasó en grande y el resultado abajo.
   Las clases empiezan por slt- y no por pl-, que ya usan otras pantallas (un choque de nombres dejaba el texto en blanco sobre blanco). */
#pl-toasts { position: fixed; right: 18px; top: 62px; z-index: 1000002; display: flex; flex-direction: column; align-items: flex-end; gap: 10px; width: min(380px, calc(100vw - 20px)); pointer-events: none; }
.slt { --eq: #4338CA; position: relative; box-sizing: border-box; display: grid; grid-template-columns: 96px minmax(0, 1fr); width: 100%; overflow: hidden; pointer-events: auto; border-radius: 14px;
  font-family: 'Inter', 'Segoe UI', sans-serif; color: #12162E; background: #fff; box-shadow: 0 0 0 1px rgba(18, 22, 46, .08), 0 20px 44px -16px rgba(18, 22, 46, .5);
  animation: slt-entra .22s cubic-bezier(.2, .8, .3, 1) both; transition: height .3s ease, margin .3s ease, opacity .2s ease, transform .3s ease; }
.slt.sale { height: 0 !important; margin-bottom: -10px; opacity: 0; transform: translateX(40px); pointer-events: none; }
@keyframes slt-entra { from { opacity: 0; transform: translateX(40px); } to { opacity: 1; transform: none; } }
.slt-f { position: relative; display: grid; place-items: center; min-height: 92px; overflow: hidden; background: var(--eq); background: color-mix(in srgb, var(--eq) 14%, #fff); }
.slt-f.foto { background: var(--eq); }
.slt-foto { position: absolute; left: 50%; bottom: 0; height: 90px; max-width: none; transform: translateX(-50%); }
.slt-esc { width: 58px; height: 58px; object-fit: contain; }
.slt-emo { font-size: 1.9rem; line-height: 1; }
.slt-c { min-width: 0; align-self: center; padding: .75rem 2.3rem .8rem .95rem; }
.slt-q { font-size: .88rem; font-weight: 600; line-height: 1.3; color: #4A5370; }
.slt-g { font-family: 'Plus Jakarta Sans', 'Inter', sans-serif; font-size: 1.36rem; font-weight: 800; line-height: 1.16; letter-spacing: -.02em; font-variant-numeric: tabular-nums; text-wrap: balance; }
.slt-g.largo { font-size: 1.08rem; line-height: 1.24; }
.slt-t { margin-top: .3rem; font-size: .84rem; line-height: 1.42; color: #4A5370; }
.slt-k { display: flex; flex-wrap: wrap; gap: .2rem .9rem; margin-top: .4rem; font-size: .84rem; font-weight: 700; font-variant-numeric: tabular-nums; }
.slt-k i { margin-right: .3rem; font-style: normal; font-weight: 500; color: #4A5370; }
.slt-k .out { color: #B91C1C; } .slt-k .dudoso { color: #B45309; } .slt-k .duda { color: #A16207; } .slt-k .probable, .slt-k .ok { color: #15803D; }
.slt-mv { margin-top: .5rem; font-size: .84rem; font-variant-numeric: tabular-nums; }
.slt-mv s { margin: 0 .35rem; color: #6B7390; } .slt-mv b { font-size: 1.1rem; } .slt-mv em { margin-left: .45rem; font-style: normal; font-weight: 700; color: #B45309; } .slt-mv em.sube { color: #15803D; }
.slt-b { position: relative; display: flex; align-items: flex-end; gap: 5px; height: 52px; margin-top: 1.5rem; }
.slt-b > span { position: relative; flex: 1; max-width: 38px; border-radius: 5px 5px 2px 2px; background: #CBD2E3; } .slt-b > span.ok { background: #22A559; }
.slt-b small { position: absolute; left: 0; right: 0; bottom: 100%; z-index: 1; background: #fff; text-align: center; font-size: .72rem; font-weight: 700; }
.slt-b hr { position: absolute; left: 0; right: 0; height: 0; margin: 0; border: 0; border-top: 2px dashed #12162E; }
.slt-m { grid-column: 1 / -1; display: flex; align-items: center; gap: .5rem; padding: .5rem .95rem; font-size: .88rem; font-weight: 600; background: #F1F3F9; border-top: 1px solid #E3E7F1; }
.slt-m img { flex: none; width: 22px; height: 22px; object-fit: contain; }
.slt-m span { max-width: 6.2em; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.slt-m b { font-family: 'Plus Jakarta Sans', 'Inter', sans-serif; font-size: 1.12rem; font-weight: 800; font-variant-numeric: tabular-nums; } .slt-m b.pierde { color: #6B7390; }
.slt-m i { font-style: normal; color: #6B7390; } .slt-m time { margin-left: auto; white-space: nowrap; font-size: .8rem; font-weight: 500; color: #4A5370; }
.slt-m time::first-letter { text-transform: uppercase; }
.slt-x { position: absolute; top: 7px; right: 7px; width: 28px; height: 28px; padding: 0; border: 0; border-radius: 8px; font: 500 .85rem/1 'Inter', sans-serif; color: #4A5370; background: transparent; cursor: pointer; }
.slt-x:hover { color: #12162E; background: #E9ECF5; } .slt-x:focus-visible, .pl-todo:focus-visible { outline: 2px solid #4338CA; outline-offset: -2px; }
.slt-o { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem .6rem; margin-top: .6rem; font-size: .8rem; line-height: 1.3; }
.slt-ob { padding: .32rem .7rem; border: 1px solid #D5DAE8; border-radius: 8px; font: 600 .78rem/1.2 'Inter', sans-serif; color: #4A5370; background: #fff; cursor: pointer; }
.slt-ob:hover { color: #12162E; border-color: #AEB6CC; background: #F1F3F9; } .slt-ob:focus-visible { outline: 2px solid #4338CA; outline-offset: 1px; }
.slt-on { font-weight: 600; color: #4A5370; }
@media (pointer: coarse) { .slt-ob { min-height: 36px; } }
.st-key-av_orden { display: none !important; }   /* alertas.py: por aquí vuelven a Python los clics de los avisos («Desactivar este aviso») */
.slt.breve { grid-template-columns: auto minmax(0, 1fr); align-items: center; gap: .7rem; padding: .85rem 2.6rem .85rem 1rem; font-size: .92rem; line-height: 1.35; }
.pl-todo { pointer-events: auto; padding: .4rem .9rem; border: 0; border-radius: 999px; font: 600 .8rem 'Inter', sans-serif; color: #fff; background: #12162E; cursor: pointer; } .pl-todo[hidden] { display: none; }
@media (prefers-reduced-motion: reduce) { .slt { animation: none; transition: none; } }
.pl-confeti { position: fixed; inset: 0; z-index: 1000003; pointer-events: none; }
@media (max-width: 640px) { .pl-dock { right: 10px; bottom: 12px; } #pl-toasts { right: 10px; top: 10px; } .slt-m { gap: .32rem; padding: .5rem .7rem; } .slt-m time { font-size: .76rem; } }

/* Los marcos que solo ejecutan código (ver script()) no ocupan espacio */
[data-testid="stElementContainer"]:has(iframe[srcdoc^="<!--pl-oculto-->"]), [data-testid="element-container"]:has(iframe[srcdoc^="<!--pl-oculto-->"]) {
  position: absolute !important; width: 0 !important; height: 0 !important; margin: 0 !important; overflow: hidden !important; }


/* Ganchos invisibles de marcador (football.py) y panel oculto cuando hay un diálogo abierto (p. ej. «Abrir tabla en grande») */
[data-testid="stElementContainer"]:has(.pl-hook), [data-testid="element-container"]:has(.pl-hook) {
  position: absolute !important; width: 0 !important; height: 0 !important; margin: 0 !important; overflow: hidden !important; }
.pl-hook { display: none; }
html:has([role="dialog"]) .pl-dock { opacity: 0; pointer-events: none; transition: opacity .2s ease; }

/* Quien prefiere menos movimiento: sin nada de esto */
@media (prefers-reduced-motion: reduce) {
  #pl-aurora, #pl-load::before, .pl-punto::after, .pl-rip, .pl-confeti { display: none !important; }
}
</style>
"""

_JS = r"""
<script>
(function () {
  const P = window.parent, D = P && P.document, V = 15;
  if (!P || !D) return;
  if (P.__pl && P.__pl.v === V) return;                         // ya instalado: no se duplica en cada ejecución de Streamlit
  if (P.__pl && P.__pl.destroy) { try { P.__pl.destroy(); } catch (e) {} }

  const root = D.documentElement, clean = [], timers = [];
  const on = (t, ev, fn, o) => { t.addEventListener(ev, fn, o); clean.push(() => t.removeEventListener(ev, fn, o)); };
  const store = { get(k, d) { try { const v = P.localStorage.getItem(k); return v === null ? d : v; } catch (e) { return d; } },
                  set(k, v) { try { P.localStorage.setItem(k, v); } catch (e) {} } };
  const reduce = P.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const fino = P.matchMedia('(hover: hover) and (pointer: fine)').matches;
  const debil = (P.navigator.hardwareConcurrency || 8) <= 2 || (P.navigator.deviceMemory || 8) <= 2;
  const est = { snd: store.get('pl_snd', '1') === '1', fx: store.get('pl_fx', debil ? '0' : '1') === '1' };
  const ligero = () => !est.fx || reduce;
  const aplicarFx = () => root.classList.toggle('pl-lite', ligero());
  aplicarFx();

  // Las tablas quedan fuera de todo efecto
  const NO = '.tabla-wrap, .tabla, .tg-wrap, [data-testid="stDataFrame"], [data-testid="stTable"]';
  const mk = (tag, cls, txt) => { const e = D.createElement(tag); if (cls) e.className = cls; if (txt) e.textContent = txt; return e; };

  // ---------------------------------------------------------------- Sonido (Web Audio, sin archivos)
  let ctx = null, master = null;
  function audio() {
    if (ctx) return ctx;
    const AC = P.AudioContext || P.webkitAudioContext; if (!AC) return null;
    ctx = new AC();
    const comp = ctx.createDynamicsCompressor(); master = ctx.createGain(); master.gain.value = .5;
    master.connect(comp); comp.connect(ctx.destination); return ctx;
  }
  function tono(f0, f1, dur, tipo, vol, retraso) {
    const t = ctx.currentTime + (retraso || 0), o = ctx.createOscillator(), g = ctx.createGain();
    o.type = tipo; o.frequency.setValueAtTime(f0, t); if (f1) o.frequency.exponentialRampToValueAtTime(f1, t + dur);
    g.gain.setValueAtTime(.0001, t); g.gain.exponentialRampToValueAtTime(vol, t + .008); g.gain.exponentialRampToValueAtTime(.0001, t + dur);
    o.connect(g); g.connect(master); o.start(t); o.stop(t + dur + .03);
  }
  const SND = {
    tick:   () => tono(1900, 1500, .03, 'sine', .035),
    click:  () => { tono(540, 820, .07, 'triangle', .2); tono(1200, 0, .04, 'sine', .05, .01); },
    on:     () => { tono(523, 0, .09, 'sine', .18); tono(784, 0, .13, 'sine', .18, .07); },
    off:    () => { tono(784, 0, .09, 'sine', .16); tono(523, 0, .13, 'sine', .16, .07); },
    ok:     () => { tono(523, 0, .1, 'triangle', .18); tono(659, 0, .1, 'triangle', .18, .07); tono(988, 0, .18, 'triangle', .18, .14); },
    alerta: () => { tono(880, 0, .12, 'sine', .22); tono(1175, 0, .14, 'sine', .22, .12); tono(1760, 0, .32, 'triangle', .16, .26); },
    // los avisos que creas tú en 🔔 Avisos: campanita ascendente («ding-ding-dong»), cálida y redonda
    aviso:  () => { tono(659, 0, .16, 'sine', .2); tono(880, 0, .16, 'sine', .2, .12); tono(1319, 0, .42, 'triangle', .18, .24); tono(2637, 0, .3, 'sine', .05, .24); },
    // las alertas por líneas (publicada, movida): un deslizamiento doble más grave y seco, que no se confunde con el de arriba
    linea:  () => { tono(330, 660, .11, 'triangle', .24); tono(495, 990, .11, 'triangle', .24, .12); tono(330, 0, .2, 'sine', .14, .26); },
    gol:    () => { [523, 659, 784, 1047].forEach((f, i) => tono(f, 0, .3, 'triangle', .22, i * .09)); tono(1568, 0, .6, 'sine', .12, .4); tono(262, 0, .7, 'sawtooth', .05, 0); }
  };
  function sonar(n) {
    if (!est.snd) return; const c = audio(); if (!c) return;
    if (c.state === 'suspended') c.resume();
    const f = SND[n]; if (f) f();
  }
  on(D, 'pointerdown', () => { if (est.snd) { const c = audio(); if (c && c.state === 'suspended') c.resume(); } }, { passive: true, capture: true });

  // ---------------------------------------------------------------- Voz (la del navegador o del celular, en español)
  const S = P.speechSynthesis, Frase = P.SpeechSynthesisUtterance;
  let voz = null, enCola = 0, vozLista = false;
  const REGION = ['es-cl', 'es-419', 'es-mx', 'es-us', 'es-ar', 'es-co', 'es-es'];
  function elegirVoz() {                                    // primero las voces naturales; entre ellas, las de Latinoamérica
    if (!S) return;
    const rango = v => { const i = REGION.indexOf(v.lang.toLowerCase().replace('_', '-')); return (/natural|neural|online/i.test(v.name) ? 0 : 10) + (i < 0 ? 7 : i); };
    voz = S.getVoices().filter(v => /^es([-_]|$)/i.test(v.lang)).sort((a, b) => rango(a) - rango(b))[0] || null;
  }
  if (S) { elegirVoz(); try { on(S, 'voiceschanged', elegirVoz); } catch (e) {} }
  function hablar(texto) {
    if (!est.snd || !S || !Frase || !texto || enCola >= 3) return;          // más de 3 esperando: lo demás ya está en pantalla
    const u = new Frase(String(texto).slice(0, 260));
    u.lang = voz ? voz.lang : 'es-ES'; if (voz) u.voice = voz; u.rate = 1.03;
    enCola++; u.onend = u.onerror = () => { enCola = Math.max(0, enCola - 1); };
    if (S.paused) S.resume();
    S.speak(u);
  }
  function callar() { if (S) S.cancel(); enCola = 0; }
  on(D, 'pointerdown', () => {                              // el celular solo deja hablar después de un toque: se «abre» la voz en silencio
    if (vozLista || fino || !S || !Frase) return;
    vozLista = true; try { const u = new Frase(' '); u.volume = 0; S.speak(u); } catch (e) {}
  }, { passive: true, capture: true });

  // ---------------------------------------------------------------- Clic: sonido + onda
  const CLIC = '.stButton button, [data-testid="stButtonGroup"] button, .stDownloadButton button, [data-baseweb="tab"], label[data-baseweb="radio"], [data-testid="stCheckbox"] label, [data-testid="stToggle"] label, [data-baseweb="select"]';
  const ONDA = '.stButton button, [data-testid="stButtonGroup"] button, .stDownloadButton button, [data-baseweb="tab"], label[data-baseweb="radio"]';
  function onda(el, e) {
    if (ligero()) return;
    const r = el.getBoundingClientRect(), s = Math.max(r.width, r.height) * 2, i = mk('span', 'pl-rip');
    i.style.cssText = `width:${s}px;height:${s}px;left:${e.clientX - r.left - s / 2}px;top:${e.clientY - r.top - s / 2}px`;
    el.appendChild(i); timers.push(setTimeout(() => i.remove(), 650));
  }
  on(D, 'pointerdown', e => {
    const t = e.target; if (!t || !t.closest || t.closest(NO)) return;
    const el = t.closest(CLIC); if (!el || el.disabled || el.getAttribute('aria-disabled') === 'true') return;
    if (el.matches(ONDA)) onda(el, e);
    if (el.closest('[data-testid="stCheckbox"], [data-testid="stToggle"]')) sonar('on');
    else if (el.matches('[kind="primary"], [data-testid="stBaseButton-primary"]')) sonar('ok');
    else sonar('click');
  }, { passive: true, capture: true });

  // Tictac muy suave al pasar por controles
  const HOVER = '.stButton button, [data-testid="stButtonGroup"] button, [data-baseweb="tab"], label[data-baseweb="radio"]';
  let ultHover = null, ultTick = 0;
  on(D, 'pointerover', e => {
    if (!fino || !est.snd) return;
    const t = e.target; if (!t || !t.closest || t.closest(NO)) return;
    const el = t.closest(HOVER); if (!el || el === ultHover) return;
    ultHover = el; const n = performance.now(); if (n - ultTick < 70) return; ultTick = n; sonar('tick');
  }, { passive: true });

  // ---------------------------------------------------------------- Foco de luz + inclinación 3D (un solo rAF)
  // El sitio de la tarjeta se mide EN REPOSO y manda mientras el mouse siga dentro: medirla ya inclinada (o soltarla porque al inclinarse
  // se corrió de debajo del mouse) la hacía temblar.
  const GLOW = '[data-testid="stMetric"], .tarjeta', TILT = '.hoy-card';
  let raf = 0, px = 0, py = 0, pt = null, inclinada = null, sitio = null;
  function soltar() { if (inclinada) { inclinada.style.transform = ''; inclinada.style.willChange = ''; inclinada = null; } }
  function cuadro() {
    raf = 0; const t = pt; if (!t || !t.closest) return;
    if (t.closest(NO)) { soltar(); return; }
    const g = t.closest(GLOW);
    if (g) { const r = g.getBoundingClientRect(); g.style.setProperty('--mx', (px - r.left) + 'px'); g.style.setProperty('--my', (py - r.top) + 'px'); }
    const sigue = inclinada && inclinada.isConnected && px >= sitio.left && px <= sitio.right && py >= sitio.top && py <= sitio.bottom;
    const c = sigue ? inclinada : t.closest(TILT);
    if (c !== inclinada) { soltar(); inclinada = c; if (c) { sitio = c.getBoundingClientRect(); c.style.willChange = 'transform'; } }
    if (c) {
      const r = sitio, x = (px - r.left) / r.width - .5, y = (py - r.top) / r.height - .5, m = Math.min(6, 2600 / r.width);
      c.style.transform = `perspective(1000px) rotateX(${(-y * m).toFixed(2)}deg) rotateY(${(x * m).toFixed(2)}deg) translateY(-3px)`;
    }
  }
  on(D, 'pointermove', e => {
    if (!fino || ligero()) return;
    px = e.clientX; py = e.clientY; pt = e.target; if (!raf) raf = P.requestAnimationFrame(cuadro);
  }, { passive: true });
  on(root, 'pointerleave', soltar);

  // ---------------------------------------------------------------- Aurora, barras, panel
  const aurora = mk('div'); aurora.id = 'pl-aurora'; aurora.setAttribute('aria-hidden', 'true'); aurora.append(mk('i'), mk('i')); D.body.prepend(aurora);
  const carga = mk('div'); carga.id = 'pl-load'; carga.setAttribute('aria-hidden', 'true'); D.body.appendChild(carga);
  const prog = mk('div'); prog.id = 'pl-scroll'; prog.setAttribute('aria-hidden', 'true'); const barra = mk('i'); prog.appendChild(barra); D.body.appendChild(prog);

  const dock = mk('div', 'pl-dock'); dock.setAttribute('role', 'toolbar'); dock.setAttribute('aria-label', 'Sonido y efectos');
  const bSnd = mk('button'), bFx = mk('button'), bUp = mk('button', 'sube', '⬆️');
  [bSnd, bFx, bUp].forEach(b => b.type = 'button');
  bUp.title = 'Volver arriba'; bUp.setAttribute('aria-label', 'Volver arriba');
  function pintarDock() {
    bSnd.textContent = est.snd ? '🔊' : '🔇'; bSnd.classList.toggle('off', !est.snd);
    bSnd.title = est.snd ? 'Sonido y voz activados (clic para silenciar)' : 'Sonido y voz silenciados (clic para activar)'; bSnd.setAttribute('aria-label', bSnd.title);
    bFx.textContent = est.fx ? '✨' : '⚡'; bFx.classList.toggle('off', !est.fx);
    bFx.title = est.fx ? 'Efectos completos (clic para modo ligero)' : 'Modo ligero (clic para efectos completos)'; bFx.setAttribute('aria-label', bFx.title);
  }
  bSnd.onclick = () => { est.snd = !est.snd; store.set('pl_snd', est.snd ? '1' : '0'); pintarDock(); if (est.snd) sonar('on'); else callar(); };
  bFx.onclick = () => { est.fx = !est.fx; store.set('pl_fx', est.fx ? '1' : '0'); aplicarFx(); soltar(); pintarDock(); sonar(est.fx ? 'on' : 'off'); };
  dock.append(bSnd, bFx, bUp); D.body.appendChild(dock); pintarDock();

  let scroller = null, rafS = 0;
  const ES_SCROLL = '[data-testid="stMain"], section.main, [data-testid="stAppViewContainer"]';
  function pintarScroll() {
    rafS = 0; const s = scroller || root, max = s.scrollHeight - s.clientHeight, p = max > 0 ? s.scrollTop / max : 0;
    barra.style.transform = `scaleX(${Math.min(1, Math.max(0, p)).toFixed(4)})`; bUp.classList.toggle('ver', s.scrollTop > 500);
  }
  on(D, 'scroll', e => {
    soltar();                                                   // al bajar la página, el sitio medido ya no vale
    const t = e.target === D ? root : e.target;
    if (t.nodeType === 1 && (t === root || (t.matches && t.matches(ES_SCROLL)))) { scroller = t; if (!rafS) rafS = P.requestAnimationFrame(pintarScroll); }
  }, { passive: true, capture: true });
  bUp.onclick = () => { (scroller || root).scrollTo({ top: 0, behavior: 'smooth' }); sonar('click'); };

  // La barra de Streamlit (Share, estrella…) va de borde a borde y, con fondo, tapaba el comienzo de la barra para bajar: mide cuánto
  // ocupa esa barra y la cabecera termina justo antes (--pl-barra, ver _CSS). Sin barra visible (celular, Mac) queda en 0.
  let rsB = null, vistoB = null, anchoB = -1;
  function medirBarra() {
    const s = D.querySelector('[data-testid="stMain"]') || D.querySelector('section.main');
    const w = s ? Math.max(0, Math.round(s.getBoundingClientRect().width - s.clientWidth)) : 0;
    if (w !== anchoB) { anchoB = w; root.style.setProperty('--pl-barra', w + 'px'); }
    if (s && s !== vistoB && P.ResizeObserver) { if (rsB) rsB.disconnect(); rsB = new P.ResizeObserver(medirBarra); rsB.observe(s); vistoB = s; }
  }
  medirBarra(); on(P, 'resize', medirBarra);
  clean.push(() => { if (rsB) rsB.disconnect(); root.style.removeProperty('--pl-barra'); });
  on(D, 'visibilitychange', () => root.classList.toggle('pl-pausa', D.hidden));

  // ---------------------------------------------------------------- Avisos y confeti
  const cont = mk('div'); cont.id = 'pl-toasts'; cont.setAttribute('aria-live', 'polite'); D.body.appendChild(cont);
  const bTodo = mk('button', 'pl-todo', 'Cerrar todo'); bTodo.type = 'button'; bTodo.hidden = true; cont.appendChild(bTodo);
  const activos = () => Array.from(cont.querySelectorAll('.slt:not(.sale)'));
  const refTodo = () => { bTodo.hidden = activos().length < 2; };
  function cerrar(t, rapido) {
    if (!t || !t.isConnected || t.classList.contains('sale')) return;
    t.style.height = t.offsetHeight + 'px'; void t.offsetHeight;          // fija la altura para que los demás avisos se junten suave al irse este
    t.classList.add('sale'); refTodo();
    timers.push(setTimeout(() => { t.remove(); refTodo(); }, rapido ? 60 : 400));
  }
  bTodo.addEventListener('click', () => { activos().forEach(t => cerrar(t)); sonar('tick'); });
  function colocar(t, ms) {                                   // pone un aviso en pantalla: se quita solo, o con la ✕
    ms = ms || 5200;
    while (activos().length >= 4) cerrar(activos().pop(), true);          // el más nuevo va arriba: se va el último
    const x = mk('button', 'slt-x', '\u2715'); x.type = 'button'; x.title = 'Cerrar'; x.setAttribute('aria-label', 'Cerrar aviso');
    x.addEventListener('click', e => { e.stopPropagation(); sonar('tick'); cerrar(t); });
    t.append(x); cont.prepend(t); refTodo();
    // El tiempo corre SOLO mientras el mouse (o el foco del teclado) no está encima; al soltarlo sigue por donde iba.
    let resta = ms, ini = performance.now(), h = setTimeout(() => cerrar(t), resta);
    const pausar = () => { if (!h) return; clearTimeout(h); h = 0; resta -= performance.now() - ini; };
    const seguir = () => { if (h || !t.isConnected || t.classList.contains('sale')) return; ini = performance.now(); h = setTimeout(() => cerrar(t), Math.max(1500, resta)); };
    t.addEventListener('pointerenter', pausar); t.addEventListener('pointerleave', seguir);
    t.addEventListener('focusin', pausar); t.addEventListener('focusout', seguir);
    t.addEventListener('keydown', e => { if (e.key === 'Escape') cerrar(t); });
  }
  function aviso(emoji, partes, ms) {
    const t = mk('div', 'slt breve'), d = mk('div'); t.append(mk('span', 'slt-emo', emoji), d);
    partes.forEach(p => d.append(p.b ? mk('b', '', p.t) : D.createTextNode(p.t)));
    colocar(t, ms);
  }
  function confeti(x, y) {
    if (ligero()) return;
    const cv = mk('canvas', 'pl-confeti'); cv.width = P.innerWidth; cv.height = P.innerHeight; D.body.appendChild(cv);
    const g = cv.getContext('2d'), dep = (P.getComputedStyle(root).getPropertyValue('--pl-sport') || '').trim() || '#F26B21';
    const cs = [dep, '#F5B921', '#4F46E5', '#22C55E', '#EF4444', '#38BDF8'];
    const ps = Array.from({ length: 70 }, () => ({ x, y, vx: (Math.random() - .5) * 10, vy: -Math.random() * 9 - 3, w: 5 + Math.random() * 5, h: 3 + Math.random() * 4,
                                                   r: Math.random() * 6, vr: (Math.random() - .5) * .5, c: cs[Math.random() * cs.length | 0] }));
    let n = 0;
    (function bucle() {
      g.clearRect(0, 0, cv.width, cv.height); n++;
      ps.forEach(p => { p.vy += .28; p.vx *= .99; p.x += p.vx; p.y += p.vy; p.r += p.vr;
        g.save(); g.translate(p.x, p.y); g.rotate(p.r); g.globalAlpha = Math.max(0, 1 - n / 80); g.fillStyle = p.c; g.fillRect(-p.w / 2, -p.h / 2, p.w, p.h); g.restore(); });
      if (n < 80 && cv.isConnected) P.requestAnimationFrame(bucle); else cv.remove();
    })();
  }


  // ---------------------------------------------------------------- Alertas de favoritos (las envía alertas.py)
  let vistas = []; try { vistas = JSON.parse(store.get('pl_alertas', '[]')) || []; } catch (e) { vistas = []; }
  function notificar(a) {
    const N = P.Notification; if (!N || N.permission !== 'granted') return;
    try { const n = new N(a.titulo || 'Aviso', { body: a.cuerpo || a.texto || '', tag: a.id, icon: a.icono || undefined }); n.onclick = () => { P.focus(); n.close(); }; } catch (e) {}
  }
  const dur = t => Math.min(20000, Math.max(9000, 5500 + (t.textContent || '').length * 55));   // más texto, más tiempo para leerlo
  // Un clic en el aviso que vuelve a Python: alertas.py tiene un campo escondido en la barra lateral («av_orden»); se llena como si se
  // escribiera y se confirma con Enter. La hora va al final para que el mismo clic dos veces también cuente.
  function ordenar(orden) {
    const i = D.querySelector('.st-key-av_orden input'); if (!i) return false;
    Object.getOwnPropertyDescriptor(P.HTMLInputElement.prototype, 'value').set.call(i, orden + ':' + Date.now());
    i.dispatchEvent(new P.Event('input', { bubbles: true }));
    i.dispatchEvent(new P.KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
    return true;
  }
  // «Desactivar este aviso»: pone en pausa la regla de 🔔 Avisos que lo mandó (allí se vuelve a activar); «Deshacer» la reactiva.
  function apagador(a) {
    const w = mk('div', 'slt-o');
    const pintar = (apagado, foco) => {
      const b = mk('button', 'slt-ob', apagado ? 'Deshacer' : 'Desactivar este aviso'); b.type = 'button';
      b.title = apagado ? 'Volver a activarlo' : 'No avisar más de «' + (a.regla_txt || 'esto') + '». Se vuelve a activar en 🔔 Avisos.';
      b.addEventListener('click', e => {
        e.stopPropagation(); sonar('tick');
        if (ordenar((apagado ? 'on:' : 'off:') + a.regla)) pintar(!apagado, true);
        else w.replaceChildren(mk('span', 'slt-on', 'No se pudo desde aquí: desactívalo en 🔔 Avisos.'));
      });
      w.replaceChildren(...(apagado ? [mk('span', 'slt-on', '🔕 Desactivado'), b] : [b]));
      if (foco) b.focus();
    };
    pintar(false, false);
    return w;
  }
  function img(src, cls, alt, falla) { const i = mk('img', cls); i.alt = alt || ''; i.referrerPolicy = 'no-referrer'; i.onerror = falla || (() => i.remove()); i.src = src; return i; }
  // Los datos los arman alertas.py, reglas.py y avisos.py: jugador o equipos, titulo2 (lo que pasó), lineas, chips, movs, barras y reloj.
  function tarjeta(a) {
    const eqs = a.equipos || [], j = a.jugador, eq = (j && j.equipo) || eqs.find(e => e.fav) || (a.general ? {} : eqs[0]) || {};   // general: del partido, con su emoji
    const t = mk('div', 'slt'), f = mk('div', 'slt-f'), c = mk('div', 'slt-c');
    t.setAttribute('role', 'status'); if (eq.color) t.style.setProperty('--eq', eq.color);
    const emoji = () => f.replaceChildren(mk('span', 'slt-emo', a.emoji || '\uD83D\uDD14'));
    const escudo = () => { f.className = 'slt-f'; if (eq.url) f.replaceChildren(img(eq.url, 'slt-esc', eq.nombre, emoji)); else emoji(); };
    if (j && j.foto) { f.classList.add('foto'); f.append(img(j.foto, 'slt-foto', j.nombre, escudo)); } else escudo();

    const quien = j ? j.nombre : a.kicker, grande = a.titulo2 || a.titulo || 'Aviso';
    if (quien) c.append(mk('div', 'slt-q', quien));
    c.append(mk('div', 'slt-g' + (grande.length > 24 ? ' largo' : ''), grande));
    (a.v === 2 ? [j && j.sub, a.sub] : [a.texto]).forEach(s => { if (s) c.append(mk('div', 'slt-t', s)); });
    if (a.chips && a.chips.length) {
      const k = mk('div', 'slt-k');
      a.chips.forEach(x => { const s = mk('span', x.c || ''); if (x.k) s.append(mk('i', '', x.k)); s.append(D.createTextNode(x.t)); k.append(s); });
      c.append(k);
    }
    if (a.barras && a.barras.items && a.barras.items.length) {          // un partido por barra (verde = cumplió) y la línea punteada
      const its = a.barras.items, ln = parseFloat(a.barras.linea), b = mk('div', 'slt-b');
      const tope = Math.max(ln || 0, ...its.map(x => Number(x.v) || 0), 1);
      its.forEach(x => { const s = mk('span', x.ok ? 'ok' : ''); s.title = x.t || ''; s.style.height = Math.max(6, 100 * (Number(x.v) || 0) / tope) + '%'; s.append(mk('small', '', String(x.v))); b.append(s); });
      if (isFinite(ln)) { const h = mk('hr'); h.style.bottom = 100 * ln / tope + '%'; b.append(h); }
      c.append(b);
    }
    (a.movs || []).forEach(m => {
      const w = mk('div', 'slt-mv');
      w.append(m.etiqueta, mk('s', '', m.de), mk('b', '', m.a), mk('em', m.sube ? 'sube' : '', (m.sube ? '\u25B2 ' : '\u25BC ') + m.delta)); c.append(w, mk('div', 'slt-t', m.texto));
    });
    (a.lineas || []).forEach(s => c.append(mk('div', 'slt-t', s)));
    if (a.regla) c.append(apagador(a));                                 // los de 🔔 Avisos (avisos.py)
    t.append(f, c);
    if (eqs.length === 2) {                                             // el resultado: escudo, equipo y puntos de cada lado
      const m = mk('div', 'slt-m'), [x, y] = eqs, hay = x.p !== undefined && x.p !== null && y.p !== undefined && y.p !== null;
      const lado = (e, otro, izq) => { const s = [e.url ? img(e.url, '', '') : '', mk('span', '', e.abrev)]; if (hay) s.push(mk('b', e.p < otro.p ? 'pierde' : '', String(e.p))); return izq ? s : s.reverse(); };
      m.append(...lado(x, y, true), mk('i', '', hay ? '\u2013' : a.sede || '\u2013'), ...lado(y, x, false));
      if (a.reloj) m.append(mk('time', '', a.reloj));
      t.append(m);
    }
    return t;
  }
  // Con ScoreLine abierta en varias pestañas, cada una recibe el aviso: la tarjeta sale en todas, pero el sonido, la voz y la
  // notificación solo en UNA (antes se oía una vez por pestaña). Las pestañas se turnan con un candado del navegador y apuntan en
  // localStorage lo que ya sonó. Una pestaña donde nunca tocaste nada casi nunca puede sonar (lo frena el navegador): espera 4 s por si
  // otra pestaña lo toma (todas leen el canal cada 2 s) y, si ninguna lo hizo, lo intenta ella.
  function unaVez(a, fn) {
    const act = P.navigator.userActivation, L = P.navigator.locks;
    const tomar = forzar => {
      if (!forzar && act && !act.hasBeenActive) { timers.push(setTimeout(() => pedir(true), 4000)); return; }
      let d = []; try { d = JSON.parse(store.get('pl_sonados', '[]')) || []; } catch (e) { d = []; }
      const ahora = Date.now(), txt = a.voz && !/^(ejemplo|prueba):/.test(a.id) ? 'voz:' + a.voz : '';
      d = d.filter(x => Array.isArray(x) && ahora - x[1] < 6 * 3600e3);
      if (d.some(x => x[0] === a.id || (txt && x[0] === txt && ahora - x[1] < 90e3))) return;     // y la misma frase, no dos veces seguidas
      d.push([a.id, ahora]); if (txt) d.push([txt, ahora]);
      store.set('pl_sonados', JSON.stringify(d.slice(-300)));
      est.snd = store.get('pl_snd', '1') === '1';                    // si lo silenciaste en otra pestaña
      fn();
    };
    const pedir = forzar => { if (L && L.request) L.request('pl-sonados', () => tomar(forzar)).catch(() => tomar(forzar)); else tomar(forzar); };
    pedir(false);
  }
  function alertas(items) {
    (items || []).forEach(a => {
      if (!a || !a.id || vistas.indexOf(a.id) !== -1) return;       // el navegador recuerda lo que ya mostró: nunca se repite
      vistas.push(a.id);
      const t = tarjeta(a); colocar(t, dur(t));
      unaVez(a, () => {
        sonar(a.sonido || 'alerta');                                 // cada aviso puede traer su propio sonido
        if (a.voz) timers.push(setTimeout(() => hablar(a.voz), a.sonido === 'gol' ? 1300 : 800));   // la voz, cuando termina el sonido
        notificar(a);
      });
      if (a.confeti) confeti(P.innerWidth / 2, P.innerHeight * .4);
    });
    store.set('pl_alertas', JSON.stringify(vistas.slice(-300)));
  }

  // ---------------------------------------------------------------- Marcadores en vivo: detectar cambios
  const visto = new Map();
  function puntaje(card) { return Array.from(card.querySelectorAll('.hoy-marc > span:not(.sep)')).map(s => s.textContent.trim()).join(' - '); }
  function celebrar(el, nombres, marcador) {
    sonar('gol'); aviso('🏆', [{ t: 'Cambio de marcador: ' }, { t: nombres + '  ' + marcador, b: true }]);
    const r = el.getBoundingClientRect(); confeti(r.left + r.width / 2, r.top + r.height / 2);
    el.classList.remove('pl-gol'); void el.offsetWidth; el.classList.add('pl-gol');
    const m = el.querySelector('.hoy-marc'); if (m) { m.classList.remove('ef-flash'); void m.offsetWidth; m.classList.add('ef-flash'); }
  }
  function revisar() {
    D.querySelectorAll('.hoy-card').forEach(card => {
      const noms = Array.from(card.querySelectorAll('.hoy-nom')).map(n => n.textContent.trim()); if (noms.length < 2) return;
      const clave = noms.join('|'), nuevo = puntaje(card); if (!nuevo) return;
      const antes = visto.get(clave); visto.set(clave, nuevo);
      if (antes !== undefined && antes !== nuevo) celebrar(card, noms.join(' vs '), nuevo);
    });
    D.querySelectorAll('[data-pl-score]').forEach(el => {                      // gancho genérico para otros paneles (fútbol, tenis...)
      const clave = 'x:' + (el.dataset.plId || el.id); const nuevo = el.textContent.trim(); if (!clave || !nuevo) return;
      const antes = visto.get(clave); visto.set(clave, nuevo);
      if (antes !== undefined && antes !== nuevo) celebrar(el, el.dataset.plNombre || 'Marcador', nuevo);
    });
  }
  let pend = 0;
  const mo = new MutationObserver(() => { if (!pend) pend = setTimeout(() => { pend = 0; revisar(); medirBarra(); }, 250); });   // solo agenda; el trabajo va con retraso
  mo.observe(D.body, { childList: true, subtree: true });
  timers.push(setTimeout(revisar, 600));

  P.__pl = { v: V, play: sonar, confetti: confeti, toast: aviso, alertas: alertas, hablar: hablar,
    destroy() { clean.forEach(f => f()); timers.forEach(clearTimeout); mo.disconnect(); soltar(); callar();
      [aurora, carga, prog, dock, cont].forEach(n => n.remove()); root.classList.remove('pl-lite', 'pl-pausa'); delete P.__pl; } };
})();
</script>
"""


def marco(html: str, alto: int):
    """HTML con JavaScript dentro de la página. `st.iframe` (Streamlit 1.56+) reemplaza a `components.v1.html`, que Streamlit va a retirar."""
    if hasattr(st, "iframe"):
        st.iframe(html, height=alto)
    else:
        import streamlit.components.v1 as components
        components.html(html, height=alto)


def script(codigo: str):
    """Ejecuta un <script> en la página sin ocupar espacio: _CSS esconde el marco por su primera línea (st.iframe no admite altura 0)."""
    marco("<!--pl-oculto-->" + codigo, 1)


def aplicar(seccion=None, indice: int = 0):
    """Inyecta el CSS (en cada ejecución) y el script (una sola vez; el propio script evita duplicarse)."""
    st.markdown(_CSS.replace("__IDX__", str(int(indice))), unsafe_allow_html=True)
    script(_JS)
