# Tailscale tunnel

The board reaches the NAS by its Tailscale address only, with the MicroLink component. Code: `main/board_tunnel.c`.

```mermaid
sequenceDiagram
    participant B as Board
    participant R as DERP relay
    participant N as NAS
    Note over B: Wi-Fi up, 45 s at most for the tunnel
    B->>R: relay kept in NVS, Paris by default
    R->>N: WireGuard packets
    alt the NAS uses another relay
        Note over B: keeps the NAS's relay in NVS
        B->>R: starts again on it, once
    end
    N-->>B: tunnel up
```

MicroLink sends everything through one relay, which has to be the NAS's. The status gives the one in use (`relay`), a
failure gives both.

## Patched components

`tools/fetch_tailnet.py` downloads pinned versions into `~/.cache/voiture-ecu/third_party/`, checks their hashes and
patches them:

| Patch | Why |
|---|---|
| Relay as a variable, region of each peer exposed | To follow the NAS's relay |
| `wireguard_lwip`: link reported on a real change only, no send without a state | Two tasks shared the state of the link: crash during uploads |

After changing a patch: run it again (`.venv/bin/python firmware/tools/fetch_tailnet.py`), then build.
