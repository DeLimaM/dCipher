"""The settings served to the board, read from its environment file."""

import hashlib
import hmac
import logging
import re
from pathlib import Path

from ...domain.board.served import BoardConfig
from ..files import WatchedFile

log = logging.getLogger("ingest")


class BoardConfigError(ValueError):
    """Settings the board must not receive."""


MAX_NETWORKS = 4  # TN_MAX_NETWORKS
NETWORK_KEYS = [("WIFI_SSID", "WIFI_PASS")] + [(f"WIFI_SSID_{n}", f"WIFI_PASS_{n}") for n in range(1, MAX_NETWORKS)]
HOTSPOT_KEYS = ("HOTSPOT_SSID", "HOTSPOT_PASS", "TS_AUTHKEY", "TS_URL")
MEDIANAV_KEYS = ("MEDIANAV_MAC", "MEDIANAV_SECRET")
IGNORED_KEYS = ("INGEST_URL", "INGEST_TOKEN", "BENCH", "SYNC_URL", "SYNC_TOKEN")
SWITCH_KEYS = {"POLL": "poll", "STOPSTART": "stopstart"}  # what the board transmits, and its name in the text form
KNOWN_KEYS = (
    {k for pair in NETWORK_KEYS for k in pair}
    | set(HOTSPOT_KEYS)
    | set(MEDIANAV_KEYS)
    | set(IGNORED_KEYS)
    | set(SWITCH_KEYS)
)


def parse_board_env(text: str) -> dict[str, str]:
    """Reads a `KEY=VALUE` file in the same format as the provisioning settings (`firmware/tools/provision.py`).

    The board adds these settings to its provisioned bootstrap at boot, and restarts to apply new ones as soon as it
    gets them, over any network:
    - `WIFI_SSID` / `WIFI_PASS`, `WIFI_SSID_1` to `_3` / `WIFI_PASS_n`: known networks, after the provisioned ones (a
      provisioned name is never replaced, four networks in all);
    - `HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL`: phone hotspot and Tailscale, all four or none;
    - `POLL`: 0 turns polling off; 1 only keeps it on if the provisioning allowed it (the NAS never turns transmission
      on);
    - `STOPSTART`: 0 leaves Stop & Start as the car sets it; 1 changes nothing, the board turns it off by itself as long
      as polling is on;
    - `MEDIANAV_MAC`, `MEDIANAV_SECRET`: a MediaNav key reached over ESP-NOW, both or none, ignored by the firmware (it
      serves the key itself): the key's station MAC (`aa:bb:cc:dd:ee:ff`) and 32 bytes in hexadecimal, ESP-NOW's
      primary master key then the key's local master key.
    `INGEST_TOKEN` (provisioning only), `INGEST_URL`, `BENCH`, `SYNC_URL` and `SYNC_TOKEN` (read by nothing, still in
    older files) are ignored, so `board.env` can be copied as is. Any other key is refused: a typo does not go
    unnoticed. Error messages name keys, never values: they end up in the NAS logs.
    """
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep:
            raise BoardConfigError(f"line {number}: KEY=VALUE expected")
        if key not in KNOWN_KEYS:
            raise BoardConfigError(f"line {number}: unknown key {key!r}")
        if key in values:
            raise BoardConfigError(f"{key} given twice")
        values[key] = value.strip()
    return values


TEXT_FORMAT = "dcipher-config 1"
# Limits of the firmware (`tripconf.h`): a text the board would refuse is never served.
MAX_TEXT = 2048  # TCFG_MAX_TEXT
SSID_MAX = 32
PASS_MIN, PASS_MAX = 8, 64
URL_MAX = 95
KEY_MAX = 127
MAC_FORMAT = re.compile(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}")
SECRET_FORMAT = re.compile(r"[0-9a-fA-F]{64}")


def write_board_config(values: dict[str, str], secret: bytes) -> BoardConfig:
    """The settings as text (`tcfg_parse`), checked against the limits of the firmware.

    `etag`: hash of the text, so it is only sent again when it changes. Keyed with `secret`, the ingest token: it shows
    on the dashboard, a plain hash of the passwords could be attacked offline.
    """
    networks = _networks(values)
    lines = [f"wifi {ssid.hex()} {password.hex()}" for ssid, password in networks]
    lines += [*_hotspot(values), *_switches(values), *_medianav(values)]
    lines.append(f"end {len(networks)}")
    etag = hmac.new(secret, "\n".join(lines).encode(), hashlib.sha256).hexdigest()[:16]
    text = "\n".join([TEXT_FORMAT, f"etag {etag}", *lines]) + "\n"
    if len(text.encode()) > MAX_TEXT:
        raise BoardConfigError(f"text form over {MAX_TEXT} bytes")
    return BoardConfig(etag=etag, text=text)


def _networks(values: dict[str, str]) -> list[tuple[bytes, bytes]]:
    networks = []
    for ssid_key, pass_key in NETWORK_KEYS:
        if bool(values.get(ssid_key)) != bool(values.get(pass_key)):
            raise BoardConfigError(f"{ssid_key} and {pass_key} go together")
        if values.get(ssid_key):
            ssid = _checked(values, ssid_key, 1, SSID_MAX)
            networks.append((ssid, _checked(values, pass_key, PASS_MIN, PASS_MAX)))
    return networks


def _hotspot(values: dict[str, str]) -> list[str]:
    if not _all_given(values, HOTSPOT_KEYS):
        return []
    url = _checked(values, "TS_URL", 8, URL_MAX)
    if not url.startswith(b"http://"):
        raise BoardConfigError("TS_URL: http://<NAS Tailscale IP>:30131")
    ssid = _checked(values, "HOTSPOT_SSID", 1, SSID_MAX)
    password = _checked(values, "HOTSPOT_PASS", PASS_MIN, PASS_MAX)
    key = _checked(values, "TS_AUTHKEY", 1, KEY_MAX)
    return [f"hotspot {ssid.hex()} {password.hex()}", f"tailnet {url.hex()} {key.hex()}"]


def _switches(values: dict[str, str]) -> list[str]:
    lines = []
    for key, name in SWITCH_KEYS.items():
        value = values.get(key, "")
        if value not in ("", "0", "1"):
            raise BoardConfigError(f"{key}: 0 or 1")
        if value:
            lines.append(f"{name} {value}")
    return lines


def _medianav(values: dict[str, str]) -> list[str]:
    if not _all_given(values, MEDIANAV_KEYS):
        return []
    mac, secret = (values[key] for key in MEDIANAV_KEYS)
    if not MAC_FORMAT.fullmatch(mac):
        raise BoardConfigError("MEDIANAV_MAC: aa:bb:cc:dd:ee:ff")
    if not SECRET_FORMAT.fullmatch(secret):
        raise BoardConfigError("MEDIANAV_SECRET: 64 hexadecimal digits")
    return [f"medianav {mac.replace(':', '').lower()} {secret.lower()}"]


def _all_given(values: dict[str, str], keys: tuple[str, ...]) -> bool:
    """True with all of `keys`, False without any; BoardConfigError in between."""
    given = [key for key in keys if values.get(key)]
    if given and len(given) != len(keys):
        raise BoardConfigError(", ".join(keys) + " go together")
    return bool(given)


def _checked(values: dict[str, str], key: str, shortest: int, longest: int) -> bytes:
    raw = values[key].encode()
    if not shortest <= len(raw) <= longest or b"\0" in raw:
        raise BoardConfigError(f"{key}: {shortest} to {longest} bytes")
    return raw


class BoardConfigFile:
    """The settings file: no restart needed on the NAS to change them."""

    def __init__(self, path: Path | None, secret: bytes = b"") -> None:
        self._secret = secret
        self.path = path
        self._file = None if path is None else WatchedFile(path, self._parse, _log_refusal)

    def current(self) -> tuple[BoardConfig | None, str]:
        """(settings, "") ; (None, "") without a file ; (None, error) if the file is refused."""
        return (None, "") if self._file is None else self._file.current()

    def _parse(self, content: bytes) -> BoardConfig:
        return write_board_config(parse_board_env(content.decode()), self._secret)


def _log_refusal(error: str) -> None:
    log.warning("board settings refused, the board keeps its own: %s", error)
