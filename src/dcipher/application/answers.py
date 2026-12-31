"""What each page of the dashboard shows about the recorded trips."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from heapq import merge
from itertools import repeat

from ..domain.analysis.driving import GGCloud, HeatMap, PhaseRun, phase_runs
from ..domain.analysis.fuel import CounterFlow, counter_series
from ..domain.analysis.measure_catalog import COMPUTED_SIGNALS
from ..domain.analysis.series import TripSeries, broadcast_among
from ..domain.analysis.span import MeasureRow, Span, TripIndicators
from ..domain.analysis.totals import AllTrips, TripTotals
from ..domain.decoding import DecodedTrip
from ..domain.describing import diagnose
from ..domain.signals.definitions import Definitions
from ..domain.trips import CatalogEntry, TripDescription, TripDiagnostics


def all_series(trip: DecodedTrip) -> TripSeries:
    """The samples of a trip and the series computed from its fuel counter."""
    inputs = (
        zip(times, repeat(name), values, strict=False)
        for name, (times, values) in trip.samples.items()
        if name in CounterFlow.INPUTS
    )
    computed = counter_series(merge(*inputs, key=lambda sample: sample[0]))
    return TripSeries({**trip.samples, **computed}, broadcast_among(trip.signals))


def whole_trip(trip: TripDescription, series: TripSeries) -> Span:
    """The trip from its first to its last sample."""
    return Span(series, trip.start, trip.end)


Catalog = dict[str, CatalogEntry]


def catalog_of(trip: DecodedTrip, defs: Definitions) -> Catalog:
    """The signals of the trip, recorded or computed, with their status."""
    statuses = defs.statuses()
    signals = [*trip.signals, *COMPUTED_SIGNALS]
    return {s.name: CatalogEntry(s.name, s.label, s.unit, s.source, statuses.get(s.name, "")) for s in signals}


@dataclass(frozen=True)
class TripData:
    """A trip, its samples and the name of its signals."""

    trip: TripDescription
    series: TripSeries
    catalog: Catalog


@dataclass(frozen=True)
class TripEvents:
    """What happened during a trip, and the name of its signals."""

    diagnostics: TripDiagnostics
    catalog: Catalog

    @classmethod
    def of(cls, trip: DecodedTrip, defs: Definitions) -> TripEvents:
        """The Diagnostics page of a trip."""
        return cls(diagnose(trip), catalog_of(trip, defs))


@dataclass(frozen=True)
class TripStats:
    """Everything the statistics page shows between two instants; `t0`: start of the trip."""

    t0: float
    start: float
    end: float
    indicators: TripIndicators
    phases: list[PhaseRun]
    gg_cloud: GGCloud | None
    table: list[MeasureRow]
    heat_map: HeatMap | None

    @classmethod
    def of(cls, trip: TripDescription, span: Span) -> TripStats:
        """The statistics page of a part of a trip."""
        return cls(
            t0=trip.start,
            start=span.start,
            end=span.end,
            indicators=span.indicators(),
            phases=phase_runs(span.phases),
            gg_cloud=span.gg_cloud(),
            table=span.table(),
            heat_map=span.heat_map(),
        )


def add_up(trips: Iterable[TripDescription], totals: Callable[[TripDescription], TripTotals]) -> AllTrips:
    """The sum of `trips`, `totals` giving what each one adds."""
    total = AllTrips()
    for trip in trips:
        total.add(trip, totals(trip))
    return total
