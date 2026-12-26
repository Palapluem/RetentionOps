"""Optional local-only Ollama insights over an allowlisted aggregate snapshot."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, date, datetime
from http.client import HTTPException
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field

from .data import parse_source_object
from .serving import Contract, DataQualitySummary
from .system_status import SystemStatus

ObservationId = Literal[
    "event_coverage_verified",
    "snapshot_watermark_not_declared",
    "publication_reconciled",
    "model_above_baseline",
    "model_not_above_baseline",
    "test_cohort_mature",
    "top_decile_capture",
    "exclusions_present",
]
NextStepId = Literal[
    "review_cohort_denominators",
    "compare_validation_and_holdout",
    "confirm_source_watermark",
]
UnavailableReason = Literal[
    "no_publication",
    "publication_unavailable",
    "publication_changed",
    "runtime_unavailable",
    "model_not_installed",
    "timeout",
    "runtime_busy",
    "rate_limited",
    "invalid_response",
    "unsafe_runtime_url",
    "local_only_unverified",
]


class InsightObservation(Contract):
    id: ObservationId
    text: str


class LocalInsight(Contract):
    status: Literal["ready", "unavailable"]
    generated_at: datetime
    model: str | None
    source_release_id: str | None
    model_version: str | None
    score_cutoff: date | None
    advisory_only: Literal[True] = True
    observations: list[InsightObservation] = Field(default_factory=list, max_length=2)
    next_step_id: NextStepId | None
    next_step: str | None
    reason: UnavailableReason | None


class _ModelSelection(Contract):
    observation_ids: list[ObservationId] = Field(min_length=1, max_length=2)
    next_step: NextStepId


def _base_url_is_local(base_url: str) -> bool:
    try:
        parsed = urlsplit(base_url)
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"127.0.0.1", "localhost"}
            and parsed.port == 11434
            and parsed.username is None
            and parsed.password is None
            and parsed.path in {"", "/"}
            and parsed.query == ""
            and parsed.fragment == ""
        )
    except ValueError:
        return False


def _observation_ids(summary: DataQualitySummary) -> list[str]:
    choices = [
        "publication_reconciled",
        "test_cohort_mature",
        "top_decile_capture",
        "model_above_baseline"
        if summary.test_average_precision > summary.baseline_average_precision
        else "model_not_above_baseline",
    ]
    choices.append(
        "event_coverage_verified"
        if summary.source_coverage_status == "verified"
        else "snapshot_watermark_not_declared"
    )
    if summary.excluded_rows is not None and summary.excluded_rows > 0:
        choices.append("exclusions_present")
    return choices


def _next_step_ids(summary: DataQualitySummary) -> list[str]:
    steps = ["review_cohort_denominators"]
    if summary.validation_average_precision is not None:
        steps.append("compare_validation_and_holdout")
    if summary.source_coverage_status != "verified":
        steps.append("confirm_source_watermark")
    return steps


def _facts(summary: DataQualitySummary) -> dict:
    """Build an explicit minimal payload; never add identifiers or row-level values."""
    return {
        "data_mode": summary.data_mode,
        "source_kind": summary.source_kind,
        "source_coverage_status": summary.source_coverage_status,
        "source_complete_through": (
            summary.source_complete_through.isoformat() if summary.source_complete_through else None
        ),
        "evaluation_freeze": summary.evaluation_freeze.isoformat(),
        "score_cutoff": summary.score_cutoff.isoformat(),
        "source_rows": summary.source_rows,
        "eligible_rows": summary.eligible_rows,
        "excluded_rows": summary.excluded_rows,
        "feature_rows": summary.feature_rows,
        "scored_rows": summary.scored_rows,
        "reconciliation_status": summary.reconciliation_status,
        "label_maturity_status": summary.label_maturity_status,
        "test_cohort_rows": summary.test_cohort_rows,
        "test_churned": summary.test_churned,
        "test_churn_rate": round(summary.test_churn_rate, 4),
        "validation_average_precision": (
            round(summary.validation_average_precision, 4)
            if summary.validation_average_precision is not None
            else None
        ),
        "test_average_precision": round(summary.test_average_precision, 4),
        "baseline_average_precision": round(summary.baseline_average_precision, 4),
        "test_brier": round(summary.test_brier, 4),
        "review_capacity": summary.review_capacity,
        "captured_churners": summary.captured_churners,
        "recall_at_10pct": round(summary.recall_at_10pct, 4),
    }


def _schema(observations: list[str], next_steps: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "observation_ids": {
                "type": "array",
                "items": {"type": "string", "enum": observations},
                "minItems": 1,
                "maxItems": 2,
                "uniqueItems": True,
            },
            "next_step": {"type": "string", "enum": next_steps},
        },
        "required": ["observation_ids", "next_step"],
        "additionalProperties": False,
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _LocalOnlyUnverified(Exception):
    pass


def _require_local_only(opener: urllib.request.OpenerDirector) -> None:
    # A loopback daemon can still proxy a model alias to the cloud. No facts in this GET.
    request = urllib.request.Request("http://127.0.0.1:11434/api/status")
    try:
        with opener.open(request, timeout=2) as response:
            raw = response.read(4097)
        if len(raw) > 4096:
            raise _LocalOnlyUnverified
        status = parse_source_object(raw.decode("utf-8").strip())
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        raise _LocalOnlyUnverified from exc
    except (ValueError, RecursionError) as exc:
        raise _LocalOnlyUnverified from exc
    cloud = status.get("cloud")
    if "error" in status or not isinstance(cloud, dict) or cloud.get("disabled") is not True:
        raise _LocalOnlyUnverified


def _request_model(
    *, base_url: str, model: str, facts: dict, observations: list[str], next_steps: list[str]
) -> dict:
    selection_contract = _schema(observations, next_steps)
    instructions = (
        "You are a local analyst helper for a synthetic-data demo. Return only JSON matching "
        "the supplied schema. Choose one or two distinct observation IDs supported by "
        "the facts and exactly one allowed next-step ID. Do not write prose, numbers, causes, "
        "ROI, campaign claims, or any new facts. If evidence is limited, prefer source and "
        "denominator checks."
    )
    content = json.dumps(
        {
            "aggregate_facts": facts,
            "allowed_observation_ids": observations,
            "allowed_next_step_ids": next_steps,
        },
        separators=(",", ":"),
    )
    request_body = json.dumps(
        {
            # Bind this particular chat to local weights even if the daemon restarts.
            "model": model.removesuffix(":local") + ":local",
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": content},
            ],
            "format": selection_contract,
            "stream": False,
            "think": False,
            "keep_alive": "2m",
            "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 96},
        },
        separators=(",", ":"),
    ).encode("utf-8")
    if not _base_url_is_local(base_url):
        raise ValueError("Loopback runtime required")
    request = urllib.request.Request(
        "http://127.0.0.1:11434/api/chat",
        data=request_body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # Ignore proxy environment variables so even misconfigured HTTP_PROXY cannot forward facts.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    _require_local_only(opener)
    with opener.open(request, timeout=45) as response:
        raw = response.read(16_385)
    if len(raw) > 16_384:
        raise ValueError("Model response exceeds the local output bound")
    response_body = parse_source_object(raw.decode("utf-8").strip())
    message = response_body.get("message")
    if (
        response_body.get("done") is not True
        or {"remote_model", "remote_host", "error"} & response_body.keys()
        or not isinstance(message, dict)
        or message.get("role") != "assistant"
        or message.get("tool_calls") not in (None, [])
    ):
        raise ValueError("Expected one completed local assistant reply")
    content = message.get("content")
    if not isinstance(content, str) or len(content) > 4_096:
        raise ValueError("Model response has an invalid shape")
    selection = _ModelSelection.model_validate(parse_source_object(content.strip()), strict=True)
    if (
        len(selection.observation_ids) != len(set(selection.observation_ids))
        or any(value not in observations for value in selection.observation_ids)
        or selection.next_step not in next_steps
    ):
        raise ValueError("Model response selected unsupported evidence")
    return selection.model_dump()


def _observation_text(observation_id: str, summary: DataQualitySummary) -> str:
    if observation_id == "event_coverage_verified":
        return (
            "Event-source completeness is verified through "
            f"{summary.source_complete_through:%Y-%m-%d}, covering the "
            f"{summary.evaluation_freeze:%Y-%m-%d} evaluation freeze."
        )
    if observation_id == "snapshot_watermark_not_declared":
        return (
            "The snapshot path verifies label maturity, but it does not declare an event-source "
            "completeness watermark."
        )
    if observation_id == "publication_reconciled":
        return "Published feature cohorts and the selected test scores passed row reconciliation."
    if observation_id == "model_above_baseline":
        return (
            "On this synthetic historical holdout, selected-model average precision is "
            f"{summary.test_average_precision:.3f}, above the constant-prior reference "
            f"{summary.baseline_average_precision:.3f}. This does not establish live performance."
        )
    if observation_id == "model_not_above_baseline":
        return (
            "On this synthetic historical holdout, selected-model average precision is "
            f"{summary.test_average_precision:.3f}, at or below the constant-prior reference "
            f"{summary.baseline_average_precision:.3f}. This does not establish live performance."
        )
    if observation_id == "test_cohort_mature":
        return (
            f"The evaluated test cohort has {summary.test_cohort_rows:,} mature rows; "
            f"{summary.test_churned:,} are labeled churned "
            f"({summary.test_churn_rate:.1%})."
        )
    if observation_id == "top_decile_capture":
        return (
            f"The {summary.review_capacity:,} highest scores include "
            f"{summary.captured_churners:,} of {summary.test_churned:,} churners "
            f"in the synthetic test cohort ({summary.recall_at_10pct:.1%} recall)."
        )
    if observation_id == "exclusions_present":
        return (
            f"Feature derivation excluded {summary.excluded_rows:,} opportunities without a "
            "known subscription."
        )
    raise ValueError("Unknown local insight observation")


_NEXT_STEP_TEXT = {
    "review_cohort_denominators": "Review eligible and churned denominators across the cohorts.",
    "compare_validation_and_holdout": "Compare validation selection evidence with the frozen holdout metrics.",
    "confirm_source_watermark": "Confirm the next source completeness watermark before replaying events.",
}
_INFERENCE_LOCK = threading.Lock()
_INFERENCE_COOLDOWN_SECONDS = 10
_LAST_INFERENCE_AT = 0.0


def _unavailable(reason: UnavailableReason) -> LocalInsight:
    return LocalInsight(
        status="unavailable",
        generated_at=datetime.now(UTC),
        model=None,
        source_release_id=None,
        model_version=None,
        score_cutoff=None,
        next_step_id=None,
        next_step=None,
        reason=reason,
    )


def generate_insight(read_status: Callable[[], SystemStatus]) -> LocalInsight:
    """Release both the verification slot and the SQLite snapshot during inference."""
    global _LAST_INFERENCE_AT
    system = read_status()
    summary = system.quality_summary
    if summary is None:
        return _unavailable(
            "publication_unavailable"
            if system.publication_state == "unavailable"
            else "no_publication"
        )
    base_url = os.getenv("RETENTIONOPS_OLLAMA_URL", "http://127.0.0.1:11434")
    model = os.getenv("RETENTIONOPS_OLLAMA_MODEL", "qwen3:4b-instruct")
    name = model.removesuffix(":local")
    if (
        not _base_url_is_local(base_url)
        or len(model) > 80
        or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*(?::[a-z0-9][a-z0-9._-]*)?", name)
        or name.endswith((":cloud", "-cloud", ":local"))
    ):
        return _unavailable("unsafe_runtime_url")

    available_observations = _observation_ids(summary)
    available_steps = _next_step_ids(summary)
    if not _INFERENCE_LOCK.acquire(blocking=False):
        return _unavailable("runtime_busy")
    try:
        now = time.monotonic()
        if now - _LAST_INFERENCE_AT < _INFERENCE_COOLDOWN_SECONDS:
            return _unavailable("rate_limited")
        _LAST_INFERENCE_AT = now
        try:
            selected = _request_model(
                base_url=base_url,
                model=model,
                facts=_facts(summary),
                observations=available_observations,
                next_steps=available_steps,
            )
        except urllib.error.HTTPError as exc:
            return _unavailable("model_not_installed" if exc.code == 404 else "runtime_unavailable")
        except TimeoutError:
            return _unavailable("timeout")
        except urllib.error.URLError as exc:
            return _unavailable(
                "timeout" if isinstance(exc.reason, TimeoutError) else "runtime_unavailable"
            )
        except _LocalOnlyUnverified:
            return _unavailable("local_only_unverified")
        except (ValueError, TypeError, KeyError, RecursionError):
            return _unavailable("invalid_response")
        except (OSError, HTTPException):
            return _unavailable("runtime_unavailable")
    finally:
        _INFERENCE_LOCK.release()

    if (
        any(value not in available_observations for value in selected["observation_ids"])
        or selected["next_step"] not in available_steps
    ):
        return _unavailable("invalid_response")
    # A writer may have switched or damaged the publication during inference.
    if read_status().quality_summary != summary:
        return _unavailable("publication_changed")
    return LocalInsight(
        status="ready",
        generated_at=datetime.now(UTC),
        model=model,
        source_release_id=summary.source_release_id,
        model_version=summary.model_version,
        score_cutoff=summary.score_cutoff,
        observations=[
            InsightObservation(
                id=observation_id,
                text=_observation_text(observation_id, summary),
            )
            for observation_id in selected["observation_ids"]
        ],
        next_step_id=selected["next_step"],
        next_step=_NEXT_STEP_TEXT[selected["next_step"]],
        reason=None,
    )
