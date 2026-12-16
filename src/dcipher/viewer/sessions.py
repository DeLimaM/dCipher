"""Recorded trips: list, read-only reading (SQLite), summaries, measures in memory.

Read-only: this module never opens the bus and never writes to the sessions; it only keeps what it computed per
trip in `<sessions>/.cache/` when that folder can be written (tripcache.py).
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

from ..domain.signals.definitions import UNSEEN, Definitions
from .analysis import AllTrips, Span, TripTotals
from .measures import COMPUTED_LABELS
from .timeseries import TripSeries
from .tripcache import TripCache
from .tripdb import TRIP_MIN_KM, TripDatabase

MAX_POINTS_PER_SIGNAL = 20000
VALUE_DECIMALS = 4  # of the values sent


MAX_CACHED_SERIES = 4  # trips kept in memory for the statistics of a span
MAX_CACHED_SAMPLES = 2_500_000  # about 200 MB: the NAS has little memory to spare; the trip being read always stays


ALL_TRIPS = "all-trips"  # cache entry of the merged All trips summary, next to the per-trip ones


def parse_iso(text: str | None) -> float | None:
    """Timestamp of an ISO 8601 text, None if empty."""
    return datetime.fromisoformat(text).timestamp() if text else None


@dataclass
class SessionStore:
    """Trips of a folder: descriptions, series, totals, with memory and disk caches."""

    root: Path
    defs: Definitions | None = None
    _cache: dict[Path, tuple[tuple[float, int], dict[str, Any]]] = field(default_factory=dict)
    _series: OrderedDict[tuple[str, str], TripSeries] = field(default_factory=OrderedDict)
    _series_lock: threading.Lock = field(default_factory=threading.Lock)
    # Summary of each finished trip (All trips tab): a few KB, kept as long as this version exists.
    _totals: dict[tuple[str, str], TripTotals] = field(default_factory=dict)
    _totals_lock: threading.Lock = field(default_factory=threading.Lock)
    disk: TripCache = field(init=False)
    _unseen: list[str] = field(init=False)  # signals of the definitions no trip had filled yet when they were written
    _seen_key: str = field(init=False)

    def __post_init__(self) -> None:
        self.disk = TripCache(self.root)
        # A description lists the `unseen` signals a trip fills: it depends on which signals are `unseen`.
        statuses = self.defs.statuses() if self.defs else {}
        self._unseen = sorted(name for name, status in statuses.items() if status == UNSEEN)
        self._seen_key = hashlib.sha256(",".join(self._unseen).encode()).hexdigest()[:8]

    def _with_context(self, path: Path, info: dict[str, Any]) -> dict[str, Any]:
        """Adds to a description what depends on the folder and the definitions, not on the trip file."""
        raw = path.with_name(f"{info['id']}.log")
        info["raw_path"] = str(raw) if raw.exists() else None
        info["stale_defs"] = bool(self.defs and info["defs_version"] != self.defs.version)
        return info

    def _describe(self, path: Path) -> dict[str, Any] | None:
        stat = path.stat()
        wal = path.with_name(path.name + "-wal")
        wal_stat = wal.stat() if wal.exists() else None
        key = (
            stat.st_mtime,
            stat.st_size + (wal_stat.st_size if wal_stat else 0),
        )  # reading a database touches the WAL's date
        cached = self._cache.get(path)
        if cached is not None and cached[0] == key:
            return cached[1]
        disk_key = f"{key[0]}-{key[1]}/{self._seen_key}"
        stored: dict[str, Any] | None = self.disk.get(path.name, "info", disk_key)
        if stored is not None:  # never an incomplete trip: those are not stored
            self._cache[path] = (key, self._with_context(path, stored))
            return stored
        info = self._read_description(path)
        if info is None:
            return None
        info["stamp"] = f"{key[0]}-{key[1]}"  # changes if the file changes: identifies this version of the trip
        if not info["incomplete"]:
            self.disk.put(path.name, "info", disk_key, info)
        self._cache[path] = (key, self._with_context(path, info))
        return info

    def _read_description(self, path: Path) -> dict[str, Any] | None:
        """A trip's description read from its file, None if it is not a readable trip."""
        session_id = path.name.split(".", 1)[0]
        try:
            with TripDatabase(path) as db:
                session = db.session()
                samples, first, last = db.extent()
                events = db.event_count()
                summary = db.summary()
                seen = db.changing(self._unseen)
            # Polling events are only in the original session, not in a recomputation.
            original = path.with_name(f"{session_id}.sqlite")
            with TripDatabase(original if original.exists() else path) as db:
                silenced = db.silenced(first if first is not None else 0.0)
        except sqlite3.Error:
            return None
        if session is None:
            return None
        started = parse_iso(session["started_utc"])
        t0 = first if first is not None else started
        t1 = last if last is not None else started
        return {
            "id": session_id,
            "file": path.name,
            "redecoded": ".redecode." in path.name,
            "started": session["started_utc"],
            "ended": session["ended_utc"],
            "iface": session["iface"],
            "mode": session["mode"],
            "vin": session["vin"],
            "defs_version": session["defs_version"],
            "samples": samples,
            "events": events,
            "t0": t0,
            "t1": t1,
            "duration_s": max((t1 or 0) - (t0 or 0), 0),
            "incomplete": not session["ended_utc"],  # being received, or a recording cut off before its end
            **summary,
            "kind": "trip" if summary["distance_km"] >= TRIP_MIN_KM else "stopped" if samples else "empty",
            "seen": seen,
            "silenced": silenced,
        }

    def statuses(self) -> dict[str, str]:
        """Statuses of the definitions, without `unseen` for the signals a session shows changing."""
        if self.defs is None:
            return {}
        seen = {name for info in self.list_sessions() for name in info["seen"]}
        return {name: status for name, status in self.defs.statuses().items() if status != UNSEEN or name not in seen}

    def list_sessions(self) -> list[dict[str, Any]]:
        """Every trip of the folder, newest first, one version per id: incomplete, else recomputed, else original."""
        by_id: dict[str, list[dict[str, Any]]] = {}
        if not self.root.is_dir():
            return []
        for path in sorted(self.root.glob("*.sqlite")):
            info = self._describe(path)
            if info is not None:
                by_id.setdefault(info["id"], []).append(info)
        chosen = []
        for versions in by_id.values():
            incomplete = [v for v in versions if v["incomplete"]]
            redecoded = [v for v in versions if v["redecoded"]]
            chosen.append(incomplete[0] if incomplete else redecoded[0] if redecoded else versions[0])
        return sorted(chosen, key=lambda s: s["started"] or "", reverse=True)

    def find(self, session_id: str) -> dict[str, Any] | None:
        """The trip with this id, if any."""
        return next((s for s in self.list_sessions() if s["id"] == session_id), None)

    def path_of(self, info: dict[str, Any]) -> Path:
        """Path of a trip's file."""
        return self.root / info["file"]

    def signal_catalog(self, db: TripDatabase, statuses: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
        """Label, unit, source and status of each signal of a trip."""
        # Label and unit from the current definitions: old sessions keep those from their recording.
        known = {x.name: x for x in self.defs.all_entries()} if self.defs else {}
        catalog = {
            name: {
                "name": name,
                "label": known[name].label if name in known else label or name,
                "unit": known[name].unit if name in known else unit or "",
                "source": source or "",
            }
            for name, label, unit, source in db.signals()
        }
        catalog.update((entry["name"], dict(entry)) for entry in COMPUTED_LABELS)
        statuses = self.statuses() if statuses is None else statuses
        for name, entry in catalog.items():
            entry["status"] = statuses.get(name, "")
        return catalog

    def load_series(self, info: dict[str, Any]) -> TripSeries:
        """The samples of a trip, shared between requests: do not modify."""
        key = (info["file"], info["stamp"])
        with self._series_lock:
            found = self._series.get(key)
            if found is not None:
                self._series.move_to_end(key)
                return found
        series = self._read_series(info)
        with self._series_lock:
            self._series[key] = series
            while len(self._series) > 1 and (
                len(self._series) > MAX_CACHED_SERIES or sum(map(len, self._series.values())) > MAX_CACHED_SAMPLES
            ):
                self._series.popitem(last=False)
        return series

    def release_series(self) -> None:
        """Frees the samples kept in memory."""
        with self._series_lock:
            self._series.clear()

    def _read_series(self, info: dict[str, Any]) -> TripSeries:
        with TripDatabase(self.path_of(info)) as db:
            changes = TripSeries.on_change_names(self.signal_catalog(db, {}))  # only the sources matter here
            samples = self.disk.get_series(info["file"], info["stamp"])
            return TripSeries(db.series() if samples is None else samples, changes)

    def session_data(self, info: dict[str, Any], limit: int = MAX_POINTS_PER_SIGNAL) -> dict[str, Any]:
        """Series of a trip for the dashboard, at most `limit` points per signal. Each number is the step from the one
        before, the first one from 0: `t` in milliseconds since `t0`, `v` in units of the `p`-th decimal."""
        series = self.load_series(info).samples
        with TripDatabase(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
        t0 = info["t0"] or 0.0
        payload = {}
        for name, (ts, vs) in series.items():
            small_t, small_v = TripSeries.downsample(ts, vs, limit)
            values = [round(v, VALUE_DECIMALS) for v in small_v]
            digits = next(p for p in range(VALUE_DECIMALS + 1) if all(round(v, p) == v for v in values))
            payload[name] = {
                "t": steps([round((t - t0) * 1000) for t in small_t]),
                "p": digits,
                "v": steps([round(v * 10**digits) for v in values]),
            }
        return {"session": info, "t0": t0, "signals": payload, "catalog": catalog}

    def range_of(self, info: dict[str, Any], query: dict[str, list[str]]) -> tuple[float, float]:
        """Time range asked in `query` (`from`, `to` in s from the start), kept inside the trip."""
        t0, t1 = info["t0"] or 0.0, info["t1"] or 0.0
        start = t0 + query_number(query, "from", 0.0)
        end = t0 + query_number(query, "to", t1 - t0)
        return max(start, t0), min(max(end, start), t1)

    def session_stats(self, info: dict[str, Any], start: float, end: float) -> dict[str, Any]:
        """Indicators of a trip between `start` and `end`."""
        with TripDatabase(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
        span = Span(self.load_series(info), start, end)
        t0 = info["t0"] or 0.0
        table = span.table(catalog)
        for row in table:  # times of the extremes, like those of session_data: the page jumps to them
            row["min_t"] = round(row.pop("min_ts") - t0, 3)
            row["max_t"] = round(row.pop("max_ts") - t0, 3)
        return {
            "kpis": span.kpis(),
            "phases": span.phases(),
            "speed_hist": span.speed_profile(),
            "gg": span.gg_cloud(),
            "table": table,
            "histograms": span.histograms(),
            "heatmap": span.heatmap(),
            "from": start - t0,
            "to": end - t0,
        }

    def session_events(self, info: dict[str, Any]) -> dict[str, Any]:
        """Events of a trip, with the poller's misses and refusals."""
        t0 = info["t0"] or 0.0
        # Misses and refusals come from the poller: they are only in the original session, not in a recomputation.
        original = self.root / f"{info['id']}.sqlite"
        source = original if info["redecoded"] and original.exists() else self.path_of(info)
        with TripDatabase(source) as db:
            counts, misses, events = db.event_counts(), db.misses(), db.last_events(t0)
        with TripDatabase(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
            rates = db.sample_rates()
        signals = [
            {
                **catalog.get(name, {"name": name, "label": name, "unit": "", "status": ""}),
                "samples": count,
                "rate": rate,
                "misses": misses.get(name, 0),
            }
            for name, count, rate in rates
        ]
        return {"counts": counts, "signals": signals, "events": events}

    def complete_sessions(self) -> list[dict[str, Any]]:
        """The trips and tests that receive nothing more, newest first."""
        return [info for info in self.list_sessions() if not info["incomplete"]]

    def finished_trips(self) -> tuple[dict[str, Any], ...]:
        """What the All trips tab adds up: the complete trips, not stationary tests."""
        return tuple(info for info in self.complete_sessions() if info["kind"] == "trip")

    def trip_totals(self, info: dict[str, Any]) -> TripTotals:
        """The additive summary of a finished trip, computed once per file version."""
        key = (info["file"], info["stamp"])
        with self._totals_lock:
            found = self._totals.get(key)
        if found is not None:
            return found
        stored = self.disk.get(info["file"], "totals", info["stamp"])
        if stored is not None:
            found = TripTotals.from_json(stored)
            with self._totals_lock:
                self._totals[key] = found
            return found
        with self._series_lock:
            series = self._series.get(key)  # already in memory if the trip was just opened
        if series is None:
            series = self._read_series(info)  # not load_series: scanning the trips would evict the ones being viewed
        found = TripTotals.of(Span(series, info["t0"] or 0.0, info["t1"] or 0.0))
        self.disk.put(info["file"], "totals", info["stamp"], found.to_json())
        with self._totals_lock:
            self._totals[key] = found
        return found

    def overall(self, infos: tuple[dict[str, Any], ...]) -> dict[str, Any]:
        """The All trips summary of `infos`; kept on disk for this set of trip versions and these statuses."""
        statuses = self.statuses()
        versions = [[info["file"], info["stamp"]] for info in infos]
        key = hashlib.sha256(json.dumps([versions, sorted(statuses.items())]).encode()).hexdigest()[:16]
        stored = self.disk.get(ALL_TRIPS, "overall", key)
        if stored is not None:
            return stored
        trips = AllTrips()
        for info in infos:
            trips.add(info, self.trip_totals(info))
        merged = trips.summary(statuses)
        self.disk.put(ALL_TRIPS, "overall", key, merged)
        wanted = {(info["file"], info["stamp"]) for info in infos}
        with self._totals_lock:
            for stale in [k for k in self._totals if k not in wanted]:  # trip recomputed or deleted
                del self._totals[stale]
        return merged


def steps(numbers: list[int]) -> list[int]:
    """Each number as the difference from the one before: small ones, which compress well."""
    return [b - a for a, b in pairwise([0, *numbers])]


def query_number(query: dict[str, list[str]], key: str, default: float) -> float:
    """Number `key` of a query string, `default` if missing or invalid."""
    try:
        value = float(query[key][0])
    except (KeyError, IndexError, ValueError):
        return default
    return value if math.isfinite(value) else default
