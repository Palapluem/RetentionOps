# Architecture

## Implemented local slice

```mermaid
flowchart LR
  G[Synthetic generator or synthetic JSONL file] --> I[Staged intake: schema, identity, revision, watermark]
  I --> R[(Immutable event release + quality manifest)]
  G --> AA[Original availability batches + linked producer receipts]
  AA --> AB[(Bronze bytes + Silver revisions + checkpoints in one local SQLite transaction)]
  AB --> AC[Read-only pinned chain audit]
  AC --> AD{Explicit seal matches full producer proof?}
  G -. original whole export at requested freeze .-> AD
  AD -->|Yes: publish staged normalized history| R
  AD -->|No| AE[No new event release or queue change]
  R -. selected delivery .-> Z[Read-only freshness observation]
  Y[Schedule + independent feed controls or explicit absence] --> Z
  Y --> J[Explicit operator check]
  R -. full receipt and temporal inspection for delivered batch .-> J
  J --> K[(Separate local observations and unique alert keys)]
  K --> O
  G -. optional receipt before transfer .-> C{Export or activity matches?}
  R --> F[Point-in-time features + mature renewal labels]
  F --> C
  C -->|Read-only check| D[Report match or differences, no attempt]
  C -->|Replay mismatch| B[Fail attempt, retain active release]
  C -->|Matched or unchecked| L{Monthly labels on time?}
  L -->|Late on replay| B
  L -->|Inspect only| N[Report eligible rows and input shifts, no attempt]
  L -->|Replay| Q[(Immutable CSV / typed Parquet feature release)]
  Q -->|Activity windows only| W[Diagnostics and offline study, no promotion]
  Q -->|Five approved inputs| T[Train-only Logistic Regression + bounded histogram boosting candidates]
  T --> E[Validation-only selection, then frozen test evaluation]
  E --> H[Training-reference probability SHAP]
  H --> M[(Immutable model + source lineage + explanation identity)]
  H --> P[Atomic publication]
  M --> P
  P --> S[(SQLite release + features + scores + SHAP + successful run)]
  S --> A[Typed read-only FastAPI workspace]
  S --> O[Read-only System inspection + model-byte checksum]
  M --> O
  O --> A
  A --> X[Same-origin allowlisted proxy]
  X --> U[Next.js analyst workspace]
  U --> V[Browser-only scenario, no campaign execution]
```

### Incremental intake and Gold

`batches.py` measures one producer interval. `increments.py` appends Bronze and Silver
in the same transaction, using the `(seq, line)` indexes for interval checks and the
`(event_id, revision)` key for predecessor checks. Normal append work includes the receipt
chain and new rows, not a full payload replay. A separate index provides deterministic
customer order. Whole-chain verification reads the stored bytes and normalized rows.
Seal holds that read snapshot through staged full-export reconciliation. A mismatch can
leave a valid accepted chain but cannot activate features or replace the queue.

The sealed release joins the same downstream path as full intake. Gold consists of the
existing customer × cutoff features, activity diagnostics and mature labels, then a
separately committed score publication. No model or API reads from the incremental store.
See [physical keys, evidence, costs and recovery](INCREMENTAL_INGESTION.md#what-persists).

### Shared event path

`events.py` owns event schema, local intake, immutable raw source releases, quality reports and
point-in-time feature derivation. `data.py` owns the earlier snapshot schema/intake;
`activity.py` derives diagnostic windows and checks delivery against the supplied producer
receipt. `delivery.py` validates aggregate cutoff comparisons without event or training
imports. `source_delivery.py` fingerprints every normalized revision by feed when requested.
The scanner keeps two hashes and counts per nonempty customer/feed group and discards
partial results before regrouping interleaved customers. Matched summaries are covered by
the source manifest hash. A failed comparison belongs to its attempt in `source_failures`,
not the current model. Corrupt optional details are omitted on read; corrupt publication
evidence blocks score reads.

`freshness.py` compares a schedule with one verified delivery or explicitly reported
absence. The same `HistoryObserver` interface supports transport fingerprints and the
separate freshness scan. The latter tracks five revision counts and two date maxima per
feed without constructing features. The scan still needs the existing identity checks and
scratch space for interleaving. The [observation](EVENT_CONTRACT.md#scheduled-delivery-source-freshness-v1)
from `check-freshness` ends at stdout. A future private target needs
[independent controls and authenticated access](PRIVATE_PILOT.md).

`record_quality.py` reuses the freshness scan for target-day screens. A second scan runs
full-receipt and temporal inspection on that immutable intake. `quality.py` derives the
[operator response](OPERATIONS.md#record-a-quality-review). `quality_log.py` appends the
aggregate observation and first alert keys in one transaction in `artifacts/quality.sqlite`.
Before each append or retry the writer checks the observation sequence and rebuilds the
first alert per finding for that policy, source and target under the write lock. This costs
one pass over that schedule's history, not the entire database. A failed diagnostic write
rolls back both the observation and its alert keys. System instead reads the last ten in a
read-only snapshot and checks the alert references for those findings. It neither scans
all previous schedules nor imports raw-event or training modules. The log and score store
are independent, not one cross-database transaction.
A damaged log cannot make valid scores unavailable or authorize a damaged publication.
The active release, AI summary and trainer do not consume review decisions.

`drift.py` counts fixed bins for the five inputs without importing a trainer. Inspection and
replay each enforce the monthly deadlines in `data.py` and compute their own report. The
release identity covers the replay report. During each publication check, `integrity.py`
rebuilds it in the ordered SQLite feature scan, using fixed-size counters. A difference
from training is advisory; a difference from the stored report blocks verification.

`revisions.py` compares the cutoff counts with activity and failed payments visible at freeze.
`events.py` reuses the cutoff plan and windows for both views. Inspection and replay keep
fixed-size counters and discard partial counts on regroup. Receipt-only paths skip this
comparison. The serving scan checks cutoff totals and bounds against stored rows. It cannot
replay the later revisions because raw events never enter the serving database.

`training.py` owns train-only fitting and validation-only selection.
`explain.py` evaluates coalitions during publication. `attribution.py` checks persisted
contributions without importing the estimator or training libraries; `integrity.py` computes
fee exposure during the ranked capture scan. `apps/web/lib/campaign.ts` applies assumptions.

`pipeline.py` coordinates model selection, artifacts and lineage; `storage.py` owns
publication transactions. `serving.py` reads consistent workspace views and `runs.py`
records actual attempts; `api.py` serves bounded results. `cli.py` exposes generation,
ingestion, replay and the one-command demo; `apps/web/` provides Next.js/TypeScript.
Shared Python stays in `src/retentionops/`.

`system_status.py` inspects publication state and readable run history without creating a
database. It verifies the selected artifact's checksum without loading executable model
serialization. Publication reconciliation and artifact integrity are separate status fields.
The Next.js root and `/system` consume this independent endpoint; retention Overview lives
at `/overview` and the other analyst views keep their named routes.

Synthetic event intake copies the input into staging, validates all rows and revisions against
the declared completeness watermark, writes deterministic provenance, then renames the
release directory atomically. Replay verifies the raw hash and quality evidence before
derivation. Feature Parquet and model artifacts are immutable and content-addressed. SQLite
commits manifest, feature snapshots, predictions, explanations, the active pointer and
successful run state together. Once verified, the only permitted writes are the pointer and
optional job completion. Extra trigger writes roll back activation, including on restore. Failed attempts remain observable without replacing the active release.
For a comparable [v2 mismatch](EVENT_CONTRACT.md#activity-evidence-activity-windows-v1),
`runs.py` records the failed state and optional `activity_failures` row together. If that
transaction fails, it retries only the guarded status update, not the replay. The diagnostic
digest binds the encoded aggregates to one run ID. History queries only load details for
recent failed source replays. A missing table or corrupt optional row yields no comparison;
the API does not migrate older stores. Matched totals instead belong to the immutable
publication and must pass verification before activation, reads and restore.

A workspace request reads the active manifest and views within one read transaction,
preventing mixed model releases. Customer detail requests pin the displayed model version.
Every model entrypoint records an attempt, and conflicting replays of features or scores
reject before changing the active release. Model status exposes the selected family,
candidate, configuration and validation AP for Logistic Regression, histogram boosting and
historical LightGBM releases. API and restore use published scores, not executable models.

`lineage.py` projects four monthly rows from the same verified facts and manifest. It
adds no tables, materialized copy or extra serving scan. System checks the model pin
against that snapshot and the observation pin against a separate read of the quality
ledger. These are independent checks, **not** a transaction across databases. The
[handoff](HANDOFF_UAT.md) is valid at read time, not a lock on future writes.

`lineage_check.py` runs only in the operator environment. It releases the first read
transaction before replaying the event and file evidence, then verifies the active
publication and ordered feature rows again in another read transaction. It rechecks
file identity and metadata, not an atomic filesystem snapshot. The API does not import
Polars or the replay module. Neither the new projection nor observations enter training
or the local AI prompt. [Wire and replay contract](EVENT_CONTRACT.md#published-queue-lineage).

Local constraints: the event adapter accepts only the synthetic event schema and IDs; it is
not a real-data/KKBox source adapter. One pipeline writer per root; CSV intake materializes in
memory; SQLite serves small demos; no cloud scheduler or service integration has been verified.
The legacy `all` command still uses simulated snapshot features. Model selection uses validation
average precision and evaluates the frozen test cohort once. System identifies local SQLite,
simulated source/labels, cloud not connected and authentication not configured.

An explicit, optional `publish-gcp` adapter accepts only a validated synthetic event release.
It uploads source bytes, manifest and typed bronze rows to existing GCS/BigQuery resources,
using create-only object generation preconditions, deterministic load-job IDs and streamed
field/hash/key/lineage reconciliation. Fakes cover protocol behavior; no Google Cloud calls
have been made and no resource is provisioned.

```mermaid
flowchart LR
  R[(Local immutable synthetic event release)] -. explicit command after separate approval .-> G[(Existing private versioned GCS)]
  G -. typed bronze artifact .-> B[(Existing partitioned BigQuery table)]
```

The web proxy remains a fixed server-side destination with allowlisted paths. Local ports bind
to loopback and production authentication is open. Risk query state is encoded in the URL.

## Target cloud architecture (planned)

```mermaid
flowchart TB
  D[Authorized historical / synthetic sources] --> G[(Private GCS versioned raw)]
  G --> I[Cloud Run ingestion job]
  I --> B[(BigQuery bronze)]
  B --> F[Polars/PyArrow + SQL normalization and PIT features]
  F --> Q[(BigQuery silver/gold/analytics/features)]
  Q --> T[Cloud Run training job: approved candidates only]
  T --> M[(GCS model + experiment manifests)]
  M --> P[Cloud Run scoring job]
  Q --> P
  P --> S[(BigQuery governed risk mart)]
  S --> A[Private FastAPI Cloud Run service]
  A --> U[Next.js TypeScript dashboard]
  C[Cloud Scheduler] -.-> I
  C -.-> P
  O[GitHub OIDC delivery] -.-> A
  L[Cloud Logging / Monitoring] -.-> I
  L -.-> T
  L -.-> P
```

No resources in this diagram are claimed to exist. Region, account/project, billing alerts,
IAM, API enablement and teardown need a verified plan and owner approval before creation.
Batch-first serving decouples analyst requests from expensive model execution. BigQuery
queries must use governed views, partition predicates and maximum bytes billed.
