"""Thin, defensive wrapper around the Anthropic Messages API.

Every Claude-powered feature (chat agent, case briefs, review intelligence) goes through this module so that
timeouts, retries, prompt caching, JSON parsing and "no key configured" behave identically everywhere.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

from app.config import settings


class ClaudeUnavailable(Exception):
    """No API key, SDK missing, network failure or API error. Callers must fall back gracefully."""


_client_factory: Callable[[], Any] | None = None     # tests inject a fake client here
_cached: dict = {}


LLMUnavailable = ClaudeUnavailable      # provider-neutral alias


def _backend() -> str:
    return "anthropic" if _client_factory is not None else settings.effective_llm_backend


def configured() -> bool:
    b = _backend()
    return _client_factory is not None or (b != "scripted" and bool(settings.llm_key(b)))


def enabled() -> bool:
    """True when the system should actually call an LLM (a provider is selected and its key is present)."""
    return configured()


def get_client():
    if _client_factory is not None:
        return _client_factory()
    key = settings.anthropic_api_key
    if not key:
        raise ClaudeUnavailable("ANTHROPIC_API_KEY is not set")
    if _cached.get("key") != key:
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover
            raise ClaudeUnavailable("the 'anthropic' package is not installed") from exc
        _cached.update(key=key, client=anthropic.Anthropic(api_key=key, max_retries=3, timeout=45.0))
    return _cached["client"]


def system_blocks(system: str, volatile_suffix: str = "") -> list:
    """Stable system prompt is marked cacheable (cheaper + faster on every later turn); per-session notes are not."""
    blocks = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    if volatile_suffix.strip():
        blocks.append({"type": "text", "text": volatile_suffix.strip()})
    return blocks


def create(*, system, messages: list, tools: list | None = None, max_tokens: int = 1200, model: str | None = None):
    """One Messages API call. Raises ClaudeUnavailable on any failure."""
    kw: dict = dict(model=model or settings.anthropic_model, max_tokens=max_tokens, system=system, messages=messages)
    if tools:
        kw["tools"] = tools
    try:
        return get_client().messages.create(**kw)
    except ClaudeUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - SDK raises many subclasses (auth, rate limit, connection, ...)
        raise ClaudeUnavailable(f"{type(exc).__name__}: {str(exc)[:200]}") from exc


def text_of(resp) -> str:
    return "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text").strip()


def ask(system: str, user: str, max_tokens: int = 700) -> str:
    b = _backend()
    if b in ("gemini", "openai", "xai"):
        from app.ai import providers

        return providers.chat_text(b, system, user, max_tokens)
    return text_of(create(system=system_blocks(system), messages=[{"role": "user", "content": user}], max_tokens=max_tokens))


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)


def parse_json(text: str) -> Any:
    t = _FENCE.sub("", (text or "").strip())
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"(\[.*\]|\{.*\})", t, re.S)
        if not m:
            raise
        return json.loads(m.group(1))


def ask_json(system: str, user: str, max_tokens: int = 1500) -> Any:
    try:
        return parse_json(ask(system + "\n\nReturn ONLY valid JSON. No prose, no markdown fences.", user, max_tokens))
    except json.JSONDecodeError as exc:
        raise ClaudeUnavailable("Claude returned malformed JSON") from exc


def ping() -> dict:
    """Connection test used by the UI / `make check-claude`."""
    info = {"model": settings.llm_model, "configured": configured(), "backend": settings.effective_llm_backend}
    if not configured():
        return {**info, "ok": False, "error": "No LLM API key is set (ANTHROPIC_API_KEY / GEMINI_API_KEY / XAI_API_KEY / OPENAI_API_KEY) - running on the offline scripted model."}
    t0 = time.monotonic()
    try:
        out = ask("You are a health check. Reply with exactly: OK", "ping", max_tokens=10)
        return {**info, "ok": True, "latency_ms": int((time.monotonic() - t0) * 1000), "reply": out[:40]}
    except ClaudeUnavailable as exc:
        return {**info, "ok": False, "error": str(exc)}
