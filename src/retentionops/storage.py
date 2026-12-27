"""Transactional publication and read-only serving of a single active model release."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .attribution import attribution_hash
from .data import Snapshot, parse_source_object
from .integrity import encoded_features
from .publication import Publication, verified_publication

SCHEMA = """
CREATE TABLE IF NOT EXISTS releases (
    model_version TEXT PRIMARY KEY, manifest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS predictions (
    model_version TEXT NOT NULL REFERENCES releases(model_version),
    customer_id TEXT NOT NULL, as_of_date TEXT NOT NULL,
    churn_probability REAL NOT NULL CHECK(churn_probability BETWEEN 0 AND 1),
    PRIMARY KEY(model_version, customer_id, as_of_date)
);
CREATE INDEX IF NOT EXISTS risk_order
    ON predictions(model_version, churn_probability DESC, customer_id);
CREATE TABLE IF NOT EXISTS score_explanations (
    model_version TEXT NOT NULL, customer_id TEXT NOT NULL, as_of_date TEXT NOT NULL,
    contributions TEXT NOT NULL,
    PRIMARY KEY(model_version, customer_id, as_of_date),
    FOREIGN KEY(model_version, customer_id, as_of_date)
        REFERENCES predictions(model_version, customer_id, as_of_date)
);
CREATE TABLE IF NOT EXISTS active_release (
    slot INTEGER PRIMARY KEY CHECK(slot = 1),
    model_version TEXT NOT NULL REFERENCES releases(model_version)
);
CREATE TABLE IF NOT EXISTS feature_snapshots (
    model_version TEXT NOT NULL REFERENCES releases(model_version),
    customer_id TEXT NOT NULL, as_of_date TEXT NOT NULL, snapshot TEXT NOT NULL,
    PRIMARY KEY(model_version, customer_id, as_of_date)
);
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id TEXT PRIMARY KEY, mode TEXT NOT NULL, state TEXT NOT NULL,
    started_at TEXT NOT NULL, finished_at TEXT, model_version TEXT,
    output_rows INTEGER, elapsed_seconds REAL, error_type TEXT
);
CREATE TABLE IF NOT EXISTS source_failures (
    run_id TEXT PRIMARY KEY REFERENCES pipeline_runs(run_id),
    diagnostic TEXT NOT NULL, diagnostic_sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity_failures (
    run_id TEXT PRIMARY KEY REFERENCES pipeline_runs(run_id),
    diagnostic TEXT NOT NULL, diagnostic_sha256 TEXT NOT NULL
);
"""


def publish(
    root: Path,
    manifest: dict,
    scores: list[tuple],
    snapshots: list[Snapshot] | None = None,
    run_id: str | None = None,
    explanations: list[tuple] | None = None,
) -> None:
    """Publish immutable scores/features, the active pointer and job success atomically."""
    if len(scores) != manifest["cohorts"]["test"]["rows"]:
        raise ValueError("Score/source reconciliation failed")
    if any(s[0] != manifest["model_version"] or s[2] != manifest["score_cutoff"] for s in scores):
        raise ValueError("Score release/cutoff mismatch")
    encoded_snapshots = None
    if snapshots is not None:
        if len(snapshots) != manifest["source"]["rows"]:
            raise ValueError("Feature/source reconciliation failed")
        feature_keys = {(r.customer_id, str(r.as_of_date)) for r in snapshots}
        score_keys = {(row[1], row[2]) for row in scores}
        if len(feature_keys) != len(snapshots) or not score_keys <= feature_keys:
            raise ValueError("Score/feature key reconciliation failed")
        encoded_snapshots = encoded_features(snapshots)
    path = root / "artifacts" / "serving.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=30) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        version = manifest["model_version"]
        encoded = json.dumps(manifest, sort_keys=True)
        prior = conn.execute(
            "SELECT manifest FROM releases WHERE model_version = ?", (version,)
        ).fetchone()
        if prior is not None and prior[0] != encoded:
            raise ValueError("Refusing to mutate an immutable model release")

        if prior is not None:
            stored_scores = [
                tuple(row)
                for row in conn.execute(
                    "SELECT customer_id, as_of_date, churn_probability FROM predictions "
                    "WHERE model_version=? ORDER BY customer_id, as_of_date",
                    (version,),
                )
            ]
            incoming_scores = sorted(
                [(score[1], score[2], float(score[3])) for score in scores],
                key=lambda score: (score[0], score[1]),
            )
            if not stored_scores or stored_scores != incoming_scores:
                raise ValueError("Refusing to mutate scores for an immutable model release")

        if prior is not None and encoded_snapshots is not None:
            stored_snapshots = [
                tuple(row)
                for row in conn.execute(
                    "SELECT customer_id, as_of_date, snapshot FROM feature_snapshots "
                    "WHERE model_version=? ORDER BY customer_id, as_of_date",
                    (version,),
                )
            ]
            if stored_snapshots != encoded_snapshots:
                raise ValueError("Refusing to mutate features for an immutable model release")

        if explanations is not None:
            header = manifest["identity"]["config"].get("explanation")
            if not header or attribution_hash(explanations) != header["rows_sha256"]:
                raise ValueError("Refusing to publish explanations outside the immutable identity")
        conn.execute("INSERT OR IGNORE INTO releases VALUES (?, ?)", (version, encoded))
        if prior is None:
            conn.executemany("INSERT INTO predictions VALUES (?, ?, ?, ?)", scores)
            if explanations is not None:
                conn.executemany(
                    "INSERT INTO score_explanations VALUES (?, ?, ?, ?)",
                    ((version, *row) for row in explanations),
                )
            if encoded_snapshots is not None:
                conn.executemany(
                    "INSERT INTO feature_snapshots VALUES (?, ?, ?, ?)",
                    [(version, *row) for row in encoded_snapshots],
                )
        # A trigger on any inserted row can change the manifest after its initial write.
        if (
            conn.execute(
                "SELECT 1 FROM releases WHERE model_version=? AND manifest=?", (version, encoded)
            ).fetchone()
            is None
        ):
            raise sqlite3.IntegrityError("Persisted release manifest changed before activation")
        release = verified_publication(conn, manifest)
        activate(conn, release, run_id)


def activate(conn: sqlite3.Connection, release: Publication, run_id: str | None) -> None:
    """Switch the pointer and finish the job in the caller's verification transaction."""
    if not conn.in_transaction:
        raise ValueError("Activation requires a publication transaction")
    if release.status.publication_sha256 is None:
        raise ValueError("Rebuild a legacy publication before activation")
    version = release.status.model_version
    verified_changes = conn.total_changes
    pointer = conn.execute(
        "INSERT INTO active_release VALUES (1, ?) "
        "ON CONFLICT(slot) DO UPDATE SET model_version=excluded.model_version",
        (version,),
    )
    if pointer.rowcount != 1:
        raise sqlite3.IntegrityError("Active release was not updated")
    if run_id is not None:
        started = conn.execute(
            "SELECT started_at FROM pipeline_runs WHERE run_id=? AND state='running'",
            (run_id,),
        ).fetchone()
        if started is None:
            raise ValueError("Publication requires a running job")
        finished = datetime.now(UTC)
        elapsed = max(0, (finished - datetime.fromisoformat(started[0])).total_seconds())
        completion = (finished.isoformat(), version, release.overview.customers, elapsed, run_id)
        completed = conn.execute(
            "UPDATE pipeline_runs SET state='succeeded', finished_at=?, model_version=?, "
            "output_rows=?, elapsed_seconds=? WHERE run_id=? AND state='running'",
            completion,
        )
        # rowcount covers the direct update, not changes made by AFTER triggers.
        if (
            completed.rowcount != 1
            or conn.execute(
                "SELECT 1 FROM pipeline_runs WHERE state='succeeded' AND finished_at=? "
                "AND model_version=? AND output_rows=? AND elapsed_seconds=? AND run_id=? "
                "AND error_type IS NULL",
                completion,
            ).fetchone()
            is None
        ):
            raise sqlite3.IntegrityError("Publication job was not completed")

    # Check last: even recording job success can affect the active pointer.
    if (
        conn.execute(
            "SELECT 1 FROM active_release WHERE slot=1 AND model_version=?", (version,)
        ).fetchone()
        is None
    ):
        raise sqlite3.IntegrityError("Active release changed during activation")
    # SQLite total_changes includes trigger writes. After verification, only the pointer
    # and optional completion can change. Do not commit a silently altered publication.
    if conn.total_changes - verified_changes != 1 + int(run_id is not None):
        raise sqlite3.IntegrityError("Unexpected writes after publication verification")


@contextmanager
def read_connection(root: Path):
    path = root / "artifacts" / "serving.sqlite"
    # mode=ro prevents accidentally creating an empty serving DB during a read.
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN")  # One request sees one consistent active release.
        yield conn
    finally:
        conn.close()


def active_manifest(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT r.model_version, r.manifest FROM releases r JOIN active_release a "
        "ON a.model_version = r.model_version WHERE a.slot = 1"
    ).fetchone()
    if row is None:
        raise ValueError("No active release")
    return _checked_manifest(row[0], row[1])


def pinned_manifest(conn: sqlite3.Connection, version: str) -> dict | None:
    row = conn.execute("SELECT manifest FROM releases WHERE model_version=?", (version,)).fetchone()
    return _checked_manifest(version, row[0]) if row else None


def _checked_manifest(version: str, encoded: str) -> dict:
    try:
        manifest = parse_source_object(encoded)
    except RecursionError as exc:
        raise ValueError("Invalid publication manifest") from exc
    if manifest["model_version"] != version:
        raise ValueError("Stored manifest belongs to a different release")
    return manifest
