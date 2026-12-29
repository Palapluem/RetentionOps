"""Run the synthetic operator policy and verify recovery against the actual ranked rows."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

TARGET = "2026-11-03"
DUE = "2026-11-04"
FEEDS = ("subscription", "activity", "payment_failed", "renewal", "cancellation")


def snapshot(root: Path) -> tuple:
    uri = (root / "artifacts/serving.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("BEGIN")
        version = db.execute("SELECT model_version FROM active_release WHERE slot=1").fetchone()
        scores = db.execute(
            "SELECT customer_id, churn_probability FROM predictions WHERE model_version=? "
            "ORDER BY churn_probability DESC, customer_id",
            version,
        ).fetchall()
        explanations = db.execute(
            "SELECT customer_id, contributions FROM score_explanations WHERE model_version=? "
            "ORDER BY customer_id",
            version,
        ).fetchall()
        assert len(scores) == len(explanations) == len(set(key for key, _ in scores)) == 650
        return version[0], scores[:65], scores, explanations


def rehearse(scratch: Path) -> dict:
    root = scratch / "demo"
    original, receipt, delivery, status = (
        scratch / name for name in ("export", "proof", "copy", "status")
    )

    def cli(*args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "retentionops.cli", *args, "--root", root],
            capture_output=True,
            timeout=90,
        )
        assert result.returncode == code, (args[0], result.returncode, result.stderr[:120])
        if code == 1:
            assert result.stderr and not result.stdout
            return None
        assert not result.stderr
        return json.loads(result.stdout)

    cli("events", "--customers", "650", "--seed", "98")
    prior = snapshot(root)
    scope = ("--source-id", "scheduled", "--complete-through", TARGET)
    cli("generate-events", "--output", original, "--customers", "650")
    receipt.write_text(json.dumps(cli("source-receipt", "--input", original, *scope)))
    lines = original.read_bytes().splitlines(keepends=True)
    del lines[next(i for i, line in enumerate(lines) if json.loads(line)["kind"] == "renewal")]
    delivery.write_bytes(b"".join(lines))
    damaged = cli("ingest-events", "--input", delivery, *scope)["source_release_id"]
    results = {}

    def record(
        case, action, code, release=None, *, target=TARGET, due=DUE, observed=DUE, **updates
    ):
        args = [
            "record-quality",
            "--source-id",
            "scheduled" if release else "absent",
            "--expected-through",
            target,
            "--due-on",
            due,
            "--observed-on",
            observed,
        ]
        if release:
            status.write_text(
                json.dumps(
                    dict(
                        schema_version="synthetic-feed-status-v1",
                        source_release_id=release,
                        received_on=DUE,
                        observed_on=observed,
                        through=dict.fromkeys(FEEDS, TARGET) | updates,
                    )
                )
            )
            args.extend(
                (
                    "--source-release",
                    release,
                    "--feed-status",
                    status,
                    "--source-receipt",
                    receipt,
                    "--as-of",
                    TARGET,
                )
            )
        else:
            args.append("--no-delivery")
        saved = cli(*args, code=code)
        if code == 1:
            assert snapshot(root) == prior
            return
        review = saved["review"]
        assert review["action"] == action
        assert cli(*args, code=code) == {**saved, "new_alerts": 0}
        assert snapshot(root) == prior
        results[case] = action
        return review

    record("absence", "hold", 4)
    log = root / "artifacts/quality.sqlite"
    with sqlite3.connect(log) as db:
        db.execute(
            "CREATE TRIGGER fault BEFORE INSERT ON quality_alerts BEGIN SELECT RAISE(ROLLBACK,'stop'); END"
        )
    record("fault", None, 1, damaged)
    with sqlite3.connect(log) as db:
        assert db.execute("SELECT COUNT(*) FROM quality_runs").fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM quality_alerts").fetchone() == (1,)
        db.execute("DROP TRIGGER fault")
    rejected = record("transfer", "reject", 6, damaged)
    assert rejected["quarantine_ref"] == damaged and rejected["findings"] == ["receipt_rejected"]
    cli("run-events", "--source-release", damaged, "--source-receipt", receipt, code=1)
    assert snapshot(root) == prior

    # Retransmit the actual original, never mint another receipt on the consumer side.
    delivery.write_bytes(original.read_bytes())
    corrected = cli("ingest-events", "--input", delivery, *scope)["source_release_id"]
    assert corrected != damaged
    quiet = record("quiet", "checks_met", 0, corrected, target="2026-11-01")
    assert quiet["freshness"]["delivery"]["feeds"][-1]["revisions"] == 0
    record("late", "hold", 4, corrected, target="2026-11-02", due=TARGET)
    record("behind", "hold", 4, corrected, activity="2026-11-01")
    record("unreported", "hold", 4, corrected, observed="2026-11-05", renewal=None)
    met = record("on_time", "checks_met", 0, corrected, observed="2026-11-06")
    assert met["checks"]["outcome"] == "matched" and not met["findings"]
    with sqlite3.connect(log) as db:
        assert db.execute("SELECT COUNT(*) FROM quality_runs").fetchone() == (7,)
        assert db.execute("SELECT COUNT(*) FROM quality_alerts").fetchone() == (5,)
    model = cli("run-events", "--source-release", corrected, "--source-receipt", receipt)
    assert model["source"]["source_delivery"]["receipt_sha256"] == met["checks"]["receipt_sha256"]
    current = snapshot(root)
    assert current[0] != prior[0] and current[1] != prior[1]
    for previous, target in ((current, prior), (prior, current)):
        cli("restore-release", "--model-version", target[0], "--expected-active", previous[0])
        assert snapshot(root) == target
    return dict(
        actions=results,
        alerts=5,
        retries=7,
        diagnostic_rollback=True,
        restored_queue=len(prior[1]),
        scores=len(prior[2]),
        explanations=len(prior[3]),
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enforce rehearsal assertions")
    with TemporaryDirectory() as scratch:
        print(json.dumps(rehearse(Path(scratch)), sort_keys=True))
