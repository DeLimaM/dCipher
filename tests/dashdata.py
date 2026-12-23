"""What the dashboard tests share: the trips of a folder in the JSON form the pages receive, a server over them."""

import gzip
import json
from types import SimpleNamespace

from dcipher.application.answers import TripsOverview
from dcipher.composition.dashboard_app import STATIC_DIR, dashboard_access, dashboard_server
from dcipher.composition.recorded_trips import RecordedTrips
from dcipher.domain.analysis import measure_catalog
from dcipher.domain.analysis.driving import phase_runs
from dcipher.domain.analysis.span import Span
from dcipher.domain.analysis.statistics import ValueStats
from dcipher.domain.analysis.totals import AllTrips
from dcipher.domain.trips import Silence, TripDescription, TripList
from dcipher.web.dashboard.presenters import present_all_trips, present_row
from dcipher.web.http.cache import ResponseCache

# The catalogue as the browser receives it.
measures = SimpleNamespace(
    MEASURES=[measure.to_json() for measure in measure_catalog.MEASURES],
    MEASURE_BY_ID={measure.id: measure.to_json() for measure in measure_catalog.MEASURES},
    GROUPS=measure_catalog.GROUPS,
    FORMS=measure_catalog.FORMS,
    DIAGNOSTIC_ONLY=measure_catalog.DIAGNOSTIC_ONLY,
    COMPUTED_SIGNALS=measure_catalog.COMPUTED_SIGNALS,
    KW_TO_METRIC_HP=measure_catalog.KW_TO_METRIC_HP,
)


def stats_of(*args):
    """Statistics of a signal as a dictionary, None without any."""
    found = ValueStats.over(*args)
    return None if found is None else vars(found)


def kpis(span):
    return vars(span.indicators())


def phases(span):
    return [list(run) for run in phase_runs(span.phases)]


def table(series, start, end):
    """The lines of the statistics table, by measure."""
    return {row.measure.id: present_row(row, 0.0) for row in Span(series, start, end).table({})}


def summary(trips, statuses):
    """The All trips page over (description, totals) pairs."""
    total = AllTrips()
    for trip, totals in trips:
        total.add(trip, totals)
    return present_all_trips(TripsOverview(total, statuses))


def described(session_id, t0, started):
    """A finished trip of which only these are known."""
    return TripDescription(
        **dict.fromkeys(("ended", "iface", "mode", "vin", "t1", "top_speed", "l100", "eco", "coolant_start")),
        **dict.fromkeys(("samples", "events", "duration_s", "distance_km"), 0),
        **{"id": session_id, "file": f"{session_id}.sqlite", "started": started, "t0": t0, "stamp": "1-1"},
        **{"redecoded": False, "incomplete": False, "defs_version": "", "kind": "trip", "seen": [], "silenced": []},
    )


class SessionStore:
    """The trips of a folder as the dashboard answers about them, in the JSON form the pages receive."""

    def __init__(self, root, defs=None):
        self.root, self.defs = root, defs
        self.recorded = RecordedTrips(root, defs)
        self.cache = self.recorded.cache
        self.answers = self.recorded.answers(ResponseCache(max_bytes=0))  # nothing kept in memory

    @staticmethod
    def described(info):
        """The description whose JSON form is `info`."""
        silenced = [Silence(s["kind"], s["request"], s["signal"], s["from"], s["to"]) for s in info["silenced"]]
        return TripDescription(**{**info, "silenced": silenced})

    def list_sessions(self):
        return [trip.to_json() for trip in self.recorded.trips.all()]

    def find(self, session_id):
        trip = self.recorded.trips.all().find(session_id)
        return None if trip is None else trip.to_json()

    def finished_trips(self):
        return tuple(trip.to_json() for trip in self.recorded.trips.all().finished())

    def statuses(self):
        return self.recorded.pages.statuses()

    def load_series(self, info):
        return self.recorded.trips.series(self.described(info))

    def trip_totals(self, info):
        return self.recorded.pages.totals(self.described(info))

    def answer(self, info, kind):
        """The HTTP response about a whole trip: prepared, or computed now."""
        return self.answers.of_trip(self.described(info), kind)

    def session_data(self, info):
        return self._read(self.answer(info, "data"))

    def session_events(self, info):
        return self._read(self.answer(info, "events"))

    def session_stats(self, info, start, end):
        return self._read(self.answers.of_window(self.described(info), start, end))

    def overall(self, infos):
        return self._read(self.answers.of_all(TripList(self.described(info) for info in infos)))

    def prepare(self):
        return self.recorded.prepare()

    @staticmethod
    def _read(response):
        return json.loads(response.body or gzip.decompress(response.gz))


def make_server(store, host="127.0.0.1", port=0, extra_hosts=(), board_status=None, allow_from=(), static=STATIC_DIR):
    """The dashboard over the folder of `store`."""
    access = dashboard_access(host, extra_hosts, allow_from)
    return dashboard_server((host, port), access, store.root, store.defs, board_status, static=static)
