"""A signal as a trip recorded it."""

from typing import NamedTuple


class RecordedSignal(NamedTuple):
    """Name, label, unit and source of a signal, as written with the trip."""

    name: str
    label: str | None
    unit: str | None
    source: str | None
