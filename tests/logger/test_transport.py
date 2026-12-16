import errno
import json
import socket
import subprocess
import threading

import pytest

from dcipher.domain.signals.forbidden_request import ForbiddenRequest
from dcipher.logger import transport
from dcipher.logger.transport import IsoTpClient, iface_kind


@pytest.fixture
def pair():
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    yield a, b
    a.close()
    b.close()


def test_forbidden_request_never_sent(pair):
    client_side, ecu_side = pair
    client = IsoTpClient(client_side, 0x7E0)
    with pytest.raises(ForbiddenRequest):
        client.request(b"\x04", 0.05)
    with pytest.raises(ForbiddenRequest):
        client.request(b"\x2e\xf1\x90\x00", 0.05)
    ecu_side.setblocking(False)
    with pytest.raises(BlockingIOError):
        ecu_side.recv(100)  # nothing was transmitted


def test_bad_tx_id(pair):
    with pytest.raises(ForbiddenRequest):
        IsoTpClient(pair[0], 0x7E8)


def test_request_reply_and_drain(pair):
    client_side, ecu_side = pair
    client = IsoTpClient(client_side, 0x7E0)
    ecu_side.send(b"\x41\x0d\x10")  # late answer to a previous request
    ecu_side.send(b"\x41\x0d\x11")

    def ecu():
        assert ecu_side.recv(100) == b"\x01\x0c"
        ecu_side.send(b"\x62\xf1\x90")  # foreign answer: ignored
        ecu_side.send(b"\x7f\x01\x78")  # response pending
        ecu_side.send(b"\x41\x0c\x1a\xf8")

    t = threading.Thread(target=ecu)
    t.start()
    assert client.request(b"\x01\x0c", 1.0) == b"\x41\x0c\x1a\xf8"
    t.join()


def test_negative_reply_and_timeout(pair):
    client_side, ecu_side = pair
    client = IsoTpClient(client_side, 0x7E0)
    ecu_side.send(b"\x7f\x22\x31")  # will be discarded by the flush
    assert client.request(b"\x22\xf1\x90", 0.05) is None
    ecu_side.recv(100)
    ecu_side.send(b"\x7f\x22\x31")
    # the answer is already there: the flush discards it, so the next one counts
    t = threading.Timer(0.02, lambda: ecu_side.send(b"\x7f\x22\x31"))
    t.start()
    assert client.request(b"\x22\xf1\x90", 1.0) == b"\x7f\x22\x31"
    t.join()
    client.close()


def test_is_reply():
    assert not transport._is_reply(b"\x01\x0c", b"")
    assert transport._is_reply(b"\x01\x0c", b"\x7f\x01\x12")
    assert not transport._is_reply(b"\x01\x0c", b"\x7f")


def fake_run(stdout=None, exc=None):
    def run(*args, **kwargs):
        if exc:
            raise exc
        return subprocess.CompletedProcess(args, 0, stdout=stdout)

    return run


def test_iface_kind(monkeypatch):
    monkeypatch.setattr(subprocess, "run", fake_run(json.dumps([{"linkinfo": {"info_kind": "vcan"}}])))
    assert iface_kind("vcan0") == "vcan"
    monkeypatch.setattr(subprocess, "run", fake_run(json.dumps([{"link_type": "can"}])))
    assert iface_kind("can0") == "can"
    monkeypatch.setattr(subprocess, "run", fake_run(json.dumps([{"link_type": "ether"}])))
    assert iface_kind("eth0") == "unknown"
    monkeypatch.setattr(subprocess, "run", fake_run(exc=subprocess.CalledProcessError(1, "ip")))
    assert iface_kind("absent0") == "unknown"
    monkeypatch.setattr(subprocess, "run", fake_run("[]"))
    assert iface_kind("x") == "unknown"


def test_iface_kind_real_loopback():
    assert iface_kind("lo") == "unknown"  # real call to ip: no CAN type


class SocketAvecErreurs:
    """Real socket whose send/recv first raise the given errors (kernel sk_err)."""

    def __init__(self, sock, *, send=(), recv=()):
        self._sock = sock
        self.send_errors = list(send)
        self.recv_errors = list(recv)

    def fileno(self):
        return self._sock.fileno()

    def send(self, data):
        if self.send_errors:
            raise OSError(self.send_errors.pop(0), "isotp")
        return self._sock.send(data)

    def recv(self, size):
        if self.recv_errors:
            raise OSError(self.recv_errors.pop(0), "isotp")
        return self._sock.recv(size)

    def close(self):
        self._sock.close()


def test_erreur_d_un_echange_precedent_n_empeche_pas_la_requete(pair):
    client_side, ecu_side = pair
    client = IsoTpClient(SocketAvecErreurs(client_side, recv=[errno.ETIMEDOUT]), 0x7E0)
    ecu_side.send(b"\x41\x0d\x10")  # makes the socket readable: the error comes out during the flush

    def ecu():
        assert ecu_side.recv(100) == b"\x01\x0c"
        ecu_side.send(b"\x41\x0c\x1a\xf8")

    t = threading.Thread(target=ecu)
    t.start()
    # the flush absorbs the error then the late answer; the request goes out anyway
    assert client.request(b"\x01\x0c", 1.0) == b"\x41\x0c\x1a\xf8"
    t.join()


@pytest.mark.parametrize("code", [errno.ETIMEDOUT, errno.ECOMM, errno.EILSEQ, errno.EBADMSG])
def test_erreur_a_l_envoi_est_une_reponse_perdue(pair, code):
    client = IsoTpClient(SocketAvecErreurs(pair[0], send=[code]), 0x7E0)
    assert client.request(b"\x01\x0c", 0.05) is None


def test_erreur_pendant_l_attente_est_une_reponse_perdue(pair):
    client_side, ecu_side = pair
    sock = SocketAvecErreurs(client_side)
    client = IsoTpClient(sock, 0x7E0)

    def ecu():
        ecu_side.recv(100)
        sock.recv_errors.append(errno.ETIMEDOUT)
        ecu_side.send(b"\x41\x0c")

    t = threading.Thread(target=ecu)
    t.start()
    assert client.request(b"\x01\x0c", 1.0) is None
    t.join()


def test_autre_erreur_systeme_remonte(pair):
    client = IsoTpClient(SocketAvecErreurs(pair[0], send=[errno.ENETDOWN]), 0x7E0)
    with pytest.raises(OSError):
        client.request(b"\x01\x0c", 0.05)


def test_autre_erreur_au_vidage_remonte(pair):
    client_side, ecu_side = pair
    client = IsoTpClient(SocketAvecErreurs(client_side, recv=[errno.ENETDOWN]), 0x7E0)
    ecu_side.send(b"\x41\x0d\x10")
    with pytest.raises(OSError):
        client.request(b"\x01\x0c", 0.05)
