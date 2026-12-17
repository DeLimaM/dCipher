"""A frame of a raw log."""

from __future__ import annotations

import re
from dataclasses import dataclass

LINE = re.compile(r"^\((\d+\.\d+)\)\s+(\S+)\s+([0-9A-Fa-f]{3}|[0-9A-Fa-f]{8})#(R\d?|[0-9A-Fa-f]*)\s*$")


@dataclass(frozen=True)
class RawFrame:
    """One CAN frame of a raw log, in the format of `candump -l`, which `canplayer` reads back."""

    ts: float
    iface: str
    can_id: int
    ext: bool
    rtr: bool
    data: bytes

    @classmethod
    def of_line(cls, line: str) -> RawFrame | None:
        """The frame of a candump line; None for empty or unrecognised lines."""
        found = LINE.match(line)
        if found is None:
            return None
        ts, iface, ident, payload = found.groups()
        rtr = payload.upper().startswith("R")
        if not rtr and (len(payload) % 2 or len(payload) > 16):
            return None
        data = b"" if rtr else bytes.fromhex(payload)
        return cls(float(ts), iface, int(ident, 16), len(ident) == 8, rtr, data)

    def to_line(self) -> str:
        """The candump line, newline included."""
        ident = f"{self.can_id:08X}" if self.ext else f"{self.can_id:03X}"
        payload = "R" if self.rtr else self.data.hex().upper()
        return f"({self.ts:.6f}) {self.iface} {ident}#{payload}\n"
