# Local operations, incidents and cloud readiness

## Normal operation

Activate the venv; run `retentionops events` for the generated event demo or run the staged
source workflow below; start Uvicorn bound to `127.0.0.1`. `/health` is process liveness.
`/ready` is HTTP 200 only when the serving database contains an active manifest and
reconciled score keys, feature cutoffs, label maturity, cohort totals and holdout counts.
Each System or analyst read checks one SQLite snapshot. Local AI checks a fresh snapshot
before and after inference, without holding a database connection while waiting for Ollama.
Publish and restore verify the release before activation, then read back the completion
record and active pointer before commit. A mismatch rolls back the SQLite transaction.
Check `/ready` and `/api/v1/jobs` and investigate the writer before retrying. Files written
outside SQLite may remain. See the [rollback drill](evidence/ROP-026_2026-12-26.md).
Overview reports `trained_at` and
`score_cutoff`; the fixed historical cutoff is visible separately from service readiness.
Only one pipeline writer per root.

### Inspect System state

The Next.js root `/` and `/system` show the System dashboard. `/overview`, `/risk`,
`/cohorts` and `/status` provide the retention and data/model views. Read-only
`GET /api/v1/system-status` returns a status document even before a successful publication;
it does not create or migrate a database. Inspect `publication_state` in its response:

- `ready`: the active release reconciles with materialized scores, features and cohorts.
- `empty`: no active publication exists; readable failed/running attempts are still shown.
- `unavailable`: storage or publication verification failed; inspect the local root and retry.

`model_artifact_state` reports checksum verification separately from publication readiness.
The API hashes model bytes without deserializing them. A missing or mismatched artifact needs
investigation even when existing materialized scores remain readable. Source truth identifies
the simulated snapshot or renewal label. Infrastructure reports local SQLite, cloud not
connected and authentication not configured; these fields do not verify GCP readiness.
Expand Source & artifact evidence for the active source/event release IDs and dataset/model
checksums when tracing the displayed publication.

New releases record eligible and churned counts for each cutoff and bind the saved
selection, evaluation, feature rows, probabilities and model checksum to their model identity.
System shows **Content verified** and the publication digest under Source & artifact evidence.
A changed feature or probability blocks the entire affected release, even if its cohort counts
and top-decile membership stay the same. A changed model file alone does not invalidate the
stored scores, but disqualifies that release as a restore target. Older releases with feature
rows and source lineage remain readable with legacy checks. For those releases, the two training months are
reconciled against their recorded combined total. Older score-only releases need to be
rebuilt in a separate root to use the current workspace. Each read scans the selected
release's materialized features; this fits the local demo scale.

### Investigate an unfinished attempt

1. Expand **no recorded finish** on System or above the Data & model history table. Note the
   oldest run ID, stage and start time. The UI uses Bangkok time; the API returns UTC.
2. Read `GET /api/v1/jobs` on the same local root. `items` contains the latest ten attempts.
   `unfinished` counts all records with `state='running'` and no finish, and identifies the
   oldest by start time and then run ID. It is `null` when no such record is available. The
   same information appears on System and model status. If history cannot be read, check
   `/ready` separately. A valid score publication does not prove that the writer finished.
3. Check the launching terminal or supervisor, the process and the stage outputs. Never start
   a second writer if the first might still be working. A start time, an old PID or a later
   success cannot prove what happened. Preserve the root if completion is uncertain.
4. Once the writer is confirmed stopped, verify `retentionops releases` and the expected
   source or publication before deciding whether to replay. A replay creates a new attempt;
   it cannot close a previous record. Do not edit the database to clear the notice. A process
   killed without cleanup can leave this warning indefinitely. There is no automated retry,
   lease, heartbeat or manual state-changing endpoint. [Rollover drill](evidence/ROP-021_2026-12-25.md).

### Inspect a review link after a release change

1. Open `/?depth=20` and record the cutoff and model version under **Active release**.
   Open the review queue. Its URL includes `top_pct=20` and `model_version`. Filters narrow
   that fixed set; clearing them does not refill the queue from lower-ranked scores.
2. If a different publication becomes active, a subscriber opened from the displayed page
   still requests its original model. A fresh queue read through `/api/v1/workspace` or
   `/api/v1/risk` returns **409** for the old version. A missing version with `top_pct` or
   an unsupported step returns **422**. A publication that cannot be verified returns **503**.
3. Use **Return to retention review**, check the new cutoff and version, then select the
   desired capacity. Do not strip the version from a shared link to bypass the check. A
   stale link alone is not a reason to roll back. For a planned drill, follow the
   [restore procedure](#local-rollback--replay) and recheck the original queue order.

The curve requires a ranked scan of the scored test cohort in the same read snapshot as
publication verification. The UI receives 20 counts, not an unbounded score list. See the
[local timings and limits](evidence/ROP-020_2026-12-25.md).

### Verify local publication files

Start with **Published queue → Feature release and local file check** in System. Use the
pipeline environment, the API's actual data root as `ROOT`, and the active version as
`MODEL`. `RETENTIONOPS_ROOT` configures the API; the CLI defaults to the current directory.
Use only project-generated synthetic material. Choose **one** command, matching the
proof used at publication. `RECEIPT` must point to the original pre-transfer proof.

```bash
# Full producer receipt
retentionops check-lineage --root "$ROOT" --model-version "$MODEL" --source-receipt "$RECEIPT"
# Activity receipt only (original v1 or v2)
retentionops check-lineage --root "$ROOT" --model-version "$MODEL" --activity-receipt "$RECEIPT"
# No producer receipt at publication
retentionops check-lineage --root "$ROOT" --model-version "$MODEL"
```

Use regular, single-link files and the original managed directories. Do not redirect the
report into the managed tree. The command takes no freeze override. It checks the active
publication, proof, raw event identity and contents, replayed CSV, feature manifest, both
Parquet hashes, schemas and row order, model manifest and checksum, then rechecks the
active publication, persisted features and file stability. It retains the recorded build
fingerprints and Polars version. It does not load the model, refit, rescore or change
attempts, observations or the active version. Interleaved histories may need a private,
automatically removed [temporary file](#larger-synthetic-sources) outside the workspace.

| Exit | Meaning | Operator action |
|---|---|---|
| 0 | `artifacts: matched` | Compare `lineage` with the pinned System response. This is evidence about local materialization, not sender authentication, admission or a guarantee of future reads. |
| 1 | Cannot verify a named boundary or no supported publication | Recheck the pin, root and original proof. Stop concurrent writers. Preserve damaged evidence. Use a trusted backup or a fresh isolated rebuild, never a new receipt from the damaged transfer. |
| 2 | Invalid usage | Use the complete option names once and only the published proof scope. |

A missing local file does not itself withdraw verified scores. A corrupt score publication
must fail readiness and score reads. A stale handoff is not an instruction to roll back.
Reopen System, compare both references, and share a new URL only after review. A delivery
hold still needs its own follow-up. [Rehearse these boundaries](HANDOFF_UAT.md).

### Ingest and replay an event source

The local intake is synthetic-only. Generate a sample source or provide a file already
conforming to the versioned event contract. Declare the source identity and latest complete
availability date explicitly:

```bash
retentionops generate-events --output data/incoming/demo-events.jsonl --customers 650
retentionops ingest-events --input data/incoming/demo-events.jsonl \
  --source-id demo-feed --complete-through 2026-11-03
```

Review the returned `source_release_id` and quality counts, then replay that immutable source:

```bash
retentionops run-events --source-release 'PASTE_SOURCE_RELEASE_ID'
```

The replay verifies the source and manifest before deriving features or training. Identical
source bytes with the same source ID and watermark are idempotent. Failed validation leaves
no new event release and does not alter the serving publication. This path does not connect
to GCS or BigQuery. The separate cloud adapter is optional and not verified against a real
GCP account; see [cloud ingestion](CLOUD_INGESTION.md).

### Append an availability batch

Use the [operator steps](INCREMENTAL_INGESTION.md#reproduce-the-operator-steps) in a private
root. Save the original batch receipt and compare its checkpoint to the `apply` response.
For a lost response retry only the exact current delivery. Stop on a fork or missing
history. Never remove a journal, edit a watermark or replace an original receipt.
[Recovery by failure type](INCREMENTAL_INGESTION.md#stop-and-recover) includes interrupted
commits and lost stores. A pin applies to one source and one history, not a score release.

A successful `seal` creates an event release, not a job in System or a quality observation.
Use its exact release ID, the agreed freeze and the original full proof for `check-source`
and `inspect-inputs`. Verify independent arrival and feed evidence. Only a separate, explicit
`run-events` can train and change the active queue. Do not omit the proof for that step.

### Check a scheduled delivery

Agree on the source, target, calendar and receipt deadline **before** inspecting the batch.
Use a separate arrival log and upstream coverage controls for the exact release. Do not
copy the last event date, the export watermark or yesterday's result into a missing field.
The [README example](../README.md#receive-and-replay-a-source-in-separate-stages) uses a
simulated control. For an unknown feed, supply the feed name with a JSON `null` value.

If the recipient confirms nothing arrived, no job or filesystem search is needed:

```bash
code=0
retentionops check-freshness --source-id demo-feed --expected-through 2026-11-03 \
  --due-on 2026-11-04 --observed-on 2026-11-04 --no-delivery || code=$?
printf 'Freshness exit: %s\n' "$code"
```

This reports `overdue`, exit 4. Consumers must check the original exit **and** state. The
example captures it so a shell with `set -e` can inspect a valid nonzero observation.

| Result | Next operator action |
|---|---|
| 0 `covered` | Check the original producer receipt and run `inspect-inputs`. Coverage alone cannot detect a missing renewal in transit or a late label. |
| 3 `pending` | Record the unresolved feed or absence and check again at the close of the deadline with a new observation. Do not train on a pending result. |
| 4 `overdue` | Check `delivery` first. If null, verify receipt with the sender. Otherwise compare the export shortfall and every `behind` or `unreported` feed. Keep the prior verified publication. |
| 4 `late` | The supplied dates now cover the target. Keep the missed deadline visible and request review before replay. Do not backdate receipt. |
| 1 invalid evidence / 2 invalid usage | No report. Check the schedule, exact release, [control format and dates](EVENT_CONTRACT.md#scheduled-delivery-source-freshness-v1), then verify immutable intake. Do not relabel as absence. |

A covered feed can have zero revisions. A busy feed can be behind even with a correction
available today. If bytes change, ingest a new immutable version and obtain evidence for that
version. Never reuse a different release's control, alter a failed receipt or skip a check
that failed. Repeat the receipt and temporal checks independently. Only a separate, deliberate
`run-events` can publish. This is an operator procedure, **not** a scheduled alert, automatic
quarantine or a gate wired into the trainer. No change to `/ready` is expected.

### Record a quality review

Use [the staged example](../README.md#receive-and-replay-a-source-in-separate-stages) on
one generated intake. Unlike `check-freshness`, `record-quality` is an explicit **writer**.
For a confirmed absence, use only the agreed schedule and `--no-delivery` in that root:

```bash
code=0
retentionops record-quality --root "$demo" --source-id second-feed \
  --expected-through 2026-11-03 --due-on 2026-11-04 --observed-on 2026-11-04 \
  --no-delivery || code=$?
printf 'Quality exit: %s\n' "$code"
```

This records a hold, exit 4. Compare `review.action`, `review.findings` and `review.freshness.state`.
The first applicable row wins. The proposed pilot policy belongs to the data engineer
and feed owner. These are local operator instructions, not a change to `run-events`.

| Severity / action | Exit | Trigger and response before a proposed pilot replay |
|---|---:|---|
| Hard failure `reject` | 6 | Full receipt rejected, label embargo or other invalid preflight. Check the exact input and freeze. Do not waive the failure. |
| Blocking `hold` | 4 | Late arrival, or missing delivery, export gap, lagging or unreported feed at deadline. Confirm receipt and coverage with the owner. A later observation cannot make a late receipt on time. |
| Pending `wait` | 3 | Coverage not established before the deadline. Observe again at close. No alert for `pending` itself. |
| Advisory `investigate` | 5 | Possible business duplication, extreme valid value, limited support, input shift or count change. Examine the denominators and original events. Require an explicit human disposition, not edits or automatic retraining. |
| Informational `checks_met` | 0 | No finding for this observation. Still require owner approval, training eligibility, release verification and all other gates. |
| Unknown, no result | 1 or 2 | Invalid evidence or conflicting history, storage failure or command usage. Stop. Do not assume absence or a prior result. Check the exact schedule, receipt path and local log before retrying. |

An intake rejection has no candidate. Preserve its failed `source-intake` run ID and
error type. An invalid publication is a separate incident: `/ready` and score reads must
fail closed. Do not use a successful observation as proof that scores are available.

**Recovery.** In System, expand **Observation references**. A hold or rejection on a
delivered batch records its immutable release ID as the quarantine reference. Do not move
raw files or copy subscriber rows to logs or issues. Retransmit the original with the
original proof if the transfer was damaged. For a producer correction, version the new
export and issue its own receipt **before** transfer. Ingest, obtain independent controls,
repeat all checks and retain the prior observation. An explicit replay must still pass
`--source-receipt` and the same `--as-of`. [Restore a verified publication](#local-rollback--replay)
if needed. Restoring scores never rewinds the delivery log.

The policy fixes a deadline per source and target, then fixes the evaluation freeze on
first delivery. Do not backdate arrivals across a confirmed end-of-day absence, move an
observation backwards, retract a received batch or reintroduce a superseded intake.
Later controls on the same batch can update coverage on a new day, not its receipt day
or preflight result. A changed batch needs a new release ID. For contradictory evidence,
preserve the log and escalate. Do not delete the database to clear a finding.

Exact retries of the last observation in scope add no rows or alerts. Local alert keys
are policy, source, target and finding, including distinct feed reasons. Check `new_alerts`
for this invocation. A finding that returns after a quiet day keeps its original alert key.
If that reference was lost or moved, the writer refuses to append or retry in that scope.
No notification leaves the machine. If storage fails, preserve both databases, stop the
writer and inspect the last recorded run. An unreadable log is not an empty log. These
files are not authenticated or tamper-proof audit storage.

### Investigate a source mismatch

Use the [full staged workflow](../README.md#receive-and-replay-a-source-in-separate-stages)
when payments or outcomes matter. Run `source-receipt` on the original export before
transfer. Keep that file separate from the delivered events. Never issue a new receipt
from a failed copy or drop the flag to bypass a failed check.

```bash
retentionops check-source --root "$ROOT" --source-release "$RELEASE" \
  --source-receipt "$RECEIPT" --as-of 2026-11-03
```

Exit 0 means the normalized revisions and activity windows matched. Exit 2 means CLI usage
was invalid. On exit 1, stop and read stderr. Verify the source ID, watermark, freeze,
original receipt and intake manifest before interpreting a comparison. A malformed receipt
or corrupted local release may not provide any feed details.

| Comparison | What to inspect in the original and received copies |
|---|---|
| `volume` | Missing or additional revisions, including corrections and deletions. A missing renewal and an extra cancellation can cancel out in the file total. |
| `keys` | The revision count agrees. Compare event IDs, revision numbers and their subscriber assignments. |
| `payload` | The keys agree. Compare typed values, dates, availability, expiry and deletion flags. |
| Activity dates also differ | Follow the [cutoff checks](#investigate-a-cutoff-difference). A feed change outside the activity windows may have no cutoff difference. |

`check-source` leaves no history. A failed `run-events` may show comparisons under
**System → Pipeline attempts**. Match its run ID and received release ID to the intake.
The same receipt can match the active release but fail for another delivery. If there is
no comparison, do not infer a match or a cause. Inspect `/ready` separately.

Recover the correct copy, ingest it and rerun the check with the returned release ID and
original receipt. If publication is intended, rerun the command above with `run-events`
in place of `check-source`. Verify the model version from `/ready` and inspect **Data & model
→ Published data**. [Equal-volume example and restore](evidence/ROP-036_2026-12-27.md).

### Investigate input shifts

A complete transfer can still contain unusual inputs. Inspect the ingested release without
creating a job, staging features or training. Supply the full producer receipt to check
transport too. Do not remove a failed receipt to bypass verification.

```bash
retentionops inspect-inputs --root "$ROOT" --source-release "$RELEASE" \
  --source-receipt "$RECEIPT" --as-of 2026-11-03
```

| Observation | Operator action |
|---|---|
| Exit 2 | Check flags. The command accepts a full receipt, not `--activity-receipt`. |
| Exit 1, source mismatch | Check the [original export](#investigate-a-source-mismatch). There is no input report. |
| Exit 1, temporal embargo | Compare the cutoff and deadline on stderr with the producer's renewal history, including tombstones. Do not backdate a correction or extend the freeze to clear an older month. If the timing is genuine, that export is unsuitable for this split. Keep the last verified publication. |
| Exit 0, volume review | Check missing or delayed subscription records, eligibility and changes to the population against the average training month. |
| Exit 0, feature review | Compare counts and shares by range. Check capture outages, changed billing units and plan mix against independent records at the producer. Silence alone cannot distinguish telemetry loss from disengagement. |
| Exit 0, null volume or empty feature list | Check the four denominators. Insufficient support is not a pass. A small comparison month can still trigger a volume warning. |

Inspection does not check whether both label classes are represented or authorize training.
Review any signals before deliberately running `run-events` with the same flags. It reopens
and checks the inputs. If data must change, create a new producer export and receipt, then
ingest a new immutable release. Never edit the local publication or reuse a preflight as proof.

**System** links a published warning to its exact model version. If a different release has
become active, return to System. **Data & model → Input shifts** reports the active release;
`LabelEmbargoError` belongs to a failed attempt, not an advisory flag. If readiness itself
fails, [inspect and restore a verified release](#local-rollback--replay). See the
[matched-export drill](evidence/ROP-037_2026-12-28.md).

### Investigate changes after cutoff

Individual counts can change even when delivery matches and every distribution stays below
the review threshold. Use the [inspection command above](#investigate-input-shifts) on the same
immutable release with the original freeze and, when checked, the original producer receipt.
Compare `input_revisions` with the published version under **Data & model → Changes after
cutoff**. System links to that version. A 409 means the active release changed.

1. Select the cutoff. Read `changed_rows` against **that month's** eligible rows. The
   active-days and failed-payment groups can overlap. Read both increases and decreases:
   [91 days added and 91 removed](evidence/ROP-038_2026-12-28.md) leave no net difference.
2. Check arrival dates, tombstones and corrected occurrence dates at the producer. Keep
   the original eligibility, plan start and lookback. Activity counts days; payment failures
   count events. A receipt mismatch is a [separate delivery problem](#investigate-a-source-mismatch).
3. If evidence disagrees, confirm the source ID, model version and freeze before proceeding.
   Serving can check the published totals and bounds, but only the event history can reproduce
   the later counts. If publication verification fails, [restore a valid release](#local-rollback--replay).

Changes alone do not invalidate scores. Never backdate arrivals or substitute freeze counts
for historical inputs. An older event release with no comparison cannot establish zero changes.
Even measured zeros miss events the source never captured and revisions that preserve counts.

### Check activity before training

For activity alone, use `activity-receipt --by-cutoff` on the original export before transfer
(or omit `--by-cutoff` for v1). After intake, use that receipt with the same freeze as replay:

```bash
retentionops check-activity --root "$ROOT" --source-release "$RELEASE" \
  --activity-receipt "$RECEIPT" --as-of 2026-11-03
```

Exit 0 prints a `matched` JSON report. `checked_rows` counts eligible customer × cutoff
pairs across all four cohorts, not scores or raw events. Exit 1 means verification failed;
check the source release, freeze and producer receipt. Missing required flags exit 2.
No check records a job, writes a feature release or changes the active model. A match is
not saved approval: pass the receipt to `run-events` so it rechecks the actual inputs.

### Investigate a cutoff difference

Generate `activity-receipt --by-cutoff` on the original export **before transfer**. Do not
add that flag to `check-activity` or `run-events`. Both recognize the receipt version. On a
mismatch both exit 1, leave stdout empty and report the comparison on stderr when possible.
A check alone leaves no job. A failed replay appears under **System → Pipeline attempts**
and in the ten most recent `/api/v1/jobs` entries.

1. Match the short run reference in **Failed replay** to the history row. Expand **Failed
   attempt identifiers** for the full run ID, received source release and receipt digest.
   Compare those with your intake and producer records, not with the active model's source.
2. Read each cutoff independently. Windows overlap, so one lost day can affect several rows.

   | Difference | Check first |
   |---|---|
   | `population` | Eligible subscriptions and plan start dates. Even with equal counts, the keys or exposed days can differ. Do not interpret a change in activity volume yet. |
   | `day_total` | Missing or extra subscriber-days, availability and corrections. Repeated events on the same date count once per subscriber. |
   | `day_pattern` | Which dates belong to each subscriber. Equal totals do not establish the same history. |
   | No cutoff details | Check the original receipt version, source ID, watermark, freeze and file integrity. A v1 receipt has no breakdown. Optional stored details can also be unavailable. |

3. Preserve both files. Recover the correct export from the producer, ingest the corrected
   delivery and check the returned release against the original receipt. Never edit an
   immutable release or regenerate a receipt from the failed delivery. Replay only after a
   match, using the same receipt flag as the check. Verify `/ready` and the active version.

**Data & model → Activity delivery → Matched activity by cutoff** refers only to the active
publication. An older failed replay can remain in history after a successful retry or restore.
[Observed example and recovery drill](evidence/ROP-035_2026-12-27.md).

### Optional cloud publication (requires owner-approved resources)

`retentionops publish-gcp` explicitly copies one locally validated synthetic source release to
an existing private/versioned GCS bucket, then appends its typed bronze rows to an existing
BigQuery table. Install the SDK lock, configure Application Default Credentials, and review
the cloud gate before running it. The bucket must have Object Versioning, uniform
bucket-level access and enforced Public Access Prevention; the native BigQuery table must be
partitioned by `complete_through`, clustered by `source_release_id, event_id`, and colocated
with the bucket. The command does not create resources or change IAM.

Example arguments and required byte limits are in `docs/CLOUD_INGESTION.md`. If BigQuery fails
after GCS succeeds, the immutable GCS release stays in place. Rerun the same source release to
verify/reuse the objects and continue reconciliation. A conflicting object, partial BigQuery
release or unknown BigQuery job status stops the command; inspect the source release and cloud
job before retrying. BigQuery reconciliation binds both release ID and the exact
`complete_through` partition, and applies `maximum_bytes_billed` to each query.

No real-cloud run has occurred. Record object generations, BigQuery job IDs and reconciliation
counts only after a real approved execution; fake-client tests do not establish IAM, location,
quota or billing readiness.

The CLI records `generate-events` as `source-generation` and `ingest-events` as `source-intake`.
Source-stage success is recorded after file output or intake validation/publication finishes.
Filesystem output and the run-history database have separate commit boundaries; an existing
source output does not prove that its attempt status was persisted. Source stages leave the
active model release unchanged.

If the CLI reports **Source completion was not recorded**, it exits with code 1 even if the
file or immutable source release already exists. Check `/api/v1/jobs` and the output before
retrying. If the database is missing, stop and recover the intended root first. If an attempt
has no finish, [investigate it](#investigate-an-unfinished-attempt) before starting another
writer. With a healthy root and no writer, repeat the same command with unchanged input,
seed, source ID and watermark as applicable. An exact replay reuses the output and records a
new attempt. It does not replace the prior attempt. See the [retry drill](evidence/ROP-023_2026-12-26.md).

Generation creates an output without replacing an existing file: exact-byte replay of an
ordinary file is accepted, while different bytes, symlinks and managed release locations are
rejected. A leading `~` is expanded consistently for validation and writing; the final
output path itself must not be a symlink. Choose a new incoming filename for a different
generated source.

To avoid overwriting an earlier experiment, pass `--root` and matching `RETENTIONOPS_ROOT`.
Do not load joblib files from an untrusted source; they are executable serialization. The
API never deserializes a model and has no write or arbitrary SQL endpoint.

## Larger synthetic sources

Keep each customer's events together when generating a new file. Order within a customer
does not determine revision precedence. Never reorder an existing release: its ID depends
on the original bytes. If a customer appears in separate blocks, intake and feature replay
restart the scan and index a private temporary copy by customer. Allow roughly another
source file's worth of space in the system temporary directory **in addition to** the
workspace staging and output space. If scratch allocation fails, check the temporary
volume, confirm the prior release with `/ready`, then retry with the same input.

The pipeline keeps logical IDs and snapshots in memory. A single unusually large history
can still dominate memory. The optional cloud adapter requests the full verified list.
Use the [local scale probe](TESTING.md#local-scale-probe) before increasing demo size.

## Failed source/training/publication

1. Stop the writer and inspect its error. Validation/training failures do not change the
   active publication; SQLite rolls back invalid score batches.
2. Inspect System state or `/api/v1/jobs`, including before the first publication, then confirm
   `/ready` and the active model version. A failed attempt retains the prior valid release.
3. Correct the synthetic input/generator/config in a reviewed branch, run focused tests,
   then re-ingest and replay. The raw source hash prevents duplicate releases; do not edit a
   published release in place.
4. Verify row reconciliation, model checksum and risk version before using results.

Corrupt source/model directories fail closed and are never silently overwritten. Preserve
the damaged root for diagnosis. Restore a verified backup or run a separate clean root.
The prior score publication can continue serving, but training should not ignore corruption.

## Local rollback / replay

Stop other writers. Use the API's data root, not a new directory. Inspect it with
`retentionops releases --root "$ROOT"`. This read-only command checks every stored version,
including the active one, and prints the current pointer even if its manifest is damaged.
Only a `verified` target is eligible. Check its source, cutoff, training time and score count
against the intended release. Do not pick a target by list position.

```bash
retentionops restore-release --root "$ROOT" \
  --model-version "$TARGET" --expected-active "$CURRENT"
```

Copy `CURRENT` from `active_model_version` and `TARGET` from a different verified entry.
For Compose, prefix either command with `docker compose -p retentionops-day1 run --rm pipeline`
and use `--root /workspace`. There is no HTTP restore endpoint.

The writer acquires a SQLite write lock, checks the expected pointer again and verifies the
target's rows, manifest on disk and model file checksum. It never deserializes the model.
The active pointer and successful attempt commit together. A stale pointer, failed check or
failed transaction leaves the pointer unchanged. Inspect the failed attempt and rerun
`releases` before deciding whether to retry. Confirm `/ready`, System and Risk show the
intended version and row count. The original training time stays unchanged.

`legacy` means there is no publication digest. `invalid_publication` means a stored release
failed verification. An `artifact_` or `manifest_` error refers to the filesystem copy. Preserve
damaged evidence; restore a trusted backup or rebuild in a clean root. Replaying the original
source with the same seed, freeze, implementation and dependencies reproduces the corresponding
version. A different implementation can produce a new version. Restore checks materialized
serving data, not raw source files or Parquet; to verify those, use source replay. Checksums
are not a signature against a writer who can replace the entire local store.

### Five-minute local demo

1. Activate the Python environment and use an isolated root: `export ROOT="$(mktemp -d)"`.
   Run `retentionops events --root "$ROOT" --customers 150`. Start the API with
   `RETENTIONOPS_ROOT="$ROOT" python -m uvicorn retentionops.api:app --host 127.0.0.1` and
   start the built web app in a second terminal as in README. Keep the root path for step 3.
2. Open System. Inspect the event watermark, publication digest and model checksum. Compare
   a cohort's churn count with its denominator, then open a ranked Risk row and inspect the
   cutoff and model version. The outcomes are simulated, not measured campaign effects.
3. In another shell using the same root, publish a second version with
   `retentionops all --root "$ROOT" --customers 100 --seed 2`. Refresh System. The label
   now describes a snapshot draw. Inspect `releases`, set the two version variables, then
   restore the event release as above. Refresh and verify 150 scores and a Release restore
   attempt. Stop both servers. The temporary root contains only generated demo data.

## Concurrent workspace reads

Use one local API worker. Each app admits one full verification plus up to 15 waiting
requests. A waiter occupies a worker thread but does not open SQLite. The wait for the scan
lock is limited to three seconds. This does not bound HTTP dispatch time or interrupt a scan
already in progress. Local inference releases the slot and requests a new one to validate
its result. No verification result is cached.

| Signal | What to do |
|---|---|
| 503 with `Retry-After: 1` | The queue is full or its wait expired. Reduce simultaneous refreshes, wait at least one second and retry a read manually. Do not automatically replay an insight POST: inference may already have run. |
| 503 without `Retry-After` | Check `/health`, `/api/v1/jobs`, then `/ready` directly. Check System and the web proxy timeout. Do not assume overload, rewrite artifacts or retry a pipeline automatically. |
| 409 on a pinned queue | Refresh the ranking before choosing the review size again. |

`/health` and job history do not need the scan slot. The five-second web GET timeout is
separate from admission. To investigate recurring waits, run the [loopback probe](TESTING.md#concurrent-http-reads)
on a disposable root. The limit is per app, not a cross-process lock, per-user rate limit,
fairness guarantee or production capacity target.

## Docker

`docker compose up --build --wait api web` can start against an empty `demo` volume.
The API healthcheck uses `/health`, and the web healthcheck uses the same-origin
`/api/retention/system-status`; both allow System to show empty/first-failed state.
`/ready` separately requires a reconciled score publication. Run
`docker compose run --rm --build pipeline` to populate the volume; the API serves it read-only.
The three Compose services run as unprivileged users, drop all Linux capabilities and
set `no-new-privileges`. CI compares the installed API and pipeline Python distributions
against their locks inside the images. The API installs only binary wheels from its own
hash lock, including pinned `pip` and `setuptools`. Building the API target with BuildKit
does not require the pipeline wheelhouse. For a local API-only install see the
[serving instructions](../README.md#serve-an-existing-synthetic-publication-without-training-tools).
To evaluate the [LightGBM-free candidate](evidence/ROP-030_2026-12-26.md), rebuild both
images and use a separate Compose project. A v2 reader does not know the v3 protocol, even
for a Logistic Regression winner. To roll back, restore the verified v2 publication with
the newer CLI **before** changing the reader. Do not reinstall the affected trainer or
rewrite model files. Stop with `docker compose down`;
that retains the local demo volume. `docker compose down --volumes` deliberately removes
that generated demo state, so use it only when the owner intends to discard it. No host
source directory is mounted into the container.

## Cloud readiness and approval gate

Run `python scripts/cloud_preflight.py`. It reads installed tool status and, if available,
whether account/project are configured; it does not print their identifiers or modify cloud
state. A CLI is not proof of billing/IAM readiness. Review privately:

- Verified account, dedicated project and co-located GCS/BigQuery/Cloud Run region.
- Budget owner and spending allowance; alerts are notifications, not a hard cost cap.
- Required APIs, least-privilege ingest/train/score/API identities and separate CI identity.
- Private bucket access, bounded BigQuery bytes, Cloud Run scale/timeouts and retention.
- OIDC/Workload Identity Federation restricted by repository/ref, no persistent SA keys.
- Exact billable resource plan, cleanup sequence and explicit owner approval.

After approval, record redacted resource inventory and actual job/revision IDs. Cleanup
starts by disabling schedules, then removes approved services/jobs/images and reviews
retained storage, warehouse tables/logs and billing. No bootstrap/apply script is included
until its resource plan and safety conditions are verified.

## System and analyst workspace operation

A named local environment can be started with
`docker compose -p retentionops-day1 up --build --wait api web`, followed by
`docker compose -p retentionops-day1 run --rm --build pipeline` when ready to publish.
Product: http://127.0.0.1:3000; API: http://127.0.0.1:8000/docs.
Run the event pipeline after upgrading; it creates the new feature/run tables during the
writer step. API startup never migrates or writes storage. `/ready` reconciles scored keys
with feature rows and all cohort counts, not only database existence.

## Optional local AI and data-quality monitoring

The System page's Data quality & model health section is derived from the active immutable
publication in one read transaction. It reports source type/counts, event watermark status,
eligible/excluded opportunities where available, mature cohort denominators, score/feature
reconciliation and selected-model holdout comparisons. A snapshot input has no event
completeness watermark; the UI labels that as not declared instead of guessing a freshness
value. The current gate is contract checks, not an invented freshness SLA.

Metric definitions: a cohort's observed churn rate is `mature churned / eligible` for that
cohort. Test average precision is computed over the scored test rows and shown beside the
constant-prior reference from the same holdout. Brier is mean squared probability error (lower
is better). Recall at 10% is `churned rows in the top ceil(10% × test rows) / all churned test
rows`; it is not a measured campaign conversion rate. The holdout is synthetic and historical.

Only **Generate insight** requests inference. The Next.js proxy checks the exact origin
and approved loopback host on port 3000 or 3100. It discards caller input and sends a fixed
action header to the API. The review curve, slider position, filters and individual rows are
not part of the prompt. Before sending any aggregates, the API requests
`http://127.0.0.1:11434/api/status` without a body. It requires the boolean
`cloud.disabled: true` and appends `:local` once to the model name on `/api/chat`.
Neither request follows redirects or uses environment proxies. Only trust a local operator's
Ollama installation: loopback and the runtime's own status are not authentication.
When INFO logging for `retentionops.api` is enabled, each insight route invocation records
an outcome code, not the facts, user input or reply. This is not a durable audit history.
Each API process admits one inference at a time, with at least 10 seconds between starts.
Compose leaves the host model disconnected. Use the native setup for local inference.

Ollama selects one or two distinct observation IDs and one next-step ID. The API validates
them against options supported by the release, then rechecks the active quality summary,
including model version, source and cutoff. A changed or unverifiable summary returns
`status: unavailable`, `reason: publication_changed` and no observations. The browser also
checks the returned identity against the displayed release. Select **Refresh dashboard**
and check the new publication before retrying. This is a point-in-time check, not continuous
monitoring. A later change requires a refresh. Inference failures do not affect score reads
or readiness. RetentionOps does not persist prompts or replies.

For native macOS, run Ollama in a separate terminal and install the model once:

```bash
# Terminal 1
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve
# Terminal 2, only if missing
ollama pull qwen3:4b-instruct
```

Check `curl --noproxy '*' http://127.0.0.1:11434/api/status` after restarting. If
`local_only_unverified` appears, verify that the running daemon has cloud disabled and supports
that endpoint and the `:local` suffix. Leave insights off rather than bypassing the check.
Then start the API and Next.js app using the native steps in README. Do not change Ollama's host
binding to `0.0.0.0`. A missing runtime/model, timeout, busy inference slot, cooldown, or invalid
model response appears as an optional AI status and leaves the regular dashboard usable. Model
weights stay in Ollama's local model directory and are never copied to Git, Docker contexts,
images, or volumes.

Source and model stages record actual attempts. Model modes are `snapshots` from `all`,
generated `events` from `events`, and ingested `event-source` from `run-events`.
Model success commits with features, scores and the active pointer; failed attempts retain
the last valid result. The run table's Output rows counts event revisions for source stages
and scored customers for model stages.
Caught Python interruptions are recorded as failed attempts with their error type when the
attempt is still running; an already committed success is not changed. A process killed
without Python cleanup, or a host failure, can leave `running` as the last recorded state.
This state alone does not establish whether the process is alive. Inspect the actual process
before replaying; automatic stale-job reconciliation/cloud orchestration is not implemented.
A replay records a new attempt but retains the immutable model training timestamp.

Data & model status reports the selected family, candidate, parameters and recorded validation AP,
including historical LightGBM-selected releases. Overview and customer details use that selected release.
Risk filters and pagination are encoded in the URL; links can be reloaded or shared.

Web uses a fixed server-side API URL, allowlisted read routes and no-store responses.
It has no production authentication and remains loopback-only. TypeScript contracts must
be regenerated from OpenAPI when backend contracts change. `npm run start` loads the
production standalone server after `npm run build` copies static assets; it is not a dev server.
See docs/CLOUD_ONBOARDING_TH.md before any cloud account/resource or identity work.
