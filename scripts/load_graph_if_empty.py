"""On boot: if HydraDB has no Ordinal graph (fresh or wiped store), load it from data/cache/extractions/.

Uses only the cached SelfGraph extractions, so it makes no LLM calls. Safe to run every boot.
"""
import asyncio
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
from build_graph import open_graph, publisher_id  # noqa: E402


async def graph_has_articles() -> bool:
    for attempt in range(60):  # HydraDB may still be starting
        try:
            async with open_graph() as g:
                page = await g.relations.list(to_entity=publisher_id("TechCrunch"), type="PUBLISHED_BY", limit=5)
                return len(page.items) > 0
        except Exception as exc:  # noqa: BLE001
            print(f"waiting for HydraDB ({type(exc).__name__})", flush=True)
            await asyncio.sleep(5)
    return False


if asyncio.run(graph_has_articles()):
    print("graph present; nothing to load", flush=True)
else:
    print("graph empty; loading from cached extractions", flush=True)
    manifest = os.path.join(os.path.dirname(__file__), "..", "data", "cache", "graph_manifest.jsonl")
    if os.path.exists(manifest):
        os.replace(manifest, manifest + ".previous")  # the manifest describes another store
    subprocess.run([sys.executable, "bench/build_graph.py", "--cache-only", "--workers", "1"], check=False)
