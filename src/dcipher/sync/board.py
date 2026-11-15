"""La carte branchée en USB : son état et celui de son archive, sans passer par son Wi-Fi.

Parle aux commandes de service de `firmware/main/board_service.c`, canal CAN fermé : rien ne va sur le bus. L'archive
du bus entier (`firmware/main/archive.c`) ne part au NAS que par le réseau. `XI` : version, liste d'interrogation et
archive ; `XD` : la microSD du WiCAN ; `XT erase` : contrôle de capacité destructif de la microSD.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ESPRESSIF_VID = 0x303A
ANSWER_TIMEOUT = 3.0
SD_CHECK_TIMEOUT = 60.0  # écriture puis relecture d'une centaine de blocs, montage d'une archive neuve
SECTOR_KIB = 4
MAX_LINE = 1024  # réponses d'une ligne
BELL = b"\a"


class BoardError(Exception):
    pass


@dataclass(frozen=True)
class BoardInfo:
    firmware: str
    plan: str  # version de la liste d'interrogation, celle du NAS ou celle du firmware
    store: str  # sd, flash (flash interne, à défaut de microSD) ou none
    unsent: int  # secteurs de l'archive pas encore confirmés par le NAS
    sectors: int
    overwritten: int
    write_errors: int


@dataclass(frozen=True)
class SdInfo:
    state: str  # ready, absent (pas de carte qui réponde), failed (archive illisible), none (pas de lecteur)
    detect: int | None = None  # broche de détection de la carte, brute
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
        return self.next_seq - self.sent_seq


@dataclass(frozen=True)
class SdCheck:
    ok: bool
    positions: int
    bad: int  # -1 : une écriture a échoué
    size_mb: int


def open_port(port: str | None) -> Any:
    """Ouvre la carte. `pyserial` n'est importé qu'ici : le NAS n'en a pas besoin."""
    try:
        import serial  # noqa: PLC0415
        from serial.tools import list_ports  # noqa: PLC0415
    except ImportError as exc:
        raise BoardError("pyserial is missing: pip install -e '.[banc]'") from exc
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
    def __init__(self, link: Any) -> None:
        self.link = link
        link.write(b"\r")  # ferme une éventuelle ligne incomplète laissée par un autre programme
        link.flush()
        link.reset_input_buffer()

    def close(self) -> None:
        self.link.close()

    def _ask(self, command: str) -> list[str]:
        self.link.write(command.encode("ascii") + b"\r")
        raw = self.link.read_until(b"\r", MAX_LINE)
        if BELL in raw:
            raise BoardError("board refused: the CAN channel is open (recording running?)")
        if not raw.endswith(b"\r"):
            raise BoardError("no answer from the board: recording running, or board not in USB mode (replug it)")
        start = raw.find(b"X")
        words = raw[max(start, 0) : -1].decode("ascii", "replace").split()
        if not words:
            raise BoardError("empty answer from the board")
        if words[0] == "XE":
            raise BoardError(f"board error: {' '.join(words[1:])}")
        return words

    def info(self) -> BoardInfo:
        words = self._ask("XI")
        try:
            if len(words) != 8:
                raise ValueError(len(words))
            return BoardInfo(words[1], words[2], words[3], *(int(w) for w in words[4:8]))
        except (IndexError, ValueError) as exc:
            raise BoardError(f"unexpected status: {' '.join(words)}") from exc

    def sd(self) -> SdInfo:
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
        """Efface l'archive de la microSD : seulement sur demande explicite (`--erase`)."""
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
