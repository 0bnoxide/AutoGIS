"""Source text of the ``autogis.adapters.cli`` package, for tests that scan
command bodies (ADR-0143).

The CLI is a package whose commands are spread over several modules, so a
scan of one file (``inspect.getsource(cli)`` reads only ``__init__.py``)
would quietly miss the commands that live elsewhere.
"""

from pathlib import Path

import autogis.adapters.cli as _cli

CLI_DIR = Path(_cli.__file__).parent


def cli_files() -> list[Path]:
    """Every module of the CLI package, in a stable order."""
    return sorted(CLI_DIR.glob("*.py"))


def cli_source() -> str:
    """All CLI modules joined into one parseable text."""
    return "\n\n".join(p.read_text(encoding="utf-8") for p in cli_files())
