"""An object received from the board."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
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
