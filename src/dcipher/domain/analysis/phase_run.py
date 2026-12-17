"""A stretch of a trip."""

from typing import NamedTuple


class PhaseRun(NamedTuple):
    """The same phase for `length_s` seconds, from `offset_s` after the start."""

    offset_s: int
    length_s: int
    phase: str
