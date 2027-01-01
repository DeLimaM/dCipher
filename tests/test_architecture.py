"""Boundaries between modules: a forbidden import fails the tests, even if it would work."""

import ast
import sys
from pathlib import Path

import pytest

from dcipher import cli
from dcipher.composition import recorded_trips

SRC = Path(__file__).resolve().parents[1] / "src" / "dcipher"
LAYERS = ("domain", "application", "infrastructure", "web", "composition")
# What each package may import. Among the layers, an import only goes inwards, towards the rules.
ALLOWED = {
    "domain": {"domain"},
    "application": {"domain", "application"},
    "infrastructure": {"domain", "application", "infrastructure"},
    "web": {"domain", "application", "web"},
    "composition": set(LAYERS),
    # The tools of the laptop record with the same files as the NAS.
    "logger": {"domain", "infrastructure", "logger"},
    "board": {"board"},
}
# Modules next to `cli.py`, shared by the commands only.
COMMAND_SUPPORT = {"cli_error", "default_paths", "stop_signal"}
COMMANDS = {"composition", "logger", "board"}
IDENTITY = {"dcipher.__version__", "dcipher.build_id"}  # which code is running: any package may give it
# Libraries reserved for one module: this is where the rule "only logger reaches the bus" becomes checkable.
RESERVED = {"can": {"logger"}, "serial": {"board"}}
# Among the layers: files and databases belong to `infrastructure`, the HTTP server to `web`.
LAYER_RESERVED = {"sqlite3": "infrastructure", "yaml": "infrastructure", "http.server": "web"}
HTTP_SERVER_FOLDER = "web/http/"  # the only one of `web` that knows the HTTP server
FILE_ACCESS = {"open", "read_text", "write_text", "read_bytes", "write_bytes"}
LONGEST_MODULE = 400  # lines
TABLES = {"domain/analysis/measure_catalog.py"}  # one entry per measure: as long as the list
# Content received from the network: the only untyped dictionary of the inner layers.
UNTYPED_ALLOWED = {"domain/board/status.py"}


def modules_of(package):
    return sorted((SRC / package).rglob("*.py"))


def imports_of(path, package):
    """Each import of the file: (absolute module, line)."""
    depth = len(path.relative_to(SRC).parts)
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                yield node.module, node.lineno
                continue
            parents = list(path.relative_to(SRC).parts[: depth - node.level])
            base = ".".join(["dcipher", *parents])
            target = f"{base}.{node.module}" if node.module else base
            if node.module:
                yield target, node.lineno
            else:
                for alias in node.names:
                    yield f"{base}.{alias.name}", node.lineno


def permitted(module, package):
    """True if `package` may import `module` of dcipher."""
    parts = module.split(".")
    if parts[0] != "dcipher" or module in IDENTITY:
        return True
    return parts[1] in ALLOWED[package] or (parts[1] in COMMAND_SUPPORT and package in COMMANDS)


def layer_files():
    """The files of the layers, packages' `__init__.py` left out: (path, layer)."""
    return [(path, layer) for layer in LAYERS for path in modules_of(layer) if path.name != "__init__.py"]


def file_accesses(path):
    """Lines that open, read or write a file."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name in FILE_ACCESS:
                yield node.lineno


def test_the_rule_covers_every_package():
    existing = {p.parent.name for p in SRC.glob("*/__init__.py")}
    assert existing == set(ALLOWED)


@pytest.mark.parametrize("package", sorted(ALLOWED))
def test_a_package_imports_only_what_it_may(package):
    faults = []
    for path in modules_of(package):
        for module, line in imports_of(path, package):
            if not permitted(module, package):
                faults.append(f"{path.relative_to(SRC)}:{line} → {module}")
    assert not faults, faults


@pytest.mark.parametrize("package", sorted(ALLOWED))
def test_reserved_libraries(package):
    faults = []
    for path in modules_of(package):
        for module, line in imports_of(path, package):
            root = module.split(".")[0]
            if root in RESERVED and package not in RESERVED[root]:
                faults.append(f"{path.relative_to(SRC)}:{line} → {module}")
    assert not faults, faults


@pytest.mark.parametrize("package", sorted(set(ALLOWED) - {"logger"}))
def test_no_can_socket_outside_the_logger(package):
    for path in modules_of(package):
        assert "AF_CAN" not in path.read_text(encoding="utf-8"), path


def test_files_databases_and_http_server_each_in_its_layer():
    faults = []
    for path, layer in layer_files():
        for module, line in imports_of(path, layer):
            if LAYER_RESERVED.get(module, layer) != layer:
                faults.append(f"{path.relative_to(SRC)}:{line} → {module}")
            if module == "http.server" and not str(path.relative_to(SRC)).startswith(HTTP_SERVER_FOLDER):
                faults.append(f"{path.relative_to(SRC)}:{line} → {module}")
        if layer not in ("infrastructure", "composition"):
            faults += [f"{path.relative_to(SRC)}:{line} → file access" for line in file_accesses(path)]
    assert not faults, faults


def test_a_module_stays_short():
    lines = {str(path.relative_to(SRC)): path.read_text("utf-8").count("\n") for path, _ in layer_files()}
    assert not {name: n for name, n in lines.items() if n > LONGEST_MODULE and name not in TABLES}


def test_no_untyped_dictionary_in_the_inner_layers():
    faults = [
        str(path.relative_to(SRC))
        for path, layer in layer_files()
        if layer in ("domain", "application") and "dict[str, Any]" in path.read_text(encoding="utf-8")
    ]
    assert set(faults) <= UNTYPED_ALLOWED, faults


@pytest.mark.parametrize(
    ("package", "module", "allowed_import"),
    [
        ("domain", "dcipher.application.board", False),
        ("application", "dcipher.infrastructure.files", False),
        ("infrastructure", "dcipher.web.reception", False),
        ("web", "dcipher.infrastructure.board.journals", False),
        ("web", "dcipher.domain.board.status", True),
        ("web", "dcipher.web.http.messages", True),
        ("infrastructure", "dcipher.composition.recorded_trips", False),
        ("web", "dcipher.cli_error", False),
        ("composition", "dcipher.cli_error", True),
        ("composition", "dcipher.logger.recorder", False),
        ("logger", "dcipher.infrastructure.candump", True),
        ("logger", "dcipher.web.http.messages", False),
        ("board", "dcipher.cli_error", True),
        ("domain", "dcipher.old_package.module", False),
        ("domain", "json", True),
    ],
)
def test_the_rule_refuses_an_import_that_goes_outwards(package, module, allowed_import):
    assert permitted(module, package) is allowed_import


def test_the_rule_sees_a_file_access(tmp_path):
    path = tmp_path / "fautif.py"
    path.write_text("from pathlib import Path\nPath('x').read_text()\nopen('x')\n'a'.strip()\n")
    assert list(file_accesses(path)) == [2, 3]


def test_the_rule_sees_a_forbidden_relative_import(tmp_path, monkeypatch):
    """The check itself: an architecture test that sees nothing protects against nothing."""
    fake = tmp_path / "dcipher"
    (fake / "domain" / "trip").mkdir(parents=True)
    path = fake / "domain" / "trip" / "fautif.py"
    path.write_text(
        "from ...web.http.route import Route\nfrom . import voisin\nfrom ..signals.decoder import Decoder\n"
    )
    monkeypatch.setitem(globals(), "SRC", fake)
    assert list(imports_of(path, "domain")) == [
        ("dcipher.web.http.route", 1),
        ("dcipher.domain.trip.voisin", 2),
        ("dcipher.domain.signals.decoder", 3),
    ]
    assert [permitted(module, "domain") for module, _ in imports_of(path, "domain")] == [False, True, True]


def test_the_command_line_only_knows_the_composition():
    """It names the command modules and loads them; of the rest, only the errors to explain."""
    modules = {module for module, _ in imports_of(SRC / "cli.py", "")}
    internal = {module for module in modules if module.startswith("dcipher.")}
    assert internal == {
        "dcipher.__version__",
        "dcipher.cli_error",
        "dcipher.infrastructure.definitions",
    }


def test_the_version_covers_all_the_code_that_shapes_a_trip_file():
    """A calculation left out would leave old trip files in use after a correction: every module that the making of a
    trip reaches is in TRIP_CODE, or among those that cannot change a trip file."""
    covered = {path.resolve() for path in recorded_trips.modules_among(recorded_trips.TRIP_CODE)}
    to_visit, visited = [SRC / "application/trips.py", SRC / "web/dashboard/answers.py"], set()
    while to_visit:
        path = to_visit.pop()
        if path in visited:
            continue
        visited.add(path)
        for module, _ in imports_of(path, ""):
            target = SRC.joinpath(*module.split(".")[1:]).with_suffix(".py")
            if module.startswith("dcipher.") and target.is_file():
                to_visit.append(target)
    outside = {str(path.relative_to(SRC)) for path in visited if path.resolve() not in covered}
    # The cutting chooses the records of a trip; the HTTP classes carry an answer without shaping it.
    assert outside <= {"domain/cutting.py", "web/http/cache.py", "web/http/messages.py"}


def without_module(monkeypatch, absent, *to_reload):
    monkeypatch.setitem(sys.modules, absent, None)
    for name in to_reload:
        monkeypatch.delitem(sys.modules, name, raising=False)


def test_without_python_can_the_commands_of_the_bus_are_absent(monkeypatch):
    """The NAS image does not need python-can: dashboard and reception must start without it."""
    without_module(monkeypatch, "can", "dcipher.logger.commands", "dcipher.logger.recorder")
    chosen = cli.build_parser()._subparsers._group_actions[0].choices
    assert {"dash", "ingest", "board", "build"} <= set(chosen)
    assert not {"record", "identify", "sim", "dids"} & set(chosen)


def test_another_missing_dependency_stays_an_error(monkeypatch):
    without_module(monkeypatch, "dcipher.board.commands")
    with pytest.raises(ModuleNotFoundError):
        cli.build_parser()
