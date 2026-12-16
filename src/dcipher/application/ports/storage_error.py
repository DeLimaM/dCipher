"""Port: a failure of the storage."""


class StorageError(Exception):
    """The disk is full or a file is locked: the data is not at fault, and the same work can succeed later."""
