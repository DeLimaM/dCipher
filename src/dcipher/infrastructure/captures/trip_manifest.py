"""The identifier given to a trip."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TripManifest:
    """The session a trip is written in; `done` once it is published."""

    session: str
    done: bool
