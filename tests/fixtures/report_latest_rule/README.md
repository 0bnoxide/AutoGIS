# report_latest_rule — synthetic multi-event fixture for #710

Synthetic data only. Used by `tests/envmon/test_report_latest_event.py`.

- `results.csv`: wells MW-A and MW-B, each with two events on different dates.
- `same_date.csv`: wells MW-C and MW-E, the same-date conflict cases. The
  table refuses them (see "Owner answers").
- `screening.yaml`: Benzene 5, Toluene 1000, Xylenes 10000 ug/L.

Every QC row (`-TB`, `-MB`, `-FD`) carries the value `777`, which no primary
row has. Each one is placed last for its (well, analyte), so naive last-row-wins
would pick it. The test checks that `777` never appears in the
`generate-reg-tables`, `build-max-result-dataset` or `build-compliance-table`
output, in either row order.

## Rules compared

- **Rule 1, latest event per well: DECIDED.** Owner decision of 2026-12-18,
  recorded in ADR-0149: "Use latest event per well: only primary results from
  each well's latest sampling event, leave analytes blank if they weren't
  tested in that event (don't fill from older events), and keep the existing
  QC exclusion."
- **Rule 2, latest result per (well, analyte): not adopted.** Kept here for
  contrast only.

Cell tokens are the ones the renderer writes: `—` means no row,
`**` marks an exceedance, and `ND` is a nondetect qualifier.

- The "Base" columns are real `generate-reg-tables` output at `ed0523f`, in
  file order and in reversed row order.
- The rule 1 and rule 2 columns were worked out by hand.
- On `results.csv`, the rule 1 column is now pinned by
  `test_reg_table_keeps_each_wells_latest_event_only`.

### results.csv

| Well | Analyte | Base, file order | Base, reversed | Rule 1 (decided) | Rule 2 | Notes |
|---|---|---|---|---|---|---|
| MW-A | Benzene | 8.0** (Q1) | 3.0 | 3.0 | 3.0 | Older Q1 row sits after Q2 in the file |
| MW-A | Toluene | 100 (Q1) | 100 | — | 100 | Not tested in the latest event (06-15) |
| MW-A | Xylenes | 40 (Q1) | ND | ND | ND | |
| MW-B | Benzene | ND | 6.0** (Q1) | ND | ND | MW-B's latest is 05-01, its own date, not the site's 06-15 |
| MW-B | Toluene | 2.0 | 2.0 | 2.0 | 2.0 | |
| MW-B | Xylenes | — | — | — | — | Never tested |
| | Exceedances | 1 | 1 | **0** | 0 | |

### same_date.csv

| Well | Analyte | Base, file order | Base, reversed | Rule 1 | Rule 2 | Same-date ambiguity |
|---|---|---|---|---|---|---|
| MW-C | Benzene | 7.0** (PM) | 3.0 (AM) | REFUSE | (conflict) | Two primary samples, MW-C-AM (3.0) and MW-C-PM (7.0), both on 2026-06-15 |
| MW-C | Toluene | 20 (AM) | 50 (Q1) | 20 (event = date; reported when nothing conflicts) | 20 | Only MW-C-AM tested it on 06-15 |
| MW-C | Xylenes | 10 (Q1) | 10 (Q1) | — | 10 | Not tested on 06-15 |
| MW-E | Benzene | 6.0** | 4.0 | REFUSE | (conflict) | Same sample MW-E-Q2 has two primary rows: 4.0 and 6.0 |
| MW-E | Toluene | 2.0 | ND | REFUSE | (conflict) | Same sample, ND and 2.0 |
| MW-E | Xylenes | — | — | — | — | Never tested |
| | Exceedances | 2 | 0 | no workbook; exit 1 | n/a | |

`build-max-result-dataset` and `build-compliance-table` give the same output in
both row orders on both files. They aggregate (maximum and counts) over every
primary row, so they do not pick one row and #710's rule does not apply to them.

## Owner answers (2026-12-18, recorded in ADR-0149)

1. An event is defined by the **sample date**. All primary rows on a well's
   latest `SampleDate` form one event, so MW-C-AM and MW-C-PM merge.
2. Different values on that date: **the whole table is refused.** The
   command raises a blocking `reg_table_conflicting_results` error, exits 1
   and writes no workbook. Every conflict is listed.
3. Two different values within one sample: handled **the same as the
   same-date case** (MW-E).
4. Identical duplicate rows (same value and same qualifier) are **not a
   conflict**. A difference in qualifier alone (3.0 vs 3.0 J, or ND vs a
   detect) is a conflict.

`test_samples_on_one_date_form_one_event` uses a variant in which MW-C-PM
Benzene equals MW-C-AM's 3.0, so the readings are identical and there is no
conflict. The merged event then reports Benzene 3.0 and AM-only Toluene 20,
and Q1 Xylenes stays `—`.
