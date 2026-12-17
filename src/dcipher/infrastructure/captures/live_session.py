"""The session of the trip being received."""

import contextlib
import sqlite3
from pathlib import Path

from ... import __version__
from ...domain.signals.definitions import Definitions
from ...domain.signals.event import Event
from ...domain.trip.trip_event import TIME_ANCHOR, TripEvent
from ...domain.trip.trip_frame import TripFrame
from ..sessions.frame_recorder import FrameRecorder
from ..sessions.raw_frame import RawFrame
from ..sessions.raw_log import RawLog
from ..sessions.session_db import SessionDb
from ..sessions.trip_decoder import IFACE
from .capture_meta import CaptureMeta


class LiveSession:
    """Raw log and database that fill up as the trip arrives, readable meanwhile by the dashboard."""

    def __init__(self, sessions: Path, defs: Definitions, session_id: str, t0: float, capture: CaptureMeta) -> None:
        base = sessions / session_id
        # Recovery: the session is rebuilt from the captures, a half-written database is not continued.
        for leftover in (base.with_suffix(".sqlite"), base.with_name(f"{session_id}.sqlite-journal")):
            leftover.unlink(missing_ok=True)
        self._db = SessionDb(
            base.with_suffix(".sqlite"),
            defs,
            iface=IFACE,
            mode=capture.mode,
            raw_file=f"{session_id}.log",
            tool_version=f"{__version__} board {capture.firmware}",
            started_utc=SessionDb.utc_iso(t0),
            rollback_journal=True,
        )
        self._raw = RawLog(base.with_suffix(".log"))
        self._recorder = FrameRecorder(defs, self._raw, self._db, IFACE)

    def write(self, record: TripFrame | TripEvent, ts: float) -> None:
        """Adds one record, dated `ts`."""
        if isinstance(record, TripFrame):
            self._recorder.handle(RawFrame(ts, IFACE, record.can_id, False, False, record.data))
        elif record.kind != TIME_ANCHOR:
            self._recorder.add_events([Event(ts, record.kind, record.detail)])

    def commit(self) -> None:
        """Lets the dashboard see what was added."""
        self._raw.flush()
        self._db.commit()

    def close(self) -> None:
        """Closes the files, the session still marked as unfinished."""
        self._raw.close()
        self._db.suspend()

    def abandon(self) -> None:
        """Closes the files whatever state they are in."""
        with contextlib.suppress(OSError):
            self._raw.close()
        with contextlib.suppress(OSError, sqlite3.Error):
            self._db.suspend()
