# Agent decisions for 2027-01-01

## Tied report results (#755)

Owner approved both selection rules for PR #793 in [ADR-0155](../0155-report-selection-ties.md).

**Decision** Keep all primary rows for maximum and compliance statistics.
When a converted maximum occurs on several days, report its most recent
occurrence, following the existing maximum-exceedance rule. Date-based
exceedance rules use the well's selected calendar day (ADR-0149).
A single-sample CSV cannot name one sample if tied winners still
disagree on readings, nondetect limits or sample IDs. Refuse it before
writing. Keep the original date text where it is unique, otherwise show
the shared day in ISO form.

**Reasoning** The most recent occurrence is an actual observation of the
maximum. Selecting a sample ID by file order would invent provenance.
Compliance only reports the date of the maximum and retains the counts.
The regulatory table and its fraction and depth policy are unchanged.

**Revisit if** The owner specifies a different occurrence for repeated
maxima or a format that can carry several sample identities per result.

## Regulatory table rows and detection flags (#759, #778)

**Decision** After the owner's approval, keep the analyte and MCL columns
together. Add populated fraction and depth fields to the left of the
analytes when a sheet contains multiple sample combinations. Reject
ambiguous site IDs before interpreting rows as fractions of a single well.

**Reasoning** Each sample remains readable across analytes without adding
one column per depth. Preserve exact depth identity with decimal keys and
write long numeric labels as text when Excel would round them. Use explicit
canonical nondetect flags as well as the existing qualifiers. An EDD export
can flag a nondetect while leaving the qualifier and numeric result blank.

**Revisit if** The regulatory format gains site columns or requires
fraction-specific screening levels. See [ADR-0149](../0149-reg-table-latest-event-per-well.md)
and [ADR-0151](../0151-reg-table-converts-reported-units.md).
