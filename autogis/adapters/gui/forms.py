"""Moved to :mod:`autogis.adapters.workflow.forms` (slice G2).

This old path is an alias of that same module object, not a copy, so
``monkeypatch.setattr(autogis.adapters.gui.forms, ...)`` and private names keep
working for existing scripts and tests."""
import sys

from autogis.adapters.workflow import forms as _moved

sys.modules[__name__] = _moved
