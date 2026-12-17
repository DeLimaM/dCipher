"""Port: the answers computed ahead."""

from typing import Protocol

from .answer_entry import AnswerEntry
from .rendered_answer import RenderedAnswer


class AnswerCache(Protocol):
    """Keeps one answer per subject and kind: the last one saved."""

    def has(self, entry: AnswerEntry) -> bool:
        """Whether this very answer is kept."""

    def read(self, entry: AnswerEntry) -> RenderedAnswer | None:
        """The answer, None if it is missing or if its key is another one."""

    def save(self, entry: AnswerEntry, answer: RenderedAnswer) -> bool:
        """Keeps the answer. False if it could not."""

    def keep_only(self, subjects: set[str]) -> None:
        """Removes everything computed about other subjects."""
