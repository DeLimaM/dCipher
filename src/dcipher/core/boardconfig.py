"""The board's settings that may change without flashing, served by the NAS (`GET /api/config?format=text`).

Source: a `KEY=VALUE` file in the same format as the laptop's `board.env` (`firmware/tools/provision.py`), kept with
the NAS secrets, outside git. The board adds these settings to its provisioned bootstrap at boot, and restarts to apply
new ones as soon as it gets them, over any network:
- `WIFI_SSID` / `WIFI_PASS`, `WIFI_SSID_1` to `_3` / `WIFI_PASS_n`: known networks, after the provisioned ones (a
  provisioned name is never replaced, four networks in all);
- `HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL`: phone hotspot and Tailscale, all four or none;
- `POLL`: 0 turns polling off; 1 only keeps it on if the provisioning allowed it (the NAS never turns transmission on);
- `MEDIANAV_MAC`, `MEDIANAV_SECRET`: the MediaNav key the board sends the raw bus to over ESP-NOW, both or none: the
  key's station MAC (`aa:bb:cc:dd:ee:ff`) and 32 bytes in hexadecimal, ESP-NOW's primary master key then the key's
  local master key (the same secret is built into the key, `medianav/waveshare/key.sh`).
`INGEST_TOKEN` (provisioning only), `INGEST_URL` and `BENCH` (no longer read by anything, still in older files),
`SYNC_URL` and `SYNC_TOKEN` (laptop only) are ignored, so
`board.env` can be copied as is. Any other key is refused: a typo does not go unnoticed. The limits match the
firmware's (`tripconf.h`): a text the board would refuse is never served.

Error messages name keys, never values: they end up in the NAS logs. The etag is keyed with the ingest token: it shows
on the dashboard, a plain hash of the passwords could be attacked offline.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

TEXT_FORMAT = "dcipher-config 1"
MAX_TEXT = 2048  # TCFG_MAX_TEXT
MAX_NETWORKS = 4  # TN_MAX_NETWORKS
SSID_MAX = 32
PASS_MIN, PASS_MAX = 8, 64
URL_MAX = 95
KEY_MAX = 127
NETWORK_KEYS = [("WIFI_SSID", "WIFI_PASS")] + [(f"WIFI_SSID_{n}", f"WIFI_PASS_{n}") for n in range(1, MAX_NETWORKS)]
HOTSPOT_KEYS = ("HOTSPOT_SSID", "HOTSPOT_PASS", "TS_AUTHKEY", "TS_URL")
MEDIANAV_KEYS = ("MEDIANAV_MAC", "MEDIANAV_SECRET")
MAC_FORMAT = re.compile(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}")
SECRET_FORMAT = re.compile(r"[0-9a-fA-F]{64}")
IGNORED_KEYS = ("INGEST_URL", "INGEST_TOKEN", "BENCH", "SYNC_URL", "SYNC_TOKEN")
KNOWN_KEYS = (
    {k for pair in NETWORK_KEYS for k in pair} | set(HOTSPOT_KEYS) | set(MEDIANAV_KEYS) | set(IGNORED_KEYS) | {"POLL"}
)


class BoardConfigError(ValueError):
    """Settings the board must not receive."""


@dataclass(frozen=True)
class BoardConfig:
    """Settings text served to the board and its etag."""

    etag: str
    text: str


def parse_env(text: str) -> dict[str, str]:
    """KEY=value lines of a board.env file; comments and blank lines skipped, BoardConfigError otherwise."""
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


def _bytes(values: dict[str, str], key: str, lo: int, hi: int) -> bytes:
    raw = values[key].encode()
    if not lo <= len(raw) <= hi or b"\0" in raw:
        raise BoardConfigError(f"{key}: {lo} to {hi} bytes")
    return raw


def _networks(values: dict[str, str]) -> list[tuple[bytes, bytes]]:
    networks = []
    for ssid_key, pass_key in NETWORK_KEYS:
        if bool(values.get(ssid_key)) != bool(values.get(pass_key)):
            raise BoardConfigError(f"{ssid_key} and {pass_key} go together")
        if values.get(ssid_key):
            networks.append((_bytes(values, ssid_key, 1, SSID_MAX), _bytes(values, pass_key, PASS_MIN, PASS_MAX)))
    return networks


def _hotspot(values: dict[str, str]) -> tuple[bytes, bytes, bytes, bytes] | None:
    given = [k for k in HOTSPOT_KEYS if values.get(k)]
    if not given:
        return None
    if len(given) != len(HOTSPOT_KEYS):
        raise BoardConfigError(", ".join(HOTSPOT_KEYS) + " go together")
    url = _bytes(values, "TS_URL", 8, URL_MAX)
    if not url.startswith(b"http://"):
        raise BoardConfigError("TS_URL: http://<NAS Tailscale IP>:30131")
    return (
        _bytes(values, "HOTSPOT_SSID", 1, SSID_MAX),
        _bytes(values, "HOTSPOT_PASS", PASS_MIN, PASS_MAX),
        url,
        _bytes(values, "TS_AUTHKEY", 1, KEY_MAX),
    )


def _medianav(values: dict[str, str]) -> str | None:
    """The `medianav` line, or None without a key."""
    given = [k for k in MEDIANAV_KEYS if values.get(k)]
    if not given:
        return None
    if len(given) != len(MEDIANAV_KEYS):
        raise BoardConfigError(", ".join(MEDIANAV_KEYS) + " go together")
    if not MAC_FORMAT.fullmatch(values["MEDIANAV_MAC"]):
        raise BoardConfigError("MEDIANAV_MAC: aa:bb:cc:dd:ee:ff")
    if not SECRET_FORMAT.fullmatch(values["MEDIANAV_SECRET"]):
        raise BoardConfigError("MEDIANAV_SECRET: 64 hexadecimal digits")
    return f"medianav {values['MEDIANAV_MAC'].replace(':', '').lower()} {values['MEDIANAV_SECRET'].lower()}"


def board_config(values: dict[str, str], secret: bytes) -> BoardConfig:
    """Text read by the board (`tcfg_parse`). `etag`: keyed hash of the rest, so it is only sent again when it
    changes."""
    networks = _networks(values)
    lines = [f"wifi {ssid.hex()} {password.hex()}" for ssid, password in networks]
    hotspot = _hotspot(values)
    if hotspot is not None:
        ssid, password, url, key = hotspot
        lines += [f"hotspot {ssid.hex()} {password.hex()}", f"tailnet {url.hex()} {key.hex()}"]
    poll = values.get("POLL", "")
    if poll not in ("", "0", "1"):
        raise BoardConfigError("POLL: 0 or 1")
    if poll:
        lines.append(f"poll {poll}")
    if (medianav := _medianav(values)) is not None:
        lines.append(medianav)
    lines.append(f"end {len(networks)}")
    etag = hmac.new(secret, "\n".join(lines).encode(), hashlib.sha256).hexdigest()[:16]
    text = "\n".join([TEXT_FORMAT, f"etag {etag}", *lines]) + "\n"
    if len(text.encode()) > MAX_TEXT:
        raise BoardConfigError(f"text form over {MAX_TEXT} bytes")
    return BoardConfig(etag=etag, text=text)


class BoardConfigFile:
    """The settings file, read again when it changes (date or size): no restart needed on the NAS. Shared by the
    server's threads."""

    def __init__(self, path: Path | None, secret: bytes = b"") -> None:
        self.path = path
        self._secret = secret
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None
        self._config: BoardConfig | None = None
        self._error = ""

    def current(self) -> tuple[BoardConfig | None, str]:
        """(settings, "") ; (None, "") without a file ; (None, error) if the file is refused."""
        if self.path is None:
            return None, ""
        with self._lock:
            return self._read(self.path)

    def _read(self, path: Path) -> tuple[BoardConfig | None, str]:
        try:
            info = os.stat(path)
        except FileNotFoundError:
            self._seen, self._config, self._error = None, None, ""
            return None, ""
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp != self._seen:
            self._seen = stamp
            try:
                self._config, self._error = board_config(parse_env(path.read_text(encoding="utf-8")), self._secret), ""
            except (BoardConfigError, OSError, UnicodeDecodeError) as exc:
                self._config, self._error = None, str(exc) if isinstance(exc, BoardConfigError) else type(exc).__name__
                print(f"ingest: board settings refused, the board keeps its own: {self._error}", flush=True)
        return self._config, self._error
