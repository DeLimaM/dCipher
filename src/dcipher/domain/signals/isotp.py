"""Passive ISO-TP reassembly from raw CAN frames.

Used to decode what goes over the bus (live or from a `candump`
capture), regardless of who sent the request. Never transmits anything:
flow control is sent by the kernel ISO-TP socket on the poller side.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field


@dataclass
class PartialMessage:
    """An ISO-TP message whose last frames have not arrived yet."""

    total: int  # bytes of the whole message
    next_sequence: int  # number expected in the next frame
    content: bytearray = field(default_factory=bytearray)


class PassiveIsoTp:
    """ISO-TP messages rebuilt from frames seen on the bus, without ever transmitting."""

    def __init__(self, can_ids: Iterable[int]) -> None:
        self.can_ids = frozenset(can_ids)
        self._pending: dict[int, PartialMessage] = {}

    def feed(self, can_id: int, data: bytes) -> bytes | None:
        """Returns the complete message when the last frame arrives."""
        if can_id not in self.can_ids or not data:
            return None
        pci = data[0] >> 4
        if pci == 0x0:  # single frame
            length = data[0] & 0x0F
            if length == 0 or length > len(data) - 1:
                return None
            return bytes(data[1 : 1 + length])
        if pci == 0x1:  # first frame
            if len(data) < 8:
                return None
            total = ((data[0] & 0x0F) << 8) | data[1]
            if total < 8:
                return None
            self._pending[can_id] = PartialMessage(total, next_sequence=1, content=bytearray(data[2:]))
            return None
        if pci == 0x2:  # consecutive frame
            pending = self._pending.get(can_id)
            if pending is None:
                return None
            if data[0] & 0x0F != pending.next_sequence:
                del self._pending[can_id]
                return None
            pending.content.extend(data[1:])
            pending.next_sequence = (pending.next_sequence + 1) & 0x0F
            if len(pending.content) >= pending.total:
                del self._pending[can_id]
                return bytes(pending.content[: pending.total])
            return None
        return None  # flow control (0x3) or unknown type
