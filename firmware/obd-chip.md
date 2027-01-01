# OBD chip

The WiCAN Pro carries an OBD chip (MIC3624) that dCipher does not use. Awake, the board holds it in reset; asleep, the
chip has to sleep too.

```mermaid
stateDiagram-v2
    state "In reset (pin 0)" as Reset
    state "Booting (pin 1)" as Booting
    state "Running (pin 0)" as Running
    state "Asleep (pin 1)" as Asleep
    [*] --> Reset: board awake
    Reset --> Booting: reset released
    Booting --> Running
    Running --> Asleep: STSLEEP0, about 0.5 s
    Running --> Reset: not asleep after 3 s
    Asleep --> Running: woken by a voltage change
```

**Status pin (GPIO7): 0 = running, 1 = asleep.** The comment in wican-fw's `hw_config.h` states the opposite, its code
 does not (`ELM327_READY = 0`, `ELM327_SLEEP = 1`): dCipher follows the code.

## Checked at every nap

| Chip found | Action |
|---|---|
| Asleep | None, the count of attempts starts over |
| Awake | Reset pulse, then `STSLEEP0`, six times in a row at most |
| Awake after six attempts | Left in reset; the board keeps sleeping (wican-fw restarts) |

## Wiring

| Signal | Pin | Note |
|---|---|---|
| Reset | GPIO41 | Active low; the only way to wake the chip, `UART_WAKE` being off |
| POWER DOWN | GPIO9 | 1 awake, held at 0 during sleep, as in wican-fw |
| Status | GPIO7 | See above; also 0 in reset |
| UART1 | TX GPIO16, RX GPIO15 | 2 Mbit/s, then 115200 if there is no answer |

Code: `main/board.c` (`board_obd_chip_sleep`), `ts_chip_step` in `components/tripcore/tripsleep.c`.
Probe: `XO` ([`sleep-commands.md`](sleep-commands.md)).
