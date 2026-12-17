"""The files of the interface."""

from typing import Protocol


class InterfaceFiles(Protocol):
    """Gives the files the browser loads."""

    def version(self, name: str) -> tuple[int, int]:
        """Changes when the file `name` changes."""

    def read(self, name: str) -> bytes:
        """The content of the file `name`."""
