"""Exercise the installed CLI against synthetic schedules in a disposable root only."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

TARGET = "2026-11-03"
DEADLINE = "2026-11-04"
LATE = "2026-11-05"
FEEDS = ("subscription", "activity", "payment_failed", "renewal", "cancellation")


def inventory(root: Path) -> dict:
    return {
        p: hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
        for p in root.rglob("*")
    }


def rehearse(scratch: Path) -> dict:
    root = scratch / "demo"
    export = scratch / "export.jsonl"
    delivery = scratch / "delivery.jsonl"
    receipt = scratch / "receipt.json"
    status = scratch / "status.json"

    def cli(*args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "retentionops.cli", *args, "--root", root],
            capture_output=True,
            timeout=90,
        )
        assert result.returncode == code, (args[0], result.returncode, result.stderr)
        if code == 1:
            assert result.stderr and not result.stdout
            return None
        assert not result.stderr
        return json.loads(result.stdout)

    # Establish a prior publication independently of the delivery being assessed.
    prior = cli("events", "--customers", "150", "--seed", "98")["model_version"]
    scope = ("--source-id", "scheduled", "--complete-through", TARGET)
    cli("generate-events", "--output", export, "--customers", "150")
    receipt.write_text(json.dumps(cli("source-receipt", "--input", export, *scope)))
    delivery.write_bytes(export.read_bytes())
    release = cli("ingest-events", "--input", delivery, *scope)["source_release_id"]
    selected = ("--source-release", release)
    before = inventory(root)
    transport = cli("check-source", *selected, "--source-receipt", receipt)
    assert transport["delivery"] == "matched" and transport["checked_rows"] == 600
    schedule = (
        "check-freshness",
        "--source-id",
        "scheduled",
        "--expected-through",
        TARGET,
        "--due-on",
        DEADLINE,
        "--observed-on",
    )
    results = {}
    for observed, expected, code in ((TARGET, "pending", 3), (DEADLINE, "overdue", 4)):
        report = cli(*schedule, observed, "--no-delivery", code=code)
        assert report["state"] == expected and report["delivery"] is None
        results[f"absent_{observed}"] = expected

    # Alternative controls for the same bytes, never derived from the event rows.
    for name, received, update, expected, code in (
        ("activity_gap", DEADLINE, {"activity": "2026-11-01"}, "overdue", 4),
        ("unknown", DEADLINE, {"renewal": None}, "overdue", 4),
        ("on_time", DEADLINE, {}, "covered", 0),
        ("late", LATE, {}, "late", 4),
    ):
        control = dict(
            schema_version="synthetic-feed-status-v1",
            source_release_id=release,
            observed_on=LATE,
            received_on=received,
            through=dict.fromkeys(FEEDS, TARGET) | update,
        )
        status.write_text(json.dumps(control))
        report = cli(*schedule, LATE, *selected, "--feed-status", status, code=code)
        batch = report["delivery"]
        assert report["state"] == expected and batch["source_release_id"] == release
        assert batch["export_gap_days"] == 0 and batch["received_late_days"] == int(name == "late")
        feeds = {row["feed"]: row for row in batch["feeds"]}
        assert tuple(feeds) == FEEDS
        assert (
            feeds["cancellation"]["revisions"] == 0 and feeds["cancellation"]["state"] == "covered"
        )
        if name == "activity_gap":
            assert feeds["activity"]["revisions"] > 0 and feeds["activity"]["gap_days"] == 2
        if name == "unknown":
            assert (
                feeds["renewal"]["state"] == "unreported" and feeds["renewal"]["gap_days"] is None
            )
        results[name] = expected
    # Evidence marked for the 5th cannot be reused for the 4th.
    cli(*schedule, DEADLINE, *selected, "--feed-status", status, code=1)
    assert inventory(root) == before
    releases = cli("releases")
    assert releases["active_model_version"] == prior and len(releases["releases"]) == 1
    assert releases["releases"][0]["state"] == "verified"
    return {
        "transport": transport["delivery"],
        "eligible_pairs": transport["checked_rows"],
        "observations": results,
        "wrong_day_rejected": True,
        "unchanged_paths": len(before),
        "prior_publication": "verified",
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enforce rehearsal assertions")
    with TemporaryDirectory() as scratch:
        print(json.dumps(rehearse(Path(scratch)), sort_keys=True))
