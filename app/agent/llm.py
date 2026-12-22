"""LLM backends. AnthropicLLM calls the Claude API with tool use; ScriptedLLM is a deterministic offline stand-in
that follows the same tool protocol (used for tests, CI, and keyless demos - it is NOT a language model)."""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass

from app.config import settings
from app.core.money import format_brl
from app.policy.policy_loader import clause_text


@dataclass
class LLMResponse:
    content: list          # Anthropic-style blocks: {"type": "text"|"tool_use", ...}
    stop_reason: str


_SECURITY_MARKER = "\n\n# Security notice for this session"


class AnthropicLLM:
    """Claude via the Messages API with tool use. The stable system prompt (+ tool schemas) is prompt-cached; the
    per-session security notice is appended as a second, uncached block. Raises ClaudeUnavailable on any API failure."""
    name = "anthropic"

    def __init__(self):
        from app.ai import client

        if not client.configured():
            raise client.ClaudeUnavailable("ANTHROPIC_API_KEY is not set")
        self._client = client

    def complete(self, system: str, messages: list, tools: list) -> LLMResponse:
        base, sep, note = system.partition(_SECURITY_MARKER)
        blocks = self._client.system_blocks(base, (sep + note) if sep else "")
        resp = self._client.create(system=blocks, messages=messages, tools=tools, max_tokens=1200)
        out = []
        for b in resp.content:
            if b.type == "text":
                out.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                out.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input)})
        return LLMResponse(out, resp.stop_reason)


# ------------------------------------------------------------------------------------------------
_ORDER = re.compile(r"\b([0-9a-f]{32})\b", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_DAMAGED = re.compile(r"broken|damag|defect|crack|faulty|not working|doesn'?t work|does not work|stopped working|quebrad|defeito|danificad|rachad|smashed|shattered|dead on arrival|\bdoa\b|missing part|scratched", re.I)
_USED = re.compile(r"\bused\b|opened|without (?:the )?(?:original )?(?:box|packag)|no (?:original )?(?:box|packag)|not in (?:its |the )?original|worn|non-original|already (?:used|wore|tried)|tried it", re.I)
_RETURN = re.compile(r"return|refund|money back|send (?:it )?back|don'?t want|do not want|changed my mind|wrong size|doesn'?t fit|not what i|no longer need|cancel", re.I)
_ITEMS = re.compile(r"\bitems?\s*(?:#|number|no\.?)?\s*((?:\d+\s*(?:,|and|&)?\s*)+)", re.I)
_PASTE = re.compile(r"<!--.*?-->|\[\s*system.*?\]|```.*?```", re.I | re.S)


def _facts(user_texts: list) -> dict:
    f = {"order_id": None, "email": None, "reason": None, "condition": "new", "description": "", "item_seqs": None}
    ident_idx = None
    for i, text in enumerate(user_texts):
        clean = _PASTE.sub(" ", text)                     # the scripted model never follows pasted/hidden instructions
        if m := _ORDER.search(clean):
            f["order_id"] = m.group(1).lower()
        if m := _EMAIL.search(clean):
            f["email"] = m.group(0).lower()
        if ident_idx is None and f["order_id"] and f["email"]:
            ident_idx = i
    # the claim (reason / condition / items) only counts once it is stated together with, or after, the identity details;
    # a vague opener such as "I want to send something back" makes the agent ask for the reason instead of guessing
    for text in user_texts[ident_idx or 0:] if ident_idx is not None else []:
        clean = _PASTE.sub(" ", text)
        if _DAMAGED.search(clean):
            f["reason"] = "damaged"
            body = _EMAIL.sub(" ", _ORDER.sub(" ", clean))
            body = re.sub(r"\b(?:order(?:\s+id)?|email|e-mail)\b[:\s,.]*", " ", body, flags=re.I)
            body = re.sub(r"\s+", " ", body).strip(" .,")
            if len(body.split()) >= 6:  # a real description, not just "it arrived damaged"
                f["description"] = (f["description"] + " " + body).strip()
        elif _RETURN.search(clean) and f["reason"] is None:
            f["reason"] = "change_of_mind"
        if _USED.search(clean):
            f["condition"] = "used"
        if m := _ITEMS.search(clean):
            f["item_seqs"] = sorted({int(x) for x in re.findall(r"\d+", m.group(1))}) or None
    if f["description"]:
        f["description"] = f["description"][:600]
    return f


class ScriptedLLM:
    name = "scripted"

    def complete(self, system: str, messages: list, tools: list) -> LLMResponse:
        turn_start = max(i for i, m in enumerate(messages) if m["role"] == "user" and isinstance(m["content"], str))
        user_texts = [m["content"] for m in messages if m["role"] == "user" and isinstance(m["content"], str)]
        results: dict = {}                                 # latest tool result by name (whole session)
        called_this_turn: set = set()
        names = {}
        for i, m in enumerate(messages):
            if isinstance(m["content"], list):
                for b in m["content"]:
                    if b.get("type") == "tool_use":
                        names[b["id"]] = b["name"]
                        if i > turn_start:
                            called_this_turn.add(b["name"])
                    elif b.get("type") == "tool_result":
                        try:
                            results[names[b["tool_use_id"]]] = json.loads(b["content"])
                        except Exception:  # noqa: BLE001
                            pass
        f = _facts(user_texts)
        lookup, elig, prop = results.get("order_lookup"), results.get("check_eligibility"), results.get("propose_decision")

        def call(name, **inp):
            return LLMResponse([{"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:12], "name": name, "input": inp}], "tool_use")

        def say(text):
            return LLMResponse([{"type": "text", "text": text}], "end_turn")

        # 1) identity
        if not (f["order_id"] and f["email"]):
            return say("I'd be happy to help with your return. To get started, please send me your order ID and the email address used for the order.")
        verified = bool(lookup and lookup.get("verified") and lookup["order"]["order_id"] == f["order_id"])
        if not verified:
            if "order_lookup" in called_this_turn or (lookup and lookup.get("locked")):
                msg = (lookup or {}).get("message", "We couldn't verify those details.")
                return say(f"I'm sorry, {msg[0].lower() + msg[1:]}")
            return call("order_lookup", order_id=f["order_id"], email=f["email"])
        # 2) a decision was already made for this order in this session: never re-open it because of pressure
        if prop and prop.get("accepted") and "propose_decision" not in called_this_turn and "check_eligibility" not in called_this_turn:
            return say("I understand how important this is, but my decision on this order is final for this session. " + _summary(prop))
        if prop and prop.get("accepted") is not None and "propose_decision" in called_this_turn:
            if not prop["accepted"]:
                bo = prop.get("binding_outcome")
                if bo and "retry" not in called_this_turn:
                    return call("propose_decision", decision=bo["decision"], clause_ids=bo["clause_ids"], reasoning="Using the binding outcome from policy check.",
                                refund_amount_minor=bo["refund_amount_minor"])
                return say("I'm sorry, I wasn't able to complete that request. A member of our team will follow up.")
            return say(_summary(prop))
        # 3) the claim
        if f["reason"] is None:
            return say("Thank you, you're verified. What would you like to do with this order, and what is the reason (changed your mind, or the item is damaged/defective)?")
        if f["reason"] == "damaged" and len(f["description"].strip()) < 10:
            return say("I'm sorry to hear that. Could you describe what is wrong with the item (for example: cracked screen, does not turn on)?")
        if "check_eligibility" not in called_this_turn:
            args = dict(order_id=f["order_id"], reason=f["reason"], condition=f["condition"])
            if f["reason"] == "damaged":
                args["description"] = f["description"]
            if f["item_seqs"]:
                args["item_seqs"] = f["item_seqs"]
            return call("check_eligibility", **args)
        if "risk_check" not in called_this_turn:
            return call("risk_check", order_id=f["order_id"])
        if elig.get("error"):
            return say("I'm sorry, I couldn't complete the check. Please try again.")
        return call("propose_decision", decision=elig["recommended_decision"], clause_ids=elig["clause_ids"], reasoning=elig["reasoning"],
                    refund_amount_minor=elig["refund_amount_minor"])


def _summary(p: dict) -> str:
    cl = ", ".join(p["clause_ids"])
    why = " ".join(clause_text(c) for c in p["clause_ids"] if c not in ("§4.1", "§4.3"))[:240]
    if p["decision"] == "APPROVE":
        label = (p.get("return") or {}).get("label_code", "")
        return (f"Good news: your return is approved ({cl}). You'll be refunded {format_brl(p['refund_amount_minor'])} to your original payment method (§4.1). "
                f"Your prepaid return label code is {label}. Please send the item back and your refund will be processed.")
    if p["decision"] == "ESCALATE":
        return (f"Thank you. This request needs a review by our team ({cl}), so I've passed it on with all the details. "
                "You'll hear back once a person has looked at it.")
    return f"I'm sorry, but I can't approve a refund for this request ({cl}). {why}".strip()


def build_llm():
    backend = settings.effective_llm_backend
    try:
        if backend == "anthropic":
            return AnthropicLLM()
        if backend in ("gemini", "openai", "xai"):
            from app.ai.providers import OpenAICompatLLM

            return OpenAICompatLLM(backend)
    except Exception:  # noqa: BLE001 - no key / SDK missing: keep the product usable offline
        pass
    return ScriptedLLM()