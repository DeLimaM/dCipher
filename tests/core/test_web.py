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

from dcipher.core.web import (
    Access,
    HttpError,
    Response,
    Route,
    cacheable,
    json_response,
    make_handler,
    networks,
)

TOKEN = "k" * 40


def echo(request):
    return json_response({"params": list(request.params), "client": request.client})


def upload(request):
    return json_response({"size": len(request.body(100))})


def refuse(_):
    raise HttpError(HTTPStatus.CONFLICT, "busy")


def big(_):
    return cacheable(b"x" * 5000, "text/plain", 6)


def streamed(request):
    def send(out):
        out.write(b"abc")

    headers = {"Content-Length": "3"} if request.arg("sized", "") else {}
    return Response(content_type="text/plain", headers=headers, stream=send)


ROUTES = [
    Route("GET", r"/echo/(\w+)", echo),
    Route("PUT", "/upload", upload, "writer"),
    Route("GET", "/busy", refuse),
    Route("GET", "/big", big),
    Route("GET", "/stream", streamed),
]


@pytest.fixture
def serve():
    servers = []

    def start(access=None, log=None):
        handler = make_handler("test", ROUTES, access or Access(tokens={TOKEN: frozenset({"writer"})}), log)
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


def test_route_et_ses_groupes(serve):
    response, data = request(serve(), "GET", "/echo/abc?x=1")
    assert response.status == 200 and json.loads(data) == {"params": ["abc"], "client": "127.0.0.1"}
    assert response.getheader("X-Content-Type-Options") == "nosniff"


def test_chemin_inconnu_et_methode_refusee(serve):
    server = serve()
    assert request(server, "GET", "/nothing")[0].status == 404
    response, data = request(server, "PUT", "/echo/abc", b"x")
    assert response.status == 405 and response.getheader("Allow") == "GET"
    assert json.loads(data) == {"error": "method not allowed"}
    response, _ = request(server, "DELETE", "/echo/abc")  # served by no route at all
    assert response.status == 405 and response.getheader("Allow") == "GET, PUT"


def test_portee_du_jeton(serve):
    server = serve()
    assert request(server, "PUT", "/upload", b"abc")[0].status == 401
    assert request(server, "PUT", "/upload", b"abc", {"Authorization": "Bearer other"})[0].status == 401
    response, data = request(server, "PUT", "/upload", b"abc", {"Authorization": f"Bearer {TOKEN}"})
    assert response.status == 200 and json.loads(data) == {"size": 3}


def test_refus_journalise_sans_le_jeton(serve):
    lines = []
    server = serve(Access(networks=networks(["10.0.0.0/8"])), lines.append)
    assert request(server, "GET", "/echo/a")[0].status == 403
    server = serve(log=lines.append)
    request(server, "PUT", "/upload", b"abc", {"Authorization": "Bearer secret-value"})
    server = serve(Access(hosts=frozenset({"nas.example"})), lines.append)
    assert request(server, "GET", "/echo/a", headers={"Host": "evil'" + "x" * 100})[0].status == 403
    assert lines == [
        "test: client 127.0.0.1 refused",
        "test: token refused from 127.0.0.1 on PUT /upload",
        "test: host " + repr(("evil'" + "x" * 100)[:64]) + " refused from 127.0.0.1",
    ]
    assert not any("secret-value" in line for line in lines)


def test_filtre_par_adresse_source():
    access = Access(networks=networks(["100.64.0.0/10", "127.0.0.1"]))
    assert access.client_allowed("100.99.89.56") and access.client_allowed("127.0.0.1")
    assert access.client_allowed("::ffff:100.64.0.1")  # IPv4 seen through an IPv6 socket
    assert not access.client_allowed("192.168.1.20") and not access.client_allowed("::1")
    assert not access.client_allowed("not an address")
    assert Access().client_allowed("8.8.8.8")  # no network given: everyone
    assert networks(["192.168.1.7/24"]) == (ipaddress.ip_network("192.168.1.0/24"),)


def test_filtre_par_nom_d_hote(serve):
    access = Access(hosts=frozenset({"nas.example", "[::1]"}))
    assert access.host_allowed("nas.example:30130") and access.host_allowed("[::1]")
    assert not access.host_allowed("evil.example") and not access.host_allowed("")
    server = serve(access)
    assert request(server, "GET", "/echo/a", headers={"Host": "evil.example"})[0].status == 403
    assert request(server, "GET", "/echo/a", headers={"Host": "nas.example"})[0].status == 200


def test_reponse_compressee_et_revalidee(serve):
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


def test_erreur_d_un_traitement(serve):
    response, data = request(serve(), "GET", "/busy")
    assert response.status == 409 and json.loads(data) == {"error": "busy"}


def test_corps_trop_gros_ou_sans_longueur(serve):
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


def test_client_parti_pendant_le_corps(serve):
    server = serve()
    with socket.create_connection(("127.0.0.1", server.server_address[1])) as sock:
        sock.sendall(f"PUT /upload HTTP/1.1\r\nAuthorization: Bearer {TOKEN}\r\nContent-Length: 50\r\n\r\nab".encode())
        sock.shutdown(socket.SHUT_WR)
        assert sock.recv(100) == b""  # nothing answered
    assert request(server, "GET", "/echo/a")[0].status == 200


@pytest.mark.parametrize(("query", "keeps"), [("", False), ("?sized=1", True)])
def test_flux_ferme_la_connexion_sauf_longueur_connue(serve, query, keeps):
    server = serve()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request("GET", f"/stream{query}")
    response = conn.getresponse()
    assert response.read() == b"abc" and (response.getheader("Connection") != "close") == keeps
    conn.close()


def test_head_sans_corps(serve):
    server = serve()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request("HEAD", "/upload")
    response = conn.getresponse()
    assert response.status == 405 and response.read() == b""
    conn.close()


class Connexion:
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


def servi(raw):
    connexion = Connexion(raw)
    handler = make_handler("test", ROUTES, Access(tokens={TOKEN: frozenset({"writer"})}))
    handler(connexion, ("127.0.0.1", 1), None)
    return connexion


@pytest.mark.parametrize(
    ("raw", "status", "body"),
    [
        (b"GET /echo/a HTTP/1.1\r\nHost: x\r\n\r\n", b"200", b'{"params": ["a"], "client": "127.0.0.1"}'),
        (b"GET /busy HTTP/1.1\r\nHost: x\r\n\r\n", b"409", b'{"error": "busy"}'),
        (b"HEAD /upload HTTP/1.1\r\nHost: x\r\n\r\n", b"405", b""),
        (f'GET /big HTTP/1.1\r\nHost: x\r\nIf-None-Match: "{big(None).etag}"\r\n\r\n'.encode(), b"304", b""),
    ],
)
def test_reponse_en_un_seul_envoi(raw, status, body):
    connexion = servi(raw)
    (envoi,) = connexion.sent  # headers and body together: the body never waits for the ack of the headers
    head, _, rest = envoi.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 " + status) and rest == body
    assert (socket.IPPROTO_TCP, socket.TCP_NODELAY, True) in connexion.options


def test_requete_http_0_9_recoit_le_corps_seul():
    assert servi(b"GET /echo/a\r\n").sent == [b'{"params": ["a"], "client": "127.0.0.1"}']
