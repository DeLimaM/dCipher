"""banc/pont.sh : écoute seule par défaut, mode WiCAN, sans toucher au système.

Les commandes système sont remplacées par des bouchons qui notent leurs arguments.
"""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

PONT = Path(__file__).resolve().parents[2] / "banc" / "pont.sh"
BASH = shutil.which("bash")
BOUCHONS = ("modprobe", "slcand", "ip", "pkill")


def _bouchon(dossier: Path, nom: str, journal: Path, suite: str = "") -> None:
    chemin = dossier / nom
    chemin.write_text(f'#!/bin/sh\necho "{nom} $*" >> "{journal}"\n{suite}\n')
    chemin.chmod(chemin.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def banc(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    journal = tmp_path / "journal"
    journal.touch()
    for nom in BOUCHONS:
        _bouchon(bin_dir, nom, journal)
    lien = tmp_path / "netcan0"
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "PONT_LIEN": str(lien)}

    def lancer(*args, path=None):
        env_appel = {**env, "PATH": path} if path else env
        resultat = subprocess.run(
            [BASH, str(PONT), *args], check=False, env=env_appel, capture_output=True, text=True, timeout=20
        )
        return resultat, journal.read_text().splitlines()

    return lancer, bin_dir, journal, lien


def _socat_ok(bin_dir, journal, lien):
    _bouchon(bin_dir, "socat", journal, f'touch "{lien}"')


def test_usb_ecoute_seule_par_defaut(banc):
    lancer, *_ = banc
    resultat, appels = lancer("up")
    assert resultat.returncode == 0
    assert "slcand -l -c -s6 /dev/ttyACM0 can0" in appels
    assert "listen-only" in resultat.stdout


def test_usb_normal_explicite(banc):
    lancer, *_ = banc
    resultat, appels = lancer("up", "--normal", "/dev/ttyACM1")
    assert "slcand -o -c -s6 /dev/ttyACM1 can0" in appels
    assert "NORMAL" in resultat.stdout


def test_wican_ecoute_seule_adresse_par_defaut(banc):
    lancer, bin_dir, journal, lien = banc
    _socat_ok(bin_dir, journal, lien)
    resultat, appels = lancer("up", "--wican")
    assert resultat.returncode == 0
    assert f"socat tcp:192.168.80.1:35000,connect-timeout=5 pty,link={lien},raw,echo=0" in appels
    assert f"slcand -l -c -s6 {lien} can0" in appels


def test_wican_adresse_et_normal(banc):
    lancer, bin_dir, journal, lien = banc
    _socat_ok(bin_dir, journal, lien)
    _, appels = lancer("up", "--wican=10.0.0.5:3333", "--normal")
    assert any(a.startswith("socat tcp:10.0.0.5:3333,") for a in appels)
    assert f"slcand -o -c -s6 {lien} can0" in appels


def test_wican_injoignable_ne_lance_pas_slcand(banc):
    lancer, bin_dir, journal, _ = banc
    _bouchon(bin_dir, "socat", journal, "exit 1")
    resultat, appels = lancer("up", "--wican")
    assert resultat.returncode == 1
    assert "unreachable" in resultat.stderr
    assert not any(a.startswith("slcand") for a in appels)


def test_wican_sans_socat_indique_l_installation(banc):
    lancer, bin_dir, _, _ = banc
    resultat, appels = lancer("up", "--wican", path=str(bin_dir))
    assert resultat.returncode == 1
    assert "apt install socat" in resultat.stderr
    assert not any(a.startswith("slcand") for a in appels)


def test_down_coupe_slcand_puis_socat(banc):
    lancer, _, _, lien = banc
    lien.touch()
    resultat, appels = lancer("down")
    assert resultat.returncode == 0
    arrets = [a for a in appels if a.startswith("pkill")]
    assert arrets == ["pkill -f slcand .* can0", f"pkill -f socat .*{lien}"]
    assert not lien.exists()


@pytest.mark.parametrize("arg", ["--wican=192.168.80.1", "--inconnu", "ttyACM0"])
def test_argument_refuse(banc, arg):
    lancer, *_ = banc
    resultat, appels = lancer("up", arg)
    assert resultat.returncode == 2
    assert not any(a.startswith("slcand") for a in appels)


def test_sans_action_affiche_l_aide(banc):
    lancer, *_ = banc
    resultat, _ = lancer()
    assert resultat.returncode == 2
    assert "--wican" in resultat.stdout
