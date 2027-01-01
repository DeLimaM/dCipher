"""Trips drawn from the whole-bus archive, whatever the way it arrives."""

import errno
import json
import random
from datetime import UTC, datetime
from itertools import pairwise

import pytest
from dashdata import DashboardTrips
from tripdata import (
    CARD,
    NOW,
    ONE_MINUTE,
    SECTOR_SIZE,
    SHORT_DRIVE,
    anchor,
    capture,
    clock,
    engine,
    event,
    frame,
    frames_of,
    make_trip,
    other,
    sectors,
    trip_store,
    varint,
)

from dcipher.domain.dating import ANCHOR, ClockCalibration
from dcipher.infrastructure import library, tripfile
from dcipher.infrastructure.archive import arrival_path
from dcipher.infrastructure.background import RETRY_S

UNREADABLE = varint(0) + (15 << 11 | 0x100).to_bytes(2, "little")  # a frame of 15 bytes: impossible


@pytest.fixture
def store(tmp_path):
    return trip_store(tmp_path)


def named(start):
    return datetime.fromtimestamp(start, UTC).strftime("%Y%m%dT%H%M%SZ")


def ledger(store):
    return json.loads((store.root / "cuts" / f"{CARD}.json").read_text())


def dashboard(store):
    return DashboardTrips(store.sessions, store.defs)


# ------------------------------------------------------------ one trip ----


def test_a_trip_keeps_the_whole_bus(store):
    body = capture(ONE_MINUTE + other(4000) + other(2000))  # the last one, 6 s after the last engine speed: outside
    (trip_id,), _ = make_trip(store, body)
    assert trip_id == named(NOW - 60)
    assert sorted(path.name for path in store.sessions.iterdir()) == [
        f"{trip_id}.bin",
        f"{trip_id}.trip",
        "all-trips.gz",
    ]
    frames = frames_of(store.sessions / f"{trip_id}.bin")
    assert {f.can_id for f in frames} == {0x186, 0x123, 0x7FF} and len(frames) == 3 * 600 + 1


def test_a_trip_shows_on_the_dashboard(store):
    (trip_id,), _ = make_trip(store, capture(SHORT_DRIVE, mode=1))
    trips = dashboard(store)
    trip, data = trips.find(trip_id), trips.answer(trip_id, "data")["signals"]
    assert trip.started == "2027-01-15T07:59:00.000+00:00" and trip.ended == "2027-01-15T07:59:00.300+00:00"
    assert data["speed_can"]["v"] == [40.0] and data["rpm_can"]["v"] == [1600.0]
    assert "speed" not in data  # PID 0D answered, but no longer decoded: the bus carries the speed
    assert trips.answer(trip_id, "events")["counts"]["rx_overrun"] == 1


def test_a_trip_without_any_request_is_a_whole_trip(store):
    def second(k):
        return frame(500, 0x186, bytes.fromhex("3200")) + frame(500, 0x354, (6000 + k % 2).to_bytes(2, "big"))

    (trip_id,), _ = make_trip(store, capture(b"".join(second(k) for k in range(32))))
    trips = dashboard(store)
    trip, stats = trips.find(trip_id), trips.answer(trip_id, "stats")
    assert trip.kind == "trip" and trip.top_speed == pytest.approx(60.01)
    assert {row["id"]: row for row in stats["table"]}["speed"]["name"] == "speed_can"
    assert stats["kpis"]["distance_km"] == pytest.approx(0.5, abs=0.01)


def test_a_capture_without_the_engine_makes_no_trip(store):
    assert make_trip(store, capture(other(0) * 50))[0] == []


@pytest.mark.parametrize(
    ("body", "boot", "remark"),
    [
        (capture(SHORT_DRIVE, boot=1), 2, "time_approx"),
        (capture(clock(0, 5_000_000) + SHORT_DRIVE, boot=1), 2, "time_vehicle_clock"),
        (capture(SHORT_DRIVE)[:-3], 7, "truncated_trip"),
    ],
)
def test_the_trip_carries_what_is_uncertain(store, body, boot, remark):
    store.clock.save(ClockCalibration(NOW - 600 - 5_000_000 * 60, 5_000_000))
    (trip_id,), _ = make_trip(store, body, boot=boot, uptime_ms=1000)
    assert dashboard(store).answer(trip_id, "events")["counts"][remark] == 1


def test_a_well_dated_trip_calibrates_the_clock_of_the_car(store):
    make_trip(store, capture(engine(0) + clock(1000, 5_000_000)))
    assert store.clock.read() == ClockCalibration(NOW - 60 + 1 - 5_000_000 * 60, 5_000_000)


def test_two_trips_that_start_in_the_same_second_have_two_names(store):
    """Two captures without any date, received together: each is dated as if it had just ended."""
    a, following = sectors(capture(engine(0) + engine(1000), session=1), 1, 1)
    b, _ = sectors(capture(engine(0) + engine(1000), session=2, boot=8), following, 2)
    store.receive(1, a + b, boot=9)
    store.make_trips()
    assert [path.stem for path in store.recordings()] == [named(NOW - 1), named(NOW)]


# ------------------------------------------------------------ the archive arrives in pieces ----


def test_a_trip_grows_under_the_same_name(store):
    raw, _ = sectors(capture(ONE_MINUTE), 1)
    store.receive(1, raw[:SECTOR_SIZE])
    store.make_trips()  # nothing more came for a while
    (first,) = store.recordings()
    part = dashboard(store).find(first.stem)
    store.receive(2, raw[SECTOR_SIZE:], now=NOW + 3600)
    store.make_trips()
    assert store.recordings() == [first] and len(frames_of(first)) == 3 * 600
    whole = dashboard(store).find(first.stem)
    assert whole.ended > part.ended and whole.started == part.started


def test_a_trip_that_did_not_change_is_not_made_again(store, caplog):
    (trip_id,), following = make_trip(store, capture(engine(0) + other(130_000)), uptime_ms=200_000)
    stamps = [path.stat().st_mtime_ns for path in store.sessions.glob(f"{trip_id}*")]
    raw, _ = sectors(capture(other(0) * 20, session=2), following, 2)
    caplog.clear()
    store.receive(following, raw, boot=7, uptime_ms=300_000, now=NOW + 100)
    store.make_trips()
    assert [path.stat().st_mtime_ns for path in store.sessions.glob(f"{trip_id}*")] == stamps
    assert "made" not in caplog.text


def test_the_time_anchor_that_arrives_later_dates_the_trip_again(store):
    """The two captures were dated with different errors, which hid the real gap of 2.8 s between them."""
    start_a = NOW - 200
    start_b = start_a + 60 + 2.8
    following = 1
    for boot, start, late in ((7, start_a, 5.0), (8, start_b, 3.0)):
        body = capture(ONE_MINUTE + anchor(0, start + 60), boot=boot)
        raw, after = sectors(body, following)
        store.receive(following, raw[:SECTOR_SIZE], boot=boot, uptime_ms=21_000, now=start + 20 + late)
        store.receive(following + 1, raw[SECTOR_SIZE:], boot=boot, uptime_ms=62_000, now=start + 61)
        if boot == 7:
            (trip_id,) = _made(store)
        following = after
    assert _made(store) == [trip_id]  # dated 5 s later at first: the name stays
    times = store.frame_times()[0]
    assert len(times) == 2 * 3 * 600 and max(b - a for a, b in pairwise(times)) == 2850
    trip = dashboard(store).library.recording(trip_id).origin
    assert (trip.start, trip.source) == (pytest.approx(start_a + 0.05), ANCHOR)


def _made(store):
    store.make_trips()
    return [path.stem for path in store.recordings()]


def drives():
    """Four trips in five captures: a power loss on the road, a stationary start, a capture without the engine."""
    day = NOW - 86400
    bodies = [
        (1, day, capture(ONE_MINUTE + anchor(0, day + 60) + ONE_MINUTE, boot=1)),
        (2, day + 125, capture(ONE_MINUTE * 2 + anchor(0, day + 245), boot=2)),  # the same trip goes on
        (3, day + 4000, capture(other(0) * 400 + anchor(0, day + 4000), boot=3)),
        (4, day + 8000, capture(ONE_MINUTE + anchor(0, day + 8060) + other(200_000) + ONE_MINUTE, boot=4)),
        (5, day + 9000, capture(engine(0) * 20 + anchor(0, day + 9000) + event(10, 2), boot=5)),
    ]
    raw, first = b"", 1
    for session, _, body in bodies:
        part, first = sectors(body, first, session)
        raw += part
    return raw


def outcome(store):
    """What is left of the trips, their dates included."""
    trips = dashboard(store)
    return {
        path.stem: (path.read_bytes(), trips.find(path.stem).to_json(), trips.answer(path.stem, "data"))
        for path in store.recordings()
    }


@pytest.fixture(scope="module")
def all_at_once(tmp_path_factory):
    store = trip_store(tmp_path_factory.mktemp("whole"))
    store.receive(1, drives())
    store.make_trips()
    assert len(store.recordings()) == 4
    return outcome(store)


@pytest.mark.parametrize("seed", range(12))
def test_the_trips_do_not_depend_on_how_the_archive_arrives(tmp_path, monkeypatch, all_at_once, seed):
    """Cut anywhere, sent twice, services restarted at any time, disk full now and then: the same trips in the end."""
    dice = random.Random(seed)
    raw = drives()
    count, sent = len(raw) // SECTOR_SIZE, 0
    store = trip_store(tmp_path)

    def full_when_unlucky(write):
        def attempt(*args):
            if dice.random() < 0.3:
                raise OSError(errno.ENOSPC, "No space left on device")
            return write(*args)

        return attempt

    with monkeypatch.context() as unlucky:
        unlucky.setattr(library, "write_trip_file", full_when_unlucky(tripfile.write_trip_file))
        unlucky.setattr(store.clock, "save", full_when_unlucky(store.clock.save))
        while sent < count:
            first = max(0, sent - dice.choice([0, 0, 1, 5]))  # the acknowledgement was lost
            last = min(count, sent + dice.randint(1, 12))
            store.receive(first + 1, raw[first * SECTOR_SIZE : last * SECTOR_SIZE])
            sent = last
            if dice.random() < 0.4:
                store.make_trips()
            if dice.random() < 0.3:
                store = trip_store(tmp_path)
    store = trip_store(tmp_path)
    store.make_trips()
    found = outcome(store)
    # A trip first seen without its anchor keeps the name of its first date.
    assert sorted(found.values(), key=_start) == sorted(_renamed(all_at_once, found), key=_start)


def _start(trip):
    return trip[1]["started"]


def _renamed(expected, found):
    names = {trip[1]["started"]: name for name, trip in found.items()}
    for recording, description, data in expected.values():
        name = names[description["started"]]
        yield recording, {**description, "id": name}, {**data, "session": {**data["session"], "id": name}}


def test_a_trip_that_turns_out_to_be_the_end_of_another_is_removed(store):
    """The start of B came alone, without any date: a trip of its own, until its time anchor joins it to A."""
    raw_a, following = sectors(capture(ONE_MINUTE + anchor(0, NOW), boot=1), 1)
    raw_b, _ = sectors(capture(ONE_MINUTE + anchor(0, NOW + 64), boot=2), following)
    store.receive(1, raw_a + raw_b[:SECTOR_SIZE], now=NOW + 7200)
    (trip_id, _alone) = _made(store)
    store.receive(following + 1, raw_b[SECTOR_SIZE:], now=NOW + 7300)
    assert _made(store) == [trip_id] and len(store.frame_times()[0]) == 2 * 3 * 600
    assert {path.stem for path in store.sessions.glob("2*")} == {trip_id}


# ------------------------------------------------------------ what can go wrong ----


@pytest.mark.parametrize("restarted", [True, False])
def test_a_disk_full_at_the_wrong_moment_is_made_up_for(tmp_path, monkeypatch, restarted):
    """The longer recording is kept, its file could not be written: the shorter one must not stay."""
    store, now = trip_store(tmp_path), [0.0]
    store.trips._clock = lambda: now[0]
    raw, _ = sectors(capture(ONE_MINUTE), 1)
    store.receive(1, raw[:SECTOR_SIZE])
    (trip_id,) = _made(store)
    store.receive(2, raw[SECTOR_SIZE:])
    with monkeypatch.context() as broken:
        broken.setattr(library, "write_trip_file", _full_disk)
        store.make_trips()
    if restarted:
        store = trip_store(tmp_path)
    now[0] += RETRY_S
    store.make_trips()
    assert dashboard(store).find(trip_id).ended == "2027-01-15T08:00:47.825+00:00"


def _full_disk(*_):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_what_was_acknowledged_before_a_restart_becomes_a_trip(tmp_path):
    """The board never sends an acknowledged sector again."""
    raw, _ = sectors(capture(ONE_MINUTE), 1)
    trip_store(tmp_path).receive(1, raw)
    store = trip_store(tmp_path)  # same folder, nothing left in memory
    while store.trips.work():  # no wait at the start: the board may have left long ago
        pass
    assert len(store.recordings()) == 1


def test_a_damaged_capture_does_not_hold_up_the_others(store, caplog):
    raw, following = sectors(b"XXXX" + capture(engine(0))[4:], 1)
    store.receive(1, raw)
    (first,), following = make_trip(store, capture(engine(0) + UNREADABLE, session=2), following, session=2)
    (second,), _ = make_trip(store, capture(engine(0) * 2, session=3), following, session=3, now=NOW + 3600)
    assert "capture 0000000001 left out: signature missing" in caplog.text
    assert dashboard(store).answer(first, "events")["counts"] == {"truncated_trip": 1}
    assert dashboard(store).answer(second, "events")["counts"] == {}


def test_the_lost_note_of_an_arrival_is_replaced_by_the_date_of_the_file(store):
    raw, _ = sectors(capture(ONE_MINUTE), 1)
    store.receive(1, raw, boot=7, uptime_ms=61_000)
    path = store.archive.root / CARD / "0000000001.bin"
    arrival_path(path).write_text("{damaged")
    store.make_trips()
    origin = dashboard(store).library.recording(store.recordings()[0].stem).origin
    assert origin.approximate and origin.start == pytest.approx(path.stat().st_mtime - 60, abs=0.1)


def test_a_lost_ledger_only_costs_time(store):
    (trip_id,), _ = make_trip(store, capture(ONE_MINUTE))
    state = ledger(store)
    assert state["names"] == {"0000000001-50": trip_id} and state["resume"]["capture"] == "0000000001"
    (store.root / "cuts" / f"{CARD}.json").unlink()
    store.trips.expect(CARD)
    store.make_trips()
    assert ledger(store)["resume"] == state["resume"] and len(store.recordings()) == 2  # under a new name


def test_the_ledger_forgets_the_trips_that_can_no_longer_change(store):
    following = 1
    for k in range(4):
        body = capture(ONE_MINUTE + anchor(0, NOW + 3600 * k), session=k, boot=k)
        _, following = make_trip(store, body, following, session=k, boot=k, now=NOW + 3600 * k)
    assert len(store.recordings()) == 4 and len(ledger(store)["names"]) == 2
    assert ledger(store)["resume"]["when"][2] == ANCHOR


def test_other_folders_of_the_archive_are_ignored(tmp_path):
    store = trip_store(tmp_path)
    (store.archive.root / "notes").mkdir()
    make_trip(store, capture(ONE_MINUTE))
    assert trip_store(tmp_path).archive.cards() == [CARD]
