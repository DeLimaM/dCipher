# Deployment on the NAS

TrueNAS Custom App `dcipher` (`compose.yaml`): `ingest` receives the board, `dash` shows the trips. What each one is:
[`docs/architecture/nas.md`](../../docs/architecture/nas.md).

```sh
make deploy             # from the repository root, without sudo
make deploy-rollback    # back to the previous code
```

```mermaid
sequenceDiagram
    participant L as deploy.sh
    participant N as NAS
    participant S as ingest and dash
    L->>L: make check
    L->>N: src copied to src.prev
    L->>N: rsync, build identifier, owner 568
    alt compose.yaml changed
        L->>N: app.update
    else
        L->>N: app.redeploy
    end
    N->>S: restart
    loop 90 s at most
        L->>S: /api/health, also through the reverse proxy
        S-->>L: build
    end
    opt not the build just sent
        L->>N: src.prev and its compose.yaml put back
    end
```

`definitions.yaml` travels with the code. The dashboard then prepares its answers again.

| Page | For |
|---|---|
| [`install.md`](install.md) | First installation, new image |
| [`access.md`](access.md) | Who reaches which service, 403 errors, file rights |
| [`docs/architecture/storage.md`](../../docs/architecture/storage.md#on-the-nas) | Folders of the NAS |

| Variable | Effect |
|---|---|
| `DCIPHER_SSH`, `DCIPHER_NAS_IP` | Another ssh host, another address for the checks |
| `DCIPHER_PUBLIC_URL` | Dashboard behind the reverse proxy; empty: not checked |
