"""A committed source file is not proof that the CLI recorded a successful attempt."""

import json
import socket
import sqlite3
import subprocess
import sys
from threading import Thread

import httpx2
import pytest
import uvicorn

from retentionops.api import create_app
from retentionops.data import DEFAULT_AS_OF, sha256_file
from retentionops.events import generate_events


@pytest.fixture
def live_api(publication):
    root, _ = publication
    server = uvicorn.Server(uvicorn.Config(create_app(root), log_level="warning"))
    with socket.socket() as listener:
        # Queue the first request on our own ephemeral port even while Uvicorn starts.
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        host, port = listener.getsockname()
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            with httpx2.Client(
                base_url=f"http://{host}:{port}", trust_env=False, timeout=10
            ) as api:
                yield api
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            assert not worker.is_alive(), "test API did not stop"


@pytest.mark.parametrize("mode", ["source-generation", "source-intake"])
def test_failed_finish_preserves_output_and_retry_records_a_new_attempt(
    publication, live_api, mode
):
    root, model = publication
    incoming = root / "incoming.jsonl"
    if mode == "source-generation":
        args = ["generate-events", "--output", str(incoming), "--customers", "50"]
    else:
        generate_events(incoming, customers=50)
        args = [
            "ingest-events",
            "--input",
            str(incoming),
            "--source-id",
            "retry-feed",
            "--complete-through",
            str(DEFAULT_AS_OF),
        ]

    def run_stage():
        return subprocess.run(
            [sys.executable, "-m", "retentionops.cli", *args, "--root", str(root)],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def read(path):
        return live_api.get(path).raise_for_status().json()

    before = read("/api/v1/risk?limit=5")
    assert before["model_version"] == model["model_version"]
    assert len(before["items"]) == 5
    db = root / "artifacts/serving.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TRIGGER skip_finish BEFORE UPDATE ON pipeline_runs
                        WHEN NEW.state='succeeded' BEGIN SELECT RAISE(IGNORE); END""")
    failed = run_stage()
    assert failed.returncode == 1, failed.stderr
    assert failed.stdout == ""
    assert "active publication unchanged" in failed.stderr
    assert "check the existing output before retrying" in failed.stderr
    status = read("/api/v1/system-status")
    attempt = status["runs"][0]
    assert (attempt["mode"], attempt["state"]) == (mode, "failed")
    assert attempt["finished_at"] and attempt["error_type"] == "IntegrityError"
    assert attempt["output_rows"] is None and attempt["model_version"] is None
    assert status["unfinished"] is None
    assert read("/api/v1/risk?limit=5") == before

    output = incoming
    if mode == "source-intake":
        (release,) = (root / "data/events").glob("retry-feed-*")
        output = release / "events.jsonl"
        assert sha256_file(output) == sha256_file(incoming)
    checksum = sha256_file(output)
    row_count = len(output.read_bytes().splitlines())
    assert row_count > 0
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TRIGGER skip_finish")
    retry = run_stage()
    assert retry.returncode == 0, retry.stderr
    report = json.loads(retry.stdout)
    assert report["sha256"] == sha256_file(output) == checksum
    if mode == "source-intake":
        assert report["source_release_id"] == output.parent.name
        assert list((root / "data/events").glob("retry-feed-*")) == [output.parent]
    jobs = read("/api/v1/jobs")
    success, previous = jobs["items"][:2]
    assert previous == attempt
    assert success["run_id"] != attempt["run_id"]
    assert (success["mode"], success["state"]) == (mode, "succeeded")
    assert success["output_rows"] == report["rows"] == row_count
    assert success["model_version"] is None and jobs["unfinished"] is None
    assert read("/ready")["model_version"] == before["model_version"]
    assert read("/api/v1/risk?limit=5") == before
