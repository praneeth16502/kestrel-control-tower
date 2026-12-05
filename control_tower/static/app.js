"use strict";
// Vanilla JS, no CDN: the page must open on a client laptop with no internet (NOTES.md D-15).

const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const state = { region: new URLSearchParams(location.search).get("region") || "", dash: null, trust: null };
const EXAMPLES = [
  "Which five outlets had the lowest case fill rate last month?",
  "What was OTIF by region for the last complete quarter?",
  "Why did fill rate drop in the West last week?",
  "Temperature excursions per hundred chilled deliveries by month",
  "Freight cost per delivered case by warehouse last quarter",
  "Top twenty SKUs by value: our MRP vs lowest competitor price in Mumbai",
];

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

function table(cols, rows, opts = {}) {
  if (!rows || !rows.length) return `<p class="muted">No rows.</p>`;
  const isNum = (v) => /^[-+]?[₹]?[\d,.]+(\s?(%|pts|L|Cr|min))?$/.test(String(v).trim());
  const head = cols.map((c, i) => `<th class="${i && isNum(rows[0][i]) ? "num" : ""}">${esc(c)}</th>`).join("");
  const body = rows.map((r) => `<tr>${r.map((c, i) => `<td class="${i && isNum(c) ? "num" : ""}${opts.flagFirst && i === 1 && isNum(c) ? " flag" : ""}">${esc(c)}</td>`).join("")}</tr>`).join("");
  return `<table class="${opts.cls || ""}"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

function block(t) {
  return `<div class="card"><h2>${esc(t.title)}</h2>${table(t.columns, t.rows, { flagFirst: true })}
    ${t.note ? `<p class="muted">${esc(t.note)}</p>` : ""}
    ${t.ask ? `<span class="link" data-ask="${esc(t.ask)}">Ask about this →</span>` : ""}</div>`;
}

function fmtVal(v, fmt) {
  if (v == null) return "–";
  if (fmt === "pct") return (v * 100).toFixed(1) + "%";
  if (fmt === "per100") return v.toFixed(2);
  return String(v);
}

function lineChart(labels, series, fmt) {
  const W = 960, H = 220, L = 50, R = 12, T = 12, B = 28;
  const vals = series.flatMap((s) => s.values).filter((v) => v != null);
  if (!vals.length) return "";
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.15 || Math.abs(hi) * 0.05 || 1;
  lo -= pad; hi += pad;
  const x = (i) => L + (i * (W - L - R)) / Math.max(1, labels.length - 1);
  const y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
  const colors = ["#1f6feb", "#d97706", "#7c3aed"];
  let g = "";
  for (let k = 0; k <= 4; k++) {
    const v = lo + ((hi - lo) * k) / 4;
    g += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#eef1f5"/>` +
         `<text x="${L - 6}" y="${y(v) + 4}" font-size="10" text-anchor="end" fill="#6b7785">${esc(fmtVal(v, fmt))}</text>`;
  }
  const step = Math.ceil(labels.length / 9);
  labels.forEach((lab, i) => {
    if ((i % step === 0 && labels.length - 1 - i >= step / 2) || i === labels.length - 1)
      g += `<text x="${x(i)}" y="${H - 8}" font-size="10" text-anchor="middle" fill="#6b7785">${esc(lab)}</text>`;
  });
  series.forEach((s, si) => {
    const pts = s.values.map((v, i) => (v == null ? null : `${x(i)},${y(v)}`)).filter(Boolean).join(" ");
    g += `<polyline fill="none" stroke="${colors[si]}" stroke-width="2" points="${pts}"/>`;
    const li = s.values.length - 1;
    if (s.values[li] != null) g += `<circle cx="${x(li)}" cy="${y(s.values[li])}" r="3" fill="${colors[si]}"/>`;
  });
  const legend = series.map((s, si) => `<span><i style="background:${colors[si]}"></i>${esc(s.name)}</span>`).join("");
  return `<div class="chart"><div class="legend">${legend}</div><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="trend chart">${g}</svg></div>`;
}

function kpis(list) {
  return `<div class="kpis">${list.map((k) => `<div class="kpi"><div class="l">${esc(k.label)}</div><div class="v">${esc(k.value)}</div>${k.sub ? `<div class="s">${esc(k.sub)}</div>` : ""}</div>`).join("")}</div>`;
}

function ago(ts) {
  if (!ts) return "never";
  const t = Date.parse(ts.replace(" UTC", "Z").replace(" ", "T"));
  if (isNaN(t)) return ts;
  const m = Math.round((Date.now() - t) / 60000);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
}

function renderHeader(h) {
  const d = new Date(h.as_of + "T00:00:00");
  $("#asof").textContent = `Data to ${d.toDateString().slice(4)} · last month = ${h.last_month} · last quarter = ${h.last_quarter}` +
    (h.region ? ` · ${h.region} view (${h.manager})` : "");
  const sel = $("#region");
  if (sel.options.length === 1) h.regions.forEach((r) => sel.add(new Option(`${r} region`, r)));
  sel.value = state.region;
  const names = { bazaarpulse: "Competitor prices", partner_api: "Freight invoices" };
  const chips = [`<span class="sync ok" title="Operational DB built ${esc(h.built_at)}">Ops data · built ${esc(ago(h.built_at.replace(" ", "T")))}</span>`];
  ["bazaarpulse", "partner_api"].forEach((src) => {
    const s = h.syncs.find((x) => x.source === src);
    const st = s ? s.state : "error";
    const label = !s ? "not synced" : st === "running" ? "syncing…" : st === "ok" ? `synced ${ago(s.last_success_at)}` :
      `unavailable${s.last_success_at ? ", showing copy from " + ago(s.last_success_at) : ""}`;
    chips.push(`<span class="sync ${st}" title="${esc(s ? s.message : "never run")}">${names[src]} · ${esc(label)}</span>`);
  });
  $("#syncs").innerHTML = chips.join("");
}

function renderAttention(items) {
  $("#attention").innerHTML = items.map((a) => `<li class="${esc(a.severity)}"><div class="area">${esc(a.area)}</div>
    <div class="hl">${esc(a.headline)}</div><div class="dt">${esc(a.detail)}</div>
    <a data-ask="${esc(a.ask)}">Ask about this →</a></li>`).join("");
}

function renderBoard(b) {
  $("#board-period").textContent = b.period;
  $("#board-sub").textContent = `Compared with ${b.vs_ly} (last year) and ${b.vs_prev} (previous quarter). Kestrel FY runs April to March.`;
  $("#board").innerHTML = b.tiles.map((t) => {
    const d = (x, lbl) => x ? `<div class="d ${x.good === true ? "good" : x.good === false ? "bad" : ""}">${esc(x.text)} vs ${lbl}</div>` : "";
    return `<div class="tile" title="${esc(t.definition + (t.caveat ? " " + t.caveat : ""))}"><div class="l">${esc(t.label)}</div>
      <div class="v">${esc(t.value)}</div>${d(t.vs_ly, "LY")}${d(t.vs_prev, "prev Q")}${t.sub ? `<div class="d muted">${esc(t.sub)}</div>` : ""}</div>`;
  }).join("");
}

function renderService(s) {
  const tables = s.tables.map(block).join("");
  $("#tab-service").innerHTML = `
    <div class="card"><h2>Case fill vs each fill, by month</h2>
      <p class="muted">Cases is the headline (how we commit to customers); eaches is how modern trade penalises us. Same order lines, two weightings.</p>
      ${lineChart(s.trend.labels, s.trend.series, "pct")}</div>
    <p class="muted">Worst performers for ${esc(s.period)}. Each fill and OTIF shown alongside for the same rows.</p>
    <div class="grid2">${tables}${block(s.late_routes)}</div>`;
}

function renderCold(c) {
  $("#tab-cold").innerHTML = `${kpis(c.kpis)}
    <div class="card"><h2>Excursions per 100 chilled deliveries, by month</h2>${lineChart(c.trend.labels, c.trend.series, "per100")}
    <p class="muted">${esc(c.note)}</p></div><div class="grid2">${c.tables.map(block).join("")}</div>`;
}

function renderMoney(m) {
  const fr = m.freight_unavailable ? `<div class="banner">Freight invoices have not synced yet (the partner API is unreachable or still syncing).
     Freight panels appear automatically once the sync completes; everything else on this page is unaffected.</div>` : "";
  $("#tab-money").innerHTML = `${fr}${kpis(m.kpis)}<div class="grid2">${m.tables.map(block).join("")}</div>`;
}

function renderPrice(p) {
  if (p.unavailable) {
    $("#tab-price").innerHTML = `<div class="banner">${esc(p.reason || "Competitor prices have not been scraped yet. Start the BazaarPulse site (or pass --pack) and the scrape runs in the background.")}</div>`;
    return;
  }
  const color = (v) => v == null ? "#fff" : v > 0 ? `rgba(198,40,40,${Math.min(0.55, v * 6)})` : `rgba(31,111,235,${Math.min(0.55, -v * 2.2)})`;
  const head = `<tr><th>Category</th>${p.cities.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>`;
  const rows = p.grid.map((r) => `<tr><td>${esc(r[0])}</td>${r.slice(1).map((c) => `<td style="background:${color(c.v)}" title="${c.n} in-stock listings">${esc(c.d)}</td>`).join("")}</tr>`).join("");
  $("#tab-price").innerHTML = `${kpis(p.kpis)}
    <div class="card"><h2>Today's gap: median shelf price vs our MRP, by city and category</h2>
    <p class="muted">In-stock listings matched to a Kestrel SKU. Blue = retailers sell below our MRP; red = above. Scraped ${esc(p.scraped_at)}.</p>
    <table class="heat">${head}${rows}</table></div>${block(p.deep)}`;
}

function renderTrust(t) {
  const dq = t.dq.map((d) => [d.id, d.area, d.severity, d.title, d.count.toLocaleString("en-IN") + (d.denominator ? ` of ${d.denominator.toLocaleString("en-IN")}` : ""), d.handling]);
  const dqHtml = `<table><thead><tr><th>ID</th><th>Area</th><th>Severity</th><th>Finding</th><th class="num">Rows</th><th>How the tower handles it</th></tr></thead><tbody>` +
    dq.map((r) => `<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td><td><span class="sev ${esc(r[2])}">${esc(r[2])}</span></td><td>${esc(r[3])}</td><td class="num">${esc(r[4])}</td><td class="muted">${esc(r[5])}</td></tr>`).join("") + `</tbody></table>`;
  const rec = `<table class="waterfall">${t.reconciliation.map((r) => `<tr><td>${esc(r.label)}</td><td>${r.lines.toLocaleString("en-IN")}</td></tr>`).join("")}</table>`;
  const defs = t.definitions.map((d) => `<tr><td><b>${esc(d.label)}</b></td><td>${esc(d.definition)}${d.caveat ? `<br><span class="muted">${esc(d.caveat)}</span>` : ""}</td><td class="muted">${esc(d.breakdowns.join(", "))}</td></tr>`).join("");
  const syncs = t.syncs.map((s) => `<tr><td>${esc(s.source)}</td><td>${esc(s.state)}</td><td>${esc(s.last_success_at || "never")}</td><td class="muted">${esc(s.message || "")}</td></tr>`).join("");
  $("#tab-trust").innerHTML = `
    <div class="card"><h2>Why our number may differ from yours: how 511k order lines become the fill-rate population</h2>${rec}
      <p class="muted">Settings: on time = delay ≤ ${esc(t.meta.on_time_tolerance_min)} min; in full = order case fill ≥ ${esc(Math.round(t.meta.in_full_min_fill * 100))}%;
      near expiry ≤ ${esc(t.meta.near_expiry_days)} days; FY starts month ${esc(t.meta.fy_start_month)}. Source: ${esc(t.meta.source_db)}.</p></div>
    <div class="card"><h2>Data-quality findings (counted on every build)</h2>${dqHtml}</div>
    <div class="card"><h2>Metric definitions</h2><table><thead><tr><th>Metric</th><th>Definition</th><th>Breakdowns</th></tr></thead><tbody>${defs}</tbody></table></div>
    <div class="card"><h2>External sources</h2><table><thead><tr><th>Source</th><th>State</th><th>Last success</th><th>Detail</th></tr></thead><tbody>${syncs}</tbody></table></div>`;
}

function renderAnswer(r) {
  const el = $("#answer");
  el.hidden = false;
  el.className = "answer" + (r.status === "unsupported" ? " unsupported" : "");
  const interp = Object.entries(r.interpretation || {}).map(([k, v]) =>
    `<span><b>${esc(k)}</b>${esc(typeof v === "object" ? Object.entries(v).map(([a, b]) => `${a}: ${b}`).join(", ") : v)}</span>`).join("");
  let html = `${interp ? `<div class="interp"><span><b>I read this as</b></span>${interp}</div>` : ""}<p class="lead">${esc(r.answer)}</p>`;
  if (r.notes && r.notes.length) html += `<ul class="notes">${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`;
  if (r.chart) html += lineChart(r.chart.points.map((p) => p[0]), [{ name: r.interpretation.metric, values: r.chart.points.map((p) => p[1]) }], r.chart.fmt);
  if (r.rows) html += table(r.columns, r.rows);
  (r.tables || []).forEach((t) => { html += `<h3>${esc(t.title)}</h3>${table(t.columns, t.rows)}${t.note ? `<p class="muted">${esc(t.note)}</p>` : ""}`; });
  if (r.status === "unsupported") html += `<p class="muted">Questions I can answer today cover: ${esc((r.metrics || []).join(", "))}.</p>`;
  if (r.suggestions && r.suggestions.length) html += `<p class="muted">${r.status === "unsupported" ? "Try" : "Dig into"}:</p>` +
    `<div class="chips">${r.suggestions.map((s) => `<button class="chip" data-ask="${esc(s)}">${esc(s)}</button>`).join("")}</div>`;
  if (r.definition) html += `<details><summary>Definition</summary><p>${esc(r.definition)}</p>${r.caveat ? `<p>${esc(r.caveat)}</p>` : ""}</details>`;
  if (r.sql) html += `<details><summary>Query used</summary><pre>${esc(r.sql)}</pre></details>`;
  el.innerHTML = html;
}

async function ask(text) {
  if (!text) return;
  $("#q").value = text;
  const el = $("#answer");
  el.hidden = false;
  el.innerHTML = `<p class="muted">Working…</p>`;
  try {
    const r = await getJSON(`/api/ask?q=${encodeURIComponent(text)}&region=${encodeURIComponent(state.region)}`);
    renderAnswer(r);
  } catch (e) {
    el.innerHTML = `<p class="lead">Something went wrong answering that (${esc(e.message)}). The rest of the page still works.</p>`;
  }
  el.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function load() {
  try {
    const [d, t] = await Promise.all([getJSON(`/api/dashboard?region=${encodeURIComponent(state.region)}`), getJSON("/api/trust")]);
    state.dash = d;
    renderHeader(d.header); renderAttention(d.attention); renderBoard(d.board);
    renderService(d.service); renderCold(d.cold_chain); renderMoney(d.money); renderPrice(d.price); renderTrust(t);
    const running = d.header.syncs.some((s) => s.state === "running");
    if (running) setTimeout(load, 15000);  // refresh panels when a background sync finishes
  } catch (e) {
    $("#asof").textContent = "Could not load: " + e.message;
  }
}

document.addEventListener("click", (e) => {
  const a = e.target.closest("[data-ask]");
  if (a) { ask(a.getAttribute("data-ask")); return; }
  const tab = e.target.closest("[data-tab]");
  if (tab) {
    document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", b === tab));
    document.querySelectorAll(".panel").forEach((p) => (p.hidden = p.id !== "tab-" + tab.dataset.tab));
  }
});
$("#askform").addEventListener("submit", (e) => { e.preventDefault(); ask($("#q").value.trim()); });
$("#region").addEventListener("change", (e) => {
  state.region = e.target.value;
  const u = new URL(location.href);
  state.region ? u.searchParams.set("region", state.region) : u.searchParams.delete("region");
  history.replaceState(null, "", u);
  load();
});
$("#chips").innerHTML = EXAMPLES.map((q) => `<button class="chip" data-ask="${esc(q)}">${esc(q)}</button>`).join("");
load();
const initialQ = new URLSearchParams(location.search).get("q");
if (initialQ) ask(initialQ);
