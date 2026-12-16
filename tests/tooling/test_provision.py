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
    """subprocess.run replaced: records the commands, answers like ssh, the bridge tool, then esptool."""

    def __init__(self, bridge_code=0, bridge_out="/dev/ttyACM4\n", ssh_code=0):
        self.commands = []
        self.bridge = (bridge_code, bridge_out)
        self.ssh_code = ssh_code
        self.image = None

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        if command[0] == "ssh":
            text = "".join(f"{key}={value}\n" for key, value in BASE.items())
            return provision.subprocess.CompletedProcess(command, self.ssh_code, stdout=text)
        if str(provision.BRIDGE_TOOL) in command:
            return provision.subprocess.CompletedProcess(command, self.bridge[0], stdout=self.bridge[1])
        self.image = Path(command[-1])
        assert self.image.read_text() == "maison"
        return provision.subprocess.CompletedProcess(command, 0, stdout="")


@pytest.fixture
def flash(monkeypatch):
    monkeypatch.setattr(provision, "build_image", lambda values, out: out.write_text(values["WIFI_SSID"]))

    def run(argv, runner):
        monkeypatch.setattr(provision.subprocess, "run", runner)
        monkeypatch.setattr(provision.sys, "argv", ["provision.py", *argv])
        return provision.main()

    return run


def test_flash_reads_the_nas_then_asks_the_board_for_its_bridge(flash):
    runner = _Run()
    assert flash(["--flash"], runner) == 0
    ssh, bridge, esptool = runner.commands
    assert ssh[-2:] == ["cat", "/mnt/apps/dCipher/keys/board.env"]
    assert bridge[-1] == str(provision.BRIDGE_TOOL)
    assert esptool[esptool.index("-p") + 1] == "/dev/ttyACM4"


def test_flash_leaves_no_secret_on_the_laptop(flash):
    runner = _Run()
    assert flash(["--flash"], runner) == 0
    assert runner.image is not None and not runner.image.exists()


def test_nas_out_of_reach_writes_nothing(flash):
    runner = _Run(ssh_code=255)
    with pytest.raises(SystemExit, match="not read on nas"):
        flash(["--flash"], runner)
    assert len(runner.commands) == 1


def test_flash_without_bridge_writes_nothing(flash):
    runner = _Run(bridge_code=1, bridge_out="")
    assert flash(["--flash"], runner) == 1
    assert len(runner.commands) == 2


def test_flash_on_a_given_port(flash):
    runner = _Run()
    assert flash(["--flash", "--port", "/dev/ttyACM7"], runner) == 0
    assert len(runner.commands) == 2 and "/dev/ttyACM7" in runner.commands[1]


def test_local_file_instead_of_the_nas(flash, tmp_path, capsys):
    env = tmp_path / "board.env"
    env.write_text("".join(f"{key}={value}\n" for key, value in {**BASE, "POLL": "1"}.items()))
    env.chmod(0o600)
    runner = _Run()
    assert flash(["--env", str(env)], runner) == 0
    assert runner.commands == []
    assert capsys.readouterr().out == "settings valid: polling\n"
