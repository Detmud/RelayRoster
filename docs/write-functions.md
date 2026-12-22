# Write functions

## Read-only by default

The RPC client only lets `*.Get*` and `*.List*` methods through (`app/shelly.py`); any other call fails before it
reaches the network. Each write function has its own switch in **Settings**, all off by default:

| Switch | Calls it allows |
|---|---|
| Allow config changes | `<Component>.SetConfig`, only with fields from the allow list in `app/writable.py` (also used for device names, profiles, bulk change and restore) |
| Allow firmware updates | `Shelly.CheckForUpdate` without parameters, `Shelly.Update` with exactly `{"stage": "stable"\|"beta"}` |
| Allow restarting devices | `Shelly.Reboot` without parameters |
| Allow address changes | `WiFi.SetConfig` / `Eth.SetConfig` with the static address fields only |
| Allow setting device passwords | `Shelly.SetAuth`, only to set a password on devices that have none |

A switch only covers approved devices: a device that is waiting for approval or ignored is never written to.
The only exception is the guided setup, which you start and confirm for one waiting device; it needs the same switches.

The test suite checks every request sent to the simulated devices against these rules. Every write action is
recorded in the audit log (page Activity).

**Use at your own risk.** Firmware updates restart devices, and a wrong setting can switch a load or stop a shutter.
Test write functions on a device that is not doing anything important first.

## How writing works

All of them follow the same pattern: preview first, then a background job that handles one device after the other
(firmware updates: several at a time),
checks the device identity (`Shelly.GetDeviceInfo`) before writing, aborts if the device changed since it was last
read, reads the device back, stores a snapshot and writes the audit log (page Activity).

- **Edit configuration** (device page, Settings tab, "Edit"): changes collect as a draft, "Review & write" shows the
  exact calls (e.g. `Cover.SetConfig {"id": 0, "config": {"power_limit": 280}}`), then they are written. "Use …"
  takes the policy target or the majority of same-type devices into the draft. Writable fields are listed in
  `app/writable.py`. Deliberately not writable: Wi-Fi client settings (a device could lock itself out; the static address has its
  own function below), passwords,
  `sys.device.profile`, calibration and measured values, scripts, schedules, webhooks and KVS.
- **Fix on all / Apply profile / Bulk change**: write a fixed target value from a finding, a whole profile, or one path
  and value for many devices. The preview shows per device whether a value will change, is already set, is not
  supported or not writable. Bulk change can also record the rule in `policy.yaml` so later drift is reported.
- **Restore**: play a configuration from a backup back onto the same device, with a preview of every path that changes.
- **Firmware updates**: per device, per type or all (moving shutters are skipped), up to four devices at the same time
  ("Parallel firmware updates" in Settings, `FIRMWARE_PARALLEL`; 1 = one after the other); `Shelly.CheckForUpdate`,
  then `Shelly.Update`, then wait for the new version (up to 180 s). The dialog shows the step of every device: check,
  request, install, restart, verify. Beta only when explicitly chosen. Firmware URLs are never accepted.
- **Restart**: `Shelly.Reboot`, confirmed once the device answers again with a lower uptime.
- **Apply address plan**: gives devices that are not in their address block (`network` in the policy) the next free
  address of the block as a **static address on the device**, not as a reservation in the router. Per device:
  nothing may answer at the new address, then the address is set, RelayRoster waits for the device there (90 s)
  and compares its ID. Netmask, gateway and DNS server come from `network` in the policy only, never from the
  device. The address is set only when `subnet`, `dhcp_pool`, `gateway` and `nameserver` are all set and the new
  address is a host address of the subnet, outside the DHCP pool, inside the device's block and neither gateway
  nor DNS server; the gateway has to be in the same subnet. "Static address…" in the Wi-Fi and Ethernet cards of a
  device does the same for that one device; its current address can be kept if it fits these rules. One
  device after another, never next to a firmware or apply job; moving shutters are skipped. There is no rollback:
  a device that does not come back is reported with both addresses. Everything that addresses the device by IP
  needs the new address afterwards.
- **Guided setup** ("Set up…" on a waiting device): firmware (stable) with its own confirmation, then after reading the
  device again name and settings, device password and static address with a second one. It uses the functions above,
  one after the other, with their checks and audit entries. Values come from the policy first; where it says nothing,
  from what all approved devices of the type have in common (at least two devices, marked as "Fleet", written to the
  device only). Values the fleet does not agree on and values that depend on the wiring (swapped or inverted inputs
  and directions) are not selected. A step whose switch is off is left out. If a step fails, the following ones do not
  start and the device keeps waiting; there is no rollback.
- **Set device password**: rolls the password from Settings out to devices that have none.

Shellies without a device password can be controlled by anyone in the same network. The UI marks them as "open";
`security.require_auth: true` in the policy turns that into findings.
