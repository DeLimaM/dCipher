"""The settings sent to the board."""

from dataclasses import dataclass


@dataclass(frozen=True)
class BoardConfig:
    """Settings text served to the board and its etag."""

    etag: str
    text: str
