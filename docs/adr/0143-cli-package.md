# ADR-0143: The CLI is the package `autogis.adapters.cli`

**Status:** Accepted

**Date:** 2026-12-15

## Context

`autogis/adapters/cli.py` had grown to about 7,350 lines and 147 commands.
Every new tool and most fixes touch it, so open pull requests conflict on it
and reviewers page through unrelated commands. Slices S7a-e of the
architecture slice plan split it by domain. S7a, this decision, makes the
file a package and moves out the plumbing every command needs, so the
domain moves in S7b-e can be pure moves.

## Decision

1. `cli.py` becomes `autogis/adapters/cli/__init__.py` (a `git mv`, so
   `git log --follow` keeps its history). The import path
   `autogis.adapters.cli` and the console scripts `autogis` and
   `autogis-harvest` are unchanged.
2. `autogis/adapters/cli/_shared.py` holds the plumbing: the root
   `autogis` group and the `envmon` and `agol` groups, `RecordingCommand`
   and `RecordingGroup`, the input-error seam (ADR-0141), `_guard`,
   `qa_report_options` and `connection_profile_option`, the QA report
   helpers (`_render_qa`, `_check_report_writable` and its Windows
   helpers), and the shared readers (`_read_csv_rows`, `_read_records`,
   `_read_id_list`, `_read_yaml`, `_load_survey_yaml`, `_load_json_option`).
   Every statement moves unchanged. `_shared` imports no command module.
3. `envmon` and `agol` are created as standalone `RecordingGroup`s in
   `_shared` and attached to `autogis` with `add_command` where they were
   declared before, so the top-level command order (harvest, handoff,
   envmon, agol) stays as it was. `introspect_cli` lists forms in that
   order; the GUI command picker sorts them itself.
4. `autogis/adapters/cli/__main__.py` keeps `python -m autogis.adapters.cli`
   working; the workflow executor starts every GUI step that way.
5. `__init__.py` imports from `_shared` the names its commands use, plus
   the few that tests and callers import from the package path.
   `require_runtime`, `_IS_WINDOWS` and `_stat_or_none` are used only
   inside `_shared` and are deliberately not re-exported: a test that
   patched them on the package would patch a name the code never reads, so
   without them `monkeypatch` fails loudly instead. Tests patch those three
   on `autogis.adapters.cli._shared`.
6. Tests that scan CLI source (the `_guard` names, `.pyt` redirect messages,
   GUI reachability, FigureSpec keys) read every module of the package
   through `tests/cli_source.py`, so they keep working when S7b-e move
   commands out of `__init__.py`.
7. Relative imports inside the old module (`from ..core…`, which now
   resolved to `autogis.adapters.core`) became absolute `autogis.core…`
   imports.

## Consequences

### Positive consequences

- S7b-e can move command groups into `intake.py`, `qa.py`, `analysis.py`,
  `cartography.py`, `field.py`, `agol_tools.py`, `reporting.py` and `admin.py`
  with nothing but moves and imports from `_shared`.
- A change to shared plumbing shows up as a change to one small file.

### Negative consequences

- Patch targets now depend on where a name is used. A helper used only by
  `_shared` is patched there; a command body's names are patched in the
  module the command lives in. When S7b-e move a command, its tests' patch
  targets (`agol_from_profile`, `_guard`, `_render_qa`, `_load_survey_yaml`)
  move with it.
- `git blame` on `_shared.py` needs `-C` to see history from before the move.

## Amendment (S7b): domain modules

- A command's module is its `TOOL_REGISTRY` domain: `intake.py`, `qa.py`,
  `analysis.py`, `cartography.py`, `field.py`, `agol_tools.py`,
  `reporting.py`, `admin.py`. The two root commands have no registry row:
  `harvest` goes with `field`, `handoff` with `cartography`.
- The agol domain's module is `agol_tools.py`, not `agol.py`: a submodule
  named `agol` would replace the `agol` click group as an attribute of the
  package once imported.
- A helper used by one domain moves with that domain's commands; a helper
  used by two or more moves to `_shared`.
- Domain modules import from the package only `_shared` (absolute
  imports). `__init__.py` imports each domain module once, for the side
  effect of registering its commands, in place of the moved code.
- `tests/test_cli_package.py` checks that every command in a domain module
  has that module's registry domain and that domain modules import only
  `_shared` from the package; once a domain's module exists, every
  command of that domain must live in it.
- Importing a submodule binds it as a package attribute (`cli.intake`,
  `cli.qa`) whatever name the import uses. So inside `__init__.py` a
  command body that reads a bare global `qa` gets the module; command
  bodies bind their `QACollector` as a local `qa`, which shadows it.
- Commands register in a different order than before (domain module by
  domain module). From S7c, `handoff` registers from `cartography.py`
  before `harvest`, so the top-level order in Decision 3 no longer holds
  and `introspect_cli` lists `handoff` first. Nothing user-visible depends
  on it: the GUI picker sorts, and the click tree and `--help` output are
  unchanged once sorted. A test that needs one particular command picks it
  by name; a shape filter that several commands pass is fine only when any
  match proves the same thing.
- From S7e all eight domain modules exist and `__init__.py` holds no
  commands. It imports the domain modules (which registers their commands),
  attaches `envmon` and `agol` to `autogis`, and keeps the names callers use
  from the package path: `harvest_cmd` and `run` (the `autogis-harvest`
  console script names `autogis.adapters.cli:harvest_cmd`), `main`, the
  groups, a few `_shared` helpers, and `os`, `uuid` and `Path`, which tests
  reach through the package to patch the shared objects.

## Alternatives considered

- **Split the whole file in one pull request.** One very large diff that
  conflicts with everything open, and a failure is hard to bisect. The plan
  asks for two domains per pull request.
- **Re-export everything from `_shared` with `import *`.** Underscore names
  would not come through, and patching a re-exported copy silently does
  nothing.
- **Keep `cli.py` and add sibling modules.** Leaves the 7,000-line file and
  the conflict surface in place; a package gives the domain modules a home.

## Related decisions

- [ADR-0141](0141-cli-input-error-seam.md) — the error seam that moved to `_shared`.
- [ADR-0142](0142-workflow-engine-package.md) — the same kind of move for the
  workflow engine; the CLI already imports it from `autogis.adapters.workflow`.
- [ADR-0062](0062-gui-local-tool-support.md) — the reachability scan that now
  reads the whole package.
