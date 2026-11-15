# WiCAN Pro microSD: whole-bus archive

The board archives **every** 11-bit frame on the bus, then sends them to the NAS over whatever link is available
(known network or phone hotspot). On the WiCAN Pro, the archive goes on the microSD; without a card (or with a failed
card), into internal memory, only ~20 min of bus (`standalone.md`). The Waveshare has no reader (`XD none`): always
internal memory.

## Commissioning

1. **Real capacity** (counterfeits are common). With a USB reader: `lsblk`, then
   `sudo f3probe --destructive --time-ops /dev/sdX`. Without a reader: the WiCAN does it (step 4).
2. Card inserted **before** plugging in the WiCAN: it is only looked for at boot. The slot is on the front face, no need
   to open the case.
3. Flash, WiCAN on the OBD port with ignition off, USB-C to the laptop (NVS kept):
   `cd firmware && BOARD=wican ./idf.sh -p /dev/ttyACM0 flash`.
4. `dcipher board status`: `archive on SD card`. `dcipher board sd`: `SD card: ready, 29.x GB, archive xxxxxxxx
   (new)`. Then `dcipher board sd-check --erase`: `SD card OK: 80 blocks written and read back…`. `FAILED`: return the
   card. `absent`: card not seen (badly inserted).
5. First test: laptop unplugged, **WiCAN unplugged and plugged back into the OBD port** (otherwise it stays in bridge
   mode, which archives nothing), ignition on for 1 to 2 min, ignition off, then plug the laptop back in **without
   waiting for sleep** (asleep, USB does not wake it): `dcipher board status` should show sectors (~185 per minute of
   whole bus) waiting for the NAS.
6. Within range of a known network: `archive/<card>/` fills up on the NAS, the dashboard shows `Archive`
   (`SD card, 29.x GB`), `Waiting for the NAS`, `Uploads since start`, `Records lost` (expected: 0).

## On the card (`components/tripcore/tcarchive.c`)

- No file system: a ring of 4 KB sectors starting at block 2048 (1 MiB), written one after another. A power cut only
  damages the current sector (CRC). The original FAT is overwritten.
- Sector header (32 bytes): `DCAR`, archive identifier (drawn at formatting), increasing number, capture number since
  boot, length, flags (first sector), CRC32, then `0xFF`. A sector from an old format or from a previous lap is never
  taken for a new one.
- Checkpoint (blocks 0 and 1, alternating, the most recent valid one wins): head, next number, first number not yet
  confirmed by the NAS, overwritten sectors. Written every 256 sectors written (1 MB, ~80 s of bus), every 256 sectors
  confirmed by the NAS, before sleep, and before reusing a sector whose upload is not yet recorded. An acknowledgement
  lost in a power cut causes sectors to be sent again, which the NAS recognises. At boot, only the sectors written
  since then are reread: scanning 32 GB would take an hour.
- Card full of unsent sectors: the oldest are overwritten and counted (`overwritten`). 32 GB ≈ 700 h of bus.
- Content: each capture in the trip format (`src/dcipher/core/tripfile.py`), **unfiltered**: every 11-bit frame,
  events, one time anchor per chunk.
- Same ring in internal memory (`ta_flash_dev`): checkpoints in the partition's first two sectors, data after them,
  each sector erased before being written.
- Pinout (wican-fw v4.52p `hw_config.h`): CLK 21, CMD 47, D0 to D3 = 14, 13, 12, 48, card detect 40 (read for `XD`,
  not used to decide), 4-bit, 40 MHz.

## In the firmware (`main/archive.c`, `main/auto_mode.c`)

- The recorder never waits for the card: it fills buffers taken from a pool of 256 (1 MB in PSRAM, ~80 s of whole bus)
  and hands them to the `archive` task (core 1, priority 7, below the recorder). No free buffer left: the capture is
  cut between two records, then resumes as a new chunk (header, then `archive_gap` event = 6, number of lost records,
  counted in `archive_lost`).
- 3 failed writes in a row on the microSD: the archive switches to internal memory until the next boot
  (`store: flash`, `sd: failed`), the capture resumes as a new chunk. Internal memory failing too: `state: failed`,
  nothing is kept any more (fault LED, `led.md`).
- Upload by the network task, over whatever link is available: a known network, or failing that the **phone hotspot**
  (mobile data, ~45 MB per hour of driving), from the oldest sector to the newest. Chunks of 64 sectors (256 KB), 16
  (64 KB) over the hotspot, reread and checked on the board, SHA-256 hash. If the NAS refuses or does not answer as
  expected: nothing is marked, new attempt in 10 min. An unreadable sector at the head is skipped (`skipped`): the NAS
  sees a gap.
- Sleep and switch to bridge mode: capture closed, buffers written, checkpoint set, then the `archive` task stops (the
  SDMMC host stays initialised, the card stays powered).
- The bridge (laptop plugged in) archives nothing: the laptop records the whole bus itself.

## USB commands (bridge, channel closed)

| Command | Response |
|---|---|
| `XD` | `XD ready detect MB card sectors next first_unsent overwritten reread new`; `XD absent`, `XD failed`, `XD none` (Waveshare) |
| `XT erase` | **Destructive** capacity check: 80 blocks (32 GB card) stamped with their address (positions that overlap on a fake card of 2^k blocks, regular sweep, last block), read back; checkpoints erased, new archive. `XT ok 80 0 MB` or `XT bad 80 n MB` |

`XI` gives the storage in use (`sd`, `flash`). On the laptop: `dcipher board status`, `dcipher board sd`,
`dcipher board sd-check --erase` (`src/dcipher/sync/board.py`).

## On the NAS (`src/dcipher/core/archive.py`, `PUT /api/archive`)

- Each chunk is checked in full (CRC, identifier, consecutive numbers) before anything is written.
- Each capture becomes `archive/<card>/<number of the first sector>.bin`, readable by `parse_trip`. A gap closes the
  current capture; the continuation without a start is set aside (`orphans` in `state.json`). A chunk sent again:
  ignored (`duplicate`). A cut between data and state: repaired on the next chunk.
- With `dcipher ingest --trips-from archive` (the NAS setting, `deploy/nas/compose.yaml`), trips, the live view and
  the dashboard are derived from the archive (`../docs/sync.md`).
