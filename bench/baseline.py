"""Vector RAG baseline: hybrid BM25 + dense embeddings fused with reciprocal-rank fusion.

Same chunks, same TOP_K, same LLM and same answer prompt as Ordinal. Embeddings use a local open model
(BAAI/bge-small-en-v1.5 via fastembed) so the baseline costs nothing per query and reruns identically.
"""

from __future__ import annotations

import os
import re

import numpy as np
from rank_bm25 import BM25Okapi

from common import CACHE, TOP_K, Chunk

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RRF_K = 60
_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(s: str) -> list[str]:
    return _TOKEN.findall(s.lower())


class VectorRAG:
    name = "vector_rag"

    def __init__(self, chunks: list[Chunk]):
        from fastembed import TextEmbedding

        self.chunks = chunks
        self.bm25 = BM25Okapi([tokenize(c.text) for c in chunks])
        CACHE.mkdir(parents=True, exist_ok=True)
        for attempt in range(4):  # model download can hit flaky networks; it is cached after the first success
            try:
                self.embedder = TextEmbedding(EMBED_MODEL, cache_dir=str(CACHE / "models"),
                                              threads=int(os.environ.get("EMBED_THREADS", "2")))
                break
            except ValueError:
                if attempt == 3:
                    raise
        path = CACHE / f"emb_{len(chunks)}.npy"
        if path.exists():
            self.vecs = np.load(path)
        else:
            # Small batches keep peak memory low (the default batch ran WSL out of memory on a 4 GB VM).
            self.vecs = np.array(list(self.embedder.embed([c.text for c in chunks], batch_size=16)),
                                 dtype=np.float32)
            np.save(path, self.vecs)
        self.vecs /= np.linalg.norm(self.vecs, axis=1, keepdims=True)

    def dense_scores(self, query: str) -> np.ndarray:
        q = np.array(list(self.embedder.query_embed([query]))[0], dtype=np.float32)
        return self.vecs @ (q / np.linalg.norm(q))

    def retrieve(self, query: str, k: int = TOP_K) -> list[Chunk]:
        bm = np.asarray(self.bm25.get_scores(tokenize(query)))
        de = self.dense_scores(query)
        fused = np.zeros(len(self.chunks))
        for scores in (bm, de):
            order = np.argsort(-scores)[:200]
            for rank, idx in enumerate(order):
                fused[idx] += 1.0 / (RRF_K + rank + 1)
        top = np.argsort(-fused)[:k]
        return [self.chunks[i] for i in top]

    def evidence(self, query: str) -> tuple[str, dict]:
        hits = self.retrieve(query)
        text = "\n\n".join(f"({i + 1}) {c.text}" for i, c in enumerate(hits))
        return text, {"chunks": [c.id for c in hits], "articles": list(dict.fromkeys(c.article_id for c in hits))}
