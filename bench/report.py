"""Build results/REPORT.md from the per-question JSONL files. Usage: python bench/report.py --split test"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from common import ROOT, DATASET_REVISION, DEV_SEED, DEV_SIZE, RESULTS, TOP_K  # noqa: E402

SYSTEMS = ["vector_rag", "vector_rag_diverse", "ordinal"]
TYPES = ["inference_query", "comparison_query", "temporal_query", "null_query"]


def load(system: str, split: str) -> list[dict]:
    p = RESULTS / f"{system}_{split}{os.environ.get('RUN_TAG', '')}.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def timed_p50(system: str) -> str:
    """Median latency from the timing run (same machine, dev slice, one at a time); scoring runs used several machines."""
    p = RESULTS / f"{system}_dev{os.environ.get('RUN_TAG', '')}_timing.jsonl"
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []
    t = [r["latency_s"] for r in rows if not r["error"]]
    return f"{statistics.median(t):.2f}" if len(t) >= 100 else "pending"


def pct(rows, key):
    return 100 * sum(bool(r[key]) for r in rows) / len(rows) if rows else float("nan")


def main(split: str) -> None:
    data = {s: load(s, split) for s in SYSTEMS}
    os.environ.get("LLM_MODEL", "")
    lines = [f"# Ordinal vs vector RAG on MultiHop-RAG ({split} split)", "",
             f"Dataset revision `{DATASET_REVISION}`. Dev slice: {DEV_SIZE} questions, seed {DEV_SEED}, used for "
             f"development only. Same chunks, same top-k ({TOP_K}), same LLM (`{os.environ.get('LLM_MODEL', '?')}`), "
             "same answer prompt.", "",
             "**Exact** = normalized exact match (stricter). **Official** = the MultiHop-RAG repo's "
             "`qa_evaluate.py` rule (any shared token).", "",
             "`vector_rag` = BM25 + dense retrieval. `vector_rag_diverse` = the same, limited to one passage per "
             "article: a stronger baseline with no graph. Ordinal uses the same passage scores but searches each claim "
             "inside the articles the graph links to its outlet and date, with up to two passages per article. Its "
             "gain credits that whole method, not graph storage alone.", ""]
    if os.environ.get("CORPUS_SUBSET"):
        n_art = len((ROOT / os.environ["CORPUS_SUBSET"]).read_text().split())
        lines += [f"> **Subset run.** Both systems searched the same {n_art} articles (`{os.environ['CORPUS_SUBSET']}`: the "
                  "first articles the graph build finished, fixed before any question was run). Scored questions are "
                  "those whose gold evidence lies entirely in that subset, plus null questions. This is not the full "
                  "609-article run.", ""]
    hdr = "| System | n | Exact % | Official % | Evidence recall % | $/question | p50 latency s | errors |"
    lines += [hdr, "|" + "---|" * 8]
    for s in SYSTEMS:
        rows = data[s]
        if not rows:
            continue
        rec = [r["evidence_recall"] for r in rows if r["evidence_recall"] is not None]
        lines.append(f"| {s} | {len(rows)} | {pct(rows, 'exact'):.1f} | {pct(rows, 'official'):.1f} | "
                     f"{100 * statistics.mean(rec):.1f} | {statistics.mean(r['cost_usd'] for r in rows):.5f} | "
                     f"{timed_p50(s)} | {sum(bool(r['error']) for r in rows)} |")
    lines += ["", "Errored questions count as wrong. Latency comes from a separate run of the dev slice on one machine, one "
                  "question at a time, because the scoring runs used different machines."]
    lines += ["", "## Exact match by question type", "", "| Type | " + " | ".join(SYSTEMS) + " | Ordinal vs diverse |",
              "|" + "---|" * (len(SYSTEMS) + 2)]
    for t in TYPES:
        vals = []
        for s in SYSTEMS:
            rows = [r for r in data[s] if r["type"] == t]
            vals.append((pct(rows, "exact"), len(rows)))
        delta = vals[2][0] - vals[1][0]
        lines.append(f"| {t} (n={vals[0][1]}) | " + " | ".join(f"{v:.1f}" for v, _ in vals) + f" | {delta:+.1f} |")
    # paired comparison with an exact two-sided McNemar test
    b = {r["id"]: r for r in data["ordinal"]}
    lines += [""]
    for other in SYSTEMS[:-1]:
        a = {r["id"]: r for r in data[other]}
        ids = sorted(set(a) & set(b))
        if not ids:
            continue
        wins = sum(b[i]["exact"] and not a[i]["exact"] for i in ids)
        losses = sum(a[i]["exact"] and not b[i]["exact"] for i in ids)
        n, k = wins + losses, min(wins, losses)
        p = min(1.0, 2 * sum(math.comb(n, j) for j in range(k + 1)) / 2 ** n) if n else 1.0
        lines.append(f"- Ordinal vs `{other}`, paired on {len(ids)} questions: only Ordinal right **{wins}**, "
                     f"only `{other}` right **{losses}** (McNemar exact p = {p:.3g}).")
    (RESULTS / f"REPORT_{split}{os.environ.get('RUN_TAG', '')}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--split", default="test")
    main(p.parse_args().split)
