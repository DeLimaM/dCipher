"""A request of the board left without an answer during a trip."""

from __future__ import annotations

from dataclasses import dataclass

PAUSED, DROPPED, UNSENT = "paused", "dropped", "unsent"


@dataclass
class Silence:
    """Polling that worked in a trip, then went silent: times in seconds since the start of the trip.

    - `paused`: a request that had answered, paused by the board until it answers again;
    - `dropped`: a request removed for the rest of the trip after it had answered;
    - `unsent`: the board's CAN driver refused every request (no `request`, no `signal`).
    """

    kind: str
    request: str | None
    signal: str | None
    start: float
    end: float | None = None  # None: until the end of the trip

    def to_json(self) -> dict[str, object]:
        """The form the browser reads."""
        return {
            "kind": self.kind,
            "request": self.request,
            "signal": self.signal,
            "from": self.start,
            "to": self.end,
        }
