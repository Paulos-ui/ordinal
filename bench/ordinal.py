"""Ordinal: graph-anchored retrieval over the SelfGraph/HydraDB news graph.

The graph has three layers built by build_graph.py:
    (Publisher) <-[:PUBLISHED_BY {date}]- (Article) -[:MENTIONS]-> (Entity) -[extracted relations]-> (Entity)

For a question, Ordinal:
  1. anchors  - finds the publishers and dates the question names, and the entities SelfGraph seeds from it;
  2. walks    - Publisher -> Article (filtered by date) and Entity -> Article over HydraDB, scoring articles by how
                many independent anchors reach them (multi-hop questions need 2-4 different articles);
  3. orders   - sorts the chosen evidence by publication time so temporal questions see a timeline;
  4. checks   - when the question names an outlet + date that no article in the graph matches, it says so in a
                graph note (the graph can show absence; a vector index always returns its nearest neighbours).
The final passages are the SAME chunks the baseline uses, capped at the SAME TOP_K, answered by the SAME prompt.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from baseline import tokenize
from build_graph import publisher_id
from common import TOP_K, Article, Chunk
from rank_bm25 import BM25Okapi

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], start=1)}
DATE_RE = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.I)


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

    def __init__(self, graph, articles: list[Article], chunks: list[Chunk]):
        self.graph = graph
        self.articles = {a.id: a for a in articles}
        self.by_article: dict[str, list[Chunk]] = defaultdict(list)
        for c in chunks:
            self.by_article[c.article_id].append(c)
        self.publishers = sorted({a.source for a in articles}, key=len, reverse=True)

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
    async def evidence(self, query: str) -> tuple[str, dict]:
        pubs = self.named_publishers(query)
        dates = parse_dates(query)
        score: dict[str, float] = defaultdict(float)
        paths: dict[str, list[str]] = defaultdict(list)
        notes: list[str] = []

        # 1) Publisher -> Article, filtered by the dates the question names (+-1 day for timezone slips).
        for p in pubs:
            ids = [i for i in await self.publisher_articles(p) if i in self.articles]
            if dates:
                window = {d + timedelta(days=k) for d in dates for k in (-1, 0, 1)}
                dated = [i for i in ids if date.fromisoformat(self.articles[i].date) in window]
                if not dated:
                    notes.append(f"No {p} article dated {', '.join(d.isoformat() for d in dates)} exists in the graph.")
                ids = dated or ids
            for i in ids:
                score[i] += 3.0 if dates else 1.0
                paths[i].append(f"Publisher:{p} -PUBLISHED_BY-> Article")

        # 2) Entity -> Article via SelfGraph seeds (BM25 over entity names, resolved in the graph).
        r = await self.graph.retrieve(query, depth=1, k=8, max_nodes=60, budget_tokens=900)
        facts = r.context or ""
        for s in r.seeds[:8]:
            eid = getattr(s, "entity_id", None) or getattr(s, "id", None)
            if not eid or eid.startswith(("article:", "publisher:")):
                continue
            for i in await self.entity_articles(eid):
                if i in self.articles:
                    score[i] += 1.0
                    paths[i].append(f"{eid} <-MENTIONS- Article")

        # 3) Pick passages: rank chunks inside candidate articles with BM25, at most 2 per article so the
        #    evidence spans several documents, then order by publication time.
        cand = sorted(score, key=lambda i: -score[i])[:12]
        pool = [c for i in cand for c in self.by_article[i]]
        chosen: list[Chunk] = []
        if pool:
            bm = BM25Okapi([tokenize(c.text) for c in pool]).get_scores(tokenize(query))
            ranked = sorted(range(len(pool)), key=lambda j: -(bm[j] + 2.0 * score[pool[j].article_id]))
            per: dict[str, int] = defaultdict(int)
            for j in ranked:
                c = pool[j]
                if per[c.article_id] < 2:
                    chosen.append(c)
                    per[c.article_id] += 1
                if len(chosen) == TOP_K:
                    break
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
                        "entities": [getattr(s, "entity_id", None) or getattr(s, "id", None) for s in r.seeds[:8]]},
            "paths": {i: paths[i] for i in dict.fromkeys(c.article_id for c in chosen)},
            "notes": notes,
        }
