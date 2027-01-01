"""When a recording really started."""

import pytest

from dcipher.domain.dating import (
    ANCHOR,
    CLOCK_RESET_SECONDS,
    MAX_AGE_SECONDS,
    MAX_AHEAD_SECONDS,
    RECEPTION,
    SAME_BOOT,
    VEHICLE_CLOCK,
    Arrival,
    CaptureFacts,
    ClockCalibration,
    TripTime,
    date_capture,
)
from dcipher.domain.recording import MIN_ANCHOR_MS, TIME_ANCHOR, ClockReading, RecordingHeader, TripEvent, TripFrame

NOW = 1_800_000_000.0
MINUTES = 5_000_000
CALIBRATION = ClockCalibration(NOW - 600 - MINUTES * 60, MINUTES)  # the counter was at MINUTES ten minutes ago


def facts(**known):
    return CaptureFacts(**{"boot_id": 7, "start_uptime_ms": 1000, "duration_s": 30.0, **known})


def date(capture, arrival, calibration=CALIBRATION):
    return date_capture(capture, arrival, calibration)


def test_the_uptime_of_the_board_gives_the_start_during_the_same_boot():
    assert date(facts(), Arrival(7, 61_000, NOW)) == (NOW - 60, False, SAME_BOOT)
    assert date(facts(), Arrival(7, 1000, NOW)) == (NOW, False, SAME_BOOT)


@pytest.mark.parametrize("arrival", [Arrival(8, 61_000, NOW), Arrival(7, 999, NOW), Arrival(0, 0, NOW)])
def test_without_any_time_only_the_duration_is_reliable(arrival):
    assert date(facts(), arrival) == (NOW - 30, True, RECEPTION)


def test_the_vehicle_counter_dates_a_capture_of_an_earlier_boot():
    seen = facts(clock_reading=ClockReading(2000, MINUTES + 3))
    assert date(seen, Arrival(8, 5000, NOW)) == (NOW - 600 + 180 - 2, False, VEHICLE_CLOCK)


@pytest.mark.parametrize(
    ("offset", "source"),
    [
        (MAX_AHEAD_SECONDS, VEHICLE_CLOCK),
        (MAX_AHEAD_SECONDS + 1, RECEPTION),
        (-MAX_AGE_SECONDS, VEHICLE_CLOCK),
        (-MAX_AGE_SECONDS - 1, RECEPTION),
    ],
)
def test_an_absurd_date_of_the_counter_is_left_out(offset, source):
    calibration = ClockCalibration(NOW + offset - MINUTES * 60, MINUTES)
    seen = facts(clock_reading=ClockReading(0, MINUTES))
    assert date(seen, Arrival(8, 5000, NOW), calibration).source == source


HEADER = RecordingHeader("listen", 7, 1, 1000, "t")


def anchor_event(ms, unix_s):
    return TripEvent(ms, TIME_ANCHOR, round(unix_s * 1000).to_bytes(8, "little").hex())


def test_the_first_time_anchor_that_can_be_right_gives_the_start():
    records = [
        TripFrame(0, 0x350, b"\x00" + MINUTES.to_bytes(3, "big")),
        TripEvent(1000, "bus_off", "00"),
        anchor_event(2000, NOW + 2 * MAX_AHEAD_SECONDS),  # in the future
        anchor_event(5000, NOW - 95),
        anchor_event(9000, NOW - 50),
    ]
    found = CaptureFacts.of(HEADER, records, Arrival(7, 61_000, NOW))
    assert found.anchored_start == NOW - 100
    assert date(found, Arrival(7, 61_000, NOW)) == (NOW - 100, False, ANCHOR)


def test_a_capture_without_anchor_gives_its_counter_and_its_length():
    reading = b"\x00" + MINUTES.to_bytes(3, "big")
    records = [TripFrame(100, 0x350, reading), TripFrame(200, 0x350, bytes(4)), TripFrame(30_000, 0x123, b"")]
    found = CaptureFacts.of(HEADER, records, Arrival(0, 0, NOW))
    assert found == CaptureFacts(7, 1000, None, ClockReading(100, MINUTES), 30.0)


def test_the_vehicle_counter_read_from_a_real_frame():
    real = bytes.fromhex("C753AE5014989485")
    assert TripFrame(5000, 0x350, real).clock_reading == (5000, 5_484_112)
    assert TripFrame(0, 0x350, real[:3]).clock_reading is None and TripFrame(0, 0x354, real).clock_reading is None


@pytest.mark.parametrize("payload", ["01", bytes(8).hex(), (MIN_ANCHOR_MS - 1).to_bytes(8, "little").hex()])
def test_an_anchor_written_before_the_board_had_the_time_is_ignored(payload):
    assert TripEvent(0, TIME_ANCHOR, payload).anchored_start is None
    assert TripEvent(0, "bus_off", MIN_ANCHOR_MS.to_bytes(8, "little").hex()).anchored_start is None


def test_the_first_time_that_an_anchor_can_give():
    first = TripEvent(500, TIME_ANCHOR, MIN_ANCHOR_MS.to_bytes(8, "little").hex())
    assert first.anchored_start == (MIN_ANCHOR_MS - 500) / 1000


# ------------------------------------------------------------ calibration of the counter ----


def test_a_well_dated_trip_calibrates_the_counter():
    reading = ClockReading(4000, MINUTES + 10)
    updated = CALIBRATION.updated(reading, TripTime(NOW, False, SAME_BOOT))
    assert updated == ClockCalibration(NOW + 4 - (MINUTES + 10) * 60, MINUTES + 10)
    assert updated.start_of(reading) == NOW


@pytest.mark.parametrize("source", [RECEPTION, VEHICLE_CLOCK])
def test_a_trip_dated_otherwise_teaches_nothing(source):
    when = TripTime(NOW, False, source)
    assert CALIBRATION.updated(ClockReading(0, MINUTES + 1), when) is CALIBRATION
    assert CALIBRATION.updated(None, TripTime(NOW, False, ANCHOR)) is CALIBRATION


def test_an_older_reading_only_counts_when_the_counter_was_reset():
    older = TripTime(CALIBRATION.start_of(ClockReading(0, MINUTES - 5)) + 7, False, ANCHOR)
    assert CALIBRATION.updated(ClockReading(0, MINUTES - 5), older) is CALIBRATION
    after_reset = CALIBRATION.updated(ClockReading(0, 3), TripTime(NOW, False, ANCHOR))
    assert after_reset == ClockCalibration(NOW - 180, 3)
    assert abs(after_reset.offset_s - CALIBRATION.offset_s) > CLOCK_RESET_SECONDS
