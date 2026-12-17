"""The version of the code that computes what is kept."""

import hashlib
from collections.abc import Iterable
from pathlib import Path


class CodeFingerprint:
    """A short hash of the modules of some folders: changes with any edit of one of them."""

    def __init__(self, folders: Iterable[Path]) -> None:
        self.files = [path for folder in folders for path in sorted(folder.glob("*.py"))]

    def value(self) -> str:
        """The hash, as hexadecimal digits."""
        digest = hashlib.sha256()
        for path in self.files:
            digest.update(path.name.encode() + b"\0" + path.read_bytes())
        return digest.hexdigest()[:16]
