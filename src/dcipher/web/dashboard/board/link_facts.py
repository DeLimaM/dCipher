"""Section "Link" of the board's details."""

from ....domain.board.board_status import BoardStatus
from ....domain.board.next_wake_up import SCHEDULED_MIN_MV, NextWakeUp
from .delay_text import DelayText
from .fact import Fact

SECTION = "Link"
NEXT_WAKE_UP = "Next wake-up"
NO_WAKE_UP = {  # by phase
    "capture": "6 h after the trip",
    "bridge": "none, computer on the USB",
    "updating": "after the update restart",
}


class LinkFacts:
    """The link between the board and the NAS: last contact, next wake-up, Wi-Fi, uploads."""

    def __init__(self, status: BoardStatus, now: float) -> None:
        self._status = status
        self._now = now

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        content = self._status.content
        signal = f"{content.count('rssi')} dBm" if content.count("rssi") else "–"
        return [
            Fact(SECTION, "Last contact", DelayText.ago(self._status.age(self._now))),
            *self._wake_up_facts(),
            Fact(SECTION, "Wi-Fi signal", signal),
            Fact(SECTION, "Uploads", f"{content.count('archive_uploads_ok'):,}"),
            Fact(SECTION, "Uploads failed", f"{content.count('archive_uploads_failed'):,}"),
        ]

    def _wake_up_facts(self) -> list[Fact]:
        wake_up = NextWakeUp.after(self._status, self._now)
        if wake_up is None:
            reason = NO_WAKE_UP.get(self._status.phase)
            return [Fact(SECTION, NEXT_WAKE_UP, reason)] if reason else []
        facts = [self._next_wake_up(wake_up)]
        lowest = f"{SCHEDULED_MIN_MV / 1000:.1f} V"
        if wake_up.missed:
            reasons = f"a trip, a known Wi-Fi out of reach, battery below {lowest} or the battery guard"
            facts.append(Fact(SECTION, "Wake-ups without contact", str(wake_up.missed), tip=reasons))
        if wake_up.low_battery_mv is not None:
            volts = f"{wake_up.low_battery_mv / 1000:.1f} V"
            facts.append(Fact(SECTION, "Battery at wake-up", volts, tip=f"no scheduled wake-up below {lowest}"))
        return facts

    def _next_wake_up(self, wake_up: NextWakeUp) -> Fact:
        delay = DelayText.ahead(wake_up.earliest - self._now)
        if wake_up.is_exact:
            return Fact(SECTION, NEXT_WAKE_UP, f"{{at}} ({delay})", times={"at": wake_up.earliest})
        times = {"at": wake_up.earliest, "until": wake_up.latest}
        return Fact(SECTION, NEXT_WAKE_UP, f"{{at}} – {{until}} ({delay})", times=times)
