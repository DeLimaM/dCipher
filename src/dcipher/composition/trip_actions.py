"""The actions on the recorded trips, shared by the two services."""

from pathlib import Path

from ..application.answers import (
    ListTrips,
    PrepareAnswers,
    ShowAllTrips,
    ShowTripData,
    ShowTripEvents,
    ShowTripStats,
    SignalCatalog,
    SignalStatuses,
    SumUpTrip,
)
from ..domain.signals.definitions import Definitions
from ..infrastructure.sessions.describing import TripDescriber
from ..infrastructure.sessions.trip_repository import SqliteTripRepository
from ..infrastructure.tripcache import (
    AnswerStore,
    CodeFingerprint,
    DescriptionStore,
    SeriesStore,
    TotalsStore,
    TripCache,
)
from ..web.dashboard.answers import TripAnswers, TripRenderer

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


class TripActions:
    """Reads the trips of one folder, with what was computed about them kept next to them."""

    def __init__(self, sessions: Path, defs: Definitions | None) -> None:
        self.cache = TripCache(sessions, CodeFingerprint(PACKAGE / folder for folder in ANSWER_CODE).value())
        self.trips = SqliteTripRepository(
            sessions, TripDescriber(defs, DescriptionStore(self.cache)), SeriesStore(self.cache)
        )
        self.totals = TotalsStore(self.cache)
        answers = AnswerStore(self.cache)
        self.statuses = SignalStatuses(self.trips, defs)
        self.list_trips = ListTrips(self.trips)
        self.sum_up = SumUpTrip(self.trips, self.totals)
        catalog = SignalCatalog(self.trips, self.statuses, defs)
        self.renderer = TripRenderer(
            ShowTripData(self.trips, catalog),
            ShowTripStats(self.trips, self.statuses),
            ShowTripEvents(self.trips, catalog),
            ShowAllTrips(self.sum_up, self.totals, self.statuses),
        )
        self.answers = TripAnswers(self.renderer, answers, self.statuses, defs)
        self.prepare = PrepareAnswers(self.trips, self.statuses, defs, self.sum_up, self.renderer, answers)
