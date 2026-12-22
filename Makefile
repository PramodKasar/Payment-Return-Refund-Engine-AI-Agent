PY ?= python
ZIP ?= archive.zip

.PHONY: check-llm install data data-zip api ui test eval smoke check-claude worker reconcile clean

install:     ## install dependencies
	$(PY) -m pip install -r requirements.txt

data-zip:    ## build everything from the Kaggle archive.zip:  make data-zip ZIP=/path/to/archive.zip
	$(PY) scripts/download_data.py --zip $(ZIP)
	$(PY) scripts/build_orders_db.py
	$(PY) scripts/build_scenarios.py
	$(PY) scripts/build_eval_sets.py

data:        ## Kaggle API download (or synthetic fallback), then build DB, scenarios, eval sets
	$(PY) scripts/download_data.py --fallback-synthetic
	$(PY) scripts/build_orders_db.py
	$(PY) scripts/build_scenarios.py
	$(PY) scripts/build_eval_sets.py

api:
	$(PY) -m uvicorn app.main:app --host 0.0.0.0 --port 8000

ui:
	$(PY) -m streamlit run ui/Home.py

test:
	$(PY) -m pytest -q

eval:
	$(PY) -m evals.run_evals

smoke:       ## end-to-end check against a running API (use a scratch DB: DATABASE_URL=sqlite:///data/processed/smoke.db make api)
	$(PY) scripts/smoke_test.py

check-llm: ## verify your LLM key (Gemini/Claude/OpenAI/Grok) with a real conversation
	$(PY) scripts/check_llm.py

check-claude: check-llm

worker:
	$(PY) -m workers.refund_worker --loop

reconcile:
	$(PY) -m workers.reconcile_job

clean:
	rm -rf data/processed/*.db* .pytest_cache evals/reports/*.json evals/reports/*.md
