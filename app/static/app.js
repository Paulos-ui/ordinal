// Ordinal UI: three views (ask, benchmark, how it works) on one page, no framework.
const $ = (s) => document.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v; else if (k === "text") n.textContent = v; else n.setAttribute(k, v);
  }
  for (const k of kids) if (k != null) n.append(k);
  return n;
};
const svg = (tag, attrs) => {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const k in attrs) n.setAttribute(k, attrs[k]);
  return n;
};
// Same origin everywhere: the API serves this page, and the Vercel copy proxies /api to it.
const TYPE_LABEL = { temporal_query: "Before or after", comparison_query: "Compare two outlets", inference_query: "Who or which", null_query: "No answer in the articles" };
const suffix = (n) => (n % 100 > 10 && n % 100 < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th");
const day = (iso, opts = { day: "numeric", month: "short", year: "numeric" }) =>
  new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { ...opts, timeZone: "UTC" });
const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---------- routing ----------
function show(view) {
  for (const v of ["ask", "benchmark", "about"]) $(`#view-${v}`).hidden = v !== view;
  document.querySelectorAll("nav a[data-nav]").forEach((a) => {
    if (a.dataset.nav === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  if (view === "benchmark") loadBench();
  if (view === "ask") drawStrip();
}
function route() {
  const p = location.pathname.replace(/\/$/, "");
  show(p === "/benchmark" ? "benchmark" : p === "/about" ? "about" : "ask");
}
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-nav]");
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
  e.preventDefault();
  history.pushState({}, "", a.getAttribute("href"));
  route();
  scrollTo(0, 0);
});
addEventListener("popstate", route);

// ---------- the strip: every article on its publication day ----------
let corpus = [], picks = null; // picks: { rank: Map(article id -> place), rag: Set(article id) or null }
const DAY = 864e5, utc = (d) => Date.parse(d + "T00:00:00Z");

function drawStrip() {
  const box = $("#plot"), W = box.clientWidth;
  if (!W || !corpus.length) return;
  const t0 = utc(corpus[0].d), days = (utc(corpus.at(-1).d) - t0) / DAY + 1;
  const pitch = W / days, r = Math.min(4.5, Math.max(1.5, pitch * 0.42)), step = r * 2 + 1;
  const perDay = {};
  for (const a of corpus) perDay[a.d] = (perDay[a.d] || 0) + 1;
  const top = picks ? 62 : 8, base = top + Math.max(...Object.values(perDay)) * step, H = base + 28;
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img",
    "aria-label": `${corpus.length} articles by publication day, ${day(corpus[0].d)} to ${day(corpus.at(-1).d)}` });
  root.append(svg("line", { class: "axis", x1: 0, x2: W, y1: base + 3, y2: base + 3 }));
  for (let i = 0; i < days; i++) {
    const iso = new Date(t0 + i * DAY).toISOString().slice(0, 10);
    if (i && !iso.endsWith("-01")) continue;
    const daysLeft = new Date(Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7), 0)).getUTCDate() - +iso.slice(8) + 1;
    if (Math.min(daysLeft, days - i) * pitch < 74) continue; // no room for the month's name
    const label = svg("text", { x: i * pitch, y: base + 21 });
    label.textContent = day(iso, { month: "long" });
    root.append(label);
  }
  const height = {}, dots = [], over = [], heads = new Map();
  const picked = (a) => (picks?.rank.has(a.id) ? 1 : 0);
  // Picked articles sit on top of their day's column, so their stems stay clear of other dots.
  for (const a of [...corpus].sort((a, b) => a.d.localeCompare(b.d) || picked(a) - picked(b))) {
    const k = (height[a.d] = (height[a.d] || 0) + 1), i = (utc(a.d) - t0) / DAY;
    const x = (i + 0.5) * pitch, y = base - (k - 0.5) * step, place = picks?.rank.get(a.id);
    dots.push({ a, x, y });
    const c = svg("circle", { class: place ? "d on" : "d", cx: x, cy: y, r: place ? r + 1.5 : r });
    c.style.animationDelay = ((i / days) * 1.6).toFixed(2) + "s";
    if (place) { over.push(c); heads.set(place, { x, y }); } else root.append(c);
    if (picks?.rag?.has(a.id)) over.push(svg("circle", { class: "ring", cx: x, cy: y, r: r + 4 }));
  }
  // Two rows of place labels; a label moves right only when both rows are taken.
  const free = [0, 0];
  for (const [place, p] of [...heads].sort((a, b) => a[1].x - b[1].x)) {
    const want = Math.min(W - 16, Math.max(16, p.x));
    const row = free[0] <= want ? 0 : free[1] <= want ? 1 : free[0] <= free[1] ? 0 : 1;
    const x = Math.min(W - 16, Math.max(want, free[row])), y = row ? 40 : 16;
    free[row] = x + 36;
    const from = Math.abs(x - p.x) <= 16 ? p.x : x;
    root.append(svg("line", { class: "stem", x1: from, x2: p.x, y1: y + 6, y2: p.y }));
    const t = svg("text", { class: "rank", x, y, "text-anchor": "middle" });
    t.textContent = place + suffix(place);
    root.append(t);
  }
  root.append(...over);
  box.replaceChildren(root);
  box.classList.toggle("answered", !!picks);

  const tip = $("#tip");
  root.onpointermove = (e) => {
    const b = root.getBoundingClientRect(), mx = e.clientX - b.left, my = e.clientY - b.top;
    let best = null, d = 18;
    for (const q of dots) { const z = Math.hypot(q.x - mx, q.y - my); if (z < d) { d = z; best = q; } }
    tip.hidden = !best;
    if (!best) return;
    tip.replaceChildren(el("b", { text: best.a.t }), `${best.a.s}, ${day(best.a.d)}`);
    tip.style.left = Math.min(W - tip.offsetWidth, Math.max(0, best.x - tip.offsetWidth / 2)) + "px";
    tip.style.top = box.offsetTop + best.y - tip.offsetHeight - 14 + "px";
  };
  root.onpointerleave = () => { tip.hidden = true; };
}
async function loadStrip() {
  try {
    corpus = await (await fetch("/assets/corpus.json")).json();
    let width = 0;
    new ResizeObserver(() => { const w = $("#plot").clientWidth; if (w && w !== width) { width = w; drawStrip(); } }).observe($("#plot"));
  } catch { $("#strip").hidden = true; }
}

// ---------- ask ----------
async function loadExamples() {
  try {
    const xs = await (await fetch("/api/examples")).json();
    const order = Object.keys(TYPE_LABEL);
    xs.sort((a, b) => order.indexOf(a.type) - order.indexOf(b.type));
    $("#example-list").replaceChildren(...xs.slice(0, 6).map((x) => {
      const b = el("button", { class: "ex", type: "button" }, el("b", { text: TYPE_LABEL[x.type] || "Question" }), el("span", { text: x.question }));
      b.addEventListener("click", () => { $("#q").value = x.question; ask(); });
      return b;
    }));
  } catch { $(".examples").hidden = true; }
}

const fmtMeta = (r) => `${(r.total_ms / 1000).toFixed(1)} seconds, $${r.cost_usd.toFixed(5)}`;
const entityName = (e) => e.split(":").pop().replace(/-/g, " ");
function setAnswer(node, text) {
  node.textContent = text || "No answer returned";
  node.classList.toggle("long", (text || "").length > 60);
}
function why(steps) {
  const outlet = steps.some((s) => s.includes("PUBLISHED_BY"));
  const names = [...new Set(steps.filter((s) => s.includes("MENTIONS")).map((s) => entityName(s.split(" <-")[0])))];
  const parts = [outlet && "its outlet is named in the question", names.length && "it mentions " + names.slice(0, 4).join(", ")].filter(Boolean);
  return parts.length ? `Reached in the graph because ${parts.join(" and ")}.` : "Found by text match.";
}

function render(data) {
  const o = data.ordinal, v = data.vector_rag;
  setAnswer($("#answer"), o.answer);
  $("#meta").textContent = fmtMeta(o);
  $("#notes").hidden = !o.notes.length;
  $("#notes").textContent = o.notes.join(" ");

  const an = o.anchors || {}, outlets = an.publishers || [];
  const names = [...new Set((an.entities || []).filter(Boolean).map(entityName))]
    .filter((n) => !outlets.some((p) => p.toLowerCase().includes(n))).slice(0, 5);
  const dates = (an.dates || []).map((d) => (/^\d{4}-\d\d-\d\d$/.test(d) ? day(d) : d));
  const found = [...outlets, ...dates, ...names];
  $("#anchors").replaceChildren(...(found.length
    ? ["Followed from your question: ", ...found.flatMap((f) => [el("mark", { text: f }), " "])]
    : ["Your question names no outlet, date or person in the graph, so this came from a text search."]));

  const articles = new Map();
  for (const p of o.passages) if (!articles.has(p.article_id)) articles.set(p.article_id, p);
  const list = [...articles.values()].sort((a, b) => a.date.localeCompare(b.date));
  // Articles from the same day share a place: the order within a day isn't claimed.
  const order = [...new Set(list.map((a) => a.date))];
  const rank = new Map(list.map((a) => [a.article_id, order.indexOf(a.date) + 1]));
  $("#timeline").replaceChildren(...list.map((a) => {
    const n = rank.get(a.article_id);
    return el("li", {},
      el("div", { class: "place" }, el("span", {}, String(n), el("sup", { text: suffix(n) })), el("small", { text: day(a.date) })),
      el("div", {},
        el("h3", {}, el("a", { href: a.url, target: "_blank", rel: "noopener", text: a.title })),
        el("p", { class: "outlet", text: a.source }),
        el("p", { class: "quote", text: "“" + a.text.slice(0, 320).replace(/\s+\S*$/, "") + "…”" }),
        el("p", { class: "why", text: why(o.paths[a.article_id] || []) })));
  }));

  $("#rival").hidden = !v;
  $("#answers").classList.toggle("solo", !v);
  if (v) {
    setAnswer($("#rival-answer"), v.answer);
    $("#rival-meta").textContent = fmtMeta(v);
    $("#rival-sources").replaceChildren(...[...new Map(v.passages.map((p) => [p.article_id, p])).values()]
      .sort((a, b) => a.date.localeCompare(b.date))
      .map((p) => el("li", { text: `${p.title}. ${p.source}, ${day(p.date)}` })));
  }
  picks = { rank, rag: v ? new Set(v.passages.map((p) => p.article_id)) : null };
  $("#strip-title").textContent = `Ordinal used ${list.length} of 303 articles. Articles from the same day share a place.`;
  $("#strip-key").hidden = false;
  $("#k-rag").hidden = !v;
  drawStrip();
  $("#result").hidden = false;
}

async function ask() {
  const question = $("#q").value.trim(), status = $("#status");
  if ($("#go").disabled) return;
  if (question.length < 8) { status.className = "error"; status.textContent = "Type a full question first."; return; }
  status.className = "";
  status.textContent = "Following the graph…";
  $("#go").disabled = true;
  $("#result").hidden = true;
  $("#plot").classList.add("busy");
  $("#strip").scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "start" });
  try {
    const r = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, compare: $("#compare").checked }) });
    if (!r.ok) {
      const detail = (await r.json().catch(() => ({}))).detail;
      throw new Error(typeof detail === "string" ? detail : `The server didn't answer (${r.status}). Try again in a moment.`);
    }
    render(await r.json());
    status.textContent = "";
  } catch (e) {
    status.className = "error";
    status.textContent = e instanceof TypeError ? "Can't reach the server. Check your connection and try again." : e.message;
  } finally {
    $("#go").disabled = false;
    $("#plot").classList.remove("busy");
  }
}
$("#ask-form").addEventListener("submit", (e) => { e.preventDefault(); ask(); });
$("#q").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); } });

// ---------- benchmark ----------
let benchLoaded = false;
const SYSTEMS = [["vector_rag", "Plain RAG"], ["vector_rag_diverse", "Strong RAG"], ["ordinal", "Ordinal"]];
async function loadBench() {
  if (benchLoaded) return;
  try {
    const rep = await (await fetch("/assets/report.json")).json();
    const split = rep.test ? "test" : rep.dev ? "dev" : null;
    if (!split) { $("#bench-sub").textContent = "No results yet. Run make eval-303."; return; }
    const s = SYSTEMS.map(([k]) => rep[split][k]), [, rag, o] = s;
    const pct = (x) => (100 * x).toFixed(1) + "%";
    $("#bench-h").textContent = `${pct(o.exact)} right, against ${pct(rag.exact)} for strong vector RAG`;
    $("#bench-sub").textContent = `${o.n.toLocaleString("en-GB")} ${split === "test" ? "MultiHop-RAG questions held back while Ordinal was built" : "development questions"}. An answer counts only if it matches exactly.`;
    const types = Object.keys(TYPE_LABEL).filter((k) => s.every((x) => x.by_type?.[k] != null));
    const rows = [["All questions", (x) => x.exact], ...types.map((k) => [TYPE_LABEL[k], (x) => x.by_type[k]])];
    const chartRow = ([label, get]) => {
      const v = s.map(get), d = (v[2] - v[1]) * 100;
      const gap = Math.abs(d) < 0.05 ? "level with strong RAG" : `${Math.abs(d).toFixed(1)} points ${d > 0 ? "above" : "below"} strong RAG`;
      return el("div", { class: "crow" },
        el("div", {}, el("b", { text: label }), el("small", { text: gap })),
        el("div", { class: "track", role: "img", "aria-label": SYSTEMS.map(([, n], i) => `${n} ${pct(v[i])}`).join(", ") },
          el("span", { class: "gap", style: `left:${Math.min(v[1], v[2]) * 100}%;width:${Math.abs(d)}%` }),
          ...v.map((x, i) => el("i", { class: "p" + i, style: `left:${x * 100}%`, title: `${SYSTEMS[i][1]} ${pct(x)}` }))),
        el("div", { class: "val", text: pct(v[2]) }));
    };
    $("#bench-chart").replaceChildren(
      el("div", { class: "legend" }, ...SYSTEMS.map(([, n], i) => el("span", {}, el("i", { class: "p" + i }), n))),
      ...rows.map(chartRow),
      el("div", { class: "crow scale", "aria-hidden": "true" }, el("div"),
        el("span", { class: "track" }, ...[0, 25, 50, 75, 100].map((x) => el("span", { style: `left:${x}%`, text: x + "%" })))));
    const table = [...rows.map(([l, g]) => [l, g, pct]),
      ["Official MultiHop-RAG scoring", (x) => x.official, pct],
      ["Cost per question", (x) => x.cost_per_q, (x) => "$" + x.toFixed(5)],
      ["Median time per question", (x) => x.p50_latency_s, (x) => (x == null ? "Not measured" : x.toFixed(2) + " s")]];
    $("#bench").replaceChildren(el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", { scope: "col", text: "Exact match" }), ...SYSTEMS.map(([, n]) => el("th", { scope: "col", text: n })))),
      el("tbody", {}, ...table.map(([l, g, f]) => el("tr", {}, el("td", { text: l }), ...s.map((x, i) => el("td", { class: i === 2 ? "own" : "", text: f(g(x)) }))))))));
    benchLoaded = true;
  } catch { $("#bench-sub").textContent = "Can't load the results. Reload the page to try again."; }
}

async function watchStartup() {
  const status = $("#status");
  try {
    const h = await (await fetch("/api/health")).json();
    if (h.ok) { if (status.dataset.boot) { status.textContent = ""; delete status.dataset.boot; } return; }
    status.dataset.boot = "1";
    status.textContent = "The server is starting and loading its graph. This takes about ten minutes.";
  } catch { status.dataset.boot = "1"; status.textContent = "Connecting to the server…"; }
  setTimeout(watchStartup, 5000);
}

route();
loadStrip();
loadExamples();
watchStartup();
