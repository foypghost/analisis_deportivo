"""Pantalla «🔔 Avisos»: eliges un partido y tocas lo que quieres vigilar (o lo escribes), y la app te avisa cuando pasa. El motor está en avisos.py.

Todo va en tarjetas índigo oscuras (el mismo diseño que la ficha de Fútbol → Jugador):
  · Crear un aviso: la lista de partidos de hoy (escudos, marcador al centro, minuto y liga con su bandera) con buscador en vivo y filtro
    «En vivo / Más tarde / Todos»; al elegir uno, lo que se puede vigilar con cómo va, de quién y cuándo avisar.
  · Tus avisos: una tarjeta por partido, cada aviso con su estado y una barra de cuánto falta.
  · Lo último que te avisé, cómo suena y el celular.
"""
import inspect
import re
import time
from html import escape as e

import streamlit as st

import alertas
import avisos
import football
import football_espn
import movimiento
from common import normalizar
from football_proximos import _PAIS_ISO, _nombre_corto

_TARJETA = ("border:1px solid rgba(165,180,252,.22);"
            "background:radial-gradient(760px 320px at 0% 0%,rgba(99,102,241,.36),transparent 62%),"
            "radial-gradient(700px 360px at 100% 100%,rgba(139,92,246,.28),transparent 62%),"
            "radial-gradient(520px 260px at 100% 0%,rgba(56,189,248,.10),transparent 65%),linear-gradient(160deg,#0f172a 0%,#1e1b4b 55%,#2b1d66 100%);"
            "box-shadow:0 24px 52px -26px rgba(30,27,75,.7),inset 0 1px 0 rgba(255,255,255,.07)")

_CSS = """<style>
/* ================= tarjetas índigo: todo lo que lleva la clave av_k_ ================= */
[class*="st-key-av_k_"]{container:avk/inline-size;position:relative;gap:14px !important;margin:2px 0 6px;padding:22px 24px 20px;overflow:hidden;
  border-radius:22px;__TARJETA__;color:#e2e8ff}
.st-key-av_k_crea{padding-top:24px;border-radius:26px}
.st-key-av_k_crea::before{content:"";position:absolute;left:0;right:0;top:0;height:3px;z-index:1;pointer-events:none;
  background:linear-gradient(90deg,#6366f1 0%,#8b5cf6 55%,#38bdf8 100%)}
[class*="st-key-av_k_"] [data-testid="stMarkdownContainer"]{color:#e2e8ff}
[class*="st-key-av_k_"] [data-testid="stMarkdownContainer"] :is(p,li,strong){color:inherit}
[class*="st-key-av_k_"] [data-testid="stMarkdownContainer"] a{color:#a5b4fc}
[class*="st-key-av_k_"] [data-testid="stCaptionContainer"],[class*="st-key-av_k_"] [data-testid="stCaptionContainer"] p{color:rgba(226,232,255,.6) !important}
[class*="st-key-av_k_"] [data-testid="stWidgetLabel"] p{font:700 .72rem/1.2 'Inter',system-ui,sans-serif !important;letter-spacing:.08em;text-transform:uppercase;
  color:rgba(226,232,255,.6) !important}
[class*="st-key-av_k_"] [data-testid="stWidgetLabel"] svg{stroke:rgba(226,232,255,.55)}
/* los bloques de HTML de esta página: sin el margen negativo que el estilo general pone bajo cada texto (cortaba las filas) */
[data-testid="stMarkdownContainer"]:has(> :is(.avm,.avh,.avg,.av-fila,.av-tit,.av-pk,.av-ult,.av-nada,.av-h,.av-vacio)){margin-bottom:0 !important}
.av-tit{display:flex;align-items:baseline;justify-content:space-between;gap:6px 12px;flex-wrap:wrap}
.av-tit .av-tt{font:800 1.3rem/1.2 'Plus Jakarta Sans','Inter',sans-serif;color:#fff;letter-spacing:-.005em}
.av-tit .av-tt.chico{font-size:1rem}
.av-tit span:not(.av-tt){font-size:.84rem;color:rgba(226,232,255,.6)}
/* ---- pestañas ---- */
[class*="st-key-av_k_"] [role="tablist"]{gap:4px;border-bottom:1px solid rgba(255,255,255,.1) !important;box-shadow:none !important}
[class*="st-key-av_k_"] [role="tab"]{padding:8px 12px 10px !important;background:transparent !important;color:rgba(226,232,255,.6) !important}
[class*="st-key-av_k_"] [role="tab"] p{font-weight:600 !important;color:inherit !important}
[class*="st-key-av_k_"] [role="tab"][aria-selected="true"]{color:#fff !important}
[class*="st-key-av_k_"] [role="tab"]:hover{color:#fff !important}
[class*="st-key-av_k_"] [data-baseweb="tab-highlight"]{background:#a5b4fc !important;height:2px !important}
[class*="st-key-av_k_"] [data-baseweb="tab-border"]{background:rgba(255,255,255,.1) !important}
/* ---- campos de texto y número: cristal oscuro ---- */
[class*="st-key-av_k_"] :is([data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"]){min-height:44px;border:1px solid rgba(255,255,255,.18) !important;
  border-radius:14px !important;background:rgba(255,255,255,.05) !important;box-shadow:none !important;transition:border-color .15s ease,box-shadow .15s ease}
[class*="st-key-av_k_"] :is([data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"]) *{background-color:transparent !important;border:0 !important;box-shadow:none !important}
[class*="st-key-av_k_"] :is([data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"]):hover{border-color:rgba(165,180,252,.5) !important}
[class*="st-key-av_k_"] :is([data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"]):focus-within{border-color:#a5b4fc !important;
  box-shadow:0 0 0 3px rgba(165,180,252,.25),0 0 18px rgba(139,92,246,.3) !important}
[class*="st-key-av_k_"] input{color:#eef0ff !important;-webkit-text-fill-color:#eef0ff;caret-color:#a5b4fc;font-size:.95rem !important}
[class*="st-key-av_k_"] input::placeholder{color:rgba(226,232,255,.45) !important;-webkit-text-fill-color:rgba(226,232,255,.45);opacity:1}
[class*="st-key-av_k_"] [data-testid="InputInstructions"]{display:none}
/* listas desplegables (Streamlit ≤1.65: data-baseweb="select"; 1.67+: role="group") */
[class*="st-key-av_k_"] [data-testid="stSelectbox"] :is([data-baseweb="select"]>div,[role="group"]){min-height:44px;border:1px solid rgba(255,255,255,.18) !important;
  border-radius:14px !important;background:rgba(255,255,255,.05) !important;box-shadow:none !important;transition:border-color .15s ease,box-shadow .15s ease}
[class*="st-key-av_k_"] [data-testid="stSelectbox"] :is([data-baseweb="select"]>div,[role="group"]):hover{border-color:rgba(165,180,252,.5) !important}
[class*="st-key-av_k_"] [data-testid="stSelectbox"] :is([data-baseweb="select"]>div,[role="group"]):focus-within{border-color:#a5b4fc !important;
  box-shadow:0 0 0 3px rgba(165,180,252,.25) !important}
[class*="st-key-av_k_"] [data-testid="stSelectbox"] :is(input,[data-baseweb="select"] div){background:transparent !important;color:#eef0ff !important;-webkit-text-fill-color:#eef0ff}
[class*="st-key-av_k_"] [data-testid="stSelectbox"] :is(button,svg){background:transparent !important;color:#c7d2fe !important;fill:currentColor}
[class*="st-key-av_k_"] [data-testid="stNumberInputContainer"] button{color:#e2e8ff !important}
[class*="st-key-av_k_"] [data-testid="stNumberInputContainer"] button:hover{background:rgba(255,255,255,.08) !important}
.st-key-av_q_buscar input,.st-key-av_texto input{padding-left:44px !important;
  background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23a5b4fc' stroke-width='2' stroke-linecap='round'%3E%3Ccircle cx='11' cy='11' r='6.5'/%3E%3Cpath d='M16 16l4.5 4.5'/%3E%3C/svg%3E") no-repeat 15px 50%/19px !important}
.st-key-av_texto input{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23a5b4fc' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 20h9'/%3E%3Cpath d='M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z'/%3E%3C/svg%3E") !important}
/* ---- botones de opciones (pills y segmentos): cristal; el elegido, en índigo ---- */
[class*="st-key-av_k_"] [data-testid="stButtonGroup"]>div{flex-wrap:wrap;gap:8px}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] [role="radiogroup"]{padding:0;border:0 !important;background:none;box-shadow:none;gap:8px}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] [role="radiogroup"]:has(>[data-variant^="segmented"]){display:flex;width:100% !important;max-width:100% !important;flex-wrap:nowrap;gap:0}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] button{min-height:38px;border:1px solid rgba(255,255,255,.14) !important;border-radius:999px !important;
  background:rgba(255,255,255,.05) !important;color:#e2e8ff !important;box-shadow:none !important;transition:background .15s ease,border-color .15s ease}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] button:hover{border-color:rgba(165,180,252,.6) !important;background:rgba(255,255,255,.09) !important}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] button p{color:inherit !important;font-weight:600 !important;font-variant-numeric:tabular-nums}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] button:is([data-testid$="Active"],[aria-checked="true"],[aria-pressed="true"]){border-color:transparent !important;
  color:#fff !important;background:linear-gradient(135deg,#6366f1,#8b5cf6) !important;box-shadow:0 8px 18px -8px rgba(99,102,241,.8) !important}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] button:focus-visible{outline:2px solid #a5b4fc !important;outline-offset:2px}
/* los segmentos van pegados, como un interruptor de varias posiciones (Streamlit ≤1.65: data-testid; 1.67+: data-variant) */
[class*="st-key-av_k_"] :is([data-testid="stElementContainer"],.element-container,[data-testid="stButtonGroup"]):has(:is([data-testid^="stBaseButton-segmented"],[data-variant^="segmented"])){
  width:100% !important;max-width:100%}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"]:has(:is([data-testid^="stBaseButton-segmented"],[data-variant^="segmented"]))>div{display:flex;gap:0;flex-wrap:nowrap;
  width:100% !important;max-width:100% !important;padding:3px;border-radius:13px;background:rgba(255,255,255,.05);box-shadow:inset 0 0 0 1px rgba(255,255,255,.12)}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] button:is([data-testid^="stBaseButton-segmented"],[data-variant^="segmented"]){flex:1 1 0;min-width:0;min-height:36px;
  margin:0 !important;padding:4px 8px !important;border:0 !important;border-radius:10px !important;background:transparent !important}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] button:is([data-testid^="stBaseButton-segmented"],[data-variant^="segmented"]):is([data-testid$="Active"],[aria-checked="true"]){
  background:linear-gradient(135deg,#6366f1,#8b5cf6) !important}
[class*="st-key-av_k_"] [data-testid="stButtonGroup"] button:is([data-testid^="stBaseButton-segmented"],[data-variant^="segmented"]) :is(p,div,span){min-width:0;overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap;font-size:.86rem}
/* ---- botones normales: cristal; el principal, degradado ---- */
[class*="st-key-av_k_"] button:is([data-testid="stBaseButton-secondary"],[kind="secondary"]){min-height:40px;border:1px solid rgba(255,255,255,.18) !important;
  border-radius:12px !important;background:rgba(255,255,255,.06) !important;color:#eef0ff !important}
[class*="st-key-av_k_"] button:is([data-testid="stBaseButton-secondary"],[kind="secondary"]):hover{border-color:rgba(165,180,252,.6) !important;background:rgba(255,255,255,.1) !important}
[class*="st-key-av_k_"] button:is([data-testid="stBaseButton-secondary"],[kind="secondary"]) p{color:inherit !important}
[class*="st-key-av_k_"] button:is([data-testid="stBaseButton-primary"],[kind="primary"]){min-height:42px;padding:0 22px !important;border:0 !important;border-radius:12px !important;
  background:linear-gradient(135deg,#6366f1,#8b5cf6) !important;color:#fff !important;box-shadow:0 10px 22px -10px rgba(99,102,241,.9) !important}
[class*="st-key-av_k_"] button:is([data-testid="stBaseButton-primary"],[kind="primary"]):hover{filter:brightness(1.08)}
[class*="st-key-av_k_"] button:is([data-testid="stBaseButton-primary"],[kind="primary"]) p{color:#fff !important;font-weight:700 !important}
/* ---- mensajes ---- */
[class*="st-key-av_k_"] [data-testid="stAlert"] :is([data-testid="stAlertContainer"],[role="alert"]){border-radius:14px;background:rgba(255,255,255,.07) !important;
  box-shadow:inset 0 0 0 1px rgba(255,255,255,.12)}
[class*="st-key-av_k_"] [data-testid="stAlert"] :is(p,div){color:#eef0ff !important}
[class*="st-key-av_k_"] [data-testid="stAlertContentSuccess"]{box-shadow:inset 3px 0 0 #34d399}
[class*="st-key-av_k_"] [data-testid="stAlertContentWarning"]{box-shadow:inset 3px 0 0 #fbbf24}
[class*="st-key-av_k_"] [data-testid="stAlertContentInfo"]{box-shadow:inset 3px 0 0 #a5b4fc}
/* ---- interruptores: el texto normal (no como título de campo) y el riel apagado visible sobre el fondo oscuro ---- */
[class*="st-key-av_k_"] [data-testid="stCheckbox"] [data-testid="stWidgetLabel"] p,[class*="st-key-av_k_"] [data-testid="stCheckbox"] p{text-transform:none !important;
  letter-spacing:normal !important;font:600 .94rem/1.35 'Inter',system-ui,sans-serif !important;color:#eef0ff !important}
[class*="st-key-av_k_"] [data-testid="stCheckbox"] label:has(input:not(:checked))>div:first-of-type{background:rgba(255,255,255,.24) !important}
/* ---- código (canal de ntfy) ---- */
[class*="st-key-av_k_"] [data-testid="stCode"] pre{border-radius:12px !important;background:rgba(0,0,0,.28) !important;box-shadow:inset 0 0 0 1px rgba(255,255,255,.1)}
[class*="st-key-av_k_"] [data-testid="stCode"] code{color:#c7d2fe !important}
/* ================= la lista de partidos para elegir ================= */
.st-key-av_q_lista{border-radius:16px;background:rgba(255,255,255,.03);box-shadow:inset 0 0 0 1px rgba(255,255,255,.09)}
.st-key-av_q_lista,.st-key-av_q_lista>div{gap:0 !important}
[class*="st-key-av_m_r_"]{position:relative;gap:0 !important;border-bottom:1px solid rgba(255,255,255,.07)}
[class*="st-key-av_m_r_"]:hover,[class*="st-key-av_m_r_"]:has(button:focus-visible){background:rgba(255,255,255,.06)}
[class*="st-key-av_m_r_"]:has(button:focus-visible){box-shadow:inset 3px 0 0 #a5b4fc}
[class*="st-key-av_m_b_"]{position:absolute !important;inset:0;width:100% !important;height:100% !important}
[class*="st-key-av_m_b_"] :is(.stButton,button,[data-testid="stTooltipHoverTarget"]){width:100% !important;height:100% !important;min-height:0 !important}
[class*="st-key-av_m_b_"] button{opacity:0 !important;cursor:pointer;transform:none !important}
.avm{display:grid;grid-template-columns:68px minmax(0,1fr) 62px minmax(0,1fr) 150px;align-items:center;gap:12px;padding:11px 16px;
  font:500 .93rem/1.25 'Inter',system-ui,sans-serif;color:#e2e8ff}
.avm b{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600;color:#fff}
.avm-l,.avm-v{display:flex;align-items:center;gap:9px;min-width:0}
.avm-l{justify-content:flex-end;text-align:right}
.avm-m{justify-self:center;min-width:52px;padding:4px 8px;border-radius:9px;text-align:center;font:800 .95rem/1.2 'Inter',sans-serif;color:#fff;
  background:rgba(255,255,255,.09);font-variant-numeric:tabular-nums;white-space:nowrap}
.avm-m.vs{font-weight:600;font-size:.8rem;color:rgba(226,232,255,.45);background:none}
.avm-g{display:flex;align-items:center;gap:7px;min-width:0;font-size:.8rem;color:rgba(226,232,255,.55)}
.avm-g img,.avh-liga img,.avg-liga img{flex:none;width:18px;height:13px;object-fit:cover;border-radius:2px}
.avm-g span,.avh-liga span,.avg-liga span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.av-t{display:inline-flex;align-items:center;justify-self:start;gap:6px;padding:3px 9px;border-radius:999px;white-space:nowrap;
  font:700 .76rem/1.25 'Inter',sans-serif;color:rgba(226,232,255,.75);background:rgba(255,255,255,.07);font-variant-numeric:tabular-nums}
.av-t.vivo{color:#fecaca;background:rgba(239,68,68,.17)}
.av-t.vivo::before{content:"";width:7px;height:7px;flex:none;border-radius:50%;background:#ef4444;box-shadow:0 0 0 3px rgba(239,68,68,.25);animation:av-late 1.6s ease-in-out infinite}
.cr{flex:none;width:22px;height:22px;background:center/contain no-repeat}
.cr.ini{display:grid;place-items:center;border-radius:50%;background:rgba(255,255,255,.12);font:800 .52rem/1 'Inter',sans-serif;letter-spacing:.02em;color:#e2e8ff}
.av-nada{padding:16px 18px;border-radius:14px;font-size:.9rem;line-height:1.45;color:rgba(226,232,255,.7);background:rgba(255,255,255,.04);
  box-shadow:inset 0 0 0 1px rgba(255,255,255,.08)}
/* ================= el partido elegido (y la cabecera de cada partido en «Tus avisos») ================= */
.avh{padding:4px 0 0}
.avh-top{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}
.avh-liga,.avg-liga{display:flex;align-items:center;gap:7px;min-width:0;font-size:.8rem;font-weight:600;color:rgba(226,232,255,.62)}
.avh-m{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);align-items:center;gap:16px}
.avh-e{display:flex;align-items:center;gap:12px;min-width:0}
.avh-e.l{justify-content:flex-end;text-align:right}
.avh-e b{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font:800 1.15rem/1.2 'Plus Jakarta Sans','Inter',sans-serif;color:#fff}
.avh .cr{width:40px;height:40px}.avh .cr.ini{font-size:.8rem}
.avh strong{min-width:84px;padding:6px 14px;border-radius:12px;text-align:center;font:800 1.45rem/1.2 'Inter',sans-serif;color:#fff;
  background:rgba(255,255,255,.1);box-shadow:inset 0 0 0 1px rgba(255,255,255,.12);font-variant-numeric:tabular-nums}
.avh strong.vs{font-size:1rem;font-weight:700;color:rgba(226,232,255,.6);background:none;box-shadow:none}
.avg{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:0 0 12px;border-bottom:1px solid rgba(255,255,255,.09)}
.avg .cr{width:24px;height:24px}
.avg b{font:700 1rem/1.25 'Plus Jakarta Sans','Inter',sans-serif;color:#fff}
.avg strong{min-width:3.2rem;padding:2px 9px;border-radius:8px;text-align:center;font:800 .98rem/1.35 'Inter',sans-serif;color:#fff;background:rgba(255,255,255,.1);
  font-variant-numeric:tabular-nums}
.avg strong.vs{font-weight:600;font-size:.8rem;color:rgba(226,232,255,.5);background:none}
.avg .av-t{margin-left:auto}
.avg-liga{flex-basis:100%;order:-1;margin-bottom:-2px}
.avg .solo{font:700 1rem/1.25 'Plus Jakarta Sans','Inter',sans-serif;color:#fff}
.avg small{flex-basis:100%;font-size:.82rem;color:rgba(226,232,255,.6)}
/* ================= un aviso ================= */
.av-fila{display:flex;align-items:center;gap:14px;min-width:0;padding:6px 0}
.av-img{width:44px;height:44px;flex:none;border-radius:50%;background:rgba(255,255,255,.92) 50% 10% / cover no-repeat}
.av-img.eq{border-radius:12px;background-color:rgba(255,255,255,.08);background-position:center;background-size:30px}
.av-emo{display:grid;place-items:center;font-size:1.3rem;border-radius:12px;background:rgba(255,255,255,.08)}
.av-tx{min-width:0;flex:1}
.av-tx b{display:block;font:700 .98rem/1.3 'Plus Jakarta Sans','Inter',sans-serif;color:#fff}
.av-est{display:flex;align-items:center;gap:7px;margin-top:3px;font-size:.84rem;line-height:1.35;color:rgba(226,232,255,.65);font-variant-numeric:tabular-nums}
.av-est i{width:7px;height:7px;flex:none;border-radius:50%;background:rgba(226,232,255,.4)}
.av-est.vivo{color:#fecaca;font-weight:600}.av-est.vivo i{background:#ef4444;animation:av-late 1.6s ease-in-out infinite}
.av-est.hoy{color:#bbf7d0}.av-est.hoy i{background:#34d399}
.av-est.pausa{color:#fde68a}.av-est.pausa i{background:#fbbf24}
.av-bar{display:flex;align-items:center;gap:10px;margin-top:8px;font:700 .74rem/1 'Inter',sans-serif;color:rgba(226,232,255,.7);font-variant-numeric:tabular-nums}
.av-bar span{flex:1;max-width:240px;height:6px;overflow:hidden;border-radius:99px;background:rgba(255,255,255,.1)}
.av-bar span i{display:block;height:100%;border-radius:inherit;background:linear-gradient(90deg,#6366f1,#38bdf8)}
.av-bar.listo span i{background:linear-gradient(90deg,#10b981,#34d399)}
[class*="st-key-av_r_"]{padding:6px 0 2px;border-bottom:1px solid rgba(255,255,255,.06)}
[class*="st-key-av_r_"]:last-child{border-bottom:0}
[class*="st-key-av_r_"] .av-img{width:40px;height:40px}[class*="st-key-av_r_"] .av-img.eq{background-size:27px}
[class*="st-key-av_r_"] .av-emo{font-size:1.15rem}
[class*="st-key-av_r_"] [data-testid="stCheckbox"]{display:flex;justify-content:flex-end}
[class*="st-key-av_r_"] button{min-height:38px !important;width:40px;padding:0 !important}
/* los picks del análisis que se pueden vigilar */
.st-key-av_q_picks{gap:10px !important;padding:16px 18px;border-radius:16px;background:rgba(255,255,255,.04);box-shadow:inset 0 0 0 1px rgba(255,255,255,.1)}
.av-pk{display:flex;gap:10px;align-items:baseline;justify-content:space-between;padding:7px 0;border-top:1px dashed rgba(255,255,255,.12);font-size:.9rem;color:#e2e8ff}
.av-pk:first-of-type{border-top:0}.av-pk b{color:#fff}.av-pk span{font-size:.82rem;color:rgba(226,232,255,.6);text-align:right}
/* lo último que avisé */
.av-ult{display:flex;align-items:flex-start;gap:14px;padding:11px 0;border-top:1px solid rgba(255,255,255,.07)}
.av-ult:first-child{border-top:0;padding-top:2px}
.av-ult time{flex:none;min-width:3rem;padding:3px 0;font:700 .78rem/1.4 'Inter',sans-serif;color:#a5b4fc;font-variant-numeric:tabular-nums}
.av-ult b{display:block;font-size:.95rem;color:#fff}.av-ult span{font-size:.84rem;color:rgba(226,232,255,.62)}
/* títulos de cada bloque, sobre el fondo de la página */
.av-h{display:flex;align-items:center;gap:10px;margin:22px 0 4px;font:800 1.28rem/1.2 'Plus Jakarta Sans','Inter',sans-serif;color:var(--pl-ink,#0f172a)}
.av-h span{padding:2px 10px;border-radius:999px;font:700 .78rem/1.5 'Inter',sans-serif;color:#4f46e5;background:#eef0ff}
.av-vacio{padding:18px 20px;border:1px dashed #c7d2fe;border-radius:16px;font-size:.92rem;line-height:1.45;color:#475569;background:rgba(238,240,255,.55)}
/* ================= pantallas angostas ================= */
@container avk (max-width:680px){
  .avm{grid-template-columns:60px minmax(0,1fr) 54px minmax(0,1fr);gap:10px;padding:10px 12px}
  .avm .av-t{padding:3px 7px;font-size:.7rem}
  .avm-g{display:none}
  .avh-e b{font-size:1rem}.avh .cr{width:32px;height:32px}.avh strong{min-width:70px;font-size:1.2rem}
}
/* celular: como un marcador; los equipos a los lados del resultado y el minuto (o la hora) debajo */
@container avk (max-width:460px){
  .avm{grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);grid-template-areas:"l m v" ". t .";gap:5px 8px;padding:10px 8px;font-size:.86rem}
  .avm-l{grid-area:l}.avm-m{grid-area:m;min-width:46px}.avm-v{grid-area:v}
  .avm .av-t{grid-area:t;justify-self:center;padding:2px 8px;font-size:.68rem}
  .avm .cr{width:18px;height:18px}.avm-l,.avm-v{gap:6px}
  .avh-m{gap:8px}.avh-e{gap:7px}.avh-e b{font-size:.9rem;white-space:normal}.avh .cr{width:26px;height:26px}.avh strong{min-width:58px;padding:5px 8px;font-size:1.05rem}
  .avg b{font-size:.92rem}.avg .cr{width:20px;height:20px}
}
@media (max-width:640px){
  [class*="st-key-av_k_"]{padding:18px 14px 16px;border-radius:18px}
  [class*="st-key-av_k_"] [data-testid="stButtonGroup"] button:is([data-testid^="stBaseButton-segmented"],[data-variant^="segmented"]){min-height:42px;padding:4px 6px !important}
  [class*="st-key-av_k_"] [data-testid="stButtonGroup"] button:is([data-testid^="stBaseButton-segmented"],[data-variant^="segmented"]) :is(p,div,span){white-space:normal;
    text-overflow:clip;font-size:.8rem;line-height:1.15;text-align:center}
  .av-pk{flex-direction:column;align-items:flex-start;gap:2px}.av-pk span{text-align:left}
  .st-key-av_q_picks{padding:14px 14px}
  [class*="st-key-av_r_"] [data-testid="stHorizontalBlock"]{flex-wrap:nowrap;gap:.5rem}
  [class*="st-key-av_r_"] [data-testid="stColumn"]{min-width:0;width:auto;flex:none}
  [class*="st-key-av_r_"] [data-testid="stColumn"]:first-child{flex:1}
}
@keyframes av-late{50%{opacity:.35}}
@media (prefers-reduced-motion:reduce){.av-t.vivo::before,.av-est.vivo i{animation:none}}
</style>""".replace("__TARJETA__", _TARJETA)

# el buscador de partidos busca mientras escribes (Streamlit solo manda el texto al apretar Enter: esto lo aprieta solo al dejar de escribir)
_JS = r"""
<script>
(() => {
  const W = window.parent, codigo = '(' + instalar.toString() + ')();';
  if (W.__avCodigo === codigo) return;
  W.__avCodigo = codigo;
  function instalar() {
    if (window.__avQuitar) window.__avQuitar();
    let espera;
    const escribir = (e) => {
      if (!e.target.closest || !e.target.closest('.st-key-av_q_buscar') || e.isComposing) return;
      clearTimeout(espera);
      espera = setTimeout(() => ['keydown', 'keypress'].forEach((tipo) => e.target.dispatchEvent(
        new KeyboardEvent(tipo, {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, charCode: tipo === 'keypress' ? 13 : 0, bubbles: true, cancelable: true}))), 260);
    };
    document.addEventListener('input', escribir, true);
    window.__avQuitar = () => document.removeEventListener('input', escribir, true);
  }
  const s = W.document.createElement('script');
  s.textContent = codigo;
  W.document.head.appendChild(s);
})();
</script>
"""

_EJEMPLOS = ("Arturo Vidal", "LeBron James", "córners totales", "cada córner hasta 9", "Courtois lleva 2 atajadas", "cada remate de Arturo Vidal", "tarjetas de River",
             "más de 8.5 córners totales del Chelsea", "un arquero lleva 3 atajadas", "Curry 20 puntos", "cuando empiece el partido de la U")


_LIGAS = {**{cod: n for n, (cod, _tipo) in football_espn.TODAS.items()}, **{cod: n for n, cod in football.LIGAS_VIVO.items()}, "nba": "NBA"}


def _opcion(c) -> str:
    """«Arturo Vidal · Colo Colo», «Monterrey · Liga MX», «Monterrey · femenino»."""
    if c["tipo"] == "jugador":
        return f"{c['nombre']} · {c['equipo']}" if c["equipo"] else c["nombre"]
    liga = c["liga"]
    return f"{c['nombre']} · {_LIGAS.get(liga) or ('femenino' if '.w' in liga else liga.split('.')[0].upper())}"


def _url(u) -> str:
    """Una dirección apta para ponerla en el CSS de la página ("" si no es segura)."""
    u = str(u or "")
    return u if u.startswith("https://") and not any(c in u for c in "\"'()<> \\") else ""


# ---------------------------------------------------------------- piezas de HTML
def _escudo(x) -> str:
    """Escudo del equipo; sin escudo en ESPN, sus iniciales en un círculo (nunca una imagen rota)."""
    u = _url(x.get("logo"))
    if u:
        return f'<i class="cr" style="background-image:url({e(u, quote=True)})"></i>'
    ini = (x.get("abrev") or "".join(w[0] for w in re.findall(r"[^\W\d_]+", x.get("nombre") or "")[:2]) or "?")[:3].upper()
    return f'<i class="cr ini">{e(ini)}</i>'


def _nombre_liga(p) -> str:
    """El nombre de la liga como lo dice la app («La Liga»), o el de ESPN si la app no la tiene; "" si ESPN no dice cuál es."""
    lg = p.get("liga") or {}
    cod = str(lg.get("cod") or "")
    return _nombre_corto(_LIGAS[cod]) if cod in _LIGAS else lg.get("nombre") or ""


def _liga(p, clase="avm-g") -> str:
    """La liga del partido con su bandera: «🇪🇸 La Liga». "" si ESPN no dice cuál es."""
    cod, nombre = str((p.get("liga") or {}).get("cod") or ""), _nombre_liga(p)
    if not nombre:
        return ""
    iso = _PAIS_ISO.get(cod.split(".")[0]) if cod else None
    bandera = f'<img src="https://flagcdn.com/w40/{iso}.png" alt="">' if iso else ""
    return f'<span class="{clase}">{bandera}<span>{e(nombre)}</span></span>'


def _cuando(p) -> str:
    """El minuto (en vivo, con un punto rojo que late) o la hora a la que empieza."""
    if p["estado"] == "in":
        return f'<span class="av-t vivo">{e(p.get("minuto") or "En vivo")}</span>'
    return f'<span class="av-t">{e(avisos.hora(p["inicio"]))}</span>'


def _goles(p):
    a, b = p["equipos"]
    if p["estado"] == "in" and a["marcador"] is not None and b["marcador"] is not None:
        return f"{a['marcador']:.0f} – {b['marcador']:.0f}"
    return None


def _fila_partido(p) -> str:
    """Una fila de la lista: minuto u hora · local con su escudo · marcador · visita · liga."""
    a, b = p["equipos"]
    g = _goles(p)
    medio = f'<span class="avm-m">{g}</span>' if g else '<span class="avm-m vs">vs</span>'
    return (f'<div class="avm">{_cuando(p)}<span class="avm-l"><b>{e(a["nombre"])}</b>{_escudo(a)}</span>{medio}'
            f'<span class="avm-v">{_escudo(b)}<b>{e(b["nombre"])}</b></span>{_liga(p)}</div>')


def _cabecera(p) -> str:
    """El partido elegido, en grande: liga y minuto arriba; escudos, nombres y marcador."""
    a, b = p["equipos"]
    g = _goles(p)
    return (f'<div class="avh"><div class="avh-top">{_liga(p, "avh-liga") or "<span></span>"}{_cuando(p)}</div>'
            f'<div class="avh-m"><span class="avh-e l"><b>{e(a["nombre"])}</b>{_escudo(a)}</span>'
            f'{f"<strong>{g}</strong>" if g else "<strong class=vs>vs</strong>"}'
            f'<span class="avh-e">{_escudo(b)}<b>{e(b["nombre"])}</b></span></div></div>')


def _cabecera_grupo(p) -> str:
    """El partido una sola vez, arriba de sus avisos en «Tus avisos»."""
    a, b = p["equipos"]
    g = _goles(p)
    medio = f"<strong>{g}</strong>" if g else '<strong class="vs">vs</strong>'
    return (f'<div class="avg">{_liga(p, "avg-liga")}{_escudo(a)}<b>{e(a["nombre"])}</b>{medio}<b>{e(b["nombre"])}</b>{_escudo(b)}'
            f'{_cuando(p)}</div>')


def _imagen(r) -> str:
    if _url(r["foto"]):
        return f'<span class="av-img{" eq" if "teamlogos" in r["foto"] else ""}" style="background-image:url({e(_url(r["foto"]), quote=True)})"></span>'
    emoji = avisos.MOMENTOS[r["stat"]][0] if r["stat"] in avisos.MOMENTOS else avisos.STATS[r["dep"]][r["stat"]][0]
    return f'<span class="av-img av-emo">{"🎯" if r.get("pick") else emoji}</span>'


def _barra(r, p) -> str:
    """Cuánto falta para el número del aviso: «9 de 10» con una barra. "" si el aviso no tiene un número o aún no hay lectura."""
    try:
        hay = avisos.progreso(r, p) if p and p.get("estado") == "in" else None
    except Exception:  # noqa: BLE001 - es solo un adorno
        hay = None
    if not hay:
        return ""
    n, meta = hay
    pct = max(0, min(100, round(100 * n / meta))) if meta else 0
    return f'<div class="av-bar{" listo" if n >= meta else ""}"><span><i style="width:{pct}%"></i></span>{n} de {meta}</div>'


def _guion(t) -> str:
    """El marcador como en el resto de la página: «1-1» -> «1–1»."""
    return re.sub(r"(?<=\d)-(?=\d)", "–", str(t))


def _tarjeta(r, estado=None, texto=None, corto=False, p=None) -> str:
    if estado is None:
        estado, texto = avisos.como_va(r)
    texto = _guion(texto)
    return (f'<div class="av-fila">{_imagen(r)}<div class="av-tx"><b>{e(avisos.describir(r, corto))}</b>'
            f'<div class="av-est {estado}"><i></i><span>{e(texto)}</span></div>{_barra(r, p) if estado == "vivo" else ""}</div></div>')


# ---------------------------------------------------------------- widgets
try:                                      # Streamlit 1.67+: un control segmentado que no se puede dejar vacío
    _OBLIGATORIO = {"required": True} if "required" in inspect.signature(st.segmented_control).parameters else {}
except (AttributeError, TypeError, ValueError):
    _OBLIGATORIO = {}


def _segmentos(donde, etiqueta, opciones, key, por_defecto, nombres, on_change=None, args=(), ver="visible"):
    """Botones pegados (st.segmented_control; un radio en Streamlit antiguos). Devuelve lo elegido o `por_defecto` si no hay nada.
    Los textos de `nombres` no deben cambiar entre una ejecución y otra: Streamlit recuerda lo elegido por su texto."""
    if hasattr(st, "segmented_control"):
        v = donde.segmented_control(etiqueta, opciones, key=key, format_func=nombres.get, on_change=on_change, args=args,
                                    default=por_defecto, label_visibility=ver, **_OBLIGATORIO)
    else:
        v = donde.radio(etiqueta, opciones, index=opciones.index(por_defecto), key=key, format_func=nombres.get, horizontal=True,
                        on_change=on_change, args=args, label_visibility=ver)
    return por_defecto if v is None else v


def _crear(reglas, limpiar=()):
    """Botones «Crear aviso» y «Vigilar picks»: guarda y deja el cuadro listo para otro."""
    res = [avisos.crear(r) for r in reglas]
    mal = " ".join(dict.fromkeys(m for ok, m in res if not ok))
    hechos = sum(ok for ok, _m in res)
    if mal and hechos:
        mal = f"Creé {hechos} de {len(res)}. {mal}"
    st.session_state["av_msg"] = mal or f"Listo. {'Te avisaré' if len(res) == 1 else f'Creé {len(res)} avisos: te avisaré'} en cuanto pase."
    st.session_state["av_mal"] = bool(mal)
    if hechos:
        st.session_state["av_texto"] = ""
        for k in limpiar:
            st.session_state[k] = None


def _hora_partido(p) -> str:
    cuando = f"🔴 {p['minuto']}" if p["estado"] == "in" else avisos.hora(p["inicio"])
    liga = _nombre_liga(p)
    return f"{cuando} · " + " – ".join(x["nombre"] for x in p["equipos"]) + (f" · {liga}" if liga else "")


def _plural(dep, stat) -> str:
    return avisos.STATS[dep][stat][2]


def _fijas(clave, elegido, etiquetas: dict) -> dict:
    """Textos de un selector con datos en vivo. Streamlit recuerda lo elegido por su texto: si cambia (otro minuto, un córner más), lo
    borra. Así que lo elegido conserva el texto con que se eligió; el resto se actualiza."""
    ss = st.session_state
    antes = ss.get(clave) or {}
    if elegido in antes and elegido in etiquetas:
        etiquetas = {**etiquetas, elegido: antes[elegido]}
    ss[clave] = etiquetas
    return etiquetas


# ---------------------------------------------------------------- crear: con un toque
_VER = {"vivo": "En vivo", "tarde": "Más tarde", "todos": "Todos"}


def _elegir_partido(pid):
    st.session_state["av_q_pid"] = pid


def _cambiar_partido():
    st.session_state.pop("av_q_pid", None)


def _filtrar(juegos, q, ver) -> list:
    """Los partidos que calzan con lo escrito (equipos o liga, sin tildes) y con el filtro."""
    t = normalizar(q)
    out = [p for p in juegos if t in normalizar(" ".join([x["nombre"] for x in p["equipos"]] + [(p.get("liga") or {}).get("nombre") or "", _nombre_liga(p)]))]
    if ver == "vivo":
        return [p for p in out if p["estado"] == "in"]
    if ver == "tarde":
        return [p for p in out if p["estado"] != "in"]
    return out


def _partido_elegido(juegos):
    """El partido de «Con un toque»: buscador, filtro y la lista con escudos. Al tocar uno, la lista se cierra y el partido queda
    arriba con su marcador (y un botón para cambiarlo)."""
    ss = st.session_state
    por = {p["id"]: p for p in juegos}
    if ss.get("av_q_pid") in por:
        return por[ss["av_q_pid"]]
    if not juegos:
        st.markdown('<div class="av-nada">No quedan partidos hoy. Escribe un aviso para un equipo o un jugador en «Escribiéndolo»: '
                    'se activa solo cuando vuelva a jugar.</div>', unsafe_allow_html=True)
        return None
    vivos = sum(p["estado"] == "in" for p in juegos)
    c1, c2 = st.columns([1, 1], vertical_alignment="center")
    q = c1.text_input("Buscar un partido", key="av_q_buscar", placeholder="Busca un equipo o una liga", label_visibility="collapsed")
    ver = _segmentos(c2, "Ver", list(_VER), "av_q_ver", "vivo" if vivos else "todos", _VER, ver="collapsed")
    vistos = _filtrar(juegos, q, ver)
    if not vistos:
        texto = (f"Ningún partido de hoy con «{q.strip()}»." if q.strip() else
                 "No hay partidos en juego ahora. Mira «Más tarde»." if ver == "vivo" else "No quedan partidos por empezar hoy.")
        st.markdown(f'<div class="av-nada">{e(texto)}</div>', unsafe_allow_html=True)
        return None
    cifras = " · ".join(x for x in (f"{vivos} en vivo" if vivos else "", f"{len(juegos) - vivos} más tarde" if len(juegos) > vivos else "") if x)
    st.caption(f"Hoy: {cifras}. Toca un partido para ver qué se puede vigilar y cómo va cada cosa.")
    # con muchos, la lista se desplaza (440 px). Con pocos no se pasa «height»: Streamlit ya no acepta height=None (StreamlitInvalidHeightError)
    alto = {"height": 440} if len(vistos) > 8 else {}
    with st.container(**alto, border=False, key="av_q_lista"):
        for p in vistos:
            a, b = p["equipos"]
            with st.container(key=f"av_m_r_{p['id']}"):
                st.markdown(_fila_partido(p), unsafe_allow_html=True)
                st.button(f"Elegir {a['nombre']} contra {b['nombre']}", key=f"av_m_b_{p['id']}", on_click=_elegir_partido, args=(p["id"],),
                          use_container_width=True)
    return None


def _juegos():
    """(partidos de hoy aún sin terminar de fútbol y NBA, ¿falló alguno?): si ESPN no responde con un deporte, el otro se ve igual."""
    juegos, fallo = [], False
    for d in ("f", "n"):
        try:
            juegos += [p for p in avisos.tablero(d) if p["estado"] != "post"]
        except Exception:  # noqa: BLE001
            fallo = True
    juegos.sort(key=lambda p: (p["estado"] != "in", p["inicio"]))
    return juegos, fallo


def _rapido():
    """Eliges un partido y aparece lo que se puede vigilar, con cómo va en vivo; tocas uno y listo. Si la cartelera de fútbol guardó los picks
    del análisis de ese partido, un botón los vigila todos: avisa a falta de 1 y cuando se ganan o se pierden."""
    juegos, fallo = _juegos()
    if fallo and not juegos:
        st.warning("ESPN no respondió. Prueba otra vez en unos segundos.")
        return
    if fallo:
        st.caption("ESPN no mandó todos los partidos: prueba otra vez en unos segundos.")
    p = _partido_elegido(juegos)
    if not p:
        return
    pid, dep = p["id"], p["dep"]
    try:
        foto = avisos.foto_partido(dep, pid)
    except Exception:  # noqa: BLE001
        foto = None
    vivo = bool(foto) and foto["estado"] != "pre"
    c1, c2 = st.columns([5, 1.1], vertical_alignment="top")
    c1.markdown(_cabecera({**p, **foto} if vivo else p), unsafe_allow_html=True)
    c2.button("Cambiar", key="av_q_cambiar", on_click=_cambiar_partido, help="Elegir otro partido", use_container_width=True)
    merc = avisos.mercados(foto) if foto else [{"stat": k, "valores": [None, None]} for k in avisos.MERCADOS[dep]]
    hay = [m for m in merc if not vivo or any(v is not None for v in m["valores"])]
    valores = {m["stat"]: m["valores"] for m in merc}
    equipos = (foto or p)["equipos"]

    def etiqueta(k):
        emo, plur = avisos.STATS[dep][k][0], _plural(dep, k)
        a, b = valores[k]
        return f"{emo} {plur.capitalize()}" + (f" · {a or 0}–{b or 0}" if vivo and (a is not None or b is not None) else "")
    opciones = [m["stat"] for m in hay]
    kq = f"av_q_m_{pid}"
    textos = _fijas(f"{kq}_txt", st.session_state.get(kq), {k: etiqueta(k) for k in opciones})
    stat = (st.pills("¿Qué quieres vigilar?", opciones, key=kq, format_func=textos.get) if hasattr(st, "pills")
            else st.radio("¿Qué quieres vigilar?", opciones, index=None, key=kq, format_func=textos.get, horizontal=True))
    faltan = [_plural(dep, m["stat"]) for m in merc if m not in hay]
    if faltan:
        st.caption("ESPN no publica en este partido: " + ", ".join(faltan) + ".")
    elif p["estado"] == "in" and not vivo:
        st.caption("ESPN todavía no manda los números de este partido: aparecen en unos segundos. Igual puedes crear el aviso.")
    elif not vivo:
        st.caption("Aún no empieza: los números aparecen al empezar. Si la liga no publica alguno de estos datos, el aviso queda esperando.")
    if stat:
        sing = avisos.STATS[dep][stat][1]
        lado = _segmentos(st, "¿De quién?", ["p", "l", "v"], f"av_q_quien_{pid}", "p",
                          {"p": "Total del partido", "l": equipos[0]["nombre"], "v": equipos[1]["nombre"]})
        quien = {"p": None, "l": 0, "v": 1}[lado]
        cuando = _segmentos(st, "¿Cuándo te aviso?", ["cada", "hasta", "marca"], f"av_q_cuando_{pid}_{stat}", "cada",
                            {"cada": f"Cada {sing}", "hasta": "Cada uno, hasta…", "marca": "Solo al llegar a…"})
        a, b = valores[stat]
        actual = int((a or 0) + (b or 0) if quien is None else (valores[stat][quien] or 0))
        parte = {"stat": stat, "cada": 1}
        if cuando == "marca":
            n = st.columns(2)[0].number_input("Al llegar a", 1, 999, actual + 1, 1, key=f"av_q_n_{pid}_{stat}_{quien}",
                                              help="Para una línea «Más de 8.5» pon 9: te aviso en cuanto llegue.")
            parte = {"stat": stat, "marcas": [int(n)]}
        elif cuando == "hasta":
            n = st.columns(2)[0].number_input("Hasta llegar a", 1, 999, actual + 3, 1, key=f"av_q_h_{pid}_{stat}_{quien}",
                                              help=f"Te aviso cada {sing} y, cuando el total llegue a este número, dejo de avisar.")
            parte = {"stat": stat, "cada": 1, "hasta": int(n)}
        if cuando != "cada" and vivo and n <= actual:
            st.warning(f"Ya van {actual} {_plural(dep, stat)}: elige un número mayor.")
            _picks(p)
            return
        cand = None
        if quien is not None:
            eq = equipos[quien]
            cand = {"tipo": "equipo", "id": eq["id"], "nombre": eq["nombre"], "dep": dep, "eid": eq["id"], "eids": [eq["id"]], "equipo": "", "foto": eq["logo"]}
        r, motivo = avisos.armar(f"{_plural(dep, stat)} " + ("del partido" if cand is None else f"de {cand['nombre']}"), parte, cand, p,
                                 "" if cand else "partido")
        if r:
            st.markdown(_tarjeta(r), unsafe_allow_html=True)
            if avisos.repetido(r):
                st.info("Ya tienes este aviso: está en «Tus avisos», abajo.", icon="✅")
            else:
                st.button("Crear aviso", type="primary", key="av_q_crear", on_click=_crear, args=([r], (kq,)))
        else:
            st.warning(motivo)
    _picks(p)


_FIN_PICK = {True: ("falta 1", "cumplido"), False: ("al límite", "perdido")}


def _picks(p):
    """Los picks del análisis de Fútbol → Próximos de este partido, con un botón que crea un aviso para cada uno."""
    picks = avisos.picks_guardados(p)
    if not picks:
        if p["dep"] == "f":
            st.caption("🎯 Este partido no tiene picks guardados del análisis (salen al verlo en Fútbol → Próximos).")
        return
    reglas, filas = [], []
    for pk in picks:
        r, _m = avisos.regla_pick(pk, p)
        if not r:
            continue
        cerca, fin = _FIN_PICK[pk["mas"]]
        marcas = r["marcas"]
        cuando = f"con {marcas[0]} ({fin})" if len(marcas) == 1 else f"con {marcas[0]} ({cerca}) y con {marcas[1]} ({fin})"
        ya = avisos.repetido(r)
        if not ya:
            reglas.append(r)
        filas.append(f'<div class="av-pk"><b>{e(avisos.describir(r, corto=True))}</b><span>{"✅ ya lo vigilas" if ya else f"te aviso {cuando}"}</span></div>')
    if not filas:
        return
    with st.container(key="av_q_picks"):
        st.markdown('<div class="av-tit"><span class="av-tt chico">🎯 Picks del análisis de este partido</span></div>', unsafe_allow_html=True)
        st.markdown("".join(filas), unsafe_allow_html=True)
        if reglas:
            st.button("Vigilar este pick" if len(reglas) == 1 else f"Vigilar estos {len(reglas)} picks", type="primary", key="av_q_vig",
                      on_click=_crear, args=(reglas,))


# ---------------------------------------------------------------- crear: escribiendo
def _ya_paso(r) -> str:
    """Si el partido en juego ya pasó el número del aviso (y nunca sonaría), por qué; "" si el aviso sirve."""
    if not (r.get("hasta") or r.get("marcas")) or r.get("pick") or r["alcance"] == "cualquiera":   # «un arquero…»: aún puede llegar el otro
        return ""
    try:
        p = avisos.partido_de(r)
        hay = avisos.progreso(r, p) if p and p["estado"] == "in" else None
    except Exception:  # noqa: BLE001 - sin lectura no se puede saber: se deja crear
        return ""
    tope = r.get("hasta") or max(r["marcas"])
    if not hay or hay[0] < tope:
        return ""
    return f"«{avisos.describir(r)}»: ya van {hay[0]}, así que no sonaría. Escribe un número mayor."


def _usar_ejemplo():
    ss = st.session_state
    if ss.get("av_ej"):
        ss["av_texto"] = ss["av_ej"]
    ss["av_ej"] = None


def _quien(cand, base) -> tuple:
    """(HTML de quién es y cuándo juega, partido de hoy o None). Con el partido en juego, el partido lleva lo último leído de ESPN."""
    p = None
    try:
        p = avisos.partido_de(base)
        if p and p["estado"] == "in":
            p = {**p, **avisos.foto_partido(cand["dep"], p["id"])}
    except Exception:  # noqa: BLE001 - sin el partido igual se puede crear el aviso
        p = None
    de = _opcion(cand).split(" · ", 1)[1] if " · " in _opcion(cand) else ""
    if p and p["estado"] == "in":
        estado, cuando = "vivo", f"Jugando ahora · {p.get('minuto') or 'en vivo'} · {avisos._marcador(p)}"
    elif p:
        estado, cuando = "hoy", f"Juega hoy · {avisos.hora(p['inicio'])} · " + " – ".join(x["nombre"] for x in p["equipos"])
    else:
        estado, cuando = "espera", "Hoy no juega: el aviso se activa solo en su próximo partido"
    return (f'<div class="av-fila">{_imagen(base)}<div class="av-tx"><b>{e(cand["nombre"])}{f" · {e(de)}" if de else ""}</b>'
            f'<div class="av-est {estado}"><i></i><span>{e(_guion(cuando))}</span></div></div></div>'), p


def _valores(base, opciones, p) -> dict:
    """{estadística: cuánto lleva} del jugador o equipo en el partido en juego; {} si no está jugando o ESPN aún no lo publica."""
    if not p or p["estado"] != "in" or "jug" not in p:
        return {}
    out = {}
    for k in opciones:
        try:
            vals = [c["valor"] for c in avisos.contadores({**base, "stat": k}, p) if c["valor"] is not None]
        except Exception:  # noqa: BLE001 - es solo un adorno
            vals = []
        if vals:
            out[k] = max(vals)
    return out


def _sugerir(texto, sujeto):
    """Escribiste solo un nombre («Arturo Vidal», «Curry», «River») y apretaste Enter: lo busco en ESPN y te muestro lo que se puede vigilar
    de él (fútbol: remates, remates al arco, tarjetas, córners…; NBA: puntos, rebotes, asistencias, triples…), con cuánto lleva si está
    jugando ahora. Tocas uno, eliges cuándo avisar y listo."""
    ss = st.session_state
    try:
        cands = avisos.buscar(sujeto)
        if not cands:
            st.warning(f"No encontré a «{sujeto}» en ESPN. Escribe el nombre de un jugador o de un equipo (mejor el nombre completo), "
                       "o lo que quieres contar: «córners totales», «Courtois lleva 2 atajadas».")
            return
        cand = cands[0]
        if len(cands) > 1:
            cand = st.selectbox("¿A quién te refieres?", cands, key=f"av_c_{sujeto}", format_func=_opcion)
        cand = avisos.completar(cand)
    except Exception:  # noqa: BLE001
        st.warning("ESPN no respondió. Prueba otra vez en unos segundos.")
        return
    dep, opciones = cand["dep"], avisos.sugeridas(cand)
    base = avisos.armar(texto, {"stat": opciones[0], "cada": 1}, cand)[0]      # solo para saber cuándo juega y cuánto lleva
    html, p = _quien(cand, base)
    st.markdown(html, unsafe_allow_html=True)
    valores = _valores(base, opciones, p)

    def etiqueta(k):
        return f"{avisos.STATS[dep][k][0]} {_plural(dep, k).capitalize()}" + (f" · {valores[k]}" if k in valores else "")
    kp = f"av_s_{dep}_{cand['id']}"
    textos = _fijas(f"{kp}_txt", ss.get(kp), {k: etiqueta(k) for k in opciones})
    pregunta = f"¿Qué quieres vigilar de {cand['nombre']}?"
    stat = (st.pills(pregunta, opciones, key=kp, format_func=textos.get) if hasattr(st, "pills")
            else st.radio(pregunta, opciones, index=None, key=kp, format_func=textos.get, horizontal=True))
    if not stat:
        st.caption("Toca lo que quieres vigilar." + (" El número es lo que lleva en este partido." if valores else ""))
        return
    sing, actual = avisos.STATS[dep][stat][1], valores.get(stat, 0)
    escrito = re.search(r"\b(\d{1,3})\b", texto)              # «Curry 20»: avisa al llegar a 20
    cuando = _segmentos(st, "¿Cuándo te aviso?", ["cada", "hasta", "marca"], f"av_s_cuando_{cand['id']}_{stat}", "marca" if escrito else "cada",
                        {"cada": f"Cada {sing}", "hasta": "Cada uno, hasta…", "marca": "Solo al llegar a…"})
    parte, n = {"stat": stat, "cada": 1}, 0
    if cuando == "marca":
        n = st.columns(2)[0].number_input("Al llegar a", 1, 999, max(actual + 1, int(escrito[1]) if escrito else 1), 1,
                                          key=f"av_s_n_{cand['id']}_{stat}", help="Para una línea «Más de 8.5» pon 9: te aviso en cuanto llegue.")
        parte = {"stat": stat, "marcas": [int(n)]}
    elif cuando == "hasta":
        n = st.columns(2)[0].number_input("Hasta llegar a", 1, 999, actual + 3, 1, key=f"av_s_h_{cand['id']}_{stat}",
                                          help=f"Te aviso cada {sing} y, cuando llegue a este número, dejo de avisar.")
        parte = {"stat": stat, "cada": 1, "hasta": int(n)}
    if cuando != "cada" and stat in valores and n <= actual:
        st.warning(f"Ya lleva {actual} {_plural(dep, stat)}: elige un número mayor.")
        return
    r, motivo = avisos.armar(f"{_plural(dep, stat)} de {cand['nombre']}", parte, cand)
    if not r:
        st.warning(motivo)
        return
    st.markdown(_tarjeta(r), unsafe_allow_html=True)
    if avisos.repetido(r):
        st.info("Ya tienes este aviso: está en «Tus avisos», abajo.", icon="✅")
    else:
        st.button("Crear aviso", type="primary", key="av_s_crear", on_click=_crear, args=([r], (kp,)))


def _escribir():
    texto = st.text_input("¿De qué quieres que te avise?", key="av_texto", max_chars=120,
                          placeholder="Un jugador o un equipo · córners totales · Courtois lleva 2 atajadas")
    if not texto.strip():
        if hasattr(st, "pills"):
            st.pills("Prueba con un ejemplo", list(_EJEMPLOS), key="av_ej", on_change=_usar_ejemplo)
        else:
            st.caption("**Ejemplos:** " + " · ".join(f"«{x}»" for x in _EJEMPLOS))
        st.caption("Escribe solo el nombre de un jugador o de un equipo y presiona Enter: te muestro lo que se puede vigilar. O escribe la "
                   "frase completa; el aviso lo sigue en sus partidos.")
        return
    ent = avisos.entender(texto)
    if ent["error"] and not ent["partes"] and ent["sujeto"]:      # solo un nombre: «Arturo Vidal», «Curry», «River»
        _sugerir(texto, ent["sujeto"])
        return
    if ent["error"]:
        st.warning(ent["error"])
        return
    cand = partido = None
    try:
        if ent["sujeto"]:
            cands = avisos.buscar(ent["sujeto"])
            if not cands:
                st.warning(f"No encontré a «{ent['sujeto']}» en ESPN. Revisa cómo se escribe, usa el nombre completo o elige el partido en «⚡ Con un toque».")
                return
            if len(cands) > 1:
                cand = st.selectbox("¿A quién te refieres?", cands, key=f"av_c_{ent['sujeto']}", format_func=_opcion)
            cand = avisos.completar(cand or cands[0])
        else:
            deps = [d for d in avisos.STATS if any(p["stat"] in avisos.STATS[d] or p["stat"] in avisos.MOMENTOS for p in ent["partes"])]
            por = {}
            for d in deps:
                try:
                    por.update({p["id"]: p for p in avisos.tablero(d) if p["estado"] != "post"})
                except Exception:  # noqa: BLE001 - si falla un deporte, se ofrecen los del otro
                    continue
            por = dict(sorted(por.items(), key=lambda kv: (kv[1]["estado"] != "in", kv[1]["inicio"])))
            nombres = _fijas("av_p_txt", st.session_state.get("av_p"), {i: _hora_partido(p) for i, p in por.items()})
            partido = por.get(st.selectbox("¿En qué partido?", list(por), index=None, key="av_p", format_func=nombres.get,
                                           placeholder="Elige un partido de hoy" if por else "No quedan partidos hoy"))
            if not partido:
                st.caption("También puedes nombrar al jugador o al equipo en la frase.")
                return
    except Exception:  # noqa: BLE001
        st.warning("ESPN no respondió. Prueba otra vez en unos segundos.")
        return
    reglas = []
    for parte in ent["partes"]:
        r, motivo = avisos.armar(texto, parte, cand, partido, ent["rol"])
        if r:
            if avisos.repetido(r):
                st.info(f"Ya tienes «{avisos.describir(r)}»: está en «Tus avisos», abajo.", icon="✅")
                continue
            ya = _ya_paso(r)
            if ya:
                st.warning(ya)
                continue
            reglas.append(r)
            st.markdown(_tarjeta(r), unsafe_allow_html=True)
        else:
            st.warning(motivo)
    if reglas:
        st.button("Crear aviso" if len(reglas) == 1 else f"Crear {len(reglas)} avisos", type="primary", key="av_crear", on_click=_crear, args=(reglas,))


@st.fragment
def _componer():
    ss = st.session_state
    msg = ss.pop("av_msg", None)
    if msg:
        ss["av_ver"] = (msg, ss.pop("av_mal", False))
        st.rerun()                        # la lista de abajo también cambia
    with st.container(key="av_k_crea"):
        st.markdown('<div class="av-tit"><span class="av-tt">Crear un aviso</span><span>Fútbol y NBA · te aviso en cuanto pase</span></div>',
                    unsafe_allow_html=True)
        hueco = st.empty()                # siempre en su lugar: si el mensaje apareciera y desapareciera, Streamlit rearmaría las pestañas
        ver = ss.pop("av_ver", None)      # y volvería a la primera (se perdía «Escribiéndolo» al crear un aviso o tocar un ejemplo)
        if ver:
            (hueco.warning if ver[1] else hueco.success)(ver[0])
        rapido, escrito = st.tabs(["⚡ Con un toque", "✍️ Escribiéndolo"])
        with rapido:
            _rapido()
        with escrito:
            _escribir()


# ---------------------------------------------------------------- la lista, por partido
def _estado(r, p) -> tuple:
    """(estado, texto) corto de un aviso dentro de la caja de su partido (el partido ya está arriba)."""
    if r.get("terminado"):
        return "fin", "Terminado"
    if not r["activa"]:
        return "pausa", "En pausa"
    if not p:                             # el de un partido concreto no espera otro: ese partido ya terminó
        return "espera", "Se activa solo cuando juegue" if r["eids"] and not r.get("evento") else "Partido terminado"
    if p["estado"] == "pre":
        return "hoy", "Listo para cuando empiece"
    return "vivo", avisos.cuenta(r, p) or "Vigilando"


def _borrar_varios(ids):
    for rid in ids:
        avisos.borrar(rid)


def _fila(r, p):
    with st.container(key=f"av_r_{r['id']}"):
        c1, c2, c3 = st.columns([8, 1.2, 0.9], vertical_alignment="center")
        c1.markdown(_tarjeta(r, *_estado(r, p), corto=bool(p), p=p), unsafe_allow_html=True)
        if not r.get("terminado"):
            k = f"av_on_{r['id']}_{int(r['activa'])}"     # con el estado en la clave: si se pausa desde el aviso en pantalla, se ve aquí
            c2.toggle("Activo", r["activa"], key=k, label_visibility="collapsed", help="Activo o en pausa",
                      on_change=lambda rid=r["id"], k=k: avisos.cambiar(rid, st.session_state[k]))
        c3.button("", icon=":material/delete:", help="Borrar este aviso", key=f"av_x_{r['id']}", on_click=avisos.borrar, args=(r["id"],))


@st.fragment(run_every=20)
def _lista():
    reglas = avisos.datos()["reglas"]
    activos = sum(bool(r["activa"]) and not r.get("terminado") for r in reglas)
    cifra = f"<span>{activos} activo{'s' if activos != 1 else ''}</span>" if reglas else ""
    st.markdown(f'<div class="av-h">Tus avisos {cifra}</div>', unsafe_allow_html=True)
    if not reglas:
        st.markdown('<div class="av-vacio">Aún no tienes avisos. Elige un partido arriba y toca lo que quieres vigilar, o escríbelo.</div>',
                    unsafe_allow_html=True)
    grupos = {}                           # partido -> (partido, avisos); sin partido hoy: «espera»; de un partido que ya terminó: «fin»
    for r in reglas:
        p = None if r.get("terminado") else avisos.partido_de(r)
        k = p["id"] if p else "fin" if r.get("terminado") or r.get("evento") else "espera"
        grupos.setdefault(k, [p, []])[1].append(r)
    orden = sorted(grupos.items(), key=lambda kv: (kv[0] == "fin", kv[0] == "espera", kv[1][0] is not None and kv[1][0]["estado"] != "in",
                                                  kv[1][0]["inicio"] if kv[1][0] else 0))
    for k, (p, rs) in orden:
        with st.container(key=f"av_k_g_{k}"):
            if p:
                st.markdown(_cabecera_grupo(p), unsafe_allow_html=True)
            elif k == "espera":
                st.markdown('<div class="avg"><span class="solo">Sin partido ahora</span><small>Siguen a un equipo o a un jugador: se activan solos '
                            'cuando vuelva a jugar.</small></div>', unsafe_allow_html=True)
            else:
                c1, c2 = st.columns([3, 1], vertical_alignment="center")
                c1.markdown('<div class="avg" style="border:0;padding:0"><span class="solo">Terminados</span></div>', unsafe_allow_html=True)
                c2.button("Borrar todos", key="av_x_fin", on_click=_borrar_varios, args=([r["id"] for r in rs],), use_container_width=True,
                          help="Borra los avisos de partidos que ya terminaron")
            for r in sorted(rs, key=lambda r: (not r["activa"], -r["creada"])):
                _fila(r, p)
    ultimos = avisos.datos()["ultimos"]
    if ultimos:
        st.markdown('<div class="av-h">Lo último que te avisé</div>', unsafe_allow_html=True)
        with st.container(key="av_k_ult"):
            st.markdown("".join(f'<div class="av-ult"><time>{avisos.hora(a["ts"])}</time><div><b>{e(a["titulo"])}</b><span>{e(_guion(a["texto"]))}</span></div></div>'
                                for a in ultimos[:12]), unsafe_allow_html=True)


def _probar():
    st.session_state["av_prueba"] = avisos.probar_celular()


_FORMAS = {"sonido": "🔔 Solo un sonido", "voz": "🗣️ Sonido y voz"}


def _ejemplo() -> dict:
    """Un aviso como los de verdad, para oír cómo suena (con la voz, si la elegiste)."""
    def eq(abrev, nombre, p, fav=False):
        return {"abrev": abrev, "nombre": nombre, "url": f"https://a.espncdn.com/i/teamlogos/nba/500/{abrev.lower()}.png", "color": "", "fav": fav, "p": p}
    return {"id": f"ejemplo:{int(time.time() * 1000)}", "ts": time.time(), "tipo": "aviso", "emoji": "🎯", "titulo": "🎯 Stephen Curry lleva 3 triples",
            "texto": "Warriors 56-50 Lakers · 3.er cuarto, 5:32", "v": 2, "kicker": "Stephen Curry", "titulo2": "3 triples",
            "equipos": [eq("GS", "Warriors", 56, True), eq("LAL", "Lakers", 50)], "reloj": "3.er cuarto, 5:32",
            "lineas": ["Es un ejemplo: así te llegará cada aviso."], "sonido": "alerta", "decir": "Stephen Curry, 3 triples"}


def _cambiar_voz():
    v = st.session_state.get("av_voz")
    if v is not None:                     # None: en Streamlit antiguos se tocó la opción ya elegida; queda como estaba
        avisos.usar_voz(v == "voz")


@st.fragment
def _como_suena():
    d = avisos.datos()
    st.markdown('<div class="av-h">Cómo suena cada aviso</div>', unsafe_allow_html=True)
    with st.container(key="av_k_voz"):
        forma = _segmentos(st, "Cuando llega un aviso con ScoreLine abierta", list(_FORMAS), "av_voz", "voz" if d.get("voz") else "sonido", _FORMAS,
                           on_change=_cambiar_voz)
        if forma == "voz":
            st.caption("Después del sonido, una voz en español dice el jugador y lo que lleva, por ejemplo: «Stephen Curry, 3 triples». "
                       "Solo lee los avisos de esta sección: las demás alertas de ScoreLine (lesiones, líneas, reglas…) suenan sin voz. "
                       "Usa las voces de tu navegador o de tu celular, y se oye aunque estés en otra pestaña. Con ScoreLine abierta en "
                       "varias pestañas, suena una sola vez.")
        if st.button("Probar cómo suena", key="av_oir", icon=":material/volume_up:"):
            alertas._enviar([_ejemplo()])
        st.caption("El botón 🔊 del panel flotante silencia el sonido y la voz. En el celular, ntfy suena con el tono del teléfono pero no lee "
                   "el aviso: la voz solo se oye con ScoreLine abierta.")


@st.fragment
def _celular():
    d = avisos.datos()
    st.markdown('<div class="av-h">En tu celular</div>', unsafe_allow_html=True)
    with st.container(key="av_k_cel"):
        si = st.toggle("Recibir los avisos en el celular, aunque ScoreLine esté cerrada", d["celular"], key="av_cel",
                       on_change=lambda: avisos.usar_celular(st.session_state["av_cel"]))
        if not si:
            st.caption("Con la app gratuita ntfy te llegan como una notificación más, aunque tengas la página cerrada.")
            return
        st.markdown("1. Instala la app gratuita **ntfy**: [Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy) o "
                    "[iPhone](https://apps.apple.com/us/app/ntfy/id1625396347). No hace falta crear una cuenta.\n"
                    "2. En la app toca **+** y pega este canal:")
        st.code(d["canal"], language=None)
        st.button("Enviar un aviso de prueba", key="av_probar", on_click=_probar, icon=":material/send:")
        res = st.session_state.pop("av_prueba", None)
        if res == "":
            st.success("Enviado. Debería sonar en tu celular en unos segundos.")
        elif res or avisos.envio["error"]:
            st.warning(f"No llegó: {res or avisos.envio['error']}.")
        st.caption("Cuando termina el último partido de fútbol del día, también te llega qué líneas van en racha y cuáles aciertan más.")
        st.caption("Entra a ScoreLine al menos una vez al día: si pasa 12 horas sin visitas, Streamlit la duerme y deja de vigilar los partidos.")


def render():
    st.markdown(_CSS, unsafe_allow_html=True)
    movimiento.script(_JS)
    st.title("Avisos en vivo")
    st.caption("Elige un partido de fútbol o de la NBA y toca lo que quieres vigilar, o escríbelo: te aviso en cuanto pase.")
    _componer()
    _lista()
    _como_suena()
    _celular()
