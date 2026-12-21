# Firmware: USB ↔ CAN slcan bridge and standalone recorder (ESP32-S3)

Built for the MeatPi WiCAN Pro only (`main/board.h`), build folder `~/.cache/voiture-ecu/firmware-build-wican/`;
pinout, flashing and what is specific to the board: `wican.md`.

ESP-IDF **v6.0.3**, new TWAI driver (`esp_twai_onchip.h`), native USB-Serial-JTAG. On the Linux side: the bridge's
`/dev/ttyACMn` (`tools/usb_bridge.py` asks for it), then `slcand` → `can0`.

Task and protocol diagrams: [`../docs/architecture.md`](../docs/architecture.md#12-firmware),
[`../docs/protocols.md`](../docs/protocols.md#8-slcan).

## Files

| File | Role |
|---|---|
| `components/slcan/` | slcan protocol + read-only guard, plain C without ESP-IDF |
| `components/tripcore/` | Captures and polling list (`tripcore`), the board's state machine: LED, sleep decision (`tripstate`), network decisions (`tripnet`), sleep (`tripsleep`), ring archive (`tcarchive`), settings from the NAS (`tripconf`), updates over the air (`tripota`), internal RAM report (`tripheap`), the native USB's use: key or bridge (`tripusb`), log of the wake-ups (`tripwake`), plain C |
| `components/livecore/` | Live decoding for the MediaNav dashboard: table drawn from `definitions.yaml` and the catalogue (`core/livetable.py`, served by `GET /api/decode`, fallback `live_table.h`), frames decoded with the NAS decoder's meaning, shown values as the catalogue gives them and the packet that carries them (sized for ESP-NOW v2); plain C, tested against the NAS decoder by `tests/core/test_livetable.py`; run by the MediaNav key (`../medianav/key/`), in this firmware and in the Waveshare board's |
| `components/buslink/` | The raw bus to the MediaNav key: packet format, the board's sender, the key's receiver; plain C |
| `main/board.h` | **The hardware layer's interface**, the only way the rest of `main/` reaches the hardware, by domain: board (pins, transceiver standby, LED, OBD chip, battery voltage, USB switch), settings memory, clock and system, memory, CPU load, CAN bus, archive storage, network, firmware update, USB serial port. Checked by `tests/firmware/test_hardware_layer.py`: outside the `board*` files, no ESP-IDF header but FreeRTOS, `esp_attr.h` and `psa/crypto.h` |
| `main/board.c`, `board_pins.h` | Board: pins (private to the layer), transceiver standby, LED, OBD chip, battery voltage, USB switch |
| `main/board_can.c` | CAN bus: TWAI controller, open and close, transmission pool, interrupts, error state |
| `main/board_settings.c`, `board_storage.c` | Settings memory (NVS); the archive's microSD and internal flash partition |
| `main/board_sys.c`, `board_cpu.c` | Clock, randomness, restart, reason for the boot and crash record (wrapped panic handler), memory, light sleep; CPU load readings |
| `main/board_net.c`, `board_tunnel.c` | Wi-Fi station and HTTP requests to the NAS; the tunnel through the tailnet (MicroLink) |
| `main/board_ota.c`, `board_usb.c` | The two application slots (write, check, boot, confirm); the native USB as the bridge's serial port |
| `main/main.c` | Boot choice (bridge or recorder and key, from the RTC mark: `tripusb.h`), the two bridge tasks |
| `main/auto_mode.c`, `auto_net.c`, `auto_config.c` | Standalone recorder (recording task), its network task, its settings (NVS and NAS); shared state in `auto_mode_internal.h`: `standalone.md` |
| `main/medianav_key.{h,c}` | The MediaNav key served on the native USB (component `key`, `../medianav/key/`): every frame received, from the recording task straight to the key's queue; the laptop's request for the bridge; whether the head unit uses the key (no network, no sleep then); its status field ([`../docs/protocols.md`](../docs/protocols.md#13-http-reception)) |
| `main/machine.c`, `components/tripcore/tripstate.c` | The board's state machine: its state (`phase` in the status), the status LED (`led.md`), the decision to sleep (`sleep.md`) |
| `main/sleep_mode.c`, `components/tripcore/tripsleep.c` | Sleep, based on wican-fw (GPL-3.0): `sleep.md` |
| `main/wake_log.c`, `components/tripcore/tripwake.c` | Log of the wake-ups, kept in RTC memory until the NAS stores it (`docs/reception.md`) |
| `main/archive.c`, `components/tripcore/tcarchive.c` | Whole-bus archive: microSD, otherwise internal memory (`microsd.md`) |
| `main/poll_plan.c` | Polling list received from the NAS, kept in NVS (`standalone.md`) |
| `main/nas_config.c` | Settings received from the NAS (networks, hotspot, Tailscale, polling off), kept in NVS (`standalone.md`) |
| `main/usb_service.c` | USB service commands `X…` (`standalone.md`) |
| `main/ota.c`, `components/tripcore/tripota.c` | Firmware update over the air from the NAS: manifest, decision, download, rollback |
| `main/cpu_load.c`, `components/tripcore/tripcpu.c` | CPU load of each core, read once a second (`board_cpu.c`), sent with the status ([`../docs/protocols.md`](../docs/protocols.md)) |
| `partitions.csv` | Two application slots (`ota_0`, `ota_1`), `otadata`, NVS, `trips` archive |
| `sdkconfig.defaults` | The only versioned config (console on UART0, USB reserved for slcan) |
| `idf.sh` | `idf.py` wrapper: build (unsigned image) and sdkconfig in `~/.cache/voiture-ecu/`, sdkconfig rebuilt when the defaults change; `DCIPHER_ROLLBACK_TEST=1`: rollback test image |
| `sign.sh`, `signing-key.pub.pem` | Image signed on the NAS, signature checked against the public key |
| `publish.sh` | Build, signature, image copied to the NAS for the update over the air; `--previous`: the image it replaced, offered again |
| `tools/gen_tables.py` | Generated headers: fallback polling list, whitelist rules, whitelist test corpus |
| `tools/usb_bridge.py` | Laptop side: asks the MediaNav key for the slcan bridge (vendor request through usbfs, no root), prints the bridge's port; used by `flash.sh` and `tools/provision.py` |
| `test/host/` | Host tests of the plain C components (`make`), gcc + gcov + ASan/UBSan |
| `test/sim/`, `tools/sim_coverage.py` | Simulated firmware: `main/` and the MediaNav key unchanged on a simulated FreeRTOS, fake ESP-IDF and TinyUSB, a trip replayed to the NAS code, a scripted head unit or laptop on the USB ([`test/sim/README.md`](test/sim/README.md)) |

## Protocol

Standard Lawicel (`S6 O L C t T r R V N F Z M m`), with these differences:

- **only `S6` (500 kbit/s)** is accepted, other speeds → BELL;
- `C` is idempotent (the kernel sends it on open);
- transmission accepted → `z\r` / `Z\r`, refused → BELL (`\a`);
- **`X…`** (non-standard): service commands, channel closed only (`standalone.md`, `sleep.md`, `microsd.md`).

## Safety built into the firmware

- **Read-only guard** (`slcan_tx_allowed`): only transmits 11-bit frames to 0x7DF / 0x7E0–0x7E7, an ISO-TP single
  frame for service 0x01, 0x03, 0x09, 0x19 or 0x22 with the lengths `domain/signals/whitelist.py` allows, or flow control.
  Everything else → BELL, nothing on the bus. Every frame of the firmware, bridge and recorder alike, goes through it
  in `node_transmit` (`main/board_can.c`). The rules are generated from `src/dcipher/domain/signals/whitelist.py`
  (`components/slcan/include/slcan_whitelist.h`, `tools/gen_tables.py`), and the host tests replay a corpus of
  requests with the Python verdict (`test/host/whitelist_corpus.h`): the two cannot drift apart. Adding a service
  (e.g. 0x10, 0x3E if a DID requires it) is a deliberate decision, made in `whitelist.py` only.
- **Listen-only**: the TWAI is created without a TX pin (`tx = GPIO_NUM_NC`); the TX pin stays a plain GPIO driven high
  (recessive), at boot as after every close. The level is set before enabling the output (`output`, `main/board.c`): no
  dominant pulse in between.
- No automatic recovery after bus-off; **16 transmission attempts at most**, counted by the firmware
  (`SLCAN_TX_MAX_ATTEMPTS`, `tx_retry_pending`).
- Before `app_main` (~100 ms of boot), the firmware does not drive the TX line: its state depends on the board's pull
  resistors.

## Build, test, flash

```sh
cd firmware
make -C test/host                       # host tests (without ESP-IDF)
make -C test/sim test coverage          # simulated firmware: kernel self-test, share of main/ run
./idf.sh set-target esp32s3             # once
./idf.sh build
./flash.sh                              # build, sign and flash over USB (wican.md)
./publish.sh                            # build, sign and offer the image to the board over the air
./publish.sh --previous                 # offer the image it replaced again
```

**Version**: `PROJECT_VER` in `CMakeLists.txt`, the only one (status, trip headers, update manifest): raise it before
`publish.sh`. The board installs any version other than the running one, older included: after a flash over USB,
withdraw or republish the image left on the NAS, or the board goes back to it.

**Signed images.** The build leaves the application unsigned; `sign.sh` sends it to the NAS over ssh, which signs it
with an RSA-3072 key that never leaves it (`/mnt/apps/dCipher/keys/firmware-signing.pem`, readable by `truenas_admin`
only, out of reach of the containers). The signature is checked against `signing-key.pub.pem`. `publish.sh` and
`flash.sh` both go through it, so both need the NAS; without it, `DCIPHER_SIGNING_KEY` names a copy of the key to sign
with on the laptop. Signed apps without hardware secure boot
(`CONFIG_SECURE_SIGNED_APPS_NO_SECURE_BOOT`): no eFuse is written, a flash over USB still accepts any image, but an
update over the air is only installed if signed with the key of the running image. A firmware running unsigned refuses
every update: the image flashed over USB must be signed too. Losing the key stops updates over the air until
the next flash over USB with a new key; keep a copy.

**Rollback.** A new image boots once in "pending verify" state and confirms itself on the first authenticated answer of
the NAS. Any restart before that, wake-up from sleep included, makes the bootloader run the previous image again, and
that version is never installed again. The bridge mode never talks to the NAS: an image restarted into the bridge before its confirmation
stays unconfirmed and is rolled back at the next restart.
A crash while an image is being written puts that version aside until the board loses power.

**Rollback test image.** `DCIPHER_ROLLBACK_TEST=1 ./publish.sh` builds, in a build directory of its own, the same code
as `PROJECT_VER` with `-rbtest` added to the version, except that it never confirms itself. Offered once the normal
image runs confirmed, it is installed at the end of an upload, reports `ota.pending` true, and the next restart (a
wake-up) must bring the normal image back, with the test version in `ota.rejected` and in `status/boots.jsonl`. Then
republish the normal image: a board flashed over USB has forgotten the rejected version and would install the test
image again.

**Flash over USB after a partition change**: `flash.sh` writes bootloader, partition table, `otadata` and the
application. NVS keeps its place (settings and tokens stay); an archive partition that moved is reformatted on the first
mount, losing what had not been sent.

Flashing, and regaining control when USB is unreachable (`tools/wican_rescue.py`): `wican.md`.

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
a few ms) and loses frames, even in listen-only. `board_can.c` sets the same bit with **SJW = 3** (`CAN_TIMING`,
`twai_node_reconfig_timing`). In normal mode (`POLL=1`, `O`), an *error active* node that loses sync
would send active error frames on the bus: that is the other reason for this setting.
`F24` in listen-only is normal: the HAL sets REC to 128 (S3 erratum `TWAI_LL_HAS_LOM_DOM_ISSUE`).

## Standalone recording, upload to the NAS, USB service

See `standalone.md`.
