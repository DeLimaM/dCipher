"""An error a command explains to its user."""


class CliError(Exception):
    """Error reported to the user by a command, without a traceback."""
