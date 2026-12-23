"""The recorded trips of a folder, shared by the two services."""

from pathlib import Path

from ..application.answers import TripPages, prepare_answers
from ..domain.signals.definitions import Definitions
from ..infrastructure.sessions.describing import TripDescriber
from ..infrastructure.sessions.trip_repository import SqliteTripRepository
from ..infrastructure.tripcache import (
    AnswerStore,
    DescriptionStore,
    SeriesStore,
    TotalsStore,
    TripCache,
    code_fingerprint,
)
from ..web.dashboard.answers import TripAnswers, TripRenderer
from ..web.http.cache import ResponseCache

PACKAGE = Path(__file__).resolve().parents[1]
# The code that shapes what is kept on disk: reading, calculations, presentation. Folders, or single modules.
ANSWER_CODE = (
    "domain/recording.py",
    "domain/trips.py",
    "domain/analysis",
    "application/answers.py",
    "infrastructure/sessions",
    "infrastructure/tripcache.py",
    "web/dashboard",
)


class RecordedTrips:
    """Reads the trips of one folder, with what was computed about them kept next to them."""

    def __init__(self, sessions: Path, defs: Definitions | None) -> None:
        self.cache = TripCache(sessions, code_fingerprint(PACKAGE / code for code in ANSWER_CODE))
        describer = TripDescriber(defs, DescriptionStore(self.cache))
        self.trips = SqliteTripRepository(sessions, describer, SeriesStore(self.cache))
        self.totals = TotalsStore(self.cache)
        self.pages = TripPages(self.trips, self.totals, defs)
        self._renderer = TripRenderer(self.pages)
        self._stored = AnswerStore(self.cache)

    def answers(self, memory: ResponseCache) -> TripAnswers:
        """What the dashboard serves, `memory` keeping the answers already given."""
        return TripAnswers(self.pages, self._renderer, self._stored, memory)

    def prepare(self) -> int:
        """Computes ahead what is missing on disk; returns the number of finished trips."""
        return prepare_answers(self.trips, self.pages, self._renderer, self._stored)
