"""Shared HTTP layer: access control order, routing, conditional and compressed responses, bodies."""

import gzip
import http.client
import io
import ipaddress
import json
import socket
import threading
from http import HTTPStatus
from http.server import ThreadingHTTPServer

import pytest

from dcipher.web.http.messages import Access, HttpError, Response, Route, parse_networks
from dcipher.web.http.server import ServiceHandler

TOKEN = "k" * 40


def echo(request):
    return Response.json({"params": list(request.params), "client": request.client})


def upload(request):
    return Response.json({"size": len(request.body(100))})


def refused(_):
    raise HttpError(HTTPStatus.CONFLICT, "busy")


def big(_):
    return Response.hashed(b"x" * 5000, "text/plain", 6)


ROUTES = [
    Route("GET", r"/echo/(\w+)", echo),
    Route("PUT", "/upload", upload, "writer"),
    Route("GET", "/busy", refused),
    Route("GET", "/big", big),
]


@pytest.fixture
def serve():
    servers = []

    def start(access=None):
        handler = ServiceHandler.serving("test", ROUTES, access or Access(tokens={TOKEN: frozenset({"writer"})}))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def request(server, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request(method, path, body=body, headers=headers or {})
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response, data


def test_a_route_and_its_groups(serve):
    response, data = request(serve(), "GET", "/echo/abc?x=1")
    assert response.status == 200 and json.loads(data) == {"params": ["abc"], "client": "127.0.0.1"}
    assert response.getheader("X-Content-Type-Options") == "nosniff"


def test_an_unknown_path_and_a_refused_method(serve):
    server = serve()
    assert request(server, "GET", "/nothing")[0].status == 404
    response, data = request(server, "PUT", "/echo/abc", b"x")
    assert response.status == 405 and response.getheader("Allow") == "GET"
    assert json.loads(data) == {"error": "method not allowed"}
    response, _ = request(server, "DELETE", "/echo/abc")  # served by no route at all
    assert response.status == 405 and response.getheader("Allow") == "GET, PUT"


def test_the_scope_of_a_token(serve):
    server = serve()
    assert request(server, "PUT", "/upload", b"abc")[0].status == 401
    assert request(server, "PUT", "/upload", b"abc", {"Authorization": "Bearer other"})[0].status == 401
    response, data = request(server, "PUT", "/upload", b"abc", {"Authorization": f"Bearer {TOKEN}"})
    assert response.status == 200 and json.loads(data) == {"size": 3}


def test_a_refusal_is_logged_without_the_token(serve, caplog):
    server = serve(Access(networks=parse_networks(["10.0.0.0/8"])))
    assert request(server, "GET", "/echo/a")[0].status == 403
    server = serve()
    request(server, "PUT", "/upload", b"abc", {"Authorization": "Bearer secret-value"})
    server = serve(Access(hosts=frozenset({"nas.example"})))
    assert request(server, "GET", "/echo/a", headers={"Host": "evil'" + "x" * 100})[0].status == 403
    assert caplog.messages == [
        "client 127.0.0.1 refused",
        "token refused from 127.0.0.1 on PUT /upload",
        "host " + repr(("evil'" + "x" * 100)[:64]) + " refused from 127.0.0.1",
    ]
    assert "secret-value" not in caplog.text and {record.name for record in caplog.records} == {"test"}


def test_the_filter_by_source_address():
    access = Access(networks=parse_networks(["100.64.0.0/10", "127.0.0.1"]))
    assert access.client_allowed("100.64.0.10") and access.client_allowed("127.0.0.1")
    assert access.client_allowed("::ffff:100.64.0.1")  # IPv4 seen through an IPv6 socket
    assert not access.client_allowed("192.168.1.20") and not access.client_allowed("::1")
    assert not access.client_allowed("not an address")
    assert Access().client_allowed("8.8.8.8")  # no network given: everyone
    assert parse_networks(["192.168.1.7/24"]) == (ipaddress.ip_network("192.168.1.0/24"),)


def test_the_filter_by_host_name(serve):
    access = Access(hosts=frozenset({"nas.example", "[::1]"}))
    assert access.host_allowed("nas.example:30130") and access.host_allowed("[::1]")
    assert not access.host_allowed("evil.example") and not access.host_allowed("")
    server = serve(access)
    assert request(server, "GET", "/echo/a", headers={"Host": "evil.example"})[0].status == 403
    assert request(server, "GET", "/echo/a", headers={"Host": "nas.example"})[0].status == 200


def test_a_compressed_answer_and_its_revalidation(serve):
    server = serve()
    plain, body = request(server, "GET", "/big")
    assert body == b"x" * 5000 and plain.getheader("Vary") == "Accept-Encoding"
    packed, data = request(server, "GET", "/big", headers={"Accept-Encoding": "gzip"})
    assert packed.getheader("Content-Encoding") == "gzip" and gzip.decompress(data) == body
    assert packed.getheader("ETag") != plain.getheader("ETag")
    for response, extra in ((plain, {}), (packed, {"Accept-Encoding": "gzip"})):
        again, data = request(server, "GET", "/big", headers={"If-None-Match": response.getheader("ETag"), **extra})
        assert again.status == 304 and data == b"" and again.getheader("ETag") == response.getheader("ETag")
    weak = f"W/{plain.getheader('ETag')}"
    assert request(server, "GET", "/big", headers={"If-None-Match": weak})[0].status == 304


def test_an_error_in_a_handler(serve):
    response, data = request(serve(), "GET", "/busy")
    assert response.status == 409 and json.loads(data) == {"error": "busy"}


def test_the_smallest_and_the_largest_bodies(serve):
    server, auth = serve(), {"Authorization": f"Bearer {TOKEN}"}
    for size, code in ((1, 200), (100, 200), (101, 413)):
        assert request(server, "PUT", "/upload", b"x" * size, auth)[0].status == code


def test_a_body_too_large_or_without_a_length(serve):
    server = serve()
    auth = {"Authorization": f"Bearer {TOKEN}"}
    assert request(server, "PUT", "/upload", b"x" * 200, auth)[0].status == 413
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("PUT", "/upload")
    conn.putheader("Authorization", f"Bearer {TOKEN}")
    conn.endheaders()
    response = conn.getresponse()
    assert response.status == 411 and response.getheader("Connection") == "close"
    conn.close()


def test_a_client_gone_during_the_body(serve):
    server = serve()
    with socket.create_connection(("127.0.0.1", server.server_address[1])) as sock:
        sock.sendall(f"PUT /upload HTTP/1.1\r\nAuthorization: Bearer {TOKEN}\r\nContent-Length: 50\r\n\r\nab".encode())
        sock.shutdown(socket.SHUT_WR)
        assert sock.recv(100) == b""  # nothing answered
    assert request(server, "GET", "/echo/a")[0].status == 200


def test_head_has_no_body(serve):
    server = serve()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request("HEAD", "/upload")
    response = conn.getresponse()
    assert response.status == 405 and response.read() == b""
    conn.close()


class Connection:
    """A client connection seen from the handler: the request to read, every send() kept apart."""

    def __init__(self, raw):
        self.raw = raw
        self.sent = []
        self.options = []

    def makefile(self, *_):
        return io.BytesIO(self.raw)

    def sendall(self, data):
        self.sent.append(bytes(data))

    def settimeout(self, _):
        pass

    def setsockopt(self, *option):
        self.options.append(option)


def served(raw):
    connection = Connection(raw)
    handler = ServiceHandler.serving("test", ROUTES, Access(tokens={TOKEN: frozenset({"writer"})}))
    handler(connection, ("127.0.0.1", 1), None)
    return connection


@pytest.mark.parametrize(
    ("raw", "status", "body"),
    [
        (b"GET /echo/a HTTP/1.1\r\nHost: x\r\n\r\n", b"200", b'{"params": ["a"], "client": "127.0.0.1"}'),
        (b"GET /busy HTTP/1.1\r\nHost: x\r\n\r\n", b"409", b'{"error": "busy"}'),
        (b"HEAD /upload HTTP/1.1\r\nHost: x\r\n\r\n", b"405", b""),
        (f'GET /big HTTP/1.1\r\nHost: x\r\nIf-None-Match: "{big(None).etag}"\r\n\r\n'.encode(), b"304", b""),
    ],
)
def test_the_body_follows_the_headers_at_once(raw, status, body):
    """The body follows the headers at once, without waiting for their acknowledgement (TCP_NODELAY)."""
    connection = served(raw)
    head, _, rest = b"".join(connection.sent).partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 " + status) and rest == body
    assert (socket.IPPROTO_TCP, socket.TCP_NODELAY, True) in connection.options


def test_an_http_0_9_request_receives_the_body_alone():
    assert served(b"GET /echo/a\r\n").sent == [b'{"params": ["a"], "client": "127.0.0.1"}']
