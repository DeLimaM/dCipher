"""How much each signal is trusted."""

from ...domain.signals.definitions import UNSEEN, Definitions
from ..ports.trip_repository import TripRepository


class SignalStatuses:
    """Gives the statuses of the definitions, as the trips correct them."""

    def __init__(self, trips: TripRepository, defs: Definitions | None) -> None:
        self._trips = trips
        self._defs = defs

    def current(self) -> dict[str, str]:
        """Statuses by signal, without `unseen` for the signals a trip shows changing."""
        if self._defs is None:
            return {}
        seen = {name for trip in self._trips.all() for name in trip.seen}
        return {name: status for name, status in self._defs.statuses().items() if status != UNSEEN or name not in seen}
