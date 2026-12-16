"""Section "Bus" of the board's details."""

from ....domain.board.board_alert import BoardAlert
from ....domain.board.board_status import BoardStatus
from .fact import Fact

SECTION = "Bus"
FAULTS = {BoardAlert.BUS_OFF: "Bus-off events", BoardAlert.FRAMES_DROPPED: "Dropped frames"}
POLL_FAULTS = {
    "pauses": "Polls paused",  # requests that had answered, then stopped
    "unsent": "Polls not sent",  # requests the CAN driver refused
}


class BusFacts:
    """What the board did on the car's bus since it started: frames heard, faults, requests to the engine computer."""

    def __init__(self, status: BoardStatus) -> None:
        self._status = status
        self._content = status.content

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        phase = self._status.phase
        return [
            Fact(SECTION, "Mode", str(self._content.get("mode", "–"))),
            *([Fact(SECTION, "Phase", phase)] if phase else []),
            Fact(SECTION, "Captures", f"{self._content.count('captures'):,}"),
            Fact(SECTION, "Frames", f"{self._content.count('frames'):,}"),
            *self._fault_facts(),
            *self._poll_facts(),
        ]

    def _fault_facts(self) -> list[Fact]:
        counts = {label: fault.count_in(self._content) for fault, label in FAULTS.items()}
        return [Fact(SECTION, label, f"{count:,}", alert=count > 0) for label, count in counts.items()]

    def _poll_facts(self) -> list[Fact]:
        poll = self._content.block("poll")
        counts = {label: poll.count(field) for field, label in POLL_FAULTS.items()}
        return [
            Fact(SECTION, "Poll answers", f"{poll.count('answers'):,} / {poll.count('requests'):,}"),
            Fact(SECTION, "Poll timeouts", f"{poll.count('timeouts'):,}"),
            *(Fact(SECTION, label, f"{count:,}") for label, count in counts.items() if count),
        ]
