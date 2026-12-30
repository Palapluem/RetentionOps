"""Typed read-only synthetic analytics; bind to loopback until cloud auth is approved."""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import __version__, serving
from .integrity import MODEL_PATTERN
from .local_ai import LocalInsight, generate_insight
from .serving import Contract, CustomerDetail, ModelStatus, Overview, RiskPage, Workspace
from .storage import read_connection
from .system_status import SystemStatus, inspect_system


class Health(Contract):
    status: Literal["ok"] = "ok"
    data_mode: Literal["SYNTHETIC"] = "SYNTHETIC"


class Ready(Health):
    model_version: str


class ErrorDetail(Contract):
    detail: str


class ValidationError(BaseModel):
    loc: list[str | int]
    msg: str
    type: str
    input: object = None
    ctx: dict = Field(default_factory=dict)


class HTTPValidationError(Contract):
    # FastAPI reports field errors as a list; cross-field checks return a message.
    detail: str | list[ValidationError]


# One scan and at most 15 waiters per application. The web proxy waits five seconds.
VERIFICATION_CAPACITY = 16
VERIFICATION_WAIT_SECONDS = 3.0
BUSY_RESPONSE = {
    "model": ErrorDetail,
    "description": "Verification busy",
    "headers": {
        "Retry-After": {
            "description": "Seconds to wait. Present only when verification capacity is busy.",
            "schema": {"type": "integer", "const": 1},
        }
    },
}
READ_ERRORS = {
    503: {**BUSY_RESPONSE, "description": "Verification busy or publication unavailable"}
}
FILTER_ERRORS = {
    **READ_ERRORS,
    422: {"model": HTTPValidationError, "description": "Invalid, repeated or unsupported filter"},
}
REVIEW_ERRORS = {
    **FILTER_ERRORS,
    409: {"model": ErrorDetail, "description": "Ranking no longer active"},
}
INSIGHT_HEADER = "X-RetentionOps-Local-Insight"


def check_filters(request: Request, allowed: set[str]) -> None:
    params = request.query_params
    if not params.keys() <= allowed or len(params.multi_items()) != len(params):
        raise HTTPException(422, "Use only supported filters, each at most once.")


def risk_filters(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    search: Annotated[str, Query(max_length=32, pattern=r"^[A-Za-z0-9-]*$")] = "",
    band: Literal["all", "high", "watch", "low"] = "all",
    auto_renew: Annotated[int | None, Query(ge=0, le=1)] = None,
    top_pct: Annotated[
        int | None, Query(ge=5, le=100, multiple_of=5, description="Requires model_version.")
    ] = None,
    model_version: Annotated[str | None, Query(pattern=MODEL_PATTERN)] = None,
) -> dict:
    if top_pct is not None and model_version is None:
        raise HTTPException(422, "A review queue requires its model version.")
    criteria = dict(
        limit=limit,
        offset=offset,
        search=search,
        band=band,
        auto_renew=auto_renew,
        top_pct=top_pct,
        model_version=model_version,
    )
    check_filters(request, set(criteria))
    return criteria


def create_app(root: Path | None = None) -> FastAPI:
    data_root = (root or Path(os.getenv("RETENTIONOPS_ROOT", "."))).resolve()
    application = FastAPI(title="RetentionOps Synthetic Analytics API", version=__version__)

    @application.middleware("http")
    async def response_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    # Bound both the workers waiting for a scan and their time spent waiting.
    # Neither rejected nor waiting requests hold a SQLite snapshot.
    capacity = BoundedSemaphore(VERIFICATION_CAPACITY)
    verification = Lock()

    def busy():
        return HTTPException(
            503, "Verification is busy. Retry shortly.", headers={"Retry-After": "1"}
        )

    @contextmanager
    def verification_slot():
        if not capacity.acquire(blocking=False):
            raise busy()
        try:
            if not verification.acquire(timeout=VERIFICATION_WAIT_SECONDS):
                raise busy()
            try:
                yield
            finally:
                verification.release()
        finally:
            capacity.release()

    def query(function, *args, **kwargs):
        try:
            with read_connection(data_root) as conn:
                return function(conn, *args, **kwargs)
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as exc:
            logging.warning("Publication read unavailable: %s", type(exc).__name__)
            raise HTTPException(
                503, "No valid publication. Inspect pipeline status and retry."
            ) from exc

    def read(function, *args, **kwargs):
        with verification_slot():
            return query(function, *args, **kwargs)

    @application.get("/health", response_model=Health)
    async def health():
        return Health()

    @application.get("/ready", response_model=Ready, responses=READ_ERRORS)
    def ready():
        state = read(serving.publication)
        return Ready(model_version=state.overview.model_version)

    @application.get("/api/v1/overview", response_model=Overview, responses=READ_ERRORS)
    def overview():
        return read(serving.publication).overview

    @application.get("/api/v1/risk", response_model=RiskPage, responses=REVIEW_ERRORS)
    def risk(criteria: Annotated[dict, Depends(risk_filters)]):
        return read(lambda conn: serving.risk(conn, serving.publication(conn), **criteria))

    @application.get("/api/v1/cohorts", response_model=serving.CohortPage, responses=READ_ERRORS)
    def cohorts():
        return read(serving.publication).cohorts

    @application.get("/api/v1/model-status", response_model=ModelStatus, responses=READ_ERRORS)
    def model_status():
        return read(lambda conn: serving.publication(conn, history=serving.jobs(conn)).status)

    @application.get("/api/v1/workspace", response_model=Workspace, responses=REVIEW_ERRORS)
    def workspace(criteria: Annotated[dict, Depends(risk_filters)]):
        return read(serving.workspace, **criteria)

    @application.get(
        "/api/v1/jobs",
        response_model=serving.JobPage,
        responses={503: {"model": ErrorDetail, "description": "Job history unavailable"}},
    )
    def jobs():
        if not (data_root / "artifacts/serving.sqlite").exists():
            return serving.JobPage(publication_present=False, items=[], unfinished=None)
        return query(serving.jobs)  # Operational history does not scan the publication.

    def inspect_local():
        with verification_slot():
            return inspect_system(data_root)

    @application.get(
        "/api/v1/system-status",
        response_model=SystemStatus,
        responses={
            503: BUSY_RESPONSE,
            422: FILTER_ERRORS[422],
            409: {
                "model": ErrorDetail,
                "description": "Active release or latest observation changed",
            },
        },
    )
    def system_status(
        request: Request,
        quality_run: Annotated[str | None, Query(pattern=r"^[a-f0-9]{64}$")] = None,
        model_version: Annotated[str | None, Query(pattern=MODEL_PATTERN)] = None,
    ):
        check_filters(request, {"quality_run", "model_version"})
        status = inspect_local()
        if model_version is not None and (
            status.active_release is None or status.active_release.model_version != model_version
        ):
            raise HTTPException(409, "Active release changed or is unavailable. Open System again.")
        reviews = status.quality_reviews
        if quality_run is not None and (not reviews or reviews[0].run_id != quality_run):
            raise HTTPException(
                409, "Quality observation changed or is unavailable. Open System again."
            )
        return status

    @application.post(
        "/api/v1/insights",
        response_model=LocalInsight,
        responses={
            403: {"model": ErrorDetail, "description": "Local UI action required"},
            503: BUSY_RESPONSE,
        },
        openapi_extra={
            "parameters": [
                {
                    "in": "header",
                    "name": INSIGHT_HEADER,
                    "required": True,
                    "schema": {"type": "string", "const": "generate"},
                }
            ]
        },
    )
    def local_insight(request: Request):
        outcome = "failed"
        try:
            # Check explicitly so missing or ambiguous actions remain 403, not 422.
            if request.headers.getlist(INSIGHT_HEADER) != ["generate"]:
                raise HTTPException(
                    403, "Local insight must be requested through the same-origin UI"
                )
            result = generate_insight(inspect_local)
            outcome = result.reason or result.status
            return result
        except HTTPException as exc:
            outcome = f"http_{exc.status_code}"
            raise
        finally:
            # Bounded outcomes only; no prompt, payload, identifiers or provider text.
            logging.getLogger(__name__).info("Local insight outcome=%s", outcome)

    @application.get(
        "/api/v1/customers/{customer_id}",
        response_model=CustomerDetail,
        responses={
            **FILTER_ERRORS,
            404: {"model": ErrorDetail, "description": "Unknown release or customer"},
        },
    )
    def customer(
        request: Request,
        customer_id: Annotated[str, PathParam(pattern=r"^SYN-[0-9]{5,7}$")],
        model_version: Annotated[str | None, Query(pattern=MODEL_PATTERN)] = None,
    ):
        check_filters(request, {"model_version"})
        return read(serving.customer, customer_id, model_version)

    @application.get("/", response_class=HTMLResponse, include_in_schema=False)
    def dashboard():
        return (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")

    return application


app = create_app()
