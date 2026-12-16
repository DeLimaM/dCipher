"""What the Diagnostics tab knows about a trip."""

from dataclasses import dataclass

from .logged_event import LoggedEvent
from .signal_rate import SignalRate


@dataclass(frozen=True)
class TripDiagnostics:
    """Events of a trip, unanswered requests, and how often each signal was recorded."""

    counts: dict[str, int]  # events of each kind
    misses: dict[str, int]  # unanswered requests, per signal
    events: list[LoggedEvent]  # the latest first
    rates: list[SignalRate]
