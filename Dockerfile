# Ordinal: one container running the official HydraDB 0.5.0 binary (localhost only) plus the Ordinal web app.
FROM ghcr.io/hydra-db/hydradb:0.5.0
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /srv
ENV UV_PYTHON=/usr/bin/python3 UV_LINK_MODE=copy UV_CACHE_DIR=/tmp/uv-cache
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
COPY . .
# Pinned, checksum-verified dataset and the embedding model, baked into the image.
RUN bash scripts/get-data.sh \
 && uv run python -c "import sys; sys.path.insert(0,'bench'); from common import CACHE; from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir=str(CACHE/'models'))" \
 && mkdir -p /data/hydra && chown -R 10001:10001 /srv /data
USER 10001
ENV PORT=8000 EMBED_THREADS=2 MIN_ENTITIES=16000 CORPUS_SUBSET=data/subset_303.txt RUN_TAG=_subset303 HYDRADB_URI=bolt://127.0.0.1:7687
ENTRYPOINT []
CMD ["bash", "scripts/start.sh"]
