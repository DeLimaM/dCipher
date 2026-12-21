# Firmware: standalone recording, upload to the NAS, USB service

The board alone on the OBD port is only a **buffer towards the NAS**: it keeps **the whole bus**, unfiltered, in its
archive and sends it to the NAS, from the oldest sector to the newest, as soon as a link exists. Trips, signals and the
dashboard are derived from that archive by the NAS (`src/dcipher/core/archive.py`, `../docs/reception.md`), never by the
board: changing that logic does not require flashing. Code: `main/auto_mode.c` (recording), `main/auto_net.c`
(network), `main/auto_config.c` (settings), decisions in plain C in `components/tripcore/`.

## Bridge or recorder

The native USB has two uses, one per boot (`components/tripcore/include/tripusb.h`). By default the board runs the
recorder and serves the MediaNav key on the USB (`main/medianav_key.c`, `../medianav/key/`). A host that configures
the key (the head unit, or a laptop) holds the network and the sleep for the silent bus while it uses it, not the mode;
a charger never configures it. The slcan bridge only comes after the laptop asks for it: a vendor
request on the key's control endpoint (`bmRequestType` 0x40, `bRequest` 0x42, `wValue` 0xDC1F, `wIndex` 0, no data
stage). Once its status stage is acknowledged, the recorder closes the capture (RAM sector written), closes CAN, writes
the bridge mark in RTC memory and restarts; `app_main` reads the mark before any USB driver, clears it and starts the
bridge on the USB-Serial-JTAG. Any other vendor request is stalled; the head unit sends none. The SOF frames do not
choose the mode: the head unit sends them too. Asleep, USB does not wake the board (`sleep.md`).

The computer gone from the bridge (no SOF for 3 s without interruption, `tn_host_gone_due`): the bridge closes CAN,
even with `slcand` still holding the channel open, and restarts the board into the recorder and the key. The boot after
it is named `host_left` (`reset` sent to the NAS). Checked between two slcan commands, so a service command in progress
(`XT erase`) finishes first. A computer that never comes after its request, or that stops its SOFs without being
unplugged (system sleep, USB autosuspend of the port), counts as gone the same way: the mark only counts for one boot,
so there is no restart loop, and the laptop asks again.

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
- A request silent 5 times in a row (`TC_POLL_MAX_MISSES`) that never answered since polling last started over is
  removed, as a PID the engine computer does not support (`signal_dropped` event); so is a DID out of range after 3
  refusals. One that had answered is paused instead (`poll_paused`): asked every 10 s (`TC_POLL_PAUSE_MS`, or at its
  own period if longer), it goes back to its period at its first answer (`poll_resumed`, with the number of requests
  left without an answer). While the engine computer is silent, every request waits for its answer in turn (200 ms):
  with a dozen requests in the list, the pause of the fast ones comes 6 to 7 s into the silence. A request resumes at
  most 10 s after the engine computer answers again.
- A request the CAN driver refuses (no transmission slot within 20 ms) did not reach the engine computer: it is not
  counted as a silence, and nothing is asked for 500 ms (`TC_POLL_UNSENT_HOLD_MS`). The first refusal of a row is
  written into the capture (`poll_unsent`), then the first request that goes (`poll_sent_again`, with the number
  refused). A request the driver took and then lost after its retransmissions is counted as a silence.
- Stops on bus-off, an error state or the service being refused (NRC 0x11) until the next engine start; after a stop
  of more than 2 min, polling starts over.
- The status counts, since the boot: requests taken by the driver, answers, timeouts, negative responses, requests
  refused by the driver (`unsent`) and pauses. A new list from the NAS keeps the counters.
- The 7E0 requests sent by the board do not appear in captures (no self-reception); the 7E8
  responses do.

## Upload

- Networks: up to 4 known Wi-Fi networks and a **phone hotspot** (`HOTSPOT_SSID`), in **one list**
  (`tcfg_link_list`): apart from its name, the hotspot is a network like the others. The strongest visible one is
  joined, and every network sends the same thing: everything waiting in the archive, whatever its age, the firmware
  image and the settings included.
- **Always through Tailscale** (MicroLink, `main/board_tunnel.c`): on a known Wi-Fi as on the hotspot, the board reaches
  the NAS at its tailnet address (`TS_URL`), so a known network need not share the NAS's LAN. Without Tailscale
  settings the board records but never connects.
- A session that fails (Wi-Fi, tunnel or NAS) sets that network alone aside for 2 min (`TN_RETRY_MS`): another one
  takes over meanwhile, instead of the same network being joined again at every scan. Sleep waits for the next
  attempt while sectors are left and a known network was found since the last capture closed (`tst_hold_between`,
  `firmware/sleep.md`), so a failure after the usual delay is still followed by a second attempt, as long as it
  comes before the limit of the hold (a failure up to 13 min after the silence).
- A failed archive request names its step in `last_error`: `archive: NAS not reached` (no connection),
  `archive: upload cut` (body not fully queued), `archive: no answer after upload` (body queued, then no valid
  answer: 20 s without one, or the connection closed; the link or the NAS).
- **No network during a capture** (`tn_net_allowed`): no scan, and a link open when a capture starts is closed once
  the step in progress ends: Wi-Fi association, tunnel setup (up to 45 s), one request, or one read of a firmware
  download (asked again at the next connection). Every HTTP request to the NAS is made through `client_for`, which
  refuses it during a capture; a refusal stops the remaining requests without counting as a failure. A failed image
  download is not held against the image (tried again at the next connection) if the network was no longer allowed.
  The upload drains the internal RAM and must not overlap the MediaNav dashboard. The same holds while the head unit
  uses the key (configured and not suspended, `tu_key_in_use`): with the engine off and the head unit on, the trip
  waits until the head unit turns off. A trip is therefore sent once its capture has closed; it is dated by the NAS from the board's time anchor
  (written in a capture once the board has the time from the NAS in the same boot), its uptime (same boot) or the
  vehicle clock. The whole trip has to fit in the archive until then: on the microSD it does; on the internal memory
  (12.5 MB, without a usable microSD), the oldest unsent sectors of a trip longer than about 15 min (45 to 55 MB per
  hour of driving, `microsd.md`) are overwritten.
- Outside a capture, scan when there is a reason to connect (sectors to send, status to report, time to get): every
  30 s, and immediately when a capture closes. A scan that sees no network of the list is followed by one probe
  naming a network not seen, each in turn (`tn_probe_next`): an iPhone may only answer a probe that names it. A link
  stays open as long as it holds: no switch to a stronger network meanwhile.
- On every connection: time (`GET /api/health`), polling list, settings (`GET /api/config`, next section), then the archive **from the oldest sector to the
  newest** (`PUT /api/archive`, chunks of 128 sectors (512 KiB) through the tunnel, SHA-256 hash of the raw sectors;
  compressed by the ROM's deflate (`board_deflate`, state in PSRAM) when the NAS's health reply offers it
  (`archive_deflate`), raw otherwise; marked as sent only when the NAS returns the same hash; body in one write, TCP
  send buffer of 16 KiB in `sdkconfig.defaults`). The NAS refuses a chunk: new attempt in 10 min. Wi-Fi without power
  save while it runs (`board_wifi_start`). Format: `../docs/protocols.md`.
- An image still to confirm (`ota_confirm`) confirms itself on the NAS's acceptance of its token, but while sectors
  wait only on the first chunk acknowledged: an image that cannot send its archive goes back to the previous one.
- `POST /api/device`: board status, every 30 s during a lasting connection (`state: uploading`, `upload_done`,
  `upload_total` in sectors; `upload`: bytes read and sent, time spent compressing and sending): the only status feedback, no
  console. `reset` gives the reason for the current boot (`esp_reset_reason` name, `sleep_bus` for a wake-up from
  sleep on bus activity, `sleep` on the battery voltage), and `sleep` the report of that sleep (`firmware/sleep.md`);
  after a crash, `crash` gives its cause and call stack (`main/reset_info.c`, `main/board_sys.c`: wrapped panic handler, RTC memory).
  Addresses are translated with the ELF of the same build:
  `xtensa-esp32s3-elf-addr2line -pfiaC -e slcan_bridge.elf <addresses>`.
- MicroLink: ordinary sockets fail with `EHOSTUNREACH` until the tunnel is up, hence `board_tunnel_wake`. MicroLink only
  opens one DERP relay and sends everything through it: it must be the NAS's, which the NAS picks and may change.
  `tools/fetch_tailnet.py` turns MicroLink's hard-coded region into a variable and exposes each peer's region;
  `main/board_tunnel.c` starts on the region kept in NVS (namespace `tailnet`, key `derp`; 18, Paris, by default). Once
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
  restart the board once no capture runs, over any network (`settings_restart_due`, `restart_for_nas`): the upload
  is skipped, and the restart waits for a capture in progress to close. Never two restarts in a row for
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
entirely off-network: dated by the NAS from the vehicle's minute counter (frame `350`), see `../docs/reception.md`.

## USB service commands (`main/usb_service.c`)

Bridge mode, CAN channel **closed** (BELL otherwise); no path to the bus. Lines starting with `X`, the only ones allowed
to exceed 32 characters: `XI` status (firmware, polling list, storage, sectors waiting), `XV`, `XS`, `XO` sleep
(`sleep.md`), `XD` and `XT erase` microSD (`microsd.md`). Captures never go over USB: they go to the NAS over the
network. On the laptop: `dcipher board` (`../docs/reception.md`).

## LED

RGB LED, the colour also says where the data stands: `led.md`.

## Provisioning (`tools/provision.py`)

The bootstrap (previous section). Read from the NAS over ssh (`/mnt/apps/dCipher/keys/board.env`, readable by
`truenas_admin` only), or from the local file `--env` names; nothing stays on the laptop: Wi-Fi (`WIFI_SSID`, extra networks `WIFI_SSID_1` to `_3`), NAS token
(`INGEST_TOKEN`), Tailscale (`TS_AUTHKEY`, `TS_URL`) with the hotspot (`HOTSPOT_SSID`, `HOTSPOT_PASS`), `POLL`. Without `--flash`, the settings are only checked; `--flash` writes them
to the NVS partition (0x9000) only: archive kept, NAS polling list and settings erased (fetched again on the next
connection, then applied by a restart),
MicroLink identity erased (the board registers again, hence a reusable, pre-approved Tailscale key). Without
provisioning, the board records but sends nothing and does not poll.

```sh
PATH=$HOME/.espressif/python_env/idf6.0_py3.12_env/bin:$PATH python firmware/tools/provision.py --flash   # from the repository root
```

`python` must be the ESP-IDF environment's (`esptool` is there). The WiCAN, which is not powered through USB-C, is
provisioned on the OBD port, ignition off.

Tailscale components: `.venv/bin/python firmware/tools/fetch_tailnet.py` (pinned versions, hashes checked, in
`~/.cache/voiture-ecu/third_party/`); the build stops without them. After
changing `sdkconfig.defaults`: `rm ~/.cache/voiture-ecu/firmware-build-wican/sdkconfig`, otherwise it is ignored. Flashing
only writes 0x0, 0x8000 and 0x10000: neither NVS nor archive.

