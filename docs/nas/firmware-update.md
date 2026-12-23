# Firmware update over the air

The NAS offers an image; only one signed with the key of the running firmware can start.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Board
    participant C as web/reception.py
    participant F as :WatchedFile
    participant P as infrastructure/board/firmware.py

    Board->>C: GET /api/firmware?format=text
    C->>F: current()
    opt file changed
        F->>P: parse_firmware(data)
        P-->>F: FirmwareImage
    end
    F-->>C: FirmwareImage, or the reason of the refusal
    C-->>Board: manifest, 404 if none, 503 if not an ESP32 image
    opt other version, nothing left to send, no capture
        Board->>C: GET /api/firmware/image
        C-->>Board: the image
        Note over Board: size, SHA-256, RSA-3072 signature
        Note over Board: restarts once no capture runs
        Board->>Board: confirmed by the first answer of the NAS, otherwise rolled back
    end
```

| Item | Where |
|---|---|
| Image | `<root>/firmware/dcipher.bin`, put there by `firmware/publish.sh`, read again when it changes |
| On the board | `firmware/main/ota.c`, manifest in `tripota.h` |
| Code | [`infrastructure/board`](classes/infrastructure-board.md), [`web/reception`](classes/web-reception.md) |

```text
dcipher-firmware 1
version auto-27-wican
size 1249280
sha256 <64 lowercase hex>
end
```

| Case | What the board does |
|---|---|
| Version the bootloader rolled back, or image larger than a slot | Not installed |
| Capture, or head unit using the key, during the download | Stops, asks again at the next connection |
| First start | Confirmed by a 200 or 304 that accepts its token (`device`, `config`, archive) |
| Any restart before that, bridge mode included | Previous image back |
| Image waiting when a session opens | Sleep waits, 10 min at most beyond the usual delay (`firmware/sleep.md`) |
| Archive sectors left to send | Same wait, also between two sessions once a known network was found |

Status fields: `ota.pending`, `ota.offered`, `ota.rejected`, `ota.last` (outcome; `install`: an image waits).
