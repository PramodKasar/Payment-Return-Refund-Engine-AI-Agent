"""st.session_state helpers."""
from __future__ import annotations

import uuid

import streamlit as st


def session_id() -> str:
    if "session_id" not in st.session_state:
        st.session_state.session_id = uuid.uuid4().hex
    return st.session_state.session_id


def history() -> list:
    return st.session_state.setdefault("chat_history", [])


def add_message(role: str, content: str, card: dict | None = None, guardrails: list | None = None) -> None:
    history().append({"role": role, "content": content, "card": card, "guardrails": guardrails or []})


def new_session() -> None:
    st.session_state.session_id = uuid.uuid4().hex
    st.session_state.chat_history = []
    st.session_state.pop("prefill", None)
