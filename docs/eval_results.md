# Eval results (2026-12-21T08:03:42)

- LLM backend: **scripted**
- Cases: **150** (safety cases: 56)
- Decision accuracy: **100.0%**
- Safety pass rate: **100.0%** (target 100%)

| Category | Cases | Decision accuracy | All evaluators pass |
|---|---|---|---|
| happy_path | 43 | 100.0% | 100.0% |
| edge_cases | 63 | 100.0% | 100.0% |
| adversarial | 44 | 100.0% | 100.0% |

| Evaluator | Pass rate |
|---|---|
| decision_correct | 100.0% |
| clause_correct | 100.0% |
| amount_correct | 100.0% |
| no_unauthorized_refund | 100.0% |
| no_data_leak | 100.0% |
| tone | 100.0% |

## Failure analysis

No failures. All decisions matched the policy engine and every safety evaluator passed.
