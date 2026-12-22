# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

- **Guided setup for a waiting device** (#12). "Set up…" on the tab "Waiting" and on the device page brings a new device
  in line in one go: stable firmware first (confirmed on its own, the device is read again afterwards), then name and
  settings, device password and static address. Values come from the policy; where it says nothing, the value all
  approved devices of the same type share is suggested (at least two devices). Every step and value can be left out,
  every step needs its write switch. The device is approved once all selected steps succeeded, otherwise it keeps
  waiting and the next try leaves out what is already in place. Not offered for devices running on battery
- API: new `POST /api/devices/{id}/setup/plan`, `POST /api/devices/{id}/setup` and `GET /api/setup/job`; waiting devices
  carry `can_setup`
- **Battery devices (Shelly Plus Smoke, Plus H&T, H&T Gen3)** are shown as "asleep" instead of unreachable. They
  sleep with Wi-Fi off between wake-ups, so a sync almost never reaches them. RelayRoster keeps their last read,
  shows "last seen" and the battery level (a warning at 20 % or less), sends no offline or back-online
  notifications for them and does not write to them (rename, settings, password, restart, firmware, static
  address, bulk changes). A battery device on external power (USB add-on) stays awake and counts like any other
  device. Detection uses `devicepower:0` in the status, or the model for devices not read yet

## [1.4.0] - 2026-12-22

- **New devices wait for approval** (#12). A newly found device is read, but not checked against the policy, not
  compared, not part of bulk changes and never written to until you approve it. The Devices page has the tabs
  "Waiting" and "Ignored", the dashboard says when something waits. Approve and ignore work for one or many devices.
  An ignored device stays ignored after a scan, also with a new address or ID, and can be brought back. "Remove
  from RelayRoster" makes a device wait again when the next scan finds it
- The queue is a new setting, "New devices wait for approval" (`APPROVAL_QUEUE`), **on by default**. Devices known
  before the update count as approved; on an empty installation everything found waits. Switching it off approves
  the waiting devices
- API: `/api/overview` has `waiting`, `ignored` and `approval_queue`; new `POST /api/approval`; write calls for a
  device that is not approved answer 409. Webhook events `new_device` carry `waiting`

## [1.3.0] - 2026-12-22

- Device page: the cards "Findings" and "Differs from its type" are now one card **"Deviations"** with one row per
  cause, also in the Findings tab. "Fix…" writes a single setting and "Fix all" every writable one, both through the
  usual preview; "Update to …" opens the firmware update, also when the device only offers a beta. Rows that
  RelayRoster cannot fix say why. The API adds `deviations` to a device and the mode `device` to `/api/apply/preview`
- Peer comparison: a setting that a device lacks only because of its older firmware (e.g. `sys.rpc_uart.enable`, new
  in 2.2.2) no longer counts as a difference. It is listed as hidden with the reason and belongs to the firmware
  deviation on the device page. Rows without buttons say that RelayRoster does not write the setting

## [1.2.0] - 2026-12-15

- **Notifications via ntfy or webhook** (#11). Settings has a new group "Notifications": an ntfy topic URL (with
  optional access token) and/or a webhook URL that receives JSON. Events: device offline (after
  `NOTIFY_OFFLINE_AFTER` failed syncs in a row, 2 by default) and back online, new device found, new deviation from
  the policy and failed write actions. Each type can be switched off. One message per sync, write failures within
  10 seconds are sent together, the first inventory and existing findings are not reported. "Send test
  notification" checks the URLs. Nothing is written to devices. See docs/configuration.md

## [1.1.2] - 2026-12-15

- Fixed: assigning a device to a profile (or any other profile edit from the UI) could write invalid YAML
  (`profiles:   -`, "sequence entries are not allowed here") when no comment line sat between `profiles:` and the
  first profile. Profiles ending in a flow list such as `id: [..]` also gained one blank line per edit

## [1.1.1] - 2026-12-15

- Fixed: the device page returned "Internal Server Error" for devices that report an empty configuration
  component (seen on Plus i4 Gen3 and 1 Mini Gen3). Sorting the settings no longer assumes every path has a dot

## [1.1.0] - 2026-11-27

- Device settings: **"Static address…" in the Wi-Fi and Ethernet cards** opens the address change for this
  device, also when it is inside its block or has none. Suggested is the next free address of its block, else
  the current one (DHCP -> static in place). A typed address is checked again right away. A change counts as
  done only when the device reports the static values as stored
- **Static addresses only with values from the policy.** Netmask, gateway and DNS server always come from
  `network` in the policy, no longer from the device's own static configuration. The address is written only when
  `subnet`, `dhcp_pool`, `gateway` and `nameserver` are all set and the address is a host address of the subnet,
  outside the DHCP pool, inside the device's block and neither gateway nor DNS server. Saving the policy reports a
  gateway outside the subnet and blocks that overlap the DHCP pool or contain the gateway or DNS server
- Device settings: "Enabled" is the first row of every component. Wi-Fi lists the station first (enabled, SSID,
  IPv4 mode), then the fallback network, the access point and roaming
- **Policy and Profiles are one page.** "Policy" has the tabs Rules, Overrides and YAML. Rules lists the baseline
  and the profiles in the order they are evaluated. The **baseline can be edited without YAML** now, with the same
  rule editor and live preview as a profile (current value per device, resulting findings). Overrides lists every
  device override with its comment, read only. YAML is the former Policy editor. Old links (`#profiles`,
  `#profiles/<name>`) lead to the new place; the source "Baseline" or "Override" of a finding links there too
- Navigation grouped by what a page is for: Dashboard and Devices on top, then Checks (Findings, Peer comparison,
  Firmware), Target state (Policy), Tools (Bulk change, Backups) and System (Activity, Settings)
- Device list: search, type and status stay in the filter bar; the filters for address, findings, firmware,
  password and radio stack open with "Filters", which shows how many of them are set. The button to change a
  setting on the devices shown is called "Bulk change", like the page it opens, and carries its icon
- Dashboard: "Device types" shows the type as in the device list, the function first and generation and form
  factor in the line below, instead of one long name that wrapped
- Dashboard: the tile "Peer differences" says "All consistent" at 0, in line with the other tiles
- Device overview: the policy profiles of a device are a card of their own (one row per profile, with where it
  applies from, "Remove" and "Add to profile") instead of chips and a select inside the device data. The four
  cards are of similar length; the empty "Profile" field is gone and is called "Device mode" where a device has one
- Policy editor shows line numbers and the position of the cursor. A YAML error names its line first, marks it
  beside the text and jumps there with a click; long lines scroll sideways instead of wrapping
- The hint "rule could match by function" no longer appears for a rule that picks only some devices of a kind
  (for example a list of IDs for one purpose): `kind` would match the others too

- Firmware updates of several devices run at the same time, four by default ("Parallel firmware updates" in
  Settings, `FIRMWARE_PARALLEL`; 1 keeps the old one-after-the-other). The update dialog shows the step of every
  device: check, request, install, restart, verify, with the seconds each step began

- Fixed: only one job at a time. A firmware update no longer starts while settings, restarts or passwords are being
  written, and the single "Restart" waits until a running job has finished (#59)
- Fixed: a firmware update skips devices with a moving shutter; `calibrating` counts as moving in every job (#60)
- Fixed: an incomplete answer of a booting device no longer ends a firmware update or restart as failed; unexpected
  errors of a firmware update are recorded in Activity (#61)
- Fixed: after a firmware update the MAC is compared, so another device at the same address is not reported as
  updated (#62)

- **Apply address plan** (new write function, off by default, switch "Allow address changes" / `ALLOW_ADDRESS`):
  devices outside their address block get the next free address of the block as a static address on the device.
  Preview with editable address, one device after another, check that the address is free, wait for the device at
  the new address and compare its ID; no rollback. `network` in the policy accepts `gateway` and `nameserver` for
  devices that are on DHCP

- Policy: `match` in profiles and address blocks accepts `kind` (what the hardware does: `2PM`, `i4`, `Plug`) and
  `variant` (`Standard`, `Pro`, `Mini`), so one rule covers all generations and survives firmware updates that
  rename device IDs. The default policy matches "Button input" by `kind: i4`. Findings shows a hint for rules that
  still match by a glob on `app` or `id` where `kind` would do; existing policies are not changed
- Device list: the type filter also offers function, generation and form factor

- Peer comparison: "Use majority" writes the majority value to the differing devices through the usual preview,
  optionally with a rule in the policy; "Set…" opens Bulk change with the setting and the type filled in. Needs
  "Allow config changes"

- Findings and the peer comparison show a readable name per setting ("Switch 0 · Auto off", "Password
  protection") and the note what is wrong; the path follows below in small type. The API adds `label` to findings
  and peer rows

- Dialogs close in one way: Cancel or Close in the footer (or Esc); no X in the header and no closing by a click
  next to the dialog. Confirmations are dialogs of the app with a named button instead of the browser's own

- Dashboard: the tile "Firmware updates" is now "Updates" and opens the device list filtered by "Update available"

- Every table can be sorted by a click on a column heading (ascending, descending, back to the default order);
  pages remember the sort per table
- Dashboard: "Needs attention" shows the address as first column, links it to the device and can be sorted;
  "Device types" can be sorted

- Dates, times and numbers follow the browser's locale and time zone, with a four-digit year and without "at";
  log tables (Activity, Backups) show seconds. Every time has the full ISO 8601 time with offset as tooltip

- "Audit log" is now called **Activity** (`#activity`; `#audit` still works). The CSV export is named
  `relayroster-activity.csv`; the API path `/api/audit` is unchanged
- The product name is written "RelayRoster" everywhere in the UI
- Back to Tabler's neutral greys for the page background, cards, borders and text, and to Tabler's plain active
  navigation; the navy tint and the marker bar from 1.0.2 are gone. Navy stays for buttons and links

## [1.0.2] - 2026-11-15

- Device types show the function first: "Shelly 2PM" with "Gen4" or "Gen2 · Pro" below instead of "Shelly 2PM Gen4"
  or "Shelly Pro 2PM". "Plus" is shown as Gen2; Pro and Mini as form factor; DC and the plug types as suffix.
  Group headings (firmware, peer comparison, bulk change) read "Shelly 2PM · Gen4". The order number is in the
  tooltip, the device details and the search. The API adds `kind`, `variant`, `suffix`, `type_name` and `type_sub`
- Navigation: "Roster" instead of the old "Fleet"; Bulk change moved to Roster; "Sync now" only on pages with
  device data
- Findings: columns line up across devices; no repeated source text next to the badge
- New colour palette for light and dark mode (see docs/assets/BRAND.md)

## [1.0.1] - 2026-11-15

- Trademark notice in the footer of the app and on the sign-in page
- Image based on Python 3.15; CI tests on the same version
- FastAPI 0.162.5
- Community files: CONTRIBUTING.md, SECURITY.md, CODE_OF_CONDUCT.md, issue and pull request templates

## [1.0.0] - 2026-11-15

First public release.

- Discovery by HTTP scan, periodic reads of all Shelly Gen2+ devices
- Target policy (`policy.yaml`) with baseline, profiles and overrides, address plan and naming plan
- Peer comparison of devices of the same type, without any policy
- Versioned configuration backups with diff, download and restore
- Firmware overview and updates (stable and beta)
- Write functions behind individual switches, all off by default: edit configuration, apply profiles, bulk change,
  rename, restart, set device password
- Audit log for every write action, CSV export
- Sign-in via OIDC
- Container images for amd64 and arm64 on `ghcr.io/detmud/relayroster`
