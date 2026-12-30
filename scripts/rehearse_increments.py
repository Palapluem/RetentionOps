"""Compare one full export with seven availability batches in a fresh synthetic workspace."""

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
from bisect import bisect_left
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl
from fastapi.testclient import TestClient
from rehearse_freshness import inventory
from rehearse_handoff import ranking

from retentionops.api import create_app

SOURCE = "exercise"
DAYS = (
    "2026-06-30",
    "2026-07-31",
    "2026-08-31",
    "2026-09-30",
    "2026-10-31",
    "2026-11-01",
    "2026-11-03",
)
FREEZE = "2026-11-02"
KEY = "SYN-00000"


def producer(directory: Path) -> tuple[list[Path], str]:
    # Replace one customer's usage history with hand-countable window boundaries.
    rows = [json.loads(line) for line in (directory / "generated.jsonl").read_bytes().splitlines()]
    rows = [
        r
        for r in rows
        if r["customer_id"] != KEY or r["kind"] not in ("activity", "payment_failed")
    ]
    renewal = next(r for r in rows if r["kind"] == "renewal" and r["expiry_date"] == DAYS[0])
    rows.append(dict(renewal, revision=2, deleted=True, available_at=DAYS[1]))

    def add(name, day, *, kind="activity", available=None, revision=1, deleted=False, **details):
        rows.append(
            dict(
                customer_id=KEY,
                event_id=f"SYN-{name}",
                kind=kind,
                occurred_at=day,
                available_at=available or day,
                revision=revision,
                deleted=deleted,
                **details,
            )
        )

    add("moved", "2026-07-02")
    add("moved", "2026-07-01", available=DAYS[3], revision=2)  # outside 90 days
    add("early", "2026-07-03", available="2026-08-01")
    add("edge", DAYS[2], available=DAYS[3])
    add("visit", "2026-09-23")
    add("second-visit", "2026-09-23", available=DAYS[3])  # one active day
    add("yesterday", "2026-09-29")
    add("yesterday", "2026-09-29", available=DAYS[5], revision=2, deleted=True)
    add("today", DAYS[3])  # excluded end
    for name in ("bill", "retry"):
        add(name, "2026-07-02", kind="payment_failed")  # two distinct failures
    add("bill", "2026-07-02", kind="payment_failed", available=DAYS[4], revision=2, deleted=True)
    add("stop", "2026-10-01", kind="cancellation", expiry_date=DAYS[3])
    rows.sort(key=lambda r: r["customer_id"])
    batches = [[] for _ in DAYS]
    with (directory / "full.jsonl").open("xb") as full:
        for row in rows:
            encoded = json.dumps(row).encode()
            full.write(encoded + b"\n")
            batches[bisect_left(DAYS, row["available_at"])].append(encoded)
    paths = []
    for day, records in zip(DAYS, batches, strict=True):
        path = directory / f"{day}.jsonl"
        path.write_bytes(b"".join(raw + b"\r\n" for raw in reversed(records)))
        paths.append(path)
    assert len(batches[-2]) == 1 and not batches[-1]
    return paths, renewal["customer_id"]


def history(root: Path, parts: list[Path]) -> None:
    """Check the two persisted layers directly, independent of the audit command."""
    uri = (root / f"data/increments/{SOURCE}.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        for seq, path in enumerate(parts, start=1):
            query = """SELECT b.raw, s.record FROM bronze b JOIN silver s USING (seq,line)
                       WHERE b.seq=? ORDER BY b.line"""
            with path.open("rb") as original:
                for line, (raw, record) in zip(original, db.execute(query, (seq,)), strict=True):
                    assert line == raw
                    parsed, normalized = json.loads(raw), json.loads(record)
                    assert parsed == {k: normalized[k] for k in parsed}


def check_windows(root: Path, feature_release: str, owner: str) -> None:
    folder = root / "data/features" / feature_release
    activity = pl.read_parquet(folder / "activity.parquet")
    features = pl.read_parquet(folder / "features.parquet")
    assert activity.height == features.height == 2600
    target = (pl.col("customer_id") == KEY) & (pl.col("as_of_date") == date(2026, 9, 30))
    assert activity.filter(target).select("active_7d", "active_30d", "active_90d").rows() == [
        (2, 3, 4)
    ]
    assert features.filter(target).select(
        "active_days_30d", "payment_failures_90d", "source_max_available_at"
    ).rows() == [(3, 2, date(2026, 9, 30))]
    june = (pl.col("customer_id") == owner) & (pl.col("as_of_date") == date(2026, 6, 30))
    assert features.filter(june).select("churn_30d", "label_available_at").rows() == [
        (1, date(2026, 7, 31))
    ]


def rehearse(directory: Path) -> dict:
    root = directory / "workspace"
    scope = ("--source-id", SOURCE)
    export = (*scope, "--complete-through", DAYS[-1])
    proof = directory / "full.json"
    supplied = ("--source-receipt", proof)
    replay = (*supplied, "--as-of", FREEZE)

    def cli(*args, code=0):
        cmd = [sys.executable, "-m", "retentionops.cli", *args]
        if args[:2] != ("increment", "receipt"):
            cmd.extend(["--root", root])
        result = subprocess.run(cmd, capture_output=True, timeout=120)
        assert result.returncode == code, (args[0], result.returncode)
        if code:
            assert not result.stdout and result.stderr
            assert all(
                s not in result.stderr for s in (b"SYN-", b"Traceback", str(directory).encode())
            )
            return None
        assert not result.stderr
        return json.loads(result.stdout)

    def increment(action, *args, code=0):
        return cli("increment", action, *scope, *args, code=code)

    # Issue both levels of proof before any transfer. The unmodified export supplies
    # a valid but deliberately wrong full proof for a failed seal.
    generated = directory / "generated.jsonl"
    cli("generate-events", "--output", generated, "--customers", "650", "--seed", "342")
    parts, owner = producer(directory)
    original = directory / "full.jsonl"
    wrong = directory / "other.json"
    for path, receipt in ((generated, wrong), (original, proof)):
        doc = cli("source-receipt", "--input", path, *export, "--as-of", FREEZE)
        receipt.write_text(json.dumps(doc))
    receipts, counts, pins = [], [], []
    for day, path in zip(DAYS, parts, strict=True):
        parent = ("--previous-receipt", receipts[-1]) if receipts else ("--first",)
        doc = increment("receipt", "--input", path, "--complete-through", day, *parent)
        assert doc["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        receipt = path.with_suffix(".json")
        receipt.write_text(json.dumps(doc))
        receipts.append(receipt)
        counts.append(doc["revisions"])
        pins.append(doc["checkpoint"])

    raw = cli("ingest-events", "--input", original, *export)["source_release_id"]
    baseline = ("--source-release", raw, *replay)
    inspected = cli("inspect-inputs", *baseline)
    full = cli("run-events", *baseline)
    previous = full["model_version"]
    expected = ranking(root, previous)
    check_windows(root, full["source"]["feature_release_id"], owner)
    prior = inventory(root)
    delivery = directory / "transfer.jsonl"
    for i, (path, receipt) in enumerate(zip(parts, receipts, strict=True)):
        args = ("--input", delivery, "--batch-receipt", receipt)
        if i == 5:
            before = inventory(root)
            delivery.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
            increment("apply", *args, code=1)
            assert inventory(root) == before
        delivery.write_bytes(path.read_bytes())
        accepted = increment("apply", *args)
        assert accepted["checkpoint"] == pins[i] and accepted["appended_revisions"] == counts[i]
        before = inventory(root)
        assert increment("apply", *args) == dict(accepted, status="reused", appended_revisions=0)
        assert inventory(root) == before
    head = ("--checkpoint", pins[-1])
    assert increment("verify", *head) == dict(accepted, status="verified")
    increment("seal", "--checkpoint", pins[-2], *replay, code=1)
    increment("seal", *head, "--as-of", FREEZE, "--source-receipt", wrong, code=1)
    assert inventory(root) == before
    history(root, parts)
    report = increment("seal", *head, *replay)
    sealed = report["sealed"]
    release = sealed["source_release_id"]
    assert release != raw and report["revisions"] == sum(counts)
    current = ("--source-release", release, *replay)
    before = inventory(root)
    assert increment("seal", *head, *replay) == report
    assert cli("check-source", *current)["receipt_sha256"] == sealed["receipt_sha256"]
    assert cli("inspect-inputs", *current) == dict(inspected, source_release_id=release)
    assert inventory(root) == before and ranking(root, previous) == expected
    assert {
        k: v
        for k, v in before.items()
        if not k.is_relative_to(root / "data/increments")
        and not k.is_relative_to(root / "data/events" / release)
    } == prior

    # Only this explicit action may train and replace the prior synthetic publication.
    result = cli("run-events", *current)
    model = result["model_version"]
    assert (
        model != previous
        and result["source"]["feature_release_id"] != full["source"]["feature_release_id"]
    )
    for key in (
        "dataset_sha256",
        "feature_parquet_sha256",
        "activity_parquet_sha256",
        "source_delivery",
        "activity",
        "quality",
    ):
        assert result["source"][key] == full["source"][key], key
    for key in ("evaluation_sha256", "publication_sha256", "config", "cutoff_counts"):
        assert result["identity"][key] == full["identity"][key], key
    september = inspected["input_revisions"]["cutoffs"][-1]
    assert september["changed_rows"] == 1
    for field in ("active_days_30d", "payment_failures_90d"):
        assert september[field]["removed"] == 1 and september[field]["added"] == 0
    assert ranking(root, model) == expected and len(expected[0]) == len(expected[1]) == 650
    trace = cli("check-lineage", "--model-version", model, *supplied)["lineage"]
    assert (
        trace["event_release_id"] == release and trace["receipt_sha256"] == sealed["receipt_sha256"]
    )
    with TestClient(create_app(root)) as client:
        for active, stale in ((model, previous), (previous, model)):
            if active == previous:
                cli("restore-release", "--model-version", active, "--expected-active", stale)
            assert client.get("/api/v1/risk", params={"model_version": stale}).status_code == 409
            page = client.get(
                "/api/v1/risk", params={"model_version": active, "top_pct": 10, "limit": 100}
            ).json()
            assert page["total"] == 65
            queue = [(r["customer_id"], r["churn_probability"]) for r in page["items"]]
            assert queue == expected[0][:65]
    assert ranking(root, previous) == expected
    return dict(
        mode="SYNTHETIC_REHEARSAL_ONLY",
        through=DAYS,
        revisions_by_batch=counts,
        retries=len(pins),
        sealed_report=report,
        original_release=raw,
        feature_rows=trace["feature_rows"],
        september_changed_rows=september["changed_rows"],
        scores=len(expected[0]),
        explanations=len(expected[1]),
        queue=len(queue),
        original_restored=True,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enforce rehearsal assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", type=Path, help="Keep a new private exercise directory")
    args = parser.parse_args()
    if args.prepare:
        try:
            args.prepare.mkdir(mode=0o700)
        except OSError:
            parser.error("Choose a new directory under an existing writable parent")
        output = rehearse(args.prepare.resolve())
    else:
        with TemporaryDirectory() as scratch:
            output = rehearse(Path(scratch).resolve())
    print(json.dumps(output, indent=2))
