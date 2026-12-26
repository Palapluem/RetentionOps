import io
import json
import sqlite3
import urllib.request
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient

from retentionops import local_ai
from retentionops.api import create_app
from retentionops.pipeline import run_event_pipeline, run_pipeline
from retentionops.serving import data_quality
from retentionops.storage import active_manifest, read_connection

INSIGHT_HEADERS = {"X-RetentionOps-Local-Insight": "generate"}
AGGREGATE_FACT_FIELDS = {
    "data_mode",
    "source_kind",
    "source_coverage_status",
    "source_complete_through",
    "evaluation_freeze",
    "score_cutoff",
    "source_rows",
    "eligible_rows",
    "excluded_rows",
    "feature_rows",
    "scored_rows",
    "reconciliation_status",
    "label_maturity_status",
    "test_cohort_rows",
    "test_churned",
    "test_churn_rate",
    "validation_average_precision",
    "test_average_precision",
    "baseline_average_precision",
    "test_brier",
    "review_capacity",
    "captured_churners",
    "recall_at_10pct",
}


def _stub_ollama_transport(monkeypatch, response_bytes, status=b'{"cloud":{"disabled":true}}'):
    captured = {"calls": []}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, size):
            if captured["url"].endswith("/api/status"):
                assert size == 4097
                return status
            captured["read_limit"] = size
            return response_bytes

    class Opener:
        def open(self, request, timeout):
            captured["url"] = request.full_url
            captured["calls"].append((request.get_method(), request.full_url))
            if request.full_url.endswith("/api/status"):
                assert request.data is None and timeout == 2
                return Response()
            captured["timeout"] = timeout
            captured["body"] = json.loads(request.data)
            return Response()

    monkeypatch.setattr(local_ai.urllib.request, "build_opener", lambda *_args: Opener())
    return captured


@pytest.fixture(autouse=True)
def reset_insight_cooldown(monkeypatch):
    monkeypatch.setattr(local_ai, "_LAST_INFERENCE_AT", 0.0)


def _event_publication(tmp_path):
    return run_event_pipeline(tmp_path, customers=50)


def test_event_quality_summary_reconciles_counts_and_maturity(tmp_path):
    manifest = _event_publication(tmp_path)
    with read_connection(tmp_path) as conn:
        summary = data_quality(conn, active_manifest(conn))

    assert summary.source_kind == "event_derived"
    assert summary.source_event_revisions == manifest["source"]["events"]["rows"]
    assert summary.eligible_rows == manifest["source"]["quality"]["eligible_rows"]
    assert summary.excluded_rows == manifest["source"]["quality"]["excluded_no_known_subscription"]
    assert summary.candidate_opportunities == summary.eligible_rows + summary.excluded_rows
    assert summary.feature_rows == summary.eligible_rows
    assert summary.scored_rows == summary.test_cohort_rows
    assert summary.source_coverage_status == "verified"
    assert summary.source_complete_through >= summary.evaluation_freeze
    assert summary.label_maturity_status == "verified"
    assert sum(cohort.eligible for cohort in summary.cohorts) == summary.feature_rows


def test_snapshot_quality_summary_does_not_invent_source_watermark(publication):
    root, _ = publication
    with read_connection(root) as conn:
        summary = data_quality(conn, active_manifest(conn))

    assert summary.source_kind == "snapshot"
    assert summary.source_coverage_status == "not_declared"
    assert summary.source_complete_through is None
    assert summary.excluded_rows is None
    assert summary.eligible_rows == summary.feature_rows


def test_local_ai_payload_contains_only_allowlisted_aggregate_facts(publication, monkeypatch):
    root, _ = publication
    captured = {}

    def choose(**kwargs):
        captured.update(kwargs)
        return {
            "observation_ids": ["publication_reconciled", "test_cohort_mature"],
            "next_step": "review_cohort_denominators",
        }

    monkeypatch.setattr(local_ai, "_request_model", choose)
    response = TestClient(create_app(root)).post(
        "/api/v1/insights",
        json={"customer_id": "SYN-00001", "prompt": "private"},
        headers=INSIGHT_HEADERS,
    )

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "ready"
    assert result["advisory_only"] is True
    assert result["model_version"] is not None
    assert result["source_release_id"] is not None
    assert "customer_id" not in json.dumps(captured["facts"])
    assert "SYN-" not in json.dumps(captured["facts"])
    assert "private" not in json.dumps(captured["facts"])
    assert "model_version" not in captured["facts"]
    assert "source_release_id" not in captured["facts"]
    assert set(captured["facts"]) == AGGREGATE_FACT_FIELDS


def test_serialized_local_request_contains_only_aggregate_facts(publication, monkeypatch):
    root, _ = publication
    with read_connection(root) as conn:
        summary = data_quality(conn, active_manifest(conn))
    facts = local_ai._facts(summary)
    observations = local_ai._observation_ids(summary)
    next_steps = local_ai._next_step_ids(summary)
    content = json.dumps(
        {
            "observation_ids": ["test_cohort_mature"],
            "next_step": "review_cohort_denominators",
        }
    )
    raw_response = json.dumps(
        {"done": True, "message": {"role": "assistant", "content": content}}
    ).encode()
    captured = _stub_ollama_transport(monkeypatch, raw_response)
    selected = local_ai._request_model(
        base_url="http://127.0.0.1:11434",
        model="qwen3:4b-instruct",
        facts=facts,
        observations=observations,
        next_steps=next_steps,
    )

    sent = json.loads(captured["body"]["messages"][1]["content"])
    assert captured["calls"] == [
        ("GET", "http://127.0.0.1:11434/api/status"),
        ("POST", "http://127.0.0.1:11434/api/chat"),
    ]
    assert captured["body"]["model"] == "qwen3:4b-instruct:local"
    assert "tools" not in captured["body"]
    assert captured["timeout"] == 45
    assert captured["read_limit"] == 16_385
    assert captured["body"]["stream"] is False
    assert captured["body"]["format"]["additionalProperties"] is False
    assert captured["body"]["format"]["properties"]["observation_ids"]["minItems"] == 1
    assert sent["aggregate_facts"] == facts
    assert set(sent["aggregate_facts"]) == AGGREGATE_FACT_FIELDS
    assert "customer_id" not in captured["body"]["messages"][1]["content"]
    assert "SYN-" not in captured["body"]["messages"][1]["content"]
    assert selected["observation_ids"] == ["test_cohort_mature"]


@pytest.mark.parametrize(
    ("error", "expected_reason"),
    [
        (URLError("connection refused"), "runtime_unavailable"),
        (
            HTTPError("http://127.0.0.1:11434/api/chat", 404, "missing", {}, None),
            "model_not_installed",
        ),
        (TimeoutError(), "timeout"),
        (ValueError("invalid model response"), "invalid_response"),
    ],
)
def test_local_insight_maps_runtime_failures(publication, monkeypatch, error, expected_reason):
    root, _ = publication

    def fail(**_kwargs):
        raise error

    monkeypatch.setattr(local_ai, "_request_model", fail)
    response = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS)

    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"
    assert response.json()["reason"] == expected_reason


@pytest.mark.parametrize("raw", [b"not-json", b"x" * 16_385])
def test_local_insight_rejects_malformed_or_oversized_runtime_response(
    publication, monkeypatch, raw
):
    root, _ = publication

    _stub_ollama_transport(monkeypatch, raw)
    response = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS)

    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"
    assert response.json()["reason"] == "invalid_response"


@pytest.mark.parametrize("runtime_url", ["https://example.com:11434", "http://ollama:11434"])
def test_local_ai_requires_no_publication_or_external_runtime(
    publication, monkeypatch, runtime_url
):
    root, _ = publication
    called = False

    def unexpected(**kwargs):
        nonlocal called
        called = True
        raise AssertionError("Unsafe runtime must not be called")

    monkeypatch.setattr(local_ai, "_request_model", unexpected)
    monkeypatch.setenv("RETENTIONOPS_OLLAMA_URL", runtime_url)
    response = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS)

    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"
    assert response.json()["reason"] == "unsafe_runtime_url"
    assert called is False


def test_insight_api_requires_the_fixed_same_origin_action_header(publication, monkeypatch):
    root, _ = publication
    called = False

    def unexpected(**kwargs):
        nonlocal called
        called = True
        raise AssertionError("Missing action header must not invoke the model")

    monkeypatch.setattr(local_ai, "_request_model", unexpected)
    response = TestClient(create_app(root)).post("/api/v1/insights")

    assert response.status_code == 403
    assert called is False


def test_local_inference_cooldown_limits_repeated_calls(publication, monkeypatch):
    root, _ = publication
    calls = 0

    def choose(**kwargs):
        nonlocal calls
        calls += 1
        return {
            "observation_ids": ["publication_reconciled"],
            "next_step": "review_cohort_denominators",
        }

    monkeypatch.setattr(local_ai, "_request_model", choose)
    client = TestClient(create_app(root))
    first = client.post("/api/v1/insights", headers=INSIGHT_HEADERS)
    second = client.post("/api/v1/insights", headers=INSIGHT_HEADERS)

    assert first.json()["status"] == "ready"
    assert second.json()["reason"] == "rate_limited"
    assert calls == 1


def test_insight_without_release_does_not_create_database(tmp_path, monkeypatch):
    called = False

    def unexpected(**kwargs):
        nonlocal called
        called = True
        raise AssertionError("No model call is allowed before publication")

    monkeypatch.setattr(local_ai, "_request_model", unexpected)
    response = TestClient(create_app(tmp_path)).post("/api/v1/insights", headers=INSIGHT_HEADERS)

    assert response.status_code == 200
    assert response.json()["reason"] == "no_publication"
    assert called is False
    assert not (tmp_path / "artifacts/serving.sqlite").exists()


def test_corrupt_publication_does_not_look_like_an_empty_release(tmp_path, monkeypatch):
    database = tmp_path / "artifacts/serving.sqlite"
    database.parent.mkdir()
    database.write_bytes(b"not a database")

    def unexpected(**kwargs):
        raise AssertionError("Model call must not run")

    monkeypatch.setattr(local_ai, "_request_model", unexpected)

    response = TestClient(create_app(tmp_path)).post("/api/v1/insights", headers=INSIGHT_HEADERS)

    assert response.status_code == 200
    assert response.json()["reason"] == "publication_unavailable"


def test_local_model_response_is_schema_and_allowlist_validated(publication, monkeypatch):
    root, _ = publication

    def unsupported(**kwargs):
        return {"observation_ids": ["invented_claim"], "next_step": "review_cohort_denominators"}

    monkeypatch.setattr(local_ai, "_request_model", unsupported)
    response = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS)

    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"
    assert response.json()["reason"] == "invalid_response"


@pytest.mark.parametrize("change", ["switch", "corruption"])
def test_discard_insight_if_publication_changes_during_inference(publication, monkeypatch, change):
    root, original = publication

    def choose(**kwargs):
        if change == "switch":
            run_pipeline(root, customers=100, seed=2)
        else:
            with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
                conn.execute("UPDATE predictions SET churn_probability=churn_probability/2")
        return {
            "observation_ids": ["test_cohort_mature"],
            "next_step": "review_cohort_denominators",
        }

    monkeypatch.setattr(local_ai, "_request_model", choose)
    client = TestClient(create_app(root))
    result = client.post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    assert result["status"] == "unavailable"
    assert result["reason"] == "publication_changed"
    assert result["observations"] == []
    assert result["model_version"] is result["next_step"] is None
    assert original["model_version"] not in json.dumps(result)
    assert client.get("/ready").status_code == (200 if change == "switch" else 503)


@pytest.mark.parametrize("ids", [[], ["test_cohort_mature"] * 2, ["publication_reconciled"] * 3])
def test_insight_requires_one_or_two_distinct_observations(publication, monkeypatch, ids):
    root, _ = publication
    content = json.dumps({"observation_ids": ids, "next_step": "review_cohort_denominators"})
    _stub_ollama_transport(
        monkeypatch,
        json.dumps({"done": True, "message": {"role": "assistant", "content": content}}).encode(),
    )
    result = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    assert result["reason"] == "invalid_response"
    assert result["observations"] == []


@pytest.mark.parametrize(
    "status",
    [
        b'{"cloud":{"disabled":false}}',
        b'{"cloud":{"disabled":1}}',
        b'{"cloud":{"disabled":"true"}}',
        b'{"cloud":{"disabled":false,"disabled":true}}',
        b"{}",
        b"null",
        b"malformed",
        b" " * 4096 + b'{"cloud":{"disabled":true}}',
    ],
)
def test_no_prompt_without_positive_local_only_status(publication, monkeypatch, status):
    root, _ = publication
    captured = _stub_ollama_transport(monkeypatch, b"{}", status)
    client = TestClient(create_app(root))
    result = client.post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    assert captured["calls"] == [("GET", "http://127.0.0.1:11434/api/status")]
    assert result["reason"] == "local_only_unverified"
    assert client.get("/ready").status_code == 200


@pytest.mark.parametrize(
    "defect", ["envelope", "selection", "remote", "tool", "partial", "role", "error"]
)
def test_ambiguous_or_nonlocal_model_reply_is_discarded(publication, monkeypatch, defect):
    root, _ = publication
    selection = (
        '{"observation_ids":["test_cohort_mature"],"next_step":"review_cohort_denominators"}'
    )
    if defect == "selection":
        selection = r'{"next\u005fstep":"other",' + selection[1:]
    message = {"role": "assistant", "content": selection}
    reply = {"done": True, "message": message}
    if defect == "remote":
        reply["remote_host"] = "redacted"
    if defect == "tool":
        message["tool_calls"] = [{}]
    if defect == "partial":
        reply["done"] = False
    if defect == "role":
        message["role"] = "user"
    if defect == "error":
        reply["error"] = "redacted"
    raw = json.dumps(reply)
    if defect == "envelope":
        raw = '{"message":{},' + raw[1:]
    _stub_ollama_transport(monkeypatch, raw.encode())
    result = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    assert result["reason"] == "invalid_response"
    assert result["observations"] == []


@pytest.mark.parametrize(
    "name", ["demo:cloud", "demo:v1-cloud", "demo:cloud:local", "demo:local:local"]
)
def test_unsafe_model_source_fails_before_transport(publication, monkeypatch, name):
    root, _ = publication
    monkeypatch.setenv("RETENTIONOPS_OLLAMA_MODEL", name)
    captured = _stub_ollama_transport(monkeypatch, b"{}")
    result = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    assert result["reason"] == "unsafe_runtime_url"
    assert captured["calls"] == []


def test_daemon_status_is_not_cached_between_generations(publication, monkeypatch):
    root, _ = publication
    client = TestClient(create_app(root))
    monkeypatch.setenv("RETENTIONOPS_OLLAMA_MODEL", "example:v1:local")
    selection = {
        "observation_ids": ["test_cohort_mature"],
        "next_step": "review_cohort_denominators",
    }
    reply = {"done": True, "message": {"role": "assistant", "content": json.dumps(selection)}}
    first = _stub_ollama_transport(monkeypatch, json.dumps(reply).encode())
    assert client.post("/api/v1/insights", headers=INSIGHT_HEADERS).json()["status"] == "ready"
    assert first["body"]["model"] == "example:v1:local"
    monkeypatch.setattr(local_ai, "_LAST_INFERENCE_AT", 0.0)
    changed = _stub_ollama_transport(monkeypatch, b"{}", b'{"cloud":{"disabled":false}}')
    result = client.post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    assert result["reason"] == "local_only_unverified"
    assert changed["calls"] == [("GET", "http://127.0.0.1:11434/api/status")]


def test_status_not_supported_is_not_a_missing_model(publication, monkeypatch):
    root, _ = publication

    def missing(handler, request):
        assert request.get_method() == "GET"
        raise HTTPError(request.full_url, 404, "missing", {}, None)

    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", missing)
    result = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    assert result["reason"] == "local_only_unverified"


def test_insight_outcome_log_excludes_prompt_and_raw_response(publication, monkeypatch, caplog):
    root, _ = publication
    _stub_ollama_transport(monkeypatch, b"not-public-model-output")
    with caplog.at_level("INFO", logger="retentionops.api"):
        client = TestClient(create_app(root))
        client.post("/api/v1/insights", headers=INSIGHT_HEADERS, json={"prompt": "private"})
        client.post("/api/v1/insights")
        client.post("/api/v1/insights", headers=INSIGHT_HEADERS)
    assert [r.getMessage() for r in caplog.records if r.name == "retentionops.api"] == [
        "Local insight outcome=invalid_response",
        "Local insight outcome=http_403",
        "Local insight outcome=rate_limited",
    ]


@pytest.mark.parametrize("stage", ["status", "chat"])
def test_loopback_model_cannot_redirect_the_request(publication, monkeypatch, stage):
    root, _ = publication
    calls = []

    def redirect(handler, request):
        calls.append(request.full_url)
        headers = Message()
        if stage == "chat" and request.full_url.endswith("/api/status"):
            response = urllib.response.addinfourl(
                io.BytesIO(b'{"cloud":{"disabled":true}}'), headers, request.full_url, 200
            )
            response.msg = "OK"
            return response
        headers["Location"] = "http://127.0.0.1:11434/other"
        response = urllib.response.addinfourl(io.BytesIO(), headers, request.full_url, 302)
        response.msg = "Found"
        return response

    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", redirect)
    result = TestClient(create_app(root)).post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    expected = ["http://127.0.0.1:11434/api/status"]
    if stage == "chat":
        expected.append("http://127.0.0.1:11434/api/chat")
    assert calls == expected
    assert result["reason"] == "runtime_unavailable"


def test_capture_uses_verified_counts_and_only_available_comparisons(publication, monkeypatch):
    root, manifest = publication
    client = TestClient(create_app(root))
    summary = client.get("/api/v1/system-status").json()["quality_summary"]

    def choose(**kwargs):
        assert "top_decile_capture" in kwargs["observations"]
        assert "compare_validation_and_holdout" in kwargs["next_steps"]
        return {
            "observation_ids": ["top_decile_capture"],
            "next_step": "compare_validation_and_holdout",
        }

    monkeypatch.setattr(local_ai, "_request_model", choose)
    result = client.post("/api/v1/insights", headers=INSIGHT_HEADERS).json()
    assert result["next_step_id"] == "compare_validation_and_holdout"
    assert result["observations"][0]["text"] == (
        f"The {summary['review_capacity']} highest scores include "
        f"{summary['captured_churners']} of {summary['test_churned']} churners "
        f"in the synthetic test cohort ({summary['recall_at_10pct']:.1%} recall)."
    )
    selection = manifest["selection"]
    selected = next(
        row
        for row in selection["candidates"]
        if row["candidate"] == selection["selected_candidate"]
    )
    assert summary["validation_average_precision"] == selected["average_precision"]
    with read_connection(root) as conn:
        legacy = data_quality(conn, active_manifest(conn)).model_copy(
            update={"validation_average_precision": None}
        )
    assert "compare_validation_and_holdout" not in local_ai._next_step_ids(legacy)


def test_verified_event_coverage_observation_uses_release_dates(tmp_path, monkeypatch):
    manifest = _event_publication(tmp_path)

    def choose(**kwargs):
        assert "event_coverage_verified" in kwargs["observations"]
        return {
            "observation_ids": ["event_coverage_verified"],
            "next_step": "review_cohort_denominators",
        }

    monkeypatch.setattr(local_ai, "_request_model", choose)
    response = TestClient(create_app(tmp_path)).post("/api/v1/insights", headers=INSIGHT_HEADERS)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert manifest["source"]["events"]["complete_through"] in body["observations"][0]["text"]
    assert manifest["evaluation_freeze"] in body["observations"][0]["text"]
