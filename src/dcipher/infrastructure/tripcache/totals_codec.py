"""The JSON form of a trip's additive summary."""

from typing import Any

from ...domain.analysis.measure_catalog import MEASURE_BY_ID
from ...domain.analysis.measure_moments import MeasureMoments
from ...domain.analysis.trip_indicators import TripIndicators
from ...domain.analysis.trip_totals import TripTotals
from ...domain.analysis.value_bins import ValueBins


class TotalsCodec:
    """Writes a summary as JSON, reads it back: map cells and value bins become lists, their keys are not strings."""

    @staticmethod
    def to_json(totals: TripTotals) -> dict[str, Any]:
        """The JSON form of `totals`."""
        return {
            **vars(totals),
            "kpis": vars(totals.kpis),
            "heat": [[column, row, seconds] for (column, row), seconds in totals.heat.items()],
            "measures": {
                ident: {**vars(moments), "bins": list(moments.bins.cells.items())}
                for ident, moments in totals.measures.items()
            },
        }

    @staticmethod
    def from_json(stored: dict[str, Any]) -> TripTotals:
        """The summary written by `to_json`."""
        measures = {}
        for ident, moments in stored["measures"].items():
            bins = ValueBins(ValueBins.step_of(MEASURE_BY_ID[ident]), dict(moments["bins"]))
            measures[ident] = MeasureMoments(**{**moments, "bins": bins})
        heat = {(column, row): seconds for column, row, seconds in stored["heat"]}
        return TripTotals(**{**stored, "kpis": TripIndicators(**stored["kpis"]), "heat": heat, "measures": measures})
