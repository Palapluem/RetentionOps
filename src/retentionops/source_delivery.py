"""Compare complete synthetic exports without making individual events part of a report."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from operator import attrgetter
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple, get_args

from pydantic import Field, model_validator

from .data import canonical_hash
from .delivery import (
    CUTOFF_KEYS,
    CutoffDifference,
    Digest,
    Evidence,
    ReleaseId,
    WindowCounts,
    compare_receipts,
)

if TYPE_CHECKING:
    from .events import Event

Feed = Literal["subscription", "activity", "payment_failed", "renewal", "cancellation"]
FEEDS = get_args(Feed)
SCHEMA = "source-delivery-v1"
EVENT_SCHEMA = "subscription-events-v1"
Count = Annotated[int, Field(ge=0, le=2**53 - 1)]


class FeedTotals(Evidence):
    feed: Feed
    revisions: Count
    logical_events: Count

    @model_validator(mode="after")
    def check_counts(self):
        if self.logical_events > self.revisions or bool(self.logical_events) != bool(
            self.revisions
        ):
            raise ValueError("Invalid feed counts")
        return self


def covers_windows(totals: Sequence[FeedTotals], windows: Sequence[WindowCounts]) -> bool:
    # One plan revision has one expiry, but the same plan can be revised between
    # cutoffs. The same activity event can also contribute to overlapping windows.
    feeds = {row.feed: row for row in totals}
    plans = feeds["subscription"]
    return (
        0 < sum(w.eligible for w in windows) <= plans.revisions
        and all(w.eligible <= plans.logical_events for w in windows)
        and all(w.active_days <= feeds["activity"].logical_events for w in windows)
    )


class SourceDelivery(Evidence):
    schema_version: Literal["source-delivery-v1"]
    delivery: Literal["matched"]
    receipt_sha256: Digest
    activity_receipt_sha256: Digest
    feeds: Annotated[list[FeedTotals], Field(min_length=len(FEEDS), max_length=len(FEEDS))]

    @model_validator(mode="after")
    def check_feeds(self):
        if tuple(row.feed for row in self.feeds) != FEEDS:
            raise ValueError("Expected all source feeds in contract order")
        return self


class FeedDifference(Evidence):
    feed: Feed
    reason: Literal["volume", "keys", "payload"]
    producer: Count
    received: Count

    @model_validator(mode="after")
    def check_reason(self):
        if not (self.producer or self.received) or (self.reason == "volume") != (
            self.producer != self.received
        ):
            raise ValueError("Inconsistent source difference")
        return self

    def describe(self) -> str:
        if self.reason == "volume":
            return f"{self.feed}: {self.producer} producer vs {self.received} received revisions"
        field = "revision keys" if self.reason == "keys" else "revision contents"
        return f"{self.feed}: different {field} at equal volume ({self.producer})"


class SourceDiagnostic(Evidence):
    source_release_id: ReleaseId
    receipt_sha256: Digest
    differences: Annotated[list[FeedDifference], Field(min_length=1, max_length=len(FEEDS))]
    cutoffs: Annotated[list[CutoffDifference], Field(max_length=len(CUTOFF_KEYS))]

    @model_validator(mode="after")
    def check_order(self):
        kinds = [d.feed for d in self.differences]
        dates = [d.cutoff for d in self.cutoffs]
        if kinds != [k for k in FEEDS if k in kinds] or dates != [
            c for c in CUTOFF_KEYS if c in dates
        ]:
            raise ValueError("Expected ordered unique feeds and cutoffs")
        if dates and not {"activity", "subscription"}.intersection(kinds):
            raise ValueError("A cutoff change needs a plan or activity difference")
        if any(d.kind == "population" for d in self.cutoffs) and "subscription" not in kinds:
            raise ValueError("A population change needs a plan difference")
        return self


class SourceDeliveryMismatch(ValueError):
    def __init__(self, diagnostic: SourceDiagnostic | None = None):
        self.diagnostic = diagnostic
        reason = "check the original receipt, source, watermark and freeze"
        if diagnostic:
            reason = "; ".join(d.describe() for d in [*diagnostic.differences, *diagnostic.cutoffs])
        super().__init__(f"Source receipt mismatch; {reason}")


def _digest(feed: Feed, groups: list[str]) -> str:
    return canonical_hash({"feed": feed, "groups": sorted(groups)})


class _Fingerprint(FeedTotals):
    keys_sha256: Digest
    content_sha256: Digest

    @model_validator(mode="after")
    def check_empty(self):
        empty = _digest(self.feed, [])
        if any(
            (d == empty) != (not self.revisions) for d in (self.keys_sha256, self.content_sha256)
        ):
            raise ValueError("Empty feed checksum does not reconcile")
        return self

    def difference(self, observed: _Fingerprint) -> FeedDifference | None:
        if self.feed != observed.feed:
            raise ValueError("Wrong feed order")
        if self == observed:
            return None
        if self.content_sha256 == observed.content_sha256:
            raise ValueError("Changed counts or keys with unchanged content")
        if self.keys_sha256 == observed.keys_sha256:
            if (
                self.revisions != observed.revisions
                or self.logical_events != observed.logical_events
            ):
                raise ValueError("Changed counts with unchanged keys")
            reason = "payload"
        else:
            reason = "keys" if self.revisions == observed.revisions else "volume"
        return FeedDifference(
            feed=self.feed, reason=reason, producer=self.revisions, received=observed.revisions
        )


class _Group(NamedTuple):
    revisions: int
    logical_events: int
    keys: str
    content: str


class ExportScan:
    """Keep two digests per nonempty subscriber/feed, never all source rows."""

    def __init__(self):
        self.groups: dict[Feed, list[_Group]] = {feed: [] for feed in FEEDS}

    def clear(self) -> None:
        for group in self.groups.values():
            group.clear()

    def add(self, customer: str, history: list[Event]) -> None:
        groups = defaultdict(list)
        for event in history:
            groups[event.kind].append(event)
        for feed, rows in groups.items():
            rows.sort(key=attrgetter("event_id", "revision"))
            keys = [(e.event_id, e.revision) for e in rows]
            key_hash = canonical_hash({"customer": customer, "keys": keys})
            content_hash = canonical_hash({"rows": [e.model_dump(mode="json") for e in rows]})
            self.groups[feed].append(
                _Group(len(keys), sum(r == 1 for _, r in keys), key_hash, content_hash)
            )

    def receipt(self, activity: dict) -> dict:
        feeds = []
        for feed, groups in self.groups.items():
            row = _Fingerprint(
                feed=feed,
                revisions=sum(g.revisions for g in groups),
                logical_events=sum(g.logical_events for g in groups),
                keys_sha256=_digest(feed, [g.keys for g in groups]),
                content_sha256=_digest(feed, [g.content for g in groups]),
            )
            feeds.append(row.model_dump())
        body = {
            "schema": SCHEMA,
            "event_schema": EVENT_SCHEMA,
            "activity": activity,
            "feeds": feeds,
        }
        return {**body, "content_sha256": canonical_hash(body)}


def _compare(observed: dict, producer: dict, release: str) -> SourceDiagnostic | None:
    body = producer.copy()
    checksum = body.pop("content_sha256", None)
    if checksum != canonical_hash(body):
        return None
    activity = body.pop("activity", None)
    feeds = body.pop("feeds", None)
    if (
        body != {"schema": SCHEMA, "event_schema": EVENT_SCHEMA}
        or not isinstance(activity, dict)
        or not isinstance(feeds, list)
        or len(feeds) != len(FEEDS)
    ):
        return None
    cutoffs = []
    if canonical_hash(activity) != canonical_hash(observed["activity"]):
        comparison = compare_receipts(observed["activity"], activity, release)
        if comparison is None:
            return None
        cutoffs = comparison.differences
    differences = []
    claimed = [_Fingerprint.model_validate(row) for row in feeds]
    for expected, actual in zip(claimed, observed["feeds"], strict=True):
        diff = expected.difference(_Fingerprint.model_validate(actual))
        if diff:
            differences.append(diff)
    windows = [
        WindowCounts(eligible=c["eligible"], active_days=c["active_days"])
        for c in activity["cutoffs"]
    ]
    if not differences or not covers_windows(claimed, windows):
        return None
    return SourceDiagnostic(
        source_release_id=release,
        receipt_sha256=canonical_hash(producer),
        differences=differences,
        cutoffs=cutoffs,
    )


def verify_export(observed: dict, producer: dict, release: str) -> dict:
    """Only diagnose comparable evidence. Never report malformed receipt fields."""
    if canonical_hash(observed) != canonical_hash(producer):
        try:
            detail = _compare(observed, producer, release)
        except ValueError:
            detail = None
        raise SourceDeliveryMismatch(detail)
    return SourceDelivery(
        schema_version=SCHEMA,
        delivery="matched",
        receipt_sha256=canonical_hash(observed),
        activity_receipt_sha256=canonical_hash(observed["activity"]),
        feeds=[
            FeedTotals(feed=f["feed"], revisions=f["revisions"], logical_events=f["logical_events"])
            for f in observed["feeds"]
        ],
    ).model_dump()
