"""Starts RelayRoster with the simulated fleet, without real devices. For UI work and screenshots.

Usage: python tests/demo.py [port] [--slow-scan]   ->  http://127.0.0.1:8746

--slow-scan: SCAN_NETWORKS=192.168.0.0/16 plus an invalid entry, empty addresses only answer
after 150 ms. Then "Scan network" takes a good minute and progress, remaining time and cancelling
can be watched.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile

os.environ["RELAYROSTER_NO_AUTOAPP"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from app import discovery  # noqa: E402
from app.main import create_app  # noqa: E402
from fake_shelly import FakeShelly, base_config, make_fleet  # noqa: E402
from test_core import make_settings  # noqa: E402


class SlowEmpty(httpx.AsyncBaseTransport):
    """Empty addresses answer with a delay, like an ARP timeout in a real network (only shorter)."""

    def __init__(self, fleet, delay: float):
        self.fleet, self.inner, self.delay = fleet, fleet.transport(), delay

    async def handle_async_request(self, request):
        if request.url.host not in self.fleet.devices:
            await asyncio.sleep(self.delay)
        return await self.inner.handle_async_request(request)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    slow = "--slow-scan" in sys.argv
    port = int(args[0]) if args else 8746
    tmp = tempfile.mkdtemp(prefix="relayroster-demo-")
    fleet = make_fleet(stacks=True)
    # Battery smoke detector: answers during the first scan (button pressed), then sleeps
    smoke = FakeShelly("shellyplussmoke-a0a3b3000401", "PlusSmoke", "SNSN-0031Z", "1.7.1",
                       base_config("Hallway Smoke", **{"smoke:0": {"id": 0, "name": None}}), password="secret-pw")
    smoke.battery, smoke.fleet, smoke.host = 15, fleet, "192.168.10.60"
    fleet.devices[smoke.host] = smoke
    cfg = make_settings(tmp, shelly_password="secret-pw", approval_queue=True)
    app = create_app(cfg, transport=fleet.transport(), autostart=False)
    asyncio.run(app.state.collector.run(scan=True))
    fleet.move(smoke, None)
    # Approval queue: the fleet is approved, two devices still wait and one is ignored
    ids = {d["host"]: d["id"] for d in app.state.store.all_devices()}
    queue = [ids["192.168.10.23"], ids["192.168.10.32"]]
    app.state.store.set_approval("ignore", [ids["192.168.10.51"]])
    app.state.store.set_approval("approve", [i for h, i in ids.items() if i not in queue and h != "192.168.10.51"])
    if slow:
        cfg.scan_networks = ["192.168.0.0/16", "10.0.0.0/8"]
        app.state.collector.plan = discovery.plan_targets(cfg.scan_networks, [])
        app.state.collector.transport = SlowEmpty(fleet, 0.15)
    # Firmware: two stable updates and one beta offer, short check intervals for the demo
    fleet.devices["192.168.10.41"].stable = "1.7.6"
    fleet.devices["192.168.10.31"].beta = "2.2.2-beta2"
    app.state.collector.firmware.poll_s = 1.0
    app.state.collector.reboot_poll_s = 1.0   # restart: short check intervals for the demo
    # Guided setup of the waiting i4: firmware first, then a value from the policy and one the other two i4 share
    fleet.devices["192.168.10.23"].stable = "1.8.0"
    fleet.devices["192.168.10.23"].config["sys"]["location"]["tz"] = "UTC"
    for host in ("192.168.10.21", "192.168.10.22"):
        fleet.devices[host].config["sys"]["device"]["eco_mode"] = True
    app.state.collector.address.poll_s = 1.0
    # Peer comparison: cloud off, different servers -> does not count, listed under "hidden"
    for n, host in enumerate(("192.168.10.21", "192.168.10.22", "192.168.10.23")):
        fleet.devices[host].config["cloud"] = {"enable": False, "server": f"shelly-{n + 11}-eu.shelly.cloud:6022/jrpc"}
    # Older firmware lacks a setting: part of the firmware deviation, not a difference of its own
    fleet.devices["192.168.10.32"].ver = "2.2.2-beta2"
    fleet.devices["192.168.10.32"].config["sys"]["rpc_uart"] = {"enable": False}
    # Add one more change, so the backup history shows something
    fleet.devices["192.168.10.31"].config["cover:0"]["power_limit"] = 250
    asyncio.run(app.state.collector.run())
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
