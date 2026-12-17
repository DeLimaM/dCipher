"""The engine map, in the form the browser reads."""

from ...domain.analysis.engine_map import HEAT_RPM_STEP
from ...domain.analysis.heat_map import HeatMap


class HeatMapPresenter:
    """Writes an engine map with its axes."""

    def present(self, heat_map: HeatMap | None) -> dict[str, object] | None:
        """The map, None without one."""
        if heat_map is None:
            return None
        return {
            "x_step": HEAT_RPM_STEP,
            "x_label": "Engine speed (rpm)",
            "y_label": f"{heat_map.measure.title} ({heat_map.measure.unit})",
            "y_min": heat_map.low,
            "y_step": heat_map.step,
            "cells": heat_map.cells,
            "max": max(max(row) for row in heat_map.cells),
        }
