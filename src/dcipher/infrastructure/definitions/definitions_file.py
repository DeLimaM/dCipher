"""The definitions file on disk."""

from pathlib import Path

from ...domain.signals.definitions import Definitions
from .definitions_parser import DefinitionsParser


class DefinitionsFile:
    """Reads definitions.yaml."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def read(self) -> Definitions:
        """The definitions; DefinitionError if the file is invalid."""
        return DefinitionsParser().parse(self._path.read_text(encoding="utf-8"))
