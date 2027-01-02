"""``python -m autogis.adapters.cli``: the GUI and workflow runner start
each step this way (``adapters/workflow/executor.py``)."""

import sys

from autogis.adapters.cli import autogis

if __name__ == "__main__":   # importing this module (e.g. a walker) runs nothing
    # The runner already built the argument list. Click's Windows expansion
    # would resolve --pattern against the launch folder before --edd-dir.
    autogis(args=sys.argv[1:])
