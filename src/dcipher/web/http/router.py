"""The table of the addresses of a service."""

from collections.abc import Iterable, Sequence
from http import HTTPStatus

from .http_error import HttpError
from .route import Route


class Router:
    """Finds the route that serves a request."""

    def __init__(self, routes: Sequence[Route]) -> None:
        self._routes = routes
        self._methods = {route.method for route in routes}

    def check_method(self, method: str) -> None:
        """Refuses (405) a method that no route of the service has."""
        if method not in self._methods:
            raise self._method_refused(self._methods)

    def find(self, method: str, path: str) -> tuple[Route, tuple[str, ...]]:
        """The route and the groups of its path; 404 for an unknown path, 405 for a known one under this method."""
        matching = [(route, params) for route in self._routes if (params := route.match(path)) is not None]
        if not matching:
            raise HttpError(HTTPStatus.NOT_FOUND, "not found")
        for route, params in matching:
            if route.method == method:
                return route, params
        raise self._method_refused({route.method for route, _ in matching})

    @staticmethod
    def _method_refused(allowed: Iterable[str]) -> HttpError:
        return HttpError(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed", {"Allow": ", ".join(sorted(allowed))})
