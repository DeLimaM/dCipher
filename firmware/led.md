# Status LED

Shows at a glance where the data stands and what the board is doing. The colour says where the data stands, the rhythm
what the board is doing.

## WiCAN Pro (RGB LED)

| Colour | The data… |
|---|---|
| Solid blue | slcan bridge (computer plugged in): no recorder; turns to the recorder colours within 3 s of unplugging |
| Green | everything is on the NAS (nothing waiting, or streaming during a capture); also when no network is configured |
| Magenta | data is waiting for the NAS |
| Solid red | archive unavailable (neither microSD nor internal memory): nothing is recorded |

| Rhythm (green, magenta) | The board… |
|---|---|
| Solid | capture in progress |
| 100 ms flash every 2 s | awake, no capture |
| Fast blink (5 Hz, magenta only) | connected, sending its backlog to the NAS |
| Off | asleep (or not powered); also the ~3 to 5 s of boot |

A trip without network: solid green or solid magenta during the capture, flashing magenta once the engine is off, then
5 Hz back in range, and flashing green when everything has gone through. A failed upload is not shown (the board
retries at the next scan): `last_error` in the status received by the NAS. Brightness 200 out of 255, as in wican-fw.

No yellow, cyan or white: pairs easily confused with green behind the diffuser. Blue and magenta look a little alike,
but blue only appears with a computer plugged in.

## Waveshare (one green LED)

Same rhythm, without the colour: solid = capture, flash every 2 s = awake, 5 Hz = sending the backlog, also solid for
an unavailable archive. Off in bridge mode (`standalone.md`).

## Code

- Rule in plain C, tested on the host: `tn_led_rgb` (`components/tripcore/tripnet.c`, table in `tripnet.h`).
- `main/status_led.{h,c}`: the current state and the task (25 ms). Fed by `auto_mode.c`: capture, archive failure,
  and where the data stands (`status_led_net`: `TN_LED_SYNCED`, `TN_LED_WAITING`, `TN_LED_SENDING`, set by the network
  task on every round and during uploads). Turned off and stopped before sleep (`status_led_park`).
- `board_led_rgb` (`main/board.c`): the AW2023's three PWM channels, initialised as in wican-fw, written only on
  changes.
