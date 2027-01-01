"""Where trips start and end, from frames, then from the captures of the archive."""

from dataclasses import dataclass, replace

import pytest

from dcipher.domain.cutting import CUT_AFTER_S, ArchiveCutter, Cut, ResumePoint, TripCutter
from dcipher.domain.dating import ANCHOR, CHAINED, RECEPTION, SAME_BOOT, VEHICLE_CLOCK, Arrival, ClockCalibration
from dcipher.domain.recording import TIME_ANCHOR, RecordingHeader, TripEvent, TripFrame

RPM = 0x186
NOW = 1_800_000_000.0
MINUTES = 5_000_000
CALIBRATION = ClockCalibration(NOW - MINUTES * 60, MINUTES)
WITHOUT_TIME = Arrival(0, 0, NOW)


def rpm(value):
    return (value * 8).to_bytes(2, "big") + bytes(6)


# ------------------------------------------------------------ the rule ----


def test_a_trip_starts_at_the_first_engine_speed():
    cutter = TripCutter()
    assert cutter.feed(1.0, 0x354, b"\x00\x00") == []
    assert cutter.feed(2.0, RPM, rpm(0)) == []
    assert cutter.feed(3.0, RPM, rpm(299)) == []
    assert cutter.feed(4.0, RPM, rpm(800)) == [Cut(True, 4.0)]
    assert cutter.feed(4.1, RPM, rpm(800)) == []


def test_an_engine_speed_frame_too_short_is_ignored():
    cutter = TripCutter()
    assert cutter.feed(1.0, RPM, b"\xff") == [] and not cutter.in_trip


def test_start_stop_does_not_cut():
    cutter = TripCutter()
    cutter.feed(0.0, RPM, rpm(800))
    assert cutter.feed(CUT_AFTER_S - 0.1, RPM, rpm(0)) == []
    assert cutter.feed(CUT_AFTER_S - 0.05, RPM, rpm(800)) == [] and cutter.in_trip


def test_the_engine_off_long_enough_ends_the_trip():
    cutter = TripCutter()
    cutter.feed(10.0, RPM, rpm(800))
    assert cutter.feed(10.0 + CUT_AFTER_S, RPM, rpm(0)) == [Cut(False, 10.0)]
    assert not cutter.in_trip


def test_missing_data_then_a_new_start_make_two_trips():
    cutter = TripCutter()
    cutter.feed(10.0, RPM, rpm(800))
    assert cutter.feed(500.0, RPM, rpm(800)) == [Cut(False, 10.0), Cut(True, 500.0)]


def test_time_going_back_is_not_stitched_together():
    cutter = TripCutter()
    cutter.feed(100.0, RPM, rpm(800))
    assert cutter.feed(50.0, RPM, rpm(800)) == [Cut(False, 100.0), Cut(True, 50.0)]


def test_forced_stop():
    cutter = TripCutter()
    assert cutter.stop() is None
    cutter.feed(7.0, RPM, rpm(800))
    assert cutter.stop() == Cut(False, 7.0) and cutter.stop() is None


# ------------------------------------------------------------ the captures of the archive ----


@dataclass
class Capture:
    """A capture of the archive, in memory."""

    name: str
    records: list
    arrival: Arrival = WITHOUT_TIME
    boot: int = 7
    start_ms: int = 1000
    truncated: bool = False

    @property
    def header(self):
        return RecordingHeader("listen", self.boot, 1, self.start_ms, "test")

    def __iter__(self):
        return iter(self.records)


def engine_on(*seconds):
    return [TripFrame(round(s * 1000), RPM, rpm(1600)) for s in seconds]


def driving(length_s):
    """Engine running, one frame a second from 0 to `length_s`."""
    return engine_on(*range(length_s + 1))


def anchor_at(second, start):
    """The board learns the time `second` seconds after its capture started at `start`."""
    return TripEvent(second * 1000, TIME_ANCHOR, round((start + second) * 1000).to_bytes(8, "little").hex())


def minute_counter(minutes=MINUTES):
    return TripFrame(0, 0x350, b"\x00" + minutes.to_bytes(3, "big") + bytes(4))


def cut(captures, resume=None, calibration=CALIBRATION):
    cutter = ArchiveCutter(calibration)
    cutter.cut(captures, resume)
    return cutter


def spans(captures, calibration=CALIBRATION):
    return cut(captures, calibration=calibration).spans


def times(span):
    return [record.ms for record in span.records()]


def test_a_trip_keeps_everything_from_the_first_engine_speed_to_a_few_seconds_after_the_last():
    before = TripFrame(500, 0x123, b"\x01")
    during = TripFrame(1500, 0x123, b"\x02")
    after = [TripFrame(2000 + ms, 0x123, b"\x03") for ms in (4900, 5100)]
    capture = Capture("1", [before, *engine_on(1), during, *engine_on(2), *after], Arrival(7, 61_000, NOW))
    (span,) = spans([capture])
    assert times(span) == [0, 500, 1000, 5900]
    assert span.origin == (NOW - 60 + 1, False, SAME_BOOT, False)
    assert span.header.start_uptime_ms == 2000 and span.key == "1-1000"


def test_a_capture_without_the_engine_makes_no_trip():
    assert spans([Capture("1", [TripFrame(0, 0x123, b"\x01")])]) == [] and spans([]) == []


def test_a_board_restarted_on_the_road_goes_on_with_the_same_trip():
    """B arrives after another restart: dated by the minute counter alone, it follows A if the counter agrees."""
    a = Capture("1", driving(60), Arrival(7, 71_000, NOW))
    b = Capture("2", [minute_counter(), *driving(60)], Arrival(9, 5_000, NOW), boot=8)
    c = Capture("3", driving(60), Arrival(9, 71_000, NOW + 128), boot=9)
    start_b = NOW - 70 + 60 + 4  # restart, then bus open again
    late_counter = ClockCalibration(start_b + 13 - MINUTES * 60, MINUTES)
    (span,) = spans([a, b, c], late_counter)
    assert [start for _, start in span.captures] == [NOW - 70, start_b, NOW + 58]
    assert times(span)[60:63] == [60_000, 64_000, 64_000]  # the counter frame, then the engine: no gap, no overlap


def test_a_board_off_longer_than_a_restart_starts_another_trip():
    a = Capture("1", driving(60), Arrival(7, 71_000, NOW))
    b = Capture("2", [minute_counter(), *driving(60)], Arrival(9, 5_000, NOW + 3600), boot=8)
    ten_minutes_later = ClockCalibration(NOW + 600 - MINUTES * 60, MINUTES)
    first, second = spans([a, b], ten_minutes_later)
    assert second.when == (NOW + 600, False, VEHICLE_CLOCK) and first.when.source == SAME_BOOT


def test_captures_of_one_boot_are_never_chained():
    a = Capture("1", driving(60), Arrival(7, 71_000, NOW))
    b = Capture("2", [minute_counter(), *driving(60)], Arrival(9, 5_000, NOW), start_ms=200_000)
    (span,) = spans([a, b], ClockCalibration(NOW + 20 - MINUTES * 60, MINUTES))
    assert [start for _, start in span.captures] == [NOW - 70, NOW + 20]


def test_a_capture_with_an_uncertain_date_joins_no_other():
    """Without the board's time nor the car's: dated as if it had just ended, over the capture that follows."""
    unknown = Capture("1", driving(60), Arrival(9, 91_000, NOW))
    known = Capture("2", driving(60), Arrival(9, 91_000, NOW), boot=9)
    first, second = spans([unknown, known])
    assert first.when == (NOW - 60, True, RECEPTION) and second.when == (NOW - 90, False, SAME_BOOT)
    assert len(times(first)) == len(times(second)) == 61


def test_a_capture_that_starts_before_the_end_of_the_previous_one_joins_no_other():
    a = Capture("1", driving(60), Arrival(7, 71_000, NOW))
    b = Capture("2", driving(60), Arrival(8, 51_000, NOW), boot=8)
    assert [len(times(span)) for span in spans([a, b])] == [61, 61]


def test_the_time_anchor_wins_over_every_other_date():
    start = NOW - 200
    capture = Capture("1", [*driving(20), anchor_at(20, start), *engine_on(21)], Arrival(7, 21_000, NOW))
    (span,) = spans([capture])
    assert span.when == (start, False, ANCHOR)


def test_a_trip_is_marked_as_cut_by_a_power_loss_only_if_the_cut_is_in_it():
    engine_until_the_end = Capture("1", driving(60), truncated=True)
    (span,) = spans([engine_until_the_end])
    assert len(times(span)) == 61 and span.origin.truncated
    long_after = Capture("1", [*driving(60), TripFrame(600_000, 0x123, b"\x01")], truncated=True)
    (span,) = spans([long_after])
    assert len(times(span)) == 61 and not span.origin.truncated


# ------------------------------------------------------------ starting again from a capture ----


def three_trips():
    """Three captures of three boots, an hour apart, each with one trip."""
    return [
        Capture(str(k), driving(60), Arrival(k, 71_000, NOW + 3600 * k), boot=k)  # sent during its own boot
        for k in (1, 2, 3)
    ]


def test_starting_again_finds_the_last_trips_with_the_same_dates():
    captures = three_trips()
    whole = cut(captures)
    assert whole.resume == ResumePoint("2", whole.spans[1].when)  # 3 may still receive its time anchor
    again = cut(captures[1:], whole.resume)
    assert [(s.key, s.when) for s in again.spans] == [(s.key, s.when) for s in whole.spans[1:]]
    assert again.resume == whole.resume


def test_a_capture_that_holds_its_time_anchor_is_settled():
    captures = three_trips()
    captures[2].records.append(anchor_at(60, NOW))
    assert cut(captures).resume.capture == "3"


def test_no_start_in_the_middle_of_a_trip():
    a = Capture("1", driving(60), Arrival(7, 71_000, NOW))
    b = Capture("2", [*driving(60), anchor_at(60, NOW - 6)], Arrival(8, 61_000, NOW + 54), boot=8)
    found = cut([a, b])
    assert len(found.spans) == 1 and found.resume.capture == "1"


def test_the_first_capture_keeps_the_date_that_chaining_gave_it():
    """Started again from B, nothing shows any more that it follows A."""
    b = Capture("2", [minute_counter(), *driving(60)], Arrival(9, 5_000, NOW), boot=8)
    chained = ResumePoint("2", spans([b])[0].when._replace(start=NOW - 6, source=CHAINED))
    (span,) = cut([b], chained).spans
    assert (span.when.start, span.when.source) == (NOW - 6, CHAINED)
    anchored = replace(b, records=[*b.records, anchor_at(60, NOW - 8)])
    (span,) = cut([anchored], chained).spans
    assert (span.when.start, span.when.source) == (NOW - 8, ANCHOR)


@pytest.mark.parametrize("found_later", [1, 30, 61])
def test_a_trip_keeps_its_key_while_its_capture_grows(found_later):
    records = [TripFrame(0, 0x123, b"\x01"), *engine_on(*range(1, 61))]
    (part,), (whole,) = spans([Capture("5", records[: found_later + 1])]), spans([Capture("5", records)])
    assert part.key == whole.key == "5-1000"
