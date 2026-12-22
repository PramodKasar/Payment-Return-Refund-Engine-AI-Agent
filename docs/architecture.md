# Architecture

## Layers
1. **UI (Streamlit)** – talks only to the API via `ui/api_client.py` (httpx; never raises into pages; GET retried once; POST never blindly retried).
2. **API (FastAPI, `app/main.py`)** – `/chat`, `/refunds`, `/webhooks/gateway`, `/escalations`, `/metrics`, `/reconcile`, `/sample-orders`, `/eval-report`, `/health` (+ `/worker/run`, `/simulate/chargeback`, `/returns/{id}/received`, `/eval-run`).
3. **Agent (`app/agent`)** – guardrail pre-scan → LLM tool loop (cap 8) → result card. Tools exposed to the model: `order_lookup`, `check_eligibility`, `risk_check`, `propose_decision`.
4. **Guardrails (`app/guardrails`)** – `injection.py` (pre-LLM), `limits.py` (cap, duplicates, velocity, rate, lockout), `validators.py` (gate in front of every state change).
5. **Executor (`agent/decision.py`)** – validates the proposal, then runs `create_return → return_label → request_refund` or `escalate` in one DB transaction.
6. **Payment engine (`app/core`, `app/payments`, `app/disputes`)** – idempotency, state machines, ledger, gateway, webhooks, retries, reconciliation, chargebacks.
7. **Evals** – `policy_engine.py` is ground truth and is never imported by agent-side code.

## Refund lifecycle
`propose_decision` ✔ → return `APPROVED → LABEL_ISSUED`, refund `PENDING` (ledger: Dr sales_returns / Cr refunds_payable) →
worker claims (`PROCESSING`), simulated carrier receipt (`RECEIVED`), gateway submit (idempotent) → settle → signed webhook `refund.succeeded` →
refund `SUCCEEDED` (Dr refunds_payable / Cr cash_gateway), return `REFUNDED`. Failure paths: transient → `PENDING` with backoff;
decline / exhausted retries → `FAILED`, reservation released, dead-letter row + escalation; `refund.reversed` → `REVERSED`, ledger reversed, review case.

## Concurrency model
SQLite connections run `BEGIN IMMEDIATE` per transaction (serialised writers = row-lock equivalent). `create_refund` additionally advances
`orders.version` with `UPDATE … WHERE version = :seen`; on Postgres the same code gives optimistic concurrency. No DB transaction is held across a gateway call.

## Webhook sequencing
Each gateway refund emits events with a per-refund `seq`. The handler applies an event only when `seq == last_applied + 1`; early events wait,
stale ones are `ignored_stale`, duplicates (same `event_id`) are no-ops, and events from a superseded gateway attempt are ignored.
