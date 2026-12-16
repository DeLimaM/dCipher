"""The curves of a trip, in the form the browser reads."""

from itertools import pairwise

from ...application.trips.trip_data import TripData
from ...domain.analysis.trip_series import Curve, TripSeries

MAX_POINTS_PER_SIGNAL = 20000
VALUE_DECIMALS = 4  # of the values sent


class TripDataPresenter:
    """Writes the curves as small numbers, which compress well.

    Each number is the step from the one before, the first one from 0: `t` in milliseconds since `t0`, `v` in units of
    the `p`-th decimal.
    """

    def __init__(self, max_points: int = MAX_POINTS_PER_SIGNAL) -> None:
        self._max_points = max_points

    def present(self, data: TripData) -> dict[str, object]:
        """The trip, its curves and the names of its signals."""
        t0 = data.trip.start
        return {
            "session": data.trip.to_json(),
            "t0": t0,
            "signals": {name: self._curve(curve, t0) for name, curve in data.series.samples.items()},
            "catalog": {name: entry.to_json() for name, entry in data.catalog.items()},
        }

    def _curve(self, curve: Curve, t0: float) -> dict[str, object]:
        times, raw = TripSeries.downsample(*curve, self._max_points)
        values = [round(value, VALUE_DECIMALS) for value in raw]
        digits = next(p for p in range(VALUE_DECIMALS + 1) if all(round(value, p) == value for value in values))
        return {
            "t": self._steps([round((t - t0) * 1000) for t in times]),
            "p": digits,
            "v": self._steps([round(value * 10**digits) for value in values]),
        }

    @staticmethod
    def _steps(numbers: list[int]) -> list[int]:
        return [after - before for before, after in pairwise([0, *numbers])]
