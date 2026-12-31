"""What the dashboard tests share: trips written from samples, what the pages receive about them, a server."""

import gzip
import http.client
import json
from array import array
from types import SimpleNamespace

from tripdata import serving

from dcipher.composition.dashboard_app import STATIC_DIR, dashboard_access, dashboard_server
from dcipher.composition.recorded_trips import make_overview, trip_folder, trip_maker
from dcipher.domain.analysis import measure_catalog
from dcipher.domain.analysis.driving import phase_runs
from dcipher.domain.analysis.span import Span
from dcipher.domain.analysis.statistics import ValueStats
from dcipher.domain.analysis.totals import AllTrips
from dcipher.domain.dating import TripOrigin
from dcipher.domain.decoding import DecodedTrip, recorded_signals
from dcipher.domain.signals.decoder import Event
from dcipher.domain.trips import TripDescription
from dcipher.web.dashboard.answers import TripAnswers
from dcipher.web.dashboard.presenters import present_all_trips, present_row
from dcipher.web.http.cache import ResponseCache

T0 = 1_794_000_000.0

# The catalogue as the browser receives it.
measures = SimpleNamespace(
    MEASURES=[measure.to_json() for measure in measure_catalog.MEASURES],
    MEASURE_BY_ID={measure.id: measure.to_json() for measure in measure_catalog.MEASURES},
    GROUPS=measure_catalog.GROUPS,
    DIAGNOSTIC_ONLY=measure_catalog.DIAGNOSTIC_ONLY,
    COMPUTED_SIGNALS=measure_catalog.COMPUTED_SIGNALS,
    KW_TO_METRIC_HP=measure_catalog.KW_TO_METRIC_HP,
)

# One minute of driving: 10 s stopped, then 36 km/h.
DRIVE = [
    *[(float(t), "rpm_can", 800.0 + t * 10) for t in range(0, 61)],
    *[(float(t), "speed_can", 0.0 if t < 10 else 36.0) for t in range(0, 61)],
    *[(float(t), "load", 0.0 if 40 <= t < 50 else 30.0) for t in range(0, 61)],
    *[(float(t), "boost_kpa", 5.0) for t in range(0, 61)],
    *[(float(t), "boost_rel_bar", 0.5) for t in range(0, 61)],
    *[(float(t), "boost_mbar", 1500.0) for t in range(0, 61)],
    *[(float(t), "map_kpa", 150.0) for t in range(0, 61)],
    *[(float(t), "coolant_can", 60.0 + t / 10) for t in range(0, 61)],
    *[(float(t), "torque_can", 40.0) for t in range(0, 61)],
    *[(float(t), "fuel_inj_lh", 3.6) for t in range(0, 61)],
    (0.0, "eco_mode", 1.0),
    (0.0, "pedal_pct", 0.0),
    (20.0, "pedal_pct", 50.0),
    (0.0, "trip_km", 100.0),
    (60.0, "trip_km", 100.6),
    (0.0, "trip_fuel_l", 5.0),
    (60.0, "trip_fuel_l", 5.1),
    *[(float(t), "fuel_counter", float(t * 2 % 256)) for t in range(0, 61)],
]
DRIVE_ID = "20261107T100000Z"


def curves(rows, start=T0):
    """The samples of (seconds, signal, value) rows, by signal."""
    out = {}
    for t, name, value in sorted(rows, key=lambda row: row[0]):
        times, values = out.setdefault(name, ([], []))
        times.append(start + t)
        values.append(value)
    return out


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
    return {row.measure.id: present_row(row, 0.0) for row in Span(series, start, end).table()}


def summary(trips):
    """The All trips page over (description, totals) pairs."""
    total = AllTrips()
    for trip, totals in trips:
        total.add(trip, totals)
    return present_all_trips(total)


def described(trip_id, t0, started):
    """A trip of which only these are known."""
    return TripDescription(
        **dict.fromkeys(("ended", "t1", "top_speed", "l100", "eco", "coolant_start")),
        **dict.fromkeys(("samples", "events", "duration_s", "distance_km"), 0),
        **{"id": trip_id, "started": started, "t0": t0, "defs_version": "", "kind": "trip"},
        **{"seen": [], "silenced": [], "revision": trip_id},
    )


class DashboardTrips:
    """The trips of a folder: made from samples, then as the dashboard answers about them."""

    def __init__(self, root, defs):
        self.root, self.defs = root, defs
        self.library = trip_folder(root, defs)
        self.maker = trip_maker(self.library, defs)
        self.answers = TripAnswers(self.library, defs, ResponseCache(max_bytes=0))  # nothing kept in memory

    def add(self, trip_id, rows, events=(), start=T0):
        """Makes a trip of (seconds, signal, value) rows and (seconds, kind, detail) events."""
        duration = max((row[0] for row in rows), default=0.0)
        logged = [Event(start + t, kind, detail) for t, kind, detail in events]
        origin, signals = TripOrigin(start), recorded_signals(self.defs)
        samples = {name: (array("d", ts), array("d", vs)) for name, (ts, vs) in curves(rows, start).items()}
        self.maker.keep(trip_id, DecodedTrip(origin, signals, samples, logged, duration))
        return self.find(trip_id)

    def find(self, trip_id):
        return self.library.all().find(trip_id)

    def answer(self, trip_id, kind):
        """What a page receives about a trip: `data`, `stats` or `events`."""
        return self._read(self.answers.of_trip(self.find(trip_id), kind))

    def overall(self):
        return self._read(self.answers.of_all(self.library.all().driven()))

    def make_overview(self):
        make_overview(self.library)

    @staticmethod
    def _read(response):
        return json.loads(gzip.decompress(response.gz))


def make_server(root, defs, host="127.0.0.1", extra_hosts=(), board_status=None, allow_from=(), static=STATIC_DIR):
    """The dashboard over a folder of trips, on a free port."""
    access = dashboard_access(host, extra_hosts, allow_from)
    return dashboard_server((host, 0), access, root, defs, board_status, static=static)


def serve_dashboard(root, defs, **options):
    """The dashboard answers until the end of the block."""
    return serving(make_server(root, defs, **options))


def request(server, path, address="127.0.0.1", **headers):
    """A page's request: (response, body)."""
    conn = http.client.HTTPConnection(address, server.server_address[1], timeout=30)
    conn.request("GET", path, headers={name.replace("_", "-"): value for name, value in headers.items()})
    response = conn.getresponse()
    body = response.read()
    conn.close()
    return response, body


def get_json(server, path):
    response, body = request(server, path)
    assert response.status == 200, (path, response.status, body)
    return json.loads(body)
