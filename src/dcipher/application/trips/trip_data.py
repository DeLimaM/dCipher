"""The curves of a trip."""

from dataclasses import dataclass

from ...domain.analysis.trip_series import TripSeries
from ...domain.trip.catalog_entry import CatalogEntry
from ...domain.trip.trip_description import TripDescription


@dataclass(frozen=True)
class TripData:
    """A trip, its samples and the name of its signals."""

    trip: TripDescription
    series: TripSeries
    catalog: dict[str, CatalogEntry]
