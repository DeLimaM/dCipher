# Who reaches what

```mermaid
flowchart LR
    BOARD["«device»<br/>board"] -->|"Tailscale"| INGEST["«container»<br/>ingest :30131"]
    LAN["«device»<br/>LAN"] --> DASH["«container»<br/>dash :30130"]
    TAIL["«device»<br/>tailnet"] -->|"ACL"| DASH
    WEB["«device»<br/>domain name"] --> NGINX["«container»<br/>reverse proxy"] --> DASH
```

| Service | Clients (`--allow-from`) | Names (`--allowed-host`) | Token |
|---|---|---|---|
| `dash` | Tailnet, LAN, NAS, network of the reverse proxy | Those of `config/network.env` | No |
| `ingest` | Tailnet, NAS; never the LAN | - | The board's |

Both listen on every interface, on the host's network: they start even if Tailscale is down. No name in `*.ts.net`.

## 403 through the reverse proxy

`dash: client … refused` in the log: Docker gave the proxy another network. Find it on the NAS while the page loads, then
change `PROXY_NETWORK` in `config/network.env`:

```sh
ss -tn '( sport = :30130 )'
```

## Rights

| What | Setting |
|---|---|
| Containers | User 568 (`apps`), no capability, read-only root, no new privileges |
| `data/` | Written by `ingest`, read by `dash` (sessions and statuses only) |
| Dataset | Owner 568, mode 770, ACL entry for `truenas_admin` |
| `keys/` | Mode 700, `truenas_admin` only, never mounted |

A file copied by hand belongs to `truenas_admin`: without the `chown` of [`install.md`](install.md), the containers
cannot read it.
