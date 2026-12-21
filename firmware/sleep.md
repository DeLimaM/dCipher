# WiCAN Pro sleep

Hardware side ported from the wican-fw **v4.52p** sleep mode (`main/sleep_mode.c` and `main/elm327.c`, © 2022 Meatpi Electronics,
**GPL-3.0**: `main/sleep_mode.c` and `components/tripcore/tripsleep.c` derive from it). Reference copy of the wican-fw
code: `~/.cache/voiture-ecu/references/` (**not** in `third_party/`, which the build takes whole as ESP-IDF
components).

## What the board does

The CAN bus decides when the board sleeps and wakes, not the battery voltage: the engine computer drives the
alternator and can hold the battery at about 12 V for minutes with the engine running, idle or driving.

- Every 3 s, awake: bus activity (frames received since the previous reading, `can_rx_count`) and battery voltage
  (GPIO4, ADC1 channel 3, 6 dB, 8 calibrated readings, × 11 + 0.1 V, rounded to the tenth: `ts_battery_mv`).
- **Bus silent for 5 min** (wican-fw sleep time): the current mode stops (recorder: capture closed and written, CAN
  closed, LED off, Wi-Fi off, ongoing upload given up to 60 s, the MediaNav key off the USB so that the head unit sees
  it unplugged; bridge: tasks stopped, CAN closed), transceiver in standby, OBD chip put to sleep, then a 2 s *light
  sleep* in a loop. The bus stays awake 3.5 to 5 min after the engine
  stops, so the board sleeps about 10 min after it.
- **Battery guard**: below 11.5 V for 5 min, asleep even with the bus talking or a host on the USB (lower than the 11.7 V the engine
  computer holds with the engine running). That sleep wakes on the voltage only.
- **Wake-up on the bus**: in standby, the TJA1044 watches the bus and drives RXD low on a wake-up pattern (dominant,
  recessive, dominant: any CAN traffic). The TWAI RX pin (GPIO1) is taken back as a GPIO and wakes the light sleep on a
  low level; the board restarts at once (`reset` `sleep_bus`). The bus wakes up with the ignition, before the engine
  starts, so the capture holds the starter. RXD already low once in standby (the bus came back while the board was
  tidying up) ends the first nap at once. Not armed after two bus wake-ups in a row with no frame received afterwards
  (`TS_IDLE_BUS_WAKES_MAX`): RXD is then not trusted until a frame arrives again.
- **Wake-up on the voltage, fallback**: above 13.2 V for 1 s (`reset` `sleep`), once the voltage has been seen below
  13.2 V during this sleep (a charger on the battery would otherwise restart the board at every nap).
- The OBD chip is checked at every nap, as in wican-fw: found awake, it is put back to sleep, six times in a row at
  most.
- Differences from wican-fw: the bus decides instead of the voltage; no sleep while a host uses the USB (the head unit
  reading the MediaNav key: configured and not suspended, `tu_key_in_use`; the computer on the bridge), the battery guard aside;
  after six attempts without effect, the chip is put in reset and the board keeps sleeping (wican-fw restarts).
- **Work left for the NAS**: during a session (`tst_hold_session`), while archive sectors remain to be sent or a
  firmware image waits to be installed (`ota_peek` when a session opens, docs/protocols.md), whatever the network,
  phone hotspot included; between two sessions (`tst_hold_between`), while archive sectors remain and a scan found a
  known network since the last capture closed, or since boot without a capture (a network set aside after a failed
  session is not probed, and a phone hotspot may only answer a probe: once found, it counts until the limit). Sleep
  then waits up to 10 more minutes (`TS_HOLD_MAX_MS`), counted from the start of the silence, so 15 min of silent
  bus at most. Once everything is sent, sleep comes at the next reading; without any known network found, after the
  usual delay. The price: with sectors left, a network found then lost (the phone hotspot leaving with the driver)
  or a NAS out of reach keeps the board awake to the limit at every such stop, with an attempt every 2 min. The
  image only installs once the capture is over and the archive sent; installed, the board restarts (`update`) and the
  5 min start over. No hold for an image once it installed, refused or failed. What the limit leaves unsent goes at
  the next wake-up.
- **Scheduled wake-up**: after 6 h asleep (`TS_SCHEDULED_MS`, measured by the clock), the board restarts on its own
  (`reset` `sleep_scheduled`, `sleep.reason` 3), so that an update published meanwhile installs and what the limit left
  unsent goes, even with the car parked for days. Not below 12.2 V read asleep (`TS_SCHEDULED_MIN_MV`), nor after the
  battery guard. Awake on schedule, the board sleeps again as soon as the network task has finished a pass (a scan
  without a known network, or a session) with nothing held and no restart waiting, without the 5 min of silent bus;
  the hold and its limit apply as usual. The bus talking meanwhile makes it an ordinary wake-up. Nothing is
  transmitted on the bus: the recorder only polls during a capture. The count of bus wake-ups without a frame is kept
  across it.
- Same ESP32 side as wican-fw: CPU power-down in light sleep, flash and PSRAM leakage fixes, internal RTC clock, no
  automatic light sleep (`PM_ENABLE`). AW2023 LED left active, PWM at 0.
- Rule in plain C tested on the host: the decision awake is the board's state machine (`tripstate.{h,c}`, `tst_step`:
  silent bus, battery guard, host, hold, scheduled wake-up); asleep, `tripsleep.{h,c}` (voltage and scheduled
  wake-ups, bus wake-up arming, voltage conversion, chip monitoring).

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
| `XV` | `XV <mV> <state>` then the report of the previous sleep (RTC, survives restart): input and wake-up voltage, naps, forced or not, reason (1 voltage, 2 bus), `obd` (1 asleep at the last check, 0 awake, 2 gave up → reset), `asleep-ms` (time to first fall asleep, -1: failed), `resleeps` (times put back to sleep), `woke-nap` (first nap where it was awake), `bus` (wake-up on the bus armed), `rxd-low` (RXD already low in standby), `guard` (battery guard), `idle` (bus wake-ups in a row without a frame) |
| `XS` | Sleep right away, even with the laptop plugged in (testing). **USB drops; bus activity (ignition), starting the engine or unplugging wakes it.** With the bus talking, it wakes at once |
| `XO` | OBD chip probe, ~10 s, nothing on CAN: status pin out of reset, banner, `ATI`, `VTVERS`, `STSLCS`, then the sleep sequence with the board awake (falling asleep, state 5 s later, `ATI`, second fall asleep) and back into reset |

The report of the sleep a boot comes out of also goes to the NAS in each status (`sleep`: `reason`, `bus_armed`,
`rxd_low`, `guard`, `forced`, `naps`, `enter_mv`, `wake_mv`, `idle`), kept in `status/boots.jsonl` with the boot.
The same sleep, with its lowest voltage and whether the scheduled wake-up was held back by the battery, goes into the
boot's record of the wake-up log (`components/tripcore/include/tripwake.h`, `main/wake_log.c`), with why the boot went
to sleep (`slept`: `bus_silent`, `scheduled_done`, `battery_guard`, `forced`). The log stays in RTC memory until the
NAS stores it: a boot with no network reaches the NAS with the next contact.

Laptop plugged in during sleep: USB may re-enumerate several times.
