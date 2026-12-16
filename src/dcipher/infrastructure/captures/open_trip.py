"""The trip being received."""

from dataclasses import dataclass, field

from .live_session import LiveSession


@dataclass
class OpenTrip:
    """A trip whose end has not been seen: its identifier, its date, its captures so far."""

    session_id: str
    t0: float
    source: str
    approximate: bool
    captures: list[str] = field(default_factory=list)
    done: bool = False  # already published: replayed after a restart, nothing to redo
    live: LiveSession | None = None
