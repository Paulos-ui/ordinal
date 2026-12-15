#!/usr/bin/env bash
# Download MultiHop-RAG (ODC-BY) pinned to one Hugging Face revision and verify checksums.
set -euo pipefail
REV=71ac0d0bd1f951d2d6b70311f7d2ae404e1ffa82
mkdir -p data/raw
for f in corpus.json MultiHopRAG.json; do
  [ -s "data/raw/$f" ] || curl -fsSL --retry 5 -o "data/raw/$f" "https://huggingface.co/datasets/yixuantt/MultiHopRAG/resolve/$REV/$f"
done
cd data/raw && sha256sum -c ../checksums.sha256
