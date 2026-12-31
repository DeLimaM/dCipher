"""The sum of the trips, for the All trips page."""

import pytest
from dashdata import DRIVE, T0, curves, described, measures, stats_of, summary

from dcipher.domain.analysis.driving import fine_cells, heat_map_of_cells
from dcipher.domain.analysis.measure_catalog import MEASURE_BY_ID
from dcipher.domain.analysis.series import TripSeries
from dcipher.domain.analysis.span import Span
from dcipher.domain.analysis.totals import TripTotals
from dcipher.web.dashboard.presenters import present_heat_map

# A second trip in listen-only mode: broadcast frames, fuel from counter 66A, normal mode.
LISTEN_ONLY = [
    *[(float(t), "rpm_can", 2000.0) for t in range(0, 121)],
    *[(float(t), "speed_can", 72.0) for t in range(0, 121)],
    *[(float(t), "torque_can", 100.0) for t in range(0, 121)],
    *[(float(t), "fuel_counter", float(t * 2 % 256)) for t in range(0, 121)],
    (0.0, "eco_mode", 2.0),
]
WITHOUT_COUNTER = [row for row in DRIVE if row[1] != "fuel_counter"]
CHANGES_A = frozenset({"eco_mode", "pedal_pct", "trip_km", "trip_fuel_l", "fuel_counter"})
CHANGES_B = frozenset({"rpm_can", "speed_can", "torque_can", "fuel_counter", "eco_mode"})


def two_trips():
    # A without its 66A counter: its fuel comes from the injected quantity.
    a = Span(TripSeries(curves(WITHOUT_COUNTER), CHANGES_A), T0, T0 + 60)
    b = Span(TripSeries(curves(LISTEN_ONLY, T0 + 1000), CHANGES_B), T0 + 1000, T0 + 1120)
    return [(described("A", T0, "a"), TripTotals.of(a)), (described("B", T0 + 1000, "b"), TripTotals.of(b))]


def test_the_indicators_of_two_trips_add_up():
    whole = summary(two_trips())
    k = whole["totals"]
    assert k["trips"] == 2 and k["duration_s"] == 180 and k["moving_s"] == 170 and k["idle_s"] == 10
    assert k["distance_km"] == pytest.approx(0.5 + 2.4)
    assert k["avg_speed_moving"] == pytest.approx(2.9 / (170 / 3600))
    # Fuel: injected quantity for A (0.06 L), 240 counts of 66A for B.
    assert k["fuel_l"] == pytest.approx(0.06 + 240 * 0.080 / 1000)
    assert k["fuel_sources"] == {"injection": 1, "counter": 1} and k["fuel_km"] == pytest.approx(2.9)
    assert k["l100"] == pytest.approx(100 * k["fuel_l"] / 2.9)
    assert k["eco_share"] == pytest.approx(60 / 180)  # time-weighted: 60 s in eco out of 180
    assert [(r["id"], r["top_speed"], r["eco_known_s"]) for r in whole["trips"]] == [("A", 36.0, 60), ("B", 72.0, 120)]


def test_the_heat_maps_add_up():
    whole = summary(two_trips())
    grid = whole["heatmap"]
    assert grid["y_label"] == "Torque (Nm)" and grid["trips"] == 2
    assert sum(map(sum, grid["cells"])) == 180 and len(grid["cells"]) <= 16


def test_the_measures_are_weighted_and_their_extremes_located():
    trips = two_trips()
    whole = summary(trips)
    lines = {r["id"]: r for r in whole["table"]}
    rpm = lines["rpm"]
    a = stats_of(*curves(DRIVE)["rpm_can"], T0, T0 + 60)
    assert rpm["mean"] == pytest.approx((a["mean"] * a["covered_s"] + 2000 * 120) / (a["covered_s"] + 120))
    assert rpm["covered_s"] == pytest.approx(a["covered_s"] + 120)
    assert (rpm["min"], rpm["min_trip"], rpm["min_t"]) == (800.0, "A", 0.0)
    assert (rpm["max"], rpm["max_trip"], rpm["max_t"]) == (2000.0, "B", 0.0)
    later = summary([(described("C", T0 - 0.00049, "c"), trips[0][1])])["table"]
    # To the thousandth, like the times sent to the page.
    assert {r["id"]: r for r in later}["rpm"]["max_t"] == 60.0
    assert rpm["trips"] == 2 and rpm["stddev"] > a["stddev"]
    assert lines["boost"]["trips"] == 1 and lines["boost"]["unit"] == "bar"
    assert "eco" not in lines
    assert [r["id"] for r in whole["table"]] == [m["id"] for m in measures.MEASURES if m["id"] in lines]


def test_no_trip():
    whole = summary([])
    assert whole["totals"]["trips"] == 0 and whole["trips"] == [] and whole["table"] == []
    assert whole["heatmap"] is None and whole["totals"]["l100"] is None and whole["totals"]["fuel_l"] is None
    assert whole["totals"]["avg_speed_moving"] is None and whole["totals"]["eco_share"] is None


def test_fine_cells_are_grouped_without_overlap():
    torque = MEASURE_BY_ID["torque"]  # fine rows of 5 Nm
    cells = fine_cells(torque, [1000.0, 1000.0, 2100.0, 100.0, None, 99999.0], [12.0, 13.0, -7.0, 50.0, 1.0, 0.0])
    assert cells == {(4, 2): 2, (8, -2): 1, (19, 0): 1}  # below 300 rpm or without a value: nothing
    grid = present_heat_map(heat_map_of_cells(torque, cells))
    assert (grid["y_min"], grid["y_step"], len(grid["cells"]), grid["max"]) == (-10.0, 5.0, 5, 2)
    assert grid["cells"][4][4] == 2 and grid["cells"][0][8] == 1
    large = present_heat_map(heat_map_of_cells(torque, {(0, -9): 3, (1, 40): 4}))  # 50 fine cells: grouped by 4
    assert len(large["cells"]) == 13 and large["y_step"] == 20.0 and large["y_min"] == -45.0
    assert sum(map(sum, large["cells"])) == 7
    assert heat_map_of_cells(torque, {}) is None


def test_the_percentiles_of_the_sum():
    lines = {r["id"]: r for r in summary(two_trips())["table"]}
    rpm = lines["rpm"]
    # A: 800 to 1,390 rpm, one second each; B: 2,000 rpm for 120 s. 25 rpm cells.
    assert rpm["median"] == 2000.0 and rpm["p95"] == 2000.0
    assert rpm["p05"] == 875.0  # 9th second of A: 880 rpm, middle of its cell
    assert lines["speed"]["p05"] <= lines["speed"]["median"] <= lines["speed"]["p95"]
