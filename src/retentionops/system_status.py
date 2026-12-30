"""Read local operational facts without creating state or loading an executable model."""

import re
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from . import serving
from .data import sha256_file
from .integrity import MODEL_PATTERN
from .lineage import ReleaseLineage
from .quality import QualityReview
from .quality_log import recent_reviews
from .serving import Contract, ModelStatus, RunInfo
from .storage import read_connection


class SourceTruth(Contract):
    status: Literal["simulated"] = "simulated"
    source_type: Literal["SYNTHETIC"] = "SYNTHETIC"
    label_definition: str
    external_source_connected: Literal[False] = False


class LocalInfrastructure(Contract):
    score_store: Literal["SQLite"] = "SQLite"
    cloud_connection: Literal["not_connected"] = "not_connected"
    authentication: Literal["not_configured"] = "not_configured"


class SystemStatus(Contract):
    data_mode: Literal["SYNTHETIC"] = "SYNTHETIC"
    environment: Literal["local"] = "local"
    observed_at: datetime
    publication_state: Literal["ready", "empty", "unavailable"]
    message: str
    scored_customers: int | None
    score_cutoff: date | None
    active_release: ModelStatus | None
    release_lineage: ReleaseLineage | None
    quality_summary: serving.DataQualitySummary | None
    quality_reviews: list[QualityReview] | None
    model_artifact_state: Literal["not_published", "verified", "missing", "mismatch", "unavailable"]
    source_truth: SourceTruth
    infrastructure: LocalInfrastructure
    runs: list[RunInfo]
    unfinished: serving.UnfinishedAttempts | None


def model_artifact_state(root: Path, release: ModelStatus) -> str:
    if not re.fullmatch(MODEL_PATTERN, release.model_version):
        return "unavailable"
    path = root / "artifacts" / "models" / release.model_version / "model.joblib"
    try:
        if any(p.is_symlink() for p in (path, *path.parents[:3])):
            return "unavailable"
        if not path.is_file():
            return "missing"
        return "verified" if sha256_file(path) == release.model_sha256 else "mismatch"
    except OSError:
        return "unavailable"


def inspect_system(root: Path) -> SystemStatus:
    """Keep attempts observable even before the first successful publication or on corruption."""
    state = "empty"
    active = None
    overview = None
    quality_summary = None
    lineage = None
    history = None
    path = root / "artifacts" / "serving.sqlite"
    if path.exists():
        try:
            with read_connection(root) as conn:
                history = serving.jobs(conn)
                if history.publication_present:
                    release = serving.publication(conn, history=history)
                    overview = release.overview
                    active = release.status
                    quality_summary = release.quality
                    lineage = release.lineage
                    state = "ready"
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            state = "unavailable"

    if state == "unavailable":
        label = "The source and label definition could not be verified."
    elif active is None:
        label = (
            "No model publication identifies a scored source yet. "
            "The accepted source contract uses generated synthetic data."
        )
    elif active.event_release_id:
        label = (
            "No renewal in [scheduled expiry, expiry + 30 days] for a simulated subscription, "
            "with a complete source watermark and mature outcome window."
        )
    else:
        label = "A seeded simulated Bernoulli outcome at each historical snapshot cutoff."

    messages = {
        "ready": "The active release reconciles with its materialized scores and features.",
        "empty": (
            "An attempt has no recorded finish. Check the process before retrying."
            if history and history.unfinished
            else "Run the synthetic event pipeline to publish the first release."
        ),
        "unavailable": (
            "The publication could not be verified. Inspect the local pipeline and retry."
            if history
            else "Could not read pipeline history. Check score readiness separately."
        ),
    }
    return SystemStatus(
        observed_at=datetime.now(UTC),
        publication_state=state,
        message=messages[state],
        scored_customers=overview.customers if overview else None,
        score_cutoff=overview.score_cutoff if overview else None,
        active_release=active,
        release_lineage=lineage,
        quality_summary=quality_summary,
        quality_reviews=recent_reviews(root),
        model_artifact_state=(
            model_artifact_state(root, active)
            if active
            else "unavailable"
            if state == "unavailable"
            else "not_published"
        ),
        source_truth=SourceTruth(label_definition=label),
        infrastructure=LocalInfrastructure(),
        runs=history.items if history else [],
        unfinished=history.unfinished if history else None,
    )
