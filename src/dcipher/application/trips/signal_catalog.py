"""What the dashboard says of the signals of a trip."""

from ...domain.analysis.measure_catalog import COMPUTED_SIGNALS
from ...domain.signals.definitions import Definitions
from ...domain.trip.catalog_entry import CatalogEntry
from ...domain.trip.recorded_signal import RecordedSignal
from ...domain.trip.trip_description import TripDescription
from ..ports.trip_repository import TripRepository
from .signal_statuses import SignalStatuses


class SignalCatalog:
    """Names the signals of a trip with the current definitions: old trips keep the labels of their recording."""

    def __init__(self, trips: TripRepository, statuses: SignalStatuses, defs: Definitions | None) -> None:
        self._trips = trips
        self._statuses = statuses
        self._known = {entry.name: entry for entry in defs.all_entries()} if defs else {}

    def of(self, trip: TripDescription) -> dict[str, CatalogEntry]:
        """The signals of the trip, recorded or computed."""
        statuses = self._statuses.current()
        signals = [*self._trips.signals(trip), *COMPUTED_SIGNALS]
        return {signal.name: self._entry(signal, statuses.get(signal.name, "")) for signal in signals}

    def _entry(self, signal: RecordedSignal, status: str) -> CatalogEntry:
        known = self._known.get(signal.name)
        label = known.label if known else signal.label or signal.name
        unit = known.unit if known else signal.unit or ""
        return CatalogEntry(signal.name, label, unit, signal.source or "", status)
