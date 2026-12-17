"""What the recorder wrote about a trip."""

from typing import NamedTuple


class SessionHeader(NamedTuple):
    """The `session` row of a trip database; no end: still being recorded, or cut off."""

    started_utc: str
    ended_utc: str | None
    iface: str | None
    mode: str | None
    vin: str | None
    defs_version: str
