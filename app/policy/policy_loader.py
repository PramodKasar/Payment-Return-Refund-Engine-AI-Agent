"""Loads clause text from return_policy.md (for citations and the agent prompt)."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

POLICY_PATH = Path(__file__).with_name("return_policy.md")
_CLAUSE = re.compile(r"^\*\*(§\d+\.\d+)\*\*\s+(.*)$")


@lru_cache(maxsize=1)
def load_clauses() -> dict:
    out = {}
    for line in POLICY_PATH.read_text(encoding="utf-8").splitlines():
        m = _CLAUSE.match(line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out


def policy_text() -> str:
    return POLICY_PATH.read_text(encoding="utf-8")


def clause_text(clause_id: str) -> str:
    return load_clauses().get(clause_id, "")


def valid_clause_ids(ids) -> bool:
    known = load_clauses()
    return bool(ids) and all(i in known for i in ids)


def clause_sort_key(cid: str):
    a, b = cid.lstrip("§").split(".")
    return int(a), int(b)


def sort_clauses(ids) -> list:
    return sorted(set(ids), key=clause_sort_key)
