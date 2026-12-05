# MediaNav key on the Waveshare ESP32-S3-RS485-CAN

Firmware that turns the Waveshare ESP32-S3-RS485-CAN board into the MediaNav's USB key (the key itself, its disk, its
values and its probe: `../key/README.md`) on its native USB (USB-C, GPIO19/20). The CAN side of the board is not used:
the bus comes over ESP-NOW as buslink packets, from a WiCAN with the `medianav` setting (the firmware of this
repository serves the key itself and sends none), and the board decodes it with the NAS decoder's meaning.

## Firmware (`main/`)

| File | Role |
|---|---|
| `main/main.c` | NVS initialised (erased when its format changed), then the key (`key_usb_start`) and the link |
| `main/link.{h,c}` | The raw bus from the WiCAN over ESP-NOW: Wi-Fi in station mode without a network, always listening, country France (channels 1 to 13), the WiCAN as the only encrypted peer; the receive callback hands each packet to the key (`key_bus_deliver`); the key's bus task searches the channel through the link's hooks (`bl_scan_t`) and adds its counters (channel, search, the key's MAC) to the probe's |

The Wi-Fi task runs on core 1, TinyUSB on core 0. The project takes the key's component from `../key` and the
buslink and livecore components from `../../firmware/components`.

`key.sh` reads the WiCAN's MAC and the shared secret from `~/.config/voiture-ecu/medianav-link.env` (`WICAN_MAC=aa:bb:cc:dd:ee:ff`, `MEDIANAV_SECRET=<64 hex digits>`, mode
600, outside the repository) and writes them as a header into the build folder; the NAS gives the WiCAN the same
secret with the key's MAC (`MEDIANAV_MAC`, `MEDIANAV_SECRET` in its board settings). The key's MAC shows in
`report.txt`.

```sh
./key.sh build                     # into ~/.cache/voiture-ecu/medianav-key-build
./key.sh -p /dev/ttyACM0 flash     # board in download mode (BOOT held at reset): the native USB is the key
KEY_READ_ONLY=1 ./key.sh build     # key shown write protected: the unit writes nothing, the dashboard has no log
KEY_DEMO=1 ./key.sh build          # values.txt holds the demo drive, not the bus: a key test without the WiCAN
```

The console is on UART0, not wired to the USB-C connector.
