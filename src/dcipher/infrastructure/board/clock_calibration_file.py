"""The file of the minute counter's calibration."""

import json
from pathlib import Path
from typing import Any

from ...domain.dating.clock_calibration import ClockCalibration
from ..files.atomic_file import AtomicFile

SEED_OFFSET_S = 1465097376.7  # starting value, drawn from captures dated by the laptop


class ClockCalibrationFile:
    """The last calibration of the vehicle's minute counter (`clock.json`)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> ClockCalibration:
        """The calibration kept; the starting value in place of what is missing or damaged."""
        try:
            content = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            content = None
        return ClockCalibration(
            self._number(content, "offset_s", SEED_OFFSET_S), int(self._number(content, "minutes", 0))
        )

    def save(self, calibration: ClockCalibration) -> None:
        """Keeps `calibration` in place of the previous one."""
        content = {"offset_s": calibration.offset_s, "minutes": calibration.minutes}
        AtomicFile(self.path).write(json.dumps(content).encode())

    @staticmethod
    def _number(content: Any, key: str, default: float) -> float:
        try:
            return float(content[key])
        except (ValueError, KeyError, TypeError):
            return default
