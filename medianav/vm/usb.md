# USB key of the virtual unit

```mermaid
stateDiagram-v2
    state "No key" as None
    state "\MD mounted" as Mounted
    state "Dashboard running" as Running
    [*] --> None
    None --> Mounted: device_add
    Mounted --> Running: launcher starts ULC2_recovery.exe
    Running --> None: device_del, the program quits
```

At start, or on the monitor while the unit runs:

```sh
-drive if=none,id=key,format=raw,file=key.img -device usb-storage,bus=ehci.0,drive=key

(qemu) drive_add 0 if=none,id=key,format=raw,file=key.img
(qemu) device_add usb-storage,bus=ehci.0,drive=key
```

| Key | How |
|---|---|
| Files | An image, with the content of `make key` |
| The board's, without a board | [`key/laptop.md`](../key/laptop.md) |
| The real board | [`key/laptop.md`](../key/laptop.md#the-real-board-in-the-virtual-unit), on `ohci.0` |

- The USB drivers of the unit start only if the audio has started and both controllers (EHCI, OHCI) are there.
- `qemu-usb-storage-log-control.patch` logs the unusual requests the unit sends to a key.
- The unit's other USB port, where it is itself a device, is not modelled.
