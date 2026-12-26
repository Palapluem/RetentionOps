"""Cutoff-local activity evidence, separate from the five published model inputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import TYPE_CHECKING

from .data import CUTOFFS, canonical_hash

if TYPE_CHECKING:
    from .events import Event

SCHEMA = "activity-windows-v1"


class ActivityDeliveryMismatch(ValueError):
    """The supplied producer receipt and the consumer observation disagree."""


@dataclass(frozen=True, slots=True)
class Activity:
    customer_id: str
    as_of_date: date
    exposed_days: int
    active_7d: int
    active_30d: int
    active_90d: int
    share_7d: float
    share_30d: float
    share_90d: float
    recent_change: float | None
    inactive_days: int
    latest_available: date
    revised_inputs: int
    day_mask: int  # Only for receipt matching. Never a feature or a Parquet column.

    def record(self) -> dict:
        values = asdict(self)
        del values["day_mask"]
        return values


def activity_at(history: list[Event], known: list[Event], plan: Event, cutoff: date) -> Activity:
    """Use the latest known revisions; retain evidence of days corrected out of range."""
    exposure = min(90, (cutoff - plan.started_at).days)
    relevant = {
        e.event_id
        for e in history
        if e.kind == "activity"
        and e.available_at <= cutoff
        and 1 <= (cutoff - e.occurred_at).days <= exposure
    }
    inputs = [e for e in known if e.event_id in relevant]
    mask = 0
    for e in inputs:
        age = (cutoff - e.occurred_at).days
        if not e.deleted and 1 <= age <= exposure:
            mask |= 1 << (age - 1)
    count7 = (mask & ((1 << 7) - 1)).bit_count()
    count30 = (mask & ((1 << 30) - 1)).bit_count()
    count90 = mask.bit_count()
    recent = count7 / min(7, exposure)
    previous = min(30, exposure) - 7
    inputs.append(plan)
    return Activity(
        customer_id=plan.customer_id,
        as_of_date=cutoff,
        exposed_days=exposure,
        active_7d=count7,
        active_30d=count30,
        active_90d=count90,
        share_7d=recent,
        share_30d=count30 / min(30, exposure),
        share_90d=count90 / exposure,
        recent_change=recent - (count30 - count7) / previous if previous > 0 else None,
        inactive_days=(mask & -mask).bit_length() - 1 if mask else exposure,
        latest_available=max(e.available_at for e in inputs),
        revised_inputs=sum(e.revision > 1 for e in inputs),
        day_mask=mask,
    )


def receipt(profiles: list[Activity], source_id: str, complete_through: date, freeze: date) -> dict:
    """Fingerprint the actual dates per eligible key, not just counts or byte ordering."""
    keyed = sorted((p.customer_id, str(p.as_of_date), p.exposed_days, p.day_mask) for p in profiles)
    return {
        "schema": SCHEMA,
        "source_id": source_id,
        "source_type": "SYNTHETIC",
        "complete_through": str(complete_through),
        "freeze": str(freeze),
        "rows": len(keyed),
        "activity_sha256": canonical_hash({"windows": keyed}),
    }


def summary(profiles: list[Activity], expected: dict, supplied: dict | None) -> dict:
    if supplied is not None and canonical_hash(expected) != canonical_hash(supplied):
        raise ActivityDeliveryMismatch(
            "Activity receipt mismatch; check the upstream export and delivery before training"
        )
    cohort = [p for p in profiles if p.as_of_date == CUTOFFS[-1]]
    # Require two complete periods. A new subscription is not a decline.
    comparable = [p for p in cohort if p.exposed_days >= 30]
    return {
        "schema_version": SCHEMA,
        "delivery": "matched" if supplied is not None else "not_checked",
        "receipt_sha256": canonical_hash(expected) if supplied is not None else None,
        "scored": len(cohort),
        "comparable": len(comparable),
        "silent_30d": sum(p.active_30d == 0 for p in comparable),
        "sharp_decline": sum(p.recent_change <= -0.30 for p in comparable),
    }
