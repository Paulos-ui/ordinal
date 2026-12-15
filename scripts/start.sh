#!/usr/bin/env bash
# Container entrypoint: HydraDB on localhost, the web app, and a graph load from cached extractions (no model
# calls). The store starts empty on every boot because HydraDB 0.5.0's local-file store can't be reopened after
# an unclean stop; the site shows its loading stage until the graph is in.
# RUN_EVAL=test also runs Ordinal on the held-out questions once the graph passes its check, then times all
# systems on the dev slice on this machine. Outputs are served at /api/results/<file>.
set -euo pipefail
export HYDRADB_TOKEN="${HYDRADB_TOKEN:-$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')}"
export GRAPH_READY_FILE=/tmp/graph-ready
PY=.venv/bin/python
rm -rf /data/hydra "$GRAPH_READY_FILE" data/cache/graph_manifest.jsonl && mkdir -p /data/hydra
(umask 077; printf '%s' "$HYDRADB_TOKEN" > /tmp/hydra-token)
CLOUD_PROVIDER=local LOCAL_PATH=/data/hydra GRAPH_NAMESPACE=default GRAPH_ID=default \
GRAPH_CELL_ID=cell-0 GRAPH_CELLS=cell-0 GRAPH_NODE_ID=node-0 \
GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
GRAPH_AUTH_TOKEN_FILE=/tmp/hydra-token GRAPH_ALLOW_PLAINTEXT=true GRAPH_USAGE_REPORT_ENABLED=false \
  /usr/local/bin/graph-node > /tmp/hydradb.log 2>&1 &
HYDRA=$!
(
  for _ in $(seq 1 90); do curl -fsS -m 3 http://127.0.0.1:9090/readyz >/dev/null 2>&1 && break; sleep 2; done
  $PY -u bench/build_graph.py --cache-only --workers 1
  # A second pass retries any article whose write failed.
  $PY -u bench/check_graph.py || { $PY -u bench/build_graph.py --cache-only --workers 1; $PY -u bench/check_graph.py; }
  touch "$GRAPH_READY_FILE"
  if [ -n "${RUN_EVAL:-}" ]; then
    $PY -u bench/run_eval.py --system ordinal --split "$RUN_EVAL" --concurrency 6
    for s in vector_rag vector_rag_diverse ordinal; do
      RUN_TAG="${RUN_TAG:-}_timing" $PY -u bench/run_eval.py --system $s --split dev --concurrency 1
    done
    echo "evaluation finished"
  fi
) &
.venv/bin/uvicorn app.server:app --host 0.0.0.0 --port "${PORT:-8000}" &
WEB=$!
trap 'kill $WEB $HYDRA 2>/dev/null' TERM INT
wait -n "$HYDRA" "$WEB" || true
echo "HydraDB or the web app stopped; exiting so the host restarts the container"
tail -5 /tmp/hydradb.log | cut -c1-400
exit 1
