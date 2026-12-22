"""The wake-ups of the board: those recorded, the next one."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .status import BoardStatus, StatusBlock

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


# Sleep rules of the board (firmware/components/tripcore/include/tripsleep.h).
SCHEDULED_SECONDS = 6 * 3600  # TS_SCHEDULED_MS: asleep that long, the board wakes on its own
SLEEP_DELAY_SECONDS = 5 * 60  # TS_SLEEP_DELAY_MS: bus silent that long, the board falls asleep
HOLD_MAX_SECONDS = 10 * 60  # TS_HOLD_MAX_MS: longest extra wait while data is left to send
SCHEDULED_MIN_MV = 12200  # TS_SCHEDULED_MIN_MV: no scheduled wake-up below it
LOW_BATTERY_MV = SCHEDULED_MIN_MV + 200  # this close to the limit, the wake-up may not come
MISSED_AFTER_SECONDS = 10 * 60  # a wake-up reports within seconds: past this delay, it is missed
NO_SLEEP_AHEAD = frozenset({"capture", "bridge", "updating"})  # phases


@dataclass(frozen=True)
class NextWakeUp:
    """The board's next scheduled wake-up, worked out from its last status.

    The board wakes a fixed delay after it fell asleep. It drops the Wi-Fi before that, so the NAS never sees it fall
    asleep: the wake-up is only known to come between `earliest` and `latest` (Unix seconds, equal when it is exact).
    """

    earliest: float
    latest: float
    missed: int  # wake-ups due since the last status that never reached the NAS
    low_battery_mv: int | None  # battery at the last wake-up, when low enough to prevent the next one

    @classmethod
    def after(cls, status: BoardStatus, now: float) -> NextWakeUp | None:
        """The wake-up to expect at `now`; None if the status does not allow to tell."""
        received = status.reception_time
        if received is None or not status.phase or status.phase in NO_SLEEP_AHEAD:
            return None
        first = received + SCHEDULED_SECONDS
        doubt = cls._longest_time_before_sleep(status)
        missed = cls._missed(now - first - doubt)
        earliest = first + missed * SCHEDULED_SECONDS
        # A missed wake-up may have kept the board awake, looking for a Wi-Fi: each one adds to the doubt.
        latest = earliest + doubt + missed * SLEEP_DELAY_SECONDS
        return cls(earliest, latest, missed, cls._low_battery(status))

    @property
    def is_exact(self) -> bool:
        """True if the wake-up is known to the second."""
        return self.earliest == self.latest

    @staticmethod
    def _longest_time_before_sleep(status: BoardStatus) -> int:
        """The longest the board can have stayed awake after this status."""
        # The bus was already silent: a capture would have cut the connection.
        if status.unsent_sectors:
            return SLEEP_DELAY_SECONDS + HOLD_MAX_SECONDS
        # After a scheduled wake-up with nothing to send, the board sleeps right after its status.
        return 0 if status.phase == "scheduled" else SLEEP_DELAY_SECONDS

    @staticmethod
    def _missed(late: float) -> int:
        """How many wake-ups are missed, `late` seconds after the first one was due at the latest."""
        period = SCHEDULED_SECONDS + SLEEP_DELAY_SECONDS
        return max(0, math.ceil((late - MISSED_AFTER_SECONDS) / period))

    @staticmethod
    def _low_battery(status: BoardStatus) -> int | None:
        millivolts = status.content.block("sleep").get("wake_mv")
        if status.phase == "scheduled" and type(millivolts) is int and millivolts < LOW_BATTERY_MV:
            return millivolts
        return None
