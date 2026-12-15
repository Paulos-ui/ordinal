#!/usr/bin/env bash
# Start a local single-node HydraDB 0.5.0 (official image) and write its token to .env.hydra.
set -euo pipefail
D="${HYDRA_DIR:-$HOME/.ordinal-hydra}"
mkdir -p "$D/store"
[ -s "$D/auth-token" ] || openssl rand -hex 32 > "$D/auth-token"
if [ "$(uname)" = "Linux" ]; then sudo chown -R 10001:10001 "$D/store" "$D/auth-token"; fi
chmod 600 "$D/auth-token" || true
if ! docker ps --format '{{.Names}}' | grep -qx hydradb; then
  docker rm -f hydradb >/dev/null 2>&1 || true
  docker run -d --name hydradb --restart unless-stopped \
    -p 127.0.0.1:7687:7687 -p 127.0.0.1:8443:8443 -p 127.0.0.1:9090:9090 \
    -v "$D/store:/data" -v "$D/auth-token:/run/secrets/auth-token:ro" \
    -e CLOUD_PROVIDER=local -e LOCAL_PATH=/data -e GRAPH_NAMESPACE=default -e GRAPH_ID=default \
    -e GRAPH_CELL_ID=cell-0 -e GRAPH_CELLS=cell-0 -e GRAPH_NODE_ID=node-0 \
    -e GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 -e GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
    -e GRAPH_AUTH_TOKEN_FILE=/run/secrets/auth-token -e GRAPH_ALLOW_PLAINTEXT=true \
    -e GRAPH_USAGE_REPORT_ENABLED=false \
    ghcr.io/hydra-db/hydradb:0.5.0 >/dev/null
fi
for i in $(seq 1 60); do curl -fsS -m 3 http://127.0.0.1:9090/readyz >/dev/null 2>&1 && break; sleep 2; done
printf 'HYDRADB_URI=bolt://127.0.0.1:7687\nHYDRADB_TOKEN=%s\n' "$(sudo cat "$D/auth-token" 2>/dev/null || cat "$D/auth-token")" > .env.hydra
echo "HydraDB ready on bolt://127.0.0.1:7687"
