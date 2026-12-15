"""ADR-0143 (slice S7a): the CLI is the package ``autogis.adapters.cli``.

Pins what the split must keep: the console-script targets, the
``python -m`` entry the GUI uses, the order of the top-level commands, the
recording classes on the moved groups, and a ``_shared`` module that no
command module is imported into.
"""

import ast
import os
import subprocess
import sys
import tomllib
from importlib import import_module
from pathlib import Path

import autogis
import autogis.adapters.cli as cli
from autogis.adapters.cli import _shared

REPO = Path(autogis.__file__).resolve().parents[1]


def test_console_scripts_resolve():
    scripts = tomllib.loads((REPO / "pyproject.toml").read_text(
        encoding="utf-8"))["project"]["scripts"]
    targets = {k: v for k, v in scripts.items()
               if v.startswith("autogis.adapters.cli:")}
    assert set(targets) >= {"autogis", "autogis-harvest"}
    for name, target in targets.items():
        module, attr = target.split(":")
        assert callable(getattr(import_module(module), attr)), name


def test_python_dash_m_runs_the_cli():
    # adapters/workflow/executor.py starts every GUI step this way.
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    out = subprocess.run(
        [sys.executable, "-m", "autogis.adapters.cli", "envmon", "--help"],
        capture_output=True, text=True, env=env, cwd=REPO, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "build-conc-surface" in out.stdout


def test_top_level_commands_keep_their_order():
    # The GUI command picker lists commands in registration order.
    assert list(cli.autogis.commands) == ["harvest", "handoff", "envmon", "agol"]


def test_moved_groups_still_record_runs():
    for group in (cli.envmon, cli.agol):
        assert isinstance(group, _shared.RecordingGroup)
        assert group.commands
        assert all(isinstance(c, (_shared.RecordingCommand, _shared.RecordingGroup))
                   for c in group.commands.values())


def test_shared_imports_no_command_module():
    tree = ast.parse(Path(_shared.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import in _shared"
            assert not (node.module or "").startswith("autogis.adapters.cli")
        elif isinstance(node, ast.Import):
            assert not any(a.name.startswith("autogis.adapters.cli")
                           for a in node.names)


def test_helpers_used_only_in_shared_are_not_re_exported():
    # A test that patches one of these on the package would patch a copy the
    # code never reads; without the name, monkeypatch fails loudly instead.
    for name in ("require_runtime", "_IS_WINDOWS", "_stat_or_none"):
        assert not hasattr(cli, name), name
        assert hasattr(_shared, name), name
