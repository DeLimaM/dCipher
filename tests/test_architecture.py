"""Boundaries between modules: a forbidden import fails the tests, even if it would work."""

import ast
import sys
from pathlib import Path

import pytest

from dcipher import cli
from dcipher.composition import recorded_trips
from dcipher.infrastructure.tripcache import modules_among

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
IDENTITY = {"dcipher.__version__", "dcipher.build_id"}  # which code is running: everyone may say it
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


def test_tous_les_modules_sont_couverts_par_la_regle():
    presents = {p.parent.name for p in SRC.glob("*/__init__.py")}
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


def test_fichiers_bases_et_serveur_http_chacun_dans_sa_couche():
    fautes = []
    for path, layer in layer_files():
        for module, line in imports_of(path, layer):
            if LAYER_RESERVED.get(module, layer) != layer:
                fautes.append(f"{path.relative_to(SRC)}:{line} → {module}")
            if module == "http.server" and not str(path.relative_to(SRC)).startswith(HTTP_SERVER_FOLDER):
                fautes.append(f"{path.relative_to(SRC)}:{line} → {module}")
        if layer not in ("infrastructure", "composition"):
            fautes += [f"{path.relative_to(SRC)}:{line} → file access" for line in file_accesses(path)]
    assert not fautes, fautes


def test_un_module_reste_court():
    lignes = {str(path.relative_to(SRC)): path.read_text("utf-8").count("\n") for path, _ in layer_files()}
    assert not {name: n for name, n in lignes.items() if n > LONGEST_MODULE and name not in TABLES}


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
        ("logger", "dcipher.infrastructure.sessions.recording", True),
        ("logger", "dcipher.web.http.messages", False),
        ("board", "dcipher.cli_error", True),
        ("domain", "dcipher.old_package.module", False),
        ("domain", "json", True),
    ],
)
def test_la_regle_refuse_un_import_qui_remonte_les_couches(package, module, permis):
    assert permitted(module, package) is permis


def test_la_regle_detecte_un_acces_aux_fichiers(tmp_path):
    fichier = tmp_path / "fautif.py"
    fichier.write_text("from pathlib import Path\nPath('x').read_text()\nopen('x')\n'a'.strip()\n")
    assert list(file_accesses(fichier)) == [2, 3]


def test_la_regle_detecte_un_import_relatif_interdit(tmp_path, monkeypatch):
    """The check itself: an architecture test that sees nothing protects against nothing."""
    faux = tmp_path / "dcipher"
    (faux / "domain" / "trip").mkdir(parents=True)
    fichier = faux / "domain" / "trip" / "fautif.py"
    fichier.write_text(
        "from ...web.http.route import Route\nfrom . import voisin\nfrom ..signals.decoder import Decoder\n"
    )
    monkeypatch.setitem(globals(), "SRC", faux)
    assert list(imports_of(fichier, "domain")) == [
        ("dcipher.web.http.route", 1),
        ("dcipher.domain.trip.voisin", 2),
        ("dcipher.domain.signals.decoder", 3),
    ]
    assert [permitted(module, "domain") for module, _ in imports_of(fichier, "domain")] == [False, True, True]


def test_la_ligne_de_commande_ne_connait_que_l_assemblage():
    """It names the command modules and loads them; of the rest, only the errors to explain."""
    modules = {module for module, _ in imports_of(SRC / "cli.py", "")}
    internes = {module for module in modules if module.startswith("dcipher.")}
    assert internes == {
        "dcipher.__version__",
        "dcipher.cli_error",
        "dcipher.infrastructure.definitions",
    }


def test_l_empreinte_couvre_tout_le_code_qui_faconne_les_reponses():
    """A calculation left out would keep serving old results after a correction: every module the answers reach is in
    ANSWER_CODE, or among those that cannot change a stored answer."""
    couverts = {path.resolve() for path in modules_among(SRC / code for code in recorded_trips.ANSWER_CODE)}
    a_voir, vus = (
        [SRC / "web/dashboard/answers.py", SRC / "infrastructure/sessions/trip_repository.py"],
        set(),
    )
    while a_voir:
        path = a_voir.pop()
        if path in vus:
            continue
        vus.add(path)
        for module, _ in imports_of(path, ""):
            cible = SRC.joinpath(*module.split(".")[1:]).with_suffix(".py")
            if module.startswith("dcipher.") and cible.is_file():
                a_voir.append(cible)
    hors = {str(path.relative_to(SRC)) for path in vus if path.resolve() not in couverts}
    # Definitions and statuses are in the key of each answer; HTTP classes carry an answer without shaping it.
    assert {path for path in hors if not path.startswith(("domain/signals/", "web/http/"))} == set()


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
