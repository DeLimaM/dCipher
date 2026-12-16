"""The answers computed ahead, on disk."""

from ...application.ports.answer_entry import AnswerEntry
from ...application.ports.rendered_answer import RenderedAnswer
from .trip_cache import TripCache


class AnswerStore:
    """Keeps the compressed answers, as they are sent."""

    def __init__(self, cache: TripCache) -> None:
        self._cache = cache

    def has(self, entry: AnswerEntry) -> bool:
        """Whether this very answer is kept."""
        return self._cache.has_bytes(*entry)

    def read(self, entry: AnswerEntry) -> RenderedAnswer | None:
        """The answer, if it is kept."""
        found = self._cache.get_bytes(*entry)
        return None if found is None else RenderedAnswer(*found)

    def save(self, entry: AnswerEntry, answer: RenderedAnswer) -> bool:
        """Keeps the answer. False if it could not."""
        return self._cache.put_bytes(*entry, answer.etag, answer.compressed)

    def keep_only(self, subjects: set[str]) -> None:
        """Removes everything computed about other subjects."""
        self._cache.purge(subjects)
