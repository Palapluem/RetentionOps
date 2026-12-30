# Receive corrections without replacing the published queue

Use this path when a synthetic producer can identify **when each revision first became
usable** and can retain the original batches and a separate full export. If only a full file
is available, use [full intake](OPERATIONS.md#ingest-and-replay-an-event-source). Never infer
revision availability from the last event, file timestamp, row order or receipt time.

An activity on September 29 was counted on September 30. Its deletion became available
November 1. Send the deletion in the November batch, with the original occurrence date and
its own availability date. Preserve both revisions. The September feature must still count
the day. The [comparison at freeze](EVENT_CONTRACT.md#changes-after-cutoff-event-input-revisions-v1)
can show that the count later fell.

## What persists

| Layer | Grain and key within a source | Owner and write boundary | What a reader can establish |
|---|---|---|---|
| Bronze | One `batches` receipt per `seq`; one `bronze.raw` BLOB per `(seq, line)` | Producer retains original proofs. Local operator appends to `data/increments/<source-id>.sqlite`. | Ordered bytes reconstruct each accepted JSONL file, including CRLF and a missing final newline. The stored receipt preserves its values, not its formatting. An empty interval has a receipt and no lines. |
| Silver | One `silver` row per `(event_id, revision)`, linked uniquely to `(seq, line)` | Same operator and SQLite transaction as Bronze. Never upsert the latest value. | Indexed identity, owner, kind, event and availability dates, deletion flag and a normalized complete record. Superseded rows and tombstones are required history. |
| Sealed export | One `data/events/<source_release_id>/` per exact assembled byte stream and source identity | Operator explicitly runs `seal`. The existing event intake checks staged bytes and publishes an immutable directory. | Full-history match at the supplied freeze, recorded in the seal **report**. The event manifest itself is the normal event contract, not an authorization or a saved receipt. |
| Gold | Snapshot and activity evidence per customer × cutoff; scores and explanations per model × scored customer | Existing pipeline operator explicitly runs `run-events`. Feature files are immutable. Activation is a separate serving transaction. | The existing [monthly contract](EVENT_CONTRACT.md) governs labels, eligibility and five model inputs. Analysts read only the verified active publication. |

The first two layers share a database so that no receipt can commit ahead of its rows.
There is one chain per source per root and **one writer per root**. SQLite, the event
filesystem, the quality log and the serving database do not share a transaction. No new
scheduler, warehouse, ingestion endpoint, observation, attempt log or trainer runs here.
Only delivery is incremental. Verification, sealing and subsequent replay still read history.

## Producer contract

1. Use only project-generated `subscription-events-v1` JSONL and an agreed source ID
   matching `^[a-z][a-z0-9-]{0,39}$`. The first nonempty export covers all history through
   its declared day. Thereafter supply exactly `(previous complete_through, complete_through]`
   by `available_at`. Both clocks use calendar dates. `occurred_at <= available_at`.
   Do not split one availability day between batches. A multi-day interval is valid.
2. Issue the [batch receipt](../contracts/event_batch.schema.json) **before** copying any
   bytes. Use `increment receipt --first` once, then `--previous-receipt FILE` with the
   preceding original batch receipt. This step parses rows and checks the interval. It
   cannot verify predecessor rows in another file. Only `apply` accepts a batch.
3. Each line is one UTF-8 JSON object, at most 65,536 bytes including its terminator.
   Use LF or CRLF. Blank lines, duplicate fields, unknown fields and invalid event payloads
   fail. Preserve exact physical order and line endings in transit. Use ordinary, stable,
   single-link input files. Proof files are unique-key UTF-8 JSON objects up to 4,096 bytes.
4. A later **zero-byte file** with a new linked receipt can advance coverage. A missing
   file, a blank line, an old receipt or the absence of recent events cannot. A quiet
   interval does not prove the health or coverage of any upstream feed.
5. For a seal, independently produce the [full receipt](EVENT_CONTRACT.md#full-export-receipt-source-delivery-v1)
   from the **original whole history**, with the final watermark and requested freeze.
   Include all revisions, even those outside feature windows or after the freeze. Do not
   make this proof from the landing store, a sealed file or a damaged transfer.

`event-batch-v1` binds source, type, schema, sequence starting at 1, `after`,
`previous_checkpoint`, `complete_through`, revisions, new events (revision 1), tombstone
revisions, raw bytes and raw SHA-256. `after` and `previous_checkpoint` are null only at
sequence 1. The checkpoint is SHA-256 of the UTF-8 encoding of Python
`json.dumps(receipt_without_checkpoint, sort_keys=True)` with default separators. The
previous checkpoint binds earlier receipts transitively. All counts are nonnegative
integers no larger than `2^53 − 1`. Preserve the trusted head outside the consumer store.
A checksum does not authenticate the sender or detect omissions from the producer's own records.

## Operator contract

| Action | Verification and effect |
|---|---|
| `increment receipt` | Producer only. No database. Prints a batch receipt. |
| `increment apply` | Checks the receipt chain and indexed sequence ranges. Parses only this delivery, inserts receipt and both layers, checks predecessor links, then commits. Returns `applied`. |
| Repeat current `apply` | Rechecks both the delivered bytes and persisted head against the receipt. Returns `reused` with zero appended revisions. It is not a whole-history audit. |
| `increment verify` | Requires the exact current `--checkpoint`. Recomputes every batch, compares each Bronze line to its Silver record and checks revision history in a read-only SQLite snapshot. Returns `verified`. |
| `increment seal` | Repeats the pinned audit itself, writes normalized JSONL in `(customer_id, event_id, revision)` order with LF, then verifies the staged export against the full proof before release. Returns `sealed`. Never activates a model. |

`apply` takes `BEGIN IMMEDIATE` on the existing store. For the first batch it commits a
private staged database and links it into place without replacing an existing file. A
physical duplicate anywhere in the chain fails. For revision `r > 1`, `r − 1` must exist
for the same customer and kind with an equal or earlier availability date. The check runs
after all batch inserts, so a correction can precede its parent in the file. On equal dates,
the higher revision wins at replay. No later batch can insert into a closed interval.

The [report](../contracts/increment_report.schema.json) includes the accepted checkpoint,
watermark, batch count and cumulative counts derived from receipts. `appended_revisions`
counts only rows added by this invocation. `sealed` is null except for a seal, where it
binds the event release, assembled byte hash, full receipt digest and evaluation freeze.
Keep the report privately with its head and proof. The reader does not consult a landing
database to serve a queue. `check-lineage` verifies published material and the original
publication proof, **not** Bronze. Recheck the chain separately.

- An LF/CRLF substitution breaks the batch proof. A full proof compares normalized
  revisions and can match different physical files. Batch boundaries affect checkpoints,
  not the normalized sealed export. The same rows and final scope can yield a different
  raw release from the original full intake. Never substitute model pins based on equal scores.
- A prior `verify` is not a token. Stop other writers for verification and seal. A stale
  checkpoint fails. The check describes a snapshot, not future writes or a hostile filesystem.
- `seal` requires a mature freeze covered by the export and eligible windows for the full
  proof. A valid seal can still fail `inspect-inputs` on a monthly label deadline. Do not
  infer timely delivery, model eligibility, authority to train or human approval.
- Exit 0 prints JSON. Exit 1 indicates rejected input, history or storage. Exit 2 indicates
  invalid usage. Supply each option once and in full. Use a nonempty `--root` explicitly
  for every consumer action. A missing or invalid proof cannot downgrade to activity-only.

## Reproduce the operator steps

Run each block in order in one disposable Bash shell after the [Python setup](../README.md#run-manually).
The first block creates a **new** private exercise. Its automated comparison trains and
restores a synthetic control only under `practice/workspace`. The manual steps below use
another, initially absent root. No existing workspace is an input.

```bash
set -euo pipefail
umask 077
LAB=$(mktemp -d "${TMPDIR:-/tmp}/rop-intake.XXXXXXXX")
P="$LAB/practice"
ROOT="$LAB/rebuilt"
python scripts/rehearse_increments.py --prepare "$P" > "$LAB/report.json"
DAYS=(2026-06-30 2026-07-31 2026-08-31 2026-09-30 2026-10-31 2026-11-01 2026-11-03)
FREEZE=2026-11-02
SRC=(--source-id exercise)
CONSUMER=("${SRC[@]}" --root "$ROOT")
```

Reproduce the producer controls from the fixture's **originals** before this second transfer.
The fixture has deliberately out-of-order files and a final empty interval. Compare receipt
objects, not pretty printing. Never repeat this step on the consumer's files.

```bash
same_json() {
  python - "$@" <<'PY'
import json, sys
from pathlib import Path
left, right = [json.loads(Path(name).read_bytes()) for name in sys.argv[1:3]]
if len(sys.argv) == 4:
    left = left[sys.argv[3]]
if json.dumps(left, sort_keys=True) != json.dumps(right, sort_keys=True):
    raise SystemExit("Control mismatch. Stop and check the original files.")
PY
}
parent=(--first)
for d in "${DAYS[@]}"; do
  retentionops increment receipt "${SRC[@]}" --input "$P/$d.jsonl" \
    --complete-through "$d" "${parent[@]}" > "$LAB/$d.proof"
  same_json "$LAB/$d.proof" "$P/$d.json"
  parent=(--previous-receipt "$LAB/$d.proof")
done
retentionops source-receipt "${SRC[@]}" --input "$P/full.jsonl" \
  --complete-through 2026-11-03 --as-of "$FREEZE" > "$LAB/full.proof"
same_json "$LAB/full.proof" "$P/full.json"
```

Transfer each file without changing line endings. Inspect each result before advancing.
The sixth batch contains just one deletion. The seventh advances the checkpoint with zero
new rows. The final retry must return `reused`, not `applied`.

```bash
for d in "${DAYS[@]}"; do
  cp "$P/$d.jsonl" "$LAB/$d.in"
  retentionops increment apply "${CONSUMER[@]}" --input "$LAB/$d.in" \
    --batch-receipt "$LAB/$d.proof"
done
retentionops increment apply "${CONSUMER[@]}" --input "$LAB/2026-11-03.in" \
  --batch-receipt "$LAB/2026-11-03.proof"
PIN=$(python -c 'import json,sys; print(json.load(sys.stdin)["checkpoint"])' < "$LAB/2026-11-03.proof")
retentionops increment verify "${CONSUMER[@]}" --checkpoint "$PIN"
```

Use the trusted head, explicit freeze and **original full proof**. Compare the reports.
The event release is now available to the existing inspection commands. No serving database
or model should exist in the rebuilt root.

```bash
retentionops increment seal "${CONSUMER[@]}" --checkpoint "$PIN" \
  --as-of "$FREEZE" --source-receipt "$LAB/full.proof" > "$LAB/seal.json"
RELEASE=$(python -c 'import json,sys; print(json.load(sys.stdin)["sealed"]["source_release_id"])' < "$LAB/seal.json")
same_json "$LAB/report.json" "$LAB/seal.json" sealed_report
INPUT=(--root "$ROOT" --source-release "$RELEASE" --as-of "$FREEZE" --source-receipt "$LAB/full.proof")
retentionops check-source "${INPUT[@]}"
retentionops inspect-inputs "${INPUT[@]}"
test ! -e "$ROOT/artifacts"
test ! -e "$ROOT/data/features"
```

Stop here for an intake-only exercise. Keep any further synthetic `run-events` action
explicit and reuse the exact `INPUT` arguments, including the full proof. The older full-file
CLI still permits unchecked replay; that is not an acceptable substitute in this procedure.
Review the [independent delivery controls](OPERATIONS.md#check-a-scheduled-delivery) and any
unresolved findings separately. Never copy receipt dates or feed status from a different
raw release. When review ends, confirm no process uses the disposable directory, then
remove **only** the new lab. Without `--prepare`, the script removes its own temporary root.

## Stop and recover

| Observation | Operator action |
|---|---|
| Transfer changed, file missing or malformed | Keep the previous checkpoint. Retransmit the producer's original file and original receipt. Do not edit a JSONL line or regenerate proof at the destination. |
| Duplicate, missing predecessor, fork or stale receipt | Compare the retained head, source, interval and original proof sequence. Recover missing intervals in order. A closed-history correction needs a separately reviewed reconstruction, not a forced append. |
| Interrupted apply | Stop competing writers. Keep the database and journal together. A read-only audit can refuse a hot journal. In an isolated copy, retry the last known delivery with its original receipt to allow SQLite recovery, then verify against the independent head. If uncertain, rebuild from the beginning in a separate root. Never delete the journal manually. |
| Wrong full proof, damaged chain, missing database or corrupt release | Stop before replay. Preserve evidence and the current scores. Rebuild in a new root using retained batch bytes and proofs. Verify, seal and compare all identities. Do not recreate missing tables or overwrite an existing release. |
| Missing stdout after commit or rename | Treat the outcome as unknown. Inspect the retained head and retry the exact command. A verified current batch or unchanged immutable release is reusable. A stale retry cannot rewind the chain. |

The local operator retains all batches, controls, head references, sealed files and derived
artifacts for the duration of the private exercise, then removes the disposable copies.
There is no automatic compaction, deletion, retention enforcement or trusted backup service.
The loss of the whole database is indistinguishable from a new root without outside evidence.
A successful append does not audit unrelated historic payloads. Always audit before use.
Plan disk for duplicate representations, indexes, journal, assembled file and staged copy.
See [measured costs and limits](evidence/ROP-042_2026-12-31.md).

**Human review:** the producer and operator independently record the source revision,
expected interval, receipt comparison, observed checkpoint, retry, refusal and recovery
outcomes in a private record. The reviewer checks the unchanged prior queue and explicitly
records Pass, Fail or Not run, owner and next action. A failure or missing check blocks
acceptance. Share only a non-sensitive disposition in [#79](https://github.com/Palapluem/RetentionOps/issues/79).
No customer keys, rows, paths, full controls, access details or signatures belong there.
