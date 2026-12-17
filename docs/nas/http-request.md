# A request on the NAS

Both services share `web/http`. Every check refuses with an `HttpError`, sent as `{"error": "…"}`.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Client
    participant H as :ServiceHandler
    participant A as :Access
    participant R as :Router
    participant W as :ResponseWriter

    Client->>H: GET /api/…
    H->>A: client_allowed(address)
    H->>A: host_allowed(host)
    H->>R: check_method(method)
    H->>R: find(method, path)
    R-->>H: Route
    H->>A: scopes(authorization)
    A-->>H: scopes of the token
    Note right of H: calls the handler of the route, a controller
    H->>W: write(handler, request, response)
    W-->>Client: 200, or 304 if the ETag is the same
```

| Order | Check | Refusal | `dash` :30130 | `ingest` :30131 |
|---|---|---|---|---|
| 1 | Client address | 403 | `--allow-from`: tailnet, LAN, NAS, reverse proxy | `--allow-from`: tailnet, NAS |
| 2 | `Host` header, against DNS rebinding | 403 | `--allowed-host` | no |
| 3 | Method | 405 | `GET` only: no path to the bus | `GET`, `PUT`, `POST` |
| 4 | Route | 404 | yes | yes |
| 5 | Token | 401 | none | the board's, except `GET /api/health` |

| Response | Compression | Kept in memory |
|---|---|---|
| Interface files, finished or incomplete trips, All trips | gzip level 6 | yes, 128 MB at most |
| Trip list, board status | gzip level 1 | no, computed again |

Refusals are logged, a token never. Classes: [`web/http`](classes/web-http.md).
