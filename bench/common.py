"""Shared pieces for both systems: data, chunking, the answer prompt, the LLM client and scoring.

Everything that could tilt the comparison (chunks, prompt, model, top-k) lives here so both systems use it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
import string
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
CACHE = ROOT / "data" / "cache"
RESULTS = ROOT / "results"
load_dotenv(ROOT / ".env")
load_dotenv(ROOT / ".env.hydra")  # local dev node token written by scripts/hydradb-up.sh

DATASET_REVISION = "71ac0d0bd1f951d2d6b70311f7d2ae404e1ffa82"  # huggingface.co/datasets/yixuantt/MultiHopRAG
DEV_SEED = 7
DEV_SIZE = 200
TOP_K = 6  # passages given to the LLM, identical for both systems
CHUNK_WORDS = 220
CHUNK_OVERLAP = 40


# ---------- data ----------

@dataclass
class Article:
    id: str
    title: str
    source: str
    published_at: str  # ISO 8601
    url: str
    category: str
    body: str

    @property
    def date(self) -> str:
        return self.published_at[:10]


@dataclass
class Chunk:
    id: str
    article_id: str
    text: str  # header + body slice; the header carries title, outlet and date for BOTH systems


@dataclass
class Query:
    id: str
    query: str
    answer: str
    type: str
    evidence_urls: list[str]


def article_id(url: str) -> str:
    return "a" + hashlib.sha1(url.encode()).hexdigest()[:11]


def corpus_subset() -> set[str] | None:
    """Article ids from the file named by CORPUS_SUBSET (one per line), or None for the full corpus.

    A subset run is fair: both systems see only these articles, and only questions answerable from them
    (all gold evidence inside the subset) or with no evidence (null questions) are scored.
    """
    path = os.environ.get("CORPUS_SUBSET")
    if not path:
        return None
    return {x.strip() for x in (ROOT / path).read_text(encoding="utf-8").split() if x.strip()}


def load_articles() -> list[Article]:
    rows = json.loads((RAW / "corpus.json").read_text(encoding="utf-8"))
    keep = corpus_subset()
    return [a for a in _all_articles(rows) if keep is None or a.id in keep]


def _all_articles(rows) -> list[Article]:
    return [
        Article(
            id=article_id(r["url"]), title=r["title"], source=r["source"], published_at=r["published_at"],
            url=r["url"], category=r.get("category", ""), body=r["body"],
        )
        for r in rows
    ]


def load_queries() -> list[Query]:
    rows = json.loads((RAW / "MultiHopRAG.json").read_text(encoding="utf-8"))
    return [
        Query(
            id=f"q{i:04d}", query=r["query"], answer=r["answer"], type=r["question_type"],
            evidence_urls=[e.get("url", "") for e in r.get("evidence_list", [])],
        )
        for i, r in enumerate(rows)
    ]


def split(queries: list[Query], name: str) -> list[Query]:
    """dev: a fixed seeded sample used during development. test: everything else. all: the full released set."""
    rng = random.Random(DEV_SEED)
    dev_ids = set(rng.sample([q.id for q in queries], DEV_SIZE))
    if name == "dev":
        out = [q for q in queries if q.id in dev_ids]
    elif name == "test":
        out = [q for q in queries if q.id not in dev_ids]
    elif name == "all":
        out = list(queries)
    else:
        raise ValueError(f"unknown split {name!r}")
    keep = corpus_subset()
    if keep is not None:
        out = [q for q in out if all(article_id(u) in keep for u in q.evidence_urls)]
    return out


def header(a: Article) -> str:
    return f"[{a.source} | {a.date} | {a.title}]"


def chunk_articles(articles: list[Article]) -> list[Chunk]:
    out: list[Chunk] = []
    step = CHUNK_WORDS - CHUNK_OVERLAP
    for a in articles:
        words = a.body.split()
        for n, start in enumerate(range(0, max(len(words), 1), step)):
            piece = " ".join(words[start:start + CHUNK_WORDS])
            if not piece:
                break
            out.append(Chunk(id=f"{a.id}#{n}", article_id=a.id, text=f"{header(a)} {piece}"))
            if start + CHUNK_WORDS >= len(words):
                break
    return out


# ---------- answering ----------

ANSWER_SYSTEM = (
    "You answer questions about news articles using only the evidence provided. "
    "Reply with one line in the form `Answer: <answer>`. The answer is as short as possible: "
    "Yes or No for yes/no questions; a single name or term for who/what/which questions. "
    "If the evidence does not contain enough information, reply `Answer: Insufficient information.`"
)


def answer_prompt(question: str, evidence: str) -> list[dict]:
    return [
        {"role": "system", "content": ANSWER_SYSTEM},
        {"role": "user", "content": f"Evidence:\n{evidence}\n\nQuestion: {question}"},
    ]


def parse_answer(text: str) -> str:
    m = re.search(r"Answer:\s*(.+)", text or "")
    out = (m.group(1) if m else (text or "")).strip().strip("`").strip()
    # "Yes. The Age reported ..." -> "Yes": drop an explanation after a one-word verdict (all systems alike).
    verdict = re.match(r"(yes|no|before|after)\s*[.,;:]", out, re.I)
    return verdict.group(1) if verdict else out


# ---------- LLM ----------

@dataclass
class LLMUsage:
    tokens_in: int = 0
    tokens_out: int = 0
    calls: int = 0

    @property
    def cost(self) -> float:
        p_in = float(os.environ.get("LLM_PRICE_IN") or 0)
        p_out = float(os.environ.get("LLM_PRICE_OUT") or 0)
        return (self.tokens_in * p_in + self.tokens_out * p_out) / 1_000_000


@dataclass
class LLM:
    """One answering model for both systems. LLM_PROVIDER=anthropic uses the official Anthropic SDK;
    LLM_PROVIDER=openai (default) uses any OpenAI-compatible /chat/completions endpoint."""

    provider: str = field(default_factory=lambda: os.environ.get("LLM_PROVIDER", "openai").lower())
    base_url: str = field(default_factory=lambda: os.environ.get("LLM_BASE_URL", "").rstrip("/"))
    api_key: str = field(default_factory=lambda: os.environ.get("LLM_API_KEY", ""))
    model: str = field(default_factory=lambda: os.environ.get("LLM_MODEL", ""))
    effort: str = field(default_factory=lambda: os.environ.get("LLM_EFFORT", "low"))
    concurrency: int = 8

    def __post_init__(self) -> None:
        self._sem = asyncio.Semaphore(self.concurrency)
        if self.provider == "anthropic":
            import anthropic

            if not self.model:
                raise SystemExit("Set LLM_MODEL in .env (see .env.example).")
            # api_key=None lets the SDK resolve ANTHROPIC_API_KEY or an `ant auth login` profile.
            self._anthropic = anthropic.AsyncAnthropic(api_key=self.api_key or None, max_retries=4, timeout=120)
            return
        if not (self.base_url and self.api_key and self.model):
            raise SystemExit("Set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL in .env (see .env.example).")
        self._client = httpx.AsyncClient(timeout=90)

    async def _chat_anthropic(self, messages: list[dict]) -> tuple[str, LLMUsage, float]:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        turns = [m for m in messages if m["role"] != "system"]
        async with self._sem:
            t0 = time.perf_counter()
            resp = await self._anthropic.messages.create(
                model=self.model, max_tokens=4000, system=system, messages=turns,
                output_config={"effort": self.effort},
            )
            elapsed = time.perf_counter() - t0
        # A refusal (stop_reason "refusal") carries no text; it is scored as a wrong answer, not dropped.
        text = "".join(b.text for b in resp.content if b.type == "text")
        u = resp.usage
        return text, LLMUsage(u.input_tokens, u.output_tokens, 1), elapsed

    async def chat(self, messages: list[dict], max_tokens: int = 64) -> tuple[str, LLMUsage, float]:
        if self.provider == "anthropic":
            return await self._chat_anthropic(messages)
        body = {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": max_tokens}
        headers = {"Authorization": f"Bearer {self.api_key}"}
        async with self._sem:
            for attempt in range(5):
                t0 = time.perf_counter()
                try:
                    r = await self._client.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
                    if r.status_code in (429, 500, 502, 503, 504):
                        raise httpx.HTTPStatusError("retryable", request=r.request, response=r)
                    r.raise_for_status()
                    data = r.json()
                    u = data.get("usage") or {}
                    usage = LLMUsage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), 1)
                    text = data["choices"][0]["message"].get("content") or ""
                    return text, usage, time.perf_counter() - t0
                except (httpx.HTTPError, KeyError, ValueError):
                    if attempt == 4:
                        raise
                    await asyncio.sleep(2 ** attempt)
        raise RuntimeError("unreachable")

    async def aclose(self) -> None:
        if self.provider == "anthropic":
            await self._anthropic.close()
        else:
            await self._client.aclose()


# ---------- scoring ----------

_ARTICLES = {"a", "an", "the"}


def normalize(s: str) -> str:
    s = (s or "").lower().strip()
    s = s.translate(str.maketrans("", "", string.punctuation))
    return " ".join(w for w in s.split() if w not in _ARTICLES)


def exact_match(pred: str, gold: str) -> bool:
    p, g = normalize(pred), normalize(gold)
    if g.startswith("insufficient"):
        return p.startswith("insufficient")
    return p == g


def official_match(pred: str, gold: str) -> bool:
    """The MultiHop-RAG repository's qa_evaluate.py rule: any shared whitespace token, case-insensitive."""
    return bool(set(pred.lower().split()) & set(gold.lower().split()))


def iso_date(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))
