"""Indicators of a trip, and their total over all trips.

Each trip is summarised once (`trip_totals`), the summaries add up (`merge_totals`) without rereading the measures.
"""

from __future__ import annotations

import math
from itertools import pairwise
from typing import Any

from .distributions import (
    ENGINE_RUNNING_RPM,
    HEAT_FINE_STEP,
    HEAT_MEASURES,
    HISTOGRAMS,
    band_counts,
    heat_cells,
    heat_from_cells,
    heat_label,
    heat_measure,
    histogram,
    profile_from_bins,
)
from .measures import COUNTER_ML_PER_COUNT, MEASURE_BY_ID, MEASURES, scaled, source_series
from .timeseries import (
    bins_quantile,
    cap_for,
    counter_total,
    first_value,
    hold_column,
    measure_column,
    measure_rows,
    shape_of,
    value_bins,
    weighted_pairs,
)

MOVING_KMH = 1.0
STOP_MIN_S = 5


CUT_MIN_RPM = 900.0  # fuel cut-off: engine driven above idle


# Over all trips, percentiles are read from an additive histogram: each trip counts its time per cell of this
# width (unit of the measure), the total adds the cells. Precision: half a cell.
PERCENTILE_STEP = {
    "speed": 1.0,
    "rpm": 25.0,
    "power": 1.0,
    "torque": 2.0,
    "pedal": 1.0,
    "load": 1.0,
    "brake": 1.0,
    "boost": 0.01,
    "boost_sp": 0.01,
    "rail": 10.0,
    "baro": 0.005,
    "maf": 1.0,
    "fuel_lh": 0.1,
    "fuel_l100": 0.5,
    "fuel_qty": 0.5,
    "coolant": 1.0,
    "intake": 1.0,
    "ambient": 1.0,
    "battery": 0.05,
    "odometer": 1.0,
    "soot": 0.05,
    "lat_g": 0.01,
    "long_g": 0.01,
}


MIN_DISTANCE_FOR_L100_KM = 0.2


def _first_present(series: dict[str, tuple[list[float], list[float]]], *names: str) -> str:
    """A listen-only session has no PIDs: their broadcast equivalent takes over."""
    return next((name for name in names if name in series), names[0])


def _delta(column: list[float | None]) -> float | None:
    known = [v for v in column if v is not None]
    return known[-1] - known[0] if len(known) >= 2 else None


# Renault 2-bit switch: 1 = released, 2 = pressed; 0 and 3 (unavailable, invalid) are dropped.
SWITCH_OFF, SWITCH_ON = 1, 2


def switch_presses(
    series: dict[str, tuple[list[float], list[float]]], name: str, start: float, end: float
) -> int | None:
    """Released-to-pressed transitions within the span, None without the signal.

    An on-change switch is sent only when it moves: its state at `start` is the last value before.
    """
    if name not in series:
        return None
    kept = [(t, v) for t, v in zip(*series[name], strict=True) if t <= end and v in (SWITCH_OFF, SWITCH_ON)]
    first = next((k for k, (t, _) in enumerate(kept) if t >= start), len(kept))
    values = [v for _, v in kept[max(first - 1, 0) :]]
    return sum(1 for a, b in pairwise(values) if a == SWITCH_OFF and b == SWITCH_ON)


def _stops(speed: list[float | None], rpm: list[float | None]) -> tuple[int, int]:
    """Number of stops after moving, and the longest idling run, in seconds.

    A stop lasts at least `STOP_MIN_S`: shorter dips below `MOVING_KMH` are creeping in traffic.
    """
    stops = longest = run = still = 0
    moved = False
    for k, s in enumerate(speed):
        if s is None:
            still = 0
        elif s >= MOVING_KMH:
            moved, still = True, 0
        else:
            still += 1
            if still == STOP_MIN_S and moved:
                stops += 1
                moved = False
        r = rpm[k]
        run = run + 1 if s is not None and r is not None and s < MOVING_KMH and r >= ENGINE_RUNNING_RPM else 0
        longest = max(longest, run)
    return stops, longest


def _in_cut(r: float | None, q: float | None, lo: float | None) -> bool:
    """Fuel cut-off: engine driven above idle with nothing injected (or no load when the quantity is not read)."""
    if r is None or r < CUT_MIN_RPM:
        return False
    if q is not None:
        return q <= 0
    return lo is not None and lo <= 1


def _phase(s: float | None, r: float | None, q: float | None, lo: float | None) -> str:
    """What the car does during one second: the order of the tests is the priority."""
    if _in_cut(r, q, lo):
        return "cut"
    if s is not None and s >= MOVING_KMH:
        return "moving"
    if s is None or r is None:
        return "none"
    return "idle" if r >= ENGINE_RUNNING_RPM else "off"


def phase_runs(
    series: dict[str, tuple[list[float], list[float]]],
    start: float,
    end: float,
    on_change: frozenset[str] = frozenset(),
) -> list[list[Any]]:
    """The span as runs of the same phase, `[offset_s, length_s, phase]`, offsets from `start`: the trip bar code."""
    n = max(int(end - start), 0)

    def col(name: str) -> list[float | None]:
        return hold_column(*series[name], start, n, cap=cap_for(name, on_change)) if name in series else [None] * n

    speed = col(_first_present(series, "speed", "speed_can"))
    rpm = col(_first_present(series, "rpm", "rpm_can"))
    qty, load = col("fuel_qty_mg"), col("load")
    runs: list[list[Any]] = []
    for k in range(n):
        phase = _phase(speed[k], rpm[k], qty[k], load[k])
        if runs and runs[-1][2] == phase:
            runs[-1][1] += 1
        else:
            runs.append([k, 1, phase])
    return runs


def compute_kpis(
    series: dict[str, tuple[list[float], list[float]]],
    start: float,
    end: float,
    on_change: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Summary of a span, from a 1 Hz grid."""
    n = max(int(end - start), 0)

    def col(name: str) -> list[float | None]:
        return hold_column(*series[name], start, n, cap=cap_for(name, on_change)) if name in series else [None] * n

    speed = col(_first_present(series, "speed", "speed_can"))
    rpm = col(_first_present(series, "rpm", "rpm_can"))
    load, qty, inj, eco = (col(k) for k in ("load", "fuel_qty_mg", "fuel_inj_lh", "eco_mode"))
    moving = sum(1 for v in speed if v is not None and v >= MOVING_KMH)
    distance = sum(v for v in speed if v is not None) / 3600
    running = sum(1 for v in rpm if v is not None and v >= ENGINE_RUNNING_RPM)
    idle = sum(
        1
        for s, r in zip(speed, rpm, strict=False)
        if s is not None and r is not None and s < MOVING_KMH and r >= ENGINE_RUNNING_RPM
    )
    known_inj = [v for v in inj if v is not None]
    fuel_calc = sum(known_inj) / 3600 if known_inj else None

    cut = sum(1 for k in range(n) if _in_cut(rpm[k], qty[k], load[k]))
    stops, longest_idle = _stops(speed, rpm)
    if "clutch_full" in series:
        ts, vs = series["clutch_full"]
        kept = [(t, v) for t, v in zip(ts, vs, strict=True) if v in (SWITCH_OFF, SWITCH_ON)]
        held = hold_column([t for t, _ in kept], [v for _, v in kept], start, n, cap=cap_for("clutch_full", on_change))
        clutch_s: int | None = sum(1 for v in held if v == SWITCH_ON)
    else:
        clutch_s = None
    eco_known = [v for v in eco if v is not None]
    counter_ts, counter_vs = series.get("fuel_counter", ([], []))
    counts = counter_total([v for t, v in zip(counter_ts, counter_vs, strict=False) if start <= t <= end])
    # A single fuel value: injected quantity if read, otherwise counter 66A (sessions without DDT reads).
    fuel_source = "injection" if fuel_calc is not None else None
    if fuel_calc is None and counts:
        fuel_calc = counts * COUNTER_ML_PER_COUNT / 1000
        fuel_source = "counter"
    return {
        "duration_s": n,
        "moving_s": moving,
        "running_s": running,
        "idle_s": idle,
        "cut_s": cut,
        "distance_km": distance,
        "avg_speed_moving": distance / (moving / 3600) if moving else None,
        "fuel_calc_l": fuel_calc,
        "fuel_source": fuel_source,
        "l100_calc": 100 * fuel_calc / distance if fuel_calc and distance >= MIN_DISTANCE_FOR_L100_KM else None,
        "counter_counts": counts if counter_ts else None,
        "trip_km_delta": _delta(col("trip_km")),
        "trip_fuel_delta": _delta(col("trip_fuel_l")),
        "eco_share": sum(1 for v in eco_known if v == 1) / len(eco_known) if eco_known else None,
        "eco_known_s": len(eco_known),
        "stops": stops,
        "longest_idle_s": longest_idle,
        "clutch_presses": switch_presses(series, "clutch_full", start, end),
        "clutch_s": clutch_s,
        "reverse_count": switch_presses(series, "reverse_gear", start, end),
    }


SUMMED_KPIS = ("duration_s", "moving_s", "running_s", "idle_s", "cut_s", "distance_km")


def trip_totals(
    series: dict[str, tuple[list[float], list[float]]],
    on_change: frozenset[str],
    start: float,
    end: float,
) -> dict[str, Any]:
    """What, from a whole trip, adds up with the others: indicators, time per band, map, moments."""
    n = max(int(end - start), 0)
    columns = {key: measure_column(series, key, start, n, on_change) for key in HISTOGRAMS}
    heat_y = heat_measure(series)
    cells: dict[tuple[int, int], int] = {}
    if heat_y is not None:
        y = columns[heat_y] if heat_y in columns else measure_column(series, heat_y, start, n, on_change)
        cells = heat_cells(columns["rpm"], y, HEAT_FINE_STEP[heat_y])
    moments = {}
    for row in measure_rows(series, {}, on_change, start, end):  # whole trip: min and max cover the whole series
        measure = MEASURE_BY_ID[row["id"]]
        source = next(src for src in measure["sources"] if src["s"] == row["name"])
        ts, vs = source_series(source, series)
        low = min(range(len(vs)), key=vs.__getitem__)
        high = max(range(len(vs)), key=vs.__getitem__)
        pairs, _ = weighted_pairs(ts, vs, start, end, cap_for(row["name"], on_change))
        step = PERCENTILE_STEP.get(row["id"], 10.0 ** -measure["digits"])
        moments[row["id"]] = {
            "source": row["name"],
            "covered_s": row["covered_s"],
            "mean": row["mean"],
            "stddev": row["stddev"],
            "min": scaled(measure, source, vs[low]),
            "min_ts": ts[low],
            "max": scaled(measure, source, vs[high]),
            "max_ts": ts[high],
            "bins": value_bins([(scaled(measure, source, v), d) for v, d in pairs], step),
        }
    return {
        "kpis": compute_kpis(series, start, end, on_change),
        "bands": {key: band_counts(column, HISTOGRAMS[key][1]) for key, column in columns.items()},
        "coolant_start": first_value(series, "coolant"),
        "heat_y": heat_y,
        "heat": cells,
        "measures": moments,
    }


def totals_to_json(totals: dict[str, Any]) -> dict[str, Any]:
    """`trip_totals` in a JSON-safe shape: map cells and value bins as lists (their keys are not strings)."""
    return {
        **totals,
        "heat": [[x, y, n] for (x, y), n in totals["heat"].items()],
        "measures": {
            ident: {**m, "bins": [[key, seconds] for key, seconds in m["bins"].items()]}
            for ident, m in totals["measures"].items()
        },
    }


def totals_from_json(stored: dict[str, Any]) -> dict[str, Any]:
    """Inverse of totals_to_json."""
    return {
        **stored,
        "heat": {(x, y): n for x, y, n in stored["heat"]},
        "measures": {
            ident: {**m, "bins": {key: seconds for key, seconds in m["bins"]}}
            for ident, m in stored["measures"].items()
        },
    }


def _merge_moments(table: dict[str, dict[str, Any]], trip_id: str, t0: float, moments: dict[str, Any]) -> None:
    for measure_id, m in moments.items():
        acc = table.setdefault(
            measure_id, {"trips": 0, "covered_s": 0.0, "sum": 0.0, "squares": 0.0, "sources": [], "bins": {}}
        )
        acc["trips"] += 1
        for key, seconds in m["bins"].items():
            acc["bins"][key] = acc["bins"].get(key, 0.0) + seconds
        acc["covered_s"] += m["covered_s"]
        acc["sum"] += m["covered_s"] * m["mean"]
        acc["squares"] += m["covered_s"] * (m["stddev"] ** 2 + m["mean"] ** 2)
        if m["source"] not in acc["sources"]:
            acc["sources"].append(m["source"])
        # Rounded like the session_data times: the page finds exactly the sample of the extreme.
        if "min" not in acc or m["min"] < acc["min"]:
            acc.update(min=m["min"], min_trip=trip_id, min_t=round(m["min_ts"] - t0, 3))
        if "max" not in acc or m["max"] > acc["max"]:
            acc.update(max=m["max"], max_trip=trip_id, max_t=round(m["max_ts"] - t0, 3))


def merge_totals(trips: list[tuple[dict[str, Any], dict[str, Any]]], statuses: dict[str, str]) -> dict[str, Any]:
    """Over all trips: sums, time-weighted averages, extremes and the trip where they happened.

    Average consumption only covers trips whose fuel is known: litres and kilometres of those.
    """
    sums = dict.fromkeys(SUMMED_KPIS, 0.0)
    fuel_l = fuel_km = eco_s = eco_on = 0.0
    sources: dict[str, int] = {}
    band_sums = {key: [0] * (len(edges) - 1) for key, (_, edges) in HISTOGRAMS.items()}
    band_trips = dict.fromkeys(HISTOGRAMS, 0)
    heat_votes: dict[str, int] = {}
    table: dict[str, dict[str, Any]] = {}
    rows = []
    for info, trip in trips:
        k = trip["kpis"]
        for key in SUMMED_KPIS:
            sums[key] += k[key]
        if k["fuel_calc_l"] is not None:
            fuel_l += k["fuel_calc_l"]
            fuel_km += k["distance_km"]
            sources[k["fuel_source"]] = sources.get(k["fuel_source"], 0) + 1
        if k["eco_share"] is not None:
            eco_s += k["eco_known_s"]
            eco_on += k["eco_share"] * k["eco_known_s"]
        for key, counts in trip["bands"].items():
            band_sums[key] = [a + b for a, b in zip(band_sums[key], counts, strict=True)]
            band_trips[key] += any(counts)
        if trip["heat"]:
            heat_votes[trip["heat_y"]] = heat_votes.get(trip["heat_y"], 0) + 1
        _merge_moments(table, info["id"], info["t0"] or 0.0, trip["measures"])
        rows.append(
            {
                "id": info["id"],
                "started": info["started"],
                "t0": info["t0"],
                **{key: k[key] for key in SUMMED_KPIS},
                "fuel_l": k["fuel_calc_l"],
                "l100": k["l100_calc"],
                "eco_share": k["eco_share"],
                "eco_known_s": k["eco_known_s"],
                "top_speed": trip["measures"].get("speed", {}).get("max"),
                "coolant_start": trip["coolant_start"],
            }
        )
    # A single quantity on the vertical axis: the one with the most trips, torque first on a tie.
    heat_y = max(HEAT_MEASURES, key=lambda m: (heat_votes.get(m, 0), -HEAT_MEASURES.index(m)))
    cells: dict[tuple[int, int], int] = {}
    for _, trip in trips:
        if trip["heat_y"] == heat_y:
            for key, seconds in trip["heat"].items():
                cells[key] = cells.get(key, 0) + seconds
    heat = heat_from_cells(cells, HEAT_FINE_STEP[heat_y], heat_label(heat_y))
    if heat is not None:
        heat["trips"] = heat_votes[heat_y]
    measures = []
    for measure in MEASURES:
        acc = table.get(measure["id"])
        if acc is None:
            continue
        covered = acc["covered_s"]
        mean = acc["sum"] / covered if covered else None
        step = PERCENTILE_STEP.get(measure["id"], 10.0 ** -measure["digits"])
        quantiles = {
            key: bins_quantile(acc["bins"], step, q, acc["min"], acc["max"])
            for key, q in (("p05", 0.05), ("median", 0.5), ("p95", 0.95))
        }
        measures.append(
            {
                "id": measure["id"],
                "label": measure["title"],
                "unit": measure["unit"],
                "type": measure["type"],
                "digits": measure["digits"],
                "status": next((statuses[s] for s in acc["sources"] if statuses.get(s)), ""),
                "trips": acc["trips"],
                "covered_s": round(covered, 1),
                "mean": mean,
                "stddev": math.sqrt(max(acc["squares"] / covered - mean**2, 0.0)) if mean is not None else None,
                **quantiles,
                "shape": shape_of([((k + 0.5) * step, d) for k, d in acc["bins"].items()], acc["min"], acc["max"]),
                **{key: acc[key] for key in ("min", "min_trip", "min_t", "max", "max_trip", "max_t")},
            }
        )
    distance, moving = sums["distance_km"], sums["moving_s"]
    return {
        "totals": {
            "trips": len(trips),
            **sums,
            "avg_speed_moving": distance / (moving / 3600) if moving else None,
            "fuel_l": fuel_l if sources else None,
            "fuel_km": fuel_km,
            "fuel_sources": sources,
            "l100": 100 * fuel_l / fuel_km if fuel_l and fuel_km >= MIN_DISTANCE_FOR_L100_KM else None,
            "eco_share": eco_on / eco_s if eco_s else None,
        },
        "trips": rows,
        "histograms": {key: {**histogram(key, band_sums[key]), "trips": band_trips[key]} for key in HISTOGRAMS},
        "heatmap": heat,
        "table": measures,
        "speed_hist": profile_from_bins(table["speed"]["bins"], PERCENTILE_STEP["speed"]) if "speed" in table else [],
    }
