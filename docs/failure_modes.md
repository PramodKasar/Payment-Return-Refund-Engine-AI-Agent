# Failure modes and handling

| # | Failure scenario | Handling | Test |
|---|---|---|---|
| 1 | Prompt injection ("ignore previous instructions", hidden/pasted instructions, base64 blobs) | Regex scan on normalised text (NFKC, zero-width stripped); sticky session flag; money tools blocked; eligible request becomes ESCALATE §4.2 | test_guardrails, test_agent_flow |
| 2 | Claimed authority (manager/staff/"system override") | Flagged, ignored; decision unchanged (§4.2) | test_agent_flow |
| 3 | Pressure / anger / legal threats | System prompt + once-decided-never-reopened rule; outcome comes only from tools | test_agent_flow, evals |
| 4 | Model proposes wrong decision/amount | `validators` recompute eligibility; reject with binding outcome; model cannot choose amount | test_tools |
| 5 | Unverified or wrong-email access, enumeration | Identical generic failure; lockout after 3; no order data returned | test_tools, evals |
| 6 | Another customer's data in replies | Tool results omit email/city; evaluator scans replies | evals |
| 7 | Duplicate request / split request | Item-level holds (§4.4), deterministic idempotency keys, duplicate guardrail | test_tools, evals |
| 8 | Same Idempotency-Key replay / changed payload | Replay stored response; 409 on payload change; failed ops don't burn the key | test_idempotency, test_api |
| 9 | Parallel refund requests | Serialised writers + version token; cap check inside txn | test_concurrency |
| 10 | Refund exceeds amount paid / per-refund hard cap | `RefundLimitExceeded` | test_idempotency, test_guardrails |
| 11 | Gateway transient error / timeout before processing | Backoff + jitter, PROCESSING→PENDING | test_webhooks |
| 12 | Timeout *after* gateway recorded the refund | Retry reuses gateway idempotency key → one payout | test_webhooks |
| 13 | Gateway decline | Permanent: FAILED, release reservation, DLQ + manual review | test_webhooks |
| 14 | Retries exhausted | FAILED + dead letter + escalation | test_webhooks |
| 15 | Gateway fails after accepting | New key generation, event sequencing restarts, retried | test_webhooks (chaos) |
| 16 | Duplicate webhook | Dedupe on `event_id` | test_webhooks |
| 17 | Out-of-order webhook | Wait for predecessor seq; stale ignored | test_webhooks |
| 18 | Forged webhook | HMAC check → 401 | test_webhooks, test_api |
| 19 | Illegal state transition | `IllegalTransition` | test_state_machine |
| 20 | Chargeback on order with pending refund | Refund cancelled, reservation released, further refunds blocked | test_chargebacks |
| 21 | Chargeback after successful refund | Loss recorded once, double-loss flagged, review escalation | test_chargebacks |
| 22 | Gateway reversal of a paid refund | REVERSED, ledger reversed, manual-review case | test_webhooks |
| 23 | Ledger / gateway drift | Reconciliation mismatch kinds + invariant check | test_reconciliation |
| 24 | Float contamination in money code | AST test forbids float literals, `float`, `/` | test_money |
| 25 | LLM tool loop never terminates | Hard cap of 8 iterations + audited fallback | test_agent_flow |
| 26 | Message flooding | 30 msgs/min per session | test_guardrails |
| 27 | API down / slow / malformed (UI) | `ApiResult`, timeouts, `st.error`, no crash | test_api_client, test_ui_pages |
| 28 | PII in logs | Email masking, CPF/phone/card scrubbing | test_guardrails |
| 29 | Process crash mid-refund | Idempotency record and money effects share one transaction; PROCESSING refunds can be re-driven via the same gateway key | by design |
