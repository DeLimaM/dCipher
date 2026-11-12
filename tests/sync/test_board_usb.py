"""Captures par USB : dialogue avec la carte (simulée), envoi au NAS qui découpe, accusé."""

import hashlib
import threading
import types
import zlib
from pathlib import Path

import pytest
from test_ingest import TOKEN, TRAJET, appel, trip_bytes

from dcipher import cli
from dcipher.core.definitions import load
from dcipher.core.tripstore import TripStore
from dcipher.server.ingest import make_ingest_server
from dcipher.sync import board as board_module
from dcipher.sync import commands as sync_commands
from dcipher.sync.board import Board, BoardError, BoardTrip, open_port
from dcipher.sync.sync import Nas, SyncConfig, Unreachable, load_sync_config

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"
PAYLOAD = 4064


class CarteSimulee:
    """Même dialogue que tripusb.c, derrière l'interface de pyserial."""

    def __init__(self, trajets=()):
        self.trajets = dict(trajets)
        self.accuses = []
        self.tampon = bytearray()
        self.lue = None
        self.ouverte = True
        self.silence = False
        self.canal_ouvert = False
        self.abimer = False
        self.fausse_longueur = False
        self.xr_brut = None
        self.timeout = 3.0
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

    def _secteurs(self, corps):
        return [corps[i : i + PAYLOAD] for i in range(0, len(corps), PAYLOAD)] or [b""]

    def _repond(self, ligne):
        if self.canal_ouvert:
            return b"\a"
        mots = ligne.split()
        if mots[0] == "XI":
            return f"XI auto-3 d1 {len(self.trajets)} 3568 2 1\r".encode()
        if mots[0] == "XL":
            lignes = [f"XL {s} {len(self._secteurs(c))} {len(c)}\r" for s, c in self.trajets.items()]
            return ("".join(lignes) + f"XLE {len(lignes)}\r").encode()
        if mots[0] == "XR":
            if self.xr_brut is not None:
                return self.xr_brut
            session, k = int(mots[1]), int(mots[2])
            if session not in self.trajets:
                return b"XE unknown-trip\r"
            data = self._secteurs(self.trajets[session])[k]
            crc = zlib.crc32(data) ^ (1 if self.abimer else 0)
            longueur = len(data) + (1 if self.fausse_longueur else 0)
            return f"XR {k} {longueur} {crc:08X} {data.hex().upper()}\r".encode()
        if mots[0] == "XD":
            return f"{self.xd}\r".encode()
        if ligne == "XT erase":
            self.delais.append(self.timeout)
            return f"{self.xt}\r".encode()
        if mots[0] == "XA":
            session, sha = int(mots[1]), mots[2]
            if hashlib.sha256(self.trajets[session]).hexdigest() != sha:
                return b"XE bad-hash\r"
            del self.trajets[session]
            self.accuses.append(session)
            return b"XA ok\r"
        return b"XE bad-command\r"


def trajet(boot=1):
    return trip_bytes(TRAJET, boot=boot)


@pytest.fixture
def nas(tmp_path):
    store = TripStore(tmp_path / "nas", load(REELLES))
    server = make_ingest_server(store, TOKEN, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = tmp_path / "board.env"
    env.write_text(f"SYNC_URL=http://127.0.0.1:{server.server_address[1]}\nINGEST_TOKEN={TOKEN}\n")
    env.chmod(0o600)
    yield store, env, server
    server.shutdown()
    server.server_close()


@pytest.fixture
def carte(monkeypatch):
    simulee = CarteSimulee({3: trajet(1)})
    monkeypatch.setattr(sync_commands, "open_port", lambda port: simulee)
    return simulee


def lance(tmp_path, env, action):
    return cli.main(["board", action, "--out", str(tmp_path / "local" / "sessions"), "--env", str(env)])


# ---------------------------------------------------------- dialogue ----


def test_etat_et_liste():
    lien = Board(CarteSimulee({3: b"x" * 5000, 4: b"y"}))
    info = lien.info()
    assert (info.firmware, info.pending, info.sectors, info.overwritten, info.write_errors) == ("auto-3", 2, 3568, 2, 1)
    assert lien.trips() == [BoardTrip(3, 2, 5000), BoardTrip(4, 1, 1)]


def test_lecture_sur_plusieurs_secteurs():
    corps = bytes(range(256)) * 40
    lien = Board(CarteSimulee({3: corps}))
    assert lien.read_trip(lien.trips()[0]) == corps


def test_octets_parasites_avant_la_reponse():
    simulee = CarteSimulee()
    lien = Board(simulee)
    simulee.tampon += b"ESP-ROM"
    assert lien.info().firmware == "auto-3"


@pytest.mark.parametrize(
    ("reglage", "message"),
    [("abimer", "damaged"), ("fausse_longueur", "damaged")],
)
def test_secteur_abime_refuse(reglage, message):
    simulee = CarteSimulee({3: b"abc"})
    setattr(simulee, reglage, True)
    lien = Board(simulee)
    with pytest.raises(BoardError, match=message):
        lien.read_trip(BoardTrip(3, 1, 3))


@pytest.mark.parametrize("brut", [b"XR 0\r", b"XR x 1 0 AA\r", b"XR 0 1 00000000 ZZ\r"])
def test_reponse_de_lecture_illisible(brut):
    simulee = CarteSimulee({3: b"a"})
    simulee.xr_brut = brut
    with pytest.raises(BoardError, match="unreadable"):
        Board(simulee).read_trip(BoardTrip(3, 1, 1))


def test_secteur_vide_et_taille_fausse():
    simulee = CarteSimulee({3: b""})
    lien = Board(simulee)
    assert lien.read_trip(BoardTrip(3, 1, 0)) == b""
    with pytest.raises(BoardError, match="expected"):
        lien.read_trip(BoardTrip(3, 1, 9))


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
    lien = Board(CarteSimulee({3: b"x"}))
    with pytest.raises(BoardError, match="unknown-trip"):
        lien.read_trip(BoardTrip(9, 1, 1))
    with pytest.raises(BoardError, match="bad-hash"):
        lien.ack(3, "0" * 64)


def test_reponses_inattendues():
    simulee = CarteSimulee()
    lien = Board(simulee)
    simulee._repond = lambda _: b"XI trop court\r"
    with pytest.raises(BoardError, match="unexpected status"):
        lien.info()
    simulee._repond = lambda _: b"\r"
    with pytest.raises(BoardError, match="empty answer"):
        lien.info()
    simulee._repond = lambda _: b"XL 3 1 100\r"
    with pytest.raises(BoardError, match="cut short"):
        lien.trips()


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


# ---------------------------------------------------------- commandes ----


def test_commandes_status_et_list(carte, tmp_path, nas, capsys):
    assert lance(tmp_path, nas[1], "status") == 0
    assert "captures waiting: 1" in capsys.readouterr().out
    assert lance(tmp_path, nas[1], "list") == 0
    assert "1 capture waiting" in capsys.readouterr().out
    carte.trajets[4] = b"x"
    lance(tmp_path, nas[1], "list")
    assert "2 captures waiting" in capsys.readouterr().out
    assert not carte.ouverte


def test_microsd_etat(carte, tmp_path, nas, capsys):
    assert lance(tmp_path, nas[1], "sd") == 0
    sortie = capsys.readouterr().out
    assert "SD card: ready, 29.7 GB, archive 1a2b3c4d" in sortie and "(new)" not in sortie
    assert "1200 written" in sortie and "waiting for the NAS: 200 sectors (0.8 MB)" in sortie
    assert "found after the last checkpoint: 12" in sortie
    carte.xd = "XD ready 0 30436 1a2b3c4d 7791000 1 1 0 0 1"
    lance(tmp_path, nas[1], "sd")
    assert "(new)" in capsys.readouterr().out
    carte.xd = "XD absent 1"
    assert lance(tmp_path, nas[1], "sd") == 1
    assert "SD card: absent (detect pin 1)" in capsys.readouterr().out
    carte.xd = "XD none"
    assert lance(tmp_path, nas[1], "sd") == 1
    assert capsys.readouterr().out.strip() == "SD card: none"


@pytest.mark.parametrize("reponse", ["XD ready 1 x", "XD ready 1 2 3", "XD"])
def test_microsd_etat_illisible(reponse):
    carte = CarteSimulee()
    carte.xd = reponse
    with pytest.raises(BoardError, match="unexpected SD status"):
        Board(carte).sd()


def test_microsd_controle(carte, tmp_path, nas, capsys):
    assert lance(tmp_path, nas[1], "sd-check") == 2  # sans --erase : rien n'est envoyé à la carte
    assert "--erase" in capsys.readouterr().err and not carte.delais
    erase = ["board", "sd-check", "--erase", "--env", str(nas[1])]
    assert cli.main(erase) == 0
    assert "SD card OK: 86 blocks written and read back across 29.7 GB" in capsys.readouterr().out
    assert carte.delais == [board_module.SD_CHECK_TIMEOUT] and carte.timeout == 3.0  # délai long le temps du contrôle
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


def test_pull_copie_sans_rien_effacer_ni_decouper(carte, tmp_path, nas, capsys):
    store, env, _ = nas
    assert lance(tmp_path, env, "pull") == 0
    copies = list((tmp_path / "local" / "board-captures").glob("*.bin"))
    assert [c.read_bytes() for c in copies] == [trajet(1)]
    assert carte.accuses == [] and not list(store.sessions.iterdir())
    assert not (tmp_path / "local" / "sessions").exists()
    assert "use `dcipher board sync`" in capsys.readouterr().out


def test_sync_envoie_puis_libere_la_carte(carte, tmp_path, nas, capsys):
    store, env, _ = nas
    sha = hashlib.sha256(trajet(1)).hexdigest()
    assert lance(tmp_path, env, "sync") == 0
    assert carte.accuses == [3] and not carte.trajets
    store.captures.flush()  # le NAS garde le trajet ouvert au cas où une suite arriverait
    assert len(list(store.sessions.glob("*.bin"))) == 1
    assert store.known_trip(sha) is not None
    assert "confirmed by the NAS" in capsys.readouterr().out


def test_renvoi_par_le_wifi_ne_double_pas(carte, tmp_path, nas):
    """Reçue par l'USB puis envoyée aussi par le Wi-Fi : le NAS reconnaît l'empreinte."""
    store, env, _ = nas
    corps = trajet(1)
    assert lance(tmp_path, env, "sync") == 0
    deuxieme = store.store(corps, 1, 1000)
    store.captures.flush()
    assert deuxieme.duplicate and len(list(store.sessions.glob("*.bin"))) == 1


def test_deja_recu_par_le_wifi(carte, tmp_path, nas, capsys):
    store, env, _ = nas
    store.store(trajet(1), 1, 1000)
    assert lance(tmp_path, env, "sync") == 0
    assert carte.accuses == [3] and "already on the NAS" in capsys.readouterr().out
    assert not list((tmp_path / "local" / "sessions").glob("*.bin"))  # pas d'exemplaire en plus à réenvoyer


def test_nas_injoignable_la_carte_garde_tout(carte, tmp_path, capsys):
    env = tmp_path / "board.env"
    env.write_text(f"SYNC_URL=http://127.0.0.1:9\nINGEST_TOKEN={TOKEN}\n")
    env.chmod(0o600)
    assert lance(tmp_path, env, "sync") == sync_commands.EXIT_SYNC_OFFLINE
    assert carte.accuses == [] and "keeps its trips" in capsys.readouterr().err


def test_envoi_non_confirme_la_carte_garde(carte, tmp_path, nas, monkeypatch, capsys):
    store, env, _ = nas
    monkeypatch.setattr(store, "known_trip", lambda sha: None)
    assert lance(tmp_path, env, "sync") == sync_commands.EXIT_SYNC_INCOMPLETE
    assert carte.accuses == [] and "kept on the board" in capsys.readouterr().out


def test_capture_illisible_jamais_liberee(carte, tmp_path, nas, capsys):
    carte.trajets = {3: b"pas un trajet du tout, vraiment pas, assez long ici"}
    assert lance(tmp_path, nas[1], "sync") == sync_commands.EXIT_SYNC_INCOMPLETE
    assert carte.accuses == [] and "kept on the board" in capsys.readouterr().out
    assert len(list(nas[0].rejected.iterdir())) == 1


def test_refus_du_nas_garde_la_capture(carte, tmp_path, nas, capsys):
    env = nas[1]
    corps = trajet(1)
    assert Nas(load_sync_config(env)).upload_capture(corps, "0" * 64) == "HTTP 422"
    assert carte.accuses == []
    assert lance(tmp_path, env, "sync") == 0 and carte.accuses == [3]


def test_upload_nas_injoignable(tmp_path):
    env = tmp_path / "board.env"
    env.write_text(f"SYNC_URL=http://127.0.0.1:9\nINGEST_TOKEN={TOKEN}\n")
    env.chmod(0o600)
    with pytest.raises(Unreachable):
        Nas(load_sync_config(env)).upload_capture(b"x", "0" * 64)


def test_reponses_du_nas_a_la_verification(nas, monkeypatch):
    _, env, _ = nas
    config = load_sync_config(env)
    with pytest.raises(sync_commands.SyncError, match="HTTP 401"):
        Nas(SyncConfig(config.url, "faux")).trip_known("a" * 64)
    with pytest.raises(sync_commands.Unreachable):
        Nas(SyncConfig("http://127.0.0.1:9", TOKEN)).trip_known("a" * 64)
    assert Nas(config).trip_known("a" * 64) is False
    monkeypatch.setattr("json.loads", lambda _: [])
    with pytest.raises(sync_commands.SyncError, match="invalid answer"):
        Nas(config).trip_known("a" * 64)


def test_erreur_de_carte_et_de_reglages(carte, tmp_path, nas, monkeypatch, capsys):
    def absente(port):
        raise BoardError("board not found")

    assert lance(tmp_path, tmp_path / "absent.env", "sync") == 2
    assert "not found" in capsys.readouterr().err
    monkeypatch.setattr(sync_commands, "open_port", absente)
    assert lance(tmp_path, nas[1], "status") == 2


# ------------------------------------------------------------ côté NAS ----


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
    assert store.known_trip(sha2) is None  # seul le .bin identifie un trajet
