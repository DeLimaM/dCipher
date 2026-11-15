# NCM probe for the MediaNav

The Waveshare presents itself as a **USB network card (CDC-NCM)** and records what the host does with it. Question:
does the MediaNav Evolution (Jungo USB stack, `jcdc_ncm` driver seen in the 9.1.3 package) accept a USB network card,
ask for an address, answer over IP?

- **Nothing is changed on the MediaNav**: the probe hands out an address over DHCP (`192.168.77.0/24`, without gateway
  or DNS), answers ARP, then, once the address is given, sends 4 pings and tries a TCP connection on 21, 23, 80, 990,
  5678 and 5679 (FTP, Telnet, HTTP, ActiveSync).
- **No car bus**: the TWAI is not started (TX held recessive), RS485 stays off.
- Each power-up = one session, kept in NVS (namespace `sonde`, last 8). The dCipher firmware's `voiture` namespace and
  the trip log are not touched: same partition table, `app-flash` only.

## Build

TinyUSB comes from the Espressif registry, pinned versions, stored outside Nextcloud in
`~/.cache/voiture-ecu/components/` (`esp_tinyusb` 2.4.0, `tinyusb` 0.21.0~2; links in `VERSIONS.txt` in the same
folder). The `tinyusb` folder must have exactly that name: `esp_tinyusb` looks for it that way when the component
manager is disabled.

```sh
./ncm.sh build                       # build in ~/.cache/voiture-ecu/firmware-build-ncm
make -C test                         # host tests of main/trames.c (gcc, sanitizers, gcov)
```

## Flash, go back to the dCipher firmware

```sh
./ncm.sh -p /dev/ttyACM0 app-flash                 # Waveshare on the laptop's USB
cd ../.. && ./idf.sh -p /dev/ttyACM0 app-flash     # back to the dCipher firmware
```

Under the probe, the native USB is used by TinyUSB: the `/dev/ttyACM0` port disappears. To reflash: **hold BOOT, press
RESET, release BOOT** (ROM download mode), then run the command.

## Bench test (Linux PC), before the car

1. Plug in the Waveshare: a network interface appears (often `enx02dc1f000001`) and NetworkManager takes an address in
   `192.168.77.x` (otherwise: `nmcli device connect enx02dc1f000001`).
2. `curl http://192.168.77.1/`: the current session should show the PC (DHCP, lease, ping, ports).
3. `curl http://192.168.77.1/clear` empties the stored sessions before leaving.

## Test in the car

1. Ignition on, MediaNav on. Plug the Waveshare into the **MediaNav's USB port** (USB-A to USB-C cable).
2. Watch the green LED for 2 minutes, and note what the screen shows ("unsupported device" message?).
3. Unplug, then read it on the PC (bench test, steps 1 and 2): the "MediaNav" session is the previous one.

| Green LED | Step reached |
|---|---|
| off | no host configured the board |
| slow (1 Hz) | configured by the host, nothing received |
| fast (5 Hz) | the host sends frames, no address |
| solid | address assigned |
| solid, brief cut every 2 s | the host answers ping: **IP link over USB established** |

The report's `Verdict` line says the same thing in one sentence. The `NCM init` counter always stays at 0: TinyUSB
0.21's NCM driver does not call `tud_network_init_cb()`. In practice the verdict does not depend on it, the USB,
frame, DHCP and ping steps are counted separately.

Source addresses, UDP ports and DHCP options (name, vendor, parameters) tell about the host's network stack, even
without a lease.
