# Simulated firmware

The code of `firmware/main`, unchanged, built for the laptop. The hardware is replaced under the ESP-IDF and FreeRTOS
calls, never in the board's code: a test replays the car's bus into the TWAI driver, and the board's network task
uploads what it stored to the NAS code running on the laptop, over a simulated Wi-Fi and Tailscale tunnel with real
HTTP.

## Pieces

| File | Role |
|---|---|
| `sim_kernel.c` | FreeRTOS: tasks, queues, mutexes, event groups, delays. One task runs at a time, the highest priority ready one; virtual time moves only when every task is blocked, straight to the next deadline or interrupt. Deterministic: the same input gives the same bytes. A deadlock, a mutex taken twice or a task function that returns aborts the run. |
| `sim_idf.c` | ESP-IDF: memory, clock (`esp_timer_get_time` is virtual time), a repeatable `esp_random`, the microSD and the `trips` partition kept in files (NOR flash: a write only clears bits), NVS in memory (namespaces, typed entries). `esp_restart` aborts. |
| `sim_net.c` | The network: Wi-Fi networks visible over windows of virtual time (scan, association, a link that drops when its network goes), the default event loop as a task, MicroLink (the tunnel up a few seconds after the Wi-Fi), the HTTP client over loopback to the NAS code, SHA-256 (OpenSSL). The HTTP client only reaches the NAS while the board has an address and the tunnel is up. Network operations take virtual time (scan, association, round trips, bodies at the link's rate), so the recorder runs meanwhile; the NAS answers in no virtual time. Faults are scripted: NAS down over a window, an archive upload cut after so many bytes. Before each request the board's uptime goes to a file, which the test's NAS reads as its clock. |
| `sim_bus.c` | TWAI driver and the car's bus: a replay file, each frame handed to the reception callback of `can_node.c` at its time. Aborts if the bus is opened at another speed than 500 kbit/s, if listen-only has a TX pin, or on any transmission in listen-only mode. |
| `sim_fakes.c` | Modules of `main/` replaced by their interface: `board.c`, `medianav_key.c` (no key), `reset_info.c`, `ota.c` (no image offered), `sleep_mode.c` (records the network task's hold), `cpu_load.c`. Their parts of the board status stay empty. |
| `idf/` | The ESP-IDF headers the board's code includes, all pointing at `sim_freertos.h` and `sim_idf.h`, with the real names, types and fields. |
| `sim_trip.c` | Driver: provisions the NVS as `tools/provision.py` does (with `--nas`), loads the settings (`auto_config_load`), boots the recorder (`auto_mode_start`), replays the bus, and puts the board to sleep (`auto_mode_park`) when the sleep core decides it (`tripsleep.h`, fed every 3 s with bus activity and the network task's hold, as `sleep_mode.c` feeds it). Without `--nas`, it then reads the archive back chunk by chunk (`archive_read_chunk`, `archive_mark_sent`) into `<card>-<first sector>.bin` files. Options: comment at the top of the file. |
| `test_kernel.c` | Self-test of the simulated kernel. |

Built from `main/`: `archive.c`, `auto_config.c`, `auto_mode.c`, `auto_net.c`, `can_node.c`, `nas_config.c`,
`poll_plan.c`, `status_led.c`, `tailnet.c`; from the components: `tripcore.c`, `tcarchive.c`, `tripnet.c`,
`tripconf.c`, `tripheap.c`, `tripsleep.c`, `slcan.c`. The board's code is compiled with `-Wall -Wextra` without
`-Werror`, the simulation's with the host tests' flags (`-Werror -Wconversion`); everything under ASan and UBSan.

## Running

```sh
make -C firmware/test/sim                 # build (objects in ~/.cache/voiture-ecu/firmware-sim)
make -C firmware/test/sim test            # kernel self-test (part of `make test-firmware`)
make -C firmware/test/sim coverage        # share of main/ run by the last pytest session, file by file
.venv/bin/python -m pytest tests/firmware # the trips (part of `make test`)
```

`tests/firmware/` (helpers in `simrun.py`):

- `test_sim_trip.py`: no network; the chunks read back go to the NAS's archive store (`ArchiveStore`, `parse_trip`):
  every standard data frame must come back in order, at its millisecond, in the right capture. Real NAS trip files
  are replayed too when `DCIPHER_SIM_TRIPS` names their folder (default:
  `~/.cache/voiture-ecu/wican-key-reference/trips`); without them those tests are skipped.
- `test_sim_net.py`: the board uploads to the reception service (`make_ingest_server`) on a free local port; the trips
  it publishes must hold every capture frame for frame. Networks that appear late or drop mid-upload, a NAS down for a
  while or for good, an upload cut.
- `test_sim_coverage.py`: runs its own scenarios and holds the share of `main/` run above a floor.

Replay file: 18-byte records, little-endian: time in ms of uptime (u32), identifier (u32), flags (u8: 1 extended,
2 remote), dlc (u8), 8 data bytes.

## Limits

Code takes no virtual time to run: a frame burst within one millisecond reaches the recorder all at once, and timing
faults (a task starved by a slower one, a full queue during a long microSD write) do not show. One core and one
interleaving of the tasks: races between the two cores are not explored. Radio, the real tunnel (MicroLink, relays),
memory of the chip, power use and USB timing are not simulated. No run goes through a restart: NAS settings that
differ from the board's, or an image to install, abort the run.
