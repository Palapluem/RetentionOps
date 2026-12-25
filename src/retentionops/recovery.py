"""Operator-only inspection and rollback of materialized local publications."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .data import canonical_hash
from .publication import Publication, verified_publication
from .runs import tracked_run
from .storage import activate, pinned_manifest, read_connection
from .system_status import model_artifact_state


def _active_version(conn: sqlite3.Connection) -> str | None:
    # A damaged active manifest must not prevent switching away from that release.
    row = conn.execute("SELECT model_version FROM active_release WHERE slot=1").fetchone()
    return row[0] if row else None


def _inspect(root: Path, conn: sqlite3.Connection, version: str) -> tuple[Publication | None, str]:
    try:
        manifest = pinned_manifest(conn, version)
        if manifest is None:
            return None, "not_found"
        release = verified_publication(conn, manifest, runs=[])
    except (ValueError, TypeError, KeyError, OverflowError):
        return None, "invalid_publication"
    if release.status.publication_sha256 is None:
        return None, "legacy"
    artifact = model_artifact_state(root, release.status)
    if artifact != "verified":
        return None, f"artifact_{artifact}"
    path = root / "artifacts/models" / version / "manifest.json"
    try:
        if path.is_symlink() or not path.is_file():
            return None, "manifest_unavailable"
        if canonical_hash(json.loads(path.read_text())) != canonical_hash(manifest):
            return None, "manifest_mismatch"
    except (OSError, ValueError):
        return None, "manifest_unavailable"
    return release, "verified"


def list_releases(root: Path) -> dict:
    """Inspect each local candidate independently, even if the active one cannot serve."""
    if not (root / "artifacts/serving.sqlite").exists():
        return {"active_model_version": None, "releases": []}
    with read_connection(root) as conn:
        items = []
        for (version,) in conn.execute("SELECT model_version FROM releases ORDER BY rowid DESC"):
            release, state = _inspect(root, conn, version)
            item = {"model_version": version, "state": state}
            if release is not None:
                item.update(
                    trained_at=release.status.trained_at.isoformat(),
                    source_release_id=release.status.source_release_id,
                    score_cutoff=str(release.overview.score_cutoff),
                    scored_rows=release.overview.customers,
                )
            items.append(item)
        return {"active_model_version": _active_version(conn), "releases": items}


def restore_release(root: Path, version: str, expected_active: str) -> dict:
    """Recheck the requested release under the writer lock. No training or model loading."""
    path = root / "artifacts/serving.sqlite"
    if not expected_active or not version:
        raise ValueError("Restore requires both model versions")
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Restore requires an existing local serving database")
    with tracked_run(root, "restore-release") as run_id:
        uri = path.resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn, conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")
            if _active_version(conn) != expected_active:
                raise ValueError("Active release changed; inspect releases before retrying")
            if version == expected_active:
                raise ValueError("Requested release is already active")
            release, state = _inspect(root, conn, version)
            if release is None:
                raise ValueError(f"Cannot restore release: {state}")
            activate(conn, release, run_id)
    return {
        "run_id": run_id,
        "previous_model_version": expected_active,
        "model_version": version,
        "scored_rows": release.overview.customers,
    }
