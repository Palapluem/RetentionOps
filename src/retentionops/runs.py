"""Record stage attempts; model success commits with the score publication."""

import logging
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from uuid import uuid4

from .activity import ActivityDeliveryMismatch
from .delivery import DeliveryDiagnostic, diagnostic_hash
from .source_delivery import SourceDeliveryMismatch, SourceDiagnostic
from .storage import SCHEMA


@contextmanager
def _existing_history(path):
    # Only a new attempt may create the database. Lock before checking the current state.
    uri = path.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def _unfinished_attempt(conn, run_id):
    return conn.execute(
        "SELECT mode, started_at FROM pipeline_runs WHERE run_id=? "
        "AND state='running' AND finished_at IS NULL",
        (run_id,),
    ).fetchone()


def complete_source_stage(root, run_id, output_rows):
    """Record successful generation/intake after its output is complete and validated."""
    with _existing_history(root / "artifacts/serving.sqlite") as conn:
        attempt = _unfinished_attempt(conn, run_id)
        if attempt is None or attempt["mode"] not in ("source-generation", "source-intake"):
            raise ValueError("Source completion requires a running source stage")
        started = datetime.fromisoformat(attempt["started_at"])
        finished = datetime.now(UTC)
        completed = conn.execute(
            "UPDATE pipeline_runs SET state='succeeded',finished_at=?,output_rows=?, "
            "elapsed_seconds=? WHERE run_id=?",
            (
                finished.isoformat(),
                output_rows,
                max(0, (finished - started).total_seconds()),
                run_id,
            ),
        )
        if completed.rowcount != 1:
            raise sqlite3.IntegrityError(
                "Source completion was not recorded; check the existing output before retrying"
            )


def _record_failure(
    path, run_id, started, exc, diagnostic: DeliveryDiagnostic | SourceDiagnostic | None
) -> None:
    finished = datetime.now(UTC)
    with _existing_history(path) as conn:
        before = conn.total_changes
        failed = conn.execute(
            "UPDATE pipeline_runs SET state='failed',finished_at=?,error_type=?, "
            "elapsed_seconds=? WHERE run_id=? AND state='running' AND finished_at IS NULL",
            (
                finished.isoformat(),
                type(exc).__name__,
                max(0, (finished - started).total_seconds()),
                run_id,
            ),
        )
        if conn.total_changes - before != failed.rowcount:
            raise sqlite3.IntegrityError("Unexpected writes while recording failure")
        # Interrupted before start or after success is a legitimate no-op.
        if failed.rowcount == 0:
            if _unfinished_attempt(conn, run_id) is not None:
                logging.error("Could not persist failed job status for run %s", run_id)
            return
        if diagnostic is not None:
            encoded = diagnostic.model_dump_json()
            table = (
                "source_failures"
                if isinstance(diagnostic, SourceDiagnostic)
                else "activity_failures"
            )
            conn.execute(
                f"INSERT INTO {table}(run_id, diagnostic, diagnostic_sha256) VALUES (?, ?, ?)",
                (run_id, encoded, diagnostic_hash(run_id, encoded)),
            )
            if conn.total_changes - before != 2:
                raise sqlite3.IntegrityError("Unexpected delivery diagnostic write count")


@contextmanager
def tracked_run(root, mode):
    path = root / "artifacts/serving.sqlite"
    run_id = str(uuid4())
    started = datetime.now(UTC)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=30)) as conn, conn:
            conn.executescript(SCHEMA)
            inserted = conn.execute(
                "INSERT INTO pipeline_runs(run_id,mode,state,started_at) VALUES(?,?,'running',?)",
                (run_id, mode, started.isoformat()),
            )
            if inserted.rowcount != 1:
                raise sqlite3.IntegrityError("Attempt start was not recorded")
        yield run_id
    except (Exception, KeyboardInterrupt, SystemExit) as exc:
        detail = (
            exc.diagnostic
            if mode == "event-source"
            and isinstance(exc, (ActivityDeliveryMismatch, SourceDeliveryMismatch))
            else None
        )
        try:
            try:
                _record_failure(path, run_id, started, exc, detail)
            except sqlite3.Error:
                if detail is None:
                    raise
                # A trigger can roll back the whole transaction, including any savepoint.
                # Retry only the guarded failure record, never the replay itself.
                logging.warning("Retrying failed job status without delivery details")
                _record_failure(path, run_id, started, exc, None)
        except (OSError, RuntimeError, sqlite3.Error):
            logging.exception("Could not persist failed job status")
        raise
