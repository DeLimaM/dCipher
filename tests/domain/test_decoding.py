"""A recording turned into samples and events."""

import pytest
from conftest import segment

from dcipher.domain.dating import SAME_BOOT, VEHICLE_CLOCK, TripOrigin
from dcipher.domain.decoding import decode_trip
from dcipher.domain.recording import ClockReading, TripEvent, TripFrame

START = 1_800_000_000.0
ORIGIN = TripOrigin(START, source=SAME_BOOT)


def speed(kmh):
    return TripFrame(0, 0x354, round(kmh * 100).to_bytes(2, "big"))


def decode(defs, records, origin=ORIGIN):
    return decode_trip([(START + t, record) for t, record in records], origin, defs)


def test_answers_and_frames_give_samples(defs):
    answers = [(1.0, TripFrame(0, 0x7E8, data)) for data in segment(b"\x41\x10\x03\x20")]
    trip = decode(defs, [(0.0, speed(40)), *answers, (2.0, speed(40)), (3.0, speed(41))])
    assert {name: (list(ts), list(vs)) for name, (ts, vs) in trip.samples.items()} == {
        "speed_can": ([START, START + 3], [40.0, 41.0]),
        "maf": ([START + 1], [8.0]),
    }
    assert (trip.count, trip.first, trip.last, trip.duration_s) == (3, START, START + 3, 3.0)
    assert trip.events == []


def test_the_frames_of_other_senders_are_not_answers(defs):
    request = [(0.0, TripFrame(0, 0x7E0, data)) for data in segment(b"\x41\x10\x03\x20")]
    assert decode(defs, request).samples == {}


def test_events_are_kept_but_the_time_anchor(defs):
    records = [
        (0.0, TripEvent(0, "time_anchor", bytes(8).hex())),
        (1.0, TripEvent(0, "bus_off", "00")),
        (9.0, TripEvent(0, "poll_paused", "01000b")),  # after the last frame: the trip is not longer for it
    ]
    trip = decode(defs, [*records[:2], (2.0, speed(1)), records[2]])
    assert [(event.ts - START, event.kind) for event in trip.events] == [(1.0, "bus_off"), (9.0, "poll_paused")]
    assert trip.duration_s == 2.0


@pytest.mark.parametrize(
    ("origin", "remark"),
    [
        (TripOrigin(START, truncated=True, source=SAME_BOOT), (2.0, "truncated_trip")),
        (TripOrigin(START, approximate=True), (0.0, "time_approx")),
        (TripOrigin(START, source=VEHICLE_CLOCK), (0.0, "time_vehicle_clock")),
    ],
)
def test_the_events_say_what_is_uncertain_in_the_date_and_the_end(defs, origin, remark):
    trip = decode(defs, [(1.0, TripEvent(0, "bus_off", "")), (2.0, speed(1))], origin)
    assert sorted((event.ts - START, event.kind) for event in trip.events) == sorted([remark, (1.0, "bus_off")])
    assert trip.events == sorted(trip.events, key=lambda event: event.ts)


def test_the_first_reading_of_the_vehicle_counter_is_kept(defs):
    counter = [TripFrame(ms, 0x350, b"\x00" + (ms + 7).to_bytes(3, "big") + bytes(4)) for ms in (1000, 2000)]
    trip = decode(defs, [(0.0, speed(1)), (1.0, counter[0]), (2.0, counter[1])])
    assert trip.clock_reading == ClockReading(1000, 1007)


def test_the_source_of_a_signal_says_where_the_car_gives_it(defs):
    sources = {signal.name: signal.source for signal in decode(defs, []).signals}
    assert sources["maf"] == "01:10" and sources["boost_mbar"] == "22:2401"
    assert sources["boost_kpa"].startswith("derived:") and sources["eco_mode"].startswith("can:5DE:")
