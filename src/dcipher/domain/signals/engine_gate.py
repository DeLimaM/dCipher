"""Detection of a running engine."""

from dataclasses import dataclass


@dataclass(frozen=True)
class EngineGate:
    """Engine running according to a broadcast frame: big-endian integer of `nbytes` bytes from `first_byte`,
    at least `min_raw`. The board only polls the ECU with the engine running."""

    can_id: int
    first_byte: int
    nbytes: int
    min_raw: int
