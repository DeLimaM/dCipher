"""What the NAS knows when a piece of a recording arrives."""

from dataclasses import dataclass

MAX_AHEAD_SECONDS = 3600.0  # a start in the future: wrong source, not trusted


@dataclass(frozen=True)
class Arrival:
    """The NAS time `now`, and the board's: boot `boot_id`, `uptime_ms` after it (0 and 0 if it did not say)."""

    boot_id: int
    uptime_ms: int
    now: float

    def allows(self, start: float) -> bool:
        """Whether a recording that just arrived can have started at `start`."""
        return start <= self.now + MAX_AHEAD_SECONDS
