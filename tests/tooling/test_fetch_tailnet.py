"""firmware/tools/fetch_tailnet.py: nothing is installed without the right hash."""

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
    with pytest.raises(SystemExit, match="unexpected hash"):
        fetch_tailnet.install("c", archive(), "0" * 64, tmp_path)
    assert not (tmp_path / "c").exists()


def test_main_pose_chaque_composant(tmp_path, monkeypatch, capsys):
    donnees = archive()
    monkeypatch.setattr(fetch_tailnet, "TARGET", tmp_path)
    monkeypatch.setattr(fetch_tailnet, "fetch", lambda _url: donnees)
    monkeypatch.setattr(fetch_tailnet, "COMPONENTS", (("a", "u", hashlib.sha256(donnees).hexdigest()),))
    assert fetch_tailnet.main() == 0
    assert (tmp_path / "a" / "CMakeLists.txt").exists() and "a:" in capsys.readouterr().out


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
    with pytest.raises(SystemExit, match="patch"):
        fetch_tailnet.install("microlink", donnees, hashlib.sha256(donnees).hexdigest(), tmp_path)


WIREGUARDIF = """static err_t wireguardif_peer_output(struct netif *netif, struct pbuf *q, \
struct wireguard_peer *peer) {
\tstruct wireguard_device *device = (struct wireguard_device *)netif->state;
}
static err_t wireguardif_output(struct netif *netif, struct pbuf *q, const ip4_addr_t *ipaddr) {
\tstruct wireguard_device *device = (struct wireguard_device *)netif->state;
}
\t\tdevice->netif->state = NULL; netif_set_link_up(device->netif); device->netif->state = device;
\t\tdevice->netif->state = NULL; netif_set_link_up(device->netif); device->netif->state = device;
\t\tdevice->netif->state = NULL; netif_set_link_down(device->netif); device->netif->state = device;
\t\tdevice->netif->state = NULL; netif_set_link_down(device->netif); device->netif->state = device;
"""


def installe_wireguard(tmp_path, contenu):
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as zf:
        zf.writestr("src/wireguardif.c", contenu)
    donnees = tampon.getvalue()
    fetch_tailnet.install("wireguard_lwip", donnees, hashlib.sha256(donnees).hexdigest(), tmp_path)
    return (tmp_path / "wireguard_lwip" / "src" / "wireguardif.c").read_text()


def test_wireguard_tolere_un_etat_nul_et_ne_bascule_le_lien_qu_aux_changements(tmp_path):
    texte = installe_wireguard(tmp_path, WIREGUARDIF)
    lecture = (
        "(struct wireguard_device *)*(void *volatile *)&netif->state;\n\tif (device == NULL) {\n\t\treturn ERR_IF;"
    )
    assert texte.count(lecture) == 2 and "(struct wireguard_device *)netif->state;" not in texte
    assert texte.count("if (!netif_is_link_up(device->netif)) { device->netif->state = NULL; netif_set_link_up") == 2
    assert texte.count("if (netif_is_link_up(device->netif)) { device->netif->state = NULL; netif_set_link_down") == 2


def test_wireguard_refuse_un_nombre_d_occurrences_inattendu(tmp_path):
    une_de_moins = WIREGUARDIF.replace(
        "\t\tdevice->netif->state = NULL; netif_set_link_up(device->netif); device->netif->state = device;\n", "", 1
    )
    with pytest.raises(SystemExit, match=r"1 instead of 2"):
        installe_wireguard(tmp_path, une_de_moins)
