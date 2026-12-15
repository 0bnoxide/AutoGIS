# ADR-0142: The workflow engine lives in `autogis.adapters.workflow`

**Status:** Accepted

**Date:** 2026-12-15

## Context

The headless workflow engine — CLI introspection (ADR-0052), the per-step
executor (ADR-0053), the workflow runner (ADR-0055) and the form-values →
Step adapter (ADR-0056) — grew up inside `autogis/adapters/gui/`. None of it
imports Qt, but `recipe_workflow.py` and the CLI's `run-recipe` (Phase 5)
imported it from the GUI package, so the headless CLI depended on the GUI
package by path. Slice G2 of the architecture slice plan moves it out before
the CLI split (S7) and the GUI window split (G4) build on it.

## Decision

1. `executor.py`, `runner.py`, `forms.py` and `introspect.py` move unchanged
   to the new package `autogis/adapters/workflow/`. Only docstring
   cross-references change.
2. `autogis.adapters.cli`, `recipe_workflow`, `gui/app.py` and
   `gui/gw_model_approval.py` import from the new package.
3. The old `autogis.adapters.gui.<module>` paths stay as aliases: each is a
   three-line module that replaces itself in `sys.modules` with the moved
   module. An alias, not a `from … import *` re-export, so private names and
   `monkeypatch.setattr` on the old path reach the real module (the existing
   GUI tests patch `gui.runner.run_step`).
4. `tests/test_workflow_package.py` pins both: each old path is the same
   module object as the new one, and importing the CLI and the recipe path
   loads no `autogis.adapters.gui` module.

## Consequences

### Positive consequences

- The headless CLI no longer imports the GUI package.
- Later slices (S7 CLI split, G3 live output, G4 window split) work against
  a package whose name says what it is.

### Negative consequences

- Four alias modules stay under `gui/` until nothing uses the old paths;
  they can be deleted once the tests move to the new paths.
- `git blame` needs `--follow` (or `-C`) to see history before the move.

## Alternatives considered

- **`from autogis.adapters.workflow.x import *` shims.** Would not carry
  private names (`_SEV_ORDER`, `_stderr_tail`) and would make monkeypatching
  the old path silently patch a copy, so tests could pass against the wrong
  module.
- **No shims; update every import.** Also fine, but a larger diff across the
  test suite for no behaviour change, and any local script on the old path
  would break.

## Related decisions

- [ADR-0050](0050-unified-gui-adapter-direction.md) — GUI runs the CLI as a
  child process; the engine was always headless.
- [ADR-0052](0052-gui-introspection-layer.md),
  [ADR-0053](0053-gui-executor-qa-signal.md),
  [ADR-0055](0055-gui-workflow-runner-thread-boundary.md),
  [ADR-0056](0056-gui-form-step-adapter.md) — the moved modules.
