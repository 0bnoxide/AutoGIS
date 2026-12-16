# ADR-0145: The six longest `.pyt` tool bodies live in `toolbox_core`

**Status:** Accepted

**Date:** 2026-12-15

## Context

`autogis/adapters/toolbox.pyt` imports `arcpy` at the top, so nothing in it
can run in the test suite. Six tools had grown `execute()` bodies of 44 to 78
lines with real branching: `BuildCADExportPackage`, `DownloadOpenTopoDEM`,
`FullPipeline`, `DownloadMSLDEM`, `TransformLandXMLSurface` and
`ExportFigures`. Their refusals (wrong CRS, failed import QA, bad AOI) were
only discoverable by running them in ArcGIS Pro. Slice S9 of the
architecture slice plan moves them to `toolbox_core`, the arcpy-free seam the
harvester already uses (issue #108).

## Decision

1. Each body moves verbatim into a `toolbox_core.run_*` function that takes
   the tool's `parameters` and `messages`, plus the caller's `arcpy` module
   where the body uses arcpy (and, for `DownloadOpenTopoDEM`, the tool's own
   AOI resolver). The `.pyt` `execute()` keeps its run-history decorator and
   becomes one call.
2. The arcpy calls are unchanged: same functions, arguments and order, now
   reached through the passed-in module (ADR-0077). The live Pro check is
   issue #699.
3. `_msg` becomes `toolbox_core.emit_qa`; the `.pyt` keeps `_msg` as a name
   for it so the other tools are untouched.
4. The `.pyt` source checks in `tests/test_toolbox_core_wiring.py` follow the
   bodies into `toolbox_core`.

## Consequences

### Positive consequences

- The six bodies have headless tests (`tests/test_toolbox_core_bodies.py`,
  plus the existing MSL dialog tests, which now run the moved body).
- `toolbox.pyt` is about 330 lines shorter.

### Negative consequences

- Reading what a tool does now means opening two files.

## Alternatives considered

- **Pass plain values instead of Pro parameter objects.** Cleaner signatures,
  but every body would be rewritten, not moved, and two bodies write back to
  an output parameter (`p["out_raster"].value = ...`).

## Related decisions

- [ADR-0006](0006-pyt-toolbox-as-primary-ui.md) — the `.pyt` adapter.
- [ADR-0077](0077-arcpy-api-currency-policy.md) — arcpy calls are doc-verified.
