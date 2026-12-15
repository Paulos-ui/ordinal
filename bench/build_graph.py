"""Turn the MultiHop-RAG corpus into a temporal graph in HydraDB with SelfGraph.

For every article:
  1. SelfGraph's own LLM extractor reads the article (many articles in parallel; each result is cached in
     data/cache/extractions/ so a rerun never pays for it twice). A single writer then stores it with
     insert.text(..., facts=extraction): entities, relations and chunk provenance, with
     event_time = the article's publication time and source_id = the article id. Writes are serialized because
     concurrent writers contend inside HydraDB (measured: ~10 s/article alone vs >10 min each with 8 writers).
  2. Structured facts (insert.facts) add the document layer the questions are phrased in:
        (Article)-[:PUBLISHED_BY {date}]->(Publisher)   and   (Article)-[:MENTIONS]->(Entity)
Resumable: finished article ids are appended to data/cache/graph_manifest.jsonl.

Usage: python bench/build_graph.py [--limit N] [--workers 12]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from common import CACHE, Article, load_articles  # noqa: E402

MANIFEST = CACHE / "graph_manifest.jsonl"
EXTRACTIONS = CACHE / "extractions"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "unknown"


def publisher_id(source: str) -> str:
    return f"publisher:{slug(source)}"


def open_graph():
    from selfgraph import HydraDBStore, LLMConfig, SelfGraph

    store = HydraDBStore(os.environ.get("HYDRADB_URI", "bolt://127.0.0.1:7687"),
                         auth=("neo4j", os.environ["HYDRADB_TOKEN"]))
    llm = None
    provider = os.environ.get("LLM_PROVIDER", "openai").lower()
    if os.environ.get("LLM_MODEL") and os.environ.get("LLM_API_KEY"):
        if provider == "anthropic":
            llm = LLMConfig(provider="anthropic", model=os.environ["LLM_MODEL"],
                            api_key=os.environ["LLM_API_KEY"], concurrency=4)
        else:
            llm = LLMConfig(provider="openai", model=os.environ["LLM_MODEL"], base_url=os.environ["LLM_BASE_URL"],
                            api_key=os.environ["LLM_API_KEY"], concurrency=4)
    return SelfGraph(store=store, llm=llm, namespace=os.environ.get("ORDINAL_NAMESPACE", "multihop"))


def _ids(items) -> list[str]:
    out = []
    for e in items or []:
        eid = getattr(e, "id", None) or (e.get("id") if isinstance(e, dict) else None)
        if eid:
            out.append(eid)
    return out


def _meta(a: Article) -> dict:
    return {"title": a.title, "source": a.source, "url": a.url, "date": a.date}


async def extract(graph, a: Article):
    """Run SelfGraph's configured LLM extractor on one article (no database writes); cached on disk."""
    from selfgraph.models import Extraction, ParsedDocument

    path = EXTRACTIONS / f"{a.id}.json"
    if path.exists():
        return Extraction.model_validate_json(path.read_text(encoding="utf-8"))
    # Same extractor insert.text builds internally (SelfGraph 0.3.0, SelfGraph._build_extractor).
    extractor = graph._build_extractor(None, None, source_id=a.id)
    facts = await extractor.extract(ParsedDocument(text=a.body, media_type="text/plain", metadata=_meta(a)))
    EXTRACTIONS.mkdir(parents=True, exist_ok=True)
    path.write_text(facts.model_dump_json(), encoding="utf-8")
    return facts


async def ingest(graph, a: Article, facts=None) -> dict:
    t0 = time.perf_counter()
    res = await graph.insert.text(
        a.body, source_id=a.id, event_time=a.published_at, metadata=_meta(a),
        **({"facts": facts} if facts is not None else {}),
    )
    entity_ids = sorted(set(_ids(res.entities)))
    art = f"article:{a.id}"
    facts = {
        "entities": [
            {"id": art, "type": "Article", "name": a.title,
             "properties": {"source": a.source, "date": a.date, "published_at": a.published_at, "url": a.url}},
            {"id": publisher_id(a.source), "type": "Publisher", "name": a.source},
        ],
        "relations": [{"from_entity": art, "type": "PUBLISHED_BY", "to_entity": publisher_id(a.source),
                       "properties": {"date": a.date}}]
        + [{"from_entity": art, "type": "MENTIONS", "to_entity": eid} for eid in entity_ids],
        "preferences": [],
        "decisions": [],
    }
    await graph.insert.facts(facts, source_id=f"{a.id}:meta", event_time=a.published_at)
    return {"id": a.id, "entities": len(entity_ids), "relations": len(res.relations or []),
            "warnings": len(res.warnings or []), "seconds": round(time.perf_counter() - t0, 1)}


async def main(limit: int | None, workers: int, cache_only: bool = False) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    done = set()
    if MANIFEST.exists():
        done = {json.loads(line)["id"] for line in MANIFEST.read_text().splitlines()
                if line.strip() and "error" not in line}
    todo = [a for a in load_articles() if a.id not in done][: limit or None]
    if cache_only:  # load a graph from saved extractions only: no LLM calls (used by the deployed app)
        todo = [a for a in todo if (EXTRACTIONS / f"{a.id}.json").exists()]
    print(f"{len(done)} already in graph, {len(todo)} to ingest", flush=True)
    sem = asyncio.Semaphore(workers)
    ready: asyncio.Queue = asyncio.Queue(maxsize=workers * 4)
    failures = 0

    def record(row: dict) -> None:
        with MANIFEST.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)

    async with open_graph() as graph:
        async def extractor_task(a: Article):
            nonlocal failures
            async with sem:
                for attempt in range(3):
                    try:
                        t = time.perf_counter()
                        facts = await extract(graph, a)
                        await ready.put((a, facts, round(time.perf_counter() - t, 1)))
                        return
                    except Exception as exc:  # transient LLM errors: retry, then record and move on
                        err = f"{type(exc).__name__}: {exc}"[:300]
                        await asyncio.sleep(3 * (attempt + 1))
                failures += 1
                record({"id": a.id, "error": "extract: " + err})

        async def writer():
            nonlocal failures
            while True:
                item = await ready.get()
                if item is None:
                    return
                a, facts, ext_s = item
                for attempt in range(3):
                    try:
                        row = await ingest(graph, a, facts)
                        record({**row, "extract_s": ext_s})
                        break
                    except Exception as exc:
                        err = f"{type(exc).__name__}: {exc}"[:300]
                        await asyncio.sleep(3 * (attempt + 1))
                else:
                    failures += 1
                    record({"id": a.id, "error": "write: " + err})

        w = asyncio.create_task(writer())
        await asyncio.gather(*(extractor_task(a) for a in todo))
        await ready.put(None)
        await w
    print(f"finished; failures={failures}", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int)
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--cache-only", action="store_true", help="only load articles whose extraction is cached")
    args = p.parse_args()
    asyncio.run(main(args.limit, args.workers, args.cache_only))
