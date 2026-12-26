"""A historical review cohort is a fixed prefix of one published ranking."""

import json
import math
import sqlite3

import pytest
from fastapi.testclient import TestClient

from retentionops.api import create_app
from retentionops.integrity import review_curve
from retentionops.pipeline import run_event_pipeline, run_pipeline
from retentionops.storage import read_connection


def test_curve_and_queue_use_the_same_mature_prefix(tmp_path):
    manifest = run_event_pipeline(tmp_path, customers=153)
    client = TestClient(create_app(tmp_path))
    version = manifest["model_version"]
    with read_connection(tmp_path) as conn:
        raw = conn.execute(
            "SELECT p.customer_id, p.churn_probability, f.snapshot FROM predictions p "
            "JOIN feature_snapshots f USING(model_version,customer_id,as_of_date) "
            "WHERE p.model_version=?",
            (version,),
        ).fetchall()
    rows = sorted(raw, key=lambda row: (-row[1], row[0]))
    quality = client.get("/api/v1/system-status").json()["quality_summary"]
    curve = quality["review_curve"]
    assert len(curve) == 20
    for pct, point in zip(range(5, 101, 5), curve, strict=True):
        count = math.ceil(len(rows) * pct / 100)
        captured = sum(json.loads(row[2])["churn_30d"] for row in rows[:count])
        assert point == {"top_pct": pct, "reviewed": count, "captured": captured}
    assert curve[1]["captured"] == quality["captured_churners"]
    assert curve[1]["reviewed"] == quality["review_capacity"] == 16
    assert curve[-1]["captured"] == quality["test_churned"]
    params = {"top_pct": 10, "model_version": version, "limit": 12}
    page = client.get("/api/v1/workspace", params={**params, "offset": 12}).json()["risk"]
    assert page["total"] == 16
    assert [row["customer_id"] for row in page["items"]] == [r[0] for r in rows[12:16]]
    assert "churn_30d" not in json.dumps(page)
    for renewal in (0, 1):
        expected = [r[0] for r in rows[:16] if json.loads(r[2])["auto_renew"] == renewal]
        filtered = client.get("/api/v1/risk", params={**params, "auto_renew": renewal}).json()
        assert filtered["total"] == len(expected)
        assert [row["customer_id"] for row in filtered["items"]] == expected[:12]
    outside = client.get("/api/v1/risk", params={**params, "search": rows[16][0]})
    assert outside.json()["total"] == 0


def test_equal_scores_at_boundary_use_customer_id_not_insert_order():
    # The two churners are at ranks 2 and 20, not the first two inserted.
    with sqlite3.connect(":memory:") as conn:
        conn.execute(
            "CREATE TABLE predictions(model_version,customer_id,as_of_date,churn_probability)"
        )
        conn.execute(
            "CREATE TABLE feature_snapshots(model_version,customer_id,as_of_date,snapshot)"
        )
        for rank in range(20, 0, -1):
            conn.execute("INSERT INTO predictions VALUES ('v',?,'cutoff',0.3)", (rank,))
            conn.execute(
                "INSERT INTO feature_snapshots VALUES ('v',?,'cutoff',?)",
                (rank, json.dumps({"churn_30d": int(rank in (2, 20))})),
            )
        metrics = dict(
            rows=20,
            selected_k=2,
            positives=2,
            positive_rate=0.1,
            brier=(2 * 0.7**2 + 18 * 0.3**2) / 20,
            precision_at_10pct=0.5,
            recall_at_10pct=0.5,
        )
        points = review_curve(conn, {"model_version": "v", "score_cutoff": "cutoff"}, metrics, 2)
    assert [p.captured for p in points] == [0, *([1] * 18), 2]


def test_review_link_cannot_silently_follow_a_different_release(publication):
    root, original = publication
    client = TestClient(create_app(root))
    params = {"top_pct": 20, "model_version": original["model_version"]}
    assert client.get("/api/v1/risk", params=params).json()["total"] == 30
    run_pipeline(root, customers=100, seed=2)
    for route in ("risk", "workspace"):
        response = client.get(f"/api/v1/{route}", params=params)
        assert response.status_code == 409
        assert "items" not in response.json()
    assert client.get("/api/v1/risk").json()["total"] == 100


@pytest.mark.parametrize("pct", [0, 4, 6, 101, "bogus"])
def test_review_depth_must_be_a_supported_step(publication, pct):
    root, release = publication
    client = TestClient(create_app(root))
    params = {"top_pct": pct, "model_version": release["model_version"]}
    assert client.get("/api/v1/workspace", params=params).status_code == 422


def test_a_review_queue_requires_a_release(publication):
    root, _ = publication
    client = TestClient(create_app(root))
    assert client.get("/api/v1/risk?top_pct=10").status_code == 422
