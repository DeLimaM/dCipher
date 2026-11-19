# Firmware: USB ↔ CAN slcan bridge and standalone recorder (ESP32-S3)

Two boards, chosen at build time (`main/board.h`): Waveshare ESP32-S3-RS485-CAN (default) and WiCAN Pro
(`BOARD=wican ./idf.sh …`, build folder `~/.cache/voiture-ecu/firmware-build-wican/`, see `wican.md`). What follows
describes the Waveshare unless stated otherwise.

ESP-IDF **v6.0.3**, new TWAI driver (`esp_twai_onchip.h`), native USB-Serial-JTAG. On the Linux side: `/dev/ttyACM0`,
then `slcand` → `can0`.

Task and protocol diagrams: [`../docs/architecture.md`](../docs/architecture.md#12-firmware),
[`../docs/protocols.md`](../docs/protocols.md#8-slcan).

## Pinout (Waveshare)

| Signal | GPIO | Source |
|---|---|---|
| TWAI TX → transceiver | 15 | Waveshare demo `WS_GPIO.h` (`TXD2`) **and** schematic (GPIO table, CAN column) |
| TWAI RX ← transceiver | 16 | same (`RXD2`) |
| USB D− / D+ | 19 / 20 | schematic (`USB_N`/`USB_P`, no CH340/CP210x bridge) |

**TJA1051T/3** transceiver behind digital isolation + isolated supply, SM24CANB TVS, 120 Ω on a jumper (leave it
**open** in the car, whose bus is already terminated).

## Files

| File | Role |
|---|---|
| `components/slcan/` | slcan protocol + read-only guard, plain C without ESP-IDF |
| `components/tripcore/` | Captures and polling list (`tripcore`), network and LED decisions (`tripnet`), sleep (`tripsleep`), ring archive (`tcarchive`), settings from the NAS (`tripconf`), plain C |
| `main/main.c` | TWAI, USB, FreeRTOS tasks |
| `main/board.{h,c}` | Pins, transceiver standby, LED, OBD chip and battery voltage depending on the board |
| `main/auto_mode.c` | Standalone recorder: `standalone.md` |
| `main/status_led.c`, `tn_led_rgb` in `tripnet.c` | Status LED, colours and patterns: `led.md` |
| `main/sleep_mode.c`, `components/tripcore/tripsleep.c` | WiCAN Pro sleep, based on wican-fw (GPL-3.0): `sleep.md` |
| `main/archive.c`, `components/tripcore/tcarchive.c` | Whole-bus archive: WiCAN Pro microSD, otherwise internal memory (`microsd.md`) |
| `main/poll_plan.c` | Polling list received from the NAS, kept in NVS (`standalone.md`) |
| `main/nas_config.c` | Settings received from the NAS (networks, hotspot, Tailscale, polling off), kept in NVS (`standalone.md`) |
| `main/board_service.c` | USB service commands `X…` (`standalone.md`) |
| `sdkconfig.wican` | Addition for the WiCAN Pro (`CONFIG_DCIPHER_BOARD_WICAN_PRO`) |
| `sdkconfig.defaults` | The only versioned config (console on UART0, USB reserved for slcan) |
| `idf.sh` | `idf.py` wrapper: build and sdkconfig in `~/.cache/voiture-ecu/` |
| `test/host/` | Host tests of the plain C components (`make`), gcc + gcov + ASan/UBSan |
| `test/banc_autotest.py` | Validation on the real board, without the car |
| `essais/medianav-ncm/` | Separate probe: the Waveshare as a USB network card facing the MediaNav, see its `README.md` |

## Protocol

Standard Lawicel (`S6 O L C t T r R V N F Z M m`), with these differences:

- **only `S6` (500 kbit/s)** is accepted, other speeds → BELL;
- **`Y`** (non-standard): open in TWAI self-test (transmit without ACK + read back its own frames), for the bench
  only;
- `C` is idempotent (the kernel sends it on open);
- transmission accepted → `z\r` / `Z\r`, refused → BELL (`\a`);
- **`X…`** (non-standard): service commands, channel closed only (`standalone.md`, `sleep.md`, `microsd.md`).

## Safety built into the firmware

- **Read-only guard** (`slcan_tx_allowed`): only transmits 11-bit frames to 0x7DF / 0x7E0–0x7E7, an ISO-TP single
  frame for service 0x01, 0x03, 0x09, 0x19 or 0x22, or flow control. Everything else → BELL, nothing on the bus.
  Adding a service (e.g. 0x10, 0x3E if a DID requires it) is a deliberate decision: change `ALLOWED_SERVICES` here
  **and** in `src/dcipher/core/whitelist.py`.
- **Listen-only**: the TWAI is created without a TX pin (`tx = GPIO_NUM_NC`); GPIO15 stays a plain GPIO driven high
  (recessive), at boot as after every close. The level is set before enabling the output (`output`, `main/board.c`): no
  dominant pulse in between.
- No automatic recovery after bus-off; **16 transmission attempts at most**, counted by the firmware
  (`SLCAN_TX_MAX_ATTEMPTS`, `tx_retry_pending`).
- Before `app_main` (~100 ms of boot), the firmware does not drive the TX line: its state depends on the board's and
  the isolator's pull resistors.

## Build, test, flash

```sh
cd firmware
make -C test/host                       # host tests (without ESP-IDF)
make -C essais/medianav-ncm/test         # NCM probe host tests
./idf.sh set-target esp32s3             # once
./idf.sh build
./idf.sh -p /dev/ttyACM0 flash          # board on USB-C, WITHOUT a CAN bus
../.venv/bin/python test/banc_autotest.py --sans-voiture /dev/ttyACM0
```

Self-test: 120R jumper **closed** (without a bus, 120 Ω are needed between H and L), to be reopened before going to the
car.

If flashing fails (port missing): hold BOOT, press RESET, release BOOT. The S3 ROM writes a few lines over USB on reset:
open `slcand` afterwards.

## Lossless USB reception

The ESP-IDF v6.0.3 USB-Serial-JTAG driver drains the FIFO in its interrupt and **drops the packet** if its buffer is
full (`usb_serial_jtag.c`, return value of `xRingbufferSendFromISR` ignored): a burst from the host would lose
commands, and two half lines could be glued together. The receive interrupt is therefore disabled: `host_task` reads
the FIFO itself (`usb_serial_jtag_ll_read_rxfifo`) at the processing pace → full FIFO = USB NAK, the host waits.
Transmission: ESP-IDF driver unchanged. Transmit pool full: wait up to 20 ms instead of a BELL (the slcan kernel driver
ignores BELLs, a refusal would be a silent loss).

## Transmitting on a busy bus

On the S3, `twai_hal_v1.c` (v6.0.3) sets `.ss = retry_cnt != -1`: any `fail_retry_cnt` value other than -1 gives a
**single shot**, and -1 retries forever. A lost arbitration would drop the frame, and our 0x7xx frames have the lowest
priority on the bus. The firmware therefore asks the hardware for a single shot and retries transmission itself from
`host_task`, 16 times at most. Bit 0x80 of `F` signals a bus error or a frame lost after 16 attempts; 0x40 alone
(arbitration lost then retried) is normal.

## Bit timing

The driver's calculation gives 20 time quanta of 100 ns, sample point at 85 %, but **SJW = 1 quantum** (`esp_twai.c`:
`phase_seg2 >> 1`): too short to follow the car's bus, the controller loses sync (error, burst of form errors, deaf for
a few ms) and loses frames, even in listen-only. `main.c` sets the same bit with **SJW = 3** (`CAN_TIMING`,
`twai_node_reconfig_timing`), on both boards. In normal mode (`POLL=1`, `O`), an *error active* node that loses sync
would send active error frames on the bus: that is the other reason for this setting.
`F24` in listen-only is normal: the HAL sets REC to 128 (S3 erratum `TWAI_LL_HAS_LOM_DOM_ISSUE`).

## Standalone recording, upload to the NAS, USB service

See `standalone.md`.
