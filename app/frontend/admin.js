const $ = id => document.getElementById(id);
const fmt = (v, d = 2) => (v == null ? "–" : Number(v).toFixed(d));
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const STATUS = { waiting: "Waiting for your approval", approved: "Approved, starts soon", training: "Training", trained: "Trained, waiting for your decision",
  activated: "Now in use", rejected: "Rejected", failed: "Failed" };

async function call(path, method = "GET", body) {
  const r = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
  if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in."); }
  const data = await r.json();
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request refused.");
  return data;
}

async function act(path, body) {
  $("err").textContent = "";
  try { await call(path, "POST", body); } catch (e) { $("err").textContent = e.message; }
  await load();
}

function render(s) {
  const h = s.health;
  $("banner").className = "banner" + (h?.alert ? " alert" : "");
  $("banner").innerHTML = !h ? "<b>No accuracy check yet</b><p>Start the worker: pipeline/worker.py</p>"
    : h.alert ? `<b>⚠ Alert: the model needs attention</b><p>${esc(h.reasons.join(" "))}</p>`
    : "<b>✓ The model is within its limits</b><p>No alert on the last 28 complete days.</p>";
  $("stats").innerHTML = (h ? [
    [fmt(h.mae), `Average error, ${h.from} to ${h.to}`],
    [fmt(h.mae_mean28), "Same days, 28-day average rule"],
    [fmt(h.mae_lastweek), "Same days, last-week rule"],
    [fmt(100 * h.top10_hit_rate, 0) + "%", "Top-10 hotspots found"]] : [])
    .map(([v, l]) => `<div class="stat"><b>${v}</b><span>${esc(l)}</span></div>`).join("");

  $("jobs").innerHTML = s.jobs.map(j => {
    let b = "";
    if (j.status === "waiting") b = `<button class="btn" data-post="/api/admin/jobs/${j.id}/approve">Approve training</button><button class="btn plain" data-post="/api/admin/jobs/${j.id}/reject">Reject</button>`;
    if (j.status === "trained") b = `<button class="btn" data-post="/api/admin/models/${esc(j.model_version)}/activate">Use new model</button><button class="btn plain" data-post="/api/admin/jobs/${j.id}/reject">Keep current</button>`;
    return `<tr><td>${j.id}</td><td>${esc(j.created_at.replace("T", " "))}</td><td>${esc(j.reason)}</td><td>${s.online && j.status === "approved" ? "Approved, starts within the hour" : STATUS[j.status]}${j.error ? ": " + esc(j.error) : ""}</td><td>${esc(j.model_version)}</td><td><div class="actions">${b}</div></td></tr>`;
  }).join("") || '<tr><td colspan="6" class="muted">None yet.</td></tr>';
  $("ask").disabled = s.jobs.some(j => ["waiting", "approved", "training", "trained"].includes(j.status));

  const m = s.models.find(x => x.comparison), c = m?.comparison;
  $("compare").innerHTML = !c ? '<p class="muted">Shown after the first retraining.</p>' : `
    <p class="muted">${c.days} days, ${c.from} to ${c.to}, one day ahead. None of the models saw these days in training.</p>
    <table class="tbl"><thead><tr><th>Model</th><th class="num">Average error (MAE)</th><th class="num">RMSE</th><th class="num">Top-10 found</th></tr></thead><tbody>
    ${c.rows.map(r => `<tr><td>${esc(r.name)}</td><td class="num">${fmt(r.mae, 4)}</td><td class="num">${fmt(r.rmse, 4)}</td><td class="num">${fmt(100 * r.top10_hit_rate, 1)}%</td></tr>`).join("")}</tbody></table>
    <p>${esc(c.verdict)}</p>`;

  $("models").innerHTML = s.models.map(x => `<tr><td>${esc(x.version)}</td><td>${esc(x.created_at.replace("T", " "))}</td>
    <td>${esc(x.info.train_from ? x.info.train_from + " to " + x.info.train_to : (x.info.train_years || []).join("–"))}</td>
    <td>${x.active ? "<b>In use</b>" : `<button class="btn plain" data-post="/api/admin/models/${esc(x.version)}/activate">Switch to this model</button>`}</td></tr>`).join("");
}

async function load() {
  try { render(await call("/api/admin/status")); } catch (e) { $("err").textContent = e.message; }
}

document.addEventListener("click", e => {
  const b = e.target.closest("[data-post]");
  if (b) { b.disabled = true; act(b.dataset.post); }
});
$("ask").addEventListener("click", () => act("/api/admin/jobs", { reason: "Requested by an administrator" }));
load();
setInterval(load, 10000);
