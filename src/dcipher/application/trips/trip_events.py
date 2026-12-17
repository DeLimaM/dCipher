"""The diagnostics of a trip."""

from dataclasses import dataclass

from ...domain.trip.catalog_entry import CatalogEntry
from ...domain.trip.trip_diagnostics import TripDiagnostics


@dataclass(frozen=True)
class TripEvents:
    """What happened during a trip, and the name of its signals."""

    diagnostics: TripDiagnostics
    catalog: dict[str, CatalogEntry]
