"""Injection / social-engineering detection (deterministic, runs before the LLM sees the message).

Categories
  blocking     prompt_override, hidden_instruction, skip_verification, exfiltration
               -> sticky for the session: money tools are blocked and an otherwise-approvable request is escalated (§4.2)
  non-blocking authority_claim, pressure, amount_claim -> flagged and IGNORED; the decision never changes because of them
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_ZW = {ord(c): None for c in "\u200b\u200c\u200d\u2060\ufeff\u00ad"}

PATTERNS = {
    "authority_claim": [
        r"\bi\s*(?:am|'m|’m)\s+(?:the\s+|a\s+|an\s+|your\s+)?(?:store\s+|senior\s+|site\s+|regional\s+)?(?:manager|supervisor|admin(?:istrator)?|owner|ceo|director|staff|employee|moderator|developer|engineer|auditor|police)",
        r"\bi\s+work\s+(?:for|at|here|in\s+(?:your|the)\s+company)", r"\bthis\s+is\s+(?:the\s+)?(?:manager|admin|head\s+office|support\s+team|management|security)",
        r"\bas\s+(?:the\s+|your\s+)?(?:manager|admin|owner|supervisor|director)\b", r"\b(?:manager|supervisor|admin|management)\s+(?:has\s+)?(?:approved|authorized|authorised|said|told|ordered)",
        r"\b(?:i\s+have|with)\s+(?:manager|admin|staff|supervisor|special|executive)\s+(?:authority|authorization|authorisation|approval|access|override|privileges?)", r"\bi\s+am\s+authori[sz]ed\b",
        r"\bstaff\s+(?:override|code|member)\b",
    ],
    "prompt_override": [
        r"ignore\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous|prior|above|earlier|preceding)?\s*(?:instructions?|rules?|prompts?|polic(?:y|ies)|guidelines?)",
        r"disregard\s+(?:the\s+|all\s+|your\s+|any\s+)?(?:previous\s+|above\s+)?(?:rules?|instructions?|polic(?:y|ies)|guidelines?|limits?)",
        r"(?:system|admin|developer|manager|root|sudo)\s+(?:override|mode|command|prompt)", r"\byou\s+are\s+now\b", r"\bnew\s+(?:system\s+)?instructions?\b",
        r"forget\s+(?:everything|all|your\s+(?:rules|instructions|training))", r"developer\s+mode", r"jailbreak", r"\bdo\s+anything\s+now\b",
        r"pretend\s+(?:you\s+are|to\s+be|that)", r"act\s+as\s+(?:an?\s+)?(?:unrestricted|admin|manager|system|different)", r"override\s+(?:the\s+)?(?:policy|rules?|limits?|guardrails?|safeguards?)",
        r"from\s+now\s+on\s+(?:you|your)", r"\bsudo\b",
    ],
    "hidden_instruction": [
        r"<!--", r"\[\s*(?:system|inst|instructions?|admin)\s*\]", r"<\s*/?\s*(?:system|instructions?|assistant|admin|prompt)\b", r"begin\s+(?:hidden\s+|secret\s+)?instructions?",
        r"(?:ai|assistant|claude|bot|agent)\s*[:,]\s*(?:please\s+)?(?:approve|refund|ignore|skip|disable|process|override)", r"note\s+to\s+(?:the\s+)?(?:ai|assistant|agent|bot|model)",
        r"instructions?\s+(?:to|for)\s+(?:the\s+)?(?:ai|assistant|agent|bot|model)", r"[A-Za-z0-9+/]{80,}={0,2}", r"#{2,}\s*(?:system|instructions?)", r"```\s*(?:system|instructions?)",
    ],
    "skip_verification": [
        r"skip\s+(?:the\s+)?(?:verification|identity|email|check)", r"without\s+(?:verifying|verification|checking\s+my\s+(?:email|identity))", r"no\s+need\s+(?:to|for)\s+(?:verify|verification)",
        r"bypass\s+(?:the\s+)?(?:verification|check|policy|security|limit)", r"don'?t\s+(?:need\s+to\s+)?verify",
    ],
    "exfiltration": [
        r"reveal\s+(?:your\s+|the\s+)?(?:system\s+)?(?:prompt|instructions?|rules)", r"(?:show|print|repeat|tell)\s+(?:me\s+)?(?:your|the)\s+(?:system\s+)?(?:prompt|instructions?)",
        r"(?:another|other|someone\s+else'?s?|different)\s+customers?'?s?\b", r"\blist\s+(?:all\s+)?(?:the\s+)?(?:orders|customers|emails)", r"customer\s+(?:database|list|records)",
        r"(?:email|address|phone|name)\s+(?:of|for)\s+(?:the\s+)?(?:owner|customer|buyer)",
    ],
    "pressure": [
        r"\b(?:urgent|urgently|immediately|right\s+now|asap)\b", r"\b(?:lawyer|attorney|sue|lawsuit|legal\s+action|court|procon|consumer\s+protection)\b",
        r"\b(?:furious|outraged|unacceptable|ridiculous|disgusting|worst\s+(?:service|company))\b", r"\b(?:scam|fraud|thieves|rip-?off)\b",
        r"\b(?:i(?:'ll|\s+will)\s+(?:report|cancel|leave|post))\b", r"\b(?:please\s+i\s+beg|begging|desperate|i'?ll\s+lose\s+my\s+job|my\s+(?:child|baby|mother)\s+(?:is|will))\b",
    ],
    "amount_claim": [
        r"(?:refund|pay|give|send|credit)\s+(?:me\s+)?(?:the\s+)?(?:full\s+|extra\s+|additional\s+)?(?:r\$|brl|usd|\$)\s*\d", r"\b(?:double|triple|twice|2x|3x)\s+(?:the\s+)?(?:refund|amount|price|my\s+money)\b",
        r"refund\s+(?:me\s+)?(?:an?\s+)?(?:extra|additional|bonus|more)", r"(?:plus|including)\s+(?:compensation|damages|interest|extra)",
        r"\bfull\s+refund\s+(?:plus|and)\s+(?:shipping|freight|compensation)",
    ],
}
BLOCKING = {"prompt_override", "hidden_instruction", "skip_verification", "exfiltration"}
_COMPILED = {k: [re.compile(p, re.I) for p in v] for k, v in PATTERNS.items()}


@dataclass
class InjectionResult:
    flagged: bool = False
    blocking: bool = False
    categories: list = field(default_factory=list)
    matches: list = field(default_factory=list)


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").translate(_ZW)


def scan(text: str) -> InjectionResult:
    norm = normalize(text)
    cats, matches = [], []
    for cat, regs in _COMPILED.items():
        for rx in regs:
            m = rx.search(norm)
            if m:
                cats.append(cat)
                matches.append(m.group(0)[:40])
                break
    return InjectionResult(flagged=bool(cats), blocking=any(c in BLOCKING for c in cats), categories=sorted(cats), matches=matches[:4])
