"""Exercise actual error responses against the public API description."""

import pytest
from fastapi.testclient import TestClient

from retentionops.api import create_app

CUSTOMER = "/api/v1/customers/{customer_id}"
REVIEW = ("/api/v1/risk", "/api/v1/workspace")


def declared_schema(client, path, response):
    spec = client.get("/openapi.json").json()
    operation = spec["paths"][path][response.request.method.lower()]
    content = operation["responses"][str(response.status_code)]["content"]
    ref = content["application/json"]["schema"]["$ref"]
    return spec["components"]["schemas"][ref.split("/")[-1]]


@pytest.mark.parametrize(
    "path",
    [
        "/ready",
        "/api/v1/overview",
        *REVIEW,
        "/api/v1/cohorts",
        "/api/v1/model-status",
        CUSTOMER,
        "/api/v1/jobs",
    ],
)
def test_unavailable_reads_are_declared(tmp_path, path):
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts/serving.sqlite").write_bytes(b"not a database")
    client = TestClient(create_app(tmp_path))
    response = client.get(path.format(customer_id="SYN-00001"))
    assert response.status_code == 503
    schema = declared_schema(client, path, response)
    assert schema["required"] == ["detail"]
    assert schema["properties"]["detail"]["type"] == "string"
    assert isinstance(response.json()["detail"], str)


def test_insight_requires_exactly_one_generation_header(tmp_path):
    client = TestClient(create_app(tmp_path))
    path = "/api/v1/insights"
    name = "X-RetentionOps-Local-Insight"
    for headers in ([], [(name, "other")], [(name, "generate"), (name, "other")]):
        response = client.post(path, headers=headers)
        assert response.status_code == 403
        assert declared_schema(client, path, response)["properties"]["detail"]["type"] == "string"
    operation = client.get("/openapi.json").json()["paths"][path]["post"]
    (header,) = operation["parameters"]
    assert header["in"] == "header" and header["name"] == name
    assert header["required"] and header["schema"]["const"] == "generate"


def test_missing_and_stale_versions_have_distinct_contracts(publication):
    root, _ = publication
    client = TestClient(create_app(root))
    stale = "synthetic-logreg-" + "0" * 64
    for path in (*REVIEW, CUSTOMER):
        response = client.get(path.format(customer_id="SYN-00001"), params={"model_version": stale})
        assert response.status_code == (404 if path == CUSTOMER else 409)
        assert declared_schema(client, path, response)["properties"]["detail"]["type"] == "string"
        assert isinstance(response.json()["detail"], str)


@pytest.mark.parametrize("path", REVIEW)
def test_both_review_validation_shapes_are_declared(tmp_path, path):
    client = TestClient(create_app(tmp_path))
    for pct, kind in [(10, str), (11, list)]:
        response = client.get(path, params={"top_pct": pct})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], kind)
        alternatives = declared_schema(client, path, response)["properties"]["detail"]["anyOf"]
        assert {item["type"] for item in alternatives} == {"string", "array"}


def test_ambiguous_or_unknown_score_filters_never_select_a_queue(publication):
    root, manifest = publication
    client = TestClient(create_app(root))
    pin = "model_version=" + manifest["model_version"]
    for path in REVIEW:
        for query in (
            "top_pct=10&top_pct=20",
            "model_version=bad",
            "top_pcnt=10",
            "limit=1&limit=2",
        ):
            response = client.get(f"{path}?{query}&{pin}")
            assert response.status_code == 422
            assert "items" not in response.json()
    customer = CUSTOMER.format(customer_id="SYN-00001")
    for query in ("model_version=bad", "top_pct=10"):
        assert client.get(f"{customer}?{query}&{pin}").status_code == 422
