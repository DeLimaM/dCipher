"""The whole-trip answers of the dashboard, as sent: JSON, compressed, with their entity tag.

A finished trip no longer changes, so its answers are computed ahead and kept on disk next to the trips
(`tripcache.py`) by whoever may write there: the NAS dashboard, which only reads that folder, opens a long trip as fast
as a short one. Without a stored answer, it is computed on demand.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
from collections.abc import Callable
from functools import partial
from typing import Any

from ..web.http.response import JSON_TYPE, Response
from .sessions import ALL_TRIPS, SessionStore

GZIP_LEVEL = 6  # compressed once, then served again
SERIES_MIN_SAMPLES = 300_000  # about 20 min: below, the database is read in less than half a second

Entry = tuple[str, str, str]  # trip file, kind of result, key


class TripAnswers:
    """The answers about one trip: `data` (its curves), `stats` (its indicators), `events` (its diagnostics)."""

    def __init__(self, store: SessionStore) -> None:
        self.store = store
        self._compute: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "data": store.session_data,
            "stats": lambda info: store.session_stats(info, info["t0"] or 0.0, info["t1"] or 0.0),
            "events": store.session_events,
        }
        self._stored: set[Entry] = set()  # entries already seen on disk by `prepare`

    @staticmethod
    def respond(value: Any) -> Response:
        """`value` as a compressed JSON answer."""
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        return Response.hashed(body, JSON_TYPE, GZIP_LEVEL)

    def get(self, info: dict[str, Any], kind: str) -> Response:
        """The answer stored for this version of the trip, otherwise computed now."""
        stored = self.store.disk.get_bytes(info["file"], kind, self._key(info, self._context()))
        if stored is not None:
            etag, gz = stored
            return Response(content_type=JSON_TYPE, etag=etag, gz=gz)
        return self.respond(self._compute[kind](info))

    def prepare(self) -> int:
        """Computes and stores what a dashboard needs for every complete trip, newest first; drops the entries of
        removed files.

        Run by whoever can write the folder (the NAS reception service), so that the dashboard computes nothing.
        Returns the number of finished trips.
        """
        store = self.store
        failed = []
        wanted = set()
        context = self._context()  # once: it goes through every trip
        for info in store.complete_sessions():
            try:
                wanted |= self._prepare_trip(info, self._key(info, context))
                if info["kind"] == "trip":
                    store.trip_totals(info)
            except sqlite3.Error as exc:
                failed.append(f"{info['file']} ({exc})")
            finally:
                store.release_series()  # millions of numbers: one trip in memory at a time
        self._stored = wanted
        store.disk.purge({ALL_TRIPS, *(path.name for path in store.root.glob("*.sqlite"))})
        if failed:  # the others are kept; All trips waits for every trip to be readable
            raise RuntimeError(f"unreadable trips: {', '.join(failed)}")
        trips = store.finished_trips()
        store.overall(trips)
        return len(trips)

    def _prepare_trip(self, info: dict[str, Any], key: str) -> set[Entry]:
        """Stores the missing entries of a trip; returns all its entries."""
        file, disk = info["file"], self.store.disk
        writers: dict[Entry, Callable[[Entry], bool]] = {
            (file, kind, key): partial(self._store_answer, info) for kind in self._compute
        }
        if info["samples"] >= SERIES_MIN_SAMPLES:
            samples = self.store.load_series
            writers[file, "series", info["stamp"]] = lambda _: disk.put_series(
                file, info["stamp"], samples(info).samples
            )
        for entry, write in writers.items():
            if entry not in self._stored and not disk.has_bytes(*entry) and not write(entry):
                raise OSError(f"cannot store {entry[1]} of {file}")  # disk full: no use computing the other trips
        return set(writers)

    def _store_answer(self, info: dict[str, Any], entry: Entry) -> bool:
        response = self.respond(self._compute[entry[1]](info))
        gz = response.gz if response.gz is not None else gzip.compress(response.body, GZIP_LEVEL, mtime=0)
        return self.store.disk.put_bytes(*entry, response.etag, gz)

    def _context(self) -> list[Any]:
        """What every answer depends on besides its trip and the code: the definitions and their statuses."""
        version = self.store.defs.sha256 if self.store.defs else ""
        return [version, sorted(self.store.statuses().items())]

    @staticmethod
    def _key(info: dict[str, Any], context: list[Any]) -> str:
        """Identifies an answer's content: the trip's description, its file version included, and the context."""
        return hashlib.sha256(json.dumps([info, context], sort_keys=True).encode()).hexdigest()[:24]
