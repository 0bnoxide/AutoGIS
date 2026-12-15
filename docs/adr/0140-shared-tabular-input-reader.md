# ADR-0140: One shared reader for tabular input

**Status:** Accepted

**Date:** 2026-12-15

## Context

About 38 core modules read CSV input with their own `csv.DictReader` loop and about 20 parse numbers with a bare `float(...)`. Each has been fixed one command at a time (a BOM, a missing column, nan/inf, a repeated `location_id`), and roughly 27 fix commits since October came from this. The architecture slice plan (slice S2) adds one reader in `core/common` that later slices (S3-S6) move those loaders onto. This ADR records the rules that reader applies, so the moves do not each re-decide them.

## Decision

`autogis/core/common/tabular.py` provides `read_rows(path, required=(), key=None, dup_policy="warn", *, qa=None)`, `parse_finite_float(value, *, path, row, column)` and `InputError(ValueError)`, which carries `path`, `row` (the physical file line) and `column` and prints them in its message. Rules:

- **Encoding.** UTF-8 with or without a BOM. A file that is not UTF-8 is read as Windows-1252 (Excel's "CSV (Comma delimited)" export, e.g. `µg/L`) with a WARNING `input_encoding` when a `QACollector` is given. A file that starts with a UTF-8 or UTF-16 BOM, or holds any whole valid UTF-8 multi-byte sequence, is not read as Windows-1252 (it would only be garbled), and neither are bytes invalid in both; those are an `InputError` asking for "CSV UTF-8". A file holding NUL bytes without a UTF-16 BOM (UTF-16 with no BOM, or binary) is also an `InputError`.
- **Quoting.** The `csv` module runs in strict mode, so an unterminated quote or text after a closing quote is an `InputError` instead of swallowing later rows into one cell. Inch marks (`2" PVC`) and doubled quotes still read.
- **Header.** Names are stripped; trailing blank names are dropped. A blank or repeated name, or a missing `required` column, is an `InputError` on line 1. `key` counts as required. A header with none of the required columns is therefore rejected, as ADR-0139 decided for `read_records_csv`.
- **Ragged rows.** A short row is padded with blanks. A row whose extra cells hold any text is an `InputError` (its values have shifted); extra blank cells are ignored. Blank lines are skipped.
- **Lines.** `InputError.row` is the physical file line where the record starts.
- **Duplicate keys** (ADR-0139, ADR-0084). With `dup_policy="warn"` (default), a repeat whose cells match the first row (ignoring surrounding spaces) is kept once, with a WARNING `duplicate_key` when `qa` is given; a repeat with different cells is an `InputError`. `dup_policy="error"` rejects any repeat. A blank key is an `InputError`; the key is returned stripped.
- **Numbers.** `parse_finite_float` rejects blank, non-numeric (including `1,234`, `1_000` and booleans), nan and inf, matching the nan/inf rule of PR #691.
- **Optional numbers.** `optional_finite_float(value)` applies the same rule but returns `None` instead of raising, for a cell that may legitimately hold no number (a result value of `ND` or `<0.5`). The report family (S4) reads every result, limit and coordinate through it, so a `nan` or `inf` cell reads like `ND` and is never a maximum, a ratio or a point.
- **Headerless files.** `read_text(path, qa)` is the decoding step on its own (UTF-8, else Windows-1252 with the warning). A reader that cannot use `read_rows` because its file has no header row (the PNEZD survey layout, S5) decodes through it, so every CSV importer accepts the same encodings.
- **Records CSV (S6).** `read_records_csv` reads through `read_rows`, so a records file gets the same encoding, quoting and header rules. It still rejects only a header with none of the record's columns (ADR-0139, D2); a missing column keeps its default. A non-blank `int` or `float` value that is not a finite number (text, `nan`, `inf`), or an `int` value that is not a whole number, is an `InputError` naming the file line and column, so a garbled `IsNonDetect` no longer reads as 0 = detected (#694); `read_rows(lines=...)` gives the reader each row's line. A blank or whitespace value keeps its default, and an unparseable date still reads as blank. A record whose every field writes blank is a blank line, which the reader skips, so it does not round-trip.
- Cell text is returned as read; callers decide how to parse it. A missing file stays an `OSError`.

The owner accepted these rules on 2026-12-15, including the two defaults: the Windows-1252 fallback with a warning, and padding short rows while rejecting filled extra cells.

## Consequences

### Positive consequences

- One place for input rules; the CLI error seam (ADR-0141) maps `InputError` to a clean one-line `Error:` for every command, so callers moved onto `read_rows` need no wrapper of their own.
- `InputError` is a `ValueError`, so existing handlers keep catching it while callers move over.

### Negative consequences

- Until S3-S6 land, the old hand-written readers still apply their own rules.
- A cp1252 file whose bytes happen to form valid UTF-8 is read as UTF-8 with no warning, garbled: any cp1252 uppercase accented letter followed by a byte in 0x80-0xBF (smart punctuation, a non-breaking space, `©`, `°`) does this (`CAFÉ’S` reads as `CAFɒS`). A file that also holds a byte that cannot be UTF-8 (e.g. `µ`) is rejected instead. Every UTF-8-first reader has this limit; callers that expect such text should ask for CSV UTF-8.
- Duplicate rows compare as text, so `1` and `1.0` count as different values. A caller that needs a numeric comparison (`load_well_coords`) keeps its own check when it moves in S3.

## Alternatives considered

- Reject any non-UTF-8 file. Simpler, but Excel's default CSV export on Windows would then fail on the first `µ`.
- Treat short rows as errors. Rejected: trailing empty cells are routinely dropped by spreadsheet exports.
- pandas `read_csv`. Not a dependency of the core package; the stdlib `csv` module is enough.

## Related decisions

- ADR-0139 (duplicate `location_id`, header with no known column)
- ADR-0084 (duplicate EDD rows)
- AutoGIS architecture slice plan, slices S1-S6
