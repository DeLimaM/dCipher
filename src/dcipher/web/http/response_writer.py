"""Sending of a response on the connection."""

import gzip
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler

from .request import Request
from .response import Response


class ResponseWriter:
    """Writes responses: choice of the compressed body, entity tag, headers.

    `request` is None for a sender refused before its request is read: nothing of it is used, and the connection closes.
    """

    def write(self, handler: BaseHTTPRequestHandler, request: Request | None, response: Response) -> None:
        """Sends `response` on the connection of `handler`."""
        headers = {"X-Content-Type-Options": "nosniff", **response.headers}
        body, etag = self._representation(request, response, headers)
        status = response.status
        if etag:
            headers["ETag"] = f'"{etag}"'
            if request is not None and status == HTTPStatus.OK and etag in request.if_none_match():
                status, body = HTTPStatus.NOT_MODIFIED, b""
        # After an unread body the connection cannot be reused.
        if request is None or (not request.body_read and request.method in ("PUT", "POST")):
            headers["Connection"] = "close"  # also sets close_connection
        if status != HTTPStatus.NOT_MODIFIED and (body or handler.command != "HEAD"):
            headers["Content-Type"] = response.content_type
        headers["Content-Length"] = str(len(body))
        self._send(handler, status, headers, b"" if handler.command == "HEAD" else body)

    @staticmethod
    def _representation(request: Request | None, response: Response, headers: dict[str, str]) -> tuple[bytes, str]:
        """The body this client can read and its entity tag; completes `headers` accordingly."""
        if response.gz is None:
            return response.body, response.etag
        body, etag = response.body, response.etag
        if request is not None and request.accepts_gzip():
            headers["Content-Encoding"] = "gzip"
            body, etag = response.gz, f"{etag}-gz"
        headers["Vary"] = "Accept-Encoding"
        return body or gzip.decompress(response.gz), etag

    @staticmethod
    def _send(handler: BaseHTTPRequestHandler, status: HTTPStatus, headers: dict[str, str], payload: bytes) -> None:
        handler.send_response(status)
        for key, value in headers.items():
            handler.send_header(key, value)
        if handler.request_version == "HTTP/0.9":  # no headers at all: http.server keeps none
            handler.wfile.write(payload)
            return
        # Headers and body in a single write: written apart, the body waits for the client to acknowledge the headers,
        # up to its delayed-ack timer. `_headers_buffer`: filled by send_header, written by flush_headers.
        handler._headers_buffer.append(b"\r\n" + payload)  # type: ignore[attr-defined]
        handler.flush_headers()
