"""What the car does during each second."""

from itertools import groupby

from .engine_map import ENGINE_RUNNING_RPM
from .movement import MOVING_KMH
from .phase_run import PhaseRun
from .trip_series import Column

CUT_MIN_RPM = 900.0  # fuel cut-off: engine driven above idle
CUT, MOVING, IDLE, OFF, UNKNOWN = "cut", "moving", "idle", "off", "none"


class TripPhases:
    """One phase per second: the order of the tests is the priority."""

    def __init__(self, speed: Column, rpm: Column, rate: Column, quantity: Column, load: Column) -> None:
        """Columns at 1 Hz: km/h, rpm, then the three ways of seeing a fuel cut-off (counts/s, mg/stroke, %)."""
        self._phases = [
            CUT if self._in_cut(r, *injection) else self._without_cut(s, r)
            for s, r, *injection in zip(speed, rpm, rate, quantity, load, strict=True)
        ]

    def cut_s(self) -> int:
        """Seconds of fuel cut-off."""
        return self._phases.count(CUT)

    def runs(self) -> list[PhaseRun]:
        """Runs of the same phase: the trip bar code."""
        runs = []
        offset = 0
        for phase, seconds in groupby(self._phases):
            length = sum(1 for _ in seconds)
            runs.append(PhaseRun(offset, length, phase))
            offset += length
        return runs

    @staticmethod
    def _without_cut(speed: float | None, rpm: float | None) -> str:
        if speed is not None and speed >= MOVING_KMH:
            return MOVING
        if speed is None or rpm is None:
            return UNKNOWN
        return IDLE if rpm >= ENGINE_RUNNING_RPM else OFF

    @staticmethod
    def _in_cut(rpm: float | None, rate: float | None, quantity: float | None, load: float | None) -> bool:
        """Fuel cut-off: engine driven above idle with nothing injected: the fuel counter still, or else no injected
        quantity (older trips that polled it), or else no load."""
        if rpm is None or rpm < CUT_MIN_RPM:
            return False
        if rate is not None:
            return rate <= 0
        if quantity is not None:
            return quantity <= 0
        return load is not None and load <= 1
