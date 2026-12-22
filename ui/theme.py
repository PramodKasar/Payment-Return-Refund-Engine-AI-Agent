"""Design system: one place for CSS, colours, KPI cards, pills, hero banner and Plotly styling (Python only)."""
from __future__ import annotations

import html

import plotly.express as px
import streamlit as st

ACCENT, GOOD, BAD, WARN, INFO, MUTED = "#7C83FF", "#34D399", "#F87171", "#FBBF24", "#60A5FA", "#8B93AD"
PALETTE = [ACCENT, "#34D399", "#FBBF24", "#F87171", "#60A5FA", "#C084FC", "#2DD4BF", "#FB923C", "#A3E635", "#F472B6"]
px.defaults.template = "plotly_dark"
px.defaults.color_discrete_sequence = PALETTE
px.defaults.color_continuous_scale = ["#2A3358", "#7C83FF"]
TONES = {"good": GOOD, "bad": BAD, "warn": WARN, "info": INFO, "accent": ACCENT, "muted": MUTED}
STATE_TONE = {"APPROVE": "good", "APPROVED": "good", "SUCCEEDED": "good", "LABEL_ISSUED": "good", "RECEIVED": "good", "REFUNDED": "good",
              "DENY": "bad", "DENIED": "bad", "FAILED": "bad", "REVERSED": "bad", "ESCALATE": "warn", "ESCALATED": "warn",
              "PENDING": "info", "PROCESSING": "info", "REQUESTED": "info", "CLOSED": "muted", "open": "warn", "approved": "good", "rejected": "bad"}

_CSS = """
<style>
:root { --card:#131A2E; --card2:#182140; --line:#252E4D; --txt:#E6E9F5; --muted:#8B93AD; --accent:#7C83FF; }
.block-container { padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1280px; }
header[data-testid="stHeader"] { background: transparent; }
h1, h2, h3 { letter-spacing: -0.02em; }
section[data-testid="stSidebar"] { background: #0E1427; border-right: 1px solid var(--line); }
.hero { background: radial-gradient(1200px 300px at 0% 0%, rgba(124,131,255,.28), transparent 60%), linear-gradient(135deg,#151D38,#0F1630);
        border:1px solid var(--line); border-radius: 18px; padding: 26px 30px; margin-bottom: 18px; }
.hero h1 { margin:0 0 6px 0; font-size: 2rem; }
.hero p { margin:0; color: var(--muted); font-size: 1.02rem; max-width: 880px; }
.kpi { background: var(--card); border:1px solid var(--line); border-radius: 14px; padding: 14px 16px; height: 100%; }
.kpi .l { color: var(--muted); font-size:.74rem; text-transform: uppercase; letter-spacing:.08em; }
.kpi .v { font-size: clamp(1.15rem, 1.55vw, 1.55rem); font-weight: 700; margin-top: 2px; line-height:1.2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.kpi .s { color: var(--muted); font-size:.78rem; margin-top: 3px; }
.pill { display:inline-block; padding: 2px 10px; border-radius: 999px; font-size:.76rem; font-weight:600; border:1px solid; margin: 0 4px 4px 0; white-space:nowrap; }
.panel { background: var(--card); border:1px solid var(--line); border-radius: 14px; padding: 16px 18px; margin-bottom: 12px; }
.panel h4 { margin: 0 0 6px 0; font-size: 1rem; }
.muted { color: var(--muted); }
.dcard { background: linear-gradient(160deg,#161F3D,#121A33); border:1px solid var(--line); border-left: 5px solid var(--tone); border-radius: 14px;
         padding: 16px 18px; margin-top: 10px; }
.dcard .top { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap; }
.dcard .amt { font-size: 1.7rem; font-weight: 800; }
.stepper { display:flex; gap:0; margin: 12px 0 2px 0; flex-wrap: wrap; }
.step { flex:1; min-width: 92px; text-align:center; font-size:.72rem; color: var(--muted); position:relative; padding-top: 18px; }
.step:before { content:""; position:absolute; top:4px; left:50%; width:12px; height:12px; margin-left:-6px; border-radius:50%; background:#2A3358; z-index:2; }
.step:after { content:""; position:absolute; top:9px; left:-50%; width:100%; height:2px; background:#2A3358; z-index:1; }
.step:first-child:after { display:none; }
.step.done { color: var(--txt); } .step.done:before, .step.done:after { background: var(--tone); }
.step.bad { color: #F87171; } .step.bad:before { background:#F87171; }
.flow { display:flex; gap:12px; flex-wrap:wrap; }
.flow > div { flex:1; min-width: 200px; background: var(--card); border:1px solid var(--line); border-radius: 14px; padding: 14px 16px; }
.flow b { color: var(--accent); }
.stButton > button, .stFormSubmitButton > button { border-radius: 10px; font-weight: 600; }
div[data-testid="stChatMessage"] { background: var(--card); border:1px solid var(--line); border-radius: 14px; padding: 10px 14px; }
div[data-testid="stTabs"] button[role="tab"] { font-weight: 600; }
div[data-testid="stDataFrame"] { border:1px solid var(--line); border-radius: 12px; overflow: hidden; }
</style>
"""


def setup(title: str, icon: str) -> None:
    """Page config + global CSS. Must be the first Streamlit call on every page."""
    st.set_page_config(page_title=f"{title} · Refund Engine", page_icon=icon, layout="wide", initial_sidebar_state="expanded")
    st.markdown(_CSS, unsafe_allow_html=True)


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def pill(label, tone: str | None = None) -> str:
    tone = tone or STATE_TONE.get(str(label), "muted")
    c = TONES.get(tone, MUTED)
    return f'<span class="pill" style="color:{c};border-color:{c}55;background:{c}18">{esc(label)}</span>'


def pills(labels, tone: str | None = None) -> str:
    return "".join(pill(x, tone) for x in labels) or '<span class="muted">—</span>'


def hero(title: str, subtitle: str, badges: str = "") -> None:
    st.markdown(f'<div class="hero"><h1>{esc(title)}</h1><p>{esc(subtitle)}</p><div style="margin-top:12px">{badges}</div></div>', unsafe_allow_html=True)


def kpi(col, label: str, value, sub: str = "", tone: str | None = None) -> None:
    color = f' style="color:{TONES[tone]}"' if tone in TONES else ""
    col.markdown(f'<div class="kpi"><div class="l">{esc(label)}</div><div class="v"{color}>{esc(value)}</div><div class="s">{esc(sub)}</div></div>', unsafe_allow_html=True)


def panel(title: str, body_html: str) -> None:
    st.markdown(f'<div class="panel"><h4>{esc(title)}</h4>{body_html}</div>', unsafe_allow_html=True)


def stepper(steps: list, current: str | None, tone: str = "good", failed: bool = False) -> str:
    """steps: ordered state names. Everything up to and including `current` is 'done'."""
    idx = steps.index(current) if current in steps else -1
    c = TONES.get(tone, GOOD)
    out = []
    for i, name in enumerate(steps):
        cls = "done" if i <= idx else ""
        if failed and i == idx:
            cls = "bad"
        out.append(f'<div class="step {cls}">{esc(name.replace("_", " ").title())}</div>')
    return f'<div class="stepper" style="--tone:{c}">{"".join(out)}</div>'


def style_fig(fig, height: int = 320):
    fig.update_layout(template="plotly_dark", height=height, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", colorway=PALETTE,
                      margin=dict(l=8, r=8, t=36, b=8), font=dict(family="sans-serif", color="#CBD0E6"), legend=dict(orientation="h", y=-0.2))
    fig.update_xaxes(gridcolor="#1F2847", zeroline=False)
    fig.update_yaxes(gridcolor="#1F2847", zeroline=False)
    return fig
