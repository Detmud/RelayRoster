"""Guided setup of a waiting device against the simulated fleet (issue #12).

Usage: python tests/test_setup.py   (or pytest)
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile

os.environ["RELAYROSTER_NO_AUTOAPP"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from app import policy as pol, setup as setupmod  # noqa: E402
from app.store import NotApproved, setup_access  # noqa: E402
from fake_shelly import make_fleet  # noqa: E402
from test_approval import I4C, I4C_HOST, WRITES, approve_all_but, make, state, sync  # noqa: E402

I4A = "shellyplusi4-b8d61a000101"
NEW_IP = "192.168.200.30"
NETWORK = ("\nnetwork:\n  subnet: 192.168.200.0/24\n  dhcp_pool: 192.168.10.0/24\n"
           "  gateway: 192.168.200.1\n  nameserver: 192.168.200.1\n  blocks:\n"
           "    - {name: i4, match: {kind: i4}, range: 192.168.200.30-39}\n")
POLICY = "baseline:\n  wifi.ap.enable: false\n  sys.location.tz: Europe/Berlin\nprofiles: []\noverrides: {}\n"


def ready(tmp: str, policy: str = POLICY + NETWORK, prepare=None, keep=(I4C,), **kw):
    """Everything approved except the Plus i4 C; the two other i4 agree on eco mode."""
    fleet = make_fleet()
    for host in ("192.168.10.21", "192.168.10.22"):
        fleet.devices[host].config["sys"]["device"]["eco_mode"] = True
    new = fleet.devices[I4C_HOST]
    new.config["sys"]["location"]["tz"] = "UTC"
    if prepare:
        prepare(fleet, new)
    fleet, app, c = make(tmp, fleet, **{**WRITES, **kw})
    r = c.put("/api/policy", json={"text": policy})
    assert r.status_code == 200, r.text
    sync(app, scan=True)
    approve_all_but(app, c, *keep)
    col = app.state.collector
    col.firmware.poll_s, col.firmware.timeout_s = 0.01, 0.5
    col.address.poll_s, col.address.timeout_s, col.address.probe_s = 0.01, 0.3, 0.2
    col.reboot_poll_s, col.reboot_timeout_s = 0.01, 0.5
    return fleet, app, c, new


def plan(app, ip=None, read=True, device_id=I4C):
    data = pol.load(app.state.settings.policy_path)
    return asyncio.run(setupmod.plan(app.state.collector, data, device_id, ip, read))


def run(app, phase="apply", device_id=I4C, **kw):
    async def go():
        s = app.state.collector.setup
        job = s.start_firmware(device_id) if phase == "firmware" else s.start_apply(device_id, **kw)
        await s.wait()
        return job
    return asyncio.run(go())


def row(p, path):
    return next((r for r in p["settings"]["rows"] if r["path"] == path), None)


def test_plan_policy_first_then_fleet_and_writes_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c, new = ready(tmp)
        r = c.post(f"/api/devices/{I4C}/setup/plan", json={})
        assert r.status_code == 200, r.text
        p = r.json()
        tz, eco = row(p, "sys.location.tz"), row(p, "sys.device.eco_mode")
        assert (tz["source"], tz["new"], tz["selected"]) == ("Baseline", "Europe/Berlin", True)
        assert (eco["source"], eco["new"], eco["selected"]) == ("Fleet", True, True)
        assert "2 of 2" in eco["note"] and p["peers"] == 2
        assert row(p, "wifi.ap.enable")["status"] == "ok"
        kinds = row(p, "input:1.type")      # button here and on A, switch on B: no agreement, only shown
        assert kinds["status"] == "hint" and not kinds["selected"]
        assert not any(".name" in r["path"] or "client_id" in r["path"] for r in p["settings"]["rows"])
        assert p["firmware"]["status"] == "done"
        on_page = next(f for f in c.get(f"/api/devices/{I4C}").json()["findings"] if f["kind"] == "network")
        assert p["address"]["target"] == on_page["target"], "same suggestion as on the device page"
        assert p["address"]["status"] == "todo" and not p["address"]["error"]
        assert not new.config_writes and not new.writes and state(app)[I4C] == "waiting"


def test_one_device_of_the_type_is_no_fleet():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, _, _ = ready(tmp, keep=(I4C, I4A))
        assert not [r for r in plan(app)["settings"]["rows"] if r["source"] == "Fleet"]


def test_wiring_is_shown_but_not_selected():
    def prepare(fleet, new):
        for host in ("192.168.10.21", "192.168.10.22"):
            fleet.devices[host].config["input:0"]["invert"] = True
    with tempfile.TemporaryDirectory() as tmp:
        _, app, _, _ = ready(tmp, prepare=prepare)
        r = row(plan(app), "input:0.invert")
        assert r["new"] is True and r["selected"] is False and "wiring" in r["note"]


def test_name_comes_from_the_plan():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, _, _ = ready(tmp, policy=POLICY + f"names:\n  {I4C}: Hallway Switch\n")
        n = plan(app)["device_name"]
        assert n["value"] == n["planned"] == "Hallway Switch" and n["current"] == "Kitchen Wall Switch"


def test_everything_in_one_go():
    with tempfile.TemporaryDirectory() as tmp:
        fleet, app, _, new = ready(tmp)
        changes = {r["path"]: r["new"] for r in plan(app)["settings"]["rows"] if r["selected"]}
        job = run(app, changes={**changes, "sys.device.name": "Pantry"}, password=True, ip=NEW_IP)
        assert job.ok and job.approved, job.view()
        assert [s.key for s in job.steps] == ["settings", "password", "address"]
        assert state(app)[I4C] == "approved" and new.host == NEW_IP and new.password
        assert new.config["sys"]["device"] == {**new.config["sys"]["device"], "name": "Pantry", "eco_mode": True}
        assert new.config["sys"]["location"]["tz"] == "Europe/Berlin"
        assert new.config_writes[-1][0] == "WiFi.SetConfig", "the address comes last"
        text = open(app.state.settings.policy_path, encoding="utf-8").read()
        assert "eco_mode" not in text, "fleet values do not go into the policy"


def test_firmware_first_and_still_waiting():
    def prepare(fleet, new):
        new.stable = "1.8.0"
    with tempfile.TemporaryDirectory() as tmp:
        _, app, _, new = ready(tmp, prepare=prepare)
        assert plan(app)["firmware"] == {"current": "1.7.6", "target": "1.8.0", "status": "todo"}
        job = run(app, "firmware")
        assert job.ok and not job.approved and new.updates == ["stable"] and new.ver == "1.8.0"
        assert state(app)[I4C] == "waiting"
        assert plan(app)["firmware"]["status"] == "done"


def test_failure_keeps_it_waiting_and_the_next_try_skips_what_is_done():
    with tempfile.TemporaryDirectory() as tmp:
        fleet, app, _, new = ready(tmp)
        new.config_ignore = {"sys.device.eco_mode"}
        wanted = {"sys.location.tz": "Europe/Berlin", "sys.device.eco_mode": True}
        job = run(app, changes=wanted, password=True, ip=NEW_IP)
        assert [s.status for s in job.steps] == ["failed", "skipped", "skipped"] and not job.approved
        assert state(app)[I4C] == "waiting" and new.password is None and new.host == I4C_HOST
        new.config_ignore = set()
        p = plan(app)
        assert row(p, "sys.location.tz")["status"] == "ok" and row(p, "sys.device.eco_mode")["selected"]
        assert run(app, changes={"sys.device.eco_mode": True}).approved


def test_failed_address_keeps_it_waiting():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, _, new = ready(tmp)
        new.address_lost = True
        job = run(app, ip=NEW_IP)
        assert job.steps[0].status == "failed" and state(app)[I4C] == "waiting"


def test_nothing_selected_just_approves():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, _, new = ready(tmp)
        assert run(app).approved and state(app)[I4C] == "approved" and not new.config_writes


def test_switches_stay_the_boundary():
    off = {k: False for k in WRITES}
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c, new = ready(tmp, **off)
        p = plan(app)
        assert {p[k]["status"] for k in ("settings", "device_name", "password", "address")} == {"off"}
        url = f"/api/devices/{I4C}/setup"
        for body in ({"phase": "firmware"}, {"phase": "apply", "changes": {"sys.device.eco_mode": True}},
                     {"phase": "apply", "password": True}, {"phase": "apply", "ip": NEW_IP}):
            assert c.post(url, json=body).status_code == 403, body
        assert not new.config_writes and not new.updates and state(app)[I4C] == "waiting"


def test_only_waiting_devices_and_bad_input():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c, new = ready(tmp)
        assert c.post(f"/api/devices/{I4A}/setup/plan", json={}).status_code == 409
        assert c.post(f"/api/devices/{I4A}/setup", json={"phase": "apply"}).status_code == 409
        assert c.post("/api/devices/nope/setup/plan", json={}).status_code == 404
        url = f"/api/devices/{I4C}/setup"
        assert c.post(url, json={"phase": "x"}).status_code == 422
        assert c.post(url, json={"phase": "apply", "changes": {"wifi.sta.ssid": "x"}}).status_code == 422
        p = plan(app, ip="192.168.200.1")
        assert "gateway" in p["address"]["error"]
        assert not new.config_writes


def test_battery_device_gets_no_setup():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c, _ = ready(tmp)
        store = app.state.store
        status = {**store.device(I4C)["status"], "devicepower:0": {"id": 0, "external": {"present": False}}}
        orig = store.device
        store.device = lambda i: {**orig(i), "status": status} if i == I4C else orig(i)
        r = c.post(f"/api/devices/{I4C}/setup/plan", json={"read": False})
        assert r.status_code == 409 and "battery" in r.json()["detail"]


def test_access_covers_one_device_and_one_task():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c, _ = ready(tmp)
        store = app.state.store

        async def go():
            entered, leave = asyncio.Event(), asyncio.Event()

            async def setup():
                with setup_access(I4C):
                    entered.set()
                    await leave.wait()
                    return store.managed(I4C)["id"]

            t = asyncio.create_task(setup())
            await entered.wait()
            try:
                store.managed(I4C)
                raise AssertionError("another task got in")
            except NotApproved:
                pass
            leave.set()
            return await t
        assert asyncio.run(go()) == I4C
        c.post("/api/approval", json={"action": "ignore", "device_ids": [I4C]})
        try:
            with setup_access(I4C):
                store.managed(I4C)
            raise AssertionError("an ignored device got in")
        except NotApproved:
            pass


def test_unreachable_device_is_reported():
    with tempfile.TemporaryDirectory() as tmp:
        fleet, _, c, _ = ready(tmp)
        fleet.devices.pop(I4C_HOST)
        r = c.post(f"/api/devices/{I4C}/setup/plan", json={})
        assert r.status_code == 409 and "could not be read" in r.json()["detail"]


if __name__ == "__main__":
    failed = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        try:
            fn()
            print(f"ok   {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL {name}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
