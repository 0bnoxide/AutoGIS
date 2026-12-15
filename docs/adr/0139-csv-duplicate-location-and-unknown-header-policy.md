# ADR-0139: Duplicate coords location_id and a header with no known column

**Status:** Accepted

**Date:** 2026-12-15

## Context
Two CSV input cases passed silently and needed an owner decision.

- `export_geojson.load_well_coords` keyed rows by `location_id` with no duplicate check, so a coords CSV that listed `MW-1` twice took the last row's x/y (#686). The same loader feeds `export-geojson`, `draft-plume-boundary` and the concentration surface.
- `records_csv.read_records_csv` ignores unknown columns, so a CSV whose header names none of the record's fields (for example `foo,bar`) became blank records, and commands such as `export-report-format-summary-tables` reported `Status: PASS` (#547 ledger, `probe-f28e10219c25`). The reader serves about 20 CLI call sites.

The owner chose both rules on 2026-12-15.

## Decision
- **Duplicate `location_id`:** the same x/y repeated is kept once, with a WARNING QA record (`duplicate_location_id`) when the caller passes a `QACollector`. Different x/y raise `DuplicateLocationError` (a `ValueError`), which the CLI reports as a clean `Error:`. This is the ADR-0084 rule for EDD duplicates: identical rows warn, differing rows block.
- **Header with no known column:** `read_records_csv` raises `ValueError` when the header names none of the record's fields. A header with at least one known column still reads, and missing columns keep their blank defaults. An empty (0-byte) file still reads as an empty list; a file holding only a blank line is a blank header and is rejected, so `\n1,2` cannot read as blank records.

## Consequences
- Coordinates no longer depend on row order, and a wrong results file no longer reports PASS.
- Requiring every non-default field was rejected. `AnalyticalResultRecord` has 38 such fields, so that rule would reject the short exports the tools accept today, including #686's own six-column example.

## Alternatives considered
- Duplicate `location_id`: a QA record only (keep going), or an error for every repeat. The owner chose to warn on identical rows and error on differing ones.
- Unknown header: require every field that has no default. Rejected for the reason above.

## Related decisions
- ADR-0084 (duplicate handling for EDD rows)
- Issues #686, #547
