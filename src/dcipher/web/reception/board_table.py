"""A table the board downloads."""

from typing import Protocol


class BoardTable(Protocol):
    """A table drawn from the definitions, in its two forms."""

    @property
    def etag(self) -> str:
        """Identifies the content."""

    def to_json(self) -> dict[str, object]:
        """The form people read."""

    def to_text(self) -> str:
        """The form the board reads."""
