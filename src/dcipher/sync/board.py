"""La carte branchée en USB : état, liste et import de ses trajets, sans passer par son Wi-Fi.

Parle aux commandes de service de `firmware/components/tripcore/tripusb.c`, canal CAN fermé : rien ne va sur le bus.
Un trajet n'est effacé de la carte que lorsque le NAS confirme détenir cette empreinte, et la carte la recalcule.
"""

from __future__ import annotations

import hashlib
import zlib
from dataclasses import dataclass
from typing import Any

from ..core.tripstore import Stored, TripStore

ESPRESSIF_VID = 0x303A
ANSWER_TIMEOUT = 3.0
MAX_LINE = 20000
BELL = b"\a"


class BoardError(Exception):
    pass


@dataclass(frozen=True)
class BoardInfo:
    firmware: str
    defs: str
    pending: int
    sectors: int
    overwritten: int
    write_errors: int


@dataclass(frozen=True)
class BoardTrip:
    session: int
    sectors: int
    size: int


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
            return BoardInfo(words[1], words[2], int(words[3]), int(words[4]), int(words[5]), int(words[6]))
        except (IndexError, ValueError) as exc:
            raise BoardError(f"unexpected status: {' '.join(words)}") from exc

    def trips(self) -> list[BoardTrip]:
        trips = []
        words = self._ask("XL")
        while words[0] == "XL":
            trips.append(BoardTrip(int(words[1]), int(words[2]), int(words[3])))
            raw = self.link.read_until(b"\r", MAX_LINE)
            if not raw.endswith(b"\r"):
                raise BoardError("trip list cut short")
            words = raw[:-1].decode("ascii", "replace").split()
        return trips

    def read_trip(self, trip: BoardTrip) -> bytes:
        body = bytearray()
        for k in range(trip.sectors):
            words = self._ask(f"XR {trip.session} {k}")
            try:
                data = bytes.fromhex(words[4]) if len(words) > 4 else b""
                if int(words[1]) != k or int(words[2]) != len(data) or int(words[3], 16) != zlib.crc32(data):
                    raise BoardError(f"trip {trip.session}: sector {k} damaged on the way")
            except (IndexError, ValueError) as exc:
                raise BoardError(f"trip {trip.session}: unreadable sector {k}") from exc
            body += data
        if len(body) != trip.size:
            raise BoardError(f"trip {trip.session}: {len(body)} bytes read, {trip.size} expected")
        return bytes(body)

    def ack(self, session: int, sha256: str) -> None:
        self._ask(f"XA {session} {sha256}")


def sha256_of(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def import_trip(store: TripStore, body: bytes) -> Stored:
    """Boot 0 : jamais celui du trajet. Sans repère d'heure, le trajet est daté de l'import et marqué approché."""
    return store.store(body, 0, 0)
