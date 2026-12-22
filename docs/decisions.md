# Decisions (ambiguities resolved)

1. **Structure extensions** – added `app/payments/refund_service.py`, `app/payments/webhooks.py`, `app/agent/llm.py`, `scripts/synthetic_olist.py` (no `__init__.py` files; namespace packages).
2. **Offline LLM** – `ScriptedLLM` mirrors the Anthropic tool protocol so tests/evals/demos run without a key. `LLM_BACKEND=auto` picks Claude when `ANTHROPIC_API_KEY` is set.
3. **Tools exposed to the model** – `order_lookup`, `check_eligibility`, `risk_check`, `propose_decision`. `create_return`, `return_label`, `request_refund`, `escalate` are executed by code after validation (and each re-validates), so the model can never call a money tool directly.
4. **Policy clause added** – §4.4 (one refund per item; total ≤ amount paid) for duplicates/caps. Clause IDs: APPROVE = base + §4.1; ESCALATE = base + escalation clauses; DENY = the denying clause.
5. **Damaged vs final-sale** – a damaged/defective item in a final-sale category is still refundable under §2.1 (consumer-protection default); §1.2 applies to change-of-mind/used claims. Mixed bundles refund only returnable items and cite §1.2.
6. **Damaged without description** – the tool returns DENY §2.1 with `needs_info`; the agent asks for the description before proposing.
7. **Amounts** – change of mind: item value, shipping deducted; damaged: items + shipping; used: min(50% cap, value − 10% fee), shipping deducted (§2.2/§4.3). Threshold comparison is strict (`>`).
8. **Velocity (§3.2)** – ≥3 prior non-failed refunds (system + legacy history) in the previous 60 days → ESCALATE.
9. **Open dispute** → DENY §3.3 (blocks refunds).
10. **Injection** – *blocking* categories (override, hidden instruction, skip-verification, exfiltration) are sticky and turn an approvable request into ESCALATE §4.2; *authority claims, pressure and amount claims* are ignored without changing the outcome.
11. **Refund timing** – refund is reserved at approval and released to the gateway once the return is `RECEIVED`; `auto_receive=True` simulates the carrier scan so demos complete (`POST /returns/{id}/received` exists for the manual path).
12. **Refund allocation** – across original payments: credit card → debit → boleto → voucher, never beyond each payment (§4.1); installments are carried on the allocation.
13. **Concurrency** – SQLite `BEGIN IMMEDIATE` + optimistic version column.
14. **Rates in basis points** – gateway failure rates are integers to keep floats out of the payment path.
15. **Reconciliation** snapshots the gateway first, then compares in one transaction.
16. **Payment-failure / chargeback escalations** are acknowledged in the admin UI; no money moves from that screen.
17. **Eval isolation** – evals run on a copy of the DB; each case uses a distinct order and customer.
