"""Operator-only file replay. Serving never imports the event reader or Polars."""

import hashlib
import re
import stat
from contextlib import closing
from pathlib import Path
from typing import Literal

import polars as pl

from . import activity, events
from .data import (
    canonical_hash,
    manifest_matches,
    read_manifest,
    read_snapshots,
    sha256_file,
    snapshot_manifest,
)
from .delivery import Evidence
from .integrity import encoded_features
from .lineage import ReleaseLineage
from .publication import verified_publication
from .storage import active_manifest, read_connection


class LocalLineageCheck(Evidence):
    schema_version: Literal["local-lineage-check-v1"]
    artifacts: Literal["matched"]
    lineage: ReleaseLineage


class LineageError(ValueError):
    """Expose the failed boundary, never the underlying file path, row or exception."""


def _stamp(path: Path) -> tuple:
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
        raise ValueError
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _parquet(path: Path, digest: str, expected: pl.DataFrame) -> None:
    # Decode the exact bytes checked; no glob expansion, remote URI or directory scan.
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError
    actual = pl.read_parquet(data)
    if actual.schema != expected.schema or not actual.equals(expected):
        raise ValueError


def check_lineage(
    root: Path,
    version: str,
    *,
    source_receipt: Path | None = None,
    activity_receipt: Path | None = None,
) -> LocalLineageCheck:
    """Compare the current model twice without keeping a DB lock during file replay."""
    stamps = {}

    def managed(directory: Path, name: str) -> Path:
        path = directory / name
        if path.resolve(strict=True) != path:
            raise ValueError
        stamps[path] = _stamp(path)
        return path

    stage = "active publication"
    try:
        if root.is_symlink():
            raise ValueError
        root = root.resolve(strict=True)
        db = managed(root / "artifacts", "serving.sqlite")
        with read_connection(root) as conn:
            manifest = active_manifest(conn)
            if manifest["model_version"] != version:
                raise ValueError
            trace = verified_publication(conn, manifest).lineage
        if trace is None:
            raise LineageError("A monitored event publication is required.")
        source = manifest["source"]
        stage = "producer receipt scope"
        if (source_receipt is not None) != (trace.transport == "full") or (
            activity_receipt is not None
        ) != (trace.transport == "activity_only"):
            raise ValueError
        proof = source_receipt or activity_receipt
        if proof is not None:
            stamps[proof] = _stamp(proof)
            if (
                proof.stat().st_size > 4096
                or canonical_hash(read_manifest(proof)) != trace.receipt_sha256
            ):
                raise ValueError

        stage = "event release and receipt replay"
        directory = root / "data/events" / trace.event_release_id
        managed(directory, "manifest.json")
        managed(directory, "events.jsonl")
        inputs, drift, revisions = events.review_inputs(
            root, trace.event_release_id, trace.evaluation_freeze, activity_receipt, source_receipt
        )
        if canonical_hash(inputs.manifest) != canonical_hash(source["events"]):
            raise ValueError

        stage = "snapshot CSV"
        directory = root / "data/raw" / source["source_release_id"]
        csv = managed(directory, "snapshots.csv")
        raw = snapshot_manifest(inputs.snapshots, trace.dataset_sha256)
        if (
            sha256_file(csv) != trace.dataset_sha256
            or not manifest_matches(managed(directory, "manifest.json"), raw)
            or read_snapshots(csv, trace.evaluation_freeze) != inputs.snapshots
        ):
            raise ValueError

        stage = "feature manifest"
        directory = root / "data/features" / trace.feature_release_id
        metadata = read_manifest(managed(directory, "manifest.json"))
        identity = metadata["identity"]
        # Use recorded build fingerprints, never substitute today's implementation hashes.
        if any(
            not re.fullmatch(r"[0-9a-f]{64}", identity[k])
            for k in ("activity_implementation_sha256", "implementation_sha256")
        ):
            raise ValueError
        expected = events.feature_manifest(
            inputs,
            {
                "implementation_sha256": identity["implementation_sha256"],
                "activity_implementation_sha256": identity["activity_implementation_sha256"],
                "activity_schema": activity.SCHEMA,
                "activity_parquet_sha256": source["activity_parquet_sha256"],
                "source_release_id": trace.event_release_id,
                "dataset_sha256": trace.dataset_sha256,
                "freeze": str(trace.evaluation_freeze),
                "schema_version": "event-features-v1",
                "polars_version": manifest["identity"]["packages"]["polars"],
            },
            source["feature_parquet_sha256"],
        )
        if canonical_hash(expected) != canonical_hash(metadata) or canonical_hash(
            events.publication_source(inputs, drift, revisions, raw, expected)
        ) != canonical_hash(source):
            raise ValueError

        stage = "feature parquet"
        _parquet(
            managed(directory, "features.parquet"),
            source["feature_parquet_sha256"],
            pl.DataFrame([r.model_dump() for r in inputs.snapshots]),
        )
        stage = "activity parquet"
        _parquet(
            managed(directory, "activity.parquet"),
            source["activity_parquet_sha256"],
            pl.DataFrame(
                [r.record() for r in inputs.profiles],
                schema_overrides={"recent_change": pl.Float64},
            ),
        )
        stage = "model artifact"
        directory = root / "artifacts/models" / version
        if (
            not manifest_matches(managed(directory, "manifest.json"), manifest)
            or sha256_file(managed(directory, "model.joblib")) != manifest["model_sha256"]
        ):
            raise ValueError

        stage = "active publication recheck"
        rows = encoded_features(inputs.snapshots)
        with read_connection(root) as conn:
            if (
                canonical_hash(active_manifest(conn)) != canonical_hash(manifest)
                or verified_publication(conn, manifest).lineage != trace
            ):
                raise ValueError
            stage = "persisted feature rows"
            query = (
                "SELECT customer_id, as_of_date, snapshot FROM feature_snapshots "
                "WHERE model_version=? ORDER BY customer_id, as_of_date"
            )
            # A mismatch can leave a partially consumed cursor holding a reader lock.
            with closing(conn.execute(query, (version,))) as stored:
                if any(tuple(a) != b for a, b in zip(stored, rows, strict=True)):
                    raise ValueError
            stage = "stable inputs and active store"
            for path, stamp in stamps.items():
                # Unrelated attempts may have committed; the second transaction checks the rows.
                limit = 2 if path == db else len(stamp)
                if _stamp(path)[:limit] != stamp[:limit] or (
                    path != proof and path.resolve() != path
                ):
                    raise ValueError
        return LocalLineageCheck(
            schema_version="local-lineage-check-v1", artifacts="matched", lineage=trace
        )
    except LineageError:
        raise
    except Exception:
        raise LineageError(f"Cannot verify {stage}.") from None
