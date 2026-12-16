"""When the sleeping board wakes next."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .board_status import BoardStatus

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

    @classmethod
    def _longest_time_before_sleep(cls, status: BoardStatus) -> int:
        """The longest the board can have stayed awake after this status."""
        # The bus was already silent: a capture would have cut the connection.
        if status.unsent_sectors:
            return SLEEP_DELAY_SECONDS + HOLD_MAX_SECONDS
        # After a scheduled wake-up with nothing to send, the board sleeps right after its status.
        return 0 if status.phase == "scheduled" else SLEEP_DELAY_SECONDS

    @classmethod
    def _missed(cls, late: float) -> int:
        """How many wake-ups are missed, `late` seconds after the first one was due at the latest."""
        period = SCHEDULED_SECONDS + SLEEP_DELAY_SECONDS
        return max(0, math.ceil((late - MISSED_AFTER_SECONDS) / period))

    @classmethod
    def _low_battery(cls, status: BoardStatus) -> int | None:
        millivolts = status.content.block("sleep").get("wake_mv")
        if status.phase == "scheduled" and type(millivolts) is int and millivolts < LOW_BATTERY_MV:
            return millivolts
        return None
