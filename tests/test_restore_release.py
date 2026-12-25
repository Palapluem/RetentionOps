"""Exercise operator rollback across the CLI, SQLite transaction and read-only API."""

import json
import sqlite3
import sys

import joblib
import pytest
from fastapi.testclient import TestClient

from retentionops import pipeline
from retentionops.api import create_app
from retentionops.cli import main
from retentionops.data import sha256_file
from retentionops.recovery import list_releases, restore_release
from retentionops.storage import read_connection


def immutable_rows(root):
    with read_connection(root) as conn:
        return {
            table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in ("releases", "predictions", "feature_snapshots")
        }


def test_cli_restores_exact_event_publication_without_model_loading(tmp_path, monkeypatch, capsys):
    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["retentionops", *args, "--root", str(tmp_path)])
        main()
        return json.loads(capsys.readouterr().out)

    assert cli("releases") == {"active_model_version": None, "releases": []}
    assert not (tmp_path / "artifacts").exists()
    first = pipeline.run_event_pipeline(tmp_path, customers=100)
    target = first["model_version"]
    client = TestClient(create_app(tmp_path))
    before = client.get("/api/v1/workspace?limit=100").json()
    current = pipeline.run_pipeline(tmp_path, customers=100, seed=2)["model_version"]
    database = tmp_path / "artifacts/serving.sqlite"
    original = immutable_rows(tmp_path)
    checksum = sha256_file(database)

    def forbidden(*args, **kwargs):
        pytest.fail("Recovery must not fit or deserialize a model")

    monkeypatch.setattr(joblib, "load", forbidden)
    monkeypatch.setattr(pipeline, "train_selected", forbidden)
    report = cli("releases")
    assert report["active_model_version"] == current
    assert [(r["model_version"], r["state"]) for r in report["releases"]] == [
        (current, "verified"),
        (target, "verified"),
    ]
    assert sha256_file(database) == checksum
    command = ["restore-release", "--model-version", target]
    with pytest.raises(SystemExit, match="2"):
        cli(*command)
    assert "--expected-active" in capsys.readouterr().err
    with pytest.raises(SystemExit, match="1"):
        cli(*command, "--expected-active", target)
    assert "Active release changed" in capsys.readouterr().err
    assert client.get("/ready").json()["model_version"] == current
    result = cli(*command, "--expected-active", current)
    assert result["previous_model_version"] == current
    assert result["model_version"] == target
    assert immutable_rows(tmp_path) == original
    after = client.get("/api/v1/workspace?limit=100").json()
    runs = after["status"].pop("runs")
    before["status"].pop("runs")
    assert after == before
    assert runs[0]["run_id"] == result["run_id"]
    assert runs[0]["model_version"] == target
    assert runs[0]["output_rows"] == result["scored_rows"] == 100
    assert [(r["mode"], r["state"]) for r in runs[:2]] == [
        ("restore-release", "succeeded"),
        ("restore-release", "failed"),
    ]


@pytest.mark.parametrize(
    ("defect", "state"),
    [
        ("score", "invalid_publication"),
        ("feature", "invalid_publication"),
        ("model", "artifact_mismatch"),
        ("missing", "artifact_missing"),
        ("symlink", "artifact_unavailable"),
        ("manifest", "manifest_mismatch"),
        ("malformed", "manifest_unavailable"),
    ],
)
def test_restore_rechecks_target_after_inspection(publication, defect, state):
    root, manifest = publication
    target = manifest["model_version"]
    current = pipeline.run_pipeline(root, customers=100, seed=2)["model_version"]
    assert list_releases(root)["releases"][1]["state"] == "verified"
    directory = root / "artifacts/models" / target
    model = directory / "model.joblib"
    if defect == "model":
        model.write_bytes(b"corrupt")
    elif defect == "missing":
        model.unlink()
    elif defect == "symlink":
        other = model.rename(directory / "other")
        model.symlink_to(other)
    elif defect in {"manifest", "malformed"}:
        (directory / "manifest.json").write_text("{}" if defect == "manifest" else "bad")
    else:
        with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
            if defect == "score":
                conn.execute(
                    "UPDATE predictions SET churn_probability=churn_probability/2 "
                    "WHERE model_version=? AND customer_id='SYN-00001'",
                    (target,),
                )
            else:
                conn.execute(
                    "UPDATE feature_snapshots SET snapshot=json_set(snapshot,'$.monthly_fee',32.5) "
                    "WHERE model_version=? AND customer_id='SYN-00001'",
                    (target,),
                )
        client = TestClient(create_app(root))
        assert client.get(f"/api/v1/customers/SYN-00002?model_version={target}").status_code == 503
    before = immutable_rows(root)
    with pytest.raises(ValueError, match=state):
        restore_release(root, target, current)
    assert immutable_rows(root) == before
    report = list_releases(root)
    assert report["releases"][1] == {"model_version": target, "state": state}
    status = TestClient(create_app(root)).get("/api/v1/system-status").json()
    assert status["active_release"]["model_version"] == current
    assert status["runs"][0]["state"] == "failed"
    assert status["runs"][0]["output_rows"] is None


def test_corrupt_active_release_does_not_prevent_recovery(publication):
    root, first = publication
    current = pipeline.run_pipeline(root, customers=100, seed=2)["model_version"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute("UPDATE releases SET manifest='malformed' WHERE model_version=?", (current,))
    client = TestClient(create_app(root))
    assert client.get("/ready").status_code == 503
    report = list_releases(root)
    assert report["active_model_version"] == current
    assert [item["state"] for item in report["releases"]] == ["invalid_publication", "verified"]
    restore_release(root, first["model_version"], current)
    assert client.get("/ready").json()["model_version"] == first["model_version"]


@pytest.mark.parametrize("failure", ["abort", "skip_success", "skip_pointer"])
def test_failed_success_record_rolls_back_pointer(publication, failure):
    root, first = publication
    current = pipeline.run_pipeline(root, customers=100, seed=2)["model_version"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        if failure == "skip_pointer":
            conn.execute("""CREATE TRIGGER refuse_pointer BEFORE UPDATE ON active_release
                            BEGIN SELECT RAISE(IGNORE); END""")
        elif failure == "skip_success":
            conn.execute("""CREATE TRIGGER skip_success BEFORE UPDATE ON pipeline_runs
                            WHEN NEW.state='succeeded' BEGIN SELECT RAISE(IGNORE); END""")
        else:
            conn.execute("""CREATE TRIGGER refuse_success BEFORE UPDATE ON pipeline_runs
                            WHEN NEW.state='succeeded' BEGIN SELECT RAISE(ABORT, 'failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        restore_release(root, first["model_version"], current)
    status = TestClient(create_app(root)).get("/api/v1/system-status").json()
    assert status["active_release"]["model_version"] == current
    assert status["runs"][0]["state"] == "failed"
    assert status["runs"][0]["error_type"] == "IntegrityError"


def test_unknown_and_already_active_targets_are_not_successful(publication):
    root, first = publication
    current = first["model_version"]
    with pytest.raises(ValueError, match="not_found"):
        restore_release(root, "synthetic-logreg-" + "0" * 64, current)
    with pytest.raises(ValueError, match="already active"):
        restore_release(root, current, current)
    assert list_releases(root)["active_model_version"] == current
