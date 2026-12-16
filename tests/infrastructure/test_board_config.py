"""Board settings served by the NAS: board.env format, limits of the firmware, text read by the board."""

import os

import pytest

from dcipher.infrastructure.board.board_config_error import BoardConfigError
from dcipher.infrastructure.board.board_config_file import BoardConfigFile
from dcipher.infrastructure.board.board_config_writer import MAX_TEXT, BoardConfigWriter
from dcipher.infrastructure.board.board_env_parser import BoardEnvParser

SECRET = b"t" * 40
LINK = "00112233445566778899AABBCCDDEEFF000102030405060708090a0b0c0d0e0f"

COMPLET = """
# copied from the laptop's board.env
WIFI_SSID=Home
WIFI_PASS=password1
WIFI_SSID_1=Box de M
WIFI_PASS_1=pass word 2
INGEST_URL=http://192.168.1.161:30131
INGEST_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
SYNC_URL=http://100.99.89.56:30131
SYNC_TOKEN=llllllllllllllllllllllllllllllllllllllll
BENCH=0
HOTSPOT_SSID=iPhone de M
HOTSPOT_PASS=hotspot-pass
TS_AUTHKEY=tskey-auth-abc
TS_URL=http://100.99.89.56:30131
POLL=1
"""


def lignes(texte):
    return texte.splitlines()


def test_texte_complet_au_format_de_la_carte():
    config = BoardConfigWriter(SECRET).write(BoardEnvParser.parse(COMPLET))
    texte = lignes(config.text)
    assert texte[0] == "dcipher-config 1" and texte[1] == f"etag {config.etag}" and len(config.etag) == 16
    assert texte[2] == f"wifi {b'Home'.hex()} {b'password1'.hex()}"
    assert texte[3] == f"wifi {b'Box de M'.hex()} {b'pass word 2'.hex()}"  # spaces kept, hex has none
    assert texte[4] == f"hotspot {b'iPhone de M'.hex()} {b'hotspot-pass'.hex()}"
    assert texte[5] == f"tailnet {b'http://100.99.89.56:30131'.hex()} {b'tskey-auth-abc'.hex()}"
    assert texte[6:] == ["poll 1", "end 2"]
    # Provisioning-only keys never go to the board.
    assert b"192.168".hex() not in config.text and b"xxxx".hex() not in config.text
    assert b"llll".hex() not in config.text and "llll" not in config.text  # the laptop token never reaches the board


def test_minimal_et_stable():
    vide = BoardConfigWriter(SECRET).write(BoardEnvParser.parse(""))
    assert lignes(vide.text) == ["dcipher-config 1", f"etag {vide.etag}", "end 0"]
    assert BoardConfigWriter(SECRET).write(BoardEnvParser.parse("POLL=0")).text.endswith("poll 0\nend 0\n")
    # Same settings, same etag: a comment or the order of the keys does not make the board reload.
    a = BoardConfigWriter(SECRET).write(BoardEnvParser.parse("WIFI_SSID=Home\nWIFI_PASS=password1\n"))
    b = BoardConfigWriter(SECRET).write(BoardEnvParser.parse("# note\nWIFI_PASS=password1\n\nWIFI_SSID=Home\n"))
    assert a == b
    assert BoardConfigWriter(SECRET).write(BoardEnvParser.parse("WIFI_SSID=Home\nWIFI_PASS=password2\n")).etag != a.etag
    # Keyed etag: without the token, the hash cannot be used to test candidate passwords.
    assert (
        BoardConfigWriter(b"other").write(BoardEnvParser.parse("WIFI_SSID=Home\nWIFI_PASS=password1\n")).etag != a.etag
    )


def test_meme_texte_que_le_test_de_la_carte():
    # Same inputs as test_nas_text (firmware/test/host/test_tripconf.c), which holds this text: if the format changes
    # here, that test must change too.
    config = BoardConfigWriter(SECRET).write(
        BoardEnvParser.parse(
            "WIFI_SSID=Home\nWIFI_PASS=password1\nWIFI_SSID_1=Box de Café\nWIFI_PASS_1=pass word 2\n"
            "HOTSPOT_SSID=iPhone de M\nHOTSPOT_PASS=hotspot-pass\nTS_AUTHKEY=tskey-auth-abc\n"
            "TS_URL=http://100.99.89.56:30131\nPOLL=1\n"
        )
    )
    texte = config.text.splitlines()
    assert texte[1] == f"etag {config.etag}"
    assert texte[:1] + texte[2:] == [
        "dcipher-config 1",
        "wifi 486f6d65 70617373776f726431",
        "wifi 426f7820646520436166c3a9 7061737320776f72642032",
        "hotspot 6950686f6e65206465204d 686f7473706f742d70617373",
        "tailnet 687474703a2f2f3130302e39392e38392e35363a3330313331 74736b65792d617574682d616263",
        "poll 1",
        "end 2",
    ]


def test_cle_medianav():
    config = BoardConfigWriter(SECRET).write(
        BoardEnvParser.parse(f"MEDIANAV_MAC=A4:cb:8f:00:CF:4c\nMEDIANAV_SECRET={LINK}\nPOLL=0")
    )
    assert lignes(config.text)[2:] == ["poll 0", f"medianav a4cb8f00cf4c {LINK.lower()}", "end 0"]
    # Same line as the board's test (firmware/test/host/test_tripconf.c, MEDIANAV).
    assert f"medianav a4cb8f00cf4c {LINK.lower()}" == (
        "medianav a4cb8f00cf4c 00112233445566778899aabbccddeeff000102030405060708090a0b0c0d0e0f"
    )


def test_ssid_utf8():
    config = BoardConfigWriter(SECRET).write(BoardEnvParser.parse("WIFI_SSID=Café\nWIFI_PASS=password1"))
    assert f"wifi {'Café'.encode().hex()} " in config.text


@pytest.mark.parametrize(
    ("texte", "message"),
    [
        ("WIFI_SSID", "KEY=VALUE"),
        ("WIFI_SSD=x", "unknown key"),
        ("POLL=1\nPOLL=0", "twice"),
        ("WIFI_SSID=Home", "go together"),
        ("WIFI_PASS=password1", "go together"),
        ("WIFI_SSID=Home\nWIFI_PASS=short", "WIFI_PASS: 8 to 64"),
        ("WIFI_SSID=Home\nWIFI_PASS=" + "p" * 65, "WIFI_PASS: 8 to 64"),
        ("WIFI_SSID=" + "s" * 33 + "\nWIFI_PASS=password1", "WIFI_SSID: 1 to 32"),
        ("WIFI_SSID=" + "é" * 17 + "\nWIFI_PASS=password1", "WIFI_SSID: 1 to 32"),  # 34 bytes in UTF-8
        ("HOTSPOT_SSID=iPhone", "go together"),
        (
            "HOTSPOT_SSID=i\nHOTSPOT_PASS=password1\nTS_AUTHKEY=k\nTS_URL=https://100.1.2.3:30131",
            "TS_URL: http://",
        ),
        ("HOTSPOT_SSID=i\nHOTSPOT_PASS=password1\nTS_AUTHKEY=" + "k" * 128 + "\nTS_URL=http://x:1", "TS_AUTHKEY"),
        ("POLL=yes", "POLL: 0 or 1"),
        ("MEDIANAV_MAC=a4:cb:8f:00:cf:4c", "go together"),
        (f"MEDIANAV_SECRET={LINK}", "go together"),
        (f"MEDIANAV_MAC=a4cb8f00cf4c\nMEDIANAV_SECRET={LINK}", "MEDIANAV_MAC: aa:bb"),
        (f"MEDIANAV_MAC=a4:cb:8f:00:cf:4g\nMEDIANAV_SECRET={LINK}", "MEDIANAV_MAC: aa:bb"),
        ("MEDIANAV_MAC=a4:cb:8f:00:cf:4c\nMEDIANAV_SECRET=" + LINK[:-1], "MEDIANAV_SECRET: 64"),
        ("MEDIANAV_MAC=a4:cb:8f:00:cf:4c\nMEDIANAV_SECRET=" + LINK[:-1] + "x", "MEDIANAV_SECRET: 64"),
    ],
)
def test_reglages_refuses(texte, message):
    with pytest.raises(BoardConfigError, match=message):
        BoardConfigWriter(SECRET).write(BoardEnvParser.parse(texte))


def test_message_d_erreur_sans_valeur():
    with pytest.raises(BoardConfigError) as exc:
        BoardConfigWriter(SECRET).write(BoardEnvParser.parse("WIFI_SSID=Home\nWIFI_PASS=secret"))
    assert "secret" not in str(exc.value)


def test_texte_trop_long(monkeypatch):
    monkeypatch.setattr("dcipher.infrastructure.board.board_config_writer.MAX_TEXT", 100)
    with pytest.raises(BoardConfigError, match="over 100 bytes"):
        BoardConfigWriter(SECRET).write(BoardEnvParser.parse(COMPLET))


def test_le_plus_long_tient_dans_la_carte():
    # Four networks, hotspot and Tailscale at their limits: under the room the board keeps for them.
    valeurs = {f"WIFI_SSID{s}": "s" * 32 for s in ("", "_1", "_2", "_3")}
    valeurs |= {f"WIFI_PASS{s}": "p" * 64 for s in ("", "_1", "_2", "_3")}
    valeurs |= {"HOTSPOT_SSID": "h" * 32, "HOTSPOT_PASS": "q" * 64, "TS_AUTHKEY": "k" * 127}
    valeurs |= {"TS_URL": "http://" + "u" * 88, "POLL": "1"}
    valeurs |= {"MEDIANAV_MAC": "a4:cb:8f:00:cf:4c", "MEDIANAV_SECRET": LINK}
    assert len(BoardConfigWriter(SECRET).write(valeurs).text.encode()) <= MAX_TEXT


def test_fichier_relu_quand_il_change(tmp_path, capsys):
    chemin = tmp_path / "board.env"
    source = BoardConfigFile(chemin)
    assert source.current() == (None, "")  # no file: the board keeps what it has
    chemin.write_text("WIFI_SSID=Home\nWIFI_PASS=password1\n")
    premier, erreur = source.current()
    assert premier is not None and erreur == ""
    assert source.current()[0] is premier  # unchanged: not read again
    chemin.write_text("WIFI_SSID=Home\nWIFI_PASS=passwordX\n")
    os.utime(chemin, ns=(1, 1))
    second, _ = source.current()
    assert second is not None and second.etag != premier.etag
    chemin.write_text("WIFI_SSID=Home\n")
    assert source.current() == (None, "WIFI_SSID and WIFI_PASS go together")
    assert "the board keeps its own" in capsys.readouterr().out
    chemin.unlink()
    assert source.current() == (None, "")
    assert BoardConfigFile(None).current() == (None, "")


def test_fichier_illisible(tmp_path):
    dossier = tmp_path / "board.env"
    dossier.mkdir()  # a bind mount of a missing file creates a folder
    assert BoardConfigFile(dossier).current() == (None, "IsADirectoryError")
    binaire = tmp_path / "bin.env"
    binaire.write_bytes(b"\xff\xfe")
    assert BoardConfigFile(binaire).current() == (None, "UnicodeDecodeError")


def test_cle_du_fichier(tmp_path):
    chemin = tmp_path / "board.env"
    chemin.write_text("WIFI_SSID=Home\nWIFI_PASS=password1\n")
    a, _ = BoardConfigFile(chemin, b"a").current()
    b, _ = BoardConfigFile(chemin, b"b").current()
    assert a is not None and b is not None and a.etag != b.etag and a.text.split("\n", 2)[2] == b.text.split("\n", 2)[2]
