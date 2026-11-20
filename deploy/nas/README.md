# Deployment on the NAS: trip reception and dashboard

TrueNAS Custom App `dcipher` (`compose.yaml`): two containers, `ingest` (reception from the board and laptop sync)
and `dash` (dashboard). Diagram of the containers and mounts:
[`docs/architecture.md`](../../docs/architecture.md#3-deployment-on-the-nas).

## Where the data lives

Dataset **`apps/dCipher`** (SSD, lz4): small SQLite files read often. Volume per hour of driving, whole bus (laptop
trips or trips derived from the board's archive): ~230 to 320 MB (mostly the `.log`), plus the archive itself
(~45 MB), about three times less on disk with lz4. Renaming the dataset requires `force: true` in
`pool.dataset.rename`: check shares, tasks and apps first.

```
/mnt/apps/dCipher/
├── src/               copy of the repository: the code that runs (no .venv nor .git)
├── config/
│   ├── ingest-token   token shared with the board (32 characters at least)
│   └── board.env      board settings served at /api/config (optional, `docs/protocols.md`): secrets, mode 600
└── data/              only what cannot be replaced: to back up
    ├── sessions/      <id>.bin (received from the board), <id>.log, <id>.sqlite; also the laptop's trips
    ├── rejected/      unreadable received files, kept
    ├── captures/      filtered captures (PUT /api/trip), kept without producing a trip; the board sends none
    ├── archive/       whole bus sent by the board, created on the first upload (`firmware/microsd.md`)
    ├── bus/           splitting of the archive into trips (`--trips-from archive`, `docs/sync.md`)
    ├── index/         one SHA-256 hash per received file (resends without duplicates)
    └── status/        device.json (last status sent by the board), boots.jsonl (one line per board boot, reason
                       included), clock.json (minute counter calibration)
```

Permissions: owner `apps` (568) 770, named ACL entry `truenas_admin` rwx, inherited. The dashboard mounts
`data/sessions` and `data/status` **read-only**; only `ingest` writes to `data/`, `dash` writes nowhere (read-only file
system, `/tmp` in memory).

## Network

| Service | Listens on | Who reaches it |
|---|---|---|
| `dash` (dashboard) | `0.0.0.0:30130`; `--allowed-host` only accepts the addresses and names listed in `compose.yaml` | through the NAS's Tailscale IP (filtered by ACLs) and its local IP (LAN, no filter nor authentication) |
| `ingest` (reception and sync) | `0.0.0.0:30131`, token | the board, from a known Wi-Fi or over the tailnet; the laptop through the NAS's Tailscale IP (`dcipher sync`) |

Host network, like radarr/sonarr. Listens on every interface: startup does not depend on Tailscale. Served **from the
NAS, on its Tailscale address** (no dedicated tailnet node or feature). No tailnet name (`*.ts.net`) in
`--allowed-host`. No authentication: nginx (reverse proxy) and Tailscale ACLs restrict access. Behind nginx, the
domain name must be in `--allowed-host`, otherwise the dashboard refuses the request (403).

## Installation (in order)

1. Dataset and permissions, **without sudo**, in this order: `pool.dataset.create` (`acltype` POSIX, `aclmode`
   DISCARD); `midclt call -j filesystem.setacl` with `uid`/`gid` 568 and the ACL of an existing app dataset
   (`filesystem.getacl`), **before** the `mkdir` because the new root belongs to root; `mkdir` of `src`, `config`,
   `data/sessions`. Job option: `-j`, not `-job`.
2. Token in `config/ingest-token`, copied into `~/.config/voiture-ecu/board.env` (laptop, mode 600), then a recursive
   `midclt call -j filesystem.chown` to 568: without it, the file belongs to `truenas_admin` and the containers (568)
   cannot read it. **Redo after every `rsync`** to the dataset. Same for `config/board.env` (board settings,
   optional): copied from the laptop's `board.env`, the NAS ignores `INGEST_URL`, `INGEST_TOKEN`, `BENCH` and `SYNC_URL`. Read
   again when it changes, no redeploy needed; the board restarts to apply it on its next connection over a known Wi-Fi
   (over the phone hotspot: at its next boot).
3. Sources (without sudo), then the image (**sudo, run by hand**). `rsync` exit code 23 on the root folder's date: no
   consequence, the user does not own it. Sources are 660 and `COPY` keeps those permissions: the Dockerfile's
   `chmod -R a+rX /app` is required (without it: `Permission denied` on `/app/definitions.yaml`, containers stopped
   immediately, app `STOPPED`).
   ```sh
   rsync -a --delete --chmod=D770,F660 --no-owner --no-group --exclude .git --exclude .venv --exclude '__pycache__' --exclude '*.egg-info' ./ nas:/mnt/apps/dCipher/src/   # from the repository root
   ssh -t nas sudo docker build -f /mnt/apps/dCipher/src/deploy/nas/Dockerfile -t dcipher:<tag> /mnt/apps/dCipher/src
   ```
4. Application: `midclt call app.create` with `custom_app: true`, `app_name: dcipher` (TrueNAS and Docker refuse
   uppercase) and the content of `compose.yaml` (`custom_compose_config_string`). `pull_policy: never`: the image is
   local.
5. Laptop trips: `dcipher sync` (`docs/sync.md`), correct owner and permissions without `chown`. By hand, without the
   `-wal`/`-shm` files (the dashboard opens with `immutable` on the read-only mount and would ignore a WAL: check they
   are empty first):
   `rsync -a --chmod=D770,F660 --no-owner --no-group --exclude '*-wal' --exclude '*-shm' ~/.local/share/voiture-ecu/sessions/ nas:/mnt/apps/dCipher/data/sessions/`,
   then the `chown` from step 2.
6. Checks: `curl http://<NAS local IP>:30131/api/health` from the LAN (200; 401 without a token on the other routes),
   the dashboard from the tailnet.
7. Backup: cloudsync task of `data/` to the remote storage, encrypted, daily. The token (`config/`) is not backed up:
   it can be regenerated, then set on the board again.

**Updating the code, without sudo**: the code and `definitions.yaml` are read from `/mnt/apps/dCipher/src`, mounted
read-only (`PYTHONPATH=/src/src`); the containers run `python -m dcipher.cli`, the image only provides Python.
`make deploy` (`deploy/nas/deploy.sh`) does it all: `make check`, copy of the running code to `src.prev`, the `rsync`
from step 3, the build identifier (`git describe`) into `src/BUILD`, the `chown` from step 2, `app.redeploy`, then waits
until `/api/health` of both services reports that build. If they do not within 60 s, `src.prev` is put back and
redeployed. `make deploy-rollback` does the same by hand.

**New image, sudo**: only if the Dockerfile or the dependencies change (`pyproject.toml`). Step 3, then change the tag
in `compose.yaml` and `app.update`. The tag does not change as long as the image does not, even if the code or the
definitions evolve.
