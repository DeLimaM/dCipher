"""The diagnostics of a trip, in the form the browser reads."""

from ...application.trips.trip_events import TripEvents
from ...domain.trip.signal_rate import SignalRate


class TripEventsPresenter:
    """Writes the events of a trip and, per signal, how it was recorded."""

    def present(self, events: TripEvents) -> dict[str, object]:
        """Everything the Diagnostics tab shows."""
        diagnostics = events.diagnostics
        return {
            "counts": diagnostics.counts,
            "signals": [self._signal(events, rate) for rate in diagnostics.rates],
            "events": [vars(event) for event in diagnostics.events],
        }

    @staticmethod
    def _signal(events: TripEvents, rate: SignalRate) -> dict[str, object]:
        entry = events.catalog.get(rate.name)
        named = entry.to_json() if entry else {"name": rate.name, "label": rate.name, "unit": "", "status": ""}
        misses = events.diagnostics.misses.get(rate.name, 0)
        return {**named, "samples": rate.samples, "rate": rate.rate, "misses": misses}
