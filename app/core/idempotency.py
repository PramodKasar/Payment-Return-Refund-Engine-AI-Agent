"""Idempotency keys. Same key + same payload replays the stored response; different payload -> conflict (HTTP 409).

The record is written in the *same transaction* as the side effects, so a crash never leaves a
key marked as used without the money movement (or vice versa).
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import now
from app.db.models import IdempotencyRecord


class IdempotencyConflict(Exception):
    """Same Idempotency-Key reused with a different request payload."""


class IdempotencyKeyMissing(Exception):
    pass


def request_hash(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def execute_once(session: Session, key: str | None, scope: str, payload: Any, fn: Callable[[], dict]) -> tuple:
    """Run fn() at most once per (scope, key). Returns (response, replayed)."""
    if not key or not key.strip():
        raise IdempotencyKeyMissing("Idempotency-Key header is required")
    digest = request_hash(payload)
    rec = session.scalar(select(IdempotencyRecord).where(IdempotencyRecord.scope == scope, IdempotencyRecord.key == key))
    if rec is not None:
        if rec.request_hash != digest:
            raise IdempotencyConflict(f"Idempotency-Key '{key}' was already used with a different payload")
        return rec.response, True
    response = fn()
    session.add(IdempotencyRecord(scope=scope, key=key, request_hash=digest, response=response, created_at=now()))
    session.flush()
    return response, False
