# Data contract and source rights

## Authorized source boundary

The runnable paths use project-generated synthetic snapshots/events. Only generated
synthetic files may be submitted. Passing validation does not prove provenance. See
[the source decision procedure](SOURCE_READINESS.md) before considering any other use. No
external customer data was downloaded, no Kaggle agreement accepted and no KKBox use right established here.
The [official KKBox rules page](https://www.kaggle.com/competitions/kkbox-churn-prediction-challenge/rules)
did not expose readable rule text during inspection. An authenticated manual terms review
must establish access, purpose, cloud processing and redistribution restrictions first.
Until recorded, KKBox intake and cloud transfer remain blocked. Do not substitute a static
Telco snapshot and call it prospective 30-day subscription churn.

The [incremental layers](INCREMENTAL_INGESTION.md#what-persists) have the same boundary.
Bronze contains exact input bytes. Silver preserves identifiers and all revisions, including
logical deletions. A tombstone does **not** erase historical copies. This local demonstration
has no authorized retention window for external material. Neither the receipt format nor a
successful reconstruction changes the source decision.

## Implemented synthetic schema

Machine-readable schema: [synthetic_snapshot.schema.json](../contracts/synthetic_snapshot.schema.json).
Grain: `(customer_id, as_of_date)`. IDs match `SYN-[0-9]{5,7}`. Exact column names are required;
extra/missing/duplicate headers fail. Critical values must be present, finite and in range.

| Field | Meaning / range |
|---|---|
| `active_days_30d` | Simulated active days; integer 0–30 |
| `payment_failures_90d` | Nonnegative count of failed payment events; multiple per day allowed |
| `tenure_months` | Integer 1–1200 |
| `monthly_fee` | Finite simulated fee; greater than 0, at most 10000 |
| `auto_renew` | Binary plan flag known at cutoff |
| `feature_max_event_at` | Supplied latest contributing event date |
| `source_max_available_at` | Supplied latest source availability date |
| `churn_30d` | Simulated Bernoulli outcome; binary |
| `label_available_at` | At least cutoff +30 days; advanced by late outcome revisions |
| `source_type` | Must be `SYNTHETIC` |

All four CSV dates must be `YYYY-MM-DD`. Epoch numbers and timestamps, even at midnight,
are not dates in this contract. Enforce event date ≤
availability date ≤ cutoff and label availability ≤ explicit evaluation freeze. They are
metadata on generated snapshots. The separate [event path](EVENT_CONTRACT.md) computes
lookback windows and handles revisions; the supplied snapshot values do not prove either.
On that path a correction known by cutoff can advance `source_max_available_at` even if
it removes the last event from a window. Records learned after cutoff can affect the
[retrospective comparison](EVENT_CONTRACT.md#changes-after-cutoff-event-input-revisions-v1),
never these feature dates or counts. Snapshot releases have no such comparison.

Intake alone does not authorize fitting. The [feature contract](../contracts/feature_contract.json)
lists the next monthly deadline for each older cutoff. On both paths, fitting and publication
verification require `cutoff + 30 days ≤ label_available_at ≤ min(next cutoff, freeze)`.
September has no successor, so its upper bound is the freeze. June cannot use July's
later deadline just because the trainer pools both months. A correct feature list also
requires the matching ordered schema hash and an explicit synthetic-only performance disclaimer.

Synthetic label: a seeded probabilistic draw from the documented generator, representing
simulated churn within 30 days of cutoff. It is not a KKBox label, a no-activity rule or a
real observed renewal failure. Repeated customers are independent simulated monthly
observations; a prior positive does not remove a customer from later cohorts.

## Delivery schedule

The [synthetic feed control](../contracts/feed_status.schema.json) describes one received
event release on one observation day, not one subscriber or cutoff. The [freshness report](../contracts/source_freshness.schema.json)
compares it with an independent target or records explicit absence. Neither is an input to
training or evidence of real-world data rights. See [scope and date rules](EVENT_CONTRACT.md#scheduled-delivery-source-freshness-v1)
and the [private pilot decisions](PRIVATE_PILOT.md).

The optional [operator review](EVENT_CONTRACT.md#operator-review-quality-review-v1) stores
aggregate evidence in `artifacts/quality.sqlite`. It contains no raw rows, subscriber keys,
labels, receipt contents or file paths. Quarantine is a reference to a selected event release,
not a second copy. No observation changes the feature or score schema.

## Lineage and storage

[Source policy v3](../contracts/source_policy.json) records unresolved external purposes and
owner checks. This is a public status record, not a runtime permission switch. It retains
the distinction between the snapshot manifest
(`source_release_required_fields`) and the event manifest (`event_release_required_fields`).
The underlying v1 source schemas are unchanged. Replay rejects duplicate JSON names and
checks value types, including `true` versus `1`. Object key order and whitespace do not
change manifest meaning. The original CSV and JSONL hashes still cover the exact bytes.

`data/raw/synthetic-{full_sha256}/` contains immutable snapshot CSV + manifest. Intake copies
the CSV once into a private staging directory, then validates, hashes and publishes that
same copy. A producer must still finish writing the input before starting intake. Event input is
published under `data/events/{source_id}-{release_identity_sha256}/` with the original JSONL
bytes and a deterministic manifest containing source identity, contract version, completeness
watermark, raw-byte hash, row/logical-event/customer counts, revision and watermark checks,
and synthetic-only rights. Release identity hashes the source ID, raw hash, schema, source
type and watermark, so an updated completeness assertion creates a new immutable release.
The source file is copied to staging and validated before an atomic directory rename.
Identical source bytes and metadata reuse one release. Corrupt existing content fails; invalid
input creates no new published release. Feature Parquet is stored under a release identity
derived from source release, dataset hash, freeze, feature implementation and Polars version;
its manifest links back to the event release.

Prediction key: `(model_version, customer_id, as_of_date)`. One active release serves the API;
older predictions remain available locally for audit. Reconcile published rows to test rows.
Generated source/model/SQLite files and the original Execution Kit are ignored by Git.

The [published queue projection](../contracts/release_lineage.schema.json) is an aggregate
view, not a new input or a record of file availability. It joins neither subscriber IDs
nor labels to the observation log. Use the [operator check](../contracts/local_lineage_check.schema.json)
for the separate question of whether the original files still reproduce the persisted
features. A receipt digest identifies the canonical proof, not the raw bytes of the event
file. See [population, deadline and pin rules](EVENT_CONTRACT.md#published-queue-lineage).

## Event-derived implementation

`retentionops generate-events`, `retentionops ingest-events`, and `retentionops run-events`
expose source generation, validated intake, and replay as separate commands. The one-command
`retentionops events` path uses those same stages. Features are derived from versioned
synthetic raw events, written as typed-date Parquet with Polars, and linked by hashes and
quality counts in the model manifest. Tests cover malformed/duplicate/watermark failures,
idempotent intake, replay, feature windows, late revisions, tombstones, renewal boundaries,
completeness and eligibility. See [EVENT_CONTRACT.md](EVENT_CONTRACT.md). This contract is
synthetic-only; real source identity mapping, source-specific schemas, licensing, and
GCP execution remain unverified. The optional `publish-gcp` adapter emits a separately typed
bronze object with source release ID, raw SHA-256, completeness watermark and per-event hashes;
its schema/partition/clustering contract is in
[bigquery_bronze_events.json](../contracts/bigquery_bronze_events.json). The adapter requires
an existing private/versioned bucket and pre-created destination table, bounded query bytes,
and explicit cloud approval. Fake-client tests establish local protocol behavior only. The
metadata-only limitation still applies to legacy `retentionops all`.

## Future real-data contract

Validate actual licensed source columns rather than assuming their presence. Record event
and correction availability timestamps, immutable source IDs, eligible expiring subscriptions,
grace-period label rules, freeze/watermarks, lookback closure and exclusion reasons. The
[seven-day lead exercise](RENEWAL_REVIEW.md) is not approved. It would require different
cohort spacing as well as source evidence. Every join needs an explicit grain and
cardinality check. Every feature needs an independent event-level cutoff test. Report the
churn fraction among eligible, mature, resolved outcomes alongside coverage of the full
at-risk population. Neither unresolved eligibility nor missing outcomes mean non-churn.
