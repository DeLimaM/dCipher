"""Les trajets enregistrés : liste, lecture en lecture seule (SQLite), résumés, mesures en mémoire.

Lecture seule : ce module n'ouvre jamais le bus et n'écrit jamais dans les sessions.
"""

from __future__ import annotations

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

from ..core.definitions import Definitions
from .analysis import (
    BOOST_BAR_EDGES,
    HOLD_CAP_SECONDS,
    PEDAL_EDGES,
    RPM_EDGES,
    SPEED_EDGES,
    CounterRate,
    bands,
    cap_for,
    compute_kpis,
    downsample,
    heatmap,
    hold_column,
    measure_rows,
    on_change_names,
    pedal_curves,
)
from .measures import (
    MEASURE_BY_ID,
    RATE_LABEL,
    RATE_SIGNAL,
    source_of,
)

LIVE_STALE_SECONDS = 20.0  # sans écriture depuis ce délai : session interrompue, pas en direct


MAX_POINTS_PER_SIGNAL = 20000


MAX_CACHED_SERIES = 4  # trajets gardés en mémoire pour les statistiques d'une portion


TRIP_MIN_KM = 0.2  # en dessous : essai à l'arrêt ou manœuvre, pas un trajet


def _uses_wal(path: Path) -> bool:
    """Octet 18 de l'en-tête SQLite : 2 pour le WAL, 1 pour le journal classique."""
    try:
        with path.open("rb") as fh:
            fh.seek(18)
            return fh.read(1) != b"\x01"
    except OSError:
        return True


def open_readonly(path: Path) -> sqlite3.Connection:
    # Montage en lecture seule (NAS) : SQLite n'y peut pas créer le -shm d'une base en WAL, qui est donc figée.
    # Une base en journal classique (direct reçu par le NAS) se lit normalement : les verrous y fonctionnent.
    frozen = not os.access(path.parent, os.W_OK) and _uses_wal(path)
    immutable = "&immutable=1" if frozen else ""
    return sqlite3.connect(
        f"file:{quote(str(path))}?mode=ro{immutable}", uri=True, timeout=2.0, check_same_thread=False
    )


def parse_iso(text: str | None) -> float | None:
    return datetime.fromisoformat(text).timestamp() if text else None


def _integral(db: sqlite3.Connection, signal: str) -> tuple[float | None, float | None]:
    """Intégrale sur le temps (valeur × heures, chaque valeur tenue 30 s au plus) et maximum d'un signal."""
    return db.execute(
        "SELECT SUM(v * dt) / 3600, MAX(v) FROM (SELECT value AS v, "
        "MIN(LEAD(ts) OVER (ORDER BY ts) - ts, ?) AS dt FROM sample WHERE signal = ?)",
        (HOLD_CAP_SECONDS, signal),
    ).fetchone()


def _trip_summary(db: sqlite3.Connection) -> dict[str, Any]:
    """Ce qu'il faut pour reconnaître un trajet dans une longue liste, sans charger ses mesures."""
    distance, top_speed = _integral(db, "speed")
    if distance is None:
        distance, top_speed = _integral(db, "speed_can")
    fuel, _ = _integral(db, "fuel_inj_lh")
    distance = distance or 0.0
    modes = {row[0] for row in db.execute("SELECT DISTINCT value FROM sample WHERE signal = 'eco_mode'")}
    first = db.execute(
        "SELECT value FROM sample WHERE signal IN ('coolant', 'coolant_can') ORDER BY ts LIMIT 1"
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
    root: Path
    defs: Definitions | None = None
    _cache: dict[Path, tuple[tuple[float, int], dict[str, Any]]] = field(default_factory=dict)
    _series: OrderedDict[tuple[str, str], dict[str, tuple[list[float], list[float]]]] = field(
        default_factory=OrderedDict
    )
    _series_lock: threading.Lock = field(default_factory=threading.Lock)

    def _describe(self, path: Path) -> dict[str, Any] | None:
        stat = path.stat()
        wal = path.with_name(path.name + "-wal")
        wal_stat = wal.stat() if wal.exists() else None
        written = max(stat.st_mtime, wal_stat.st_mtime if wal_stat else 0.0)
        key = (
            stat.st_mtime,
            stat.st_size + (wal_stat.st_size if wal_stat else 0),
        )  # lire une base touche la date du WAL
        cached = self._cache.get(path)
        if cached is not None and cached[0] == key and not cached[1]["live"]:
            return cached[1]
        try:
            with open_readonly(path) as db:
                row = db.execute(
                    "SELECT started_utc, ended_utc, iface, mode, vin, defs_version, raw_file FROM session"
                ).fetchone()
                samples, first, last = db.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM sample").fetchone()
                events = db.execute("SELECT COUNT(*) FROM event").fetchone()[0]
                summary = _trip_summary(db)
        except sqlite3.Error:
            return None
        if row is None:
            return None
        ended = row[1]
        info = {
            "id": path.name.split(".", 1)[0],
            "file": path.name,
            "stamp": f"{key[0]}-{key[1]}",  # change si le fichier change : identifie cette version du trajet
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
        }
        info["duration_s"] = max((info["t1"] or 0) - (info["t0"] or 0), 0)
        raw = path.with_name(f"{info['id']}.log")
        info["raw_path"] = str(raw) if raw.exists() else None
        info["stale_defs"] = bool(self.defs and row[5] != self.defs.version)
        self._cache[path] = (key, info)
        return info

    def list_sessions(self) -> list[dict[str, Any]]:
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
        return next((s for s in self.list_sessions() if s["id"] == session_id), None)

    def path_of(self, info: dict[str, Any]) -> Path:
        return self.root / info["file"]

    def signal_catalog(self, db: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        # Libellé et unité des définitions actuelles : les anciennes sessions gardent ceux de leur enregistrement.
        known = {x.name: x for x in (*self.defs.signals, *self.defs.derived, *self.defs.broadcast)} if self.defs else {}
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
        statuses = self.defs.statuses() if self.defs else {}
        for name, entry in catalog.items():
            entry["status"] = statuses.get(name, "")
        return catalog

    def load_series(self, info: dict[str, Any]) -> dict[str, tuple[list[float], list[float]]]:
        """Les mesures d'un trajet. Partagées entre requêtes une fois le trajet terminé : à ne pas modifier."""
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
        with open_readonly(self.path_of(info)) as db:
            for name, ts, value in db.execute("SELECT signal, ts, value FROM sample ORDER BY ts"):
                entry = series.get(name)
                if entry is None:
                    entry = series[name] = ([], [])
                entry[0].append(ts)
                entry[1].append(value)
        if "fuel_counter" in series:
            rate = CounterRate()
            out_t: list[float] = []
            out_v: list[float] = []
            for ts, value in zip(*series["fuel_counter"], strict=True):
                for t, v in rate.feed(ts, value):
                    out_t.append(t)
                    out_v.append(v)
            if out_t:
                series[RATE_SIGNAL] = (out_t, out_v)
        return series

    def session_data(self, info: dict[str, Any], limit: int = MAX_POINTS_PER_SIGNAL) -> dict[str, Any]:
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
        t0, t1 = info["t0"] or 0.0, info["t1"] or 0.0
        start = t0 + query_number(query, "from", 0.0)
        end = t0 + query_number(query, "to", t1 - t0)
        return max(start, t0), min(max(end, start), t1)

    def session_stats(self, info: dict[str, Any], start: float, end: float) -> dict[str, Any]:
        series = self.load_series(info)
        with open_readonly(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
        changes = on_change_names(catalog)
        n = max(int(end - start), 0)

        def col(measure_id: str) -> list[float | None]:
            source = source_of(MEASURE_BY_ID[measure_id], series)
            if source is None:
                return [None] * n
            k = source.get("k", 1.0)
            column = hold_column(*series[source["s"]], start, n, cap=cap_for(source["s"], changes))
            return [None if v is None else v * k for v in column]

        heat_y = next((k for k in ("torque", "load", "boost") if source_of(MEASURE_BY_ID[k], series)), None)
        histograms = {
            "rpm": {
                "title": "Time by engine speed",
                "unit": "rpm",
                "type": "rpm",
                "bands": bands(col("rpm"), RPM_EDGES),
            },
            "speed": {
                "title": "Time by speed",
                "unit": "km/h",
                "type": "speed",
                "bands": bands(col("speed"), SPEED_EDGES),
            },
            "pedal": {
                "title": "Time by pedal",
                "unit": "%",
                "type": "pedal",
                "bands": bands(col("pedal"), PEDAL_EDGES),
            },
            "boost": {
                "title": "Time by boost pressure",
                "unit": "bar",
                "type": "pressure",
                "bands": bands(col("boost"), BOOST_BAR_EDGES),
            },
        }
        heat = None
        if heat_y:
            measure = MEASURE_BY_ID[heat_y]
            heat = heatmap(col("rpm"), col(heat_y), f"{measure['title']} ({measure['unit']})")
        return {
            "kpis": compute_kpis(series, start, end, changes),
            "table": measure_rows(series, catalog, changes, start, end),
            "histograms": histograms,
            "heatmap": heat,
            "from": start - (info["t0"] or 0.0),
            "to": end - (info["t0"] or 0.0),
        }

    def session_events(self, info: dict[str, Any]) -> dict[str, Any]:
        t0 = info["t0"] or 0.0
        # Manques et refus viennent du poller : ils ne sont que dans la session d'origine, pas dans un recalcul.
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

    def compare(self, a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
        def side(info: dict[str, Any]) -> dict[str, Any]:
            series = self.load_series(info)
            start, end = info["t0"] or 0.0, info["t1"] or 0.0
            with open_readonly(self.path_of(info)) as db:
                catalog = self.signal_catalog(db)
            changes = on_change_names(catalog)
            return {
                "session": info,
                "kpis": compute_kpis(series, start, end, changes),
                "stats": {row["id"]: row for row in measure_rows(series, catalog, changes, start, end)},
                "curves": pedal_curves(series, start, end, changes),
                "catalog": catalog,
            }

        return {"a": side(a), "b": side(b)}

    def tail(
        self, info: dict[str, Any], after: int, limit: int = 5000
    ) -> tuple[list[tuple[int, float, str, float]], bool]:
        with open_readonly(self.path_of(info)) as db:
            rows = db.execute(
                "SELECT rowid, ts, signal, value FROM sample WHERE rowid > ? ORDER BY rowid LIMIT ?", (after, limit)
            ).fetchall()
            ended = db.execute("SELECT ended_utc FROM session").fetchone()[0]
        return rows, bool(ended)


def query_number(query: dict[str, list[str]], key: str, default: float) -> float:
    try:
        value = float(query[key][0])
    except (KeyError, IndexError, ValueError):
        return default
    return value if math.isfinite(value) else default
