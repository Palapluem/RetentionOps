"""Build a fresh synthetic handoff, test failure boundaries, and optionally keep it for UAT."""

import argparse
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from rehearse_freshness import FEEDS, inventory

from retentionops.api import create_app

FREEZE = "2026-11-03"
EARLIER = "2026-11-02"
DUE = "2026-11-04"
STATUS = "/api/v1/system-status"


def producer(path: Path) -> tuple[int, list[dict]]:
    """An independent calendar oracle for this fixture's one-revision plans and renewal dates."""
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    cutoffs = ["2026-06-30", "2026-07-31", "2026-08-31", "2026-09-30"]
    missing = dict(zip(cutoffs, [0, 1, 3, 5], strict=True))
    rows = [
        r
        for r in rows
        if r["kind"] != "subscription" or int(r["customer_id"][4:]) >= missing[r["expiry_date"]]
    ]
    # A later deletion moves June's actual last label one day beyond earliest maturity.
    renewal = next(r for r in rows if r["kind"] == "renewal" and r["expiry_date"] == cutoffs[0])
    rows.append(dict(renewal, revision=2, available_at=cutoffs[1], deleted=True))
    people = {r["customer_id"] for r in rows}
    assert len(people) == 650
    expected = []
    for cutoff, deadline in zip(cutoffs, [*cutoffs[1:], FREEZE], strict=True):
        plans = [r for r in rows if r["kind"] == "subscription" and r["expiry_date"] == cutoff]
        keys = {r["customer_id"] for r in plans}
        assert all(
            r["occurred_at"] < cutoff
            and r["available_at"] <= cutoff
            and not r["deleted"]
            and r["revision"] == 1
            for r in plans
        )
        assert len(keys) == len(plans) == 650 - missing[cutoff]
        close = date.fromisoformat(cutoff) + timedelta(days=30)
        latest = max(
            [
                close,
                *(
                    date.fromisoformat(r["available_at"])
                    for r in rows
                    if r["kind"] == "renewal"
                    and r["customer_id"] in keys
                    and r["expiry_date"] == cutoff
                    and cutoff <= r["occurred_at"] <= str(close)
                    and r["available_at"] <= FREEZE
                ),
            ]
        )
        expected.append(
            dict(
                cutoff=cutoff,
                eligible=len(keys),
                excluded=len(people - keys),
                last_label_available_at=str(latest),
                deadline=deadline,
                slack_days=(date.fromisoformat(deadline) - latest).days,
            )
        )
    assert [r["slack_days"] for r in expected] == [0, 1, 0, 4]
    path.write_bytes(b"".join(json.dumps(r).encode() + b"\n" for r in rows))
    return len(rows), expected


def ranking(root: Path, version: str) -> tuple[list, list]:
    uri = (root / "artifacts/serving.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("BEGIN")
        assert db.execute("SELECT model_version FROM active_release WHERE slot=1").fetchone() == (
            version,
        )
        scores = db.execute(
            "SELECT customer_id,churn_probability FROM predictions WHERE model_version=? ORDER BY churn_probability DESC,customer_id",
            (version,),
        ).fetchall()
        explanations = db.execute(
            "SELECT customer_id,contributions FROM score_explanations WHERE model_version=? ORDER BY customer_id",
            (version,),
        ).fetchall()
    assert len(scores) == len(explanations) == len({key for key, _ in scores})
    return scores, explanations


def rehearse(directory: Path) -> dict:
    root = directory / "workspace"
    client = TestClient(create_app(root))
    original, received, receipt, earlier, activity, controls = (
        directory / f
        for f in (
            "producer.jsonl",
            "transfer.jsonl",
            "receipt.json",
            "earlier.json",
            "activity.json",
            "controls.json",
        )
    )

    def cli(*args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "retentionops.cli", *args, "--root", root],
            capture_output=True,
            timeout=120,
        )
        assert result.returncode == code, (args[0], result.returncode)
        if code == 1:
            assert result.stderr and not result.stdout
            assert b"SYN-" not in result.stderr and str(directory).encode() not in result.stderr
            return None
        assert not result.stderr
        return json.loads(result.stdout)

    def get(path, params, code=200):
        response = client.get(path, params=params)
        assert response.status_code == code, (path, response.status_code)
        if code == 409:
            assert set(response.json()) == {"detail"}
        return response.json()

    prior = cli("events", "--customers", "650", "--seed", "98")["model_version"]
    previous = ranking(root, prior)
    cli("generate-events", "--output", original, "--customers", "650", "--seed", "342")
    revisions, months = producer(original)
    scope = ("--source-id", "handoff", "--complete-through", FREEZE)
    for file, day in ((receipt, FREEZE), (earlier, EARLIER)):
        file.write_text(
            json.dumps(cli("source-receipt", "--input", original, *scope, "--as-of", day))
        )
    activity.write_text(json.dumps(json.loads(receipt.read_text())["activity"]))
    received.write_bytes(original.read_bytes())
    first = cli("ingest-events", "--input", received, *scope)["source_release_id"]
    received.write_bytes(original.read_bytes().replace(b"\n", b"\r\n"))
    second = cli("ingest-events", "--input", received, *scope)["source_release_id"]
    assert first != second

    def record(release, target, *, freeze=FREEZE, hold=False):
        observed = "2026-11-05" if hold else DUE
        through = dict.fromkeys(FEEDS, FREEZE)
        if hold:
            through["renewal"] = None
        controls.write_text(
            json.dumps(
                dict(
                    schema_version="synthetic-feed-status-v1",
                    source_release_id=release,
                    received_on=DUE,
                    observed_on=observed,
                    through=through,
                )
            )
        )
        result = cli(
            "record-quality",
            "--source-id",
            "handoff",
            "--expected-through",
            target,
            "--due-on",
            DUE,
            "--observed-on",
            observed,
            "--source-release",
            release,
            "--feed-status",
            controls,
            "--source-receipt",
            receipt if freeze == FREEZE else earlier,
            "--as-of",
            freeze,
            code=4 if hold else 0,
        )
        assert result["review"]["action"] == ("hold" if hold else "checks_met")
        return result["review"]

    other = record(first, "2026-11-01")
    different = record(second, EARLIER, freeze=EARLIER)
    ready = record(second, FREEZE)
    run = ("run-events", "--source-release", second)
    partial = cli(*run, "--activity-receipt", activity)["model_version"]
    full = ("--source-receipt", receipt)
    model = cli(*run, *full)["model_version"]
    check = ("check-lineage", "--model-version", model)
    old_link = {"model_version": model, "quality_run": ready["run_id"]}
    get(STATUS, old_link)
    current = ranking(root, model)
    assert len(current[0]) == 645 and current[0][:65] != previous[0][:65]
    held = record(second, FREEZE, hold=True)
    assert held["findings"] == ["renewal_unreported"]
    get(STATUS, old_link, 409)
    pins = {"model_version": model, "quality_run": held["run_id"]}
    status = get(STATUS, pins)
    trace = status["release_lineage"]
    assert status["quality_reviews"] == [held, ready, different, other]
    assert trace["source_revisions"] == revisions and trace["feature_rows"] == 2591
    assert trace["event_release_id"] == second and trace["transport"] == "full"
    assert (
        trace["receipt_sha256"]
        == other["checks"]["receipt_sha256"]
        == held["checks"]["receipt_sha256"]
    )
    assert trace["receipt_sha256"] != different["checks"]["receipt_sha256"]
    assert [{k: r[k] for k in months[0]} for r in trace["cutoffs"]] == months
    queue = {"model_version": model, "top_pct": 10, "limit": 100}
    page = get("/api/v1/risk", queue)
    assert page["total"] == 65
    assert [(r["customer_id"], r["churn_probability"]) for r in page["items"]] == current[0][:65]
    before = inventory(directory)
    assert cli(*check, *full)["lineage"] == trace
    cli(*check, code=1)
    cli(*check, "--source-receipt", earlier, code=1)
    cli(*check, "--activity-receipt", activity, code=1)
    assert inventory(directory) == before
    # Only this isolated demo is faulted. Never touch a developer's active workspace.
    file = root / "data/features" / trace["feature_release_id"] / "activity.parquet"
    hidden = file.rename(directory / "withheld")
    try:
        cli(*check, *full, code=1)
        assert get(STATUS, pins)["release_lineage"] == trace
        assert get("/api/v1/risk", queue) == page
    finally:
        hidden.rename(file)
    assert inventory(directory) == before
    for target, active in ((partial, model), (prior, partial), (model, prior)):
        cli("restore-release", "--model-version", target, "--expected-active", active)
        if target != model:
            get(STATUS, pins, 409)
            get("/api/v1/risk", queue, 409)
            cli(*check, *full, code=1)
            assert get(STATUS, {"quality_run": held["run_id"]})["quality_reviews"][0] == held
        if target == partial:
            assert (
                cli("check-lineage", "--model-version", target, "--activity-receipt", activity)[
                    "lineage"
                ]["transport"]
                == "activity_only"
            )
        if target == prior:
            assert ranking(root, prior) == previous
    assert get("/api/v1/risk", queue) == page and ranking(root, model) == current
    assert get(STATUS, pins)["release_lineage"] == cli(*check, *full)["lineage"] == trace
    return dict(
        mode="SYNTHETIC_REHEARSAL_ONLY",
        **pins,
        prior_version=prior,
        activity_version=partial,
        source_revisions=revisions,
        months=months,
        observations=4,
        verified_queue=65,
        restored_scores=len(current[0]),
        restored_explanations=len(current[1]),
        file_inventory=len(before),
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enforce rehearsal assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prepare", type=Path, help="Keep a new private exercise directory for human review"
    )
    args = parser.parse_args()
    if args.prepare:
        try:
            args.prepare.mkdir(mode=0o700)
        except OSError:
            parser.error("Choose a new directory under an existing writable parent")
        result = rehearse(args.prepare.resolve())
    else:
        with TemporaryDirectory() as scratch:
            result = rehearse(Path(scratch))
    print(json.dumps(result, indent=2))
