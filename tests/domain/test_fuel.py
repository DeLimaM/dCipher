"""What the fuel counter gives: rate, consumption, injected quantity."""

from itertools import pairwise

import pytest

from dcipher.domain.analysis.fuel import (
    L100_SIGNAL,
    LH_PER_CPS,
    MG_PER_STROKE,
    QTY_SIGNAL,
    RATE_SIGNAL,
    CounterFlow,
    CounterRate,
    counter_series,
    counter_total,
)


def test_the_rate_of_the_counter():
    rate = CounterRate()
    out = []
    for i in range(30):
        out += rate.feed(i * 0.5, float(i % 256))
    assert out[-1][1] == pytest.approx(2.0, abs=0.25)


def test_the_rate_falls_to_zero_at_a_cut_off_and_ignores_the_reset():
    rate = CounterRate()
    rate.feed(0.0, 100.0)
    rate.feed(0.5, 101.0)
    after_gap = rate.feed(10.0, 102.0)
    assert (1.5, 0.0) in after_gap and (9.9, 0.0) in after_gap
    reset = rate.feed(11.5, 0.0)  # 102 → 0: reset, not 154 counts
    assert reset[-1][1] < 2.0


def test_the_rate_over_2_s_is_dated_at_the_middle_of_the_window():
    rate = CounterRate()
    out = []
    for i in range(51):  # one count every 0.1 s for 5 s: 10 counts/s
        out += rate.feed(i * 0.1, float(i % 256))
    assert out[0][0] == pytest.approx(0.25) and out[0][1] == pytest.approx(10.0)  # first half window: 0.5 s
    assert out[-1][0] == pytest.approx(3.5) and out[-1][1] == pytest.approx(10.0)  # window 2.5 to 4.5 s
    assert len(out) == 5 and all(a[0] < b[0] for a, b in pairwise(out))  # one point a second, in time order


def test_the_rate_stays_in_time_order_after_a_cut_off():
    rate = CounterRate()
    out = []
    for t, v in ((0.0, 0.0), (0.5, 5.0), (1.0, 10.0), (6.0, 11.0), (6.6, 17.0), (7.6, 27.0)):
        out += rate.feed(t, v)
    times = [t for t, _ in out]
    assert times == sorted(times)
    assert (2.0, 0.0) in out and (5.9, 0.0) in out
    assert out[-1] == (pytest.approx(5.9 + 1.7 / 2), pytest.approx(17 / 1.7))  # window restarted at the cut-off


def test_consumption_uses_the_mean_speed_of_the_window():
    flow = CounterFlow()
    out = []
    for i in range(31):
        t = i * 0.1
        assert flow.feed(t, "speed_can", 40.0 if t < 1.5 else 60.0) == []
        assert flow.feed(t, "rpm_can", 900.0) == []
        out += flow.feed(t, "fuel_counter", float(i))
    rates = [(t, v) for sig, t, v in out if sig == RATE_SIGNAL]
    consumption = [(t, v) for sig, t, v in out if sig == L100_SIGNAL]
    assert len(rates) == len(consumption) == 3
    # 10 counts/s = 2.88 L/h; the last point, at 1.5 s, covers 0.5 to 2.5 s: 10 speeds at 40 km/h, 11 at 60.
    assert consumption[-1][0] == pytest.approx(1.5)
    assert consumption[-1][1] == pytest.approx(2.88 * 100 / ((10 * 40 + 11 * 60) / 21))


def test_no_consumption_stationary_or_without_speed():
    stationary = CounterFlow()
    without_speed = CounterFlow()
    stationary_out, without_out = [], []
    for i in range(31):
        stationary.feed(i * 0.1, "speed_can", 3.0)
        stationary_out += stationary.feed(i * 0.1, "fuel_counter", float(i))
        without_out += without_speed.feed(i * 0.1, "fuel_counter", float(i))
    for out in (stationary_out, without_out):
        assert {sig for sig, _, _ in out} == {RATE_SIGNAL}


def test_a_speed_too_old_is_forgotten():
    flow = CounterFlow()
    flow.feed(0.0, "speed_can", 50.0)
    flow.feed(40.0, "speed_can", 50.0)
    flow.feed(40.0, "fuel_counter", 0.0)
    out = flow.feed(41.0, "fuel_counter", 10.0)
    assert [sig for sig, _, _ in out] == [RATE_SIGNAL, L100_SIGNAL]


def test_the_injected_quantity_uses_the_mean_engine_speed_of_the_window():
    """10 counts/s = 0.8 mL/s = 664 mg/s; at 1500 rpm, 50 injections a second: 13.28 mg per stroke."""
    flow = CounterFlow()
    out = []
    for i in range(31):
        t = i * 0.1
        flow.feed(t, "rpm_can", 1000.0 if t < 1.5 else 2000.0)
        out += flow.feed(t, "fuel_counter", float(i))
    qty = [(t, v) for sig, t, v in out if sig == QTY_SIGNAL]
    assert len(qty) == 3
    # The last point covers 0.5 to 2.5 s: 10 engine speeds at 1000 rpm, 11 at 2000.
    assert qty[-1][1] == pytest.approx(10 * 1992 / ((10 * 1000 + 11 * 2000) / 21))
    assert pytest.approx(13.28) == MG_PER_STROKE * 10 / 1500


def test_the_injected_quantity_is_the_inverse_of_the_injected_flow():
    """The same flow read both ways: fuel_inj_lh of definitions.yaml from the quantity gives the counter flow back."""
    cps, rpm = 7.0, 1800.0
    qty = cps * MG_PER_STROKE / rpm
    assert qty * rpm * 120 / 1000000 / 0.83 == pytest.approx(cps * LH_PER_CPS)


def test_no_injected_quantity_with_the_engine_off_or_without_engine_speed():
    stopped, without_rpm = CounterFlow(), CounterFlow()
    stopped_out, without_out = [], []
    for i in range(31):
        stopped.feed(i * 0.1, "rpm_can", 0.0)
        stopped_out += stopped.feed(i * 0.1, "fuel_counter", float(i))
        without_out += without_rpm.feed(i * 0.1, "fuel_counter", float(i))
    for out in (stopped_out, without_out):
        assert {sig for sig, _, _ in out} == {RATE_SIGNAL}


def test_an_engine_speed_too_old_is_forgotten():
    flow = CounterFlow()
    assert flow.feed(0.0, "coolant_can", 90.0) == []  # neither counter, speed nor engine speed
    flow.feed(0.0, "rpm_can", 900.0)
    flow.feed(40.0, "rpm_can", 900.0)
    flow.feed(40.0, "fuel_counter", 0.0)
    out = flow.feed(41.0, "fuel_counter", 10.0)
    assert [sig for sig, _, _ in out] == [RATE_SIGNAL, QTY_SIGNAL]


def test_the_computed_series_of_a_trip():
    rows = [(i * 0.1, "speed_can", 50.0) for i in range(31)] + [(i * 0.1, "fuel_counter", float(i)) for i in range(31)]
    series = counter_series(sorted(rows))
    assert set(series) == {RATE_SIGNAL, L100_SIGNAL}
    assert series[L100_SIGNAL][1][-1] == pytest.approx(2.88 * 100 / 50)
    assert counter_series([(0.0, "rpm_can", 800.0)]) == {}


def test_the_total_of_the_counter_handles_the_wrap_and_the_reset():
    assert counter_total([250.0, 255.0, 3.0]) == 9.0
    assert counter_total([100.0, 0.0, 2.0]) == 2.0
