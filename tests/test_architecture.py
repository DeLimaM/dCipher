"""Les frontières entre modules : un import interdit fait échouer les tests, même s'il fonctionnerait."""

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
    "sync": {"core", "sync"},
}
# Bibliothèques réservées à un module : c'est ici que la règle « seul logger atteint le bus » devient vérifiable.
RESERVED = {"can": {"logger"}, "cairocffi": {"server"}, "serial": {"sync"}}


def modules_of(package):
    return sorted((SRC / package).rglob("*.py"))


def imports_of(path, package):
    """Chaque import du fichier : (module absolu, ligne)."""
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
            target = internal_package(module)
            if target is not None and target not in ALLOWED[package]:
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


def test_la_regle_detecte_un_import_relatif_interdit(tmp_path, monkeypatch):
    """Le contrôle lui-même : un test d'architecture qui ne voit rien ne protège de rien."""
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
    """L'image du NAS n'a pas besoin de python-can : tableau de bord et réception doivent démarrer sans lui."""
    sans_module(monkeypatch, "can", "dcipher.logger.commands", "dcipher.logger.recorder")
    choix = cli.build_parser()._subparsers._group_actions[0].choices
    assert {"dash", "ingest", "sync", "board", "redecode"} <= set(choix)
    assert not {"record", "identify", "sim", "dids"} & set(choix)


def test_une_autre_dependance_manquante_reste_une_erreur(monkeypatch):
    sans_module(monkeypatch, "dcipher.sync.commands")
    with pytest.raises(ModuleNotFoundError):
        cli.build_parser()
