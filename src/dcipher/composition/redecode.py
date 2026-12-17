"""The recomputation of a session."""

from pathlib import Path

from .. import __version__
from ..cli_error import CliError
from ..domain.signals.definitions import Definitions
from ..infrastructure.sessions.frame_recorder import FrameRecorder
from ..infrastructure.sessions.raw_frame import RawFrame
from ..infrastructure.sessions.raw_log import RawLog
from ..infrastructure.sessions.session_db import SessionDb

SUFFIX = ".redecode.sqlite"


class Redecode:
    """Decodes a session again from its raw log, with the current definitions."""

    def __init__(self, defs: Definitions) -> None:
        self._defs = defs

    def execute(self, raw: Path, out: Path | None, overwrite: bool) -> Path:
        """Writes the new session in `out`, next to the raw log by default; returns its path."""
        frames = list(RawLog.read(raw))
        if not frames:
            raise CliError(f"no readable frame in {raw}")
        target = out or raw.with_suffix(SUFFIX)
        if overwrite:
            self._remove(target)
        self._decode(frames, raw, target)
        return target

    def _decode(self, frames: list[RawFrame], raw: Path, target: Path) -> None:
        first, last = frames[0], frames[-1]
        db = SessionDb(
            target,
            self._defs,
            iface=first.iface,
            mode="redecode",
            raw_file=raw.name,
            tool_version=__version__,
            started_utc=SessionDb.utc_iso(first.ts),
        )
        recorder = FrameRecorder(self._defs, None, db, first.iface)
        for frame in frames:
            recorder.handle(frame)
        db.close(ended_utc=SessionDb.utc_iso(last.ts))
        recorder.print_counts()

    @staticmethod
    def _remove(target: Path) -> None:
        if not target.name.endswith(SUFFIX):
            raise CliError(f"--overwrite only replaces a .redecode.sqlite file, not {target.name}")
        for suffix in ("", "-wal", "-shm"):
            target.with_name(target.name + suffix).unlink(missing_ok=True)
