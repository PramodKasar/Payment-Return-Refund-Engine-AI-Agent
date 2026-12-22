"""SQLAlchemy models. Every monetary column is an integer number of centavos (suffix _minor)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import now


class Base(DeclarativeBase):
    pass


def _ts():
    return mapped_column(DateTime, default=now)


# ----------------------------------------------------------------------------- Olist-derived data
class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # Olist customer_id (per order)
    unique_id: Mapped[str] = mapped_column(String(40), index=True)  # Olist customer_unique_id (the person)
    email: Mapped[str] = mapped_column(String(120), index=True)  # synthetic, deterministic
    city: Mapped[str] = mapped_column(String(80), default="")
    state: Mapped[str] = mapped_column(String(4), default="")


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="delivered")
    purchase_ts: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivered_ts: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    items_total_minor: Mapped[int] = mapped_column(Integer, default=0)
    freight_minor: Mapped[int] = mapped_column(Integer, default=0)
    paid_minor: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=0)  # optimistic concurrency token
    rebased: Mapped[bool] = mapped_column(Boolean, default=False)


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (UniqueConstraint("order_id", "seq"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[str] = mapped_column(String(40), default="")
    category: Mapped[str] = mapped_column(String(80), default="")
    price_minor: Mapped[int] = mapped_column(Integer)
    freight_minor: Mapped[int] = mapped_column(Integer, default=0)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (UniqueConstraint("order_id", "seq"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(20))  # credit_card | boleto | voucher | debit_card
    installments: Mapped[int] = mapped_column(Integer, default=1)
    value_minor: Mapped[int] = mapped_column(Integer)


class Review(Base):
    __tablename__ = "reviews"
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    score: Mapped[int] = mapped_column(Integer, default=5)
    title: Mapped[str] = mapped_column(String(200), default="")
    comment: Mapped[str] = mapped_column(Text, default="")


class Scenario(Base):
    """A return scenario assigned to a real order (drives demo + eval generation)."""
    __tablename__ = "scenarios"
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    tag: Mapped[str] = mapped_column(String(40), index=True)
    claim: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(200), default="")


class PriorRefund(Base):
    """Refund history that pre-dates this system (used to seed repeat-returner scenarios)."""
    __tablename__ = "prior_refunds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_unique_id: Mapped[str] = mapped_column(String(40), index=True)
    order_ref: Mapped[str] = mapped_column(String(40), default="")
    amount_minor: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime)


# ----------------------------------------------------------------------------- returns / refunds
class ReturnRequest(Base):
    __tablename__ = "returns"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    customer_unique_id: Mapped[str] = mapped_column(String(40), index=True, default="")
    state: Mapped[str] = mapped_column(String(20), index=True)
    reason: Mapped[str] = mapped_column(String(30), default="")
    condition: Mapped[str] = mapped_column(String(20), default="new")
    description: Mapped[str] = mapped_column(Text, default="")
    item_seqs: Mapped[list] = mapped_column(JSON, default=list)
    refund_amount_minor: Mapped[int] = mapped_column(Integer, default=0)
    clause_ids: Mapped[list] = mapped_column(JSON, default=list)
    label_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    session_id: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    version: Mapped[int] = mapped_column(Integer, default=0)


class Refund(Base):
    __tablename__ = "refunds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    return_id: Mapped[int | None] = mapped_column(ForeignKey("returns.id"), nullable=True, index=True)
    customer_unique_id: Mapped[str] = mapped_column(String(40), index=True, default="")
    amount_minor: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(20), index=True)
    allocations: Mapped[list] = mapped_column(JSON, default=list)  # [{payment_seq,type,installments,amount_minor}]
    gateway_ref: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    key_generation: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_event_seq: Mapped[int] = mapped_column(Integer, default=0)
    dead_lettered: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    version: Mapped[int] = mapped_column(Integer, default=0)

    @property
    def gateway_idempotency_key(self) -> str:
        return f"rf-{self.id}-g{self.key_generation}"


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (UniqueConstraint("scope", "key"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(60))
    key: Mapped[str] = mapped_column(String(200))
    request_hash: Mapped[str] = mapped_column(String(64))
    response: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = _ts()


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint("debit_minor >= 0 AND credit_minor >= 0", name="ck_nonneg"),
        Index("ix_ledger_txn", "txn_id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    txn_id: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(30))
    account: Mapped[str] = mapped_column(String(40), index=True)
    debit_minor: Mapped[int] = mapped_column(Integer, default=0)
    credit_minor: Mapped[int] = mapped_column(Integer, default=0)
    order_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    refund_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    memo: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = _ts()


class WebhookEvent(Base):
    __tablename__ = "webhook_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(60), unique=True)
    type: Mapped[str] = mapped_column(String(40))
    gateway_ref: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    refund_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    state: Mapped[str] = mapped_column(String(20), default="received")  # received|applied|ignored_stale|ignored
    received_at: Mapped[datetime] = _ts()


class Dispute(Base):
    __tablename__ = "disputes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    amount_minor: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(10), default="open")  # open|won|lost
    loss_minor: Mapped[int] = mapped_column(Integer, default=0)
    double_loss_minor: Mapped[int] = mapped_column(Integer, default=0)
    source_event_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    flagged_for_review: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Escalation(Base):
    __tablename__ = "escalations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(30), default="agent")  # agent|payment_failure|chargeback
    order_id: Mapped[str] = mapped_column(String(40), index=True)
    session_id: Mapped[str] = mapped_column(String(60), default="")
    return_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    refund_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open|approved|rejected
    amount_minor: Mapped[int] = mapped_column(Integer, default=0)
    reasoning: Mapped[str] = mapped_column(Text, default="")
    risk_flags: Mapped[list] = mapped_column(JSON, default=list)
    clause_ids: Mapped[list] = mapped_column(JSON, default=list)
    resolution_note: Mapped[str] = mapped_column(Text, default="")
    resolved_by: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = _ts()
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DeadLetter(Base):
    __tablename__ = "dead_letters"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    refund_id: Mapped[int] = mapped_column(Integer, index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = _ts()
    session_id: Mapped[str] = mapped_column(String(60), index=True, default="")
    order_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    event: Mapped[str] = mapped_column(String(30), default="decision")
    decision: Mapped[str | None] = mapped_column(String(12), nullable=True)
    clause_ids: Mapped[list] = mapped_column(JSON, default=list)
    reasoning: Mapped[str] = mapped_column(Text, default="")
    guardrails: Mapped[list] = mapped_column(JSON, default=list)
    risk_flags: Mapped[list] = mapped_column(JSON, default=list)
    trace_id: Mapped[str | None] = mapped_column(String(80), nullable=True)


class ReconciliationRun(Base):
    __tablename__ = "reconciliation_runs"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    ts: Mapped[datetime] = _ts()
    checked: Mapped[int] = mapped_column(Integer, default=0)
    mismatches: Mapped[int] = mapped_column(Integer, default=0)
    invariant_ok: Mapped[bool] = mapped_column(Boolean, default=True)


class ReconciliationMismatch(Base):
    __tablename__ = "reconciliation_mismatches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    refund_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gateway_ref: Mapped[str | None] = mapped_column(String(60), nullable=True)
    ours: Mapped[str] = mapped_column(String(120), default="")
    theirs: Mapped[str] = mapped_column(String(120), default="")
    detail: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = _ts()


# ----------------------------------------------------------------------------- the *gateway's* own books
class GatewayRefund(Base):
    __tablename__ = "gateway_refunds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gateway_ref: Mapped[str] = mapped_column(String(60), unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True)
    order_id: Mapped[str] = mapped_column(String(40))
    refund_id: Mapped[int] = mapped_column(Integer)
    amount_minor: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|succeeded|failed|declined|reversed
    seq: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()


class GatewayEvent(Base):
    __tablename__ = "gateway_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(60), unique=True)
    gateway_ref: Mapped[str] = mapped_column(String(60), index=True)
    type: Mapped[str] = mapped_column(String(40))
    seq: Mapped[int] = mapped_column(Integer, default=0)
    body: Mapped[str] = mapped_column(Text)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()
