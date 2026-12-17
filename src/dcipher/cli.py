"""dCipher: recording, identification, inventory, simulator, re-decoding, dashboard."""

from __future__ import annotations

import argparse
import importlib
import sys

from . import __version__
from .cli_error import CliError
from .infrastructure.definitions.definition_error import DefinitionError

# Each module declares its commands. Without python-can (NAS), the bus commands are simply missing.
COMMAND_MODULES = (
    "dcipher.logger.commands",
    "dcipher.composition.reception_commands",
    "dcipher.board.commands",
    "dcipher.composition.viewing_commands",
)
OPTIONAL_DEPENDENCIES = {"can"}


def build_parser() -> argparse.ArgumentParser:
    """The command line, every command module included."""
    p = argparse.ArgumentParser(prog="dcipher", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in COMMAND_MODULES:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name not in OPTIONAL_DEPENDENCIES:
                raise
            continue
        module.add_commands(sub)
    return p


def main(argv: list[str] | None = None) -> int:
    """Entry point: runs the command, an expected error becomes a message and exit code."""
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (CliError, DefinitionError, FileExistsError, OSError) as exc:
        print(f"dcipher: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
