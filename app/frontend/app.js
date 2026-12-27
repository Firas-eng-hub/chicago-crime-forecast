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
const USUAL = [[-4, "#4aa3f0"], [-1, "#3a5f80"], [0, "#33475d"], [1, "#6b5a48"], [4, "#ffb44c"]];
const SCALE = { predicted: LIGHT, actual: LIGHT, error: ERROR, usual: USUAL };
const METERS = 170;                                     // height of one predicted crime on the map

// What people use in the app. Sends an event name and an area/date/view, nothing personal; errors are ignored on purpose.
function track(event, extra = {}) {
  if (state.guest) return;                              // visitors without an account are not recorded
  fetch("/api/events", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ event, ...extra }) }).catch(() => {});
}

const state = { range: "month", metric: "predicted", when: "coming", saved: [], guest: false, hours: null, day: null, data: null, outlook: null, names: {}, area: null, shown: {}, playing: null, chart: null, ready: false };

const utc = s => new Date(s + "T12:00:00Z");
const say = (s, o) => utc(s).toLocaleDateString("en-US", { timeZone: "UTC", ...o });
const diff = a => a.predicted - a.usual;                // usual = average of the reported crimes over 28 days
const plain = v => (Math.abs(v) < 0.95 ? "about as usual" : `${fmt(Math.abs(v))} ${v > 0 ? "more" : "fewer"} than usual`);
const signed = v => (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v));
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
    if (row) tip.setLngLat(e.lngLat).setHTML(`<b>${row.name}</b><span>${fmt(row.predicted)} expected${row.actual != null ? `, ${fmt(row.actual, 0)} reported` : ""}, ${plain(diff(row))}</span>`).addTo(map);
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
  const pick = a => ({ actual: a.actual, error: a.predicted - a.actual, usual: diff(a) }[state.metric] ?? a.predicted) ?? 0;
  if (map.getLayer("blocks")) {
    map.setPaintProperty("blocks", "fill-extrusion-color", ramp(SCALE[state.metric], value));
    map.setPaintProperty("blocks", "fill-extrusion-height", ["*", ["abs", value], state.metric === "usual" ? 4 * METERS : METERS]);   // small differences stay visible
    for (const a of state.data.areas) map.setFeatureState({ source: "areas", id: a.area }, { hot: state.area ? a.area === state.area : state.metric === "usual" ? Math.abs(diff(a)) >= 2 : a.hotspot && state.metric === "predicted" });
  }
  raise(Object.fromEntries(state.data.areas.map(a => [a.area, pick(a)])), ms, delay);
  const stops = SCALE[state.metric], both = stops[0][0] < 0;
  const past = state.data.kind === "backtest";
  $("viewNote").textContent = { predicted: past ? "Crimes the model expected, using only the days before." : "Crimes the model expects on this day.", actual: "Crimes really reported on this day.",
    error: "Expected minus reported. Red is too high, blue is too low.", usual: `Expected, minus the average of the 28 ${past ? "days before" : "latest known days"}.` }[state.metric];
  $("legend").innerHTML = `<i style="background:linear-gradient(90deg,${stops.map(([v, c]) => `${c} ${100 * (v - stops[0][0]) / (stops.at(-1)[0] - stops[0][0])}%`).join(",")})"></i>
    <span class="ends"><b>${{ usual: "4 fewer", error: "8 too low" }[state.metric] ?? stops[0][0]}</b>${both ? "<b>0</b>" : ""}<b>${{ usual: "4 more", error: "8 too high" }[state.metric] ?? stops.at(-1)[0] + "+ crimes"}</b></span>`;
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
  const list = $("ranking"), d = state.data, odd = state.metric === "usual";
  const top = odd ? [...d.areas].sort((a, b) => Math.abs(diff(b)) - Math.abs(diff(a))).slice(0, 10) : d.areas.filter(a => a.hotspot).sort((a, b) => a.rank - b.rank);
  const size = a => (odd ? Math.abs(diff(a)) : a.predicted), max = Math.max(...top.map(size));
  list.classList.toggle("odd", odd);
  $("listTitle").textContent = odd ? "Furthest from usual" : "Ten areas to watch";
  $("listNote").hidden = !odd;
  $("listNote").textContent = `Usual is the average of the crimes reported per day over the 28 ${d.kind === "backtest" ? "days before" : "latest known days"}. Small differences are normal, so read this as a hint.`;
  const before = new Map([...list.children].map(li => [li.dataset.area, li.getBoundingClientRect().top]));
  const old = new Map([...list.children].map(li => [li.dataset.area, li]));
  list.replaceChildren(...top.map(a => {
    const li = old.get(String(a.area)) ?? Object.assign(document.createElement("li"), { innerHTML: '<button><span class="rk"></span><span class="nm"></span><span class="ac"></span><b></b><i></i></button>' });
    li.dataset.area = a.area;
    li.querySelector(".rk").textContent = odd ? "" : a.rank;
    li.querySelector(".nm").textContent = a.name;
    li.querySelector(".ac").textContent = odd ? `${fmt(a.predicted)}, usual ${fmt(a.usual)}` : a.actual != null ? `${fmt(a.actual, 0)} reported` : Math.abs(diff(a)) >= 0.95 ? `${signed(diff(a))} vs usual` : "";
    li.querySelector("b").textContent = odd ? signed(diff(a)) : fmt(a.predicted);
    li.querySelector("i").style.transform = `scaleX(${size(a) / max})`;
    li.querySelector("i").style.background = odd && diff(a) < 0 ? USUAL[0][1] : "";
    return li;
  }));
  if (!calm) for (const li of list.children) {
    const y = before.has(li.dataset.area) ? before.get(li.dataset.area) - li.getBoundingClientRect().top : 24;
    if (y) li.animate([{ transform: `translateY(${y}px)`, opacity: before.has(li.dataset.area) ? 1 : 0 }, { transform: "none", opacity: 1 }], { duration: 450, easing: "cubic-bezier(.2,.8,.2,1)" });
  }
}

// ---------------------------------------------------------------- my areas

const store = { key: () => "myAreas:" + state.account, load() { try { const v = JSON.parse(localStorage.getItem(this.key())); return Array.isArray(v) ? v.filter(a => a >= 1 && a <= 77) : []; } catch { return []; } },
  save() { try { localStorage.setItem(this.key(), JSON.stringify(state.saved)); } catch { /* private window: kept until the page is closed */ } } };
const starred = a => state.saved.includes(a);
function dressStar(el, a) {
  const on = starred(a), text = `${on ? "Remove" : "Keep"} ${state.names[a]} ${on ? "from" : "in"} my areas`;
  el.dataset.star = a; el.setAttribute("aria-pressed", on); el.setAttribute("aria-label", text); el.title = text;
  el.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.2-4.1 5.8-.8z"/></svg>';
}
function areaRow(a) {
  const li = document.createElement("li"), row = state.data.areas.find(x => x.area === a), open = document.createElement("button"), star = document.createElement("button");
  open.className = "open"; open.dataset.area = a; star.className = "star";
  open.innerHTML = '<span class="nm"></span><b></b><span class="ac"></span>';
  open.querySelector(".nm").textContent = row.name; open.querySelector("b").textContent = fmt(row.predicted);
  open.querySelector(".ac").textContent = `Rank ${row.rank}, ${row.actual != null ? `${fmt(row.actual, 0)} reported` : plain(diff(row))}`;
  dressStar(star, a); li.append(open, star);
  return li;
}
const bare = s => s.toLowerCase().replace(/[^a-z0-9]/g, "");
function matches() {
  const q = bare($("find").value);
  if (!q) return [];
  const hit = Object.entries(state.names).map(([a, n]) => [Number(a), bare(n).indexOf(q)]).filter(([, i]) => i >= 0);
  return hit.sort((x, y) => (x[1] > 0) - (y[1] > 0) || state.names[x[0]].localeCompare(state.names[y[0]])).slice(0, 6).map(([a]) => a);
}
function renderMine() {
  if (!state.data) return;
  const q = $("find").value.trim(), hit = matches();
  $("found").hidden = !q;
  if (q && !hit.length) $("found").innerHTML = '<li class="kind">No area with this name.</li>'; else $("found").replaceChildren(...hit.map(areaRow));
  $("saved").replaceChildren(...state.saved.map(areaRow)); $("saved").hidden = q !== "" || !state.saved.length;
  // Saved areas come first; without any, the search box waits below the list
  if (!q) {
    const mine = $("mine"), typing = document.activeElement === $("find"), ref = state.saved.length ? $("hotspots") : $("area");
    if (mine.nextElementSibling !== ref) { ref.before(mine); if (typing) $("find").focus({ preventScroll: true }); }
  }
  if (state.area) dressStar($("areaStar"), state.area);
}
function toggleStar(a) {
  state.saved = starred(a) ? state.saved.filter(x => x !== a) : [...state.saved, a];
  if (starred(a)) track("area_saved", { area: a });
  store.save();
  const back = document.activeElement?.closest(".rows")?.id;
  renderMine();
  if (back) (document.querySelector(`#${back} [data-star="${a}"]`) ?? $("find")).focus();
}

function renderHeadline() {
  const d = state.data;
  $("dayName").textContent = d.date === today ? "Today, " + say(d.date, { month: "long", day: "numeric" }) : say(d.date, { weekday: "long", month: "long", day: "numeric" });
  countTo($("cityTotal"), state.metric === "actual" ? d.city_actual : d.city_predicted);
  $("totalUnit").textContent = state.metric === "actual" ? "crimes reported in the city" : d.kind === "backtest" ? "crimes had been expected" : "crimes expected in the city";
  $("dayKind").textContent = { forecast: "Next day after the latest data.", projection: `Projection, ${d.steps_ahead} days after the latest data (${say(d.latest_data, { month: "short", day: "numeric" })}).`,
    backtest: d.city_actual != null ? `${fmt(d.city_actual, 0)} were reported. ${d.top10_hits} of the ten areas were right.` : "" }[d.kind] + ` The usual level is ${fmt(d.city_usual, 0)} a day.`;
}

function render(ms, delay) {
  const past = state.data.kind === "backtest";
  document.querySelectorAll("#metric button").forEach(b => { b.hidden = !past && !["predicted", "usual"].includes(b.dataset.m); });
  if (!past && state.metric !== "usual") state.metric = "predicted";
  document.querySelectorAll("#metric button").forEach(b => b.classList.toggle("on", b.dataset.m === state.metric));
  document.querySelectorAll("#days [data-date]").forEach(el => el.classList.toggle("sel", el.dataset.date === state.day));
  paint(ms, delay); renderHeadline(); renderRanking(); renderMine();
}

async function loadDay(day, ms, delay) {
  let data;
  const turn = state.turn = (state.turn ?? 0) + 1;       // a slower answer for an earlier choice must not replace a newer one
  try { data = await api("/api/forecast?date=" + day); } catch (e) { if (turn === state.turn) $("dayKind").textContent = e.message; return; }
  if (turn !== state.turn) return;
  state.data = data; state.day = data.date;
  Object.assign($("day"), { value: data.date, min: data.first_date, max: data.last_date });
  render(ms, delay);
  if (state.area) showArea(state.area, false);
  // The strip follows the chosen day, also when it was picked with the date field
  const when = data.kind === "backtest" ? "past" : "coming";
  if (when !== state.when || (when === "past" && !state.outlook.days.some(d => d.date === state.day))) { state.when = when; await loadOutlook(); }
}
function chooseDay(day) { stop(false); track("date_chosen", { date: day }); return loadDay(day); }

async function showArea(area, opened = true) {
  if (opened) { stop(); track("area_opened", { area }); }
  state.area = area;
  const h = await api(`/api/areas/${area}/history?days=90`), row = state.data.areas.find(a => a.area === area);
  if (state.area !== area) return;
  $("hotspots").hidden = $("weeks").hidden = $("mine").hidden = true; $("area").hidden = false;
  $("areaTitle").textContent = h.name;
  dressStar($("areaStar"), area);
  $("areaLine").textContent = `${fmt(row.predicted)} crimes expected, ${plain(diff(row))} (${fmt(row.usual)} a day). Rank ${row.rank} of 77.` + (row.actual != null ? ` ${fmt(row.actual, 0)} were reported.` : "");
  showHours(area, state.day);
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
    line("Expected by the model", [...h.predicted, h.forecast.predicted], "#ffb44c", { pointRadius: labels.map((_, i) => (i === labels.length - 1 ? 4 : 0)) }),
    line("Really reported", [...h.actual, null], "#dfe9f3", { borderWidth: 1.2, tension: 0 }), line("Same day last week", [...h.baseline, null], "#6f8dab", { borderWidth: 1, borderDash: [4, 3], hidden: true })] },
    options: { maintainAspectRatio: false, animation: calm ? false : { duration: 900 }, interaction: { mode: "index", intersect: false }, color: "#a9bdd1",
      plugins: { legend: { labels: { boxWidth: 10, boxHeight: 2, font: { family: "Public Sans", size: 12 } } }, tooltip: { callbacks: { title: i => say(i[0].label, { weekday: "short", month: "short", day: "numeric" }) } } },
      scales: { x: { ticks: { maxTicksLimit: 4, color: "#a9bdd1", callback(v) { return say(this.getLabelForValue(v), { month: "short", day: "numeric" }); } }, grid: { display: false }, border: { color: "#2b4a69" } },
        y: { beginAtZero: true, ticks: { maxTicksLimit: 5, color: "#a9bdd1" }, grid: { color: "#1d3a57" }, border: { display: false } } } } });
}

const clock = h => h === 0 ? "midnight" : h === 12 ? "noon" : `${h % 12 || 12} ${h < 12 ? "am" : "pm"}`;
async function showHours(area, day) {
  let h;
  try { h = await api(`/api/areas/${area}/hours?date=${day}`); } catch { $("hours").hidden = true; return; }
  if (state.area !== area || state.day !== day) return;
  state.hours?.destroy(); state.hours = null;
  $("hours").hidden = !h.crimes;
  if (!h.crimes) return;
  const b = h.busiest, on = i => (i - b.from + 24) % 24 < 4;
  $("hoursLine").innerHTML = `${{ weekday: "Monday to Friday", weekend: "Saturday and Sunday", all: "All days together" }[h.days]}: most crimes between <b>${clock(b.from)} and ${clock(b.to)}</b>, ${fmt(100 * b.share, 0)}% of the day.`;
  $("hoursNote").textContent = `${h.crimes.toLocaleString("en-US")} reported crimes, ${say(h.from, { month: "short", day: "numeric", year: "numeric" })} to ${say(h.to, { month: "short", day: "numeric", year: "numeric" })}. This is the past, not a forecast. Reports filed at exactly midnight are left out, because the real time is often unknown.`;
  state.hours = new Chart($("hoursChart"), { type: "bar", data: { labels: h.share.map((_, i) => i), datasets: [{ data: h.share.map(x => 100 * x), backgroundColor: h.share.map((_, i) => (on(i) ? "#ffb44c" : "#4d6e8f")), borderRadius: 2, categoryPercentage: 1, barPercentage: .8 }] },
    options: { maintainAspectRatio: false, animation: calm ? false : { duration: 500 }, plugins: { legend: { display: false }, tooltip: { displayColors: false, callbacks: { title: i => `${clock(i[0].dataIndex)} to ${clock((i[0].dataIndex + 1) % 24)}`, label: i => `${fmt(i.parsed.y)}% of the day's crimes` } } },
      scales: { x: { ticks: { autoSkip: false, maxRotation: 0, color: "#a9bdd1", callback: v => (v % 6 ? "" : clock(v)) }, grid: { display: false }, border: { color: "#2b4a69" } }, y: { display: false, beginAtZero: true } } } });
}

function closeArea() {
  state.area = null; state.chart?.destroy(); state.chart = null; state.hours?.destroy(); state.hours = null;
  $("mine").hidden = false;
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
    const last = days[0].city_actual == null ? `<td>${top.join(", ")}</td>` : `<td class="num"><b>${fmt(days.reduce((t, d) => t + d.city_actual, 0), 0)}</b></td>`;
    rows.push(`<tr><td>${say(days[0].date, short)} to ${say(days.at(-1).date, short)}</td><td class="num"><b>${fmt(sums.reduce((a, b) => a + b, 0), 0)}</b></td>${last}</tr>`);
  }
  return rows.join("");
}

async function loadOutlook() {
  const past = state.when === "past", month = state.range === "month", short = { month: "long", day: "numeric" };
  // Past: the window ends at the latest known day, or around an older chosen day
  const end = past && state.day ? addDays(state.day, month ? 15 : 3) : null;
  const known = past && state.outlook?.latest_data;
  const turn = state.strip = (state.strip ?? 0) + 1;
  const o = await api(past ? `/api/forecast/past?days=${month ? 31 : 7}` + (end && end < known ? "&end=" + end : "") : "/api/forecast/multi?days=" + (month ? 31 : 8));
  if (turn !== state.strip) return;                      // a newer choice is already loading
  state.outlook = o;
  document.querySelectorAll("#when button").forEach(b => b.classList.toggle("on", b.dataset.w === state.when));
  $("whenNote").textContent = past ? `Real counts are known until ${say(o.latest_data, short)}.` : "";
  $("play").setAttribute("aria-label", past ? "Play the past days" : "Play the coming days");
  $("weekHead").innerHTML = `<tr><th>Week</th><th class="num">Expected</th>${past ? '<th class="num">Reported</th>' : "<th>Most crimes expected in</th>"}</tr>`;
  $("days").className = "days " + state.range;
  $("days").innerHTML = o.days.map((d, i) => {
    const w = utc(d.date).getUTCDay(), first = utc(d.date).getUTCDate() === 1;
    return `<button data-date="${d.date}" class="${w === 0 || w === 6 ? "we" : ""} ${d.date === state.day ? "sel" : ""} ${first && i ? "newmonth" : ""}" aria-label="${say(d.date, { weekday: "long", month: "long", day: "numeric" })}, ${fmt(d.city_predicted, 0)} crimes expected">${first || !i ? `<small>${say(d.date, { month: "long" })}</small>` : ""}<span>${say(d.date, { weekday: state.range === "month" ? "narrow" : "short" })}</span><b>${utc(d.date).getUTCDate()}</b><em>${fmt(d.city_predicted, 0)}</em></button>`;
  }).join("");
  $("weekBody").innerHTML = weekRows(o);
  $("weeks").hidden = state.range !== "month" || state.area != null;
}

// Shows one day from the numbers already loaded, without asking the server
function showStep(d) {
  const order = d.areas.map((p, i) => [p, i]).sort((a, b) => b[0] - a[0] || a[1] - b[1]), rank = [];
  order.forEach(([, i], k) => { rank[i] = k + 1; });
  state.day = d.date;
  state.data = { ...state.data, date: d.date, kind: d.step === 0 ? "backtest" : d.step === 1 ? "forecast" : "projection", steps_ahead: d.step, latest_data: state.outlook.latest_data, city_predicted: d.city_predicted, city_actual: d.city_actual ?? null,
    top10_hits: d.top10_hits, city_usual: d.city_usual ?? state.outlook.usual.reduce((a, b) => a + b, 0),
    areas: d.areas.map((p, i) => ({ area: i + 1, name: state.names[i + 1] ?? "Area " + (i + 1), predicted: p, usual: (d.usual ?? state.outlook.usual)[i], ...(d.actual && { actual: d.actual[i] }), rank: rank[i], hotspot: rank[i] <= 10 })) };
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
  $("play").setAttribute("aria-label", state.when === "past" ? "Play the past days" : "Play the coming days");
  if (reload) loadDay(state.day);
}

// ---------------------------------------------------------------- start

const wide = () => innerWidth > 900;
const pads = () => (wide() ? { left: 0, right: 0, top: innerHeight < 850 ? 100 : 60, bottom: 0 } : { left: 0, right: 0, top: 30, bottom: 0 });
const home = ms => map.flyTo({ center: [-87.7, 41.825], zoom: wide() ? Math.min(10.4, 9.95 + Math.log2((innerHeight - 148) / 752)) : 9, pitch: 54, bearing: -20, duration: calm ? 0 : ms, padding: pads() });

async function init() {
  const me = await api("/api/me");
  state.guest = me.role === "guest"; state.account = me.account_id; state.saved = store.load();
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
document.addEventListener("click", e => { const s = e.target.closest("[data-star]"); if (s) toggleStar(Number(s.dataset.star)); });
$("mine").addEventListener("click", e => { const b = e.target.closest(".open"); if (b) { $("find").value = ""; renderMine(); showArea(Number(b.dataset.area)); } });
$("find").addEventListener("input", renderMine);
$("find").addEventListener("keydown", e => {
  if (e.key === "Escape") { $("find").value = ""; renderMine(); }
  if (e.key === "Enter" && matches().length) { const a = matches()[0]; $("find").value = ""; renderMine(); showArea(a); }
});
$("closeArea").addEventListener("click", closeArea);
document.querySelectorAll("#range button").forEach(b => b.addEventListener("click", () => {
  if (state.range === b.dataset.r) return;
  stop(); state.range = b.dataset.r;
  document.querySelectorAll("#range button").forEach(x => x.classList.toggle("on", x === b));
  track("range_changed", { value: state.range });
  loadOutlook().catch(e => { $("dayKind").textContent = e.message; });
}));
document.querySelectorAll("#when button").forEach(b => b.addEventListener("click", async () => {
  if (state.when === b.dataset.w) return;
  stop(false); track("range_changed", { value: b.dataset.w });
  const before = state.when;
  try {
    state.when = b.dataset.w; state.day = null;
    await loadOutlook();
    if (state.when !== b.dataset.w) return;
    await loadDay(state.outlook.days.at(state.when === "past" ? -1 : 0).date);
  } catch (e) { state.when = before; $("dayKind").textContent = e.message; }
}));
document.querySelectorAll("#metric button").forEach(b => b.addEventListener("click", () => { track("view_changed", { value: b.dataset.m }); state.metric = b.dataset.m; render(); }));
document.addEventListener("keydown", e => {
  if (e.target.closest("input, summary") || !state.data) return;
  if (e.key === "Escape" && tip3 >= 0) return showTip(-1);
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
    $("whatifOut").textContent = `${fmt(r.prediction)} crimes expected that day`;
  } catch (err) { $("whatifOut").textContent = err.message; }
});
$("logout").addEventListener("click", async () => { await fetch("/api/logout", { method: "POST" }); location.href = "/login"; });

// ---------------------------------------------------------------- three tips on the first visit

const TIPS = [["#map", "Click any area on the map to see its history and its busy hours."], ["#play", "Press play to watch the days go by, one after the other."],
  ["#when", "Open Past days to compare what the model expected with what was really reported."]];
let tip3 = -1;
function showTip(i) {
  document.querySelector(".pointed")?.classList.remove("pointed");
  const g = $("guide"); tip3 = i;
  g.hidden = i < 0 || i >= TIPS.length;
  if (g.hidden) { tip3 = -1; try { localStorage.setItem("tipsSeen", "1"); } catch { /* private window */ } return; }
  const el = document.querySelector(TIPS[i][0]);
  $("guideText").textContent = TIPS[i][1]; $("guideStep").textContent = `${i + 1} of ${TIPS.length}`;
  $("guideNext").textContent = i === TIPS.length - 1 ? "Got it" : "Next";
  if (i) el.classList.add("pointed");
  if (!wide()) { el.scrollIntoView({ block: "center", behavior: calm ? "auto" : "smooth" }); g.style.left = g.style.top = ""; return; }
  const r = el.getBoundingClientRect(), b = g.getBoundingClientRect();
  g.style.left = (i ? Math.max(16, r.left) : r.left + 24) + "px";
  g.style.top = (i ? r.top : r.bottom) - b.height - 20 + "px";
}
$("guideNext").addEventListener("click", () => showTip(tip3 + 1));
$("guideClose").addEventListener("click", () => showTip(-1));
$("tips").addEventListener("click", () => showTip(0));
addEventListener("resize", () => { if (tip3 >= 0) showTip(tip3); });
let tipsSeen = true;
try { tipsSeen = localStorage.getItem("tipsSeen") === "1"; } catch { /* private window: no tips */ }

init().then(() => { if (!tipsSeen) setTimeout(() => showTip(0), calm ? 0 : 1500); }).catch(e => { $("fatal").hidden = false; $("fatal").textContent = `The forecast could not be loaded: ${e.message}. Reload the page to try again.`; });
