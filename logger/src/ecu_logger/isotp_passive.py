"""Réassemblage ISO-TP passif à partir de trames CAN brutes.

Sert à décoder ce qui passe sur le bus (en direct ou depuis une capture
`candump`), indépendamment de qui a émis la requête. N'émet jamais rien :
le contrôle de flux est envoyé par la socket ISO-TP du noyau côté poller.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field


@dataclass
class _Pending:
    total: int
    next_sn: int
    buf: bytearray = field(default_factory=bytearray)


class PassiveIsoTp:
    def __init__(self, can_ids: Iterable[int]) -> None:
        self.can_ids = frozenset(can_ids)
        self._pending: dict[int, _Pending] = {}
        self.errors = 0

    def feed(self, can_id: int, data: bytes) -> bytes | None:
        """Renvoie le message complet quand la dernière trame arrive."""
        if can_id not in self.can_ids or not data:
            return None
        pci = data[0] >> 4
        if pci == 0x0:  # trame unique
            length = data[0] & 0x0F
            if length == 0 or length > len(data) - 1:
                self.errors += 1
                return None
            return bytes(data[1 : 1 + length])
        if pci == 0x1:  # première trame
            if len(data) < 8:
                self.errors += 1
                return None
            total = ((data[0] & 0x0F) << 8) | data[1]
            if total < 8:
                self.errors += 1
                return None
            self._pending[can_id] = _Pending(total=total, next_sn=1, buf=bytearray(data[2:]))
            return None
        if pci == 0x2:  # trame consécutive
            pending = self._pending.get(can_id)
            if pending is None:
                return None
            if data[0] & 0x0F != pending.next_sn:
                self.errors += 1
                del self._pending[can_id]
                return None
            pending.buf.extend(data[1:])
            pending.next_sn = (pending.next_sn + 1) & 0x0F
            if len(pending.buf) >= pending.total:
                del self._pending[can_id]
                return bytes(pending.buf[: pending.total])
            return None
        return None  # contrôle de flux (0x3) ou type inconnu
