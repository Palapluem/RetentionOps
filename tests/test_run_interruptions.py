"""Record catchable interruptions without changing the published release."""

import select
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from retentionops import cli, pipeline, storage
from retentionops.api import create_app
from retentionops.runs import complete_source_stage, tracked_run


def test_failed_directory_creation_does_not_create_database(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "artifacts").mkdir()
    original_mkdir = Path.mkdir
    failure = PermissionError("injected directory creation failure")

    def fail_artifacts_directory(path, *args, **kwargs):
        if path == root / "artifacts":
            raise failure
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", fail_artifacts_directory)
    with pytest.raises(PermissionError) as raised:
        with tracked_run(root, "events"):
            pytest.fail("an attempt cannot start without its artifact directory")
    assert raised.value is failure
    assert not (root / "artifacts" / "serving.sqlite").exists()


def test_ignored_attempt_start_prevents_source_output(publication, monkeypatch, capsys):
    root, _ = publication
    output = root / "incoming.jsonl"
    client = TestClient(create_app(root))
    history = client.get("/api/v1/jobs").json()
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute("""CREATE TRIGGER skip_start BEFORE INSERT ON pipeline_runs
                        BEGIN SELECT RAISE(IGNORE); END""")
    monkeypatch.setattr(
        sys,
        "argv",
        ["retentionops", "generate-events", "--root", str(root), "--output", str(output)],
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert not output.exists()
    assert capsys.readouterr().out == ""
    assert client.get("/api/v1/jobs").json() == history


def test_source_completion_does_not_recreate_a_missing_database(tmp_path):
    database = tmp_path / "artifacts/serving.sqlite"
    with pytest.raises(sqlite3.OperationalError), tracked_run(tmp_path, "source-intake") as run_id:
        database.rename(tmp_path / "original.sqlite")
        complete_source_stage(tmp_path, run_id, 1)
    assert (tmp_path / "original.sqlite").is_file()
    assert not database.exists()


def test_source_completion_cannot_finish_a_model_or_already_finished_attempt(tmp_path):
    with tracked_run(tmp_path, "events") as run_id:
        with pytest.raises(ValueError, match="running source stage"):
            complete_source_stage(tmp_path, run_id, 5)
    with tracked_run(tmp_path, "source-intake") as run_id:
        complete_source_stage(tmp_path, run_id, 5)
        with pytest.raises(ValueError, match="running source stage"):
            complete_source_stage(tmp_path, run_id, 10)
    jobs = TestClient(create_app(tmp_path)).get("/api/v1/jobs").json()
    assert jobs["items"][0]["output_rows"] == 5
    assert jobs["unfinished"]["oldest_mode"] == "events"


def test_ignored_failure_update_leaves_a_visible_unfinished_attempt(tmp_path, caplog):
    failure = ValueError("invalid synthetic input")
    with pytest.raises(ValueError) as raised, tracked_run(tmp_path, "source-intake") as run_id:
        with sqlite3.connect(tmp_path / "artifacts/serving.sqlite") as conn:
            conn.execute("""CREATE TRIGGER skip_failure BEFORE UPDATE ON pipeline_runs
                            WHEN NEW.state='failed' BEGIN SELECT RAISE(IGNORE); END""")
        raise failure
    assert raised.value is failure
    assert "Could not persist failed job status" in caplog.text
    with tracked_run(tmp_path, "source-intake") as retry:
        complete_source_stage(tmp_path, retry, 5)
    jobs = TestClient(create_app(tmp_path)).get("/api/v1/jobs").json()
    assert jobs["unfinished"]["oldest_run_id"] == run_id
    assert jobs["items"][0]["state"] == "succeeded"


def test_failure_report_path_error_does_not_mask_original_error(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    failure = PermissionError("original startup failure")

    def fail_mkdir(*args, **kwargs):
        raise failure

    def fail_resolve(*args, **kwargs):
        raise OSError("failure-report path unavailable")

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)
    monkeypatch.setattr(Path, "resolve", fail_resolve)
    with pytest.raises(PermissionError) as raised:
        with tracked_run(root, "events"):
            pytest.fail("an attempt cannot start without its artifact directory")
    assert raised.value is failure


def test_symlink_loop_during_failure_reporting_preserves_original_error(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True)
    database = artifacts / "serving.sqlite"
    database.symlink_to("serving.sqlite")
    original_connect = sqlite3.connect
    failures = []

    def observe_connect(*args, **kwargs):
        try:
            return original_connect(*args, **kwargs)
        except sqlite3.OperationalError as exc:
            failures.append(exc)
            raise

    monkeypatch.setattr(sqlite3, "connect", observe_connect)
    with pytest.raises(sqlite3.OperationalError) as raised:
        with tracked_run(root, "events"):
            pytest.fail("an attempt cannot start with a cyclic database symlink")
    assert failures
    assert raised.value is failures[0]
    assert database.is_symlink()
    assert database.readlink() == Path("serving.sqlite")


@pytest.mark.parametrize("exception_type", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("phase", ["before_commit", "after_commit"])
def test_interruption_during_attempt_creation_preserves_publication(
    publication, monkeypatch, exception_type, phase
):
    root, manifest = publication
    client = TestClient(create_app(root))
    before_risk = client.get("/api/v1/risk?limit=5").json()
    before_runs = client.get("/api/v1/system-status").json()["runs"]
    interruption = exception_type("during attempt creation")
    original_connect = sqlite3.connect
    first_connection = True

    class InterruptedConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            result = super().execute(sql, parameters)
            if phase == "before_commit" and sql.startswith("INSERT INTO pipeline_runs"):
                raise interruption
            return result

        def __exit__(self, exc_type, exc_value, traceback):
            result = super().__exit__(exc_type, exc_value, traceback)
            if phase == "after_commit" and exc_type is None:
                raise interruption
            return result

    def interrupted_connect(*args, **kwargs):
        nonlocal first_connection
        if first_connection:
            first_connection = False
            return original_connect(*args, **kwargs, factory=InterruptedConnection)
        return original_connect(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", interrupted_connect)
        with pytest.raises(exception_type) as raised:
            pipeline.run_pipeline(root, customers=100, seed=2)
    assert raised.value is interruption

    status = client.get("/api/v1/system-status").json()
    assert client.get("/ready").status_code == 200
    assert status["active_release"]["model_version"] == manifest["model_version"]
    assert client.get("/api/v1/risk?limit=5").json() == before_risk
    if phase == "after_commit":
        assert status["runs"][0]["state"] == "failed"
        assert status["runs"][0]["error_type"] == exception_type.__name__
        assert status["runs"][0]["model_version"] is None
        assert status["runs"][1:] == before_runs
    else:
        assert status["runs"] == before_runs


@pytest.mark.parametrize("exception_type", [KeyboardInterrupt, SystemExit])
def test_interrupted_model_run_preserves_published_release(
    publication, monkeypatch, exception_type
):
    root, manifest = publication
    client = TestClient(create_app(root))
    before = client.get("/api/v1/risk?limit=5").json()
    interruption = exception_type("interrupted test")

    def interrupt_source(*args, **kwargs):
        raise interruption

    monkeypatch.setattr(pipeline, "generate_snapshots", interrupt_source)
    with pytest.raises(exception_type) as raised:
        pipeline.run_pipeline(root, customers=100, seed=2)
    assert raised.value is interruption

    status = client.get("/api/v1/system-status").json()
    assert client.get("/ready").status_code == 200
    assert status["active_release"]["model_version"] == manifest["model_version"]
    assert client.get("/api/v1/risk?limit=5").json() == before
    attempt = status["runs"][0]
    assert attempt["mode"] == "snapshots"
    assert attempt["state"] == "failed"
    assert attempt["error_type"] == exception_type.__name__
    assert attempt["finished_at"] is not None
    assert attempt["elapsed_seconds"] >= 0
    assert attempt["model_version"] is None


@pytest.mark.parametrize("exception_type", [KeyboardInterrupt, SystemExit])
def test_interrupted_source_generation_records_failure(publication, monkeypatch, exception_type):
    root, manifest = publication
    output = root / "incoming.jsonl"
    interruption = exception_type("interrupted source")

    def interrupt_generation(*args, **kwargs):
        raise interruption

    monkeypatch.setattr(cli, "generate_events", interrupt_generation)
    monkeypatch.setattr(
        sys,
        "argv",
        ["retentionops", "generate-events", "--root", str(root), "--output", str(output)],
    )
    with pytest.raises(exception_type) as raised:
        cli.main()
    assert raised.value is interruption
    assert not output.exists()

    client = TestClient(create_app(root))
    status = client.get("/api/v1/system-status").json()
    assert client.get("/ready").status_code == 200
    assert status["active_release"]["model_version"] == manifest["model_version"]
    assert status["runs"][0]["mode"] == "source-generation"
    assert status["runs"][0]["state"] == "failed"
    assert status["runs"][0]["error_type"] == exception_type.__name__


def test_interrupt_during_publication_rolls_back_partial_database_writes(publication, monkeypatch):
    root, manifest = publication
    client = TestClient(create_app(root))
    before_risk = client.get("/api/v1/risk?limit=5").json()
    with storage.read_connection(root) as conn:
        before_counts = tuple(
            conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("releases", "predictions", "feature_snapshots")
        )
    interruption = KeyboardInterrupt("during publication")
    original_connect = sqlite3.connect
    original_publish = pipeline.publish

    class InterruptedConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            result = super().execute(sql, parameters)
            if sql.startswith("INSERT INTO active_release"):
                raise interruption
            return result

    def interrupted_connect(*args, **kwargs):
        return original_connect(*args, **kwargs, factory=InterruptedConnection)

    def publish_with_interruption(*args, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(storage.sqlite3, "connect", interrupted_connect)
            return original_publish(*args, **kwargs)

    monkeypatch.setattr(pipeline, "publish", publish_with_interruption)
    with pytest.raises(KeyboardInterrupt) as raised:
        pipeline.run_pipeline(root, customers=100, seed=2)
    assert raised.value is interruption

    status = client.get("/api/v1/system-status").json()
    assert client.get("/ready").status_code == 200
    assert status["active_release"]["model_version"] == manifest["model_version"]
    assert status["runs"][0]["state"] == "failed"
    assert status["runs"][0]["error_type"] == "KeyboardInterrupt"
    assert client.get("/api/v1/risk?limit=5").json() == before_risk
    with storage.read_connection(root) as conn:
        after_counts = tuple(
            conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("releases", "predictions", "feature_snapshots")
        )
    assert after_counts == before_counts


@pytest.mark.parametrize("exception_type", [KeyboardInterrupt, SystemExit])
def test_interruption_after_publication_does_not_rewrite_success(
    publication, monkeypatch, exception_type
):
    root, old_manifest = publication
    original_publish = pipeline.fit_and_publish
    published = {}
    interruption = exception_type("after publication")

    def interrupt_after_publish(*args, **kwargs):
        published.update(original_publish(*args, **kwargs))
        raise interruption

    monkeypatch.setattr(pipeline, "fit_and_publish", interrupt_after_publish)
    with pytest.raises(exception_type) as raised:
        pipeline.run_pipeline(root, customers=100, seed=2)
    assert raised.value is interruption
    assert published["model_version"] != old_manifest["model_version"]

    client = TestClient(create_app(root))
    status = client.get("/api/v1/system-status").json()
    assert client.get("/ready").status_code == 200
    assert status["active_release"]["model_version"] == published["model_version"]
    assert status["runs"][0]["state"] == "succeeded"
    assert status["runs"][0]["model_version"] == published["model_version"]
    assert status["runs"][0]["error_type"] is None


def test_sigkill_leaves_last_recorded_running_without_losing_active_release(publication):
    root, manifest = publication
    script = """
import sys
import time
from pathlib import Path
from retentionops.runs import tracked_run
with tracked_run(Path(sys.argv[1]), "source-generation") as run_id:
    print(run_id, flush=True)
    time.sleep(120)
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(root)], stdout=subprocess.PIPE, text=True
    )
    try:
        readable, _, _ = select.select([process.stdout], [], [], 15)
        assert readable, "child did not record its run in time"
        run_id = process.stdout.readline().strip()
        assert run_id
        process.kill()
        assert process.wait(timeout=15) == -signal.SIGKILL
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=15)
        process.stdout.close()

    client = TestClient(create_app(root))
    status = client.get("/api/v1/system-status").json()
    assert client.get("/ready").status_code == 200
    assert status["active_release"]["model_version"] == manifest["model_version"]
    assert status["runs"][0]["run_id"] == run_id
    assert status["runs"][0]["state"] == "running"
    assert status["runs"][0]["finished_at"] is None
    assert status["runs"][0]["error_type"] is None
    started_at = status["runs"][0]["started_at"]

    for _ in range(10):
        with tracked_run(root, "source-generation") as newer:
            complete_source_stage(root, newer, 150)
    database = root / "artifacts/serving.sqlite"
    before = database.read_bytes()
    jobs = client.get("/api/v1/jobs").json()
    status = client.get("/api/v1/system-status").json()
    model = client.get("/api/v1/model-status").json()
    workspace = client.get("/api/v1/workspace").json()
    assert len(jobs["items"]) == 10
    assert jobs["items"] == status["runs"] == model["runs"]
    assert all(item["state"] == "succeeded" for item in jobs["items"])
    expected = {
        "count": 1,
        "oldest_run_id": run_id,
        "oldest_mode": "source-generation",
        "oldest_started_at": started_at,
    }
    for report in (jobs, status, status["active_release"], model, workspace["status"]):
        assert report["unfinished"] == expected
    assert client.get("/ready").json()["model_version"] == manifest["model_version"]
    assert database.read_bytes() == before


def test_unfinished_attempts_before_first_publication_clear_only_on_recorded_finish(tmp_path):
    client = TestClient(create_app(tmp_path))
    with tracked_run(tmp_path, "source-generation") as run_id:
        status = client.get("/api/v1/system-status").json()
        assert status["publication_state"] == "empty"
        assert "before retrying" in status["message"]
        assert status["unfinished"]["oldest_run_id"] == run_id
        assert client.get("/api/v1/jobs").json()["unfinished"] == status["unfinished"]
        assert client.get("/ready").status_code == 503
        complete_source_stage(tmp_path, run_id, 150)
    with pytest.raises(KeyboardInterrupt), tracked_run(tmp_path, "source-intake"):
        raise KeyboardInterrupt
    assert client.get("/api/v1/jobs").json()["unfinished"] is None
    assert client.get("/api/v1/system-status").json()["unfinished"] is None


def test_unfinished_summary_is_bounded_and_independent_of_a_broken_publication(publication):
    root, manifest = publication
    database = root / "artifacts/serving.sqlite"
    with sqlite3.connect(database) as conn:
        # Identical timestamps: the oldest ID, not the first inserted, must break the tie.
        conn.executemany(
            "INSERT INTO pipeline_runs(run_id,mode,state,started_at) "
            "VALUES (?, 'source-intake', 'running', '2026-01-02T03:04:05+00:00')",
            [(f"attempt-{i:03}",) for i in reversed(range(25))],
        )
        conn.execute("DELETE FROM predictions WHERE model_version=?", (manifest["model_version"],))
    client = TestClient(create_app(root))
    status = client.get("/api/v1/system-status").json()
    assert status["publication_state"] == "unavailable"
    assert status["quality_summary"] is None
    assert len(status["runs"]) == 10
    assert status["unfinished"] == {
        "count": 25,
        "oldest_run_id": "attempt-000",
        "oldest_mode": "source-intake",
        "oldest_started_at": "2026-01-02T03:04:05Z",
    }
    assert client.get("/api/v1/jobs").json()["unfinished"] == status["unfinished"]
    assert client.get("/ready").status_code == 503


def test_invalid_old_attempt_cannot_block_verified_score_only_reads(publication):
    root, manifest = publication
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        conn.execute(
            "INSERT INTO pipeline_runs(run_id,mode,state,started_at) "
            "VALUES ('bad-start', 'source-intake', 'running', '0000-invalid')"
        )
    for _ in range(10):
        with tracked_run(root, "source-generation") as run_id:
            complete_source_stage(root, run_id, 150)
    client = TestClient(create_app(root))
    assert client.get("/api/v1/jobs").status_code == 503
    assert client.get("/api/v1/system-status").json()["publication_state"] == "unavailable"
    for endpoint in ("/ready", "/api/v1/risk", "/api/v1/overview", "/api/v1/cohorts"):
        assert client.get(endpoint).json()["model_version"] == manifest["model_version"]


def test_legacy_database_without_job_history_is_not_migrated_on_read(publication):
    root, manifest = publication
    database = root / "artifacts/serving.sqlite"
    with sqlite3.connect(database) as conn:
        conn.execute("DROP TABLE pipeline_runs")
    before = database.read_bytes()
    client = TestClient(create_app(root))
    assert client.get("/api/v1/jobs").json() == {
        "publication_present": True,
        "items": [],
        "unfinished": None,
    }
    status = client.get("/api/v1/system-status").json()
    assert status["publication_state"] == "ready"
    assert status["unfinished"] is None
    assert client.get("/ready").json()["model_version"] == manifest["model_version"]
    assert database.read_bytes() == before
