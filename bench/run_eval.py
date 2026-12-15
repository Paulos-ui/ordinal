"""Run one system over a split and write one JSON line per question.

Usage: python bench/run_eval.py --system {vector_rag,ordinal} --split {dev,test,all} [--limit N] [--concurrency 8]
Output: results/<system>_<split>.jsonl  (resumes: questions already in the file are skipped)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from common import (LLM, RESULTS, answer_prompt, chunk_articles, exact_match, load_articles,  # noqa: E402
                    load_queries, official_match, parse_answer, split, article_id)


async def main(system: str, split_name: str, limit: int | None, concurrency: int) -> None:
    articles = load_articles()
    chunks = chunk_articles(articles)
    queries = split(load_queries(), split_name)[: limit or None]
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{system}_{split_name}{os.environ.get('RUN_TAG', '')}.jsonl"
    done = set()
    if out.exists():
        rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
        ok = [r for r in rows if not r["error"]]  # questions that errored are asked again
        if len(ok) < len(rows):
            out.write_text("".join(json.dumps(r) + "\n" for r in ok), encoding="utf-8")
        done = {r["id"] for r in ok}
    todo = [q for q in queries if q.id not in done]
    print(f"{system} on {split_name}: {len(done)} done, {len(todo)} to run", flush=True)

    llm = LLM(concurrency=concurrency)
    graph = None
    if system in ("vector_rag", "vector_rag_diverse"):
        from baseline import VectorRAG
        sysobj = VectorRAG(chunks, one_per_article=system.endswith("diverse"))

        async def get_evidence(q):
            return await asyncio.to_thread(sysobj.evidence, q)
    elif system == "ordinal":
        from build_graph import open_graph
        from baseline import VectorRAG
        from ordinal import Ordinal
        graph = open_graph()
        await graph.__aenter__()
        sysobj = Ordinal(graph, articles, chunks, VectorRAG(chunks))
        t = time.perf_counter()
        await sysobj.load_entities()  # one-off index load, like the baseline's embedding index; not per question
        print(f"entity index: {len(sysobj.entities)} entities in {time.perf_counter() - t:.0f}s", flush=True)
        get_evidence = sysobj.evidence
    else:
        raise SystemExit(f"unknown system {system}")

    sem = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()

    async def one(q):
        async with sem:
            t0 = time.perf_counter()
            try:
                evidence, meta = await get_evidence(q.query)
                t_ret = time.perf_counter() - t0
                text, usage, t_llm = await llm.chat(answer_prompt(q.query, evidence))
                pred = parse_answer(text)
                err = None
            except Exception as exc:
                meta, usage, pred, t_ret, t_llm = {}, None, "", time.perf_counter() - t0, 0.0
                err = f"{type(exc).__name__}: {exc}"[:300]
            gold_articles = {article_id(u) for u in q.evidence_urls if u}
            got = set(meta.get("articles", []))
            row = {
                "id": q.id, "type": q.type, "query": q.query, "gold": q.answer, "pred": pred,
                "exact": exact_match(pred, q.answer), "official": official_match(pred, q.answer),
                "evidence_recall": (len(gold_articles & got) / len(gold_articles)) if gold_articles else None,
                "tokens_in": usage.tokens_in if usage else 0, "tokens_out": usage.tokens_out if usage else 0,
                "cost_usd": round(usage.cost, 7) if usage else 0.0,
                "latency_s": round(time.perf_counter() - t0, 3), "retrieval_s": round(t_ret, 3),
                "llm_s": round(t_llm, 3), "meta": meta, "error": err,
            }
            async with lock:
                with out.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")

    await asyncio.gather(*(one(q) for q in todo))
    await llm.aclose()
    if graph is not None:
        await graph.__aexit__(None, None, None)
    print(f"wrote {out}", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--system", required=True)
    p.add_argument("--split", default="dev")
    p.add_argument("--limit", type=int)
    p.add_argument("--concurrency", type=int, default=8)
    a = p.parse_args()
    async def run_and_exit() -> None:
        await main(a.system, a.split, a.limit, a.concurrency)
        os._exit(0)  # every row is on disk; interpreter teardown hung once after a 1,650-question run

    asyncio.run(run_and_exit())
