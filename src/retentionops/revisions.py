"""Aggregate differences between two knowledge dates, never replacement model inputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field, model_validator

from .data import CUTOFFS
from .delivery import CUTOFF_KEYS, Evidence
from .source_delivery import Count

if TYPE_CHECKING:
    from .integrity import CohortTotals
    from .source_delivery import SourceDelivery

SCHEMA = "event-input-revisions-v1"


class CountChange(Evidence):
    at_cutoff: Count
    at_freeze: Count
    higher_rows: Count
    lower_rows: Count
    added: Count
    removed: Count

    @property
    def changed(self) -> int:
        return self.higher_rows + self.lower_rows

    @model_validator(mode="after")
    def check_directions(self):
        # These are net COUNT changes per subscriber, not a count of raw revisions.
        if (
            self.at_cutoff - self.removed != self.at_freeze - self.added
            or self.removed > self.at_cutoff
            or self.higher_rows > self.added
            or self.lower_rows > self.removed
            or bool(self.higher_rows) != bool(self.added)
            or bool(self.lower_rows) != bool(self.removed)
        ):
            raise ValueError("Inconsistent input count changes")
        return self


class RevisionMonth(Evidence):
    cutoff: str
    eligible: Annotated[int, Field(ge=0, le=11_100_000)]
    changed_rows: Count
    active_days_30d: CountChange
    payment_failures_90d: CountChange

    @model_validator(mode="after")
    def check_population(self):
        a, p = self.active_days_30d, self.payment_failures_90d
        if (
            not max(a.changed, p.changed)
            <= self.changed_rows
            <= min(self.eligible, a.changed + p.changed)
            or a.at_cutoff + a.added > 30 * self.eligible
            or a.added > 30 * a.higher_rows
            or a.removed > 30 * a.lower_rows
            or (not self.eligible and p.at_cutoff)
        ):
            raise ValueError("Input changes exceed the eligible population or activity window")
        return self


def _activity_capacity(counts: list[int], rows: int, *, increase: bool) -> int:
    """Largest possible change on this many rows, starting with the most room."""
    capacity = 0
    for room in range(30, 0, -1):
        take = min(rows, counts[30 - room if increase else room])
        capacity += take * room
        rows -= take
        if not rows:
            return capacity
    return 0  # Too few rows can move in this direction.


class InputRevisions(Evidence):
    schema_version: Literal[SCHEMA]
    freeze: str
    cutoffs: Annotated[list[RevisionMonth], Field(min_length=len(CUTOFFS), max_length=len(CUTOFFS))]

    @model_validator(mode="after")
    def check_dates(self):
        if tuple(m.cutoff for m in self.cutoffs) != CUTOFF_KEYS:
            raise ValueError("Expected input revisions in cutoff order")
        return self

    def reconcile(
        self,
        cohorts: list[CohortTotals],
        freeze: str,
        logical_events: int,
        delivery: SourceDelivery | None,
    ) -> None:
        """Verify cutoff facts and bounds. Serving has no raw history to reconstruct hindsight."""
        if self.freeze != freeze:
            raise ValueError("Input revisions refer to a different freeze")
        feeds = {f.feed: f.logical_events for f in delivery.feeds} if delivery else {}
        for month, cohort in zip(self.cutoffs, cohorts, strict=True):
            a, p = month.active_days_30d, month.payment_failures_90d
            # Ownership is immutable. The sum of each customer's larger count across
            # the two views cannot exceed the number of logical events in that feed.
            days = a.at_cutoff + a.added
            failures = p.at_cutoff + p.added
            if (
                month.eligible != cohort.eligible
                or a.at_cutoff != cohort.active_days
                or p.at_cutoff != cohort.payment_failures
                or a.removed
                > _activity_capacity(cohort.activity_counts, a.lower_rows, increase=False)
                or a.added
                > _activity_capacity(cohort.activity_counts, a.higher_rows, increase=True)
                # Payments have no daily cap. Bound removals by the observed maximum
                # and leave at least one failure on every other positive row.
                or p.lower_rows > cohort.rows_with_failures
                or p.removed > p.lower_rows * cohort.max_failures
                or p.at_cutoff - p.removed < cohort.rows_with_failures - p.lower_rows
                or days + failures + month.eligible > logical_events
                or (delivery and (days > feeds["activity"] or failures > feeds["payment_failed"]))
            ):
                raise ValueError("Input revisions do not reconcile with published counts")


@dataclass
class _Counts:
    at_cutoff: int = 0
    at_freeze: int = 0
    higher_rows: int = 0
    lower_rows: int = 0
    added: int = 0
    removed: int = 0

    def add(self, before: int, after: int) -> None:
        self.at_cutoff += before
        self.at_freeze += after
        if after > before:
            self.higher_rows += 1
            self.added += after - before
        elif after < before:
            self.lower_rows += 1
            self.removed += before - after


@dataclass
class _Month:
    cutoff: str
    eligible: int = 0
    changed_rows: int = 0
    active_days_30d: _Counts = field(default_factory=_Counts)
    payment_failures_90d: _Counts = field(default_factory=_Counts)


class RevisionScan:
    """Fixed-size counters. A subscriber changing both inputs counts once per month."""

    def __init__(self):
        self.clear()

    def clear(self) -> None:
        self.months = {day: _Month(str(day)) for day in CUTOFFS}

    def add(self, cutoff: date, known: tuple[int, int], frozen: tuple[int, int]) -> None:
        month = self.months[cutoff]
        month.eligible += 1
        month.changed_rows += known != frozen
        month.active_days_30d.add(known[0], frozen[0])
        month.payment_failures_90d.add(known[1], frozen[1])

    def report(self, freeze: date) -> InputRevisions:
        return InputRevisions(
            schema_version=SCHEMA,
            freeze=str(freeze),
            cutoffs=[asdict(m) for m in self.months.values()],
        )
