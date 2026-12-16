"""Port: an answer ready to send."""

from typing import NamedTuple


class RenderedAnswer(NamedTuple):
    """The compressed answer and the tag that identifies its content."""

    etag: str
    compressed: bytes
