# The key on the laptop

`host/keydisk_host.c` serves the same sectors over the network, to QEMU's USB key.

```mermaid
sequenceDiagram
    participant V as Virtual unit
    participant Q as QEMU, usb-storage
    participant H as keydisk_host serve
    V->>Q: reads values.txt
    Q->>H: NBD read, Unix socket
    H-->>Q: sectors built by keydisk.c
    Q-->>V: record
    V->>Q: writes its log
    Q->>H: NBD write
    Note over H: copies the file out (--file)
```

```sh
cc -Icore core/keydisk.c core/probe.c core/record.c host/keydisk_host.c -o keydisk_host
./keydisk_host image dash.exe key.img        # the whole disk in a file
./keydisk_host serve dash.exe $XDG_RUNTIME_DIR/key.sock --file ULC2_recovery.log=dash.log
```

Options for the virtual unit, a QEMU machine that comes with dTour:

```sh
-drive if=none,id=key,format=raw,file=nbd+unix:///?socket=$XDG_RUNTIME_DIR/key.sock \
-device usb-storage,bus=ehci.0,drive=key
```

`--read-only` serves a protected key; QEMU then needs `readonly=on`. A socket path holds 107 bytes at most.

## The real board in the virtual unit

With QEMU built with libusb and a udev rule for `303a:4002`:

```sh
-device usb-host,vendorid=0x303a,productid=0x4002,bus=ohci.0
```
