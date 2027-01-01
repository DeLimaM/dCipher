"""Statistics of a signal weighted by time, and values held on a grid."""

import math

import pytest
from dashdata import stats_of

from dcipher.domain.analysis.series import TripSeries, broadcast_among, hold
from dcipher.domain.analysis.statistics import HOLD_CAP_SECONDS, HeldValues, ValueBins
from dcipher.domain.trips import RecordedSignal


def test_statistics_are_weighted_by_time():
    # 10 s at 0 then 30 s at 100: the plain mean would give 50.
    stats = stats_of([0.0, 10.0], [0.0, 100.0], 0.0, 40.0)
    assert stats["mean"] == pytest.approx(75.0)
    assert (stats["min"], stats["max"], stats["median"], stats["count"]) == (0.0, 100.0, 100.0, 2)
    assert stats["stddev"] == pytest.approx(math.sqrt(0.25 * 75**2 + 0.75 * 25**2))
    assert stats["p05"] == 0.0 and stats["p95"] == 100.0


def test_the_extremes_include_the_last_sample():
    stats = stats_of([0.0, 10.0], [5.0, 99.0], 0.0, 10.0)
    assert stats["max"] == 99.0 and stats["mean"] == 5.0


def test_a_part_starts_with_the_value_in_force():
    stats = stats_of([0.0, 100.0], [7.0, 9.0], 20.0, 30.0)
    assert stats["mean"] == 7.0 and stats["count"] == 0


def test_a_value_is_not_held_beyond_the_cap():
    stats = stats_of([0.0, 1000.0], [5.0, 9.0], 0.0, 1001.0)
    assert stats["covered_s"] == HOLD_CAP_SECONDS + 1


def test_the_value_of_an_on_change_signal_is_held():
    stats = stats_of([0.0], [1.0], 0.0, 500.0, math.inf)
    assert stats["covered_s"] == 500.0


@pytest.mark.parametrize(
    ("ts", "vs", "start", "end"),
    [([], [], 0.0, 1.0), ([0.0], [1.0], 5.0, 5.0), ([100.0], [1.0], 0.0, 50.0)],
)
def test_no_statistics_without_data(ts, vs, start, end):
    assert stats_of(ts, vs, start, end) is None


def test_the_extremes_are_located():
    stats = stats_of([0.0, 10.0, 20.0], [5.0, 1.0, 9.0], 0.0, 30.0)
    assert (stats["min_ts"], stats["max_ts"]) == (10.0, 20.0)


def test_resampling_holds_the_last_value_up_to_the_cap():
    assert hold([1.0, 3.0], [10.0, 30.0], 0.0, 5) == [None, 10.0, 10.0, 30.0, 30.0]
    assert hold([0.0], [1.0], 0.0, 3, step=20.0) == [1.0, 1.0, None]
    assert hold([0.0], [1.0], 0.0, 3, step=20.0, cap=math.inf) == [1.0, 1.0, 1.0]


def test_pairs_weighted_by_time():
    pairs, seen = HeldValues.within([0.0, 10.0, 50.0], [1.0, 2.0, 3.0], 5.0, 60.0, cap=30.0)
    # 1 held from 5 to 10; 2 held 30 s at most; 3 from 50 to the end of the span.
    assert list(pairs.pairs) == [(1.0, 5.0), (2.0, 30.0), (3.0, 10.0)] and seen == range(3)
    empty, seen = HeldValues.within([0.0], [1.0], 5.0, 5.0)
    assert empty.total == 0 and seen == range(1)
    assert HeldValues.within([], [], 5.0, 5.0)[1] == range(0)
    uncapped, _ = HeldValues.within([0.0, 40.0], [1.0, 2.0], 0.0, 100.0, cap=math.inf)
    assert list(uncapped.pairs) == [(1.0, 40.0), (2.0, 60.0)]


def test_percentiles_from_cells_that_add_up():
    cells = ValueBins.of([(10.0, 10.0), (20.0, 30.0), (21.0, 10.0)], 1.0)
    assert cells.cells == {10: 10.0, 20: 30.0, 21: 10.0}
    assert ValueBins.of([(0.3, 1.0)], 0.1).cells == {3: 1.0}  # no cell lost to rounding
    assert cells.quantile(0.1, 10.0, 21.0) == 10.0
    assert cells.quantile(0.5, 10.0, 21.0) == 20.0
    assert cells.quantile(0.95, 10.0, 20.8) == 20.8  # middle of the cell bounded by the true maximum
    assert cells.quantile(0.0, 10.2, 21.0) == 10.2
    assert ValueBins.of([(0.0, 9.0), (3.0, 1.0)], 1.0).quantile(0.5, 0.0, 3.0) == 0.0  # at rest, not half a cell
    assert ValueBins(1.0).quantile(0.5, 0.0, 1.0) is None
    assert ValueBins(1.0, {1: 1.0}).quantile(1.5, 0.0, 9.0) == 9.0  # beyond the total: the maximum
    cells.add(ValueBins(1.0, {20: 5.0, 30: 1.0}))
    assert cells.cells == {10: 10.0, 20: 35.0, 21: 10.0, 30: 1.0}


def test_the_shape_of_a_range():
    """Time per slice between the min and the max; a constant measure fills the first slice."""
    assert HeldValues([(0.0, 2.0), (5.0, 1.0), (10.0, 3.0)]).shape(0.0, 10.0, slices=4) == [2.0, 0.0, 1.0, 3.0]
    assert HeldValues([(7.0, 1.5)]).shape(7.0, 7.0, slices=3) == [1.5, 0.0, 0.0]


def test_on_change_signals_have_no_cap():
    sources = {"a": "can:5DE:H & 3", "b": "01:0C", "c": None}
    names = broadcast_among(RecordedSignal(name, None, None, source) for name, source in sources.items())
    assert names == {"a"}
    assert TripSeries({}, names).cap("a") == math.inf and TripSeries({}, names).cap("b") == HOLD_CAP_SECONDS
