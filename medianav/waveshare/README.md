# MediaNav key (Waveshare ESP32-S3-RS485-CAN)

Firmware that turns the Waveshare ESP32-S3-RS485-CAN board into the MediaNav's USB key. On the native USB of the
ESP32-S3 (USB-C, GPIO19/20) it is a mass storage device whose sectors are built on each read: the unit's launcher
finds `ULC2_recovery.exe` (the dashboard, `../src/dash.c`) at its root and starts it, and the dashboard reads
`values.txt`, a record of the values file (`../src/values.h`) that the board writes from the values of the moment.
The CAN side of the board is not used: the bus comes from the WiCAN over ESP-NOW (Firmware below), not decoded yet.

The board serves the demo drive of `../tools/values_file.py`, ten records a second. It also measures what the unit
does with it and shows the result in `report.txt` on the key (see Probe below).

## Key disk (`core/`)

`core/keydisk.c` builds the disk sector by sector, without allocation or I/O, for the board and for the laptop:

| Sectors | Content |
|---|---|
| 0 | MBR: one FAT32 (LBA) partition, 67584 sectors from sector 2048, the layout of `make key` |
| 2048, 2054 | boot sector and its backup: 512-byte sectors, one sector per cluster, 32 reserved sectors, two FATs |
| 2049, 2055 | FSInfo: free clusters counted |
| 2080, 2600 | the two FATs (520 sectors each): root folder, program, record and report chains |
| 3120 | root folder (cluster 2): label `DCIPHER`, `ULC2_recovery.exe` (long name), `values.txt`, `report.txt` |
| 3121 ... | the program, then the two sectors of the record, then the 24 sectors of the report |

The FAT and the folder never change, so the unit's FAT driver may keep them cached: only the record's and the
report's sectors change. The report is placed after the record, so the program and the record keep the sectors
they have on a key from `make key`. The record is taken from the producer when its first sector is read and frozen until the next such read,
so a read cut in pieces never mixes two records. The report (12 KiB of text from a second producer set by
`keydisk_set_report`, spaces without one) is frozen the same way by its first sector.

Writes go to an overlay given by the caller and are read back from it, so the unit's driver sees a consistent file
system for as long as the board stays powered: the dashboard's log, a file it creates. Writes to the record's and
the report's sectors are dropped. Once the overlay is full, a write to a sector it does not hold fails (`KEYDISK_FULL`); on the
board the unit then gets a write fault. A failed write stops dash.exe before it draws or reads anything more (the
`full` case of the VM test), so the board shows the key write protected rather than run with a small overlay. `keydisk_file` reads a file of the root folder as the unit left it, by its
long or short name: what the unit writes back to the board.

`core/record.c` encodes a record (header, one line per value, `END` with the sum, padding) and holds the demo
drive, the same as `values_file.demo`.

## Probe (`core/probe.c`)

What the board sees of the unit, per power-on session, so that a drive is judged from the key afterwards:

- each read of the record: intervals between reads (up to 150, 250, 500, 1000 ms, longer), the longest and when,
  those over 500 ms, records skipped or read twice, and the longest run of reads with no interval over 500 ms;
- USB mount, unmount, suspend and resume, with their times;
- the dashboard's log (`ULC2_recovery.log`) read back from the overlay: lines, `start`, `seq` (and the last seq
  shown), `state` changes, `read:` failures, and its last 160 characters;
- the board's own saves to flash: their count and longest length. A save stalls the key, so an interval over
  500 ms that spans one is counted apart and does not end the run;
- the link with the WiCAN: the key's MAC, its channel and whether it is locked, channels the radio refused, packets, probes and frames received,
  packets and frames lost (those across a save to flash apart), restarts of the WiCAN, the longest gap between two
  packets, packets refused (malformed, out of date, queue full).

The report states the P3 criterion for each session: 600 s of reads with no interval over 500 ms and no `read:`
line in the dashboard's log. Times are counted from the board's power on.

On the board, each power on takes the next session number in NVS (namespace `probe`); the session is saved in a
ring of 8 slots once a minute when something changed, every ten minutes otherwise, and at once on a USB suspend or
unmount. `report.txt` shows the current session, then the stored ones, most recent first. To read it, plug the
board into the laptop and open `report.txt` on the key: that is a new session, the drive is the one after it.

## Firmware (`main/`)

| File | Role |
|---|---|
| `main/main.c` | TinyUSB mass storage callbacks on the key disk; overlay in PSRAM (4096 sectors, 2 MiB), key shown write protected without it; demo record from the board's clock; probe sessions in NVS, USB event callbacks; the disk, the probe and the saves all in the TinyUSB task |
| `main/link.{h,c}` | The raw bus from the WiCAN over ESP-NOW: Wi-Fi in station mode without a network, always listening, country France (channels 1 to 13), the WiCAN as the only encrypted peer; the receive callback queues each packet (PSRAM), a task on core 1 counts it (`buslink.h`: `bl_rx_t`) and searches the channel (`bl_scan_t`); the TinyUSB task takes a copy of the counters for the probe |
| `main/usb_descriptors.c` | Device, configuration (one bulk-only mass storage interface, full speed) and string descriptors |
| `main/tusb_config.h` | TinyUSB configuration: device mode, mass storage only, 4096-byte transfer buffer |

TinyUSB comes from `~/.cache/voiture-ecu/components/tinyusb` (version 0.21.0~2 of the Espressif registry, the
component manager is off). esp_tinyusb is not used: with its mass storage module enabled it defines the same
callbacks. The program on the key is embedded at build time: `DASH_EXE`, by default the MIPS build of
`../` (`make` there first).

The Wi-Fi task runs on core 1, TinyUSB on core 0. `key.sh` reads the WiCAN's MAC and the shared secret from
`~/.config/voiture-ecu/medianav-link.env` (`WICAN_MAC=aa:bb:cc:dd:ee:ff`, `MEDIANAV_SECRET=<64 hex digits>`, mode
600, outside the repository) and writes them as a header into the build folder; the NAS gives the WiCAN the same
secret with the key's MAC (`MEDIANAV_MAC`, `MEDIANAV_SECRET` in its board settings). The key's MAC shows in
`report.txt`.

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
cc -Icore core/keydisk.c core/probe.c core/record.c host/keydisk_host.c -o keydisk_host
./keydisk_host image dash.exe key.img        # the whole disk in a file (fsck.fat, mtools)
./keydisk_host serve dash.exe $XDG_RUNTIME_DIR/key.sock --file ULC2_recovery.log=dash.log
qemu-system-mipsel -M medianav ... \
    -drive if=none,id=key,format=raw,file=nbd+unix:///?socket=$XDG_RUNTIME_DIR/key.sock \
    -device usb-storage,bus=ehci.0,drive=key
```

`serve` is an NBD server (fixed newstyle, simple replies) on a Unix socket: QEMU's `usb-storage` reads the disk
from it, so the virtual unit gets the board's sectors. It prints each sector written, copies the named root files
out of the overlay after each write (`report.txt`: the probe's report, record reads timed by the server's clock),
and its counters when the client leaves. `--read-only` flags the export read
only (QEMU then needs `readonly=on` on the drive). A Unix socket path holds 107 bytes at most.

The board itself goes to the virtual unit with QEMU built with libusb (`../vm/build.sh` does it when
`libusb-1.0-0-dev` is installed) and read-write access to its USB device node (a udev rule for `303a:4002`); it is
full speed, so on the OHCI bus: `-device usb-host,vendorid=0x303a,productid=0x4002,bus=ohci.0`.

Tests: `../tests/test_medianav_keydisk.py` (image against `fsck.fat` and mtools, records against
`values_file.py`, overlay, root files, NBD against `qemu-img` and a minimal client; built with AddressSanitizer)
and `test_dashboard_reads_the_board_record_from_the_built_key_disk` in `../tests/test_medianav_vm.py` (dash.exe
started by the virtual unit's launcher from the served disk, writable and write protected).
