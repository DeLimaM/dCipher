"""A sector of the archive."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Sector:
    """One sector of the board's archive, header checked."""

    seq: int
    session: int
    flags: int
    payload: bytes
