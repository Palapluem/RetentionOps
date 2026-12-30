# Can we trace and recover the same review queue?

Two people, one local machine, one disposable **synthetic** exercise. The operator checks
what was published and controls the only writer. The analyst works from a shared URL in a
fresh browser tab. The goal is to catch a wrong handoff, not to clear the batch for use.
Neither role should contact anyone or import data.

Make a private copy of the [blank acceptance record](HANDOFF_ACCEPTANCE.md). Record what
you observe before comparing it with the [engineering results](evidence/ROP-041_2026-12-30.md).
If a check fails, stop at that step. Keep the failure for review; do not change the expected
counts, edit a receipt, strip a pin or overwrite an existing workspace.

## 1. Operator: prepare an isolated exercise

Use Bash in the repository at the candidate commit, Python 3.11 with the [locked project
installation](../README.md#run-manually) and Node 24+ with `npm ci` and `npm run build`
already completed in `apps/web`. You do not need to run the normal demo, start Docker,
install the cloud SDKs or enable AI. Use unused loopback ports 8141 and 3141. Stop if
someone else is using them. Keep these commands in terminal A:

```bash
source .venv/bin/activate
git rev-parse HEAD
LAB=$(mktemp -d "${TMPDIR:-/tmp}/rop-handoff.XXXXXXXX") &&
  python scripts/rehearse_handoff.py --prepare "$LAB/demo" > "$LAB/result.json"
```

Continue only on success. `--prepare` creates a new private directory; it rejects an
existing one. The script builds the producer proof before transfer, runs the CLI and API,
tests a missing activity file inside that directory, restores it, switches versions and
leaves the full publication active. Without `--prepare` it removes its own fixture on exit.
Run without Python optimization. To repeat, use a **new** directory.

```bash
field() { python -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$LAB/result.json" "$1"; }
ROOT="$LAB/demo/workspace"
RECEIPT="$LAB/demo/receipt.json"
MODEL=$(field model_version)
PARTIAL=$(field activity_version)
RUN=$(field quality_run)
PINS="model_version=$MODEL&quality_run=$RUN"
printf 'Exercise root for terminal B: %s\n' "$ROOT"
retentionops releases --root "$ROOT"
retentionops check-lineage --root "$ROOT" --model-version "$MODEL" \
  --source-receipt "$RECEIPT" > "$LAB/matched.json" && python -m json.tool "$LAB/matched.json"
```

Confirm `active_model_version` equals `$MODEL` and both `$MODEL` and `$PARTIAL` are
`verified` with 645 scored rows. Keep the full IDs local. In terminal B, from the repository,
paste the exercise root printed above when prompted. Check it belongs to this exercise.

```bash
source .venv/bin/activate
read -r -p 'Exercise root: ' ROOT
test -f "$ROOT/artifacts/serving.sqlite" &&
  RETENTIONOPS_ROOT="$ROOT" RETENTIONOPS_OLLAMA_URL='' \
  python -m uvicorn retentionops.api:app --host 127.0.0.1 --port 8141 --no-access-log
```

In terminal C, from the repository:

```bash
NEXT_TELEMETRY_DISABLED=1 RETENTIONOPS_API_URL=http://127.0.0.1:8141 \
  PORT=3141 npm --prefix apps/web run start
```

## 2. Operator: check the delivery and issue a link

Open <http://127.0.0.1:3141/#quality-center>. Choose **Last recorded**. Explain why the
batch arrived by the deadline but the action is still **Hold for the feed owner**. What
is unknown about renewals? How is that different from a confirmed quiet cancellation feed?
Do not treat a matched transfer as confirmation from the feed owner.

Follow **Trace this queue**. Expand **Feature release and local file check**. Compare the
event release, freeze, feature release and receipt with the check in terminal A. The following
helper compares the full aggregate report with the API and fingerprints the ordered queue
in memory. It prints only a digest, never IDs or scores. Keep the baseline in this shell:

```bash
queue_digest() {
  python -I - "$LAB/matched.json" "$PINS" <<'PY'
import hashlib, json, sys, urllib.request
from urllib.parse import parse_qs
report = json.load(open(sys.argv[1]))
pins = parse_qs(sys.argv[2])
model = pins['model_version'][0]
def read(path):
    with urllib.request.urlopen('http://127.0.0.1:8141/api/v1/' + path, timeout=10) as response:
        return json.load(response)
status = read('system-status?' + sys.argv[2])
assert report['artifacts'] == 'matched' and report['lineage'] == status['release_lineage']
assert status['active_release']['model_version'] == model
latest = status['quality_reviews'][0]
assert latest['run_id'] == pins['quality_run'][0] and latest['action'] == 'hold'
page = read('risk?top_pct=10&limit=100&model_version=' + model)
rows = [(r['customer_id'], r['churn_probability']) for r in page['items']]
assert page['model_version'] == model and page['total'] == len(rows) == 65
assert len({key for key, score in rows}) == 65
assert rows == sorted(rows, key=lambda r: (-r[1], r[0]))
print(hashlib.sha256(json.dumps(rows).encode()).hexdigest())
PY
}
BEFORE=$(queue_digest) && test -n "$BEFORE" && echo 'Baseline verified'
```

Return to the latest observation, set **Review capacity** to 10% and choose **Pin queue
and observation**. Share the resulting URL locally. It should be the URL printed by:

```bash
printf 'http://127.0.0.1:3141/?%s&depth=10#quality-center\n' "$PINS"
```

## 3. Analyst: explain the evidence without using the CLI

1. Open that exact link. Use Tab, arrow keys and Enter. Check focus lands at Data Quality
   Center and stays visible. Compare **Last recorded**, **Earlier 1**, **Earlier 2** and
   **Earlier 3**. Identify what changed in each case: the coverage control, the freeze
   and proof, or the raw release. Which two observations refer to the same inputs but
   recommend different actions? Why can one full receipt match two raw releases?
2. Earlier observations must not offer a new two-pin link. Select **Last recorded** again.
   Follow **Trace this queue** with the keyboard. At desktop width and 320 CSS pixels,
   check that all four months, dates, totals and expanded references fit without clipping.
3. Write down candidates, exclusions, eligible rows, latest label and deadline for each
   month. Distinguish monthly opportunities from people. Explain why a June correction
   first known on July 31 is usable but August 1 would be too late. A zero-day margin
   is valid. Only the September test cohort received scores.
4. Open the top 10%. Confirm **65 matches**, move to the last page and check that filtering
   narrows the same queue. Never copy rows into the record. Back in System, move the
   slider to 20% and confirm **129**. Return to the original 10% URL for recovery.

## 4. Both: distinguish failures and recover

**Wrong proof.** In A, the following commands must each fail with exit 1 and a receipt
scope error. Check each status immediately with `echo $?`. Reopen the original shared URL:
the file check did not revoke the independent publication. The automated preparation also
withheld `activity.parquet` and checked that the same Risk response remained readable.
Never damage or replace a file in a working demo to reproduce this fault.

```bash
retentionops check-lineage --root "$ROOT" --model-version "$MODEL"
retentionops check-lineage --root "$ROOT" --model-version "$MODEL" \
  --source-receipt "$LAB/demo/earlier.json"
retentionops check-lineage --root "$ROOT" --model-version "$MODEL" \
  --activity-receipt "$LAB/demo/activity.json"
```

**Stale observation.** Copy the full **Earlier 1** run ID from **Observation references**.
Substitute it for `quality_run` in a copy of the original URL, keeping the model unchanged.
Expect **Check the queue handoff**, not a newer observation. A repeated `model_version`
or `depth=13` must also stop the handoff. Keep the original link unchanged.

**Stale queue.** Only in A, after confirming the new exercise root and both verified
versions again, switch to the activity-only publication. Do not run another writer.

```bash
retentionops releases --root "$ROOT"
retentionops restore-release --root "$ROOT" --model-version "$PARTIAL" --expected-active "$MODEL"
retentionops check-lineage --root "$ROOT" --model-version "$PARTIAL" \
  --activity-receipt "$LAB/demo/activity.json"
printf 'http://127.0.0.1:3141/?quality_run=%s#quality-center\n' "$RUN"
```

Reload the original two-pin URL and original Risk URL. Both should report a conflict,
not a replacement queue. The delivery-only URL printed above should still show the hold
and **Activity only at publication**. Matching subscriber counts do not prove the same
publication. Record the recovery start time, then return to the full version:

```bash
retentionops restore-release --root "$ROOT" --model-version "$MODEL" --expected-active "$PARTIAL"
retentionops check-lineage --root "$ROOT" --model-version "$MODEL" --source-receipt "$RECEIPT"
AFTER=$(queue_digest) && test -n "$BEFORE" && test "$BEFORE" = "$AFTER" && echo 'Same ordered queue'
```

Reopen both original links. Confirm the hold, four monthly totals and 65-row ranking
return. Record elapsed time and any discrepancies. If restore fails, stop and use the
[recovery runbook](OPERATIONS.md#local-rollback--replay). Do not force a pointer change.

## 5. Close the session

Close only the exercise tabs. Stop the foreground servers in B and C with Ctrl+C and
verify their ports are free. Inspect `$LAB` and confirm it is the temporary directory
you created, not a project root or a symlink. After resolving any failure, remove only
that exercise directory and its generated contents. Leave installed dependencies intact.
Record disposal and the two independent decisions privately. Missing evidence or a
blocking disagreement leaves acceptance open. This local exercise does not satisfy
[private-environment, source or shadow-scoring gates](PRIVATE_PILOT.md).
