/* Bot dashboard front end. Plain JS, no build step. Only reads /api/*. */
"use strict";

const TZ = "Asia/Karachi";
const REFRESH_MS = 30000;
// 2026-12-26 (user): BTC bot page removed; Agents, Multi sehat, Situation and Emails
// are one "System health" page now
const TABS = [
  ["multi", "Multi-coin"], ["picks", "Picks bot"], ["system", "System health"], ["research", "Research"],
  ["charts", "Charts"], ["trades", "Trades"], ["market", "Market"], ["decisions", "Decisions"],
  ["learning", "Seekhna"], ["settings", "Settings"],
];
const state = { tab: "multi", period: "day", range: "7d", emailFilter: "all", emailSearch: "", decisionsOnlyChanges: false, charts: {},
  mBucket: "total", mPeriod: "all", researchStyle: "swing" };
let refreshTimer = null;

// ---------- helpers ----------
const $ = (sel) => document.querySelector(sel);
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function num(v, d = 2) {
  if (v === null || v === undefined || isNaN(v)) return "–";
  return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
}
function usd(v, d = 2) { return v === null || v === undefined ? "–" : `$${num(v, d)}`; }
function signedUsd(v) {
  if (v === null || v === undefined || isNaN(v)) return "–";
  return `${v >= 0 ? "+" : "−"}$${num(Math.abs(v))}`;
}
function pct(v, d = 2) {
  if (v === null || v === undefined || isNaN(v)) return "–";
  return `${v >= 0 ? "+" : "−"}${num(Math.abs(v), d)}%`;
}
function cls(v) { return v > 0 ? "pos" : v < 0 ? "neg" : ""; }
function when(iso) {
  if (!iso) return "–";
  return new Date(iso).toLocaleString("en-GB", { timeZone: TZ, day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false });
}
function ago(iso) {
  if (!iso) return "kabhi nahi";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 90) return `${Math.round(s)} sec pehle`;
  if (s < 5400) return `${Math.round(s / 60)} min pehle`;
  if (s < 172800) return `${Math.round(s / 3600)} ghante pehle`;
  return `${Math.round(s / 86400)} din pehle`;
}
function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function pill(status, text) { return `<span class="pill ${esc(status)}">${esc(text ?? status)}</span>`; }

async function api(path, opts) {
  const res = await fetch(path, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...opts });
  if (res.status === 401 && !path.endsWith("/login")) { showLogin(); throw new Error("login"); }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
  return body;
}

// ---------- login ----------
function showLogin() {
  clearInterval(refreshTimer);
  $("#app").classList.add("hidden");
  $("#login").classList.remove("hidden");
  setTimeout(() => $("#user").focus(), 50);
}
function showApp() {
  $("#login").classList.add("hidden");
  $("#app").classList.remove("hidden");
  renderTabs();
  load();
  clearInterval(refreshTimer);
  refreshTimer = setInterval(() => { if (!document.hidden) load(true); }, REFRESH_MS);
}
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#login-error").textContent = "";
  try {
    await api("/api/login", { method: "POST", body: JSON.stringify({ user: $("#user").value, password: $("#password").value }) });
    $("#password").value = "";
    showApp();
  } catch (err) {
    $("#login-error").textContent = err.message;
  }
});
$("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }).catch(() => {}); showLogin(); });
$("#refresh").addEventListener("click", () => load());
document.addEventListener("visibilitychange", () => { if (!document.hidden && !$("#app").classList.contains("hidden")) load(true); });

// ---------- tabs ----------
function renderTabs() {
  $("#tabs").innerHTML = TABS.map(([id, label]) => `<button class="tab ${id === state.tab ? "active" : ""}" data-tab="${id}">${label}</button>`).join("");
}
$("#tabs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-tab]");
  if (!b) return;
  state.tab = b.dataset.tab;
  try { localStorage.setItem("tab", state.tab); } catch (_) {}
  history.replaceState(null, "", `#${state.tab}`);
  renderTabs();
  window.scrollTo(0, 0);
  load();
});

async function load(quiet) {
  const view = $("#view");
  if (!quiet) { destroyCharts(); view.innerHTML = `<div class="empty">Loading…</div>`; }
  try {
    const page = PAGES[state.tab] || PAGES.home;
    const html = await page();
    if (quiet) destroyCharts();
    view.innerHTML = html.html;
    if (html.after) html.after();
    $("#updated").textContent = "Updated " + new Date().toLocaleTimeString("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  } catch (err) {
    if (err.message !== "login") view.innerHTML = `<div class="card"><b>Data load nahi hua:</b> ${esc(err.message)}</div>`;
  }
}

function setMode(mode) {
  if (!mode) return;
  const b = $("#mode-badge");
  b.textContent = mode.label;
  b.className = `mode-badge ${mode.mode}`;
  b.title = mode.note;
}

// ---------- charts ----------
function destroyCharts() { Object.values(state.charts).forEach((c) => c.destroy()); state.charts = {}; }
function baseOptions(yFormat) {
  const grid = cssVar("--grid"), text = cssVar("--text-2");
  return {
    responsive: true, maintainAspectRatio: false, animation: false,
    interaction: { mode: "index", intersect: false },
    plugins: { legend: { display: false }, tooltip: { backgroundColor: cssVar("--surface"), titleColor: cssVar("--text"), bodyColor: cssVar("--text"), borderColor: cssVar("--border"), borderWidth: 1, padding: 10 } },
    scales: {
      x: { grid: { display: false }, ticks: { color: text, maxRotation: 0, autoSkipPadding: 16 }, border: { color: grid } },
      y: { grid: { color: grid }, ticks: { color: text, callback: yFormat }, border: { display: false } },
    },
  };
}
function timeTicks(range) {
  return (v) => {
    const d = new Date(v);
    const o = range === "24h" ? { hour: "2-digit", minute: "2-digit", hour12: false } : { day: "2-digit", month: "short" };
    return d.toLocaleString("en-GB", { timeZone: TZ, ...o });
  };
}
function equityChart(id, points, small) {
  const el = document.getElementById(id);
  if (!el || !points.length) return;
  const opts = baseOptions((v) => `$${num(v, 0)}`);
  opts.scales.x = { type: "linear", grid: { display: false }, ticks: { color: cssVar("--text-2"), maxRotation: 0, maxTicksLimit: small ? 4 : 7, callback: timeTicks("7d") }, border: { color: cssVar("--grid") } };
  opts.plugins.tooltip.callbacks = { title: (it) => when(new Date(it[0].parsed.x).toISOString()), label: (it) => ` Balance: ${usd(it.parsed.y)}` };
  state.charts[id] = new Chart(el, {
    type: "line",
    data: { datasets: [{ data: points.map((p) => ({ x: new Date(p.t).getTime(), y: p.balance })), borderColor: cssVar("--series-1"), borderWidth: 2, pointRadius: points.length < 30 ? 3 : 0, pointHoverRadius: 5, stepped: "before", fill: false }] },
    options: opts,
  });
}

// ---------- pages ----------
const PAGES = {};

PAGES.home = async () => {
  const s = await api("/api/summary");
  setMode(s.mode);
  const p = s.position;
  const ld = s.last_decision;
  const agentRows = s.agents.map((a) => `
    <div class="row"><div class="main"><div class="title">${esc(a.agent)}</div><div class="meta">${esc(a.doing)}</div></div>
    <div class="side">${pill(a.status)}<div class="meta">${esc(ago(a.last_run))}</div></div></div>`).join("");
  let posHtml;
  if (p.open) {
    const lo = Math.min(p.stop_price, p.current_price ?? p.entry_price) * 0.997;
    const hi = Math.max(p.entry_price * 1.01, p.current_price ?? p.entry_price) * 1.003;
    const at = (v) => `${((v - lo) / (hi - lo)) * 100}%`;
    posHtml = `
      <div class="kv">
        <div>Entry price</div><div>${usd(p.entry_price)}</div>
        <div>Current price</div><div>${usd(p.current_price)} <span class="${cls(p.move_percent)}">(${pct(p.move_percent)})</span></div>
        <div>Stop-loss</div><div>${usd(p.stop_price)} (−${num(p.stop_percent, 1)}%)</div>
        <div>Stop tak faasla</div><div>${pct(p.distance_to_stop_percent)}</div>
        <div>Amount</div><div>${num(p.quantity, 6)} (${usd(p.value_at_entry)})</div>
        <div>Abhi ka P/L (fees ke baad)</div><div class="${cls(p.unrealized_pnl)}">${signedUsd(p.unrealized_pnl)}</div>
        <div>Kab khuli</div><div>${when(p.entry_time)}</div>
      </div>
      <div class="posbar">
        <div class="mark" style="left:${at(p.stop_price)};background:var(--bad-mark)"><span>Stop</span></div>
        <div class="mark top" style="left:${at(p.entry_price)};background:var(--muted)"><span>Entry</span></div>
        ${p.current_price ? `<div class="mark" style="left:${at(p.current_price)};background:var(--series-1)"><span>Ab</span></div>` : ""}
      </div>`;
  } else {
    posHtml = `<div class="notice">Koi position khuli nahi. ${p.wait_for_flat ? "Stop-loss ke baad bot signal ke flat hone ka intezar kar raha hai." : "Bot buy signal ka intezar kar raha hai."}</div>`;
  }
  const st = s.stats;
  return {
    html: `
    <div class="grid">
      <div class="card span-12 notice" style="border:0">${esc(s.mode.note)} Starting balance ${usd(s.starting_balance, 0)}.</div>
      <div class="card stat span-3"><div class="label">Kitne lagaye</div><div class="value">${usd(s.starting_balance, 0)}</div><div class="delta sub">Paper balance</div></div>
      <div class="card stat span-3"><div class="label">Ab kitne hain</div><div class="value">${usd(s.equity)}</div><div class="delta sub">Khuli position samet</div></div>
      <div class="card stat span-3"><div class="label">Kul profit / loss</div><div class="value ${cls(s.total_pnl)}">${signedUsd(s.total_pnl)}</div><div class="delta ${cls(s.total_pnl)}">${pct(s.total_pnl_percent)}</div></div>
      <div class="card stat span-3"><div class="label">${esc(s.symbol)} price</div><div class="value">${usd(s.price, 0)}</div><div class="delta ${cls(s.change_24h)}">${pct(s.change_24h)} (24h)</div></div>
      <div class="card stat span-4 tri"><div class="label">Aaj</div><div class="value ${cls(s.periods.today)}">${signedUsd(s.periods.today)}</div></div>
      <div class="card stat span-4 tri"><div class="label">Is hafte</div><div class="value ${cls(s.periods.week)}">${signedUsd(s.periods.week)}</div></div>
      <div class="card stat span-4 tri"><div class="label">Is mahine</div><div class="value ${cls(s.periods.month)}">${signedUsd(s.periods.month)}</div></div>
      <div class="card span-6"><h2>Khuli position</h2>${posHtml}</div>
      <div class="card span-6"><h2>Agents</h2><div class="list">${agentRows}</div></div>
      <div class="card span-6"><h2>Aakhri faisla</h2>${ld ? `
        <div class="title">${ld.position === 1 ? "LONG: buy / hold" : "FLAT: bahar raho"} ${ld.anomaly ? pill("bad", "Alert") : ""}</div>
        <div class="sub">${esc(when(ld.time))} · price ${usd(ld.price, 0)}</div><p>${esc(ld.reason)}</p>` : `<div class="empty">Abhi koi faisla record nahi hua.</div>`}</div>
      <div class="card span-6"><h2>Trades ka khulasa</h2>
        <div class="kv">
          <div>Band trades</div><div>${st.trades} (${st.wins} profit, ${st.losses} loss)</div>
          <div>Win rate</div><div>${st.win_rate === null ? "–" : num(st.win_rate, 0) + "%"}</div>
          <div>Fees ab tak</div><div>${usd(st.fees_total)}</div>
          <div>Sab se bara girao</div><div class="neg">${pct(s.max_drawdown_percent)}</div>
        </div></div>
    </div>`,
  };
};

PAGES.charts = async () => {
  const c = await api(`/api/charts?period=${state.period}&range=${state.range}`);
  const seg = (name, cur, items) => `<div class="seg" data-seg="${name}">${items.map(([v, l]) => `<button data-v="${v}" class="${v === cur ? "active" : ""}">${l}</button>`).join("")}</div>`;
  const pnlTotal = c.pnl.reduce((a, b) => a + b.pnl, 0);
  const rows = c.pnl.filter((b) => b.trades).slice().reverse().map((b) => `<tr><td>${esc(b.label)}</td><td class="${cls(b.pnl)}">${signedUsd(b.pnl)}</td><td>${b.trades}</td></tr>`).join("");
  return {
    html: `
    <div class="grid">
      <div class="card span-12">
        <div class="card-head"><h2>Profit / loss</h2>${seg("period", state.period, [["day", "Din"], ["week", "Hafta"], ["month", "Mahina"]])}</div>
        <div class="sub">Band hui trades ka asal profit/loss (fees ke baad). Is dauran kul: <b class="${cls(pnlTotal)}">${signedUsd(pnlTotal)}</b></div>
        <div class="legend" style="margin:6px 0"><span style="--c:var(--good-mark)">Profit</span><span style="--c:var(--bad-mark)">Loss</span></div>
        <div class="chart-box"><canvas id="pnl-chart" aria-label="Profit and loss per ${esc(state.period)}"></canvas></div>
        <details style="margin-top:8px"><summary>Table dekhein</summary><div class="table-wrap"><table><tr><th>Period</th><th>P/L</th><th>Trades</th></tr>${rows || `<tr><td colspan="3" class="empty">Abhi koi band trade nahi.</td></tr>`}</table></div></details>
      </div>
      <div class="card span-6">
        <div class="card-head"><h2>Balance</h2><span class="sub">Sab se bara girao: <b class="neg">${pct(c.max_drawdown_percent)}</b></span></div>
        <div class="chart-box"><canvas id="equity-chart" aria-label="Balance over time"></canvas></div>
      </div>
      <div class="card span-6">
        <div class="card-head"><h2>Price aur trades</h2>${seg("range", state.range, [["24h", "24h"], ["7d", "7 din"], ["30d", "30 din"]])}</div>
        <div class="legend" style="margin-bottom:6px"><span style="--c:var(--series-1)">Price</span><span style="--c:var(--good-mark)">▲ Buy</span><span style="--c:var(--bad-mark)">▼ Sell</span>${c.position.open ? `<span style="--c:var(--bad-mark)">– – Stop-loss</span>` : ""}</div>
        <div class="chart-box"><canvas id="price-chart" aria-label="Price with buy and sell markers"></canvas></div>
      </div>
    </div>`,
    after: () => {
      document.querySelectorAll("[data-seg] button").forEach((b) => b.addEventListener("click", () => {
        state[b.parentElement.dataset.seg] = b.dataset.v; load();
      }));
      // P/L bars
      const good = cssVar("--good-mark"), bad = cssVar("--bad-mark");
      const o = baseOptions((v) => `$${num(v, Math.abs(v) < 20 ? 2 : 0)}`);
      o.plugins.tooltip.callbacks = { label: (it) => ` ${signedUsd(it.parsed.y)} · ${c.pnl[it.dataIndex].trades} trade` };
      state.charts.pnl = new Chart($("#pnl-chart"), {
        type: "bar",
        data: { labels: c.pnl.map((b) => state.period === "month" ? b.label : b.label.slice(5)), datasets: [{ data: c.pnl.map((b) => b.pnl), backgroundColor: c.pnl.map((b) => (b.pnl >= 0 ? good : bad)), borderRadius: 4, borderSkipped: false, maxBarThickness: 28 }] },
        options: o,
      });
      equityChart("equity-chart", c.equity);
      // price + markers
      const po = baseOptions((v) => `$${num(v, 0)}`);
      po.scales.x = { type: "linear", grid: { display: false }, ticks: { color: cssVar("--text-2"), maxRotation: 0, maxTicksLimit: 6, callback: timeTicks(state.range) }, border: { color: cssVar("--grid") } };
      po.interaction = { mode: "nearest", intersect: false, axis: "x" };
      po.plugins.tooltip.callbacks = { title: (it) => when(new Date(it[0].parsed.x).toISOString()), label: (it) => ` ${it.dataset.label}: ${usd(it.parsed.y)}` };
      const xs = c.prices.map((p) => new Date(p.t).getTime());
      const ds = [{ label: "Price", data: c.prices.map((p, i) => ({ x: xs[i], y: p.price })), borderColor: cssVar("--series-1"), borderWidth: 2, pointRadius: 0, pointHoverRadius: 4 }];
      const buys = c.markers.filter((m) => m.side === "buy"), sells = c.markers.filter((m) => m.side === "sell");
      if (buys.length) ds.push({ label: "Buy", type: "scatter", data: buys.map((m) => ({ x: new Date(m.t).getTime(), y: m.price })), pointStyle: "triangle", pointRadius: 8, backgroundColor: good, borderColor: cssVar("--surface"), borderWidth: 2 });
      if (sells.length) ds.push({ label: "Sell", type: "scatter", data: sells.map((m) => ({ x: new Date(m.t).getTime(), y: m.price })), pointStyle: "triangle", rotation: 180, pointRadius: 8, backgroundColor: bad, borderColor: cssVar("--surface"), borderWidth: 2 });
      if (c.position.open && xs.length) ds.push({ label: "Stop-loss", data: [{ x: xs[0], y: c.position.stop_price }, { x: xs[xs.length - 1], y: c.position.stop_price }], borderColor: bad, borderDash: [6, 4], borderWidth: 1.5, pointRadius: 0 });
      state.charts.price = new Chart($("#price-chart"), { type: "line", data: { datasets: ds }, options: po });
    },
  };
};

PAGES.trades = async () => {
  const d = await api("/api/trades");
  const st = d.stats;
  const rows = d.trades.map((t) => `
    <div class="row"><div class="main">
      <div class="title">${t.net_pnl > 0 ? "Profit" : "Loss"} · ${esc(t.exit_type)}</div>
      <div class="meta">${when(t.entry_time)} → ${when(t.exit_time)} · ${t.held_hours ?? "–"} ghante · entry ${usd(t.entry_price, 0)} → exit ${usd(t.exit_price, 0)} · fees ${usd(t.fees)}</div>
      ${t.exit_reason ? `<div class="meta">Wajah: ${esc(t.exit_reason)}</div>` : ""}
      ${t.lesson ? `<div class="lesson" style="margin-top:6px"><b>Kyun hua:</b> ${esc(t.lesson.reason)}<br><b>Sabaq:</b> ${esc(t.lesson.lesson)}</div>` : (t.net_pnl < 0 ? `<div class="meta">AI analysis abhi baqi hai (Seekhna tab).</div>` : "")}
    </div><div class="side"><div class="${cls(t.net_pnl)}"><b>${signedUsd(t.net_pnl)}</b></div><div class="meta ${cls(t.pnl_percent)}">${pct(t.pnl_percent)}</div></div></div>`).join("");
  return {
    html: `
    <div class="grid">
      <div class="card stat span-3"><div class="label">Band trades</div><div class="value">${st.trades}</div><div class="delta sub">${st.wins} profit · ${st.losses} loss</div></div>
      <div class="card stat span-3"><div class="label">Win rate</div><div class="value">${st.win_rate === null ? "–" : num(st.win_rate, 0) + "%"}</div><div class="delta sub">Stop-loss lage: ${st.stop_outs}</div></div>
      <div class="card stat span-3"><div class="label">Average profit / loss</div><div class="value" style="font-size:20px"><span class="pos">${signedUsd(st.avg_win)}</span> / <span class="neg">${signedUsd(st.avg_loss)}</span></div><div class="delta sub">Profit factor: ${st.profit_factor === null ? "–" : num(st.profit_factor)}</div></div>
      <div class="card stat span-3"><div class="label">Fees ab tak</div><div class="value">${usd(st.fees_total)}</div><div class="delta sub">Sab se bara loss: ${signedUsd(st.biggest_loss)}</div></div>
      <div class="card span-12"><h2>Har trade</h2><div class="list">${rows || `<div class="empty">Abhi koi trade band nahi hui. Pehli trade tab hogi jab trend upar jaye.</div>`}</div></div>
    </div>`,
  };
};

PAGES.agents = async () => {
  const d = await api("/api/agents");
  const cards = d.agents.map((a) => `
    <div class="card span-6">
      <div class="card-head"><h3>${esc(a.agent)}</h3>${pill(a.status)}</div>
      <div class="sub">${esc(a.role)}</div>
      <p><b>Abhi:</b> ${esc(a.doing)}</p>
      <div class="kv">
        <div>Aakhri run</div><div>${when(a.last_run)} (${esc(ago(a.last_run))})</div>
        <div>Har kitni der baad</div><div>${Math.round(a.interval_seconds / 60) || "<1"} min</div>
        <div>Chal raha hai since</div><div>${when(a.started_at)}</div>
        <div>Runs / errors</div><div>${a.runs ?? "–"} / ${a.errors ?? "–"}</div>
        <div>Restarts</div><div>${a.restarts ?? "–"}</div>
      </div>
      ${a.last_error ? `<details style="margin-top:8px"><summary>Aakhri error (${esc(when(a.last_error_time))})</summary><pre style="white-space:pre-wrap;font-size:12.5px">${esc(a.last_error)}</pre></details>` : ""}
    </div>`).join("");
  return {
    html: `<div class="grid">
      <div class="card span-12 notice" style="border:0"><b>Active</b> = theek chal raha · <b>Error</b> = chal raha magar ghalti aa rahi · <b>Stopped</b> = ruk gaya (server par check karein) · <b>Pending</b> = abhi pehli baar chala nahi</div>
      ${cards}</div>`,
  };
};

PAGES.market = async () => {
  const m = await api("/api/market");
  const l = m.latest || {};
  const flag = m.anomaly_flag && Date.now() / 1000 - m.anomaly_flag.timestamp < 3600 ? m.anomaly_flag : null;
  const news = m.news.map((n) => `<div class="row"><div class="main"><div class="title">${n.link ? `<a href="${esc(n.link)}" target="_blank" rel="noopener noreferrer">${esc(n.title)}</a>` : esc(n.title)}</div><div class="meta">${esc(n.source)} · ${esc(ago(n.time))}</div></div></div>`).join("");
  const alerts = m.anomalies.map((a) => `<div class="row"><div class="main"><div class="title">${esc(a.reason)} ${a.forced_flat ? pill("bad", "bot flat kiya") : pill("warn", "sirf email")}</div><div class="meta">${esc(when(a.time))}</div><div class="meta" style="white-space:pre-wrap">${esc(a.details)}</div></div></div>`).join("");
  return {
    html: `<div class="grid">
      ${flag ? `<div class="card span-12" style="border-color:var(--bad-mark)"><b>Khatre ka alert active:</b> ${esc(flag.reason)}. Bot is waqt koi buy nahi karega.</div>` : ""}
      <div class="card stat span-3"><div class="label">${esc(m.symbol)}</div><div class="value">${usd(l.price, 0)}</div><div class="delta sub">${esc(ago(l.t))}</div></div>
      <div class="card stat span-3"><div class="label">24h high</div><div class="value">${usd(l.high, 0)}</div></div>
      <div class="card stat span-3"><div class="label">24h low</div><div class="value">${usd(l.low, 0)}</div></div>
      <div class="card stat span-3"><div class="label">24h volume</div><div class="value">${l.volume ? "$" + num(l.volume / 1e6, 0) + "M" : "–"}</div></div>
      <div class="card span-8"><h2>Latest news</h2><div class="list">${news || `<div class="empty">Abhi koi news nahi.</div>`}</div></div>
      <div class="card span-4"><h2>Khatre ke alerts</h2><div class="list">${alerts || `<div class="empty">Koi alert nahi aaya.</div>`}</div></div>
    </div>`,
  };
};

PAGES.decisions = async () => {
  const d = await api("/api/decisions");
  const list = state.decisionsOnlyChanges ? d.decisions.filter((x) => x.changed) : d.decisions;
  const rows = list.slice(0, 200).map((x) => `
    <div class="row"><div class="main">
      <div class="title">${x.position === 1 ? "LONG" : "FLAT"} ${x.changed ? pill("info", "badla") : ""} ${x.anomaly ? pill("bad", "alert") : ""}</div>
      <div class="meta">${esc(when(x.time))} · price ${usd(x.price, 0)} · ${x.headline_count ?? 0} headlines dekhi</div>
      <div style="font-size:14px">${esc(x.reason)}</div>
    </div></div>`).join("");
  return {
    html: `<div class="card">
      <div class="card-head"><h2>Agent ke faislay</h2>
        <div class="seg" id="dec-seg"><button data-v="0" class="${state.decisionsOnlyChanges ? "" : "active"}">Sab</button><button data-v="1" class="${state.decisionsOnlyChanges ? "active" : ""}">Sirf badlav</button></div></div>
      <div class="sub" style="margin-bottom:6px">Decision agent har 5 minute baad faisla karta hai. LONG = buy/hold, FLAT = bahar raho.</div>
      <div class="list">${rows || `<div class="empty">Koi faisla nahi mila.</div>`}</div></div>`,
    after: () => $("#dec-seg").addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      state.decisionsOnlyChanges = b.dataset.v === "1"; load();
    }),
  };
};

PAGES.learning = async () => {
  const d = await api("/api/learning");
  const s = d.status || {};
  const statusText = !d.key_set ? "Band: GEMINI_API_KEY set nahi" : (s.note || "Chal raha hai");
  const report = d.reports[0];
  const ruleText = (r) => (r ? `${esc(r.name)} = ${esc(r.value)}` : "");
  const bt = (b) => {
    if (!b) return "";
    if (b.error) return `<div class="meta">Backtest nahi ho saka: ${esc(b.error)}</div>`;
    const v = b.verdict === "better" ? pill("good", "Backtest: behtar") : b.verdict === "worse" ? pill("bad", "Backtest: bura") : pill("warn", "Backtest: farq nahi");
    return `<div style="margin-top:6px">${v}
      <div class="table-wrap"><table><tr><th></th><th>Abhi ka rule</th><th>Naya rule</th></tr>
      <tr><td>Return (2023 se ab)</td><td>${pct(b.base?.oos_return)}</td><td>${pct(b.new?.oos_return)}</td></tr>
      <tr><td>Sab se bara girao</td><td>${pct(b.base?.oos_max_dd)}</td><td>${pct(b.new?.oos_max_dd)}</td></tr>
      <tr><td>Return (2017 se ab)</td><td>${pct(b.base?.full_return)}</td><td>${pct(b.new?.full_return)}</td></tr>
      <tr><td>Trades</td><td>${b.base?.oos_trades ?? "–"}</td><td>${b.new?.oos_trades ?? "–"}</td></tr></table></div></div>`;
  };
  const lessons = d.lessons.map((l) => `
    <div class="row"><div class="main lesson">
      <div class="title">${esc(l.title || l.category || "Sabaq")}</div>
      <div class="meta"><span class="tag">${esc(l.source === "backtest" ? "Purana backtest" : l.source === "market" ? "Market report" : "Live trade")}</span>${esc(when(l.time))}${l.loss_usdt ? ` · loss ${signedUsd(l.loss_usdt)}` : ""}${l.market_type ? ` · market: ${esc(l.market_type)}` : ""}</div>
      ${l.reason ? `<p style="margin:6px 0"><b>Kyun hua:</b> ${esc(l.reason)}</p>` : ""}
      ${l.lesson ? `<p style="margin:6px 0"><b>Sabaq:</b> ${esc(l.lesson)}</p>` : ""}
      ${l.suggested_rule ? `<p style="margin:6px 0"><b>Mashwara:</b> ${ruleText(l.suggested_rule)} ${l.suggested_rule.why ? "· " + esc(l.suggested_rule.why) : ""}</p>${bt(l.backtest)}<div class="meta" style="margin-top:6px">Status: ${esc(l.status === "approved" ? "Approved" : "Aapki approval ka intezar (Approve button agle hisse mein)")}</div>` : ""}
    </div></div>`).join("");
  return {
    html: `<div class="grid">
      <div class="card span-12 notice" style="border:0">Seekhne wala system har loss aur roz ki market ko Gemini AI se parhta hai, sabaq likhta hai, aur naya rule suggest kare to pehle purane data par test karta hai. <b>Bot apne rules khud nahi badalta</b>: koi bhi rule aapki approval ke baad hi lagega.</div>
      <div class="card stat span-4"><div class="label">Status</div><div class="value" style="font-size:18px">${esc(statusText)}</div><div class="delta sub">Aaj Gemini calls: ${s.calls_today ?? 0} / ${s.max_calls ?? "–"}</div></div>
      <div class="card stat span-4"><div class="label">Sabaq ab tak</div><div class="value">${d.lessons.length}</div></div>
      <div class="card stat span-4"><div class="label">Aakhri run</div><div class="value" style="font-size:18px">${esc(ago(s.last_run))}</div><div class="delta sub">${s.last_error ? "Error: " + esc(s.last_error) : ""}</div></div>
      <div class="card span-12"><h2>Aaj ki market report</h2>${report ? `
        <div class="meta">${esc(when(report.time))} · mood: <b>${esc(report.mood)}</b></div>
        <p>${esc(report.summary)}</p>
        ${report.risks?.length ? `<b>Khatre:</b><ul>${report.risks.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}
        ${report.watch ? `<p><b>Bot ko kis cheez par nazar rakhni chahiye:</b> ${esc(report.watch)}</p>` : ""}
        ${report.new_keywords?.length ? `<p><b>Naye khatre wale lafz (alert list mein add karne ka mashwara):</b> ${report.new_keywords.map((k) => `<span class="tag">${esc(k)}</span>`).join("")}</p>` : ""}`
        : `<div class="empty">Abhi koi report nahi. Gemini key lagne ke baad roz ek report banegi.</div>`}</div>
      <div class="card span-12"><h2>Seekhi hui baatein</h2><div class="list">${lessons || `<div class="empty">Abhi koi sabaq nahi.</div>`}</div></div>
    </div>`,
  };
};

PAGES.health = async () => {
  const d = await api("/api/health");
  const order = { bad: 0, warn: 1, info: 2, good: 3 };
  const icon = { bad: "Masla", warn: "Dhyan", info: "Info", good: "Theek" };
  const rows = d.checks.slice().sort((a, b) => order[a.level] - order[b.level]).map((c) => `
    <div class="row"><div style="width:70px">${pill(c.level, icon[c.level])}</div><div class="main"><div class="title">${esc(c.title)}</div><div class="meta" style="font-size:13.5px">${esc(c.detail)}</div></div></div>`).join("");
  return { html: `<div class="card"><h2>Project ki situation</h2><div class="list">${rows}</div></div>` };
};

PAGES.emails = async () => {
  const d = await api("/api/emails");
  const q = state.emailSearch.toLowerCase();
  const list = d.emails.filter((e) => (state.emailFilter === "all" || e.status === state.emailFilter) && (!q || `${e.subject} ${e.agent}`.toLowerCase().includes(q)));
  const counts = d.emails.reduce((a, e) => ((a[e.status] = (a[e.status] || 0) + 1), a), {});
  const statusPill = (s) => pill(s === "sent" ? "good" : s === "failed" ? "bad" : "warn", s === "sent" ? "Gayi" : s === "failed" ? "Fail" : "Nahi bheji");
  const rows = list.map((e) => `
    <div class="row"><div class="main"><div class="title">${esc(e.subject)}</div>
      <div class="meta">${esc(when(e.time))} · ${esc(e.agent)} · ${esc((e.to || []).join(", "))}</div>
      ${e.error ? `<div class="meta neg">${esc(e.error)}</div>` : ""}</div>
      <div class="side">${statusPill(e.status)}</div></div>`).join("");
  return {
    html: `<div class="card">
      <div class="card-head"><h2>Emails</h2><span class="sub">Gayi: ${counts.sent || 0} · Fail: ${counts.failed || 0} · Nahi bheji: ${counts.skipped || 0}</span></div>
      <div class="filters">
        <input id="email-search" placeholder="Subject ya agent search karein" value="${esc(state.emailSearch)}">
        <select id="email-filter">${[["all", "Sab"], ["sent", "Gayi"], ["failed", "Fail"], ["skipped", "Nahi bheji"]].map(([v, l]) => `<option value="${v}" ${v === state.emailFilter ? "selected" : ""}>${l}</option>`).join("")}</select>
      </div>
      <div class="list">${rows || `<div class="empty">Koi email nahi mili.</div>`}</div></div>`,
    after: () => {
      $("#email-filter").addEventListener("change", (e) => { state.emailFilter = e.target.value; load(true); });
      let t; $("#email-search").addEventListener("input", (e) => { clearTimeout(t); t = setTimeout(() => { state.emailSearch = e.target.value; load(true).then(() => { const i = $("#email-search"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }); }, 300); });
    },
  };
};

PAGES.settings = async () => {
  const d = await api("/api/settings");
  setMode(d.mode);
  const groups = d.groups.map((g) => `<div class="card span-6"><h2>${esc(g.title)}</h2><div class="kv">${g.items.map((i) => `<div>${esc(i.key)}</div><div>${esc(i.value)}</div>`).join("")}</div></div>`).join("");
  const logins = (d.logins || []).map((l) => `<tr><td>${esc(when(l.time))}</td><td>${l.ok ? pill("good", "OK") : pill("bad", "Ghalat")}</td><td>${esc(l.user)}</td><td class="wrap">${esc(l.agent)}</td></tr>`).join("");
  return {
    html: `<div class="grid">
      <div class="card span-12 notice" style="border:0">Ye settings sirf dekhne ke liye hain. Badalne ke liye server par <code>sudo nano /etc/crypto-bot.env</code>, phir services restart. Passwords aur keys yahan kabhi nahi dikhte.</div>
      ${groups}
      <div class="card span-12"><h2>Aakhri logins</h2><div class="table-wrap"><table><tr><th>Time</th><th>Result</th><th>User</th><th>Device</th></tr>${logins || `<tr><td colspan="4" class="empty">Koi record nahi.</td></tr>`}</table></div></div>
    </div>`,
  };
};

// ---------- multi-coin pages (day trading + weekly) ----------
const BUCKET_NAMES = { day: "Day trading", swing: "Weekly", total: "Total" };
const PERIOD_NAMES = { today: "Aaj", week: "Is hafta", all: "Shuru se" };
function segHtml(name, cur, items) {
  return `<div class="seg" data-mseg="${name}">${items.map(([v, l]) => `<button data-v="${v}" class="${v === cur ? "active" : ""}">${l}</button>`).join("")}</div>`;
}
function bindSegs() {
  document.querySelectorAll("[data-mseg] button").forEach((b) => b.addEventListener("click", () => {
    state[b.parentElement.dataset.mseg] = b.dataset.v; load();
  }));
}
function meter(used, hit) {
  const w = Math.max(0, Math.min(100, used || 0));
  const c = hit ? "var(--bad-mark)" : w >= 60 ? "var(--warn-mark)" : "var(--good-mark)";
  return `<div class="meter"><div style="width:${w}%;background:${c}"></div></div>`;
}
function pnlBars(id, rows) {
  const el = document.getElementById(id);
  if (!el) return;
  const good = cssVar("--good-mark"), bad = cssVar("--bad-mark");
  const o = baseOptions((v) => `$${num(v, Math.abs(v) < 20 ? 2 : 0)}`);
  o.plugins.tooltip.callbacks = { label: (it) => ` ${signedUsd(it.parsed.y)} · ${rows[it.dataIndex].trades} trade` };
  state.charts[id] = new Chart(el, {
    type: "bar",
    data: { labels: rows.map((b) => b.label.slice(5)), datasets: [{ data: rows.map((b) => b.pnl), backgroundColor: rows.map((b) => (b.pnl >= 0 ? good : bad)), borderRadius: 4, borderSkipped: false, maxBarThickness: 24 }] },
    options: o,
  });
}

PAGES.multi = async () => {
  const [d, learn, w] = await Promise.all([
    api(`/api/multi/overview?bucket=${state.mBucket}&period=${state.mPeriod}`),
    api("/api/learning").catch(() => null),
    api("/api/wallet").catch(() => null),
  ]);
  const walletRows = w ? w.rows.map((r) => `
    <tr><td><b>${esc(r.coin)}</b><div class="meta">${esc(r.parts.map((p) => `${p.bot}: ${num(p.amount, r.coin === "USDT" ? 2 : 6)}`).join(" · "))}</div></td>
      <td>${num(r.amount, r.coin === "USDT" ? 2 : 6)}</td>
      <td>${r.price == null ? "–" : usd(r.price, r.price >= 1 ? 2 : 4)}</td>
      <td><b>${usd(r.value_usdt)}</b></td>
      <td>${r.share_percent == null ? "–" : num(r.share_percent, 1) + "%"}</td></tr>`).join("") : "";
  const walletHtml = w ? `
      <div class="card span-12"><div class="card-head"><h2>Mere coins (sab bots, ${esc(when(w.as_of))})</h2>
        <span class="sub">Kul ${usd(w.total_usdt)} · lagaye ${usd(w.invested_usdt, 0)} · <span class="${cls(w.pnl_usdt)}">${signedUsd(w.pnl_usdt)} (${pct(w.pnl_percent)})</span></span></div>
        <div class="table-wrap"><table><tr><th>Coin</th><th>Kitne coin</th><th>Ek coin ki qeemat</th><th>Kul qeemat (USDT)</th><th>Hissa</th></tr>${walletRows}
          <tr><td><b>Total</b></td><td></td><td></td><td><b>${usd(w.total_usdt)}</b></td><td>100%</td></tr></table></div>
        <div class="meta">${esc(w.note)}</div></div>` : "";
  setMode({ ...d.mode, label: `MULTI ${d.mode.label}` });
  const m = d.money, st = d.stats, dd = d.drawdown;
  const pname = PERIOD_NAMES[d.period];
  const noCoins = Object.entries(d.selected).filter(([, v]) => !v.length).map(([b]) => BUCKET_NAMES[b]);
  const banner = [];
  if (!d.mode.enabled) banner.push(`Multi-coin bot abhi <b>band</b> hai (MULTI_ENABLED=false). Jab chalu hoga to yahan numbers aane lagenge.`);
  if (d.experiment) banner.push(`<b>Paper: filters off (experiment)</b> - ${esc(d.experiment)}. Ye asli plan ka imtihan nahi hai.`);
  if (noCoins.length) banner.push(`<b>${esc(noCoins.join(", "))}</b>: research mein koi coin pass nahi hua, is liye ye hissa trade nahi karega (Research tab dekhein).`);

  const posRows = d.positions.map((p) => `
    <tr><td><b>${esc(p.symbol)}</b><div class="meta">${esc(BUCKET_NAMES[p.bucket])}</div></td>
      <td>${usd(p.entry_price, 4)}<div class="meta">${esc(when(p.entry_time))}</div></td>
      <td>${usd(p.current_price, 4)}<div class="meta ${cls(p.move_percent)}">${pct(p.move_percent)}</div></td>
      <td class="neg">${usd(p.effective_stop, 4)}<div class="meta">${p.trailing_active ? "trailing (munafa locked)" : `faasla ${pct(p.to_stop_percent)}`}</div></td>
      <td class="pos">${usd(p.target_price, 4)}<div class="meta">${p.to_target_percent == null ? "" : `abhi ${num(p.to_target_percent)}% door`}</div></td>
      <td>${usd(p.cost)}<div class="meta">risk ${usd(p.risk_usdt)}</div></td>
      <td class="${cls(p.unrealized_pnl)}"><b>${signedUsd(p.unrealized_pnl)}</b></td>
      <td>${esc(when(p.close_by))}${p.stop_warning_sent ? `<div>${pill("warn", "stop ke qareeb")}</div>` : ""}</td></tr>`).join("");

  const maxAbs = Math.max(1e-9, ...d.coins.map((c) => Math.abs(c.total)));
  const coinRows = d.coins.map((c) => `
    <tr><td><b>${esc(c.symbol)}</b> ${c.open ? pill("info", "khuli") : ""}<div class="meta">${esc(c.buckets.map((b) => BUCKET_NAMES[b]).join(", "))}</div></td>
      <td class="${cls(c.total)}"><b>${signedUsd(c.total)}</b><div class="bar ${c.total >= 0 ? "up" : "down"}"><span style="width:${(Math.abs(c.total) / maxAbs) * 100}%"></span></div></td>
      <td>${c.trades}<div class="meta">${c.wins} profit · ${c.losses} loss</div></td>
      <td>${c.win_rate == null ? "–" : num(c.win_rate, 0) + "%"}</td>
      <td>${c.stops}</td><td>${c.targets}</td><td>${c.news_exits}</td>
      <td>${usd(c.fees)}</td></tr>`).join("");

  const exitRows = d.exit_types.map((e) => `<div>${esc(e.type)}</div><div>${e.count} dafa · <span class="${cls(e.pnl)}">${signedUsd(e.pnl)}</span></div>`).join("");
  const limits = d.loss_limits.map((l) => `
    <div style="margin-bottom:10px"><div class="card-head" style="margin:0"><b>${esc(l.label)}</b><span class="sub">aaj ${signedUsd(l.today_pnl)} / limit −$${num(l.limit_usdt)} (${num(l.limit_percent, 1)}%)</span></div>
    ${meter(l.used_percent, l.hit)}<div class="meta">${l.hit ? "Limit poori: aaj nayi trade band" : `${num(l.used_percent, 0)}% istemal hua`}</div></div>`).join("");

  const bh = d.buy_hold;
  let bhHtml = `<div class="empty">Abhi muqabla nahi ho sakta (period ki price history nahi).</div>`;
  if (bh && bh.coins && bh.coins.length) {
    bhHtml = `
      <div class="kv">
        <div>Bot ne kiya</div><div class="${cls(bh.bot_usdt)}"><b>${signedUsd(bh.bot_usdt)}</b> (${pct(bh.bot_percent)})</div>
        <div>Sirf khareed kar rakhte (${esc(bh.hold_coins.map((s) => s.split("/")[0]).join(", "))})</div><div class="${cls(bh.hold_usdt)}"><b>${signedUsd(bh.hold_usdt)}</b> (${pct(bh.hold_percent)})</div>
      </div>
      <p class="notice" style="margin-top:8px">${bh.bot_better ? "Bot buy &amp; hold se <b>behtar</b> chal raha hai is dauran." : "Is dauran sirf khareed kar rakhna <b>behtar</b> tha. Kuch din ka farq aam hai; hafton tak aisa rahe to system dobara dekhna hoga."}</p>
      <details><summary>Har coin</summary><div class="table-wrap"><table><tr><th>Coin</th><th>Shuru price</th><th>Ab</th><th>Hold karte to (fees ke baad)</th></tr>
      ${bh.coins.map((c) => `<tr><td>${esc(c.symbol)}</td><td>${usd(c.start_price, 4)}</td><td>${usd(c.now_price, 4)}</td><td class="${cls(c.change_percent)}">${pct(c.change_percent)}</td></tr>`).join("")}</table></div></details>`;
  } else if (bh && bh.note) bhHtml = `<div class="empty">${esc(bh.note)}</div>`;

  const cmp = d.compare ? `
    <div class="card span-12"><h2>Kaunsa hissa zyada faida de raha hai (${esc(pname)})</h2><div class="table-wrap"><table>
      <tr><th>Hissa</th><th>Lagaye</th><th>Profit / loss</th><th>%</th><th>Trades</th><th>Win rate</th><th>Fees</th></tr>
      ${d.compare.map((r) => `<tr><td><b>${esc(r.name)}</b></td><td>${usd(r.invested, 0)}</td><td class="${cls(r.pnl)}"><b>${signedUsd(r.pnl)}</b></td><td class="${cls(r.pnl_percent)}">${pct(r.pnl_percent)}</td><td>${r.trades}</td><td>${r.win_rate == null ? "–" : num(r.win_rate, 0) + "%"}</td><td>${usd(r.fees)}</td></tr>`).join("")}
    </table></div><div class="meta">BTC bot ka paisa alag hai; ye sirf muqable ke liye hai.</div></div>` : "";

  const tradeRows = d.trades.slice(0, 30).map((t) => `
    <div class="row"><div class="main">
      <div class="title">${esc(t.symbol)} · ${esc(BUCKET_NAMES[t.bucket] || t.bucket)} · ${esc(t.exit_type)}</div>
      <div class="meta">${esc(when(t.entry_time))} → ${esc(when(t.exit_time))} · ${t.held_hours ?? "–"} ghante · ${usd(t.entry_price, 4)} → ${usd(t.exit_price, 4)} · fees ${usd(t.fees)}</div>
      ${t.reason ? `<div class="meta">Wajah: ${esc(t.reason)}</div>` : ""}
    </div><div class="side"><b class="${cls(t.net_pnl)}">${signedUsd(t.net_pnl)}</b><div class="meta ${cls(t.pnl_percent)}">${pct(t.pnl_percent)}</div></div></div>`).join("");

  let learnHtml = `<div class="empty">Seekhne wale system ka data nahi mila.</div>`;
  if (learn) {
    const pending = learn.lessons.filter((l) => l.suggested_rule && l.status !== "approved");
    learnHtml = `
      <div class="kv"><div>Sabaq ab tak</div><div>${learn.lessons.length}</div>
        <div>Rule mashware (approval baqi)</div><div>${pending.length}</div>
        <div>Status</div><div>${esc(!learn.key_set ? "Band: GEMINI_API_KEY set nahi" : (learn.status.note || "Chal raha hai"))}</div></div>
      <div class="list" style="margin-top:6px">${learn.lessons.slice(0, 3).map((l) => `<div class="row"><div class="main lesson"><div class="title">${esc(l.title || l.category || "Sabaq")}</div><div class="meta">${esc(when(l.time))}</div>${l.lesson ? `<div style="font-size:14px">${esc(l.lesson)}</div>` : ""}</div></div>`).join("") || `<div class="empty">Abhi koi sabaq nahi.</div>`}</div>
      <div class="meta">Abhi ye system sirf purane BTC bot ki trades se seekhta hai. Poori list: Seekhna tab.</div>`;
  }

  return {
    html: `
    <div class="grid">
      ${walletHtml}
      <div class="card span-12"><div class="card-head" style="margin:0">
        ${segHtml("mBucket", state.mBucket, [["day", "Day trading"], ["swing", "Weekly"], ["total", "Total"]])}
        ${segHtml("mPeriod", state.mPeriod, [["today", "Aaj"], ["week", "Is hafta"], ["all", "Shuru se"]])}
      </div></div>
      ${banner.length ? `<div class="card span-12 notice" style="border:0">${banner.join("<br>")}</div>` : ""}
      <div class="card stat span-3"><div class="label">Kitne lagaye</div><div class="value">${usd(m.invested, 0)}</div><div class="delta sub">${esc(d.label)} ka paisa</div></div>
      <div class="card stat span-3"><div class="label">Ab kitne hain</div><div class="value">${usd(m.equity_now)}</div><div class="delta ${cls(m.total_growth_percent)}">${pct(m.total_growth_percent)} shuru se</div></div>
      <div class="card stat span-3"><div class="label">Profit / loss (${esc(pname)})</div><div class="value ${cls(m.pnl)}">${signedUsd(m.pnl)}</div><div class="delta ${cls(m.pnl)}">${pct(m.pnl_percent)} · khuli trades samet</div></div>
      <div class="card stat span-3"><div class="label">Fees (${esc(pname)})</div><div class="value">${usd(m.fees)}</div><div class="delta sub">Khuli trades ki entry fee ${usd(m.fees_open)} · ${num(m.fee_percent, 2)}% har taraf</div></div>
      <div class="card stat span-3"><div class="label">Trades mein laga hua</div><div class="value">${usd(m.in_trades)}</div><div class="delta sub">${d.positions.length} khuli trade</div></div>
      <div class="card stat span-3"><div class="label">Free cash</div><div class="value">${usd(m.cash_free)}</div><div class="delta sub">Nayi trade ke liye</div></div>
      <div class="card stat span-3"><div class="label">Band trades (${esc(pname)})</div><div class="value">${st.trades}</div><div class="delta sub">${st.wins} profit · ${st.losses} loss · win ${st.win_rate == null ? "–" : num(st.win_rate, 0) + "%"}</div></div>
      <div class="card stat span-3"><div class="label">Sab se bada girao</div><div class="value neg">${pct(dd.max_percent)}</div><div class="delta sub">Abhi peak se ${pct(dd.now_percent)}</div></div>

      <div class="card span-8"><div class="card-head"><h2>Paise ki growth</h2><span class="sub">${esc(d.label)} · ${esc(pname)}</span></div>
        <div class="chart-box"><canvas id="m-equity" aria-label="Balance over time"></canvas></div></div>
      <div class="card span-4"><h2>Roz ka loss limit (aaj)</h2>${limits}
        <div class="meta">Limit poori ho to us din nayi trade nahi hoti; bechna chalta rehta hai.</div></div>

      <div class="card span-12"><div class="card-head"><h2>Har din ka profit / loss</h2><div class="legend"><span style="--c:var(--good-mark)">Profit</span><span style="--c:var(--bad-mark)">Loss</span></div></div>
        <div class="chart-box small"><canvas id="m-daily" aria-label="Profit and loss per day"></canvas></div></div>

      <div class="card span-12"><h2>Khuli trades: stop-loss aur target</h2>${posRows ? `<div class="table-wrap"><table>
        <tr><th>Coin</th><th>Entry</th><th>Abhi</th><th>Stop-loss</th><th>Target</th><th>Lagaya</th><th>Abhi ka P/L</th><th>Zaroor band</th></tr>${posRows}</table></div>` : `<div class="empty">Koi trade khuli nahi.</div>`}</div>

      <div class="card span-8"><h2>Har coin: profit ya loss (${esc(pname)})</h2>${coinRows ? `<div class="table-wrap"><table>
        <tr><th>Coin</th><th>P/L</th><th>Trades</th><th>Win</th><th>Stop lage</th><th>Target</th><th>News exit</th><th>Fees</th></tr>${coinRows}</table></div>` : `<div class="empty">Is dauran kisi coin par trade nahi hui.</div>`}</div>
      <div class="card span-4"><h2>Trades kaise band huin</h2>${exitRows ? `<div class="kv">${exitRows}</div>` : `<div class="empty">Abhi koi band trade nahi.</div>`}
        <div class="meta" style="margin-top:8px">Avg profit ${signedUsd(st.avg_win)} · avg loss ${signedUsd(st.avg_loss)} · profit factor ${st.profit_factor == null ? "–" : num(st.profit_factor)}</div></div>

      <div class="card span-6"><h2>Buy &amp; hold se muqabla (${esc(pname)})</h2>${bhHtml}</div>
      <div class="card span-6"><h2>Seekhne wala bot</h2>${learnHtml}</div>
      ${cmp}
      <div class="card span-12"><h2>Band trades (${esc(pname)})</h2><div class="list">${tradeRows || `<div class="empty">Is dauran koi trade band nahi hui.</div>`}</div></div>
    </div>`,
    after: () => {
      bindSegs();
      equityChart("m-equity", d.equity_curve);
      pnlBars("m-daily", d.daily_pnl);
    },
  };
};

PAGES.research = async () => {
  const r = await api("/api/multi/research");
  if (!r.has_selection && !r.rows.length) {
    return { html: `<div class="card"><div class="empty">Research abhi nahi hui. Laptop par: <code>python -m multi.research</code></div></div>` };
  }
  const style = state.researchStyle;
  const picks = r.selected[style] || [];
  const rows = r.rows.filter((x) => x.style === style);
  const params = r.params[style] || {};
  const chosen = picks.map((p) => {
    const row = rows.find((x) => x.symbol === p.symbol) || {};
    return `<tr><td><b>${esc(p.symbol)}</b></td><td>${num(p.score)}</td><td class="${cls(p.oos_monthly_return_pct)}">${pct(p.oos_monthly_return_pct, 2)}</td>
      <td>${num(p.oos_win_rate, 0)}%</td><td>${num(p.oos_profit_factor)}</td><td class="neg">${pct(row.oos_max_drawdown_pct, 1)}</td>
      <td class="${cls(row.oos_buy_hold_pct)}">${pct(row.oos_buy_hold_pct, 1)}</td><td>${num(p.cost_per_side_pct * 2, 3)}%</td></tr>`;
  }).join("");
  const groups = r.reject_groups.filter((g) => g.style === style).map((g) => `<div>${esc(g.reason)}</div><div>${g.count} coins</div>`).join("");
  const rejected = rows.filter((x) => !x.passed).map((x) => `
    <tr><td><b>${esc(x.symbol)}</b></td><td class="${cls(x.oos_total_return_pct)}">${pct(x.oos_total_return_pct, 1)}</td><td>${x.oos_profit_factor == null ? "–" : num(x.oos_profit_factor)}</td>
      <td>${x.quote_volume_24h == null ? "–" : "$" + num(x.quote_volume_24h / 1e6, 1) + "M"}</td><td class="wrap">${esc(x.fail_reasons)}</td></tr>`).join("");
  return {
    html: `<div class="grid">
      <div class="card span-12"><div class="card-head" style="margin:0">
        ${segHtml("researchStyle", style, [["day", "Day trading"], ["swing", "Weekly"]])}
        <span class="sub">Research: ${esc(when(r.generated_at))} · naya (unseen) data ${esc(r.out_of_sample_start || "–")} se</span></div></div>
      <div class="card span-12 notice" style="border:0">Har coin ko do hisson mein test kiya: purana data (rule chunne ke liye) aur naya data jo chunte waqt dekha hi nahi. Fees, spread aur slippage shamil. Pass sirf wo jo dono mein munafe mein ho, profit factor ≥ 1.15 aur girao −20% se kam. Backtest munafe ki guarantee nahi.</div>
      <div class="card span-12"><h2>Chune gaye coins (${picks.length})</h2>${chosen ? `<div class="table-wrap"><table>
        <tr><th>Coin</th><th>Score</th><th>Mahana munafa (naya data)</th><th>Win rate</th><th>Profit factor</th><th>Sab se bada girao</th><th>Buy &amp; hold (naya data)</th><th>Fees+spread aana jana</th></tr>${chosen}</table></div>`
        : `<div class="notice">Koi coin pass nahi hua. <b>Ye style trade nahi karegi</b>, zabardasti koi coin nahi dala jata.</div>`}</div>
      <div class="card span-4"><h2>Chhore gaye: wajah</h2>${groups ? `<div class="kv">${groups}</div>` : `<div class="empty">–</div>`}
        <details style="margin-top:10px"><summary>Strategy settings</summary><div class="kv" style="margin-top:6px">${Object.entries(params).map(([k, v]) => `<div>${esc(k)}</div><div>${esc(v ?? "–")}</div>`).join("")}</div></details></div>
      <div class="card span-8"><h2>Chhore gaye coins</h2><div class="table-wrap"><table>
        <tr><th>Coin</th><th>Naya data return</th><th>Profit factor</th><th>24h volume</th><th>Kyun chhora</th></tr>${rejected || `<tr><td colspan="5" class="empty">–</td></tr>`}</table></div></div>
    </div>`,
    after: bindSegs,
  };
};

PAGES.mhealth = async () => {
  const h = await api("/api/multi/health");
  setMode({ ...h.mode, label: `MULTI ${h.mode.label}` });
  const order = { bad: 0, warn: 1, info: 2, good: 3 };
  const icon = { bad: "Masla", warn: "Dhyan", info: "Info", good: "Theek" };
  const checks = h.checks.slice().sort((a, b) => order[a.level] - order[b.level]).map((c) => `
    <div class="row"><div style="width:70px">${pill(c.level, icon[c.level])}</div><div class="main"><div class="title">${esc(c.title)}</div><div class="meta" style="font-size:13.5px">${esc(c.detail)}</div></div></div>`).join("");
  const agents = h.agents.map((a) => `
    <div class="row"><div class="main"><div class="title">${esc(a.agent)}</div><div class="meta">${esc(a.role)}</div>
      ${a.last_error ? `<div class="meta neg">Aakhri error (${esc(when(a.last_error_time))}): ${esc(a.last_error)}</div>` : ""}</div>
    <div class="side">${pill(a.status === "Off" ? "info" : a.status, a.status)}<div class="meta">${esc(ago(a.last_run))}</div><div class="meta">runs ${a.runs ?? "–"} · errors ${a.errors ?? "–"}</div></div></div>`).join("");
  const flags = h.flags.map((f) => `<div class="row"><div class="main"><div class="title">${esc(f.scope)}: ${esc(f.reason)} ${f.force_exit ? pill("bad", "trade band ki") : pill("warn", "nayi buy band")}</div><div class="meta">${esc(when(f.until))} tak</div><div class="meta" style="white-space:pre-wrap">${esc(f.details)}</div></div></div>`).join("");
  const exits = h.news_exits.map((t) => `<div class="row"><div class="main"><div class="title">${esc(t.symbol)} · ${esc(t.bucket === "day" ? "Day trading" : "Weekly")}</div><div class="meta">${esc(when(t.exit_time))}</div><div class="meta">${esc(t.reason)}</div></div><div class="side"><b class="${cls(t.net_pnl)}">${signedUsd(t.net_pnl)}</b></div></div>`).join("");
  const alerts = h.alerts.map((a) => `<div class="row"><div class="main"><div class="title">${esc(a.scope)}: ${esc(a.reason)} ${a.force_exit ? pill("bad", "bahar nikla") : a.scope === "info" ? pill("info", "sirf record") : pill("warn", "buy roki")}</div><div class="meta">${esc(when(a.time))}</div><div class="meta" style="white-space:pre-wrap">${esc(a.details)}</div></div></div>`).join("");
  const skips = h.skip_counts.map((s) => `<div>${esc(s.reason)}</div><div>${s.count}</div>`).join("");
  const skipRows = h.skipped.slice(0, 15).map((s) => `<tr><td>${esc(when(s.time))}</td><td>${esc(s.symbol)}</td><td>${esc(s.bucket)}</td><td class="wrap">${esc(s.reason)}</td></tr>`).join("");
  const news = h.coin_news.slice(0, 20).map((n) => `<div class="row"><div class="main"><div class="title">${n.link ? `<a href="${esc(n.link)}" target="_blank" rel="noopener noreferrer">${esc(n.title)}</a>` : esc(n.title)}</div><div class="meta">${esc(n.coins.join(", "))} · ${esc(n.source)} · ${esc(ago(n.time))}${n.risk.length ? " · khatra: " + esc(n.risk.join(", ")) : ""}</div></div></div>`).join("");
  const bk = h.backup;
  return {
    html: `<div class="grid">
      <div class="card stat span-3"><div class="label">Mode</div><div class="value" style="font-size:20px">${esc(h.mode.enabled ? h.mode.label : "Band")}</div><div class="delta sub">${esc(h.mode.note)}</div></div>
      <div class="card stat span-3"><div class="label">Aakhri backup</div><div class="value" style="font-size:20px">${esc(ago(bk.time))}</div><div class="delta sub">${bk.time ? esc(when(bk.time)) : "bash backup/take_backup.sh"}</div></div>
      <div class="card stat span-3"><div class="label">Aakhri faisla</div><div class="value" style="font-size:20px">${h.decisions_age_seconds == null ? "–" : esc(ago(new Date(Date.now() - h.decisions_age_seconds * 1000).toISOString()))}</div><div class="delta sub">Decision agent har minute</div></div>
      <div class="card stat span-3"><div class="label">Nayi trades</div><div class="value" style="font-size:20px">${h.paused ? "Ruki hui (PAUSE)" : "Khuli"}</div><div class="delta sub">Stop warnings: ${h.stop_warnings.length}</div></div>
      <div class="card span-6"><h2>Situation</h2><div class="list">${checks}</div></div>
      <div class="card span-6"><h2>Multi agents</h2><div class="list">${agents}</div></div>
      ${flags ? `<div class="card span-12" style="border-color:var(--bad-mark)"><h2>Abhi active alerts</h2><div class="list">${flags}</div></div>` : ""}
      <div class="card span-6"><h2>News / price alert se bahar nikli trades</h2><div class="list">${exits || `<div class="empty">Abhi tak koi trade alert se band nahi hui.</div>`}</div></div>
      <div class="card span-6"><h2>Alerts ka record</h2><div class="list">${alerts || `<div class="empty">Koi alert nahi aaya.</div>`}</div></div>
      <div class="card span-4"><h2>Signal aaya magar trade nahi hui: kyun</h2>${skips ? `<div class="kv">${skips}</div>` : `<div class="empty">Koi signal chhora nahi gaya.</div>`}</div>
      <div class="card span-8"><h2>Aakhri chhore gaye signals</h2><div class="table-wrap"><table><tr><th>Time</th><th>Coin</th><th>Hissa</th><th>Wajah</th></tr>${skipRows || `<tr><td colspan="4" class="empty">–</td></tr>`}</table></div></div>
      <div class="card span-12"><h2>Coins ki news</h2><div class="list">${news || `<div class="empty">Abhi koi coin news record nahi hui.</div>`}</div></div>
    </div>`,
  };
};

PAGES.picks = async () => {
  const d = await api("/api/picks");
  const s = d.scan;
  const styleName = (x) => (x === "meme" ? "Meme (usi din)" : "Top coin");
  const pos = d.positions.map((p) => `
    <div class="row"><div class="main"><div class="title">${esc(p.coin)} · ${esc(styleName(p.style))}${p.leverage > 1 ? ` · ${p.leverage}x` : ""}</div>
      <div class="meta">Khareeda ${usd(p.entry_price, p.entry_price >= 1 ? 2 : 6)} (${esc(when(p.entry_time))}) · abhi ${usd(p.price, p.price >= 1 ? 2 : 6)} · stop ${usd(p.stop, p.stop >= 1 ? 2 : 6)}${p.target ? ` · target ${usd(p.target, p.target >= 1 ? 2 : 6)}` : ""}${p.liquidation ? ` · liquidation ${usd(p.liquidation, 4)}` : ""}</div>
      <div class="meta">${esc(p.reason || "")}</div></div>
      <div class="side"><b class="${cls(p.pnl)}">${signedUsd(p.pnl)}</b><div class="meta ${cls(p.move_percent)}">${pct(p.move_percent)}</div></div></div>`).join("");
  const pickRow = (p, kind) => `<tr><td><b>${esc(p.coin)}</b></td><td>${esc(p.label || "")} (${num(p.rating, 2)})</td><td>${p.vol_x == null ? "–" : num(p.vol_x, 1) + "x"}</td><td>${kind === "meme" ? pct(p.rise4) : usd(p.quote_volume, 0)}</td><td>${usd(p.price, p.price >= 1 ? 2 : 6)}</td></tr>`;
  const picksTable = (rows, kind) => rows.length ? `<div class="table-wrap"><table><tr><th>Coin</th><th>Rating</th><th>Volume vs normal</th><th>${kind === "meme" ? "4 ghante mein" : "24h volume"}</th><th>Price</th></tr>${rows.map((p) => pickRow(p, kind)).join("")}</table></div>` : "";
  const trades = d.trades.slice(0, 30).map((t) => `
    <div class="row"><div class="main"><div class="title">${esc(t.coin)} · ${esc(styleName(t.style))}</div>
      <div class="meta">${esc(when(t.time))} · ${usd(t.entry_price, 4)} → ${usd(t.price, 4)} · ${t.held_hours ?? "–"} ghante</div>
      <div class="meta">${esc(t.reason || "")}</div></div>
      <div class="side"><b class="${cls(t.pnl)}">${signedUsd(t.pnl)}</b><div class="meta ${cls(t.pnl_percent)}">${pct(t.pnl_percent)}</div></div></div>`).join("");
  const memeWatch = s.meme_watch.map((m) => `<tr><td>${esc(m.coin)}</td><td>${num(m.vol_x, 1)}x</td><td>${pct(m.rise4)}</td><td>${num(m.rating, 2)}</td><td>${m.in_hype_list ? pill("good", "haan") : "–"}</td></tr>`).join("");
  return {
    html: `<div class="grid">
      ${!d.enabled ? `<div class="card span-12 notice" style="border:0">Picks bot band hai (PICKS_ENABLED=false).</div>` : ""}
      <div class="card span-12 notice" style="border:0">Paper trading: nakli ${usd(d.capital, 0)}, asli market prices (OKX, warna Binance). Roz jo coins sharten poori karein wahi khareede jate hain: kisi din 0, kisi din kai.${d.leverage > 1 ? ` Leverage ${d.leverage}x (paper).` : ""}</div>
      <div class="card stat span-3"><div class="label">Shuru</div><div class="value">${usd(d.capital, 0)}</div><div class="delta sub">Picks bot ka paisa</div></div>
      <div class="card stat span-3"><div class="label">Ab</div><div class="value">${usd(d.equity)}</div><div class="delta ${cls(d.pnl)}">${signedUsd(d.pnl)} (${pct(d.pnl_percent)})</div></div>
      <div class="card stat span-3"><div class="label">Free cash</div><div class="value">${usd(d.cash)}</div><div class="delta sub">${d.positions.length} khuli trade${d.blocked ? ` · nayi buy band: ${esc(d.blocked)}` : ""}</div></div>
      <div class="card stat span-3"><div class="label">Band trades</div><div class="value">${d.stats.trades}</div><div class="delta sub">win ${d.stats.win_rate == null ? "–" : num(d.stats.win_rate, 0) + "%"} · fees ${usd(d.fees)}</div></div>
      <div class="card span-12"><h2>Khuli trades</h2><div class="list">${pos || `<div class="empty">Abhi koi trade khuli nahi.</div>`}</div></div>
      <div class="card span-12"><div class="card-head"><h2>Aaj ke picks</h2><span class="sub">Aakhri scan ${esc(ago(s.time))} · ${s.checked ?? "–"} coins check · BTC 50 din average se ${s.btc_above_50d == null ? "–" : s.btc_above_50d ? "upar (khareed khuli)" : "neeche (top coins ki khareed band)"}</span></div>
        <h3>Top coins (khareede jayenge)</h3>${picksTable(s.trend_picks, "trend") || `<div class="empty">Aaj koi coin sharten poori nahi karta (rating ${num(s.rules.rating_min, 1)}+ aur volume ${num(s.rules.volume_x, 1)}x).</div>`}
        <h3 style="margin-top:12px">Meme hype (khareede jayenge, usi din band)</h3>${picksTable(s.meme_picks, "meme") || `<div class="empty">Abhi kisi meme coin par hype nahi.</div>`}
        <details style="margin-top:12px"><summary>Strong Buy coins jo abhi sharten poori nahi karte (${s.strong_buy.length})</summary>${picksTable(s.strong_buy, "trend")}</details>
      </div>
      <div class="card span-6"><h2>Meme coins par nazar</h2><div class="table-wrap"><table><tr><th>Coin</th><th>Volume</th><th>4h</th><th>Rating</th><th>Trending</th></tr>${memeWatch || `<tr><td colspan="5" class="empty">–</td></tr>`}</table></div></div>
      <div class="card span-6"><h2>CoinGecko</h2><p><b>Trending:</b> ${esc(s.trending.join(", ") || "–")}</p><p><b>Top gainers (24h):</b> ${esc(s.top_gainers.join(", ") || "–")}</p></div>
      <div class="card span-12"><h2>Band trades</h2><div class="list">${trades || `<div class="empty">Abhi tak koi trade band nahi hui.</div>`}</div></div>
    </div>`,
  };
};

PAGES.system = async () => {
  const h = await api("/api/system");
  const m = h.multi;
  const order = { bad: 0, warn: 1, info: 2, good: 3 };
  const icon = { bad: "Masla", warn: "Dhyan", info: "Info", good: "Theek" };
  const statusCls = (s) => (s === "Active" ? "good" : s === "Error" ? "warn" : s === "Off" || s === "Not installed" ? "info" : "bad");
  const agentCard = (a) => `
    <div class="card span-6">
      <div class="card-head"><h3>${esc(a.agent)} <span class="sub">· ${esc(a.bot)}</span></h3>${pill(statusCls(a.status), a.status)}</div>
      <p style="margin:4px 0 8px">${esc(a.info)}</p>
      ${a.doing && a.doing !== a.role ? `<p><b>Abhi:</b> ${esc(a.doing)}</p>` : ""}
      <div class="kv">
        <div>Aakhri run</div><div>${when(a.last_run)} (${esc(ago(a.last_run))})</div>
        <div>Har kitni der baad</div><div>${Math.round(a.interval_seconds / 60) || "<1"} min</div>
        <div>Runs / errors</div><div>${a.runs ?? "–"} / ${a.errors ?? "–"}</div>
        <div>Restarts</div><div>${a.restarts ?? "–"}</div>
      </div>
      ${a.last_error ? `<details style="margin-top:8px"><summary>Aakhri error (${esc(when(a.last_error_time))})</summary><pre style="white-space:pre-wrap;font-size:12.5px">${esc(a.last_error)}</pre></details>` : ""}
    </div>`;
  const checks = h.checks.slice().sort((a, b) => order[a.level] - order[b.level]).map((c) => `
    <div class="row"><div style="width:70px">${pill(c.level, icon[c.level])}</div><div class="main"><div class="title">${esc(c.title)} <span class="sub">· ${esc(c.bot)}</span></div><div class="meta" style="font-size:13.5px">${esc(c.detail)}</div></div></div>`).join("");
  const timers = h.timers.map((t) => `
    <div class="row"><div class="main"><div class="title">${esc(t.title)}</div><div class="meta">${esc(t.info)}</div>
      ${t.state ? `<div class="meta">Aakhri dafa: ${esc(t.state.last_day || "–")} · ${esc({ sent: "email bheji", quiet: "kuch nahi hua, email nahi", off: "band", already: "pehle ho chuki" }[t.state.last_status] || t.state.last_status || "–")}</div>` : ""}</div></div>`).join("");
  const flags = m.flags.map((f) => `<div class="row"><div class="main"><div class="title">${esc(f.scope)}: ${esc(f.reason)} ${f.force_exit ? pill("bad", "trade band ki") : pill("warn", "nayi buy band")}</div><div class="meta">${esc(when(f.until))} tak</div><div class="meta" style="white-space:pre-wrap">${esc(f.details)}</div></div></div>`).join("");
  const alerts = m.alerts.slice(0, 15).map((a) => `<div class="row"><div class="main"><div class="title">${esc(a.scope)}: ${esc(a.reason)} ${a.force_exit ? pill("bad", "bahar nikla") : a.scope === "info" ? pill("info", "sirf record") : pill("warn", "buy roki")}</div><div class="meta">${esc(when(a.time))}</div><div class="meta" style="white-space:pre-wrap">${esc(a.details)}</div></div></div>`).join("");
  const skips = m.skip_counts.map((s) => `<div>${esc(s.reason)}</div><div>${s.count}</div>`).join("");
  const statusPill = (s) => pill(s === "sent" ? "good" : s === "failed" ? "bad" : "warn", s === "sent" ? "Gayi" : s === "failed" ? "Fail" : "Nahi bheji");
  const emails = h.emails.map((e) => `<div class="row"><div class="main"><div class="title">${esc(e.subject)}</div><div class="meta">${esc(when(e.time))} · ${esc(e.agent || "")}</div>${e.error ? `<div class="meta neg">${esc(e.error)}</div>` : ""}</div><div class="side">${statusPill(e.status)}</div></div>`).join("");
  const c = h.counts;
  const btcAgents = h.agents.filter((a) => a.bot === "BTC bot").map(agentCard).join("");
  const multiAgents = h.agents.filter((a) => a.bot === "Multi-coin").map(agentCard).join("");
  const picksAgents = h.agents.filter((a) => a.bot === "Picks bot").map(agentCard).join("");
  const dataAgents = h.agents.filter((a) => a.bot === "Data").map(agentCard).join("");
  const bk = m.backup;
  const D = h.data || { sources: [], latest: {} };
  const L = D.latest;
  const big = (v) => (v == null ? "–" : v >= 1e9 ? `$${num(v / 1e9, 2)}B` : v >= 1e6 ? `$${num(v / 1e6, 1)}M` : usd(v, 0));
  const srcState = { ok: ["good", "OK"], warn: ["warn", "Abhi ghalti"], failing: ["bad", "Band"], blocked: ["warn", "Blocked"] };
  const srcVal = (v) => Object.entries(v || {}).map(([k, x]) => `${esc(k)}: ${esc(typeof x === "number" ? num(x, Math.abs(x) < 1 ? 5 : 0) : x)}`).join(" · ");
  const srcRows = D.sources.map((r) => `<tr><td>${esc(r.group)}</td><td>${esc(r.source)}</td><td>${pill(...srcState[r.state])}</td><td>${esc(ago(r.last_ok))}</td><td class="sub">${r.error ? esc(r.error) : srcVal(r.values)}</td></tr>`).join("");
  const etf = L.etf || {};
  const fg = L.fear_greed || {};
  const dataCard = `<div class="card span-12"><div class="card-head"><h2>Data sources</h2><span class="sub">${D.sources.filter((r) => r.state === "ok").length} / ${D.sources.length} OK</span></div>
      <div class="kv">
        <div>Total open interest (30 coins, 3 exchanges)</div><div>${big(L.total_oi_usd)} <span class="sub">(BTC ${big(L.btc_oi_usd)}, ${esc(ago(L.futures_time))})</span></div>
        <div>BTC funding (OI-weighted)</div><div>${L.btc_funding == null ? "–" : pct(L.btc_funding * 100, 4)} · long/short ${L.btc_long_short == null ? "–" : num(L.btc_long_short, 2)}</div>
        <div>Liquidations ${L.liq_hours < 24 ? `(${L.liq_hours} ghante)` : "24h"}</div><div>Long ${big(L.liq_long_24h)} · Short ${big(L.liq_short_24h)}</div>
        <div>ETF flow (${esc(etf.date || "–")})</div><div>${etf.btc_musd == null ? "–" : `BTC ${signedUsd(etf.btc_musd)}M · ETH ${etf.eth_musd == null ? "–" : signedUsd(etf.eth_musd) + "M"}`}</div>
        <div>Fear &amp; Greed</div><div>${fg.value == null ? "–" : `${fg.value} (${esc(fg.label)})`}</div>
        <div>Aaj ki headlines</div><div>${L.headlines_today ?? "–"}</div>
      </div>
      <details style="margin-top:10px"><summary>Har source (${D.sources.length})</summary><div class="table-wrap"><table><tr><th>Kya</th><th>Source</th><th>Haal</th><th>Aakhri data</th><th>Detail</th></tr>${srcRows || `<tr><td colspan="5" class="empty">Abhi koi record nahi.</td></tr>`}</table></div></details></div>`;
  return {
    html: `<div class="grid">
      <div class="card stat span-3"><div class="label">Agents</div><div class="value" style="font-size:22px">${c.Active} / ${h.agents.length} chal rahe</div><div class="delta sub">Error ${c.Error} · Ruke ${c.Stopped + c.Pending}</div></div>
      <div class="card stat span-3"><div class="label">Multi-coin nayi trades</div><div class="value" style="font-size:20px">${m.paused ? "Ruki hui (PAUSE)" : flags ? "Abhi ruki (alert)" : "Khuli"}</div><div class="delta sub">Stop warnings: ${m.stop_warnings.length}</div></div>
      <div class="card stat span-3"><div class="label">Aakhri faisla (multi)</div><div class="value" style="font-size:20px">${m.decisions_age_seconds == null ? "–" : esc(ago(new Date(Date.now() - m.decisions_age_seconds * 1000).toISOString()))}</div><div class="delta sub">har minute</div></div>
      <div class="card stat span-3"><div class="label">Aakhri backup</div><div class="value" style="font-size:20px">${esc(ago(bk.time))}</div><div class="delta sub">${bk.time ? esc(when(bk.time)) : "bash backup/take_backup.sh"}</div></div>
      <div class="card span-12 notice" style="border:0">System mein ${h.agents.length} agents hain: ${["BTC bot", "Multi-coin", "Picks bot", "Data"].map((b) => `${b} ke ${h.agents.filter((a) => a.bot === b).length}`).join(", ")}. Sab har waqt chalte hain. Do timer (raat ki report, backup yaad-dihani) din mein ek dafa chalte hain, aur ye dashboard website. <b>Active</b> = theek · <b>Error</b> = chal raha magar ghalti · <b>Stopped</b> = ruk gaya (server par check) · <b>Pending</b> = abhi pehli baar nahi chala</div>
      <div class="card span-12"><h2>Situation (dono bots)</h2><div class="list">${checks}</div></div>
      ${dataCard}
      ${flags ? `<div class="card span-12" style="border-color:var(--bad-mark)"><h2>Abhi active alerts</h2><div class="list">${flags}</div></div>` : ""}
      <div class="card span-12"><h2>BTC bot ke agents</h2></div>
      ${btcAgents}
      <div class="card span-12"><h2>Multi-coin ke agents</h2></div>
      ${multiAgents}
      ${picksAgents ? `<div class="card span-12"><h2>Picks bot ke agents</h2></div>${picksAgents}` : ""}
      ${dataAgents ? `<div class="card span-12"><h2>Data recorder</h2></div>${dataAgents}` : ""}
      <div class="card span-6"><h2>Timers aur website</h2><div class="list">${timers}</div></div>
      <div class="card span-6"><h2>Signal aaya magar trade nahi hui: kyun</h2>${skips ? `<div class="kv">${skips}</div>` : `<div class="empty">Koi signal chhora nahi gaya.</div>`}</div>
      <div class="card span-6"><h2>Alerts ka record (multi)</h2><div class="list">${alerts || `<div class="empty">Koi alert nahi aaya.</div>`}</div></div>
      <div class="card span-12"><details><summary><b>Emails</b> (aakhri ${h.emails.length}, kholne ke liye click)</summary><div class="list" style="margin-top:8px">${emails || `<div class="empty">Koi email nahi.</div>`}</div></details></div>
    </div>`,
  };
};

// ---------- start ----------
(async function start() {
  const fromHash = location.hash.slice(1);
  let saved = null;
  try { saved = localStorage.getItem("tab"); } catch (_) {}
  state.tab = TABS.some(([id]) => id === fromHash) ? fromHash : TABS.some(([id]) => id === saved) ? saved : "multi";
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  try {
    const me = await api("/api/me");
    if (me.user) showApp(); else showLogin();
  } catch (_) { showLogin(); }
})();
