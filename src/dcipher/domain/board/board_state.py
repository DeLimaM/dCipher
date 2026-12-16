"""The board's state in one word."""

from enum import StrEnum


class BoardState(StrEnum):
    """What the dashboard's board button tells at a glance; the values name its colours in the style sheet."""

    NEVER = "never"
    UPLOADING = "uploading"
    ALERT = "alert"
    WAITING = "waiting"
    OK = "ok"
