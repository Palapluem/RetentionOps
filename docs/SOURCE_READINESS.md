# Which subscription source can we use?

**Decision as of 29 December 2026: none outside the project generator.** No external
source contract or business definition has been approved for this project. Do not request
a sample, credentials or account access. [ROP-040](https://github.com/Palapluem/RetentionOps/issues/72)
asks for decisions before access. This document gives the responsible people a review
procedure. Passing tests, changing a JSON value or merging a PR cannot grant permission.

## Choose the claim first

| Candidate | What it could support | What stops us now |
|---|---|---|
| Project-generated events | Local development, a public synthetic demonstration and tests of the [expiry-day simulation](EVENT_CONTRACT.md#observation-and-label) | Not evidence of real behaviour, source rights, economics or a live service |
| Project-generated snapshots | Smoke test for a supplied feature table | Dates are supplied, not reconstructed from events |
| KKBox | Only a purpose explicitly permitted by the governing terms, with a source-specific review of the actual fields and target | [Rights unverified](DATA_CONTRACT.md#authorized-source-boundary). No authenticated terms decision, accepted agreement or approved processing here. A public competition page is insufficient. |
| Flat external churn table | At most a separately authorized, isolated offline baseline against its own documented target | No approved source. A row and a churn flag cannot establish a renewal opportunity, correction history or what was known when scoring. |
| Longitudinal subscription and settlement histories | Potentially an as-known replay, then a separate prospective shadow study | None selected. Need operator-visible history, complete outcomes, business adjudication and every applicable permission below. |

A file that passes a schema check has not proved its origin. Never rename external keys
`SYN-*`, set `source_type` to `SYNTHETIC` or submit outside records to the local demo,
including the optional cloud writer or AI. A future approved study needs a separate,
reviewed implementation and environment. No customer contact or intervention is proposed.

## Data owner: decide each use separately

The [public register](../contracts/source_policy.json) contains only non-sensitive states.
`NOT_ESTABLISHED` means **stop**, not that a rights holder has refused. The data owner
must show authority over the exact source, version and purpose; involve the licensor and
privacy/legal reviewer where required. Inspect controlling terms in their authorized
system. Do not accept terms or transfer data on somebody else's behalf.

| Use | Current decision | Question the data owner must answer privately |
|---|---|---|
| Local analysis | Not established | May named analysts inspect these minimum fields, on which approved host, for which study and period? Include temporary copies and linkage. |
| Cloud transfer | Not established | Which processors, locations, transfers, object versions, logs and backups, if any, are permitted? Local permission does not cover remote notebooks or hosted CI. |
| Training | Not established | May the team fit, select, validate and evaluate models on the specified cohorts for this purpose? Include reuse and any restrictions on outputs. |
| Derived artifacts | Not established | May the team create, retain, reload or export each feature table, label, model, score, attribution and diagnostic? Decide by artifact class and recipient. |
| Aggregate presentation | Not established | Which measures, audiences and channels are permitted? Require disclosure review, including small cells, complementary suppression and differencing across releases. Public and internal audiences differ. |
| Shadow scoring | Not established | May a named operator score new unlabelled cohorts in isolation and later link mature outcomes? No targeting, contact, automated actions or model promotion. |

Record one decision per requested use: **permitted within stated limits**, **denied** or
**unresolved**. Unrequested uses stay off. Combine permissions by intersection: local fitting
that saves a model needs local analysis, training **and** the applicable artifact rights.
It grants neither cloud processing nor a presentation. A cloud denial need not end a
permitted local study. If a required decision is absent, contradictory, expired or revoked,
stop that workflow. A budget, a delivery receipt and a successful quality check cannot
change the result.

### Private decision record

Complete this in the owner's approved restricted system, **not** a file in this checkout.
Use the same contract revision for all signatures. Collect descriptions and decisions,
not sample rows. A blank field is unresolved, never an implicit exception.

| Responsible person | Record and verify before access |
|---|---|
| Data owner | Authority and governing version, purpose, population, field allowlist, classification, roles, permitted recipients/locations, each use decision with constraints, review and expiry dates, revocation contact |
| Feed owner and data engineer | Source dictionary and business timezone, first visibility of each revision, keys and cardinalities, schedules, independent coverage and correction guarantees, gap handling and exclusions |
| Business owner | At-risk definition, decision instant, grace, settlement and reversal semantics, dispute treatment, examples checked by hand, expected counts and exclusions, disagreements and resolution |
| Privacy/security and deletion owners | Access tests, key custody, output controls, retention schedule by copy, withdrawal process, deletion rehearsal and verification evidence |
| Accountable data and business owners | Explicit dated disposition on the same source contract and reviewed examples; record authority, version, effective window and evidence reference privately |

An adverse decision is a valid outcome. A changed source, mapping, purpose, audience,
processor, timezone or label policy requires a new review. Keep the superseded decision
under the approved retention policy. Recheck before each new use and at expiry.

## Minimum necessary evidence

The following are **requirements to verify**, not statements about available columns.
Agree on a business clock, inclusive/exclusive boundaries and ordering of ties before
mapping any fields. A day without a time may be usable only for an approved end-of-day
question. Never use it to imply earlier intraday knowledge.

| Fact and grain | Evidence and reconciliation required |
|---|---|
| Subscriber and entitlement | A purpose-scoped pseudonym, stable plan/opportunity reference, paid scope, effective start/end, scheduled expiry and status as known then. Count candidates before joining outcomes. Reconcile splits, merged accounts and migrations. |
| Logical event × revision | Invariant owner/kind, occurrence/effective time, first usable time and ordering for **each** revision, including corrections, reversals and deletions. Explain gaps, repeated keys and timestamp ties. A final overwritten row is insufficient. |
| Opportunity × cutoff | Exactly one at-risk opportunity per subscriber and prediction cutoff for this proposal. Count missing and competing plans separately. Resolve revisions before testing plan eligibility. Do not select the most expensive or last file row. |
| Activity and billing | Establish coverage from the start of every required lookback. Aggregate independently per eligible key before joining; assert the left join preserves keys and row count. Reconcile time units, currency, distinct payment attempts versus activity days. Unknown coverage is not zero use. |
| Renewal and settlement history | Identify the exact opportunity, effective settlement, void/reversal links and disputes. Allow multiple attempts; aggregate to one outcome after revision resolution. Count unlinked and multiple matches. A cancellation request or payment attempt alone is not a settlement. |
| Independent controls | Establish subscription and feature availability at decision time, outcomes covered through grace, when that coverage became known and revision history through evaluation freeze. Reconcile against authoritative totals including quiet days. A receipt checks transfer, not upstream capture. |

For prospective inputs require event time ≤ first usable time ≤ prediction cutoff. Use the
later of authoritative visibility and availability to the intended scoring process where
both matter. Keep occurrence, ingestion, correction visibility and coverage separate. Do
not infer availability from a file name, row order, today's extract time, the latest event,
a blanket lag or a timestamp copied from occurrence. Never use an outcome to reconstruct
eligibility or update a prediction in place.

**No trustworthy availability?** Stop the affected point-in-time claim. Ask whether an
authenticated, immutable capture history can prove a conservative first usable instant for
each version, including deletions. If not, propose a new prospective collection window
only after authorization. Do not backfill a history from today's state. A separately
licensed static comparison must declare its split, target limitations and leakage risks;
it cannot validate this forecast. If the required business examples cannot be approved,
this source remains blocked for ROP-040.

## Key separation, retention and deletion

1. The source custodian keeps direct identifiers, mapping and re-identification keys outside
   the study. Use a study-specific pseudonym. Separate key custodians, analysts, operators
   and deletion reviewers; verify an analyst cannot retrieve the map, join across purposes
   or export row-level results. Treat pseudonyms, scores and trained artifacts as restricted
   until reviewed. A hash alone does not anonymize a person.
2. Before access, inventory each copy: landing and staging, failed or quarantined inputs,
   features and labels, model checkpoints, scores, explanations, caches, notebooks, exports,
   diagnostics, logs, object versions, replicas and backups. For **each**, specify custodian,
   locations, allowed use, start trigger, maximum duration, exact deletion date, withdrawal
   deadline, method, backup expiry, exception authority and independent verifier. No dates
   are approved here. If a copy cannot meet the requirements, do not create it.
3. Once an environment is approved, rehearse with generated markers. Test denial, expiry
   and withdrawal: stop jobs and sharing, revoke access, trace descendants, remove or
   isolate affected copies, verify version history, and test a restore cannot reintroduce
   deleted material. Retire affected models until permitted remediation is verified. Recheck
   inaccessible backups at expiry. Escalate a failed deletion or conflicting preservation
   duty to the accountable owner; never silently extend use or destroy required evidence.
4. Keep a restricted, independently verified disposition for each copy, including failures,
   exceptions and residual deadlines. Deleting a working file, restoring an old model or
   recording a quarantine reference is not a deletion test. This is a required future
   exercise, not a claim that the current local store implements erasure.

## Sign-off and public response

The business owner and an independent reviewer should each work the
[synthetic examples](RENEWAL_REVIEW.md) before seeing the answer key. Compare
eligibility, outcome, first defensible date and reason for at least one positive, one
negative and one ambiguous case. Record differences privately; revise the definition,
examples and temporal checks together, then repeat. **No access**
until the responsible humans approve the reviewed source contract and examples, all
required purposes and controls hold, and the separate [environment and pilot decisions](PRIVATE_PILOT.md)
apply to the proposed use. A synthetic rehearsal can proceed independently.

Only post a non-sensitive outcome and a safe evidence reference on the
[decision issue](https://github.com/Palapluem/RetentionOps/issues/72). For example:
`External use blocked; owner review pending. Evidence: public synthetic exercise, ROP-040.`
Never post terms, signatures, private links, paths, accounts, identifiers, data, secrets or
access instructions. If even a reference would reveal sensitive information, direct the
reviewer to the custodian through the approved private process.
