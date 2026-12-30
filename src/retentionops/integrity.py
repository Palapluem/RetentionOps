"""Check materialized release facts in the caller's SQLite transaction."""

import hashlib
import json
import math
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from itertools import islice
from typing import Literal

from .attribution import verify_attributions
from .data import (
    CUTOFFS,
    FEATURE_SCHEMA_SHA256,
    FEATURES,
    LABEL_HORIZON_DAYS,
    Snapshot,
    canonical_hash,
    check_label_deadline,
    parse_source_object,
)
from .drift import InputMonitor
from .source_delivery import EVENT_SCHEMA

MODEL_PATTERN = r"^synthetic-(?:logreg|lightgbm|hgb)-[a-f0-9]{64}$"
CURRENT_PROTOCOL = "temporal-v3-histogram-selection"
MODEL_PREFIXES = {
    "temporal-v2-validation-selection": {
        "logistic_regression": "synthetic-logreg",
        "lightgbm": "synthetic-lightgbm",
    },
    CURRENT_PROTOCOL: {
        "logistic_regression": "synthetic-logreg",
        "hist_gradient_boosting": "synthetic-hgb",
    },
}

Partition = Literal["train", "validation", "test"]
PARTITIONS: dict[Partition, tuple[date, ...]] = {
    "train": CUTOFFS[:2],
    "validation": (CUTOFFS[2],),
    "test": (CUTOFFS[3],),
}


@dataclass
class CohortTotals:
    cutoff: date
    partition: Partition
    eligible: int = 0
    churned: int = 0
    active_days: int = 0
    activity_counts: list[int] = field(default_factory=lambda: [0] * 31)
    payment_failures: int = 0
    rows_with_failures: int = 0
    max_failures: int = 0
    auto_renew: int = 0
    last_label: date = date.min


def encoded_features(records: list[Snapshot]) -> list[tuple[str, str, str]]:
    return sorted((r.customer_id, str(r.as_of_date), r.model_dump_json()) for r in records)


class _PublicationDigest:
    """Preserve the original framing while accepting one ordered feature row at a time."""

    def __init__(self):
        self.digest = hashlib.sha256(b"features\n")
        self.encoder = json.JSONEncoder(separators=(",", ":"), allow_nan=False)

    def add_row(self, row) -> None:
        self.digest.update(self.encoder.encode(tuple(row)).encode() + b"\n")

    def finish(self, model_sha256: str, scores: Iterable) -> str:
        self.digest.update(b"scores\n")
        for row in scores:
            self.add_row(row)
        return canonical_hash(
            {"model_sha256": model_sha256, "rows_sha256": self.digest.hexdigest()}
        )


def publication_hash(model_sha256: str, features: Iterable, scores: Iterable) -> str:
    """Hash keyed rows in customer/cutoff order, without the circular model version."""
    digest = _PublicationDigest()
    for row in features:
        digest.add_row(row)
    return digest.finish(model_sha256, scores)


def cohort_rows(conn: sqlite3.Connection, manifest: dict) -> list[CohortTotals]:
    """Validate all observations and reconcile the publication digest in the same scan."""
    freeze = date.fromisoformat(manifest["evaluation_freeze"])
    source = manifest["source"]
    cohorts = {
        str(cutoff): CohortTotals(cutoff, name)
        for name, dates in PARTITIONS.items()
        for cutoff in dates
    }
    if (
        source["cutoffs"] != list(cohorts)
        or manifest["score_cutoff"] != str(CUTOFFS[-1])
        or manifest["label_horizon_days"] != LABEL_HORIZON_DAYS
        or set(manifest["cohorts"]) != set(PARTITIONS)
    ):
        raise ValueError("Publication does not follow the temporal split")

    identity = manifest["identity"]
    monitor = InputMonitor() if "input_drift" in source else None
    digest = _PublicationDigest() if "publication_sha256" in identity else None
    version = (manifest["model_version"],)
    previous_customer = None
    distinct_customers = 0
    for stored in conn.execute(
        "SELECT customer_id, as_of_date, snapshot FROM feature_snapshots "
        "WHERE model_version=? ORDER BY customer_id, as_of_date",
        version,
    ):
        customer, cutoff, raw = stored
        if customer != previous_customer:
            distinct_customers += 1
            previous_customer = customer
        if digest is not None:
            digest.add_row(stored)  # Original stored text, never a reserialized Snapshot.
        else:
            # Legacy rows lack a digest of the serializer's exact output. SQLite and
            # Pydantic disagree on which duplicate JSON key wins.
            try:
                parse_source_object(raw)
            except RecursionError as exc:
                raise ValueError("Invalid legacy snapshot") from exc
        cohort = cohorts[cutoff]
        row = Snapshot.model_validate_json(raw, strict=True)
        if row.customer_id != customer or row.as_of_date != cohort.cutoff:
            raise ValueError("Feature key disagrees with its stored observation")
        if monitor is not None:
            monitor.add(row)
        cohort.eligible += 1
        cohort.churned += row.churn_30d
        cohort.active_days += row.active_days_30d
        cohort.activity_counts[row.active_days_30d] += 1
        cohort.payment_failures += row.payment_failures_90d
        cohort.rows_with_failures += row.payment_failures_90d > 0
        cohort.max_failures = max(cohort.max_failures, row.payment_failures_90d)
        cohort.auto_renew += row.auto_renew
        cohort.last_label = max(cohort.last_label, row.label_available_at)

    if digest is not None:
        scores = conn.execute(
            "SELECT customer_id, as_of_date, churn_probability FROM predictions "
            "WHERE model_version=? ORDER BY customer_id, as_of_date",
            version,
        )
        if digest.finish(manifest["model_sha256"], scores) != identity["publication_sha256"]:
            raise ValueError("Published content does not match the model identity")

    if monitor is not None and (
        not isinstance(source.get("events"), dict)
        or source["events"].get("schema_version") != EVENT_SCHEMA
        or canonical_hash(monitor.report().model_dump(mode="json"))
        != canonical_hash(source["input_drift"])
    ):
        raise ValueError("Input drift evidence does not match verified event features")
    for cohort in cohorts.values():
        if cohort.eligible:
            check_label_deadline(cohort.cutoff, cohort.last_label, freeze)
    for name, dates in PARTITIONS.items():
        cutoffs = list(map(str, dates))
        rows = [cohorts[d] for d in cutoffs]
        recorded = manifest["cohorts"][name]
        last_label = max(r.last_label for r in rows)
        if (
            any(r.eligible == 0 for r in rows)
            or recorded["cutoffs"] != cutoffs
            or recorded["rows"] != sum(r.eligible for r in rows)
            or recorded["max_label_available_at"] != str(last_label)
        ):
            raise ValueError("Published cohort counts or maturity disagree with the manifest")

    # Some customers may lack a known subscription at every cutoff. Never invent extras.
    if "events" in source and distinct_customers > source["quality"]["customers"]:
        raise ValueError("More distinct feature customers than event customers")
    if sum(r.eligible for r in cohorts.values()) != source["rows"]:
        raise ValueError("Feature/source reconciliation failed")
    # Previous model identities recorded the two training months as one partition only.
    counts = {d: {"rows": r.eligible, "churned": r.churned} for d, r in cohorts.items()}
    if "cutoff_counts" in identity and counts != identity["cutoff_counts"]:
        raise ValueError("Published cutoff counts do not match the model identity")
    return list(cohorts.values())


# The queue and the historical capture chart must break equal scores identically.
SCORE_ORDER = "p.churn_probability DESC, p.customer_id"


@dataclass(frozen=True)
class ReviewPoint:
    top_pct: int
    reviewed: int
    captured: int


@dataclass(frozen=True)
class ExposurePoint:
    top_pct: int
    reviewed: int
    monthly_fees: float
    risk_weighted_fees: float
    expected_churners: float


def review_curve(
    conn, manifest, metrics, churned: int, *, exposure: list[ExposurePoint] | None = None
) -> list[ReviewPoint]:
    """Counts and economics share the same ranking; scenarios never consume labels."""
    rows = conn.execute(
        "SELECT json_extract(f.snapshot,'$.churn_30d'), p.churn_probability, "
        "json_extract(f.snapshot,'$.monthly_fee') FROM predictions p "
        "JOIN feature_snapshots f USING(model_version, customer_id, as_of_date) "
        f"WHERE p.model_version=? AND p.as_of_date=? ORDER BY {SCORE_ORDER}",
        (manifest["model_version"], manifest["score_cutoff"]),
    )
    points = []
    reviewed = captured = 0
    squared_error = 0.0
    fees = weighted = expected = 0.0
    for pct in range(5, 101, 5):
        target = (metrics["rows"] * pct + 99) // 100
        for label, probability, fee in islice(rows, target - reviewed):
            if exposure is not None:
                fees += fee
                weighted += fee * probability
                expected += probability
            captured += label
            squared_error += (probability - label) ** 2
        reviewed = target
        points.append(ReviewPoint(pct, reviewed, captured))
        if exposure is not None:
            exposure.append(ExposurePoint(pct, reviewed, fees, weighted, expected))

    # Also catch order-preserving score drift on legacy releases without a row digest.
    if not reviewed or not math.isclose(
        squared_error / reviewed, metrics["brier"], rel_tol=1e-10, abs_tol=1e-12
    ):
        raise ValueError("Published probabilities disagree with the holdout Brier score")
    decile = next(point for point in points if point.top_pct == 10)
    k, captured = decile.reviewed, decile.captured
    if (
        points[-1].captured != churned
        or metrics["selected_k"] != k
        or not 0 < churned < metrics["rows"]
        or metrics["positives"] != churned
        or metrics["positive_rate"] != churned / metrics["rows"]
        or metrics["precision_at_10pct"] != captured / k
        or metrics["recall_at_10pct"] != captured / churned
    ):
        raise ValueError("Holdout outcomes or review counts disagree with the selected model")
    return points


def _verify_source(manifest: dict) -> None:
    source = manifest["source"]
    identity = manifest["identity"]
    if (
        identity["source_manifest_sha256"] != canonical_hash(source)
        or identity["dataset_sha256"] != source["dataset_sha256"]
        or identity["evaluation_freeze"] != manifest["evaluation_freeze"]
        or source["source_type"] != "SYNTHETIC"
        or manifest["source_type"] != "SYNTHETIC"
        or manifest.get("not_real_world_performance") is not True
        or identity["feature_schema_sha256"] != FEATURE_SCHEMA_SHA256
    ):
        raise ValueError("Published source does not match the model identity")
    if "events" not in source:
        if "quality" in source or "feature_release_id" in source:
            raise ValueError("Incomplete event lineage")
        return

    events = source["events"]
    quality = source["quality"]
    watermark = date.fromisoformat(events["complete_through"])
    freeze = date.fromisoformat(manifest["evaluation_freeze"])
    if (
        watermark < freeze
        or quality["freeze"] != str(freeze)
        or quality["complete_through"] != str(watermark)
        or events["source_type"] != "SYNTHETIC"
        or not events["source_release_id"]
        or events["rows"] != quality["input_event_revisions"]
        or quality["eligible_rows"] != source["rows"]
        or quality["excluded_no_known_subscription"] < 0
        or quality["candidate_opportunities"] != quality["customers"] * len(CUTOFFS)
        or quality["candidate_opportunities"]
        != source["rows"] + quality["excluded_no_known_subscription"]
    ):
        raise ValueError("Published event coverage or opportunity counts do not reconcile")


def evaluation_hash(record: dict) -> str:
    return canonical_hash({"selection": record["selection"], "metrics": record["metrics"]})


def _model_selection(manifest: dict) -> tuple[dict, dict]:
    """Only the original fixed baseline stored its holdout under logistic_regression."""
    identity = manifest["identity"]
    config = identity["config"]
    test = manifest["metrics"]["test"]
    if manifest["features"] != list(FEATURES):
        raise ValueError("Unexpected model inputs")
    if (
        "evaluation_sha256" in identity
        and evaluation_hash(manifest) != identity["evaluation_sha256"]
    ):
        raise ValueError("Published evaluation does not match the model identity")
    if config["protocol"] == "temporal-v1":
        selection, metrics, prefix = {}, test["logistic_regression"], "synthetic-logreg"
    elif config["protocol"] in MODEL_PREFIXES:
        selection = manifest["selection"]
        metrics = test["selected_model"]
        if (
            config["protocol"] == CURRENT_PROTOCOL
            and not {"evaluation_sha256", "publication_sha256", "cutoff_counts"} <= identity.keys()
        ):
            raise ValueError("Missing publication evidence for histogram selection")
        prefix = MODEL_PREFIXES[config["protocol"]].get(config["selected_model_family"])
        if prefix is None:
            raise ValueError("Unsupported model family for evaluation protocol")
        if any(
            selection[key] != config[key]
            for key in ("selected_candidate", "selected_model_family", "selected_parameters")
        ):
            raise ValueError("Selected model disagrees with the model identity")
    else:
        raise ValueError("Unsupported evaluation protocol")
    if manifest["model_version"] != f"{prefix}-{canonical_hash(identity)}":
        raise ValueError("Invalid model identity")
    return selection, metrics


@dataclass(frozen=True)
class ReleaseFacts:
    cohorts: list[CohortTotals]
    selection: dict
    metrics: dict
    mean_predicted_risk: float
    high_risk_customers: int
    review_curve: list[ReviewPoint]
    fee_exposure: list[ExposurePoint]
    mean_abs_shap: dict[str, float] | None


def verify_release(conn: sqlite3.Connection, manifest: dict) -> ReleaseFacts:
    """Verify the persisted rows before activating a release and on every serving read."""
    _verify_source(manifest)
    selection, metrics = _model_selection(manifest)
    cohorts = cohort_rows(conn, manifest)
    test = cohorts[-1]
    total, joined, earliest, latest, mean_risk, high_risk = conn.execute(
        """SELECT COUNT(*), COUNT(f.customer_id), MIN(p.as_of_date), MAX(p.as_of_date),
                  AVG(p.churn_probability), SUM(p.churn_probability >= 0.4)
           FROM predictions p LEFT JOIN feature_snapshots f
           USING(model_version, customer_id, as_of_date) WHERE p.model_version=?""",
        (manifest["model_version"],),
    ).fetchone()
    if (
        not total == joined == test.eligible == metrics["rows"]
        or not earliest == latest == manifest["score_cutoff"]
    ):
        raise ValueError("Score keys or cutoff do not reconcile with the test cohort")
    exposure = []
    curve = review_curve(conn, manifest, metrics, test.churned, exposure=exposure)
    return ReleaseFacts(
        cohorts=cohorts,
        selection=selection,
        metrics=metrics,
        mean_predicted_risk=mean_risk,
        high_risk_customers=high_risk,
        review_curve=curve,
        fee_exposure=exposure,
        mean_abs_shap=verify_attributions(conn, manifest, total),
    )
