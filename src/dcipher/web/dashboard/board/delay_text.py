"""Delays in words."""

MINUTE = 60
HOUR = 3600
DAY = 86400


class DelayText:
    """Writes a delay the way one says it."""

    @staticmethod
    def ago(seconds: float | None) -> str:
        """A delay behind: "just now", "7 min ago", "2 h ago", "3 d ago"; "unknown" for None."""
        if seconds is None:
            return "unknown"
        if seconds < MINUTE:
            return "just now"
        if seconds < HOUR:
            return f"{int(seconds // MINUTE)} min ago"
        if seconds < DAY:
            return f"{int(seconds // HOUR)} h ago"
        return f"{int(seconds // DAY)} d ago"

    @staticmethod
    def lasting(seconds: float) -> str:
        """A duration to the nearest minute: "under 1 min", "15 min"."""
        return "under 1 min" if seconds < MINUTE else f"{round(seconds / MINUTE)} min"

    @staticmethod
    def ahead(seconds: float) -> str:
        """A delay to come: "in 2 h 05 min", "in 7 min", "due now"."""
        minutes = int(seconds // MINUTE)
        if minutes < 1:
            return "due now"
        if minutes < 60:
            return f"in {minutes} min"
        return f"in {minutes // 60} h {minutes % 60:02d} min"
