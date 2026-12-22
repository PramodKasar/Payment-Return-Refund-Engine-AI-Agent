"""Gateway interface, errors and HMAC webhook signing."""
from __future__ import annotations

import hashlib
import hmac
from abc import ABC, abstractmethod
from dataclasses import dataclass


class GatewayError(Exception):
    """Transient gateway failure (HTTP 5xx style) - safe to retry."""


class GatewayTimeout(GatewayError):
    """No response. The gateway MAY have recorded the refund, so retries must reuse the idempotency key."""


class GatewayDeclined(Exception):
    """Permanent rejection - do not retry; goes to manual review."""


class InvalidSignature(Exception):
    pass


@dataclass
class GatewayAck:
    gateway_ref: str
    status: str


def sign_payload(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, signature: str | None) -> None:
    if not signature or not hmac.compare_digest(sign_payload(secret, body), signature):
        raise InvalidSignature("bad webhook signature")


class PaymentGateway(ABC):
    @abstractmethod
    def submit_refund(self, *, idempotency_key: str, order_id: str, refund_id: int, amount_minor: int,
                      allocations: list) -> GatewayAck: ...

    @abstractmethod
    def get_refund(self, gateway_ref: str) -> dict | None: ...

    @abstractmethod
    def list_refunds(self) -> list: ...
