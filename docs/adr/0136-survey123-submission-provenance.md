# ADR-0136: Survey123 submission provenance tracer

**Status:** Accepted

**Date:** 2026-09-12

## Context

Issue #414 records an incident where field submissions existed upstream of
a client's visible endpoint. Manual device database inspection was required
to establish provenance and produced-record counts. The owner explicitly
requested implementation on 2026-09-12, authorizing this optional-track tool.
The other Survey123 phase gates remain unchanged.

## Decision

Add `envmon trace-survey123` and one stdlib-only core module. Reuse Phase 2's
`LayerPull` and canonical `payload_hash`. Read closed SQLite exports through
a read-only transaction; select one exact payload root. Read complete saved
snapshots in the base install or query single layer URLs with the existing
lazy profile provider and optional `survey123` dependency. Complete pulls
compare OBJECTID inventories before and after retrieval; delta streams are
not accepted as absence evidence.

Match exact configured stable fields, normalizing UUID representation only.
Preserve duplicate and invalid-ID evidence, exclude ambiguous identities from
new-work counts, and never fabricate matching IDs. Unsent device rows have no
GlobalID yet; they get a device-local identity from the row's `created` stamp that
can never match hosted or client evidence (#679). Parent submissions are the
count unit. Inbox copies, drafts, edits, and rows whose new-vs-edited state is
unknown cannot become new-ready quantities. A real export (#679) showed
`__meta__.editMode` is 1 on every sent row, so new-vs-edited comes from the
Surveys `created`/`updated` stamps (equal means new), with editMode kept only
for exports without those columns. Keep per-leg observation counts distinct from the
device-derived new-work subsets.

Write a JSON evidence report, records CSV, and counts CSV together in a new
directory. Refuse existing outputs; do not modify inputs, portal data, or
sync state. Record source hashes, timestamps, and per-record evidence without
raw form fields or credentials. Use semantic exit 2 for report findings.

Absence means not visible in the supplied access scope and observation time.
It does not establish a QA hold or historical delivery. See the
[submission provenance guide](../survey123-submission-provenance.md) for the operator contract.

The owner accepted the tracer on 2026-12-08 following the synthetic, real-device,
and live non-production checks. Pagination was outside the acceptance criteria.
See the [#414 acceptance record](https://github.com/0bnoxide/AutoGIS/issues/414#issuecomment-7537679737).

## Consequences

### Positive consequences

- Offline transport reconciliation is installable without ArcGIS or ArcPy.
- Progress counts retain an inspectable identity/evidence trail and do not
  count downloaded inbox copies or repeated observations as new work.
- Explicit scope, timestamps, and unknowns prevent overclaiming delivery.

### Negative consequences

- Operators must select the correct payload root and identity fields and
  attest completeness for saved snapshots; the tool cannot infer a crosswalk.
- All records for the selected source are held in memory; streaming/external
  joins are deferred until real exports demonstrate a memory constraint.
- No historical payload-delivery proof, attachment/repeat tracing, or live
  cross-server transaction. Real device schemas may require a later reader
  revision; current format support is documented and fails closed.

## Alternatives considered

- Reuse incremental JSONL directly: rejected because a delta cannot prove
  current absence and contains multiple operations on the same identity.
- Extend five-source sampling-event reconciliation: rejected because its
  identities, sampling lifecycle, and outcome precedence serve another job.
- Guess device fields or synthesize GlobalIDs: rejected because guesses
  would destroy the evidence the tool is intended to provide.

## Related decisions

- [ADR-0112](0112-survey123-optional-add-on-roadmap.md)
- [ADR-0116](0116-survey123-phase2-submission-sync.md)
- [ADR-0123](0123-survey123-phase3-event-reconciliation.md)
- [Issue #414](https://github.com/0bnoxide/AutoGIS/issues/414)
