"""A value of the MediaNav dashboard."""

from collections.abc import Mapping
from dataclasses import dataclass

from .live_table_error import LiveTableError
from .source import Source
from .table_number import TableNumber

# Limits of the board's table (livecore.h): a table it would refuse is never served.
MAX_SOURCES = 4  # LIVE_MAX_SOURCES
MAX_FILTER = 8  # LIVE_MAX_FILTER
KEY_SIZE = 20  # LIVE_KEY_SIZE
VALUE_CHARS = 11  # LIVE_VALUE_CHARS
MAX_DIGITS = 6


@dataclass(frozen=True)
class Output:
    """A value shown on the dashboard: its key, decimals, its sources in order, and a ceiling (None: none)."""

    key: str
    digits: int
    sources: tuple[Source, ...]
    cap: float | None = None

    def check(self) -> None:
        """LiveTableError if the board would refuse this output."""
        if len(self.key.encode()) >= KEY_SIZE or not self.key.isidentifier():
            raise LiveTableError(f"key {self.key!r}")
        if not 0 <= self.digits <= MAX_DIGITS or not 1 <= len(self.sources) <= MAX_SOURCES:
            raise LiveTableError(f"{self.key}: {self.digits} digits, {len(self.sources)} sources")
        if any(len(source.valid) > MAX_FILTER or len(source.skip) > MAX_FILTER for source in self.sources):
            raise LiveTableError(f"{self.key}: more than {MAX_FILTER} valid or skipped values")

    def to_json(self, positions: Mapping[str, int]) -> dict[str, object]:
        """The output in the JSON form of the table; `positions`: place of each signal in the table."""
        sources = [source.to_json(positions) for source in self.sources]
        return {"key": self.key, "digits": self.digits, "cap": self.cap, "sources": sources}

    def to_text(self, positions: Mapping[str, int]) -> str:
        """The output in the text form of the table."""
        cap = "-" if self.cap is None else TableNumber.text(self.cap)
        sources = [source.to_text(positions) for source in self.sources]
        return " ".join(["out", self.key, str(self.digits), cap, str(len(self.sources)), *sources])

    def written(self, value: float) -> str | None:
        """A value as the board writes it: `digits` decimals, "-0" written "0", None when it does not fit."""
        text = f"{value:.{self.digits}f}"
        if text.startswith("-") and set(text[1:]) <= {"0", "."}:
            text = text[1:]
        return text if len(text) <= VALUE_CHARS else None
