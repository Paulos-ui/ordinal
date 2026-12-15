"""Ordinal web API + static UI. Uses the exact retrieval code the benchmark harness runs.

Run: uv run uvicorn app.server:app --port 8000
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))

from common import RESULTS, LLM, answer_prompt, chunk_articles, load_articles, load_queries, parse_answer, split  # noqa: E402

app = FastAPI(title="Ordinal", docs_url=None, redoc_url=None)
STATE: dict = {}
RATE: dict[str, deque] = defaultdict(deque)
RATE_LIMIT, RATE_WINDOW = int(os.environ.get("RATE_LIMIT", "60")), 600  # per address per 10 minutes; Vercel visitors share its proxy's
DAILY_LIMIT = int(os.environ.get("DAILY_LIMIT", "1500"))  # paid questions per day across all visitors
DAY = {"date": "", "n": 0}
CACHE: dict[str, dict] = {}
if os.environ.get("ALLOWED_ORIGINS"):
    app.add_middleware(CORSMiddleware, allow_origins=os.environ["ALLOWED_ORIGINS"].split(","),
                       allow_methods=["GET", "POST"], allow_headers=["content-type"])


class Ask(BaseModel):
    question: str = Field(min_length=8, max_length=600)
    compare: bool = True


async def _init() -> None:
    """Load both systems in the background so the site is up at once; /api/health reports the stage."""
    from baseline import VectorRAG
    from build_graph import open_graph
    from ordinal import Ordinal

    try:
        articles = load_articles()
        chunks = chunk_articles(articles)
        STATE["articles"] = {a.id: a for a in articles}
        STATE["chunks"] = {c.id: c for c in chunks}
        STATE["llm"] = LLM(concurrency=4)
        ready = os.environ.get("GRAPH_READY_FILE")  # written by the container once the graph is loaded
        while ready and not Path(ready).exists():
            STATE["stage"] = "loading the graph into HydraDB"
            await asyncio.sleep(3)
        STATE["stage"] = "reading the entity index from HydraDB"
        graph = open_graph()
        await graph.__aenter__()
        STATE["graph"] = graph
        vector = await asyncio.to_thread(VectorRAG, chunks, True)
        ordinal = Ordinal(graph, articles, chunks, vector)
        await ordinal.load_entities()
        if not ordinal.entities:
            raise RuntimeError("the graph is empty")
        STATE["vector"] = vector
        STATE["ordinal"] = ordinal
        STATE["stage"] = "ready"
    except Exception as exc:
        print(f"startup failed at {STATE.get('stage')}: {type(exc).__name__}: {exc}", flush=True)
        if "ordinal" not in STATE:
            STATE["stage"] = "failed"


@app.on_event("startup")
async def startup() -> None:
    STATE["stage"] = "starting"
    STATE["init"] = asyncio.create_task(_init())


@app.on_event("shutdown")
async def shutdown() -> None:
    if "graph" in STATE:
        await STATE["graph"].__aexit__(None, None, None)
    if "llm" in STATE:
        await STATE["llm"].aclose()


def _passages(meta: dict) -> list[dict]:
    out = []
    for cid in meta.get("chunks", []):
        c = STATE["chunks"][cid]
        a = STATE["articles"][c.article_id]
        body = c.text.split("] ", 1)[-1]
        out.append({"article_id": a.id, "title": a.title, "source": a.source, "date": a.date, "url": a.url,
                    "text": body})
    return out


async def _run(system: str, question: str) -> dict:
    t0 = time.perf_counter()
    if system == "ordinal":
        evidence, meta = await STATE["ordinal"].evidence(question)
    else:
        evidence, meta = await asyncio.to_thread(STATE["vector"].evidence, question)
    t_ret = time.perf_counter() - t0
    text, usage, t_llm = await STATE["llm"].chat(answer_prompt(question, evidence))
    return {
        "answer": parse_answer(text), "passages": _passages(meta),
        "paths": meta.get("paths", {}), "anchors": meta.get("anchors", {}), "notes": meta.get("notes", []),
        "cost_usd": round(usage.cost, 6), "tokens_in": usage.tokens_in, "tokens_out": usage.tokens_out,
        "retrieval_ms": round(t_ret * 1000), "total_ms": round((time.perf_counter() - t0) * 1000),
    }


@app.post("/api/ask")
async def ask(body: Ask, request: Request) -> JSONResponse:
    key = body.question.strip().lower() + f"|{body.compare}"
    if key in CACHE:
        return JSONResponse({**CACHE[key], "cached": True})
    if "ordinal" not in STATE:
        raise HTTPException(503, f"Ordinal is still starting ({STATE.get('stage')}). Try again in a few minutes.")
    compare = body.compare and "vector" in STATE
    # x-real-ip is set by the host's proxy; a client can put anything at the front of x-forwarded-for.
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
    q = RATE[ip]
    now = time.time()
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise HTTPException(429, "Rate limit reached. Try again in a few minutes, or pick an example question.")
    today = time.strftime("%Y-%m-%d", time.gmtime(now))
    if DAY["date"] != today:
        DAY.update(date=today, n=0)
    if DAY["n"] >= DAILY_LIMIT:
        raise HTTPException(429, "The demo has reached its daily question limit. Please come back tomorrow.")
    DAY["n"] += 1
    q.append(now)
    try:
        jobs = [_run("ordinal", body.question)] + ([_run("vector_rag", body.question)] if compare else [])
        results = await asyncio.gather(*jobs)
    except Exception as exc:  # surface a clear error instead of a stack trace
        raise HTTPException(502, f"Answering failed: {type(exc).__name__}") from exc
    payload = {"question": body.question, "ordinal": results[0], "vector_rag": results[1] if compare else None}
    if compare == body.compare and len(CACHE) < 2000:
        CACHE[key] = payload
    return JSONResponse({**payload, "cached": False})


@app.get("/api/examples")
async def examples() -> list[dict]:
    """Example questions come from the dev slice only, never the test split."""
    picked, seen = [], set()
    for q in split(load_queries(), "dev"):
        if q.type not in seen or len(picked) < 8:
            if sum(p["type"] == q.type for p in picked) < 2:
                picked.append({"question": q.query, "type": q.type, "gold": q.answer})
                seen.add(q.type)
        if len(picked) >= 8:
            break
    return picked


def _timed_p50(system: str) -> float | None:
    """Median latency from the timing run: same machine, dev slice, one question at a time. The scoring runs used
    different machines, so their latencies are not comparable."""
    p = RESULTS / f"{system}_dev{os.environ.get('RUN_TAG', '')}_timing.jsonl"
    if not p.exists():
        return None
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    t = sorted(r["latency_s"] for r in rows if not r["error"])
    return t[len(t) // 2] if len(t) >= 100 else None


@app.get("/api/report")
async def report() -> dict:
    out = {}
    for split_name in ("test", "dev"):
        for system in ("vector_rag", "vector_rag_diverse", "ordinal"):
            p = RESULTS / f"{system}_{split_name}{os.environ.get('RUN_TAG', '')}.jsonl"
            if not p.exists():
                continue
            rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
            by = defaultdict(list)
            for r in rows:
                by[r["type"]].append(r)
            out.setdefault(split_name, {})[system] = {
                "n": len(rows),
                "exact": sum(r["exact"] for r in rows) / len(rows),
                "official": sum(r["official"] for r in rows) / len(rows),
                "cost_per_q": sum(r["cost_usd"] for r in rows) / len(rows),
                "p50_latency_s": _timed_p50(system),
                "by_type": {t: sum(r["exact"] for r in v) / len(v) for t, v in by.items()},
            }
    # A split is shown only when all three systems have answered the same number of questions.
    return {k: v for k, v in out.items() if len(v) == 3 and len({x["n"] for x in v.values()}) == 1}


@app.get("/api/results/{name}")
async def result_file(name: str) -> FileResponse:
    """Raw per-question outputs, so anyone can check the numbers."""
    files = {p.name: p for p in [*RESULTS.glob("*.jsonl"), *RESULTS.glob("REPORT_*.md")]}
    if name not in files:
        raise HTTPException(404, "No such results file.")
    return FileResponse(files[name], media_type="text/plain")


@app.get("/api/health")
async def health() -> dict:
    return {"ok": "ordinal" in STATE, "stage": STATE.get("stage"), "compare": "vector" in STATE,
            "articles": len(STATE.get("articles", {}))}


@app.get("/api/ready")
async def ready() -> JSONResponse:
    """Deploy health check: the previous version keeps serving until the new one has its graph loaded."""
    ok = "ordinal" in STATE
    return JSONResponse({"ok": ok}, status_code=200 if ok else 503)


STATIC = Path(__file__).parent / "static"
app.mount("/assets", StaticFiles(directory=STATIC), name="assets")


@app.get("/")
@app.get("/about")
@app.get("/benchmark")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")
