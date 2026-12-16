# ADR-0147: The GUI's command rules come from the tool table and the Click options

**Status:** Accepted

**Date:** 2026-12-16

## Context

Slice G6 of the architecture slice plan (decision D4, accepted by Greg on
2026-12-16 together with ADR-0069). After S8 made the seed in
`runtime/capabilities.py` the one tool table, two GUI rules were still kept
by hand in a second place:

- `gui/reachability.UNREACHABLE` (ADR-0062) listed the 11 LOCAL commands
  whose CLI body only ever redirects to the `.pyt` toolbox, each with a
  hand-written reason. The runtime guard knew nothing of this split, so it
  told users of those commands to run the CLI in a cloned arcgispro-py3 env,
  where they only redirect again (#732).
- `workflow/introspect.XOR_PAIRS` listed the five either/or option pairs
  that command bodies enforce, away from the options themselves.

ADR-0117 (Click parameter types carry GUI intent) had shipped but was still
marked Proposed.

## Decision

- Add `PYT_ONLY` (the redirect-only command names) to the tool table.
  `UNREACHABLE` is built from it, with each reason naming the tool's class
  from `PYT_TOOLS`. The guard tells a `PYT_ONLY` command's user to open that
  `.pyt` tool instead of a cloned env, which fixes #732.
  `test_gui_reachability` now checks `PYT_ONLY` against the CLI bodies in both
  directions, not only for omissions.
- Add `param_types.XorOption`, a `click.Option` subclass whose `xor_with`
  names the sibling option. The ten options of the five pairs declare it;
  `introspect._field` builds `xor_group` from it, and `XOR_PAIRS` is gone.
  Like ADR-0117's types it is metadata only: the command bodies keep their
  own UsageError checks, so CLI behavior and messages do not change. A test
  checks that every `xor_with` names a sibling on the same command that
  points back.
- Accept ADR-0117 as shipped; `XorOption` follows its rule that Click is the
  single source for GUI intent.

## Consequences

- Adding a redirect-only command means one `PYT_ONLY` entry (plus its
  `PYT_TOOLS` class). A missing or stale entry fails a test, and the guard
  text and the greyed-out reason follow automatically. This supersedes
  ADR-0062's "hand-curated `UNREACHABLE`" consequence.
- Adding an either/or pair means setting `cls=XorOption, xor_with=...` on
  both options. Forgetting it still leaves the GUI without the pairing, as
  before; the body check still protects the CLI.
- The greyed-out reasons are now uniform ("Runs in ArcGIS Pro only; use the
  <Class> .pyt tool."). The ADR references that some hand-written reasons
  carried are dropped from the UI text.
- The `xor_group` id is now the two names sorted ("gdb/wells_csv"). It is an
  internal key and is not saved anywhere.

## Related decisions

- [ADR-0006](0006-pyt-toolbox-as-primary-ui.md)
- [ADR-0062: GUI reachability](0062-gui-local-tool-support.md)
- [ADR-0069: one tool table](0069-tool-registry-single-source-consolidation.md)
- [ADR-0117](0117-click-parameter-types-carry-gui-intent.md)
