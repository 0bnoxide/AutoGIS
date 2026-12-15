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


def test_top_level_commands_are_unchanged():
    # Registration order follows the domain modules' import order (handoff
    # now registers from cartography.py before harvest). --help and the GUI
    # picker sort, so only the set matters (ADR-0143 amendment).
    assert sorted(cli.autogis.commands) == ["agol", "envmon", "handoff", "harvest"]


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


DOMAIN_MODULES = {"intake": "intake", "qa": "qa", "analysis": "analysis",
                  "cartography": "cartography", "field": "field",
                  "agol": "agol_tools", "reporting": "reporting",
                  "admin": "admin"}


def _registered_commands():
    """(registry key, callback module) for every command and subgroup under
    envmon and agol, plus the two root commands."""
    for top in ("envmon", "agol"):
        for name, cmd in cli.autogis.commands[top].commands.items():
            key = name if top == "envmon" else f"agol {name}"
            yield key, cmd.callback.__module__
    for name in ("harvest", "handoff"):
        yield name, cli.autogis.commands[name].callback.__module__


def test_each_command_lives_in_its_registry_domain_module():
    # Once a domain's module exists, every command of that domain lives in
    # it: none is left behind in __init__ and none sits in another domain.
    from autogis.runtime.capabilities import TOOL_REGISTRY
    from tests.cli_source import CLI_DIR

    domain = {t.command: t.domain for t in TOOL_REGISTRY}
    domain.update({"harvest": "field", "handoff": "cartography"})
    prefix = "autogis.adapters.cli."
    wrong = []
    for key, module in _registered_commands():
        sub = module[len(prefix):] if module.startswith(prefix) else module
        expected = DOMAIN_MODULES.get(domain.get(key))
        if expected is None:
            wrong.append((key, sub, "no TOOL_REGISTRY domain"))
        elif (CLI_DIR / f"{expected}.py").exists() or sub in DOMAIN_MODULES.values():
            if sub != expected:
                wrong.append((key, sub, expected))
    assert not wrong, f"commands outside their domain module: {wrong}"


def test_domain_modules_import_only_shared_from_the_package():
    # A domain module that imported __init__ or a sibling would bring back
    # the import cycle and the cross-domain coupling the split removes.
    allowed = "autogis.adapters.cli._shared"
    for path in sorted(Path(cli.__file__).parent.glob("*.py")):
        if path.stem not in DOMAIN_MODULES.values():
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert node.level == 0, path.name
                if mod.startswith("autogis.adapters.cli"):
                    assert mod == allowed, (path.name, mod)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("autogis.adapters.cli"):
                        assert alias.name == allowed, (path.name, alias.name)
