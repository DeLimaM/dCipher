"""The files of a folder."""

from pathlib import Path


class FolderFiles:
    """Reads the files of one folder by name."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def version(self, name: str) -> tuple[int, int]:
        """Date and size of the file."""
        stat = (self._folder / name).stat()
        return stat.st_mtime_ns, stat.st_size

    def read(self, name: str) -> bytes:
        """The content of the file."""
        return (self._folder / name).read_bytes()
