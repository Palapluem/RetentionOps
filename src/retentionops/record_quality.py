"""Explicit synthetic quality rehearsal. No jobs, fitting, publication or external alerts."""

from collections import Counter
from datetime import date
from pathlib import Path

from .data import LabelEmbargoError
from .drift import MINIMUM_ROWS
from .events import Event, inspect_inputs, visible_versions
from .freshness import check_freshness
from .quality import HIGH_FEE, HIGH_PAYMENTS, POLICY, CandidateChecks, Observation, Signals
from .source_delivery import SourceDeliveryMismatch


class _SignalScan:
    def __init__(self, target: date):
        self.target = target
        self.counts = Counter()

    def clear(self) -> None:
        self.counts.clear()

    def add(self, customer: str, history: list[Event]) -> None:
        # One subscriber at a time. Revisions and same-day activity are not business keys.
        plans, activities, payments = Counter(), Counter(), Counter()
        for event in visible_versions(history, self.target):
            if event.deleted:
                continue
            if event.kind == "subscription":
                plans[
                    (
                        event.occurred_at,
                        event.expiry_date,
                        event.started_at,
                        event.monthly_fee,
                        event.auto_renew,
                    )
                ] += 1
                self.counts["high_fee_plans"] += event.monthly_fee >= HIGH_FEE
            elif event.kind == "activity":
                activities[event.occurred_at] += 1
            elif event.kind == "payment_failed":
                payments[event.occurred_at] += 1
        self.counts["similar_plan_groups"] += sum(n >= 2 for n in plans.values())
        self.counts["repeated_activity_days"] += sum(n >= 2 for n in activities.values())
        self.counts["multiple_payment_days"] += sum(n >= 2 for n in payments.values())
        self.counts["high_payment_days"] += sum(n >= HIGH_PAYMENTS for n in payments.values())

    def report(self) -> Signals:
        return Signals(**{name: self.counts[name] for name in Signals.model_fields})


def _check_inputs(root: Path, release: str, receipt: Path, freeze: date, signals: Signals):
    if not receipt.is_file() or receipt.is_symlink():
        raise ValueError("Expected the original producer receipt")
    try:
        report = inspect_inputs(root, release, freeze, source_receipt=receipt)
    except SourceDeliveryMismatch:
        outcome = "receipt_rejected"
    except LabelEmbargoError:
        outcome = "label_embargo"
    except ValueError:
        # A preflight failure need not be a measured transfer difference.
        outcome = "invalid_inputs"
    else:
        if report["delivery"] != "matched" or report["source_release_id"] != release:
            raise ValueError("Missing full verification")
        drift = report["input_drift"]
        return CandidateChecks(
            freeze=freeze,
            outcome="matched",
            receipt_sha256=report["receipt_sha256"],
            signals=signals,
            limited_support=any(
                m["rows"] < MINIMUM_ROWS for m in drift["reference"] + drift["comparisons"]
            ),
            input_shift=any(
                m["volume_review"] or any(f["review"] for f in m["features"])
                for m in drift["comparisons"]
            ),
            count_changes=any(m["changed_rows"] for m in report["input_revisions"]["cutoffs"]),
        )
    return CandidateChecks(
        freeze=freeze,
        outcome=outcome,
        receipt_sha256=None,
        signals=signals,
        limited_support=None,
        input_shift=None,
        count_changes=None,
    )


def observe_quality(
    root: Path,
    source_id: str,
    expected_through: date,
    due_on: date,
    observed_on: date,
    *,
    source_release: str | None,
    feed_status: Path | None,
    no_delivery: bool,
    source_receipt: Path | None,
    freeze: date | None,
) -> Observation:
    scan = _SignalScan(expected_through)
    fresh = check_freshness(
        root,
        source_id,
        expected_through,
        due_on,
        observed_on,
        source_release=source_release,
        feed_status=feed_status,
        no_delivery=no_delivery,
        observer=scan,
    )
    checks = None
    if fresh.delivery:
        if not source_receipt or not freeze or freeze > fresh.delivery.received_on:
            raise ValueError("Expected receipt and a freeze no later than delivery")
        checks = _check_inputs(
            root, fresh.delivery.source_release_id, source_receipt, freeze, scan.report()
        )
    elif source_receipt or freeze:
        raise ValueError("Absence cannot carry preflight evidence")
    return Observation(policy_version=POLICY, freshness=fresh, checks=checks)
