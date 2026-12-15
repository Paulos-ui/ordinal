# Reproduce every number in results/. Needs: uv, Docker, and a filled .env (see .env.example).
PY := uv run python
SPLIT ?= test
CONC ?= 8

.PHONY: eval eval-303 eval-609 setup data hydradb graph baseline ordinal report dev clean-results

# Reruns every published number from scratch: 1,650 test questions for accuracy and cost, then the dev slice
# one question at a time for latency. Writes results/*_rerun*.jsonl and results/REPORT_test_rerun.md, so the
# committed answers are never reused. The graph is loaded from cached extractions (no model calls).
eval: export CORPUS_SUBSET = data/subset_303.txt
eval: export RUN_TAG = _rerun
eval: setup data hydradb
	$(PY) bench/build_graph.py --cache-only --workers 1
	$(MAKE) baseline ordinal SPLIT=test
	$(MAKE) baseline ordinal SPLIT=dev CONC=1 RUN_TAG=_rerun_timing
	$(MAKE) report SPLIT=test

eval-303: eval

eval-609: setup data hydradb graph baseline ordinal report  ## all 609 articles, extraction included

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
	$(PY) bench/run_eval.py --system vector_rag_diverse --split $(SPLIT) --concurrency $(CONC)

ordinal:
	$(PY) bench/run_eval.py --system ordinal --split $(SPLIT) --concurrency $(CONC)

report:
	$(PY) bench/report.py --split $(SPLIT)

dev:              ## the only split used while building Ordinal
	$(MAKE) baseline ordinal report SPLIT=dev

clean-results:
	rm -f results/*_$(SPLIT).jsonl results/REPORT_$(SPLIT).md
