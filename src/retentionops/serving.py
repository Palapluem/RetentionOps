"""Read one verified publication and serve bounded views from the same transaction."""

import json
from datetime import date
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field

from .data import FEATURES
from .integrity import SCORE_ORDER
from .publication import (
    CohortPage,
    Contract,
    DataQualitySummary,
    ModelStatus,
    Overview,
    Probability,
    Publication,
    RunInfo,
    verified_publication,
)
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


class JobPage(Contract):
    publication_present: bool
    items: list[RunInfo]


class CustomerDetail(Contract):
    customer_id: str
    model_version: str
    as_of_date: date
    churn_probability: Probability
    risk_band: Band
    features: dict[str, float]
    feature_max_event_at: date
    source_max_available_at: date
    source_release_id: str


class Workspace(Contract):
    overview: Overview
    risk: RiskPage
    cohorts: CohortPage
    status: ModelStatus


def publication(conn, manifest=None, *, runs=None) -> Publication:
    if manifest is None:
        manifest = active_manifest(conn)
    return verified_publication(conn, manifest, runs if runs is not None else _runs(conn))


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


def _runs(conn):
    rows = conn.execute("SELECT * FROM pipeline_runs ORDER BY started_at DESC LIMIT 10")
    return [RunInfo(**dict(row)) for row in rows]


def jobs(conn):
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    runs = _runs(conn) if "pipeline_runs" in tables else []
    publication = (
        bool(conn.execute("SELECT 1 FROM active_release WHERE slot=1").fetchone())
        if "active_release" in tables
        else False
    )
    return JobPage(publication_present=publication, items=runs)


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
    return CustomerDetail(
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
    release = publication(conn)
    return Workspace(
        overview=release.overview,
        risk=risk(conn, release, **filters),
        cohorts=release.cohorts,
        status=release.status,
    )
