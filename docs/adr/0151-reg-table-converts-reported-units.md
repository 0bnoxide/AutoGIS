# ADR-0151: The regulatory table converts ReportedUnits to ug/L

**Status:** Accepted

**Date:** 2026-12-21

## Context
`generate-reg-tables` printed and screened every `ResultValue` as if it were ug/L, the unit its hard-coded `MCL (ug/L)` row shows, whatever `ReportedUnits` said. 0.006 mg/L Benzene (6 ug/L) against an MCL of 5 printed `0.006` with no exceedance, and the run passed (#757). Any unit, even a nonsense one, was accepted. The `--screening-levels` loader for the report commands (`load_flat_screening_levels`) also dropped a nested file's declared `units`, so a level written in mg/L would have been read as ug/L.

## Decision
Owner, 2026-12-21: "Convert to ug/L."

- Each result that reaches the table or the ADR-0149 conflict check (each well's latest event, or every readable date of a well refused for unordered dates) is converted from its `ReportedUnits` to the table unit (`TABLE_UNIT = "ug/L"`) with the ADR-0022 registry. The workbook shows the converted value, so the same reading in two units is not an ADR-0149 conflict. Rows from older events are not checked, since they are never shown.
- A detect whose unit is blank, unknown to the registry (including the deliberately excluded `ppb`/`ppm`), or in another dimension (`mg/kg`) refuses the whole table: one blocking `reg_table_unconvertible_units` ERROR per row, exit 1, no workbook, the same refusal shape as ADR-0149.
- A nondetect is converted when its unit allows and otherwise passes unchanged: it prints as ND, so its value is never shown or screened. A non-numeric detect prints as text: with no digits (`NA`) it needs no unit; with digits (`<0.001`) it can't be converted, so it must already be in ug/L or it refuses the table.
- `units.convert()` rounds its result to 12 significant digits, so 0.0049 mg/L is 4.9 ug/L and not 4.8999999999999995; otherwise a level equal to a result would be flagged as an exceedance. This applies to every caller of `convert()`, at a precision far below any lab's.
- `load_flat_screening_levels(path, unit=...)` converts a nested entry's declared `units` to `unit`; an unknown or cross-dimension unit is a `ConfigError` (superseded in part by ADR-0153: a matrix wholly in another dimension is skipped, and a file left with no levels is a `ConfigError`). Flat `{Analyte: value}` files carry no units and are taken as `unit`. `generate-reg-tables` passes `unit=TABLE_UNIT`. Without `unit` the loader behaves as before.

### Amendment for unparseable detects (#778, 2027-01-01)

The owner approved refusing detects that are not valid numbers and preserving
correctly qualified nondetects. This supersedes the text exception above for
the regulatory table. A blank, `NA`, `1,000`, `1_000`, `>100`, or `<0.001`
without an explicit nondetect qualifier must never pass unscreened. The result
must be finite both before and after conversion, even without screening levels.
Failure uses the blocking `reg_table_non_finite_result` error and stale-output
handling from [ADR-0152](0152-reg-table-refusal-flags-stale-out.md).
The table displays `ND` for `U`, `UJ`, `ND`, `BDL` and for the canonical
EDD export's explicit `IsNonDetect=1`, including blank or compound qualifiers.
Populated detection flags must be numeric zero or one, including `0.0` and
`1.0` in canonical CSVs (ADR-0140). Invalid flags or a simultaneous
`IsDetected=1` on a nondetect block the workbook.
Detection status participates in the duplicate check alongside value and qualifier.

## Consequences
- Workbooks change only for inputs that had non-ug/L detects: their values now print in ug/L and can newly exceed.
- Inputs with blank or unknown units on a detect, which used to pass, now refuse the table.
- The other report commands that call `load_flat_screening_levels` still drop declared units (#771; fixed by ADR-0153).

## Alternatives considered
- Refuse any detect not already in ug/L: safer against a wrong registry entry, but the registry already drives screening (ADR-0022) and surfaces, and refusing would make every mg/L lab report a manual fix.
- Convert levels to the result unit instead: the table has one unit row per sheet, so the results must share one unit.

## Related decisions
- [ADR-0022: Unit-conversion gate for screening-level evaluation](0022-screening-unit-conversion-invariant.md)
- [ADR-0149: The regulatory table shows each well's latest event](0149-reg-table-latest-event-per-well.md)
- Issues #757, #771
