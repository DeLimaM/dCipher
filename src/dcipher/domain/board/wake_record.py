"""What the board remembers of one of its boots."""

from __future__ import annotations

from .status_block import StatusBlock

AWAKE = "awake"  # `slept` of a boot that is not over


class WakeRecord:
    """The board's account of one boot: why it woke, what it did, how it fell asleep again (tripwake.h).

    The board sends the record of a boot several times: while it is awake, then complete from the next boot.
    """

    def __init__(self, content: StatusBlock) -> None:
        self.content = content

    @classmethod
    def sent_in(cls, message: StatusBlock) -> list[WakeRecord]:
        """The readable records a message carries."""
        wakes = message.get("wakes")
        records = [cls(StatusBlock.of(wake)) for wake in wakes] if isinstance(wakes, list) else []
        return [record for record in records if record.is_readable]

    @property
    def is_readable(self) -> bool:
        """True if the record says which boot it describes and can be acknowledged."""
        return self.has_boot and self.content.has_count("seq")

    @property
    def has_boot(self) -> bool:
        """True if the record says which boot it describes."""
        return self.content.has_count("boot")

    @property
    def boot(self) -> int:
        """Number of the boot it describes."""
        return self.content.count("boot")

    @property
    def sequence(self) -> int:
        """Rank of the record in the board's log, which the NAS sends back to acknowledge it."""
        return self.content.count("seq")

    @property
    def is_complete(self) -> bool:
        """True once the boot is over."""
        return self.content.get("slept") != AWAKE

    def replaces(self, kept: WakeRecord) -> bool:
        """True if this record says more than the one `kept` for the same boot."""
        if kept.is_complete and not self.is_complete:
            return False  # an older version arriving late
        return self.content != kept.content.without("first_received", "received")

    def dated(self, received: str, kept: WakeRecord | None) -> WakeRecord:
        """The record as it is kept: when the NAS first heard of this boot, and when this version arrived."""
        first = received if kept is None else kept.content.get("first_received", received)
        return WakeRecord(self.content.with_fields(first_received=first, received=received))
