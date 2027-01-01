"""The description of a trip, for the trip list and Diagnostics."""

from array import array

import pytest
from dashdata import T0, curves

from dcipher.domain import describing
from dcipher.domain.dating import TripOrigin
from dcipher.domain.decoding import DecodedTrip, recorded_signals
from dcipher.domain.describing import MAX_EVENTS, describe, diagnose, utc_iso
from dcipher.domain.signals.decoder import Event

ROAD = [(float(t), "speed_can", 72.0) for t in range(61)] + [(float(t), "fuel_inj_lh", 7.2) for t in range(61)]


@pytest.fixture
def described(defs):
    """The description of a trip of (seconds, signal, value) rows and (seconds, kind, detail) events."""

    def describe_rows(rows, events=()):
        return describe("trip", decoded(defs, rows, events), defs, "revision")

    return describe_rows


def decoded(defs, rows, events=()):
    samples = {name: (array("d", times), array("d", values)) for name, (times, values) in curves(rows).items()}
    logged = [Event(T0 + t, kind, detail) for t, kind, detail in events]
    return DecodedTrip(TripOrigin(T0), recorded_signals(defs), samples, logged, 60.0)


def test_utc_iso():
    assert utc_iso(0) == "1970-01-01T00:00:00.000+00:00"


def test_the_line_of_a_trip(described):
    cold = [(0.0, "eco_mode", 1.0), (5.0, "eco_mode", 2.0), (0.0, "coolant_can", 24.0), (1.0, "coolant_can", 25.0)]
    trip = described(cold + ROAD, [(1.0, "bus_off", "")])
    assert (trip.kind, trip.top_speed, trip.eco, trip.coolant_start) == ("trip", 72.0, "mixed", 24.0)
    assert trip.distance_km == pytest.approx(1.2) and trip.l100 == pytest.approx(10.0)
    assert (trip.t0, trip.t1, trip.duration_s, trip.samples, trip.events) == (T0, T0 + 60, 60.0, 126, 1)


def test_a_stationary_test_and_an_empty_recording(described):
    stopped = described([(0.0, "speed_can", 0.0), (1.0, "speed_can", 0.0), (0.0, "eco_mode", 2.0)])
    assert (stopped.kind, stopped.eco, stopped.l100) == ("stopped", "normal", None)
    empty = described([])
    assert (empty.kind, empty.eco, empty.coolant_start, empty.t0, empty.start) == ("empty", None, None, None, 0.0)


def test_the_consumption_comes_from_the_counter_before_the_injected_quantity(described):
    counter = [(float(t), "fuel_counter", float(t * 2 % 256)) for t in range(61)]
    assert described(ROAD + counter).l100 == pytest.approx(100 * 120 * 0.080 / 1000 / 1.2)


def test_the_coolant_byte_sent_at_key_on_is_no_temperature(described):
    assert described([(0.0, "coolant_can", 215.0), (1.0, "coolant_can", 31.0)]).coolant_start == 31.0


@pytest.mark.parametrize(
    ("asked", "window"),
    [
        ((None, None), (0, 60)),
        ((10.0, 20.0), (10, 20)),
        ((-5.0, 1e9), (0, 60)),
        ((30.0, 20.0), (30, 30)),
        ((None, 20.0), (0, 20)),
    ],
)
def test_a_part_of_a_trip_stays_inside_it(described, asked, window):
    assert described(ROAD).window(*asked) == (T0 + window[0], T0 + window[1])


# ------------------------------------------------------------ requests that went silent ----


def test_requests_that_answered_then_went_silent(described):
    """Paused by the board, or removed after an answer by an older one. One that never answered is not listed."""
    boost = [(float(t), "boost_mbar", 1500.0) for t in range(0, 30)]
    events = [
        (3.0, "signal_dropped", "01005e"),  # never answered: a PID the engine computer does not support
        (35.0, "signal_dropped", "222401"),  # boost_mbar, after 30 s of answers
        (36.0, "signal_dropped", "unknown"),
        (40.0, "poll_paused", "01000b"),
        (41.0, "poll_paused", "010010"),
        (52.5, "poll_resumed", "01000b0700"),
        (53.0, "poll_resumed", "0100040500"),  # was not paused in this trip: ignored
        (55.0, "poll_unsent", "010010"),  # the board could not send for 2 s: too short to report
        (57.0, "poll_sent_again", "0100100400"),
        (58.0, "poll_sent_again", "0100100400"),  # without a refusal before it: ignored
        (60.0, "poll_paused", "01000b"),  # the same request, a second time
        (70.0, "poll_unsent", "222401"),
        (78.5, "poll_sent_again", "2224021100"),
        (80.0, "poll_unsent", "222401"),  # never sent again
    ]
    assert [silence.to_json() for silence in described(boost, events).silenced] == [
        {"kind": "dropped", "request": "222401", "signal": "boost_mbar", "from": 35.0, "to": None},
        {"kind": "paused", "request": "01000b", "signal": "map_kpa", "from": 40.0, "to": 52.5},
        {"kind": "paused", "request": "010010", "signal": "maf", "from": 41.0, "to": None},
        {"kind": "paused", "request": "01000b", "signal": "map_kpa", "from": 60.0, "to": None},
        {"kind": "unsent", "request": None, "signal": None, "from": 70.0, "to": 78.5},
        {"kind": "unsent", "request": None, "signal": None, "from": 80.0, "to": None},
    ]
    assert described(boost).silenced == []


def test_a_request_that_answered_once_is_reported(described):
    (silence,) = described([(1.0, "boost_mbar", 1500.0)], [(31.0, "signal_dropped", "222401")]).silenced
    assert (silence.signal, silence.start) == ("boost_mbar", 30.0)


def test_the_poller_of_the_laptop_names_the_signal(described):
    boost = [(float(t), "boost_mbar", 1500.0) for t in range(0, 30)]
    (silence,) = described(boost, [(31.0, "signal_dropped", "boost_mbar")]).silenced
    assert (silence.kind, silence.signal) == ("dropped", "boost_mbar")


def test_a_pause_without_a_known_signal(described):
    """A request too short to name a signal: the pause is reported, without a signal."""
    (silence,) = described([(0.0, "maf", 8.0)], [(1.0, "poll_paused", "22")]).silenced
    assert (silence.request, silence.signal) == ("22", None)


# ------------------------------------------------------------ fields never seen changing ----


@pytest.mark.parametrize(
    ("values", "seen"),
    [
        ([1.0, 2.0, 1.0], ["passenger_door"]),
        ([0.0, 1.0, 3.0], []),  # unavailable (0) and invalid (3) around a wake-up: one valid state only
        ([1.0, 1.0], []),
    ],
)
def test_a_field_is_seen_once_it_takes_two_valid_values(described, values, seen):
    assert described([(float(t), "passenger_door", value) for t, value in enumerate(values)]).seen == seen


def test_without_known_valid_values_every_value_counts(described, monkeypatch):
    monkeypatch.setattr(describing, "VALID_RAW", {})
    assert described([(0.0, "hood", 0.0), (1.0, "hood", 3.0)]).seen == ["hood"]


# ------------------------------------------------------------ Diagnostics ----


def test_diagnostics_count_the_events_and_the_missed_answers(defs):
    rows = [(float(t), "map_kpa", 150.0) for t in range(61)] + [(0.0, "eco_mode", 1.0)]
    found = diagnose(decoded(defs, rows, [(5.0, "miss", "map_kpa"), (6.0, "miss", "map_kpa"), (7.0, "bus_off", "")]))
    assert found.counts == {"miss": 2, "bus_off": 1} and found.misses == {"map_kpa": 2}
    assert [(event.t, event.kind) for event in found.events] == [(7.0, "bus_off"), (6.0, "miss"), (5.0, "miss")]
    rates = {rate.name: rate.rate for rate in found.rates}
    assert rates == {"map_kpa": pytest.approx(61 / 60), "eco_mode": None}  # a single instant has no rate


def test_diagnostics_list_the_latest_events_only(defs):
    events = [(float(t), "miss", "maf") for t in range(MAX_EVENTS + 5)]
    found = diagnose(decoded(defs, [(0.0, "maf", 1.0)], events))
    assert len(found.events) == MAX_EVENTS and found.events[-1].t == 5.0 and found.counts["miss"] == MAX_EVENTS + 5
