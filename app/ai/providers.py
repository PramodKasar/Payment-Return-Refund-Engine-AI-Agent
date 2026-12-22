"""OpenAI-compatible chat adapter: Gemini, OpenAI and xAI Grok through ONE code path.

The agent speaks Anthropic-style blocks (text / tool_use / tool_result). This module translates them to the OpenAI
chat-completions wire format and back, so the same agent loop, tools and guardrails run on any provider.
All failures raise ClaudeUnavailable, which the agent turns into a graceful offline fallback.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import httpx

from app.ai.client import ClaudeUnavailable
from app.config import settings

ENDPOINTS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openai": "https://api.openai.com/v1",
    "xai": "https://api.x.ai/v1",
}
LABELS = {"anthropic": "Claude", "gemini": "Gemini", "openai": "OpenAI", "xai": "Grok", "scripted": "Offline model"}

_transport: httpx.BaseTransport | None = None      # tests inject httpx.MockTransport
_sleep = time.sleep
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_RETRIES = 3


def _clean_schema(schema, gemini: bool):
    """Gemini's compatibility layer is stricter about JSON-schema keywords."""
    if not gemini or not isinstance(schema, dict):
        return schema
    return {k: _clean_schema(v, gemini) for k, v in schema.items() if k not in ("additionalProperties", "$schema", "default")}


def convert_tools(tools: list, gemini: bool = False) -> list:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": _clean_schema(t["input_schema"], gemini)}} for t in tools]


def convert_messages(system: str, messages: list, gemini: bool = False) -> list:
    out: list = [{"role": "system", "content": system}]
    names: dict = {}                                            # tool_call_id -> function name (Gemini wants it on tool results)
    for m in messages:
        c = m["content"]
        if isinstance(c, str):
            out.append({"role": m["role"], "content": c})
            continue
        if m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in c if b.get("type") == "text")
            calls = []
            for b in c:
                if b.get("type") == "tool_use":
                    names[b["id"]] = b["name"]
                    tc = {"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}}
                    if b.get("extra_content"):                  # e.g. Gemini 3 thought signatures must be echoed back
                        tc["extra_content"] = b["extra_content"]
                    calls.append(tc)
            msg: dict = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            texts = []
            for b in c:
                if b.get("type") == "tool_result":
                    content = b["content"] if isinstance(b["content"], str) else json.dumps(b["content"])
                    tm = {"role": "tool", "tool_call_id": b["tool_use_id"], "content": content}
                    if gemini and b["tool_use_id"] in names:
                        tm["name"] = names[b["tool_use_id"]]
                    out.append(tm)
                elif b.get("type") == "text":
                    texts.append(b["text"])
            if texts:
                out.append({"role": "user", "content": "\n".join(texts)})
    return out


def _post(backend: str, payload: dict) -> dict:
    key = settings.llm_key(backend)
    if not key:
        raise ClaudeUnavailable(f"{backend.upper()}_API_KEY is not set")
    base = (os.getenv(f"{backend.upper()}_BASE_URL") or ENDPOINTS[backend]).rstrip("/")   # override for proxies / OpenRouter / Groq
    url = base + "/chat/completions"
    last = ""
    for attempt in range(MAX_RETRIES + 1):
        try:
            with httpx.Client(timeout=httpx.Timeout(60.0, connect=8.0), transport=_transport) as c:
                r = c.post(url, json=payload, headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as exc:
            last = f"{type(exc).__name__}"
        else:
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError as exc:
                    raise ClaudeUnavailable("provider returned invalid JSON") from exc
            detail = r.text[:160].replace("\n", " ")
            last = f"HTTP {r.status_code}: {detail}"
            if r.status_code not in RETRY_STATUS:             # 400/401/403/404: retrying cannot help
                raise ClaudeUnavailable(last)
            if r.status_code == 429 and attempt < MAX_RETRIES:  # free tiers rate-limit: honour Retry-After (capped)
                try:
                    wait = min(float(r.headers.get("retry-after", 0)), 20.0)
                except ValueError:
                    wait = 0.0
                _sleep(max(wait, 1.5 * (attempt + 1)))
                continue
        if attempt < MAX_RETRIES:
            _sleep(1.0 * (2 ** attempt))
    raise ClaudeUnavailable(last or "request failed")


@dataclass
class _Resp:
    content: list
    stop_reason: str


def chat(backend: str, system: str, messages: list, tools: list | None, max_tokens: int, model: str | None = None) -> _Resp:
    gemini = backend == "gemini"
    payload: dict = {"model": model or settings.llm_model, "messages": convert_messages(system, messages, gemini), "max_tokens": max_tokens}
    if tools:
        payload["tools"] = convert_tools(tools, gemini)
        payload["tool_choice"] = "auto"
    data = _post(backend, payload)
    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ClaudeUnavailable("unexpected response shape from provider") from exc
    blocks: list = []
    if msg.get("content"):
        blocks.append({"type": "text", "text": msg["content"] if isinstance(msg["content"], str) else json.dumps(msg["content"])})
    for i, tc in enumerate(msg.get("tool_calls") or []):
        fn = tc.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        block = {"type": "tool_use", "id": tc.get("id") or f"call_{int(time.time() * 1000)}_{i}", "name": fn.get("name", ""),
                 "input": args if isinstance(args, dict) else {}}
        if tc.get("extra_content"):
            block["extra_content"] = tc["extra_content"]
        blocks.append(block)
    return _Resp(blocks, "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn")


def chat_text(backend: str, system: str, user: str, max_tokens: int) -> str:
    resp = chat(backend, system, [{"role": "user", "content": user}], None, max_tokens)
    return "".join(b["text"] for b in resp.content if b["type"] == "text").strip()


class OpenAICompatLLM:
    """Agent model backed by Gemini / OpenAI / Grok."""

    def __init__(self, backend: str):
        if backend not in ENDPOINTS:
            raise ClaudeUnavailable(f"unknown provider {backend!r}")
        if not settings.llm_key(backend):
            raise ClaudeUnavailable(f"{backend.upper()}_API_KEY is not set")
        self.name = backend

    def complete(self, system: str, messages: list, tools: list):
        from app.agent.llm import LLMResponse

        r = chat(self.name, system, messages, tools, max_tokens=1200)
        return LLMResponse(r.content, r.stop_reason)
