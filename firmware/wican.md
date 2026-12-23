# The WiCAN Pro in hand

It takes its power from the **OBD port only** (12 V on pin 16): USB-C carries data.

## Flashing

```mermaid
sequenceDiagram
    participant L as Laptop
    participant B as WiCAN, on 12 V
    Note over B: shows the MediaNav key (303a:4002)
    L->>L: flash.sh: build, signature
    L->>B: usb_bridge.py: request for the bridge
    Note over B: restarts as a bridge (303a:1001)
    B-->>L: /dev/ttyACMn
    L->>B: esptool, at once
    Note over B: restarts, key again
```

```sh
firmware/flash.sh            # asks for the bridge itself
firmware/tools/usb_bridge.py # only asks for the bridge, prints its port
```

- Without root: a udev rule gives the key's node to `plugdev` (`usb_bridge.py --help`).
- More than one key or bridge plugged in: the script refuses to choose.

## Getting it back

| Situation | What to do |
|---|---|
| Firmware answers | `flash.sh` |
| No USB at all | `tools/wican_rescue.py`: unplug the WiCAN from the OBD port, USB-C to the laptop, start the script, plug it back in. It flashes during the [rescue window](usb-switch.md) |
| Rescue fails | Open the case, GPIO0 to ground at power-up on the internal 6-pin header |
| Back to the factory firmware | `esptool -p <port> write-flash 0 ~/.local/share/voiture-ecu/wican-usine/flash-16M.bin` |

## Good to know

| Behaviour | Explanation |
|---|---|
| LED off, the laptop sees nothing | Asleep: USB does not wake it. Unplug it and plug it back into the OBD port, laptop connected |
| Laptop unplugged from the bridge | Records again within 3 s, no need to touch the WiCAN |
| `EBUSY` for a few seconds | ModemManager probes every new serial port |
| `F24` in listen-only | Normal: [status flags](can-bus.md#status-flags-f-command) |
| [OBD chip](obd-chip.md) | Held in reset, without effect on reception |
