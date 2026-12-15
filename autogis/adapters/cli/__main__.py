"""``python -m autogis.adapters.cli``: the GUI and workflow runner start
each step this way (``adapters/workflow/executor.py``)."""

from autogis.adapters.cli import autogis

if __name__ == "__main__":   # importing this module (e.g. a walker) runs nothing
    autogis()
