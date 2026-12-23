# What runs on the NAS

```mermaid
flowchart LR
    BOARD["«device»<br/>WiCAN"]
    USER["«device»<br/>browser"]
    subgraph NAS["«device» TrueNAS, app dcipher"]
        INGEST["«container» <b>ingest</b><br/>:30131"]
        DASH["«container» <b>dash</b><br/>:30130"]
        CONFIG[("config/")]
        DATA[("data/")]
        INGEST -->|"reads"| CONFIG
        INGEST -->|"writes"| DATA
        DASH -->|"reads"| DATA
    end
    BOARD -->|"Tailscale, token"| INGEST
    USER -->|"LAN, Tailscale<br/>or reverse proxy"| DASH
```

| | `ingest` | `dash` |
|---|---|---|
| Role | Receives the bus, publishes trips, prepares answers | Shows them |
| Reached by | The board, through its tunnel | LAN, Tailscale (ACL), reverse proxy |
| Authentication | Token | None: addresses and names are filtered |
| Disk | Writes to `data/` | Read-only |

Both run without privileges, on a read-only root. The image only holds Python: the code is mounted from `src/`, so
updating it does not rebuild the image.

Every check of a request: [`nas/http-request.md`](../nas/http-request.md). Installing, deploying:
[`deploy/nas/README.md`](../../deploy/nas/README.md).
