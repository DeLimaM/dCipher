"""What, from a whole trip, adds up with the others."""

from __future__ import annotations

from dataclasses import dataclass

from .engine_map import Cells, EngineMap
from .measure_catalog import MEASURE_BY_ID
from .measure_moments import MeasureMoments
from .span import Span
from .trip_indicators import TripIndicators


@dataclass(frozen=True)
class TripTotals:
    """Indicators, time per band, engine map and moments of each measure of one trip."""

    kpis: TripIndicators
    bands: dict[str, list[int]]
    coolant_start: float | None
    heat_y: str | None  # quantity on the vertical axis of the engine map
    heat: Cells
    measures: dict[str, MeasureMoments]

    @classmethod
    def of(cls, span: Span) -> TripTotals:
        """The summary of a whole trip."""
        engine_map = EngineMap.of(span.series)
        cells = {}
        if engine_map is not None:
            cells = engine_map.fine_cells(span.band_columns["rpm"], span.map_column(engine_map))
        return cls(
            kpis=span.indicators(),
            bands=span.band_counts(),
            coolant_start=span.series.first(MEASURE_BY_ID["coolant"]),
            heat_y=engine_map.measure.id if engine_map else None,
            heat=cells,
            measures={row.measure.id: MeasureMoments.of(span, row) for row in span.table({})},
        )
