"""Controller: is the dashboard alive."""

from ... import build_id
from ..http.request import Request
from ..http.response import Response


class HealthController:
    """Answers with the running version: `GET /api/health`."""

    def get(self, request: Request) -> Response:
        """Alive, and the build."""
        return Response.revalidated_json(request, {"ok": True, "build": build_id()})
