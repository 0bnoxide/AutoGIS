# ADR-0155: Choose report results independently of input order

**Status:** Accepted

**Date:** 2027-01-01

## Context

Reversing two primary rows could change a reported exceedance, the date
of a maximum, or the sample ID attached to a nondetect (#755).
The owner chose a calendar day per well and refusal on conflicting
readings for the regulatory table (#710, ADR-0149). Issue #755 asks for
the same refusal when a tie remains.

On 2027-01-01 (local date), the owner approved both policies for PR #793.
Latest and date-range exceedance reports use each well's latest sampling
day and leave older-only analytes absent. When a maximum occurs on
several dates, report its most recent occurrence and reject unresolved
conflicts among tied candidates.

## Decision

These rules supersede the statements in ADR-0149 that leave report ties
to file order and the single-row validation rule in ADR-0153 for
date-based exceedance reports. They also revise the **selection** step
of [D3.1](logs/2026-06-29-agent-decisions.md) for the latest rules.
The output remains one row per well and analyte. Regulatory tables are
unchanged.

- `build-exceedance-event` takes the entire primary event per well for
  `latest_per_location`, `date_range_latest` (inclusive), or
  `specific_event_date`. Validate every result in the selected event.
  A missing analyte stays absent. QC cannot select an event or fill a gap.
- `max_exceedance_per_location` ranks all eligible results for each well
  and analyte by ratio, then takes the latest day attaining the maximum.
  A zero ratio outranks an absent ratio. Without any calculable ratio
  (including a missing or zero screening level), use the latest day.
  A missing level still emits its warning. Conflicting candidates on
  that day block the CSV even when the analyte is unscreened.
- `build-max-result-dataset` uses the same latest-occurrence rule for the
  highest detected concentration. With `--include-nd`, an all-nondetect
  group takes its latest day. A unique maximum wins even if a lower
  measurement occurred on that day.
- `build-compliance-table` retains all eligible rows for counts and
  trends. Its summary uses the latest day attaining the maximum and
  assigns no individual sample ID. The workbook layout stays the same.

After filtering, refuse a LocationID shared by different SiteID values.
All three outputs omit SiteID, so a later reading could otherwise replace
another site's result or contribute to its counts.

Use ADR-0149 calendar days. Keep a unique source date label and use ISO
when several labels denote the same day. Use the unit registry's scale
in decimal for readings and declared screening levels alike before
comparing as floats. This avoids rounding different readings into a tie
or assigning equal values to different sides of a threshold.

For the two CSVs that identify one sample, refuse the entire output
before writing when **tied candidates** still differ in reading,
qualifier, units, nondetect limits or sample identity. Even with the same
sample ID, different sites, matrices, fractions or depths cannot share
a single row. Do not choose an ID by file order or split events by time,
fraction or depth. This decision leaves #759 open.

A refused selection leaves the earlier output in place. Following
ADR-0152, identify the stale file in the error and write FAIL to the
requested QA report. An earlier PASS must not describe this failed run.

## Consequences

The same measurements yield the same selection in either input order.
Analysts must resolve remaining ambiguities before publication.
Existing files survive a refusal. The separate ADR-0153 policy for
invalid individual rows still applies.

## Alternatives considered

Choosing an ID alphabetically invents provenance. Refusing every repeated
maximum across dates would reject a known peak even though the existing
maximum-exceedance rule already identifies its latest occurrence.
Grouping by analyte before selecting an event would reintroduce backfill.

## Related decisions

- [ADR-0149](0149-reg-table-latest-event-per-well.md)
- [ADR-0152](0152-reg-table-refusal-flags-stale-out.md)
- [ADR-0153](0153-report-commands-convert-reported-units.md)
- [Decision log](logs/2027-01-01-agent-decisions.md)
- [Issue #755](https://github.com/0bnoxide/AutoGIS/issues/755)
