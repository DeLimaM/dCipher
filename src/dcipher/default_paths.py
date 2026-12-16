"""Where the commands look when no path is given."""

import os
from pathlib import Path

DEFAULT_DEFS = Path(__file__).resolve().parents[2] / "definitions.yaml"
DEFAULT_OUT = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voiture-ecu/sessions"
