"""A client gone before the end of its request."""


class Disconnected(Exception):
    """The client went away during the request body: nothing is answered."""
