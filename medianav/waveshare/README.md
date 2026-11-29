# MediaNav key (Waveshare ESP32-S3-RS485-CAN)

Firmware that turns the Waveshare ESP32-S3-RS485-CAN board into the MediaNav's USB key. On the native USB of the
ESP32-S3 (USB-C, GPIO19/20) it is a mass storage device whose sectors are built on each read: the unit's launcher
finds `ULC2_recovery.exe` (the dashboard, `../src/dash.c`) at its root and starts it, and the dashboard reads
`values.txt`, a record of the values file (`../src/values.h`) that the board writes from the values of the moment.
The CAN side of the board is not used.

The board serves the demo drive of `../tools/values_file.py`, ten records a second.

## Key disk (`core/`)

`core/keydisk.c` builds the disk sector by sector, without allocation or I/O, for the board and for the laptop:

| Sectors | Content |
|---|---|
| 0 | MBR: one FAT32 (LBA) partition, 67584 sectors from sector 2048, the layout of `make key` |
| 2048, 2054 | boot sector and its backup: 512-byte sectors, one sector per cluster, 32 reserved sectors, two FATs |
| 2049, 2055 | FSInfo: free clusters counted |
| 2080, 2600 | the two FATs (520 sectors each): root folder, program and record chains |
| 3120 | root folder (cluster 2): label `DCIPHER`, `ULC2_recovery.exe` (long name), `values.txt` |
| 3121 ... | the program, then the two sectors of the record |

The FAT and the folder never change, so the unit's FAT driver may keep them cached: only the record's two sectors
change. The record is taken from the producer when its first sector is read and frozen until the next such read,
so a read cut in pieces never mixes two records.

Writes go to an overlay given by the caller and are read back from it, so the unit's driver sees a consistent file
system for as long as the board stays powered: the dashboard's log, a file it creates. Writes to the record's
sectors are dropped. Once the overlay is full, a write to a sector it does not hold fails (`KEYDISK_FULL`); on the
board the unit then gets a write fault. A failed write stops dash.exe before it draws or reads anything more (the
`full` case of the VM test), so the board shows the key write protected rather than run with a small overlay. `keydisk_file` reads a file of the root folder as the unit left it, by its
long or short name: what the unit writes back to the board.

`core/record.c` encodes a record (header, one line per value, `END` with the sum, padding) and holds the demo
drive, the same as `values_file.demo`.

## Firmware (`main/`)

| File | Role |
|---|---|
| `main/main.c` | TinyUSB mass storage callbacks on the key disk; overlay in PSRAM (4096 sectors, 2 MiB), key shown write protected without it; demo record from the board's clock |
| `main/usb_descriptors.c` | Device, configuration (one bulk-only mass storage interface, full speed) and string descriptors |
| `main/tusb_config.h` | TinyUSB configuration: device mode, mass storage only, 4096-byte transfer buffer |

TinyUSB comes from `~/.cache/voiture-ecu/components/tinyusb` (version 0.21.0~2 of the Espressif registry, the
component manager is off). esp_tinyusb is not used: with its mass storage module enabled it defines the same
callbacks. The program on the key is embedded at build time: `DASH_EXE`, by default the MIPS build of
`../` (`make` there first).

```sh
./key.sh build                     # into ~/.cache/voiture-ecu/medianav-key-build
./key.sh -p /dev/ttyACM0 flash     # board in download mode (BOOT held at reset): the native USB is the key
KEY_READ_ONLY=1 ./key.sh build     # key shown write protected: the unit writes nothing, the dashboard has no log
```

Commands the unit sends, all answered by TinyUSB's built-in handlers: INQUIRY, TEST UNIT READY, REQUEST SENSE,
MODE SENSE(6), READ CAPACITY(10), READ(10), WRITE(10). `tud_msc_scsi_cb` accepts SYNCHRONIZE CACHE and refuses the
rest. The console is on UART0, not wired to the USB-C connector.

## On the laptop (`host/keydisk_host.c`)

The same core, for the tests and the virtual unit:

```sh
cc -Icore core/keydisk.c core/record.c host/keydisk_host.c -o keydisk_host
./keydisk_host image dash.exe key.img        # the whole disk in a file (fsck.fat, mtools)
./keydisk_host serve dash.exe $XDG_RUNTIME_DIR/key.sock --file ULC2_recovery.log=dash.log
qemu-system-mipsel -M medianav ... \
    -drive if=none,id=key,format=raw,file=nbd+unix:///?socket=$XDG_RUNTIME_DIR/key.sock \
    -device usb-storage,bus=ehci.0,drive=key
```

`serve` is an NBD server (fixed newstyle, simple replies) on a Unix socket: QEMU's `usb-storage` reads the disk
from it, so the virtual unit gets the board's sectors. It prints each sector written, copies the named root files
out of the overlay after each write, and its counters when the client leaves. `--read-only` flags the export read
only (QEMU then needs `readonly=on` on the drive). A Unix socket path holds 107 bytes at most.

The board itself goes to the virtual unit with QEMU built with libusb (`../vm/build.sh` does it when
`libusb-1.0-0-dev` is installed) and read-write access to its USB device node (a udev rule for `303a:4002`); it is
full speed, so on the OHCI bus: `-device usb-host,vendorid=0x303a,productid=0x4002,bus=ohci.0`.

Tests: `../tests/test_medianav_keydisk.py` (image against `fsck.fat` and mtools, records against
`values_file.py`, overlay, root files, NBD against `qemu-img` and a minimal client; built with AddressSanitizer)
and `test_dashboard_reads_the_board_record_from_the_built_key_disk` in `../tests/test_medianav_vm.py` (dash.exe
started by the virtual unit's launcher from the served disk, writable and write protected).
