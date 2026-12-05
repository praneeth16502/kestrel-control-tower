"use strict";
// Vanilla JS, no CDN: the page must open on a client laptop with no internet (NOTES.md D-15).

const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const state = { region: new URLSearchParams(location.search).get("region") || "" };
const EXAMPLES = [
  "Where are we losing money?",
  "Which five outlets had the lowest case fill last month?",
  "OTIF by region last quarter",
  "Top 20 SKUs: our MRP vs lowest price in Mumbai",
];
const COLORS = ["#17221d", "#d9a21b", "#8dbfd9"];

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

const isNum = (v) => /^[-+−]?[₹]?[\d,.]+(\s?(%|pts|L|Cr|min|\/case|per 100))?$/.test(String(v).trim());

function table(cols, rows, opts = {}) {
  if (!rows || !rows.length) return `<p class="note">Nothing to show.</p>`;
  const head = cols.map((c, i) => `<th class="${i && isNum(rows[0][i]) ? "num" : ""}">${esc(c)}</th>`).join("");
  const body = rows.map((r) => `<tr>${r.map((c, i) =>
    `<td class="${i && isNum(c) ? "num" : ""}${opts.flagFirst && i === 1 && isNum(c) ? " flag" : ""}">${esc(c)}</td>`).join("")}</tr>`).join("");
  return `<div class="scroll"><table class="${opts.cls || ""}"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function block(t) {
  return `<div class="block"><h2>${esc(t.title)}</h2>${table(t.columns, t.rows, { flagFirst: true })}
    ${t.note ? `<p class="note">${esc(t.note)}</p>` : ""}
    ${t.ask ? `<button class="linkbtn" data-ask="${esc(t.ask)}">Ask about this</button>` : ""}</div>`;
}

function fmtVal(v, fmt) {
  if (v == null) return "";
  if (fmt === "pct") return (v * 100).toFixed(1) + "%";
  if (fmt === "per100") return v.toFixed(1);
  return String(v);
}

function lineChart(labels, series, fmt) {
  const W = 960, H = 220, L = 50, R = 14, T = 12, B = 28;
  const vals = series.flatMap((s) => s.values).filter((v) => v != null);
  if (!vals.length) return "";
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.15 || Math.abs(hi) * 0.05 || 1;
  lo -= pad; hi += pad;
  const x = (i) => L + (i * (W - L - R)) / Math.max(1, labels.length - 1);
  const y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
  let g = "";
  for (let k = 0; k <= 4; k++) {
    const v = lo + ((hi - lo) * k) / 4;
    g += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#e4e9e6"/>` +
         `<text x="${L - 6}" y="${y(v) + 4}" font-size="11" text-anchor="end" fill="#5e6b66">${esc(fmtVal(v, fmt))}</text>`;
  }
  const step = Math.ceil(labels.length / 9);
  labels.forEach((lab, i) => {
    if ((i % step === 0 && labels.length - 1 - i >= step / 2) || i === labels.length - 1)
      g += `<text x="${x(i)}" y="${H - 8}" font-size="11" text-anchor="middle" fill="#5e6b66">${esc(lab)}</text>`;
  });
  series.forEach((s, si) => {
    const pts = s.values.map((v, i) => (v == null ? null : `${x(i)},${y(v)}`)).filter(Boolean).join(" ");
    g += `<polyline fill="none" stroke="${COLORS[si]}" stroke-width="2.2" points="${pts}"/>`;
    const li = s.values.length - 1;
    if (s.values[li] != null) g += `<circle cx="${x(li)}" cy="${y(s.values[li])}" r="3.5" fill="${COLORS[si]}"/>`;
  });
  const legend = series.length > 1 ? `<div class="legend">${series.map((s, si) => `<span><i style="background:${COLORS[si]}"></i>${esc(s.name)}</span>`).join("")}</div>` : "";
  return `<div class="chart">${legend}<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(series.map((s) => s.name).join(" and "))} by month">${g}</svg></div>`;
}

// Small single-series charts. Ink for the series, chilli only for the point that matters, ice for below-MRP.
// Minimum vertical spans stop noise from looking like a trend (an 84-85% wiggle is not a rollercoaster).
const MIN_SPAN = { pct: 0.04, per100: 1, inr_case: 60, count: 0 };
function sfmt(v, f) {
  if (v == null) return "";
  if (f === "pct") return (v * 100).toFixed(v < 0.01 ? 2 : 1) + "%";
  if (f === "per100") return v.toFixed(2);
  if (f === "inr_case") return "₹" + Math.round(v).toLocaleString("en-IN");
  return Math.round(v).toLocaleString("en-IN");
}
function spark(sp, w, h, opts = {}) {
  if (!sp || !sp.values || sp.values.length < 2) return "";
  const vals = sp.values, n = vals.length, pad = 4, labelH = opts.caption === false ? 0 : 0;
  const INK = "#17221d", CHILLI = "#b83227", ICE = "#8dbfd9", MUTED = "#a9b4af", RULE = "#d9dfdc";
  let lo = sp.ymin ?? Math.min(...vals), hi = sp.ymax ?? Math.max(...vals);
  if (sp.type !== "line") lo = 0;
  const minSpan = MIN_SPAN[sp.fmt] ?? 0;
  if (sp.ymin == null && hi - lo < minSpan) { const mid = (hi + lo) / 2; lo = mid - minSpan / 2; hi = mid + minSpan / 2; }
  if (sp.ref != null) { hi = Math.max(hi, sp.ref); lo = Math.min(lo, sp.ref); }
  if (hi === lo) hi = lo + 1;
  const y = (v) => pad + (h - 2 * pad - labelH) * (1 - (v - lo) / (hi - lo));
  let g = "", summary = "";
  if (sp.type === "line") {
    const x = (i) => pad + (i * (w - 2 * pad)) / (n - 1);
    const pts = vals.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`);
    const hl = sp.highlight === "last";
    g += `<polyline fill="none" stroke="${INK}" stroke-width="1.6" stroke-linejoin="round" points="${pts.slice(0, hl ? n - 1 : n).join(" ")}"/>`;
    if (hl) g += `<polyline fill="none" stroke="${CHILLI}" stroke-width="2.4" points="${pts.slice(n - 2).join(" ")}"/>`;
    g += `<circle cx="${x(n - 1)}" cy="${y(vals[n - 1])}" r="3" fill="${hl ? CHILLI : INK}"/>`;
    vals.forEach((v, i) => { g += `<circle cx="${x(i)}" cy="${y(v)}" r="${Math.max(4, (w / n) / 2)}" fill="transparent"><title>${esc(sp.labels[i])}: ${esc(sfmt(v, sp.fmt))}</title></circle>`; });
    summary = `${sp.labels[0]} ${sfmt(vals[0], sp.fmt)} to ${sp.labels[n - 1]} ${sfmt(vals[n - 1], sp.fmt)}`;
  } else {
    const gap = 2, bw = (w - 2 * pad - gap * (n - 1)) / n;
    vals.forEach((v, i) => {
      const x0 = pad + i * (bw + gap), top = y(v), base = y(0);
      let fill = MUTED;
      if (sp.type === "hist") fill = i >= sp.split ? CHILLI : ICE;
      else if ((sp.highlight === "first" && i === 0)) fill = CHILLI;
      g += `<rect x="${x0.toFixed(1)}" y="${Math.min(top, base - 1).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, base - top).toFixed(1)}" rx="1.5" fill="${fill}"><title>${esc(sp.labels[i])}: ${esc(sfmt(v, sp.fmt))}</title></rect>`;
    });
    if (sp.type === "hist") {
      const xs = pad + sp.split * (bw + gap) - gap / 2;
      g += `<line x1="${xs}" x2="${xs}" y1="${pad - 2}" y2="${h - pad}" stroke="${INK}" stroke-width="1.2"/>`;
      summary = `${vals.slice(0, sp.split).reduce((a, b) => a + b, 0)} listings below MRP, ${vals.slice(sp.split).reduce((a, b) => a + b, 0)} above`;
    } else {
      summary = `${sp.labels[0]} highest at ${sfmt(vals[0], sp.fmt)}`;
    }
  }
  if (sp.ref != null) {
    g += `<line x1="${pad}" x2="${w - pad}" y1="${y(sp.ref)}" y2="${y(sp.ref)}" stroke="${INK}" stroke-width="1" stroke-dasharray="3 3" opacity=".55"><title>${esc(sp.ref_label || "reference")}: ${esc(sfmt(sp.ref, sp.fmt))}</title></line>`;
  }
  return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc((sp.caption || "") + ": " + summary)}">${g}</svg>`;
}

function kpis(list) {
  return `<div class="kpis">${list.map((k) => `<div class="kpi"><div class="v">${esc(k.value)}</div><div class="l">${esc(k.label)}</div>${k.sub ? `<div class="s">${esc(k.sub)}</div>` : ""}</div>`).join("")}</div>`;
}

function ago(ts) {
  if (!ts) return "never";
  const t = Date.parse(ts.replace(" UTC", "Z").replace(" ", "T"));
  if (isNaN(t)) return ts;
  const m = Math.round((Date.now() - t) / 60000);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
}

function renderRegions(h) {
  const nav = $("#regions");
  if (!nav.children.length) {
    nav.innerHTML = [["", "All regions"], ...h.regions.map((r) => [r, r])]
      .map(([v, l]) => `<button type="button" data-region="${esc(v)}">${esc(l)}</button>`).join("");
  }
  nav.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.region === state.region)));
}

function renderBriefing(b, h) {
  const asOf = new Date(h.as_of + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });
  $("#scope").textContent = `${b.scope}. Data to ${asOf}` + (h.manager ? `, for ${h.manager}` : "") + ".";
  $("#brief").textContent = b.text;
}

function renderSources(h) {
  const names = { bazaarpulse: "Competitor prices", partner_api: "Freight invoices" };
  const lines = [`<p><span class="dot ok"></span>Operations data built ${esc(ago(h.built_at.replace(" ", "T")))}</p>`];
  ["bazaarpulse", "partner_api"].forEach((src) => {
    const s = h.syncs.find((x) => x.source === src);
    const st = s ? s.state : "error";
    const label = !s ? "not synced yet" : st === "running" ? "syncing now" : st === "ok" ? `synced ${ago(s.last_success_at)}` :
      `unavailable${s.last_success_at ? `, showing the copy from ${ago(s.last_success_at)}` : ""}`;
    lines.push(`<p title="${esc(s ? s.message : "never run")}"><span class="dot ${esc(st)}"></span>${names[src]} ${esc(label)}</p>`);
  });
  $("#syncs").innerHTML = lines.join("");
}

function renderAttention(items) {
  $("#attention").innerHTML = items.map((a) => `<li class="${esc(a.severity)}" title="${esc(a.detail)}">
      <span class="sev" aria-hidden="true"></span>
      <div class="what"><span class="vh">${a.severity === "high" ? "High impact" : "Watch"}, ${esc(a.area)}: </span>
        <div class="hl">${esc(a.headline)}</div>
        <button class="linkbtn" data-ask="${esc(a.ask)}">Explain this</button></div>
      <div class="impact"><span class="num">${esc(a.impact || "")}</span><span class="unit">${esc(a.impact_note || "")}</span>
        ${a.spark ? `<figure class="evidence">${spark(a.spark, 176, 46)}<figcaption>${esc(a.spark.caption)}</figcaption></figure>` : ""}</div>
    </li>`).join("");
}

function renderBoard(b) {
  $("#board-period").textContent = b.period;
  $("#board-sub").textContent = `Changes are against the same quarter last year. Hover a row for its definition.`;
  $("#board").innerHTML = b.tiles.map((t) => {
    const d = t.vs_ly ? `<span class="${t.vs_ly.good === true ? "good" : t.vs_ly.good === false ? "bad" : ""}">${esc(t.vs_ly.text)} vs last year</span>` : "";
    const sub = [d, t.sub ? esc(t.sub) : ""].filter(Boolean).join("; ");
    return `<div class="row" title="${esc(t.definition + (t.caveat ? " " + t.caveat : ""))}"><dt>${esc(t.label)}</dt>
      <span class="trend">${t.spark ? spark(t.spark, 88, 26) : ""}</span><dd>${esc(t.value)}</dd>${sub ? `<div class="sub">${sub}</div>` : ""}</div>`;
  }).join("");
}

function renderService(s) {
  $("#tab-service").innerHTML = `
    <div class="block"><h2>Case fill and each fill, by month</h2>
      <p class="note">Cases is the headline, because it is how Kestrel commits to customers. Eaches is how modern trade
      penalises us. Same order lines, two weightings.</p>
      ${lineChart(s.trend.labels, s.trend.series, "pct")}</div>
    <p class="note">Weakest performers in ${esc(s.period)}, with each fill and OTIF for the same rows.</p>
    <div class="grid2">${s.tables.map(block).join("")}${block(s.late_routes)}</div>`;
}

function renderCold(c) {
  $("#tab-cold").innerHTML = `${kpis(c.kpis)}
    <div class="block"><h2>Temperature excursions per 100 chilled deliveries, by month</h2>
    ${lineChart(c.trend.labels, c.trend.series, "per100")}<p class="note">${esc(c.note)}</p></div>
    <div class="grid2">${c.tables.map(block).join("")}</div>`;
}

function renderMoney(m) {
  const fr = m.freight_unavailable ? `<div class="banner">Freight invoices haven't synced yet, because the partner API is unreachable
     or still syncing. The freight panels appear once the sync completes; nothing else on this page depends on it.</div>` : "";
  $("#tab-money").innerHTML = `${fr}${kpis(m.kpis)}<div class="grid2">${m.tables.map(block).join("")}</div>`;
}

function renderPrice(p) {
  if (p.unavailable) {
    $("#tab-price").innerHTML = `<div class="banner">${esc(p.reason || "Competitor prices haven't been scraped yet. Start the BazaarPulse site, or pass --pack, and the scrape runs in the background.")}</div>`;
    return;
  }
  const color = (v) => v == null ? "#fff" : v > 0 ? `rgba(184,50,39,${Math.min(0.55, v * 6)})` : `rgba(141,191,217,${Math.min(0.9, -v * 4)})`;
  const head = `<tr><th>Category</th>${p.cities.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>`;
  const rows = p.grid.map((r) => `<tr><td>${esc(r[0])}</td>${r.slice(1).map((c) => `<td style="background:${color(c.v)}" title="${c.n} in-stock listings">${esc(c.d)}</td>`).join("")}</tr>`).join("");
  $("#tab-price").innerHTML = `${kpis(p.kpis)}
    <div class="block"><h2>Today's gap: median shelf price against our MRP, by city and category</h2>
    <p class="note">In-stock listings matched to a Kestrel SKU. Blue means retailers sell below our MRP, red means above it.
    Scraped ${esc(p.scraped_at)}.</p>
    <div class="scroll"><table class="heat">${head}${rows}</table></div></div>${block(p.deep)}`;
}

function renderTrust(t) {
  const dqRows = t.dq.map((d) => `<tr><td>${esc(d.id)}</td><td>${esc(d.area)}</td><td><span class="sev-tag ${esc(d.severity)}">${esc(d.severity)}</span></td>
    <td>${esc(d.title)}</td><td class="num">${esc(d.count.toLocaleString("en-IN") + (d.denominator ? ` of ${d.denominator.toLocaleString("en-IN")}` : ""))}</td>
    <td class="note">${esc(d.handling)}</td></tr>`).join("");
  const rec = `<div class="scroll"><table class="waterfall">${t.reconciliation.map((r) => `<tr><td>${esc(r.label)}</td><td>${r.lines.toLocaleString("en-IN")}</td></tr>`).join("")}</table></div>`;
  const defs = t.definitions.map((d) => `<tr><td><b>${esc(d.label)}</b></td><td>${esc(d.definition)}${d.caveat ? `<br><span class="note">${esc(d.caveat)}</span>` : ""}</td><td class="note">${esc(d.breakdowns.join(", "))}</td></tr>`).join("");
  const syncs = t.syncs.map((s) => `<tr><td>${esc(s.source)}</td><td>${esc(s.state)}</td><td>${esc(s.last_success_at || "never")}</td><td class="note">${esc(s.message || "")}</td></tr>`).join("");
  $("#tab-trust").innerHTML = `
    <div class="block"><h2>Why our number may differ from yours</h2>
      <p class="note">How the order lines become the population that fill rate is measured on.</p>${rec}
      <p class="note">On time means a delay of ${esc(t.meta.on_time_tolerance_min)} minutes or less. In full means an order case fill of
      ${esc(Math.round(t.meta.in_full_min_fill * 100))}% or more. Near expiry means ${esc(t.meta.near_expiry_days)} days or fewer.
      The financial year starts in month ${esc(t.meta.fy_start_month)}. Source: ${esc(t.meta.source_db)}.</p></div>
    <div class="block"><h2>Data-quality findings, counted on every build</h2>
      <div class="scroll"><table><thead><tr><th>ID</th><th>Area</th><th>Severity</th><th>Finding</th><th class="num">Rows</th><th>How the tower handles it</th></tr></thead><tbody>${dqRows}</tbody></table></div></div>
    <div class="block"><h2>Metric definitions</h2><div class="scroll"><table><thead><tr><th>Metric</th><th>Definition</th><th>Breakdowns</th></tr></thead><tbody>${defs}</tbody></table></div></div>
    <div class="block"><h2>External sources</h2><div class="scroll"><table><thead><tr><th>Source</th><th>State</th><th>Last success</th><th>Detail</th></tr></thead><tbody>${syncs}</tbody></table></div></div>`;
}

function interpSentence(i) {
  if (!i || !Object.keys(i).length) return "";
  const parts = [];
  if (i.metric) parts.push(`<b>${esc(i.metric)}</b>`);
  if (i.breakdown && i.breakdown !== "none") parts.push(`by ${esc(String(i.breakdown).toLowerCase())}`);
  if (i.period) parts.push(`for ${esc(i.period)}`);
  if (i.filters && typeof i.filters === "object") parts.push(`in ${esc(Object.values(i.filters).join(", "))}`);
  if (i["compared with"]) parts.push(`compared with ${esc(i["compared with"])}`);
  if (i.threshold) parts.push(`where ${esc(i.threshold)}`);
  if (i["read as"]) parts.push(esc(i["read as"]));
  return `<p class="interp">I read this as ${parts.join(", ")}.</p>`;
}

function splitSentences(t) {
  // split on sentence ends, not on decimals ("84.7%") or abbreviations inside numbers
  return t.split(/(?<=[.!?])\s+(?=[A-Z0-9₹(])/).map((s) => s.trim()).filter(Boolean);
}

function renderAnswer(r) {
  const el = $("#answer");
  el.hidden = false;
  el.className = "answer " + (r.status || "");
  const sentences = splitSentences(r.answer || "");
  let html = `${interpSentence(r.interpretation)}<p class="lead">${esc(sentences[0] || "")}</p>`;
  if (sentences.length > 1) html += `<ul class="points">${sentences.slice(1).map((s) => `<li>${esc(s)}</li>`).join("")}</ul>`;
  if (r.chart) html += lineChart(r.chart.points.map((p) => p[0]), [{ name: r.interpretation.metric, values: r.chart.points.map((p) => p[1]) }], r.chart.fmt);
  if (r.rows) html += table(r.columns, r.rows);
  const tabs = r.tables || [];
  if (tabs.length) html += `<h3>${esc(tabs[0].title)}</h3>${table(tabs[0].columns, tabs[0].rows)}`;
  if (tabs.length > 1) html += `<details><summary>More breakdowns (${tabs.length - 1})</summary>${tabs.slice(1).map((t) =>
    `<h3>${esc(t.title)}</h3>${table(t.columns, t.rows)}${t.note ? `<p class="note">${esc(t.note)}</p>` : ""}`).join("")}</details>`;
  if (r.status === "unsupported") html += `<p class="note">I can answer questions about ${esc((r.metrics || []).slice(0, 8).join(", ").toLowerCase())}, and more.</p>`;
  if (r.suggestions && r.suggestions.length) html += `<p class="note">${r.status === "unsupported" ? "Try one of these" : "Follow up"}</p>` +
    `<div class="chips">${r.suggestions.map((s) => `<button class="chip" data-ask="${esc(s)}">${esc(s)}</button>`).join("")}</div>`;
  const how = (r.notes && r.notes.length ? `<ul class="notes">${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : "") +
    (r.definition ? `<p>${esc(r.definition)}</p>` : "") + (r.caveat ? `<p>${esc(r.caveat)}</p>` : "");
  if (how) html += `<details><summary>Assumptions and definition</summary>${how}</details>`;
  if (r.sql) html += `<details><summary>The query behind it</summary><pre>${esc(r.sql)}</pre></details>`;
  el.innerHTML = html;
}

async function ask(text) {
  if (!text) return;
  $("#q").value = text;
  const el = $("#answer");
  el.hidden = false;
  el.className = "answer";
  el.innerHTML = `<p class="note">Working on it.</p>`;
  el.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
  try {
    renderAnswer(await getJSON(`/api/ask?q=${encodeURIComponent(text)}&region=${encodeURIComponent(state.region)}`));
  } catch (e) {
    el.innerHTML = `<p class="lead">That question couldn't be answered (${esc(e.message)}). The rest of the page still works; try rephrasing it.</p>`;
  }
}

async function load() {
  try {
    const [d, t] = await Promise.all([getJSON(`/api/dashboard?region=${encodeURIComponent(state.region)}`), getJSON("/api/trust")]);
    renderRegions(d.header); renderBriefing(d.briefing, d.header); renderSources(d.header);
    renderAttention(d.attention); renderBoard(d.board);
    renderService(d.service); renderCold(d.cold_chain); renderMoney(d.money); renderPrice(d.price); renderTrust(t);
    if (d.header.syncs.some((s) => s.state === "running")) setTimeout(load, 15000);  // refresh when a background sync finishes
  } catch (e) {
    $("#scope").textContent = "The briefing couldn't load: " + e.message + ". Check that ct.py is still running.";
  }
}

document.addEventListener("click", (e) => {
  const a = e.target.closest("[data-ask]");
  if (a) { ask(a.getAttribute("data-ask")); return; }
  const r = e.target.closest("[data-region]");
  if (r) {
    state.region = r.dataset.region;
    const u = new URL(location.href);
    state.region ? u.searchParams.set("region", state.region) : u.searchParams.delete("region");
    history.replaceState(null, "", u);
    $("#answer").hidden = true;
    load();
    return;
  }
  const tab = e.target.closest("[data-tab]");
  if (tab) {
    document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b === tab)));
    document.querySelectorAll(".panel").forEach((p) => (p.hidden = p.id !== "tab-" + tab.dataset.tab));
  }
});
$("#askform").addEventListener("submit", (e) => { e.preventDefault(); ask($("#q").value.trim()); });
$("#chips").innerHTML = EXAMPLES.map((q) => `<button class="chip" data-ask="${esc(q)}">${esc(q)}</button>`).join("");
load();
const initialQ = new URLSearchParams(location.search).get("q");
if (initialQ) ask(initialQ);
