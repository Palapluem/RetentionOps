"""Descriptive event-input monitoring. Neither model fitting nor label statistics live here."""

from bisect import bisect_right
from typing import Annotated, Literal

from pydantic import Field

from .data import CUTOFFS, FEATURES, Snapshot
from .delivery import Digest, Evidence, ReleaseId
from .revisions import InputRevisions

SCHEMA = "event-input-drift-v1"
MINIMUM_ROWS = 100
REVIEW_PERCENT = 20
# Inclusive lower edges after the first bucket. Fixed before observing either later month.
EDGES = {
    "active_days_30d": (1, 8, 15, 22),
    "payment_failures_90d": (1, 2, 3, 5),
    "tenure_months": (3, 6, 12, 24, 48),
    "monthly_fee": (100, 150, 200, 250, 300),
    "auto_renew": (1,),
}
Count = Annotated[int, Field(ge=0, le=11_100_000)]
Histogram = Annotated[
    list[Annotated[int, Field(ge=0, le=22_200_000)]], Field(min_length=2, max_length=6)
]


def policy() -> dict:
    """Export the same thresholds, feature order and cutoffs for the browser verifier."""
    return {
        "schema_version": SCHEMA,
        "minimum_rows": MINIMUM_ROWS,
        "review_percent": REVIEW_PERCENT,
        "cutoffs": list(map(str, CUTOFFS)),
        "edges": EDGES,
    }


class FeatureShift(Evidence):
    feature: Literal[*FEATURES]
    edges: Annotated[list[int], Field(min_length=1, max_length=5)]
    reference_counts: Histogram
    observed_counts: Histogram
    distance: Annotated[float, Field(ge=0, le=1)]
    review: bool


class MonthSize(Evidence):
    cutoff: str
    rows: Count


class MonthShift(MonthSize):
    volume_change: Annotated[float, Field(ge=-1)] | None
    volume_review: bool | None
    features: Annotated[list[FeatureShift], Field(max_length=len(FEATURES))]


class InputDrift(Evidence):
    schema_version: Literal[SCHEMA]
    minimum_rows: Literal[MINIMUM_ROWS]
    review_percent: Literal[REVIEW_PERCENT]
    reference: Annotated[list[MonthSize], Field(min_length=2, max_length=2)]
    comparisons: Annotated[list[MonthShift], Field(min_length=2, max_length=2)]


class InputInspection(Evidence):
    source_release_id: ReleaseId
    source_type: Literal["SYNTHETIC"]
    complete_through: str
    freeze: str
    delivery: Literal["matched", "not_checked"]
    receipt_sha256: Digest | None
    input_drift: InputDrift
    input_revisions: InputRevisions


def _feature_shift(name: str, baseline: list[int], current: list[int]) -> FeatureShift:
    n, m = sum(baseline), sum(current)
    # Half the L1 distance of the two probability vectors. Use exact cross-products
    # for the threshold, not the rounded value displayed by the dashboard.
    numerator = sum(abs(a * m - b * n) for a, b in zip(baseline, current, strict=True))
    denominator = 2 * n * m
    return FeatureShift(
        feature=name,
        edges=list(EDGES[name]),
        reference_counts=baseline,
        observed_counts=current,
        distance=numerator / denominator,
        review=100 * numerator >= REVIEW_PERCENT * denominator,
    )


class InputMonitor:
    """One bounded pass, also usable during SQLite's ordered publication verification."""

    def __init__(self):
        self.rows = dict.fromkeys(CUTOFFS, 0)
        self.bins = {
            cutoff: {name: [0] * (len(EDGES[name]) + 1) for name in FEATURES} for cutoff in CUTOFFS
        }

    def add(self, row: Snapshot) -> None:
        self.rows[row.as_of_date] += 1
        bins = self.bins[row.as_of_date]
        for name in FEATURES:
            bins[name][bisect_right(EDGES[name], getattr(row, name))] += 1

    def report(self) -> InputDrift:
        first, second = CUTOFFS[:2]
        reference = [MonthSize(cutoff=str(day), rows=self.rows[day]) for day in (first, second)]
        supported = all(r.rows >= MINIMUM_ROWS for r in reference)
        n = sum(r.rows for r in reference)
        # Pool rows, not the two normalized monthly distributions. A subscriber
        # with two eligible opportunities has two observations in this reference.
        pooled = {
            name: [
                a + b for a, b in zip(self.bins[first][name], self.bins[second][name], strict=True)
            ]
            for name in FEATURES
        }
        comparisons = []
        for day in CUTOFFS[2:]:
            m = self.rows[day]
            delta = 2 * m - n  # relative to the average training month, not both months combined
            comparisons.append(
                MonthShift(
                    cutoff=str(day),
                    rows=m,
                    volume_change=delta / n if supported else None,
                    volume_review=100 * abs(delta) >= REVIEW_PERCENT * n if supported else None,
                    features=[
                        _feature_shift(name, pooled[name], self.bins[day][name])
                        for name in FEATURES
                    ]
                    if supported and m >= MINIMUM_ROWS
                    else [],
                )
            )
        return InputDrift(
            schema_version=SCHEMA,
            minimum_rows=MINIMUM_ROWS,
            review_percent=REVIEW_PERCENT,
            reference=reference,
            comparisons=comparisons,
        )
