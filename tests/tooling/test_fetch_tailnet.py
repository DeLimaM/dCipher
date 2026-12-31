"""firmware/tools/fetch_tailnet.py: nothing is installed without the right hash."""

import hashlib
import importlib.util
import io
import zipfile
from pathlib import Path

import pytest

STATUS_PATH = Path(__file__).resolve().parents[2] / "firmware" / "tools" / "fetch_tailnet.py"
spec = importlib.util.spec_from_file_location("fetch_tailnet", STATUS_PATH)
fetch_tailnet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch_tailnet)


def archive():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("CMakeLists.txt", "x")
    return buffer.getvalue()


def test_the_hashes_are_fixed():
    for _, url, digest in fetch_tailnet.COMPONENTS:
        assert url.startswith("https://") and len(digest) == 64 and set(digest) <= set("0123456789abcdef")


def test_installed_if_the_hash_is_right(tmp_path):
    data = archive()
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "ancien").write_text("x")
    fetch_tailnet.install("c", data, hashlib.sha256(data).hexdigest(), tmp_path)
    assert (tmp_path / "c" / "CMakeLists.txt").read_text() == "x" and not (tmp_path / "c" / "ancien").exists()


def test_a_wrong_hash_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="unexpected hash"):
        fetch_tailnet.install("c", archive(), "0" * 64, tmp_path)
    assert not (tmp_path / "c").exists()


def test_main_installs_each_component(tmp_path, monkeypatch, capsys):
    data = archive()
    monkeypatch.setattr(fetch_tailnet, "TARGET", tmp_path)
    monkeypatch.setattr(fetch_tailnet, "fetch", lambda _url: data)
    monkeypatch.setattr(fetch_tailnet, "COMPONENTS", (("a", "u", hashlib.sha256(data).hexdigest()),))
    assert fetch_tailnet.main() == 0
    assert (tmp_path / "a" / "CMakeLists.txt").exists() and "a:" in capsys.readouterr().out


def archive_with(content, others=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("include/microlink_internal.h", content)
        for name, text in (others or {}).items():
            zf.writestr(name, text)
    return buffer.getvalue()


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


def installe_microlink(tmp_path, inner, others):
    data = archive_with(inner, others)
    fetch_tailnet.install("microlink", data, hashlib.sha256(data).hexdigest(), tmp_path)
    return {name: (tmp_path / "microlink" / name).read_text() for name in ("include/microlink_internal.h", *others)}


def test_the_relay_can_be_set_and_that_of_the_peer_is_exposed(tmp_path):
    inner = "#define ML_DERP_REGION          9       /* Dallas (dfw) */\n#define ML_DERP_PORT 443\n"
    texts = installe_microlink(tmp_path, inner, MICROLINK)
    inner = texts["include/microlink_internal.h"]
    assert "#define ML_DERP_REGION          ml_derp_region /* microlink.h */\n" in inner and "Dallas" not in inner
    assert "ML_DERP_PORT 443" in inner
    header = texts["include/microlink.h"]
    assert "    uint16_t derp_region;" in header.split("} microlink_peer_info_t;")[0]
    assert "extern uint16_t ml_derp_region;" in header
    source = texts["src/microlink.c"]
    assert source.startswith("uint16_t ml_derp_region = 18;")
    assert "info->direct_path = p->has_direct_path;\n    info->derp_region = p->derp_region;\n" in source
    # The board's relay wins over the one the control server still holds, at both places it is read.
    coord = texts["src/ml_coord.c"]
    assert coord.count("if (ml->derp_home_region != ML_DERP_REGION) {") == 2 and "== 0" not in coord


def test_the_relay_patch_is_refused_if_microlink_changed(tmp_path):
    without_relay = {**MICROLINK, "src/ml_coord.c": "        if (ml->derp_home_region == 0) {\n"}
    with pytest.raises(SystemExit, match=r"ml_coord.c \(1 instead of 2\)"):
        installe_microlink(tmp_path, "#define ML_DERP_REGION 9\n", without_relay)


def test_a_patch_that_finds_nothing_is_refused(tmp_path):
    data = archive_with("rien ici\n")
    with pytest.raises(SystemExit, match="patch"):
        fetch_tailnet.install("microlink", data, hashlib.sha256(data).hexdigest(), tmp_path)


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


def installe_wireguard(tmp_path, content):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("src/wireguardif.c", content)
    data = buffer.getvalue()
    fetch_tailnet.install("wireguard_lwip", data, hashlib.sha256(data).hexdigest(), tmp_path)
    return (tmp_path / "wireguard_lwip" / "src" / "wireguardif.c").read_text()


def test_wireguard_accepts_a_null_state_and_switches_the_link_only_on_changes(tmp_path):
    text = installe_wireguard(tmp_path, WIREGUARDIF)
    reading = (
        "(struct wireguard_device *)*(void *volatile *)&netif->state;\n\tif (device == NULL) {\n\t\treturn ERR_IF;"
    )
    assert text.count(reading) == 2 and "(struct wireguard_device *)netif->state;" not in text
    assert text.count("if (!netif_is_link_up(device->netif)) { device->netif->state = NULL; netif_set_link_up") == 2
    assert text.count("if (netif_is_link_up(device->netif)) { device->netif->state = NULL; netif_set_link_down") == 2


def test_wireguard_refuses_an_unexpected_number_of_places(tmp_path):
    one_less = WIREGUARDIF.replace(
        "\t\tdevice->netif->state = NULL; netif_set_link_up(device->netif); device->netif->state = device;\n", "", 1
    )
    with pytest.raises(SystemExit, match=r"1 instead of 2"):
        installe_wireguard(tmp_path, one_less)
