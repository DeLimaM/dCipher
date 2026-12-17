"""One address of a service."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from .request import Request
from .response import Response


@dataclass(frozen=True)
class Route:
    """`method` and `pattern` (whole path; groups become `Request.params`) served by `handler`.

    `scope`: the token scope required, None for a public route.
    """

    method: str
    pattern: str
    handler: Callable[[Request], Response]
    scope: str | None = None

    def match(self, path: str) -> tuple[str, ...] | None:
        """The path groups if this route serves `path`."""
        found = re.fullmatch(self.pattern, path)
        return found.groups() if found else None
