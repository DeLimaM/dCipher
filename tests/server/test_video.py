"""Vidéo côté NAS : demande, file, cache, dessin, API. ffmpeg est remplacé par un script : aucun GPU n'est sollicité."""

import http.client
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

import cairocffi as cairo
import pytest

from dcipher import cli
from dcipher.core.decoder import Sample
from dcipher.core.definitions import load
from dcipher.core.storage import SessionDb
from dcipher.server import videorender
from dcipher.server.videojobs import (
    MAX_PENDING,
    Job,
    VideoBusy,
    VideoError,
    VideoOptions,
    VideoService,
    frame_count,
    parse_options,
    video_name,
)
from dcipher.server.videorender import (
    Scene,
    ffmpeg_command,
    format_compact,
    make_plan,
    nice_step,
    num,
    render_frame,
    text_width,
    tile_width,
)
from dcipher.viewer.sessions import SessionStore
from dcipher.viewer.webserver import STATIC_DIR, make_server

REELLES = Path(__file__).resolve().parents[2] / "definitions.yaml"
T0 = 1_000_000.0
INFO = {"id": "trajet", "file": "trajet.sqlite", "live": False, "duration_s": 60.0}
DEMANDE = {"start": 0, "end": 60, "speed": 32, "quality": 720, "window": 60, "utc_offset_min": 60}


def options(**champs):
    return parse_options({**DEMANDE, **champs}, INFO)


def attendre(condition, delai=20.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError("délai dépassé")


@pytest.fixture
def defs_path():
    return REELLES


@pytest.fixture
def sessions(tmp_path):
    racine = tmp_path / "sessions"
    racine.mkdir()
    db = SessionDb(
        racine / "trajet.sqlite",
        load(REELLES),
        iface="can0",
        mode="poll",
        raw_file=None,
        tool_version="t",
        started_utc=None,
    )
    lignes = [
        *[(float(t), "speed", 50.0 + t) for t in range(61)],
        *[(float(t), "rpm", 1500.0 + t * 5) for t in range(61)],
        *[(float(t), "pedal_pct", 20.0) for t in range(61)],
        *[(float(t), "load", 30.0) for t in range(61)],
        *[(float(t), "boost_rel_bar", 0.5) for t in range(61)],
        *[(float(t), "boost_sp_rel_bar", 0.6) for t in range(61)],
        *[(float(t), "power_kw", 20.0) for t in range(61)],
        (0.0, "eco_mode", 1.0),
        (0.0, "trip_km", 100.0),
        (0.0, "trip_fuel_l", 5.0),
        (0.0, "trip_l100", 6.0),
    ]
    db.add([Sample(T0 + t, nom, v) for t, nom, v in lignes], [])
    db.commit()
    db.close()
    return racine


def script(dossier, nom, corps):
    chemin = dossier / nom
    chemin.write_text(f"#!/bin/sh\n{corps}\n")
    chemin.chmod(chemin.stat().st_mode | stat.S_IEXEC)
    return str(chemin)


@pytest.fixture
def service_factory(tmp_path, sessions, defs_path):
    crees = []

    def fabriquer(corps='printf ok > "$1"', **kwargs):
        faux = script(tmp_path, "rendu", corps)
        service = VideoService(
            tmp_path / "cache", sessions, defs_path, command=lambda job, part: [faux, str(part)], **kwargs
        )
        crees.append(service)
        return service

    yield fabriquer
    for service in crees:
        service.close()


# ---------------------------------------------------------------- demandes ----


def test_demande_valide():
    o = options(start=10.5, end=40)
    assert (o.start, o.end, o.speed, o.quality, o.window, o.utc_offset_min, o.section) == (
        10.5,
        40.0,
        32,
        720,
        60,
        60,
        True,
    )
    assert options().section is False
    assert options(end=59.7).section is False  # durée arrondie par le navigateur : c'est le trajet entier
    assert options(end=59).section is True


@pytest.mark.parametrize(
    "champs",
    [
        {"speed": 3},
        {"speed": True},
        {"quality": 480},
        {"window": 7},
        {"start": "0"},
        {"start": float("nan")},
        {"start": 50, "end": 40},
        {"start": -1},
        {"end": 500},
        {"utc_offset_min": 5000},
        {"utc_offset_min": "60"},
    ],
)
def test_demande_refusee(champs):
    with pytest.raises(VideoError):
        options(**champs)


def test_trajet_en_direct_refuse():
    with pytest.raises(VideoError, match="recorded"):
        parse_options(DEMANDE, {**INFO, "live": True})


def test_video_trop_grosse_refusee():
    long = {**INFO, "duration_s": 10000.0}
    with pytest.raises(VideoError, match="too large"):
        parse_options({**DEMANDE, "end": 10000, "speed": 1, "quality": 1080}, long)


def test_nombre_d_images_et_nom():
    o = options()
    assert frame_count(o) == 58  # 60 s à ×32, 30 images/s, plus la dernière
    assert video_name(o) == "dcipher_sandero_trajet_x32.mp4"
    assert video_name(options(start=65 - 60, end=59)) == "dcipher_sandero_trajet_0m05-0m59_x32.mp4"
    heure = VideoOptions("t", 3661.0, 3700.0, 2, 720, 60, 0, True)
    assert video_name(heure) == "dcipher_sandero_t_1m01m01-1m01m40_x2.mp4"


# ---------------------------------------------------------- file et cache ----


def test_rendu_puis_cache(service_factory):
    service = service_factory()
    premier = service.submit(INFO, options())
    attendre(lambda: service.status(premier["key"])["state"] == "ready")
    pret = service.status(premier["key"])
    assert pret["size"] == 2 and pret["progress"] == 1.0 and not pret["cached"]
    second = service.submit(INFO, options())
    assert second["key"] == premier["key"] and second["cached"] and second["state"] == "ready"
    assert service.path_of(premier["key"]).read_bytes() == b"ok"


def test_cle_change_avec_les_options_et_la_session(service_factory, sessions):
    service = service_factory()
    base = service.key_of(INFO, options())
    assert base == service.key_of(INFO, options())
    assert base != service.key_of(INFO, options(speed=16))
    (sessions / "trajet.sqlite").touch()
    os.utime(sessions / "trajet.sqlite", (1, 1))
    assert base != service.key_of(INFO, options())


def test_echec_remonte_l_erreur(service_factory):
    service = service_factory('echo "encodeur absent" >&2\nexit 3')
    etat = service.submit(INFO, options())
    attendre(lambda: service.status(etat["key"])["state"] == "failed")
    assert "encodeur absent" in service.status(etat["key"])["error"]
    assert not list(service.cache.glob("*.part"))


def test_code_sans_message_ni_fichier(service_factory):
    service = service_factory("exit 0")
    etat = service.submit(INFO, options())
    attendre(lambda: service.status(etat["key"])["state"] == "failed")
    assert "code 0" in service.status(etat["key"])["error"]


def test_echec_au_lancement(tmp_path, sessions, defs_path):
    service = VideoService(tmp_path / "c", sessions, defs_path, command=lambda job, part: [str(tmp_path / "absent")])
    etat = service.submit(INFO, options())
    attendre(lambda: service.status(etat["key"])["state"] == "failed")
    assert "could not start" in service.status(etat["key"])["error"]
    service.close()


def test_progression(service_factory):
    service = service_factory("echo 29\necho pas-un-nombre\nsleep 30")
    etat = service.submit(INFO, options())
    attendre(lambda: service.status(etat["key"])["progress"] > 0)
    assert service.status(etat["key"])["progress"] == pytest.approx(29 / 58)
    assert service.cancel(etat["key"])


def test_annulation_en_cours_tue_le_rendu(service_factory):
    service = service_factory('printf x > "$1"\necho 1\nsleep 30')
    etat = service.submit(INFO, options())
    attendre(
        lambda: service.status(etat["key"])["state"] == "rendering" and service.status(etat["key"])["progress"] > 0
    )
    debut = time.monotonic()
    assert service.cancel(etat["key"])
    attendre(lambda: service.jobs[etat["key"]].process is None)
    assert time.monotonic() - debut < 10
    assert service.status(etat["key"])["state"] == "cancelled" and not list(service.cache.iterdir())
    assert not service.cancel(etat["key"])  # déjà terminée


def test_annulation_en_file_ne_lance_rien(service_factory, tmp_path):
    service = service_factory("echo 1\nsleep 30")
    premier = service.submit(INFO, options())
    attendre(lambda: service.status(premier["key"])["state"] == "rendering")
    second = service.submit(INFO, options(speed=16))
    assert second["state"] == "queued" and service.submit(INFO, options(speed=16))["key"] == second["key"]
    assert service.cancel(second["key"]) and service.status(second["key"])["state"] == "cancelled"
    assert service.cancel(premier["key"])


def test_file_pleine(service_factory):
    service = service_factory("echo 1\nsleep 30")
    cles = [service.submit(INFO, options(start=i, end=50))["key"] for i in range(MAX_PENDING)]
    with pytest.raises(VideoBusy):
        service.submit(INFO, options(start=20, end=50))
    for cle in cles:
        service.cancel(cle)


def test_inconnue(service_factory):
    service = service_factory()
    assert service.status("0" * 32) is None and not service.cancel("0" * 32)
    assert service.name_of("0" * 32) == f"dcipher_{'0' * 32}.mp4"


def test_expiration_et_taille(service_factory):
    service = service_factory(max_gb=1e-9 * 250, max_days=30)
    maintenant = time.time()
    for nom, age, taille in (("vieux", 31, 10), ("a", 3, 100), ("b", 2, 100), ("c", 1, 100)):
        chemin = service.cache / f"{nom}.mp4"
        chemin.write_bytes(b"x" * taille)
        os.utime(chemin, (maintenant - age * 86400, maintenant - age * 86400))
    service.prune(maintenant)
    assert sorted(p.stem for p in service.cache.glob("*.mp4")) == ["b", "c"]  # 200 octets ≤ 250


def test_rendus_interrompus_retires_au_demarrage(tmp_path, sessions, defs_path):
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "vieux.part").write_text("x")
    service = VideoService(tmp_path / "c", sessions, defs_path)
    assert not list((tmp_path / "c").glob("*.part"))
    service.close()


def test_video_supprimee_oubliee(service_factory):
    service = service_factory()
    etat = service.submit(INFO, options())
    attendre(lambda: service.status(etat["key"])["state"] == "ready")
    service.path_of(etat["key"]).unlink()
    service.prune()
    assert service.status(etat["key"]) is None


def test_commande_de_rendu_par_defaut(tmp_path, sessions, defs_path):
    service = VideoService(tmp_path / "c", sessions, defs_path, device="/dev/x")
    commande = service.command(Job("k", options(), "trajet.sqlite"), tmp_path / "p")
    assert commande[:4] == ["nice", "-n", "10", sys.executable] and "dcipher.server.videorender" in commande
    spec = json.loads(commande[-1])
    assert spec["device"] == "/dev/x" and spec["file"] == "trajet.sqlite" and spec["out"] == str(tmp_path / "p")
    service.close()


# ------------------------------------------------------------------ dessin ----


@pytest.fixture
def scene(sessions):
    return videorender.load_scene(sessions, REELLES, "trajet", "trajet.sqlite")


def test_formats():
    assert num(None) == "–" and num(1836.2, 0) == "1,836" and num(float("nan")) == "–"
    assert format_compact(12500) == "12k" and format_compact(0.5) == "0.5" and format_compact(100) == "100"
    assert [nice_step(x) for x in (0.9, 1.5, 4, 7)] == pytest.approx([1, 2, 5, 10])
    assert videorender.elapsed(3661) == "1:01:01" and videorender.elapsed(65) == "1:05"
    assert videorender.line_color("speed", 9) == videorender.color("t-speed")


def test_scene_valeurs(scene):
    assert scene.value_at("speed", 10.4) == 60.0
    assert scene.value_at("speed", -1) is None and scene.value_at("absent", 1) is None
    assert scene.value_at("speed", 60 + 31) is None  # tenue 30 s au plus
    assert scene.resolve("inconnue") is None and scene.resolve("soot") is None
    assert scene.eco_state(1) == "eco" and scene.trip_computer(1) == "100.0 km · 5.0 L · 6.0 L/100"


def test_etats_d_injection():
    def avec(**series):
        return Scene({k: ([0.0], [v]) for k, v in series.items()}, {}, 0.0, 10.0)

    assert avec().injection_state(1) is None
    assert avec(rpm=100.0).injection_state(1) == "engine off"
    assert avec(rpm=800.0).injection_state(1) == "active"
    assert avec(rpm=1500.0, fuel_qty_mg=0.0).injection_state(1) == "fuel cut"
    assert avec(rpm=1500.0, load=0.5).injection_state(1) == "fuel cut"
    assert avec(rpm=1500.0, load=40.0).injection_state(1) == "active"
    assert avec().eco_state(1) == "unknown" and avec().trip_computer(1) == "–"


def test_plan(scene):
    plan = make_plan(scene, options())
    assert [p.panel["id"] for p in plan.panels] == ["speed", "rpm", "pedal", "boost"]
    assert "power" in [line.measure["id"] for line in plan.tiles]
    assert plan.overview.signal == "speed" and plan.overview_max == 110.0
    vitesse = plan.panels[0]
    assert vitesse.low < 50 and vitesse.high > 110


def test_plan_sans_donnees():
    plan = make_plan(Scene({}, {}, 0.0, 10.0), options())
    assert plan.tiles == [] and plan.panels == [] and plan.overview is None and plan.overview_max == 1.0


@pytest.mark.parametrize("instant", [0.0, 30.0, 60.0])
def test_dessin_d_une_image(scene, instant):
    largeur, hauteur = 1280, 720
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, largeur, hauteur)
    o = options()
    render_frame(cairo.Context(surface), scene, make_plan(scene, o), instant, o)
    surface.flush()
    assert len(set(bytes(surface.get_data())[::97])) > 10  # plus qu'un aplat


def test_dessin_avec_alertes_et_statuts():
    series = {
        "speed": ([0.0, 40.0], [10.0, 20.0]),  # trou de plus de 30 s : la courbe s'interrompt
        "rpm_can": ([0.0, 1.0], [800.0, 900.0]),
        "coolant": ([0.0], [130.0]),
        "soot_g": ([0.0], [5.0]),
        "boost_rel_bar": ([0.0], [0.5]),
        "boost_sp_rel_bar": ([0.0], [0.5]),
    }
    catalogue = {
        "rpm_can": {"source": "can:186"},
        "boost_rel_bar": {"status": "unverified"},
        "boost_sp_rel_bar": {"status": "refuted"},
        "speed": {"status": "unverified"},
    }
    scene = Scene(series, catalogue, 0.0, 60.0)
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 1280, 720)
    o = VideoOptions("t", 0.0, 60.0, 8, 720, 300, 0, False)
    plan = make_plan(scene, o)
    for instant in (5.0, 39.0, 60.0):
        render_frame(cairo.Context(surface), scene, plan, instant, o)
    assert scene.is_on_change("rpm_can") and not scene.is_on_change("speed")


def test_pas_de_tuile_batterie_dans_la_video():
    scene = Scene({"battery": ([0.0], [12.5]), "speed": ([0.0], [50.0])}, {}, 0.0, 60.0)
    plan = make_plan(scene, options())
    assert [line.measure["id"] for line in plan.tiles] == ["speed"]


def consommation(valeurs):
    temps = [float(i) for i in range(len(valeurs))]
    autres = {nom: (temps, [1.0] * len(temps)) for nom in ("speed", "rpm", "pedal_pct", "torque_nm", "power_kw")}
    return Scene({**autres, "fuel_l100": (temps, valeurs), "coolant": (temps, [90.0] * len(temps))}, {}, 0.0, 60.0)


def bord_droit(scene, o, indice):
    """Position du dernier pixel de texte d'une tuile, depuis son bord gauche."""
    largeur = videorender.QUALITIES[o.quality][0]
    u = largeur / 1920
    plan = make_plan(scene, o)
    ligne, taille = plan.tiles[indice], plan.tile_sizes[indice]
    ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
    valeur = max(scene.series[ligne.signal][1]) * ligne.k
    chiffre = text_width(ctx, num(valeur, ligne.measure["digits"]), taille, 600)
    unite = text_width(ctx, ligne.measure["unit"], videorender.TILE_UNIT_SIZE * u)
    return (videorender.TILE_PADDING + videorender.TILE_UNIT_GAP) * u + chiffre + unite, tile_width(
        len(plan.tiles), largeur, u
    )


@pytest.mark.parametrize("qualite", [720, 1080])
@pytest.mark.parametrize("pic", [93.0, 100.0, 999.9, 12345.6])
def test_la_consommation_tient_dans_sa_tuile(qualite, pic):
    """Même large (« 93.0 L/100 km » et au-delà), la valeur ne touche pas le bord de sa tuile."""
    scene = consommation([5.0, pic, 8.0])
    plan = make_plan(scene, options(quality=qualite))
    indice = [line.measure["id"] for line in plan.tiles].index("fuel_l100")
    fin, largeur = bord_droit(scene, options(quality=qualite), indice)
    assert fin <= largeur - 4  # jamais au contact du bord


def test_taille_du_chiffre_intacte_si_la_valeur_tient():
    scene = consommation([5.0, 8.0])
    plan = make_plan(scene, options(quality=1080))
    assert set(plan.tile_sizes) == {videorender.TILE_VALUE_SIZE}


def test_taille_du_chiffre_suit_la_valeur_la_plus_large():
    petite = make_plan(consommation([5.0, 8.0]), options(quality=1080))
    grande = make_plan(consommation([5.0, 1234.5]), options(quality=1080))
    indice = [line.measure["id"] for line in petite.tiles].index("fuel_l100")
    assert grande.tile_sizes[indice] < petite.tile_sizes[indice]


def test_taille_du_chiffre_ignore_ce_qui_est_hors_de_la_portion():
    scene = consommation([5.0, 5.0, 5.0, 5000.0])
    plan = make_plan(scene, options(quality=1080, start=0, end=2))
    assert set(plan.tile_sizes) == {videorender.TILE_VALUE_SIZE}


def test_valeur_tenue_au_debut_de_la_portion_comptee():
    scene = consommation([5000.0, 5.0, 5.0])
    temps = scene.series["fuel_l100"][0]
    scene.series["fuel_l100"] = ([temps[0], 30.0, 40.0], [5000.0, 5.0, 5.0])
    plan = make_plan(scene, options(quality=1080, start=10, end=20))
    indice = [line.measure["id"] for line in plan.tiles].index("fuel_l100")
    assert plan.tile_sizes[indice] < videorender.TILE_VALUE_SIZE


def test_tuile_sans_valeur_dans_la_portion_garde_sa_taille():
    scene = Scene({"fuel_l100": ([50.0], [5000.0])}, {}, 0.0, 60.0)
    assert make_plan(scene, options(quality=1080, start=0, end=20)).tile_sizes == [videorender.TILE_VALUE_SIZE]


def test_valeur_negative_mesuree():
    scene = consommation([5.0, 5.0])
    scene.series["boost_rel_bar"] = ([0.0, 1.0], [-123456.0, 1.0])
    plan = make_plan(scene, options(quality=1080))
    indice = [line.measure["id"] for line in plan.tiles].index("boost")
    assert plan.tile_sizes[indice] < videorender.TILE_VALUE_SIZE


def test_commande_ffmpeg_utilise_l_igpu():
    commande = ffmpeg_command(options(), "/dev/dri/renderD128", Path("/c/k.part"))
    assert commande[commande.index("-vaapi_device") + 1] == "/dev/dri/renderD128"
    assert commande[commande.index("-c:v") + 1] == "h264_vaapi"
    assert commande[commande.index("-video_size") + 1] == "1280x720" and commande[-1] == "/c/k.part"


@pytest.fixture
def faux_ffmpeg(tmp_path, monkeypatch):
    dossier = tmp_path / "bin"
    dossier.mkdir()
    monkeypatch.setenv("PATH", f"{dossier}:{os.environ['PATH']}")
    return dossier


def spec(sessions, sortie, **champs):
    return {
        "session": "trajet", "file": "trajet.sqlite", "sessions": str(sessions), "defs": str(REELLES),
        "device": "/dev/null", "out": str(sortie), "start": 0.0, "end": 60.0, "speed": 32, "quality": 720,
        "window": 60, "utc_offset_min": 60, "section": False, **champs,
    }  # fmt: skip


def test_rendu_complet_vers_l_encodeur(sessions, tmp_path, faux_ffmpeg, capsys):
    script(faux_ffmpeg, "ffmpeg", 'for a; do out=$a; done\ncat > "$out"')
    sortie = tmp_path / "sortie"
    assert videorender.main([json.dumps(spec(sessions, sortie))]) == 0
    assert sortie.stat().st_size == 58 * 1280 * 720 * 4  # images brutes BGRX, toutes reçues
    assert capsys.readouterr().out.splitlines()[:2] == ["0", "4"]


def test_encodeur_en_echec(sessions, tmp_path, faux_ffmpeg, capsys):
    script(faux_ffmpeg, "ffmpeg", "cat > /dev/null\nexit 7")
    assert videorender.main([json.dumps(spec(sessions, tmp_path / "s"))]) == 1
    assert "code 7" in capsys.readouterr().err


def test_encodeur_qui_s_arrete_tot(sessions, tmp_path, faux_ffmpeg, capsys):
    script(faux_ffmpeg, "ffmpeg", "exit 1")
    assert videorender.main([json.dumps(spec(sessions, tmp_path / "s"))]) == 1
    assert "stopped early" in capsys.readouterr().err


def test_session_introuvable(sessions, tmp_path, capsys):
    assert videorender.main([json.dumps(spec(sessions, tmp_path / "s", session="autre"))]) == 1
    assert "not found" in capsys.readouterr().err


# --------------------------------------------------------------------- API ----


@pytest.fixture
def api(service_factory, sessions):
    video = service_factory('printf 0123456789 > "$1"')
    server = make_server(SessionStore(sessions, load(REELLES)), "127.0.0.1", 0, ("nas",), video=video)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(5)


def appel(server, methode, chemin, corps=None, entetes=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    entetes = {"Host": "nas", **(entetes or {})}
    if corps is not None:
        entetes.setdefault("Content-Type", "application/json")
    conn.request(methode, chemin, body=corps, headers=entetes)
    reponse = conn.getresponse()
    donnees = reponse.read()
    conn.close()
    return reponse.status, donnees, reponse


def lancer(server):
    status, donnees, _ = appel(server, "POST", "/api/video", json.dumps({**DEMANDE, "session": "trajet"}))
    assert status == 200, donnees
    return json.loads(donnees)


def pret(server):
    cle = lancer(server)["key"]
    attendre(lambda: json.loads(appel(server, "GET", f"/api/video/{cle}")[1])["state"] == "ready")
    return cle


def test_api_annonce_la_video(api):
    assert json.loads(appel(api, "GET", "/api/sessions")[1])["video"] is True


def test_api_lecture_et_telechargement(api):
    cle = pret(api)
    status, donnees, reponse = appel(api, "GET", f"/api/video/{cle}/file")
    assert (status, donnees) == (200, b"0123456789") and reponse.getheader("Content-Type") == "video/mp4"
    assert reponse.getheader("Accept-Ranges") == "bytes" and reponse.getheader("Content-Disposition") is None
    _, _, reponse = appel(api, "GET", f"/api/video/{cle}/file?download=1")
    assert 'filename="dcipher_sandero_trajet_x32.mp4"' in reponse.getheader("Content-Disposition")


@pytest.mark.parametrize(
    ("plage", "code", "attendu", "contenu"),
    [
        ("bytes=2-4", 206, b"234", "bytes 2-4/10"),
        ("bytes=7-", 206, b"789", "bytes 7-9/10"),
        ("bytes=8-99", 206, b"89", "bytes 8-9/10"),
        ("bytes=50-", 416, b"", "bytes */10"),
    ],
)
def test_api_plages(api, plage, code, attendu, contenu):
    status, donnees, reponse = appel(api, "GET", f"/api/video/{pret(api)}/file", entetes={"Range": plage})
    assert (status, donnees) == (code, attendu) and reponse.getheader("Content-Range") == contenu


@pytest.mark.parametrize(
    ("corps", "entetes", "code"),
    [
        (json.dumps({**DEMANDE, "session": "autre"}), None, 404),
        (json.dumps({**DEMANDE, "session": "trajet", "speed": 3}), None, 400),
        (json.dumps([1]), None, 404),
        ("pas du json", None, 400),
        ("{}", {"Content-Type": "text/plain"}, 415),
        ("x" * 5000, None, 413),
    ],
)
def test_api_demandes_refusees(api, corps, entetes, code):
    assert appel(api, "POST", "/api/video", corps, entetes)[0] == code


def test_api_longueur_invalide(api):
    conn = http.client.HTTPConnection("127.0.0.1", api.server_address[1], timeout=10)
    conn.putrequest("POST", "/api/video", skip_host=True)
    conn.putheader("Host", "nas")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", "abc")
    conn.endheaders()
    reponse = conn.getresponse()
    assert reponse.status == 413
    conn.close()


def test_api_file_pleine(api, monkeypatch):
    def plein(*args):
        raise VideoBusy("too many videos in progress")

    monkeypatch.setattr(VideoService, "submit", plein)
    assert appel(api, "POST", "/api/video", json.dumps({**DEMANDE, "session": "trajet"}))[0] == 429


def test_api_nom_d_hote_refuse_partout(api):
    entetes = {"Host": "ailleurs"}
    assert appel(api, "POST", "/api/video", "{}", entetes)[0] == 403
    assert appel(api, "DELETE", f"/api/video/{'0' * 32}", entetes=entetes)[0] == 403


def test_api_introuvables(api):
    inconnue = "0" * 32
    assert appel(api, "GET", f"/api/video/{inconnue}")[0] == 404
    assert appel(api, "GET", f"/api/video/{inconnue}/file")[0] == 404
    assert appel(api, "POST", "/api/autre", "{}")[0] == 404
    assert appel(api, "DELETE", "/api/video/pas-une-cle")[0] == 404
    assert json.loads(appel(api, "DELETE", f"/api/video/{inconnue}")[1]) == {"cancelled": False}


def test_sans_service_pas_de_video(sessions):
    server = make_server(SessionStore(sessions, load(REELLES)), "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert json.loads(appel(server, "GET", "/api/sessions", entetes={"Host": "127.0.0.1"})[1])["video"] is False
        entetes = {"Host": "127.0.0.1"}
        assert appel(server, "POST", "/api/video", "{}", entetes)[0] == 404
        assert appel(server, "GET", f"/api/video/{'0' * 32}", entetes=entetes)[0] == 404
        assert appel(server, "DELETE", f"/api/video/{'0' * 32}", entetes=entetes)[0] == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_cli_active_la_video_seulement_si_demande(monkeypatch, tmp_path, sessions):
    recu = []

    class FauxServeur:
        server_address = ("127.0.0.1", 8765)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    monkeypatch.setattr(cli, "make_server", lambda *args, **kwargs: recu.append(kwargs["video"]) or FauxServeur())
    base = ["dash", "--out", str(sessions), "--defs", str(REELLES)]
    assert cli.main(base) == 0
    assert (
        cli.main([*base, "--video-cache", str(tmp_path / "c"), "--video-cache-gb", "2", "--video-cache-days", "7"]) == 0
    )
    assert recu[0] is None and recu[1].max_bytes == 2e9 and recu[1].max_age == 7 * 86400
    recu[1].close()


def test_barre_de_progression_dessinee_sur_une_piste_sombre():
    feuille = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    for regle in ("progress::-webkit-progress-bar", "progress::-webkit-progress-value", "progress::-moz-progress-bar"):
        assert regle in feuille
    assert "appearance: none" in feuille[feuille.index("progress {") :]
    piste = videorender.color("h2")
    barre = videorender.color("ink")
    assert sum(barre) - sum(piste) > 1.5  # la barre se détache de sa piste


def test_bouton_cache_tant_que_le_serveur_ne_l_annonce_pas():
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert '<button id="exportvideo" class="btn" hidden>' in page
    assert '$("exportvideo").hidden = !S.meta.video' in (STATIC_DIR / "trips.js").read_text(encoding="utf-8")
