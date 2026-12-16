"""The faults that put the board in alert."""

from enum import Enum

from .status_block import StatusBlock


class BoardAlert(Enum):
    """A fault that costs data, read in the status; the members go from the most severe to the least."""

    ARCHIVE_FAILED = "failed"  # nothing is kept: neither microSD nor usable internal memory
    WRITE_ERRORS = "write_errors"
    OVERWRITTEN = "overwritten"
    RECORDS_LOST = "archive_lost"
    BUS_OFF = "bus_off"
    FRAMES_DROPPED = "rx_dropped"

    def count_in(self, content: StatusBlock) -> int:
        """How many times the status reports this fault."""
        archive = content.block("archive")
        if self is BoardAlert.ARCHIVE_FAILED:
            return int(archive.get("state") == self.value)
        if self in (BoardAlert.WRITE_ERRORS, BoardAlert.OVERWRITTEN):
            return archive.count(self.value)
        return content.count(self.value)
