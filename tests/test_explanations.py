"""Independent Shapley oracle, score integrity and publication boundaries."""

import itertools
import json
import sqlite3

import joblib
import numpy as np
import pytest
from fastapi.testclient import TestClient
from threadpoolctl import threadpool_limits

from retentionops.api import create_app
from retentionops.data import FEATURES, generate_snapshots, read_snapshots
from retentionops.explain import explain_scores, probability_shap
from retentionops.pipeline import run_pipeline
from retentionops.recovery import list_releases, restore_release
from retentionops.training import matrix, temporal_split, train_selected


def permutation_oracle(model, background, point):
    # Independently enumerate all 120 paths from reference to the observed point.
    orders = list(itertools.permutations(range(5)))
    paths = []
    for order in orders:
        x = background.copy()
        paths.append(x.copy())
        for i in order:
            x[:, i] = point[i]
            paths.append(x.copy())
    with threadpool_limits(limits=1):
        probabilities = model.predict_proba(np.vstack(paths))[:, 1].reshape(120, 6, -1).mean(2)
    values = np.zeros(5)
    for order, changes in zip(orders, np.diff(probabilities), strict=True):
        values[list(order)] += changes
    return probabilities[0, 0], values / 120


@pytest.mark.parametrize(
    "customers,seed,family", [(150, 342, "logistic_regression"), (100, 2, "hist_gradient_boosting")]
)
def test_permutation_parity_train_only_background_and_all_scores(tmp_path, customers, seed, family):
    source = tmp_path / "fixture.csv"
    generate_snapshots(source, customers, seed)
    records = read_snapshots(source)
    model, protocol, test, scores = train_selected(records, seed)
    assert protocol["selection"]["selected_model_family"] == family
    header, rows = explain_scores(model, records, test, scores)
    training, _ = matrix(temporal_split(records)["train"])
    sample = training[np.random.default_rng(31034).choice(len(training), 8, replace=False)]
    point = matrix(test)[0][-1]
    base, values = permutation_oracle(model, sample, point)
    assert header["base_probability"] == pytest.approx(base, abs=1e-12)
    np.testing.assert_allclose(json.loads(rows[-1][2]), values, rtol=0, atol=1e-12)
    assert [r[0] for r in rows] == [r.customer_id for r in test]
    np.testing.assert_allclose(
        [base + sum(json.loads(r[2])) for r in rows], scores, rtol=0, atol=1e-12
    )
    flipped = [r.model_copy(update={"churn_30d": 1 - r.churn_30d}) for r in records[::-1]]
    assert explain_scores(model, flipped, temporal_split(flipped)["test"], scores) == (header, rows)
    with pytest.raises(ValueError, match="sum"):
        explain_scores(model, records, test, scores + 0.05)


def test_invalid_intermediate_probability_cannot_be_explained():
    class Broken:
        def predict_proba(self, x):
            return np.full((len(x), 2), np.nan)

    with pytest.raises(ValueError, match="Invalid probability"):
        probability_shap(Broken(), np.ones((2, 5)), np.ones((1, 5)))


def test_mean_absolute_global_and_pinned_local_shap_without_model_loading(publication, monkeypatch):
    root, original = publication
    version = original["model_version"]
    client = TestClient(create_app(root))
    url = f"/api/v1/customers/SYN-00001?model_version={version}"
    detail = client.get(url).json()
    explanation = detail["explanation"]
    assert list(explanation["contributions"]) == list(FEATURES)
    assert "churn_30d" not in json.dumps(detail)
    assert sum(explanation["contributions"].values()) + explanation[
        "base_probability"
    ] == pytest.approx(detail["churn_probability"])
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        stored = np.array(
            [json.loads(r[0]) for r in conn.execute("SELECT contributions FROM score_explanations")]
        )
    status = client.get("/api/v1/model-status").json()
    np.testing.assert_allclose(list(status["mean_abs_shap"].values()), np.abs(stored).mean(0))
    other = run_pipeline(root, customers=100, seed=2)
    monkeypatch.setattr(joblib, "load", lambda *_: pytest.fail("must not load a model"))
    assert client.get(url).json() == detail
    restore_release(root, version, other["model_version"])
    assert client.get("/api/v1/customers/SYN-00001").json() == detail


@pytest.mark.parametrize("defect", ["missing", "offset", "nonfinite"])
def test_bad_attribution_blocks_read_and_restore(publication, defect):
    root, original = publication
    version = original["model_version"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        key, raw = conn.execute(
            "SELECT customer_id, contributions FROM score_explanations LIMIT 1"
        ).fetchone()
        if defect == "missing":
            conn.execute("DELETE FROM score_explanations WHERE customer_id=?", (key,))
        else:
            values = json.loads(raw)
            values[0] += 0.001 if defect == "offset" else float("nan")
            values[1] -= 0.001  # Preserve additivity: a sum-only check would miss this.
            conn.execute(
                "UPDATE score_explanations SET contributions=? WHERE customer_id=?",
                (json.dumps(values), key),
            )
    client = TestClient(create_app(root))
    assert client.get("/ready").status_code == 503
    assert client.get(f"/api/v1/customers/{key}").status_code == 503
    other = run_pipeline(root, customers=100, seed=2)["model_version"]
    with pytest.raises(ValueError, match="invalid_publication"):
        restore_release(root, version, other)
    assert client.get("/ready").json()["model_version"] == other


def test_missing_explanation_table_marks_release_invalid_without_breaking_inventory(publication):
    root, original = publication
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute("DROP TABLE score_explanations")
    assert TestClient(create_app(root)).get("/ready").status_code == 503
    assert list_releases(root)["releases"] == [
        {"model_version": original["model_version"], "state": "invalid_publication"}
    ]


def test_explanation_insert_cannot_silently_detach_the_persisted_manifest(publication):
    root, original = publication
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute("""CREATE TRIGGER detach_identity AFTER INSERT ON score_explanations
                      BEGIN UPDATE releases SET manifest='{}' WHERE model_version=NEW.model_version; END""")
    with pytest.raises(sqlite3.IntegrityError, match="manifest"):
        run_pipeline(root, customers=100, seed=2)
    assert (
        TestClient(create_app(root)).get("/ready").json()["model_version"]
        == original["model_version"]
    )


def test_silent_loss_of_explanations_rolls_back_activation(publication):
    root, original = publication
    db = root / "artifacts/serving.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TRIGGER skip_shap BEFORE INSERT ON score_explanations BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(ValueError, match="Explanation content"):
        run_pipeline(root, customers=100, seed=2)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0] == 1
    assert (
        TestClient(create_app(root)).get("/ready").json()["model_version"]
        == original["model_version"]
    )
