# Simulated firmware

The code of `firmware/main`, unchanged, built for the laptop. The hardware is replaced under the ESP-IDF and FreeRTOS
calls, never in the board's code: a test replays the car's bus into the TWAI driver and reads back what the board
stored, through the same functions the upload uses.

## Pieces

| File | Role |
|---|---|
| `sim_kernel.c` | FreeRTOS: tasks, queues, mutexes, delays. One task runs at a time, the highest priority ready one; virtual time moves only when every task is blocked, straight to the next deadline or interrupt. Deterministic: the same input gives the same bytes. A deadlock, a mutex taken twice or a task function that returns aborts the run. |
| `sim_idf.c` | ESP-IDF: memory, clock (`esp_timer_get_time` is virtual time), a repeatable `esp_random`, the microSD and the `trips` partition kept in files (NOR flash: a write only clears bits), NVS in memory. `esp_restart` aborts. |
| `sim_bus.c` | TWAI driver and the car's bus: a replay file, each frame handed to the reception callback of `can_node.c` at its time. Aborts if the bus is opened at another speed than 500 kbit/s, if listen-only has a TX pin, or on any transmission in listen-only mode. |
| `sim_fakes.c` | Modules of `main/` replaced by their interface: `board.c`, `medianav_key.c` (no key), `auto_net.c` (a task that only honours the sleep request), `reset_info.c`. The driver sets the time the network task would get from the NAS. |
| `idf/` | The ESP-IDF headers the board's code includes, all pointing at `sim_freertos.h` and `sim_idf.h`, with the real names, types and fields. |
| `sim_trip.c` | Driver: boots the recorder (`auto_mode_start`), replays the bus, waits for the capture to close, puts the board to sleep (`auto_mode_park`), then reads the archive back chunk by chunk (`archive_read_chunk`, `archive_mark_sent`) into `<card>-<first sector>.bin` files. |
| `test_kernel.c` | Self-test of the simulated kernel. |

Built from `main/`: `archive.c`, `auto_mode.c`, `can_node.c`, `poll_plan.c`, `status_led.c`; from the components:
`tripcore.c`, `tcarchive.c`, `tripnet.c`, `slcan.c`. The board's code is compiled with `-Wall -Wextra` without
`-Werror`, the simulation's with the host tests' flags (`-Werror -Wconversion`); everything under ASan and UBSan.

## Running

```sh
make -C firmware/test/sim                 # build (objects in ~/.cache/voiture-ecu/firmware-sim)
make -C firmware/test/sim test            # kernel self-test (part of `make test-firmware`)
make -C firmware/test/sim coverage        # share of main/ run by the last pytest session, file by file
.venv/bin/python -m pytest tests/firmware # the trips (part of `make test`)
```

`tests/firmware/test_sim_trip.py` builds the simulation, replays trips and hands the chunks to the NAS code
(`ArchiveStore`, `parse_trip`): every standard data frame must come back in order, at its millisecond, in the right
capture. Real NAS trip files are replayed too when `DCIPHER_SIM_TRIPS` names their folder (default:
`~/.cache/voiture-ecu/wican-key-reference/trips`); without them those tests are skipped.

Replay file: 18-byte records, little-endian: time in ms of uptime (u32), identifier (u32), flags (u8: 1 extended,
2 remote), dlc (u8), 8 data bytes.

## Limits

Code takes no virtual time to run: a frame burst within one millisecond reaches the recorder all at once, and timing
faults (a task starved by a slower one, a full queue during a long microSD write) do not show. One core and one
interleaving of the tasks: races between the two cores are not explored. Radio, memory of the chip, power use and USB
timing are not simulated.
