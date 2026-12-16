"""firmware/sign.sh and firmware/publish.sh on a NAS made of a folder: `ssh` runs its command here.

openssl is the real one, with a key made for the test; `espsecure` is a stub that checks the signature with openssl
the way the real one does (RSA-PSS on the whole image), then appends it.
"""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

FIRMWARE = Path(__file__).resolve().parents[2] / "firmware"
BASH = shutil.which("bash")
ESPSECURE = """#!/bin/bash
command=$1; shift
while [[ $# -gt 1 ]]; do
    case $1 in
        --pub-key | --keyfile) public=$2; shift 2 ;;
        --signature) signature=$2; shift 2 ;;
        --output) output=$2; shift 2 ;;
        --version) shift 2 ;;
        *) shift ;;
    esac
done
[[ $command == verify-signature ]] && exec grep -q "^signed$" "$1"
openssl dgst -sha256 -verify "$public" -signature "$signature" -sigopt rsa_padding_mode:pss \\
    -sigopt rsa_pss_saltlen:32 "$1" || exit 1
{ cat "$1"; echo; echo signed; } >"$output"
"""


def _executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _key(path: Path) -> None:
    subprocess.run(["openssl", "genrsa", "-out", str(path), "3072"], check=True, capture_output=True)


def image(version: str) -> bytes:
    """An image as far as publish.sh looks: its version at offset 48."""
    return b"\xe9" * 48 + version.encode().ljust(32, b"\0") + b"code of " + version.encode()


class Bench:
    """The scripts next to a stub build, and the folder that stands for the NAS."""

    def __init__(self, tmp_path: Path):
        self.firmware = tmp_path / "firmware"
        self.firmware.mkdir()
        for name in ("sign.sh", "publish.sh"):
            shutil.copy(FIRMWARE / name, self.firmware / name)
        self.nas = tmp_path / "nas"
        (self.nas / "keys").mkdir(parents=True)
        self.key = self.nas / "keys" / "firmware-signing.pem"
        _key(self.key)
        self.trust(self.key)
        self.build = tmp_path / "build"
        self.build.mkdir()
        _executable(self.firmware / "idf.sh", f'#!/bin/sh\necho "$*" >> "{tmp_path}/builds"\n')
        self.builds = tmp_path / "builds"
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        _executable(bin_dir / "ssh", '#!/bin/bash\nshift 3\nexec bash -c "$*"\n')
        _executable(bin_dir / "midclt", "#!/bin/sh\n")
        _executable(bin_dir / "espsecure", ESPSECURE)
        (tmp_path / "export.sh").touch()
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("DCIPHER_")},
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "IDF_PATH": str(tmp_path),
            "DCIPHER_FW_BUILD": str(self.build),
            "DCIPHER_NAS_ROOT": str(self.nas),
        }

    def trust(self, key: Path) -> None:
        """Makes `key` the one the repository expects."""
        command = ["openssl", "rsa", "-in", str(key), "-pubout", "-out", str(self.firmware / "signing-key.pub.pem")]
        subprocess.run(command, check=True, capture_output=True)

    def publish(self, *args: str, version: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        """Runs publish.sh on a build of `version`."""
        if version:
            (self.build / "slcan_bridge.bin").write_bytes(image(version))
        command = [BASH, str(self.firmware / "publish.sh"), *args]
        return subprocess.run(command, check=False, env={**self.env, **env}, capture_output=True, text=True, timeout=30)

    def served(self, name: str = "dcipher.bin") -> str:
        """Version of an image in the NAS's firmware folder."""
        data = (self.nas / "data" / "firmware" / name).read_bytes()
        assert data.endswith(b"\nsigned\n")
        return data[48:80].split(b"\0")[0].decode()


@pytest.fixture
def bench(tmp_path):
    return Bench(tmp_path)


def test_first_image_signed_by_the_nas_then_offered(bench):
    result = bench.publish(version="auto-1")
    assert result.returncode == 0, result.stderr
    assert "auto-1 offered to the board" in result.stdout
    assert bench.served() == "auto-1"
    assert sorted(p.name for p in (bench.nas / "data" / "firmware").iterdir()) == ["dcipher.bin"]


def test_replaced_image_kept_and_offered_again(bench):
    for version in ("auto-1", "auto-2", "auto-3"):
        assert bench.publish(version=version).returncode == 0
    assert (bench.served(), bench.served("dcipher.prev.bin")) == ("auto-3", "auto-2")
    result = bench.publish("--previous")
    assert result.returncode == 0, result.stderr
    assert "auto-2 offered to the board again" in result.stdout
    assert (bench.served(), bench.served("dcipher.prev.bin")) == ("auto-2", "auto-3")
    assert len(bench.builds.read_text().splitlines()) == 3


def test_no_previous_image(bench):
    assert bench.publish(version="auto-1").returncode == 0
    result = bench.publish("--previous")
    assert result.returncode == 1 and "no previous image" in result.stderr
    assert bench.served() == "auto-1"


def test_signature_of_another_key_never_published(bench):
    assert bench.publish(version="auto-1").returncode == 0
    _key(bench.key)
    result = bench.publish(version="auto-2")
    assert result.returncode == 1 and "does not match" in result.stderr
    assert bench.served() == "auto-1"


def test_key_unreadable_on_the_nas(bench):
    bench.key.unlink()
    result = bench.publish(version="auto-1")
    assert result.returncode != 0
    assert not (bench.nas / "data").exists()


def test_signed_here_when_the_nas_key_is_lost(bench, tmp_path):
    spare = tmp_path / "spare.pem"
    shutil.move(bench.key, spare)
    result = bench.publish(version="auto-1", DCIPHER_SIGNING_KEY=str(spare))
    assert result.returncode == 0, result.stderr
    assert bench.served() == "auto-1"
