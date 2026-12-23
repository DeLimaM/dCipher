"""The state the board sends at each contact."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum, StrEnum
from typing import Any


@dataclass(frozen=True)
class StatusBlock:
    """One JSON object sent by the board, read without trusting it: any field can be missing or wrong."""

    values: dict[str, Any]

    @classmethod
    def of(cls, value: Any) -> StatusBlock:
        """`value` if it is an object, an empty block otherwise."""
        return cls(value if isinstance(value, dict) else {})

    def __bool__(self) -> bool:
        return bool(self.values)

    def __contains__(self, key: str) -> bool:
        return key in self.values

    def get(self, key: str, default: Any = None) -> Any:
        """The field as received, `default` if missing."""
        return self.values.get(key, default)

    def block(self, key: str) -> StatusBlock:
        """The object under `key`, empty if it is not one."""
        return StatusBlock.of(self.values.get(key))

    def count(self, key: str) -> int:
        """The field as a whole number, 0 if it is not one."""
        value = self.values.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    def has_count(self, key: str) -> bool:
        """True if the field is a whole number, zero or more."""
        value = self.values.get(key)
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    def only(self, keys: Iterable[str]) -> StatusBlock:
        """The fields named in `keys` that are present, in the order of `keys`."""
        return StatusBlock({key: self.values[key] for key in keys if key in self.values})

    def without(self, *keys: str) -> StatusBlock:
        """The same block, the fields named in `keys` left out."""
        return StatusBlock({key: value for key, value in self.values.items() if key not in keys})

    def with_fields(self, **fields: Any) -> StatusBlock:
        """The same block, `fields` added or replaced."""
        return StatusBlock({**self.values, **fields})


class BoardAlert(Enum):
    """A fault that costs data, read in the status; the members go from the most severe to the least."""

    ARCHIVE_FAILED = "failed"  # nothing is kept: neither microSD nor usable internal memory
    WRITE_ERRORS = "write_errors"
    OVERWRITTEN = "overwritten"
    RECORDS_LOST = "archive_lost"
    BUS_OFF = "bus_off"
    FRAMES_DROPPED = "rx_dropped"

    def count_in(self, content: StatusBlock) -> int:
        """How many times the status reports this fault."""
        archive = content.block("archive")
        if self is BoardAlert.ARCHIVE_FAILED:
            return int(archive.get("state") == self.value)
        if self in (BoardAlert.WRITE_ERRORS, BoardAlert.OVERWRITTEN):
            return archive.count(self.value)
        return content.count(self.value)


class BoardState(StrEnum):
    """What the dashboard's board button tells at a glance; the values name its colours in the style sheet."""

    NEVER = "never"
    UPLOADING = "uploading"
    ALERT = "alert"
    WAITING = "waiting"
    OK = "ok"


UPLOAD_STALE_SECONDS = 120.0  # cut during an upload: the board could not say it was finished


class BoardStatus:
    """A status sent by the board, dated by the NAS when it arrived (`received`).

    The fields, all optional (exact formats: docs/protocols.md):

    - `archive`: the whole bus kept by the board (microSD, or internal memory without a card). `unsent` is what the NAS
      does not have yet, in sectors.
    - `state`: "uploading" while the board sends its archive, with `upload_done` and `upload_total` in sectors.
    - `phase`: what the board is doing. It drops the Wi-Fi before it sleeps, so it never announces its next wake-up.
    - `boot`: number drawn at each boot; `reset` says why the board booted, `crash` the cause and call stack of a crash.
    - `plan`: where the poll list comes from.
    - `config`: the NAS settings `applied` at this boot and those `stored` for the next one (hashes, never the values).
    - `heap`: internal RAM in bytes, free now (`internal_free`) and at its lowest since boot (`internal_min`), and the
      allocations `refused`.
    - `cpu`: load of each core since boot, by phase (`capture`, `link`), in thousandths: mean and busiest second.
    - `wakes`: the wake-up records (`WakeRecord`), taken out of the status on arrival.
    """

    def __init__(self, content: StatusBlock) -> None:
        self.content = content
        self.archive = content.block("archive")

    @classmethod
    def arriving(cls, message: StatusBlock, now: float) -> BoardStatus:
        """The status carried by a message that arrives at `now`."""
        received = datetime.fromtimestamp(now, UTC).isoformat(timespec="milliseconds")
        return cls(message.without("wakes").with_fields(received=received))

    @property
    def reception_date(self) -> str:
        """When the NAS received it, in ISO 8601."""
        return str(self.content.get("received", ""))

    @property
    def reception_time(self) -> float | None:
        """When the NAS received it, in Unix seconds; None if the date cannot be read."""
        try:
            return datetime.fromisoformat(self.content.get("received")).timestamp()
        except (TypeError, ValueError):
            return None

    @property
    def phase(self) -> str:
        """What the board was doing, empty if it did not say."""
        phase = self.content.get("phase")
        return phase if isinstance(phase, str) else ""

    @property
    def unsent_sectors(self) -> int:
        """What the NAS does not have yet."""
        return self.archive.count("unsent")

    @property
    def reports_memory(self) -> bool:
        """True if the status tells the state of the internal RAM."""
        return isinstance(self.content.get("heap"), dict)

    @property
    def alert(self) -> BoardAlert | None:
        """The most severe fault reported, None without any."""
        return next((alert for alert in BoardAlert if alert.count_in(self.content)), None)

    def starts_new_boot(self, previous: BoardStatus | None) -> bool:
        """True if the board restarted since the `previous` status."""
        boot = self.content.get("boot")
        return boot is not None and (previous is None or previous.content.get("boot") != boot)

    def age(self, now: float) -> float | None:
        """Seconds since the reception, None if its date cannot be read."""
        received = self.reception_time
        return None if received is None else max(0.0, now - received)

    def state(self, now: float) -> BoardState:
        """The state to show at `now`."""
        if self._is_uploading(now):
            return BoardState.UPLOADING
        if self.alert is not None:
            return BoardState.ALERT
        return BoardState.WAITING if self.unsent_sectors else BoardState.OK

    def _is_uploading(self, now: float) -> bool:
        age = self.age(now)
        return self.content.get("state") == "uploading" and age is not None and age < UPLOAD_STALE_SECONDS
