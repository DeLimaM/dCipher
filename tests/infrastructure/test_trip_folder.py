"""The trips of a folder: their recording, the file made of it, and when that file is out of date."""

import json
import sqlite3
from dataclasses import replace

import pytest
from dashdata import DRIVE, DRIVE_ID, T0, DashboardTrips
from tripdata import DEFINITIONS, SHORT_DRIVE, recording

from dcipher.composition import recorded_trips
from dcipher.domain.dating import TripOrigin
from dcipher.domain.recording import TripEvent, TripFrame
from dcipher.infrastructure.definitions import read_definitions
from dcipher.infrastructure.tripfile import TripFile

KINDS = ("data", "stats", "events")


@pytest.fixture
def trips(tmp_path, defs):
    found = DashboardTrips(tmp_path, defs)
    found.add(DRIVE_ID, DRIVE, events=[(5.0, "miss", "map_kpa")])
    return found


def test_a_trip_is_read_back_as_it_was_made(trips):
    content = trips.library.content(DRIVE_ID)
    assert content.origin == TripOrigin(T0)
    times, values = content.samples["rpm_can"]
    assert list(times) == [T0 + t for t in range(61)] and list(values) == [800.0 + 10 * t for t in range(61)]
    assert [(event.ts, event.kind, event.detail) for event in content.events] == [(T0 + 5, "miss", "map_kpa")]
    assert {signal.name for signal in content.signals} > set(content.samples)  # those that gave nothing are known too


def test_the_answers_of_the_file_are_those_computed_from_its_samples(trips, monkeypatch):
    kept = {kind: trips.answer(DRIVE_ID, kind) for kind in KINDS}
    monkeypatch.setattr(trips.library, "answer", lambda *_: None)
    assert {kind: trips.answer(DRIVE_ID, kind) for kind in KINDS} == kept


def test_a_current_file_answers_without_its_samples(trips, monkeypatch):
    monkeypatch.setattr(TripFile, "content", None)
    trips.make_overview()
    assert all(trips.answer(DRIVE_ID, kind) for kind in KINDS)
    assert trips.overall()["totals"]["trips"] == 1


@pytest.mark.parametrize("changed", ["definitions", "code"])
def test_a_trip_of_another_version_is_shown_from_its_samples_until_it_is_made_again(trips, monkeypatch, changed):
    trips.make_overview()
    before = {kind: trips.answer(DRIVE_ID, kind) for kind in KINDS}, trips.overall()
    defs = trips.defs
    if changed == "definitions":
        defs = replace(defs, sha256="other")
    else:
        monkeypatch.setattr(recorded_trips, "TRIP_CODE", recorded_trips.TRIP_CODE[1:])
    later = DashboardTrips(trips.root, defs)
    trip = later.find(DRIVE_ID)
    assert later.library.answer(trip, "data") is None and later.library.totals(trip) is None
    assert later.library.overview(later.library.all()) is None
    assert ({kind: later.answer(DRIVE_ID, kind) for kind in KINDS}, later.overall()) == before


def test_what_is_to_be_made_newest_first(trips):
    (trips.root / f"{DRIVE_ID}.bin").write_bytes(recording(SHORT_DRIVE))  # its file is current
    (trips.root / "20270115T080000Z.bin").write_bytes(recording(SHORT_DRIVE))
    (trips.root / "20270116T080000Z.log").write_text("(1800000000.000000) can0 186#3200\n")
    (trips.root / ".20270117T080000Z.bin.tmp").write_bytes(b"left by a power cut")
    assert trips.library.to_make() == ["20270116T080000Z", "20270115T080000Z"]
    assert not trips.library.holds("20270117T080000Z")
    assert trips.library.holds("20270116T080000Z") and trips.library.holds(DRIVE_ID)


def test_a_trip_made_again_keeps_its_date(trips):
    """Its name gives it to the second only; its file to the millisecond, with where it comes from."""
    (trips.root / f"{DRIVE_ID}.bin").write_bytes(recording(SHORT_DRIVE))
    origin, records = trips.library.recording(DRIVE_ID)
    assert origin == TripOrigin(T0) and next(iter(records))[0] == T0
    (trips.root / f"{DRIVE_ID}.trip").unlink()
    origin, _ = trips.library.recording("20261107T100000Z")
    assert origin == TripOrigin(1_794_045_600.0, approximate=True)


def test_a_recording_of_the_laptop_is_dated_by_its_first_frame(trips):
    lines = "# (99.000000) vin VF1\n(100.500000) can0 186#3200\n(101.000000) can0 354#0FA0\n"
    (trips.root / "20270116T080000Z.log").write_text(lines)
    origin, records = trips.library.recording("20270116T080000Z")
    assert origin == TripOrigin(100.5, source="laptop")
    assert [type(record) for _, record in records] == [TripEvent, TripFrame, TripFrame]


@pytest.mark.parametrize("damage", ["not a database", "empty", "cut", "no line", "older layout"])
def test_a_damaged_file_is_left_out_logged_once_and_made_again(trips, caplog, damage):
    path = trips.root / f"{DRIVE_ID}.trip"
    (trips.root / f"{DRIVE_ID}.bin").write_bytes(recording(SHORT_DRIVE))
    if damage in ("no line", "older layout"):
        with sqlite3.connect(path) as db:
            db.execute("DELETE FROM trip" if damage == "no line" else """UPDATE trip SET description = '{"id": "x"}'""")
        db.close()
    else:
        whole = path.read_bytes()
        path.write_bytes({"not a database": b"x" * 5000, "empty": b"", "cut": whole[:3000]}[damage])
    fresh = DashboardTrips(trips.root, trips.defs)
    assert len(fresh.library.all()) == 0 and fresh.library.to_make() == [DRIVE_ID]
    assert caplog.text.count("unreadable") == 1
    fresh.maker.make(DRIVE_ID, fresh.library.recording(DRIVE_ID))
    assert len(fresh.library.all()) == 1 and fresh.library.to_make() == []


def test_a_trip_that_changes_is_read_again(trips):
    first = trips.find(DRIVE_ID)
    assert trips.find(DRIVE_ID) is first
    second = trips.add(DRIVE_ID, DRIVE[:100])
    assert second.samples < first.samples and second.revision != first.revision
    assert trips.library.answer(first, "data") is None  # the page of the old one is not that of the new one


def test_the_overview_is_kept_for_exactly_these_trips(trips):
    trips.make_overview()
    kept = trips.root / "all-trips.gz"
    first = kept.read_bytes()
    kept.touch()
    stamp = kept.stat().st_mtime_ns
    trips.make_overview()
    assert kept.stat().st_mtime_ns == stamp  # nothing changed: not written again
    trips.add("20261108T100000Z", DRIVE, start=T0 + 86400)
    assert trips.library.overview(trips.library.all()) is None
    trips.make_overview()
    assert kept.read_bytes() != first and trips.overall()["totals"]["trips"] == 2


def test_a_folder_is_read_without_writing_in_it(trips):
    trips.root.chmod(0o555)
    try:
        reader = DashboardTrips(trips.root, trips.defs)
        assert all(reader.answer(DRIVE_ID, kind) for kind in KINDS) and reader.overall()
        assert [path.name for path in trips.root.iterdir()] == [f"{DRIVE_ID}.trip"]
    finally:
        trips.root.chmod(0o755)


def test_the_file_of_an_empty_trip(trips):
    trip = trips.add("20261109T100000Z", [])
    assert (trip.kind, trip.samples, trip.t0, trip.start, trip.end) == ("empty", 0, None, 0.0, 0.0)
    assert trips.answer(trip.id, "data")["signals"] == {}
    assert trips.library.totals(trip) is None


def test_the_version_follows_the_definitions_and_the_code(defs, tmp_path, monkeypatch):
    version = recorded_trips.version_of(defs)
    assert recorded_trips.version_of(defs) == version
    text = DEFINITIONS.read_text(encoding="utf-8")
    (tmp_path / "definitions.yaml").write_text(text + "\n# a comment\n", encoding="utf-8")
    assert recorded_trips.version_of(read_definitions(tmp_path / "definitions.yaml")) != version
    monkeypatch.setattr(recorded_trips, "TRIP_CODE", recorded_trips.TRIP_CODE[1:])
    assert recorded_trips.version_of(defs) != version


def test_only_what_the_code_does_counts_in_its_version(tmp_path):
    def code(text):
        (tmp_path / "module.py").write_text(text, encoding="utf-8")
        return recorded_trips.code_of(tmp_path / "module.py")

    plain = code("class A:\n    def f(self):\n        return 1\n")
    commented = (
        '"""Module."""\n# why\nclass A:\n    """Class."""\n\n'
        '    def f(self):\n        """Method."""\n        return 1  # one\n'
    )
    assert code(commented) == plain
    assert code(commented.replace("return 1", "return 2")) != plain


def test_the_previous_overview_shows_until_the_trips_are_made_again(trips, monkeypatch):
    trips.make_overview()
    before = trips.overall()
    later = DashboardTrips(trips.root, replace(trips.defs, sha256="other"))
    monkeypatch.setattr(later.library, "totals", None)  # no trip is read
    assert later.overall() == before
    monkeypatch.undo()
    later.make_overview()
    assert later.library.overview_of_another_version() is None
    later.add("20261108T100000Z", DRIVE, start=T0 + 86400)
    assert later.overall()["totals"]["trips"] == 2


def test_the_description_is_plain_json(trips):
    with sqlite3.connect(trips.root / f"{DRIVE_ID}.trip") as db:
        ((description,),) = db.execute("SELECT description FROM trip")
    db.close()
    assert json.loads(description) == trips.find(DRIVE_ID).to_json()


def test_what_a_trip_adds_to_all_trips_is_kept_whole(trips, monkeypatch):
    kept = trips.overall()
    monkeypatch.setattr(trips.library, "totals", lambda _: None)  # computed from the samples
    assert trips.overall() == kept and kept["heatmap"] is not None and kept["table"]
