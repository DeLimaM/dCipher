# Simulated firmware

The code of `firmware/main` and of the MediaNav key (`medianav/key`), unchanged, built for the laptop. The hardware is
replaced under the ESP-IDF, TinyUSB and FreeRTOS calls, never in the board's code: a test replays the car's bus into the
TWAI driver, the board's network task uploads what it stored to the NAS code running on the laptop, over a simulated
Wi-Fi and Tailscale tunnel with real HTTP, and a scripted head unit or laptop sits on the board's USB. One process is one boot: when the board restarts, the test starts the program again with what a real board keeps
across that restart.

## Pieces

| File | Role |
|---|---|
| `sim_kernel.c` | FreeRTOS: tasks, queues, mutexes, event groups, delays. One task runs at a time, the highest priority ready one; virtual time moves only when every task is blocked, straight to the next deadline or interrupt. Virtual time is the world's: a boot starts at its own point of it (`sim_kernel_init_at`), and the board's clocks (`esp_timer_get_time`, ticks) count from that boot. Deterministic: the same input gives the same bytes. A deadlock, a mutex taken twice or a task function that returns aborts the run. A task can be denied the CPU over a window (`sim_task_stall`), as if a busier one took it. |
| `sim_idf.c` | ESP-IDF: memory, clock, a repeatable `esp_random` (seeded per boot), the microSD and the `trips` partition kept in files (NOR flash: a write only clears bits), NVS (namespaces, typed entries) kept in a file written at each change. The microSD can fail for good at a set time. |
| `sim_boot.c` | Boots: the state folder (world time, boot count, RTC memory, otadata, the two application slots), the bootloader's choice with rollback (ESP-IDF v6.0.3: an image still `PENDING_VERIFY` at boot is aborted, a `NEW` one becomes `PENDING_VERIFY`), `esp_ota_*`, `esp_restart` (saves RTC memory, exit 70), `esp_reset_reason`, light sleep (`esp_light_sleep_start` lets world time pass with every task stopped, until the timer, or the next bus frame if the wake-up is armed; the run ends when no frame is left to wake the board, or with `--end` at the first nap past that time, scheduled wake-ups included), the scripted power cut (half of a storage write, RTC memory lost, exit 71), the battery's voltage (12.6 V, or the run's steps; a run goes on while a step is to come or was just seen). `RTC_NOINIT_ATTR` puts the board's variables in one section, `rtc_noinit`: saved and loaded whole, noise after a power-on. |
| `sim_net.c` | The network: Wi-Fi networks visible over windows of virtual time (scan, association, a link that drops when its network goes), the default event loop as a task, MicroLink (the tunnel up a few seconds after the Wi-Fi), the HTTP client over loopback to the NAS code, SHA-256 (OpenSSL). The HTTP client only reaches the NAS while the board has an address and the tunnel is up. Network operations take virtual time (scan, association, round trips, bodies at the link's rate), so the recorder runs meanwhile; the NAS answers in no virtual time. Faults are scripted: NAS down over a window, Wi-Fi scans failing over a window, an archive upload cut after so many bytes. Before each request the board's uptime goes to a file, which the test's NAS reads as its clock. |
| `sim_bus.c` | TWAI driver and the car's bus: a replay file, each frame handed to the reception callback of `board_can.c` at its time. Aborts if the bus is opened at another speed than 500 kbit/s, if listen-only has a TX pin, or on any transmission in listen-only mode. Nobody answers on the bus: a transmission aborts the run, unless the run keeps a log of them (`--tx-log`) or puts an engine computer on the bus (`--ecu`): it answers each OBD 01 or UDS 22 request sent to `7E0` from `7E8`, 5 ms later, in one frame handed to the reception callback like the replayed ones, but one PID it does not support, and nothing over a window. The driver can refuse transmissions over a window (`--tx-refuse`). The board polls the engine computer during captures only when provisioned to (`--poll`). |
| `sim_usb.c` | The board's USB and the one host on its cable. Key mode: TinyUSB's device stack under the key (`key_usb.c`), its callbacks run in the key's TinyUSB task; the head unit, powered over a window, enumerates the key, finds `values.txt` through the FAT and reads it every 100 ms, then cuts its port's power (a suspend); the laptop enumerates the key and sends the bridge's vendor request (setup, then the status stage acknowledged when accepted). Bridge mode: the USB-Serial-JTAG with the laptop's slcan lines in its receive FIFO and the board's writes kept in a file. `dash.exe` is a small stand-in. |
| `sim_fakes.c` | Modules of `main/` replaced by their interface: `board.c` (the battery as `sim_boot.c` scripts it, an OBD chip that always sleeps, the transceiver's wake-up, the USB switch), `board_cpu.c` (no reading: the status sends `"cpu":{}`, as the board does before its first reading). |
| `idf/` | The ESP-IDF and TinyUSB headers the board's code includes, all pointing at `sim_freertos.h` and `sim_idf.h`, with the real names, types and fields. |
| `sim_trip.c` | Driver of one boot: provisions the NVS as `tools/provision.py` does (with `--nas`, first boot only), sets up the world (networks, NAS faults, power cut, USB host, stalled task), runs `app_main` of `main.c` (the recorder and the key, or the bridge when the previous boot restarted for it) and waits until the board sleeps with nothing left to wake it. Without `--nas`, it then reads the archive back chunk by chunk (`archive_read_chunk`, `archive_mark_sent`) into `<card>-<first sector>.bin` files. Prints one line of counters per boot. Options: comment at the top of the file. |
| `test_kernel.c` | Self-test of the simulated kernel. |

Built from `main/`: every file but `board.c` and `board_cpu.c`; from the components: `tripcore.c`, `tcarchive.c`,
`tripnet.c`, `tripconf.c`, `tripheap.c`, `tripsleep.c`, `tripstate.c`, `tripota.c`, `tripusb.c`, `tripcpu.c`, `slcan.c`, `buslink.c`, `livecore.c`;
from `medianav/key`: `key_usb.c`, `key_bus.c` and `core/` but `usb_descriptors.c` (only TinyUSB reads it). The key is
built with its own build's flags (GNU C, no fused multiply-add) and kept out of `main/`'s count. The board's code is compiled with `-Wall -Wextra` without
`-Werror`, the simulation's with the host tests' flags (`-Werror -Wconversion`); everything under ASan and UBSan.

## Running

```sh
make -C firmware/test/sim                 # build (objects in ~/.cache/voiture-ecu/firmware-sim/<copy>)
make -C firmware/test/sim test            # kernel self-test (part of `make test-firmware`)
make -C firmware/test/sim coverage        # share of main/ run by the last pytest session, file by file
make -s -C firmware/test/sim build-dir    # the build directory of this copy
.venv/bin/python -m pytest tests/firmware # the trips (part of `make test`)
```

`<copy>` is a hash of the repository's path, as for the host tests (`firmware-host-tests/<copy>`): each copy of the
repository, the deployment's included, builds and runs its own binaries (`tests/simbuild.py` asks the Makefile).

`tests/firmware/` (helpers in `simrun.py`):

- `test_sim_trip.py`: no network; the chunks read back go to the NAS's archive store (`ArchiveStore`, `parse_trip`):
  every standard data frame must come back in order, at its millisecond, in the right capture. Real NAS trip files
  are replayed too when `DCIPHER_SIM_TRIPS` names their folder (default:
  `~/.cache/voiture-ecu/wican-key-reference/trips`); without them those tests are skipped.
- `test_sim_net.py`: the board uploads to the reception service (`make_ingest_server`) on a free local port; the trips
  it publishes must hold every capture frame for frame. Networks that appear late or drop mid-upload, a NAS down for a
  while or for good, an upload cut.
- `test_sim_boot.py`: across boots. Sleep with work left at the limit, ended by the next trip's first frame; an update
  installed, the board restarted on it, confirmed; an update never confirmed, rolled back by the bootloader and not
  installed again; an image with a bad signature refused; a power cut in the middle of a capture.
- `test_sim_net.py` also fails the microSD in the middle of a trip (`--sd-fail`): the internal flash takes over and the
  NAS gets the rest of the trip; what the dead card held is gone.
- `test_sim_boot.py` also scripts the battery: the voltage rising while the board sleeps wakes it once, with no loop;
  below 11.5 V for 5 min, the battery guard puts it to sleep with the bus talking, and only the voltage back up wakes
  it.
- `test_sim_usb.py`: the head unit reads `values.txt` every 100 ms; each record shows what the NAS's decoder
  (`LiveReference`) showed a moment before, the last one all of it; while it uses the key the board neither scans,
  uploads nor sleeps. The key's task denied the CPU for 5 s: its queue fills, packets are lost for the key alone and
  counted up to the NAS, the archive stays whole. The laptop asks for the bridge: the board restarts into it, the bus
  reaches the laptop, an allowed request goes out and a write is refused; the laptop gone, the board records again. A
  request with the wrong wValue is stalled and changes nothing.
- `test_sim_poll.py`: polling with an engine computer on the bus. It goes silent for 13 s: the requests that had
  answered are paused, asked every 10 s, and each resumes at its first answer; a PID it does not support is still
  removed; requests the CAN driver refuses are not counted as silences. The status counters match what the bus saw.
- `test_sim_coverage.py`: runs its own scenarios and holds the share of `main/` run above a floor.

`simrun.simulate` starts the program again while it exits with 70 (restart) or 71 (power cut), with the same state
folder; `per_boot(n)` adds options to boot n (a NAS down for one boot, a power cut in the first).

Replay file: 18-byte records, little-endian: time in ms of uptime (u32), identifier (u32), flags (u8: 1 extended,
2 remote), dlc (u8), 8 data bytes.

## Limits

Code takes no virtual time to run: a frame burst within one millisecond reaches the recorder all at once, and timing
faults (a task starved by a slower one, a full queue during a long microSD write) do not show. Flash work (erasing a
slot, writing an image) and booting take no time either. One core and one interleaving of the tasks: races between the
two cores are not explored. Radio, the real tunnel (MicroLink, relays), memory of the chip, power use and USB timing
are not simulated. The image signature is not checked: a marker stands for it (`SIM_SIGNATURE`), the real check is the
board's. Sleep is decisions only: the transceiver, the OBD chip and the battery are `board.c`'s interface, not its
code; the battery's voltage is a script of steps (`--battery`), not a measurement. The USB is decisions
only too: enumeration takes no time, the head unit is a script and not dash.exe, the host's requests come one at a
time, never during a light sleep. A restart for NAS
settings that differ from the board's goes through the same `esp_restart`, but no test runs one.
