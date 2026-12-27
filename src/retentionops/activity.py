"""Cutoff-local activity evidence, separate from the five published model inputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import TYPE_CHECKING

from .data import CUTOFFS, canonical_hash
from .delivery import CUTOFF_SCHEMA, DeliveryDiagnostic, compare_receipts

if TYPE_CHECKING:
    from .events import Event

SCHEMA = "activity-windows-v1"


class ActivityDeliveryMismatch(ValueError):
    """The supplied producer receipt and the consumer observation disagree."""

    def __init__(self, diagnostic: DeliveryDiagnostic | None = None):
        self.diagnostic = diagnostic
        details = (
            "; ".join(d.describe() for d in diagnostic.differences)
            if diagnostic
            else "check the receipt format, source, watermark, freeze and original export"
        )
        super().__init__(f"Activity receipt mismatch; {details}")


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


def _cutoff_fingerprint(profiles: list[Activity], cutoff: date) -> dict:
    days = sorted(
        (p.customer_id, p.exposed_days, p.day_mask) for p in profiles if p.as_of_date == cutoff
    )
    return {
        "cutoff": str(cutoff),
        "eligible": len(days),
        "active_days": sum(mask.bit_count() for _, _, mask in days),
        "exposure_sha256": canonical_hash({"cutoff": str(cutoff), "plans": [d[:2] for d in days]}),
        "activity_sha256": canonical_hash({"cutoff": str(cutoff), "days": days}),
    }


def receipt(
    profiles: list[Activity],
    source_id: str,
    complete_through: date,
    freeze: date,
    *,
    by_cutoff: bool = False,
) -> dict:
    """Fingerprint actual dates per eligible key. The default remains byte-compatible with v1."""
    scope = {
        "schema": CUTOFF_SCHEMA if by_cutoff else SCHEMA,
        "source_id": source_id,
        "source_type": "SYNTHETIC",
        "complete_through": str(complete_through),
        "freeze": str(freeze),
    }
    if by_cutoff:
        body = {**scope, "cutoffs": [_cutoff_fingerprint(profiles, cutoff) for cutoff in CUTOFFS]}
        # Detect accidental edits to the receipt separately from changes in the feed.
        return {**body, "content_sha256": canonical_hash(body)}
    keyed = sorted((p.customer_id, str(p.as_of_date), p.exposed_days, p.day_mask) for p in profiles)
    return {**scope, "rows": len(keyed), "activity_sha256": canonical_hash({"windows": keyed})}


def summary(
    profiles: list[Activity],
    expected: dict,
    supplied: dict | None,
    *,
    source_release_id: str | None = None,
) -> dict:
    if supplied is not None and canonical_hash(expected) != canonical_hash(supplied):
        detail = (
            compare_receipts(expected, supplied, source_release_id) if source_release_id else None
        )
        raise ActivityDeliveryMismatch(detail)
    cohort = [p for p in profiles if p.as_of_date == CUTOFFS[-1]]
    # Require two complete periods. A new subscription is not a decline.
    comparable = [p for p in cohort if p.exposed_days >= 30]
    result = {
        "schema_version": SCHEMA,
        "delivery": "matched" if supplied is not None else "not_checked",
        "receipt_sha256": canonical_hash(expected) if supplied is not None else None,
        "scored": len(cohort),
        "comparable": len(comparable),
        "silent_30d": sum(p.active_30d == 0 for p in comparable),
        "sharp_decline": sum(p.recent_change <= -0.30 for p in comparable),
    }
    if supplied is not None and expected.get("schema") == CUTOFF_SCHEMA:
        result["cutoffs"] = [
            {k: row[k] for k in ("cutoff", "eligible", "active_days")}
            for row in expected["cutoffs"]
        ]
    return result
