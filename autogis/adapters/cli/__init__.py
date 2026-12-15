"""The ``autogis`` command-line interface (entry points ``autogis`` and
``autogis-harvest``).

Shared plumbing lives in :mod:`autogis.adapters.cli._shared`. Commands live
in one module per tool-registry domain (``intake``, ``qa``, ``analysis``,
``cartography``, ``field``, ``agol_tools``, ``reporting``, ``admin``);
importing them here registers their commands (ADR-0143). This module only
assembles the tree and keeps the names callers import from the package path.
``python -m autogis.adapters.cli`` runs :mod:`.__main__`."""

# Kept as package attributes: tests patch ``cli.os.open``,
# ``cli.Path.lstat`` and ``cli.uuid.uuid4``, which reach the shared objects.
import os  # noqa: F401
import uuid  # noqa: F401
from pathlib import Path  # noqa: F401

# Names that tests and callers import from this path. Patch a helper where it
# is used: _shared for plumbing, the command's own module for command bodies.
from autogis.adapters.cli._shared import (  # noqa: F401
    _check_report_writable,
    _classify_exit,
    _windows_bad_name_part,
    agol,
    autogis,
    envmon,
    RecordingCommand,
    RecordingGroup,
)
from autogis.adapters.cli import (  # noqa: F401 -- importing registers their commands
    admin,
    agol_tools,
    analysis,
    cartography,
    field,
    intake,
    qa,
    reporting,
)
# The ``autogis-harvest`` console script names
# ``autogis.adapters.cli:harvest_cmd``, and callers import ``run``.
from autogis.adapters.cli.field import harvest_cmd, run  # noqa: F401


autogis.add_command(envmon)
autogis.add_command(agol)

# Legacy single-command entry point kept as an alias.
main = autogis
