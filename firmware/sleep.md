# WiCAN Pro sleep

Port of the wican-fw **v4.52p** sleep mode (`main/sleep_mode.c` and `main/elm327.c`, © 2022 Meatpi Electronics,
**GPL-3.0**: `main/sleep_mode.c` and `components/tripcore/tripsleep.c` derive from it). Reference copy of the wican-fw
code: `~/.cache/voiture-ecu/references/` (**not** in `third_party/`, which the build takes whole as ESP-IDF
components).

## What the board does

- Battery voltage read every 3 s: GPIO4 (ADC1 channel 3, 6 dB, 8 calibrated readings), × 11 + 0.1 V, rounded to the
  tenth (`ts_battery_mv`).
- **Below 13.1 V for 5 min** (wican-fw factory settings, wake-up hard-coded at threshold + 0.1 V): the current mode
  stops (recorder: capture closed and written, CAN closed, LED off, Wi-Fi off, ongoing upload given up to 60 s; bridge:
  tasks stopped, CAN closed), transceiver in standby, OBD chip put to sleep, then a 2 s *light sleep* in a loop.
- **Above 13.2 V for 1 s**: full restart. The starter and the first seconds of idle can therefore be missing from the
  capture that follows a wake-up.
- The OBD chip is checked at every nap, as in wican-fw: found awake, it is put back to sleep, six times in a row at
  most.
- Deliberate differences from wican-fw: no sleep while a computer is plugged into USB; after six attempts without
  effect, the chip is put in reset and the board keeps sleeping (wican-fw restarts).
- **Session with the NAS still busy** (`tn_hold_sleep`): while a link to the NAS holds and archive sectors remain to
  be sent, over a known Wi-Fi or the phone hotspot, or a firmware image waits to be installed (`ota_peek` when a
  session opens over a known Wi-Fi, docs/protocols.md), sleep waits up to 10 more minutes (`TS_HOLD_MAX_MS`), counted
  from the voltage drop, so 15 min at most below 13.1 V. Once everything is sent, or the link lost, sleep comes at the
  next voltage reading. The bus stays awake a few minutes after the engine stops and the image only installs once the
  capture is over and the archive sent; installed, the board restarts (`update`) and the 5 min start over. No hold for
  an image over the hotspot, nor once it installed, refused or failed. What the limit leaves unsent goes at the next
  wake-up.
- Same ESP32 side as wican-fw: CPU power-down in light sleep, flash and PSRAM leakage fixes, internal RTC clock, no
  automatic light sleep (`PM_ENABLE`). AW2023 LED left active, PWM at 0.
- Rule in plain C tested on the host: `tripsleep.{h,c}` (state machine, voltage conversion, chip monitoring).

## OBD chip status pin (GPIO7): 0 = running, 1 = asleep

The comment in wican-fw's `hw_config.h` says the opposite ("High = Active, Low = Sleep"); its code does not:
`elm327.h` defines `ELM327_READY = 0` and `ELM327_SLEEP = 1`, `elm327_chip_get_status()` returns the pin level, and its
sleep mode puts the chip back to sleep when it reads 0. dCipher follows the code.

- Out of reset: 0 while NRST holds it, 1 while the chip boots, then 0: running, answers `ATI`.
- `STSLEEP0` → `OK`, pin at 1 about 550 ms later; asleep, the chip no longer answers (`UART_WAKE` is cut) and transmits
  nothing. POWER DOWN (GPIO9) is held at 0 while it falls asleep, as in wican-fw.
- Chip: **MIC3624**, UART1 at 2 Mbit/s (TX GPIO16, RX GPIO15), `VTPPSWS` = `10` (what wican-fw enforces). Factory sleep
  settings (`STSLCS`) left as they are. Wake-up: reset pulse.

## Service commands (channel closed)

| Command | Effect |
|---|---|
| `XV` | `XV <mV> <state>` then the report of the previous sleep (RTC, survives restart): input and wake-up voltage, naps, forced or not, reason, `obd` (1 asleep at the last check, 0 awake, 2 gave up → reset), `asleep-ms` (time to first fall asleep, -1: failed), `resleeps` (times put back to sleep), `woke-nap` (first nap where it was awake) |
| `XS` | Sleep right away, even with the laptop plugged in (testing); no effect above 13.2 V. **USB drops, only starting the engine (or unplugging) wakes it** |
| `XO` | OBD chip probe, ~10 s, nothing on CAN: status pin out of reset, banner, `ATI`, `VTVERS`, `STSLCS`, then the sleep sequence with the board awake (falling asleep, state 5 s later, `ATI`, second fall asleep) and back into reset |

Laptop plugged in during sleep: USB may re-enumerate several times.
