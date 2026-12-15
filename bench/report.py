"""Build results/REPORT.md from the per-question JSONL files. Usage: python bench/report.py --split test"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from common import ROOT, DATASET_REVISION, DEV_SEED, DEV_SIZE, RESULTS, TOP_K  # noqa: E402

SYSTEMS = ["vector_rag", "ordinal"]
TYPES = ["inference_query", "comparison_query", "temporal_query", "null_query"]


def load(system: str, split: str) -> list[dict]:
    p = RESULTS / f"{system}_{split}{os.environ.get('RUN_TAG', '')}.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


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
             "`qa_evaluate.py` rule (any shared token).", ""]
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
                     f"{statistics.median(r['latency_s'] for r in rows):.2f} | {sum(bool(r['error']) for r in rows)} |")
    lines += ["", "## Exact match by question type", "", "| Type | " + " | ".join(SYSTEMS) + " | delta |",
              "|" + "---|" * (len(SYSTEMS) + 2)]
    for t in TYPES:
        vals = []
        for s in SYSTEMS:
            rows = [r for r in data[s] if r["type"] == t]
            vals.append((pct(rows, "exact"), len(rows)))
        delta = vals[1][0] - vals[0][0]
        lines.append(f"| {t} (n={vals[0][1]}) | " + " | ".join(f"{v:.1f}" for v, _ in vals) + f" | {delta:+.1f} |")
    # paired comparison
    a = {r["id"]: r for r in data["vector_rag"]}
    b = {r["id"]: r for r in data["ordinal"]}
    common_ids = sorted(set(a) & set(b))
    if common_ids:
        wins = sum(b[i]["exact"] and not a[i]["exact"] for i in common_ids)
        losses = sum(a[i]["exact"] and not b[i]["exact"] for i in common_ids)
        lines += ["", f"Paired on {len(common_ids)} questions: Ordinal right where vector RAG was wrong **{wins}**, "
                      f"vector RAG right where Ordinal was wrong **{losses}**."]
    (RESULTS / f"REPORT_{split}{os.environ.get('RUN_TAG', '')}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--split", default="test")
    main(p.parse_args().split)
