# ADR-0149: The regulatory table shows each well's latest event

**Status:** Accepted

**Date:** 2026-12-18

## Context

`envmon generate-reg-tables` builds a wells × analytes table. It kept the last
row in the file for each (well, analyte), so with more than one event in the
input, file order decided which result was published. An older event's row
could replace a newer one, and an analyte missing from the newest event was
filled in from an older one (#710). PR #739 already removed QC samples from
well results. It left the row choice for the owner to decide.

The owner decided on 2026-12-18:

> "Use latest event per well: only primary results from each well's latest
> sampling event, leave analytes blank if they weren't tested in that event
> (don't fill from older events), and keep the existing QC exclusion. The
> decision doesn't say how to break a tie when a well has two events on the
> same date; don't invent one, and ask if the data needs it."

The fixture `tests/fixtures/report_latest_rule/same_date.csv` needs that
tie-break. Asked the same day, the owner chose these answers:

1. What defines an event: "Sample date".
2. Same latest date, different values: "Refuse whole table".
3. Two different values within one event: "Same as same-date".
4. Identical duplicate rows (same value and qualifier): "No conflict".

## Decision

- `write_regulatory_workbook` first drops QC rows, unchanged from PR #739.
- For each well it then keeps only the primary rows on that well's own latest
  `SampleDate`. The latest date is per well, not site-wide.
- All primary rows on that date form one event, whatever their `SampleID`.
  The event is the calendar date, so a time of day (`2026-06-15 09:14`,
  `2026-06-15T16:00`) does not split it.
- A well whose rows carry more than one `SampleDate`, at least one of which
  is blank or not ISO `YYYY-MM-DD`, has no knowable latest event. The table
  is refused with a blocking `reg_table_unordered_dates` ERROR, rather than
  guessing from text order.
- An analyte with no row in that event shows `—`. It is never filled from an
  older event.
- A (well, analyte) can have more than one distinct reading in that event. A
  reading is the result value plus the qualifier. Numbers compare as numbers,
  so `3` and `3.0` are equal; `3.0` and `3.0 J` are not.
- When that happens, the whole table is refused:
  - Every conflict gets one blocking `reg_table_conflicting_results` ERROR
    naming the well, analyte, date, SampleIDs and readings.
  - The command exits 1 and writes no workbook.
  - A `--report` file records `FAIL`.
  - Conflicts are found before anything is written. All of them are reported,
    and the result does not depend on row order.
- Identical duplicate rows are not a conflict.
- `build-max-result-dataset` and `build-compliance-table` are unchanged. They
  aggregate (maximum and counts) over every primary row and do not pick one
  row; their output is identical in forward and reversed row order on the
  fixture.

## Consequences

- The published cell no longer depends on row order.
- An input with unresolved duplicate results can no longer produce a table.
  The analyst has to fix the input first.
- The pinned golden fixture (`tests/fixtures/report_golden`) is unchanged.
  Its last row per (well, analyte) was already from the latest event, and it
  has no conflicting primaries.
- `build-exceedance-event` and `build-max-result-dataset` still pick tied
  rows by file order. That is tracked separately in #755.

## Alternatives considered

- **Latest result per (well, analyte):** fills an analyte from an older event.
  The owner rejected it.
- **Last row in the file:** the old behavior. It depends on row order.
- **Breaking ties by maximum value, preferring a detect, by SampleID order, or
  blanking the cell:** each one invents an answer. The owner chose to refuse
  instead. This follows the #244 precedent, where an unresolvable EDD key
  collision is a blocking `edd_key_collision` error and is not guessed.

## Related decisions

- PR #739 (QC exclusion), #710, #244 (fail-closed precedent).
- ADR-0131 (#473): a same-date tie-break for a different tool. It is not
  reused here.
