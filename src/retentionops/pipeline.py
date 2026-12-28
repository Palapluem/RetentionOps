"""Credential-free synthetic vertical slice, with immutable replayable artifacts."""

from __future__ import annotations

import hashlib
import importlib.metadata
import io
import json
import platform
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

import joblib

from .data import (
    DEFAULT_AS_OF,
    FEATURE_SCHEMA_SHA256,
    FEATURES,
    SEED,
    canonical_hash,
    generate_snapshots,
    ingest_snapshots,
    read_manifest,
    sha256_file,
)
from .explain import explain_scores
from .integrity import (
    CURRENT_PROTOCOL,
    MODEL_PREFIXES,
    encoded_features,
    evaluation_hash,
    publication_hash,
)
from .runs import tracked_run
from .storage import publish
from .training import train_selected


def implementation_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def run_pipeline(
    root: Path, customers: int = 650, seed: int = SEED, as_of: date = DEFAULT_AS_OF
) -> dict:
    root = root.resolve()
    with tracked_run(root, "snapshots") as run_id:
        staging_root = root / "data" / "staging"
        staging_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=staging_root) as staging:
            source = Path(staging) / "snapshots.csv"
            generate_snapshots(source, customers, seed)
            records, source_manifest = ingest_snapshots(source, root, as_of)
        return fit_and_publish(root, records, source_manifest, seed, as_of, run_id=run_id)


def run_event_pipeline(
    root: Path, customers: int = 650, seed: int = SEED, as_of: date = DEFAULT_AS_OF
) -> dict:
    from .events import prepare_event_dataset

    root = root.resolve()
    with tracked_run(root, "events") as run_id:
        records, source = prepare_event_dataset(root, customers, seed, as_of)
        return fit_and_publish(root, records, source, seed, as_of, run_id=run_id)


def run_event_source_pipeline(
    root: Path,
    source_release_id: str,
    seed: int = SEED,
    as_of: date = DEFAULT_AS_OF,
    *,
    activity_receipt: Path | None = None,
    source_receipt: Path | None = None,
) -> dict:
    """Run features, temporal evaluation and publication from an ingested source release."""
    from .events import prepare_features_from_release

    root = root.resolve()
    with tracked_run(root, "event-source") as run_id:
        records, source = prepare_features_from_release(
            root,
            source_release_id,
            as_of,
            activity_receipt=activity_receipt,
            source_receipt=source_receipt,
        )
        return fit_and_publish(root, records, source, seed, as_of, run_id=run_id)


def fit_and_publish(
    root: Path, records: list, source_manifest: dict, seed: int, as_of: date, run_id=None
):
    if "events" in source_manifest:
        if "input_drift" not in source_manifest:
            raise ValueError("New event runs require input drift evidence")
        if "input_revisions" not in source_manifest:
            raise ValueError("New event runs require input revision evidence")
    model, protocol, test, probabilities = train_selected(records, seed, freeze=as_of)
    selection = protocol["selection"]
    packages = {
        name: importlib.metadata.version(name)
        for name in (
            "numpy",
            "scipy",
            "scikit-learn",
            "threadpoolctl",
            "joblib",
            "pydantic",
            "fastapi",
            "polars",
        )
    }
    explanation, explanation_rows = explain_scores(model, records, test, probabilities)
    config = {
        "explanation": explanation,
        "seed": seed,
        "protocol": CURRENT_PROTOCOL,
        "selection_metric": selection["metric"],
        "selected_candidate": selection["selected_candidate"],
        "selected_model_family": selection["selected_model_family"],
        "selected_parameters": selection["selected_parameters"],
        "candidates": [
            {"candidate": row["candidate"], "parameters": row["parameters"]}
            for row in selection["candidates"]
        ],
    }
    cutoff_counts = {}
    for record in records:
        counts = cutoff_counts.setdefault(str(record.as_of_date), {"rows": 0, "churned": 0})
        counts["rows"] += 1
        counts["churned"] += record.churn_30d
    serialized = io.BytesIO()
    joblib.dump(model, serialized)
    model_sha256 = hashlib.sha256(serialized.getbuffer()).hexdigest()
    predictions = sorted(
        (r.customer_id, str(r.as_of_date), float(p))
        for r, p in zip(test, probabilities, strict=True)
    )
    identity = {
        "publication_sha256": publication_hash(
            model_sha256, encoded_features(records), predictions
        ),
        "cutoff_counts": cutoff_counts,
        "evaluation_sha256": evaluation_hash(protocol),
        "dataset_sha256": source_manifest["dataset_sha256"],
        "source_manifest_sha256": canonical_hash(source_manifest),
        "implementation_sha256": implementation_hash(),
        "feature_schema_sha256": FEATURE_SCHEMA_SHA256,
        "packages": packages,
        "python": platform.python_version(),
        "runtime": {"system": platform.system(), "machine": platform.machine()},
        "evaluation_freeze": str(as_of),
        "config": config,
    }
    model_prefix = MODEL_PREFIXES[CURRENT_PROTOCOL][selection["selected_model_family"]]
    version = model_prefix + "-" + canonical_hash(identity)
    model_root = root / "artifacts" / "models"
    model_root.mkdir(parents=True, exist_ok=True)
    release = model_root / version
    if release.exists():
        manifest = read_manifest(release / "manifest.json")
        if (
            canonical_hash(manifest["identity"]) != canonical_hash(identity)
            or manifest["model_version"] != version
            or manifest["model_sha256"] != model_sha256
            or sha256_file(release / "model.joblib") != model_sha256
        ):
            raise ValueError("Corrupt immutable model release or non-reproducible training")
    else:
        with tempfile.TemporaryDirectory(dir=model_root, prefix=".staging-") as staging:
            staged = Path(staging) / "release"
            staged.mkdir()
            (staged / "model.joblib").write_bytes(serialized.getbuffer())
            if sha256_file(staged / "model.joblib") != model_sha256:
                raise ValueError("Staged model does not match the selected model")
            manifest = {
                "model_version": version,
                "identity": identity,
                "source": source_manifest,
                "model_sha256": model_sha256,
                "source_type": "SYNTHETIC",
                "not_real_world_performance": True,
                "feature_origin": source_manifest.get(
                    "feature_origin", "Simulated snapshots; not event-derived aggregates"
                ),
                "features": list(FEATURES),
                "label_horizon_days": 30,
                "trained_at": datetime.now(UTC).isoformat(),
                "evaluation_freeze": str(as_of),
                "limitations": [
                    "Synthetic historical holdout, not prospective live inference",
                    "Simulated labels are not the KKBox subscription-renewal definition",
                    "Repeated customers across cohorts; not unseen-customer evaluation",
                    "Predictive probabilities do not measure campaign uplift",
                ],
                **protocol,
            }
            (staged / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
            staged.rename(release)
    scores = [(version, *row) for row in predictions]
    publish(root, manifest, scores, snapshots=records, run_id=run_id, explanations=explanation_rows)
    return manifest
