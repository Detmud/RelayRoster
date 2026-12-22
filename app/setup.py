"""Guided setup of a device from the approval queue: everything in one go, one device at a time.

Two phases, because new firmware can bring settings the first preview would not know:
1. `firmware`: stable update, afterwards the device is read again
2. `apply`: name and settings, device password, static address last (the device moves away with it)

`plan` reads the device and suggests the values: the policy first; where it says nothing, the value all approved
devices of the same type share (at least two). Values the fleet does not agree on are shown, but not selected.

The steps run through the existing jobs (firmware, apply, address) with their checks, switches and audit entries.
Those refuse a device that is not approved; only the task of the setup is let through for its one device
(`Store.setup_access`). The device is approved once every selected step succeeded. Otherwise it keeps waiting and
the next attempt starts over; what is already in place shows up as done and is not written again. No rollback.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import address, apply, compare, devicepage, policy as pol, report, writable
from .store import APPROVED, WAITING, now_iso, setup_access

if TYPE_CHECKING:
    from .collector import Collector

log = logging.getLogger(__name__)
_job_ids = itertools.count(1)

MIN_PEERS = 2
# Belong to one device, whatever peer_ignore says
_IDENTITY = ("sys.device.name", "*:*.name", "mqtt.client_id", "mqtt.topic_prefix")
# Follow from how this one device is connected, not from its type: shown, never selected
_WIRING = ("cover:*.swap_inputs", "cover:*.invert_directions", "input:*.invert")


class SetupError(RuntimeError):
    """Setup not possible. The message is meant for the UI."""


def _waiting(collector: Collector, device_id: str) -> dict[str, Any]:
    dev = collector.store.device(device_id)
    if not dev:
        raise KeyError(device_id)
    if dev["approval"] != WAITING:
        raise SetupError("Only a device that is waiting for approval can be set up.")
    if report.on_battery(dev):
        raise SetupError("This device runs on battery and sleeps most of the time. Approve or ignore it.")
    return dev


# ---- Preview --------------------------------------------------------------------------------

def _fleet_values(collector: Collector, policy_data: dict[str, Any], dev: dict[str, Any],
                  flat: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{path: {count, total, value, agreed}} for the writable settings of this device: what the approved devices of
    its type (as in the peer comparison: same app and device profile) have there. value is MISSING without majority."""
    store = collector.store
    peers = [d for d in store.devices()
             if (d.get("app"), d.get("profile") or "") == (dev.get("app"), dev.get("profile") or "")]
    configs = report._latest_configs(store, peers)
    flats = {d["id"]: compare.flatten(configs[d["id"]]) for d in peers if d["id"] in configs}
    skip = [*_IDENTITY, *(policy_data.get("peer_ignore") or []), *pol.device_ignore(policy_data, dev)]
    ignores = {d["id"]: pol.device_ignore(policy_data, d) for d in peers}
    depends = policy_data.get("peer_depends", pol.DEFAULT_PEER_DEPENDS)
    out: dict[str, dict[str, Any]] = {}
    for path in flat:
        if not writable.is_editable(path) or compare.matches_any(skip, path):
            continue
        have = {i: f[path] for i, f in flats.items() if path in f and not compare.matches_any(ignores[i], path)}
        if len(have) < MIN_PEERS:
            continue
        rules = compare.depends_for(path, depends)
        if rules and not any(compare.active_on(rules, path, flats[i]) for i in have):
            continue      # has no effect on any of them, e.g. mqtt.server with MQTT off
        counts = Counter(compare.canon(v) for v in have.values()).most_common()
        tie = len(counts) > 1 and counts[1][1] == counts[0][1]
        out[path] = {"value": compare.MISSING if tie else json.loads(counts[0][0]), "count": counts[0][1],
                     "total": len(have), "agreed": len(counts) == 1}
    return out


def _setting_rows(collector: Collector, policy_data: dict[str, Any], dev: dict[str, Any],
                  flat: dict[str, Any]) -> list[dict[str, Any]]:
    concrete, _ = pol.resolve(policy_data, dev, flat)
    fleet = _fleet_values(collector, policy_data, dev, flat)
    rows: list[dict[str, Any]] = []

    def add(path: str, new: Any, status: str, source: str, note: str | None = None, selected: bool = False) -> None:
        rows.append({**apply._row(path, flat[path], new, status, note), "source": source, "selected": selected})

    for path, (expected, source) in sorted(concrete.items()):
        if path == "sys.device.name":
            continue
        fixed = devicepage.use_value(expected) if not isinstance(expected, dict) else None
        peer = fleet.get(path)
        if pol.value_ok(expected, flat[path]):
            add(path, pol.describe_expected(expected), "ok", source, "already set")
        elif not writable.is_editable(path):
            add(path, pol.describe_expected(expected), "not_writable", source, "RelayRoster does not write this setting")
        elif fixed is not None:
            add(path, fixed, "change", source, None, True)
        elif peer and peer["agreed"] and pol.value_ok(expected, peer["value"]):
            # The policy only gives a range, the fleet agrees on a value inside it
            add(path, peer["value"], "change", "Fleet", f"Policy: {pol.describe_expected(expected)}", True)
        else:
            add(path, pol.describe_expected(expected), "hint", source, "No single target value; set it after the setup")
    for path, peer in sorted(fleet.items()):
        if path in concrete:
            continue
        if peer["value"] == compare.MISSING:
            add(path, None, "hint", "Fleet", "The devices of this type do not agree on a value")
        elif compare.canon(peer["value"]) != compare.canon(flat[path]):
            note = f"{peer['count']} of {peer['total']} devices of this type"
            if path == "mqtt.enable" and peer["value"] is True:
                note += ". The MQTT password cannot be copied, set it on the device"
            wiring = compare.matches_any(_WIRING, path)
            if wiring:
                note += ". Depends on the wiring of this device"
            add(path, peer["value"], "change", "Fleet", note, peer["agreed"] and not wiring)
    res = apply._finish(collector, dev, rows)       # marks values the device would not accept as invalid
    for r in res["rows"]:
        r["selected"] = r["selected"] and r["path"] in res["changes"]
    return res["rows"]


def _address_step(collector: Collector, policy_data: dict[str, Any], dev: dict[str, Any], config: dict[str, Any],
                  ip: str | None) -> dict[str, Any]:
    cfg = collector.settings
    step: dict[str, Any] = {"current": dev["host"], "target": None, "block": None, "error": None, "note": None}
    network = policy_data.get("network")
    if not network:
        return {**step, "status": "none", "note": "The policy has no address plan (network)."}
    # Same evaluation as the device page: suggestions are handed out in turn, so both show the same address
    rep = report.build(collector.store, policy_data, cfg.poll_interval_min, dev)
    finding = next((f for f in rep["findings"] if f["device_id"] == dev["id"] and f["kind"] == "network"
                    and f["path"] == "ip"), None)
    blk = pol.address_block(policy_data, dev)
    if blk:
        step["block"] = f"{blk.get('name') or 'Block'} ({blk['range']})"
    eth = ((dev.get("status") or {}).get("eth") or {}).get("ip") == dev["host"]
    own = (config.get("eth") or {}) if eth else (config.get("wifi") or {}).get("sta") or {}
    if finding is None and own.get("ipv4mode") == "static" and not ip:
        return {**step, "status": "done", "target": dev["host"]}
    target = ip or (finding["target"] if finding else dev["host"])
    step["target"] = target
    if not target:
        step["error"] = "No free address to suggest. Check the address blocks in the policy."
    else:
        try:
            step["call"] = address.plan_call(config, dev.get("status"), dev["host"], network, target, blk)
        except address.AddressError as exc:
            step["error"] = str(exc)
        taken = next((d for d in collector.store.all_devices() if d["host"] == target and d["id"] != dev["id"]), None)
        if taken:
            step["error"] = f"{target} is the address of {taken.get('name') or taken['id']}"
    return {**step, "status": "todo" if cfg.allow_address else "off"}


async def plan(collector: Collector, policy_data: dict[str, Any], device_id: str, ip: str | None = None,
               read: bool = True) -> dict[str, Any]:
    """Reads the device (read=False: uses the last read) and returns the state of every step. Writes nothing.

    status per step: todo, done (nothing to do), off (write switch off in Settings), none (not possible here)."""
    _waiting(collector, device_id)
    if read:
        res = await collector.poll_device(device_id)
        device_id = collector.store.renamed_to(device_id) if not collector.store.device(device_id) else device_id
        if not res["ok"]:
            raise SetupError(f"The device could not be read: {res['error'] or 'no answer'}")
    dev = _waiting(collector, str(device_id))
    snap = collector.store.latest_snapshot(dev["id"])
    if not snap:
        raise SetupError("The device has not been read yet. Run Sync first.")
    cfg, store = collector.settings, collector.store
    config = (snap.get("data") or {}).get("config") or {}
    flat = compare.flatten(config)

    stable = report._updates(dev.get("status"))["stable"]
    can_update = collector.supports(dev["id"], "Shelly.Update")
    firmware = {"current": dev.get("ver"), "target": stable if can_update else None,
                "status": "done" if not stable or not can_update else "todo" if cfg.allow_firmware_update else "off"}

    planned = (policy_data.get("names") or {}).get(dev["id"])
    name = {"current": dev.get("name"), "planned": planned, "value": planned or dev.get("name") or "",
            "status": "todo" if cfg.allow_config else "off"}
    settings = {"rows": _setting_rows(collector, policy_data, dev, flat), "status": "todo" if cfg.allow_config else "off"}

    password: dict[str, Any] = {"status": "todo", "note": None}
    if dev.get("auth_en"):
        password["status"] = "done"
    elif not cfg.allow_set_password:
        password["status"] = "off"
    elif not cfg.shelly_password:
        password.update(status="none", note="Set the device password in Settings first.")
    elif not collector.supports(dev["id"], "Shelly.SetAuth"):
        password.update(status="none", note="This device does not offer Shelly.SetAuth.")
    peers = sum(1 for d in store.devices() if (d.get("app"), d.get("profile") or "")
                == (dev.get("app"), dev.get("profile") or ""))
    return {"device_id": dev["id"], "name": dev.get("name"), "host": dev["host"], "peers": peers,
            "allow_reboot": cfg.allow_reboot, "firmware": firmware, "device_name": name, "settings": settings,
            "password": password, "address": _address_step(collector, policy_data, dev, config, ip)}


# ---- Job ------------------------------------------------------------------------------------

@dataclass
class Step:
    key: str                   # firmware, settings, password, address
    status: str = "queued"     # queued, running, done, failed, skipped (an earlier step failed)
    error: str | None = None
    note: str | None = None

    def view(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("key", "status", "error", "note")}


@dataclass
class Job:
    id: int
    device_id: str
    name: str | None
    phase: str                 # firmware, apply
    steps: list[Step]
    started_at: str = field(default_factory=now_iso)
    finished_at: str | None = None
    approved: bool = False

    @property
    def running(self) -> bool:
        return self.finished_at is None

    @property
    def ok(self) -> bool:
        return all(s.status == "done" for s in self.steps)

    def view(self) -> dict[str, Any]:
        return {"id": self.id, "device_id": self.device_id, "name": self.name, "phase": self.phase,
                "running": self.running, "ok": self.ok, "approved": self.approved, "started_at": self.started_at,
                "finished_at": self.finished_at, "steps": [s.view() for s in self.steps]}


class SetupRunner:
    def __init__(self, collector: Collector):
        self.collector = collector
        self.job: Job | None = None
        self._task: asyncio.Task | None = None

    def busy_with(self, device_ids: list[str]) -> bool:
        return bool(self.job and self.job.running and self.job.device_id in device_ids)

    def _start(self, device_id: str, phase: str, steps: list[Step], work: dict[str, Any]) -> Job:
        col = self.collector
        if self.job and self.job.running:
            raise SetupError("Another device is being set up, wait until this has finished")
        if any(r.job and r.job.running for r in (col.firmware, col.apply, col.address)):
            raise SetupError("A job is running, wait until it has finished")
        dev = _waiting(col, device_id)
        self.job = Job(id=next(_job_ids), device_id=device_id, name=dev.get("name"), phase=phase, steps=steps)
        self._task = asyncio.create_task(self._run(self.job, work))
        return self.job

    def start_firmware(self, device_id: str) -> Job:
        return self._start(device_id, "firmware", [Step("firmware")], {})

    def start_apply(self, device_id: str, changes: dict[str, Any] | None = None, password: bool = False,
                    ip: str | None = None, restart: bool = False) -> Job:
        """Runs the selected steps and approves the device if all of them succeed; without steps right away."""
        _waiting(self.collector, device_id)
        if changes:
            self.collector.config_plan(device_id, changes)     # ConfigInvalid before anything is written
        steps = [Step(k) for k, on in (("settings", changes), ("password", password), ("address", ip)) if on]
        return self._start(device_id, "apply", steps, {"changes": changes, "ip": ip, "restart": restart})

    async def wait(self) -> None:
        if self._task:
            await self._task

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self, job: Job, work: dict[str, Any]) -> None:
        store = self.collector.store
        try:
            for step in job.steps:
                if any(s.status == "failed" for s in job.steps):
                    step.status, step.error = "skipped", "Not started, an earlier step failed"
                    continue
                step.status = "running"
                try:
                    # The jobs below are tasks started from this one, so they inherit the access
                    with setup_access(job.device_id):
                        step.error, step.note = await self._step(step.key, job.device_id, work)
                    step.status = "failed" if step.error else "done"
                except (KeyError, ValueError, RuntimeError) as exc:
                    step.status, step.error = "failed", str(exc)
                except Exception as exc:  # never leave the job with half-set state
                    log.exception("Setup %s: unexpected error", job.device_id)
                    step.status, step.error = "failed", f"{type(exc).__name__}: {exc}"
                if not store.device(job.device_id):       # new ID after the firmware update
                    job.device_id = store.renamed_to(job.device_id) or job.device_id
            if job.phase == "apply" and job.ok:
                store.set_approval("approve", [job.device_id], "set up")
                job.approved = (store.device(job.device_id) or {}).get("approval") == APPROVED
        finally:
            job.finished_at = now_iso()
            log.info("Setup %s (%s) finished: %s", job.device_id, job.phase, [s.status for s in job.steps])

    async def _step(self, key: str, device_id: str, work: dict[str, Any]) -> tuple[str | None, str | None]:
        """Runs one step as a job of its own. Returns (error, note)."""
        col = self.collector
        runner: Any
        if key == "firmware":
            runner, good = col.firmware, ("done", "up_to_date")
            job: Any = runner.start([device_id], "stable")
        elif key == "settings":
            runner, good = col.apply, ("done",)
            job = runner.start([{"device_id": device_id, "changes": work["changes"]}], "Set up device",
                               bool(work["restart"]))
        elif key == "password":
            runner, good = col.apply, ("done",)
            job = runner.start_auth([device_id], "Set up device: password")
        else:
            runner, good = col.address, ("done",)
            job = runner.start([{"device_id": device_id, "ip": work["ip"]}])
        await runner.wait()
        item = job.items[0]
        if item.status not in good:
            return item.error or f"Ended as {item.status}", None
        if key == "settings" and item.restart_required and not item.restarted:
            return None, "The device needs a restart for some settings"
        return None, None
