# ADR-0140: One shared reader for tabular input

**Status:** Proposed

**Date:** 2026-12-15

## Context

About 38 core modules read CSV input with their own `csv.DictReader` loop and about 20 parse numbers with a bare `float(...)`. Each has been fixed one command at a time (a BOM, a missing column, nan/inf, a repeated `location_id`), and roughly 27 fix commits since October came from this. The architecture slice plan (slice S2) adds one reader in `core/common` that later slices (S3-S6) move those loaders onto. This ADR records the rules that reader applies, so the moves do not each re-decide them.

## Decision

`autogis/core/common/tabular.py` provides `read_rows(path, required=(), key=None, dup_policy="warn", *, qa=None)`, `parse_finite_float(value, *, path, row, column)` and `InputError(ValueError)`, which carries `path`, `row` (the physical file line) and `column` and prints them in its message. Rules:

- **Encoding.** UTF-8 with or without a BOM. A file that is not UTF-8 is read as Windows-1252 (Excel's "CSV (Comma delimited)" export, e.g. `µg/L`) with a WARNING `input_encoding` when a `QACollector` is given. Bytes invalid in both are an `InputError`.
- **Header.** Names are stripped; trailing blank names are dropped. A blank or repeated name, or a missing `required` column, is an `InputError` on line 1. `key` counts as required. A header with none of the required columns is therefore rejected, as ADR-0139 decided for `read_records_csv`.
- **Ragged rows.** A short row is padded with blanks. A row whose extra cells hold any text is an `InputError` (its values have shifted); extra blank cells are ignored. Blank lines are skipped.
- **Duplicate keys** (ADR-0139, ADR-0084). With `dup_policy="warn"` (default), a repeat whose cells match the first row (ignoring surrounding spaces) is kept once, with a WARNING `duplicate_key` when `qa` is given; a repeat with different cells is an `InputError`. `dup_policy="error"` rejects any repeat. A blank key is an `InputError`.
- **Numbers.** `parse_finite_float` rejects blank, non-numeric, nan and inf, matching the nan/inf rule of PR #691.
- Cell text is returned as read; callers decide how to parse it. A missing file stays an `OSError`.

## Consequences

### Positive consequences

- One place for input rules; the CLI error seam (slice S1) maps `InputError` to a clean one-line error for every command at once.
- `InputError` is a `ValueError`, so existing handlers keep catching it while callers move over.

### Negative consequences

- Until S3-S6 land, the old hand-written readers still apply their own rules.
- Duplicate rows compare as text, so `1` and `1.0` count as different values. A caller that needs a numeric comparison (`load_well_coords`) keeps its own check when it moves in S3.

## Alternatives considered

- Reject any non-UTF-8 file. Simpler, but Excel's default CSV export on Windows would then fail on the first `µ`.
- Treat short rows as errors. Rejected: trailing empty cells are routinely dropped by spreadsheet exports.
- pandas `read_csv`. Not a dependency of the core package; the stdlib `csv` module is enough.

## Related decisions

- ADR-0139 (duplicate `location_id`, header with no known column)
- ADR-0084 (duplicate EDD rows)
- AutoGIS architecture slice plan, slices S1-S6
