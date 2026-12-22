# ADR-0152: A refused regulatory table flags an earlier --out; a non-finite detect refuses it

**Status:** Proposed

**Date:** 2026-12-22

## Context
`generate-reg-tables` refuses the whole table (exit 1, no workbook) for conflicting results and unreadable dates (ADR-0149) and for unconvertible units (ADR-0151). A workbook left at `--out` by an earlier run stayed in place while the QA said "no workbook was written", so an outdated table could be mistaken for this input's table and submitted (#773). Separately, a detect whose `ResultValue` is the text `inf` or `nan` printed as-is, unscreened, and the run passed (#774).

## Decision
Owner, 2026-12-22: "Fix all three" (#771, #773, #774). The issue offered removing or refusing the stale file, or at least warning; this takes the warning, as a blocking ERROR.

- When the table is refused and a file already exists at `--out`, a blocking `reg_table_stale_output` ERROR names it and says it is from an earlier run and does not reflect this input. The file is left in place, as ADR-0149 already chose (`test_refusal_leaves_an_existing_output_untouched`).
- A detect (blank or non-ND qualifier) on a row that reaches the table or the conflict check, whose `ResultValue` parses as a non-finite number (`inf`, `nan`, `1e999`), is a blocking `reg_table_non_finite_result` ERROR and refuses the table, the same refusal shape as ADR-0149. A nondetect with such a value still prints as ND.

## Consequences
- A refused run with an earlier workbook at `--out` names that file in the QA output instead of only saying "no workbook was written".
- Inputs with a non-finite detect, which used to pass, now refuse the table.

## Alternatives considered
- Delete the file at `--out`: tried first and dropped. `generate-reg-tables` has no guard against `--out` naming the `--results` file, so a refused run would have deleted the input. It also reverses ADR-0149's choice to leave an existing output untouched.
- Refuse to run when `--out` already exists: breaks every repeat run.

## Related decisions
- [ADR-0149: The regulatory table shows each well's latest event](0149-reg-table-latest-event-per-well.md)
- [ADR-0151: The regulatory table converts ReportedUnits to ug/L](0151-reg-table-converts-reported-units.md)
- Issues #773, #774
