"""Port: a chunk of the archive that cannot be kept."""


class ArchiveFormatError(ValueError):
    """The chunk received is not a run of sectors from this card."""
