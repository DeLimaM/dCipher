"""Port: a trip that cannot be read."""


class UnreadableTripError(Exception):
    """The file of the trip is damaged, locked or unreadable."""
