"""UML diagrams of the documentation, drawn from the code of the NAS.

Usage: python tools/uml.py          rewrites the diagrams of docs/
A Mermaid block of a page starts with the line that says what it shows; the script writes the rest:

    %% uml classes TB: domain/dating | TripTime     in detail (a package: all that it holds) | name only
    %% uml layers                                   the layers and their imports
    %% uml packages TB: web/http                    a package and those it imports
    %% uml inside LR: web                           the packages of a layer and the imports between them

Class diagrams follow UML: an attribute that holds a shown class is an association with its role and multiplicity (a
composition if the class creates it itself); what a method creates or calls is a dependency; a class that has every
operation of an interface realises it. A package is a folder of a layer, or a module directly in it. The functions of a
module are the operations of a box «module», named by its path (`domain/dating.py`). What belongs to another package
carries its qualified name (`domain::dating::TripTime`).
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "dcipher"
DOCS = ROOT / "docs"
LAYERS = ("composition", "web", "infrastructure", "application", "domain")
SPEC = re.compile(r"^%% uml (classes|layers|packages|inside)(?: (TB|LR))?(?:: (.*))?$")
BLOCK = re.compile(r"(^```mermaid\n)(%% uml [^\n]*\n)(.*?)(^```)", re.S | re.M)
SETTINGS = (  # `state`: where Mermaid reads the spacing of class diagrams
    '%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%'
)
MANY = re.compile(r"^(list|tuple|dict|set|frozenset|deque|OrderedDict|Iterable|Iterator|Sequence|Mapping)\b")
LONGEST_OPERATION = 44  # beyond that, the types of the parameters are left out: the box would be too wide


@dataclass(frozen=True)
class Attribute:
    """What a class holds: its name, its type as written, whether the class creates it."""

    name: str
    type: str
    created: bool = False

    @property
    def role(self) -> str:
        """Name with its UML visibility."""
        return ("-" if self.name.startswith("_") else "+") + self.name.lstrip("_")

    @property
    def multiplicity(self) -> str:
        """How many objects the attribute holds."""
        if MANY.match(self.type):
            return "*"
        return "0..1" if "None" in self.type else "1"


@dataclass
class ClassInfo:
    """One class of the code, read from its syntax tree."""

    name: str
    package: str
    node: ast.ClassDef | ast.Module
    module: ast.Module
    bases: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.bases = [ast.unparse(base) for base in self.node.bases] if isinstance(self.node, ast.ClassDef) else []

    @property
    def key(self) -> str:
        """What names the box inside a diagram."""
        return _id(self.name.removesuffix(".py"))

    def label(self, home: str) -> str:
        """What the box shows in a diagram about the package `home`."""
        if self.name.endswith(".py"):
            qualified = self.name.removesuffix(".py").replace("/", "::")
            return qualified.removeprefix(self.package.rpartition("/")[0].replace("/", "::") + "::")
        return self.name if self.package == home else self.package.replace("/", "::") + "::" + self.name

    @property
    def keyword(self) -> str | None:
        """UML keyword above the name."""
        if "Protocol" in self.bases:
            return "interface"
        return "enumeration" if {"Enum", "StrEnum"} & set(self.bases) else None

    @cached_property
    def methods(self) -> list[ast.FunctionDef]:
        """Functions of the class."""
        return [node for node in self.node.body if isinstance(node, ast.FunctionDef)]

    @cached_property
    def aliases(self) -> dict[str, str]:
        """Names the module gives to function types."""
        return {
            node.targets[0].id: ast.unparse(node.value)
            for node in self.module.body
            if isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and ast.unparse(node.value).startswith("Callable")
        }

    @cached_property
    def attributes(self) -> list[Attribute]:
        """Attributes declared in the class, or set by its methods."""
        found: dict[str, Attribute] = {}
        for node in self.node.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                found[node.target.id] = Attribute(node.target.id, self._type(node.annotation))
        for method in self.methods:
            given = {arg.arg: arg.annotation for arg in [*method.args.args, *method.args.kwonlyargs] if arg.annotation}
            for inner in ast.walk(method):
                for attribute in self._set_by(inner, given):
                    found.setdefault(attribute.name, attribute)
        return list(found.values())

    def _type(self, annotation: ast.expr) -> str:
        text = ast.unparse(annotation).replace("'", "")
        return self.aliases.get(text, text)

    def _set_by(self, node: ast.AST, given: dict[str, ast.expr]) -> list[Attribute]:
        if isinstance(node, ast.AnnAssign):
            name = _self_attribute(node.target)
            return [Attribute(name, self._type(node.annotation), _creates(node.value))] if name else []
        if not isinstance(node, ast.Assign):
            return []
        found = []
        for target in node.targets:
            pairs = [(target, node.value)]
            if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                pairs = list(zip(target.elts, node.value.elts, strict=True))
            for left, value in pairs:
                name = _self_attribute(left)
                if name is None:
                    continue
                if isinstance(value, ast.Name) and value.id in given:
                    found.append(Attribute(name, self._type(given[value.id])))
                elif isinstance(value, ast.Call) and (made := _called_class(value)):
                    found.append(Attribute(name, made, created=True))
        return found

    def operation(self, method: ast.FunctionDef) -> tuple[list[str], str]:
        """Names of the parameters, and type returned."""
        decorators = {ast.unparse(decorator) for decorator in method.decorator_list}
        arguments = method.args.args if "staticmethod" in decorators else method.args.args[1:]
        returned = self._type(method.returns) if method.returns else ""
        return [arg.arg for arg in [*arguments, *method.args.kwonlyargs]], "" if returned == "None" else returned

    def members(self, shown: list[ClassInfo]) -> list[str]:
        """Public attributes and operations, and the functions the class receives, as UML writes them.

        An attribute that holds one of the classes `shown` is left out: the diagram draws it as an association.
        """
        lines = []
        for attribute in self.attributes:
            if any(_names(attribute.type, other) for other in shown if other is not self):
                continue
            if not attribute.name.startswith("_") or attribute.type.startswith("Callable"):
                lines.append(f"{attribute.role}: {attribute.type}")
        if self.keyword == "enumeration":
            return [ast.unparse(n.targets[0]) for n in self.node.body if isinstance(n, ast.Assign)] + lines
        for method in self.methods:
            if not method.name.startswith("_"):
                lines.append(self._member(method))
        return lines

    def _member(self, method: ast.FunctionDef) -> str:
        names, returned = self.operation(method)
        decorators = {ast.unparse(decorator) for decorator in method.decorator_list}
        if decorators & {"property", "cached_property"}:
            return f"+{method.name}: {returned}"
        types = {arg.arg: arg.annotation for arg in [*method.args.args, *method.args.kwonlyargs]}
        typed = [f"{name}: {self._type(kind)}" if (kind := types[name]) else name for name in names]
        text = f"+{method.name}({', '.join(typed)}) {returned}".rstrip()
        if len(text) > LONGEST_OPERATION:
            text = f"+{method.name}({', '.join(names)}) {returned}".rstrip()
        return text + ("$" if decorators & {"staticmethod", "classmethod"} else "")

    @cached_property
    def operations(self) -> dict[str, tuple[list[str], str]]:
        """Public operations and properties: parameters and type returned."""
        return {method.name: self.operation(method) for method in self.methods if not method.name.startswith("_")}

    def realises(self, interface: ClassInfo) -> bool:
        """Whether the class has every operation of the interface."""
        if self.keyword or interface.keyword != "interface" or any(_names(a.type, interface) for a in self.attributes):
            return False
        mine = self.operations
        values = {attribute.name for attribute in self.attributes}
        return all(
            (name in values and not names) or (name in mine and mine[name][0] == names and _agree(mine[name][1], kind))
            for name, (names, kind) in interface.operations.items()
        )

    @cached_property
    def used(self) -> dict[str, str]:
        """Classes named in the bodies of the methods: `create` if called, otherwise `use`."""
        found: dict[str, str] = {}
        for method in self.methods:
            for statement in method.body:
                for node in ast.walk(statement):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                        found[node.func.id] = "create"
                    elif isinstance(node, ast.Name):
                        found.setdefault(node.id, "use")
        return found

    @cached_property
    def signature_types(self) -> set[str]:
        """Classes named in the types of the operations."""
        text = " ".join(
            ast.unparse(kind)
            for method in self.methods
            for kind in [*(arg.annotation for arg in [*method.args.args, *method.args.kwonlyargs]), method.returns]
            if kind is not None
        )
        return set(re.findall(r"\w+", text))


class ModuleInfo(ClassInfo):
    """The functions of one module, shown as one box: its operations are the public ones."""

    keyword = "module"
    attributes: ClassVar[list[Attribute]] = []

    def __post_init__(self) -> None:
        """No base to read."""

    @cached_property
    def methods(self) -> list[ast.FunctionDef]:
        """Functions of the module."""
        return [node for node in self.module.body if isinstance(node, ast.FunctionDef)]

    def operation(self, method: ast.FunctionDef) -> tuple[list[str], str]:
        """Names of the parameters, and type returned."""
        returned = self._type(method.returns) if method.returns else ""
        names = [arg.arg for arg in [*method.args.args, *method.args.kwonlyargs]]
        return names, "" if returned == "None" else returned


def package_of(path: Path) -> str:
    """The package of a module: the folder of its layer that holds it, or itself; `composition` is one package."""
    layer, *inner = path.relative_to(SRC).with_suffix("").parts
    return layer if layer == "composition" else f"{layer}/{inner[0]}"


def _self_attribute(target: ast.expr | None) -> str | None:
    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
        return target.attr
    return None


def _called_class(call: ast.Call) -> str | None:
    """Class whose constructor, or class method, makes the object."""
    function = call.func.value if isinstance(call.func, ast.Attribute) else call.func
    return function.id if isinstance(function, ast.Name) and function.id[:1].isupper() else None


def _creates(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Call) and _called_class(value) is not None


def _names(text: str, info: ClassInfo) -> bool:
    return not text.startswith("Callable") and re.search(rf"\b{info.name}\b", text) is not None


def _agree(mine: str, expected: str) -> bool:
    """Whether a type returned suits the interface: same classes, whatever the container."""
    classes = re.compile(r"\b[A-Z]\w+")
    general = {"Iterable", "Iterator", "Sequence", "Mapping", "None", "Self", "Any"}
    return set(classes.findall(mine)) - general == set(classes.findall(expected)) - general


def read_code() -> dict[str, ClassInfo]:
    """The classes of the NAS by name, and the modules that hold public functions by path."""
    found = {}
    for layer in LAYERS:
        for path in sorted((SRC / layer).rglob("*.py")):
            module = ast.parse(path.read_text(encoding="utf-8"))
            package, name = package_of(path), str(path.relative_to(SRC))
            for node in module.body:
                if isinstance(node, ast.ClassDef):
                    found[node.name] = ClassInfo(node.name, package, node, module)
            functions = ModuleInfo(name, package, module, module)
            if functions.operations:
                found[name] = functions
    return found


def read_imports() -> dict[str, set[str]]:
    """Packages each package imports; `composition` is one of them."""
    found: dict[str, set[str]] = {}
    for layer in LAYERS:
        for path in sorted((SRC / layer).rglob("*.py")):
            here, package = path.relative_to(SRC).parts, package_of(path)
            if path.name == "__init__.py":
                continue
            imported = found.setdefault(package, set())
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom) and node.level and node.module:
                    target = [*here[: len(here) - node.level], *node.module.split(".")]
                    if len(target) < 2 or target[0] not in LAYERS:
                        continue
                    if (used := package_of(SRC.joinpath(*target))) != package:
                        imported.add(used)
    return found


class Uml:
    """Draws the diagrams asked by the pages."""

    def __init__(self) -> None:
        self.classes = read_code()
        self.imports = read_imports()

    def draw(self, spec: str) -> str:
        """The lines that follow the line `spec` of a block."""
        match = SPEC.match(spec)
        if match is None:
            raise ValueError(f"unknown diagram: {spec}")
        kind, direction, text = match.groups()
        if kind == "classes":
            detailed, _, named = (text or "").partition("|")
            return self._class_diagram(self.expand(detailed), self.expand(named), direction or "TB")
        if kind == "layers":
            return self._layers()
        return self._packages(text or "", direction or "TB", inside=kind == "inside")

    def expand(self, text: str) -> list[str]:
        """Names of the classes: a path stands for all those of the package."""
        names: list[str] = []
        for word in text.split():
            if word in self.imports:
                names += [info.name for info in self.classes.values() if info.package == word]
            elif word in self.classes:
                names.append(word)
            elif word.startswith("-") and word[1:] in names:
                names.remove(word[1:])
            else:
                raise ValueError(f"neither a package nor a class: {word}")
        return names

    def _class_diagram(self, detailed: list[str], named: list[str], direction: str) -> str:
        shown = [self.classes[name] for name in dict.fromkeys([*detailed, *named])]
        lines = [SETTINGS, "classDiagram", f"    direction {direction}"]
        home = shown[0].package
        for info in shown:
            label = info.label(home)
            name = info.key if label == info.key else f'{info.key}["{label}"]'
            content = [f"<<{info.keyword}>>"] if info.keyword else []
            content += info.members(shown) if info.name in detailed else []
            if content:
                lines += [f"    class {name} {{", *(f"        {line}" for line in content), "    }"]
            else:
                lines.append(f"    class {name}")
        return "\n".join([*lines, *(f"    {link}" for link in self._links(shown, set(detailed)))]) + "\n"

    def _links(self, shown: list[ClassInfo], detailed: set[str]) -> list[str]:
        links: dict[tuple[str, str], list[str]] = {}
        for user in shown:
            for other in shown:
                if user is not other and detailed & {user.name, other.name}:
                    found = self._link(user, other)
                    if found:
                        links[user.name, other.name] = found
        linked = {name for pair in links for name in pair}
        for other in shown:  # a class only named in signatures still has a user drawn, an interface if there is one
            if other.name in linked:
                continue
            users = [user for user in shown if user is not other and other.name in user.signature_types]
            if users:
                user = min(users, key=lambda info: info.keyword != "interface")
                links[user.name, other.name] = [f"{user.key} ..> {other.key} : «use»"]
        linked = {name for pair in links for name in pair}
        for user in shown:  # a class still alone: what its own signatures name
            if user.name not in linked:
                for other in shown:
                    if other is not user and other.name in user.signature_types:
                        links[user.name, other.name] = [f"{user.key} ..> {other.key} : «use»"]
        return [line for found in links.values() for line in found]

    @staticmethod
    def _link(user: ClassInfo, other: ClassInfo) -> list[str]:
        if other.name in user.bases:
            return [f"{other.key} <|-- {user.key}"]
        if user.realises(other):
            return [f"{other.key} <|.. {user.key}"]
        held = [attribute for attribute in user.attributes if _names(attribute.type, other)]
        if held:
            return [
                f'{user.key} {"*-->" if a.created else "-->"} "{a.multiplicity}" {other.key} : {a.role}' for a in held
            ]
        if other.name in user.used:
            return [f"{user.key} ..> {other.key} : «{user.used[other.name]}»"]
        if other.keyword == "module" and set(other.operations) & set(user.used):
            return [f"{user.key} ..> {other.key} : «use»"]
        return []

    def _layers(self) -> str:
        lines = ["flowchart TB"]
        for layer in LAYERS:
            lines += self._frame(layer, [package for package in self.imports if package.split("/")[0] == layer], 3)
        links = sorted(
            {
                (LAYERS.index(user.split("/")[0]), LAYERS.index(used.split("/")[0]))
                for user, imported in self.imports.items()
                for used in imported
                if user.split("/")[0] != used.split("/")[0]
            }
        )
        return "\n".join(lines + [f"    {LAYERS[a]} -. «import» .-> {LAYERS[b]}" for a, b in links]) + "\n"

    def _packages(self, name: str, direction: str, inside: bool) -> str:
        users = [package for package in self.imports if inside and package.startswith(f"{name}/")] or [name]
        links = [(user, used) for user in users for used in sorted(self.imports[user]) if not inside or used in users]
        shown = sorted({*users, *(used for _, used in links)})
        lines = [f"flowchart {direction}"]
        if inside:
            lines += self._frame(name, shown, 0)
        else:
            boxes = [(_id(package), package.replace("/", "::")) for package in shown]
            lines += [f'    {key}["«package»<br/><b>{text}</b>"]' for key, text in boxes]
        return "\n".join(lines + [f"    {_id(a)} -. «import» .-> {_id(b)}" for a, b in links]) + "\n"

    @staticmethod
    def _frame(layer: str, packages: list[str], columns: int) -> list[str]:
        """A layer as a package that holds its packages, in `columns` if given."""
        if not packages:
            return []
        if packages == [layer]:
            return [f'    {layer}["«package»<br/><b>{layer}</b>"]']
        lines = [f'    subgraph {layer}["«package» {layer}"]']
        lines += ["        direction TB"] if columns else []
        names = [(_id(package), ".".join(package.split("/")[1:])) for package in packages]
        lines += [f'        {key}["«package»<br/><b>{name}</b>"]' for key, name in names]
        if columns:
            columns = 2 if len(names) == 4 else columns
            rows = range(0, len(names) - columns)
            lines += [f"        {names[k][0]} ~~~ {names[k + columns][0]}" for k in rows]
        return [*lines, "    end"]


def _id(package: str) -> str:
    return package.replace("/", "_")


def redrawn(page: str, uml: Uml) -> str:
    """The text of a page, its diagrams drawn again."""
    return BLOCK.sub(lambda block: block[1] + block[2] + uml.draw(block[2].strip()) + block[4], page)


def main() -> int:
    """Rewrites the pages whose diagrams changed."""
    uml = Uml()
    for path in sorted(DOCS.rglob("*.md")):
        before = path.read_text(encoding="utf-8")
        after = redrawn(before, uml)
        if after != before:
            path.write_text(after, encoding="utf-8")
            print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
