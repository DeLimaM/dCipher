"""Board over USB: dialogue with the (simulated) board, status of the board and its archive, microSD."""

import hashlib
import threading
import types
from pathlib import Path

import pytest
from test_ingest import TOKEN, TRAJET, appel, trip_bytes

from dcipher import cli
from dcipher.core.definitions import load
from dcipher.core.tripstore import TripStore
from dcipher.server.ingest import make_ingest_server
from dcipher.sync import board as board_module
from dcipher.sync import commands as sync_commands
from dcipher.sync.board import Board, BoardError, BoardInfo, open_port

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"


class CarteSimulee:
    """Same dialogue as board_service.c, behind the pyserial interface."""

    def __init__(self):
        self.tampon = bytearray()
        self.ouverte = True
        self.silence = False
        self.canal_ouvert = False
        self.timeout = 3.0
        self.xi = "XI auto-20-wican 2026-11-11.1 sd 200 7791000 2 1"
        self.xd = "XD ready 1 30436 1a2b3c4d 7791000 1201 1001 0 12 0"
        self.xt = "XT ok 86 0 30436"
        self.delais = []

    def write(self, data):
        if data != b"\r" and not self.silence:
            self.tampon += self._repond(data[:-1].decode())

    def flush(self):
        pass

    def reset_input_buffer(self):
        self.tampon.clear()

    def close(self):
        self.ouverte = False

    def read_until(self, fin, taille):
        i = self.tampon.find(fin)
        if i < 0:
            sortie = bytes(self.tampon)
            self.tampon.clear()
            return sortie
        sortie = bytes(self.tampon[: i + 1])
        del self.tampon[: i + 1]
        return sortie

    def _repond(self, ligne):
        if self.canal_ouvert:
            return b"\a"
        if ligne == "XI":
            return f"{self.xi}\r".encode()
        if ligne == "XD":
            return f"{self.xd}\r".encode()
        if ligne == "XT erase":
            self.delais.append(self.timeout)
            return f"{self.xt}\r".encode()
        return b"XE unknown\r"


def trajet(boot=1):
    return trip_bytes(TRAJET, boot=boot)


@pytest.fixture
def nas(tmp_path):
    store = TripStore(tmp_path / "nas", load(REELLES))
    server = make_ingest_server(store, TOKEN, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    env = tmp_path / "board.env"
    env.write_text(f"SYNC_URL=http://127.0.0.1:{server.server_address[1]}\nINGEST_TOKEN={TOKEN}\n")
    env.chmod(0o600)
    yield store, env, server
    server.shutdown()
    server.server_close()


@pytest.fixture
def carte(monkeypatch):
    simulee = CarteSimulee()
    monkeypatch.setattr(sync_commands, "open_port", lambda port: simulee)
    return simulee


def lance(*action):
    return cli.main(["board", *action])


# ---------------------------------------------------------- dialogue ----


def test_etat():
    assert Board(CarteSimulee()).info() == BoardInfo("auto-20-wican", "2026-11-11.1", "sd", 200, 7791000, 2, 1)


def test_octets_parasites_avant_la_reponse():
    simulee = CarteSimulee()
    lien = Board(simulee)
    simulee.tampon += b"ESP-ROM"
    assert lien.info().firmware == "auto-20-wican"


def test_carte_muette_ou_canal_ouvert():
    simulee = CarteSimulee()
    simulee.silence = True
    with pytest.raises(BoardError, match="no answer"):
        Board(simulee).info()
    simulee = CarteSimulee()
    simulee.canal_ouvert = True
    with pytest.raises(BoardError, match="CAN channel is open"):
        Board(simulee).info()


def test_erreurs_de_la_carte():
    simulee = CarteSimulee()
    simulee.xi = "XE no-archive"
    with pytest.raises(BoardError, match="no-archive"):
        Board(simulee).info()


@pytest.mark.parametrize("reponse", ["XI trop court", "XI a b sd 1 2 3", "XI a b sd 1 2 3 x", "XI a b sd 1 2 3 4 5"])
def test_reponses_inattendues(reponse):
    simulee = CarteSimulee()
    lien = Board(simulee)
    simulee.xi = reponse
    with pytest.raises(BoardError, match="unexpected status"):
        lien.info()
    simulee._repond = lambda _: b"\r"
    with pytest.raises(BoardError, match="empty answer"):
        lien.info()


def faux_serial(monkeypatch, ports, ouvre=None):
    erreurs = type("SerialException", (Exception,), {})
    module = types.ModuleType("serial")
    module.SerialException = erreurs
    module.Serial = ouvre or (lambda port, **options: ("ouvert", port, options))
    outils = types.ModuleType("serial.tools")
    liste = types.ModuleType("serial.tools.list_ports")
    liste.comports = lambda: ports
    outils.list_ports = liste
    module.tools = outils
    monkeypatch.setitem(__import__("sys").modules, "serial", module)
    monkeypatch.setitem(__import__("sys").modules, "serial.tools", outils)
    monkeypatch.setitem(__import__("sys").modules, "serial.tools.list_ports", liste)
    return erreurs


def port(chemin, vid):
    return types.SimpleNamespace(device=chemin, vid=vid)


def test_recherche_du_port(monkeypatch):
    faux_serial(monkeypatch, [port("/dev/ttyUSB0", 0x1234), port("/dev/ttyACM3", board_module.ESPRESSIF_VID)])
    assert open_port(None)[1] == "/dev/ttyACM3"
    assert open_port("/dev/imposé")[1] == "/dev/imposé"


def test_port_absent_ou_ambigu(monkeypatch):
    faux_serial(monkeypatch, [])
    with pytest.raises(BoardError, match="not found"):
        open_port(None)
    faux_serial(monkeypatch, [port("a", board_module.ESPRESSIF_VID), port("b", board_module.ESPRESSIF_VID)])
    with pytest.raises(BoardError, match="several"):
        open_port(None)


def test_port_occupe(monkeypatch):
    def refuse(port, **_):
        raise OSError("occupé")

    faux_serial(monkeypatch, [], ouvre=refuse)
    with pytest.raises(BoardError, match="occupé"):
        open_port("/dev/x")


def test_pyserial_absent(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "serial", None)
    with pytest.raises(BoardError, match="pyserial"):
        open_port(None)


# ----------------------------------------------------------- commands ----


def test_commande_status(carte, capsys):
    assert lance("status") == 0
    sortie = capsys.readouterr().out
    assert "firmware auto-20-wican, poll list 2026-11-11.1" in sortie
    assert "archive on SD card: 7791000 sectors (29.7 GB)" in sortie
    assert "waiting for the NAS: 200 sectors (0.8 MB)" in sortie and "write errors: 1" in sortie
    carte.xi = "XI auto-20 2026-11-11.1 flash 0 3566 0 0"
    assert lance("status") == 0
    assert "archive on internal flash: 3566 sectors" in capsys.readouterr().out
    carte.xi = "XI auto-20 2026-11-11.1 none 0 0 0 0"
    assert lance("status") == 1
    assert "nothing is recorded" in capsys.readouterr().out
    assert not carte.ouverte


def test_microsd_etat(carte, capsys):
    assert lance("sd") == 0
    sortie = capsys.readouterr().out
    assert "SD card: ready, 29.7 GB, archive 1a2b3c4d" in sortie and "(new)" not in sortie
    assert "1200 written" in sortie and "waiting for the NAS: 200 sectors (0.8 MB)" in sortie
    assert "found after the last checkpoint: 12" in sortie
    carte.xd = "XD ready 0 30436 1a2b3c4d 7791000 1 1 0 0 1"
    lance("sd")
    assert "(new)" in capsys.readouterr().out
    carte.xd = "XD absent 1"
    assert lance("sd") == 1
    assert "SD card: absent (detect pin 1)" in capsys.readouterr().out
    carte.xd = "XD none"
    assert lance("sd") == 1
    assert capsys.readouterr().out.strip() == "SD card: none"


@pytest.mark.parametrize("reponse", ["XD ready 1 x", "XD ready 1 2 3", "XD"])
def test_microsd_etat_illisible(reponse):
    carte = CarteSimulee()
    carte.xd = reponse
    with pytest.raises(BoardError, match="unexpected SD status"):
        Board(carte).sd()


def test_microsd_controle(carte, capsys):
    assert lance("sd-check") == 2  # without --erase: nothing is sent to the board
    assert "--erase" in capsys.readouterr().err and not carte.delais
    erase = ["board", "sd-check", "--erase"]
    assert cli.main(erase) == 0
    assert "SD card OK: 86 blocks written and read back across 29.7 GB" in capsys.readouterr().out
    assert carte.delais == [board_module.SD_CHECK_TIMEOUT] and carte.timeout == 3.0  # long timeout during the check
    carte.xt = "XT bad 86 12 30436"
    assert cli.main(erase) == 1
    assert "12 of 86 blocks read back wrong across 29.7 GB" in capsys.readouterr().err
    carte.xt = "XT bad 86 -1 30436"
    assert cli.main(erase) == 1
    assert "a write was refused" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("reponse", "message"),
    [("XT absent", "SD card absent"), ("XT", "not answering"), ("XT ok x", "unexpected SD check")],
)
def test_microsd_controle_refuse(reponse, message):
    carte = CarteSimulee()
    carte.xt = reponse
    with pytest.raises(BoardError, match=message):
        Board(carte).sd_check()


def test_carte_absente(monkeypatch, capsys):
    def absente(port):
        raise BoardError("board not found")

    monkeypatch.setattr(sync_commands, "open_port", absente)
    assert lance("status") == 2
    assert "not found" in capsys.readouterr().err


# ------------------------------------------- NAS side: trip held ----


def test_etat_d_un_trajet(nas):
    store, _, server = nas
    corps = trajet(1)
    sha = hashlib.sha256(corps).hexdigest()
    assert appel(server, "GET", f"/api/trip-status?sha256={sha}") == (200, {"known": False, "session": None})
    resultat = store.store(corps, 1, 1000)
    assert appel(server, "GET", f"/api/trip-status?sha256={sha}") == (
        200,
        {"known": True, "session": resultat.session_id},
    )
    assert appel(server, "GET", f"/api/trip-status?sha256={sha}", token="faux")[0] == 401
    assert appel(server, "GET", "/api/trip-status?sha256=abc")[0] == 400


def test_fichier_illisible_n_est_pas_un_trajet_detenu(nas):
    store, _, server = nas
    corps = b"pas un trajet du tout, vraiment pas, assez long ici"
    store.store(corps, 1, 1)
    sha = hashlib.sha256(corps).hexdigest()
    assert appel(server, "GET", f"/api/trip-status?sha256={sha}")[1]["known"] is False


def test_bin_recu_du_laptop_memorise_meme_deja_present(nas):
    store, _, server = nas
    nom = "20270101T100000Z.bin"
    corps = trajet(2)
    sha = hashlib.sha256(corps).hexdigest()
    (store.sessions / nom).write_bytes(corps)
    assert appel(server, "PUT", f"/api/session-file/{nom}?sha256={sha}&mtime_ns=1", corps)[1]["outcome"] == "same"
    assert store.known_trip(sha) == "20270101T100000Z"
    sql = "20270101T100000Z.sqlite"
    sha2 = hashlib.sha256(b"abc").hexdigest()
    appel(server, "PUT", f"/api/session-file/{sql}?sha256={sha2}&mtime_ns=1", b"abc")
    assert store.known_trip(sha2) is None  # only the .bin identifies a trip
