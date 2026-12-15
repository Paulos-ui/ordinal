// Ordinal UI: three views (ask, benchmark, about) on one page, no framework.
const $ = (s) => document.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v; else if (k === "text") n.textContent = v; else n.setAttribute(k, v);
  }
  for (const k of kids) if (k != null) n.append(k);
  return n;
};
const API = window.ORDINAL_API || ""; // empty when the API serves this page itself
const TYPE_LABEL = { temporal_query: "Temporal", comparison_query: "Comparison", inference_query: "Inference", null_query: "No answer in corpus" };

// ---------- routing ----------
function show(view) {
  for (const v of ["ask", "benchmark", "about"]) $(`#view-${v}`).hidden = v !== view;
  document.querySelectorAll("nav a").forEach((a) => a.toggleAttribute("aria-current", a.dataset.nav === view) && a.setAttribute("aria-current", "page"));
  if (view === "benchmark") loadBench();
}
function route() {
  const p = location.pathname.replace(/\/$/, "");
  show(p === "/benchmark" ? "benchmark" : p === "/about" ? "about" : "ask");
}
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-nav]");
  if (!a) return;
  e.preventDefault();
  history.pushState({}, "", a.getAttribute("href"));
  route();
});
window.addEventListener("popstate", route);

// ---------- ask ----------
async function loadExamples() {
  try {
    const xs = await (await fetch(API + "/api/examples")).json();
    const list = $("#example-list");
    for (const x of xs) {
      const b = el("button", { class: "chip", type: "button" }, el("small", { text: TYPE_LABEL[x.type] || x.type }), x.question);
      b.addEventListener("click", () => { $("#q").value = x.question; ask(); });
      list.append(b);
    }
  } catch { /* examples are optional */ }
}

function fmtMeta(r) {
  return `${r.total_ms} ms · retrieval ${r.retrieval_ms} ms · ${r.tokens_in + r.tokens_out} tokens · $${r.cost_usd.toFixed(5)}`;
}

function render(data) {
  const o = data.ordinal;
  $("#answer").textContent = o.answer || "—";
  $("#meta").textContent = fmtMeta(o) + (data.cached ? " · cached" : "");
  const notes = $("#notes");
  notes.hidden = !o.notes.length;
  notes.textContent = o.notes.length ? "Graph check: " + o.notes.join(" ") : "";

  const anchors = $("#anchors");
  anchors.replaceChildren();
  const an = o.anchors || {};
  for (const p of an.publishers || []) anchors.append(el("span", { class: "anchor", text: "outlet · " + p }));
  for (const d of an.dates || []) anchors.append(el("span", { class: "anchor", text: "date · " + d }));
  for (const e of (an.entities || []).filter(Boolean).slice(0, 5)) anchors.append(el("span", { class: "anchor", text: e }));

  const tl = $("#timeline");
  tl.replaceChildren();
  const seen = new Set();
  o.passages.forEach((p, i) => {
    const path = (o.paths[p.article_id] || []).map((s) => s.replace(/(PUBLISHED_BY|MENTIONS)/, "<b>$1</b>"));
    const pathEl = el("p", { class: "path" });
    pathEl.innerHTML = path.length ? "path: " + path.map(escapeHtml).join(" · ").replace(/&lt;b&gt;|&lt;\/b&gt;/g, (m) => (m.includes("/") ? "</b>" : "<b>")) : "path: passage ranked inside an anchored article";
    const li = el("li", { style: `animation-delay:${i * 70}ms` },
      el("span", { class: "stamp", text: `${p.date} · ${p.source}` }),
      seen.has(p.article_id) ? null : el("h3", {}, el("a", { href: p.url, target: "_blank", rel: "noopener", text: p.title })),
      el("p", { class: "quote", text: "“" + p.text.slice(0, 340) + (p.text.length > 340 ? "…" : "") + "”" }),
      pathEl);
    seen.add(p.article_id);
    tl.append(li);
  });

  const rival = $("#rival");
  if (data.vector_rag) {
    const v = data.vector_rag;
    rival.hidden = false;
    $("#rival-answer").textContent = v.answer || "—";
    $("#rival-meta").textContent = fmtMeta(v);
    const ol = $("#rival-sources");
    ol.replaceChildren(...[...new Map(v.passages.map((p) => [p.article_id, p])).values()]
      .map((p) => el("li", { text: `${p.source}, ${p.date}: ${p.title}` })));
  } else rival.hidden = true;
  $("#result").hidden = false;
}
function escapeHtml(s) { return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

async function ask() {
  const question = $("#q").value.trim();
  if (question.length < 8) return;
  const status = $("#status");
  status.className = ""; status.textContent = "Walking the graph…";
  $("#go").disabled = true;
  try {
    const r = await fetch(API + "/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, compare: $("#compare").checked }) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Request failed (${r.status})`);
    render(await r.json());
    status.textContent = "";
  } catch (e) {
    status.className = "error"; status.textContent = e.message;
  } finally { $("#go").disabled = false; }
}
$("#ask-form").addEventListener("submit", (e) => { e.preventDefault(); ask(); });
$("#q").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); } });

// ---------- benchmark ----------
let benchLoaded = false;
async function loadBench() {
  if (benchLoaded) return;
  const box = $("#bench");
  box.textContent = "Loading results…";
  try {
    const rep = await (await fetch(API + "/api/report")).json();
    const split = rep.test ? "test" : rep.dev ? "dev" : null;
    if (!split) { box.textContent = "No benchmark results yet. Run make eval."; return; }
    const s = rep[split], v = s.vector_rag, o = s.ordinal;
    const pct = (x) => (x == null ? "—" : (100 * x).toFixed(1) + "%");
    const row = (label, a, b, fmt = pct) => {
      const d = a != null && b != null ? (b - a) * 100 : null;
      return el("tr", {}, el("td", { text: label }), el("td", { class: "num", text: fmt(a) }), el("td", { class: "num", text: fmt(b) }),
        el("td", { class: "num " + (d > 0 ? "delta-pos" : ""), text: d == null ? "" : (d > 0 ? "+" : "") + d.toFixed(1) }));
    };
    const t = el("table", {}, el("thead", {}, el("tr", {}, el("th", { text: `${split} split` }), el("th", { text: "Vector RAG" }), el("th", { text: "Ordinal" }), el("th", { text: "Δ pts" }))));
    const tb = el("tbody");
    tb.append(row(`Exact match (n=${o?.n ?? v?.n})`, v?.exact, o?.exact), row("Official MultiHop-RAG metric", v?.official, o?.official));
    for (const k of Object.keys(TYPE_LABEL)) tb.append(row(TYPE_LABEL[k], v?.by_type?.[k], o?.by_type?.[k]));
    tb.append(row("$ per question", v?.cost_per_q, o?.cost_per_q, (x) => (x == null ? "—" : "$" + x.toFixed(5))));
    tb.append(row("p50 latency", v?.p50_latency_s, o?.p50_latency_s, (x) => (x == null ? "—" : x.toFixed(2) + " s")));
    t.append(tb);
    box.replaceChildren(t);
    benchLoaded = true;
  } catch { box.textContent = "Could not load results."; }
}

async function watchStartup() {
  const status = $("#status");
  try {
    const h = await (await fetch(API + "/api/health")).json();
    if (h.ok) { if (status.dataset.boot) { status.textContent = ""; delete status.dataset.boot; } return; }
    status.dataset.boot = "1";
    status.textContent = h.stage === "failed" ? "The graph could not be loaded." : `Starting up: ${h.stage}…`;
  } catch { status.dataset.boot = "1"; status.textContent = "Connecting to the server…"; }
  setTimeout(watchStartup, 5000);
}

loadExamples();
route();
watchStartup();
