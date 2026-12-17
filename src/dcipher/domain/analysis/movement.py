"""When the car moves, stops and idles."""

from collections.abc import Iterator

from .engine_map import ENGINE_RUNNING_RPM
from .trip_series import Column

MOVING_KMH = 1.0
STOP_MIN_S = 5


class Movement:
    """Speed and engine speed second by second."""

    def __init__(self, speed: Column, rpm: Column) -> None:
        self._speed = speed
        self._rpm = rpm

    def distance_km(self) -> float:
        """Distance covered."""
        return sum(v for v in self._speed if v is not None) / 3600

    def moving_s(self) -> int:
        """Seconds spent moving."""
        return sum(1 for v in self._speed if v is not None and v >= MOVING_KMH)

    def running_s(self) -> int:
        """Seconds with the engine running."""
        return sum(1 for v in self._rpm if v is not None and v >= ENGINE_RUNNING_RPM)

    def idle_s(self) -> int:
        """Seconds standing still with the engine running."""
        return sum(self._idling())

    def longest_idle_s(self) -> int:
        """The longest of these runs of seconds."""
        longest = run = 0
        for idling in self._idling():
            run = run + 1 if idling else 0
            longest = max(longest, run)
        return longest

    def stops(self) -> int:
        """Number of stops after moving.

        A stop lasts at least STOP_MIN_S: shorter dips below MOVING_KMH are creeping in traffic.
        """
        stops = still = 0
        moved = False
        for speed in self._speed:
            if speed is None:
                still = 0
            elif speed >= MOVING_KMH:
                moved, still = True, 0
            else:
                still += 1
                if still == STOP_MIN_S and moved:
                    stops += 1
                    moved = False
        return stops

    def _idling(self) -> Iterator[bool]:
        for speed, rpm in zip(self._speed, self._rpm, strict=True):
            yield speed is not None and rpm is not None and speed < MOVING_KMH and rpm >= ENGINE_RUNNING_RPM
