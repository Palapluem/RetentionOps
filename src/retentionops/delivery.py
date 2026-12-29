"""Bounded aggregate comparisons. No event, training or model imports on serving reads."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .data import CUTOFFS, canonical_hash

CUTOFF_SCHEMA = "activity-cutoffs-v2"
CUTOFF_KEYS = tuple(map(str, CUTOFFS))
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


SOURCE_ID = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
ReleaseId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,39}-[a-f0-9]{64}$")]


class Evidence(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class WindowCounts(Evidence):
    # SYN- followed by exactly 5, 6 or 7 digits.
    eligible: Annotated[int, Field(ge=0, le=11_100_000)]
    active_days: Annotated[int, Field(ge=0)]

    @model_validator(mode="after")
    def check_days(self):
        if self.active_days > self.eligible * 90:
            raise ValueError("Activity days exceed the window")
        return self


class CutoffTotals(WindowCounts):
    cutoff: str


class _Fingerprint(CutoffTotals):
    exposure_sha256: Digest
    activity_sha256: Digest

    def counts(self) -> WindowCounts:
        return WindowCounts(eligible=self.eligible, active_days=self.active_days)


class CutoffDifference(Evidence):
    cutoff: str
    kind: Literal["population", "day_total", "day_pattern"]
    producer: WindowCounts
    received: WindowCounts

    @model_validator(mode="after")
    def check_kind(self):
        if self.producer.eligible == self.received.eligible == 0:
            raise ValueError("Two empty windows cannot differ")
        if self.kind != "population" and self.producer.eligible != self.received.eligible:
            raise ValueError("Different eligibility is a population change")
        if self.kind == "day_total" and self.producer.active_days == self.received.active_days:
            raise ValueError("Expected different active-day totals")
        if self.kind == "day_pattern" and (
            self.producer.active_days != self.received.active_days
            or not 0 < self.producer.active_days < self.producer.eligible * 90
        ):
            raise ValueError("Inconsistent equal-total day pattern")
        return self

    def describe(self) -> str:
        if self.kind == "population":
            reason = f"eligible keys or exposure differ ({self.producer.eligible} vs {self.received.eligible} eligible)"
        elif self.kind == "day_total":
            reason = f"{self.producer.active_days} producer vs {self.received.active_days} received active days"
        else:
            reason = (
                f"different subscriber-day pattern at equal total ({self.producer.active_days})"
            )
        return f"{self.cutoff}: {reason}"


class DeliveryDiagnostic(Evidence):
    source_release_id: ReleaseId
    receipt_sha256: Digest
    differences: Annotated[list[CutoffDifference], Field(max_length=len(CUTOFFS))]

    @model_validator(mode="after")
    def check_cutoffs(self):
        dates = [d.cutoff for d in self.differences]
        if not dates or dates != [c for c in CUTOFF_KEYS if c in dates]:
            raise ValueError("Expected a non-empty ordered subset of the release cutoffs")
        return self


def diagnostic_hash(run_id: str, encoded: str) -> str:
    return canonical_hash({"run_id": run_id, "diagnostic": encoded})


def compare_receipts(
    received: dict, producer: dict, source_release_id: str
) -> DeliveryDiagnostic | None:
    """Explain mismatches only when the producer supplied the same scope and valid evidence."""
    if received.get("schema") != CUTOFF_SCHEMA or producer.keys() != received.keys():
        return None
    body = producer.copy()
    checksum = body.pop("content_sha256")
    if checksum != canonical_hash(body):
        return None
    rows = body.pop("cutoffs")
    if any(v != received[k] for k, v in body.items()):
        return None
    if not isinstance(rows, list) or len(rows) != len(CUTOFFS):
        return None
    differences = []
    eligible = 0
    for expected, actual in zip(rows, received["cutoffs"], strict=True):
        try:
            claimed = _Fingerprint.model_validate(expected)
        except ValueError:
            return None
        eligible += claimed.eligible
        observed = _Fingerprint.model_validate(actual)
        if claimed.cutoff != observed.cutoff:
            return None
        if claimed == observed:
            continue
        # A changed count with its original digest is internally inconsistent. Do not
        # turn a malformed receipt into an apparent problem in a particular cohort.
        if claimed.activity_sha256 == observed.activity_sha256:
            return None
        if claimed.exposure_sha256 != observed.exposure_sha256:
            kind = "population"
        elif claimed.eligible != observed.eligible:
            return None
        elif claimed.active_days != observed.active_days:
            kind = "day_total"
        else:
            kind = "day_pattern"
        try:
            difference = CutoffDifference(
                cutoff=observed.cutoff,
                kind=kind,
                producer=claimed.counts(),
                received=observed.counts(),
            )
        except ValueError:
            return None
        differences.append(difference)
    if not differences or not eligible:
        return None  # A producer cannot issue a receipt without any eligible plans.
    return DeliveryDiagnostic(
        source_release_id=source_release_id,
        receipt_sha256=canonical_hash(producer),
        differences=differences,
    )
