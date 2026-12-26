import sqlite3

import joblib
import numpy as np
import pytest

from retentionops.data import CUTOFFS, FEATURES, canonical_hash, generate_snapshots, read_snapshots
from retentionops.integrity import _model_selection, evaluation_hash
from retentionops.pipeline import run_pipeline
from retentionops.training import matrix, temporal_split, train_selected


@pytest.mark.parametrize(
    "protocol,family,prefix",
    [
        ("temporal-v2-validation-selection", "lightgbm", "lightgbm"),
        ("temporal-v2-validation-selection", "logistic_regression", "logreg"),
        ("temporal-v3-histogram-selection", "hist_gradient_boosting", "hgb"),
        ("temporal-v3-histogram-selection", "logistic_regression", "logreg"),
    ],
)
def test_protocol_scopes_model_identity_and_legacy_evidence(protocol, family, prefix):
    # Header-level compatibility fixture, not a trained or restorable release.
    candidate = {"hist_gradient_boosting": "hgb_001", "lightgbm": "lightgbm_001"}.get(
        family, family
    )
    selection = {
        "selected_model_family": family,
        "selected_candidate": candidate,
        "selected_parameters": {},
    }
    identity = {"config": {"protocol": protocol, **selection}}
    manifest = {
        "features": list(FEATURES),
        "identity": identity,
        "selection": selection,
        "metrics": {"test": {"selected_model": {"rows": 100}}},
    }
    if protocol.startswith("temporal-v3"):
        identity.update(
            cutoff_counts={},
            publication_sha256="a" * 64,
            evaluation_sha256=evaluation_hash(manifest),
        )
    manifest["model_version"] = f"synthetic-{prefix}-{canonical_hash(identity)}"
    assert _model_selection(manifest) == (selection, {"rows": 100})
    if protocol.startswith("temporal-v3"):
        del identity["publication_sha256"]
        manifest["model_version"] = f"synthetic-{prefix}-{canonical_hash(identity)}"
        with pytest.raises(ValueError, match="Missing publication evidence"):
            _model_selection(manifest)
    elif family == "lightgbm":
        identity["config"]["protocol"] = "temporal-v3-histogram-selection"
        identity.update(
            cutoff_counts={},
            publication_sha256="a" * 64,
            evaluation_sha256=evaluation_hash(manifest),
        )
        manifest["model_version"] = f"synthetic-{prefix}-{canonical_hash(identity)}"
        with pytest.raises(ValueError, match="family"):
            _model_selection(manifest)


def test_holdout_labels_do_not_change_validation_selected_model(tmp_path):
    csv_path = tmp_path / "snapshots.csv"
    generate_snapshots(csv_path, customers=650, seed=342)
    records = read_snapshots(csv_path)
    changed_test_labels = [
        row.model_copy(update={"churn_30d": 1 - row.churn_30d})
        if row.as_of_date == CUTOFFS[3]
        else row
        for row in records
    ]
    changed_validation_labels = [
        row.model_copy(update={"churn_30d": 1 - row.churn_30d})
        if row.as_of_date == CUTOFFS[2]
        else row
        for row in records
    ]

    _, first_protocol, _, first_scores = train_selected(records, seed=342)
    _, second_protocol, _, second_scores = train_selected(changed_test_labels, seed=342)
    _, changed_validation_protocol, _, _ = train_selected(changed_validation_labels, seed=342)

    candidates = first_protocol["selection"]["candidates"]
    best_validation_ap = max(row["average_precision"] for row in candidates)
    first_best_candidate = next(
        row["candidate"] for row in candidates if row["average_precision"] == best_validation_ap
    )
    assert first_protocol["selection"]["selected_candidate"] == first_best_candidate
    assert first_protocol["selection"]["selected_parameters"] == next(
        row["parameters"] for row in candidates if row["candidate"] == first_best_candidate
    )
    assert set(first_protocol["metrics"]["test"]) == {"constant_prior", "selected_model"}
    assert first_protocol["selection"] == second_protocol["selection"]
    assert (
        first_protocol["selection"]["selected_parameters"]
        == second_protocol["selection"]["selected_parameters"]
    )
    assert first_protocol["metrics"]["validation"] == second_protocol["metrics"]["validation"]
    assert first_protocol["selection"] != changed_validation_protocol["selection"]
    assert (
        first_protocol["selection"]["selected_candidate"]
        != changed_validation_protocol["selection"]["selected_candidate"]
    )
    assert (
        first_protocol["selection"]["selected_parameters"]
        != changed_validation_protocol["selection"]["selected_parameters"]
    )
    changed_candidates = changed_validation_protocol["selection"]["candidates"]
    changed_best = max(changed_candidates, key=lambda row: row["average_precision"])
    assert (
        changed_validation_protocol["selection"]["selected_candidate"] == changed_best["candidate"]
    )
    assert (
        changed_validation_protocol["selection"]["selected_parameters"]
        == changed_best["parameters"]
    )
    np.testing.assert_array_equal(first_scores, second_scores)
    assert (
        first_protocol["metrics"]["test"]["selected_model"]
        != second_protocol["metrics"]["test"]["selected_model"]
    )


def test_selected_model_scores_are_immutable_replayable_and_match_artifact(tmp_path):
    first = run_pipeline(tmp_path, customers=100, seed=2)
    database = tmp_path / "artifacts/serving.sqlite"
    with sqlite3.connect(database) as conn:
        before_replay = conn.execute(
            "SELECT model_version, as_of_date, customer_id, churn_probability "
            "FROM predictions WHERE model_version=? ORDER BY as_of_date, customer_id",
            (first["model_version"],),
        ).fetchall()

    replay = run_pipeline(tmp_path, customers=100, seed=2)
    with sqlite3.connect(database) as conn:
        after_replay = conn.execute(
            "SELECT model_version, as_of_date, customer_id, churn_probability "
            "FROM predictions WHERE model_version=? ORDER BY as_of_date, customer_id",
            (first["model_version"],),
        ).fetchall()

    assert replay == first
    assert after_replay == before_replay
    assert first["selection"]["selected_model_family"] == "hist_gradient_boosting"
    assert first["model_version"].startswith("synthetic-hgb-")
    assert first["identity"]["config"]["protocol"] == "temporal-v3-histogram-selection"
    baseline, *trees = first["selection"]["candidates"]
    assert baseline["candidate"] == "logistic_regression"
    assert [t["candidate"] for t in trees] == ["hgb_001", "hgb_002", "hgb_003"]
    assert all(t["parameters"]["early_stopping"] is False for t in trees)
    assert all(t["parameters"]["random_state"] == 2 for t in trees)
    assert set(first["metrics"]["test"]) == {
        "constant_prior",
        "logistic_regression",
        "selected_model",
    }
    assert "lightgbm" not in first["identity"]["packages"]
    assert first["identity"]["packages"]["threadpoolctl"]
    assert (
        first["identity"]["config"]["selected_parameters"]
        == first["selection"]["selected_parameters"]
    )
    release = tmp_path / "artifacts/models" / first["model_version"]
    model = joblib.load(release / "model.joblib")
    assert model.n_iter_ == first["selection"]["selected_parameters"]["max_iter"]
    source = next((tmp_path / "data/raw").glob("*/snapshots.csv"))
    rows = temporal_split(read_snapshots(source))
    test_x, _ = matrix(rows["test"])
    expected = model.predict_proba(test_x)[:, 1]

    with sqlite3.connect(tmp_path / "artifacts/serving.sqlite") as conn:
        scores = conn.execute(
            "SELECT churn_probability FROM predictions WHERE model_version=? "
            "ORDER BY customer_id, as_of_date",
            (first["model_version"],),
        ).fetchall()
    score_keys = [tuple(row[:3]) for row in after_replay]
    assert len(score_keys) == len(set(score_keys)) == first["cohorts"]["test"]["rows"]
    assert {row[0] for row in score_keys} == {first["model_version"]}
    assert {row[1] for row in score_keys} == {first["score_cutoff"]}
    np.testing.assert_allclose([row[0] for row in scores], expected, rtol=1e-12)
