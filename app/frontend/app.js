"use strict";

const api = (path, opts) => fetch(path, opts).then(async r => {
  if (r.status === 401) location.href = "/login";      // the session has ended
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
});
const $ = id => document.getElementById(id);
const fmt = (v, d = 1) => (v == null || Number.isNaN(v) ? "–" : Number(v).toFixed(d));
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const today = new Date().toLocaleDateString("en-CA");

// Street light: dark areas are quiet, bright areas have more predicted crimes
const LIGHT = [[0, "#24405f"], [3, "#4d4a55"], [6, "#7d5a3c"], [10, "#b87a33"], [15, "#e8993a"], [22, "#ffbd5c"], [32, "#ffe6b0"]];
const ERROR = [[-8, "#4aa3f0"], [-3, "#3a6f9f"], [0, "#3b4f66"], [3, "#a65458"], [8, "#f26d6d"]];
const METERS = 170;                                     // height of one predicted crime on the map

// What people use in the app. Sends an event name and an area/date/view, nothing personal; errors are ignored on purpose.
function track(event, extra = {}) {
  if (state.guest) return;                              // visitors without an account are not recorded
  fetch("/api/events", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ event, ...extra }) }).catch(() => {});
}

const state = { range: "month", metric: "predicted", day: null, data: null, outlook: null, names: {}, area: null, shown: {}, playing: null, chart: null, ready: false };

const utc = s => new Date(s + "T12:00:00Z");
const say = (s, o) => utc(s).toLocaleDateString("en-US", { timeZone: "UTC", ...o });
const addDays = (s, n) => { const d = utc(s); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };

// ---------------------------------------------------------------- map

const map = new maplibregl.Map({
  container: "map", attributionControl: { compact: true }, maxPitch: 70, minZoom: 8,
  center: [-87.69, 41.84], zoom: 8.8, pitch: 0, bearing: 0,
  style: {
    version: 8,
    sources: { city: { type: "vector", url: "https://tiles.openfreemap.org/planet" } },
    layers: [
      { id: "land", type: "background", paint: { "background-color": "#0f2339" } },
      { id: "water", type: "fill", source: "city", "source-layer": "water", paint: { "fill-color": "#0a1a2c" } },
      { id: "roads", type: "line", source: "city", "source-layer": "transportation", filter: ["in", ["get", "class"], ["literal", ["motorway", "trunk", "primary", "secondary"]]],
        paint: { "line-color": ["match", ["get", "class"], ["motorway", "trunk"], "#4a5f78", "#203a56"], "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.5, 13, 2.5] } },
    ],
  },
});
const styleReady = new Promise(ok => map.once("style.load", ok));      // registered at once: the event can fire before the data arrives
map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-left");
const tip = new maplibregl.Popup({ closeButton: false, closeOnClick: false, className: "tip", offset: 14 });

const ramp = (stops, input) => ["interpolate", ["linear"], input, ...stops.flat()];
const value = ["coalesce", ["feature-state", "v"], 0];

function addAreas(geo) {
  map.addSource("areas", { type: "geojson", data: { ...geo, features: geo.features.map(f => ({ ...f, id: f.properties.area })) } });
  map.addLayer({ id: "glow", type: "line", source: "areas", paint: { "line-color": "#ffb44c", "line-width": 14, "line-blur": 14, "line-opacity": ["case", ["boolean", ["feature-state", "hot"], false], 0.55, 0] } });
  map.addLayer({ id: "blocks", type: "fill-extrusion", source: "areas", paint: {
    "fill-extrusion-color": ramp(LIGHT, value), "fill-extrusion-opacity": 0.93, "fill-extrusion-vertical-gradient": true,
    "fill-extrusion-height": ["*", ["abs", value], METERS] } });
  map.on("mousemove", "blocks", e => {
    const a = e.features[0].properties.area, row = state.data?.areas.find(x => x.area === a);
    map.getCanvas().style.cursor = "pointer";
    if (row) tip.setLngLat(e.lngLat).setHTML(`<b>${row.name}</b><span>${fmt(row.predicted)} predicted${row.actual != null ? `, ${fmt(row.actual, 0)} actual` : ""}</span>`).addTo(map);
  });
  map.on("mouseleave", "blocks", () => { map.getCanvas().style.cursor = ""; tip.remove(); });
  map.on("click", "blocks", e => showArea(e.features[0].properties.area));
}

// Every area eases from the height it has now to the new one. delay(area) lets the first view rise from south to north.
let frame = 0;
function raise(target, ms = 650, delay = () => 0) {
  cancelAnimationFrame(frame);
  const from = { ...state.shown }, t0 = performance.now(), areas = Object.keys(target);
  const step = now => {
    let moving = false;
    for (const a of areas) {
      const k = calm ? 1 : Math.min(1, Math.max(0, (now - t0 - delay(a)) / ms)), e = 1 - (1 - k) ** 3;
      if (k < 1) moving = true;
      state.shown[a] = (from[a] ?? 0) + (target[a] - (from[a] ?? 0)) * e;
      if (map.getSource("areas")) map.setFeatureState({ source: "areas", id: Number(a) }, { v: state.shown[a] });
    }
    if (moving) frame = requestAnimationFrame(step);
  };
  frame = requestAnimationFrame(step);
}

function paint(ms, delay) {
  const pick = a => (state.metric === "actual" ? a.actual : state.metric === "error" ? a.predicted - a.actual : a.predicted) ?? 0;
  if (map.getLayer("blocks")) {
    map.setPaintProperty("blocks", "fill-extrusion-color", ramp(state.metric === "error" ? ERROR : LIGHT, value));
    for (const a of state.data.areas) map.setFeatureState({ source: "areas", id: a.area }, { hot: state.area ? a.area === state.area : a.hotspot && state.metric === "predicted" });
  }
  raise(Object.fromEntries(state.data.areas.map(a => [a.area, pick(a)])), ms, delay);
  const stops = state.metric === "error" ? ERROR : LIGHT;
  $("legend").innerHTML = `<span>${{ predicted: "Predicted crimes in one day", actual: "Actual crimes in one day", error: "Predicted minus actual" }[state.metric]}</span>
    <i style="background:linear-gradient(90deg,${stops.map(([v, c]) => `${c} ${100 * (v - stops[0][0]) / (stops.at(-1)[0] - stops[0][0])}%`).join(",")})"></i>
    <span class="ends"><b>${stops[0][0]}</b><b>${stops.at(-1)[0]}${state.metric === "error" ? "" : "+"}</b></span>`;
}

// ---------------------------------------------------------------- side panel

let countFrame = 0;
function countTo(el, to) {
  cancelAnimationFrame(countFrame);
  const from = Number(el.textContent) || 0, t0 = performance.now(), ms = calm ? 0 : 650;
  const step = now => {
    const k = ms ? Math.min(1, (now - t0) / ms) : 1;
    el.textContent = Math.round(from + (to - from) * (1 - (1 - k) ** 3));
    if (k < 1) countFrame = requestAnimationFrame(step);
  };
  countFrame = requestAnimationFrame(step);
}

// Rows slide to their new rank, so a change of order can be followed
function renderRanking() {
  const list = $("ranking"), d = state.data;
  const top = d.areas.filter(a => a.hotspot).sort((a, b) => a.rank - b.rank), max = Math.max(...top.map(a => a.predicted));
  const before = new Map([...list.children].map(li => [li.dataset.area, li.getBoundingClientRect().top]));
  const old = new Map([...list.children].map(li => [li.dataset.area, li]));
  list.replaceChildren(...top.map(a => {
    const li = old.get(String(a.area)) ?? Object.assign(document.createElement("li"), { innerHTML: '<button><span class="rk"></span><span class="nm"></span><span class="ac"></span><b></b><i></i></button>' });
    li.dataset.area = a.area;
    li.querySelector(".rk").textContent = a.rank;
    li.querySelector(".nm").textContent = a.name;
    li.querySelector(".ac").textContent = a.actual != null ? `${fmt(a.actual, 0)} actual` : "";
    li.querySelector("b").textContent = fmt(a.predicted);
    li.querySelector("i").style.transform = `scaleX(${a.predicted / max})`;
    return li;
  }));
  if (!calm) for (const li of list.children) {
    const y = before.has(li.dataset.area) ? before.get(li.dataset.area) - li.getBoundingClientRect().top : 24;
    if (y) li.animate([{ transform: `translateY(${y}px)`, opacity: before.has(li.dataset.area) ? 1 : 0 }, { transform: "none", opacity: 1 }], { duration: 450, easing: "cubic-bezier(.2,.8,.2,1)" });
  }
}

function renderHeadline() {
  const d = state.data;
  $("dayName").textContent = d.date === today ? "Today, " + say(d.date, { month: "long", day: "numeric" }) : say(d.date, { weekday: "long", month: "long", day: "numeric" });
  countTo($("cityTotal"), state.metric === "actual" ? d.city_actual : d.city_predicted);
  $("totalUnit").textContent = state.metric === "actual" ? "crimes reported in the city" : d.kind === "backtest" ? "crimes predicted in the city" : "crimes expected in the city";
  $("dayKind").textContent = { forecast: "Next day after the latest data.", projection: `Projection, ${d.steps_ahead} days after the latest data (${say(d.latest_data, { month: "short", day: "numeric" })}).`,
    backtest: d.city_actual != null ? `${fmt(d.city_actual, 0)} were reported. ${d.top10_hits} of the ten areas were right.` : "" }[d.kind];
}

function render(ms, delay) {
  const past = state.data.kind === "backtest";
  document.querySelectorAll("#metric button").forEach(b => { b.disabled = !past && b.dataset.m !== "predicted"; });
  if (!past) state.metric = "predicted";
  document.querySelectorAll("#metric button").forEach(b => b.classList.toggle("on", b.dataset.m === state.metric));
  document.querySelectorAll("#days [data-date]").forEach(el => el.classList.toggle("sel", el.dataset.date === state.day));
  paint(ms, delay); renderHeadline(); renderRanking();
}

async function loadDay(day, ms, delay) {
  let data;
  try { data = await api("/api/forecast?date=" + day); } catch (e) { $("dayKind").textContent = e.message; return; }
  state.data = data; state.day = data.date;
  Object.assign($("day"), { value: data.date, min: data.first_date, max: data.last_date });
  render(ms, delay);
  if (state.area) showArea(state.area, false);
}
function chooseDay(day) { stop(false); track("date_chosen", { date: day }); return loadDay(day); }

async function showArea(area, opened = true) {
  if (opened) { stop(); track("area_opened", { area }); }
  state.area = area;
  const h = await api(`/api/areas/${area}/history?days=90`), row = state.data.areas.find(a => a.area === area);
  if (state.area !== area) return;
  $("hotspots").hidden = $("weeks").hidden = true; $("area").hidden = false;
  $("areaTitle").textContent = h.name;
  $("areaLine").textContent = `${fmt(row.predicted)} crimes predicted, rank ${row.rank} of 77` + (row.actual != null ? `. ${fmt(row.actual, 0)} were reported.` : ".");
  if (opened || !state.chart) drawChart(h);
  const names = { lag_1: "Latest day", lag_7: "Same day the week before", sum_7: "Last 7 days", sum_30: "Last 30 days", sum_90: "Last 90 days", trend_7_30: "Week against month (1 = stable)", share_theft: "Theft share",
    share_battery: "Battery share", share_criminal_damage: "Damage share", share_narcotics: "Narcotics share", share_assault: "Assault share", share_domestic: "Domestic share" };
  $("featTable").innerHTML = "<tbody>" + Object.entries(names).map(([k, n]) => `<tr><td>${n}</td><td class="num">${k.startsWith("share") ? fmt(100 * h.features[k], 0) + "%" : fmt(h.features[k], k === "trend_7_30" ? 2 : 0)}</td></tr>`).join("") + "</tbody>";
  paint(300);
  if (opened) {
    $("side").scrollTo({ top: 0 });
    const box = new maplibregl.LngLatBounds();
    const walk = c => (typeof c[0] === "number" ? box.extend(c) : c.forEach(walk));
    walk(state.geo.features.find(f => f.properties.area === area).geometry.coordinates);
    map.flyTo({ center: box.getCenter(), zoom: 11.2, pitch: 58, bearing: -24, duration: calm ? 0 : 1600, padding: pads() });
  }
}

function drawChart(h) {
  state.chart?.destroy();
  const labels = [...h.dates, h.forecast.date], line = (label, data, color, extra) => ({ label, data, borderColor: color, backgroundColor: color, borderWidth: 2, pointRadius: 0, tension: .25, ...extra });
  state.chart = new Chart($("areaChart"), { type: "line", data: { labels, datasets: [
    line("Model, one day ahead", [...h.predicted, h.forecast.predicted], "#ffb44c", { pointRadius: labels.map((_, i) => (i === labels.length - 1 ? 4 : 0)) }),
    line("Actual", [...h.actual, null], "#dfe9f3", { borderWidth: 1.2, tension: 0 }), line("Same day last week", [...h.baseline, null], "#6f8dab", { borderWidth: 1, borderDash: [4, 3], hidden: true })] },
    options: { maintainAspectRatio: false, animation: calm ? false : { duration: 900 }, interaction: { mode: "index", intersect: false }, color: "#a9bdd1",
      plugins: { legend: { labels: { boxWidth: 10, boxHeight: 2, font: { family: "Public Sans", size: 12 } } }, tooltip: { callbacks: { title: i => say(i[0].label, { weekday: "short", month: "short", day: "numeric" }) } } },
      scales: { x: { ticks: { maxTicksLimit: 4, color: "#a9bdd1", callback(v) { return say(this.getLabelForValue(v), { month: "short", day: "numeric" }); } }, grid: { display: false }, border: { color: "#2b4a69" } },
        y: { beginAtZero: true, ticks: { maxTicksLimit: 5, color: "#a9bdd1" }, grid: { color: "#1d3a57" }, border: { display: false } } } } });
}

function closeArea() {
  state.area = null; state.chart?.destroy(); state.chart = null;
  $("area").hidden = true; $("hotspots").hidden = false; $("weeks").hidden = state.range !== "month";
  paint(300); home(1200);
}

// ---------------------------------------------------------------- days and time-lapse

function weekRows(o) {
  const rows = [];
  for (let i = 0; i < o.days.length; i += 7) {
    const days = o.days.slice(i, i + 7), sums = days[0].areas.map((_, a) => days.reduce((t, d) => t + d.areas[a], 0));
    const top = sums.map((v, a) => [v, a + 1]).sort((x, y) => y[0] - x[0]).slice(0, 3).map(([, a]) => state.names[a] ?? "Area " + a);
    const short = { month: "short", day: "numeric" };
    rows.push(`<tr><td>${say(days[0].date, short)} to ${say(days.at(-1).date, short)}</td><td class="num"><b>${fmt(sums.reduce((a, b) => a + b, 0), 0)}</b></td><td>${top.join(", ")}</td></tr>`);
  }
  return rows.join("");
}

async function loadOutlook() {
  const o = state.outlook = await api("/api/forecast/multi?days=" + (state.range === "month" ? 31 : 8));
  $("days").className = "days " + state.range;
  $("days").innerHTML = o.days.map(d => {
    const w = utc(d.date).getUTCDay();
    return `<button data-date="${d.date}" class="${w === 0 || w === 6 ? "we" : ""} ${d.date === state.day ? "sel" : ""}" aria-label="${say(d.date, { weekday: "long", month: "long", day: "numeric" })}, ${fmt(d.city_predicted, 0)} crimes"><span>${say(d.date, { weekday: state.range === "month" ? "narrow" : "short" })}</span><b>${utc(d.date).getUTCDate()}</b><em>${fmt(d.city_predicted, 0)}</em></button>`;
  }).join("");
  $("weekBody").innerHTML = weekRows(o);
  $("weeks").hidden = state.range !== "month" || state.area != null;
}

// Shows one day from the numbers already loaded, without asking the server
function showStep(d) {
  const order = d.areas.map((p, i) => [p, i]).sort((a, b) => b[0] - a[0] || a[1] - b[1]), rank = [];
  order.forEach(([, i], k) => { rank[i] = k + 1; });
  state.day = d.date;
  state.data = { ...state.data, date: d.date, kind: d.step === 1 ? "forecast" : "projection", steps_ahead: d.step, latest_data: state.outlook.latest_data, city_predicted: d.city_predicted, city_actual: null,
    areas: d.areas.map((p, i) => ({ area: i + 1, name: state.names[i + 1] ?? "Area " + (i + 1), predicted: p, rank: rank[i], hotspot: rank[i] <= 10 })) };
  render(800);
}

function play() {
  if (state.area) closeArea();
  track("timelapse_played");
  const days = state.outlook.days;
  let i = days.findIndex(d => d.date === state.day);
  if (i < 0 || i === days.length - 1) i = -1;
  $("playIcon").setAttribute("d", "M6 4h4v16H6zM14 4h4v16h-4z");
  $("play").setAttribute("aria-label", "Pause");
  if (!calm) map.easeTo({ bearing: map.getBearing() + 34, duration: (days.length - i) * 1000, easing: t => t });
  const next = () => { if (++i >= days.length) return stop(); showStep(days[i]); state.playing = setTimeout(next, 1000); };
  next();
}
function stop(reload = true) {
  if (!state.playing) return;
  clearTimeout(state.playing); state.playing = null; map.stop();
  $("playIcon").setAttribute("d", "M7 4l13 8-13 8z");
  $("play").setAttribute("aria-label", "Play the coming days");
  if (reload) loadDay(state.day);
}

// ---------------------------------------------------------------- start

const wide = () => innerWidth > 900;
const pads = () => (wide() ? { left: 0, right: 0, top: 60, bottom: 0 } : { left: 0, right: 0, top: 30, bottom: 0 });
const home = ms => map.flyTo({ center: [-87.7, 41.825], zoom: wide() ? Math.min(10.4, 9.95 + Math.log2(innerHeight / 900)) : 9, pitch: 54, bearing: -20, duration: calm ? 0 : ms, padding: pads() });

async function init() {
  const me = await api("/api/me");
  state.guest = me.role === "guest";
  $("who").textContent = state.guest ? "" : me.org; $("adminLink").hidden = me.role !== "admin";
  $("logout").hidden = $("usageNote").hidden = state.guest; $("signin").hidden = !state.guest;
  track("page_opened");
  $("whatifForm").date.value = today;
  const [health, geo] = await Promise.all([api("/api/health"), api("/api/areas.geojson")]);
  state.geo = geo;
  state.names = Object.fromEntries(geo.features.map(f => [f.properties.area, f.properties.name]));
  $("fresh").textContent = `Crime data complete until ${say(health.last_complete_day, { month: "long", day: "numeric" })}. The city publishes it 7 to 10 days late.` + (health.refresh_error ? " The last update failed, so this is saved data." : "");
  await loadOutlook();
  await styleReady;
  addAreas(geo);
  const lat = Object.fromEntries(geo.features.map(f => { let y = 0, n = 0; const walk = c => (typeof c[0] === "number" ? (y += c[1], n++) : c.forEach(walk)); walk(f.geometry.coordinates); return [f.properties.area, y / n]; }));
  home(3200);
  await loadDay(state.outlook.days[0].date, 1100, a => 300 + (lat[a] - 41.65) * 4500);     // the city lights up from south to north
  const b = await api("/api/backtest");
  $("quality").innerHTML = `<h2>How good is it?</h2><p class="kind">Over the last ${b.days} known days, the forecast for one area was off by <b>${fmt(b.model.mae, 1)}</b> crimes a day on average. Repeating last week would be off by ${fmt(b.baseline.mae, 1)}. It found <b>${fmt(b.model.top10_hit_rate * 10, 1)}</b> of the ten busiest areas.</p>`;
}

$("days").addEventListener("click", e => { const el = e.target.closest("[data-date]"); if (el) chooseDay(el.dataset.date); });
$("day").addEventListener("change", e => e.target.value && chooseDay(e.target.value));
$("play").addEventListener("click", () => (state.playing ? stop() : play()));
$("ranking").addEventListener("click", e => { const li = e.target.closest("li"); if (li) showArea(Number(li.dataset.area)); });
$("closeArea").addEventListener("click", closeArea);
document.querySelectorAll("#range button").forEach(b => b.addEventListener("click", () => {
  if (state.range === b.dataset.r) return;
  stop(); state.range = b.dataset.r;
  document.querySelectorAll("#range button").forEach(x => x.classList.toggle("on", x === b));
  track("range_changed", { value: state.range });
  loadOutlook().catch(e => { $("dayKind").textContent = e.message; });
}));
document.querySelectorAll("#metric button").forEach(b => b.addEventListener("click", () => { track("view_changed", { value: b.dataset.m }); state.metric = b.dataset.m; render(); }));
document.addEventListener("keydown", e => {
  if (e.target.closest("input, summary") || !state.data) return;
  if (e.key === "Escape" && state.area) closeArea();
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") { const d = addDays(state.day, e.key === "ArrowLeft" ? -1 : 1); if (!e.target.closest("#map") && d >= state.data.first_date && d <= state.data.last_date) chooseDay(d); }
});
$("whatifForm").addEventListener("submit", async e => {
  e.preventDefault();
  const { date, ...f } = Object.fromEntries(new FormData(e.target)), features = Object.fromEntries(Object.entries(f).map(([k, v]) => [k, Number(v)]));
  features.trend_7_30 = features.sum_30 > 0 ? (features.sum_7 / 7) / (features.sum_30 / 30) : 1;
  try {
    const r = await api("/api/predict", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ features, date }) });
    track("whatif_used");
    $("whatifOut").textContent = `${fmt(r.prediction)} crimes predicted that day`;
  } catch (err) { $("whatifOut").textContent = err.message; }
});
$("logout").addEventListener("click", async () => { await fetch("/api/logout", { method: "POST" }); location.href = "/login"; });

init().catch(e => { $("fatal").hidden = false; $("fatal").textContent = `The forecast could not be loaded: ${e.message}. Reload the page to try again.`; });
