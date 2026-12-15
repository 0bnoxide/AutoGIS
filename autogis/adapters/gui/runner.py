"""Moved to :mod:`autogis.adapters.workflow.runner` (slice G2).

This old path is an alias of that same module object, not a copy, so
``monkeypatch.setattr(autogis.adapters.gui.runner, ...)`` and private names keep
working for existing scripts and tests."""
import sys

from autogis.adapters.workflow import runner as _moved

sys.modules[__name__] = _moved
