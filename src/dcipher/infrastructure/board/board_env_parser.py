"""The settings file of the board."""

from .board_config_error import BoardConfigError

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
