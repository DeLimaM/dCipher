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


def archive_avec(contenu, autres=None):
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as zf:
        zf.writestr("include/microlink_internal.h", contenu)
        for nom, texte in (autres or {}).items():
            zf.writestr(nom, texte)
    return tampon.getvalue()


MICROLINK = {
    "include/microlink.h": (
        "typedef struct {\n    uint32_t vpn_ip;\n    bool online;\n"
        "    bool direct_path;           /* true if communicating via direct UDP */\n} microlink_peer_info_t;\n"
    ),
    "src/microlink.c": (
        "esp_err_t microlink_get_peer_info(const microlink_t *ml, int index, microlink_peer_info_t *info) {\n"
        "    info->online = p->active;\n    info->direct_path = p->has_direct_path;\n    return ESP_OK;\n}\n"
    ),
    "src/ml_coord.c": (
        "        if (ml->derp_home_region == 0) {\n            ml->derp_home_region = ML_DERP_REGION;\n"
        "            if (ml->derp_home_region == 0) {\n"
    ),
}


def installe_microlink(tmp_path, interne, autres):
    donnees = archive_avec(interne, autres)
    fetch_tailnet.install("microlink", donnees, hashlib.sha256(donnees).hexdigest(), tmp_path)
    return {nom: (tmp_path / "microlink" / nom).read_text() for nom in ("include/microlink_internal.h", *autres)}


def test_relais_reglable_et_relais_du_pair_expose(tmp_path):
    interne = "#define ML_DERP_REGION          9       /* Dallas (dfw) */\n#define ML_DERP_PORT 443\n"
    textes = installe_microlink(tmp_path, interne, MICROLINK)
    interne = textes["include/microlink_internal.h"]
    assert "#define ML_DERP_REGION          ml_derp_region /* microlink.h */\n" in interne and "Dallas" not in interne
    assert "ML_DERP_PORT 443" in interne
    entete = textes["include/microlink.h"]
    assert "    uint16_t derp_region;" in entete.split("} microlink_peer_info_t;")[0]
    assert "extern uint16_t ml_derp_region;" in entete
    source = textes["src/microlink.c"]
    assert source.startswith("uint16_t ml_derp_region = 18;")
    assert "info->direct_path = p->has_direct_path;\n    info->derp_region = p->derp_region;\n" in source
    # The board's relay wins over the one the control server still holds, at both places it is read.
    coord = textes["src/ml_coord.c"]
    assert coord.count("if (ml->derp_home_region != ML_DERP_REGION) {") == 2 and "== 0" not in coord


def test_relais_refuse_si_microlink_a_change(tmp_path):
    sans_relais = {**MICROLINK, "src/ml_coord.c": "        if (ml->derp_home_region == 0) {\n"}
    with pytest.raises(SystemExit, match=r"ml_coord.c \(1 instead of 2\)"):
        installe_microlink(tmp_path, "#define ML_DERP_REGION 9\n", sans_relais)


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
