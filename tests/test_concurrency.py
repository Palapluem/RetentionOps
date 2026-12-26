"""Read admission must not reuse a SQLite view, suppress errors or block local inference."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier, Event, Lock

import pytest
from fastapi.testclient import TestClient

from retentionops import api, integrity, local_ai, storage, system_status
from retentionops.pipeline import run_pipeline
from retentionops.recovery import restore_release


@pytest.fixture
def fake_inference(monkeypatch):
    def choose(**kwargs):
        return {
            "observation_ids": [kwargs["observations"][0]],
            "next_step": kwargs["next_steps"][0],
        }

    monkeypatch.setattr(local_ai, "_LAST_INFERENCE_AT", 0.0)
    monkeypatch.setenv("RETENTIONOPS_OLLAMA_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("RETENTIONOPS_OLLAMA_MODEL", "test")
    monkeypatch.setattr(local_ai, "_request_model", choose)
    return choose


def test_mixed_requests_verify_separately_without_overlapping_read_transactions(
    publication, monkeypatch, fake_inference
):
    root, manifest = publication
    with storage.read_connection(root) as conn:
        customer = conn.execute("SELECT customer_id FROM predictions LIMIT 1").fetchone()[0]
    paths = [
        "/ready",
        "/api/v1/overview",
        "/api/v1/risk",
        "/api/v1/cohorts",
        "/api/v1/model-status",
        "/api/v1/workspace",
        "/api/v1/system-status",
        f"/api/v1/customers/{customer}",
        "/api/v1/insights",
    ]
    guard = Lock()
    connections = []
    scans = []
    active = peak = 0
    start = Barrier(len(paths), timeout=10)
    original = integrity.cohort_rows

    @contextmanager
    def track(directory):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        try:
            with storage.read_connection(directory) as reader:
                connections.append(reader)
                yield reader
        finally:
            with guard:
                active -= 1

    def scan(reader, model):
        scans.append((reader, model["model_version"]))
        return original(reader, model)

    monkeypatch.setattr(api, "read_connection", track)
    monkeypatch.setattr(system_status, "read_connection", track)
    monkeypatch.setattr(integrity, "cohort_rows", scan)

    def request(path):
        start.wait()
        if path.endswith("insights"):
            result = client.post(path, headers={api.INSIGHT_HEADER: "generate"})
            assert result.json()["status"] == "ready"
        else:
            result = client.get(path)
        assert result.status_code == 200

    with TestClient(api.create_app(root)) as client, ThreadPoolExecutor(len(paths)) as pool:
        list(pool.map(request, paths))
    assert peak == 1
    assert len(set(connections)) == len(connections) == len(paths) + 1
    assert scans == [(c, manifest["model_version"]) for c in connections]


def test_paused_scan_does_not_block_health_history_or_an_independent_app(publication, monkeypatch):
    root, manifest = publication
    current = run_pipeline(root, customers=100, seed=2)["model_version"]
    previous = manifest["model_version"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    paused, resume, pinned = Event(), Event(), Event()
    original = integrity.cohort_rows
    check = api.check_filters

    def observe_filters(request, allowed):
        check(request, allowed)
        if request.query_params.get("model_version") == current:
            pinned.set()

    def pause_first(reader, release):
        if not paused.is_set():
            paused.set()
            assert resume.wait(10)
        return original(reader, release)

    monkeypatch.setattr(integrity, "cohort_rows", pause_first)
    monkeypatch.setattr(api, "check_filters", observe_filters)
    with TestClient(api.create_app(root)) as client, ThreadPoolExecutor(2) as pool:
        active = pool.submit(client.get, "/api/v1/workspace")
        try:
            assert paused.wait(10)
            assert client.get("/health").status_code == 200
            assert client.get("/api/v1/jobs").json()["publication_present"]
            queued = pool.submit(
                client.get, f"/api/v1/workspace?top_pct=20&model_version={current}"
            )
            assert pinned.wait(10)
            restore_release(root, previous, current)
            with TestClient(api.create_app(root)) as independent:
                assert independent.get("/ready").json()["model_version"] == previous
            assert not queued.done()
        finally:
            resume.set()
        assert active.result().json()["risk"]["model_version"] == current
        assert queued.result().status_code == 409
        assert client.get("/ready").json()["model_version"] == previous


def test_busy_post_inference_check_cannot_return_unverified_text(
    publication, monkeypatch, fake_inference
):
    root, _ = publication
    monkeypatch.setattr(api, "VERIFICATION_CAPACITY", 1)
    in_model, in_scan, release = Event(), Event(), Event()
    original = integrity.cohort_rows

    def finish_during_scan(**kwargs):
        in_model.set()
        assert in_scan.wait(5)
        return fake_inference(**kwargs)

    def hold_scan(conn, manifest):
        if in_model.is_set():
            in_scan.set()
            assert release.wait(10)
        return original(conn, manifest)

    monkeypatch.setattr(local_ai, "_request_model", finish_during_scan)
    monkeypatch.setattr(integrity, "cohort_rows", hold_scan)
    with TestClient(api.create_app(root)) as client, ThreadPoolExecutor(2) as pool:
        insight = pool.submit(
            client.post, "/api/v1/insights", headers={api.INSIGHT_HEADER: "generate"}
        )
        try:
            assert in_model.wait(5)
            ranking = pool.submit(client.get, "/api/v1/workspace")
            response = insight.result(timeout=5)
            assert response.status_code == 503 and response.headers["retry-after"] == "1"
            assert set(response.json()) == {"detail"}
        finally:
            release.set()
        assert ranking.result().status_code == 200
        assert client.get("/ready").status_code == 200


def test_slow_inference_does_not_reserve_a_verification_slot(
    publication, monkeypatch, fake_inference
):
    root, _ = publication
    paused, resume = Event(), Event()

    def wait_for_change(**kwargs):
        paused.set()
        assert resume.wait(10)
        return fake_inference(**kwargs)

    monkeypatch.setattr(local_ai, "_request_model", wait_for_change)
    with TestClient(api.create_app(root)) as client, ThreadPoolExecutor(1) as pool:
        response = pool.submit(
            client.post, "/api/v1/insights", headers={api.INSIGHT_HEADER: "generate"}
        )
        try:
            assert paused.wait(10)
            assert client.get("/ready").status_code == 200
            with sqlite3.connect(root / "artifacts/serving.sqlite") as writer:
                writer.execute("""UPDATE predictions SET churn_probability=0.5
                    WHERE rowid=(SELECT rowid FROM predictions ORDER BY churn_probability LIMIT 1)""")
            assert client.get("/api/v1/risk?limit=1").status_code == 503
            assert client.get("/api/v1/system-status").json()["publication_state"] == "unavailable"
        finally:
            resume.set()
        assert response.result().json()["reason"] == "publication_changed"
