"""Vector RAG baseline: hybrid BM25 + dense embeddings fused with reciprocal-rank fusion.

Same chunks, same TOP_K, same LLM and same answer prompt as Ordinal. Embeddings use a local open model
(BAAI/bge-small-en-v1.5 via fastembed) so the baseline costs nothing per query and reruns identically.
"""

from __future__ import annotations

import hashlib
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
        # Key by corpus content, so a subset and the full corpus never share vectors.
        key = hashlib.sha1("\n".join(c.id for c in chunks).encode()).hexdigest()[:10]
        path, part = CACHE / f"emb_{key}.npy", CACHE / f"part_emb_{key}.npy"
        if path.exists():
            self.vecs = np.load(path)
        else:
            # Small batches keep memory low; a checkpoint every 256 chunks makes a slow CPU run resumable.
            done = np.load(part) if part.exists() else np.zeros((0, 384), dtype=np.float32)
            while len(done) < len(chunks):
                batch = [c.text for c in chunks[len(done): len(done) + 256]]
                vecs = np.array(list(self.embedder.embed(batch, batch_size=16)), dtype=np.float32)
                done = np.concatenate([done, vecs])
                np.save(part, done)
                print(f"embedded {len(done)}/{len(chunks)} chunks", flush=True)
            np.save(path, done)
            part.unlink(missing_ok=True)
            self.vecs = done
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
