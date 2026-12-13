"""Per-trip cache on disk: a restarted dashboard computes nothing, and a stale entry is never used."""

import errno
import json
import os
import sqlite3
from pathlib import Path

import pytest

from dcipher.core.decoder import Sample
from dcipher.core.definitions import load
from dcipher.core.storage import SessionDb
from dcipher.viewer import sessions, tripcache
from dcipher.viewer.sessions import SessionStore
from dcipher.viewer.tripcache import CACHE_DIR, TripCache

DEFS = Path(__file__).resolve().parents[2] / "definitions.yaml"
T0 = 1_794_000_000.0
TRAJET = [
    *[(float(t), "rpm_can", 800.0 + t * 10) for t in range(0, 121)],
    *[(float(t), "speed_can", 0.0 if t < 10 else 40.0 + t % 7) for t in range(0, 121)],
    *[(float(t), "torque_can", 40.0 + t % 13) for t in range(0, 121)],
    *[(float(t), "coolant_can", 60.0 + t / 10) for t in range(0, 121)],
    *[(float(t), "fuel_inj_lh", 3.6) for t in range(0, 121)],
    (0.0, "eco_mode", 1.0),
]


@pytest.fixture
def defs():
    return load(DEFS)


def trajet(path, defs, rows=TRAJET, *, ended=True):
    db = SessionDb(path, defs, iface="can0", mode="poll", raw_file=None, tool_version="t", started_utc=None)
    db.add([Sample(T0 + t, name, value) for t, name, value in rows], [])
    db.commit()
    if ended:
        db.close()
    else:
        db.suspend()
    return path


@pytest.fixture
def racine(tmp_path, defs):
    trajet(tmp_path / "20261107T100000Z.sqlite", defs)
    trajet(tmp_path / "20261108T100000Z.sqlite", defs, [(t, n, v * 1.5) for t, n, v in TRAJET])
    return tmp_path


@pytest.fixture
def lectures(monkeypatch):
    """Trip files read: their measures (`_read_series`) or their description (`open_readonly`)."""
    vues = []
    lire, ouvrir = SessionStore._read_series, sessions.open_readonly
    monkeypatch.setattr(SessionStore, "_read_series", lambda self, info: vues.append(info["file"]) or lire(self, info))
    monkeypatch.setattr(sessions, "open_readonly", lambda path: vues.append(path.name) or ouvrir(path))
    return vues


def calcul(racine, defs):
    store = SessionStore(racine, defs)
    return store, store.overall(store.finished_trips())


def test_apres_redemarrage_rien_n_est_recalcule(racine, defs, lectures):
    premier, attendu = calcul(racine, defs)
    assert lectures and len(premier.finished_trips()) == 2
    lectures.clear()
    store, relu = calcul(racine, defs)
    # Same response body, to the byte.
    assert json.dumps(relu, sort_keys=True) == json.dumps(attendu, sort_keys=True)
    assert store.list_sessions() == premier.list_sessions()
    assert lectures == []


def test_un_fichier_modifie_est_recalcule(racine, defs, lectures):
    calcul(racine, defs)
    chemin = racine / "20261107T100000Z.sqlite"
    with sqlite3.connect(chemin) as db:
        db.execute("INSERT INTO sample VALUES (?, 'rpm_can', 900.0)", (T0 + 121,))
    os.utime(chemin, (T0, T0))  # new date: new stamp
    lectures.clear()
    store, totaux = calcul(racine, defs)
    assert set(lectures) == {chemin.name}
    assert totaux == SessionStore(racine, defs).overall(store.finished_trips())


def test_un_code_modifie_rend_le_cache_perime(racine, defs, lectures, monkeypatch):
    calcul(racine, defs)
    monkeypatch.setattr(tripcache, "code_fingerprint", lambda: "autre-code")
    lectures.clear()
    calcul(racine, defs)
    assert len(set(lectures)) == 2


def test_la_liste_des_signaux_unseen_fait_partie_de_la_cle(racine, defs, lectures):
    calcul(racine, defs)
    lectures.clear()
    SessionStore(racine, None).list_sessions()  # no definitions: no `unseen` signal, other descriptions
    assert sorted(set(lectures)) == ["20261107T100000Z.sqlite", "20261108T100000Z.sqlite"]


def test_une_entree_illisible_est_un_manque(racine, defs, lectures):
    _, attendu = calcul(racine, defs)
    for entree in (racine / CACHE_DIR).iterdir():
        entree.write_text("{tronqué" if "totals" in entree.name else "[]")
    lectures.clear()
    assert calcul(racine, defs)[1] == attendu
    assert lectures


def test_le_journal_brut_arrive_apres_la_mise_en_cache(racine, defs):
    calcul(racine, defs)
    (racine / "20261107T100000Z.log").write_text("")
    info = SessionStore(racine, defs).find("20261107T100000Z")
    assert info["raw_path"] == str(racine / "20261107T100000Z.log") and info["stale_defs"] is False


def test_un_trajet_incomplet_n_est_pas_garde(tmp_path, defs):
    trajet(tmp_path / "20261107T100000Z.sqlite", defs, ended=False)
    store = SessionStore(tmp_path, defs)
    assert store.list_sessions()[0]["incomplete"]
    assert not list((tmp_path / CACHE_DIR).glob("*.info.json"))


def test_dossier_en_lecture_seule(racine, defs, lectures):
    racine.chmod(0o555)
    try:
        store, attendu = calcul(racine, defs)
        assert not store._disk.writable and not (racine / CACHE_DIR).exists()
        assert store.prepare() == 2  # nothing to purge in a folder it cannot write
    finally:
        racine.chmod(0o755)
    assert SessionStore(racine, defs).overall(store.finished_trips()) == attendu


@pytest.mark.parametrize(("code", "toujours"), [(errno.EROFS, False), (errno.ENOSPC, True)])
def test_echec_d_ecriture(tmp_path, monkeypatch, code, toujours):
    cache = TripCache(tmp_path)

    def plein(self, *args, **kwargs):
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(Path, "write_text", plein)
    cache.put("a.sqlite", "info", "k", {"x": 1})
    assert cache.writable is toujours and cache.get("a.sqlite", "info", "k") is None
    assert not [p for p in (tmp_path / CACHE_DIR).iterdir() if p.name.startswith(".")]


def test_prepare_remplit_et_purge(racine, defs, lectures):
    store = SessionStore(racine, defs)
    dossier = racine / CACHE_DIR
    (dossier / "20261101T000000Z.sqlite.totals.json").parent.mkdir(exist_ok=True)
    (dossier / "20261101T000000Z.sqlite.totals.json").write_text("{}")  # trip file deleted since
    (dossier / ".20261107T100000Z.sqlite.info.json.1.2").write_text("")  # left by a crash
    assert store.prepare() == 2
    attendu = [
        f"{jour}.sqlite.{genre}.json"
        for jour in ("20261107T100000Z", "20261108T100000Z")
        for genre in ("info", "totals")
    ]
    assert sorted(p.name for p in dossier.iterdir()) == sorted([*attendu, "all-trips.overall.json"])
    lectures.clear()
    calcul(racine, defs)
    assert lectures == []


def test_un_nouveau_trajet_ne_recalcule_que_lui(racine, defs, lectures):
    _, avant = calcul(racine, defs)
    trajet(racine / "20261109T100000Z.sqlite", defs, [(t, n, v * 0.5) for t, n, v in TRAJET])
    lectures.clear()
    _, apres = calcul(racine, defs)
    assert set(lectures) == {"20261109T100000Z.sqlite"}
    assert apres["totals"]["trips"] == avant["totals"]["trips"] + 1
    # Fused from the per-trip entries: the same as computing everything again.
    (racine / CACHE_DIR / "all-trips.overall.json").unlink()
    for entree in (racine / CACHE_DIR).glob("*.totals.json"):
        entree.unlink()
    assert json.dumps(calcul(racine, defs)[1], sort_keys=True) == json.dumps(apres, sort_keys=True)


def test_un_statut_change_la_cle_du_resume(racine, defs, monkeypatch):
    def statut(resume):
        return next(m["status"] for m in resume["table"] if m["id"] == "rpm")

    assert statut(calcul(racine, defs)[1]) == ""
    monkeypatch.setattr(SessionStore, "statuses", lambda self: {"rpm_can": "refuted"})
    assert statut(calcul(racine, defs)[1]) == "refuted"


def test_cle_d_une_autre_version(tmp_path):
    cache = TripCache(tmp_path)
    cache.put("a.sqlite", "totals", "1-2", [1])
    assert cache.get("a.sqlite", "totals", "1-2") == [1]
    assert cache.get("a.sqlite", "totals", "1-3") is None and cache.get("b.sqlite", "totals", "1-2") is None
    assert TripCache(tmp_path / "absent").purge(set()) == 0


def test_lire_un_trajet_fini_ne_cree_rien_a_cote(racine, defs):
    avant = sorted(p.name for p in racine.iterdir())
    calcul(racine, defs)
    assert sorted(p.name for p in racine.iterdir() if p.name != CACHE_DIR) == avant
    with sessions.open_readonly(racine / "20261107T100000Z.sqlite") as db:
        assert db.execute("PRAGMA temp_store").fetchone() == (2,)  # memory: no temporary file


def test_un_trajet_en_cours_d_ecriture_se_lit_normalement(tmp_path, defs):
    chemin = tmp_path / "20261107T100000Z.sqlite"
    ecrivain = SessionDb(chemin, defs, iface="can0", mode="poll", raw_file=None, tool_version="t", started_utc=None)
    ecrivain.add([Sample(T0 + t, "rpm_can", 900.0) for t in range(5)], [])
    ecrivain.commit()
    assert (tmp_path / "20261107T100000Z.sqlite-wal").stat().st_size > 0
    with sessions.open_readonly(chemin) as db:
        assert db.execute("SELECT COUNT(*) FROM sample").fetchone() == (5,)
    ecrivain.add([Sample(T0 + 5, "rpm_can", 900.0)], [])
    ecrivain.commit()
    with sessions.open_readonly(chemin) as db:
        assert db.execute("SELECT COUNT(*) FROM sample").fetchone() == (6,)
    ecrivain.close()


def test_un_trajet_illisible_n_empeche_pas_les_autres(racine, defs, monkeypatch):
    lire = SessionStore._read_series

    def casse(self, info):
        if info["file"] == "20261107T100000Z.sqlite":
            raise sqlite3.OperationalError("disk I/O error")
        return lire(self, info)

    monkeypatch.setattr(SessionStore, "_read_series", casse)
    with pytest.raises(RuntimeError, match=r"20261107T100000Z.sqlite \(disk I/O error\)"):
        SessionStore(racine, defs).prepare()
    dossier = racine / CACHE_DIR
    assert (dossier / "20261108T100000Z.sqlite.totals.json").exists()
    assert not (dossier / "20261107T100000Z.sqlite.totals.json").exists()
    assert not (dossier / "all-trips.overall.json").exists()
