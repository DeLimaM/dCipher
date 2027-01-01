"""The recorded trips of a folder, read by the dashboard, made by the reception service and the `build` command."""

import ast
import hashlib
from functools import partial
from pathlib import Path

from ..application.trips import TripMaker
from ..domain.signals.definitions import Definitions
from ..infrastructure.library import TripFolder
from ..web.dashboard.answers import render_overview, render_trip

PACKAGE = Path(__file__).resolve().parents[1]
# The code that shapes the file of a trip: reading, calculations, presentation. Folders, or single modules.
TRIP_CODE = (
    "domain/recording.py",
    "domain/dating.py",
    "domain/decoding.py",
    "domain/describing.py",
    "domain/trips.py",
    "domain/signals",
    "domain/analysis",
    "application/answers.py",
    "application/trips.py",
    "infrastructure/candump.py",
    "infrastructure/tripfile.py",
    "infrastructure/tripformat.py",
    "web/dashboard/answers.py",
    "web/dashboard/presenters.py",
)


def modules_among(code: tuple[str, ...]) -> list[Path]:
    """The modules of these folders, and those given one by one."""
    paths = [PACKAGE / name for name in code]
    return [file for path in paths for file in (sorted(path.glob("*.py")) if path.is_dir() else [path])]


def code_of(module: Path) -> bytes:
    """What a module does: its code without comments, docstrings nor layout."""
    tree = ast.parse(module.read_bytes())
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef) and ast.get_docstring(node) is not None:
            del node.body[0]
    return ast.dump(tree).encode()


def version_of(defs: Definitions) -> str:
    """Changes with the definitions, and with what the code that shapes the file of a trip does."""
    digest = hashlib.sha256(defs.sha256.encode())
    for path in modules_among(TRIP_CODE):
        digest.update(path.name.encode() + b"\0" + code_of(path))
    return digest.hexdigest()[:16]


def trip_folder(sessions: Path, defs: Definitions) -> TripFolder:
    """The trips of a folder, those made by other code or definitions being out of date."""
    return TripFolder(sessions, version_of(defs))


def trip_maker(library: TripFolder, defs: Definitions) -> TripMaker:
    """What makes the files of these trips."""
    return TripMaker(library, defs, library.version, partial(render_trip, defs=defs))


def make_overview(library: TripFolder) -> None:
    """Keeps the All trips page if a trip changed since."""
    trips = library.all().driven()
    if library.overview(trips) is None:
        library.save_overview(trips, render_overview(trips, library))
