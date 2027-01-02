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
