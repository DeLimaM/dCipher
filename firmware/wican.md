# dCipher firmware on the WiCAN Pro

Building, flashing, regaining control, and what is specific to the board.

## Build, flash

```sh
./idf.sh build                  # build in ~/.cache/voiture-ecu/firmware-build-wican/
./flash.sh [port]               # build then flash; WiCAN on 12 V (OBD port), USB-C to the laptop
tools/usb_bridge.py             # asks the key for the bridge, prints its port (/dev/ttyACMn)
```

The WiCAN is **not** powered through USB-C: 12 V on pin 16 is required. The board first shows the MediaNav key
(`303a:4002`); `tools/usb_bridge.py` sends it the bridge request (`standalone.md`, "Bridge or recorder") and waits
for the bridge, the ESP32's USB-Serial-JTAG (`303a:1001`, a `/dev/ttyACMn`). Without root: a udev rule gives the
key's device node to the `plugdev` group (rule in the script's help). A key that stalls the request does not serve the bridge (a
Waveshare, or a firmware without the request). The script refuses to choose when more than one key or USB-Serial-JTAG
is plugged in. `flash.sh` without a port asks for the bridge after the build, then runs esptool at once: the bridge
gives the board back to the key after 3 s without SOF, which an autosuspended port also causes. Provisioning with
`tools/provision.py --flash` asks for the bridge the same way, on the OBD port, ignition off; it only writes the NVS
(0x9000, same partition table): the archive stays and goes out on the first connection. Either way, the restart after
esptool boots the key again (the bridge mark counts for one boot).

## USB switch (`main/board.c`)

USB-C goes through a PI3USB102E: SEL (GPIO11) = 0 → CH342F (two ports, Serial-A = UART0 with auto-reset through
DTR/RTS), 1 → native USB. At boot:

1. **cold boot** (power-up, EN): 3 s with USB-C left on the CH342F, the **rescue window**;
2. D+/D− pulled to ground, SEL = 1 held by `gpio_hold`, 250 ms: the host sees the CH342F leave;
3. one of the two uses of the native USB (`standalone.md`, "Bridge or recorder"): the MediaNav key, the OTG controller
   taking the PHY and TinyUSB its pulls (the USB-Serial-JTAG's forcing released); or, after the laptop's request, the
   slcan bridge, D+ pulled up to 3V3 with the forcing left active: the host sees the USB-Serial-JTAG arrive.

After a software reset or an esptool reset, `gpio_hold` keeps SEL at 1: esptool stays on the same port and flashes
over the native USB, the board in the bridge. GPIO10 (`USB_OTG_PWR_EN` of wican-fw) is held low: the board never puts
5 V on the USB-C.

Why these steps: without D+/D− pulled to ground during the switch, the native USB keeps D+ high; the host sees no
disconnection and keeps talking to the CH342F, which no longer answers (`EPROTO`). Releasing the forcing at the end
would leave D+ without a pull-up: the native USB would no longer appear. The rescue window keeps flash access when the
firmware stops responding.

## Regaining control

- **Firmware responding**: `flash.sh` above, which asks for the bridge (the board serves the MediaNav key otherwise).
- **Native USB missing**: `tools/wican_rescue.py`. WiCAN unplugged from the OBD port, USB-C to the laptop, run the
  script, plug into the OBD port. It grabs Serial-A before ModemManager (TIOCEXCL), holds the ESP32 in reset through
  RTS, puts it in download mode and flashes the WiCAN build during the 3 s window.
- **Last resort**: GPIO0 to ground at power-up, on the internal 6-pin header (EN, TX0, RX0, GPIO0, GND, 3V3): the case
  has to be opened.
- **Factory restore**: `esptool -p <port> write-flash 0 ~/.local/share/voiture-ecu/wican-usine/flash-16M.bin`.

## Behaviours to know

- **OBD chip**: held in reset, it cannot acknowledge anything; CAN reception is the same with the chip in reset or
  running. Sleep: `sleep.md`.
- **`F` status in listen-only**: `0x24` is normal, the HAL sets REC to 128 in listen-only (S3 erratum
  `TWAI_LL_HAS_LOM_DOM_ISSUE`, `twai_hal_v1.c`); `0x80` signals bus errors (bit timing: `README.md`). CRC errors raise
  no bit in `F`. In `on_error`, the capture register is not reliable (already the next capture in a burst): rely on the
  driver flags.
- **WiCAN asleep (LED off)**: plugging in the laptop does not wake it, no key and no bridge. Unplug it and
  plug it back into the OBD port with the laptop already connected: cold boot, the key appears; the laptop asks for
  the bridge, no sleep while it uses it (the battery guard aside).
- **Laptop unplugged**: the bridge restarts into the recorder within 3 s (`standalone.md`, "Bridge or recorder"); no
  need to unplug the WiCAN from the OBD port.
- ModemManager probes every new `ttyACM` for several seconds: transient `EBUSY`.
