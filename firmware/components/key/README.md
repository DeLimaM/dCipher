# MediaNav key

The board plays the head unit's USB key: a small disk whose sectors are built when they are read. It carries a program
it knows nothing about and the values of the moment: the [contract](../../../contract/README.md) describes how.

```mermaid
flowchart LR
    REC["«component»<br/>recorder of the board"] -->|"packets of raw bus"| BUS["«task» link<br/>key_bus.c, core 1"]
    BUS -->|"record, every 50 ms"| USB["«task» usb<br/>key_usb.c, core 0"]
    USB <-->|"USB mass storage"| UNIT["«device»<br/>MediaNav"]
    UNIT -->|"log of the dashboard"| USB
    USB -->|"counters"| STATUS["Status sent<br/>to the NAS"]
```

| Page | Subject |
|---|---|
| [`disk.md`](disk.md) | What is on the key, what happens to a write |
| [`live-values.md`](live-values.md) | From the raw bus to `values.txt` |
| [`probe.md`](probe.md) | `report.txt`: how the unit reads the key |
| [`laptop.md`](laptop.md) | The same key served to the virtual unit |

| File | Role |
|---|---|
| `core/` | Disk, records, live values, probe: plain C, tested on the laptop |
| `key_usb.c`, `key_bus.c` | The two tasks; memory mostly in PSRAM |
| `usb_descriptors.c`, `tusb_config.h` | One mass storage interface, `303a:4002` |
| `host/` | Programs for the laptop |

The board starts it in `firmware/main/medianav_key.c`. The laptop's [request for the
bridge](../../standalone.md#bridge-or-recorder) arrives here, as a vendor request.

## Building

| Needed first | Why |
|---|---|
| The program of the head unit: the build of dTour, or the one `DASH_EXE` names | Embedded in the firmware as it is ([contract](../../../contract/README.md)): the build stops without it |
| TinyUSB `0.21.0~2`, in `~/.cache/voiture-ecu/components/tinyusb` | The component manager is off; `esp_tinyusb` would define the same functions |

A changed formula in `definitions.yaml` needs a new firmware: the decoding table is built in.
