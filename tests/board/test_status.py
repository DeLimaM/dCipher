"""Board status on the dashboard, and absolute time of a trip."""

import http.client
import json
import math
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from dashdata import SessionStore, make_server
from tripdata import (
    NOW,
    TRAJET,
    TripStore,
    bus_store,
    call,
    capture,
    event,
    frame,
    ingest_server,
    publish,
    trip_bytes,
    trip_start,
)

from dcipher import cli
from dcipher.composition.dashboard_app import STATIC_DIR, DashboardApp
from dcipher.domain.board import next_wake_up
from dcipher.domain.board.board_status import BoardStatus
from dcipher.domain.board.status_block import StatusBlock
from dcipher.domain.board.upload_run import UploadRun
from dcipher.domain.dating.clock_calibration import ClockCalibration
from dcipher.domain.trip.trip_event import MIN_ANCHOR_MS
from dcipher.infrastructure.board.device_status_file import DeviceStatusFile
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile
from dcipher.infrastructure.tripformat.trip_parser import TripParser
from dcipher.web.dashboard.board.board_presenter import BoardPresenter
from dcipher.web.dashboard.board.delay_text import DelayText

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"
RECU = datetime.fromtimestamp(NOW, UTC).isoformat()
HEURE_MS = 1_790_000_000_000


def etat(**champs):
    return {"received": RECU, **champs}


def presente(statut, maintenant, envoi=None):
    """The page of a status as the board sent it, None for a board that never sent any."""
    recu = None if statut is None else BoardStatus(StatusBlock(statut))
    return BoardPresenter().present(recu, envoi, maintenant)


def archive(**champs):
    return {"state": "ready", "store": "sd", "sd": "ready", "card_mb": 30436, "unsent": 0, **champs}


def faits(resume):
    return {f["label"]: f for f in resume["facts"]}


def repere(delai, unix_ms):
    return event(delai, 5, unix_ms.to_bytes(8, "little"))


# ------------------------------------------------------- status summary ----


def test_memoire_interne():
    resume = faits(presente(etat(heap={"internal_free": 81920, "internal_min": 52000}), NOW))
    assert resume["RAM free"] == {"group": "Board", "label": "RAM free", "value": "80 KiB"}
    assert resume["RAM free, lowest"]["value"] == "50 KiB" and "Allocations refused" not in resume
    refus = faits(presente(etat(heap={"internal_free": 40960, "internal_min": 404, "refused": 3}), NOW))
    assert refus["RAM free, lowest"]["value"] == "0 KiB"
    assert refus["Allocations refused"]["value"] == "3" and refus["Allocations refused"]["alert"] is True
    assert "RAM free" not in faits(presente(etat(), NOW))
    assert "RAM free" not in faits(presente(etat(heap="x"), NOW))


def test_charge_du_processeur():
    cpu = {
        "capture": {"seconds": 300, "load_permille": [123, 31], "peak_permille": [456, 88], "frames_per_s": 1180},
        "link": {"seconds": 60, "load_permille": [400, 50], "peak_permille": [905, 120]},
    }
    charge = faits(presente(etat(cpu=cpu), NOW))
    assert charge["CPU capture, mean"] == {"group": "Board", "label": "CPU capture, mean", "value": "12 / 3 %"}
    assert charge["CPU capture, peak"]["value"] == "46 / 9 %" and "tip" not in charge["CPU capture, peak"]
    # the explanation once, under the last CPU line
    assert charge["CPU link, peak"]["tip"] == "CPU: core 0 / core 1; peak: busiest second"
    assert charge["CPU link, mean"]["value"] == "40 / 5 %" and charge["CPU link, peak"]["value"] == "90 / 12 %"
    seul = faits(presente(etat(cpu={"link": {"load_permille": [1000, "x"], "peak_permille": [True, 0]}}), NOW))
    assert seul["CPU link, mean"]["value"] == seul["CPU link, peak"]["value"] == "–" and "CPU capture, mean" not in seul
    for sans in ({}, "x", None):
        assert not any(k.startswith("CPU") for k in faits(presente(etat(cpu=sans), NOW)))


def test_jamais_de_contact():
    assert presente(None, NOW) == {
        "state": "never",
        "label": "Board: no contact yet",
        "age": "",
        "facts": [],
    }


def test_tout_est_envoye():
    resume = presente(
        etat(
            archive=archive(),
            archive_uploads_ok=2,
            captures=3,
            frames=120000,
            rssi=-41,
            mode="listen",
            firmware="auto-20-wican",
            defs="2026-11-11.1",
            plan={"etag": "0123456789abcdef", "source": "nas"},
            poll={"requests": 40, "answers": 38, "timeouts": 2},
        ),
        NOW + 720,
    )
    assert (resume["state"], resume["label"], resume["age"]) == ("ok", "Board: all sent", "12 min ago")
    valeurs = {k: f["value"] for k, f in faits(resume).items()}
    assert valeurs["Storage"] == "SD card" and valeurs["Card size"] == "29.7 GB"
    assert valeurs["Waiting for the NAS"] == "0.0 MB" and valeurs["Wi-Fi signal"] == "-41 dBm"
    assert valeurs["Uploads"] == "2" and valeurs["Uploads failed"] == "0"
    assert valeurs["Captures"] == "3" and valeurs["Frames"] == "120,000"
    assert valeurs["Poll list"] == "2026-11-11.1 (NAS)" and valeurs["Poll answers"] == "38 / 40"
    assert valeurs["Poll timeouts"] == "2" and "Polls paused" not in valeurs and "Polls not sent" not in valeurs
    assert valeurs["Version"] == "auto-20-wican" and valeurs["Last error"] == "none"
    assert not any(f.get("alert") for f in resume["facts"])
    # what only happens on a fault: requests that had answered put on pause, requests the CAN driver refused
    fautes = faits(presente(etat(poll={"requests": 40, "answers": 30, "timeouts": 10, "unsent": 4, "pauses": 6}), NOW))
    assert (fautes["Polls paused"]["value"], fautes["Polls not sent"]["value"]) == ("6", "4")


def test_lignes_rangees_par_section_dans_l_ordre_d_affichage():
    """Each line names its section; a section's lines follow each other, sections in the order of the details."""
    resume = presente(
        etat(archive=archive(), phase="idle", heap={"internal_free": 1024, "internal_min": 0}, ota={"last": "current"}),
        NOW,
    )
    groupes = [f["group"] for f in resume["facts"]]
    assert list(dict.fromkeys(groupes)) == ["Link", "Archive", "Bus", "Board", "Firmware"]
    assert groupes == sorted(groupes, key=["Link", "Archive", "Bus", "Board", "Firmware"].index)


def test_liste_d_interrogation_de_secours():
    resume = presente(etat(defs="2026-11-11.1", plan={"source": "firmware"}), NOW)
    assert faits(resume)["Poll list"] == {"group": "Firmware", "label": "Poll list", "value": "2026-11-11.1 (firmware)"}
    assert faits(presente(etat(), NOW))["Poll list"]["value"] == "–"


def test_reglages_du_nas():
    def valeur(config):
        return faits(presente(etat(config=config), NOW)).get("Settings", {}).get("value")

    assert valeur({"applied": "", "stored": ""}) == "provisioning only"
    assert valeur({"applied": "", "stored": "aaaa"}) == "provisioning only, aaaa at next restart"
    assert valeur({"applied": "aaaa", "stored": "aaaa"}) == "aaaa (NAS)"
    assert valeur({"applied": "aaaa", "stored": "bbbb"}) == "aaaa (NAS), bbbb at next restart"
    assert valeur(None) is None  # older firmware: no line


def test_donnees_en_attente():
    resume = presente(etat(archive=archive(unsent=2560)), NOW)
    assert resume["state"] == "waiting" and resume["label"] == "Board: 10.0 MB waiting"
    assert faits(resume)["Waiting for the NAS"]["value"] == "10.0 MB"


def test_envoi_en_cours():
    resume = presente(
        etat(state="uploading", upload_done=256, upload_total=2560, archive=archive(unsent=2304)), NOW + 5
    )
    assert resume["state"] == "uploading" and resume["label"] == "Board: uploading 1.0 of 10.0 MB"
    assert presente(etat(state="uploading"), NOW)["label"] == "Board: uploading"


@pytest.mark.parametrize(
    ("envoi", "texte"),
    [
        (UploadRun(NOW - 878, NOW, 24464, 32958, "box"), "95.6 MB in 15 min, 128.7 MB left (box)"),
        (UploadRun(NOW - 30, NOW, 256, 0, ""), "1.0 MB in under 1 min, all sent"),
    ],
)
def test_dernier_envoi(envoi, texte):
    ligne = faits(presente(etat(), NOW + 500, envoi))["Last upload"]
    assert ligne == {
        "group": "Archive",
        "label": "Last upload",
        "value": "{at:day}",
        "tip": texte,
        "times": {"at": NOW},
    }


def test_dernier_envoi_inconnu_ou_en_cours():
    assert "Last upload" not in faits(presente(etat(), NOW))
    envoi = UploadRun(NOW - 60, NOW, 1, 1, "box")
    assert faits(presente(etat(state="uploading"), NOW + 5, envoi))["Last upload"]["value"] == "in progress"


def test_envoi_coupe_ne_reste_pas_affiche_en_cours():
    resume = presente(etat(state="uploading", upload_done=0, upload_total=2, archive=archive(unsent=2)), NOW + 500)
    assert resume["state"] == "waiting"
    assert presente(etat(state="uploading", received="pas une date"), NOW)["state"] == "ok"


@pytest.mark.parametrize(
    ("champs", "texte", "libelle"),
    [
        ({"archive": archive(write_errors=2)}, "archive write errors", "Write errors"),
        ({"archive": archive(overwritten=2)}, "unsent data overwritten", "Overwritten before upload"),
        ({"archive_lost": 2}, "records lost", "Records lost"),
        ({"bus_off": 2}, "CAN bus-off", "Bus-off events"),
        ({"rx_dropped": 2}, "frames dropped", "Dropped frames"),
    ],
)
def test_alertes(champs, texte, libelle):
    champs.setdefault("archive", archive(unsent=4))
    champs["archive"]["unsent"] = 4
    resume = presente(etat(**champs), NOW)
    assert resume["state"] == "alert" and resume["label"] == f"Board: {texte}"
    assert [f["label"] for f in resume["facts"] if f.get("alert")] == [libelle]


def test_ancienne_erreur_sans_consequence_n_alerte_pas():
    """The board keeps its last error ("Wi-Fi unreachable") even once the upload succeeds."""
    resume = presente(etat(last_error="Wi-Fi injoignable"), NOW)
    assert resume["state"] == "ok"
    assert faits(resume)["Last error"]["value"] == "Wi-Fi injoignable"


def test_archive_en_memoire_interne():
    resume = faits(presente(etat(archive=archive(store="flash", sd="absent", card_mb=0)), NOW))
    assert resume["Storage"] == {
        "group": "Archive",
        "label": "Storage",
        "value": "internal flash (SD card absent)",
        "alert": False,
    }
    assert "Card size" not in resume
    sans_lecteur = presente(etat(archive=archive(store="flash", sd="none")), NOW)
    assert faits(sans_lecteur)["Storage"]["value"] == "internal flash"


def test_archive_en_panne_ou_pas_encore_prete():
    panne = presente(etat(archive=archive(state="failed", store="none", sd="failed", write_errors=3)), NOW)
    assert (panne["state"], panne["label"]) == ("alert", "Board: archive failed")
    assert faits(panne)["Storage"]["value"] == "none (SD card failed), failed" and faits(panne)["Storage"]["alert"]
    demarrage = presente(etat(archive={"state": "starting", "store": "none", "sd": "idle"}), NOW)
    assert demarrage["state"] == "ok" and faits(demarrage)["Storage"]["value"] == "none (SD card idle), starting"
    inconnue = presente(etat(archive={"store": "tape"}), NOW)
    assert faits(inconnue)["Storage"]["value"] == "tape"
    assert "Storage" not in faits(presente(etat(archive="x"), NOW))


@pytest.mark.parametrize(
    ("champs", "valeur", "panne"),
    [
        ({"reset": "sleep"}, "wake-up, battery voltage", False),
        ({"reset": "sleep_bus"}, "wake-up, CAN bus", False),
        ({"reset": "sleep_scheduled"}, "wake-up, scheduled", False),
        ({"reset": "poweron"}, "power on", False),
        ({"reset": "settings"}, "restart to apply the NAS settings", False),
        ({"reset": "host_left"}, "restart after the computer left the bridge", False),
        ({"reset": "update"}, "restart on a firmware update", False),
        ({"reset": "brownout"}, "supply voltage drop (brownout)", True),
        ({"reset": "panic", "crash": {"reason": "LoadProhibited"}}, "crash: LoadProhibited", True),
        ({"reset": "task_wdt", "crash": {"reason": ""}}, "crash (task watchdog)", True),
        ({"reset": "sdio", "crash": "x"}, "sdio", False),
    ],
)
def test_raison_du_dernier_redemarrage(champs, valeur, panne):
    fait = faits(presente(etat(**champs), NOW))["Last restart"]
    assert (fait["value"], fait["alert"]) == (valeur, panne)


# ------------------------------------------------- next scheduled wake-up ----

SIX_H = 6 * 3600
TRIPSLEEP = Path(__file__).resolve().parents[2] / "firmware/components/tripcore/include/tripsleep.h"


def reveil(now=NOW, **champs):
    return faits(presente(etat(**champs), now)).get("Next wake-up")


def sans_contact(now=NOW, **champs):
    return faits(presente(etat(**champs), now)).get("Wake-ups without contact")


def test_constantes_de_la_veille_suivent_le_firmware():
    texte = TRIPSLEEP.read_text(encoding="utf-8")

    def ms(nom):
        expr = re.search(rf"#define {nom} (.+?)(?:/\*|$)", texte, re.M).group(1)
        return math.prod(int(n) for n in re.findall(r"\d+", expr))  # "300000u", "(6u * 3600u * 1000u)"

    assert ms("TS_SCHEDULED_MS") == next_wake_up.SCHEDULED_SECONDS * 1000
    assert ms("TS_SLEEP_DELAY_MS") == next_wake_up.SLEEP_DELAY_SECONDS * 1000
    assert ms("TS_HOLD_MAX_MS") == next_wake_up.HOLD_MAX_SECONDS * 1000
    assert ms("TS_SCHEDULED_MIN_MV") == next_wake_up.SCHEDULED_MIN_MV


def test_reveil_apres_un_reveil_programme():
    fait = reveil(phase="scheduled", sleep={"wake_mv": 12600})
    assert fait == {
        "group": "Link",
        "label": "Next wake-up",
        "value": "{at} (in 6 h 00 min)",
        "times": {"at": NOW + SIX_H},
    }
    assert reveil(NOW + SIX_H - 420, phase="scheduled")["value"] == "{at} (in 7 min)"
    assert sans_contact(phase="scheduled") is None


def test_reveil_apres_un_trajet():
    fait = reveil(NOW + 3600, phase="idle", sleep={"wake_mv": 11900})
    assert fait["value"] == "{at} – {until} (in 5 h 00 min)"
    assert fait["times"] == {"at": NOW + SIX_H, "until": NOW + SIX_H + 300}


def test_reveil_avec_des_donnees_en_attente():
    for phase in ("scheduled", "send_failed"):
        fait = reveil(phase=phase, archive=archive(unsent=40))
        assert fait["times"] == {"at": NOW + SIX_H, "until": NOW + SIX_H + 900}


def test_reveil_attendu_sans_contact():
    pendant = reveil(NOW + SIX_H + 300, phase="scheduled")
    assert pendant["value"] == "{at} (due now)" and sans_contact(NOW + SIX_H + 300, phase="scheduled") is None
    un = reveil(NOW + SIX_H + 601, phase="scheduled")
    assert un["times"] == {"at": NOW + 2 * SIX_H, "until": NOW + 2 * SIX_H + 300}
    assert un["value"] == "{at} – {until} (in 5 h 49 min)"
    assert sans_contact(NOW + SIX_H + 601, phase="scheduled") == {
        "group": "Link",
        "label": "Wake-ups without contact",
        "value": "1",
        "tip": "a trip, a known Wi-Fi out of reach, battery below 12.2 V or the battery guard",
    }
    limite = reveil(NOW + 2 * SIX_H + 900, phase="idle")  # the second one may still come until + 20 min
    assert limite["times"] == {"at": NOW + 2 * SIX_H, "until": NOW + 2 * SIX_H + 600}
    assert limite["value"] == "{at} – {until} (due now)"
    deux = reveil(NOW + 2 * SIX_H + 1500, phase="idle")
    assert deux["times"] == {"at": NOW + 3 * SIX_H, "until": NOW + 3 * SIX_H + 900}
    assert sans_contact(NOW + 2 * SIX_H + 1500, phase="idle")["value"] == "2"


def test_reveil_batterie_basse():
    def batterie(mv):
        return faits(presente(etat(phase="scheduled", sleep={"wake_mv": mv}), NOW)).get("Battery at wake-up")

    assert batterie(12300) == {
        "group": "Link",
        "label": "Battery at wake-up",
        "value": "12.3 V",
        "tip": "no scheduled wake-up below 12.2 V",
    }
    assert batterie(12400) is None and batterie("x") is None


@pytest.mark.parametrize(
    ("phase", "valeur"),
    [
        ("capture", "6 h after the trip"),
        ("bridge", "none, computer on the USB"),
        ("updating", "after the update restart"),
    ],
)
def test_pas_de_reveil_a_compter(phase, valeur):
    assert reveil(phase=phase) == {"group": "Link", "label": "Next wake-up", "value": valeur}


def test_pas_de_reveil_sans_phase_ni_date():
    assert reveil() is None
    assert reveil(phase="") is None
    assert faits(presente({"phase": "idle"}, NOW)).get("Next wake-up") is None
    assert faits(presente({"phase": "idle", "received": "hier"}, NOW)).get("Next wake-up") is None


def test_delai_en_mots():
    assert [DelayText.ahead(s) for s in (-5, 59, 60, 3599, 3600, 7500)] == [
        "due now",
        "due now",
        "in 1 min",
        "in 59 min",
        "in 1 h 00 min",
        "in 2 h 05 min",
    ]


def test_pile_d_appels_du_plantage():
    crash = {"reason": "abort() was called", "backtrace": ["0x42012345", "0x40380001"]}
    resume = faits(presente(etat(reset="panic", crash=crash), NOW))
    assert resume["Crash backtrace"]["value"] == "0x42012345 0x40380001"
    assert "Crash backtrace" not in faits(presente(etat(reset="panic", crash={"backtrace": []}), NOW))
    sans = faits(presente(etat(reset=3), NOW))
    assert sans["Last restart"]["value"] == "–" and "Crash backtrace" not in sans


@pytest.mark.parametrize(
    ("ota", "valeur", "alerte"),
    [
        ({"pending": False, "rejected": "", "last": "current"}, "current", False),
        ({"pending": True, "rejected": "", "last": "not checked"}, "not checked, this image not confirmed yet", False),
        (
            {"pending": False, "rejected": "auto-28-wican", "last": "rejected"},
            "rejected, auto-28-wican rolled back",
            True,
        ),
        (
            {"pending": False, "offered": True, "rejected": "", "last": "install"},
            "install, new image waiting, sleep held",
            False,
        ),
        ({"rejected": 3, "offered": "yes"}, "–", False),
    ],
)
def test_mise_a_jour_du_firmware(ota, valeur, alerte):
    fait = faits(presente(etat(ota=ota), NOW))["Update"]
    assert (fait["value"], fait["alert"]) == (valeur, alerte)


def test_firmware_sans_mise_a_jour_a_distance():
    assert "Update" not in faits(presente(etat(), NOW))


def test_champs_absents_ou_faux():
    resume = presente({"archive": {"unsent": "x"}, "rssi": "y", "captures": True, "received": 12}, NOW)
    assert resume["state"] == "ok" and resume["age"] == "unknown"
    assert faits(resume)["Wi-Fi signal"]["value"] == "–" and faits(resume)["Captures"]["value"] == "0"


@pytest.mark.parametrize(
    ("secondes", "texte"),
    [
        (None, "unknown"),
        (5, "just now"),
        (60, "1 min ago"),
        (3599, "59 min ago"),
        (7200, "2 h ago"),
        (172800, "2 d ago"),
    ],
)
def test_anciennete(secondes, texte):
    assert DelayText.ago(secondes) == texte


def test_date_dans_le_futur():
    assert presente(etat(), NOW - 100)["age"] == "just now"


@pytest.mark.parametrize("contenu", ["pas du json", "[1, 2]"])
def test_fichier_illisible(tmp_path, contenu):
    chemin = tmp_path / "device.json"
    chemin.write_text(contenu)
    assert DeviceStatusFile(chemin).read() is None


def test_fichier_absent(tmp_path):
    assert DeviceStatusFile(tmp_path / "absent").read() is None


# ------------------------------------------------------- dashboard ----


def demande(server, chemin):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request("GET", chemin)
    reponse = conn.getresponse()
    corps = reponse.read()
    conn.close()
    return reponse.status, corps


@pytest.fixture
def lancer(tmp_path):
    serveurs = []

    def demarrer(statut):
        server = make_server(
            SessionStore(tmp_path, DefinitionsFile(REELLES).read()), "127.0.0.1", 0, board_status=statut
        )
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        serveurs.append(server)
        return server

    yield demarrer
    for server in serveurs:
        server.shutdown()
        server.server_close()


def test_route_seulement_si_configuree(lancer, tmp_path):
    assert demande(lancer(None), "/api/board")[0] == 404
    chemin = tmp_path / "device.json"
    server = lancer(chemin)
    assert json.loads(demande(server, "/api/board")[1])["state"] == "never"
    chemin.write_text(json.dumps({"received": datetime.now(UTC).isoformat(), "archive": {"unsent": 2}}))
    resume = json.loads(demande(server, "/api/board")[1])
    assert resume["state"] == "waiting" and resume["age"] == "just now"
    assert "Last upload" not in faits(resume)
    ligne = {"received": RECU, "boot": 1, "state": "uploading", "upload_done": 0, "unsent": 256}
    (tmp_path / "heap.jsonl").write_text(json.dumps(ligne) + "\n")
    resume = json.loads(demande(server, "/api/board")[1])
    assert faits(resume)["Last upload"]["tip"] == "0.0 MB in under 1 min, 1.0 MB left"


def test_interface_chargee(lancer):
    server = lancer(None)
    assert '<script src="/board.js"></script>' in demande(server, "/")[1].decode()
    statut, corps = demande(server, "/board.js")
    assert statut == 200 and corps == (STATIC_DIR / "board.js").read_bytes()
    assert b"innerHTML" not in corps  # the content comes from the network


def test_option_de_la_commande(monkeypatch, tmp_path):
    vu = {}

    class FauxServeur:
        server_address = ("127.0.0.1", 8765)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    def fabrique(app, *_):
        vu.update(board_status=app._board_status)
        return FauxServeur()

    monkeypatch.setattr(DashboardApp, "server", fabrique)
    assert cli.main(["dash", "--out", str(tmp_path), "--board-status", str(tmp_path / "d.json")]) == 0
    assert vu["board_status"] == tmp_path / "d.json"


# --------------------------------------------------- absolute time ----


def test_repere_donne_l_heure_du_debut():
    trip = TripParser.parse(
        trip_bytes(frame(0, 0x354, b"\x01\x02") + repere(5000, HEURE_MS) + frame(1000, 0x354, b"\x03\x04"))
    )
    assert trip.anchored_start == (HEURE_MS - 5000) / 1000


def test_repere_prime_sur_le_redemarrage():
    trip = TripParser.parse(trip_bytes(repere(0, HEURE_MS) + TRAJET, boot=1))
    assert trip_start(trip, 99, 1000, NOW)[:2] == (HEURE_MS / 1000, False)


def test_le_premier_repere_valable_est_retenu():
    corps = (
        event(0, 5, b"\x01") + repere(0, MIN_ANCHOR_MS - 1) + repere(100, HEURE_MS) + repere(100, HEURE_MS + 999_000)
    )
    assert TripParser.parse(trip_bytes(corps)).anchored_start == (HEURE_MS - 100) / 1000


def test_sans_repere_valable():
    assert TripParser.parse(trip_bytes(TRAJET)).anchored_start is None
    assert TripParser.parse(trip_bytes(repere(0, 5))).anchored_start is None


def test_repere_dans_le_futur_ignore():
    futur = int((NOW + 86_400) * 1000)
    trip = TripParser.parse(trip_bytes(repere(0, futur) + TRAJET, boot=8))
    assert trip_start(trip, 8, 61000, NOW)[1] is False and trip_start(trip, 8, 61000, NOW)[0] < NOW
    assert trip_start(trip, 9, 61000, NOW)[1] is True


def test_repere_absent_des_evenements_de_la_session(tmp_path):
    magasin = bus_store(tmp_path)
    (session_id,), _ = publish(magasin, capture(repere(0, HEURE_MS) + TRAJET, boot=1), boot=2, uptime_ms=1000)
    assert session_id == datetime.fromtimestamp(HEURE_MS / 1000, UTC).strftime("%Y%m%dT%H%M%SZ")
    lecteur = SessionStore(magasin.sessions, DefinitionsFile(REELLES).read())
    comptes = lecteur.session_events(lecteur.find(session_id))["counts"]
    assert "time_anchor" not in comptes and "time_approx" not in comptes and comptes["rx_overrun"] == 1


def test_sante_donne_l_heure(tmp_path):
    with ingest_server(bus_store(tmp_path)) as server:
        code, reponse = call(server, "GET", "/api/health", token="sans importance")
    assert code == 200 and reponse["ok"] is True
    assert abs(reponse["now_ms"] / 1000 - time.time()) < 5


def test_module_documente_les_champs_de_l_envoi():
    assert "upload_total" in BoardStatus.__doc__ and "unsent" in BoardStatus.__doc__


# ------------------------------------------- vehicle minute counter ----

COMPTEUR = 5_484_112  # value from a real 350 frame: C753AE5014989485
OFFSET = 1_465_097_376.7
QUAND = OFFSET + COMPTEUR * 60


def trame_350(delai=0, minutes=COMPTEUR):
    return frame(delai, 0x350, b"\xc7" + minutes.to_bytes(3, "big") + bytes.fromhex("14989485"))


def test_releve_du_compteur_sur_une_vraie_trame():
    trip = TripParser.parse(
        trip_bytes(frame(0, 0x354, b"\x01\x02") + frame(5000, 0x350, bytes.fromhex("C753AE5014989485")))
    )
    assert trip.clock_reading == (5000, COMPTEUR)
    assert TripParser.parse(trip_bytes(frame(0, 0x350, b"\x01\x02"))).clock_reading is None  # frame too short
    assert TripParser.parse(trip_bytes(TRAJET)).clock_reading is None


def test_date_tiree_du_compteur_apres_redemarrage():
    trip = TripParser.parse(trip_bytes(frame(0, 0x354, b"\x01\x02") + trame_350(30_000), boot=1))
    resultat = trip_start(trip, 99, 1000, QUAND + 86_400, OFFSET)
    assert resultat == (QUAND - 30, False, "vehicle_clock")


def test_ordre_des_sources():
    corps = repere(0, int(QUAND * 1000)) + trame_350() + TRAJET
    assert trip_start(TripParser.parse(trip_bytes(corps, boot=1)), 99, 1000, QUAND + 9, OFFSET).source == "anchor"
    corps = trame_350() + TRAJET
    assert trip_start(TripParser.parse(trip_bytes(corps, boot=7)), 7, 61000, QUAND + 9, OFFSET).source == "same_boot"
    assert trip_start(TripParser.parse(trip_bytes(corps, boot=1)), 99, 1, QUAND + 9, OFFSET).source == "vehicle_clock"
    assert trip_start(TripParser.parse(trip_bytes(corps, boot=1)), 99, 1, QUAND + 9, None).source == "reception"


@pytest.mark.parametrize("ecart", [3 * 365 * 86_400.0, -86_400.0])
def test_compteur_invraisemblable_ignore(ecart):
    """Counter reset, or stale calibration: "approximate time" is better than a wrong date."""
    trip = TripParser.parse(trip_bytes(trame_350() + TRAJET, boot=1))
    assert trip_start(trip, 99, 1, QUAND + ecart, OFFSET)[1:] == (True, "reception")


@pytest.fixture
def magasin(tmp_path):
    return TripStore(tmp_path, DefinitionsFile(REELLES).read())


def envoie(magasin, corps, boot, now, premier=1):
    """A capture sent at the next boot of the board (99), without the time: (published ids, next sector)."""
    return publish(
        magasin, capture(corps, boot=boot, session=premier), premier, session=premier, boot=99, uptime_ms=1, now=now
    )


def test_trajet_hors_wifi_date_par_le_compteur(magasin, tmp_path):
    magasin.clock.save(ClockCalibration(OFFSET))
    (session_id,), _ = envoie(magasin, trame_350(0) + TRAJET, 1, QUAND + 3600)
    assert session_id == datetime.fromtimestamp(QUAND, UTC).strftime("%Y%m%dT%H%M%SZ")
    lecteur = SessionStore(magasin.sessions, DefinitionsFile(REELLES).read())
    comptes = lecteur.session_events(lecteur.find(session_id))["counts"]
    assert comptes["time_vehicle_clock"] == 1 and "time_approx" not in comptes


def test_deux_trajets_hors_wifi_gardent_leur_ordre(magasin):
    magasin.clock.save(ClockCalibration(OFFSET))
    (ancien,), suivant = envoie(magasin, trame_350(0, COMPTEUR) + TRAJET, 1, QUAND + 7200)
    (recent,), _ = envoie(magasin, trame_350(0, COMPTEUR + 40) + TRAJET, 2, QUAND + 7200, suivant)
    assert ancien < recent


def test_calage_par_un_trajet_bien_date(magasin):
    assert magasin.clock_offset() == pytest.approx(OFFSET)  # starting value, drawn from the captures
    heure = int((QUAND + 17) * 1000)
    envoie(magasin, repere(0, heure) + trame_350(0) + TRAJET, 1, QUAND + 3600)
    assert magasin.clock_offset() == pytest.approx(OFFSET + 17)


def test_un_vieux_trajet_ne_recule_pas_le_calage(magasin):
    _, suivant = envoie(magasin, repere(0, int(QUAND * 1000)) + trame_350(0) + TRAJET, 1, QUAND + 9)
    ancien = COMPTEUR - 1000
    corps = repere(0, int((OFFSET + ancien * 60 + 30) * 1000)) + trame_350(0, ancien) + TRAJET
    envoie(magasin, corps, 2, QUAND + 9, suivant)
    assert magasin.clock_offset() == pytest.approx(OFFSET)


def test_compteur_remis_a_zero_recale_quand_meme(magasin):
    _, suivant = envoie(magasin, repere(0, int(QUAND * 1000)) + trame_350(0) + TRAJET, 1, QUAND + 9)
    envoie(magasin, repere(0, int(QUAND * 1000)) + trame_350(0, 50) + TRAJET, 2, QUAND + 9, suivant)
    assert magasin.clock_offset() == pytest.approx(QUAND - 50 * 60)


def test_sans_compteur_rien_a_caler(magasin):
    envoie(magasin, repere(0, int(QUAND * 1000)) + TRAJET, 1, QUAND + 9)
    assert not (magasin.status / "clock.json").exists()


@pytest.mark.parametrize("contenu", ["pas du json", "{}", '{"offset_s": "x"}'])
def test_calage_illisible(magasin, contenu):
    (magasin.status / "clock.json").write_text(contenu)
    assert magasin.clock_offset() == pytest.approx(OFFSET)
    assert magasin.clock.read().minutes == 0


def test_totalisateur_et_compteur_decodes_sur_une_vraie_capture():
    defs = DefinitionsFile(REELLES).read()
    odometre = next(b for b in defs.broadcast_for(0x5D7) if b.name == "odometer")
    minutes = next(b for b in defs.broadcast_for(0x350) if b.name == "vehicle_minutes")
    octets = dict(zip("ABCDEFGH", bytes.fromhex("00000BA6BE800000"), strict=True))
    assert odometre.formula(octets) == pytest.approx(122173.20)
    octets = dict(zip("ABCDEFGH", bytes.fromhex("C753AE5014989485"), strict=True))
    assert minutes.formula(octets) == COMPTEUR


def test_un_etat_inconnu_ne_change_pas_le_resume():
    assert presente(etat(state="live"), NOW + 5)["state"] == "ok"


def test_phase_of_the_state_machine_shown_when_sent():
    phase = faits(presente(etat(phase="scheduled"), NOW))["Phase"]
    assert phase == {"group": "Bus", "label": "Phase", "value": "scheduled"}
    assert "Phase" not in faits(presente(etat(), NOW))  # a status without phase
    assert "Phase" not in faits(presente(etat(phase=3), NOW))
