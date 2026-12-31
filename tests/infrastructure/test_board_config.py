"""Board settings served by the NAS: board.env format, limits of the firmware, text read by the board."""

import os

import pytest

from dcipher.infrastructure.board.settings import (
    MAX_TEXT,
    BoardConfigError,
    BoardConfigFile,
    parse_board_env,
    write_board_config,
)

SECRET = b"t" * 40
LINK = "00112233445566778899AABBCCDDEEFF000102030405060708090a0b0c0d0e0f"

COMPLETE = """
# copied from the laptop's board.env
WIFI_SSID=Home
WIFI_PASS=password1
WIFI_SSID_1=Box de M
WIFI_PASS_1=pass word 2
INGEST_URL=http://192.168.1.10:30131
INGEST_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
SYNC_URL=http://100.64.0.10:30131
SYNC_TOKEN=llllllllllllllllllllllllllllllllllllllll
BENCH=0
HOTSPOT_SSID=iPhone de M
HOTSPOT_PASS=hotspot-pass
TS_AUTHKEY=tskey-auth-abc
TS_URL=http://100.64.0.10:30131
POLL=1
"""


def lines(text):
    return text.splitlines()


def test_the_whole_text_in_the_format_of_the_board():
    config = write_board_config(parse_board_env(COMPLETE), SECRET)
    text = lines(config.text)
    assert text[0] == "dcipher-config 1" and text[1] == f"etag {config.etag}" and len(config.etag) == 16
    assert text[2] == f"wifi {b'Home'.hex()} {b'password1'.hex()}"
    assert text[3] == f"wifi {b'Box de M'.hex()} {b'pass word 2'.hex()}"  # spaces kept, hex has none
    assert text[4] == f"hotspot {b'iPhone de M'.hex()} {b'hotspot-pass'.hex()}"
    assert text[5] == f"tailnet {b'http://100.64.0.10:30131'.hex()} {b'tskey-auth-abc'.hex()}"
    assert text[6:] == ["poll 1", "end 2"]
    # Provisioning-only keys never go to the board.
    assert b"192.168".hex() not in config.text and b"xxxx".hex() not in config.text
    assert b"llll".hex() not in config.text and "llll" not in config.text  # the laptop token never reaches the board


def test_minimal_and_stable():
    empty = write_board_config(parse_board_env(""), SECRET)
    assert lines(empty.text) == ["dcipher-config 1", f"etag {empty.etag}", "end 0"]
    assert write_board_config(parse_board_env("POLL=0"), SECRET).text.endswith("poll 0\nend 0\n")
    both = write_board_config(parse_board_env("STOPSTART=0\nPOLL=1"), SECRET)
    assert both.text.endswith("poll 1\nstopstart 0\nend 0\n")
    # Same settings, same etag: a comment or the order of the keys does not make the board reload.
    a = write_board_config(parse_board_env("WIFI_SSID=Home\nWIFI_PASS=password1\n"), SECRET)
    b = write_board_config(parse_board_env("# note\nWIFI_PASS=password1\n\nWIFI_SSID=Home\n"), SECRET)
    assert a == b
    assert write_board_config(parse_board_env("WIFI_SSID=Home\nWIFI_PASS=password2\n"), SECRET).etag != a.etag
    # Keyed etag: without the token, the hash cannot be used to test candidate passwords.
    assert write_board_config(parse_board_env("WIFI_SSID=Home\nWIFI_PASS=password1\n"), b"other").etag != a.etag


def test_the_same_text_as_the_test_of_the_board():
    # Same inputs as test_nas_text (firmware/test/host/test_tripconf.c), which holds this text: if the format changes
    # here, that test must change too.
    config = write_board_config(
        parse_board_env(
            "WIFI_SSID=Home\nWIFI_PASS=password1\nWIFI_SSID_1=Box de Café\nWIFI_PASS_1=pass word 2\n"
            "HOTSPOT_SSID=iPhone de M\nHOTSPOT_PASS=hotspot-pass\nTS_AUTHKEY=tskey-auth-abc\n"
            "TS_URL=http://100.64.0.10:30131\nPOLL=1\n"
        ),
        SECRET,
    )
    text = config.text.splitlines()
    assert text[1] == f"etag {config.etag}"
    assert text[:1] + text[2:] == [
        "dcipher-config 1",
        "wifi 486f6d65 70617373776f726431",
        "wifi 426f7820646520436166c3a9 7061737320776f72642032",
        "hotspot 6950686f6e65206465204d 686f7473706f742d70617373",
        "tailnet 687474703a2f2f3130302e36342e302e31303a3330313331 74736b65792d617574682d616263",
        "poll 1",
        "end 2",
    ]


def test_the_head_unit_key_setting():
    config = write_board_config(
        parse_board_env(f"MEDIANAV_MAC=A4:cb:8f:00:CF:4c\nMEDIANAV_SECRET={LINK}\nPOLL=0"), SECRET
    )
    assert lines(config.text)[2:] == ["poll 0", f"medianav a4cb8f00cf4c {LINK.lower()}", "end 0"]
    # Same line as the board's test (firmware/test/host/test_tripconf.c, MEDIANAV).
    assert f"medianav a4cb8f00cf4c {LINK.lower()}" == (
        "medianav a4cb8f00cf4c 00112233445566778899aabbccddeeff000102030405060708090a0b0c0d0e0f"
    )


def test_an_ssid_in_utf_8():
    config = write_board_config(parse_board_env("WIFI_SSID=Café\nWIFI_PASS=password1"), SECRET)
    assert f"wifi {'Café'.encode().hex()} " in config.text


@pytest.mark.parametrize(
    ("text", "message"),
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
        ("STOPSTART=off", "STOPSTART: 0 or 1"),
        ("MEDIANAV_MAC=a4:cb:8f:00:cf:4c", "go together"),
        (f"MEDIANAV_SECRET={LINK}", "go together"),
        (f"MEDIANAV_MAC=a4cb8f00cf4c\nMEDIANAV_SECRET={LINK}", "MEDIANAV_MAC: aa:bb"),
        (f"MEDIANAV_MAC=a4:cb:8f:00:cf:4g\nMEDIANAV_SECRET={LINK}", "MEDIANAV_MAC: aa:bb"),
        ("MEDIANAV_MAC=a4:cb:8f:00:cf:4c\nMEDIANAV_SECRET=" + LINK[:-1], "MEDIANAV_SECRET: 64"),
        ("MEDIANAV_MAC=a4:cb:8f:00:cf:4c\nMEDIANAV_SECRET=" + LINK[:-1] + "x", "MEDIANAV_SECRET: 64"),
    ],
)
def test_wrong_settings_are_refused(text, message):
    with pytest.raises(BoardConfigError, match=message):
        write_board_config(parse_board_env(text), SECRET)


def test_an_error_message_never_shows_the_value():
    with pytest.raises(BoardConfigError) as exc:
        write_board_config(parse_board_env("WIFI_SSID=Home\nWIFI_PASS=secret"), SECRET)
    assert "secret" not in str(exc.value)


def test_a_text_too_long(monkeypatch):
    monkeypatch.setattr("dcipher.infrastructure.board.settings.MAX_TEXT", 100)
    with pytest.raises(BoardConfigError, match="over 100 bytes"):
        write_board_config(parse_board_env(COMPLETE), SECRET)


def test_the_longest_one_fits_in_the_board():
    # Four networks, hotspot and Tailscale at their limits: under the room the board keeps for them.
    values = {f"WIFI_SSID{s}": "s" * 32 for s in ("", "_1", "_2", "_3")}
    values |= {f"WIFI_PASS{s}": "p" * 64 for s in ("", "_1", "_2", "_3")}
    values |= {"HOTSPOT_SSID": "h" * 32, "HOTSPOT_PASS": "q" * 64, "TS_AUTHKEY": "k" * 127}
    values |= {"TS_URL": "http://" + "u" * 88, "POLL": "1"}
    values |= {"MEDIANAV_MAC": "a4:cb:8f:00:cf:4c", "MEDIANAV_SECRET": LINK}
    assert len(write_board_config(values, SECRET).text.encode()) <= MAX_TEXT


def test_a_file_is_read_again_when_it_changes(tmp_path, caplog):
    path = tmp_path / "board.env"
    source = BoardConfigFile(path)
    assert source.current() == (None, "")  # no file: the board keeps what it has
    path.write_text("WIFI_SSID=Home\nWIFI_PASS=password1\n")
    first, error = source.current()
    assert first is not None and error == ""
    assert source.current()[0] is first  # unchanged: not read again
    path.write_text("WIFI_SSID=Home\nWIFI_PASS=passwordX\n")
    os.utime(path, ns=(1, 1))
    second, _ = source.current()
    assert second is not None and second.etag != first.etag
    path.write_text("WIFI_SSID=Home\n")
    assert source.current() == (None, "WIFI_SSID and WIFI_PASS go together")
    assert "the board keeps its own" in caplog.text
    path.unlink()
    assert source.current() == (None, "")
    assert BoardConfigFile(None).current() == (None, "")


def test_an_unreadable_file(tmp_path):
    folder = tmp_path / "board.env"
    folder.mkdir()  # a bind mount of a missing file creates a folder
    assert BoardConfigFile(folder).current() == (None, "IsADirectoryError")
    binary = tmp_path / "bin.env"
    binary.write_bytes(b"\xff\xfe")
    assert BoardConfigFile(binary).current() == (None, "UnicodeDecodeError")


def test_the_key_of_the_file(tmp_path):
    path = tmp_path / "board.env"
    path.write_text("WIFI_SSID=Home\nWIFI_PASS=password1\n")
    a, _ = BoardConfigFile(path, b"a").current()
    b, _ = BoardConfigFile(path, b"b").current()
    assert a is not None and b is not None and a.etag != b.etag and a.text.split("\n", 2)[2] == b.text.split("\n", 2)[2]
