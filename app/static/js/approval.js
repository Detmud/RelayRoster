"use strict";
// Part of the UI, loads after app.js; shared global scope, order defined in index.html
// ---- Approval queue: tabs "Waiting" and "Ignored" on the Devices page ---------------------------
// #devices/waiting and #devices/ignored. Both lists come with api/overview; devices in them are in no other list.

const DEVICE_TABS = { waiting: "Waiting", ignored: "Ignored" };
const deviceTab = () => {
  const m = /^#devices\/([a-z]+)/.exec(location.hash);
  return m && Object.hasOwn(DEVICE_TABS, m[1]) ? m[1] : "";
};
const queueSel = { waiting: new Set(), ignored: new Set() };   // selected rows, survive a re-render

const isPending = (d) => !!d && (d.approval === "waiting" || d.approval === "ignored");

function renderDeviceTabs() {
  const tab = deviceTab();
  const waiting = data.waiting || [], ignored = data.ignored || [];
  const counts = { "": data.devices.length, waiting: waiting.length, ignored: ignored.length };
  $$("#devTabs .nav-link").forEach((a) => {
    const key = a.dataset.devTab, on = key === tab;
    a.classList.toggle("active", on);
    a.setAttribute("aria-selected", String(on));
    const c = $(".badge", a);
    c.textContent = counts[key];
    c.className = `badge ms-1 ${key === "waiting" && counts.waiting ? BADGE.info : BADGE.neutral}`;
  });
  show($("#devList"), !tab);
  show($("#devQueue"), !!tab);
  if (tab) renderQueue(tab, tab === "waiting" ? waiting : ignored);
}

function renderQueue(tab, rows) {
  const sel = queueSel[tab];
  for (const id of [...sel]) if (!rows.some((d) => d.id === id)) sel.delete(id);
  const box = $("#devQueue");
  if (!rows.length) {
    const text = tab === "ignored" ? ["No ignored devices", "Devices you ignore are listed here and can be brought back."]
      : data.approval_queue === false ? ["The approval queue is off", `New devices are managed right away. Turn on “New devices wait for approval” in <a href="#settings">Settings</a> to look at them first.`]
        : ["No device is waiting", "Newly found devices appear here. RelayRoster reads them, but writes nothing to them until you approve them."];
    box.innerHTML = `<div class="card"><div class="empty"><p class="empty-title">${text[0]}</p><p class="empty-subtitle text-secondary">${text[1]}</p></div></div>`;
    return;
  }
  const waiting = tab === "waiting";
  const time = waiting ? "first_seen" : "last_seen";
  box.innerHTML = `<div class="card">
    <div class="card-header d-flex gap-2 flex-wrap align-items-center">
      <span class="text-secondary small">${waiting ? "Read only: not checked, not compared, never written to." : "Not read, not checked, never written to. A scan does not bring them back."}</span>
      <div class="ms-auto btn-list">
        ${waiting ? `<button class="btn btn-sm" type="button" data-queue="ignore"></button>`
    : data.approval_queue === false ? "" : `<button class="btn btn-sm" type="button" data-queue="restore"></button>`}
        <button class="btn btn-sm btn-primary" type="button" data-queue="approve"></button>
      </div>
    </div>
    <div class="table-responsive"><table class="table table-vcenter card-table table-hover" data-rr-sort="queue-${tab}">
      <thead><tr><th class="w-1"><input class="form-check-input" type="checkbox" id="queueAll" aria-label="Select all"></th>
        <th>Device</th><th>Type</th><th data-type="ip">Address</th><th data-type="version">Firmware</th>
        <th>${waiting ? "Found" : "Last seen"}</th>${waiting ? `<th>Status</th><th class="w-1"></th>` : ""}</tr></thead>
      <tbody>${rows.map((d) => `<tr class="cursor-pointer" data-id="${esc(d.id)}">
        <td data-stop><input class="form-check-input" type="checkbox" data-queue-id="${esc(d.id)}"${sel.has(d.id) ? " checked" : ""} aria-label="Select ${esc(d.name || d.id)}"></td>
        <td data-sort="${esc(d.name || d.id)}"><div class="fw-bold">${devLink(d.id, d.name || "(no name)")}</div><span class="rr-sub" title="${esc(d.id)}">${esc(d.mac || d.id)}</span></td>
        <td>${typeLabel(d)}${typeSub(d)}</td>
        <td class="text-nowrap"><a class="font-monospace small" href="http://${esc(d.host)}/" target="_blank" rel="noopener noreferrer" data-stop>${esc(d.host)}</a></td>
        <td class="font-monospace small">${esc(d.ver || "–")}</td>
        <td class="text-nowrap">${agoHtml(d[time])}</td>
        ${waiting ? `<td>${queueStatus(d)}</td><td data-stop>${d.can_setup ? `<button class="btn btn-sm" type="button" data-setup="${esc(d.id)}">Set up…</button>` : ""}</td>` : ""}</tr>`).join("")}</tbody></table></div></div>`;
  updateQueueButtons(tab, rows);
}

function queueStatus(d) {
  const read = d.last_error || !d.has_snapshot || d.stale || d.sleeps ? statusBadge(d) : badge("ok", "read", `Last read ${fmtTime(d.last_ok)}`);
  // Battery devices: only Approve or Ignore. RelayRoster never writes to them, so no password hint either
  if (d.sleeps) return `${read} ${badge("neutral", "battery", "Battery device: approve or ignore it. RelayRoster reads it when it is awake and never writes to it")}`;
  return `${read}${d.auth_en ? "" : ` ${badge("neutral", "open", "No device password set")}`}`;
}

// Without a selection the buttons stand for the whole list
function updateQueueButtons(tab, rows) {
  const sel = queueSel[tab];
  const what = sel.size ? ` ${sel.size} selected` : rows.length === 1 ? "" : ` all ${rows.length}`;
  const text = { approve: "Approve", ignore: "Ignore", restore: "Back to waiting:" };
  $$("#devQueue [data-queue]").forEach((b) => {
    b.textContent = b.dataset.queue === "restore" && !what ? "Back to waiting" : `${text[b.dataset.queue]}${what}`;
  });
  const all = $("#queueAll");
  all.checked = sel.size === rows.length;
  all.indeterminate = sel.size > 0 && sel.size < rows.length;
}

async function setApproval(action, ids) {
  await api("api/approval", { method: "POST", json: { action, device_ids: ids } });
  await loadOverview();
}

async function runQueue(action) {
  const tab = deviceTab();
  const rows = tab === "waiting" ? data.waiting : data.ignored;
  const ids = queueSel[tab].size ? [...queueSel[tab]] : rows.map((d) => d.id);
  if (ids.length > 1 && !queueSel[tab].size) {
    const verb = { approve: "Approve", ignore: "Ignore", restore: "Move back" }[action];
    const effect = { approve: "RelayRoster then checks them against the policy and may write to them with the functions switched on in Settings.",
      ignore: "They disappear from RelayRoster until you bring them back from the tab “Ignored”.",
      restore: "They wait for approval again." }[action];
    if (!await confirmDialog(`${verb} all ${ids.length} devices? ${effect}`, `${verb} ${ids.length} devices`)) return;
  }
  $$("#devQueue [data-queue]").forEach((b) => { b.disabled = true; });
  try { await setApproval(action, ids); } finally { $$("#devQueue [data-queue]").forEach((b) => { b.disabled = false; }); }
}

// Dashboard: only while something waits
function renderWaitingHint() {
  const n = (data.waiting || []).length;
  const bar = $("#waitingBar");
  bar.innerHTML = n ? `<div class="d-flex gap-2 flex-wrap align-items-center"><div class="flex-fill">${n === 1
    ? "A new device is waiting for approval." : `${n} new devices are waiting for approval.`}</div>
    <a class="btn btn-sm text-decoration-none" href="#devices/waiting">Review</a></div>` : "";
  show(bar, n > 0);
}

// Device page of a device that is not approved: what that means and the buttons to decide
function pendingBanner(d) {
  if (!isPending(d)) return "";
  const waiting = d.approval === "waiting";
  const second = waiting ? `<button class="btn btn-sm" type="button" data-dev-approval="ignore">Ignore</button>`
    : data.approval_queue === false ? "" : `<button class="btn btn-sm" type="button" data-dev-approval="restore">Back to waiting</button>`;
  return `<div class="alert alert-info"><div class="d-flex gap-2 flex-wrap align-items-center">
    <div class="flex-fill"><div class="fw-bold">${waiting ? "Waiting for approval" : "Ignored"}</div>
      <div>${waiting && d.sleeps ? "Battery device: approve it to list it with the fleet, or ignore it. RelayRoster reads it when it is awake and never writes to it, also after approval."
    : waiting ? "RelayRoster reads this device, but writes nothing to it. The deviations below show what the policy would report."
    : "RelayRoster no longer reads this device and writes nothing to it. The data is from the last read."}</div></div>
    <div class="btn-list">${second}<button class="btn btn-sm${d.can_setup ? "" : " btn-primary"}" type="button" data-dev-approval="approve">Approve</button>${d.can_setup
    ? `<button class="btn btn-sm btn-primary" type="button" data-setup="${esc(d.id)}">Set up…</button>` : ""}</div></div></div>`;
}

document.addEventListener("DOMContentLoaded", () => {
  $("#devQueue").addEventListener("change", (ev) => {
    const tab = deviceTab(), sel = queueSel[tab];
    if (!tab) return;
    const boxes = $$("#devQueue [data-queue-id]");
    if (ev.target.id === "queueAll") boxes.forEach((b) => { b.checked = ev.target.checked; });
    sel.clear();
    boxes.filter((b) => b.checked).forEach((b) => sel.add(b.dataset.queueId));
    updateQueueButtons(tab, boxes);
  });
  document.addEventListener("click", (ev) => {
    const q = ev.target.closest("[data-queue]");
    if (q) { runQueue(q.dataset.queue).catch((e) => showError(e.message)); return; }
    const one = ev.target.closest("[data-dev-approval]");
    if (one) {
      one.disabled = true;
      setApproval(one.dataset.devApproval, [devState.id]).catch((e) => { one.disabled = false; showError(e.message); });
    }
  });
});
