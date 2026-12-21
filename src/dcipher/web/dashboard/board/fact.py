"""One line of the board's details."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Fact:
    """One line of the board's details: a name and its value, filed under a section."""

    section: str
    label: str
    value: str
    alert: bool | None = None  # shown as a fault; None where the line can never be one
    tip: str | None = None  # explanation shown under the value
    times: dict[str, float] | None = None  # Unix seconds, shown in `value` in local time: `{name}`, `{name:day}`

    def to_json(self) -> dict[str, Any]:
        """The line as the browser receives it, unused fields left out."""
        line: dict[str, Any] = {"group": self.section, "label": self.label, "value": self.value}
        options = {"alert": self.alert, "tip": self.tip, "times": self.times}
        return line | {name: value for name, value in options.items() if value is not None}
