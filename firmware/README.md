# Firmware

What runs on the WiCAN Pro (ESP32-S3) plugged into the OBD port: it records the whole bus, sends it to the NAS, and
serves the MediaNav its USB key. On request, it becomes a USB ↔ CAN bridge for the laptop.

```mermaid
flowchart TB
    REC["«component» <b>recorder</b><br/>auto_mode.c, archive.c"]
    NET["«component» <b>network</b><br/>auto_net.c, ota.c"]
    KEY["«component» <b>MediaNav key</b><br/>medianav_key.c"]
    BRIDGE["«component» <b>bridge</b><br/>main.c, usb_service.c"]
    CORE["«component» <b>components/</b><br/>decisions and formats in plain C,<br/>tested on the laptop"]
    HW["«component» <b>hardware layer</b><br/>board.h, board*.c"]
    REC -->|"archive"| NET
    REC -->|"raw bus"| KEY
    REC -.-> CORE
    NET -.-> CORE
    KEY -.-> CORE
    BRIDGE -.-> CORE
    CORE ~~~ HW
    REC -.-> HW
    NET -.-> HW
    BRIDGE -.-> HW
```

Dotted arrows: «use». Only the `board*.c` files touch the hardware; `tests/firmware/test_hardware_layer.py` checks it.

| Question | Page |
|---|---|
| Which file does what? | [`code-map.md`](code-map.md) |
| How do I build, sign, flash, publish? | [`build.md`](build.md), [`updates.md`](updates.md) |
| The WiCAN: flashing it, getting it back | [`wican.md`](wican.md), [`usb-switch.md`](usb-switch.md) |
| Recording | [`standalone.md`](standalone.md), [`microsd.md`](microsd.md), [`polling.md`](polling.md) |
| Stop & Start off by default | [`stop-start.md`](stop-start.md) |
| Sending to the NAS | [`upload.md`](upload.md), [`tunnel.md`](tunnel.md) |
| Networks, tokens, provisioning | [`settings.md`](settings.md) |
| Bridge for the laptop | [`bridge.md`](bridge.md) |
| What may go out on the bus | [`can-bus.md`](can-bus.md) |
| Sleep, LED | [`sleep.md`](sleep.md), [`led.md`](led.md) |
| Running it without a board | [`test/sim/README.md`](test/sim/README.md) |

## USB lines never glued together

Why the USB receive FIFO is read directly: [`bridge.md`](bridge.md#no-command-lost).

## Bit timing

Set by hand in `main/board_can.c`: [`can-bus.md`](can-bus.md#bit-timing).

## Standalone recording

The default at every boot: [`standalone.md`](standalone.md).

## Rollback test image

[`updates.md`](updates.md#rollback-test-image).
