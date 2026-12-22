"""Approval queue for new devices against the simulated fleet (issue #12).

Usage: python tests/test_approval.py   (or pytest)
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile

os.environ["RELAYROSTER_NO_AUTOAPP"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.store import NotApproved, Store  # noqa: E402
from fake_shelly import FakeShelly, base_config, make_fleet  # noqa: E402
from test_core import make_settings  # noqa: E402
from test_notify import Inbox, HOOK  # noqa: E402

H = {"X-Requested-With": "relayroster"}
I4C = "shellyplusi4-b8d61a000103"
I4C_HOST = "192.168.10.23"
WRITES = dict(allow_config=True, allow_reboot=True, allow_firmware_update=True, allow_set_password=True,
              allow_address=True)


def make(tmp: str, fleet=None, inbox=None, **kw):
    fleet = fleet or make_fleet()
    kw.setdefault("approval_queue", True)
    app = create_app(make_settings(tmp, shelly_password="secret-pw", **kw), transport=fleet.transport(),
                     autostart=False, notify_transport=inbox.transport() if inbox else None)
    return fleet, app, TestClient(app, headers=H)


def sync(app, scan: bool = False) -> None:
    async def go():
        await app.state.collector.run(scan=scan)
        await app.state.collector.notifier.flush()
    asyncio.run(go())


def state(app) -> dict[str, str]:
    return {d["id"]: d["approval"] for d in app.state.store.all_devices()}


def act(c: TestClient, action: str, *ids: str) -> list[str]:
    r = c.post("/api/approval", json={"action": action, "device_ids": list(ids)})
    assert r.status_code == 200, r.text
    return r.json()["changed"]


def approve_all_but(app, c, *keep: str) -> None:
    act(c, "approve", *[i for i in state(app) if i not in keep])


def test_on_by_default_and_everything_waits_on_an_empty_installation():
    assert Settings().approval_queue is True
    with tempfile.TemporaryDirectory() as tmp:
        fleet, app, c = make(tmp)
        sync(app, scan=True)
        assert set(state(app).values()) == {"waiting"}
        ov = c.get("/api/overview").json()
        assert ov["devices"] == [] and ov["findings"] == [] and ov["peers"] == [] and ov["firmware"] == []
        assert len(ov["waiting"]) == len(state(app)) and ov["ignored"] == [] and ov["approval_queue"] is True
        row = next(d for d in ov["waiting"] if d["id"] == I4C)
        assert row["has_snapshot"] and row["last_ok"], "waiting devices are read completely"
        assert app.state.store.latest_snapshot(I4C)["data"]["config"]


def test_battery_device_waits_as_asleep_and_stays_read_only_after_approval():
    from test_notify import SMOKE, add_smoke
    with tempfile.TemporaryDirectory() as tmp:
        fleet = make_fleet()
        smoke = add_smoke(fleet, battery=40)
        fleet, app, c = make(tmp, fleet=fleet, **WRITES)
        sync(app, scan=True)                   # caught awake once
        fleet.move(smoke, None)                # asleep
        sync(app)
        row = next(d for d in c.get("/api/overview").json()["waiting"] if d["id"] == SMOKE)
        assert row["sleeps"] is True and row["battery"] == 40 and row["stale"] is False and row["last_error"] is None
        assert row["can_setup"] is False, "no guided setup for battery devices"
        assert c.get(f"/api/devices/{SMOKE}").json()["device"]["can_setup"] is False
        # Only Approve and Ignore: after approval it is listed, but still never written to
        assert act(c, "approve", SMOKE) == [SMOKE]
        ov = c.get("/api/overview").json()
        assert next(d for d in ov["devices"] if d["id"] == SMOKE)["sleeps"] is True
        r = c.post(f"/api/devices/{SMOKE}/reboot")
        assert r.status_code >= 400 and "Battery device" in r.text


def test_existing_database_counts_as_approved():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, _ = make(tmp, approval_queue=False)
        sync(app, scan=True)
        path = app.state.settings.db_path
        app.state.store.db.close()
        db = sqlite3.connect(path)             # like a database written by 1.3.0
        db.execute("ALTER TABLE devices DROP COLUMN approval")
        db.commit()
        db.close()
        fleet, app, c = make(tmp)
        assert set(state(app).values()) == {"approved"}
        fleet.devices["192.168.10.99"] = FakeShelly(
            "shellyplus1-441793000399", "Plus1", "SNSW-001X16EU", "1.7.6", base_config("Brand new"))
        sync(app, scan=True)
        assert [i for i, s in state(app).items() if s == "waiting"] == ["shellyplus1-441793000399"]


def test_waiting_device_is_never_written_to():
    with tempfile.TemporaryDirectory() as tmp:
        fleet, app, c = make(tmp, **WRITES)
        sync(app, scan=True)
        for prepare in ("waiting", "ignored"):
            if prepare == "ignored":
                act(c, "ignore", I4C)
            fleet.devices[I4C_HOST].calls.clear()
            policy = c.get("/api/policy").json()
            tries = [
                (f"/api/devices/{I4C}/name", {"name": "New name"}),
                (f"/api/devices/{I4C}/config", {"changes": {"sys.device.eco_mode": True}}),
                (f"/api/devices/{I4C}/reboot", None),
                ("/api/firmware/update", {"device_ids": [I4C]}),
                ("/api/restart", {"device_ids": [I4C]}),
                ("/api/auth/rollout", {"device_ids": [I4C]}),
                ("/api/address/apply", {"items": [{"device_id": I4C, "ip": "192.168.10.77"}]}),
                ("/api/apply", {"items": [{"device_id": I4C, "changes": {"sys.device.eco_mode": True}}],
                                "policy": {"scope": "overrides", "path": "sys.device.eco_mode", "value": True,
                                           "comment": "x"}}),
            ]
            for url, body in tries:
                r = c.post(url, json=body)
                assert r.status_code == 409, (url, r.status_code, r.text)
                assert "Approve it first" in r.text, (url, r.text)
            assert fleet.devices[I4C_HOST].calls == [], "refused before any network access"
            assert c.get("/api/policy").json() == policy, "no rule left behind in the policy"
            failed = [e for e in app.state.store.audit(I4C) if not e["ok"]]
            assert failed == []


def test_the_guard_sits_in_the_collector_too():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, _ = make(tmp, **WRITES)
        sync(app, scan=True)
        col = app.state.collector
        for call in (lambda: col.rename(I4C, "X"), lambda: col.set_config(I4C, {"sys.device.eco_mode": True}),
                     lambda: col.reboot(I4C), lambda: col.set_auth(I4C)):
            try:
                asyncio.run(call())
            except NotApproved:
                continue
            raise AssertionError("write was not refused")


def test_approve_makes_it_part_of_the_fleet():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c = make(tmp, **WRITES)
        sync(app, scan=True)
        assert act(c, "approve", I4C) == [I4C]
        assert act(c, "approve", I4C) == [], "already approved"
        ov = c.get("/api/overview").json()
        assert [d["id"] for d in ov["devices"]] == [I4C] and I4C not in [d["id"] for d in ov["waiting"]]
        assert c.post(f"/api/devices/{I4C}/name", json={"name": "Approved"}).status_code == 200
        entry = next(e for e in app.state.store.audit(I4C) if e["action"] == "approval")
        assert (entry["old"], entry["new"], entry["ok"]) == ("waiting", "approved", True)
        assert c.post("/api/approval", json={"action": "approve", "device_ids": ["nope"]}).status_code == 404
        assert c.post("/api/approval", json={"action": "delete", "device_ids": [I4C]}).status_code == 422
        assert act(c, "ignore", I4C) == [], "an approved device is not ignored by accident"


def test_waiting_device_does_not_change_the_views_of_the_fleet():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c = make(tmp)
        sync(app, scan=True)
        approve_all_but(app, c, I4C)
        ov = c.get("/api/overview").json()
        for part in ("devices", "findings", "peers", "firmware", "kind_hints"):
            assert I4C not in str(ov[part]), part
        assert I4C not in str(c.get("/api/bulk/paths").json())
        # its own page shows what the policy would report, without changing the overview
        page = c.get(f"/api/devices/{I4C}").json()
        assert page["device"]["approval"] == "waiting" and page["device"]["has_snapshot"] and page["findings"]
        assert c.get("/api/overview").json()["findings"] == ov["findings"]


def test_address_of_a_waiting_device_is_taken():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c = make(tmp, **WRITES)
        sync(app, scan=True)
        approve_all_but(app, c, I4C)
        other = next(i for i, s in state(app).items() if s == "approved")
        r = c.post("/api/address/apply", json={"items": [{"device_id": other, "ip": I4C_HOST}]})
        assert r.status_code == 422 and I4C in r.text


def test_ignored_survives_scan_new_address_and_new_id():
    with tempfile.TemporaryDirectory() as tmp:
        fleet, app, c = make(tmp)
        sync(app, scan=True)
        assert act(c, "ignore", I4C) == [I4C]
        dev = fleet.devices[I4C_HOST]
        dev.calls.clear()
        sync(app)
        assert dev.calls == [], "ignored devices are not read"
        fleet.move(dev, "192.168.10.88")
        sync(app, scan=True)
        assert state(app)[I4C] == "ignored" and app.state.store.device(I4C)["host"] == "192.168.10.88"
        dev.id = "shellyi4g9-b8d61a000103"     # firmware renames the device, same MAC
        sync(app, scan=True)
        assert I4C not in state(app) and state(app)[dev.id] == "ignored"
        ov = c.get("/api/overview").json()
        assert [d["id"] for d in ov["ignored"]] == [dev.id] and dev.id not in str(ov["waiting"])
        assert act(c, "restore", dev.id) == [dev.id] and state(app)[dev.id] == "waiting"


def test_forget_starts_over():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c = make(tmp)
        sync(app, scan=True)
        act(c, "approve", I4C)
        assert c.delete(f"/api/devices/{I4C}").status_code == 200
        sync(app, scan=True)
        assert state(app)[I4C] == "waiting"


def test_switching_the_queue_off_approves_waiting_only():
    with tempfile.TemporaryDirectory() as tmp:
        _, app, c = make(tmp)
        sync(app, scan=True)
        act(c, "ignore", I4C)
        assert c.put("/api/settings", json={"settings": {"approval_queue": False}}).status_code == 200
        left = state(app)
        assert left.pop(I4C) == "ignored" and set(left.values()) == {"approved"}
        assert act(c, "restore", I4C) == [I4C] and state(app)[I4C] == "approved", "no waiting without the queue"
    with tempfile.TemporaryDirectory() as tmp:     # switched off via the environment
        _, app, _ = make(tmp)
        sync(app, scan=True)
        _, app, _ = make(tmp, approval_queue=False)
        assert set(state(app).values()) == {"approved"}


def test_notifications_only_new_device_while_waiting():
    with tempfile.TemporaryDirectory() as tmp:
        fleet, inbox = make_fleet(), Inbox()
        dev = fleet.devices[I4C_HOST]
        fleet.move(dev, None)
        _, app, c = make(tmp, fleet, inbox, notify_webhook_url=HOOK, notify_offline_after=1)
        sync(app, scan=True)
        approve_all_but(app, c)
        sync(app)
        inbox.clear()
        fleet.move(dev, I4C_HOST)
        sync(app, scan=True)
        assert [(e["type"], e["device_id"], e["waiting"]) for e in inbox.events()] == [("new_device", I4C, True)]
        assert "waiting for approval" in inbox.hooks()[0]["text"]
        inbox.clear()
        fleet.move(dev, None)
        sync(app)
        assert inbox.events() == [], "a waiting device is not reported as offline"
        act(c, "approve", I4C)
        sync(app)
        assert [e["device_id"] for e in inbox.events("offline")] == [I4C]


def test_store_default_is_approved():
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(os.path.join(tmp, "x.sqlite3"))
        store.device_seen("192.0.2.1", {"id": "a", "mac": "AA"})
        assert store.device("a")["approval"] == "approved"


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
