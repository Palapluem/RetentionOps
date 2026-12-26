"""Only admitted requests may start a publication scan, even after clients retry."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from retentionops import api, integrity, local_ai


@pytest.mark.parametrize("capacity,wait", [(1, 30), (2, 0.01)], ids=["full", "expired"])
def test_overload_is_bounded_and_recovers_without_running_rejected_work(
    publication, monkeypatch, capacity, wait
):
    root, manifest = publication
    monkeypatch.setattr(api, "VERIFICATION_CAPACITY", capacity)
    monkeypatch.setattr(api, "VERIFICATION_WAIT_SECONDS", wait)
    started, finish = Event(), Event()
    scans = []
    original = integrity.cohort_rows

    def hold_first(conn, release):
        scans.append(release["model_version"])
        if len(scans) == 1:
            started.set()
            assert finish.wait(10)
        return original(conn, release)

    def no_inference(**_):
        pytest.fail("Rejected request must not start inference")

    monkeypatch.setattr(integrity, "cohort_rows", hold_first)
    monkeypatch.setattr(local_ai, "_request_model", no_inference)
    with TestClient(api.create_app(root)) as client, ThreadPoolExecutor(2) as pool:
        active = pool.submit(client.get, "/api/v1/workspace")
        try:
            assert started.wait(5)
            assert client.get("/health").status_code == 200
            assert client.get("/api/v1/jobs").json()["publication_present"]
            assert client.get("/api/v1/risk?top_pct=20").status_code == 422
            assert client.post("/api/v1/insights").status_code == 403
            for path in (
                "/ready",
                "/api/v1/workspace",
                "/api/v1/risk",
                "/api/v1/overview",
                "/api/v1/cohorts",
                "/api/v1/model-status",
                "/api/v1/customers/SYN-00001",
                "/api/v1/system-status",
                "/api/v1/insights",
            ):
                method = "POST" if path.endswith("insights") else "GET"
                request = pool.submit(
                    client.request, method, path, headers={api.INSIGHT_HEADER: "generate"}
                )
                response = request.result(timeout=3)
                assert response.status_code == 503
                assert response.headers["retry-after"] == "1"
                assert response.headers["cache-control"] == "no-store"
                assert set(response.json()) == {"detail"} and "busy" in response.json()["detail"]
            assert len(scans) == 1
        finally:
            finish.set()
        assert active.result().status_code == 200
        assert client.get("/ready").json()["model_version"] == manifest["model_version"]
        assert scans == [manifest["model_version"]] * 2


def test_read_failures_never_advise_capacity_retry_or_leak_slots(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "VERIFICATION_CAPACITY", 1)
    with TestClient(api.create_app(tmp_path)) as client:
        for _ in range(3):
            result = client.get("/ready")
            assert result.status_code == 503
            assert "retry-after" not in result.headers
        assert client.get("/api/v1/system-status").json()["publication_state"] == "empty"
        paths = client.get("/openapi.json").json()["paths"]
        for path, operations in paths.items():
            for operation in operations.values():
                error = operation["responses"].get("503", {})
                if path in ("/health", "/api/v1/jobs"):
                    assert "Retry-After" not in error.get("headers", {})
                else:
                    assert error["headers"]["Retry-After"]["schema"]["type"] == "integer"
                    schema = error["content"]["application/json"]["schema"]
                    assert schema["$ref"].endswith("/ErrorDetail")


def test_browser_and_error_responses_have_defensive_headers(tmp_path):
    with TestClient(api.create_app(tmp_path)) as client:
        for path in ["/", "/docs", "/health", "/ready", "/api/v1/risk?limit=0"]:
            response = client.get(path)
            assert response.headers["x-frame-options"] == "DENY"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["referrer-policy"] == "no-referrer"
            assert response.headers["cache-control"] == "no-store"
