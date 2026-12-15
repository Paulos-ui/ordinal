"""Verify the loaded graph before scoring: every outlet must reach exactly its own articles in HydraDB.

Exits non-zero on a mismatch, so an incomplete graph can never produce benchmark numbers.
"""

from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from build_graph import open_graph  # noqa: E402
from common import chunk_articles, load_articles  # noqa: E402
from ordinal import Ordinal  # noqa: E402


async def main() -> int:
    articles = load_articles()
    bad = 0
    async with open_graph() as graph:
        o = Ordinal(graph, articles, chunk_articles(articles), None)
        await o.load_entities()
        for outlet in sorted({a.source for a in articles}):
            want = {a.id for a in articles if a.source == outlet}
            got = set(await o.publisher_articles(outlet))
            if got != want:
                bad += 1
                print(f"mismatch: {outlet} has {len(got & want)} of {len(want)} articles", flush=True)
    minimum = int(os.environ.get("MIN_ENTITIES", "1"))
    ok = not bad and len(o.entities) >= minimum
    print(f"graph check {'passed' if ok else 'FAILED'}: {len(articles)} articles, {len(o.entities)} entities", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
