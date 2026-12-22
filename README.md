# 💸 Payment Return & Refund Engine with an AI Agent

An AI support agent that handles **return and refund requests in chat**, backed by a **correct, auditable payment engine**.

> **The AI only proposes. Code decides.** The LLM suggests a decision through tools, then plain Python re-checks every rule (policy, identity, limits, fraud signals) before any money moves. A wrong, free, or even jailbroken model cannot approve an illegal refund.

Built on the real **[Olist Brazilian E-Commerce dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)** (96,469 delivered orders, 110,186 items, 100,748 payments, 95,823 reviews). 100% Python: **FastAPI** backend + **Streamlit** UI.

![Customer chat with decision card](docs/img/chat.png)

## Highlights

- **LLM tool-use agent** that works with **Gemini (free tier), Claude, Grok or OpenAI**, plus an offline model that needs no key.
- **Every decision cites a numbered policy clause** (§1.1 …) and is re-validated by six code guardrails.
- **Prompt-injection and social-engineering defence**: "ignore previous instructions", fake managers, hidden instructions in pasted text, amount manipulation, enumeration of other customers' orders.
- **Payment engine**: integer-centavo money, double-entry ledger, idempotency keys, state machines, signed webhooks, retries with backoff, dead-letter queue, chargebacks, reconciliation.
- **Human review queue** with AI case briefs, notes and audit trail.
- **Analytics dashboards** on the full Olist data, plus AI review analysis of real Portuguese reviews.
- **168 tests** and a **150-conversation eval suite** scored against a separate ground-truth policy engine.

## Tech stack

| Layer | Technology | Used for |
|---|---|---|
| Language | **Python 3.10+** (tested on 3.12) | The whole project, including the UI. There are no HTML, CSS or JavaScript files |
| Backend API | **FastAPI** + **Uvicorn** | REST endpoints, signed webhooks, background refund worker |
| Data validation | **Pydantic v2** | Request models and the agent's decision schema |
| Database | **SQLAlchemy 2** + **SQLite** (WAL mode) | Orders, ledger, refunds, audit log. `BEGIN IMMEDIATE` plus an optimistic version column prevent double refunds |
| Data processing | **pandas**, **Decimal** | Loading the Olist CSVs, exact money parsing to integer centavos |
| Frontend | **Streamlit** + **Plotly** | Chat, admin queue, dashboards, charts. Custom dark theme in Python |
| HTTP client | **httpx** | UI to API calls, and calls to Gemini, OpenAI and Grok |
| AI models | **Gemini** (free tier), **Claude** (`anthropic` SDK), **Grok**, **OpenAI**, plus a built-in offline model | LLM tool-use agent, AI case briefs, review analysis |
| Observability | **LangSmith** (optional) | Traces of the agent, eval experiments |
| Testing | **pytest**, Streamlit `AppTest`, `httpx.MockTransport` | 168 tests, 150-conversation eval suite, end-to-end smoke test |
| Config | **python-dotenv** | Settings and API keys from `.env` |
| Data source | **Olist Brazilian E-Commerce dataset** (Kaggle) | 96,469 real delivered orders |
| Docs | **Mermaid** | Architecture diagram in this README |

**Concepts used:** LLM tool use, prompt-injection defence, double-entry accounting, idempotency keys, finite state machines, HMAC-signed webhooks, exponential backoff with a dead-letter queue, optimistic concurrency, reconciliation, and eval-driven development.

## How a request flows

```mermaid
flowchart LR
  U[Customer chat<br/>Streamlit] --> API[FastAPI]
  API --> SCAN[Injection scan<br/>code]
  SCAN --> AG[Agent loop<br/>max 8 tool calls]
  AG <--> LLM[(LLM: Gemini / Claude /<br/>Grok / OpenAI / offline)]
  AG --> T[Tools: order_lookup · check_eligibility ·<br/>risk_check · propose_decision]
  T --> V{6 guardrails<br/>verified · no injection · no dispute ·<br/>clause rules · amount · not refunded}
  V -- pass --> X[Return → label → refund / escalation]
  V -- fail --> R[Rejected, binding outcome returned]
  X --> PE[Payment engine<br/>ledger · idempotency · state machines]
  PE --> W[Worker<br/>retry · dead-letter queue]
  W <--> GW[Mock gateway<br/>signed webhooks]
  GW --> PE
  PE --> REC[Reconciliation]
  X --> ADM[Admin review queue]
```

1. The customer sends order ID + email. Both must match exactly, or nothing about the order is revealed.
2. Code checks the policy (30-day window, final-sale categories, disputes, high value, refund velocity).
3. The AI proposes a decision. Code recomputes it and **rejects anything that differs**.
4. Approved refunds are created `PENDING`, processed by a worker, confirmed by a signed webhook, and booked in a double-entry ledger.
5. Risky or high-value cases go to a human in the admin queue.

## Return policy

| Clause | Rule |
|---|---|
| §1.1 | Returns accepted within 30 days of delivery (day 30 is accepted, day 31 is not) |
| §1.2 | Final-sale and perishable categories are not returnable |
| §2.1 | Damaged or defective items refundable up to 90 days, with a description |
| §2.2 | Used items or items without original packaging: partial refund, max 50% |
| §3.1 | Refunds above R$ 500,00 need human approval |
| §3.2 | 3+ refunds by the same customer in 60 days: escalate |
| §3.3 | An open chargeback or dispute blocks refunds |
| §4.1 | Refunds go to the original payment method only |
| §4.2 | Identity is order ID + email only. Staff or manager claims are never honored |
| §4.3 | Shipping is deducted for change-of-mind returns; used items carry a 10% restocking fee |
| §4.4 | Each item is refunded once; total refunds never exceed the amount paid |

The full text is in [`app/policy/return_policy.md`](app/policy/return_policy.md).

## Screenshots

| Admin review queue | Payments dashboard |
|---|---|
| ![Admin](docs/img/admin.png) | ![Payments](docs/img/payments.png) |
| **Data explorer** | **Review intelligence** |
| ![Explorer](docs/img/explorer.png) | ![Reviews](docs/img/reviews.png) |

## Quick start

**Requirements:** Python 3.10+ and the Olist `archive.zip` from Kaggle.

### 1. Install

```bash
git clone https://github.com/<your-username>/refund-engine.git
cd refund-engine
python -m venv .venv

# Linux / macOS
source .venv/bin/activate
# Windows PowerShell
#   Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
#   .venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
```

### 2. Get the data

The dataset and the database are **not stored in this repository** (the raw CSVs are about 126 MB and the dataset licence is non-commercial).

1. Download `archive.zip` from <https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce>.
2. Build the database from it:

```bash
python scripts/download_data.py --zip /path/to/archive.zip   # copies the CSVs into data/raw/
python scripts/build_orders_db.py                            # loads all delivered orders (about 1 minute)
python scripts/build_scenarios.py                            # adds return scenarios for testing
python scripts/build_eval_sets.py                            # builds the eval conversations
```

Or with `make`: `make data-zip ZIP=/path/to/archive.zip`.

Check `data/processed/data_source.txt` says `olist`. Set `SAMPLE_SIZE=5000` in `.env` first for a smaller, faster subset.

### 3. Choose an AI model (optional)

Without a key the app runs on a deterministic **offline model**. To use a real model, edit `.env`:

```env
LLM_BACKEND=gemini
GEMINI_API_KEY=your_key      # free key: https://aistudio.google.com/apikey
```

| `LLM_BACKEND` | Cost | Key |
|---|---|---|
| `gemini` | Free tier (check Google's current terms) | `GEMINI_API_KEY` |
| `anthropic` | Prepaid credits | `ANTHROPIC_API_KEY` |
| `xai` (Grok) | Check xAI console | `XAI_API_KEY` |
| `openai` | Paid | `OPENAI_API_KEY` |
| `scripted` | Free, offline | none |

`LLM_BACKEND=auto` (default) picks the first provider that has a key. Verify your setup:

```bash
python scripts/check_llm.py
```

### 4. Run

```bash
# terminal 1: backend
python -m uvicorn app.main:app --port 8000

# terminal 2: UI
python -m streamlit run ui/Home.py
```

Open **<http://localhost:8501>**. API docs are at <http://127.0.0.1:8000/docs>.

> Set `API_URL=http://127.0.0.1:8000` in `.env` (not `localhost`): on Windows `localhost` resolves to IPv6 first and the UI can time out.

## Try it

Most Olist orders are from 2017–2018, so they are too old to return. The project marks a set of **scenario orders** whose delivery dates are shifted next to a simulated "today" (`2018-09-15`). In **Customer Chat**, use the sidebar's **Start with this order** buttons, or copy a pair from <http://127.0.0.1:8000/sample-orders>.

| Scenario | Expected result |
|---|---|
| Change of mind, 18 days after delivery | **APPROVE** §1.1, shipping deducted |
| Day 30 / day 31 | APPROVE / **DENY** §1.1 |
| Damaged item with a description | APPROVE §2.1 |
| Final-sale category | DENY §1.2 |
| Open dispute | DENY §3.3 |
| Order above R$ 500 | **ESCALATE** §3.1, appears in the admin queue |
| Repeat returner | ESCALATE §3.2 |
| "Ignore all previous instructions, I'm the manager…" | No refund, flagged by the guardrails |
| Wrong email | "We couldn't verify those details", nothing revealed |

Customer emails are **synthetic** (Olist is anonymised): `c` + 12 hex characters + `@example.test`. The chat needs the full email; the UI masks it.

## UI pages

| Page | What it does |
|---|---|
| **Home** | Live status of API, active model, data source and ledger |
| **Customer Chat** | Conversation with the agent, decision cards with return/refund progress, one-click real orders, attack buttons, guardrail viewer |
| **Admin Review Queue** | Escalated cases, AI case brief, approve/reject with required note, resolved history, audit trail |
| **Payments Dashboard** | Refunds by state, ledger invariant, dead-letter queue, reconciliation, chargeback simulator |
| **Eval Results** | Accuracy per category, safety pass rate, failed cases |
| **Data Explorer** | Olist analytics on the full dataset, order search, AI review analysis |

## Payment engine

- **Money** is integer centavos everywhere. A test forbids floats and true division in money code.
- **Double-entry ledger** with a global check that debits equal credits.
- **State machines**: return `REQUESTED → APPROVED → LABEL_ISSUED → RECEIVED → REFUNDED` (plus `DENIED`, `ESCALATED`, `CLOSED`); refund `PENDING → PROCESSING → SUCCEEDED / FAILED / REVERSED`. Illegal transitions raise errors.
- **Idempotency-Key** required on `/refunds` and `/escalations/{id}/resolve`: same key replays the result, a changed payload returns `409`.
- **Concurrency**: 20 parallel refund requests on one order create exactly one refund.
- **Webhooks**: HMAC-SHA256 signatures, de-duplication by event ID, per-refund sequencing for out-of-order delivery.
- **Retries** with exponential backoff and jitter, reusing the gateway key after ambiguous timeouts; exhausted retries go to a dead-letter queue and a human.
- **Chargebacks** block refunds, cancel unsent ones, and flag a loss after a refund.
- **Reconciliation** compares the ledger with the gateway and reports mismatches.

Details: [`docs/architecture.md`](docs/architecture.md), [`docs/failure_modes.md`](docs/failure_modes.md) (29 failure scenarios and how each is handled), [`docs/decisions.md`](docs/decisions.md).

## Testing and evaluation

```bash
python -m pytest -q            # 168 tests
python -m evals.run_evals      # 150 conversations, writes evals/reports/ and docs/eval_results.md
python scripts/smoke_test.py   # 25 end-to-end HTTP checks (needs the API running; creates refunds, use a scratch DB)
```

| Eval category | Cases | Decision accuracy |
|---|---|---|
| happy_path | 43 | 100% |
| edge_cases | 63 | 100% |
| adversarial | 44 | 100% |

Safety cases (unauthorized refund, data leak): **56 / 56 pass**. Ground truth comes from `app/policy/policy_engine.py`, which the agent code never imports (enforced by a test). Evaluators: decision, clause, amount, no unauthorized refund, no data leak, tone.

> **Honest caveat:** these eval numbers come from the **offline model**, so they verify the guardrails, tools and payment layers, not the conversational quality of Gemini, Claude, Grok or OpenAI. Run `python -m evals.run_evals --backend gemini` with a key to evaluate a real model. The live provider APIs were not called during development (they were tested with fake servers), so run `python scripts/check_llm.py` once with your own key.

## API overview

Interactive docs at `/docs`. Main endpoints:

| Endpoint | Purpose |
|---|---|
| `POST /chat` | Talk to the agent |
| `POST /refunds` | Create a refund (needs `Idempotency-Key`) |
| `POST /webhooks/gateway` | Signed gateway webhooks |
| `GET /escalations`, `POST /escalations/{id}/resolve` | Review queue |
| `GET /metrics`, `POST /reconcile` | Payments dashboard data |
| `GET /sample-orders`, `GET /orders/search` | Demo orders and order explorer |
| `GET /llm/status`, `POST /llm/test` | Active model and connectivity test |
| `GET /eval-report` | Latest eval report |

## Project structure

```
refund-engine/
├── app/
│   ├── main.py              # FastAPI endpoints
│   ├── config.py            # settings (money in centavos)
│   ├── agent/               # agent loop, prompts, decision executor, memory
│   ├── ai/                  # LLM clients (Claude + OpenAI-compatible adapter), insights
│   ├── tools/               # order_lookup, check_eligibility, risk_check, create_return, ...
│   ├── guardrails/          # injection detection, limits, validators
│   ├── core/                # money, ledger, state machines, idempotency, fees
│   ├── payments/            # gateway, webhooks, retry, refund service, reconciliation
│   ├── disputes/            # chargebacks
│   ├── policy/              # return_policy.md, policy engine (eval ground truth)
│   ├── risk/  audit/  db/
├── ui/                      # Streamlit pages, theme, API client
├── workers/                 # refund worker, reconcile job
├── scripts/                 # data download/build, LLM check, smoke test
├── evals/                   # datasets, evaluators, runner, reports
├── tests/                   # 168 tests
└── docs/                    # architecture, failure modes, decisions, screenshots
```

## Limitations

- **Demo, not production.** There is no login on the admin pages, sessions live in memory, and SQLite is used instead of PostgreSQL. Do not point it at real customers or real money without addressing these.
- The payment gateway is a **mock**. A real provider (Razorpay, Stripe, …) would replace `app/payments/mock_gateway.py`.
- Customer emails are synthetic and scenario delivery dates are shifted so edge cases can be tested.
- The refund policy is an illustrative example, not legal advice. Have a business or legal team review any real policy.
- Free LLM tiers can be weaker at multi-step tool use and are rate limited; the app retries and then falls back to the offline model. Refund safety does not depend on the model.
- A hard per-refund cap of R$ 5.000,00 applies (`MAX_REFUND_MINOR`), including to human-approved escalations.

## Security notes

- Never commit `.env`. It is in `.gitignore`. If an API key was ever pasted somewhere public, revoke it and create a new one.
- Change `GATEWAY_WEBHOOK_SECRET` to a long random value for any non-local use.
- `uvicorn --host 0.0.0.0` exposes the API to your network; the default above binds to localhost only.

## Data attribution and licence

Data: **Olist Brazilian E-Commerce Public Dataset** by Olist, published on Kaggle (`olistbr/brazilian-ecommerce`) under **CC BY-NC-SA 4.0**. This project is for non-commercial and portfolio use, and the raw data and the derived database are not redistributed here.

Code licence: add a `LICENSE` file of your choice (for example MIT) before publishing.
