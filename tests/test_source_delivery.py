"""A source receipt is a check on the export, not a claim about observed churn."""

import json
import sqlite3
import sys
from copy import deepcopy
from datetime import date

import pytest
from fastapi.testclient import TestClient

from retentionops import cli, events, pipeline
from retentionops.api import create_app
from retentionops.data import DEFAULT_AS_OF, canonical_hash, sha256_file
from retentionops.delivery import diagnostic_hash
from retentionops.recovery import restore_release
from retentionops.source_delivery import SourceDeliveryMismatch


def sample():
    def row(name, kind, day, **extra):
        return dict(
            event_id=f"SYN-{name}",
            customer_id="SYN-00001",
            kind=kind,
            occurred_at=day,
            available_at=day,
            **extra,
        )

    expiry = "2026-09-30"
    return [
        row(
            "plan",
            "subscription",
            "2026-09-03",
            started_at="2026-01-10",
            expiry_date=expiry,
            monthly_fee=99,
            auto_renew=1,
        ),
        row("a", "activity", "2026-09-22"),
        row("b", "activity", "2026-09-22"),
        row("pay-1", "payment_failed", "2026-09-24"),
        row("pay-2", "payment_failed", "2026-09-24"),
        row("pay-2", "payment_failed", "2026-10-02", revision=2, deleted=True),
        row("ren", "renewal", "2026-10-30", expiry_date=expiry),
        row("can", "cancellation", "2026-11-03", expiry_date=expiry),
    ]


def write(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def intake(root, rows):
    result = events.ingest_event_source(
        write(root / "copy.jsonl", rows), root, "feed", DEFAULT_AS_OF
    )
    return result["source_release_id"]


def invoke(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["retentionops", *map(str, args)])
    cli.main()


def inventory(root):
    return {p: sha256_file(p) if p.is_file() else None for p in root.rglob("*")}


def test_activity_match_does_not_clear_a_lost_payment_or_renewal(tmp_path, capsys, monkeypatch):
    rows = sample()
    original = write(tmp_path / "original.jsonl", rows)
    proof = events.producer_receipt(original, "feed", DEFAULT_AS_OF, DEFAULT_AS_OF, by_cutoff=True)
    partial = tmp_path / "activity.json"
    partial.write_text(json.dumps(proof))
    key = intake(tmp_path, [r for r in rows if r["event_id"] not in ("SYN-pay-1", "SYN-ren")])
    assert (
        events.check_activity_delivery(tmp_path, key, DEFAULT_AS_OF, partial)["delivery"]
        == "matched"
    )
    invoke(
        monkeypatch,
        "source-receipt",
        "--input",
        original,
        "--source-id",
        "feed",
        "--complete-through",
        DEFAULT_AS_OF,
    )
    full = tmp_path / "source.json"
    full.write_text(capsys.readouterr().out)
    assert full.stat().st_size <= 4096
    assert json.loads(full.read_text())["activity"] == proof
    before = inventory(tmp_path)
    with pytest.raises(SystemExit) as failed:
        invoke(
            monkeypatch,
            "check-source",
            "--root",
            tmp_path,
            "--source-release",
            key,
            "--source-receipt",
            full,
        )
    assert failed.value.code == 1
    result = capsys.readouterr()
    assert not result.out and "payment_failed: 3 producer vs 2 received" in result.err
    assert "renewal: 1 producer vs 0 received" in result.err and "SYN-" not in result.err
    assert inventory(tmp_path) == before


def proof(root, rows):
    original = write(root / "producer.jsonl", rows)
    receipt = events.producer_receipt(
        original, "feed", DEFAULT_AS_OF, DEFAULT_AS_OF, full_source=True
    )
    path = root / "proof.json"
    path.write_text(json.dumps(receipt, indent=2))
    assert path.stat().st_size <= 4096
    assert "SYN-" not in path.read_text()
    return path


def test_normalized_interleaving_preserves_every_revision_and_the_cutoff_view(
    tmp_path, monkeypatch, capsys
):
    first = sample()
    second = [dict(r, customer_id="SYN-00002", event_id=r["event_id"] + "-2") for r in first]
    path = proof(tmp_path, first + second)
    # Same typed data, explicit defaults, non-contiguous histories and reversed revisions.
    copy = [
        dict(
            row,
            deleted=row.get("deleted", False),
            revision=row.get("revision", 1),
            source_type="SYNTHETIC",
        )
        for pair in zip(reversed(second), reversed(first), strict=True)
        for row in pair
    ]
    copy[-1]["monthly_fee"] = 99.0
    key = intake(tmp_path, copy)
    before = inventory(tmp_path)
    invoke(
        monkeypatch,
        "check-source",
        "--root",
        tmp_path,
        "--source-release",
        key,
        "--source-receipt",
        path,
    )
    checked = json.loads(capsys.readouterr().out)
    receipt = json.loads(path.read_text())
    assert checked["receipt_sha256"] == canonical_hash(receipt)
    assert checked["activity_receipt_sha256"] == canonical_hash(receipt["activity"])
    assert checked["checked_rows"] == 2 and checked["delivery"] == "matched"
    assert [c["active_days"] for c in checked["cutoffs"]] == [0, 0, 0, 2]
    assert [(r["feed"], r["revisions"], r["logical_events"]) for r in checked["feeds"]] == [
        ("subscription", 2, 2),
        ("activity", 4, 4),
        ("payment_failed", 6, 4),
        ("renewal", 2, 2),
        ("cancellation", 2, 2),
    ]
    assert "SYN-" not in json.dumps(checked) and "churn" not in json.dumps(checked)
    assert inventory(tmp_path) == before
    snapshots, manifest = events.prepare_features_from_release(
        tmp_path, key, DEFAULT_AS_OF, source_receipt=path
    )
    assert manifest["source_delivery"]["feeds"] == checked["feeds"]
    # The tombstone is in scope for delivery but not known at the September cutoff.
    assert [(r.active_days_30d, r.payment_failures_90d, r.churn_30d) for r in snapshots] == [
        (1, 2, 0)
    ] * 2


@pytest.mark.parametrize(
    "position,change,reason",
    [
        (0, {"monthly_fee": 199}, "payload"),
        (0, {"auto_renew": 0}, "payload"),
        (0, {"started_at": "2026-09-01"}, "payload"),
        (0, None, "volume"),
        (1, None, "volume"),
        (1, {"event_id": "SYN-replaced"}, "keys"),
        (1, {"occurred_at": "2026-09-20"}, "payload"),
        (3, {"customer_id": "SYN-00002"}, "keys"),
        (3, {"available_at": "2026-10-01"}, "payload"),
        (4, {"occurred_at": "2026-09-10"}, "payload"),
        (5, {"deleted": False}, "payload"),
        (5, None, "volume"),
        (6, {"expiry_date": "2026-08-31"}, "payload"),
        (6, {"deleted": True}, "payload"),
        (7, None, "volume"),
        (7, {"event_id": "SYN-c2"}, "keys"),
    ],
)
def test_valid_intake_can_still_differ_from_the_original_export(tmp_path, position, change, reason):
    rows = sample()
    path = proof(tmp_path, rows)
    feed = rows[position]["kind"]
    if change:
        rows[position].update(change)
    else:
        rows.pop(position)
    key = intake(tmp_path, rows)
    with pytest.raises(SourceDeliveryMismatch) as failure:
        events.check_source_delivery(tmp_path, key, DEFAULT_AS_OF, path)
    detail = failure.value.diagnostic
    assert detail.source_release_id == key and detail.receipt_sha256 == canonical_hash(
        json.loads(path.read_text())
    )
    assert [(d.feed, d.reason) for d in detail.differences] == [(feed, reason)]
    window_changed = position == 0 and (not change or "started_at" in change)
    day_changed = position == 1 and change and "occurred_at" in change
    assert [c.cutoff for c in detail.cutoffs] == (
        ["2026-09-30"] if window_changed or day_changed else []
    )
    assert "SYN-" not in str(failure.value) and "SYN-" not in detail.model_dump_json()
    assert not (tmp_path / "data/features").exists()


@pytest.mark.parametrize(
    "fault",
    [
        "scope",
        "schema",
        "event_schema",
        "extra",
        "order",
        "missing",
        "nested",
        "boolean",
        "unchanged_keys",
        "digest",
        "impossible",
        "stale",
        "empty",
        "no_plans",
        "no_days",
        "partial",
    ],
)
def test_invalid_proof_does_not_blame_a_feed(tmp_path, fault):
    rows = sample()
    path = proof(tmp_path, rows)
    key = intake(tmp_path, rows[:-2])
    receipt = json.loads(path.read_text())
    feeds = receipt["feeds"]
    if fault == "scope":
        activity = receipt["activity"]
        activity["source_id"] = "different"
        del activity["content_sha256"]
        activity["content_sha256"] = canonical_hash(activity)
    elif fault in ("schema", "event_schema", "extra"):
        receipt[fault] = "unknown"
    elif fault == "order":
        feeds.reverse()
    elif fault == "missing":
        feeds.pop()
    elif fault == "nested":
        receipt["activity"]["cutoffs"][0]["eligible"] = 5
    elif fault == "boolean":
        feeds[0]["logical_events"] = True
    elif fault == "unchanged_keys":
        feeds[2].update(revisions=4, content_sha256="a" * 64)
    elif fault == "digest":
        feeds[-1]["keys_sha256"] = 123
    elif fault == "impossible":
        feeds[-1]["logical_events"] = 2
    elif fault == "stale":
        feeds[-1]["revisions"] = 7
    elif fault == "empty":
        feeds[-1].update(revisions=0, logical_events=0)
    elif fault in ("no_plans", "no_days"):
        # A correctly hashed empty feed cannot explain a nonempty activity window.
        row = feeds[0 if fault == "no_plans" else 1]
        empty = canonical_hash({"feed": row["feed"], "groups": []})
        row.update(revisions=0, logical_events=0, keys_sha256=empty, content_sha256=empty)
    if fault != "stale":
        del receipt["content_sha256"]
        receipt["content_sha256"] = canonical_hash(receipt)
    if fault == "partial":
        receipt = receipt["activity"]
    path.write_text(json.dumps(receipt))
    with pytest.raises(SourceDeliveryMismatch) as error:
        events.check_source_delivery(tmp_path, key, DEFAULT_AS_OF, path)
    assert error.value.diagnostic is None


@pytest.mark.parametrize(
    "raw", [b'{"n":1,"\\u006e":1}', b" " * 4097, b"\xff", b"[]", b"[" * 1500 + b"]" * 1500]
)
def test_bad_envelope_is_rejected_before_opening_the_release(tmp_path, raw):
    path = tmp_path / "bad.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="producer source receipt"):
        events.check_source_delivery(tmp_path, "missing", DEFAULT_AS_OF, path)


def test_cli_never_silently_downgrades_requested_coverage(tmp_path, monkeypatch, capsys):
    for flags in [
        ("source-receipt",),
        ("source-receipt", "--by-cutoff"),
        ("check-source",),
        ("check-source", "--source-release", "missing"),
        ("check-source", "--activity-receipt", "a"),
        ("check-activity", "--source-receipt", "s"),
        ("events", "--source-receipt", "s"),
        ("run-events", "--source-release", "r", "--activity-receipt", "a", "--source-receipt", "s"),
    ]:
        with pytest.raises(SystemExit) as error:
            invoke(monkeypatch, *flags, "--root", tmp_path)
        assert error.value.code == 2
    assert not capsys.readouterr().out and not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="one receipt"):
        events.prepare_features_from_release(
            tmp_path, "r", DEFAULT_AS_OF, source_receipt=tmp_path, activity_receipt=tmp_path
        )
    with pytest.raises(ValueError, match="requires a producer"):
        events.check_source_delivery(tmp_path, "r", DEFAULT_AS_OF, None)


def generated(root):
    path = root / "fixture.jsonl"
    events.generate_events(path, 50, 98)
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_read_only_check_is_not_an_authorization_and_failing_replay_cannot_replace_scores(
    tmp_path, monkeypatch
):
    rows = generated(tmp_path)
    receipt = proof(tmp_path, rows)
    key = intake(tmp_path, rows)
    client = TestClient(create_app(tmp_path))
    checked = events.check_source_delivery(tmp_path, key, DEFAULT_AS_OF, receipt)
    prior = pipeline.run_event_source_pipeline(tmp_path, key, seed=98)
    assert (
        "source_delivery" not in prior["source"]
        and prior["source"]["activity"]["delivery"] == "not_checked"
    )
    first = pipeline.run_event_source_pipeline(tmp_path, key, seed=98, source_receipt=receipt)
    assert first == pipeline.run_event_source_pipeline(
        tmp_path, key, seed=98, source_receipt=receipt
    )
    assert (
        first["model_version"] != prior["model_version"]
        and first["identity"]["publication_sha256"] == prior["identity"]["publication_sha256"]
    )
    before = client.get("/api/v1/workspace").json()
    matched = before["status"]["source_delivery"]
    assert matched == {k: checked[k] for k in matched} == first["source"]["source_delivery"]
    assert matched["feeds"][-1] == {"feed": "cancellation", "logical_events": 0, "revisions": 0}
    rows.remove(next(r for r in rows if r["kind"] == "renewal"))
    next(r for r in rows if r["kind"] == "subscription")["monthly_fee"] = 777
    damaged = intake(tmp_path, rows)
    before_files = inventory(tmp_path / "data")
    monkeypatch.setattr(pipeline, "fit_and_publish", lambda *a, **kw: pytest.fail("must not fit"))
    with pytest.raises(SourceDeliveryMismatch) as failed:
        pipeline.run_event_source_pipeline(tmp_path, damaged, source_receipt=receipt)
    assert inventory(tmp_path / "data") == before_files
    diagnostic = failed.value.diagnostic.model_dump()
    assert [d["reason"] for d in diagnostic["differences"]] == ["payload", "volume"]
    for route in ["jobs", "system-status", "model-status"]:
        data = client.get(f"/api/v1/{route}").json()
        run = data["items" if route == "jobs" else "runs"][0]
        assert run["state"] == "failed" and run["source_failure"] == diagnostic
        assert run["activity_failure"] is None and run["model_version"] is None
    assert client.get("/ready").json()["model_version"] == first["model_version"]
    after = client.get("/api/v1/workspace").json()
    assert after["status"]["runs"].pop(0)["source_failure"] == diagnostic and after == before
    restore_release(tmp_path, prior["model_version"], first["model_version"])
    assert client.get("/api/v1/model-status").json()["source_delivery"] is None
    restore_release(tmp_path, first["model_version"], prior["model_version"])
    status = client.get("/api/v1/model-status").json()
    assert (
        status["source_delivery"] == matched and status["runs"][2]["source_failure"] == diagnostic
    )
    # Mutating the receipt after a successful check must fail even for the pristine source.
    receipt.write_text("{}")
    with pytest.raises(SourceDeliveryMismatch):
        pipeline.run_event_source_pipeline(tmp_path, key, source_receipt=receipt)
    assert client.get("/api/v1/jobs").json()["items"][0]["source_failure"] is None


def test_misbound_or_corrupt_diagnostics_cannot_hide_jobs_or_invalidate_the_release(publication):
    root, active = publication
    rows = sample()
    path = proof(root, rows)
    key = intake(root, rows[:-1])
    db = root / "artifacts/serving.sqlite"
    client = TestClient(create_app(root))

    def fail():
        with pytest.raises(SourceDeliveryMismatch):
            pipeline.run_event_source_pipeline(root, key, source_receipt=path)
        return client.get("/api/v1/jobs").json()["items"][0]

    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TRIGGER abort_details AFTER INSERT ON source_failures BEGIN SELECT RAISE(ROLLBACK, 'busy'); END"
        )
    attempt = fail()
    assert attempt["state"] == "failed" and attempt["source_failure"] is None
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TRIGGER abort_details")
    attempt = fail()
    run_id = attempt["run_id"]
    detail = attempt["source_failure"]
    assert detail["differences"][0]["feed"] == "cancellation"
    bad = deepcopy(detail)
    bad["differences"][0]["reason"] = "keys"
    for raw, owner in [
        (json.dumps(detail), "other"),
        (json.dumps(bad), run_id),
        (" " * 4097 + json.dumps(detail), run_id),
        (json.dumps(dict(detail, customer_id="SYN-00001")), run_id),
    ]:
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE source_failures SET diagnostic=?, diagnostic_sha256=?",
                (raw, diagnostic_hash(owner, raw)),
            )
        latest = client.get("/api/v1/jobs").json()["items"][0]
        assert latest["source_failure"] is None and latest["state"] == "failed"
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TABLE source_failures")
    before = sha256_file(db)
    assert client.get("/api/v1/workspace").json()["status"]["runs"][0]["source_failure"] is None
    assert client.get("/ready").json()["model_version"] == active["model_version"]
    assert sha256_file(db) == before


def test_activation_and_read_verify_matched_source_evidence(publication):
    root, prior = publication
    rows = generated(root)
    receipt = proof(root, rows)
    key = intake(root, rows)
    records, source = events.prepare_features_from_release(
        root, key, DEFAULT_AS_OF, source_receipt=receipt
    )
    client = TestClient(create_app(root))
    for field in ("revisions", "logical_events", "order", "cutoffs", "receipt", "legacy"):
        invalid = deepcopy(source)
        evidence = invalid["source_delivery"]
        if field == "order":
            evidence["feeds"].reverse()
        elif field == "cutoffs":
            del invalid["activity"]["cutoffs"]
        elif field == "receipt":
            evidence["activity_receipt_sha256"] = "0" * 64
        elif field == "legacy":
            del invalid["activity"]
        else:
            evidence["feeds"][1][field] += 1 if field == "revisions" else -1
        with pytest.raises(ValueError, match="ource (delivery|feeds)"):
            pipeline.fit_and_publish(root, records, invalid, 98, DEFAULT_AS_OF)
        assert client.get("/ready").json()["model_version"] == prior["model_version"]
    active = pipeline.run_event_source_pipeline(root, key, seed=98, source_receipt=receipt)
    active["source"]["source_delivery"]["receipt_sha256"] = "0" * 64
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute(
            "UPDATE releases SET manifest=? WHERE model_version=?",
            (json.dumps(active), active["model_version"]),
        )
    assert client.get("/ready").status_code == 503
    assert client.get("/api/v1/workspace").status_code == 503
    assert client.get("/api/v1/jobs").status_code == 200


def test_source_checksum_wins_over_diagnostic_and_other_freezes_cannot_be_compared(tmp_path):
    rows = sample()
    path = proof(tmp_path, rows)
    key = intake(tmp_path, rows)
    with pytest.raises(SourceDeliveryMismatch) as error:
        events.check_source_delivery(tmp_path, key, date(2026, 11, 2), path)
    assert error.value.diagnostic is None
    source = tmp_path / "data/events" / key / "events.jsonl"
    source.write_bytes(source.read_bytes().replace(b"SYN-pay-1", b"SYN-pay-9"))
    with pytest.raises(ValueError, match="checksum|Corrupt"):
        events.check_source_delivery(tmp_path, key, DEFAULT_AS_OF, path)
