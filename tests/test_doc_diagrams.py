"""The UML diagrams of the documentation against the code: a class, an operation or a link that changed fails.

Class and package diagrams are written by `tools/uml.py`; sequence diagrams are written by hand and checked here.
"""

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
PAGES = [ROOT / "README.md", *sorted(DOCS.rglob("*.md"))]
EVERY_PAGE = [
    *PAGES,
    *sorted(page for part in ("firmware", "contract", "deploy") for page in (ROOT / part).rglob("*.md")),
]
BLOCK = re.compile(r"^```mermaid\n(.*?)^```", re.S | re.M)
DOC_LINK = re.compile(r"\]\((?!https?:)([^)#\s]*)(?:#([^)\s]+))?\)")

# A source file named in a page or a diagram; programs, images and files made at run time have other endings.
SOURCE_FILE = re.compile(
    r"(?<![\w/.*~$-])((?:[\w.-]+/)*[\w.-]+\.(?:c|h|py|js|mjs|sh|md|yaml|css|html|csv|patch|def))(?![\w/*])"
)
OF_OTHER_PROJECTS = {"hw_config.h"}  # the factory firmware of the WiCAN

PARTICIPANT = re.compile(r"^(?:participant|actor) (\w+)(?: as (.+))?$")
PARTICIPANT_LINE = re.compile(r"participant .+")
MESSAGE = re.compile(r"^(\w+)(->>|-->>|-\))(\w+): (.+)$")
CALL = re.compile(r"^(\w+)\((.*)\)$")
REQUEST = re.compile(r"^(GET|PUT|POST) /api/")
FRAGMENT = re.compile(r"^(alt|else|opt|loop|Note) .+|^(else|end)$")


def load_tool():
    spec = importlib.util.spec_from_file_location("uml", ROOT / "tools" / "uml.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["uml"] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


uml = load_tool()
CODE = uml.Uml()


def blocks():
    """Every diagram: (page, text)."""
    return [(page.relative_to(ROOT), text) for page in PAGES for text in BLOCK.findall(page.read_text("utf-8"))]


def in_code(participant):
    """The class (`:TripCutter`) or the module (`domain/dating.py`) a participant stands for, None for anyone else."""
    return participant.removeprefix(":") if participant.startswith(":") or participant.endswith(".py") else None


def class_sequences():
    """Sequences between classes and modules of the code."""
    return [
        (page, text)
        for page, text in blocks()
        if "sequenceDiagram\n" in text and any(in_code(name) for name in re.findall(r"participant \w+ as (.+)", text))
    ]


def method_of(name, operation):
    return next((method for method in CODE.classes[name].methods if method.name == operation), None)


def call_fault(caller, target, text):
    """What is wrong in a message received by the class or the module `target`."""
    if caller is None:
        return None if REQUEST.match(text) else f"not a request: {text}"
    if text == "«create»":
        return None if target in CODE.classes[caller].used else f"{caller} does not create {target}"
    if not (call := CALL.match(text)):
        return f"not an operation: {text}"
    if (method := method_of(target, call[1])) is None:
        return f"{target} has no {call[1]}"
    names, _ = CODE.classes[target].operation(method)
    given = [name for name in call[2].split(", ") if name]
    if (
        given != names and given != names[: len(names) - len(method.args.kwonlyargs)]
    ):  # those given by name may be left out
        return f"{target}.{text}: {names} in the code"
    source = uml.ast.unparse(CODE.classes[caller].node)
    called = f"{call[1]}(" if target.endswith(".py") else f".{call[1]}("
    # Whoever receives a function does not name the operation behind it.
    return None if called in source or "Callable" in source or given_functions(caller) else f"{caller}: no {text}"


def given_functions(name):
    return any(attribute.type.startswith("Callable") for attribute in CODE.classes[name].attributes)


def sequence_faults(diagram):
    """What a sequence says that the code does not."""
    objects, faults = {}, []
    for line in filter(None, (line.strip() for line in diagram.partition("sequenceDiagram\n")[2].splitlines())):
        if match := PARTICIPANT.match(line):
            name = (match[2] or match[1]).strip()
            objects[match[1]] = known = in_code(name)
            if known and known not in CODE.classes:
                return [f"unknown: {known}"]
        elif match := MESSAGE.match(line):
            caller, arrow, target, text = match.groups()
            if not {caller, target} <= set(objects):
                faults.append(f"unknown object: {line}")
            elif arrow != "-->>" and objects[target] and (fault := call_fault(objects[caller], objects[target], text)):
                faults.append(fault)
        elif not FRAGMENT.match(line):
            faults.append(f"not understood: {line}")
    return faults


def test_les_schemas_generes_sont_a_jour():
    perimes = [
        str(page.relative_to(ROOT)) for page in PAGES if uml.redrawn(text := page.read_text("utf-8"), CODE) != text
    ]
    assert not perimes, f"python tools/uml.py: {perimes}"


def test_aucun_schema_de_classes_n_est_ecrit_a_la_main():
    fautes = [str(page) for page, text in blocks() if "classDiagram" in text and not text.startswith("%% uml classes")]
    assert not fautes, fautes


def test_chaque_classe_chaque_module_et_chaque_paquet_ont_leur_schema():
    detaillees = set()
    # The view of the layers is enough for the assembly, which imports them all, and for what imports nothing.
    paquets = {"composition", *(name for name, imported in CODE.imports.items() if not imported)}
    for _, text in blocks():
        if match := uml.SPEC.match(text.splitlines()[0]):
            kind, _, asked = match.groups()
            if kind == "classes":
                detaillees |= set(CODE.expand(asked.partition("|")[0]))
            elif kind == "packages":
                paquets.add(asked)
    assert set(CODE.classes) <= detaillees, set(CODE.classes) - detaillees
    assert set(CODE.imports) <= paquets, set(CODE.imports) - paquets


def test_les_sequences_disent_vrai():
    sequences = class_sequences()
    assert sequences
    fautes = {
        f"{page} {PARTICIPANT_LINE.search(text)[0]}": found
        for page, text in sequences
        if (found := sequence_faults(text))
    }
    assert not fautes, fautes


def anchors_of(page):
    """Anchors GitHub gives to the headings of a page."""
    titles = re.findall(r"^#+ (.+)$", page.read_text(encoding="utf-8"), re.M)
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}


def test_les_liens_entre_pages_menent_quelque_part():
    fautes = []
    for page in EVERY_PAGE:
        for path, anchor in DOC_LINK.findall(page.read_text(encoding="utf-8")):
            target = (page.parent / path).resolve() if path else page
            if not target.exists() or (anchor and anchor not in anchors_of(target)):
                fautes.append(f"{page.relative_to(ROOT)} → {path}#{anchor}")
    assert not fautes, fautes


def files_of_the_repository():
    """Every file, as `/path/from/the/root`, hidden folders left out."""
    return {
        f"/{path.relative_to(ROOT)}"
        for part in ROOT.iterdir()
        if not part.name.startswith(".")
        for path in ([part] if part.is_file() else part.rglob("*"))
    }


def missing_files(text, files):
    """Source files a text names, by their name or the end of their path, that the repository does not hold."""
    names = {name.removeprefix("./").replace("../", "") for name in SOURCE_FILE.findall(text)} - OF_OTHER_PROJECTS
    return sorted(name for name in names if not any(path.endswith(f"/{name}") for path in files))


def test_les_fichiers_cites_existent():
    files = files_of_the_repository()
    fautes = {
        str(page.relative_to(ROOT)): found
        for page in EVERY_PAGE
        if (found := missing_files(page.read_text(encoding="utf-8"), files))
    }
    assert not fautes, fautes


@pytest.mark.parametrize(
    ("texte", "manquants"),
    [
        ("`domain/dating.py`, `dating.py`", []),
        ("`core/dating.py`", ["core/dating.py"]),
        ("A[main.c<br/>vanished.c]", ["vanished.c"]),
        ("[`x`](../docs/nas/dating.md#rules)", []),
        ("`board*.c`, `values.txt`, `hw_config.h`", []),
    ],
)
def test_le_controle_des_fichiers_cites_voit_un_absent(texte, manquants):
    assert missing_files(texte, {"/src/dcipher/domain/dating.py", "/docs/nas/dating.md", "/main.c"}) == manquants


@pytest.mark.parametrize(
    ("message", "faute"),
    [
        ("C->>A: receive(card, first, body)", []),
        ("C->>A: receive(card)", ["ArchiveStore.receive(card): ['card', 'first', 'body'] in the code"]),
        ("C->>A: vanished()", ["ArchiveStore has no vanished"]),
        ("K->>D: date_trip(trip, arrival, calibration)", []),
        (
            "K->>D: date_trip(trip)",
            ["domain/dating.py.date_trip(trip): ['trip', 'arrival', 'calibration'] in the code"],
        ),
        ("P->>D: date_trip(trip, arrival, calibration)", ["TripCutter: no date_trip(trip, arrival, calibration)"]),
        ("participant V as domain/vanished.py", ["unknown: domain/vanished.py"]),
        ("C->>A: keeps the sectors", ["not an operation: keeps the sectors"]),
        ("C->>A: «create»", ["CutArchive does not create ArchiveStore"]),
        ("B->>A: PUT /api/archive", []),
        ("B->>A: hello", ["not a request: hello"]),
        ("A-->>C: ArchiveResult", []),
        ("X->>A: receive(card, first, body)", ["unknown object: X->>A: receive(card, first, body)"]),
        ("C=>A: receive(card)", ["not understood: C=>A: receive(card)"]),
        ("participant V as :Vanished", ["unknown: Vanished"]),
    ],
)
def test_le_controle_des_sequences_voit_une_erreur(message, faute):
    objets = "actor B as Board\nparticipant C as :CutArchive\nparticipant A as :ArchiveStore\n"
    objets += "participant K as :ReceptionStorage\nparticipant P as :TripCutter\nparticipant D as domain/dating.py"
    assert sequence_faults(f"sequenceDiagram\n{objets}\n{message}\n") == faute


def test_le_generateur_refuse_ce_qu_il_ne_connait_pas():
    for spec in ("%% uml objects: web", "%% uml classes: Vanished", "%% uml packages: vanished"):
        with pytest.raises((ValueError, KeyError)):
            CODE.draw(spec)
