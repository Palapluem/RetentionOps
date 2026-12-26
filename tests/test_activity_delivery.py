"""Delivery receipts, event-time boundaries, profile lineage and the offline trial."""

import json
import sys
from datetime import timedelta

import numpy as np
import polars as pl
import pytest
from fastapi.testclient import TestClient

from retentionops import cli, pipeline
from retentionops.activity import SCHEMA, ActivityDeliveryMismatch, summary
from retentionops.api import create_app
from retentionops.data import CUTOFFS, DEFAULT_AS_OF, FEATURES, canonical_hash, sha256_file
from retentionops.events import (
    Event,
    build_features,
    generate_events,
    ingest_event_source,
    producer_receipt,
    read_event_jsonl,
)
from scripts import stress_activity as study

END = CUTOFFS[-1]


def day(age):
    return END - timedelta(days=age)


def activity(name, age, **extra):
    return Event(
        event_id=f"SYN-{name}",
        customer_id="SYN-00001",
        kind="activity",
        occurred_at=day(age),
        available_at=extra.pop("available_at", day(age)),
        **extra,
    )


def profile(events, exposure=120):
    plan = Event(
        event_id="SYN-plan",
        customer_id="SYN-00001",
        kind="subscription",
        occurred_at=day(1),
        available_at=day(1),
        started_at=day(exposure),
        expiry_date=END,
        monthly_fee=149,
        auto_renew=1,
    )
    profiles = []
    rows, _ = build_features(
        [plan, *events], DEFAULT_AS_OF, DEFAULT_AS_OF, (END,), profiles=profiles
    )
    return rows[0], profiles[0]


def test_profile_uses_known_revisions_distinct_days_and_disjoint_trend():
    events = [activity(str(i), i) for i in (0, 2, 7, 8, 30, 31, 90, 91)]
    events.extend(
        [
            activity("dup", 2),
            activity("late", 1, available_at=day(-1)),
            activity("7", 7, revision=2, available_at=day(-1), deleted=True),
            activity("moved", 4),
            activity("moved", 91, revision=2, available_at=END),
            activity("gone", 1),
            activity("gone", 1, revision=2, available_at=END, deleted=True),
        ]
    )
    row, p = profile(events[::-1])
    assert p == profile(events)[1] and p.active_30d == row.active_days_30d
    assert (p.active_7d, p.active_30d, p.active_90d) == (2, 4, 6)
    assert p.inactive_days == 1 and p.exposed_days == 90
    assert p.latest_available == END and p.revised_inputs == 2
    assert p.recent_change == pytest.approx(2 / 7 - 2 / 23)
    x, _ = study.design([row], {(p.customer_id, END): p}, study.MULTI)
    np.testing.assert_allclose(x, [[2 / 7, 4 / 30, 6 / 90, 2 / 7 - 2 / 23, 1, 0, 4, 149, 1]])
    assert x.shape[1] == 9 and len(FEATURES) == 5


def test_short_exposure_censored_inactivity_and_report_denominator():
    row, short = profile([activity("early", 6), activity("first", 5)], exposure=5)
    assert short.share_7d == short.share_30d == short.share_90d == 0.2
    assert short.recent_change is None and short.inactive_days == 4
    with pytest.raises(ValueError, match="exposure"):
        study.design([row], {(short.customer_id, END): short}, study.MULTI)
    silent = profile([], exposure=35)[1]
    decline = profile([activity(str(i), i) for i in range(8, 31)])[1]
    assert silent.inactive_days == 35 and decline.recent_change == -1
    result = summary([short, silent, decline], {}, None)
    assert (
        result["scored"],
        result["comparable"],
        result["silent_30d"],
        result["sharp_decline"],
    ) == (3, 2, 1, 1)


def test_check_activity_requires_both_inputs_and_never_publishes(tmp_path, monkeypatch, capsys):
    source = tmp_path / "export.jsonl"
    root = tmp_path / "consumer"
    generate_events(source, 50, 98)
    receipt = tmp_path / "receipt.json"
    original = producer_receipt(source, "delivery", DEFAULT_AS_OF, DEFAULT_AS_OF)
    receipt.write_text(json.dumps(original))
    release = ingest_event_source(source, root, "delivery", DEFAULT_AS_OF)["source_release_id"]
    base = ["retentionops", "check-activity", "--root", str(root)]
    target = ["--source-release", release]
    proof = ["--activity-receipt", str(receipt)]
    monkeypatch.setattr(pipeline, "train_selected", lambda *_: pytest.fail("Read-only check"))

    def inventory():
        return {
            p.relative_to(root): sha256_file(p) if p.is_file() else None for p in root.rglob("*")
        }

    before = inventory()
    for partial in (target, proof):
        monkeypatch.setattr(sys, "argv", base + partial)
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == 2
        assert "requires --source-release and --activity-receipt" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", base + target + proof)
    cli.main()
    output = capsys.readouterr().out
    assert "SYN-" not in output
    report = json.loads(output)
    assert report["delivery"] == "matched" and report["source_release_id"] == release
    assert report["receipt_sha256"] == canonical_hash(original)
    assert report["checked_rows"] == original["rows"] == 200
    assert report["freeze"] == report["complete_through"] == str(DEFAULT_AS_OF)
    assert inventory() == before

    for invalid, message in [
        (None, "producer activity receipt"),
        ('{"rows":1,"rows":1}', "Invalid producer activity receipt"),
        (" " * 4097, "4096 bytes"),
        (json.dumps({**original, "rows": 199}), "Activity receipt mismatch"),
    ]:
        if invalid is None:
            receipt.unlink()
        else:
            receipt.write_text(invalid)
        with pytest.raises(SystemExit) as error:
            cli.main()
        captured = capsys.readouterr()
        assert error.value.code == 1 and not captured.out
        assert message in captured.err and "SYN-" not in captured.err
        assert inventory() == before
    receipt.write_text(json.dumps(original))
    events = root / "data/events" / release / "events.jsonl"
    events.write_bytes(events.read_bytes() + b"\n")
    damaged = inventory()
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1 and "checksum" in capsys.readouterr().err
    assert inventory() == damaged


def test_receipt_survives_regrouping_but_rejects_equal_count_day_swap_before_fit(
    tmp_path, monkeypatch, capsys
):
    original = tmp_path / "original.jsonl"
    generate_events(original, 50, 98)
    before = read_event_jsonl(original)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retentionops",
            "activity-receipt",
            "--input",
            str(original),
            "--source-id",
            "delivery",
            "--complete-through",
            str(DEFAULT_AS_OF),
            "--root",
            str(tmp_path),
        ],
    )
    cli.main()
    text = capsys.readouterr().out
    assert "SYN-" not in text and not (tmp_path / "artifacts").exists()
    expected = tmp_path / "receipt.json"
    expected.write_text(text)

    def intake(events):
        export = tmp_path / "delivered.jsonl"
        export.write_text("".join(e.model_dump_json() + "\n" for e in events))
        return ingest_event_source(export, tmp_path, "delivery", DEFAULT_AS_OF)["source_release_id"]

    key = intake([*before[1:], before[0]])
    first = pipeline.run_event_source_pipeline(tmp_path, key, activity_receipt=expected)
    assert first == pipeline.run_event_source_pipeline(tmp_path, key, activity_receipt=expected)
    src = first["source"]
    parquet = tmp_path / "data/features" / src["feature_release_id"] / "activity.parquet"
    assert sha256_file(parquet) == src["activity_parquet_sha256"]
    frame = pl.read_parquet(parquet)
    assert frame.height == frame.unique(["customer_id", "as_of_date"]).height == 200
    assert not {"churn_30d", "label_available_at", "day_mask"} & set(frame.columns)
    client = TestClient(create_app(tmp_path))
    signal = client.get("/api/v1/model-status").json()["activity"]
    assert signal["delivery"] == "matched" and signal["schema_version"] == SCHEMA
    assert signal["comparable"] == 50 and signal["receipt_sha256"]
    # Change a day, preserving the count, eligibility, release watermark and 30-day total.
    days = {
        e.occurred_at: e for e in before if e.kind == "activity" and e.customer_id == "SYN-00000"
    }
    old = next(days[day(i)] for i in range(1, 31) if day(i) in days)
    new = next(day(i) for i in range(1, 31) if day(i) not in days)
    changed = old.model_copy(update={"occurred_at": new, "available_at": new})
    swapped = intake([changed if e is old else e for e in before])
    missing = intake([e for e in before if e is not old])
    monkeypatch.setattr(pipeline, "train_selected", lambda *_: pytest.fail("Must stop before fit"))
    for bad in (swapped, missing):
        db = tmp_path / "artifacts/serving.sqlite"
        before_check = sha256_file(db)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "retentionops",
                "check-activity",
                "--root",
                str(tmp_path),
                "--source-release",
                bad,
                "--activity-receipt",
                str(expected),
            ],
        )
        with pytest.raises(SystemExit) as error:
            cli.main()
        captured = capsys.readouterr()
        assert error.value.code == 1 and not captured.out
        assert "Activity receipt mismatch" in captured.err
        assert sha256_file(db) == before_check
        with pytest.raises(ActivityDeliveryMismatch):
            pipeline.run_event_source_pipeline(tmp_path, bad, activity_receipt=expected)
    status = client.get("/api/v1/system-status").json()
    assert status["active_release"]["model_version"] == first["model_version"]
    assert status["runs"][0]["error_type"] == "ActivityDeliveryMismatch"
    expected.write_text('{"rows":200,"rows":200}')
    with pytest.raises(ValueError, match="manifest"):
        pipeline.run_event_source_pipeline(tmp_path, key, activity_receipt=expected)
    parquet.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="immutable feature"):
        pipeline.run_event_source_pipeline(tmp_path, key)


def test_receipt_is_bound_to_scope_not_labels_and_missing_is_not_matched(tmp_path):
    source = tmp_path / "producer.jsonl"
    generate_events(source, 50)
    expected = producer_receipt(source, "delivery", DEFAULT_AS_OF, DEFAULT_AS_OF)
    events = read_event_jsonl(source)
    source.write_text("".join(e.model_dump_json() + "\n" for e in events if e.kind != "renewal"))
    assert producer_receipt(source, "delivery", DEFAULT_AS_OF, DEFAULT_AS_OF) == expected
    for key, value in [("rows", True), ("source_id", "wrong"), ("freeze", "2026-10-31")]:
        with pytest.raises(ActivityDeliveryMismatch):
            summary([], expected, {**expected, key: value})
    manifest = pipeline.run_event_pipeline(tmp_path, customers=50)
    assert manifest["source"]["activity"]["delivery"] == "not_checked"
    pipeline.run_pipeline(tmp_path, customers=100)
    assert TestClient(create_app(tmp_path)).get("/api/v1/model-status").json()["activity"] is None


def test_multi_window_panel_is_separate_and_outcomes_cannot_enter_features():
    assert study.MULTI_SEEDS == range(61000, 61020)
    run = study.run(full=False, multi_window=True)
    assert run["meets_review_gate"] is None and run["feature"] == SCHEMA
    cases = run["trials"][0]["scenarios"]
    outage, shock = [
        cases[name]["results"][study.MULTI] for name in ("telemetry_loss", "disengagement")
    ]
    assert outage["score_sha256"] == shock["score_sha256"] and outage["gap"] != shock["gap"]
