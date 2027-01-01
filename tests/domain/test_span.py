"""What the statistics page computes over a part of a trip."""

from array import array

import pytest
from dashdata import DRIVE, T0, curves, kpis, phases, table

from dcipher.domain.analysis.driving import GGCloud, heat_map
from dcipher.domain.analysis.measure_catalog import MEASURE_BY_ID
from dcipher.domain.analysis.series import TripSeries
from dcipher.domain.analysis.span import Span
from dcipher.domain.analysis.totals import MeasureMoments
from dcipher.web.dashboard.presenters import present_heat_map


def columns(curve):
    """The times and the values of a curve, as lists."""
    times, values = curve
    return list(times), list(values)


def test_the_indicators_of_a_trip():
    changes = frozenset({"eco_mode", "pedal_pct", "trip_km", "trip_fuel_l", "fuel_counter"})
    k = kpis(Span(TripSeries(curves(DRIVE), changes), T0, T0 + 60))
    assert k["duration_s"] == 60 and k["moving_s"] == 50 and k["idle_s"] == 10
    assert k["distance_km"] == pytest.approx(0.5)
    assert k["avg_speed_moving"] == pytest.approx(36.0)
    assert k["cut_s"] == 10
    # The 66A counter wins over the injected quantity (0.06 L): 120 counts of 0.080 mL.
    assert k["fuel_source"] == "counter" and k["fuel_calc_l"] == pytest.approx(0.0096)
    assert k["l100_calc"] == pytest.approx(1.92)
    assert k["trip_km_delta"] == 0.0  # 1 Hz grid: the measure at t = 60 s falls outside the span
    assert k["eco_share"] == 1.0
    assert k["counter_counts"] == 120.0


def test_indicators_without_data():
    k = kpis(Span(TripSeries({}), T0, T0 + 10))
    assert k["avg_speed_moving"] is None and k["l100_calc"] is None and k["eco_share"] is None
    assert k["counter_counts"] is None and k["trip_km_delta"] is None and k["fuel_calc_l"] is None


def test_a_change_needs_two_values_no_more():
    trip_km = {"trip_km": ([T0, T0 + 1], [10.0, 10.5])}
    series = TripSeries({name: (array("d", ts), array("d", vs)) for name, (ts, vs) in trip_km.items()})
    assert kpis(Span(series, T0, T0 + 1))["trip_km_delta"] is None  # a single second
    assert kpis(Span(series, T0, T0 + 2))["trip_km_delta"] == 0.5


def test_the_phases_of_a_trip():
    """Stopped engine running, moving, injection cut (before moving), then the gaps without speed or rpm."""
    changes = frozenset({"eco_mode", "pedal_pct", "trip_km", "trip_fuel_l", "fuel_counter"})
    assert phases(Span(TripSeries(curves(DRIVE), changes), T0, T0 + 60)) == [
        [0, 10, "idle"],
        [10, 30, "moving"],
        [40, 10, "cut"],
        [50, 10, "moving"],
    ]
    # Engine stopped, then no rpm: "off" while the last rpm is held (30 s), then "none"; an empty span gives no run.
    rows = [(float(t), "speed_can", 0.0) for t in range(20)] + [(float(t), "rpm_can", 0.0) for t in range(5)]
    assert phases(Span(TripSeries(curves(rows)), T0, T0 + 40)) == [[0, 35, "off"], [35, 5, "none"]]
    assert phases(Span(TripSeries(curves(rows)), T0, T0)) == []


def test_the_actions_of_the_driver():
    # Moving 0-9 s, stopped 10-29 s (engine running), moving 30-39 s, stopped 40-59 s.
    speed = [(float(t), "speed_can", 0.0 if 10 <= t < 30 or t >= 40 else 30.0) for t in range(60)]
    rpm = [(float(t), "rpm_can", 850.0) for t in range(60)]
    # On-change switches: clutch down 8-12 s and 38-41 s (3 = invalid, dropped); reverse once, at 45 s.
    clutch = [(0.0, 1.0), (8.0, 2.0), (12.0, 1.0), (20.0, 3.0), (25.0, 1.0), (38.0, 2.0), (41.0, 1.0)]
    reverse = [(0.0, 1.0), (45.0, 2.0), (50.0, 1.0)]
    rows = speed + rpm + [(t, "clutch_full", v) for t, v in clutch] + [(t, "reverse_gear", v) for t, v in reverse]
    changes = frozenset({"clutch_full", "reverse_gear"})
    k = kpis(Span(TripSeries(curves(rows), changes), T0, T0 + 60))
    assert k["stops"] == 2 and k["longest_idle_s"] == 20
    assert k["clutch_presses"] == 2 and k["clutch_s"] == 4 + 3 and k["reverse_count"] == 1
    # A selection starting while reverse is engaged: the press happened before, it is not counted.
    assert kpis(Span(TripSeries(curves(rows), changes), T0 + 46, T0 + 60))["reverse_count"] == 0
    # Starting before the press, on a switch sent only when it moves: the state at the start is known.
    assert kpis(Span(TripSeries(curves(rows), changes), T0 + 44, T0 + 60))["reverse_count"] == 1
    assert kpis(Span(TripSeries(curves(rows), changes), T0 + 30, T0 + 60))["clutch_presses"] == 1


def test_the_actions_without_switches():
    k = kpis(Span(TripSeries(curves([(float(t), "speed_can", 30.0) for t in range(10)])), T0, T0 + 10))
    assert k["clutch_presses"] is None and k["clutch_s"] is None and k["reverse_count"] is None
    assert k["stops"] == 0 and k["longest_idle_s"] == 0
    # Creeping in traffic: a 4 s dip below 1 km/h is no stop, a 5 s one is.
    for stop_range, expected in ((range(2, 6), 0), (range(2, 7), 1)):
        rows = [(float(t), "speed_can", 0.0 if t in stop_range else 5.0) for t in range(10)]
        assert kpis(Span(TripSeries(curves(rows)), T0, T0 + 10))["stops"] == expected


def test_fuel_from_the_injected_quantity_without_the_counter():
    without_counter = [r for r in DRIVE if r[1] != "fuel_counter"]
    k = kpis(Span(TripSeries(curves(without_counter), frozenset({"eco_mode", "pedal_pct"})), T0, T0 + 60))
    assert k["fuel_source"] == "injection" and k["fuel_calc_l"] == pytest.approx(0.06)
    assert k["l100_calc"] == pytest.approx(12.0) and k["counter_counts"] is None


def test_fuel_from_the_counter_when_the_quantity_is_not_read():
    rows = [(float(t), "speed_can", 36.0) for t in range(0, 101)] + [
        (float(t), "fuel_counter", t * 2.0) for t in range(0, 101)
    ]
    k = kpis(Span(TripSeries(curves(rows), frozenset({"fuel_counter"})), T0, T0 + 100))
    assert k["fuel_source"] == "counter" and k["fuel_calc_l"] == pytest.approx(200 * 0.080 / 1000)
    assert k["l100_calc"] == pytest.approx(100 * 0.016 / 1.0)


def test_a_cut_off_seen_from_the_quantity_if_there_is_one():
    rows = [(float(t), "rpm_can", 1500.0) for t in range(10)] + [(float(t), "fuel_qty_mg", 0.0) for t in range(5)]
    rows += [(float(t), "fuel_qty_mg", 8.0) for t in range(5, 10)] + [(float(t), "load", 50.0) for t in range(10)]
    assert kpis(Span(TripSeries(curves(rows)), T0, T0 + 10))["cut_s"] == 5


def test_a_cut_off_seen_from_the_counter_before_the_quantity():
    """The fuel counter's rate first: still counter, cut-off, whatever the value of the quantity polled in an older
    trip."""
    rows = [(float(t), "rpm_can", 1500.0) for t in range(10)] + [(float(t), "fuel_qty_mg", 8.0) for t in range(10)]
    rows += [(float(t), "fuel_rate_cps", 0.0 if t < 3 else 5.0) for t in range(10)]
    assert kpis(Span(TripSeries(curves(rows)), T0, T0 + 10))["cut_s"] == 3
    assert phases(Span(TripSeries(curves(rows)), T0, T0 + 10))[0] == [0, 3, "cut"]


def test_the_heat_map():
    torque = MEASURE_BY_ID["torque"]
    grid = present_heat_map(heat_map(torque, [1000.0, 1000.0, 100.0, None, 99999.0], [10.0, 10.0, 50.0, 1.0, 30.0]))
    assert grid["max"] == 2 and grid["y_min"] == 10.0
    assert grid["cells"][0][4] == 2 and grid["cells"][-1][-1] == 1
    assert heat_map(torque, [100.0], [1.0]) is None
    assert present_heat_map(heat_map(torque, [1000.0], [5.0]))["max"] == 1  # a single value in y


def test_the_g_g_cloud():
    """Cells of 0.02 g counted in seconds, and the radius holding 95 % of the time."""
    lat = [0.0] * 19 + [0.3, None]
    long = [0.0] * 19 + [-0.4, 0.1]
    gg = GGCloud.of(lat, long)
    assert gg.step == 0.02 and gg.cells == [[0, 0, 19], [15, -20, 1]]
    assert gg.p95 == pytest.approx(0.5)
    assert GGCloud.of([None], [0.1]) is None


def test_accelerations_are_counted_without_the_jolts():
    """A pothole of one sample in a bend is no record, for a trip as for all; the samples stay as recorded."""
    t = [T0 + i * 0.05 for i in range(400)]
    lat = [0.0] * 100 + [0.4] * 100 + [1.17] + [0.4] * 99 + [0.0] * 100
    series = TripSeries({"lat_g": (t, lat), "rpm_can": (t, lat)}, frozenset({"lat_g", "rpm_can"}))
    span = Span(series, T0, t[-1])
    rows = {row.measure.id: row for row in span.table()}
    assert rows["rpm"].stats.max == 1.17
    assert 0.4 < rows["lat_g"].stats.max < 0.5 and rows["lat_g"].stats.min == 0.0
    assert rows["lat_g"].stats.max_ts == pytest.approx(t[200], abs=0.051)
    moments = MeasureMoments.of(span, rows["lat_g"])
    assert (moments.min, moments.max) == (rows["lat_g"].stats.min, rows["lat_g"].stats.max)
    assert max(series.samples["lat_g"][1]) == 1.17
    lateral = MEASURE_BY_ID["lat_g"]
    ts, vs = series.counted(lateral, lateral.sources[0])
    assert len(ts) == 400 and vs[0] == 0.0 and vs[150] == pytest.approx(0.4) and vs[100] == pytest.approx(0.22)
    empty = TripSeries({"lat_g": ([], [])})
    assert empty.counted(lateral, lateral.sources[0]) == ([], [])
    alone = TripSeries({"lat_g": ([T0], [0.3])})
    assert list(alone.counted(lateral, lateral.sources[0])[1]) == [0.3]


def test_states_stay_out_of_the_statistics():
    series = {"reverse_gear": ([T0], [2.0]), "steering_angle": ([T0, T0 + 5], [-10.0, 30.0])}
    lines = table(TripSeries(series), T0, T0 + 10)
    assert "reverse" not in lines and lines["steering_angle"]["max"] == 30.0


def test_the_brake_is_capped_in_the_statistics():
    # 5 s at 30 %, then 15 s above the ceiling, which count as 100 %.
    series = {"brake_pressure": ([T0, T0 + 5], [60.0, 250.0])}
    lines = table(TripSeries(series), T0, T0 + 20)
    assert lines["brake"]["min"] == 30.0 and lines["brake"]["max"] == 100
    assert lines["brake"]["median"] == 100 and lines["brake"]["mean"] == 82.5


def test_the_brake_is_zero_with_the_foot_off():
    """Raw 0 and 1 alternate with the foot off: 0 %, in the statistics too; 2 is a pressure."""
    source = MEASURE_BY_ID["brake"].sources[0]
    series = {"brake_pressure": ([T0, T0 + 1, T0 + 2, T0 + 3], [0.0, 1.0, 0.0, 1.0])}
    assert columns(TripSeries(series).of_source(source)) == ([T0, T0 + 1, T0 + 2, T0 + 3], [0.0] * 4)
    row = table(TripSeries(series, frozenset({"brake_pressure"})), T0, T0 + 10)["brake"]
    assert (row["min"], row["max"], row["mean"]) == (0.0, 0.0, 0.0)
    pressed = {"brake_pressure": ([T0, T0 + 5], [1.0, 2.0])}
    row = table(TripSeries(pressed, frozenset({"brake_pressure"})), T0, T0 + 10)["brake"]
    assert (row["min"], row["max"], row["mean"]) == (0.0, 1.0, 0.5)
    # Nothing to change: the series is the same object.
    clean = {"brake_pressure": ([T0, T0 + 1], [0.0, 60.0])}
    assert TripSeries(clean).of_source(source) is clean["brake_pressure"]
