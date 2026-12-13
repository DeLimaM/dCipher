# Sync, board over USB, reception on the NAS

Exchange diagrams: [`protocols.md`](protocols.md), sections 11 to 15. Code: `sync/` (sync, board over USB),
`viewer/boardstatus.py`, `server/ingest.py`, `core/archive.py`, `core/captures.py`, `core/tripbuild.py`,
`core/tripcut.py`, `core/tripstore.py`, `core/boardconfig.py`.

## Receiving the board's archive (`dcipher ingest`)

The board only sends the whole bus, as raw sectors of its archive (`../firmware/standalone.md`); **the NAS alone
derives trips, signals and the live view from it**.

- `server/ingest.py`: `PUT /api/archive?card&first&count&sha256&boot&uptime_ms`, with the board's token. Each chunk is checked
  in full (CRC, identifier, consecutive numbers) before being written (`core/archive.py`); each capture becomes
  `data/archive/<card>/<first sector>.bin`, in the `tripfile.py` format. A chunk sent again is recognised, no
  duplicate. Formats: `protocols.md`, sections 10, 11 and 13.
- Each received chunk is split and decoded as it arrives (`core/captures.py`, state in `data/bus/<card>/`): live
  view, trips and dashboard come from the whole bus. Dating a
  capture: on its first received chunk (time anchor, same board boot thanks to `boot` and `uptime_ms`, vehicle minute
  counter, reception time), redated on its time anchor in the published trip.
- `GET /api/poll?format=text`: the board's polling list, derived from `definitions.yaml` (`core/pollplan.py`).
- `GET /api/config?format=text`: the board's settings that may change without flashing (networks, hotspot, Tailscale,
  polling off), from `--board-config` (`core/boardconfig.py`, `protocols.md`).
- `POST /api/device`: board status in `status/device.json`. `GET /api/health` returns `now_ms`.
- Two tokens, one per client: `--token-file` for the board (archive, poll, config, device), `--laptop-token-file` for
  the sync (sessions, session files). Each token only opens its own routes; the two must differ.
- `--allow-from` (repeatable): client networks accepted, checked before the token; refused clients are logged, never
  the token they sent.
- An open trip's database uses a classic journal (no WAL): the dashboard reads it live from a read-only mount.
- Captures are reread in blocks (`TripReader`) and a closed trip is written as a stream (`TripWriter`): the service's
  memory does not depend on trip length.
- Deployment: `../deploy/nas/README.md`.

## Splitting into trips (`core/tripcut.py`, the only place)

- Start: first rpm ≥ 300. End: engine off ≥ 2 min (`CUT_AFTER_S`), seen in the frames or through missing data. The
  trip ends 5 s after the last rpm (`TAIL_S`). A power cut is therefore not the end of a trip. Frames before the first
  rpm: kept in the capture, absent from the trip.
- Cutting runs on the reception service's cutting thread (`server/ingest.py`, `Cutting`), after the board's
  acknowledgement; `settle` goes through the same queue. At startup, captures the archive holds after the last one cut
  are cut too, dated without the board's time (`CaptureStore.resume`).
- Nothing received for 150 s (`SETTLE_SECONDS`): the NAS closes the trip on its own (`settle`, for a board that loses
  power). If the same capture resumes less than 2 min after the last rpm (data time), it reopens the trip under the
  same identifier, rewrites it from its captures and republishes it whole (`_continue_settled`), including after a
  service restart. Capture without a reliable date (`approximate`): never rejoined.
- Between the end of the live feed and the close, the dashboard no longer shows `live` (more than 20 s without a write,
  `LIVE_STALE_SECONDS`): the session looks interrupted, with no effect on the data.
- Trips already published are not recomputed when the rule changes.

## Dating (`core/tripstore.py`)

A `TC_EV_TIME_ANCHOR` event (5, uint64 ms since 1970) in the capture sets the real time, even if the board restarted;
it does not appear among the session's events. An anchor before 2020 or more than 1 h in the future is ignored.

From the most reliable source to the least (`trip_start`): time anchor; NAS time if the board has not restarted
(`same_boot`); **vehicle minute counter `350`** (`time_vehicle_clock` event); reception time, marked approximate, only
if the counter is missing or gives an implausible date (more than 2 years, or in the future).

Time = offset + minutes × 60. Initial offset `CLOCK_SEED_OFFSET_S`, recalibrated by every well-dated trip
(`calibrate`, `status/clock.json`): the counter drifts. An old trip sent again does not move the calibration back; a
difference of more than a day (counter reset) forces it. The counter is accurate to the minute: two offline captures
can only be joined to that precision.

Board restarted on the road: its capture often arrives after another restart, so it is dated by the counter alone and
would overlap its neighbour (splitting would cut the trip). If the archive's previous capture comes from another board
boot and the counter agrees within 90 s, the capture is dated right after the previous one: last record + 4 s
(`CaptureStore._chained`, source `chained`). This source does not recalibrate the counter.

The NAS time is taken at the start of the request, like `uptime_ms` on the board: reading the body, sometimes slow over
the phone hotspot, does not delay `same_boot` dating.

A capture's first chunk often does not have its time anchor yet (written when the board gets the time from the NAS).
Splitting keeps the first chunk's dating; the published trip (`core/tripbuild.py`, `write_trip`) redates each capture
on its anchor if it is within 90 s of that dating (`REDATE_MAX_S`), and a `chained` capture without an anchor follows
the previous one's offset. A capture that would then overlap the previous one is pushed right after it. Metadata and
manifests in `data/bus/` keep the splitting time: a replay lands on the same trips and the same session identifier,
only the published file (start, source, frame times) changes.

## Board plugged in over USB (`dcipher board`)

Board plugged into the laptop, CAN channel closed (no recording running). Port found automatically (`--port`
otherwise). `board.py` talks to the firmware's `X` service commands (`../firmware/standalone.md`). Captures do not go
over USB: they go to the NAS over the network.

| Command | Effect |
|---|---|
| `dcipher board status` | Firmware, polling list version, archive storage (microSD or internal memory), sectors waiting for the NAS, overwritten, write errors; exit code 1 if nothing is kept |
| `dcipher board sd`, `sd-check --erase` | WiCAN Pro microSD (`../firmware/microsd.md`) |

## Sync with the NAS (`dcipher sync`, `push`, `pull`)

`sync.py` (plan and transfers) and `nas.py` (HTTP client): each side receives what it is missing, through `ingest`
(`GET /api/sessions`, `PUT`, `GET` and `HEAD /api/session-file/<name>`). Nothing to run by hand: `bench/record.sh` syncs at the end, and the
`dcipher-sync.timer` timer (`deploy/laptop/`, copied into `~/.config/systemd/user/`) runs every 15 min. Exit code 3 =
NAS unreachable, normal when off the network. Settings in `board.env`: `SYNC_URL` (NAS address on the tailnet, falls
back to `INGEST_URL`) and `SYNC_TOKEN` (the NAS's `config/laptop-token`, distinct from the board's token).

- Closed list of files (`.log`, `.sqlite`, `.redecode.sqlite`, `.bin`, `.dids.json`): never `-wal`, `-shm`, nor a
  temporary file.
- Session in progress (no recorded end, written less than 10 min ago): ignored. Cut off abruptly: WAL journal
  flushed, then sent.
- Files compared by name and size; different size = **conflict reported, nothing is touched**.
  `.redecode.sqlite` files change: the newest wins, to the second. No deletion is propagated. SHA-256 hash checked on
  every transfer.
- Trip completed by the NAS after it was pulled (closed because no data arrived for 150 s, then reopened when the board
  resumed sending): `.bin` or `.log` longer on the NAS, none longer on the laptop, nothing else different. The NAS
  checks (`HEAD /api/session-file/<name>`) that its `.bin` starts with the laptop's; if so, the laptop takes
  `.bin`, `.log` and `.sqlite` from the NAS, all or none (downloaded then renamed together). Otherwise: conflict,
  nothing is downloaded. The `.log` is not checked: it is rendered from the `.bin`, and re-dated when the trip's time
  anchor arrives after a first publication.
- The board's token opens none of these routes: a token read from the board does not give access to the trips.
- `dcipher` alias in `~/.zshrc`: without arguments, records (`bench/record.sh`); with arguments, same as the
  `dcipher` command.

## Board status on the dashboard

"Board" button in the header, on the NAS only (`--board-status`, `/api/board`; absent without this option); a click
opens the details. `boardstatus.py` decides everything, `board.js` displays it (refreshed every 10 s). By priority:
catch-up in progress, live, alert (archive failure, write errors, sectors overwritten before upload, lost records,
bus-off, lost frames), sectors waiting, everything sent. `last_error` alone does not raise an alert: the board keeps its
last error even after a successful upload. During a catch-up, the board sends `state: "uploading"`, `upload_done`,
`upload_total` (in sectors, shown in MB). The board connects only outside a capture and never sends `state: "live"`,
which the NAS still shows if it receives it. With no message for 2 min, the
upload is no longer shown as in progress. The details also show the archive storage, the origin of the polling list
(NAS or firmware), and the reason for the last restart (`reset`, alert for a fault: crash, brownout, watchdog), with the
cause and the call stack of a crash. They give the next scheduled wake-up, worked out by the NAS: the board only counts
6 h from the moment it falls asleep and drops the Wi-Fi before that. After a scheduled wake-up (`phase: "scheduled"`)
it sleeps right after its status, so the next one comes 6 h after that status; otherwise the bus fell silent before
the status and sleep comes within 5 min, hence a 5 min window, 15 min while archive sectors wait (the hold). A wake-up
still unseen 10 min after its window is counted as without contact (a trip, a known Wi-Fi out of reach, battery below
12.2 V, the battery guard) and the next one is shown, each such wake-up widening
the window by 5 min (it may stay awake that long). No wake-up during a capture, on the bridge or during an update. The
times travel as Unix seconds in the fact's `times`, which `board.js` puts in local time at `{at}` and `{until}`.
Each new `boot` appends a line to `status/boots.jsonl` (`received`, `boot`,
`uptime_ms`, `reset`, `crash`, `sleep`, `firmware`): the reason for a restart on the road stays readable after the
next wake-up. Each status with `heap` appends a line to `status/heap.jsonl` (`received`, `boot`, `uptime_ms`, `reset`,
`phase`, `frames`, `captures`, `poll`, `state`, `upload_done`, `rssi`, `ssid`, `relay`, `heap`, `cpu`, `last_error`,
`archive_uploads_ok`, `archive_uploads_failed`, `archive_lost`, `ota`, and `unsent` taken from `archive`): the internal
RAM low points of every connection, dated to within 30 s, the upload progress to compare them with, the CPU load since
boot, the upload outcome, so that a failed upload recovered by a second attempt stays readable, and what the board did
since its boot (frames, captures, polling counters, phase), so that a wake-up that recorded nothing stays readable
after the next one.

## Listen-only fallback, access

Listen-only, PIDs are missing: speed, engine speed, torque, pedal, coolant and ambient temperature come from the
broadcast frames in every mode (no PID duplicates them), so only the polled-only quantities (boost, rail, air flow,
injected fuel, soot) stay empty.
Dashboard on another address: `--allowed-host` restricts the accepted names (`Host` header), `--allow-from` the
client networks (source address); on a non-writable folder, databases are
opened with `immutable=1`.
