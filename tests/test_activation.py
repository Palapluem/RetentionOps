"""Publication postconditions and overlapping workspace reads on real SQLite connections."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from retentionops import serving
from retentionops.api import create_app
from retentionops.pipeline import run_pipeline
from retentionops.recovery import restore_release


def test_restore_committed_between_workspace_reads_appears_only_on_next_request(
    publication, monkeypatch
):
    root, first = publication
    previous = first["model_version"]
    current = run_pipeline(root, customers=100, seed=2)["model_version"]
    # WAL lets the second connection commit before the first connection finishes reading.
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    client = TestClient(create_app(root))
    path = "/api/v1/workspace"
    before = client.get(path).json()
    jobs = serving.jobs

    def restore_after_history(reader):
        history = jobs(reader)
        restore_release(root, previous, current)
        return history

    with monkeypatch.context() as patch:
        patch.setattr(serving, "jobs", restore_after_history)
        assert client.get(path).json() == before
    after = client.get(path).json()
    assert after["risk"]["model_version"] == after["overview"]["model_version"] == previous
    assert after["status"]["runs"][0]["model_version"] == previous
    assert after["risk"]["total"] == 150
    assert client.get(path, params={"model_version": current}).status_code == 409


@pytest.mark.parametrize("operation", ["publish", "restore"])
@pytest.mark.parametrize("damage", ["pointer", "completion", "explanations"])
def test_success_must_survive_the_final_writer_statement(publication, operation, damage):
    root, first = publication
    original = first["model_version"]
    current = run_pipeline(root, customers=100, seed=2)["model_version"]
    client = TestClient(create_app(root))
    before = client.get("/api/v1/risk").json()
    db = root / "artifacts/serving.sqlite"
    action = {
        "pointer": "DELETE FROM active_release WHERE slot=1;",
        "completion": "UPDATE pipeline_runs SET output_rows=0 WHERE run_id=NEW.run_id;",
        "explanations": "DELETE FROM score_explanations WHERE model_version=NEW.model_version;",
    }[damage]
    with sqlite3.connect(db) as conn:
        conn.execute(f"""CREATE TRIGGER damage_completion AFTER UPDATE OF state ON pipeline_runs
                         WHEN NEW.state='succeeded' BEGIN {action} END""")

    def attempt():
        if operation == "restore":
            restore_release(root, original, current)
        else:
            run_pipeline(root, customers=150, seed=98)

    with pytest.raises(sqlite3.IntegrityError):
        attempt()
    assert client.get("/api/v1/risk").json() == before
    failed = client.get("/api/v1/jobs").json()["items"][0]
    assert failed["state"] == "failed" and failed["output_rows"] is None
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0] == 2
        conn.execute("DROP TRIGGER damage_completion")
    attempt()
    active = client.get("/ready").json()["model_version"]
    assert active != current
    if operation == "restore":
        assert active == original
    job = client.get("/api/v1/jobs").json()["items"][0]
    assert job["state"] == "succeeded" and job["model_version"] == active
    assert job["output_rows"] == 150
