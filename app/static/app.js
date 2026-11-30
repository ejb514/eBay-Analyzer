const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (v) => (v == null ? "-" : "$" + Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const fmtDate = (d) => (d ? new Date(d).toLocaleDateString() : "-");
const ratingClass = (r) => "r-" + String(r || "Not").split(" ")[0];
let CONFIG = null;
let lastAnalysis = null;

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), 3500);
}

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `Request failed (${r.status})`);
  return body;
}

// ---------- tabs ----------
document.querySelectorAll(".tab").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("hidden", p.id !== "tab-" + b.dataset.tab));
    if (b.dataset.tab === "watchlist") loadWatches();
    if (b.dataset.tab === "alerts") loadAlerts();
  })
);

// ---------- grade picker ----------
const GRADES = {
  PSA: ["10", "9", "8.5", "8", "7.5", "7", "6.5", "6", "5.5", "5", "4", "3", "2", "1.5", "1", "AUTH"],
  BGS: ["10 Black Label", "10", "9.5", "9", "8.5", "8", "7.5", "7", "6", "5", "AUTH"],
  SGC: ["10", "9.5", "9", "8.5", "8", "7.5", "7", "6", "5", "4", "3", "2", "1", "AUTH"],
  CGC: ["10", "9.5", "9", "8.5", "8", "7.5", "7", "6", "5", "4", "3", "2", "1"],
};
["TAG", "HGA", "ISA", "BCCG"].forEach((g) => (GRADES[g] = ["10", "9.5", "9", "8.5", "8", "7", "6", "5"]));
$("#grader").addEventListener("change", (e) => {
  const sel = $("#grade");
  const opts = GRADES[e.target.value] || [];
  sel.innerHTML = opts.length ? opts.map((g) => `<option>${g}</option>`).join("") : '<option value="">-</option>';
  sel.disabled = !opts.length;
});

$("#image-input").addEventListener("change", (e) => {
  const f = e.target.files[0];
  const img = $("#image-preview");
  if (f) { img.src = URL.createObjectURL(f); img.classList.remove("hidden"); }
  else img.classList.add("hidden");
});

// ---------- analyze ----------
function formToRequest(form) {
  const fd = new FormData(form);
  let grade = fd.get("grade") || "";
  if (grade === "10 Black Label") {
    fd.set("grade", "10");
    fd.set("title", (fd.get("title") || "") + " Black Label");
  }
  if (!fd.get("image") || !fd.get("image").size) fd.delete("image");
  return fd;
}

$("#search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = formToRequest(e.target);
  if (!fd.get("title") && !fd.get("image")) return toast("Add a title, a photo, or both.");
  const status = $("#status");
  status.textContent = "Searching eBay and pulling sold comps...";
  status.classList.remove("hidden");
  $("#results").classList.add("hidden");
  $("#go").disabled = true;
  try {
    lastAnalysis = await api("/api/analyze", { method: "POST", body: fd });
    lastAnalysis._grader = fd.get("grader");
    lastAnalysis._grade = fd.get("grade");
    lastAnalysis._category = fd.get("category");
    renderAnalysis(lastAnalysis);
    status.classList.add("hidden");
  } catch (err) {
    status.textContent = err.message;
  } finally {
    $("#go").disabled = false;
  }
});

function renderAnalysis(a) {
  $("#results").classList.remove("hidden");
  $("#r-grade").textContent = a.grade_key === "RAW" ? "Raw (ungraded)" : a.grade_key;
  $("#r-title").textContent = a.query_title;
  $("#r-identified").textContent = a.identified_from_image ? "Identified from your photo. Add a title to refine the match." : "";
  const s = a.stats;
  const trend = s.trend_pct == null ? "-" : (s.trend_pct > 0 ? "+" : "") + s.trend_pct + "%";
  const stat = (k, v) => `<div class="stat"><div class="v">${v}</div><div class="k">${k}</div></div>`;
  $("#r-stats").innerHTML =
    stat("Market value", money(s.market_value)) +
    stat("Typical range", s.p25 ? `$${Math.round(s.p25)}–$${Math.round(s.p75)}` : "-") +
    stat(`Sales (${CONFIG?.lookback_days || 365} days)`, s.n) +
    stat(`Last 30 days (${s.sales_30d} sold)`, money(s.median_30d)) +
    stat("90-day trend", trend) +
    stat("Confidence", s.confidence);
  renderChart(a);
  $("#r-warnings").innerHTML = a.warnings.map((w) => `<li>${esc(w)}</li>`).join("");

  $("#r-listings-head").textContent = `${a.listings.length} active listing${a.listings.length === 1 ? "" : "s"}, best deals first`;
  $("#r-listings").innerHTML = a.listings.length
    ? a.listings.map(listingHtml).join("")
    : '<div class="card muted">No active listings matched this card and grade.</div>';

  $("#r-comps-head").textContent = `Comparable sales (${a.comps.length})`;
  $("#r-comps").innerHTML = a.comps.length
    ? `<table><tr><th>Sold</th><th>Title</th><th class="num">Total</th></tr>${a.comps.slice(0, 200).map((c) =>
        `<tr><td>${fmtDate(c.sold_at)}</td><td>${c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.title)}</a>` : esc(c.title)}</td><td class="num">${money(c.total)}</td></tr>`).join("")}</table>`
    : '<p class="muted">None yet.</p>';
  const ex = (o) => Object.entries(o).map(([k, v]) => `${esc(k)}: ${v}`).join(" · ") || "nothing";
  $("#r-excluded").innerHTML = `<p><b>Listings:</b> ${ex(a.excluded.listings)}</p><p><b>Sales:</b> ${ex(a.excluded.sales)}</p>`;
}

function listingHtml(l) {
  const d = l.deal;
  const pct = d.pct_vs_market == null ? "" : `${d.pct_vs_market > 0 ? "+" : ""}${d.pct_vs_market}% vs market`;
  const ship = l.shipping == null ? "shipping not shown" : l.shipping === 0 ? "free shipping" : `+${money(l.shipping)} ship`;
  const kind = l.buying_option === "AUCTION" ? "Auction" : l.buying_option === "BEST_OFFER" ? "Buy It Now / Offer" : "Buy It Now";
  return `<div class="listing">
    ${l.image_url ? `<img src="${esc(l.image_url)}" alt="" loading="lazy">` : '<div class="ph"></div>'}
    <div>
      <a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.title)}</a>
      <div class="meta">${kind} · ${money(l.price)} ${ship}${l.seller ? ` · ${esc(l.seller)}${l.seller_feedback_pct ? ` (${l.seller_feedback_pct}%)` : ""}` : ""}</div>
      ${d.notes.length ? `<ul class="notes">${d.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
    </div>
    <div class="price">
      <div class="big">${money(l.total)}</div>
      <span class="pill ${ratingClass(d.rating)}">${esc(d.rating)}</span>
      <div class="small muted">${pct}${d.percentile != null ? `<br>${d.percentile <= 50 ? `below ${100 - d.percentile}%` : `above ${d.percentile}%`} of past sales` : ""}</div>
    </div>
  </div>`;
}

function renderChart(a) {
  const el = $("#chart");
  const pts = a.comps.filter((c) => c.sold_at).map((c) => ({ t: new Date(c.sold_at).getTime(), v: c.total }));
  if (pts.length < 2) { el.innerHTML = ""; return; }
  const W = 900, H = 220, P = { l: 56, r: 12, t: 12, b: 26 };
  const tMin = Math.min(...pts.map((p) => p.t)), tMax = Date.now();
  const vals = pts.map((p) => p.v).concat(a.listings.map((l) => l.total));
  const vMax = Math.max(...vals) * 1.08, vMin = 0;
  const x = (t) => P.l + ((t - tMin) / (tMax - tMin || 1)) * (W - P.l - P.r);
  const y = (v) => H - P.b - ((v - vMin) / (vMax - vMin || 1)) * (H - P.t - P.b);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => vMin + f * (vMax - vMin));
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Sold prices over time">`;
  ticks.forEach((v) => {
    svg += `<line x1="${P.l}" x2="${W - P.r}" y1="${y(v)}" y2="${y(v)}" stroke="var(--border)"/>`;
    svg += `<text x="${P.l - 6}" y="${y(v) + 4}" text-anchor="end">$${Math.round(v)}</text>`;
  });
  [tMin, (tMin + tMax) / 2, tMax].forEach((t, i) =>
    (svg += `<text x="${x(t)}" y="${H - 6}" text-anchor="${["start", "middle", "end"][i]}">${new Date(t).toLocaleDateString(undefined, { month: "short", year: "2-digit" })}</text>`));
  pts.forEach((p) => (svg += `<circle cx="${x(p.t)}" cy="${y(p.v)}" r="3.5" fill="var(--accent)" fill-opacity=".55"><title>${money(p.v)} on ${new Date(p.t).toLocaleDateString()}</title></circle>`));
  if (a.stats.market_value) {
    const my = y(a.stats.market_value);
    svg += `<line x1="${P.l}" x2="${W - P.r}" y1="${my}" y2="${my}" stroke="var(--text)" stroke-dasharray="5 4"/>`;
    svg += `<text x="${W - P.r}" y="${my - 5}" text-anchor="end" style="fill:var(--text)">market ${money(a.stats.market_value)}</text>`;
  }
  el.innerHTML = svg + "</svg>";
}

$("#watch-btn").addEventListener("click", async () => {
  if (!lastAnalysis) return;
  const a = lastAnalysis;
  const [grader, grade] = a.grade_key === "RAW" ? ["RAW", null] : [a.grade_key.split(" ")[0], a.grade_key.split(" ")[1]];
  try {
    await api("/api/watches", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: a.query_title, grader, grade, category: a._category || "any" }),
    });
    toast("Saved. You'll get an alert here when a new matching listing appears.");
  } catch (err) { toast(err.message); }
});

// ---------- watchlist ----------
async function loadWatches() {
  const ws = await api("/api/watches");
  const ratings = CONFIG?.ratings || [];
  $("#watches").innerHTML = ws.length ? ws.map((w) => `
    <div class="watch" data-id="${w.id}">
      <div>
        <b>${esc(w.title)}</b> <span class="muted small">${w.grader ? esc(w.grader + " " + w.grade) : "Raw"}</span>
        <div class="small muted">Last checked ${w.last_checked ? new Date(w.last_checked).toLocaleString() : "never"}${w.unread ? ` · ${w.unread} unread alert(s)` : ""}${w.last_error ? ` · error: ${esc(w.last_error)}` : ""}</div>
      </div>
      <div class="controls">
        <input type="number" step="0.01" min="0" placeholder="Max price" value="${w.max_price ?? ""}" data-f="max_price">
        <select data-f="min_rating"><option value="">Any rating</option>${ratings.slice(0, 4).map((r) => `<option ${w.min_rating === r ? "selected" : ""}>${r}</option>`).join("")}</select>
        <button class="secondary" data-act="toggle">${w.active ? "Pause" : "Resume"}</button>
        <button class="secondary" data-act="delete">Remove</button>
      </div>
    </div>`).join("") : '<p class="muted">Nothing saved yet. Run a search and press "Watch this card".</p>';
}

$("#watches").addEventListener("change", async (e) => {
  const row = e.target.closest(".watch");
  if (!row || !e.target.dataset.f) return;
  const f = e.target.dataset.f;
  const value = f === "max_price" ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value || null;
  await api(`/api/watches/${row.dataset.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ [f]: value }) });
  toast("Saved.");
});

$("#watches").addEventListener("click", async (e) => {
  const act = e.target.dataset.act;
  const row = e.target.closest(".watch");
  if (!act || !row) return;
  if (act === "delete") await api(`/api/watches/${row.dataset.id}`, { method: "DELETE" });
  if (act === "toggle") await api(`/api/watches/${row.dataset.id}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ active: e.target.textContent.trim() === "Resume" }),
  });
  loadWatches();
});

$("#check-now").addEventListener("click", async (e) => {
  e.target.disabled = true;
  try {
    const r = await api("/api/watches/check", { method: "POST" });
    toast(r.new_notifications ? `${r.new_notifications} new listing(s) found.` : "No new listings yet.");
    refreshBadge(); loadWatches();
  } catch (err) { toast(err.message); } finally { e.target.disabled = false; }
});

$("#csv-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const r = await api("/api/sales/import", { method: "POST", body: new FormData(e.target) });
    $("#csv-result").textContent = `Read ${r.parsed} sales, added ${r.added} new.`;
  } catch (err) { $("#csv-result").textContent = err.message; }
});

// ---------- alerts ----------
async function loadAlerts() {
  const { items } = await api("/api/notifications");
  $("#alerts").innerHTML = items.length ? items.map((n) => {
    const p = n.payload, d = p.deal || {};
    return `<div class="alert ${n.read ? "" : "unread"}">
      <div class="row space">
        <div><span class="pill ${ratingClass(d.rating)}">${esc(d.rating)}</span>
          <b>${money(p.total)}</b> <span class="muted small">market ${money(p.market_value)} · ${esc(p.grade_key)}</span></div>
        <span class="small muted">${new Date(n.created_at).toLocaleString()}</span>
      </div>
      <a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.title)}</a>
      <div class="small muted">Saved search: ${esc(n.watch_title || "")}</div>
    </div>`;
  }).join("") : '<p class="muted">No alerts yet. New listings on your saved searches will appear here.</p>';
  const unreadIds = items.filter((n) => !n.read).map((n) => n.id);
  if (unreadIds.length) {
    await api("/api/notifications/read", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids: unreadIds }) });
    refreshBadge();
  }
}

$("#mark-all").addEventListener("click", async () => {
  await api("/api/notifications/read", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}) });
  refreshBadge(); loadAlerts();
});

let lastUnread = 0;
async function refreshBadge() {
  try {
    const { unread } = await api("/api/notifications?unread_only=true");
    const b = $("#badge");
    b.textContent = unread;
    b.classList.toggle("hidden", !unread);
    if (unread > lastUnread) toast(`${unread - lastUnread} new listing alert(s)`);
    lastUnread = unread;
    document.title = unread ? `(${unread}) Card Deal Analyzer` : "Card Deal Analyzer";
  } catch (_) {}
}

(async function init() {
  CONFIG = await api("/api/config");
  $("#interval").textContent = CONFIG.watch_interval_minutes;
  if (CONFIG.active_provider === "mock" || CONFIG.sold_provider === "mock") {
    const b = $("#mode-banner");
    b.textContent = "Demo mode: showing generated sample data. Add your eBay keys in .env to search real listings.";
    b.classList.remove("hidden");
  }
  const { unread } = await api("/api/notifications?unread_only=true");
  lastUnread = unread;
  refreshBadge();
  setInterval(refreshBadge, 60000);
})();
