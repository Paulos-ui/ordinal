# Reproduce every number in results/. Needs: uv, Docker, and a filled .env (see .env.example).
PY := uv run python
SPLIT ?= test
CONC ?= 8

.PHONY: eval setup data hydradb graph baseline ordinal report dev clean-results

eval: setup data hydradb graph baseline ordinal report  ## full pipeline on the test split

setup:
	uv sync

data:
	bash scripts/get-data.sh

hydradb:
	bash scripts/hydradb-up.sh

graph:            ## SelfGraph extraction of all 609 articles into HydraDB (resumable)
	$(PY) bench/build_graph.py --workers 6

baseline:
	$(PY) bench/run_eval.py --system vector_rag --split $(SPLIT) --concurrency $(CONC)

ordinal:
	$(PY) bench/run_eval.py --system ordinal --split $(SPLIT) --concurrency $(CONC)

report:
	$(PY) bench/report.py --split $(SPLIT)

dev:              ## the only split used while building Ordinal
	$(MAKE) baseline ordinal report SPLIT=dev

clean-results:
	rm -f results/*_$(SPLIT).jsonl results/REPORT_$(SPLIT).md
