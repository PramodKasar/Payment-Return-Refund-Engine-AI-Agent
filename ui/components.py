"""Reusable render functions: money formatting, status pills, decision card with progress steppers, sidebar status."""
from __future__ import annotations

import streamlit as st

from ui import api_client, theme

PROVIDER_LABELS = {"anthropic": "Claude", "gemini": "Gemini", "openai": "OpenAI", "xai": "Grok", "scripted": "Offline model"}
RETURN_STEPS = ["REQUESTED", "APPROVED", "LABEL_ISSUED", "RECEIVED", "REFUNDED"]
REFUND_STEPS = ["PENDING", "PROCESSING", "SUCCEEDED"]


def format_brl(minor) -> str:
    minor = int(minor or 0)
    sign = "-" if minor < 0 else ""
    whole, cents = divmod(abs(minor), 100)
    return f"{sign}R$ {whole:,}".replace(",", ".") + f",{cents:02d}"


def format_brl_compact(minor) -> str:
    """R$ 15,42 mi / R$ 482 mil for big KPI numbers; exact format below R$ 100.000."""
    v = int(minor or 0) / 100
    if abs(v) >= 1_000_000:
        return f"R$ {v / 1_000_000:.2f} mi".replace(".", ",")
    if abs(v) >= 100_000:
        return f"R$ {v / 1_000:.0f} mil"
    return format_brl(minor)


def badge(label: str | None) -> str:
    """Streamlit-native coloured text (kept for backwards compatibility)."""
    colors = {"good": "green", "bad": "red", "warn": "orange", "info": "blue", "muted": "gray"}
    if not label:
        return ":gray[—]"
    return f":{colors.get(theme.STATE_TONE.get(label, 'muted'), 'gray')}[**{label}**]"


def decision_card(card: dict, guardrails: list | None = None, show_guardrails: bool = False) -> None:
    if not card or not card.get("decision"):
        return
    dec = card["decision"]
    tone = theme.STATE_TONE.get(dec, "muted")
    ret, ref = card.get("return_status"), card.get("refund_status")
    steps = ""
    if ret in RETURN_STEPS or ret in ("DENIED", "ESCALATED"):
        if ret in RETURN_STEPS:
            steps += f'<div class="muted" style="font-size:.74rem;margin-top:10px">RETURN</div>{theme.stepper(RETURN_STEPS, ret, tone)}'
    if ref:
        steps += (f'<div class="muted" style="font-size:.74rem;margin-top:8px">REFUND</div>'
                  f'{theme.stepper(REFUND_STEPS, ref if ref in REFUND_STEPS else "PENDING", theme.STATE_TONE.get(ref, "info"), failed=ref in ("FAILED", "REVERSED"))}')
    extra = f' · escalation #{card["escalation_id"]}' if card.get("escalation_id") else ""
    st.markdown(
        f'<div class="dcard" style="--tone:{theme.TONES[tone]}"><div class="top"><div>'
        f'<div class="muted" style="font-size:.74rem;letter-spacing:.08em">DECISION</div>{theme.pill(dec)}{theme.pills(card.get("clause_ids", []), "accent")}'
        f'<div class="muted" style="font-size:.8rem;margin-top:4px">return: {theme.esc(ret or "—")} · refund: {theme.esc(ref or "—")}{theme.esc(extra)}</div></div>'
        f'<div style="text-align:right"><div class="muted" style="font-size:.74rem;letter-spacing:.08em">REFUND AMOUNT</div>'
        f'<div class="amt">{format_brl(card.get("refund_amount_minor", 0))}</div></div></div>{steps}</div>', unsafe_allow_html=True)
    if show_guardrails and guardrails:
        with st.expander("🛡️ Guardrail results", expanded=False):
            for g in guardrails:
                st.markdown(f"{'✅' if g['passed'] else '⛔'} `{g['name']}` {g.get('detail', '')}")


def error_box(result) -> None:
    st.error(result.error or "Something went wrong.")


def ledger_status(ledger: dict) -> None:
    if ledger.get("ok"):
        st.success(f"Ledger balanced: debits = credits = {format_brl(ledger['debits_minor'])}")
    else:
        st.error(f"LEDGER IMBALANCE: debits {format_brl(ledger['debits_minor'])} ≠ credits {format_brl(ledger['credits_minor'])}")


def money_table(rows: list, money_cols: list) -> list:
    return [{k: (format_brl(v) if k in money_cols else v) for k, v in r.items()} for r in rows]


@st.cache_data(ttl=5, show_spinner=False)
def _status():
    h, l = api_client.health(), api_client.llm_status()
    return {"health": {"ok": h.ok, "data": h.data, "error": h.error}, "llm": {"ok": l.ok, "data": l.data}}


def system_status() -> dict:
    return _status()


def sidebar_status() -> dict:
    """Consistent status block on every page. Returns the status dict."""
    s = _status()
    with st.sidebar:
        st.markdown("### 💸 Refund Engine")
        h = s["health"]
        if h["ok"]:
            d = h["data"]
            llm = (s["llm"]["data"] or {}) if s["llm"]["ok"] else {}
            backend = llm.get("backend", "scripted")
            live = backend != "scripted"
            label = PROVIDER_LABELS.get(backend, backend)
            st.markdown(theme.pill("API online", "good") + theme.pill(f"{label} · {llm.get('model', '?')}" if live else "Offline model", "accent" if live else "warn")
                        + theme.pill("Real Olist data" if d["data_source"] == "olist" else f"{d['data_source']} data", "good" if d["data_source"] == "olist" else "warn")
                        + theme.pill("Ledger ✓" if d["ledger_ok"] else "Ledger ✗", "good" if d["ledger_ok"] else "bad"), unsafe_allow_html=True)
            st.caption(f"Simulated today: **{d['simulated_today']}** · {d['orders']:,} orders")
        else:
            st.markdown(theme.pill("API offline", "bad"), unsafe_allow_html=True)
            st.caption(h["error"])
            st.code("make api", language="bash")
        if st.button("↻ Refresh status", width="stretch", key="refresh_status"):
            st.cache_data.clear()
            st.rerun()
        st.divider()
    return s
