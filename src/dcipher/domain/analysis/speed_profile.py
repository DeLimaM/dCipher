"""The continuous speed histogram."""

from .trip_series import Column
from .value_bins import ValueBins

SPEED_STEP = 5  # km/h per column


class SpeedProfile:
    """The continuous speed histogram: seconds per SPEED_STEP km/h, from 0 up to the fastest."""

    @classmethod
    def of_trip(cls, column: Column) -> list[float]:
        """The histogram of a 1 Hz speed column."""
        return cls.of_bins(ValueBins.of([(v, 1.0) for v in column if v is not None], 1.0))

    @staticmethod
    def of_bins(bins: ValueBins) -> list[float]:
        """The histogram of cells added up over several trips."""
        profile: list[float] = []
        for key, seconds in bins.cells.items():
            if key < 0:
                continue
            k = int(key * bins.step // SPEED_STEP)
            profile.extend([0.0] * (k + 1 - len(profile)))
            profile[k] += seconds
        return [round(v, 1) for v in profile]
