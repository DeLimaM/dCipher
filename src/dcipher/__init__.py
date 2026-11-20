"""dCipher: read-only OBD/UDS logger for the Sandero (voiture-ecu project)."""

from pathlib import Path

__version__ = "0.1.0"

# Written by the deployment (`deploy/nas/deploy.sh`) at the root of the copied repository.
BUILD_FILE = Path(__file__).resolve().parents[2] / "BUILD"


def build_id() -> str:
    """Identifier of the running code: the commit written by the deployment, `dev` for a working copy."""
    try:
        return BUILD_FILE.read_text(encoding="utf-8").strip() or "dev"
    except OSError:
        return "dev"
