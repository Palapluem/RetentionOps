"""The first training month cannot borrow the second month's label deadline."""

import json
import sqlite3
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from retentionops import events, pipeline
from retentionops.api import create_app
from retentionops.data import CUTOFFS, DEFAULT_AS_OF, read_snapshots
from retentionops.integrity import _verify_source, cohort_rows
from retentionops.recovery import list_releases, restore_release
from retentionops.training import temporal_split


@pytest.mark.parametrize(
    "cutoff,deadline", list(zip(CUTOFFS, (*CUTOFFS[1:], DEFAULT_AS_OF), strict=True))
)
def test_monthly_deadline_is_inclusive_even_inside_train(csv_path, cutoff, deadline):
    rows = read_snapshots(csv_path)
    i = next(i for i, r in enumerate(rows) if r.as_of_date == cutoff)
    rows[i] = rows[i].model_copy(update={"label_available_at": deadline})
    temporal_split(rows)
    rows[i] = rows[i].model_copy(update={"label_available_at": deadline + timedelta(days=1)})
    with pytest.raises(ValueError, match="embargo"):
        temporal_split(rows)


def test_training_rechecks_the_lower_bound_on_a_modified_snapshot(csv_path):
    rows = read_snapshots(csv_path)
    rows[0].label_available_at = rows[0].as_of_date + timedelta(days=29)
    with pytest.raises(ValueError, match="horizon"):
        temporal_split(rows)


def test_explicit_freeze_controls_last_cutoff_only(csv_path):
    rows = read_snapshots(csv_path)
    later = date(2026, 11, 8)
    rows[-1] = rows[-1].model_copy(update={"label_available_at": later})
    assert temporal_split(rows, freeze=later)["test"][-1].label_available_at == later
    rows[0] = rows[0].model_copy(update={"label_available_at": date(2026, 8, 1)})
    with pytest.raises(ValueError, match="embargo"):
        temporal_split(rows, freeze=later)


def test_matching_export_with_late_june_correction_stops_before_staging(publication, monkeypatch):
    root, prior = publication
    raw = root / "original.jsonl"
    events.generate_events(raw, 100)
    rows = [json.loads(line) for line in raw.read_text().splitlines()]
    renewal = next(
        row for row in rows if row["kind"] == "renewal" and row["expiry_date"] == "2026-06-30"
    )
    rows.append(dict(renewal, revision=2, deleted=True, available_at="2026-08-01"))
    raw.write_text("".join(json.dumps(row) + "\n" for row in rows))
    receipt = root / "receipt.json"
    receipt.write_text(
        json.dumps(
            events.producer_receipt(raw, "late", DEFAULT_AS_OF, DEFAULT_AS_OF, full_source=True)
        )
    )
    key = events.ingest_event_source(raw, root, "late", DEFAULT_AS_OF)["source_release_id"]
    assert events.check_source_delivery(root, key, DEFAULT_AS_OF, receipt)["delivery"] == "matched"
    before = set((root / "data").rglob("*"))
    with pytest.raises(ValueError, match="embargo.*2026-06-30.*2026-07-31"):
        events.inspect_inputs(root, key, DEFAULT_AS_OF, source_receipt=receipt)
    assert (
        TestClient(create_app(root)).get("/api/v1/jobs").json()["items"][0]["state"] == "succeeded"
    )
    monkeypatch.setattr(
        pipeline, "fit_and_publish", lambda *a, **kw: pytest.fail("late cohort reached fitting")
    )
    with pytest.raises(ValueError, match="embargo.*2026-06-30.*2026-07-31"):
        pipeline.run_event_source_pipeline(root, key, source_receipt=receipt)
    assert set((root / "data").rglob("*")) == before
    client = TestClient(create_app(root))
    assert client.get("/ready").json()["model_version"] == prior["model_version"]
    attempt = client.get("/api/v1/jobs").json()["items"][0]
    assert attempt["error_type"] == "LabelEmbargoError" and attempt["source_failure"] is None


def test_serving_checks_individual_month_even_without_a_legacy_digest(publication):
    root, manifest = publication
    del manifest["identity"]["publication_sha256"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute(
            "UPDATE feature_snapshots SET snapshot=json_set(snapshot,'$.label_available_at','2026-08-01') WHERE as_of_date='2026-06-30'"
        )
        with pytest.raises(ValueError, match="embargo"):
            cohort_rows(conn, manifest)


def test_legacy_snapshot_cannot_hide_a_late_date_behind_a_duplicate_field(publication):
    root, manifest = publication
    del manifest["identity"]["publication_sha256"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute(
            "UPDATE feature_snapshots SET snapshot=? || substr(snapshot, 2) "
            "WHERE as_of_date='2026-06-30'",
            ('{"label_available_\\u0061t":"2026-08-01",',),
        )
        with pytest.raises(ValueError, match="Duplicate JSON field"):
            cohort_rows(conn, manifest)


@pytest.mark.parametrize("field", ["schema", "claim"])
def test_serving_verifies_input_schema_and_synthetic_claim_before_loading_scores(
    publication, field
):
    _, manifest = publication
    if field == "schema":
        manifest["identity"]["feature_schema_sha256"] = "f" * 64
    else:
        manifest["not_real_world_performance"] = 1
    with pytest.raises(ValueError):
        _verify_source(manifest)


def test_duplicate_publication_field_is_not_a_valid_read_or_restore_candidate(publication):
    root, manifest = publication
    version = manifest["model_version"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute(
            "UPDATE releases SET manifest=?",
            ('{"features":["churn_30d"],' + json.dumps(manifest)[1:],),
        )
    client = TestClient(create_app(root))
    assert client.get("/ready").status_code == 503
    assert client.get("/api/v1/system-status").json()["publication_state"] == "unavailable"
    assert list_releases(root)["releases"][0]["state"] == "invalid_publication"
    other = pipeline.run_pipeline(root, customers=100, seed=2)
    with pytest.raises(ValueError, match="invalid_publication"):
        restore_release(root, version, other["model_version"])
    assert client.get("/ready").json()["model_version"] == other["model_version"]


def test_duplicate_artifact_field_is_not_replay_or_restore_evidence(publication):
    root, manifest = publication
    path = root / "artifacts/models" / manifest["model_version"] / "manifest.json"
    path.write_text('{"source_type":"OTHER",' + path.read_text()[1:])
    assert list_releases(root)["releases"][0]["state"] == "manifest_unavailable"
    with pytest.raises(ValueError):
        pipeline.run_pipeline(root, customers=150)
    assert TestClient(create_app(root)).get("/ready").status_code == 200
