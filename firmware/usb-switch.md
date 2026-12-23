# USB switch of the WiCAN

One USB-C, two chips behind it: the **CH342F** (serial port of the ESP32, with automatic reset) and the ESP32's **native
USB**. `main/board.c` moves a switch (GPIO11) at boot.

```mermaid
stateDiagram-v2
    state "CH342F: rescue window, 3 s" as Rescue
    state "Nothing, 250 ms" as None
    state "Native USB: MediaNav key" as Key
    state "Native USB: bridge" as Bridge
    [*] --> Rescue: power-up
    [*] --> None: software restart
    Rescue --> None: switch moved
    None --> Key: default
    None --> Bridge: laptop asked for it
```

| Step | Why |
|---|---|
| Rescue window | The board can be flashed even if the firmware no longer answers |
| D+ and D- pulled to ground for 250 ms | Otherwise the laptop sees no disconnection and keeps talking to the CH342F |
| D+ pulled up at the end, for the bridge | Otherwise the native USB never appears |
| Switch held across restarts | esptool stays on the same port |
| `GPIO10` held low | The board never puts 5 V on the USB-C |
