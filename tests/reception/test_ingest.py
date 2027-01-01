"""Reception service: HTTP routes, token, what is kept of the board's statuses, the `ingest` command."""

import dataclasses
import hashlib
import http.client
import json
import time

import pytest
from tripdata import (
    BOARD_TOKEN,
    CARD,
    NOW,
    OTHER_TOKEN,
    SECTOR_SIZE,
    call,
    capture,
    engine,
    ingest_server,
    sectors,
    trip_store,
)

from dcipher import cli
from dcipher.cli_error import CliError
from dcipher.composition import commands
from dcipher.infrastructure.background import BackgroundTrips

# ------------------------------------------------------------ requests of the board ----


@pytest.fixture
def service(tmp_path):
    with ingest_server(trip_store(tmp_path)) as server:
        yield server


BOARD_ROUTES = [
    ("GET", "/api/poll?format=text"),
    ("GET", "/api/decode?format=text"),
    ("GET", "/api/config?format=text"),
    ("PUT", "/api/archive?card=0a0b0c0d&first=1&count=1&sha256=" + "0" * 64),
    ("POST", "/api/device"),
]


FILE_ROUTES = [
    ("GET", "/api/sessions"),
    ("GET", "/api/session-file/x.bin"),
    ("PUT", "/api/session-file/x.bin?sha256=" + "0" * 64 + "&mtime_ns=1"),
]


@pytest.mark.parametrize(("method", "path"), BOARD_ROUTES)
def test_another_token_does_not_open_the_routes_of_the_board(service, tmp_path, method, path):
    assert call(service, method, path, b"{}", token=OTHER_TOKEN) == (401, {"error": "token refused"})
    assert not (tmp_path / "data" / "status" / "device.json").exists()


@pytest.mark.parametrize(("method", "path"), FILE_ROUTES)
def test_no_route_reads_or_writes_the_files_of_the_trips(service, tmp_path, method, path):
    assert call(service, method, path, b"x", token=BOARD_TOKEN)[0] == 404
    assert list((tmp_path / "data" / "sessions").iterdir()) == []


def test_a_refused_token_is_logged_without_it(tmp_path, caplog):
    with ingest_server(trip_store(tmp_path)) as server:
        call(server, "GET", "/api/poll", token="secret-" + "x" * 40)
    assert caplog.messages == ["token refused from 127.0.0.1 on GET /api/poll"]


def test_missing_length_and_interrupted_upload(service):
    conn = http.client.HTTPConnection("127.0.0.1", service.server_address[1], timeout=5)
    conn.putrequest("PUT", f"/api/archive?card=0a0b0c0d&first=1&count=1&sha256={'a' * 64}")
    conn.putheader("Authorization", f"Bearer {BOARD_TOKEN}")
    conn.endheaders()
    assert conn.getresponse().status == 411
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", service.server_address[1], timeout=5)
    conn.putrequest("POST", "/api/device")
    conn.putheader("Authorization", f"Bearer {BOARD_TOKEN}")
    conn.putheader("Content-Length", "100")
    conn.endheaders()
    conn.send(b"{")
    conn.close()  # the server sees the end of the connection: nothing is written, it carries on
    assert call(service, "GET", "/api/health")[0] == 200


def test_the_status_of_the_board_is_kept(service, tmp_path):
    assert call(service, "POST", "/api/device", json.dumps({"fw": "t1"}).encode()) == (200, {"ok": True})
    assert json.loads((tmp_path / "data" / "status" / "device.json").read_text())["fw"] == "t1"
    assert call(service, "POST", "/api/device", b"[1]")[0] == 400
    assert call(service, "POST", "/api/device", b"not json")[0] == 400
    assert call(service, "POST", "/api/device", b"x" * 9000)[0] == 413


def test_each_boot_of_the_board_stays_in_the_history(service, tmp_path):
    """One line per boot: the reason for a restart on the road survives the following statuses."""
    crashed = {"boot": 1, "uptime_ms": 31000, "reset": "panic", "crash": {"reason": "LoadProhibited"}, "rssi": -40}
    woken = {"boot": 2, "reset": "sleep_bus", "sleep": {"reason": 2, "bus_armed": True, "naps": 40}}
    for status in (crashed, {**crashed, "uptime_ms": 61000}, woken, {"fw": "without boot"}):
        assert call(service, "POST", "/api/device", json.dumps(status).encode())[0] == 200
    boots = tmp_path / "data" / "status" / "boots.jsonl"
    lines = [json.loads(x) for x in boots.read_text().splitlines()]
    assert [(x["boot"], x["reset"]) for x in lines] == [(1, "panic"), (2, "sleep_bus")]
    assert lines[1]["sleep"] == woken["sleep"] and "sleep" not in lines[0]  # report of the sleep it woke from
    assert lines[0]["crash"] == {"reason": "LoadProhibited"} and lines[0]["uptime_ms"] == 31000
    assert "rssi" not in lines[0] and lines[0]["received"]
    assert call(service, "POST", "/api/device", json.dumps({"boot": 2}).encode())[0] == 200  # after a status, no boot
    assert len(boots.read_text().splitlines()) == 3


def wake_record(seq, boot, slept="awake", **fields):
    """A wake-up record as the board sends it (tripwake.h)."""
    return {"seq": seq, "boot": boot, "reset": "sleep_bus", "woke": "bus", "naps": 100, "slept": slept, **fields}


def test_wake_records_are_kept_once_per_boot(service, tmp_path):
    """A boot's record comes while it is awake, then complete from the next boot: one line, the complete one."""
    wakes = tmp_path / "data" / "status" / "wakes.jsonl"
    off_network = wake_record(4, 40, "bus_silent", net="no_network")
    status = {"boot": 41, "wakes": [off_network, wake_record(5, 41)], "wakes_dropped": 0}
    assert call(service, "POST", "/api/device", json.dumps(status).encode()) == (200, {"ok": True, "wakes_ack": 5})
    device = json.loads((tmp_path / "data" / "status" / "device.json").read_text())
    assert "wakes" not in device and device["wakes_dropped"] == 0  # the records live in wakes.jsonl only
    lines = [json.loads(x) for x in wakes.read_text().splitlines()]
    assert [(x["boot"], x["slept"]) for x in lines] == [(40, "bus_silent"), (41, "awake")]
    assert lines[0]["first_received"] == lines[0]["received"] and lines[0]["net"] == "no_network"
    before = wakes.read_text()
    assert call(service, "POST", "/api/device", json.dumps(status).encode())[1]["wakes_ack"] == 5
    assert wakes.read_text() == before  # nothing new: not rewritten
    # Next boot: record 41 complete; a late awake copy of 40 does not replace its complete one.
    later = {
        "boot": 42,
        "wakes": [wake_record(4, 40), wake_record(5, 41, "scheduled_done", awake_ms=12000), wake_record(6, 42)],
    }
    assert call(service, "POST", "/api/device", json.dumps(later).encode())[1]["wakes_ack"] == 6
    lines = [json.loads(x) for x in wakes.read_text().splitlines()]
    assert [(x["boot"], x["slept"]) for x in lines] == [(40, "bus_silent"), (41, "scheduled_done"), (42, "awake")]
    assert lines[1]["first_received"] == lines[0]["first_received"]


def test_invalid_wake_records_are_ignored(service, tmp_path):
    wakes = tmp_path / "data" / "status" / "wakes.jsonl"
    for status in ({"boot": 1}, {"boot": 1, "wakes": "x"}, {"boot": 1, "wakes": [1, {"seq": True, "boot": 1}]}):
        assert call(service, "POST", "/api/device", json.dumps(status).encode()) == (200, {"ok": True})
    assert not wakes.exists()
    wakes.write_text('{damaged\n{"boot": -1}\n' + json.dumps({"boot": 9, "seq": 1, "slept": "forced"}) + "\n")
    status = {"boot": 10, "wakes": [{"seq": 2, "boot": 10, "slept": "awake"}]}
    assert call(service, "POST", "/api/device", json.dumps(status).encode())[1]["wakes_ack"] == 2
    assert [json.loads(x)["boot"] for x in wakes.read_text().splitlines()] == [9, 10]  # unreadable lines dropped


def test_each_memory_reading_stays_in_the_history(service, tmp_path):
    """One line per status with `heap`: the low points of a connection survive the following statuses."""
    heap = {"internal_free": 40531, "internal_min": 404, "largest": 9000, "link_min": 404, "refused": 0}
    upload = {
        "boot": 7,
        "uptime_ms": 60000,
        "state": "uploading",
        "upload_done": 64,
        "upload": {"raw_kb": 2048, "sent_kb": 650, "deflate_ms": 900, "put_ms": 9000, "plain": False},
        "rssi": -73,
        "ssid": "Driver’s iPhone",
        "relay": 8,
        "heap": heap,
        "cpu": {"capture": {"seconds": 300, "load_permille": [123, 31]}},
        "frames": 12,
        "captures": 1,
        "phase": "upload",
        "reset": "sleep_scheduled",
        "poll": {"requests": 40, "answers": 38, "timeouts": 2, "refused": 0},
        "mode": "poll",
    }
    for status in (upload, {**upload, "uptime_ms": 90000, "upload_done": 128}, {"boot": 7}, {"boot": 7, "heap": "x"}):
        assert call(service, "POST", "/api/device", json.dumps(status).encode())[0] == 200
    lines = [json.loads(x) for x in (tmp_path / "data" / "status" / "heap.jsonl").read_text().splitlines()]
    assert [(x["uptime_ms"], x["upload_done"]) for x in lines] == [(60000, 64), (90000, 128)]
    assert lines[0]["heap"] == heap and lines[0]["relay"] == 8 and lines[0]["state"] == "uploading"
    assert lines[0]["ssid"] == "Driver’s iPhone"
    assert lines[0]["cpu"] == upload["cpu"] and lines[0]["upload"] == upload["upload"]
    # what the board did since its boot: a wake-up with no frame stays readable after the next status
    assert (lines[0]["frames"], lines[0]["captures"], lines[0]["phase"]) == (12, 1, "upload")
    assert lines[0]["reset"] == "sleep_scheduled" and lines[0]["poll"] == upload["poll"]
    assert "mode" not in lines[0] and lines[0]["received"]
    assert "unsent" not in lines[0] and "last_error" not in lines[0]


def test_the_history_keeps_an_upload_failure_that_a_second_attempt_made_up_for(service, tmp_path):
    """The upload outcome of each status is kept: a failure recovered by a second attempt stays readable."""
    heap = {"internal_free": 90000, "internal_min": 80000}
    failed = {
        "boot": 9,
        "uptime_ms": 300000,
        "heap": heap,
        "last_error": "archive: upload cut",
        "archive_uploads_ok": 40,
        "archive_uploads_failed": 1,
        "archive_lost": 0,
        "archive": {"state": "ready", "unsent": 5120, "next_seq": 9000},
        "ota": {"pending": False, "offered": True, "rejected": "", "last": "offered"},
    }
    recovered = {
        **failed,
        "uptime_ms": 420000,
        "last_error": "",
        "archive_uploads_ok": 80,
        "archive": {"state": "ready", "unsent": 0},
    }
    for status in (failed, recovered, {**recovered, "archive": "x"}):
        assert call(service, "POST", "/api/device", json.dumps(status).encode())[0] == 200
    lines = [json.loads(x) for x in (tmp_path / "data" / "status" / "heap.jsonl").read_text().splitlines()]
    assert [(x["last_error"], x["archive_uploads_failed"], x.get("unsent")) for x in lines] == [
        ("archive: upload cut", 1, 5120),
        ("", 1, 0),
        ("", 1, None),
    ]
    assert lines[0]["archive_uploads_ok"] == 40 and lines[0]["archive_lost"] == 0
    assert lines[0]["ota"] == failed["ota"]
    assert "archive" not in lines[0]


def test_boot_history_despite_an_unreadable_status(service, tmp_path):
    (tmp_path / "data" / "status" / "device.json").write_text("{damaged")
    assert call(service, "POST", "/api/device", json.dumps({"boot": 5}).encode())[0] == 200
    assert json.loads((tmp_path / "data" / "status" / "boots.jsonl").read_text())["boot"] == 5


def test_health_gives_the_time_the_only_clock_of_the_board(service):
    code, response = call(service, "GET", "/api/health", token="whatever")
    assert code == 200 and response["ok"] is True and abs(response["now_ms"] / 1000 - time.time()) < 5


def test_unknown_paths_methods_and_health(service):
    assert call(service, "GET", "/api/health")[0] == 200
    assert call(service, "GET", "/other") == (404, {"error": "not found"})
    assert call(service, "PUT", "/other", b"x")[0] == 404
    assert call(service, "DELETE", "/api/archive")[0] == 405
    for former in ("/api/trip", "/api/trip/live", "/api/trip-status"):  # filtered captures: removed
        assert call(service, "PUT", former, b"x")[0] == 404


@pytest.mark.parametrize(
    "query",
    [
        "/api/archive",
        "/api/archive?card=zz&first=1&count=1&sha256=" + "0" * 64,
        "/api/archive?card=0a0b0c0d&first=0&count=1&sha256=" + "0" * 64,
        "/api/archive?card=0a0b0c0d&first=x&count=1&sha256=" + "0" * 64,
        "/api/archive?card=0a0b0c0d&first=1&count=1&sha256=abc",
    ],
)
def test_invalid_parameters(service, query):
    assert call(service, "PUT", query, b"x")[0] == 400


# ------------------------------------------------------------ the archive, and when trips are made ----


@pytest.fixture
def events(service, monkeypatch):
    """The events that the requests send to the thread that makes the trips."""
    calls = []
    monkeypatch.setattr(service.store.trips, "expect", calls.append)
    monkeypatch.setattr(service.store.trips, "upload_over", lambda: calls.append("over"))
    return calls


def archive_query(raw, **others):
    fields = {"card": CARD, "first": 1, "count": len(raw) // SECTOR_SIZE, "sha256": hashlib.sha256(raw).hexdigest()}
    return "/api/archive?" + "&".join(f"{name}={value}" for name, value in {**fields, **others}.items())


def test_a_chunk_is_acknowledged_before_its_trips_are_made(service, events):
    """A long trip takes a minute: the board has its acknowledgement before."""
    raw, following = sectors(capture(engine(0) + engine(100)), 1)
    status, answer = call(service, "PUT", archive_query(raw), raw)
    assert (status, answer["next"], answer["stored"]) == (200, following, following - 1)
    assert events == [CARD] and service.store.recordings() == []


def test_a_refused_chunk_leads_to_no_work(service, events):
    raw, _ = sectors(capture(engine(0)), 1)
    assert call(service, "PUT", archive_query(raw, first=2), raw)[0] == 422 and events == []


@pytest.mark.parametrize(
    ("status", "over"), [({"state": "uploading"}, False), ({"state": "idle"}, True), ({"boot": 3}, True)]
)
def test_a_status_without_upload_means_that_everything_is_sent(service, events, status, over):
    assert call(service, "POST", "/api/device", json.dumps(status).encode())[0] == 200
    assert events == ["over"] * over


def test_the_board_may_give_its_own_time(service):
    raw, _ = sectors(capture(engine(0) + engine(100)), 1)
    assert call(service, "PUT", archive_query(raw, boot=7, uptime_ms=-1), raw)[0] == 400
    assert call(service, "PUT", archive_query(raw, boot=7, uptime_ms=61000), raw)[0] == 200
    (stored,) = service.store.archive.captures(CARD, "")
    assert (stored.arrival.boot_id, stored.arrival.uptime_ms) == (7, 61000)


def test_the_time_of_arrival_is_taken_before_the_body(service, monkeypatch):
    """The body takes time to come over the hotspot: the uptime of the board is that of the start of the request."""
    readings = [NOW]

    class Clock:
        @staticmethod
        def time():
            readings.append(readings[-1] + 7.0)
            return readings[-1]

    monkeypatch.setattr("dcipher.web.http.server.time", Clock)
    raw, _ = sectors(capture(engine(0)), 1)
    assert call(service, "PUT", archive_query(raw), raw)[0] == 200
    (stored,) = service.store.archive.captures(CARD, "")
    assert stored.arrival.now == NOW + 7.0


# ------------------------------------------------------------ poll list and settings ----


def read(server, path, etag=None, token=BOARD_TOKEN):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    headers = {"Authorization": f"Bearer {token}"}
    if etag is not None:
        headers["If-None-Match"] = etag
    conn.request("GET", path, headers=headers)
    response = conn.getresponse()
    body = response.read().decode()
    conn.close()
    return response.status, response.getheader("ETag"), body


def test_the_polling_list_is_served_to_the_board(service):
    code, etag, body = read(service, "/api/poll")
    polling = json.loads(body)
    assert code == 200 and etag == f'"{polling["etag"]}"'
    assert polling["requests"][0] == {"name": "baro_kpa", "service": 1, "ident": 0x33, "period_ms": 10000}
    assert read(service, "/api/poll", etag) == (304, etag, "")
    assert read(service, "/api/poll", polling["etag"])[0] == 304
    assert read(service, "/api/poll", f'"other", {etag}')[0] == 304
    assert read(service, "/api/poll", '"other"')[0] == 200


def test_the_polling_list_in_the_format_of_the_board(service):
    _, etag_json, body = read(service, "/api/poll")
    polling = json.loads(body)
    code, etag, text = read(service, "/api/poll?format=text")
    assert code == 200 and etag == etag_json  # same content, same hash
    assert text.startswith("dcipher-poll 1\n") and f"etag {polling['etag']}\n" in text
    assert (
        "\nreq 22 2401 56\n" in text and "req 01 0B" not in text and text.endswith(f"end {len(polling['requests'])}\n")
    )
    assert read(service, "/api/poll?format=text", etag) == (304, etag, "")
    code, _, body = read(service, "/api/poll?format=xml")
    assert code == 400 and "format" in json.loads(body)["error"]


def test_an_invalid_polling_list_is_not_served(tmp_path, caplog):
    store = trip_store(tmp_path)
    store.defs = dataclasses.replace(store.defs, min_interval=0.01)
    with ingest_server(store) as server:
        code, _, body = read(server, "/api/poll")
    assert code == 503 and "min_interval" in json.loads(body)["error"]
    assert "the board keeps its own" in caplog.text


def test_decoding_table_served_to_the_board(service):
    code, etag, body = read(service, "/api/decode")
    table = json.loads(body)
    assert code == 200 and etag == f'"{table["etag"]}"'
    keys = [o["key"] for o in table["outputs"]]
    assert keys[:3] == ["fuel_l100", "boost_rel_bar", "boost_sp_rel_bar"]
    assert table["outputs"][keys.index("coolant_can")]["sources"][0]["skip"] == [215]
    code, etag_text, text = read(service, "/api/decode?format=text")
    assert code == 200 and etag_text == etag  # same content, same hash
    assert text.startswith(f"dcipher-decode 1\netag {table['etag']}\n") and text.endswith(f"end {len(keys)}\n")
    assert read(service, "/api/decode?format=text", etag) == (304, etag, "")
    code, _, body = read(service, "/api/decode?format=xml")
    assert code == 400 and "format" in json.loads(body)["error"]


def test_decoding_table_refused_is_not_served(tmp_path, caplog):
    store = trip_store(tmp_path)
    store.defs = dataclasses.replace(store.defs, derived=())  # fuel_l100, a source of the dashboard, is derived
    with ingest_server(store) as server:
        code, _, body = read(server, "/api/decode?format=text")
        assert read(server, "/api/poll")[0] == 200
    assert code == 503 and "unknown signal" in json.loads(body)["error"]
    assert "decoding table refused, the board keeps its own" in caplog.text


def test_the_settings_of_the_board(tmp_path, caplog):
    path = tmp_path / "config" / "board.env"
    with ingest_server(trip_store(tmp_path), path) as server:
        assert read(server, "/api/config?format=text")[0] == 404  # no file: the board keeps what it has
        path.parent.mkdir()
        path.write_text("WIFI_SSID=Home\nWIFI_PASS=secret-password\nPOLL=0\n")
        code, etag, text = read(server, "/api/config?format=text")
        assert code == 200 and text.startswith("dcipher-config 1\n") and etag == f'"{text.splitlines()[1][5:]}"'
        assert b"secret-password".hex() in text and text.endswith("poll 0\nend 1\n")
        assert read(server, "/api/config?format=text", etag) == (304, etag, "")
        code, _, body = read(server, "/api/config?format=json")  # no JSON form: secrets only in the board's format
        assert code == 400 and "text" in body
        assert read(server, "/api/config")[0] == 400
        path.write_text("WIFI_SSID=Home\nWIFI_PASS=short\n")
        code, _, body = read(server, "/api/config?format=text")
        assert code == 503 and "WIFI_PASS" in body and "short" not in body
    assert "WIFI_PASS" in caplog.text
    assert "secret" not in caplog.text and "short" not in caplog.text


def test_settings_without_a_file(service):
    assert read(service, "/api/config?format=text")[0] == 404


# ------------------------------------------------------------ command ----


@pytest.fixture
def token_files(tmp_path):
    board = tmp_path / "board-token"
    board.write_text(BOARD_TOKEN + "\n")
    return ["--token-file", str(board)]


def test_ingest_command(monkeypatch, tmp_path, token_files):
    """The service starts, answers with the settings of the command line, and stops with its work done."""
    done, seen = [], {}
    monkeypatch.setattr(BackgroundTrips, "start", lambda self: done.append("trips started"))
    monkeypatch.setattr(BackgroundTrips, "stop", lambda self: done.append("trips stopped"))

    class FakeServer:
        server_address = ("127.0.0.1", 8766)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            done.append("closed")

    def fake(address, access, storage, settings):
        seen.update(address=address, access=access, config=settings, root=storage.root)
        return FakeServer()

    monkeypatch.setattr(commands, "reception_server", fake)
    root, networks = tmp_path / "d", ["--allow-from", "192.168.1.0/24", "--allow-from", "100.64.0.0/10"]
    assert cli.main(["ingest", "--root", str(root), *token_files, *networks, "--board-config", "board.env"]) == 0
    assert done == ["trips started", "closed", "trips stopped"]
    access = seen["access"]
    assert access.client_allowed("192.168.1.20") and access.client_allowed("100.64.0.10")
    assert not access.client_allowed("10.0.0.1")
    assert access.scopes(f"Bearer {BOARD_TOKEN}") == {"board"} and not access.scopes(f"Bearer {OTHER_TOKEN}")
    assert str(seen["config"].path) == "board.env" and seen["root"] == root and seen["address"] == ("127.0.0.1", 8766)


@pytest.mark.parametrize(("length", "outcome"), [(31, "too short"), (32, "reached")])
def test_ingest_wants_a_token_of_32_characters(tmp_path, monkeypatch, capsys, length, outcome):
    monkeypatch.setattr(commands, "reception_server", lambda *_: (_ for _ in ()).throw(CliError("reached")))
    (tmp_path / "b").write_text("x" * length + "\n")
    assert cli.main(["ingest", "--root", str(tmp_path / "d"), "--token-file", str(tmp_path / "b")]) == 2
    assert outcome in capsys.readouterr().err


def test_ingest_has_no_token_for_the_laptop(tmp_path, token_files):
    with pytest.raises(SystemExit):
        cli.main(["ingest", "--root", str(tmp_path / "d"), *token_files, "--laptop-token-file", str(tmp_path / "l")])
