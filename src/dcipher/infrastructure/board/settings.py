"""The settings served to the board, read from its environment file."""

import hashlib
import hmac
import os
import re
import threading
from pathlib import Path

from ...domain.board.served import BoardConfig


class BoardConfigError(ValueError):
    """Settings the board must not receive."""


MAX_NETWORKS = 4  # TN_MAX_NETWORKS
NETWORK_KEYS = [("WIFI_SSID", "WIFI_PASS")] + [(f"WIFI_SSID_{n}", f"WIFI_PASS_{n}") for n in range(1, MAX_NETWORKS)]
HOTSPOT_KEYS = ("HOTSPOT_SSID", "HOTSPOT_PASS", "TS_AUTHKEY", "TS_URL")
MEDIANAV_KEYS = ("MEDIANAV_MAC", "MEDIANAV_SECRET")
IGNORED_KEYS = ("INGEST_URL", "INGEST_TOKEN", "BENCH", "SYNC_URL", "SYNC_TOKEN")
KNOWN_KEYS = (
    {k for pair in NETWORK_KEYS for k in pair} | set(HOTSPOT_KEYS) | set(MEDIANAV_KEYS) | set(IGNORED_KEYS) | {"POLL"}
)


class BoardEnvParser:
    """Reads a `KEY=VALUE` file in the same format as the provisioning settings (`firmware/tools/provision.py`).

    The board adds these settings to its provisioned bootstrap at boot, and restarts to apply new ones as soon as it
    gets them, over any network:
    - `WIFI_SSID` / `WIFI_PASS`, `WIFI_SSID_1` to `_3` / `WIFI_PASS_n`: known networks, after the provisioned ones (a
      provisioned name is never replaced, four networks in all);
    - `HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL`: phone hotspot and Tailscale, all four or none;
    - `POLL`: 0 turns polling off; 1 only keeps it on if the provisioning allowed it (the NAS never turns transmission
      on);
    - `MEDIANAV_MAC`, `MEDIANAV_SECRET`: a MediaNav key reached over ESP-NOW, both or none, ignored by the firmware (it
      serves the key itself): the key's station MAC (`aa:bb:cc:dd:ee:ff`) and 32 bytes in hexadecimal, ESP-NOW's
      primary master key then the key's local master key.
    `INGEST_TOKEN` (provisioning only), `INGEST_URL`, `BENCH`, `SYNC_URL` and `SYNC_TOKEN` (read by nothing, still in
    older files) are ignored, so `board.env` can be copied as is. Any other key is refused: a typo does not go
    unnoticed. Error messages name keys, never values: they end up in the NAS logs.
    """

    @staticmethod
    def parse(text: str) -> dict[str, str]:
        """The values by key; comments and blank lines skipped, BoardConfigError on a wrong line."""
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


class BoardConfigWriter:
    """Writes the settings as text (`tcfg_parse`), checked against the limits of the firmware.

    The etag is keyed with `secret`, the ingest token: it shows on the dashboard, a plain hash of the passwords could
    be attacked offline.
    """

    def __init__(self, secret: bytes) -> None:
        self._secret = secret

    def write(self, values: dict[str, str]) -> BoardConfig:
        """The text of these settings. `etag`: hash of the rest, so it is only sent again when it changes."""
        networks = self._networks(values)
        lines = [f"wifi {ssid.hex()} {password.hex()}" for ssid, password in networks]
        lines += [*self._hotspot(values), *self._poll(values), *self._medianav(values)]
        lines.append(f"end {len(networks)}")
        etag = hmac.new(self._secret, "\n".join(lines).encode(), hashlib.sha256).hexdigest()[:16]
        text = "\n".join([TEXT_FORMAT, f"etag {etag}", *lines]) + "\n"
        if len(text.encode()) > MAX_TEXT:
            raise BoardConfigError(f"text form over {MAX_TEXT} bytes")
        return BoardConfig(etag=etag, text=text)

    def _networks(self, values: dict[str, str]) -> list[tuple[bytes, bytes]]:
        networks = []
        for ssid_key, pass_key in NETWORK_KEYS:
            if bool(values.get(ssid_key)) != bool(values.get(pass_key)):
                raise BoardConfigError(f"{ssid_key} and {pass_key} go together")
            if values.get(ssid_key):
                ssid = self._checked(values, ssid_key, 1, SSID_MAX)
                networks.append((ssid, self._checked(values, pass_key, PASS_MIN, PASS_MAX)))
        return networks

    def _hotspot(self, values: dict[str, str]) -> list[str]:
        if not self._all_given(values, HOTSPOT_KEYS):
            return []
        url = self._checked(values, "TS_URL", 8, URL_MAX)
        if not url.startswith(b"http://"):
            raise BoardConfigError("TS_URL: http://<NAS Tailscale IP>:30131")
        ssid = self._checked(values, "HOTSPOT_SSID", 1, SSID_MAX)
        password = self._checked(values, "HOTSPOT_PASS", PASS_MIN, PASS_MAX)
        key = self._checked(values, "TS_AUTHKEY", 1, KEY_MAX)
        return [f"hotspot {ssid.hex()} {password.hex()}", f"tailnet {url.hex()} {key.hex()}"]

    @staticmethod
    def _poll(values: dict[str, str]) -> list[str]:
        poll = values.get("POLL", "")
        if poll not in ("", "0", "1"):
            raise BoardConfigError("POLL: 0 or 1")
        return [f"poll {poll}"] if poll else []

    def _medianav(self, values: dict[str, str]) -> list[str]:
        if not self._all_given(values, MEDIANAV_KEYS):
            return []
        mac, secret = (values[key] for key in MEDIANAV_KEYS)
        if not MAC_FORMAT.fullmatch(mac):
            raise BoardConfigError("MEDIANAV_MAC: aa:bb:cc:dd:ee:ff")
        if not SECRET_FORMAT.fullmatch(secret):
            raise BoardConfigError("MEDIANAV_SECRET: 64 hexadecimal digits")
        return [f"medianav {mac.replace(':', '').lower()} {secret.lower()}"]

    @staticmethod
    def _all_given(values: dict[str, str], keys: tuple[str, ...]) -> bool:
        """True with all of `keys`, False without any; BoardConfigError in between."""
        given = [key for key in keys if values.get(key)]
        if given and len(given) != len(keys):
            raise BoardConfigError(", ".join(keys) + " go together")
        return bool(given)

    @staticmethod
    def _checked(values: dict[str, str], key: str, shortest: int, longest: int) -> bytes:
        raw = values[key].encode()
        if not shortest <= len(raw) <= longest or b"\0" in raw:
            raise BoardConfigError(f"{key}: {shortest} to {longest} bytes")
        return raw


class BoardConfigFile:
    """The settings file, read again when it changes (date or size): no restart needed on the NAS. Shared by the
    server's threads."""

    def __init__(self, path: Path | None, secret: bytes = b"") -> None:
        self._path = path
        self._writer = BoardConfigWriter(secret)
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None
        self._config: BoardConfig | None = None
        self._error = ""

    def current(self) -> tuple[BoardConfig | None, str]:
        """(settings, "") ; (None, "") without a file ; (None, error) if the file is refused."""
        if self._path is None:
            return None, ""
        with self._lock:
            try:
                info = os.stat(self._path)
            except FileNotFoundError:
                self._seen, self._config, self._error = None, None, ""
                return None, ""
            stamp = (info.st_mtime_ns, info.st_size)
            if stamp != self._seen:
                self._seen = stamp
                self._read(self._path)
            return self._config, self._error

    def _read(self, path: Path) -> None:
        self._config, self._error = None, ""
        try:
            self._config = self._writer.write(BoardEnvParser.parse(path.read_text(encoding="utf-8")))
        except BoardConfigError as error:
            self._error = str(error)
        except (OSError, UnicodeDecodeError) as error:
            self._error = type(error).__name__
        if self._error:
            print(f"ingest: board settings refused, the board keeps its own: {self._error}", flush=True)
