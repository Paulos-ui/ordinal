// Writes app/static/report.json from results/, so the benchmark page shows exactly what is in this repository.
// Run after an evaluation: node scripts/site_data.mjs
import fs from "node:fs";
const load = (f) => fs.readFileSync(`results/${f}.jsonl`, "utf8").trim().split("\n").map((l) => JSON.parse(l));
const mean = (rows, f) => rows.reduce((t, r) => t + Number(f(r)), 0) / rows.length;
const test = {};
for (const s of ["vector_rag", "vector_rag_diverse", "ordinal"]) {
  const rows = load(`${s}_test_subset303`), by_type = {};
  for (const t of new Set(rows.map((r) => r.type))) by_type[t] = mean(rows.filter((r) => r.type === t), (r) => r.exact);
  // Time comes from the run that asked every system one question at a time on the same machine.
  const t = load(`${s}_dev_subset303_timing`).filter((r) => !r.error).map((r) => r.latency_s).sort((a, b) => a - b);
  test[s] = { n: rows.length, exact: mean(rows, (r) => r.exact), official: mean(rows, (r) => r.official), cost_per_q: mean(rows, (r) => r.cost_usd), p50_latency_s: t[t.length >> 1], by_type };
}
fs.writeFileSync("app/static/report.json", JSON.stringify({ test }, null, 1) + "\n");
for (const [s, r] of Object.entries(test)) console.log(s, r.n, r.exact.toFixed(4), r.official.toFixed(4), r.p50_latency_s);
