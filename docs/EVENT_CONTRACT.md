# Synthetic subscription event and analyst contract

Decision owner: Palapluem / Codex. Status: implementation contract, 2026-11-03.
Resolves: Define temporal event, renewal-label, and analyst-serving contracts.

## Observation and label

Observation grain is synthetic customer × scheduled expiry, with prediction cutoff equal
to the scheduled expiry date. The subscription must occur before the cutoff and be
available by the cutoff date (inclusive). Churn means no renewal event for that opportunity in the inclusive interval
`[expiry, expiry + 30 days]`. Source completeness and evaluation freeze must cover that
interval. Labels use the latest revisions available at freeze; a late outcome correction
that adds, removes or changes a qualifying renewal advances label availability. It cannot
silently enter an earlier training cohort.
The declared completeness watermark must cover the evaluation freeze itself; a mature
horizon alone cannot establish whether later corrections were available at freeze.
This is a project-defined simulation, not the unverified KKBox competition definition.
Repeated monthly opportunities can represent reactivation; it is not a survival cohort.

## Local source intake and replay

The first local pipeline stage accepts newline-delimited JSON only when each row conforms to
`subscription-events-v1`. Each row must be a single object with unique field names after
JSON escape decoding. The v1 schema requires synthetic event/customer identifiers and only
allows `SYNTHETIC` as the source type (also the default). This is a format check, not proof
of data provenance. Never submit raw KKBox or real customer records.
`retentionops ingest-events` requires an explicit source ID and completeness watermark. It
copies the source into staging, validates payloads, duplicate/revision continuity, logical
identity, availability watermark and row reconciliation, then atomically publishes an
immutable release at `data/events/{source_id}-{release_identity_sha256}/`. The identity
includes source ID, raw-byte hash, schema, source type and completeness watermark, so a later
completeness assertion is a new version. The deterministic manifest records source identity,
raw hash, schema, watermark, row/logical-event/customer counts, quality checks and rights
boundary. Exact replays reuse the release; corruption and invalid sources fail closed without
publishing.

`retentionops run-events --source-release ...` verifies the release and manifest, derives
point-in-time features and labels, writes an immutable typed Parquet feature release keyed by
source, dataset, freeze, feature implementation and Polars version, then runs the established
temporal model evaluation and atomic serving publication.
`retentionops events` uses the same stages after generating a synthetic source. Local files
and generated data stay under ignored `data/`; do not place the Execution Kit or licensed data
in the repository.

The separate [optional cloud writer](CLOUD_INGESTION.md) rechecks the staged source bytes
and typed manifest before uploading. Its tests use fake GCS and BigQuery clients. Real cloud
execution, IAM changes and scheduling remain outside the approved local workflow.

## Bitemporal feature rules

Event key is `(event_id, revision)`; a logical ID retains customer and event kind across
revisions. `occurred_at <= available_at`. A source retains contiguous revision history
starting at 1; missing earlier revisions fail because snapshots could silently lose events.
Latest revision known by cutoff wins, including tombstones. Choose the revision **before**
filtering event time, so corrected/deleted
events cannot resurrect an obsolete value. Unknown future revisions have no effect.

Feature event windows are right-exclusive: `[cutoff - 30 days, cutoff)` for distinct active
days and `[cutoff - 90 days, cutoff)` for failed payments. Availability is inclusive at
day-grain cutoff. Plan/fee/auto-renew/start date come from the known subscription record.
Tenure is completed 30-day months, at least one. Cancellation is not a feature; future
cancellation flags and all renewal outcomes are excluded from the model feature allowlist.
Provenance includes latest contributing event/availability, source release and derived hash.

Duplicate revision keys, changing logical identities, invalid date/range/payload, ambiguous
subscription opportunities and incomplete label horizons fail closed. Missing known
subscription opportunities are explicitly excluded and counted. Corrections form a new
immutable source release. Single local writer per root remains the operating constraint.

## Activity evidence (`activity-windows-v1`)

`activity.parquet` has one row per eligible customer × cutoff, alongside `features.parquet`.
It is not a replacement for the five model columns. Each window counts unique active dates
in `[max(plan start, cutoff − N days), cutoff)` for N = 7, 30, 90. Divide by exposed
calendar days, not by the number of observed events. `exposed_days` caps at 90. Inactivity
counts complete days since the last active day (yesterday = 0) or the exposed days if none.
`recent_change` is the last seven-day share minus the preceding up-to-23-day share. It is
null with no preceding exposure. `latest_available` and `revised_inputs` include the plan
and known activity revisions that moved a once-eligible date out of range. Labels, receipt
bits and renewal evidence are absent. The feature identity includes the artifact hash,
implementation and schema. An existing damaged artifact is rejected, never overwritten.

`activity-receipt` reads a **separate pre-transfer** synthetic export. Both receipt formats
bind source ID, type, schema, completeness date and freeze. Neither contains customer rows.

- Default `activity-windows-v1`: one row count and a digest over sorted eligible keys,
  capped exposure and a 90-bit active-day mask per key. A mismatch cannot identify a cutoff.
- `--by-cutoff` selects `activity-cutoffs-v2`: four ordered `cutoffs` entries, including
  empty windows. Each entry has `cutoff`, `eligible`, `active_days`, `exposure_sha256` and
  `activity_sha256`. Count each subscriber once per distinct active day, after resolving
  known revisions, within their exposed portion of the preceding 90 days. A day can count
  at several cutoffs. A producer needs at least one eligible plan across the four windows.

For each v2 cutoff, sort eligible keys by synthetic ID. Hash `{cutoff, plans}` with
`plans = [[id, exposed_days], ...]`, then `{cutoff, days}` with
`days = [[id, exposed_days, day_mask], ...]`. Bit zero represents yesterday. Use the same
`canonical_hash` as other identities (UTF-8 `json.dumps` with `sort_keys=True`).
`content_sha256` covers the receipt before adding that field, so accidental edits to a
count or fingerprint do not become a diagnosis. `receipt_sha256` identifies the whole
receipt, including `content_sha256`. Neither checksum authenticates the producer.
The artifact and summary `schema_version` remain `activity-windows-v1` in both cases.

`check-activity --source-release ID --activity-receipt PATH` verifies the ingested release
and prints aggregate delivery evidence only. It uses the same scan as replay but stops
before staging features, training, logging a job or publishing. It does not certify labels,
model eligibility or the integrity of an existing feature or score release.

`run-events --activity-receipt PATH` compares that receipt (at most 4096 bytes, unique JSON
fields) to the replay before training. A missing file supplied by argument, malformed receipt
or mismatch fails the attempt. A mismatch records `ActivityDeliveryMismatch`; recover the
original export and receipt, ingest corrected bytes as a new release and retry explicitly.
Omitting the option, including on the quick demo, records `not_checked`, never `matched`.

A match checks the same dates, not transport authenticity, extra events on the same day,
telemetry never observed upstream or delivery of payments and renewals. Both sides use the
same derivation. The receipt is evidence at replay, **not** a feature or proof that the
check was available at prediction time. It cannot turn silence into a causal diagnosis.

On a v2 match, `model-status.activity.cutoffs` contains only the four cutoff dates, eligible
counts and active-day totals. The dates and eligible counts must match the published cohorts.
The 90-day total must include the 30-day feature sum and at most 60 more days per plan. The
source identity binds the exact totals. Legacy and unchecked summaries have no cutoff list.

A failed replay may instead have `RunInfo.activity_failure`: the received `source_release_id`,
producer `receipt_sha256` and a chronological list of affected cutoffs. Compare eligible
keys and exposure first (`population`). With identical keys and exposure, report unequal
subscriber-day totals as `day_total` and different patterns at equal totals as `day_pattern`.
Each difference has separate `producer` and `received` aggregate counts. Missing, invalid
or out-of-scope evidence cannot support this attribution. No diagnostic means no comparison
is available, not that delivery matched. See the [runbook](OPERATIONS.md#investigate-a-cutoff-difference).

The other `model-status.activity` counts cover the scored cutoff. Among plans exposed for
at least 30 days, `silent_30d` counts zero active days and `sharp_decline` counts a fall of at least 30
percentage points. Snapshot and pre-evidence releases return null. The activity summary is
bound to the model via the source manifest, so checking a receipt changes the identity even
when all feature rows and predictions match.

## Analyst-serving contract

Default risk view is the active model's scored historical test cohort. Support bounded
pagination, customer search, risk band and auto-renew filters, descending probability order,
customer detail with actual feature values, cohort summaries and model/data/job status.
Every view carries model/source/cutoff lineage. Cohort observed churn uses mature eligible
rows as its denominator; predicted risk belongs only to the scored test cohort.

System reports `quality_summary.review_curve` as cumulative counts over the scored cohort.
For a requested `top_pct` in 5, 10, …, 100, take the first `ceil(n × top_pct / 100)` rows by
descending probability, breaking ties by ascending customer ID. Only then apply filters,
count matches and paginate. The queue uses the same order and release as the curve. Both
`risk` and `workspace` require `model_version` with `top_pct` (422 if missing or invalid).
Each query field may appear once. The review and customer APIs reject unknown or repeated
filters with 422. The web proxy rejects unsupported keys per resource with 400; the Risk
page blocks repeated review parameters before requesting a ranking. The API's 422 `detail`
is a string for cross-field checks or an array for field validation. See the generated
[OpenAPI contract](../contracts/openapi.json) for response shapes and status codes.
With or without a percentage, a queue version different from the active one returns 409. In
contrast, customer detail can explicitly read a previously displayed verified release.
Neither subscriber response includes the row's label. This synthetic display is not a
privacy guarantee for small groups or an approved interface for real subscriber data.

`overview.fee_exposure` uses these same 20 prefixes before filtering. It contains only
`top_pct`, `reviewed`, the sum of fees, the sum of fee × probability, and the sum of
probabilities. No label enters those sums. See [scenario math](ANALYST_UX.md#campaign-simulator).
`model-status.mean_abs_shap` and `customer.explanation` are null for older releases. For
new releases the [five contributions](ML_EVALUATION.md#explaining-a-published-score) must
reconcile on read, publication and restore. They do not enter the AI request.

The Next.js product has System, Overview, Risk explorer, Cohorts, and Data & model views. Errors,
loading, empty results and stale historical cutoffs are explicit. UI feature values describe
observations; do not invent causal explanations, saved customers or proven campaign ROI.
Job attempts remain readable even before the first publication, so an initial failed run can
be diagnosed. The local app binds to loopback; cloud authentication/deployment is a separate
gated task.
