"""The board plugged in over USB: its status and that of its archive, without going through its Wi-Fi.

Talks to the service commands of `firmware/main/usb_service.c`, CAN channel closed: nothing goes on the bus. The
whole-bus archive (`firmware/main/archive.c`) only goes to the NAS over the network. `XI`: version, poll list and
archive; `XD`: the WiCAN's microSD; `XT erase`: destructive capacity check of the microSD.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ESPRESSIF_VID = 0x303A
ANSWER_TIMEOUT = 3.0
SD_CHECK_TIMEOUT = 60.0  # writing then reading back about a hundred blocks, mounting a new archive
SECTOR_KIB = 4
MAX_LINE = 1024  # one-line answers
BELL = b"\a"


class BoardError(Exception):
    """The board cannot be opened, refused the command, or answered nothing readable."""

    pass


@dataclass(frozen=True)
class BoardInfo:
    """Answer to XI: firmware, poll list, archive storage and what is waiting for the NAS."""

    firmware: str
    plan: str  # version of the poll list, the NAS one or the firmware one
    store: str  # sd, flash (internal flash, without a microSD) or none
    unsent: int  # archive sectors not yet confirmed by the NAS
    sectors: int
    overwritten: int
    write_errors: int


@dataclass(frozen=True)
class SdInfo:
    """Answer to XD: state of the microSD and of its archive."""

    state: str  # ready, absent (no card answering), failed (unreadable archive), none (no reader)
    detect: int | None = None  # card detect pin, raw
    size_mb: int = 0
    card_id: str = ""
    sectors: int = 0
    next_seq: int = 0
    sent_seq: int = 0
    overwritten: int = 0
    rolled: int = 0
    formatted: bool = False

    @property
    def unsent(self) -> int:
        """Archive sectors not yet confirmed by the NAS."""
        return self.next_seq - self.sent_seq


@dataclass(frozen=True)
class SdCheck:
    """Result of a microSD check: positions written and read back, bad ones, size."""

    ok: bool
    positions: int
    bad: int  # -1: a write failed
    size_mb: int


def open_port(port: str | None) -> Any:
    """Opens the board. `pyserial` is only imported here: the NAS does not need it."""
    try:
        import serial  # noqa: PLC0415
        from serial.tools import list_ports  # noqa: PLC0415
    except ImportError as exc:
        raise BoardError("pyserial is missing: pip install -e '.[bench]'") from exc
    if port is None:
        found = [p.device for p in list_ports.comports() if p.vid == ESPRESSIF_VID]
        if not found:
            raise BoardError("board not found: plug in the USB cable")
        if len(found) > 1:
            raise BoardError(f"several boards found, use --port: {', '.join(found)}")
        port = found[0]
    try:
        return serial.Serial(port, timeout=ANSWER_TIMEOUT, exclusive=True)
    except (serial.SerialException, OSError) as exc:
        raise BoardError(f"cannot open {port}: {exc}") from exc


class Board:
    """The board's USB service commands (`X…`), bridge channel closed."""

    def __init__(self, link: Any) -> None:
        self.link = link
        link.write(b"\r")  # closes a possible incomplete line left by another program
        link.flush()
        link.reset_input_buffer()

    def close(self) -> None:
        """Closes the serial link."""
        self.link.close()

    def _ask(self, command: str) -> list[str]:
        self.link.write(command.encode("ascii") + b"\r")
        raw = self.link.read_until(b"\r", MAX_LINE)
        if BELL in raw:
            raise BoardError("board refused: the CAN channel is open (recording running?)")
        if not raw.endswith(b"\r"):
            raise BoardError("no answer from the board: recording running, or board not in USB mode (replug it)")
        start = raw.find(b"X")
        words: list[str] = raw[max(start, 0) : -1].decode("ascii", "replace").split()
        if not words:
            raise BoardError("empty answer from the board")
        if words[0] == "XE":
            raise BoardError(f"board error: {' '.join(words[1:])}")
        return words

    def info(self) -> BoardInfo:
        """Firmware, poll list and archive state (XI)."""
        words = self._ask("XI")
        try:
            if len(words) != 8:
                raise ValueError(len(words))
            return BoardInfo(words[1], words[2], words[3], *(int(w) for w in words[4:8]))
        except (IndexError, ValueError) as exc:
            raise BoardError(f"unexpected status: {' '.join(words)}") from exc

    def sd(self) -> SdInfo:
        """MicroSD state (XD)."""
        words = self._ask("XD")
        try:
            if words[1] != "ready":
                return SdInfo(words[1], int(words[2]) if len(words) > 2 else None)
            if len(words) != 11:
                raise ValueError(len(words))
            numbers = [int(w) for w in (words[2], words[3], *words[5:11])]
        except (IndexError, ValueError) as exc:
            raise BoardError(f"unexpected SD status: {' '.join(words)}") from exc
        detect, size_mb, sectors, next_seq, sent_seq, overwritten, rolled, formatted = numbers
        return SdInfo(
            "ready", detect, size_mb, words[4], sectors, next_seq, sent_seq, overwritten, rolled, formatted == 1
        )

    def sd_check(self) -> SdCheck:
        """Erases the microSD archive: only on explicit request (`--erase`)."""
        before = getattr(self.link, "timeout", None)
        self.link.timeout = SD_CHECK_TIMEOUT
        try:
            words = self._ask("XT erase")
        finally:
            self.link.timeout = before
        if len(words) < 2 or words[1] not in ("ok", "bad"):
            raise BoardError(f"SD card {' '.join(words[1:]) or 'not answering'}")
        try:
            return SdCheck(words[1] == "ok", int(words[2]), int(words[3]), int(words[4]))
        except (IndexError, ValueError) as exc:
            raise BoardError(f"unexpected SD check: {' '.join(words)}") from exc
