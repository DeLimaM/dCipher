"""The calibration of the vehicle's minute counter, on disk."""

import pytest

from dcipher.domain.dating import ClockCalibration
from dcipher.infrastructure.board.journals import ClockCalibrationFile

FIRST_OFFSET = 1_465_097_376.7  # drawn from the first captures


def test_what_is_kept_is_read_back(tmp_path):
    file = ClockCalibrationFile(tmp_path / "clock.json")
    file.save(ClockCalibration(12.5, 7))
    assert file.read() == ClockCalibration(12.5, 7)


@pytest.mark.parametrize("content", [None, "not json", "{}", '{"offset_s": "x"}'])
def test_without_a_readable_file_the_first_value_serves(tmp_path, content):
    path = tmp_path / "clock.json"
    if content is not None:
        path.write_text(content)
    found = ClockCalibrationFile(path).read()
    assert found.offset_s == pytest.approx(FIRST_OFFSET) and found.minutes == 0
