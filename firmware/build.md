# Firmware: build, sign, flash

ESP-IDF **v6.0.3**. Build folder: `~/.cache/voiture-ecu/firmware-build-wican/`.

```mermaid
sequenceDiagram
    participant L as Laptop
    participant N as NAS
    participant B as Board

    L->>L: idf.sh build, unsigned image
    L->>N: sign.sh: image
    N-->>L: RSA-3072 signature
    L->>L: checked against signing-key.pub.pem
    alt over the air: publish.sh
        L->>N: signed image
        B->>N: next connection: manifest, image
    else over USB: flash.sh
        L->>B: esptool, through the bridge
    end
```

```sh
cd firmware
./idf.sh set-target esp32s3       # once
make -C test/host                 # tests of the plain C
make -C test/sim test coverage    # simulated firmware
./publish.sh                      # build, sign, offer over the air
./publish.sh --previous           # offer the image it replaced
./flash.sh [port]                 # build, sign, flash over USB
```

## Version

`PROJECT_VER` in `CMakeLists.txt`, the only one: raise it before `publish.sh`. The board installs any version other than
its own, older included: after a flash over USB, publish or withdraw the image left on the NAS.

## Signature

| Rule | Why |
|---|---|
| The private key stays on the NAS (`keys/firmware-signing.pem`) | Neither the laptop nor the containers can read it |
| `DCIPHER_SIGNING_KEY` names a copy of the key | To sign without the NAS |
| An image flashed over USB is signed too | Firmware running unsigned refuses every update |
| No secure boot, no eFuse written | A flash over USB accepts any image |

Without the key, no update over the air until a flash over USB with a new one.

## Flash layout

| Partition | Content | Written by `flash.sh` |
|---|---|---|
| `nvs` | [Settings](settings.md), tokens, lists from the NAS | no |
| `ota_0`, `ota_1` | Two application slots of 2 MB | first one |
| `otadata` | Which slot starts | yes |
| `trips` | [Archive](microsd.md) without microSD, 12.5 MB | no |

An archive partition that moved is formatted again at the next boot.

## Configuration

`sdkconfig.defaults` is the only versioned file; `idf.sh` rebuilds `sdkconfig` when it changes. The
[Tailscale components](tunnel.md) and [TinyUSB](components/key/README.md#building) are fetched first, the
[program of the head unit](components/key/README.md#building) is built first, or the build stops.
