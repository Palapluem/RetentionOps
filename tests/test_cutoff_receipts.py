"""A failed export and an active publication describe different populations."""

import json
import sqlite3
import sys
from copy import deepcopy
from datetime import date

import pytest
from fastapi.testclient import TestClient

from retentionops import cli, pipeline
from retentionops.activity import ActivityDeliveryMismatch
from retentionops.api import create_app
from retentionops.data import CUTOFFS, DEFAULT_AS_OF, canonical_hash, sha256_file
from retentionops.delivery import diagnostic_hash
from retentionops.events import (
    check_activity_delivery,
    generate_events,
    ingest_event_source,
    prepare_features_from_release,
    producer_receipt,
)
from retentionops.recovery import restore_release


# A small calendar independent of the generator and the event feature builder. June 29
# is in three windows. July 1 is in two. September 30 is outside every window.
def calendar():
    def row(name, kind, day, **extra):
        return {
            "event_id": "SYN-" + name,
            "customer_id": "SYN-00001",
            "kind": kind,
            "occurred_at": day,
            "available_at": day,
            **extra,
        }

    plans = [
        row(
            f"plan-{i}",
            "subscription",
            f"2026-{cutoff.month:02}-01",
            started_at="2026-01-01",
            expiry_date=str(cutoff),
            monthly_fee=199,
            auto_renew=0,
        )
        for i, cutoff in enumerate(CUTOFFS)
    ]
    return [
        *plans,
        row("jun", "activity", "2026-06-29"),
        row("jul", "activity", "2026-07-01"),
        row("sep", "activity", "2026-09-01"),
        row("dup", "activity", "2026-09-01"),
        row("excluded", "activity", "2026-09-30"),
    ]


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def intake(root, rows):
    source = write_rows(root / "transfer.jsonl", rows)
    return ingest_event_source(source, root, "delivery", DEFAULT_AS_OF)["source_release_id"]


def proof(root, rows):
    source = write_rows(root / "original.jsonl", rows)
    receipt = producer_receipt(source, "delivery", DEFAULT_AS_OF, DEFAULT_AS_OF, by_cutoff=True)
    path = root / "receipt.json"
    path.write_text(json.dumps(receipt))
    return path


def test_v2_cli_calendar_is_aggregate_only_and_order_invariant(tmp_path, monkeypatch, capsys):
    rows = calendar()
    source = write_rows(tmp_path / "producer.jsonl", rows)
    argv = [
        "retentionops",
        "activity-receipt",
        "--by-cutoff",
        "--input",
        str(source),
        "--source-id",
        "delivery",
        "--complete-through",
        "2026-11-03",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    cli.main()
    text = capsys.readouterr().out
    receipt = json.loads(text)
    assert receipt["schema"] == "activity-cutoffs-v2"
    assert "SYN-" not in text and len(text.encode()) <= 4096
    path = tmp_path / "receipt.json"
    path.write_text(text)
    # Dropping the duplicate and a cutoff-day event leaves exactly the same dates.
    release = intake(tmp_path, rows[:-2][::-1])
    args = [
        "retentionops",
        "check-activity",
        "--root",
        str(tmp_path),
        "--source-release",
        release,
        "--activity-receipt",
        str(path),
    ]
    monkeypatch.setattr(sys, "argv", args)
    cli.main()
    result = json.loads(capsys.readouterr().out)
    assert result["delivery"] == "matched" and result["receipt_sha256"] == canonical_hash(receipt)
    assert result["cutoffs"] == [
        {"cutoff": str(c), "eligible": 1, "active_days": count}
        for c, count in zip(CUTOFFS, (1, 2, 2, 1), strict=True)
    ]
    assert not (tmp_path / "artifacts").exists()
    assert not (tmp_path / "data/features").exists()
    monkeypatch.setattr(sys, "argv", args + ["--by-cutoff"])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2


@pytest.mark.parametrize(
    "change,kind,indices",
    [
        ("missing", "day_total", [0, 1, 2]),
        ("extra", "day_total", [3]),
        ("move", "day_pattern", [0, 1, 2]),
        ("shorter", "population", [3]),
        ("drop_plan", "population", [1]),
        ("drop_all_plans", "population", [0, 1, 2, 3]),
        ("correction", "day_total", [1, 2]),
    ],
)
def test_exact_failure_cutoffs_and_reason(tmp_path, change, kind, indices):
    rows = calendar()
    original = proof(tmp_path, rows)
    if change == "missing":
        del rows[4]
    elif change == "extra":
        rows.append(
            {
                **rows[6],
                "event_id": "SYN-extra",
                "occurred_at": "2026-09-02",
                "available_at": "2026-09-02",
            }
        )
    elif change == "move":
        rows[4]["occurred_at"] = "2026-06-28"
    elif change == "shorter":
        rows[3]["started_at"] = "2026-08-01"
    elif change == "drop_plan":
        del rows[1]
    elif change == "drop_all_plans":
        del rows[:4]
    elif change == "correction":
        rows.append({**rows[4], "revision": 2, "available_at": "2026-07-31", "deleted": True})
    key = intake(tmp_path, rows)
    with pytest.raises(ActivityDeliveryMismatch) as error:
        check_activity_delivery(tmp_path, key, DEFAULT_AS_OF, original)
    info = error.value.diagnostic
    assert info.source_release_id == key
    assert [(d.cutoff, d.kind) for d in info.differences] == [
        (str(CUTOFFS[i]), kind) for i in indices
    ]
    assert "SYN-" not in str(error.value) and "SYN-" not in info.model_dump_json()
    assert not (tmp_path / "artifacts").exists()


@pytest.mark.parametrize(
    "change",
    [
        "source",
        "freeze",
        "version",
        "boolean",
        "broken_count",
        "count_on_changed_cutoff",
        "mistyped_digest",
        "unexpected",
        "order",
        "truncated",
        "oversized",
        "invalid_digest",
    ],
)
def test_scope_or_invalid_receipt_cannot_generate_a_diagnosis(tmp_path, change):
    rows = calendar()
    path = proof(tmp_path, rows)
    raw = json.loads(path.read_text())
    points = raw["cutoffs"]
    if change == "source":
        raw["source_id"] = "other"
    elif change == "freeze":
        raw["freeze"] = "2026-10-31"
    elif change == "version":
        raw["schema"] = "activity-cutoffs-v99"
    elif change == "boolean":
        points[-1]["eligible"] = True
    elif change == "broken_count":
        points[-1]["active_days"] += 1
    elif change == "count_on_changed_cutoff":
        points[0]["active_days"] += 1
    elif change == "mistyped_digest":
        points[-1]["activity_sha256"] = "b" * 64
    elif change == "unexpected":
        points[-1]["debug"] = "SYN-99999"
    elif change == "order":
        points.reverse()
    elif change == "truncated":
        points.pop()
    elif change == "oversized":
        points[-1]["active_days"] = 91
    elif change == "invalid_digest":
        points[-1]["exposure_sha256"] = "garbage"
    if change not in ("count_on_changed_cutoff", "mistyped_digest"):
        # Even a self-consistent envelope must pass all scope, shape and count checks.
        raw.pop("content_sha256")
        raw["content_sha256"] = canonical_hash(raw)
    path.write_text(json.dumps(raw))
    del rows[4]  # Real change on earlier cutoffs, but a bad envelope cannot support a comparison.
    key = intake(tmp_path, rows)
    with pytest.raises(ActivityDeliveryMismatch) as error:
        pipeline.run_event_source_pipeline(tmp_path, key, activity_receipt=path)
    assert error.value.diagnostic is None and "SYN-" not in str(error.value)
    state = TestClient(create_app(tmp_path)).get("/api/v1/system-status").json()
    assert state["publication_state"] == "empty"
    assert state["runs"][0]["error_type"] == "ActivityDeliveryMismatch"
    assert state["runs"][0]["activity_failure"] is None


def test_equal_totals_across_different_subscribers_and_interleaved_input(tmp_path):
    first = calendar()
    other = [{**r, "customer_id": "SYN-00002", "event_id": r["event_id"] + "-b"} for r in first[:4]]
    path = proof(tmp_path, first + other)
    key = intake(tmp_path, first[:4] + other + first[4:])
    matched = check_activity_delivery(tmp_path, key, DEFAULT_AS_OF, path)
    assert matched["checked_rows"] == 8
    # Move a single June day to another eligible subscriber, preserving even the
    # aggregate count per calendar date. All three overlapping windows change.
    first[4]["customer_id"] = "SYN-00002"
    key = intake(tmp_path, first[:4] + other + first[4:])
    with pytest.raises(ActivityDeliveryMismatch) as error:
        check_activity_delivery(tmp_path, key, DEFAULT_AS_OF, path)
    assert [d.kind for d in error.value.diagnostic.differences] == ["day_pattern"] * 3


def test_publication_reconciles_v2_totals_before_activation_and_on_reads(publication):
    root, prior = publication
    source = root / "producer.jsonl"
    generate_events(source, 50, 98)
    rows = [json.loads(line) for line in source.read_text().splitlines()]
    receipt = proof(root, rows)
    checked = json.loads(receipt.read_text())
    no_outcomes = write_rows(
        root / "no-outcomes.jsonl", [r for r in rows if r["kind"] != "renewal"]
    )
    assert (
        producer_receipt(no_outcomes, "delivery", DEFAULT_AS_OF, DEFAULT_AS_OF, by_cutoff=True)
        == checked
    )
    key = intake(root, rows)
    records, manifest = prepare_features_from_release(
        root, key, DEFAULT_AS_OF, activity_receipt=receipt
    )
    client = TestClient(create_app(root))
    for field, value in [
        ("eligible", 51),
        ("cutoff", "2026-07-31"),
        ("active_days", 0),
        ("active_days", 4500),
    ]:
        invalid = deepcopy(manifest)
        invalid["activity"]["cutoffs"][0][field] = value
        with pytest.raises(ValueError, match="Activity cutoffs"):
            pipeline.fit_and_publish(root, records, invalid, 98, DEFAULT_AS_OF)
        assert client.get("/ready").json()["model_version"] == prior["model_version"]
    active = pipeline.run_event_source_pipeline(root, key, seed=98, activity_receipt=receipt)
    assert active["source"]["activity"]["receipt_sha256"] == canonical_hash(checked)
    # An in-range change that still agrees with all bounds breaks the release identity.
    active["source"]["activity"]["cutoffs"][0]["active_days"] += 1
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute(
            "UPDATE releases SET manifest=? WHERE model_version=?",
            (json.dumps(active), active["model_version"]),
        )
    assert client.get("/ready").status_code == 503
    assert client.get("/api/v1/workspace").status_code == 503
    assert client.get("/api/v1/system-status").json()["publication_state"] == "unavailable"


def fail_replay(root, key, receipt):
    with pytest.raises(ActivityDeliveryMismatch) as failure:
        pipeline.run_event_source_pipeline(root, key, activity_receipt=receipt)
    return failure.value.diagnostic.model_dump()


def test_failure_is_owned_by_attempt_not_active_release_and_restore_preserves_evidence(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "source.jsonl"
    generate_events(source, 50, 98)
    rows = [json.loads(line) for line in source.read_text().splitlines()]
    receipt = proof(tmp_path, rows)
    key = intake(tmp_path, rows)
    check = check_activity_delivery(tmp_path, key, DEFAULT_AS_OF, receipt)
    first = pipeline.run_event_source_pipeline(tmp_path, key, activity_receipt=receipt)
    assert first == pipeline.run_event_source_pipeline(tmp_path, key, activity_receipt=receipt)
    client = TestClient(create_app(tmp_path))
    before = client.get("/api/v1/workspace").json()
    assert check["cutoffs"] == before["status"]["activity"]["cutoffs"]
    # Independently sum distinct subscriber/dates from pristine raw events.
    for cutoff, point in zip(CUTOFFS, check["cutoffs"], strict=True):
        starts = {
            r["customer_id"]: r["started_at"]
            for r in rows
            if r["kind"] == "subscription" and r["expiry_date"] == str(cutoff)
        }
        days = {
            (r["customer_id"], r["occurred_at"])
            for r in rows
            if r["kind"] == "activity"
            and r["occurred_at"] >= starts[r["customer_id"]]
            and 0 < (cutoff - date.fromisoformat(r["occurred_at"])).days <= 90
        }
        assert point == {"cutoff": str(cutoff), "active_days": len(days), "eligible": 50}
    removed = next(r for r in rows if r["kind"] == "activity" and r["occurred_at"] >= "2026-09-01")
    rows.remove(removed)
    damaged = intake(tmp_path, rows)
    db = tmp_path / "artifacts/serving.sqlite"
    original_hash = sha256_file(db)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retentionops",
            "check-activity",
            "--root",
            str(tmp_path),
            "--source-release",
            damaged,
            "--activity-receipt",
            str(receipt),
        ],
    )
    with pytest.raises(SystemExit) as result:
        cli.main()
    output = capsys.readouterr()
    assert result.value.code == 1 and not output.out and "2026-09-30" in output.err
    assert "SYN-" not in output.err and sha256_file(db) == original_hash
    with monkeypatch.context() as patch:
        patch.setattr(
            pipeline, "train_selected", lambda *_: pytest.fail("Mismatch reached training")
        )
        detail = fail_replay(tmp_path, damaged, receipt)
    assert len(detail["differences"]) == 1 and detail["source_release_id"] == damaged
    diff = detail["differences"][0]
    assert diff["producer"]["active_days"] - diff["received"]["active_days"] == 1
    status = client.get("/api/v1/system-status").json()
    assert status["runs"][0]["activity_failure"] == detail
    assert status["active_release"]["event_release_id"] == key
    assert status["active_release"]["activity"] == before["status"]["activity"]
    assert client.get("/api/v1/risk?limit=20").json() == before["risk"]
    other = pipeline.run_pipeline(tmp_path, customers=100, seed=2)
    restore_release(tmp_path, first["model_version"], other["model_version"])
    after = client.get("/api/v1/workspace").json()
    assert (
        after["risk"] == before["risk"]
        and after["status"]["activity"] == before["status"]["activity"]
    )
    assert [r["activity_failure"] for r in after["status"]["runs"]] == [
        None,
        None,
        detail,
        None,
        None,
    ]


@pytest.mark.parametrize(
    "effect",
    ["DELETE FROM active_release", "SELECT RAISE(ROLLBACK, 'cannot store optional details')"],
)
def test_optional_failure_storage_cannot_mask_failure_or_serve_unverified_details(
    publication, effect
):
    root, active = publication
    rows = calendar()
    proof_path = proof(root, rows)
    del rows[4]
    key = intake(root, rows)
    db = root / "artifacts/serving.sqlite"
    client = TestClient(create_app(root))

    def recent():
        return client.get("/api/v1/jobs").json()["items"][0]

    with sqlite3.connect(db) as conn:
        conn.execute(f"CREATE TRIGGER damage AFTER INSERT ON activity_failures BEGIN {effect}; END")
    fail_replay(root, key, proof_path)
    assert recent()["state"] == "failed" and recent()["activity_failure"] is None
    assert client.get("/ready").json()["model_version"] == active["model_version"]
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TRIGGER damage")
    detail = fail_replay(root, key, proof_path)
    attempt = recent()
    assert attempt["activity_failure"] == detail
    for corruption in ("swapped", "duplicate", "extra", "bounds", "wrong_kind", "missing_table"):
        bad = deepcopy(detail)
        if corruption == "duplicate":
            bad["differences"][1] = bad["differences"][0]
        if corruption == "extra":
            bad["customer_id"] = "SYN-99999"
        if corruption == "bounds":
            bad["differences"][0]["received"]["active_days"] = 999
        if corruption == "wrong_kind":
            bad["differences"][0]["kind"] = "day_pattern"
        raw = json.dumps(bad)
        digest = diagnostic_hash("other" if corruption == "swapped" else attempt["run_id"], raw)
        with sqlite3.connect(db) as conn:
            if corruption == "missing_table":
                conn.execute("DROP TABLE activity_failures")
            else:
                conn.execute(
                    "UPDATE activity_failures SET diagnostic=?,diagnostic_sha256=?", (raw, digest)
                )
        assert recent() == {**attempt, "activity_failure": None}
        assert client.get("/api/v1/system-status").json()["publication_state"] == "ready"
