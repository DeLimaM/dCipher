# Firmware: standalone recording, upload to the NAS, USB service

The board alone on the OBD port is only a **buffer towards the NAS**: it keeps **the whole bus**, unfiltered, in its
archive and sends it to the NAS, from the oldest sector to the newest, as soon as a link exists. Trips, signals and the
live view are derived from that archive by the NAS (`src/dcipher/core/archive.py`, `../docs/sync.md`), never by the
board: changing that logic does not require flashing. Code: `main/auto_mode.c` (recording), `main/auto_net.c`
(network), `main/auto_config.c` (settings), decisions in plain C in `components/tripcore/`.

## Bridge or recorder

At boot (`app_main`): **computer detected on USB** within 1.5 s (SOF frames) → slcan bridge; **otherwise** (12 V
terminal block, USB charger, WiCAN's OBD port) → recorder. The two never use CAN at the same time.

A computer plugged in during recording, present for 1 s without interruption (`tn_host_switch_due`), closes the
capture (RAM sector written), closes CAN and restarts the board, which then picks the bridge. Not with `BENCH=1` (that
would loop). Marker in RTC memory: if the bridge does not find the computer again after that restart, the board goes
back to standalone and only switches again after being unplugged for at least 5 s (`TN_HOST_REARM_MS`) followed by a
new plug-in: never a restart loop. A USB charger sends no SOF: no effect. Asleep, USB does not wake the board
(`sleep.md`).

The computer gone from the bridge (no SOF for 3 s without interruption, `tn_host_gone_due`): the bridge closes CAN,
even with `slcand` still holding the channel open, and restarts the board, which then finds no computer and picks the
recorder. The boot after it is named `host_left` (`reset` sent to the NAS). Checked between two slcan commands, so a
service command in progress (`XT erase`) finishes first. A computer that stops its SOFs without being unplugged
(system sleep, USB autosuspend of the port) counts as gone: the recorder switches back to the bridge as soon as they
return, since this restart leaves no mark that would disarm `tn_host_switch_due`. The two directions need a change of
state of the cable (3 s absent, then 1 s present): no restart loop.

## Captures and archive

- A *capture* runs from the first frame on the bus until 10 s of silent bus (`TC_SILENT_AFTER_MS`) or a power cut. No
  notion of trip in this split.
- Kept: **every** 11-bit frame received, in the trip format (`src/dcipher/core/tripfile.py`), plus events (receive
  overflow, bus-off, signal dropped, time anchor, loss for lack of buffer).
- Archive (`main/archive.c`, `components/tripcore/tcarchive.c`): ring of 4 KB sectors with CRC, no file system.
  **microSD** when the WiCAN has one (`microsd.md`); otherwise, or after 3 failed writes on the card, **internal
  memory**: 12.5 MB `trips` partition (`partitions.csv`), ~17 min of whole bus. Power cut: at most the current sector
  is lost. Archive full of unsent sectors: the oldest are overwritten and counted (`overwritten`).
- CAN reception in IRAM (`CONFIG_TWAI_ISR_CACHE_SAFE`): it keeps running during writes. On internal memory, an erase
  freezes the caches; the receive queue (256 frames) absorbs ~150 ms of bus, beyond that lost frames are counted
  (`rx_dropped`).
- The recorder never waits for storage or the network: buffers taken from a PSRAM pool, written by the `archive` task
  (`microsd.md`).
- Recorder priority: 8, above MicroLink's tasks (7 at most), whose cryptography would freeze it.

## Polling (`POLL`)

- **Listen-only by default**: TWAI without a TX pin. `POLL=1` (NVS): TWAI in normal mode from boot, so **the board
  acknowledges bus frames even with the engine off**, but only sends requests with the engine running (by default
  broadcast rpm `186` ≥ 300), controller error active.
- **List supplied by the NAS** (`GET /api/poll?format=text`, derived from `definitions.yaml`), read on every connection
  (`If-None-Match`: nothing is transferred if it has not changed), checked by `tc_poll_plan_parse` (read-only, bounds),
  kept in NVS (`main/poll_plan.c`) and swapped in between two requests. With no stored list: the one compiled into the
  firmware (`TC_POLL_PLAN_DEFAULT`, `tools/gen_tables.py`). The list also carries the "engine running" condition. The
  status sent to the NAS says where the list in use comes from (`plan.source`): `nas` as soon as the NAS has served or
  confirmed it (304), `firmware` otherwise.
- One request at a time, 50 ms apart at least, every frame passed through `slcan_tx_allowed`.
- A PID silent 5 times in a row is removed (`TC_POLL_MAX_MISSES`), a DID out of range after 3 refusals;
  `signal_dropped` event. Stops on bus-off, an error state or the service being refused (NRC 0x11) until the next
  engine start; after a stop of more than 2 min, polling starts over.
- The 7E0 requests sent by the board do not appear in captures (no self-reception outside self-test); the 7E8
  responses do.

## Upload

- Networks: up to 4 known Wi-Fi networks and a **phone hotspot** (`HOTSPOT_SSID`), in **one list**
  (`tcfg_link_list`): apart from its name, the hotspot is a network like the others. The strongest visible one is
  joined, and every network sends the same thing: everything waiting in the archive, whatever its age, the firmware
  image and the settings included. The hotspot enters the list only with Tailscale set up.
- **Always through Tailscale** (MicroLink, `main/tailnet.c`): on a known Wi-Fi as on the hotspot, the board reaches
  the NAS at its tailnet address (`TS_URL`), so a known network need not share the NAS's LAN. The provisioned
  `INGEST_URL` is only used, directly, by a board without Tailscale settings or built without MicroLink; a tunnel that
  fails never falls back to it.
- A session that fails (Wi-Fi, tunnel or NAS) sets that network alone aside for 2 min (`TN_RETRY_MS`): another one
  takes over meanwhile, instead of the same network being joined again at every scan, and the network comes back
  before sleep (5 min of silent bus), for a second attempt in the same stop.
- Scan when there is a reason to connect (capture in progress or to send, status to report, time to get): every 30 s,
  and immediately when a capture closes. Capture in progress: every 5 s during the first 3 minutes of the capture (a
  phone hotspot is only visible briefly), then every 15 s. A scan that sees no network of the list, during a capture,
  is followed by one probe naming a network not seen, each in turn (`tn_probe_next`): an iPhone may only answer a
  probe that names it. A link stays open as long as it holds: no switch to a stronger network meanwhile.
- **No scan at all while the MediaNav key acknowledges the raw bus** (`medianav_link.h`, NAS setting `medianav`): a
  scan leaves the radio's channel for seconds. A link already open stays open; once the key is off (ignition off),
  the scans above resume and the archive goes to the NAS. A trip without any connection is dated by the NAS from the
  board's uptime (same boot) or the vehicle clock.
- On every connection: time (`GET /api/health`), polling list, settings (`GET /api/config`, next section), then the archive **from the oldest sector to the
  newest** (`PUT /api/archive`, chunks of 16 sectors through the tunnel, 64 directly, SHA-256 hash; marked as sent only when the
  NAS returns the same one; body in one write, TCP send buffer of 16 KiB in `sdkconfig.defaults`). Once caught up during a capture, sectors go out as they come, once per second: that is
  the live view, nothing more. The NAS refuses a chunk: new attempt in 10 min. Format: `../docs/protocols.md`.
- `POST /api/device`: board status, every 30 s during a lasting connection (`state: uploading`, `upload_done`,
  `upload_total` in sectors during a catch-up; `live` once caught up during a capture): the only status feedback, no
  console. `reset` gives the reason for the current boot (`esp_reset_reason` name, `sleep_bus` for a wake-up from
  sleep on bus activity, `sleep` on the battery voltage), and `sleep` the report of that sleep (`firmware/sleep.md`);
  after a crash, `crash` gives its cause and call stack (`main/reset_info.c`: wrapped panic handler, RTC memory).
  Addresses are translated with the ELF of the same build:
  `xtensa-esp32s3-elf-addr2line -pfiaC -e slcan_bridge.elf <addresses>`.
- MicroLink: ordinary sockets fail with `EHOSTUNREACH` until the tunnel is up, hence `tailnet_wake`. MicroLink only
  opens one DERP relay and sends everything through it: it must be the NAS's, which the NAS picks and may change.
  `tools/fetch_tailnet.py` turns MicroLink's hard-coded region into a variable and exposes each peer's region;
  `main/tailnet.c` starts on the region kept in NVS (namespace `tailnet`, key `derp`; 18, Paris, by default). Once
  the NAS's region is known and differs (`tn_relay_follow`), the board keeps it, and if the tunnel failed, starts
  again on it once, within the same session. The status gives the region in use (`relay`), the error of a failed
  tunnel both regions (`relay <board>/<NAS>`). Its identity is kept in NVS (namespaces `microlink`, `ml_peers`). The same script patches `wireguard_lwip`: over the DERP relay, the MicroLink
  task that processes received packets reset `netif->state` to NULL while the tcpip thread was sending (lwIP without
  core locking), causing a `LoadProhibited` crash during uploads. The link is now only reported on a real change, and
  sending drops the packet if the state is NULL (TCP retransmits it). After changing these patches: rerun
  `python3 tools/fetch_tailnet.py`, then rebuild.

## Settings from the NAS

Two layers, so that the firmware does not change when a network, the hotspot or polling does:

- **Bootstrap**, written by `tools/provision.py` (next sections): at least one known Wi-Fi, the NAS address and the
  token, enough to reach the NAS. Never replaced by the NAS: a mistake there cannot cut the board off from it.
- **NAS settings** (`GET /api/config?format=text`, `main/nas_config.c`, format and keys: `../docs/protocols.md`):
  extra known networks (after the provisioned ones, four in all, a provisioned name never replaced), hotspot and
  Tailscale (replace the provisioned ones), `poll 0` (turns polling off). Read on every connection (`If-None-Match`),
  checked by `tcfg_parse`, kept in NVS (`config` key) and applied at boot, before the first connection. New settings
  restart the board right away, over any network (`settings_restart_due`, `restart_for_settings`): the upload is
  skipped, a capture in progress is closed like for a computer (last sector written, CAN closed), and both resume
  after the restart; the NAS joins the two halves of the trip. Never two restarts in a row for
  the same settings: the etag goes into RTC memory (`reset_info_mark_settings`), and settings still not applied after
  their restart are reported (`last_error`) instead of restarting again.
- **Polling**: the provisioned `POLL` is a ceiling. The NAS can turn it off, never on: transmitting on the bus stays a
  decision made at provisioning, with the board in hand.
- Status (`POST /api/device`): `config.applied` is the etag in use since this boot (empty: provisioning only),
  `config.stored` the one waiting for the next boot; `reset` is `settings` after a restart that applied them. The
  dashboard shows it under "Board settings" and "Last restart".
- Never served by the NAS, compiled into the firmware: the whitelist, the bit rate, the polling bounds (`tripcore.h`),
  the sleep thresholds.
- A NAS without settings (404), or refusing them, leaves the board on what it has.

Remaining reason to flash for polling: answers are read as single frames only (`tc_poll_response`), so a DID answering
more than 4 data bytes is timed out and dropped.

## Time

No set clock. At every boot, `GET /api/health` gives the time and a
`TC_EV_TIME_ANCHOR` marker is written into each capture chunk: the time stays correct after a power cut. A capture made
entirely off-network: dated by the NAS from the vehicle's minute counter (frame `350`), see `../docs/sync.md`.

## USB service commands (`main/board_service.c`)

Bridge mode, CAN channel **closed** (BELL otherwise); no path to the bus. Lines starting with `X`, the only ones allowed
to exceed 32 characters: `XI` status (firmware, polling list, storage, sectors waiting), `XV`, `XS`, `XO` sleep
(`sleep.md`), `XD` and `XT erase` microSD (`microsd.md`). Captures never go over USB: they go to the NAS over the
network. On the laptop: `dcipher board` (`../docs/sync.md`).

## LED

RGB LED, the colour also says where the data stands: `led.md`.

## Provisioning (`tools/provision.py`)

The bootstrap (previous section). From `~/.config/voiture-ecu/board.env`: Wi-Fi (`WIFI_SSID`, extra networks `WIFI_SSID_1` to `_3`), NAS (`INGEST_URL`,
`INGEST_TOKEN`), hotspot (`HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL`), `POLL`, `BENCH`. `--flash` writes the
image to the NVS partition (0x9000) only: archive kept, NAS polling list and settings erased (fetched again on the next
connection, then applied by a restart),
MicroLink identity erased (the board registers again, hence a reusable, pre-approved Tailscale key). Without
provisioning, the board records but sends nothing and does not poll.

```sh
PATH=$HOME/.espressif/python_env/idf6.0_py3.12_env/bin:$PATH python firmware/tools/provision.py --flash   # from the repository root
```

`python` must be the ESP-IDF environment's (`esptool` is there). The WiCAN, which is not powered through USB-C, is
provisioned on the OBD port, ignition off.

Hotspot components: `.venv/bin/python firmware/tools/fetch_tailnet.py` (pinned versions, hashes checked, in
`~/.cache/voiture-ecu/third_party/`). Without them, the firmware still builds, uploading directly to `INGEST_URL` over known Wi-Fi only (the hotspot is left out). After
changing `sdkconfig.defaults`: `rm ~/.cache/voiture-ecu/firmware-build-wican/sdkconfig`, otherwise it is ignored. Flashing
only writes 0x0, 0x8000 and 0x10000: neither NVS nor archive.

**Test without the car**: `BENCH=1`, 90 s of simulated bus, archived then sent to the NAS. The WiCAN is powered only
through the OBD socket (12 V on pin 16, not through USB-C): a bench needs a 12 V supply on an OBD socket. Its
simulated `350` counter recalibrates the NAS clock (`status/clock.json`): reset it afterwards.
