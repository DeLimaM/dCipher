"""banc/enregistrer.sh : ordre des étapes et fermeture, avec des bouchons, sans carte ni bus."""

import os
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "banc" / "enregistrer.sh"
BASH = shutil.which("bash")


def bouchon(dossier: Path, nom: str, journal: Path, suite: str = "") -> Path:
    chemin = dossier / nom
    chemin.write_text(f'#!/bin/sh\necho "{nom} $*" >> "{journal}"\n{suite}\n')
    chemin.chmod(chemin.stat().st_mode | stat.S_IEXEC)
    return chemin


def carte(tty_sys: Path, nom: str, vendeur: str) -> None:
    usb = tty_sys / nom / "usb"
    (usb / "interface").mkdir(parents=True)
    (usb / "idVendor").write_text(vendeur + "\n")
    (tty_sys / nom / "device").symlink_to(usb / "interface")


@pytest.fixture
def banc(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    journal = tmp_path / "journal"
    journal.touch()
    tty_sys = tmp_path / "tty"
    tty_sys.mkdir()
    bouchon(bin_dir, "sudo", journal, '"$@"')
    bouchon(bin_dir, "xdg-open", journal)
    pont = bouchon(bin_dir, "pont", journal)
    logger = bouchon(bin_dir, "logger", journal, 'case "$1" in dash) sleep 30;; esac')
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "ENREG_PONT": str(pont),
        "ENREG_LOGGER": str(logger),
        "ENREG_TTY_SYS": str(tty_sys),
        "ENREG_ESSAIS": "2",
        "ENREG_ATTENTE": "0",
        "ENREG_PORT": "1",  # port fermé : le tableau de bord est lancé
    }

    def lancer(entree="\n\n"):
        resultat = subprocess.run(
            [BASH, str(SCRIPT)], check=False, env=env, input=entree, capture_output=True, text=True, timeout=30
        )
        return resultat, journal.read_text().splitlines()

    lancer.env = env
    return lancer, bin_dir, tty_sys, journal


def test_ordre_des_etapes_et_fermeture(banc):
    lancer, _, tty_sys, _ = banc
    carte(tty_sys, "ttyACM1", "303a")
    resultat, journal = lancer()
    assert resultat.returncode == 0, resultat.stdout
    assert "Board found on /dev/ttyACM1" in resultat.stdout
    assert "ENGINE RUNNING" in resultat.stdout
    pont = [ligne for ligne in journal if ligne.startswith("pont ")]
    assert pont == ["pont down", "pont up --normal /dev/ttyACM1", "pont down"]
    assert "logger record --iface can0 --transmit-on-real-bus --no-uds" in journal
    assert journal.index("pont up --normal /dev/ttyACM1") < journal.index(
        "logger record --iface can0 --transmit-on-real-bus --no-uds"
    )
    assert journal[-1] == "pont down" or "pont down" in journal[-3:]
    assert "logger dash --port 1" in journal


def test_ignore_les_autres_ports_serie(banc):
    lancer, _, tty_sys, _ = banc
    carte(tty_sys, "ttyACM0", "1234")
    carte(tty_sys, "ttyACM1", "303a")
    assert "/dev/ttyACM1" in lancer()[0].stdout


def test_carte_absente_n_emet_rien(banc):
    lancer, _, _, _ = banc
    resultat, journal = lancer()
    assert resultat.returncode == 1
    assert "Board not found" in resultat.stdout and "FAILED" in resultat.stdout
    assert journal == []


def test_pont_impossible_n_enregistre_pas(banc):
    lancer, bin_dir, tty_sys, journal_chemin = banc
    carte(tty_sys, "ttyACM0", "303a")
    bouchon(bin_dir, "pont", journal_chemin, 'case "$1" in up) exit 1;; esac')
    resultat, journal = lancer()
    assert resultat.returncode == 1 and "could not bring up can0" in resultat.stdout
    assert not [ligne for ligne in journal if ligne.startswith("logger record")]


def test_erreur_de_record_ferme_quand_meme_le_pont(banc):
    lancer, bin_dir, tty_sys, journal_chemin = banc
    carte(tty_sys, "ttyACM0", "303a")
    bouchon(bin_dir, "logger", journal_chemin, 'case "$1" in dash) sleep 30;; record) exit 2;; esac')
    resultat, journal = lancer()
    assert resultat.returncode == 2 and "error (2)" in resultat.stdout
    assert [ligne for ligne in journal if ligne.startswith("pont ")][-1] == "pont down"


def test_ctrl_c_arrete_l_enregistrement_et_ferme_le_pont(banc, tmp_path):
    _, bin_dir, tty_sys, journal_chemin = banc
    carte(tty_sys, "ttyACM0", "303a")
    bouchon(
        bin_dir,
        "logger",
        journal_chemin,
        f'case "$1" in dash) sleep 30;; record) touch "{tmp_path}/en_cours"; sleep 30;; esac',
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "ENREG_PONT": str(bin_dir / "pont"),
        "ENREG_LOGGER": str(bin_dir / "logger"),
        "ENREG_TTY_SYS": str(tty_sys),
        "ENREG_PORT": "1",
    }
    processus = subprocess.Popen(
        [BASH, str(SCRIPT)],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    processus.stdin.write("\n")
    processus.stdin.flush()
    fin = time.monotonic() + 15
    while not (tmp_path / "en_cours").exists() and time.monotonic() < fin:
        time.sleep(0.05)
    assert (tmp_path / "en_cours").exists()
    os.killpg(processus.pid, signal.SIGINT)  # comme Ctrl-C : tout le groupe de processus le reçoit
    sortie, _ = processus.communicate("\n", timeout=15)
    assert "Done" in sortie
    pont = [ligne for ligne in journal_chemin.read_text().splitlines() if ligne.startswith("pont ")]
    assert pont[-1] == "pont down" and pont.count("pont down") == 2


def test_synchro_apres_la_fermeture_du_pont(banc):
    lancer, _, tty_sys, _ = banc
    carte(tty_sys, "ttyACM0", "303a")
    resultat, journal = lancer()
    assert resultat.returncode == 0
    assert journal.index("logger sync") > len(journal) - 1 - journal[::-1].index("pont down")


def test_echec_de_la_synchro_ne_change_pas_le_resultat(banc):
    lancer, bin_dir, tty_sys, journal_chemin = banc
    carte(tty_sys, "ttyACM0", "303a")
    bouchon(bin_dir, "logger", journal_chemin, 'case "$1" in dash) sleep 30;; sync) exit 3;; esac')
    resultat, journal = lancer()
    assert resultat.returncode == 0 and "logger sync" in journal
    assert "retried automatically" in resultat.stdout


def test_avec_des_arguments_le_script_passe_la_main_a_dcipher(banc):
    lancer, _, tty_sys, journal_chemin = banc
    carte(tty_sys, "ttyACM0", "303a")
    resultat = subprocess.run(
        [BASH, str(SCRIPT), "push", "--dry-run"], check=False, env=lancer.env, capture_output=True, text=True
    )
    assert resultat.returncode == 0
    assert journal_chemin.read_text().splitlines() == ["logger push --dry-run"]
