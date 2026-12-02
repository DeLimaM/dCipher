"""HTTP contract of the reception service, as the flashed firmware and the laptop use it.

The firmware cannot be changed without a flash: these routes, codes and fields stay as they are whatever the server
code becomes. Callers: `firmware/main/auto_net.c` (board), `src/dcipher/sync/nas.py` (laptop).
"""

import hashlib
import http.client
import json
import struct
import threading
import zlib
from pathlib import Path

import pytest

from dcipher.core.archive import FLAG_FIRST, SECTOR_SIZE
from dcipher.core.boardconfig import BoardConfigFile
from dcipher.core.definitions import load
from dcipher.core.tripfile import HEADER, MAGIC
from dcipher.core.tripstore import TripStore
from dcipher.server.ingest import make_ingest_server, token_access

DEFS = Path(__file__).resolve().parents[2] / "definitions.yaml"
BOARD_TOKEN, LAPTOP_TOKEN = "c" * 40, "d" * 40
CARD, CARD_ID = "0a0b0c0d", 0x0A0B0C0D
SESSION = "20270101T100000Z.log"


def archive_chunk() -> bytes:
    """One sector holding a capture header and one engine frame."""
    payload = (
        HEADER.pack(MAGIC, 1, 0, 0, 7, 1, 1000, b"auto-26-wican")
        + b"\x00"
        + (2 << 11 | 0x186).to_bytes(2, "little")
        + bytes(2)
    )
    head = struct.pack("<IIIIHBB", 0x52414344, CARD_ID, 1, 1, len(payload), FLAG_FIRST, 0)
    raw = head + struct.pack("<I", zlib.crc32(payload, zlib.crc32(head))) + b"\xff" * 8 + payload
    return raw + bytes(SECTOR_SIZE - len(raw))


@pytest.fixture
def server(tmp_path):
    config = tmp_path / "config" / "board.env"
    config.parent.mkdir()
    config.write_text("WIFI_SSID=Home\nWIFI_PASS=secret-password\n")
    store = TripStore(tmp_path / "data", load(DEFS))
    access = token_access(BOARD_TOKEN, LAPTOP_TOKEN)
    srv = make_ingest_server(store, access, "127.0.0.1", 0, BoardConfigFile(config), None)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def call(srv, method, path, body=None, token="", headers=None):
    """`token` empty: the client's own, the laptop's for session files, the board's otherwise; None: no token."""
    if token == "":
        token = LAPTOP_TOKEN if path.startswith(("/api/session", "/api/sessions")) else BOARD_TOKEN
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
    sent = {"Authorization": f"Bearer {token}"} if token else {}
    conn.request(method, path, body=body, headers={**sent, **(headers or {})})
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, dict(response.getheaders()), data


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/poll?format=text"),
        ("GET", "/api/decode?format=text"),
        ("GET", "/api/config?format=text"),
        ("PUT", "/api/archive"),
        ("POST", "/api/device"),
        ("GET", "/api/firmware?format=text"),
        ("GET", "/api/firmware/image"),
        ("GET", "/api/sessions"),
        ("GET", f"/api/session-file/{SESSION}"),
        ("PUT", f"/api/session-file/{SESSION}"),
        ("HEAD", f"/api/session-file/{SESSION}"),
    ],
)
def test_every_route_but_health_needs_the_token(server, method, path):
    assert call(server, method, path, b"" if method in ("PUT", "POST") else None, token="x" * 40)[0] == 401
    assert call(server, method, path, b"" if method in ("PUT", "POST") else None, token=None)[0] == 401


def test_health_gives_the_time_without_token(server):
    status, _, body = call(server, "GET", "/api/health", token=None)
    reply = json.loads(body)
    assert status == 200 and isinstance(reply["now_ms"], int) and reply["build"] == "dev"


def test_poll_list_text_with_etag(server):
    status, headers, body = call(server, "GET", "/api/poll?format=text")
    assert status == 200 and body.startswith(b"dcipher-poll") and headers["ETag"]
    assert call(server, "GET", "/api/poll?format=text", headers={"If-None-Match": headers["ETag"]})[0] == 304


def test_config_text_with_etag(server):
    status, headers, body = call(server, "GET", "/api/config?format=text")
    assert status == 200 and body.startswith(b"dcipher-config 1\n") and headers["ETag"]
    assert call(server, "GET", "/api/config?format=text", headers={"If-None-Match": headers["ETag"]})[0] == 304


def test_archive_acknowledged_with_hash_and_next(server):
    chunk = archive_chunk()
    sha = hashlib.sha256(chunk).hexdigest()
    query = f"card={CARD}&first=1&count=1&sha256={sha}&boot=7&uptime_ms=61000"
    status, _, body = call(server, "PUT", f"/api/archive?{query}", chunk)
    reply = json.loads(body)
    assert status == 200 and reply["sha256"] == sha and reply["next"] == 2
    assert call(server, "PUT", f"/api/archive?{query.replace(sha, '0' * 64)}", chunk)[0] == 422


def test_device_status_accepted(server):
    status, _, body = call(server, "POST", "/api/device", json.dumps({"firmware": "auto-26-wican"}).encode())
    assert status == 200 and json.loads(body) == {"ok": True}


def test_laptop_session_file_round_trip(server):
    content = b"(1.0) can0 186#3200\n"
    sha = hashlib.sha256(content).hexdigest()
    path = f"/api/session-file/{SESSION}"
    assert call(server, "PUT", f"{path}?sha256={sha}&mtime_ns=1", content)[0] == 200
    status, _, body = call(server, "GET", "/api/sessions")
    assert status == 200 and SESSION in [f["name"] for f in json.loads(body)["files"]]
    status, headers, body = call(server, "GET", path)
    assert status == 200 and body == content and headers["X-Content-SHA256"] == sha
    assert (
        call(server, "HEAD", f"{path}?prefix_size=5&prefix_sha256={hashlib.sha256(content[:5]).hexdigest()}")[0] == 200
    )


def firmware_image(version=b"auto-27-wican"):
    data = bytearray(4096)
    data[0] = 0xE9
    struct.pack_into("<I", data, 32, 0xABCD5432)
    data[48 : 48 + len(version)] = version
    return bytes(data)


def test_firmware_absent_then_published(server, tmp_path):
    assert call(server, "GET", "/api/firmware?format=text")[0] == 404
    assert call(server, "GET", "/api/firmware/image")[0] == 404
    data = firmware_image()
    (tmp_path / "data" / "firmware").mkdir()
    (tmp_path / "data" / "firmware" / "dcipher.bin").write_bytes(data)
    status, headers, body = call(server, "GET", "/api/firmware?format=text")
    sha = hashlib.sha256(data).hexdigest()
    assert (
        status == 200 and body == f"dcipher-firmware 1\nversion auto-27-wican\nsize 4096\nsha256 {sha}\nend\n".encode()
    )
    assert headers["Cache-Control"] == "no-store"
    status, headers, body = call(server, "GET", "/api/firmware/image")
    assert status == 200 and body == data and headers["Content-Length"] == "4096"
    assert headers["Content-Type"] == "application/octet-stream"
    assert call(server, "GET", "/api/firmware")[0] == 400  # text only, the board's form


def test_firmware_refused(server, tmp_path):
    (tmp_path / "data" / "firmware").mkdir()
    (tmp_path / "data" / "firmware" / "dcipher.bin").write_bytes(b"not an image" * 10)
    status, _, body = call(server, "GET", "/api/firmware?format=text")
    assert status == 503 and b"not an ESP32" in body
    assert call(server, "GET", "/api/firmware/image", token=LAPTOP_TOKEN)[0] == 401  # board scope only
