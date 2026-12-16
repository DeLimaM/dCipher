"""The settings in the form the board reads."""

import hashlib
import hmac
import re

from ...domain.board.board_config import BoardConfig
from .board_config_error import BoardConfigError
from .board_env_parser import HOTSPOT_KEYS, MEDIANAV_KEYS, NETWORK_KEYS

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
