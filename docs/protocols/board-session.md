# One connection of the board

`link_session` in `firmware/main/auto_net.c`, the same on any network. When it connects:
[`firmware/upload.md`](../../firmware/upload.md).

```mermaid
sequenceDiagram
    participant B as Board
    participant N as ingest
    Note over B: Wi-Fi, then Tailscale
    B->>N: GET /api/health
    N-->>B: time, compression accepted
    B->>N: GET /api/poll, GET /api/config
    N-->>B: 200 if changed, otherwise 304
    B->>N: GET /api/firmware
    N-->>B: manifest, or 404
    alt new settings
        Note over B: restarts to apply them, no upload
    else
        loop sectors left, no capture
            opt every 30 s
                B->>N: POST /api/device, uploading
            end
            B->>N: PUT /api/archive, 128 sectors at most
            alt accepted, or already there
                N-->>B: 200, same hash
                Note over B: marked as sent
            else refused
                N-->>B: 422
                Note over B: nothing marked
            end
        end
        B->>N: POST /api/device
        opt image to install
            B->>N: GET /api/firmware/image
        end
        B->>N: POST /api/device, outcome
    end
```

A sector is marked as sent only if the answer holds its hash and a `next` beyond it. An answer that gets lost costs a
second upload, which the NAS counts as `duplicate`.
