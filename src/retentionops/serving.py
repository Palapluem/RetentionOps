"""Read one verified publication and serve bounded views from the same transaction."""

import json
import logging
import sqlite3
from datetime import date
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field

from .data import FEATURES, parse_source_object
from .delivery import DeliveryDiagnostic, diagnostic_hash
from .integrity import SCORE_ORDER
from .publication import (
    CohortPage,
    Contract,
    DataQualitySummary,
    JobPage,
    ModelStatus,
    Overview,
    Probability,
    Publication,
    RunInfo,
    UnfinishedAttempts,
    verified_publication,
)
from .source_delivery import SourceDiagnostic
from .storage import active_manifest, pinned_manifest

Band = Literal["high", "watch", "low"]


class RiskItem(Contract):
    customer_id: Annotated[str, Field(pattern=r"^SYN-[0-9]{5,7}$")]
    as_of_date: date
    churn_probability: Probability
    risk_band: Band
    active_days_30d: int
    payment_failures_90d: int
    tenure_months: int
    monthly_fee: float
    auto_renew: int


class RiskPage(Contract):
    data_mode: Literal["SYNTHETIC"] = "SYNTHETIC"
    model_version: str
    total: int
    limit: int
    offset: int
    items: list[RiskItem]


class ScoreExplanation(Contract):
    method: Literal["interventional-probability-shap-v1"]
    base_probability: Probability
    background_rows: int
    contributions: dict[str, float]


class CustomerDetail(Contract):
    customer_id: str
    model_version: str
    as_of_date: date
    churn_probability: Probability
    risk_band: Band
    features: dict[str, float]
    explanation: ScoreExplanation | None
    feature_max_event_at: date
    source_max_available_at: date
    source_release_id: str


class Workspace(Contract):
    overview: Overview
    risk: RiskPage
    cohorts: CohortPage
    status: ModelStatus


def publication(conn, manifest=None, *, history: JobPage | None = None) -> Publication:
    if manifest is None:
        manifest = active_manifest(conn)
    # Score-only reads must not depend on the size or validity of unrelated job history.
    return verified_publication(conn, manifest, history)


def data_quality(conn, manifest) -> DataQualitySummary:
    return publication(conn, manifest).quality


def risk_band(probability):
    return "high" if probability >= 0.4 else "watch" if probability >= 0.2 else "low"


def risk(
    conn,
    release: Publication,
    limit=20,
    offset=0,
    search="",
    band="all",
    auto_renew=None,
    top_pct=None,
    model_version=None,
):
    summary = release.overview
    if model_version is not None and model_version != summary.model_version:
        raise HTTPException(
            409, "The active release changed. This link refers to an earlier ranking."
        )
    clauses = ["p.model_version=?", "p.as_of_date=?"]
    params = [summary.model_version, summary.score_cutoff.isoformat()]
    if top_pct is not None:
        # Narrow the original ranked prefix. Never refill it from lower ranks after filtering.
        capacity = next(p.reviewed for p in release.quality.review_curve if p.top_pct == top_pct)
        clauses.append(
            "p.customer_id IN (SELECT p.customer_id FROM predictions p "
            f"WHERE p.model_version=? AND p.as_of_date=? ORDER BY {SCORE_ORDER} LIMIT ?)"
        )
        params.extend([summary.model_version, summary.score_cutoff.isoformat(), capacity])
    if search:
        clauses.append("p.customer_id LIKE ?")
        params.append(f"%{search}%")
    if band == "high":
        clauses.append("p.churn_probability >= 0.4")
    elif band == "watch":
        clauses.append("p.churn_probability >= 0.2 AND p.churn_probability < 0.4")
    elif band == "low":
        clauses.append("p.churn_probability < 0.2")
    if auto_renew is not None:
        clauses.append("json_extract(f.snapshot,'$.auto_renew')=?")
        params.append(auto_renew)
    table = (
        "predictions p JOIN feature_snapshots f ON p.model_version=f.model_version "
        "AND p.customer_id=f.customer_id AND p.as_of_date=f.as_of_date"
    )
    where = " AND ".join(clauses)
    count = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT p.*,f.snapshot FROM {table} WHERE {where} ORDER BY {SCORE_ORDER} LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    items = []
    for row in rows:
        snapshot = json.loads(row["snapshot"])
        items.append(
            RiskItem(
                customer_id=row["customer_id"],
                as_of_date=row["as_of_date"],
                churn_probability=row["churn_probability"],
                risk_band=risk_band(row["churn_probability"]),
                **{feature: snapshot[feature] for feature in FEATURES},
            )
        )
    return RiskPage(
        model_version=summary.model_version,
        total=count,
        limit=limit,
        offset=offset,
        items=items,
    )


def _attach_failures(conn, runs: list[RunInfo], *, source: bool) -> None:
    table = "source_failures" if source else "activity_failures"
    error = "SourceDeliveryMismatch" if source else "ActivityDeliveryMismatch"
    # Only look up relevant failures on the bounded history page. Bad optional
    # diagnostics must not hide jobs, block score reads or contaminate another run.
    targets = {
        run.run_id: run
        for run in runs
        if run.mode == "event-source"
        and run.state == "failed"
        and run.error_type == error
        and run.finished_at is not None
        and run.model_version is None
        and run.output_rows is None
    }
    if not targets:
        return
    placeholders = ",".join("?" for _ in targets)
    try:
        rows = conn.execute(
            f"SELECT run_id, diagnostic, diagnostic_sha256 FROM {table} "
            f"WHERE run_id IN ({placeholders}) AND typeof(diagnostic)='text' "
            "AND length(CAST(diagnostic AS BLOB)) <= 4096 "
            "AND typeof(diagnostic_sha256)='text' AND length(CAST(diagnostic_sha256 AS BLOB))=64",
            tuple(targets),
        )
        for key, raw, digest in rows:
            if diagnostic_hash(key, raw) != digest:
                continue
            try:
                detail = parse_source_object(raw)
                if source:
                    targets[key].source_failure = SourceDiagnostic.model_validate(detail)
                else:
                    targets[key].activity_failure = DeliveryDiagnostic.model_validate(detail)
            except (ValueError, RecursionError):
                logging.warning("Invalid delivery diagnostic omitted")
    except sqlite3.Error:
        logging.warning("Delivery diagnostics unavailable")


def jobs(conn) -> JobPage:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    runs = []
    unfinished = None
    if "pipeline_runs" in tables:
        rows = conn.execute(
            "SELECT * FROM pipeline_runs ORDER BY started_at DESC, run_id DESC LIMIT 10"
        )
        runs = [RunInfo(**dict(row)) for row in rows]
        if "activity_failures" in tables:
            _attach_failures(conn, runs, source=False)
        if "source_failures" in tables:
            _attach_failures(conn, runs, source=True)
        # Count the full set before limiting the example. A newer success cannot close it.
        oldest = conn.execute(
            """SELECT COUNT(*) OVER () AS count, run_id AS oldest_run_id,
                      mode AS oldest_mode, started_at AS oldest_started_at
               FROM pipeline_runs WHERE state='running' AND finished_at IS NULL
               ORDER BY started_at, run_id LIMIT 1"""
        ).fetchone()
        if oldest is not None:
            unfinished = UnfinishedAttempts(**dict(oldest))
    publication = (
        bool(conn.execute("SELECT 1 FROM active_release WHERE slot=1").fetchone())
        if "active_release" in tables
        else False
    )
    return JobPage(publication_present=publication, items=runs, unfinished=unfinished)


def customer(conn, customer_id, version=None):
    manifest = pinned_manifest(conn, version) if version else active_manifest(conn)
    if manifest is None:
        raise HTTPException(404, "Model release not found")
    publication(conn, manifest)
    row = conn.execute(
        "SELECT p.*,f.snapshot FROM predictions p JOIN feature_snapshots f "
        "ON p.model_version=f.model_version AND p.customer_id=f.customer_id "
        "AND p.as_of_date=f.as_of_date WHERE p.model_version=? AND p.customer_id=? "
        "AND p.as_of_date=?",
        (manifest["model_version"], customer_id, manifest["score_cutoff"]),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Customer not in this scored cohort")
    snapshot = json.loads(row["snapshot"])
    evidence = manifest["identity"]["config"].get("explanation")
    explanation = None
    if evidence is not None:
        encoded = conn.execute(
            "SELECT contributions FROM score_explanations "
            "WHERE model_version=? AND customer_id=? AND as_of_date=?",
            (manifest["model_version"], customer_id, row["as_of_date"]),
        ).fetchone()[0]
        explanation = ScoreExplanation(
            method=evidence["method"],
            base_probability=evidence["base_probability"],
            background_rows=evidence["background_rows"],
            contributions=dict(zip(FEATURES, json.loads(encoded), strict=True)),
        )
    return CustomerDetail(
        explanation=explanation,
        customer_id=customer_id,
        model_version=manifest["model_version"],
        as_of_date=row["as_of_date"],
        churn_probability=row["churn_probability"],
        risk_band=risk_band(row["churn_probability"]),
        features={f: snapshot[f] for f in FEATURES},
        feature_max_event_at=snapshot["feature_max_event_at"],
        source_max_available_at=snapshot["source_max_available_at"],
        source_release_id=manifest["source"]["source_release_id"],
    )


def workspace(conn, **filters):
    release = publication(conn, history=jobs(conn))
    return Workspace(
        overview=release.overview,
        risk=risk(conn, release, **filters),
        cohorts=release.cohorts,
        status=release.status,
    )
