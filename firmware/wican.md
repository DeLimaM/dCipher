# dCipher firmware on the WiCAN Pro

Building, flashing, regaining control, and what sets the WiCAN Pro apart from the Waveshare.

## Build, flash

```sh
BOARD=wican ./idf.sh build                  # build in ~/.cache/voiture-ecu/firmware-build-wican/
BOARD=wican ./idf.sh -p /dev/ttyACM0 flash  # WiCAN on 12 V (OBD port), USB-C to the laptop
```

The WiCAN is **not** powered through USB-C: 12 V on pin 16 is required. `/dev/ttyACM0` is the ESP32's native USB
(`303a:1001`, like the Waveshare): `slcand`, `dcipher board` and the rest do not change. Provisioning with
`tools/provision.py --flash` is done the same way on the OBD port, ignition off; it only writes the NVS (0x9000, same
partition table): the archive stays and goes out on the first connection.

## USB switch (`main/board.c`)

USB-C goes through a PI3USB102E: SEL (GPIO11) = 0 → CH342F (two ports, Serial-A = UART0 with auto-reset through
DTR/RTS), 1 → native USB. At boot:

1. **cold boot** (power-up, EN): 3 s with USB-C left on the CH342F, the **rescue window**;
2. D+/D− pulled to ground, SEL = 1 held by `gpio_hold`, 250 ms, then D+ pulled up to 3V3 (forcing left active):
   the host sees the CH342F leave and the native USB arrive.

After a software reset or an esptool reset, `gpio_hold` keeps SEL at 1: esptool stays on the same port and flashes
over the native USB.

Why these steps: without D+/D− pulled to ground during the switch, the native USB keeps D+ high; the host sees no
disconnection and keeps talking to the CH342F, which no longer answers (`EPROTO`). Releasing the forcing at the end
would leave D+ without a pull-up: the native USB would no longer appear. The rescue window keeps flash access when the
firmware stops responding.

## Regaining control

- **Firmware responding**: normal flash above.
- **Native USB missing**: `tools/wican_secours.py`. WiCAN unplugged from the OBD port, USB-C to the laptop, run the
  script, plug into the OBD port. It grabs Serial-A before ModemManager (TIOCEXCL), holds the ESP32 in reset through
  RTS, puts it in download mode and flashes the WiCAN build during the 3 s window.
- **Last resort**: GPIO0 to ground at power-up, on the internal 6-pin header (EN, TX0, RX0, GPIO0, GND, 3V3): the case
  has to be opened.
- **Factory restore**: `esptool -p <port> write-flash 0 ~/.local/share/voiture-ecu/wican-usine/flash-16M.bin`.

## Behaviours to know

- **OBD chip**: held in reset by default (`CONFIG_DCIPHER_WICAN_OBD_CHIP_RESET`), it cannot acknowledge anything; CAN
  reception is the same with the chip in reset or running. Sleep: `sleep.md`.
- **`F` status in listen-only**: `0x24` is normal, the HAL sets REC to 128 in listen-only (S3 erratum
  `TWAI_LL_HAS_LOM_DOM_ISSUE`, `twai_hal_v1.c`); `0x80` signals bus errors (bit timing: `README.md`). CRC errors raise
  no bit in `F`. In `on_error`, the capture register is not reliable (already the next capture in a burst): rely on the
  driver flags.
- **WiCAN asleep (LED off)**: plugging in the laptop does not wake it, no `/dev/ttyACM0` (the kernel sees a device that
  does not answer: `device descriptor read/64, error -71`). Unplug it and plug it back into the OBD port with the
  laptop already connected: cold boot, bridge, no sleep while the laptop is there.
- **Laptop unplugged**: the bridge restarts into the recorder within 3 s (`standalone.md`, "Bridge or recorder"); no
  need to unplug the WiCAN from the OBD port.
- ModemManager probes every new `ttyACM` for several seconds: transient `EBUSY`.
