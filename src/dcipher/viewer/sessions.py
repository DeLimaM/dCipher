"""Recorded trips: list, read-only reading (SQLite), summaries, measures in memory.

Read-only: this module never opens the bus and never writes to the sessions; it only keeps what it computed per
trip in `<sessions>/.cache/` when that folder can be written (tripcache.py).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..core.definitions import UNSEEN, Definitions
from ..core.tripfile import POLL_PAUSED, POLL_RESUMED, POLL_SENT_AGAIN, POLL_UNSENT, SIGNAL_DROPPED
from .analysis import compute_kpis, merge_totals, phase_runs, totals_from_json, totals_to_json, trip_totals
from .distributions import (
    HISTOGRAMS,
    band_counts,
    gg_cloud,
    heat_label,
    heat_measure,
    heatmap,
    histogram,
    speed_profile,
)
from .measures import (
    COUNTER_L100_LABEL,
    COUNTER_L100_SIGNAL,
    COUNTER_ML_PER_COUNT,
    RATE_LABEL,
    RATE_SIGNAL,
    VALID_RAW,
)
from .timeseries import (
    HOLD_CAP_SECONDS,
    counter_series,
    counter_total,
    downsample,
    measure_column,
    measure_rows,
    on_change_names,
)
from .tripcache import TripCache

LIVE_STALE_SECONDS = 20.0  # not written for this long: interrupted session, not live


MAX_POINTS_PER_SIGNAL = 20000


MAX_CACHED_SERIES = 4  # trips kept in memory for the statistics of a span


TRIP_MIN_KM = 0.2  # below that: stationary test or manoeuvre, not a trip


ALL_TRIPS = "all-trips"  # cache entry of the merged All trips summary, next to the per-trip ones


def _uses_wal(path: Path) -> bool:
    """Byte 18 of the SQLite header: 2 for WAL, 1 for the classic journal."""
    try:
        with path.open("rb") as fh:
            fh.seek(18)
            return fh.read(1) != b"\x01"
    except OSError:
        return True


def _wal_in_use(path: Path) -> bool:
    """A non-empty -wal file: a writer has, or may have, data not yet in the database file."""
    try:
        return path.with_name(path.name + "-wal").stat().st_size > 0
    except OSError:
        return False


def open_readonly(path: Path) -> sqlite3.Connection:
    """Opens a trip database without ever writing to it nor next to it.

    A WAL database is read as immutable (no -wal nor -shm created next to it) when nothing can be pending in its WAL:
    folder not writable (NAS read-only mount, where SQLite could not create the -shm anyway), or no non-empty -wal
    file (finished trip). A trip being recorded, or a database with a classic journal (live data received by the NAS),
    reads normally: locks work there. Sorting stays in memory: the NAS reception service has no writable /tmp.
    """
    frozen = _uses_wal(path) and (not os.access(path.parent, os.W_OK) or not _wal_in_use(path))
    immutable = "&immutable=1" if frozen else ""
    db = sqlite3.connect(f"file:{quote(str(path))}?mode=ro{immutable}", uri=True, timeout=2.0, check_same_thread=False)
    db.execute("PRAGMA temp_store = MEMORY")
    return db


def parse_iso(text: str | None) -> float | None:
    """Timestamp of an ISO 8601 text, None if empty."""
    return datetime.fromisoformat(text).timestamp() if text else None


def _integral(db: sqlite3.Connection, signal: str) -> tuple[float | None, float | None]:
    """Time integral (value × hours, each value held 30 s at most) and maximum of a signal."""
    return db.execute(
        "SELECT SUM(v * dt) / 3600, MAX(v) FROM (SELECT value AS v, "
        "MIN(LEAD(ts) OVER (ORDER BY ts) - ts, ?) AS dt FROM sample WHERE signal = ?)",
        (HOLD_CAP_SECONDS, signal),
    ).fetchone()


def _polled_signal(db: sqlite3.Connection, detail: str) -> str | None:
    """Name of the polled signal a polling event is about. The board writes the request (service, then identifier on
    two bytes, in hex), the laptop's poller the signal's name."""
    row = db.execute("SELECT name FROM signal WHERE name = ?", (detail,)).fetchone()
    if row is None and len(detail) >= 6:
        service, ident = detail[:2].upper(), detail[2:6].upper()
        source = f"{service}:{ident[2:] if service == '01' else ident}"  # as SessionDb writes it
        row = db.execute("SELECT name FROM signal WHERE source = ?", (source,)).fetchone()
    return row[0] if row else None


UNSENT_MIN_S = 5.0  # a shorter run of requests the board could not send costs a few samples: not reported


def silenced_requests(db: sqlite3.Connection, t0: float) -> list[dict[str, Any]]:
    """The polling that worked in this trip, then went silent, one entry per episode, `from` and `to` in seconds since
    `t0` (`to` None: until the end of the trip):
    - `paused`: a request that had answered, paused by the board until it answers again;
    - `dropped`: a request removed for the rest of the trip after it had answered. One removed without ever
      answering is a PID the engine computer does not support: left out;
    - `unsent`: the board's CAN driver refused every request for UNSENT_MIN_S or more (no `request`, no `signal`).
    """
    found: list[dict[str, Any]] = []
    paused: dict[str, dict[str, Any]] = {}
    unsent: dict[str, Any] | None = None
    rows = db.execute(
        "SELECT ts, kind, detail FROM event WHERE kind IN (?, ?, ?, ?, ?) ORDER BY ts",
        (SIGNAL_DROPPED, POLL_PAUSED, POLL_RESUMED, POLL_UNSENT, POLL_SENT_AGAIN),
    ).fetchall()
    for ts, kind, detail in rows:
        at = round(ts - t0, 1)
        request = (detail or "")[:6] if kind != SIGNAL_DROPPED else detail or ""
        if kind == POLL_RESUMED:
            if request in paused:
                paused.pop(request)["to"] = at
            continue
        if kind == POLL_UNSENT:
            unsent = {"kind": "unsent", "request": None, "signal": None, "from": at, "to": None}
            found.append(unsent)
            continue
        if kind == POLL_SENT_AGAIN:
            if unsent is not None:
                unsent["to"] = at
                unsent = None
            continue
        signal = _polled_signal(db, request)
        if kind == SIGNAL_DROPPED:
            answered = (
                signal is not None
                and db.execute("SELECT 1 FROM sample WHERE signal = ? AND ts < ? LIMIT 1", (signal, ts)).fetchone()
            )
            if not answered:
                continue
        entry = {"kind": kind.split("_")[1], "request": request, "signal": signal, "from": at, "to": None}
        found.append(entry)
        if kind == POLL_PAUSED:
            paused[request] = entry
    short = [e for e in found if e["kind"] == "unsent" and e["to"] is not None and e["to"] - e["from"] < UNSENT_MIN_S]
    return [e for e in found if e not in short]


def _trip_summary(db: sqlite3.Connection) -> dict[str, Any]:
    """What is needed to recognise a trip in a long list, without loading its measures."""
    distance, top_speed = _integral(db, "speed_can")
    # The 66A counter first, as in the trip's statistics; the injected quantity for trips without it.
    counts = counter_total(
        [v for (v,) in db.execute("SELECT value FROM sample WHERE signal = 'fuel_counter' ORDER BY ts")]
    )
    fuel = counts * COUNTER_ML_PER_COUNT / 1000 if counts else _integral(db, "fuel_inj_lh")[0]
    distance = distance or 0.0
    modes = {row[0] for row in db.execute("SELECT DISTINCT value FROM sample WHERE signal = 'eco_mode'")}
    first = db.execute(  # 0x5DA sends 0xFF (215 °C) at key-on: the first real reading
        "SELECT value FROM sample WHERE signal = 'coolant_can' AND value != 215 ORDER BY ts LIMIT 1"
    ).fetchone()
    return {
        "distance_km": distance,
        "top_speed": top_speed,
        "l100": 100 * fuel / distance if fuel and distance >= TRIP_MIN_KM else None,
        "eco": {frozenset({1.0}): "eco", frozenset({2.0}): "normal"}.get(frozenset(modes), "mixed" if modes else None),
        "coolant_start": first[0] if first else None,
    }


@dataclass
class SessionStore:
    """Trips of a folder: descriptions, series, totals, with memory and disk caches."""

    root: Path
    defs: Definitions | None = None
    _cache: dict[Path, tuple[tuple[float, int], dict[str, Any]]] = field(default_factory=dict)
    _series: OrderedDict[tuple[str, str], dict[str, tuple[list[float], list[float]]]] = field(
        default_factory=OrderedDict
    )
    _series_lock: threading.Lock = field(default_factory=threading.Lock)
    # Summary of each finished trip (All trips tab): a few KB, kept as long as this version exists.
    _totals: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    _totals_lock: threading.Lock = field(default_factory=threading.Lock)
    _disk: TripCache = field(init=False)
    _seen_key: str = field(init=False)

    def __post_init__(self) -> None:
        self._disk = TripCache(self.root)
        # A description lists the `unseen` signals a trip fills: it depends on which signals are `unseen`.
        unseen = sorted(n for n, status in (self.defs.statuses() if self.defs else {}).items() if status == UNSEEN)
        self._seen_key = hashlib.sha256(",".join(unseen).encode()).hexdigest()[:8]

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
        written = max(stat.st_mtime, wal_stat.st_mtime if wal_stat else 0.0)
        key = (
            stat.st_mtime,
            stat.st_size + (wal_stat.st_size if wal_stat else 0),
        )  # reading a database touches the WAL's date
        cached = self._cache.get(path)
        if cached is not None and cached[0] == key and not cached[1]["live"]:
            return cached[1]
        disk_key = f"{key[0]}-{key[1]}/{self._seen_key}"
        stored = self._disk.get(path.name, "info", disk_key)
        if stored is not None:  # never a live trip: those are not stored
            info = self._with_context(path, stored)
            self._cache[path] = (key, info)
            return info
        try:
            with open_readonly(path) as db:
                row = db.execute(
                    "SELECT started_utc, ended_utc, iface, mode, vin, defs_version, raw_file FROM session"
                ).fetchone()
                samples, first, last = db.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM sample").fetchone()
                events = db.execute("SELECT COUNT(*) FROM event").fetchone()[0]
                summary = _trip_summary(db)
                seen = self._seen(db)
            # Polling events are only in the original session, not in a recomputation.
            original = path.with_name(f"{path.name.split('.', 1)[0]}.sqlite")
            with open_readonly(original if original.exists() else path) as db:
                silenced = silenced_requests(db, first if first is not None else 0.0)
        except sqlite3.Error:
            return None
        if row is None:
            return None
        ended = row[1]
        info = {
            "id": path.name.split(".", 1)[0],
            "file": path.name,
            "stamp": f"{key[0]}-{key[1]}",  # changes if the file changes: identifies this version of the trip
            "redecoded": ".redecode." in path.name,
            "started": row[0],
            "ended": ended,
            "iface": row[2],
            "mode": row[3],
            "vin": row[4],
            "defs_version": row[5],
            "samples": samples,
            "events": events,
            "t0": first if first is not None else parse_iso(row[0]),
            "t1": last if last is not None else parse_iso(row[0]),
            "live": not ended and time.time() - written <= LIVE_STALE_SECONDS,
            "interrupted": not ended and time.time() - written > LIVE_STALE_SECONDS,
            **summary,
            "kind": "trip" if summary["distance_km"] >= TRIP_MIN_KM else "stopped" if samples else "empty",
            "seen": seen,
            "silenced": silenced,
        }
        info["duration_s"] = max((info["t1"] or 0) - (info["t0"] or 0), 0)
        if not info["live"]:
            self._disk.put(path.name, "info", disk_key, info)
        info = self._with_context(path, info)
        self._cache[path] = (key, info)
        return info

    def _seen(self, db: sqlite3.Connection) -> list[str]:
        """The `unseen` signals that take at least two valid values in this session: the car fills the field."""
        names = [name for name, status in (self.defs.statuses() if self.defs else {}).items() if status == UNSEEN]
        if not names:
            return []
        values: dict[str, set[float]] = {}
        marks = ",".join("?" * len(names))
        query = f"SELECT DISTINCT signal, value FROM sample WHERE signal IN ({marks})"
        for name, value in db.execute(query, names):
            if name not in VALID_RAW or value in VALID_RAW[name]:
                values.setdefault(name, set()).add(value)
        return sorted(name for name, found in values.items() if len(found) >= 2)

    def statuses(self) -> dict[str, str]:
        """Statuses of the definitions, without `unseen` for the signals a session shows changing."""
        if self.defs is None:
            return {}
        seen = {name for info in self.list_sessions() for name in info["seen"]}
        return {name: status for name, status in self.defs.statuses().items() if status != UNSEEN or name not in seen}

    def list_sessions(self) -> list[dict[str, Any]]:
        """Every trip of the folder, newest first, one version per id: live, else recomputed, else original."""
        by_id: dict[str, list[dict[str, Any]]] = {}
        if not self.root.is_dir():
            return []
        for path in sorted(self.root.glob("*.sqlite")):
            info = self._describe(path)
            if info is not None:
                by_id.setdefault(info["id"], []).append(info)
        chosen = []
        for versions in by_id.values():
            live = [v for v in versions if v["live"]]
            redecoded = [v for v in versions if v["redecoded"]]
            chosen.append(live[0] if live else redecoded[0] if redecoded else versions[0])
        return sorted(chosen, key=lambda s: s["started"] or "", reverse=True)

    def find(self, session_id: str) -> dict[str, Any] | None:
        """The trip with this id, if any."""
        return next((s for s in self.list_sessions() if s["id"] == session_id), None)

    def path_of(self, info: dict[str, Any]) -> Path:
        """Path of a trip's file."""
        return self.root / info["file"]

    def signal_catalog(
        self, db: sqlite3.Connection, statuses: dict[str, str] | None = None
    ) -> dict[str, dict[str, Any]]:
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
            for name, label, unit, source in db.execute("SELECT name, label, unit, source FROM signal")
        }
        catalog[RATE_SIGNAL] = dict(RATE_LABEL)
        catalog[COUNTER_L100_SIGNAL] = dict(COUNTER_L100_LABEL)
        statuses = self.statuses() if statuses is None else statuses
        for name, entry in catalog.items():
            entry["status"] = statuses.get(name, "")
        return catalog

    def load_series(self, info: dict[str, Any]) -> dict[str, tuple[list[float], list[float]]]:
        """The measures of a trip. Shared between requests once the trip is finished: do not modify."""
        if info["live"]:
            return self._read_series(info)
        key = (info["file"], info["stamp"])
        with self._series_lock:
            found = self._series.get(key)
            if found is not None:
                self._series.move_to_end(key)
                return found
        series = self._read_series(info)
        with self._series_lock:
            self._series[key] = series
            while len(self._series) > MAX_CACHED_SERIES:
                self._series.popitem(last=False)
        return series

    def _read_series(self, info: dict[str, Any]) -> dict[str, tuple[list[float], list[float]]]:
        series: dict[str, tuple[list[float], list[float]]] = {}
        flow_rows: list[tuple[float, str, float]] = []
        with open_readonly(self.path_of(info)) as db:
            for name, ts, value in db.execute("SELECT signal, ts, value FROM sample ORDER BY ts"):
                entry = series.get(name)
                if entry is None:
                    entry = series[name] = ([], [])
                entry[0].append(ts)
                entry[1].append(value)
                if name in ("fuel_counter", "speed_can"):
                    flow_rows.append((ts, name, value))
        series.update(counter_series(flow_rows))
        return series

    def session_data(self, info: dict[str, Any], limit: int = MAX_POINTS_PER_SIGNAL) -> dict[str, Any]:
        """Series of a trip for the dashboard, at most `limit` points per signal."""
        series = self.load_series(info)
        with open_readonly(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
            last_rowid = db.execute("SELECT COALESCE(MAX(rowid), 0) FROM sample").fetchone()[0]
        t0 = info["t0"] or 0.0
        payload = {}
        for name, (ts, vs) in series.items():
            small_t, small_v = downsample(ts, vs, limit)
            payload[name] = {"t": [round(t - t0, 3) for t in small_t], "v": [round(v, 4) for v in small_v]}
        return {"session": info, "t0": t0, "signals": payload, "catalog": catalog, "last_rowid": last_rowid}

    def range_of(self, info: dict[str, Any], query: dict[str, list[str]]) -> tuple[float, float]:
        """Time range asked in `query` (`from`, `to` in s from the start), kept inside the trip."""
        t0, t1 = info["t0"] or 0.0, info["t1"] or 0.0
        start = t0 + query_number(query, "from", 0.0)
        end = t0 + query_number(query, "to", t1 - t0)
        return max(start, t0), min(max(end, start), t1)

    def session_stats(self, info: dict[str, Any], start: float, end: float) -> dict[str, Any]:
        """Indicators of a trip between `start` and `end`."""
        series = self.load_series(info)
        with open_readonly(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
        changes = on_change_names(catalog)
        n = max(int(end - start), 0)
        columns = {key: measure_column(series, key, start, n, changes) for key in HISTOGRAMS}
        histograms = {key: histogram(key, band_counts(column, HISTOGRAMS[key][1])) for key, column in columns.items()}
        heat_y = heat_measure(series)
        heat = None
        if heat_y:
            heat = heatmap(columns["rpm"], measure_column(series, heat_y, start, n, changes), heat_label(heat_y))
        t0 = info["t0"] or 0.0
        table = measure_rows(series, catalog, changes, start, end)
        for row in table:  # times of the extremes, like those of session_data: the page jumps to them
            row["min_t"] = round(row.pop("min_ts") - t0, 3)
            row["max_t"] = round(row.pop("max_ts") - t0, 3)
        return {
            "kpis": compute_kpis(series, start, end, changes),
            "phases": phase_runs(series, start, end, changes),
            "speed_hist": speed_profile(columns["speed"]),
            "gg": gg_cloud(*(measure_column(series, key, start, n, changes) for key in ("lat_g", "long_g"))),
            "table": table,
            "histograms": histograms,
            "heatmap": heat,
            "from": start - (info["t0"] or 0.0),
            "to": end - (info["t0"] or 0.0),
        }

    def session_counts(self, info: dict[str, Any]) -> dict[str, int]:
        """Event counters only (misses, refusals, error frames): light enough to follow live."""
        original = self.root / f"{info['id']}.sqlite"
        source = original if info["redecoded"] and original.exists() else self.path_of(info)
        with open_readonly(source) as db:
            return dict(db.execute("SELECT kind, COUNT(*) FROM event GROUP BY kind").fetchall())

    def session_events(self, info: dict[str, Any]) -> dict[str, Any]:
        """Events of a trip, with the poller's misses and refusals."""
        t0 = info["t0"] or 0.0
        # Misses and refusals come from the poller: they are only in the original session, not in a recomputation.
        original = self.root / f"{info['id']}.sqlite"
        source = original if info["redecoded"] and original.exists() else self.path_of(info)
        with open_readonly(source) as db:
            counts = dict(db.execute("SELECT kind, COUNT(*) FROM event GROUP BY kind").fetchall())
            misses = dict(
                db.execute("SELECT detail, COUNT(*) FROM event WHERE kind = 'miss' GROUP BY detail").fetchall()
            )
            rows = db.execute("SELECT ts, kind, detail FROM event ORDER BY ts DESC LIMIT 300").fetchall()
        with open_readonly(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
            rates = db.execute("SELECT signal, COUNT(*), MIN(ts), MAX(ts) FROM sample GROUP BY signal").fetchall()
        signals = [
            {
                **catalog.get(name, {"name": name, "label": name, "unit": "", "status": ""}),
                "samples": count,
                "rate": count / (last - first) if last > first else None,
                "misses": misses.get(name, 0),
            }
            for name, count, first, last in sorted(rates)
        ]
        return {
            "counts": counts,
            "signals": signals,
            "events": [{"t": round(ts - t0, 1), "kind": kind, "detail": detail} for ts, kind, detail in rows],
        }

    def finished_trips(self) -> tuple[dict[str, Any], ...]:
        """What the All trips tab adds up: the trips (not stationary tests), except the live one."""
        return tuple(s for s in self.list_sessions() if s["kind"] == "trip" and not s["live"])

    def trip_totals(self, info: dict[str, Any]) -> dict[str, Any]:
        """The additive summary of a finished trip, computed once per file version."""
        key = (info["file"], info["stamp"])
        with self._totals_lock:
            found = self._totals.get(key)
        if found is not None:
            return found
        stored = self._disk.get(info["file"], "totals", info["stamp"])
        if stored is not None:
            found = totals_from_json(stored)
            with self._totals_lock:
                self._totals[key] = found
            return found
        with self._series_lock:
            series = self._series.get(key)  # already in memory if the trip was just opened
        if series is None:
            series = self._read_series(info)  # not load_series: scanning the trips would evict the ones being viewed
        with open_readonly(self.path_of(info)) as db:
            changes = on_change_names(self.signal_catalog(db, {}))  # only the sources matter here
        found = trip_totals(series, changes, info["t0"] or 0.0, info["t1"] or 0.0)
        self._disk.put(info["file"], "totals", info["stamp"], totals_to_json(found))
        with self._totals_lock:
            self._totals[key] = found
        return found

    def overall(self, infos: tuple[dict[str, Any], ...]) -> dict[str, Any]:
        """The All trips summary of `infos`; kept on disk for this set of trip versions and these statuses."""
        statuses = self.statuses()
        versions = [[info["file"], info["stamp"]] for info in infos]
        key = hashlib.sha256(json.dumps([versions, sorted(statuses.items())]).encode()).hexdigest()[:16]
        stored = self._disk.get(ALL_TRIPS, "overall", key)
        if stored is not None:
            return stored
        merged = merge_totals([(info, self.trip_totals(info)) for info in infos], statuses)
        self._disk.put(ALL_TRIPS, "overall", key, merged)
        wanted = {(info["file"], info["stamp"]) for info in infos}
        with self._totals_lock:
            for stale in [k for k in self._totals if k not in wanted]:  # trip recomputed or deleted
                del self._totals[stale]
        return merged

    def prepare(self) -> int:
        """Computes and keeps on disk what a dashboard needs for every finished trip; drops entries of removed files.

        Run by whoever can write the folder (the NAS reception service), so that the dashboard computes nothing.
        Returns the number of finished trips.
        """
        trips = self.finished_trips()
        failed = []
        for info in trips:
            try:
                self.trip_totals(info)
            except sqlite3.Error as exc:
                failed.append(f"{info['file']} ({exc})")
        self._disk.purge({ALL_TRIPS, *(path.name for path in self.root.glob("*.sqlite"))})
        if failed:  # the others are kept; All trips waits for every trip to be readable
            raise RuntimeError(f"unreadable trips: {', '.join(failed)}")
        self.overall(trips)
        return len(trips)

    def tail(
        self, info: dict[str, Any], after: int, limit: int = 5000
    ) -> tuple[list[tuple[int, float, str, float]], bool]:
        """Samples written after rowid `after`, and whether the trip has ended."""
        with open_readonly(self.path_of(info)) as db:
            rows = db.execute(
                "SELECT rowid, ts, signal, value FROM sample WHERE rowid > ? ORDER BY rowid LIMIT ?", (after, limit)
            ).fetchall()
            ended = db.execute("SELECT ended_utc FROM session").fetchone()[0]
        return rows, bool(ended)


def query_number(query: dict[str, list[str]], key: str, default: float) -> float:
    """Number `key` of a query string, `default` if missing or invalid."""
    try:
        value = float(query[key][0])
    except (KeyError, IndexError, ValueError):
        return default
    return value if math.isfinite(value) else default
