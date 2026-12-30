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
silently enter an earlier training cohort. The [monthly deadlines](ML_EVALUATION.md)
apply even between two training months. Producer and consumer can agree perfectly about
a late correction. Only input inspection and replay enforce the deadlines before staging;
a receipt-only match does not assert training eligibility.
The declared completeness watermark must cover the evaluation freeze itself; a mature
horizon alone cannot establish whether later corrections were available at freeze.
This is a project-defined simulation, not the unverified KKBox competition definition.
Repeated monthly opportunities can represent reactivation; it is not a survival cohort.

The separate [business-owner worksheet](RENEWAL_REVIEW.md) asks about an earlier
prediction, paid settlement and independent confirmation of outcome coverage. This
simulator has no settlement ledger, dispute state or independent label-confirmation
clock. Do not use its binary outputs to adjudicate unresolved business cases.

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

## Incremental availability intervals

The [producer and operator contract](INCREMENTAL_INGESTION.md) is optional. It accepts
only the same project-generated events. Each [batch proof](../contracts/event_batch.schema.json)
links an inclusive `complete_through` to the prior checkpoint. After the nonempty initial
history, select by **availability** in `(previous complete_through, complete_through]`.
An old occurrence with a newly usable correction belongs to the new interval. A genuinely
missed earlier revision is not a new arrival: stop, retain the prior chain and investigate.

The [operator report](../contracts/increment_report.schema.json) separates appended rows
from cumulative history. Only `sealed` identifies a materialized event release. It needs
the producer's original full proof and freeze; an activity-only receipt is insufficient.
The checkpoint distinguishes physical transfers. The release ID identifies the assembled
bytes and source scope, not the batch partition or an approval. Recheck the full receipt
for inspection and replay. All existing freshness, visibility and deadline rules still apply.

## Bitemporal feature rules

Event key is `(event_id, revision)`; a logical ID retains customer and event kind across
revisions. `occurred_at <= available_at`. A source retains contiguous revision history
starting at 1; missing earlier revisions fail because snapshots could silently lose events.
Latest revision known by cutoff wins, including tombstones. Choose the revision **before**
filtering event time, so a correction or deletion cannot resurrect an obsolete value.
Future revisions cannot affect a cutoff feature.

Feature windows start at the later of plan start and `cutoff − N days`, and exclude the
cutoff. Count distinct active dates for N = 30 and individual failed payments for N = 90.
Availability includes the cutoff date. The known subscription supplies the plan, fee,
auto-renew status and start date.
Tenure is completed 30-day months, at least one. Cancellation is not a feature; future
cancellation flags and all renewal outcomes are excluded from the model feature allowlist.

`feature_max_event_at` uses the selected plan and the latest visible records inside the
windows. `source_max_available_at` also includes a visible correction that moved a
previously qualifying record out of a window or resolved a competing plan for this expiry.
A correction known on 30 September can explain a zero count that day even if its new
occurrence date is in June. Do not move the feature event date to 30 September or borrow
availability from outcomes, unrelated histories or records learned after cutoff.

Duplicate revision keys, changing logical identities, invalid date/range/payload, ambiguous
subscription opportunities and incomplete label horizons fail closed. Missing known
subscription opportunities are explicitly excluded and counted. Corrections form a new
immutable source release. Single local writer per root remains the operating constraint.

## Full export receipt (`source-delivery-v1`)

`source-receipt` covers the entire validated synthetic export, including out-of-window
records, superseded revisions, corrections after a cutoff and tombstones. The comparison
is about transport, not feature visibility. Only the temporal rules above determine what
enters a snapshot or label. A receipt is neither a model input nor a new eligibility rule.

Produce the receipt **before transfer**. The envelope has `schema: source-delivery-v1`,
`event_schema: subscription-events-v1`, `activity` (a complete `activity-cutoffs-v2` receipt
including source ID, source type, watermark and freeze), `feeds` and `content_sha256`. Both
receipt formats use `H(x) = SHA256(UTF8(json.dumps(x, sort_keys=True)))`. Each envelope's
`content_sha256` excludes only its own checksum. The digest of the complete source receipt
identifies the producer evidence. These checksums detect edits, not sender identity.

`feeds` always lists `subscription`, `activity`, `payment_failed`, `renewal`, `cancellation`
in that order, including empty feeds. Each row has `feed`, `revisions` (all rows),
`logical_events` (distinct event IDs), `keys_sha256` and `content_sha256`:

1. Within each nonempty subscriber/feed group, sort by `(event_id, revision)`. Compute
   `H({"customer": id, "keys": [[event_id, revision], ...]})` and separately
   `H({"rows": [event, ...]})`. Each event is the full validated JSON-mode record,
   including defaults, customer, dates, plan fields, deletion state and revision.
2. For each digest family independently compute `H({"feed": feed, "groups": sorted(hashes)})`.
   Empty feeds use `[]`. No per-subscriber hashes leave the scan. File ordering, line
   endings, field order and spelling out default values do not change these fingerprints.
   Raw-byte release IDs can still differ. Multiple same-day payments remain distinct.

`check-source --source-release ID --source-receipt PATH` and `run-events` with the same
flags compare the entire receipt, not just the envelope checksum. The file must be a
unique-key UTF-8 JSON object of at most 4096 bytes. The source and activity flags are
mutually exclusive. A read-only check is not saved consent to publish. Both paths verify
the ingested release against its own immutable byte hash and quality report first. A
mismatch blocks feature staging, fitting and activation. Only replay records a job.

A match adds `source_delivery` to the source manifest and model status. Its ordered counts
must reconcile with the export and its activity digest with the matched v2 evidence. Each
eligible opportunity requires a plan revision; each active subscriber-day within a cutoff
requires a logical activity event. The model identity binds the summary. The API reads
neither raw events nor the original receipt. Unchecked, activity-only and legacy releases
return `source_delivery: null`. Restore verifies the target's own evidence.

`SourceDeliveryMismatch` may carry `RunInfo.source_failure`: the received release ID,
producer receipt digest, an ordered subset of feed differences and any affected activity
cutoffs. Classify by revision count (`volume`), then ownership or revision keys (`keys`),
then other normalized fields (`payload`). This ordering reports the first difference per
feed, not an exhaustive cause. A stale checksum, incompatible scope or impossible counts
cannot justify attributing the failure to a feed. The optional run-bound diagnostic never
changes the active evidence. See the [operator steps](OPERATIONS.md#investigate-a-source-mismatch).

## Scheduled delivery (`source-freshness-v1`)

`check-freshness` answers one question for one expected source at the close of a named day.
It never chooses a release, reads a wall clock, polls a service or uses a model freeze. The
operator supplies a non-sensitive synthetic `--source-id`, `--expected-through` coverage
target, inclusive `--due-on` deadline and `--observed-on` day. All are `YYYY-MM-DD` dates
on one agreed calendar. The target cannot be after the deadline or observation. Gaps use
calendar days, including weekends. [Terms](../GLOSSARY.md) · [report schema](../contracts/source_freshness.schema.json).

Choose exactly one observation:

- `--no-delivery`: an explicit statement that nothing arrived for the schedule. `delivery`
  is null. No directory is required. A nonexistent or invalid release is **not** evidence
  that a delivery was missed.
- `--source-release ID --feed-status PATH`: verify the immutable synthetic intake, including
  byte hash, revision history, manifest, expected source and quality counts. No eligibility,
  labels, receipt or training cohorts are required. Interleaved rows can use a private
  temporary file. Discard partial observations before regrouping.

The [control file](../contracts/feed_status.schema.json) is a regular, non-symlink, unique-key
UTF-8 JSON object of at most 4,096 bytes. Require `schema_version: synthetic-feed-status-v1`,
exact `source_release_id`, `received_on`, matching `observed_on` and a `through` object.
Both the declared export watermark and every reported feed watermark must be on or before
receipt. Receipt must be on or before observation. A feed can be ahead of or behind the export
claim. These are independent observations, not reasons to replace the export watermark.

`through` requires all five feed names. A date means upstream coverage through that day;
explicit null means unreported. Missing names, extras, repeated or escaped duplicate keys,
unknown schemas, times and numeric epochs are invalid. Controls are supplied assertions for
a synthetic rehearsal. They are not authenticated heartbeats. No event timestamp, number
of rows, job status or receipt match substitutes for the control.

For a selected release, return `received_late_days = max(0, received_on − due_on)` and
`export_gap_days = max(0, expected_through − complete_through)`. Report `feeds` in receipt
order. Count all revisions, including superseded versions and tombstones. `last_occurred_at`
and `last_available_at` are independent maxima over those revisions, both null for zero rows.
They provide context only. `gap_days = max(0, expected_through − through)` yields `covered`
at zero and `behind` otherwise. An unreported feed has null gap and state `unreported`.

| Condition at close of observation day | `state` | Exit |
|---|---|---|
| Export and all five controls cover the target; received by the deadline | `covered` | 0 |
| Same coverage, but received after the deadline | `late` | 4 |
| No delivery, export shortfall, behind or unreported feed, before deadline | `pending` | 3 |
| Same unresolved cases, on or after deadline | `overdue` | 4 |

Invalid evidence or contradictory dates exit 1. Invalid CLI use exits 2. Neither returns a
report. `overdue` takes precedence over a late arrival with incomplete coverage; the arrival
lag stays visible. Observing an on-time delivery later does not make it late. Results contain
no event rows, subscriber IDs, paths or labels. `check-freshness` writes only to stdout.
[Investigation](OPERATIONS.md#check-a-scheduled-delivery).

## Operator review (`quality-review-v1`)

`record-quality` runs the same independent freshness check. It does not import a saved
report. For a delivery, require the exact release, control, original full receipt and an
explicit freeze no later than receipt. Repeat `inspect-inputs` on the verified release.
The freeze is for historical evaluation. The coverage target is the knowledge date for the
following **separate** synthetic screens. Neither changes the four feature cutoffs.

Within each subscriber, select the highest available revision per logical ID by target,
then exclude tombstones. Count the following over the visible export, not sliding windows:

- `similar_plan_groups`: groups of two or more distinct subscriptions with identical
  occurrence day, scheduled expiry, start, fee and auto-renew status. Count each group
  once. This is a proxy, not an approved business key. A second plan already known for
  the same cutoff still fails the existing eligibility check. A similar plan learned
  later can instead warrant review without changing that cutoff.
- `high_fee_plans`: plans with monthly fee ≥500 simulated units. Fees outside `(0,10000]`
  fail intake. `high_payment_days`: subscriber-days with ≥5 distinct payment failures.
  These fixed [predeclared screens](https://github.com/Palapluem/RetentionOps/issues/73#issuecomment-8177001379)
  require only one qualifying group, plan or day. They fit no statistics and do not adjust
  for seasonality. Do not port them to real data without owner-approved units and support.
- `multiple_payment_days` and `repeated_activity_days`: days per subscriber with ≥2 events
  of that kind. Neither count alone raises a duplicate alert. Keep all payments. Count the
  date once in the activity feature. Never delete, cap or relabel an event.

Repeated physical `(event_id, revision)` keys fail intake with `DuplicateRevisionError`.
An intake failure has a pipeline attempt ID, not a new release. A successful preflight
adds the full receipt digest, a limited-support flag (any month below 100), any volume
or distribution review and any later count change. A rejected preflight leaves those
four fields null. A declared absence has neither a batch nor checks. Malformed schedule
or control evidence does not create an observation. See the [action table](OPERATIONS.md#record-a-quality-review).

The [record schema](../contracts/recorded_quality.schema.json) separates the review from
`new_alerts` for that invocation. The content-addressed observation run is `H({policy_version,
freshness, checks})` using the canonical receipt encoding. It is not a pipeline run ID.
The API rechecks the evidence and derives the action, ordered findings and quarantine
reference. The browser checks the digest and the [generated rules](../apps/web/lib/quality-policy.json).
These checks detect inconsistency, not a malicious writer or a missing log backup.

## Input monitoring (`event-input-drift-v1`)

`inspect-inputs --source-release ID [--source-receipt PATH]` verifies an immutable event
release, derives the same eligible snapshots as replay and checks each label deadline. With
an explicit full receipt, transport must match first. Without one, `delivery` is `not_checked`
and `receipt_sha256` is null. See the [inspection schema](../contracts/input_inspection.schema.json).
There is no job, model, persisted comparison or authorization to replay. Interleaved sources
may use the same private, temporary regrouping file as other checks.

The reference is all eligible June and July rows, including separate opportunities for the
same subscriber. Never average two normalized monthly histograms. For each of August and
September independently, let `n` be the pooled training size and `m` the comparison size:

- Both training months need at least 100 rows. Otherwise `volume_change` and `volume_review`
  are null and `features` is empty for both comparisons. Report the four sizes regardless.
- `volume_change = (2m − n) / n` compares against a single average training month. Review
  when the absolute change is at least 20%. Below 100 comparison rows, retain the volume
  check but return no distributions for that month. Inspection may show a missing month
  as zero. Fitting still requires four cohorts and both classes in each.
- For each approved input, count rows by fixed bins. Each edge starts the next bin, including
  the edge value. The first bin contains all valid values below the first edge, the last
  all valid values at or above the last edge.

| Input | Inclusive lower edges after the first bin |
|---|---|
| `active_days_30d` | 1, 8, 15, 22 |
| `payment_failures_90d` | 1, 2, 3, 5 |
| `tenure_months` | 3, 6, 12, 24, 48 |
| `monthly_fee` | 100, 150, 200, 250, 300 |
| `auto_renew` | 1 |

For pooled counts `a` and comparison counts `b`, binned total variation is
`Σ |aᵢm − bᵢn| / (2nm)`. Review at 0.20 or above, using integer cross-products before
rounding. No smoothing, label, identifier, prediction or fitted bin is involved. Neither
missing support nor a threshold crossing alters fitting, selection or activation. These
are historical marginal comparisons. Within-bin changes, changes in relationships between
inputs or loss common to all months can go unnoticed. A flag cannot establish a cause,
model deterioration or what operators knew at prediction time.

New event publications bind `source.input_drift` through `identity.source_manifest_sha256`.
The verifier rebuilds counts, thresholds and decisions from stored snapshots in the same
transaction before activation, reads and restore. Inconsistent evidence invalidates the
publication even if its claimed distance is small. The API exposes `ModelStatus.input_drift`;
snapshot and pre-monitoring releases return null without a migration. Failed attempts have
no authority over this field. [Investigation and recovery](OPERATIONS.md#investigate-input-shifts).

## Changes after cutoff (`event-input-revisions-v1`)

`inspect-inputs` and event replay independently compute `input_revisions` from the same
validated history as the cutoff features. `check-source` and `check-activity` remain
receipt-only checks. A delivery match compares two copies of an export. This report compares
two knowledge dates **within one export**. It does not compare releases or training months.

For each eligible subscriber × cutoff, hold the cutoff-known plan, eligibility and window
boundaries fixed. Resolve the highest revision visible at each knowledge date (inclusive)
before filtering by occurrence. Exclude tombstones. Count distinct days for `active_days_30d`
and individual events for `payment_failures_90d`. Multiple failures on one day count separately.
A plan first visible after cutoff cannot add a row. A later plan correction cannot extend
exposure. Ignore revisions beyond the evaluation freeze. Only the cutoff counts enter the
feature matrix, drift histograms, scoring and score explanations.

The report contains `schema_version`, `freeze` and four ordered `cutoffs`, each with `cutoff`,
`eligible`, `changed_rows` and the two count summaries. For one input let `d` be a row's
freeze count minus its cutoff count:

- `at_cutoff` and `at_freeze` sum counts over the same eligible rows.
- `higher_rows` and `lower_rows` count positive and negative differences. `added` sums positive
  differences and `removed` sums the magnitudes of negative ones. Both are nonnegative.
  `at_freeze = at_cutoff + added − removed`. These are units of change, not revision counts.
- `changed_rows` counts rows where either difference is nonzero, once per cutoff even if
  both changed. Do not sum across overlapping windows to count distinct people or events.
  Counts are descriptive even for small months. An empty month has zero eligible and zero
  changes. The drift support threshold does not apply here. Fitting still requires four cohorts.

New event runs bind `source.input_revisions` in `identity.source_manifest_sha256`. During
activation, reads and restore, verify order, freeze, support, arithmetic, overlap bounds,
logical-event limits and the cutoff totals against the persisted features. The activity
histogram bounds the days that could be added or removed on the reported number of rows.
Failed-payment removals cannot exceed the observed per-row maximum times the number of
lower rows or erase failures on other positive rows. Full receipts also bound both counts
by feed. The API exposes `ModelStatus.input_revisions`; older releases and snapshot runs
return null. Missing evidence is different from four measured zero changes.

SQLite does not store raw revision histories. It cannot reconstruct the freeze view or
verify which subscribers changed. Recheck the immutable event release to reproduce the
comparison. A date substitution within one row can leave both counts unchanged. No report
proves capture completeness, identifies the cause of a delay or authorizes rescoring.
[Operator steps](OPERATIONS.md#investigate-changes-after-cutoff).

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
Omitting both receipt options, including on the quick demo, records `not_checked`, never
`matched`. A full source match also records the embedded v2 activity match.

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

## Published queue lineage

`GET /api/v1/system-status` returns `release_lineage` from the verified publication
transaction, not the newest intake, successful job or delivery observation. The
[release-lineage-v1 schema](../contracts/release_lineage.schema.json) binds the model and
publication digest to the exact event release, feature release, snapshot dataset digest,
evaluation freeze and proof scope. It contains counts and dates, no raw rows, individual
outcomes, subscriber keys or local paths. Empty, unavailable, snapshot and older releases
without revision evidence or a publication digest have no projection (`null`). A broken
required publication invariant fails verification, not a downgrade to legacy evidence.

- `source_revisions` counts physical revisions. `source_customers` counts distinct people
  in the export, including those with no eligible month. Neither is a count of scored rows.
  Per cutoff, `eligible + excluded = source_customers`. The union of feature customers
  across all cutoffs cannot exceed this population. The four eligible counts sum to
  `feature_rows`, the exclusions to `excluded_rows`. Only September supplies `scored_rows`.
- `last_label_available_at` is the maximum actual availability in that cohort, including
  qualifying corrections. The inclusive `deadline` is the earlier of the next cutoff and
  freeze, or freeze alone for the final cutoff. `slack_days` is deadline minus that latest
  date, in days. Zero is valid. Each individual label still has to meet the monthly rule.
- `transport` is `full` for a matched five-feed receipt, `activity_only` for matched
  activity alone or `not_checked` for no proof. `receipt_sha256` identifies the full
  receipt in the first case, the exact activity receipt in the second and is null in the
  third. Never substitute the embedded activity proof for the full receipt.

Optional `model_version` and `quality_run` on System check the active release and the
latest verified observation respectively. Both may be present, each once. A malformed,
repeated or unknown query field returns 422 (unsupported keys at the proxy: 400). A
well-formed pin with no matching current evidence returns 409. The web-only `depth`
selects a ranked prefix, not an API filter. Reading two independently pinned records does
not guarantee they describe the same input, or that either will remain current.

System compares the selected observation with the publication only if the batch, checks
and trace exist. An exact match requires the same event release, freeze and verified full
receipt, with consistent export watermark and revision counts. A different byte sequence
can preserve the normalized receipt. Rejected, partial, unchecked or absent evidence
cannot establish a match. A hold may still match exactly: the independent coverage
control does not enter the proof, model identity or publication decision.

[Local-lineage-check-v1](../contracts/local_lineage_check.schema.json) wraps the same
projection with `artifacts: "matched"` only after an explicit [file check](OPERATIONS.md#verify-local-publication-files).
The serving database can verify persisted facts and necessary bounds, not reconstruct
all possible source histories. A failed file check is not a write to that database.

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
