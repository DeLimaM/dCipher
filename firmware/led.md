# Status LED

Shows at a glance the state of the board's state machine (`tripstate.h`): the colour says where the data stands, the
rhythm what the board is doing. The same state goes to the NAS as `phase`.

## WiCAN Pro (RGB LED)

| Colour | The data… |
|---|---|
| Solid blue | slcan bridge (asked by the laptop): no recorder; turns to the recorder colours within 3 s of unplugging |
| Green | everything is on the NAS (nothing waiting); also when no network is configured |
| Magenta | data is waiting for the NAS |
| Solid red | archive unavailable (neither microSD nor internal memory): nothing is recorded |
| White, blinking at 1 Hz | downloading or installing a firmware image, until the restart (a capture shows instead) |
| Red flash every 2 s | data is waiting and the last connection to the NAS failed (network, tunnel or NAS) |

| Rhythm (green, magenta) | The board… |
|---|---|
| Solid | capture in progress |
| 100 ms flash every 2 s | awake, no capture (also on the scheduled wake-up every 6 h asleep) |
| Fast blink (5 Hz, magenta only) | connected, sending its backlog to the NAS |
| Off | asleep (or not powered); also the ~3 to 5 s of boot |

A trip without network: solid green or solid magenta during the capture, flashing magenta once the engine is off, then
5 Hz back in range, and flashing green when everything has gone through. A failed connection flashes red instead of
magenta until one succeeds (the board retries at the next scan); its step is in `last_error`, in the status received by
the NAS. Brightness 200 out of 255, as in wican-fw.

Order, the first that applies: asleep (off), bridge, archive unavailable, update outside a capture, sending, capture,
failed connection, then the flash of an awake board. An image installed just before the ignition waits for the end
of the trip to restart: the trip shows its capture colour meanwhile, then white until the restart. No yellow or cyan: pairs easily confused with green and white behind the diffuser.
White only blinks, during an update. Blue and magenta look a little alike, but blue only appears when the laptop asked
for the bridge.

## Code

- Rule in plain C, tested on the host: `tst_state` and `tst_led` (`components/tripcore/tripstate.c`, table in
  `tripstate.h`).
- `main/machine.{h,c}`: the facts each part reports and the task (25 ms). Fed by `auto_mode.c` (capture, archive
  failure), `auto_net.c` (where the data stands, `machine_net`: `TN_LED_SYNCED`, `TN_LED_WAITING`, `TN_LED_SENDING`,
  set on every round and during uploads; a failed connection), `ota.c` (update) and `sleep_mode.c` (scheduled wake-up,
  sleep). Turned off and stopped before sleep (`machine_park`).
- `board_led_rgb` (`main/board.c`): the AW2023's three PWM channels, initialised as in wican-fw, written only on
  changes.
