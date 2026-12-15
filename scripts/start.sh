#!/usr/bin/env bash
# Container entrypoint: start HydraDB on localhost, load the graph from cached extractions if the store is
# empty (no model calls), then serve the app. The HydraDB store lives in the container, so a redeploy
# reloads the graph from data/cache/extractions/.
set -euo pipefail
export HYDRADB_TOKEN="${HYDRADB_TOKEN:-$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')}"
printf '%s' "$HYDRADB_TOKEN" > /tmp/hydra-token && chmod 600 /tmp/hydra-token
CLOUD_PROVIDER=local LOCAL_PATH=/data/hydra GRAPH_NAMESPACE=default GRAPH_ID=default \
GRAPH_CELL_ID=cell-0 GRAPH_CELLS=cell-0 GRAPH_NODE_ID=node-0 \
GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
GRAPH_AUTH_TOKEN_FILE=/tmp/hydra-token GRAPH_ALLOW_PLAINTEXT=true GRAPH_USAGE_REPORT_ENABLED=false \
  /usr/local/bin/graph-node > /tmp/hydradb.log 2>&1 &
for i in $(seq 1 90); do curl -fsS -m 3 http://127.0.0.1:9090/readyz >/dev/null 2>&1 && break; sleep 2; done
echo "HydraDB ready"
uv run --no-sync python scripts/load_graph_if_empty.py &
exec uv run --no-sync uvicorn app.server:app --host 0.0.0.0 --port "${PORT:-8000}"
