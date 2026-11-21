"""Laptop ↔ NAS sync: what is copied, what never is, and failures."""

import hashlib
import http.client
import json
import os
import shutil
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest
from tripdata import LAPTOP_TOKEN, TRAJET, capture, ingest_server, publish

from dcipher import cli
from dcipher.core import tripstore
from dcipher.core.definitions import load
from dcipher.core.storage import SessionDb
from dcipher.core.tripstore import TripStore
from dcipher.server import ingest
from dcipher.sync import commands as sync_commands
from dcipher.sync import nas as nas_client
from dcipher.sync import sync
from dcipher.sync.nas import FileInfo
from dcipher.sync.sync import BOTH, PULL, PUSH, SyncConfig, make_plan, run_sync

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"
NOW = 1_800_000_000.0
ANCIEN = NOW - 86_400
A = "20270101T100000Z"
B = "20270102T100000Z"


TOKEN = LAPTOP_TOKEN


@pytest.fixture
def nas(tmp_path):
    store = TripStore(tmp_path / "nas", load(REELLES))
    with ingest_server(store) as server:
        yield store, SyncConfig(f"http://127.0.0.1:{server.server_address[1]}", TOKEN), server


@pytest.fixture
def laptop(tmp_path):
    dossier = tmp_path / "laptop"
    dossier.mkdir()
    return dossier


def session(dossier, nom=A, *, finie=True, quand=ANCIEN, contenu="brut\n"):
    """A session as `record` leaves it, dated `quand`."""
    (dossier / f"{nom}.log").write_text(contenu)
    db = SessionDb(dossier / f"{nom}.sqlite", load(REELLES), iface="can0", mode="poll", raw_file=None, tool_version="t")
    if finie:
        db.close(ended_utc="2027-01-01T10:10:00+00:00")
    else:
        db.commit()
        db._db.close()
    for fichier in dossier.glob(f"{nom}.*"):
        os.utime(fichier, (quand, quand))


def noms(dossier):
    """Session files only: reading a WAL database creates its -wal/-shm next to it."""
    return sorted(p.name for p in dossier.iterdir() if tripstore.SESSION_FILE.fullmatch(p.name))


def appel(server, method, path, body=b"", *, token=TOKEN, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request(method, path, body=body, headers={"Authorization": f"Bearer {token}", **(headers or {})})
    reponse = conn.getresponse()
    contenu = reponse.read()
    conn.close()
    return reponse.status, contenu


def depot(nom, corps, mtime=1):
    return f"/api/session-file/{nom}?sha256={hashlib.sha256(corps).hexdigest()}&mtime_ns={mtime}"


def test_un_trajet_du_laptop_arrive_intact_sur_le_nas(nas, laptop):
    store, config, _ = nas
    session(laptop)
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.ok and rapport.pushed == 2 and rapport.pulled == 0
    assert noms(store.sessions) == [f"{A}.log", f"{A}.sqlite"]
    for nom in noms(store.sessions):
        assert (store.sessions / nom).read_bytes() == (laptop / nom).read_bytes()
        assert (store.sessions / nom).stat().st_mtime_ns == (laptop / nom).stat().st_mtime_ns
    assert not list(store.sessions.glob(".*"))  # no temporary file left behind


def test_rien_a_refaire_au_second_passage(nas, laptop):
    _, config, _ = nas
    session(laptop)
    run_sync(config, laptop, now=NOW)
    rapport = run_sync(config, laptop, now=NOW)
    assert (rapport.pushed, rapport.pulled) == (0, 0)


def test_un_trajet_de_la_carte_arrive_sur_le_laptop(nas, laptop):
    store, config, _ = nas
    (session_id,), _ = publish(store, capture(TRAJET), now=NOW)
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.ok and rapport.pulled == 3
    base = laptop / session_id
    assert base.with_suffix(".bin").read_bytes() == (store.sessions / f"{session_id}.bin").read_bytes()
    assert (
        base.with_suffix(".sqlite").stat().st_mtime_ns
        == (store.sessions / base.with_suffix(".sqlite").name).stat().st_mtime_ns
    )
    with sqlite3.connect(base.with_suffix(".sqlite")) as db:
        assert db.execute("SELECT count(*) FROM sample").fetchone()[0] > 0
    db.close()


def test_les_deux_sens_d_un_coup(nas, laptop):
    store, config, _ = nas
    session(laptop, A)
    session(store.sessions, B)
    rapport = run_sync(config, laptop, BOTH, now=NOW)
    assert (rapport.pushed, rapport.pulled) == (2, 2)
    assert noms(store.sessions) == noms(laptop)


def test_un_seul_sens(nas, laptop):
    store, config, _ = nas
    session(laptop, A)
    session(store.sessions, B)
    assert run_sync(config, laptop, PUSH, now=NOW).pulled == 0
    assert not (laptop / f"{B}.log").exists() and (store.sessions / f"{A}.log").exists()
    (store.sessions / f"{A}.log").unlink()
    (store.sessions / f"{A}.sqlite").unlink()
    assert run_sync(config, laptop, PULL, now=NOW).pushed == 0
    assert (laptop / f"{B}.log").exists() and not (store.sessions / f"{A}.log").exists()


def test_session_en_cours_ni_envoyee_ni_ecrasee(nas, laptop):
    store, config, _ = nas
    session(laptop, finie=False, quand=NOW - 5)
    (store.sessions / f"{A}.log").write_text("autre chose")  # a same-name file must not overwrite what is being written
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.pushed == 0 and rapport.pulled == 0 and rapport.busy == 2
    assert (laptop / f"{A}.log").read_text() == "brut\n"
    assert (store.sessions / f"{A}.log").read_text() == "autre chose"


def test_session_coupee_net_envoyee_une_fois_inactive_journal_vide(nas, laptop):
    store, config, _ = nas
    session(laptop, finie=False)
    ecrivain = sqlite3.connect(laptop / f"{A}.sqlite")  # database left open: the journal contains the end of the trip
    ecrivain.execute("INSERT INTO sample VALUES (1.0, 'rpm', 900.0)")
    ecrivain.commit()
    wal = laptop / f"{A}.sqlite-wal"
    assert wal.stat().st_size > 0
    os.utime(wal, (ANCIEN, ANCIEN))
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.pushed == 2 and wal.stat().st_size == 0
    ecrivain.close()
    with sqlite3.connect(store.sessions / f"{A}.sqlite") as copie:
        assert copie.execute("SELECT count(*) FROM sample").fetchone()[0] == 1


def test_les_journaux_sqlite_ne_partent_jamais(nas, laptop):
    store, config, _ = nas
    session(laptop)
    (laptop / f"{A}.sqlite-wal").write_bytes(b"")
    (laptop / f"{A}.sqlite-shm").write_bytes(b"x" * 32)
    (laptop / "notes.txt").write_text("sans rapport")
    run_sync(config, laptop, now=NOW)
    assert noms(store.sessions) == [f"{A}.log", f"{A}.sqlite"]


def test_brut_seul_et_base_illisible(nas, laptop):
    store, config, _ = nas
    (laptop / f"{A}.log").write_text("récent")
    os.utime(laptop / f"{A}.log", (NOW - 1, NOW - 1))
    (laptop / f"{B}.log").write_text("ancien")
    os.utime(laptop / f"{B}.log", (ANCIEN, ANCIEN))
    (laptop / "20270103T100000Z.sqlite").write_bytes(b"pas une base")
    os.utime(laptop / "20270103T100000Z.sqlite", (ANCIEN, ANCIEN))
    (laptop / "20270104T100000Z.dids.json").write_text("{}")
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.pushed == 3 and rapport.busy == 1
    assert not (store.sessions / f"{A}.log").exists()


def test_journal_impossible_a_vider_la_session_reste_sur_place(nas, laptop):
    store, config, _ = nas
    (laptop / f"{A}.sqlite").write_bytes(b"pas une base, assez long pour etre lu comme telle" * 40)
    (laptop / f"{A}.sqlite-wal").write_bytes(b"journal")
    for fichier in laptop.iterdir():
        os.utime(fichier, (ANCIEN, ANCIEN))
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.pushed == 0 and rapport.busy == 1
    assert noms(store.sessions) == []


def test_fichier_different_signale_sans_rien_toucher(nas, laptop, capsys):
    store, config, _ = nas
    session(laptop)
    (store.sessions / f"{A}.log").write_text("une autre version, plus longue")
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.conflicts == [f"{A}.log"] and not rapport.ok
    assert (laptop / f"{A}.log").read_text() == "brut\n"
    assert "conflict" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("ici", "la_bas", "attendu"),
    [(2_000, 1_000, "push"), (1_000, 2_000, "pull"), (1_000, 1_000, None)],
)
def test_redecodage_le_plus_recent_gagne_meme_a_taille_egale(ici, la_bas, attendu):
    nom = f"{A}.redecode.sqlite"
    plan = make_plan({nom: FileInfo(10, ici * 10**9)}, {nom: FileInfo(10, la_bas * 10**9)}, set())
    assert plan.push == ([nom] if attendu == "push" else [])
    assert plan.pull == ([nom] if attendu == "pull" else [])


def test_redecodage_remplace_de_bout_en_bout(nas, laptop):
    store, config, _ = nas
    nom = f"{A}.redecode.sqlite"
    session(laptop)
    shutil.copy(laptop / f"{A}.sqlite", laptop / nom)
    os.utime(laptop / nom, (ANCIEN, ANCIEN))
    run_sync(config, laptop, now=NOW)
    (store.sessions / nom).write_bytes((laptop / nom).read_bytes() + b"\0" * 4096)
    os.utime(store.sessions / nom, (ANCIEN + 100, ANCIEN + 100))
    (laptop / f"{nom}-shm").write_bytes(b"perime")
    assert run_sync(config, laptop, now=NOW).pulled == 1
    assert (laptop / nom).stat().st_size == (store.sessions / nom).stat().st_size
    assert not (laptop / f"{nom}-shm").exists()
    os.utime(laptop / nom, (ANCIEN + 200, ANCIEN + 200))
    assert run_sync(config, laptop, now=NOW).pushed == 1
    assert (store.sessions / nom).stat().st_mtime == ANCIEN + 200


def test_ordre_la_base_apres_le_brut():
    local = {f"{A}.{k}": FileInfo(1, 1) for k in ("redecode.sqlite", "sqlite", "dids.json", "log", "bin")}
    assert [n.split(".", 1)[1] for n in make_plan(local, {}, set()).push] == [
        "bin",
        "log",
        "dids.json",
        "sqlite",
        "redecode.sqlite",
    ]


def test_essai_a_blanc_ne_touche_a_rien(nas, laptop, capsys):
    store, config, _ = nas
    session(laptop, A, finie=False)
    session(store.sessions, B)
    ecrivain = sqlite3.connect(laptop / f"{A}.sqlite")
    ecrivain.execute("INSERT INTO sample VALUES (1.0, 'rpm', 900.0)")
    ecrivain.commit()
    wal = laptop / f"{A}.sqlite-wal"
    taille = wal.stat().st_size
    os.utime(wal, (ANCIEN, ANCIEN))
    rapport = run_sync(config, laptop, dry_run=True, now=NOW)
    assert (rapport.pushed, rapport.pulled) == (2, 2) and "would push" in capsys.readouterr().out
    assert noms(store.sessions) == [f"{B}.log", f"{B}.sqlite"] and wal.stat().st_size == taille
    ecrivain.close()


def test_verrou_deux_synchros_ne_se_croisent_pas(nas, laptop):
    _, config, _ = nas
    with sync._exclusive(laptop), pytest.raises(sync.SyncBusy):
        run_sync(config, laptop, now=NOW)


# ------------------------------------------------------------- failures ----


def test_nas_injoignable(laptop):
    with pytest.raises(nas_client.Unreachable):
        run_sync(SyncConfig("http://127.0.0.1:9", TOKEN), laptop, now=NOW)


def test_jeton_refuse(nas, laptop):
    _, config, _ = nas
    with pytest.raises(nas_client.SyncError, match="401"):
        run_sync(SyncConfig(config.url, "mauvais"), laptop, now=NOW)


def test_inventaire_illisible(nas, laptop, monkeypatch):
    store, config, _ = nas
    monkeypatch.setattr(store, "list_files", lambda: [{"name": "x"}])
    with pytest.raises(nas_client.SyncError, match="invalid inventory"):
        run_sync(config, laptop, now=NOW)


def test_coupure_pendant_un_transfert(nas, laptop, monkeypatch):
    _, config, _ = nas
    session(laptop)

    def coupe(*_):
        raise ConnectionResetError("coupé")

    monkeypatch.setattr(nas_client.Nas, "upload", coupe)
    with pytest.raises(nas_client.Unreachable, match="coupé"):
        run_sync(config, laptop, now=NOW)


def test_coupure_pendant_un_telechargement_rien_ne_traine(nas, laptop, monkeypatch):
    store, config, _ = nas
    publish(store, capture(TRAJET), now=NOW)
    vrai = http.client.HTTPResponse.read

    def coupe(self, *args):
        if self.getheader("X-Content-SHA256"):
            raise ConnectionResetError("coupé")
        return vrai(self, *args)

    monkeypatch.setattr(http.client.HTTPResponse, "read", coupe)
    with pytest.raises(nas_client.Unreachable, match="coupé"):
        run_sync(config, laptop, PULL, now=NOW)
    assert list(laptop.iterdir()) == [laptop / ".sync.lock"]


def test_refus_d_un_fichier_n_arrete_pas_les_autres(nas, laptop, monkeypatch):
    store, config, _ = nas
    session(laptop)
    reel = store.receive_file

    def refuse_le_brut(nom, *args):
        return tripstore.CONFLICT if nom.endswith(".log") else reel(nom, *args)

    monkeypatch.setattr(store, "receive_file", refuse_le_brut)
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.pushed == 1 and rapport.errors == [f"{A}.log: HTTP 409"] and not rapport.ok


def test_telechargement_corrompu_rien_n_apparait(nas, laptop, monkeypatch):
    store, config, _ = nas
    session(store.sessions)
    faux = hashlib.file_digest
    monkeypatch.setattr(
        tripstore.hashlib,
        "file_digest",
        lambda fh, algo: type("D", (), {"hexdigest": lambda self: "0" * 64})() if algo == "sha256" else faux(fh, algo),
    )
    rapport = run_sync(config, laptop, PULL, now=NOW)
    assert rapport.pulled == 0 and "checksum mismatch" in rapport.errors[0]
    assert noms(laptop) == []


def test_telechargement_refuse(nas, laptop):
    _, config, _ = nas
    assert nas_client.Nas(config.url, config.token).download(laptop / f"{A}.log") == "HTTP 404"
    assert noms(laptop) == []


# ------------------------------------------------ trip completed by the NAS ----


def trajet_tire(nas, laptop):
    """A board trip published by the NAS, already pulled by the laptop."""
    store, config, _ = nas
    (session_id,), _ = publish(store, capture(TRAJET), now=NOW)
    assert run_sync(config, laptop, now=NOW).pulled == 3
    return session_id


def complete_sur_le_nas(store, session_id, reecrits=()):
    """The NAS republishes the longer trip: `.bin`, `.log` extended (start changed for `reecrits`), database rebuilt."""
    for kind in ("bin", "log"):
        fichier = store.sessions / f"{session_id}.{kind}"
        contenu = fichier.read_bytes()
        if kind in reecrits:
            contenu = bytes([contenu[0] ^ 1]) + contenu[1:]
        fichier.write_bytes(contenu + b"la suite du trajet")
    base = store.sessions / f"{session_id}.sqlite"
    taille = base.stat().st_size
    with closing(sqlite3.connect(base)) as db:
        db.executemany("INSERT INTO sample (ts, signal, value) VALUES (?, 1, 0)", [(t,) for t in range(5000)])
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert base.stat().st_size > taille


def contenus(dossier, session_id):
    return {kind: (dossier / f"{session_id}.{kind}").read_bytes() for kind in ("bin", "log", "sqlite")}


def test_trajet_complete_par_le_nas_repris_en_entier(nas, laptop, capsys):
    store, config, _ = nas
    session_id = trajet_tire(nas, laptop)
    (laptop / f"{session_id}.sqlite-shm").write_bytes(b"perime")
    complete_sur_le_nas(store, session_id)
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.ok and rapport.pulled == 3
    assert contenus(laptop, session_id) == contenus(store.sessions, session_id)
    assert not (laptop / f"{session_id}.sqlite-shm").exists()
    assert f"take {session_id}" in capsys.readouterr().out
    assert run_sync(config, laptop, now=NOW).pulled == 0


def test_trajet_reecrit_sur_le_nas_reste_en_conflit(nas, laptop, monkeypatch):
    store, config, _ = nas
    session_id = trajet_tire(nas, laptop)
    avant = contenus(laptop, session_id)
    complete_sur_le_nas(store, session_id, reecrits=("bin",))
    monkeypatch.setattr(nas_client.Nas, "fetch", lambda *_: pytest.fail("rien ne doit être téléchargé"))
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.conflicts == [f"{session_id}.{kind}" for kind in ("bin", "log", "sqlite")]
    assert rapport.pulled == 0 and contenus(laptop, session_id) == avant


def test_trajet_redate_sur_le_nas_repris_en_entier(nas, laptop, capsys):
    """Same frames, `.log` re-dated by the NAS (time anchor arrived after the first publication): taken back."""
    store, config, _ = nas
    session_id = trajet_tire(nas, laptop)
    complete_sur_le_nas(store, session_id, reecrits=("log",))
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.ok and rapport.pulled == 3 and rapport.conflicts == []
    assert contenus(laptop, session_id) == contenus(store.sessions, session_id)
    assert f"take {session_id}" in capsys.readouterr().out


def test_trajet_complete_coupe_en_route_rien_de_remplace(nas, laptop, monkeypatch):
    store, config, _ = nas
    session_id = trajet_tire(nas, laptop)
    avant = contenus(laptop, session_id)
    complete_sur_le_nas(store, session_id)
    vrai = nas_client.Nas.fetch

    def fetch(self, target):
        return (None, "HTTP 500") if target.suffix == ".log" else vrai(self, target)

    monkeypatch.setattr(nas_client.Nas, "fetch", fetch)
    rapport = run_sync(config, laptop, now=NOW)
    assert rapport.errors == [f"{session_id}.log: HTTP 500"] and rapport.pulled == 0
    assert contenus(laptop, session_id) == avant
    assert [p.name for p in laptop.iterdir() if p.name.endswith(".tmp")] == []
    monkeypatch.undo()
    assert run_sync(config, laptop, now=NOW).pulled == 3
    assert contenus(laptop, session_id) == contenus(store.sessions, session_id)


def test_trajet_complete_essai_a_blanc_et_envoi_seul(nas, laptop, capsys):
    store, config, _ = nas
    session_id = trajet_tire(nas, laptop)
    avant = contenus(laptop, session_id)
    complete_sur_le_nas(store, session_id)
    rapport = run_sync(config, laptop, dry_run=True, now=NOW)
    assert rapport.ok and rapport.pulled == 3 and f"would take {session_id}" in capsys.readouterr().out
    rapport = run_sync(config, laptop, PUSH, now=NOW)
    assert rapport.ok and (rapport.pushed, rapport.pulled) == (0, 0)
    assert contenus(laptop, session_id) == avant


def tailles(**fichiers):
    return {f"{A}.{kind.replace('_', '.')}": FileInfo(taille, 1) for kind, taille in fichiers.items()}


@pytest.mark.parametrize(
    ("ici", "la_bas", "occupe", "complete"),
    [
        (tailles(bin=10, log=5, sqlite=3), tailles(bin=20, log=8, sqlite=4), set(), True),
        (tailles(bin=10, log=5, sqlite=3), tailles(bin=10, log=8, sqlite=4), set(), True),  # .bin already taken back
        (tailles(bin=10, sqlite=3), tailles(bin=20, sqlite=3), set(), True),  # same-size database: taken back too
        (tailles(bin=20, log=5), tailles(bin=10, log=8), set(), False),  # longer here
        (tailles(bin=10, log=8), tailles(bin=20, log=5), set(), False),
        (tailles(bin=10, log=5, sqlite=3), tailles(bin=10, log=5, sqlite=4), set(), False),  # database only
        (tailles(log=5, sqlite=3), tailles(log=8, sqlite=4), set(), False),  # laptop session, without .bin
        (tailles(bin=10, dids_json=1), tailles(bin=20, dids_json=2), set(), False),
        (tailles(bin=10, log=5), tailles(bin=20, log=8, sqlite=4), {f"{A}.sqlite"}, False),  # in progress here
    ],
)
def test_plan_trajet_complete_par_le_nas(ici, la_bas, occupe, complete):
    plan = make_plan(ici, la_bas, occupe)
    attendus = [n for n in (f"{A}.bin", f"{A}.log", f"{A}.sqlite") if n in ici and n in la_bas]
    assert plan.completed == ({A: attendus} if complete else {})
    assert bool(plan.conflicts) != complete


def test_prolongement_verifie_par_le_nas(nas):
    store, _, server = nas
    (store.sessions / f"{A}.log").write_bytes(b"abcdef")

    def tete(debut, nom=f"{A}.log", token=TOKEN):
        requete = f"prefix_size={len(debut)}&prefix_sha256={hashlib.sha256(debut).hexdigest()}"
        return appel(server, "HEAD", f"/api/session-file/{nom}?{requete}", token=token)

    assert tete(b"abc") == (200, b"")
    assert tete(b"abcdef")[0] == tete(b"")[0] == 200
    assert tete(b"abd")[0] == tete(b"abcdefg")[0] == 409
    assert tete(b"abc", nom=f"{B}.log")[0] == 404
    assert tete(b"abc", nom="pas-une-session.txt")[0] == 400
    assert tete(b"abc", token="faux")[0] == 401
    assert appel(server, "HEAD", "/api/sessions")[0] == 405  # exists, but not for HEAD
    zeros = "0" * 64
    for requete in (f"prefix_size=x&prefix_sha256={zeros}", f"prefix_size=-1&prefix_sha256={zeros}", "prefix_size=1"):
        assert appel(server, "HEAD", f"/api/session-file/{A}.log?{requete}")[0] == 400


# ---------------------------------------------------------- NAS side ----


def test_envoi_coupe_rien_de_garde(nas, monkeypatch):
    store, _, server = nas
    fini = threading.Event()
    reel = store.receive_file

    def puis_signale(*args):
        try:
            return reel(*args)
        finally:
            fini.set()

    monkeypatch.setattr(store, "receive_file", puis_signale)
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("PUT", depot(f"{A}.log", b"abcd"))
    conn.putheader("Authorization", f"Bearer {TOKEN}")
    conn.putheader("Content-Length", "100")
    conn.endheaders()
    conn.send(b"ab")
    conn.close()
    assert fini.wait(3)
    assert list(store.sessions.iterdir()) == []
    assert appel(server, "GET", "/api/health")[0] == 200


def test_empreinte_fausse(nas):
    store, _, server = nas
    assert appel(server, "PUT", depot(f"{A}.log", b"abcd"), b"abce")[0] == 422
    assert list(store.sessions.iterdir()) == []


def test_immuable_meme_contenu_accepte_autre_contenu_refuse(nas):
    store, _, server = nas
    assert json.loads(appel(server, "PUT", depot(f"{A}.log", b"abcd"), b"abcd")[1])["outcome"] == "stored"
    assert json.loads(appel(server, "PUT", depot(f"{A}.log", b"abcd"), b"abcd")[1])["outcome"] == "same"
    assert appel(server, "PUT", depot(f"{A}.log", b"zzzz"), b"zzzz")[0] == 409
    assert (store.sessions / f"{A}.log").read_bytes() == b"abcd"


@pytest.mark.parametrize(
    "nom",
    [f"{A}.sqlite-wal", f"{A}.sqlite-shm", "device.json", f"{A}.log.tmp", "..%2F..%2Fetc", "20270101.log"],
)
def test_noms_refuses(nas, nom):
    _, _, server = nas
    assert appel(server, "PUT", depot(nom, b"x"), b"x")[0] == 400
    assert appel(server, "GET", f"/api/session-file/{nom}")[0] == 400


def test_chemin_hors_du_dossier_introuvable(nas):
    _, _, server = nas
    assert appel(server, "GET", "/api/session-file/../status/device.json")[0] == 404
    assert appel(server, "PUT", "/api/session-file/../x", b"x")[0] == 404


@pytest.mark.parametrize(
    "requete",
    [
        f"/api/session-file/{A}.log",
        f"/api/session-file/{A}.log?sha256=abc&mtime_ns=1",
        f"/api/session-file/{A}.log?sha256={'a' * 64}&mtime_ns=x",
        f"/api/session-file/{A}.log?sha256={'a' * 64}&mtime_ns=-1",
    ],
)
def test_parametres_invalides(nas, requete):
    _, _, server = nas
    assert appel(server, "PUT", requete, b"x")[0] == 400


def test_taille_refusee(nas, monkeypatch):
    _, _, server = nas
    monkeypatch.setattr(ingest, "MAX_SESSION_FILE_BYTES", 2)
    assert appel(server, "PUT", depot(f"{A}.log", b"abcd"), b"abcd")[0] == 413


def test_jeton_exige_partout_sauf_sante(nas):
    store, _, server = nas
    (store.sessions / f"{A}.log").write_text("secret")
    assert appel(server, "GET", "/api/sessions", token="faux")[0] == 401
    assert appel(server, "GET", f"/api/session-file/{A}.log", token="faux")[0] == 401
    assert appel(server, "PUT", depot(f"{B}.log", b"x"), b"x", token="faux")[0] == 401
    assert appel(server, "GET", "/api/health", token="faux")[0] == 200
    assert not (store.sessions / f"{B}.log").exists()


def test_inventaire_limite_aux_fichiers_de_session(nas):
    store, _, server = nas
    (store.sessions / f"{A}.log").write_text("abc")
    (store.sessions / f"{A}.sqlite-wal").write_text("x")
    (store.sessions / f".{A}.log.tmp").write_text("x")
    (store.sessions / f"{B}.log").mkdir()
    fichiers = json.loads(appel(server, "GET", "/api/sessions")[1])["files"]
    assert [(f["name"], f["size"]) for f in fichiers] == [(f"{A}.log", 3)]


def test_client_parti_pendant_l_envoi(nas, monkeypatch):
    store, _, server = nas
    (store.sessions / f"{A}.log").write_text("abc")

    def coupe(*_):
        raise BrokenPipeError

    monkeypatch.setattr(ingest.shutil, "copyfileobj", coupe)
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request("GET", f"/api/session-file/{A}.log", headers={"Authorization": f"Bearer {TOKEN}"})
    assert conn.getresponse().status == 200
    conn.close()
    assert appel(server, "GET", "/api/health")[0] == 200


# ------------------------------------------------- settings and command ----


def env(tmp_path, texte, droits=0o600):
    chemin = tmp_path / "board.env"
    chemin.write_text(texte)
    chemin.chmod(droits)
    return chemin


def test_reglages(tmp_path):
    chemin = env(tmp_path, f"# note\nINGEST_URL=http://lan:1\nSYNC_URL=http://ts:2/\nSYNC_TOKEN={TOKEN}\n")
    assert sync.load_sync_config(chemin) == SyncConfig("http://ts:2", TOKEN)
    chemin = env(tmp_path, f"INGEST_URL=http://lan:1\nSYNC_TOKEN={TOKEN}\n")
    assert sync.load_sync_config(chemin).url == "http://lan:1"


@pytest.mark.parametrize(
    ("texte", "droits", "message"),
    [
        ("SYNC_TOKEN=x\n", 0o600, "required"),
        ("SYNC_URL=ftp://x\nSYNC_TOKEN=x\n", 0o600, "required"),
        ("SYNC_URL=http://x\n", 0o600, "required"),
        ("SYNC_URL=http://x\nINGEST_TOKEN=x\n", 0o600, "SYNC_TOKEN"),  # the board's token is not enough
        ("SYNC_URL=http://x\nSYNC_TOKEN=x\n", 0o644, "chmod 600"),
    ],
)
def test_reglages_refuses(tmp_path, texte, droits, message):
    with pytest.raises(nas_client.SyncError, match=message):
        sync.load_sync_config(env(tmp_path, texte, droits))


def test_reglages_absents(tmp_path):
    with pytest.raises(nas_client.SyncError, match="not found"):
        sync.load_sync_config(tmp_path / "absent")


def test_commande_codes_de_sortie(nas, laptop, tmp_path, capsys, monkeypatch):
    store, config, _ = nas
    chemin = env(tmp_path, f"SYNC_URL={config.url}\nSYNC_TOKEN={TOKEN}\n")
    args = ["--out", str(laptop), "--env", str(chemin)]
    session(laptop)
    assert cli.main(["sync", "--dry-run", *args]) == 0
    assert noms(store.sessions) == []
    assert cli.main(["push", *args]) == 0
    assert "2 pushed" in capsys.readouterr().out and len(noms(store.sessions)) == 2
    session(store.sessions, B)
    assert cli.main(["pull", *args]) == 0
    assert "2 pulled" in capsys.readouterr().out
    (store.sessions / f"{A}.log").write_text("autre taille que l'original")
    assert cli.main(["sync", *args]) == sync_commands.EXIT_SYNC_INCOMPLETE
    with sync._exclusive(laptop):
        assert cli.main(["sync", *args]) == 0
    assert "already running" in capsys.readouterr().out
    hors_ligne = env(tmp_path, f"SYNC_URL=http://127.0.0.1:9\nSYNC_TOKEN={TOKEN}\n")
    assert cli.main(["sync", "--out", str(laptop), "--env", str(hors_ligne)]) == sync_commands.EXIT_SYNC_OFFLINE
    assert "unreachable" in capsys.readouterr().err
    assert cli.main(["sync", "--out", str(laptop), "--env", str(tmp_path / "absent")]) == 2
