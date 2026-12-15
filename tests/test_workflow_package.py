"""Slice G2: the workflow engine lives in autogis.adapters.workflow, not under
the GUI package, so the headless CLI never imports the GUI."""
import importlib
import subprocess
import sys

import pytest


@pytest.mark.parametrize("name", ["executor", "runner", "forms", "introspect"])
def test_old_gui_path_is_the_same_module(name):
    # An alias, not a copy: monkeypatching the old path must patch the real
    # module (tests/test_gui_app.py patches gui.runner.run_step).
    old = importlib.import_module(f"autogis.adapters.gui.{name}")
    new = importlib.import_module(f"autogis.adapters.workflow.{name}")
    assert old is new


def test_cli_and_recipe_path_do_not_import_the_gui_package():
    code = (
        "import sys\n"
        "import autogis.adapters.cli, autogis.adapters.recipe_workflow\n"
        "import autogis.adapters.workflow.runner, autogis.adapters.workflow.forms\n"
        "bad = sorted(m for m in sys.modules if m.startswith('autogis.adapters.gui'))\n"
        "assert not bad, bad\n"
    )
    proc = subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
