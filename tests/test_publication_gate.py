"""Reconciliation is a release-wide property, independent of the requested page."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from retentionops.api import create_app
from retentionops.data import canonical_hash
from retentionops.pipeline import run_event_pipeline, run_pipeline
from retentionops.recovery import list_releases, restore_release
from retentionops.storage import read_connection


def replace_manifest(root, manifest):
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute(
            "UPDATE releases SET manifest=? WHERE model_version=?",
            (json.dumps(manifest), manifest["model_version"]),
        )


def assert_publication_blocked(root):
    client = TestClient(create_app(root))
    for endpoint in (
        "/ready",
        "/api/v1/overview",
        "/api/v1/workspace?limit=1",
        "/api/v1/model-status",
        "/api/v1/cohorts",
        "/api/v1/risk?search=SYN-99999",
        "/api/v1/customers/SYN-00001",
    ):
        response = client.get(endpoint)
        assert response.status_code == 503, endpoint
        assert response.json() == {
            "detail": "No valid publication. Inspect pipeline status and retry."
        }
    assert client.get("/health").status_code == 200
    status = client.get("/api/v1/system-status").json()
    assert status["publication_state"] == "unavailable"
    assert status["model_artifact_state"] == "unavailable"
    assert status["runs"][0]["state"] == "succeeded"
    assert status["runs"] == client.get("/api/v1/jobs").json()["items"]
    for key in ("active_release", "quality_summary", "score_cutoff", "scored_customers"):
        assert status[key] is None, key
    insight = client.post(
        "/api/v1/insights", headers={"X-RetentionOps-Local-Insight": "generate"}
    ).json()
    assert insight["reason"] == "publication_unavailable"


@pytest.mark.parametrize("change", ["fee", "probability", "artifact_digest"])
def test_in_range_edits_that_preserve_counts_block_the_whole_release(publication, change):
    root, _ = publication
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        if change == "fee":
            result = conn.execute(
                """UPDATE feature_snapshots SET snapshot=json_set(snapshot,'$.monthly_fee',123.5)
                   WHERE customer_id='SYN-00001' AND as_of_date='2026-06-30'"""
            )
        elif change == "probability":
            # This stays at the bottom of the ranking, outside the review set.
            result = conn.execute(
                """UPDATE predictions SET churn_probability=churn_probability / 2.0
                   WHERE rowid=(SELECT rowid FROM predictions ORDER BY churn_probability LIMIT 1)"""
            )
        else:
            result = conn.execute(
                "UPDATE releases SET manifest=json_set(manifest,'$.model_sha256',?)",
                ("0" * 64,),
            )
        assert result.rowcount == 1
    assert_publication_blocked(root)


def test_first_publication_rejects_a_changed_score_inside_the_transaction(publication):
    root, current = publication
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute("""CREATE TRIGGER damage_scores AFTER INSERT ON predictions
                        BEGIN UPDATE predictions SET churn_probability=NEW.churn_probability/2
                        WHERE rowid=NEW.rowid; END""")
    with pytest.raises(ValueError, match="Published content"):
        run_pipeline(root, customers=100, seed=2)
    with read_connection(root) as conn:
        assert conn.execute("SELECT count(*) FROM releases").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM predictions").fetchone()[0] == 150
    client = TestClient(create_app(root))
    assert client.get("/ready").json()["model_version"] == current["model_version"]
    assert client.get("/api/v1/jobs").json()["items"][0]["state"] == "failed"


def test_incomplete_event_watermark_blocks_all_release_views(tmp_path):
    manifest = run_event_pipeline(tmp_path, customers=50)
    manifest["source"]["events"]["complete_through"] = "2026-11-02"
    replace_manifest(tmp_path, manifest)
    assert_publication_blocked(tmp_path)


def test_shifted_training_month_fails_with_the_same_partition_and_feature_totals(publication):
    root, _ = publication
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        # Clone a valid July observation with a distinct key in place of one June row.
        conn.execute(
            """UPDATE feature_snapshots SET customer_id='SYN-99999', as_of_date='2026-07-31',
                snapshot=(SELECT json_set(snapshot,'$.customer_id','SYN-99999')
                          FROM feature_snapshots WHERE customer_id='SYN-00000'
                          AND as_of_date='2026-07-31')
               WHERE customer_id='SYN-00000' AND as_of_date='2026-06-30'"""
        )
    assert_publication_blocked(root)


def test_top_decile_counts_agree_across_views(publication):
    root, _ = publication
    client = TestClient(create_app(root))
    quality = client.get("/api/v1/system-status").json()["quality_summary"]
    overview = client.get("/api/v1/overview").json()
    for view in (quality, overview):
        assert view["review_capacity"] == 15
        assert view["test_churned"] == 14
        assert view["captured_churners"] == 5
        assert view["precision_at_10pct"] == 5 / 15
        assert view["recall_at_10pct"] == 5 / 14


@pytest.mark.parametrize(
    ("path", "replacement"),
    [
        (("cohorts", "train", "cutoffs"), ["2026-06-30"]),
        (("cohorts", "train", "rows"), 299),
        (("cohorts", "validation", "max_label_available_at"), "2026-10-01"),
        (("cohorts", "test", "cutoffs"), ["2026-08-31"]),
        (("label_horizon_days",), 1),
        (("features",), ["churn_30d"]),
        (("metrics", "test", "constant_prior", "average_precision"), 0.95),
        (("selection", "candidates"), []),
        (("metrics", "test", "selected_model", "positives"), 15),
        (("metrics", "test", "selected_model", "positive_rate"), 0.2),
        (("metrics", "test", "selected_model", "selected_k"), 16),
        (("metrics", "test", "selected_model", "precision_at_10pct"), 0.5),
        (("metrics", "test", "selected_model", "recall_at_10pct"), 0.9),
    ],
)
def test_manifest_must_describe_the_materialized_cohorts(publication, path, replacement):
    root, manifest = publication
    target = manifest
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = replacement
    replace_manifest(root, manifest)
    assert_publication_blocked(root)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("label_available_at", "2026-10-29"),
        ("label_available_at", "2026-11-04"),
        ("label_available_at", None),
        ("churn_30d", None),
        ("churn_30d", 1),
        ("customer_id", "SYN-99999"),
        ("source_max_available_at", "2026-10-01"),
    ],
)
def test_invalid_observation_outside_the_requested_page_blocks_the_release(
    publication, field, value
):
    root, _ = publication
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        result = conn.execute(
            """UPDATE feature_snapshots SET snapshot=json_set(snapshot,?,?)
               WHERE rowid=(SELECT rowid FROM feature_snapshots
                            WHERE as_of_date='2026-09-30' AND json_extract(snapshot,'$.churn_30d')=0
                            ORDER BY customer_id DESC LIMIT 1)""",
            (f"$.{field}", value),
        )
        assert result.rowcount == 1
    assert_publication_blocked(root)


@pytest.mark.parametrize("pinned", [False, True])
def test_a_valid_manifest_stored_under_another_key_cannot_redirect_reads(publication, pinned):
    root, older = publication
    active = run_pipeline(root, customers=100, seed=2)
    wrong, key = (active, older) if pinned else (older, active)
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute(
            "UPDATE releases SET manifest=? WHERE model_version=?",
            (json.dumps(wrong), key["model_version"]),
        )
    if pinned:
        client = TestClient(create_app(root))
        assert client.get("/ready").status_code == 200
        detail = client.get(f"/api/v1/customers/SYN-00001?model_version={key['model_version']}")
        assert detail.status_code == 503
    else:
        assert_publication_blocked(root)


@pytest.mark.parametrize("field", ["events", "quality", "feature_release_id"])
def test_an_incomplete_event_source_cannot_be_served_as_a_snapshot(tmp_path, field):
    manifest = run_event_pipeline(tmp_path, customers=50)
    del manifest["source"][field]
    replace_manifest(tmp_path, manifest)
    assert_publication_blocked(tmp_path)


def test_histogram_must_not_use_reference_model_metrics_when_selected_metrics_are_lost(tmp_path):
    manifest = run_pipeline(tmp_path, customers=100, seed=2)
    assert manifest["selection"]["selected_model_family"] == "hist_gradient_boosting"
    del manifest["metrics"]["test"]["selected_model"]
    replace_manifest(tmp_path, manifest)
    assert_publication_blocked(tmp_path)


def test_legacy_logistic_release_with_combined_train_totals_is_readable(publication):
    root, manifest = publication
    # The baseline protocol predates candidate selection and cutoff-level totals.
    identity = manifest["identity"]
    del identity["cutoff_counts"]
    del identity["evaluation_sha256"]
    del identity["publication_sha256"]
    identity["config"] = {"seed": 342, "C": 1.0, "max_iter": 500, "protocol": "temporal-v1"}
    old_key = manifest["model_version"]
    manifest["model_version"] = "synthetic-logreg-" + canonical_hash(identity)
    manifest["selection"] = "Fixed Logistic Regression baseline"
    test = manifest["metrics"]["test"]
    test["logistic_regression"] = test.pop("selected_model")
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        for table in (
            "releases",
            "predictions",
            "feature_snapshots",
            "active_release",
            "pipeline_runs",
        ):
            conn.execute(
                f"UPDATE {table} SET model_version=? WHERE model_version=?",
                (manifest["model_version"], old_key),
            )
    replace_manifest(root, manifest)
    client = TestClient(create_app(root))
    assert client.get("/ready").status_code == 200
    status = client.get("/api/v1/system-status").json()
    assert status["publication_state"] == "ready"
    assert status["active_release"]["model_family"] == "logistic_regression"
    assert status["active_release"]["publication_sha256"] is None
    assert status["quality_summary"]["source_coverage_status"] == "not_declared"
    assert status["quality_summary"]["captured_churners"] == 5
    assert list_releases(root)["releases"][0]["state"] == "legacy"
    # Preserve the entire order and the captured count, but change probability quality.
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute("UPDATE predictions SET churn_probability=churn_probability * 0.5")
        assert client.get("/ready").status_code == 200  # uncommitted change is invisible
        conn.commit()
        assert_publication_blocked(root)
        conn.execute("UPDATE predictions SET churn_probability=churn_probability * 2.0")
    assert client.get("/ready").status_code == 200
    current = run_pipeline(root, customers=100, seed=2)["model_version"]
    with pytest.raises(ValueError, match="legacy"):
        restore_release(root, manifest["model_version"], current)
    assert client.get("/ready").json()["model_version"] == current


@pytest.mark.parametrize("defect", ["train_rows", "timestamp", "brier"])
def test_invalid_replay_cannot_replace_the_prior_verified_publication(tmp_path, defect):
    first = run_pipeline(tmp_path, customers=100, seed=2)
    current = run_pipeline(tmp_path, customers=150)
    # A release with a damaged manifest on disk has never been committed to this database.
    other_root = tmp_path / "separate"
    other = run_pipeline(other_root, customers=120)
    path = other_root / "artifacts/models" / other["model_version"]
    if defect == "train_rows":
        other["cohorts"]["train"]["rows"] -= 1
    elif defect == "timestamp":
        other["trained_at"] = "missing"
    else:
        other["metrics"]["test"]["selected_model"]["brier"] = 2
    (path / "manifest.json").write_text(json.dumps(other))
    path.rename(tmp_path / "artifacts/models" / other["model_version"])

    with pytest.raises(ValueError):
        run_pipeline(tmp_path, customers=120)
    client = TestClient(create_app(tmp_path))
    assert client.get("/ready").json()["model_version"] == current["model_version"]
    status = client.get("/api/v1/system-status").json()
    assert status["publication_state"] == "ready"
    assert status["runs"][0]["state"] == "failed"
    for m in (first, current):
        response = client.get(f"/api/v1/customers/SYN-00001?model_version={m['model_version']}")
        assert response.json()["model_version"] == m["model_version"]
    assert (
        client.get(
            f"/api/v1/customers/SYN-00001?model_version={other['model_version']}"
        ).status_code
        == 404
    )
