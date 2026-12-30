# Testing strategy

| Boundary | Evidence required |
|---|---|
| Source rights and renewal review | [Synthetic exercise](evidence/ROP-040_2026-12-29.md): separate unestablished purposes, 36 examples, revision visibility, control timing and the earlier forecast calendar. Human approval cannot be inferred from a test. |
| Source generation/intake | Seeded byte determinism; strict JSONL/event contract; identity, hash, revision and watermark checks; idempotent replay; failed intake publishes no release; stage success/failure and event-row counts are observable |
| Incremental delivery | `tests/test_increments.py`, `python scripts/rehearse_increments.py` and `python scripts/measure_increments.py --customers 5000`: byte preservation, revision chains, rollback, pinned audits, quiet days, independent full replay, ordered rank and [measured work](evidence/ROP-042_2026-12-31.md). |
| Scheduled delivery | Independent day controls, explicit absence, late receipt, zero vs unknown, interleaved corrections, scoped evidence, invalid inputs, prior publication unchanged. [ROP-039A](evidence/ROP-039A_2026-12-29.md) |
| Operator review | `tests/test_quality_center.py`, `apps/web/tests/quality-center.spec.ts` and `python scripts/rehearse_quality.py`: exact thresholds, conflicting histories, alert rollback, pinned reviews, corrected transfer and score restore. [ROP-039B](evidence/ROP-039B_2026-12-29.md) |
| Time | Negative fixtures for future event/availability, immature label, each monthly deadline and one day late, including June inside the pooled train partition |
| Input shifts | Unequal training sizes, fixed bin edges, exact threshold equality, zero and undersized cohorts, matched upstream anomalies, independent distributions, tampered evidence and stale status links. [ROP-037](evidence/ROP-037_2026-12-28.md) |
| Changes after cutoff | Moved dates and competing plans, equal totals with different rows, frozen exposure, regrouping, same-day events, impossible per-row changes, score parity and legacy restore. [ROP-038](evidence/ROP-038_2026-12-28.md) |
| Training | Explicit calendar cohorts, both classes, scaler fitted on train, fixed baseline comparison, validation-label changes may change candidate/config while holdout-label changes cannot |
| Artifact/lineage | Model/data/code/config/dependency identity; checksum corruption rejected; serialized model scores reconcile |
| Publication | Row counts, exact score/feature replay idempotence by model/customer/cutoff, conflicting immutable scores/features rejected, independent versions, failed transaction leaves last good release |
| API | Typed OpenAPI, score readiness 503 before publication/corrupt storage, independent read-only System state, selected histogram and historical family consistency, bounds, stable risk sort/pagination, no mixed active version |
| Queue handoff | [ROP-041](evidence/ROP-041_2026-12-30.md): distinct customers across months, actual label clocks, proof scope, immutable files, stale model and observation, exact restore. [Human UAT](HANDOFF_UAT.md) remains separate. |
| Review queue | Recompute all 20 points from independently sorted stored rows, test ties at the boundary and odd cohort sizes, filter within the prefix and reject wrong versions before returning scores |
| User interface | Browser observes API-backed rows; URL reload/history/races; desktop/mobile; error/retry and empty states; accessibility scan |
| Activity receipt | Independent pre-transfer export, missing date, equal-count substitution, regrouping, revision boundaries and damaged Parquet. No fitting on mismatch. |
| Full source receipt | Compare five typed feeds, same-day payments, revisions, replacement keys, tombstones, wrong scope and inconsistent counts. Replay must recheck. Confirm missing renewal failure and active delivery through the container proxy. [ROP-036](evidence/ROP-036_2026-12-27.md) |
| Cutoff diagnostics | Independently count subscriber-days, change eligibility or exposure, move dates between subscribers, test receipt corruption and full transaction rollback, then restore both versions. [ROP-035](evidence/ROP-035_2026-12-27.md) |
| SHAP | Compare both estimator families against all 120 feature orders; check score sums, background selection, changed rows, absent table and late writes during activation/restore. |
| Campaign | Verify all 20 fee prefixes, ties and label independence. Rebuild scenarios from paginated API rows; check invalid, no-spend and unreachable cases, keyboard and stale versions. |
| Local AI | Inspect the serialized aggregate allowlist, reject redirects and invalid selections, switch or damage a release mid-request, and verify refresh, identity checks and keyboard access to evidence |
| Interruption | Confirm a killed test child leaves a recorded start, then roll it out of the latest ten without losing the count, mutating storage or changing the active scores. [ROP-021 drill](evidence/ROP-021_2026-12-25.md) |
| Engineering | Ruff, pinned hashed install, dependency audit, tracked-file hygiene, HTTP smoke, clean checkout |
| Containers | Empty API/web startup → failed intake still visible → synthetic pipeline → shared-volume readiness; CI records actual result |
| Cloud adapter | Fake-client tests cover create-only GCS uploads, hashes/generations, replay, schema, load-job retry/conflict, exact row/hash/key/lineage reconciliation, partition-pruned queries and byte limits |
| Real cloud | Object generations/job IDs, IAM denial, location compatibility, cost, warehouse reconciliation and recovery; not executed |

Run `bash scripts/local_smoke.sh` in the project venv. Set `RETENTIONOPS_ROOT` to a temporary
directory to isolate the generated snapshot and event outputs. The default is the working
directory. `pip-audit` needs network access to its advisory service. The tracked-file guard
covers forbidden paths and selected credential patterns.

For the [contract checkpoint](evidence/ROP-025_2026-12-26.md), run
`python -m pytest -q tests/test_{data,events,source_contract,cloud,http_contract,contract_export}.py`
in Bash. Regenerate the API, TypeScript and source schemas with `python scripts/export_contracts.py`.
Review intentional changes before checking for drift. The exporter writes the inspection
schema and browser input policy, not `source_policy.json` or `feature_contract.json`.

```bash
python -m pytest -W error -q tests/test_{monthly_contract,input_drift,input_revisions,contract_export,events}.py
python scripts/export_contracts.py
git diff --exit-code -- contracts apps/web/lib/schema.d.ts apps/web/lib/input-drift-policy.json
# With a built web app and the Python environment active:
npm --prefix apps/web run test:e2e -- tests/input-drift.spec.ts tests/input-revisions.spec.ts
```

For the [owner worksheet](RENEWAL_REVIEW.md), compare answers only **after** independent
review. Run `python -I -S scripts/rehearse_renewals.py` for the fixed answer key and dates.
The exercise takes no arguments and does not load any dataset or policy file. In the
project venv, run `python -m pytest -q tests/test_renewal_review.py tests/test_source_contract.py`
to check the public boundary, all worksheet IDs and printed answers, and the overlap
with the existing event simulator. A change to the proposed rules needs new examples,
a reviewed key and a fresh business decision, not just an updated expected test value.

Run `python -m pytest -q tests/test_freshness.py` and `python scripts/rehearse_freshness.py`.
The second command creates an earlier synthetic publication **in its own disposable root**,
then compares a matched export against alternate feed controls. It checks exit codes, hashes
the root and verifies that only the earlier publication remains. The container job runs the
same script with the image's installed package. No production schedule or cloud is needed.
The exporter also generates `feed_status.schema.json` and `source_freshness.schema.json`.

The separate container replay drill compares both inspection reports with replay. One subscriber loses one
active day and gains two failed payments in the later view. The drill then removes a renewal
in transit and supplies a separate matched export with a late label correction. Check the
active comparison and scores, receipt diagnostic and label failure separately through the proxy.

Use tests for behavior and failure boundaries. Do not encode arbitrary target accuracy for
synthetic data. Do not treat metadata validation as an independent raw-event leakage audit.
Use fixed source cohorts for reproducibility and never tune parameters to improve the test
cohort. Test commands and observed timestamps belong in docs/evidence; cloud results remain
unverified until actually executed.

The integrated local checkpoint is recorded in
[System workspace evidence](evidence/SYSTEM_WORKSPACE_2026-11-07.md). Service liveness is
independent of score readiness so the operational UI can show a first failed source run.

## Decision workspace

```bash
python -m pytest -W error -q tests/test_{review_stack,activity_delivery,cutoff_receipts,source_delivery,explanations,activation,review_queue}.py
python -m scripts.stress_activity --multi-window --full --details
# From a built workspace with the Python environment still active:
npm --prefix apps/web run test:e2e -- tests/decision.spec.ts tests/delivery.spec.ts tests/source-delivery.spec.ts
```

See [ROP-034](evidence/ROP-034_2026-12-27.md) for the frozen protocol, results and
operational drill. A false study gate is a result, not permission to retry selected seeds.

## Local scale probe

On macOS or Linux, activate the installed project environment. Run each size separately:

```bash
python -m pytest -q tests/test_scale.py
for n in 650 2000 5000; do python scripts/measure_scale.py --customers "$n"; done
python scripts/measure_scale.py --mode all --customers 5000 --samples 7
```

The probe writes a JSON report to stdout, not to the demo root. Each invocation starts one
CLI child in a temporary directory. `events` generates subscription events; `all` is the
legacy snapshot path. Limits: 50–10,000 customers and 1–100 timed samples per endpoint.
CLI wall time includes process startup. Peak RSS is reported separately for the CLI child
and the parent running the in-process API checks. Do not add the two peaks.

After one warm-up per endpoint, the probe times System and a model-pinned workspace page.
It checks readiness, artifact state, cohort and queue totals, and the first page against
SQLite. These are TestClient timings, not network latency. When comparing two revisions,
use the same probe, inputs, runtime and locks with each checkout's own Python interpreter.
Compare the event, dataset, Parquet, publication and evaluation hashes as applicable. Model
IDs include implementation changes and need not match across revisions. Repeat runs rather
than treating a single timing or RSS value as a CI threshold.
[Measurements, concurrency and limits](evidence/ROP-027_2026-12-26.md).

## Concurrent HTTP reads

Use the full Python 3.11 environment on macOS or Linux, not the serving-only environment.
Run one probe at a time. To compare revisions, invoke this same script with each checkout's
own editable-install interpreter. Keep inputs and runtime versions fixed.

```bash
python -m pytest -q tests/test_admission.py tests/test_concurrency.py tests/test_activation.py
for r in 1 4 8; do
  python scripts/measure_concurrency.py --customers 5000 --readers "$r" --rounds "$((104 / r))"
done
python scripts/measure_concurrency.py --customers 5000 --readers 8 --rounds 250
```

Each invocation builds an isolated synthetic event publication, starts Uvicorn on an
OS-assigned loopback port and runs clients in a separate process. Each client warms its
connection once. After a shared start, each issues its next request when the previous one
finishes. Clients rotate through the model-pinned top 20% in pages of 100, checking each ID
and score against SQLite. A mismatched page, HTTP error or timeout fails the run.

`--rounds` is per reader. Use at least 100 total timed reads for descriptive P99. Nearest-rank
latencies include HTTP and JSON decoding. Throughput includes client-side checks. CPU includes
warm-ups; peak RSS covers the server process, not the CLI or client. These are closed-loop
measurements, not a fixed arrival rate or a guarantee about the web proxy. Limits: 50–10,000
customers, 1–16 readers, 1–500 rounds. [First measurements](evidence/ROP-028_2026-12-26.md).

The probe fails on any HTTP error. Use `tests/test_admission.py` instead to exercise capacity
rejection and wait expiry deterministically. A held scan cannot block liveness or job history.
Expired and rejected requests must not run later. Only capacity errors carry `Retry-After`.
[Audit and live proxy checks](evidence/ROP-029_2026-12-26.md).

## Paired model study (no publication)

```bash
python -m pytest -W error -q tests/test_ensemble_study.py
python scripts/compare_ensemble.py
python scripts/compare_ensemble.py --full
```

The default generates only smoke fixtures and returns `meets_gate: null`. `--full` runs all
124 paired cohorts in [issue #54](https://github.com/Palapluem/RetentionOps/issues/54).
Add `--details` for the seed, dataset digest, validation scores, queue changes and score
digests per trial. No subscriber rows, trained models or SQLite stores are exported. Use
an isolated working environment as in the README. No LightGBM install or network service
is required. A failed model comparison returns `meets_gate: false`, not a failing test
process. A generation, validation or evaluation error aborts the run instead of dropping a
seed. The report compares the challenger with v3 and LR; the separate historical measurement
is recorded in [the evidence](evidence/ROP-031_2026-12-26.md).

## Activity window study (events only)

Run from the repository root with the locked training environment active:

```bash
python -m pytest -W error -q tests/test_activity_study.py tests/test_ensemble_study.py
python -m scripts.compare_activity
python -m scripts.compare_activity --full --details
```

The smoke fixture uses seed 98 and returns `meets_review_gate: null`. `--full` runs
all 120 paired trials and reports the decision against both references. `--details` adds
per-seed source and score digests, counts and metrics. To check replay, redirect two full
detailed runs to separate files outside the checkout and use `cmp` on the same platform.
The script creates temporary synthetic event files, not serving databases or model files.
An exception stops the experiment. A failed comparison returns `false` and must not be
rerun selectively. See [the results and limitations](evidence/ROP-032_2026-12-26.md).

## Activity stress test (no publication)

```bash
python -m pytest -W error -q tests/test_activity_stress.py tests/test_activity_study.py tests/test_ensemble_study.py
python -m scripts.stress_activity
python -m scripts.stress_activity --full --details
```

Smoke uses seed 98 and 150 customers, with no decision. The full report covers the 40
fresh populations in [#59](https://github.com/Palapluem/RetentionOps/issues/59). Omit
`--details` to exclude per-seed summaries and score digests. Compare complete reports on
the same platform with `cmp`. Do not count replays as new trials. A failed comparison
returns `meets_review_gate: false`; an invalid experiment raises an error. The script
never calls the publisher. [Results and separate v3 restore check](evidence/ROP-033_2026-12-26.md).

## Source attempt and retry drill

Run `python -m pytest -q tests/test_run_interruptions.py tests/test_source_retry_http.py`.
The retry tests run the CLI in a subprocess and start Uvicorn on an ephemeral loopback port.
SQLite triggers in the temporary root skip the success update after generation or intake.
Check that the CLI refuses success, preserves the output and records the next attempt
separately. The HTTP checks compare the active scores across failure and replay.
[Reproduction and results](evidence/ROP-023_2026-12-26.md).

CI verifies the event publication over HTTP before auditing the Python locks. Once the audit
tools are installed, all three lock audits and a clean combined installation audit run even
if a prior check failed, unless cancelled. CI also audits the installed API when installation
succeeds. Each gate is blocking. The fresh combined audit checks only the actual third-party
distributions, before adding the unpublished project. See [ROP-030](evidence/ROP-030_2026-12-26.md).

## Capacity and queue drill

Run `python -m pytest tests/test_review_queue.py` and, after the production web build,
`npm --prefix apps/web run test:e2e -- tests/review.spec.ts --retries=0`. Check the two
rapid slider inputs without waiting between them, deep links, keyboard pagination, detail
focus and mismatched replies. Keep the serialized AI input allowlist in `tests/test_local_ai.py`
independent of the System schema. The container job checks the first queue page through the
proxy before a switch, a 409 after the switch and equality after a verified restore. For a
manual run use the [release-switch procedure](OPERATIONS.md#inspect-a-review-link-after-a-release-change).
See [ROP-020 evidence](evidence/ROP-020_2026-12-25.md).

## Trace and restore a handoff

```bash
python -m pytest -q tests/test_lineage.py tests/test_lineage_check.py tests/test_quality_center.py
python scripts/rehearse_handoff.py
python scripts/export_contracts.py
git diff --exit-code -- contracts apps/web/lib/schema.d.ts apps/web/lib/*-policy.json
# With the production web build and project environment active:
npm --prefix apps/web run test:e2e -- lineage.spec.ts quality-center.spec.ts
```

The disposable rehearsal compares source-derived expectations, the pinned API and SQLite
order independently. It fails if the latest observation can be substituted, if a partial
proof can replace the original, or if the restored scores, explanations or ordered group
change. The browser suite also exercises bad responses, focus, narrow screens and axe.
CI checks the API-only installation, container proof scope and both pins through the proxy.
See the [separate acceptance template](HANDOFF_ACCEPTANCE.md); do not fill it from CI.

## Optional native model drill

Follow [README verification](../README.md#verify) through the web build and Chromium install.
Start the [local model](../README.md#optional-local-ai-insight-no-api-key) with cloud disabled.
Verify that `GET /api/status` reports `cloud.disabled: true`. A runtime without this status
must not receive a chat. The mocked checks in `tests/test_local_ai.py` also cover ambiguous
JSON, remote metadata, tool requests, redacted outcome logs and status changes.
From the repository root with the Python environment active, run:

```bash
npm --prefix apps/web run test:ai:local
```

The test uses a new temporary 150-customer event publication and the production web build
on loopback. It checks for no automatic request, a single bodyless POST on click, matching
model/source/cutoff, bounded observations and focus at the selected evidence. It expects a
real model response, not a particular choice of ID. The live suite disables traces and
refuses to run under CI. Normal `test:e2e` runs without Ollama. See the [separate 650-row
release-switch exercise](evidence/ROP-019_2026-12-25.md).
The optional Google SDK packages use a separate hash lock. CI audits it, and fake-client tests
require no credentials. They validate request construction and protocol handling only; they do
not establish Google Cloud integration.
