"""The requests of the browser, answered over HTTP."""

import gzip
import http.client
import json
from contextlib import ExitStack
from itertools import accumulate

import pytest
from dashdata import (
    DRIVE,
    DRIVE_ID,
    T0,
    DashboardTrips,
    get_json,
    request,
    serve_dashboard,
)

from dcipher import cli
from dcipher.composition import commands
from dcipher.composition.dashboard_app import STATIC_DIR
from dcipher.domain.analysis.fuel import L100_SIGNAL, RATE_SIGNAL
from dcipher.infrastructure.tripfile import TripFile
from dcipher.web.dashboard.presenters import present_curve
from dcipher.web.dashboard.routes import FONT
from dcipher.web.http.messages import parse_networks

EMPTY_ID = "20261107T080000Z"
SESSION = f"/api/session/{DRIVE_ID}"
SOOT = [(0.0, "soot_g", 5.0), (60.0, "soot_g", 5.5)]


@pytest.fixture
def trips(tmp_path, defs):
    found = DashboardTrips(tmp_path, defs)
    found.add(DRIVE_ID, DRIVE, events=[(5.0, "miss", "map_kpa"), (6.0, "miss", "map_kpa")])
    found.add("20261107T090000Z", [row for row in DRIVE if row[1] == "rpm_can"], start=T0 - 3600)
    found.add(EMPTY_ID, [], start=T0 - 7200)
    return found


@pytest.fixture
def serve(trips):
    """Serves the trips, with the options of the dashboard."""
    with ExitStack() as stack:
        yield lambda **options: stack.enter_context(serve_dashboard(trips.root, trips.defs, **options))


@pytest.fixture
def server(serve):
    return serve()


def status(server, path, **options):
    return request(server, path, **options)[0].status


# ------------------------------------------------------------ the trips ----


def test_the_list_of_the_trips(server, trips):
    data = get_json(server, "/api/sessions")
    assert set(data) == {"sessions", "defs_version", "measures"}
    assert data["sessions"] == [trip.to_json() for trip in trips.library.all()]
    assert [trip["id"] for trip in data["sessions"]] == [DRIVE_ID, "20261107T090000Z", EMPTY_ID]
    assert data["defs_version"] == trips.defs.version
    assert {measure["id"]: measure for measure in data["measures"]}["brake"]["cap"] == 100


def test_a_missing_folder_has_no_trip(tmp_path, defs):
    with serve_dashboard(tmp_path / "missing", defs) as server:
        assert get_json(server, "/api/sessions")["sessions"] == []
        assert get_json(server, "/api/overall")["totals"]["trips"] == 0


def test_the_samples_of_a_trip(server, trips):
    data = get_json(server, f"{SESSION}/data")
    rpm = data["signals"]["rpm_can"]
    assert data["t0"] == T0 and rpm["t"][:3] == [0, 1000, 1000]  # milliseconds since the point before
    assert rpm["v"][0] == 800 and rpm["p"] == 0 and RATE_SIGNAL in data["signals"]
    assert data["session"] == trips.find(DRIVE_ID).to_json()
    assert data["catalog"]["soot_g"]["status"] == "unverified" and data["catalog"]["hood"]["status"] == "unseen"
    assert data["catalog"][L100_SIGNAL]["unit"] == "L/100km" and data["catalog"][L100_SIGNAL]["status"] == ""


def test_every_sample_reaches_the_page_whatever_the_length_of_the_trip():
    n = 3 * 3600 * 20
    times, values = [i / 20 for i in range(n)], [round((i % 200 - 100) / 200, 3) for i in range(n)]
    curve = present_curve((times, values), 0.0)
    assert [t / 1000 for t in accumulate(curve["t"])] == pytest.approx(times)
    assert [v / 10 ** curve["p"] for v in accumulate(curve["v"])] == pytest.approx(values)


def test_the_curves_are_sent_as_steps_without_loss():
    curve = present_curve(([0.0, 1.5, 2.0015], [5.25, 5.1, -0.1234]), 0.0)
    assert curve["p"] == 4 and curve["v"] == [52500, -1500, -52234]
    assert curve["t"][:2] == [0, 1500] and sum(curve["t"]) in (2001, 2002)


def test_the_statistics_of_a_trip_and_of_a_part_of_it(server):
    whole = get_json(server, f"{SESSION}/stats")
    lines = {row["id"]: row for row in whole["table"]}
    assert whole["kpis"]["duration_s"] == 60
    assert lines["rpm"]["max"] == 1400.0 and lines["rpm"]["unit"] == "rpm" and lines["rpm"]["type"] == "rpm"
    assert (lines["rpm"]["min_t"], lines["rpm"]["max_t"]) == (0.0, 60.0)  # seconds since the start: the page goes there
    assert "min_ts" not in lines["rpm"] and lines["rpm"]["p05"] <= lines["rpm"]["median"] <= lines["rpm"]["p95"]
    assert lines["boost"]["mean"] == pytest.approx(0.5) and lines["boost"]["unit"] == "bar"
    assert lines["boost"]["name"] == "boost_rel_bar"  # and a single line, not map_kpa or boost_kpa as well
    assert lines["pedal"]["covered_s"] == 60.0  # on-change signal: held to the end
    assert "eco" not in lines and whole["gg"] is None
    assert whole["heatmap"]["y_label"] == "Torque (Nm)"
    assert whole["phases"][0] == [0, 10, "idle"] and sum(run[1] for run in whole["phases"]) == 60
    assert sum(lines["rpm"]["shape"]) == pytest.approx(lines["rpm"]["covered_s"])
    part = get_json(server, f"{SESSION}/stats?from=20&to=30")
    rpm = {row["id"]: row for row in part["table"]}["rpm"]
    assert part["kpis"]["duration_s"] == 10 and part["from"] == 20.0
    assert (rpm["max"], rpm["min_t"], rpm["max_t"]) == (1100.0, 20.0, 30.0)


@pytest.mark.parametrize("query", ["from=abc", "to=nan", "from=-5&to=1e9", "from=30&to=20"])
def test_wrong_bounds_are_tolerated(server, query):
    assert status(server, f"{SESSION}/stats?{query}") == 200


def test_the_statistics_of_an_empty_trip(server):
    data = get_json(server, f"/api/session/{EMPTY_ID}/stats")
    assert data["table"] == [] and data["heatmap"] is None and data["kpis"]["duration_s"] == 0


def test_the_events_of_a_trip(server):
    data = get_json(server, f"{SESSION}/events")
    lines = {signal["name"]: signal for signal in data["signals"]}
    assert data["counts"]["miss"] == 2 and data["events"][0]["kind"] == "miss"
    assert lines["map_kpa"]["misses"] == 2 and lines["map_kpa"]["rate"] == pytest.approx(61 / 60)
    assert lines["eco_mode"]["rate"] is None


def test_all_trips_leaves_out_what_did_not_drive(server, trips):
    trips.add("20261107T110000Z", [(float(t), "speed_can", 54.0) for t in range(121)] + SOOT, start=T0 + 3600)
    data = get_json(server, "/api/overall")
    assert [trip["id"] for trip in data["trips"]] == ["20261107T110000Z", DRIVE_ID]
    assert data["totals"]["trips"] == 2 and data["totals"]["distance_km"] == pytest.approx(0.5 + 1.8)
    assert data["trips"][1]["coolant_start"] == pytest.approx(60.0)  # first value of the trip, for the trips cloud
    lines = {row["id"]: row for row in data["table"]}
    assert len(lines["speed"]["shape"]) == 24
    assert sum(lines["speed"]["shape"]) == pytest.approx(lines["speed"]["covered_s"])
    assert lines["soot"]["trips"] == 1
    assert (lines["soot"]["max"], lines["soot"]["max_trip"], lines["soot"]["max_t"]) == (5.5, "20261107T110000Z", 60.0)


@pytest.mark.parametrize(
    "path",
    [
        "/api/session/unknown/data",
        "/api/session/x/other",
        f"{SESSION}/live",
        f"{SESSION}/counts",
        "/api/compare?a=x&b=y",
        "/api/video",
        "/api/unknown",
        "/video.js",
        "/compare.js",
        "/../definitions.yaml",
        "/dash.py",
    ],
)
def test_nothing_else_is_served(server, path):
    assert status(server, path) == 404


@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_the_dashboard_is_read_only(server, method):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request(method, "/api/sessions")
    assert conn.getresponse().status == 405
    conn.close()


# ------------------------------------------------------------ what is computed, kept, sent ----


def test_a_trip_is_read_once_for_the_parts_asked_of_it(server, monkeypatch):
    reads = []
    content = TripFile.content
    monkeypatch.setattr(TripFile, "content", lambda self: reads.append(self) or content(self))
    parts = [get_json(server, f"{SESSION}/stats?from={start}&to=40") for start in (10, 20, 30, 10)]
    assert parts[0] == parts[3] != parts[1] and len(reads) == 1
    assert get_json(server, f"{SESSION}/stats")["to"] == 60 and len(reads) == 1  # the whole trip: ready in its file


def test_a_trip_made_again_never_shows_its_old_answers(server, trips):
    before = {kind: get_json(server, f"{SESSION}/{kind}") for kind in ("data", "stats", "events")}
    part, overall = get_json(server, f"{SESSION}/stats?from=10"), get_json(server, "/api/overall")
    trips.add(DRIVE_ID, [row for row in DRIVE if row[0] <= 50])
    for kind, answer in before.items():
        assert get_json(server, f"{SESSION}/{kind}") != answer
    assert get_json(server, f"{SESSION}/stats?from=10") != part and get_json(server, "/api/overall") != overall


@pytest.mark.parametrize("path", ["/app.js", "/style.css", f"{SESSION}/data", "/api/sessions"])
def test_answers_are_compressed_for_a_browser_that_accepts_it(server, path):
    plain, body = request(server, path)
    assert plain.getheader("Content-Encoding") is None and plain.getheader("Vary") == "Accept-Encoding"
    compressed, packed = request(server, path, Accept_Encoding="gzip, deflate")
    assert compressed.getheader("Content-Encoding") == "gzip" and len(packed) < len(body)
    assert gzip.decompress(packed) == body
    assert compressed.getheader("ETag") != plain.getheader("ETag")  # two representations, two hashes


def test_a_small_answer_is_not_compressed(server):
    response, body = request(server, "/api/session/unknown/data", Accept_Encoding="gzip")
    assert response.status == 404 and response.getheader("Content-Encoding") is None and json.loads(body)


@pytest.mark.parametrize("encoding", ["identity", "gzip"])
@pytest.mark.parametrize("path", ["/app.js", f"{SESSION}/data"])
def test_an_up_to_date_browser_receives_304(server, path, encoding):
    first, _ = request(server, path, Accept_Encoding=encoding)
    assert first.getheader("Cache-Control") == "no-cache"
    again, body = request(server, path, Accept_Encoding=encoding, If_None_Match=first.getheader("ETag"))
    assert again.status == 304 and body == b"" and again.getheader("ETag") == first.getheader("ETag")


def test_an_old_tag_receives_the_content(server):
    response, body = request(server, "/app.js", If_None_Match='"other"')
    assert response.status == 200 and body


def test_an_error_is_never_a_304(server):
    first, _ = request(server, "/api/session/unknown/data")
    assert first.status == 404 and first.getheader("ETag") is None  # nothing to revalidate
    assert status(server, "/api/session/unknown/data", If_None_Match='"x"') == 404


# ------------------------------------------------------------ files, access ----


@pytest.mark.parametrize("path", ["/", "/app.js", "/dash.js", "/plot.js", "/stats.js", "/style.css"])
def test_the_files_of_the_interface(server, path):
    response, body = request(server, path)
    assert response.status == 200 and body


def test_a_file_of_the_interface_is_read_again_when_it_changes(serve, tmp_path):
    interface = tmp_path / "interface"
    interface.mkdir()
    (interface / "app.js").write_text("first")
    server = serve(static=interface)
    assert request(server, "/app.js")[1] == b"first"
    (interface / "app.js").write_text("new content")
    assert request(server, "/app.js")[1] == b"new content"


def test_the_logo_is_in_the_header_and_on_the_tab(server):
    """The rev counter: needle in the accent, the rest in the ink of the theme (of the browser for the tab icon)."""
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert '<link rel="icon" href="/logo.svg" type="image/svg+xml">' in page
    assert '<span class="brand"><svg class="logo"' in page and 'aria-label="dCipher"' in page
    response, body = request(server, "/logo.svg")
    assert (response.status, response.getheader("Content-Type")) == (200, "image/svg+xml")
    assert body.startswith(b"<svg") and b"prefers-color-scheme:dark" in body


def test_the_font_is_served_with_its_licence(server):
    """No network in the car: the font is served by the dashboard."""
    assert f'url("/{FONT}.woff2")' in (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    response, body = request(server, f"/{FONT}.woff2")
    assert response.status == 200 and response.getheader("Content-Type") == "font/woff2" and body[:4] == b"wOF2"
    assert "SIL OPEN FONT LICENSE" in (STATIC_DIR / "Figtree.LICENSE").read_text(encoding="utf-8").upper()
    assert [path.stem for path in STATIC_DIR.glob("*.woff2")] == [FONT]


def test_health_reports_the_build(server):
    assert get_json(server, "/api/health") == {"ok": True, "build": "dev"}


def test_another_host_name_is_refused_locally(server):
    assert status(server, "/api/sessions", Host="evil.example") == 403
    assert status(server, "/api/sessions", Host="localhost:8765") == 200


def test_on_another_address_only_the_names_given_are_answered(serve):
    server = serve(host="127.0.0.2", extra_hosts=("nas.example.ts.net",))
    for host, code in (("nas.example.ts.net:30130", 200), ("127.0.0.2:30130", 200), ("evil.example:30130", 403)):
        assert status(server, "/api/sessions", address="127.0.0.2", Host=host) == code


def test_on_every_address_no_name_is_refused(serve):
    assert status(serve(host="0.0.0.0"), "/api/sessions", Host="192.168.1.20:8765") == 200


def test_a_client_outside_the_networks_is_refused_and_logged(serve, caplog):
    server = serve(host="0.0.0.0", allow_from=parse_networks(["100.64.0.0/10"]))
    assert status(server, "/api/sessions") == 403
    assert ("dash", "client 127.0.0.1 refused") in [(record.name, record.message) for record in caplog.records]


# ------------------------------------------------------------ command ----


def test_dash_command(monkeypatch, tmp_path, capsys):
    closed = []

    class FakeServer:
        server_address = ("127.0.0.1", 8765)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            closed.append(True)

    monkeypatch.setattr(commands, "dashboard_server", lambda *args, **kwargs: FakeServer())
    assert cli.main(["dash", "--out", str(tmp_path)]) == 0
    assert "http://127.0.0.1:8765/" in capsys.readouterr().out and closed


def test_dash_command_without_its_interface(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(commands, "STATIC_DIR", tmp_path)
    assert cli.main(["dash", "--out", str(tmp_path)]) == 2
    assert "interface" in capsys.readouterr().err
