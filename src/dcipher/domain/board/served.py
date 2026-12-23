"""What the NAS serves to the board besides its tables."""

from dataclasses import dataclass


@dataclass(frozen=True)
class BoardConfig:
    """Settings text served to the board and its etag."""

    etag: str
    text: str


@dataclass(frozen=True)
class FirmwareImage:
    """A firmware image, its version and SHA-256."""

    version: str
    data: bytes
    sha256: str

    @property
    def manifest(self) -> str:
        """Text read by the board (tripota.h)."""
        return f"dcipher-firmware 1\nversion {self.version}\nsize {len(self.data)}\nsha256 {self.sha256}\nend\n"

    @property
    def etag(self) -> str:
        """HTTP etag: start of the SHA-256."""
        return self.sha256[:24]
