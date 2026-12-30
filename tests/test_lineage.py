"""One population per cutoff, one active model pin, one independent delivery pin."""

import json
import sqlite3
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from retentionops import events, pipeline
from retentionops.api import create_app
from retentionops.data import DEFAULT_AS_OF, canonical_hash
from retentionops.recovery import restore_release

STATUS = "/api/v1/system-status"


def intake(root):
    original = root / "producer"
    events.generate_events(original, 150)
    rows = [json.loads(line) for line in original.read_text().splitlines()]
    # Remove different numbers of plans per month, keeping all subscribers in the export.
    missing = {"2026-06-30": 0, "2026-07-31": 1, "2026-08-31": 3, "2026-09-30": 5}
    rows = [
        r
        for r in rows
        if r["kind"] != "subscription" or int(r["customer_id"][4:]) >= missing[r["expiry_date"]]
    ]
    renewal = next(r for r in rows if r["kind"] == "renewal" and r["expiry_date"] == "2026-06-30")
    rows.append(dict(renewal, revision=2, available_at="2026-07-31", deleted=True))
    original.write_text("".join(json.dumps(r) + "\n" for r in rows))
    key = events.ingest_event_source(original, root, "queue", DEFAULT_AS_OF)["source_release_id"]
    return events.prepare_features_from_release(root, key, DEFAULT_AS_OF)


def test_bound_lineage_has_individual_exclusions_and_actual_not_earliest_dates(tmp_path):
    records, source = intake(tmp_path)
    m = pipeline.fit_and_publish(tmp_path, records, source, 342, DEFAULT_AS_OF)
    client = TestClient(create_app(tmp_path))
    data = client.get(STATUS).json()
    trace = data["release_lineage"]
    assert trace["schema_version"] == "release-lineage-v1"
    assert trace["event_release_id"] == source["events"]["source_release_id"]
    assert trace["feature_release_id"] == source["feature_release_id"]
    assert trace["dataset_sha256"] == source["dataset_sha256"]
    assert trace["model_version"] == m["model_version"]
    assert trace["publication_sha256"] == m["identity"]["publication_sha256"]
    assert trace["source_revisions"] == source["events"]["rows"]
    assert trace["source_customers"] == 150 and trace["feature_rows"] == 591
    assert trace["scored_rows"] == 145 and trace["excluded_rows"] == 9
    assert trace["transport"] == "not_checked" and trace["receipt_sha256"] is None
    assert "SYN-" not in json.dumps(trace) and "churn" not in json.dumps(trace)
    fields = (
        "cutoff",
        "partition",
        "eligible",
        "excluded",
        "last_label_available_at",
        "deadline",
        "slack_days",
    )
    assert [[r[k] for k in fields] for r in trace["cutoffs"]] == [
        ["2026-06-30", "train", 150, 0, "2026-07-31", "2026-07-31", 0],
        ["2026-07-31", "train", 149, 1, "2026-08-30", "2026-08-31", 1],
        ["2026-08-31", "validation", 147, 3, "2026-09-30", "2026-09-30", 0],
        ["2026-09-30", "test", 145, 5, "2026-10-30", "2026-11-03", 4],
    ]
    assert (
        client.get(
            "/api/v1/risk", params={"model_version": m["model_version"], "top_pct": 10}
        ).json()["total"]
        == 15
    )


def test_internally_impossible_lineage_cannot_activate_even_with_new_hash(publication):
    root, prior = publication
    records, original = intake(root)
    for problem in (
        "denominator",
        "event_id",
        "event_hash",
        "totals",
        "boolean",
        "snapshot_id",
        "candidate_type",
        "rehash_invalid",
        "parquet_hash",
    ):
        source = deepcopy(original)
        raw = source["events"]
        if problem == "denominator":
            # 149 * 4 = 591 + 5 still balances, but June alone has 150 distinct rows.
            raw["quality"]["customers"] = 149
            source["quality"].update(
                customers=149, candidate_opportunities=596, excluded_no_known_subscription=5
            )
        if problem == "candidate_type":
            source["quality"]["candidate_opportunities"] = 600.0
        if problem == "rehash_invalid":
            raw["sha256"] = raw["identity"]["sha256"] = "unverified"
            raw["source_release_id"] = "queue-" + canonical_hash(raw["identity"])
        if problem == "parquet_hash":
            source["feature_parquet_sha256"] = "not-a-hash"
        if problem == "event_id":
            raw["source_release_id"] = "queue-" + "a" * 64
        if problem == "event_hash":
            raw["sha256"] = "0" * 64
        if problem == "totals":
            raw["quality"]["customers"] += 1
        if problem == "boolean":
            raw["quality"]["rows"] = True
        if problem == "snapshot_id":
            source["source_release_id"] = "synthetic-" + "f" * 64
        with pytest.raises(ValueError):
            pipeline.fit_and_publish(root, records, source, 342, DEFAULT_AS_OF)
        assert (
            TestClient(create_app(root)).get("/ready").json()["model_version"]
            == prior["model_version"]
        )
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        assert conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0] == 1


def test_count_distinct_across_months_not_just_the_largest_month(tmp_path):
    original = tmp_path / "producer"
    events.generate_events(original, 150)
    rows = [json.loads(line) for line in original.read_text().splitlines()]
    # One different subscriber drops out each month; no month by itself exceeds 149.
    filtered = [
        r
        for r in rows
        if r["kind"] != "subscription" or int(r["customer_id"][4:]) != int(r["expiry_date"][5:7])
    ]
    original.write_text("".join(json.dumps(r) + "\n" for r in filtered))
    key = events.ingest_event_source(original, tmp_path, "queue", DEFAULT_AS_OF)[
        "source_release_id"
    ]
    records, source = events.prepare_features_from_release(tmp_path, key, DEFAULT_AS_OF)
    assert len(records) == 596 and len({r.customer_id for r in records}) == 150
    source["events"]["quality"]["customers"] = 149
    source["quality"].update(
        customers=149, candidate_opportunities=596, excluded_no_known_subscription=0
    )
    with pytest.raises(ValueError, match="distinct feature customers"):
        pipeline.fit_and_publish(tmp_path, records, source, 342, DEFAULT_AS_OF)


def test_model_pin_and_quality_pin_are_independent(publication):
    root, prior = publication
    client = TestClient(create_app(root))
    pin = {"model_version": prior["model_version"]}
    assert client.get(STATUS, params=pin).status_code == 200
    assert client.get(STATUS, params=pin).json()["release_lineage"] is None
    assert client.get(STATUS, params={**pin, "quality_run": "a" * 64}).status_code == 409
    for params in (
        [("model_version", "bad")],
        [*pin.items(), *pin.items()],
        [*pin.items(), ("model", "q")],
    ):
        assert client.get(STATUS, params=params).status_code == 422
    active = pipeline.run_event_pipeline(root, customers=150)
    changed = client.get(STATUS, params=pin)
    assert changed.status_code == 409 and set(changed.json()) == {"detail"}
    restore_release(root, prior["model_version"], active["model_version"])
    assert client.get(STATUS, params=pin).status_code == 200
    assert client.get(STATUS, params={"model_version": active["model_version"]}).status_code == 409


def test_pin_does_not_substitute_an_empty_or_unavailable_release(tmp_path):
    client = TestClient(create_app(tmp_path))
    for state in ("empty", "unavailable"):
        response = client.get(STATUS).json()
        assert response["publication_state"] == state and response["release_lineage"] is None
        assert (
            client.get(STATUS, params={"model_version": "synthetic-logreg-" + "1" * 64}).status_code
            == 409
        )
        if state == "empty":
            (tmp_path / "artifacts").mkdir()
            (tmp_path / "artifacts/serving.sqlite").write_text("invalid")
