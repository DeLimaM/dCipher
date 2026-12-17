"""The actions on the recorded trips, shared by the two services."""

from pathlib import Path

from ..application.trips.list_trips import ListTrips
from ..application.trips.prepare_answers import PrepareAnswers
from ..application.trips.show_all_trips import ShowAllTrips
from ..application.trips.show_trip_data import ShowTripData
from ..application.trips.show_trip_events import ShowTripEvents
from ..application.trips.show_trip_stats import ShowTripStats
from ..application.trips.signal_catalog import SignalCatalog
from ..application.trips.signal_statuses import SignalStatuses
from ..application.trips.sum_up_trip import SumUpTrip
from ..domain.signals.definitions import Definitions
from ..infrastructure.sessions.sqlite_trip_repository import SqliteTripRepository
from ..infrastructure.sessions.trip_describer import TripDescriber
from ..infrastructure.tripcache.answer_store import AnswerStore
from ..infrastructure.tripcache.code_fingerprint import CodeFingerprint
from ..infrastructure.tripcache.description_store import DescriptionStore
from ..infrastructure.tripcache.series_store import SeriesStore
from ..infrastructure.tripcache.totals_store import TotalsStore
from ..infrastructure.tripcache.trip_cache import TripCache
from ..web.dashboard.trip_answers import TripAnswers
from ..web.dashboard.trip_renderer import TripRenderer

PACKAGE = Path(__file__).resolve().parents[1]
# The folders whose code shapes what is kept on disk: reading, calculations, presentation.
ANSWER_CODE = (
    "domain/trip",
    "domain/analysis",
    "application/ports",
    "application/trips",
    "infrastructure/sessions",
    "infrastructure/tripcache",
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
