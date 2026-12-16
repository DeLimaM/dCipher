"""What is kept about a capture."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from .trip_state import TripState


@dataclass(frozen=True)
class CaptureMeta:
    """A capture's board boot, dating and mode, and the trip that was open when it started (`prior`)."""

    boot: int
    start: float
    source: str
    approximate: bool
    mode: str
    firmware: str
    prior: TripState | None = None

    @classmethod
    def of_json(cls, text: str) -> CaptureMeta | None:
        """The metadata kept in `text`, None if it is damaged; unknown keys are ignored."""
        try:
            content = json.loads(text)
            known = {name: content[name] for name in cls.__dataclass_fields__}
            prior = known.pop("prior")
            return cls(**known, prior=TripState(**prior) if prior else None)
        except (ValueError, KeyError, TypeError):
            return None

    def to_json(self) -> str:
        """The form `of_json` reads back."""
        return json.dumps(asdict(self))
