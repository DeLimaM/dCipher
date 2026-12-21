"""One upload of the board's archive to the NAS."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .board_status import UPLOAD_STALE_SECONDS, BoardStatus


@dataclass(frozen=True)
class UploadRun:
    """What one upload sent and left behind, in archive sectors, and when, in Unix seconds.

    Drawn from the statuses the board sends every 30 s while connected: its start and end are known to that precision.
    """

    started: float
    ended: float
    sent_sectors: int
    left_sectors: int
    network: str

    @classmethod
    def latest(cls, statuses: Sequence[BoardStatus]) -> UploadRun | None:
        """The last upload told by `statuses`, oldest first; None if they tell none."""
        last = next((i for i in reversed(range(len(statuses))) if cls._is_uploading(statuses[i])), None)
        if last is None:
            return None
        first = last
        for i in reversed(range(last)):
            if not cls._follows(statuses[i], statuses[first]):
                break
            if cls._is_uploading(statuses[i]):
                first = i
        after = statuses[last + 1] if last + 1 < len(statuses) else None
        return cls._between(statuses[first], cls._end(statuses[last], after))

    @classmethod
    def _end(cls, last: BoardStatus, after: BoardStatus | None) -> BoardStatus:
        """The status that tells how the upload ended: the one `after` it, unless it has nothing to say about it."""
        if after is None or not after.archive.has_count("unsent") or not cls._follows(last, after):
            return last
        recording_again = after.unsent_sectors > last.unsent_sectors
        return last if recording_again else after

    @classmethod
    def _between(cls, first: BoardStatus, end: BoardStatus) -> UploadRun:
        total = first.unsent_sectors + first.content.count("upload_done")
        return cls(
            started=first.reception_time or 0.0,
            ended=end.reception_time or 0.0,
            sent_sectors=max(0, total - end.unsent_sectors),
            left_sectors=end.unsent_sectors,
            network=str(end.content.get("ssid") or ""),
        )

    @staticmethod
    def _is_uploading(status: BoardStatus) -> bool:
        return (
            status.content.get("state") == "uploading"
            and status.archive.has_count("unsent")
            and status.reception_time is not None
        )

    @staticmethod
    def _follows(before: BoardStatus, after: BoardStatus) -> bool:
        """True if both belong to one connection: same boot, no silence between them."""
        start, end = before.reception_time, after.reception_time
        return (
            before.content.get("boot") == after.content.get("boot")
            and start is not None
            and end is not None
            and end - start < UPLOAD_STALE_SECONDS
        )
