# Reception API

Service `ingest`, port 30131, HTTP inside the tunnel. Checks before a route: [`http-request.md`](../nas/http-request.md).

```mermaid
flowchart LR
    B["«device»<br/>board"] -->|"PUT archive<br/>POST device"| N["«component»<br/>ingest"]
    N -->|"GET health, poll,<br/>config, firmware"| B
```

| Route | The board sends | It receives |
|---|---|---|
| `GET /api/health` | Nothing, not even the token | `ok`, `build`, `now_ms`, `archive_deflate`, `clock_offset_s` |
| `PUT /api/archive` | Sectors, below | `sha256`, `next`, `stored`, `duplicate`, `gaps` |
| `POST /api/device` | [Status](../nas/device-status.md), 8 KiB at most | `ok`, `wakes_ack` |
| `GET /api/poll` | `format` | [What to ask the car](../nas/board-tables.md) |
| `GET /api/decode` | `format` | [How to decode the MediaNav values](../nas/board-tables.md); the board has its own copy and does not ask |
| `GET /api/config` | `format=text` | [Settings](../nas/board-settings.md) |
| `GET /api/firmware`, `/api/firmware/image` | `format=text` | [Manifest, image](../nas/firmware-update.md) |

`format` is `json` or `text`; the board reads the text.

## Parameters of `PUT /api/archive`

| Parameter | Meaning |
|---|---|
| `card`, `first`, `count` | Archive, first sector, number of sectors (256 at most) |
| `sha256` | Of the raw sectors |
| `enc=deflate` | Optional: the body is one zlib stream |
| `boot`, `uptime_ms` | Optional: used to date the capture |

## Codes

| Code | Meaning |
|---|---|
| 304 | Nothing new (`If-None-Match`) |
| 400, 411, 413 | Bad parameter or body; no length; too large |
| 401, 403, 404, 405 | Token; address; unknown or not published; method |
| 422 | Wrong sector or hash: nothing written |
| 503 | Content the board could not hold |
