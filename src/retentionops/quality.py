"""Synthetic operator policy and aggregate evidence. Safe to read without pipeline packages."""

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .data import canonical_hash
from .delivery import Digest, Evidence, ReleaseId
from .freshness import FreshnessReport
from .source_delivery import FEEDS, Count

POLICY = "quality-review-v1"
HIGH_FEE = 500  # Simulated units per month, inclusive.
HIGH_PAYMENTS = 5  # Distinct logical failures per subscriber-day, inclusive.
Action = Literal["reject", "hold", "wait", "investigate", "checks_met"]
Outcome = Literal["matched", "receipt_rejected", "label_embargo", "invalid_inputs"]


class Signals(Evidence):
    similar_plan_groups: Count
    high_fee_plans: Count
    high_payment_days: Count
    multiple_payment_days: Count
    repeated_activity_days: Count


class CandidateChecks(Evidence):
    freeze: date
    outcome: Outcome
    receipt_sha256: Digest | None
    signals: Signals
    # Only available after a successful full receipt and temporal inspection.
    limited_support: bool | None
    input_shift: bool | None
    count_changes: bool | None


class Observation(Evidence):
    policy_version: Literal[POLICY]
    freshness: FreshnessReport
    checks: CandidateChecks | None

    @model_validator(mode="after")
    def reconcile(self):
        batch, checks = self.freshness.delivery, self.checks
        if not batch or not checks:
            if batch or checks:
                raise ValueError("Only delivered batches have input checks")
            return self
        complete = checks.outcome == "matched"
        signals = checks.signals
        plans, activity, payments, _, _ = (f.revisions for f in batch.feeds)
        if (
            checks.freeze > batch.received_on
            or (complete and checks.freeze > batch.complete_through)
            or any(
                (value is not None) != complete
                for value in (
                    checks.receipt_sha256,
                    checks.limited_support,
                    checks.input_shift,
                    checks.count_changes,
                )
            )
            or 2 * signals.similar_plan_groups > plans
            or signals.high_fee_plans > plans
            or 2 * signals.repeated_activity_days > activity
            or signals.high_payment_days > signals.multiple_payment_days
            or 2 * signals.multiple_payment_days + (HIGH_PAYMENTS - 2) * signals.high_payment_days
            > payments
        ):
            raise ValueError("Inconsistent candidate checks")
        return self

    def scope(self) -> tuple[str, str, str]:
        return self.policy_version, self.freshness.source_id, str(self.freshness.expected_through)


# Ordered by response precedence. The same signal on two feeds is two findings.
RULES: dict[str, Action] = {
    "receipt_rejected": "reject",
    "label_embargo": "reject",
    "invalid_inputs": "reject",
    "missing_delivery": "hold",
    "late_receipt": "hold",
    "export_behind": "hold",
    **{f"{feed}_{state}": "hold" for feed in FEEDS for state in ("behind", "unreported")},
    "pending": "wait",
    "similar_plan_groups": "investigate",
    "high_fee_plans": "investigate",
    "high_payment_days": "investigate",
    "limited_support": "investigate",
    "input_shift": "investigate",
    "count_changes": "investigate",
}
Finding = Literal[*RULES]


class QualityReview(Observation):
    run_id: Digest
    action: Action
    findings: Annotated[list[Finding], Field(max_length=len(RULES))]
    quarantine_ref: ReleaseId | None


class RecordedReview(Evidence):
    review: QualityReview
    new_alerts: Annotated[int, Field(ge=0, le=len(RULES))]


def evaluate(observation: Observation) -> QualityReview:
    """Rebuild the disposition from evidence on read, never trust a stored clearance."""
    fresh, checks = observation.freshness, observation.checks
    batch = fresh.delivery
    reasons = set()
    if checks and checks.outcome != "matched":
        reasons.add(checks.outcome)
    if fresh.state == "pending":
        reasons.add("pending")
    elif not batch:
        reasons.add("missing_delivery")
    else:
        if batch.received_late_days:
            reasons.add("late_receipt")
        if batch.export_gap_days:
            reasons.add("export_behind")
        reasons.update(f"{f.feed}_{f.state}" for f in batch.feeds if f.state != "covered")
    if checks:
        for key in ("similar_plan_groups", "high_fee_plans", "high_payment_days"):
            if getattr(checks.signals, key):
                reasons.add(key)
        for key in ("limited_support", "input_shift", "count_changes"):
            if getattr(checks, key):
                reasons.add(key)
    findings = sorted(reasons, key=list(RULES).index)
    action = RULES[findings[0]] if findings else "checks_met"
    return QualityReview(
        **observation.model_dump(),
        run_id=canonical_hash(observation.model_dump(mode="json")),
        action=action,
        findings=findings,
        quarantine_ref=batch.source_release_id if batch and action in ("hold", "reject") else None,
    )
