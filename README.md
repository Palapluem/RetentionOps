# RetentionOps

Customer churn intelligence with traceable event features, temporal model selection and a
Next.js analyst workspace. **Local synthetic implementation under development.** The optional
GCS/BigQuery adapter is fake-client tested only. GCP deployment, real-data access, production
authentication and release gates remain open. No cloud resources have been provisioned.

[Path to a private pilot](docs/PRIVATE_PILOT.md) · [Scheduled delivery runbook](docs/OPERATIONS.md#check-a-scheduled-delivery) · [Freshness checks](docs/evidence/ROP-039A_2026-12-29.md) · [Operator review and recovery](docs/evidence/ROP-039B_2026-12-29.md)

```text
Synthetic JSONL → staged validation → immutable source release
  → known-at-cutoff revisions → monthly label deadlines + advisory input comparisons
  → point-in-time CSV / typed Parquet features
  → train-only Logistic Regression / bounded sklearn histogram boosting candidates
  → validation-only selection → frozen test evaluation + constant-prior reference
  → immutable selected model → atomic features / scores / SHAP / successful run publication
  → typed FastAPI workspace → same-origin Next.js proxy → analyst workspace
```

On **Retention review**, choose how many subscribers to review. The chart compares the
share of historical churners found by the ranking with the average expected from random
selection. Open that exact group, filter it and step through the observed inputs for each
subscriber. If the active model changes, an old queue link asks you to choose a new group.
The fixed test evaluation and published scores do not change when you move the slider.

[Desktop review](docs/evidence/rop-020-review.png) · [Mobile review](docs/evidence/rop-020-mobile.png) ·
[Ranked queue](docs/evidence/rop-020-queue.png) · [Verification and limits](docs/evidence/ROP-020_2026-12-25.md)

**Which export produced this queue?** In System, open [Published queue](docs/evidence/rop-041-trace.png)
to see who qualified each month and when the last label was available. In Data Quality Center,
**Pin queue and observation** checks the active model and latest delivery observation when
someone opens the link. [The inputs can match while the batch is on hold](docs/evidence/rop-041-held.png).
Try the [two-person exercise](docs/HANDOFF_UAT.md) or run `python scripts/rehearse_handoff.py`
in the [manual environment](#run-manually) for a disposable automated rehearsal.

System also reports publication checks, model-artifact integrity, source and label provenance,
and actual pipeline attempts. Select the release link or expand **Source & artifact evidence**
to inspect the identifiers and checksums. A [missing finish](docs/OPERATIONS.md#investigate-an-unfinished-attempt)
remains visible after ten newer successes. Verify the process before starting another writer.
Serving uses local SQLite. Cloud and production authentication are not configured.

| Web route | View |
|---|---|
| `/` or `/system` | System: retention review, [Data Quality Center](docs/ANALYST_UX.md#data-quality-center), release evidence and attempts |
| `/overview` | One-month campaign simulator, ranked fee exposure and holdout metrics |
| `/risk` | Risk explorer, pinned subscriber details and signed SHAP values |
| `/cohorts` | Cohort analytics |
| `/status` | Data & model lineage, input shifts, changes after cutoff, delivery checks and average score contributions |

All sources and outcomes remain generated synthetic data. **No external source is approved.**
For the owner review, start with [permitted uses and deletion](docs/SOURCE_READINESS.md),
then [work the renewal examples](docs/RENEWAL_REVIEW.md) before viewing the
[answer key and calendar conflict](docs/evidence/ROP-040_2026-12-29.md). The proposed
seven-day lead does not change the expiry-day demo.

### Three-minute review

1. Open **Data & model**. Under **Published data**, check whether all five feeds matched
   the export. Then check **Input shifts**. A delivery can match even if activities were
   missing before export. Choose **Compare ranges** to see which values changed.
   In [Changes after cutoff](docs/evidence/rop-038-counts.png), check whether later records
   changed individual activity or payment counts even when the totals stayed the same.
2. In **Overview**, change the contact group from 10% to 20%. Compare spend and net value,
   then set **Churn prevented** to zero. The spend remains even when the benefit disappears.
   No response rate was learned and no message is sent.
3. Open that group. Select a subscriber and compare each signed change with the training
   reference. These numbers explain the model score, not the effect of an intervention.

[Simulator](docs/evidence/rop-034-campaign.png) · [Score detail](docs/evidence/rop-034-shap.png) ·
[Study and recovery evidence](docs/evidence/ROP-034_2026-12-27.md) · [Human review route](docs/wayfinder/map.md)

## Run with Docker

```bash
docker compose -p retentionops-day1 up --build --wait api web
docker compose -p retentionops-day1 run --rm --build pipeline
```

Open the product at <http://127.0.0.1:3000/> and API reference at
<http://127.0.0.1:8000/docs>. API and web ports bind to loopback; the API volume is read-only.
The named project keeps its generated demo state in a local volume.
`docker compose -p retentionops-day1 down` stops the containers and preserves demo data.
API/web healthchecks allow startup on a fresh volume, where System shows an empty publication.
Run the pipeline and refresh to inspect the published release. `/ready` remains the separate
score-readiness check and returns 503 until a valid release exists.

The API build uses `requirements-api.lock` and does not need training wheels. This
[review candidate](docs/evidence/ROP-030_2026-12-26.md) replaces LightGBM in **new training**
with scikit-learn's `HistGradientBoostingClassifier`. It does not patch
[older environments](https://github.com/Palapluem/RetentionOps/issues/27). Use a fresh venv or
rebuild the image. Existing verified LightGBM scores remain readable without loading the model.
Keep experiments in a separate data root or Compose project until the owner approves the change.

### Serve an existing synthetic publication without training tools

From the checkout, use a fresh Python 3.11 environment. Point `RETENTIONOPS_ROOT` at the
existing demo root (the parent of `artifacts/`). Without a publication `/ready` returns 503.
Do not import external models.

```bash
python3.11 -m venv .venv-api
.venv-api/bin/python -m pip install --only-binary=:all: --require-hashes -r requirements-api.lock
.venv-api/bin/python -m pip check
.venv-api/bin/python -I scripts/check_python_inventory.py requirements-api.lock
PYTHONPATH=src .venv-api/bin/python -m uvicorn retentionops.api:app --host 127.0.0.1 --port 8000
```

Do not install the full project or run the pipeline in `.venv-api`. Keep one local API worker
and one pipeline writer per root. This environment can serve verified scores from all
supported families without deserializing a model. A 503 with `Retry-After: 1` means verification
is busy. [Check service status](docs/OPERATIONS.md#concurrent-workspace-reads) before treating
a 503 without that header as a capacity issue.

## Inspect or restore a local publication

After the [manual setup](#run-manually), use `retentionops releases` to inspect the current
model version and available restore targets. **Only `verified` targets can be restored.**
New publications bind the exact feature rows, probabilities and model checksum to the model
version. System distinguishes these from older releases that support aggregate checks only.

```bash
retentionops releases
retentionops restore-release --model-version 'TARGET_VERSION' --expected-active 'CURRENT_VERSION'
```

Use the full IDs and pass the same `--root` to both commands if you run outside the demo root.
The CLI rechecks the target and current version before switching. It does not train or load a
model. See the [recovery runbook and demo](docs/OPERATIONS.md#local-rollback--replay) and
[observed results](docs/evidence/ROP-018_2026-12-25.md).

To compare published event evidence with the original JSONL, CSV, Parquet and model files,
use [the read-only file check](docs/OPERATIONS.md#verify-local-publication-files). It needs
the active model version and exactly the original receipt scope. It never fits or loads a
model. System can show verified scores even when a local file is missing.

## Optional local AI insight (no API key)

On System, select **Generate insight** to ask a local model to highlight one or two findings.
Follow the link to check cohort counts, average precision or source coverage on the same page.
If the publication changes or fails verification during generation, refresh before trying again.
The dashboard works without Ollama.

Ollama receives a fixed prompt and allowlisted synthetic aggregates. It selects observation
and next-step IDs. RetentionOps supplies the text, numbers and link destinations. The browser
sends no request body. No subscriber IDs, event rows or individual scores go to the model.

For AI, run the API and web app natively using the [manual setup](#run-manually). The default
Docker Compose path intentionally leaves Ollama disconnected; it does not expose the host model
server or put model files in a container volume. On macOS, start Ollama in a separate terminal:

```bash
# Terminal 1: keep this running on loopback.
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve
# Terminal 2: only if the model isn't already installed.
ollama pull qwen3:4b-instruct
```

Then start the native API and web app following the manual setup, and select **Generate insight**
on the System dashboard. The first model pull downloads about 2.5 GB and requires internet access;
it does not require an account, API key, or hosted credits. The
[Qwen3 4B instruct model](https://ollama.com/library/qwen3%3A4b-instruct) is listed under Apache
2.0 at about 2.5 GB. Model files stay in the local Ollama directory outside Git and Docker.
Native Ollama can use Apple Metal. The local API defaults to `http://127.0.0.1:11434`.

Use a trusted Ollama build that supports `GET /api/status` and the `:local` model suffix.
The API checks for `cloud.disabled: true` **before** each chat; otherwise it sends no prompt.
Older runtimes may need updating. See [local operations](docs/OPERATIONS.md), the
[AI boundary review](docs/evidence/ROP-030_AGENT_SECURITY_2026-12-26.md) and Ollama's
[local-only configuration](https://docs.ollama.com/faq).

This is optional local inference, not a production AI service. Generated observations are
advisory, use synthetic holdout metrics, and do not establish live performance, causation, or
campaign ROI. See [local operations](docs/OPERATIONS.md) for enablement and failure behavior.

## Receive only new revisions

For a producer that can report first availability, [append one interval at a time](docs/INCREMENTAL_INGESTION.md).
`retentionops increment apply` stores exact bytes and all revisions outside serving.
`increment verify` audits the pinned history read-only. `increment seal` also requires the
original full producer proof and emits an ordinary event release. None of these operations
fits a model, schedules a run or changes a queue.

Run `python scripts/rehearse_increments.py` in the [Python environment](#run-manually) for
a disposable comparison. It explicitly trains both the full and seven-batch paths, checks
[the ordered queue and restore](docs/evidence/ROP-042_2026-12-31.md), then removes its lab.
Use a full file instead if the producer cannot guarantee complete availability intervals.

## Receive and replay a source in separate stages

Run `retentionops events --customers 650` for the one-command synthetic demo; `retentionops all`
preserves the earlier snapshot smoke path. Neither compares deliveries. To check subscriptions,
activity, failed payments, renewals and cancellations against a separate producer export:

```bash
demo=$(mktemp -d)
retentionops generate-events --root "$demo" --output "$demo/export.jsonl" --customers 650
# Produce this on the original export, before copying the events to the consumer.
retentionops source-receipt --input "$demo/export.jsonl" --source-id demo-feed \
  --complete-through 2026-11-03 > "$demo/receipt.json"
cp "$demo/export.jsonl" "$demo/delivery.jsonl"
retentionops ingest-events --root "$demo" --input "$demo/delivery.jsonl" \
  --source-id demo-feed --complete-through 2026-11-03 > "$demo/intake.json"
release=$(python -c 'import json,sys; print(json.load(sys.stdin)["source_release_id"])' < "$demo/intake.json")
retentionops check-source --root "$demo" --source-release "$release" --source-receipt "$demo/receipt.json"
```

**Stop here for a read-only check.** The report counts revisions and logical events per
feed. `checked_rows` counts eligible subscriber × cutoff pairs. The receipt includes the v2
activity windows. It does not authenticate the sender or detect events never exported.
If verification fails, [inspect the differences](docs/OPERATIONS.md#investigate-a-source-mismatch).
Never generate a replacement receipt from the damaged copy.

**Was the batch on time?** A receipt cannot answer this. Supply an independently agreed
schedule and the recipient's control file. The following example uses **simulated** dates
for the release above. It records on-time receipt at the deadline, including a quiet
cancellation feed. Never derive feed watermarks from the received rows.

```bash
python - "$release" > "$demo/controls.json" <<'PY'
import json, sys
print(json.dumps({
    "schema_version": "synthetic-feed-status-v1", "source_release_id": sys.argv[1],
    "received_on": "2026-11-04", "observed_on": "2026-11-04",
    "through": {"subscription": "2026-11-03", "activity": "2026-11-03",
                "payment_failed": "2026-11-03", "renewal": "2026-11-03",
                "cancellation": "2026-11-03"}}))
PY
retentionops check-freshness --root "$demo" --source-id demo-feed \
  --expected-through 2026-11-03 --due-on 2026-11-04 --observed-on 2026-11-04 \
  --source-release "$release" --feed-status "$demo/controls.json"
```

This prints `covered` (exit 0). If nothing arrived, use `--no-delivery` **instead of** the
last two flags. At the close of the deadline it prints `overdue` (exit 4), even on an empty
machine. See [exit codes and operator actions](docs/OPERATIONS.md#check-a-scheduled-delivery).
The check does not train, change the active release or grant permission to replay.

To inspect the inputs **without training**, run:

```bash
retentionops inspect-inputs --root "$demo" --source-release "$release" --source-receipt "$demo/receipt.json"
```

This rechecks monthly label deadlines and the supplied receipt. Without `--source-receipt`,
inspection reports `not_checked` for delivery. A late label blocks replay even when delivery
matched. Two reports help decide what to investigate:

- `input_drift` compares August and September separately with June and July. [Review shifts](docs/OPERATIONS.md#investigate-input-shifts)
  in volume or in the distribution of any of the five model inputs.
- `input_revisions` compares each subscriber's activity and payment counts at cutoff with
  what was known by the evaluation freeze, using the same plan and windows. [Check both
  directions](docs/OPERATIONS.md#investigate-changes-after-cutoff). In one synthetic example,
  40 of 650 rows changed without moving either total.

Neither report changes the scoring inputs, triggers retraining or saves approval.

**Optional: record an operator check.** This command writes to `artifacts/quality.sqlite`.
It repeats the checks rather than importing their output. For the synthetic delivery above:

```bash
retentionops record-quality --root "$demo" --source-id demo-feed \
  --expected-through 2026-11-03 --due-on 2026-11-04 --observed-on 2026-11-04 \
  --source-release "$release" --feed-status "$demo/controls.json" \
  --source-receipt "$demo/receipt.json" --as-of 2026-11-03
```

Open **System → Data Quality Center** with the API pointing at this root. Compare a
[matched but overdue delivery](docs/evidence/rop-039b-hold.png) with a
[timely but damaged one](docs/evidence/rop-039b-reject.png). Nonzero exits can mean a
recorded wait, hold, investigation or rejection. [Check the action](docs/OPERATIONS.md#record-a-quality-review)
before continuing. `checks_met` is not authorization. For a disposable seven-case exercise,
run `python scripts/rehearse_quality.py` instead of changing an existing log.

Run this separately only if you intend to train and publish:

```bash
retentionops run-events --root "$demo" --source-release "$release" --source-receipt "$demo/receipt.json"
```

Set `RETENTIONOPS_ROOT="$demo"` when starting the API to inspect this separate run. The CLI
uses `--root`, not that environment variable. A `run-events` replay without a receipt reports
`not_checked`, even if an [earlier check](docs/OPERATIONS.md#check-activity-before-training) succeeded.
**Data & model** shows [matched feeds](docs/evidence/rop-036-matched.png) and
[activity by cutoff](docs/evidence/rop-035-matched.png) for the active release. **System →
Pipeline attempts** shows [failed comparisons](docs/evidence/rop-036-attempt.png) separately.

For the narrower [activity-only check](docs/OPERATIONS.md#check-activity-before-training),
replace `source-receipt` on the producer with `activity-receipt --by-cutoff` (v2) or
`activity-receipt` (v1). Use `check-activity` and `run-events` with `--activity-receipt`.
`inspect-inputs` accepts only a full source receipt or no receipt. Do not mix receipts.

Intake validates the staged bytes and atomically publishes a content-addressed release under
`data/events/`. Replay verifies its checksum and quality manifest before features, training,
temporal evaluation and publication. Identical input is idempotent; failed intake publishes no
release. The adapter accepts the synthetic event contract only, not KKBox or real customer
data. See [event and renewal semantics](docs/EVENT_CONTRACT.md). These are simulated
subscription opportunities, not a real-world accuracy result.
Generation and intake appear as separate source-stage attempts; successful source stages
do not activate a model. Their Output rows count event revisions, while model-run rows count
scored customers. See [operation boundaries](docs/OPERATIONS.md).

## Run manually

### Optional GCS/BigQuery adapter

An explicit `retentionops publish-gcp` command can upload a validated synthetic source and
load a bronze artifact into existing private/versioned GCS and BigQuery resources. Install the
separate hash-locked SDK set only for an approved run. The command requires explicit upload and
query byte caps; it is never called by local training, API or UI startup and does not provision
resources. No GCP account/project or real cloud job has been verified. See the
[cloud ingestion contract](docs/CLOUD_INGESTION.md) and [resource approval gate](docs/CLOUD_ONBOARDING_TH.md).

Python 3.11 and Node.js 24+ are the supported baselines (macOS Node 26 and container/CI
Node 24 are checked). Choose an available port if the Compose environment is running.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
python -I scripts/check_python_inventory.py requirements.lock --project pyproject.toml
retentionops events --customers 650
python -m uvicorn retentionops.api:app --host 127.0.0.1 --port 8000
```

In a second terminal, activate the same venv and start the web app:

```bash
source .venv/bin/activate
cd apps/web
npm ci
npm run build
npm run start
```

Open <http://127.0.0.1:3000/> for the Next.js workspace. The API root at port 8000 retains
the earlier smoke HTML. The server-only `RETENTIONOPS_API_URL` defaults to
`http://127.0.0.1:8000`; no backend credentials are sent to the browser.
`RETENTIONOPS_ROOT` selects the API's data root. Training is an explicit CLI step and never
runs when an API or UI request starts.
`retentionops all` retains the legacy simulated-snapshot smoke path; `events` derives
features from raw simulated subscription/activity/payment/renewal events. Default cutoffs
and evaluation freeze (2026-11-03) are fixed for reproducibility. Run one writer per root.

## Verify

```bash
source .venv/bin/activate
RETENTIONOPS_ROOT="$(mktemp -d)" bash scripts/local_smoke.sh
python scripts/export_contracts.py
python -m pip check
python -m pip_audit -r requirements-api.lock --require-hashes --disable-pip --strict
python -m pip_audit -r requirements-cloud.lock --require-hashes --disable-pip --strict
python -m pip_audit -r requirements.lock --require-hashes --disable-pip --strict
python scripts/check_repository.py
npm --prefix apps/web ci
npm --prefix apps/web run lint
npm --prefix apps/web run typecheck
npm --prefix apps/web audit --audit-level=moderate
npm --prefix apps/web run build
cd apps/web
npx playwright install chromium
npm run test:e2e
```

To compare the selected model with Logistic Regression and a 3:1 soft vote, run
`python scripts/compare_ensemble.py`. This generates two disposable smoke examples. The
[full paired study](docs/evidence/ROP-031_2026-12-26.md) did not establish a clear gain over
Logistic Regression alone. The challenger never writes to the serving store or changes the trainer.

To measure a larger synthetic run without changing your current publication, use
`python scripts/measure_scale.py --customers 2000`. The [scale probe](docs/TESTING.md#local-scale-probe)
reports CLI time, peak memory and verified API read timings. See [results and limits](docs/evidence/ROP-027_2026-12-26.md).
For [concurrent HTTP reads](docs/TESTING.md#concurrent-http-reads), run `python scripts/measure_concurrency.py`.

Browser tests launch the built web app and API on ports 3100 and 8100 with a fresh temporary
synthetic fixture. The default suite disables inference. With the same setup and the local
model running, use `npm run test:ai:local` from `apps/web` to test the real browser → API →
Ollama path. See the [live test and release-switch drill](docs/evidence/ROP-019_2026-12-25.md).

Include System state, API-backed values, URL filters/pagination, pinned details,
error/retry, loading, proxy bounds, desktop/mobile accessibility and keyboard scrolling in
verification, and record observed results in `docs/evidence/`. CI includes the complete
Compose web → API → published event-data path without cloud credentials. Its container job
is configured to check empty startup and failed-intake history with `/ready` at 503 before
running a successful pipeline and requiring `/ready` at 200. It also checks that a queue
link fails after a model change and returns the same first page after a verified restore.
OpenAPI/TypeScript schemas are generated and checked for drift; unsupported schema
constructs fail generation. Biome supplies frontend lint/format; Ruff and Pytest cover Python.

## Project evidence and guides

- [Event and renewal contract](docs/EVENT_CONTRACT.md), [analyst UX](docs/ANALYST_UX.md)
- [Changes after cutoff with identical totals and distributions](docs/evidence/ROP-038_2026-12-28.md)
- [Matched exports, input shifts and a one-day label error](docs/evidence/ROP-037_2026-12-28.md)
- [Equal-volume delivery failure and recovery](docs/evidence/ROP-036_2026-12-27.md)
- [Product scope](docs/PRD.md), [architecture](docs/ARCHITECTURE.md), [decisions](docs/DECISIONS.md)
- [Thai learning log](docs/LEARNING_LOG_TH.md), [operations](docs/OPERATIONS.md)
- [Cloud onboarding and concrete resource plan](docs/CLOUD_ONBOARDING_TH.md)
- [Wayfinder map](https://github.com/Palapluem/RetentionOps/issues/5), [backlog](docs/BACKLOG.md)
- [Day 1 evidence](docs/evidence/DAY1_2026-11-03.md), [event-run evidence](docs/evidence/events_run.json)
- [Security audit, overload and integration checks](docs/evidence/ROP-029_2026-12-26.md)
- [ML evaluation protocol](docs/ML_EVALUATION.md), [synthetic model card](docs/MODEL_CARD.md)
- [LightGBM candidate evidence](docs/evidence/ML_LIGHTGBM_2026-11-04.md) and [training/publication seam evidence](docs/evidence/ML_TEST_SEAMS_2026-11-04.md)
- [Source-intake evidence](docs/evidence/source_intake_2026-11-03.json), [Day 1–4 re-audit](docs/evidence/DAYS1_4_REAUDIT_2026-11-07.md)
- [Integrated System dashboard and bootstrap evidence](docs/evidence/SYSTEM_WORKSPACE_2026-11-07.md)
- [Testing](docs/TESTING.md), [risks](docs/RISK_REGISTER.md), [release gates](docs/RELEASE_AUDIT.md)

## Understand and extend

- [Product scope and implementation status](docs/PRD.md)
- [Implemented and target architecture](docs/ARCHITECTURE.md)
- [Data, label and license contracts](docs/DATA_CONTRACT.md)
- [ML evaluation protocol](docs/ML_EVALUATION.md)
- [Decisions and alternatives](docs/DECISIONS.md)
- [Thai learning log](docs/LEARNING_LOG_TH.md)
- [Testing strategy](docs/TESTING.md), [risk register](docs/RISK_REGISTER.md)
- [Release gates](docs/RELEASE_AUDIT.md), [backlog](docs/BACKLOG.md)
- [Local source-intake and replay evidence](docs/evidence/source_intake_2026-11-03.json)
- [Optional GCS/BigQuery ingestion contract and limits](docs/CLOUD_INGESTION.md)

The owner has not approved a GCP project, billing, IAM or public exposure. Real-data access
needs a verified rights and label review; SQLite serving and service identity need adaptation
before deployment. The original Execution Kit, raw data, model binaries, databases and secrets
are excluded from Git; Docker build contexts exclude the kit and generated data.
