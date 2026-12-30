# First installation on the NAS

```mermaid
flowchart LR
    A["1. Dataset<br/>and rights"] --> B["2. Token,<br/>settings"] --> C["3. Sources,<br/>image"] --> D["4. App"] --> E["5. Checks"] --> F["6. Backup"]
```

Only the image needs sudo.

## 1. Dataset and rights

1. `pool.dataset.create`: `apps/dCipher`, `acltype` POSIX, `aclmode` DISCARD.
2. `midclt call -j filesystem.setacl`: `uid` and `gid` 568, ACL copied from another app (`filesystem.getacl`). Before any
   `mkdir`: the new root belongs to root.
3. `mkdir` of `src`, `config`, `data/sessions`.

## 2. Token and settings

- `config/ingest-token`, 32 characters at least, the same as `INGEST_TOKEN` of `keys/board.env`:
  `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`
- `config/board.env`, optional: [settings of the board](../../docs/nas/board-settings.md). Read again when it changes.
- `config/network.env`, the addresses that `compose.yaml` and `deploy.sh` leave out of the repository:

  | Setting | Example |
  |---|---|
  | `NAS_TAILNET_IP` | `100.64.0.10` |
  | `NAS_LAN_IP` | `192.168.1.10` |
  | `LAN` | `192.168.1.0/24` |
  | `PROXY_NETWORK` | `172.16.0.0/24`, docker network of the reverse proxy |
  | `DASHBOARD_NAME` | `dcipher.example.org`, empty without a reverse proxy |

- Then `midclt call -j filesystem.chown` to 568, recursive. **Again after every copy by hand.**

## 3. Sources and image

```sh
rsync -a --delete --chmod=D770,F660 --no-owner --no-group --exclude .git --exclude .venv \
    --exclude '__pycache__' --exclude '*.egg-info' ./ nas:/mnt/apps/dCipher/src/
ssh -t nas sudo docker build -f /mnt/apps/dCipher/src/deploy/nas/Dockerfile -t dcipher:<tag> /mnt/apps/dCipher/src
```

`rsync` ending with code 23 only complains about the date of the root folder.

**New image later**: only if the Dockerfile or the dependencies change. Same command with a new tag, tag changed in
`compose.yaml`, then `make deploy`.

## 4. App

`midclt call app.create`: `custom_app: true`, `app_name: dcipher` in lowercase, content of `compose.yaml` in
`custom_compose_config_string`, its `${...}` replaced by the settings of `network.env`.

## 5. Checks

| Request | Expected |
|---|---|
| `:30131/api/health` from the tailnet | 200 |
| The same from the LAN | 403 |
| Another route without the token | 401 |
| Dashboard, from the tailnet and through the reverse proxy | The page |

## 6. Backup

Daily cloudsync task of `data/`, encrypted. `config/` is not in it: a token can be drawn again, then provisioned on the
board.

## Trips recorded by the laptop

Copied by hand into `data/sessions/`, without the `-wal` and `-shm` files, once these are empty: the dashboard ignores
them. Then the `chown` of step 2.
