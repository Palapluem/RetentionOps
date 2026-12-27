"""Distribution shifts are review signals, not proof of a delivery failure or a new model."""

import json
import sqlite3
import sys
from copy import deepcopy
from datetime import timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from retentionops import cli, events, pipeline
from retentionops.api import create_app
from retentionops.data import (
    CUTOFFS,
    DEFAULT_AS_OF,
    FEATURES,
    Snapshot,
    canonical_hash,
    sha256_file,
)
from retentionops.drift import EDGES, InputInspection, InputMonitor, policy
from retentionops.recovery import list_releases, restore_release
from retentionops.source_delivery import SourceDeliveryMismatch


def cohort(day, size, **overrides):
    return [
        Snapshot(
            customer_id=f"SYN-{i:05}",
            as_of_date=day,
            feature_max_event_at=day - timedelta(days=1),
            source_max_available_at=day,
            label_available_at=day + timedelta(days=30),
            source_type="SYNTHETIC",
            churn_30d=i % 2,
            **(
                {
                    "active_days_30d": 15,
                    "payment_failures_90d": 0,
                    "tenure_months": 6,
                    "auto_renew": 0,
                    "monthly_fee": 149.0,
                }
                | overrides
            ),
        )
        for i in range(size)
    ]


def report(rows):
    monitor = InputMonitor()
    for row in rows:
        monitor.add(row)
    return monitor.report().model_dump()


def test_observation_weighted_reference_does_not_learn_from_later_rows_or_labels():
    june, july, aug, sep = CUTOFFS
    base = cohort(june, 100) + cohort(july, 200, auto_renew=1)
    rows = base + cohort(aug, 150) + cohort(sep, 150, auto_renew=1)
    drift = report(rows)
    validation, test = drift["comparisons"]
    assert [m["rows"] for m in drift["reference"]] == [100, 200]
    assert test["features"][-1]["reference_counts"] == [100, 200]
    assert validation["features"][-1]["distance"] == 2 / 3
    assert test["features"][-1]["distance"] == 1 / 3
    assert test["volume_change"] == 0 and not test["volume_review"]
    assert report(base + cohort(aug, 400, monthly_fee=900) + rows[-150:])["comparisons"][1] == test
    assert report(rows[:-150] + cohort(sep, 103, active_days_30d=0))["comparisons"][0] == validation
    changed = [
        r.model_copy(
            update={
                "customer_id": f"SYN-{i + 20000}",
                "churn_30d": 1 - r.churn_30d,
                "label_available_at": DEFAULT_AS_OF,
            }
        )
        for i, r in enumerate(reversed(rows))
    ]
    assert report(changed) == drift
    assert not any(
        key in json.dumps(drift) for key in ("SYN-", "churn", "label", "customer", "risk")
    )


@pytest.mark.parametrize(
    "size,review",
    [
        (0, True),
        (79, True),
        (80, True),
        (81, False),
        (99, False),
        (100, False),
        (119, False),
        (120, True),
        (121, True),
    ],
)
def test_volume_threshold_checks_the_smaller_cohort_even_when_features_are_withheld(size, review):
    rows = cohort(CUTOFFS[0], 100) + cohort(CUTOFFS[1], 100) + cohort(CUTOFFS[2], size)
    point = report(rows)["comparisons"][0]
    assert point["volume_change"] == (size - 100) / 100 and point["volume_review"] is review
    assert len(point["features"]) == (5 if size >= 100 else 0)


@pytest.mark.parametrize("sizes", [(0, 0), (99, 150), (150, 99), (0, 300)])
def test_each_training_month_requires_support(sizes):
    rows = cohort(CUTOFFS[0], sizes[0]) + cohort(CUTOFFS[1], sizes[1]) + cohort(CUTOFFS[2], 500)
    for point in report(rows)["comparisons"]:
        assert point["volume_change"] is None and point["volume_review"] is None
        assert point["features"] == []


@pytest.mark.parametrize("count", [0, 19, 20, 21, 100])
def test_distance_threshold_is_inclusive_and_independent_of_volume(count):
    rows = cohort(CUTOFFS[0], 100) + cohort(CUTOFFS[1], 100) + cohort(CUTOFFS[2], 100)
    for row in rows[200 : 200 + count]:
        row.active_days_30d = 0
    month = report(rows)["comparisons"][0]
    feature = month["features"][0]
    assert feature["distance"] == count / 100 and feature["review"] is (count >= 20)
    assert not month["volume_review"] and not any(f["review"] for f in month["features"][1:])


def test_every_fixed_boundary_starts_a_new_bin():
    values = {
        "active_days_30d": [0, 1, 7, 8, 14, 15, 21, 22, 30],
        "payment_failures_90d": [0, 1, 2, 3, 4, 5, 201],
        "tenure_months": [1, 3, 6, 12, 24, 48, 1200],
        "monthly_fee": [
            0.01,
            99.99,
            100,
            149.99,
            150,
            199.99,
            200,
            249.99,
            250,
            299.99,
            300,
            10000,
        ],
        "auto_renew": [0, 1],
    }
    assert tuple(EDGES) == FEATURES == tuple(values)
    expected = [[1, 2, 2, 2, 2], [1, 1, 1, 2, 2], [1, 1, 1, 1, 1, 2], [2, 2, 2, 2, 2, 2], [1, 1]]
    rows = cohort(CUTOFFS[0], 100) + cohort(CUTOFFS[1], 100)
    current = cohort(CUTOFFS[3], 252)
    for i, row in enumerate(current):
        for name, sample in values.items():
            setattr(row, name, sample[i % len(sample)])
    features = report(rows + current)["comparisons"][1]["features"]
    for f, counts in zip(features, expected, strict=True):
        assert f["observed_counts"] == [c * (252 // sum(counts)) for c in counts]
        distance = (
            sum(
                abs(Fraction(a, 200) - Fraction(b, 252))
                for a, b in zip(f["reference_counts"], f["observed_counts"], strict=True)
            )
            / 2
        )
        assert f["distance"] == float(distance) and f["review"] is (distance >= Fraction(1, 5))


def transfer(root, customers=150):
    original = root / "original.jsonl"
    events.generate_events(original, customers)
    # Before transfer, lose all final-month activity and change the fee of the September plans.
    rows = [json.loads(line) for line in original.read_text().splitlines()]
    rows = [r for r in rows if r["kind"] != "activity" or r["occurred_at"] < "2026-08-31"]
    for row in rows:
        if row["kind"] == "subscription" and row["expiry_date"] == "2026-09-30":
            row["monthly_fee"] = 500.0
    original.write_text("".join(json.dumps(r) + "\n" for r in rows))
    proof = root / "producer.json"
    proof.write_text(
        json.dumps(
            events.producer_receipt(
                original, "demo", DEFAULT_AS_OF, DEFAULT_AS_OF, full_source=True
            )
        )
    )
    copy = root / "received.jsonl"
    copy.write_bytes(original.read_bytes())
    key = events.ingest_event_source(copy, root, "demo", DEFAULT_AS_OF)["source_release_id"]
    return key, proof


def inventory(root):
    return {p: sha256_file(p) if p.is_file() else None for p in root.rglob("*")}


def test_inspect_is_read_only_and_replay_rechecks_receipt_and_provenance(
    tmp_path, monkeypatch, capsys
):
    key, proof = transfer(tmp_path)
    command = ["retentionops", "inspect-inputs", "--root", str(tmp_path), "--source-release", key]
    before = inventory(tmp_path)
    for args in [command[:-2], command + ["--activity-receipt", str(proof)]]:
        monkeypatch.setattr(sys, "argv", args)
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == 2
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", command)
    cli.main()
    unchecked = json.loads(capsys.readouterr().out)
    assert unchecked["delivery"] == "not_checked" and unchecked["receipt_sha256"] is None
    monkeypatch.setattr(sys, "argv", command + ["--source-receipt", str(proof)])
    cli.main()
    inspection = json.loads(capsys.readouterr().out)
    assert InputInspection.model_validate(inspection).model_dump() == inspection
    assert inspection["receipt_sha256"] == canonical_hash(json.loads(proof.read_text()))
    assert (
        inspection["delivery"] == "matched"
        and inspection["input_drift"] == unchecked["input_drift"]
    )
    assert inventory(tmp_path) == before and not (tmp_path / "artifacts").exists()
    assert "input_drift" not in events.check_source_delivery(tmp_path, key, DEFAULT_AS_OF, proof)
    proof.write_text("{}")
    before = inventory(tmp_path)
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1 and not capsys.readouterr().out and inventory(tmp_path) == before
    with pytest.raises(SourceDeliveryMismatch):
        pipeline.run_event_source_pipeline(tmp_path, key, source_receipt=proof)
    assert not (tmp_path / "data/features").exists()


def test_matched_transport_does_not_clear_upstream_loss_or_change_model_policy(tmp_path):
    key, proof = transfer(tmp_path)
    preview = events.inspect_inputs(tmp_path, key, DEFAULT_AS_OF, source_receipt=proof)
    result = pipeline.run_event_source_pipeline(tmp_path, key, source_receipt=proof)
    assert (
        result["features"] == list(FEATURES) and "input_drift" not in result["identity"]["config"]
    )
    drift = result["source"]["input_drift"]
    assert preview["input_drift"] == drift
    aug, sep = drift["comparisons"]
    assert [r["rows"] for r in (aug, sep)] == [150, 150]
    assert not aug["features"][0]["review"]
    assert sep["features"][0]["observed_counts"] == [150, 0, 0, 0, 0]
    assert sep["features"][0]["review"] and sep["features"][3]["distance"] == 1
    assert not sep["volume_review"]
    client = TestClient(create_app(tmp_path))
    old = result["model_version"]
    state = client.get("/api/v1/system-status").json()
    assert state["publication_state"] == "ready" and state["active_release"]["input_drift"] == drift
    assert state["active_release"]["source_delivery"]["delivery"] == "matched"
    previous = client.get("/api/v1/workspace").json()
    assert previous["status"]["input_drift"] == drift
    assert "input_drift" not in state["quality_summary"]
    snapshot = pipeline.run_pipeline(tmp_path, 100, seed=2)
    assert client.get("/api/v1/model-status").json()["input_drift"] is None
    restore_release(tmp_path, old, snapshot["model_version"])
    after = client.get("/api/v1/workspace").json()
    assert after["status"]["input_drift"] == drift and previous["risk"] == after["risk"]


def test_recompute_from_persisted_rows_before_activation_and_block_corrupt_reads(publication):
    root, prior = publication
    key, proof = transfer(root, 100)
    rows, source = events.prepare_features_from_release(
        root, key, DEFAULT_AS_OF, source_receipt=proof
    )
    client = TestClient(create_app(root))
    for fault in (
        "missing",
        "policy",
        "false_flag",
        "redistribute",
        "reorder",
        "wrong_type",
        "source_schema",
    ):
        changed = deepcopy(source)
        drift = changed["input_drift"]
        feature = drift["comparisons"][1]["features"][0]
        if fault == "missing":
            del changed["input_drift"]
        if fault == "policy":
            drift["review_percent"] = 90
        if fault == "false_flag":
            feature["review"] = False
        if fault == "redistribute":
            feature["observed_counts"] = [99, 1, 0, 0, 0]
        if fault == "reorder":
            drift["comparisons"].reverse()
        if fault == "wrong_type":
            feature["review"] = 1
        if fault == "source_schema":
            del changed["source_delivery"]
            changed["events"]["schema_version"] = "snapshot-only"
        # The new identity includes the changed source hash. A digest alone would pass.
        with pytest.raises(ValueError, match="[Ii]nput drift"):
            pipeline.fit_and_publish(root, rows, changed, 342, DEFAULT_AS_OF)
        assert client.get("/ready").json()["model_version"] == prior["model_version"]
    active = pipeline.run_event_source_pipeline(root, key, source_receipt=proof)
    version = active["model_version"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        assert conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0] == 2
        conn.execute(
            "UPDATE releases SET manifest=json_remove(manifest,'$.source.input_drift') WHERE model_version=?",
            (version,),
        )
    assert (
        client.get("/ready").status_code == 503
        and client.get("/api/v1/workspace").status_code == 503
    )
    assert list_releases(root)["releases"][0]["state"] == "invalid_publication"
    restore_release(root, prior["model_version"], version)
    with pytest.raises(ValueError, match="invalid_publication"):
        restore_release(root, version, prior["model_version"])
    assert client.get("/ready").json()["model_version"] == prior["model_version"]


def test_policy_and_cli_contract_are_generated_from_the_runtime():
    root = Path(__file__).parents[1]
    assert (
        json.loads((root / "contracts/input_inspection.schema.json").read_text())
        == InputInspection.model_json_schema()
    )
    assert json.loads((root / "apps/web/lib/input-drift-policy.json").read_text()) == json.loads(
        json.dumps(policy())
    )
