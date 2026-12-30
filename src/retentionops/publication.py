"""The same typed publication must be constructible before activation and on every read."""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .data import CUTOFFS
from .delivery import CutoffTotals, DeliveryDiagnostic
from .drift import InputDrift
from .integrity import ExposurePoint, ReleaseFacts, ReviewPoint, verify_release
from .lineage import ReleaseLineage, published_lineage
from .revisions import InputRevisions
from .source_delivery import EVENT_SCHEMA, SourceDelivery, SourceDiagnostic, covers_windows

Probability = Annotated[float, Field(ge=0, le=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Overview(Contract):
    data_mode: Literal["SYNTHETIC"] = "SYNTHETIC"
    not_real_world_performance: Literal[True] = True
    model_version: str
    score_cutoff: date
    trained_at: datetime
    customers: Annotated[int, Field(ge=1)]
    average_precision: Probability
    baseline_average_precision: Probability
    roc_auc: Probability
    brier: Probability
    precision_at_10pct: Probability
    recall_at_10pct: Probability
    captured_churners: int
    log_loss: Annotated[float, Field(ge=0)]
    observed_churn_rate: Probability
    mean_predicted_risk: Probability
    high_risk_customers: int
    review_capacity: int
    test_churned: int
    fee_exposure: list[ExposurePoint]
    limitations: list[str]


class Cohort(Contract):
    as_of_date: date
    partition: Literal["train", "validation", "test"]
    eligible: int
    churned: int
    churn_rate: Probability
    mean_active_days: float
    auto_renew_share: Probability


class CohortPage(Contract):
    data_mode: Literal["SYNTHETIC"] = "SYNTHETIC"
    model_version: str
    label_freeze: date
    items: list[Cohort]


class DataQualitySummary(Contract):
    """Aggregate-only source, maturity, reconciliation, and holdout facts."""

    data_mode: Literal["SYNTHETIC"] = "SYNTHETIC"
    source_release_id: str
    model_version: str
    source_kind: Literal["event_derived", "snapshot"]
    score_cutoff: date
    evaluation_freeze: date
    source_complete_through: date | None
    source_coverage_status: Literal["verified", "not_declared"]
    source_rows: int
    source_event_revisions: int | None
    candidate_opportunities: int | None
    eligible_rows: int
    excluded_rows: int | None
    feature_rows: int
    scored_rows: int
    reconciliation_status: Literal["verified"]
    label_maturity_status: Literal["verified"]
    cohorts: list[Cohort]
    test_cohort_rows: int
    test_churned: int
    test_churn_rate: Probability
    validation_average_precision: Probability | None
    test_average_precision: Probability
    baseline_average_precision: Probability
    test_brier: Probability
    review_curve: list[ReviewPoint]
    review_capacity: int
    precision_at_10pct: Probability
    recall_at_10pct: Probability
    captured_churners: int


class RunInfo(Contract):
    run_id: str
    mode: str
    state: Literal["running", "succeeded", "failed"]
    started_at: datetime
    finished_at: datetime | None
    model_version: str | None
    output_rows: int | None
    elapsed_seconds: float | None
    error_type: str | None
    activity_failure: DeliveryDiagnostic | None = None
    source_failure: SourceDiagnostic | None = None


class UnfinishedAttempts(Contract):
    """Recorded starts without a finish, not a count of live processes."""

    count: Annotated[int, Field(ge=1)]
    oldest_run_id: str
    oldest_mode: str
    oldest_started_at: datetime


class JobPage(Contract):
    publication_present: bool
    items: list[RunInfo]
    unfinished: UnfinishedAttempts | None


class ActivitySummary(Contract):
    schema_version: Literal["activity-windows-v1"]
    delivery: Literal["matched", "not_checked"]
    receipt_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None
    scored: int
    comparable: int
    silent_30d: int
    sharp_decline: int
    cutoffs: Annotated[list[CutoffTotals], Field(max_length=len(CUTOFFS))] | None = None


class ModelStatus(Contract):
    data_mode: Literal["SYNTHETIC"] = "SYNTHETIC"
    model_version: str
    model_family: Literal["logistic_regression", "lightgbm", "hist_gradient_boosting"]
    selected_candidate: str
    selection_metric: str | None
    validation_average_precision: Probability | None
    selected_parameters: dict[str, int | float | str | bool]
    source_release_id: str
    event_release_id: str | None
    feature_origin: str
    dataset_sha256: str
    model_sha256: str
    publication_sha256: str | None
    feature_schema_sha256: str
    trained_at: datetime
    evaluation_freeze: date
    source_complete_through: date | None
    quality: dict[str, int | str]
    activity: ActivitySummary | None
    source_delivery: SourceDelivery | None = None
    input_drift: InputDrift | None = None
    input_revisions: InputRevisions | None = None
    mean_abs_shap: dict[str, float] | None
    features: list[str]
    limitations: list[str]
    runs: list[RunInfo]
    unfinished: UnfinishedAttempts | None


@dataclass(frozen=True)
class Publication:
    overview: Overview
    cohorts: CohortPage
    status: ModelStatus
    quality: DataQualitySummary
    lineage: ReleaseLineage | None


def verified_publication(
    conn: sqlite3.Connection, manifest: dict, history: JobPage | None = None
) -> Publication:
    facts = verify_release(conn, manifest)
    cohorts = _cohorts(manifest, facts)
    summary = _overview(manifest, facts)
    status = _model_status(manifest, facts, history)
    return Publication(
        overview=summary,
        cohorts=cohorts,
        status=status,
        lineage=published_lineage(manifest, facts),
        quality=_quality_summary(manifest, summary, cohorts, status, facts.review_curve),
    )


def _overview(manifest, facts: ReleaseFacts):
    values = facts.metrics
    return Overview(
        model_version=manifest["model_version"],
        score_cutoff=manifest["score_cutoff"],
        trained_at=manifest["trained_at"],
        customers=values["rows"],
        baseline_average_precision=manifest["metrics"]["test"]["constant_prior"][
            "average_precision"
        ],
        observed_churn_rate=values["positive_rate"],
        mean_predicted_risk=facts.mean_predicted_risk,
        high_risk_customers=facts.high_risk_customers,
        test_churned=values["positives"],
        review_capacity=values["selected_k"],
        captured_churners=next(p.captured for p in facts.review_curve if p.top_pct == 10),
        fee_exposure=facts.fee_exposure,
        precision_at_10pct=values["precision_at_10pct"],
        limitations=manifest["limitations"],
        **{
            key: values[key]
            for key in ("average_precision", "roc_auc", "brier", "recall_at_10pct", "log_loss")
        },
    )


def _cohorts(manifest, facts: ReleaseFacts):
    items = [
        Cohort(
            as_of_date=r.cutoff,
            partition=r.partition,
            eligible=r.eligible,
            churned=r.churned,
            churn_rate=r.churned / r.eligible,
            mean_active_days=r.active_days / r.eligible,
            auto_renew_share=r.auto_renew / r.eligible,
        )
        for r in facts.cohorts
    ]
    return CohortPage(
        model_version=manifest["model_version"],
        label_freeze=manifest["evaluation_freeze"],
        items=items,
    )


def _model_status(manifest, facts: ReleaseFacts, history: JobPage | None):
    selection = facts.selection
    events = manifest["source"].get("events", {})
    candidate = selection.get("selected_candidate", "logistic_regression")
    selected_result = next(
        (row for row in selection.get("candidates", []) if row["candidate"] == candidate),
        {},
    )
    activity = None
    if "activity" in manifest["source"]:
        activity = ActivitySummary.model_validate(manifest["source"]["activity"], strict=True)
        if (
            not events
            or activity.scored != manifest["cohorts"]["test"]["rows"]
            or not 0 <= activity.silent_30d <= activity.comparable <= activity.scored
            or not 0 <= activity.sharp_decline <= activity.comparable
            or (activity.delivery == "matched") != (activity.receipt_sha256 is not None)
        ):
            raise ValueError("Invalid activity evidence")
        if activity.cutoffs is not None and (
            activity.delivery != "matched"
            or len(activity.cutoffs) != len(facts.cohorts)
            or any(
                row.cutoff != str(cohort.cutoff)
                or row.eligible != cohort.eligible
                # The 90-day total contains the published 30-day count and up to 60 older days.
                or not 0 <= row.active_days - cohort.active_days <= 60 * row.eligible
                for row, cohort in zip(activity.cutoffs, facts.cohorts, strict=True)
            )
        ):
            raise ValueError("Activity cutoffs do not reconcile with the published cohorts")
    delivery = None
    if "source_delivery" in manifest["source"]:
        delivery = SourceDelivery.model_validate(manifest["source"]["source_delivery"])
        if (
            not events
            or events["schema_version"] != EVENT_SCHEMA
            or activity is None
            or not activity.cutoffs
            or delivery.activity_receipt_sha256 != activity.receipt_sha256
            or sum(row.revisions for row in delivery.feeds) != events["rows"]
            or sum(row.logical_events for row in delivery.feeds)
            != manifest["source"]["quality"]["logical_events"]
            or not covers_windows(delivery.feeds, activity.cutoffs)
        ):
            raise ValueError("Source delivery does not reconcile with the published release")
    revisions = None
    source = manifest["source"]
    if "input_revisions" in source:
        if not events or "input_drift" not in source:
            raise ValueError("Input revisions require monitored event features")
        revisions = InputRevisions.model_validate(source["input_revisions"])
        revisions.reconcile(
            facts.cohorts,
            manifest["evaluation_freeze"],
            source["quality"]["logical_events"],
            delivery,
        )
    return ModelStatus(
        model_version=manifest["model_version"],
        input_revisions=revisions,
        activity=activity,
        source_delivery=delivery,
        input_drift=manifest["source"].get("input_drift"),
        mean_abs_shap=facts.mean_abs_shap,
        model_family=selection.get("selected_model_family", "logistic_regression"),
        selected_candidate=candidate,
        selection_metric=selection.get("metric"),
        validation_average_precision=selected_result.get("average_precision"),
        selected_parameters=selection.get("selected_parameters", {}),
        source_release_id=manifest["source"]["source_release_id"],
        event_release_id=events.get("source_release_id"),
        feature_origin=manifest["feature_origin"],
        dataset_sha256=manifest["identity"]["dataset_sha256"],
        model_sha256=manifest["model_sha256"],
        publication_sha256=manifest["identity"].get("publication_sha256"),
        feature_schema_sha256=manifest["identity"]["feature_schema_sha256"],
        trained_at=manifest["trained_at"],
        evaluation_freeze=manifest["evaluation_freeze"],
        source_complete_through=events.get("complete_through"),
        quality=manifest["source"].get("quality", {}),
        features=manifest["features"],
        limitations=manifest["limitations"],
        runs=history.items if history else [],
        unfinished=history.unfinished if history else None,
    )


def _quality_summary(
    manifest,
    result: Overview,
    cohort_page: CohortPage,
    status: ModelStatus,
    curve: list[ReviewPoint],
):
    source = manifest["source"]
    quality = source.get("quality", {})
    events = source.get("events")
    test_cohort = cohort_page.items[-1]
    return DataQualitySummary(
        source_release_id=source["source_release_id"],
        model_version=manifest["model_version"],
        source_kind="event_derived" if events else "snapshot",
        score_cutoff=result.score_cutoff,
        evaluation_freeze=cohort_page.label_freeze,
        source_complete_through=events["complete_through"] if events else None,
        source_coverage_status="verified" if events else "not_declared",
        source_rows=events["rows"] if events else source["rows"],
        source_event_revisions=events["rows"] if events else None,
        candidate_opportunities=quality.get("candidate_opportunities"),
        eligible_rows=source["rows"],
        excluded_rows=quality.get("excluded_no_known_subscription"),
        feature_rows=sum(item.eligible for item in cohort_page.items),
        scored_rows=result.customers,
        reconciliation_status="verified",
        label_maturity_status="verified",
        cohorts=cohort_page.items,
        test_cohort_rows=test_cohort.eligible,
        test_churned=test_cohort.churned,
        test_churn_rate=test_cohort.churn_rate,
        validation_average_precision=status.validation_average_precision,
        test_average_precision=result.average_precision,
        baseline_average_precision=result.baseline_average_precision,
        test_brier=result.brier,
        review_curve=curve,
        review_capacity=result.review_capacity,
        captured_churners=result.captured_churners,
        precision_at_10pct=result.precision_at_10pct,
        recall_at_10pct=result.recall_at_10pct,
    )
