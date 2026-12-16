"""What every answer depends on besides its trip."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from ...domain.signals.definitions import Definitions
from ...domain.trip.trip_description import TripDescription
from ...domain.trip.trip_list import TripList
from ..ports.answer_entry import AnswerEntry

DATA, STATS, EVENTS = "data", "stats", "events"
TRIP_ANSWERS = (DATA, STATS, EVENTS)  # curves, indicators, diagnostics
ALL_TRIPS, OVERALL = "all-trips", "overall"
KEY_LENGTH = 24


@dataclass(frozen=True)
class AnswerContext:
    """The definitions and the statuses of the signals: an answer is valid for one context."""

    definitions: str  # their hash
    statuses: dict[str, str]

    @classmethod
    def of(cls, defs: Definitions | None, statuses: dict[str, str]) -> AnswerContext:
        """The context given by these definitions."""
        return cls(defs.sha256 if defs else "", statuses)

    def of_trip(self, trip: TripDescription, kind: str) -> AnswerEntry:
        """The answer `kind` about this version of the trip."""
        return AnswerEntry(trip.file, kind, self._key(trip.to_json()))

    def of_all(self, trips: TripList) -> AnswerEntry:
        """The summary of these versions of the trips."""
        return AnswerEntry(ALL_TRIPS, OVERALL, self._key([trip.version for trip in trips]))

    def _key(self, content: object) -> str:
        identity = [content, self.definitions, sorted(self.statuses.items())]
        return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:KEY_LENGTH]
