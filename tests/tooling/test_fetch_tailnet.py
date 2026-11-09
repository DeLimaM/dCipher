"""firmware/tools/fetch_tailnet.py : rien n'est posé sans la bonne empreinte."""

import hashlib
import importlib.util
import io
import zipfile
from pathlib import Path

import pytest

CHEMIN = Path(__file__).resolve().parents[2] / "firmware" / "tools" / "fetch_tailnet.py"
spec = importlib.util.spec_from_file_location("fetch_tailnet", CHEMIN)
fetch_tailnet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch_tailnet)


def archive():
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as zf:
        zf.writestr("CMakeLists.txt", "x")
    return tampon.getvalue()


def test_empreintes_figees():
    for _, url, empreinte in fetch_tailnet.COMPONENTS:
        assert url.startswith("https://") and len(empreinte) == 64 and set(empreinte) <= set("0123456789abcdef")


def test_installe_si_l_empreinte_est_bonne(tmp_path):
    donnees = archive()
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "ancien").write_text("x")
    fetch_tailnet.install("c", donnees, hashlib.sha256(donnees).hexdigest(), tmp_path)
    assert (tmp_path / "c" / "CMakeLists.txt").read_text() == "x" and not (tmp_path / "c" / "ancien").exists()


def test_refuse_une_empreinte_fausse(tmp_path):
    with pytest.raises(SystemExit, match="empreinte"):
        fetch_tailnet.install("c", archive(), "0" * 64, tmp_path)
    assert not (tmp_path / "c").exists()


def test_main_pose_chaque_composant(tmp_path, monkeypatch, capsys):
    donnees = archive()
    monkeypatch.setattr(fetch_tailnet, "TARGET", tmp_path)
    monkeypatch.setattr(fetch_tailnet, "fetch", lambda _url: donnees)
    monkeypatch.setattr(fetch_tailnet, "COMPONENTS", (("a", "u", hashlib.sha256(donnees).hexdigest()),))
    assert fetch_tailnet.main() == 0
    assert (tmp_path / "a" / "CMakeLists.txt").exists() and "a :" in capsys.readouterr().out


def archive_avec(contenu):
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as zf:
        zf.writestr("include/microlink_internal.h", contenu)
    return tampon.getvalue()


def test_relais_du_nas_impose_a_microlink(tmp_path):
    donnees = archive_avec("#define ML_DERP_REGION          9\n#define ML_DERP_PORT 443\n")
    fetch_tailnet.install("microlink", donnees, hashlib.sha256(donnees).hexdigest(), tmp_path)
    texte = (tmp_path / "microlink" / "include" / "microlink_internal.h").read_text()
    assert "#define ML_DERP_REGION          18\n" in texte and "ML_DERP_PORT 443" in texte


def test_correctif_introuvable_refuse(tmp_path):
    donnees = archive_avec("rien ici\n")
    with pytest.raises(SystemExit, match="correctif"):
        fetch_tailnet.install("microlink", donnees, hashlib.sha256(donnees).hexdigest(), tmp_path)
