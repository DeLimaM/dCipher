"""Boundaries between modules: a forbidden import fails the tests, even if it would work."""

import ast
import sys
from pathlib import Path

import pytest

from dcipher import cli

SRC = Path(__file__).resolve().parents[1] / "src" / "dcipher"
ALLOWED = {
    "core": {"core"},
    "logger": {"core", "logger"},
    "viewer": {"core", "viewer"},
    "server": {"core", "viewer", "server"},
    "board": {"core", "board"},
    # Layers: an import only goes inwards, towards the rules.
    "domain": {"domain"},
    "application": {"domain", "application"},
    "infrastructure": {"domain", "application", "infrastructure"},
    "web": {"domain", "application", "web"},
}
LAYERS = ("domain", "application", "infrastructure", "web")
# The code outside the layers uses them, never the other way round.
OUTSIDE = ("core", "logger", "viewer", "server", "board")
# Libraries reserved for one module: this is where the rule "only logger reaches the bus" becomes checkable.
RESERVED = {"can": {"logger"}, "serial": {"board"}}
# Among the layers: files and databases belong to `infrastructure`, the HTTP server to `web`.
LAYER_RESERVED = {"sqlite3": "infrastructure", "yaml": "infrastructure", "http.server": "web"}
HTTP_SERVER_FOLDER = "web/http/"  # the only one of `web` that knows the HTTP server
FILE_ACCESS = {"open", "read_text", "write_text", "read_bytes", "write_bytes"}
# Safety rule read again by the firmware: functions over tables, one source for both.
FUNCTION_MODULES = {"domain/signals/whitelist.py"}
# Content received from the network: the only untyped dictionary of the inner layers.
UNTYPED_ALLOWED = {"domain/board/status_block.py"}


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
    target = internal_package(module)
    return target is None or target in ALLOWED[package] or (package in OUTSIDE and target in LAYERS)


def layer_files():
    """The files of the layers, packages' `__init__.py` left out: (path, layer)."""
    return [(path, layer) for layer in LAYERS for path in modules_of(layer) if path.name != "__init__.py"]


def class_files():
    """Those of the layers that must hold one class."""
    return [(path, layer) for path, layer in layer_files() if str(path.relative_to(SRC)) not in FUNCTION_MODULES]


def class_file_faults(path):
    """What keeps a file from being "one class, named like the file"."""
    body = ast.parse(path.read_text(encoding="utf-8")).body
    classes = [node.name for node in body if isinstance(node, ast.ClassDef)]
    functions = [node.name for node in body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    faults = [f"free function {name}" for name in functions]
    if len(classes) != 1:
        return [*faults, f"{len(classes)} classes: {', '.join(classes)}"]
    if classes[0].lower() != path.stem.replace("_", ""):
        faults.append(f"class {classes[0]} in {path.name}")
    return faults


def file_accesses(path):
    """Lines that open, read or write a file."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name in FILE_ACCESS:
                yield node.lineno


def internal_package(module):
    parts = module.split(".")
    return parts[1] if parts[0] == "dcipher" and len(parts) > 1 and parts[1] in ALLOWED else None


def test_tous_les_modules_sont_couverts_par_la_regle():
    presents = {p.name for p in SRC.iterdir() if p.is_dir() and p.name != "__pycache__"}
    assert presents == set(ALLOWED)


@pytest.mark.parametrize("package", sorted(ALLOWED))
def test_un_module_n_importe_que_ce_qui_lui_est_permis(package):
    fautes = []
    for path in modules_of(package):
        for module, line in imports_of(path, package):
            if not permitted(module, package):
                fautes.append(f"{path.relative_to(SRC)}:{line} → {module}")
    assert not fautes, fautes


@pytest.mark.parametrize("package", sorted(ALLOWED))
def test_bibliotheques_reservees(package):
    fautes = []
    for path in modules_of(package):
        for module, line in imports_of(path, package):
            racine = module.split(".")[0]
            if racine in RESERVED and package not in RESERVED[racine]:
                fautes.append(f"{path.relative_to(SRC)}:{line} → {module}")
    assert not fautes, fautes


@pytest.mark.parametrize("package", sorted(set(ALLOWED) - {"logger"}))
def test_aucune_socket_can_hors_du_logger(package):
    for path in modules_of(package):
        assert "AF_CAN" not in path.read_text(encoding="utf-8"), path


def test_un_fichier_des_couches_porte_une_seule_classe_a_son_nom():
    fautes = {str(path.relative_to(SRC)): found for path, _ in class_files() if (found := class_file_faults(path))}
    assert not fautes, fautes


def test_fichiers_bases_et_serveur_http_chacun_dans_sa_couche():
    fautes = []
    for path, layer in layer_files():
        for module, line in imports_of(path, layer):
            if LAYER_RESERVED.get(module, layer) != layer:
                fautes.append(f"{path.relative_to(SRC)}:{line} → {module}")
            if module == "http.server" and not str(path.relative_to(SRC)).startswith(HTTP_SERVER_FOLDER):
                fautes.append(f"{path.relative_to(SRC)}:{line} → {module}")
        if layer != "infrastructure":
            fautes += [f"{path.relative_to(SRC)}:{line} → file access" for line in file_accesses(path)]
    assert not fautes, fautes


def test_pas_de_dictionnaire_anonyme_dans_les_regles_ni_les_actions():
    fautes = [
        str(path.relative_to(SRC))
        for path, layer in layer_files()
        if layer in ("domain", "application") and "dict[str, Any]" in path.read_text(encoding="utf-8")
    ]
    assert set(fautes) <= UNTYPED_ALLOWED, fautes


@pytest.mark.parametrize(
    ("package", "module", "permis"),
    [
        ("domain", "dcipher.application.board.save_board_status", False),
        ("application", "dcipher.infrastructure.files.atomic_file", False),
        ("infrastructure", "dcipher.web.reception.device_controller", False),
        ("web", "dcipher.infrastructure.board.wake_journal", False),
        ("web", "dcipher.domain.board.board_status", True),
        ("web", "dcipher.web.http.route", True),
        ("web", "dcipher.core.tripstore", False),
        ("domain", "dcipher.core.firmware", False),
        ("domain", "json", True),
    ],
)
def test_la_regle_refuse_un_import_qui_remonte_les_couches(package, module, permis):
    assert permitted(module, package) is permis


def test_la_regle_detecte_un_fichier_a_deux_classes(tmp_path):
    fichier = tmp_path / "wake_journal.py"
    for contenu, fautes in (
        ("X = 1\nclass WakeJournal:\n    pass\n", []),
        ("class WakeJournal:\n    pass\nclass Other:\n    pass\n", ["2 classes: WakeJournal, Other"]),
        ("class Journal:\n    pass\n", ["class Journal in wake_journal.py"]),
        ("def read():\n    pass\n", ["free function read", "0 classes: "]),
    ):
        fichier.write_text(contenu)
        assert class_file_faults(fichier) == fautes
    fichier.write_text("from pathlib import Path\nPath('x').read_text()\nopen('x')\n'a'.strip()\n")
    assert list(file_accesses(fichier)) == [2, 3]


def test_la_regle_detecte_un_import_relatif_interdit(tmp_path, monkeypatch):
    """The check itself: an architecture test that sees nothing protects against nothing."""
    faux = tmp_path / "dcipher"
    (faux / "core").mkdir(parents=True)
    fichier = faux / "core" / "fautif.py"
    fichier.write_text("from ..logger.recorder import Recorder\nfrom . import voisin\nfrom .decoder import Event\n")
    monkeypatch.setitem(globals(), "SRC", faux)
    assert list(imports_of(fichier, "core")) == [
        ("dcipher.logger.recorder", 1),
        ("dcipher.core.voisin", 2),
        ("dcipher.core.decoder", 3),
    ]
    assert internal_package("dcipher.logger.recorder") == "logger"
    assert internal_package("os.path") is None


def sans_module(monkeypatch, absent, *a_recharger):
    monkeypatch.setitem(sys.modules, absent, None)
    for nom in a_recharger:
        monkeypatch.delitem(sys.modules, nom, raising=False)


def test_sans_python_can_les_commandes_du_bus_sont_absentes(monkeypatch):
    """The NAS image does not need python-can: dashboard and reception must start without it."""
    sans_module(monkeypatch, "can", "dcipher.logger.commands", "dcipher.logger.recorder")
    choix = cli.build_parser()._subparsers._group_actions[0].choices
    assert {"dash", "ingest", "board", "redecode"} <= set(choix)
    assert not {"record", "identify", "sim", "dids"} & set(choix)


def test_une_autre_dependance_manquante_reste_une_erreur(monkeypatch):
    sans_module(monkeypatch, "dcipher.board.commands")
    with pytest.raises(ModuleNotFoundError):
        cli.build_parser()
