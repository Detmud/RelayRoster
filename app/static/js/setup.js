"use strict";
// Part of the UI, loads after app.js; shared global scope, order defined in index.html
// ---- Guided setup of a waiting device -----------------------------------------------------------
// Two screens, each with its own confirmation: the firmware update first (only if one is offered), then name,
// settings, device password and static address. The server reads the device before each screen (setup/plan).

const SETUP_STATUS = { queued: ["neutral", "queued"], running: ["info", "running"], done: ["ok", "done"],
  failed: ["bad", "failed"], skipped: ["warn", "skipped"] };
const SETUP_STEP = { firmware: "Firmware update", settings: "Name and settings", password: "Device password",
  address: "Static address" };
let setupCtx = null;     // { id, plan, skipFirmware }
let setupTimer = null;

const setupUrl = (path) => `api/devices/${encodeURIComponent(setupCtx.id)}/${path}`;
const setupOff = (name) => `<span class="text-secondary small">Turned off. Turn on “${name}” in <a href="#settings">Settings</a> to include this step.</span>`;

function setupButtons({ start = "", skip = false, close = "Cancel" } = {}) {
  show($("#setupStart"), !!start);
  $("#setupStart").textContent = start;
  $("#setupStart").disabled = false;
  show($("#setupSkip"), skip);
  $("#setupClose").textContent = close;
  $("#setupSummary").textContent = "";
}

async function openSetup(id) {
  setupCtx = { id, plan: null, skipFirmware: false };
  $("#setupTitle").textContent = "Set up device";
  $("#setupSub").textContent = "";
  if (!$("#setupDlg").open) $("#setupDlg").showModal();
  const { body } = await api("api/setup/job");
  if (body.job?.running) {      // reopened, or another device is being set up right now
    setupCtx.id = body.job.device_id;
    renderSetupJob(body.job);
    pollSetupJob();
    return;
  }
  await loadSetupPlan();
}

async function loadSetupPlan() {
  const ctx = setupCtx;
  $("#setupBody").innerHTML = `<p class="text-secondary mb-0">Reading the device…</p>`;
  setupButtons();
  try {
    const { status, body } = await api(setupUrl("setup/plan"), { method: "POST", json: {}, keep: "all" });
    if (status >= 400) throw new Error(body.detail || `HTTP ${status}`);
    if (ctx !== setupCtx) return;     // closed and opened for another device meanwhile
    ctx.plan = body;
    ctx.id = body.device_id;
    $("#setupTitle").textContent = `Set up ${body.name || body.device_id}`;
    $("#setupSub").textContent = `${body.host} · ${body.device_id}`;
    if (body.firmware.status === "todo" && !ctx.skipFirmware) renderSetupFirmware();
    else renderSetupPlan();
  } catch (e) {
    if (ctx !== setupCtx) return;
    $("#setupBody").innerHTML = `<div class="alert alert-danger mb-0">${esc(e.message)}</div>`;
    setupButtons({ start: "Try again" });
    ctx.next = loadSetupPlan;
  }
}

// ---- Screen 1: firmware ----
function renderSetupFirmware() {
  const f = setupCtx.plan.firmware;
  $("#setupBody").innerHTML = `<h4 class="mt-0">Firmware first</h4>
    <p>Installed is <code>${esc(f.current || "?")}</code>, the stable version is <code>${esc(f.target)}</code>. New firmware can bring
      new settings, so the update runs before everything else.</p>
    <p class="mb-0 text-secondary">The device restarts, which can take a few minutes. It is read again afterwards, then you see the
      settings and confirm them separately.</p>`;
  setupButtons({ start: `Update to ${f.target}`, skip: true });
  setupCtx.next = () => startSetup({ phase: "firmware" });
}

// ---- Screen 2: everything else ----
function setupFirmwareLine(f) {
  if (f.status === "done") return `Firmware <code>${esc(f.current || "?")}</code>, no stable update offered.`;
  const line = `Firmware <code>${esc(f.current || "?")}</code>, <code>${esc(f.target)}</code> is available.`;
  return f.status === "off" ? `${line} ${setupOff("Allow firmware updates")}` : `${line} Skipped.`;
}

function setupRow(r) {
  const can = r.status === "change";
  const on = setupCtx.plan.settings.status === "todo";
  const [kind, text] = r.source === "Fleet" ? ["info", "fleet"] : ["neutral", r.source];
  const state = can ? "" : r.status === "not_writable" ? badge("neutral", "not writable")
    : r.status === "invalid" ? badge("bad", "invalid") : badge("neutral", "for information");
  return `<tr class="${can && on ? "" : "rr-skip"}">
    <td class="w-1">${can ? `<input class="form-check-input" type="checkbox" data-setup-path="${esc(r.path)}"${r.selected && on ? " checked" : ""}${on ? "" : " disabled"} aria-label="Write ${esc(r.path)}">` : ""}</td>
    <td class="font-monospace small">${esc(r.path)}<span class="rr-sub">${esc(r.label || "")}</span></td>
    <td>${valHtml(r.old)}</td>
    <td>${r.new === null && !can ? `<span class="text-secondary">–</span>` : valHtml(r.new)}${r.unit ? ` <span class="text-secondary small">${esc(r.unit)}</span>` : ""}</td>
    <td>${badge(kind, text)} ${state}${r.note ? `<span class="rr-sub">${esc(r.note)}</span>` : ""}</td></tr>`;
}

function setupAddress(a) {
  if (a.status === "none") return `<p class="text-secondary mb-0">${esc(a.note)}</p>`;
  if (a.status === "off") return `<p class="mb-0">${setupOff("Allow address changes")}</p>`;
  if (a.status === "done") return `<p class="text-secondary mb-0">${esc(a.current)} is static and fits the address plan.</p>`;
  return `<div class="d-flex gap-2 align-items-center flex-wrap">
      <input class="form-check-input m-0" type="checkbox" id="setupIpOn"${a.error ? " disabled" : " checked"} aria-label="Set a static address">
      <span class="font-monospace">${esc(a.current)}</span><span aria-hidden="true">→</span>
      <input class="form-control form-control-sm font-monospace w-auto" id="setupIp" value="${esc(a.target || "")}" aria-label="New address">
      ${a.block ? `<span class="text-secondary small">${esc(a.block)}</span>` : ""}</div>
    <div id="setupIpNote" class="small mt-1">${setupAddressNote(a)}</div>`;
}

const setupAddressNote = (a) => (a.error ? `<span class="text-red">${esc(a.error)}</span>`
  : `<span class="text-secondary">Netmask ${esc(a.call.netmask)}, gateway ${esc(a.call.gw)}, DNS ${esc(a.call.nameserver)}. Last step: the device is then reached at the new address.</span>`);

function renderSetupPlan() {
  const p = setupCtx.plan, n = p.device_name, on = p.settings.status === "todo";
  const rows = p.settings.rows.filter((r) => r.status !== "ok");
  const same = p.settings.rows.length - rows.length;
  const pw = p.password;
  $("#setupBody").innerHTML = `
    <p class="text-secondary">${setupFirmwareLine(p.firmware)}</p>
    <h4>Name</h4>
    <input class="form-control" id="setupName" maxlength="64" value="${esc(n.value)}"${on ? "" : " disabled"} aria-label="Device name">
    ${n.planned ? `<div class="form-hint">From the naming plan in the policy${n.current && n.current !== n.planned ? `, today: ${esc(n.current)}` : ""}.</div>` : ""}
    <h4>Settings</h4>
    ${on ? "" : `<p>${setupOff("Allow config changes")}</p>`}
    <p class="text-secondary small">The policy comes first. Where it says nothing, the values the ${p.peers >= 2 ? `${p.peers} approved` : "approved"} devices of this type share are
      suggested, marked as “Fleet”. They are written to this device only, not to the policy.${p.peers < 2 ? " This needs at least two approved devices of the type." : ""}</p>
    ${rows.length ? `<div class="card"><div class="table-responsive"><table class="table table-vcenter card-table rr-apply" data-rr-sort="setup">
      <thead><tr><th class="w-1"></th><th>Setting</th><th>Current</th><th>New</th><th>Source</th></tr></thead>
      <tbody>${rows.map(setupRow).join("")}</tbody></table></div></div>` : ""}
    ${same ? `<p class="text-secondary small mt-2 mb-0">${plural(same, "setting")} from the policy already in place.</p>` : rows.length ? "" : `<p class="mb-0">Nothing to change.</p>`}
    ${on && p.allow_reboot ? `<label class="form-check mt-2 mb-0"><input class="form-check-input" type="checkbox" id="setupRestart">
      <span class="form-check-label">Restart the device if it reports <code>restart_required</code></span></label>` : ""}
    <h4>Device password</h4>
    ${pw.status === "todo" ? `<label class="form-check mb-0"><input class="form-check-input" type="checkbox" id="setupPw" checked>
        <span class="form-check-label">Set the device password from Settings</span></label>`
    : pw.status === "off" ? `<p class="mb-0">${setupOff("Allow setting device passwords")}</p>`
      : `<p class="text-secondary mb-0">${pw.status === "done" ? "Already set." : esc(pw.note)}</p>`}
    <h4>Static address</h4>${setupAddress(p.address)}`;
  setupButtons({ start: "Set up and approve" });
  setupCtx.next = startSetupApply;
  updateSetupSummary();
}

function setupSelection() {
  const p = setupCtx.plan, changes = {};
  for (const el of $$("input[data-setup-path]", $("#setupBody"))) {
    if (el.checked) changes[el.dataset.setupPath] = p.settings.rows.find((r) => r.path === el.dataset.setupPath).new;
  }
  const name = $("#setupName").value.trim();
  if (p.settings.status === "todo" && name && name !== p.device_name.current) changes["sys.device.name"] = name;
  const sel = { phase: "apply", restart: !!$("#setupRestart")?.checked, password: !!$("#setupPw")?.checked };
  if (Object.keys(changes).length) sel.changes = changes;
  if ($("#setupIpOn")?.checked) sel.ip = $("#setupIp").value.trim();
  return sel;
}

function updateSetupSummary() {
  if (!setupCtx?.plan || !$("#setupName")) return;
  const s = setupSelection();
  const parts = [s.changes && plural(Object.keys(s.changes).length, "value"), s.password && "password", s.ip && "address"].filter(Boolean);
  $("#setupSummary").textContent = parts.length ? `Writes: ${parts.join(", ")}` : "Nothing selected, the device is only approved";
  $("#setupStart").textContent = parts.length ? "Set up and approve" : "Approve";
}

async function checkSetupIp() {
  const ctx = setupCtx, ip = $("#setupIp").value.trim(), box = $("#setupIpOn");
  box.disabled = true; box.checked = false;      // until the server has checked it
  updateSetupSummary();
  $("#setupIpNote").innerHTML = `<span class="text-secondary">Checking…</span>`;
  const { status, body } = await api(setupUrl("setup/plan"), { method: "POST", json: { ip, read: false }, keep: "all" });
  if (ctx !== setupCtx || $("#setupIp")?.value.trim() !== ip) return;   // typed on, the next check answers
  if (status >= 400) { $("#setupIpNote").innerHTML = `<span class="text-red">${esc(body.detail)}</span>`; return; }
  $("#setupIpNote").innerHTML = setupAddressNote(body.address);
  box.disabled = !!body.address.error; box.checked = !body.address.error;
  updateSetupSummary();
}

const startSetupApply = () => startSetup(setupSelection());

async function startSetup(json) {
  $("#setupStart").disabled = true;
  try {
    const { status, body } = await api(setupUrl("setup"), { method: "POST", json, keep: "all" });
    if (status >= 400) throw new Error(body.detail || `HTTP ${status}`);
    renderSetupJob(body.job);
    pollSetupJob();
  } catch (e) {
    $("#setupSummary").innerHTML = `<span class="text-red">${esc(e.message)}</span>`;
    $("#setupStart").disabled = false;
  }
}

// ---- Progress and result ----
function renderSetupJob(job) {
  $("#setupTitle").textContent = `Set up ${job.name || job.device_id}`;
  $("#setupBody").innerHTML = `<div class="card"><div class="table-responsive"><table class="table table-vcenter card-table">
    <thead><tr><th>Step</th><th>Result</th></tr></thead><tbody>${job.steps.map((s) => {
      const [kind, text] = SETUP_STATUS[s.status] || ["neutral", s.status];
      return `<tr><td>${esc(SETUP_STEP[s.key] || s.key)}</td><td>${badge(kind, text)}
        ${s.error ? `<span class="rr-sub text-red">${esc(s.error)}</span>` : ""}${s.note ? `<span class="rr-sub">${esc(s.note)}</span>` : ""}</td></tr>`;
    }).join("") || `<tr><td colspan="2" class="text-secondary">Nothing to write.</td></tr>`}</tbody></table></div></div>
    ${job.running ? "" : job.approved ? `<div class="alert alert-success mt-3 mb-0">Approved. The device is part of the fleet now.</div>`
    : job.ok ? "" : `<div class="alert alert-warning mt-3 mb-0">The device keeps waiting for approval. Nothing is rolled back; the next try reads it
        again and leaves out what is already in place.</div>`}`;
  setupButtons({ start: !job.running && !job.ok ? "Try again" : "", close: "Close" });
  setupCtx.next = () => { setupCtx.skipFirmware = false; return loadSetupPlan(); };
  $("#setupSummary").textContent = job.running ? "Closing this window does not stop the setup." : "";
}

async function pollSetupJob() {
  clearTimeout(setupTimer);
  if (!$("#setupDlg").open) return;
  try {
    const { body } = await api("api/setup/job");
    if (!body.job) return;
    setupCtx.id = body.job.device_id;      // new ID after a firmware update
    renderSetupJob(body.job);
    if (body.job.running) { setupTimer = setTimeout(pollSetupJob, 1500); return; }
    loadOverview();
    if (body.job.phase === "firmware" && body.job.ok) await loadSetupPlan();
  } catch (e) { $("#setupSummary").textContent = e.message; setupTimer = setTimeout(pollSetupJob, 3000); }
}

document.addEventListener("DOMContentLoaded", () => {
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-setup]");
    if (b) openSetup(b.dataset.setup).catch((e) => showError(e.message));
  });
  $("#setupClose").addEventListener("click", () => $("#setupDlg").close());
  $("#setupStart").addEventListener("click", () => setupCtx.next());
  $("#setupSkip").addEventListener("click", () => { setupCtx.skipFirmware = true; renderSetupPlan(); });
  $("#setupBody").addEventListener("change", (ev) => { if (ev.target.id !== "setupIp") updateSetupSummary(); });
  $("#setupBody").addEventListener("input", (ev) => {
    if (ev.target.id === "setupName") updateSetupSummary();
    if (ev.target.id === "setupIp") {
      clearTimeout(setupTimer);
      setupTimer = setTimeout(() => checkSetupIp().catch((e) => showError(e.message)), 400);
      $("#setupIpOn").disabled = true; $("#setupIpOn").checked = false;
      updateSetupSummary();
    }
  });
});
