"""Ordinal: graph-anchored retrieval over the SelfGraph/HydraDB news graph.

The graph has three layers built by build_graph.py:
    (Publisher) <-[:PUBLISHED_BY {date}]- (Article) -[:MENTIONS]-> (Entity) -[extracted relations]-> (Entity)

For a question, Ordinal:
  1. anchors  - finds the publishers, dates and entities the question names (hybrid passage ranking covers the rest);
  2. walks    - Publisher -> Article (filtered by date) and Entity -> Article over HydraDB, scoring articles by how
                many independent anchors reach them (multi-hop questions need 2-4 different articles);
  3. orders   - sorts the chosen evidence by publication time so temporal questions see a timeline;
  4. checks   - when the question names an outlet + date that no article in the graph matches, it says so in a
                graph note (the graph can show absence; a vector index always returns its nearest neighbours).
The final passages are the SAME chunks the baseline uses, capped at the SAME TOP_K, answered by the SAME prompt.
"""

from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from baseline import tokenize
from build_graph import publisher_id
from common import TOP_K, Article, Chunk

# Chosen on the dev slice by how many gold facts reach the passages, then frozen.
CLAIM_SLOTS = 2
PER_ARTICLE = 2
ENTITY_BOOST = 0.15
GENERIC_TYPES = {"thing", "concept", "document"}

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], start=1)}
DATE_RE = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.I)

CLAIM_RE = re.compile(r"(?<=[,;?])\s+|\s+(?=(?:while|whereas|and|but|after|before|compared to|than)\b)")


def parse_dates(q: str) -> list[date]:
    out = []
    for m, d, y in DATE_RE.findall(q):
        try:
            out.append(date(int(y), MONTHS[m.lower()], int(d)))
        except ValueError:
            pass
    return out


class Ordinal:
    name = "ordinal"

    def __init__(self, graph, articles: list[Article], chunks: list[Chunk], base):
        self.graph = graph
        self.articles = {a.id: a for a in articles}
        self.publishers = sorted({a.source for a in articles}, key=len, reverse=True)
        self.chunks = chunks
        self.base = base  # VectorRAG: its fused BM25 + dense scores rank the passages
        self.entities: dict[str, int] | None = None  # entity id -> number of articles mentioning it
        self._entity_lock = asyncio.Lock()
        self._publisher_names = {" ".join(tokenize(x)) for x in self.publishers}

    # ---- anchors ----
    def named_publishers(self, q: str) -> list[str]:
        """Outlet names as written (case-sensitive, whole words), so 'The Age' does not match 'at the age of'.
        Longest names first, so 'The Independent - Sports' wins over a shorter overlapping name."""
        found = []
        for p in self.publishers:
            if re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", q) and not any(p in f for f in found):
                found.append(p)
        return found

    async def _incoming(self, to_entity: str, rel_type: str, cap: int) -> list[str]:
        """All current (from)-[rel_type]->(to_entity) sources, following SelfGraph's page cursors."""
        out, cursor = [], None
        while len(out) < cap:
            page = await self.graph.relations.list(to_entity=to_entity, type=rel_type, cursor=cursor, limit=50)
            out += [r.from_entity.split(":", 1)[1] for r in page.items if r.from_entity.startswith("article:")]
            cursor = page.next_cursor
            if not cursor:
                break
        return out

    async def publisher_articles(self, publisher: str) -> list[str]:
        return await self._incoming(publisher_id(publisher), "PUBLISHED_BY", cap=1000)

    async def entity_articles(self, entity_id: str) -> list[str]:
        # Very common entities (e.g. "OpenAI") would flood the candidates; 60 articles is plenty for ranking.
        return await self._incoming(entity_id, "MENTIONS", cap=60)

    # ---- retrieval ----
    async def load_entities(self) -> None:
        """Read every Article -MENTIONS-> Entity edge from HydraDB once; keep entity ids and mention counts."""
        async with self._entity_lock:
            if self.entities is not None:
                return
            counts: dict[str, int] = defaultdict(int)
            for aid in self.articles:
                cursor = None
                while True:
                    page = await self.graph.relations.list(from_entity=f"article:{aid}", type="MENTIONS",
                                                           cursor=cursor, limit=200)
                    for r in page.items:
                        counts[r.to_entity] += 1
                    cursor = page.next_cursor
                    if not cursor:
                        break
            self.entities = dict(counts)

    def match_entities(self, query: str, k: int = 8) -> list[str]:
        """Entities whose whole name appears in the question; longer and rarer names first."""
        q = " " + " ".join(tokenize(query)) + " "
        hits = []
        for eid, n in self.entities.items():
            kind, _, raw = eid.partition(":")
            if kind in GENERIC_TYPES and "-" not in raw:  # single common words such as thing:trial
                continue
            name = " ".join(tokenize(raw))
            if len(name) >= 3 and f" {name} " in q and name not in self._publisher_names:
                hits.append((-len(name.split()), n, eid))
        return [eid for _, _, eid in sorted(hits)[:k]]

    def split_claims(self, query: str) -> list[tuple[str, str]]:
        """[(outlet, claim)]: a claim starts at the fragment naming an outlet and runs until the next one."""
        out: list[list[str]] = []
        lead = ""
        for part in CLAIM_RE.split(query):
            found = self.named_publishers(part)
            if found:
                out += [[p, f"{lead} {part}".strip()] for p in found]
                lead = ""
            elif out:
                out[-1][1] += " " + part
            else:
                lead += " " + part
        return [(p, text) for p, text in out]

    async def evidence(self, query: str) -> tuple[str, dict]:
        pubs = self.named_publishers(query)
        dates = parse_dates(query)
        paths: dict[str, list[str]] = defaultdict(list)
        notes: list[str] = []

        # 1) Each claim names an outlet: walk Publisher -> Article and keep the articles on the claim's dates
        #    (+-1 day for timezone slips).
        claims: list[tuple[str, set[str]]] = []
        for p, text in self.split_claims(query):
            ids = [i for i in await self.publisher_articles(p) if i in self.articles]
            days = parse_dates(text) or dates
            window = {d + timedelta(days=k) for d in days for k in (-1, 0, 1)}
            dated = [i for i in ids if date.fromisoformat(self.articles[i].date) in window]
            if days and not dated:
                notes.append(f"No {p} article dated {', '.join(d.isoformat() for d in days)} exists in the graph.")
            claims.append((text, set(dated or ids)))
            for i in claims[-1][1]:
                step = f"Publisher:{p} -PUBLISHED_BY-> Article"
                if step not in paths[i]:
                    paths[i].append(step)
        notes = list(dict.fromkeys(notes))

        # 2) Entity -> Article. Names are matched in memory; the walk and the facts come from HydraDB.
        #    (SelfGraph's retrieve() pages through every entity per question: 51-84 s measured on 303 articles.)
        await self.load_entities()
        seeds = self.match_entities(query)
        hits: dict[str, int] = defaultdict(int)
        fact_lines: list[str] = []
        for eid in seeds:
            for i in await self.entity_articles(eid):
                if i in self.articles:
                    hits[i] += 1
                    paths[i].append(f"{eid} <-MENTIONS- Article")
        for eid in seeds[:4]:
            page = await self.graph.relations.list(from_entity=eid, limit=12)
            for r in page.items:
                when = f" ({str(r.event_time)[:10]})" if r.event_time else ""
                fact_lines.append(f"{r.from_entity} -{r.type}-> {r.to_entity}{when}")
        facts = "\n".join(dict.fromkeys(fact_lines))

        # 3) Pick passages. Scores are the baseline's own BM25 + dense fusion; the graph decides where to look:
        #    each claim is searched inside its own outlet's dated articles (CLAIM_SLOTS passages each), and articles
        #    reached by the question's entities get a boost. The rest of the budget goes to the best passages overall.
        def rank_all() -> list[np.ndarray]:
            boost = np.array([1 + ENTITY_BOOST * min(hits[c.article_id], 3) for c in self.chunks])
            whole = self.base.fused_scores(query, None) * boost
            return [whole] + [self.base.fused_scores(text, None) + whole for text, _ in claims]

        whole, *per_claim = await asyncio.to_thread(rank_all)
        chosen: list[Chunk] = []
        used: dict[str, int] = defaultdict(int)

        def take(scores: np.ndarray, allowed: set[str] | None, n: int) -> None:
            for j in np.argsort(-scores):
                c = self.chunks[j]
                if n <= 0 or len(chosen) >= TOP_K:
                    return
                if c in chosen or used[c.article_id] >= PER_ARTICLE or (allowed is not None and c.article_id not in allowed):
                    continue
                chosen.append(c)
                used[c.article_id] += 1
                n -= 1

        for _ in range(CLAIM_SLOTS):
            for (_, ids), scores in zip(claims, per_claim):
                take(scores, ids, 1)
        take(whole, None, TOP_K)
        for i in {c.article_id for c in chosen}:
            if not paths[i]:
                paths[i].append("passage text match (no graph anchor)")
        chosen.sort(key=lambda c: self.articles[c.article_id].published_at)

        blocks = [f"({n + 1}) {c.text}" for n, c in enumerate(chosen)]
        text = "Passages in publication order:\n" + "\n\n".join(blocks)
        if facts.strip():
            text += "\n\nGraph facts:\n" + facts.strip()[:2500]
        if notes:
            text += "\n\nGraph note: " + " ".join(notes)
        return text, {
            "chunks": [c.id for c in chosen],
            "articles": list(dict.fromkeys(c.article_id for c in chosen)),
            "anchors": {"publishers": pubs, "dates": [d.isoformat() for d in dates],
                        "entities": seeds},
            "paths": {i: paths[i] for i in dict.fromkeys(c.article_id for c in chosen)},
            "notes": notes,
        }
