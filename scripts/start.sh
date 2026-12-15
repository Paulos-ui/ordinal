#!/usr/bin/env bash
# Container entrypoint: HydraDB on localhost, the web app, and a graph load from cached extractions (no model
# calls). The store starts empty on every boot because HydraDB 0.5.0's local-file store can't be reopened after
# an unclean stop; the site shows its loading stage until the graph is in.
set -euo pipefail
export HYDRADB_TOKEN="${HYDRADB_TOKEN:-$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')}"
export GRAPH_READY_FILE=/tmp/graph-ready
rm -rf /data/hydra "$GRAPH_READY_FILE" data/cache/graph_manifest.jsonl && mkdir -p /data/hydra
(umask 077; printf '%s' "$HYDRADB_TOKEN" > /tmp/hydra-token)
CLOUD_PROVIDER=local LOCAL_PATH=/data/hydra GRAPH_NAMESPACE=default GRAPH_ID=default \
GRAPH_CELL_ID=cell-0 GRAPH_CELLS=cell-0 GRAPH_NODE_ID=node-0 \
GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
GRAPH_AUTH_TOKEN_FILE=/tmp/hydra-token GRAPH_ALLOW_PLAINTEXT=true GRAPH_USAGE_REPORT_ENABLED=false \
  /usr/local/bin/graph-node > /tmp/hydradb.log 2>&1 &
(
  for _ in $(seq 1 90); do curl -fsS -m 3 http://127.0.0.1:9090/readyz >/dev/null 2>&1 && break; sleep 2; done
  .venv/bin/python -u bench/build_graph.py --cache-only --workers 1 && touch "$GRAPH_READY_FILE"
) &
exec .venv/bin/uvicorn app.server:app --host 0.0.0.0 --port "${PORT:-8000}"
