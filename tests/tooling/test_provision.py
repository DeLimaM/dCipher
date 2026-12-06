"""firmware/tools/provision.py: settings validation and NVS partition content."""

import importlib.util
from pathlib import Path

import pytest

CHEMIN = Path(__file__).resolve().parents[2] / "firmware" / "tools" / "provision.py"
spec = importlib.util.spec_from_file_location("provision", CHEMIN)
provision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provision)

BASE = {
    "WIFI_SSID": "maison",
    "WIFI_PASS": "motdepasse",
    "INGEST_TOKEN": "t" * 40,
    "HOTSPOT_SSID": "iPhone",
    "HOTSPOT_PASS": "secret12",
    "TS_AUTHKEY": "tskey-auth-x",
    "TS_URL": "http://100.1.2.3:30131",
}


def test_reseau_unique_garde_les_cles_d_origine():
    provision.check(BASE)
    lignes = {r[0]: r[3] for r in provision.nvs_rows(BASE)}
    assert lignes["ssid"] == "maison" and lignes["pass"] == "motdepasse"
    assert "ssid1" not in lignes and lignes["poll"] == "0" and "bench" not in lignes and "url" not in lignes
    assert (lignes["ts_key"], lignes["ts_url"]) == ("tskey-auth-x", "http://100.1.2.3:30131")


def test_reseaux_supplementaires():
    valeurs = {**BASE, "WIFI_SSID_1": "b", "WIFI_PASS_1": "pb", "WIFI_SSID_3": "d", "WIFI_PASS_3": "pd"}
    provision.check(valeurs)
    lignes = {r[0]: r[3] for r in provision.nvs_rows(valeurs)}
    assert (lignes["ssid1"], lignes["pass1"], lignes["ssid3"], lignes["pass3"]) == ("b", "pb", "d", "pd")
    assert "ssid2" not in lignes


@pytest.mark.parametrize(
    ("ajout", "message"),
    [
        ({"WIFI_SSID_1": "b"}, "go together"),
        ({"WIFI_PASS_2": "p"}, "go together"),
        ({"WIFI_SSID_1": "x" * 33, "WIFI_PASS_1": "p"}, "too long"),
        ({"WIFI_SSID_1": "b", "WIFI_PASS_1": "p" * 65}, "too long"),
        ({"INGEST_TOKEN": "court"}, "too short"),
        ({"TS_URL": "https://100.1.2.3"}, "TS_URL"),
        ({"TS_AUTHKEY": ""}, "missing"),
        ({"TS_URL": ""}, "missing"),
        ({"TS_AUTHKEY": "k" * 128}, "too long"),
        ({"POLL": "2"}, "POLL"),
        ({"WIFI_SSID": ""}, "missing"),
        ({"WIFI_PASS": "p" * 65}, "too long"),
    ],
)
def test_reglages_refuses(ajout, message):
    with pytest.raises(SystemExit, match=message):
        provision.check({**BASE, **ajout})


def test_droits_du_fichier(tmp_path):
    chemin = tmp_path / "board.env"
    chemin.write_text("# note\nA=1\nsans egal\n B = 2 \n")
    chemin.chmod(0o644)
    with pytest.raises(SystemExit, match="chmod 600"):
        provision.read_env(chemin)
    chemin.chmod(0o600)
    assert provision.read_env(chemin) == {"A": "1", "B": "2"}


def test_partage_et_tailscale_ecrivent_leurs_quatre_cles():
    lignes = {r[0]: r[3] for r in provision.nvs_rows(BASE)}
    assert (lignes["hs_ssid"], lignes["hs_pass"], lignes["ts_key"], lignes["ts_url"]) == (
        "iPhone",
        "secret12",
        "tskey-auth-x",
        "http://100.1.2.3:30131",
    )


@pytest.mark.parametrize(
    ("ajout", "message"),
    [
        ({"HOTSPOT_SSID": ""}, "missing"),
        ({"HOTSPOT_PASS": ""}, "missing"),
        ({"HOTSPOT_SSID": "x" * 33}, "too long"),
        ({"HOTSPOT_PASS": "p" * 65}, "too long"),
    ],
)
def test_partage_mal_regle_refuse(ajout, message):
    with pytest.raises(SystemExit, match=message):
        provision.check({**BASE, **ajout})


class _Run:
    """subprocess.run replaced: records the commands, answers like the bridge tool then esptool."""

    def __init__(self, bridge_code=0, bridge_out="/dev/ttyACM4\n"):
        self.commands = []
        self.bridge = (bridge_code, bridge_out)

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        code, out = self.bridge if str(provision.BRIDGE_TOOL) in command else (0, "")
        return provision.subprocess.CompletedProcess(command, code, stdout=out)


@pytest.fixture
def flash(monkeypatch, tmp_path):
    monkeypatch.setattr(provision, "read_env", lambda path: BASE)
    monkeypatch.setattr(provision, "build_image", lambda values, out: None)

    def run(argv, runner):
        monkeypatch.setattr(provision.subprocess, "run", runner)
        monkeypatch.setattr(provision.sys, "argv", ["provision.py", "--env", str(tmp_path / "board.env"), *argv])
        return provision.main()

    return run


def test_flash_asks_the_board_for_its_bridge(flash):
    runner = _Run()
    assert flash(["--flash"], runner) == 0
    assert runner.commands[0][-1] == str(provision.BRIDGE_TOOL)
    assert runner.commands[1][runner.commands[1].index("-p") + 1] == "/dev/ttyACM4"


def test_flash_without_bridge_writes_nothing(flash):
    runner = _Run(bridge_code=1, bridge_out="")
    assert flash(["--flash"], runner) == 1
    assert len(runner.commands) == 1


def test_flash_on_a_given_port(flash):
    runner = _Run()
    assert flash(["--flash", "--port", "/dev/ttyACM7"], runner) == 0
    assert len(runner.commands) == 1 and "/dev/ttyACM7" in runner.commands[0]


def test_without_flash_only_prints(flash, capsys):
    runner = _Run()
    assert flash([], runner) == 0
    assert runner.commands == []
    assert "-p <port> write-flash" in capsys.readouterr().out
