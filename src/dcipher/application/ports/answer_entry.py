"""Port: which answer."""

from typing import NamedTuple


class AnswerEntry(NamedTuple):
    """An answer about `subject` (a trip file, or all trips), of this `kind`; `key` changes with its content."""

    subject: str
    kind: str
    key: str
