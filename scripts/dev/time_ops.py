import asyncio, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "bench"))
import common  # noqa
from selfgraph import HydraDBStore, SelfGraph

async def main():
    t = time.perf_counter()
    def lap(label):
        nonlocal t
        n = time.perf_counter(); print(f"{label:28s}{n - t:6.2f}s", flush=True); t = n
    store = HydraDBStore(os.environ["HYDRADB_URI"], auth=("neo4j", os.environ["HYDRADB_TOKEN"]))
    async with SelfGraph(store=store, namespace="smoke") as g:
        lap("open")
        await g.entities.get("company:flexport"); lap("entities.get")
        await g.entities.get("company:flexport"); lap("entities.get (warm)")
        await g.relations.list(to_entity="publisher:techcrunch", type="PUBLISHED_BY"); lap("relations.list")
        await g.retrieve("Flexport TechCrunch", depth=1, k=8, max_nodes=60, budget_tokens=900); lap("retrieve depth1")
        await g.retrieve("Flexport TechCrunch", depth=1, k=8, max_nodes=60, budget_tokens=900); lap("retrieve (warm)")
asyncio.run(main())
