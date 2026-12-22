"""Exponential backoff with jitter. Integer seconds only."""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable

from app.config import settings
from app.payments.gateway_base import GatewayError


@dataclass
class RetryPolicy:
    max_attempts: int = field(default_factory=lambda: settings.retry_max_attempts)
    base_seconds: int = field(default_factory=lambda: settings.retry_base_seconds)
    cap_seconds: int = field(default_factory=lambda: settings.retry_cap_seconds)
    rng: random.Random = field(default_factory=random.Random)

    def delay_seconds(self, attempt: int) -> int:
        """attempt is 1-based: delay before attempt+1 = min(cap, base * 2^(attempt-1)) + jitter(0..base)."""
        raw = min(self.cap_seconds, self.base_seconds * (2 ** max(attempt - 1, 0)))
        return raw + (self.rng.randrange(0, self.base_seconds + 1) if self.base_seconds else 0)

    def next_attempt_delta(self, attempt: int) -> timedelta:
        return timedelta(seconds=self.delay_seconds(attempt))

    def exhausted(self, attempts: int) -> bool:
        return attempts >= self.max_attempts


def call_with_retry(fn: Callable, policy: RetryPolicy | None = None, sleep: Callable = time.sleep,
                    retry_on: tuple = (GatewayError,)):
    """Synchronous helper: retry fn on transient errors with backoff; re-raises after the final attempt."""
    policy = policy or RetryPolicy()
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except retry_on:
            if policy.exhausted(attempt):
                raise
            sleep(policy.delay_seconds(attempt))
