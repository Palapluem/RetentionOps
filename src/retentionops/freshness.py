"""Compare a delivery with an external schedule, never with the last model run."""

from __future__ import annotations

import os
import stat
from collections import Counter
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field, model_validator

from .data import parse_source_object
from .delivery import SOURCE_ID, Evidence, ReleaseId
from .source_delivery import FEEDS, Count, Feed

if TYPE_CHECKING:
    from .events import Event, HistoryObserver


class FeedWatermarks(Evidence):
    # An explicit null is missing evidence. An omitted feed is a malformed control.
    subscription: date | None
    activity: date | None
    payment_failed: date | None
    renewal: date | None
    cancellation: date | None


class FeedStatus(Evidence):
    schema_version: Literal["synthetic-feed-status-v1"]
    source_release_id: ReleaseId
    received_on: date
    observed_on: date
    through: FeedWatermarks


class FeedCheck(Evidence):
    feed: Feed
    revisions: Count
    last_occurred_at: date | None
    last_available_at: date | None
    through: date | None
    gap_days: Count | None
    state: Literal["covered", "behind", "unreported"]


class DeliveryCheck(Evidence):
    source_release_id: ReleaseId
    received_on: date
    received_late_days: Count
    complete_through: date
    export_gap_days: Count
    feeds: Annotated[list[FeedCheck], Field(min_length=len(FEEDS), max_length=len(FEEDS))]


class FreshnessReport(Evidence):
    schema_version: Literal["source-freshness-v1"]
    source_type: Literal["SYNTHETIC"]
    source_id: Annotated[str, Field(pattern=SOURCE_ID.pattern)]
    expected_through: date
    due_on: date
    observed_on: date
    state: Literal["covered", "pending", "overdue", "late"]
    delivery: DeliveryCheck | None

    @model_validator(mode="after")
    def reconcile(self):
        expected, due, observed = self.expected_through, self.due_on, self.observed_on
        if expected > min(due, observed) or self.state != _state(self.delivery, observed, due):
            raise ValueError("Inconsistent schedule result")
        batch = self.delivery
        if not batch:
            return self
        if (
            batch.source_release_id.rsplit("-", 1)[0] != self.source_id
            or not batch.complete_through <= batch.received_on <= observed
            or batch.received_late_days != max(0, (batch.received_on - due).days)
            or batch.export_gap_days != max(0, (expected - batch.complete_through).days)
            or tuple(f.feed for f in batch.feeds) != FEEDS
            or not any(f.revisions for f in batch.feeds)
        ):
            raise ValueError("Inconsistent delivery evidence")
        for f in batch.feeds:
            gap = max(0, (expected - f.through).days) if f.through else None
            if (
                (f.through and f.through > batch.received_on)
                or f.gap_days != gap
                or f.state != _feed_state(gap)
                or bool(f.last_occurred_at) != bool(f.revisions)
                or bool(f.last_available_at) != bool(f.revisions)
                or (
                    f.revisions
                    and not f.last_occurred_at <= f.last_available_at <= batch.complete_through
                )
            ):
                raise ValueError("Inconsistent feed evidence")
        return self


def _feed_state(gap: int | None) -> str:
    return "unreported" if gap is None else "behind" if gap else "covered"


def _state(delivery: DeliveryCheck | None, observed: date, due: date) -> str:
    if (
        delivery
        and not delivery.export_gap_days
        and all(f.state == "covered" for f in delivery.feeds)
    ):
        return "late" if delivery.received_late_days else "covered"
    return "pending" if observed < due else "overdue"


class _FeedScan:
    """All revisions, including tombstones. Availability is context, not a watermark."""

    def __init__(self, observer: HistoryObserver | None):
        self.observer = observer
        self.counts: Counter[Feed] = Counter()
        self.occurred: dict[Feed, date] = {}
        self.available: dict[Feed, date] = {}

    def clear(self) -> None:
        self.counts.clear()
        self.occurred.clear()
        self.available.clear()
        if self.observer is not None:
            self.observer.clear()

    def add(self, customer: str, history: list[Event]) -> None:
        if self.observer is not None:
            self.observer.add(customer, history)
        for row in history:
            feed = row.kind
            self.counts[feed] += 1
            self.occurred[feed] = max(row.occurred_at, self.occurred.get(feed, date.min))
            self.available[feed] = max(row.available_at, self.available.get(feed, date.min))


def _status(path: Path) -> FeedStatus:
    try:
        with open(path, "rb", opener=_open_control) as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError("Not a regular file")
            raw = handle.read(4097)
        if len(raw) > 4096:
            raise ValueError("Oversized control")
        parse_source_object(raw.decode("utf-8"))  # Reject duplicate keys, including escapes.
        return FeedStatus.model_validate_json(raw)
    except (ValueError, OSError, RecursionError):
        raise ValueError(
            "Invalid feed status: expected a regular UTF-8 JSON file up to 4096 bytes"
        ) from None


def _open_control(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


def _delivery(
    root: Path,
    source_id: str,
    release: str,
    status: FeedStatus,
    expected: date,
    due: date,
    observed: date,
    observer: HistoryObserver | None,
) -> DeliveryCheck:
    from .events import observe_event_source

    if status.source_release_id != release or status.observed_on != observed:
        raise ValueError("Feed status belongs to a different release or observation day")
    watermarks = status.through.model_dump()
    if status.received_on > observed or any(
        d and d > status.received_on for d in watermarks.values()
    ):
        raise ValueError(
            "Feed coverage must precede or equal receipt, and receipt cannot be in the future"
        )
    scan = _FeedScan(observer)
    try:
        manifest = observe_event_source(root, release, scan)
    except (OSError, ValueError, RuntimeError):
        raise ValueError("Cannot verify the selected immutable event release") from None
    complete = date.fromisoformat(manifest["complete_through"])
    if manifest["source_id"] != source_id or complete > status.received_on:
        raise ValueError("Unexpected source or export coverage beyond receipt")
    feeds = []
    for feed in FEEDS:
        through = watermarks[feed]
        gap = max(0, (expected - through).days) if through is not None else None
        feeds.append(
            FeedCheck(
                feed=feed,
                revisions=scan.counts[feed],
                last_occurred_at=scan.occurred.get(feed),
                last_available_at=scan.available.get(feed),
                through=through,
                gap_days=gap,
                state=_feed_state(gap),
            )
        )
    return DeliveryCheck(
        source_release_id=release,
        received_on=status.received_on,
        received_late_days=max(0, (status.received_on - due).days),
        complete_through=complete,
        export_gap_days=max(0, (expected - complete).days),
        feeds=feeds,
    )


def check_freshness(
    root: Path,
    source_id: str,
    expected_through: date,
    due_on: date,
    observed_on: date,
    *,
    source_release: str | None = None,
    feed_status: Path | None = None,
    no_delivery: bool = False,
    observer: HistoryObserver | None = None,
) -> FreshnessReport:
    """Observe at end of day. No job, model, receipt verification or saved clearance."""
    if not SOURCE_ID.fullmatch(source_id):
        raise ValueError("Invalid expected source ID")
    if expected_through > min(due_on, observed_on):
        raise ValueError("Expected coverage cannot be later than the deadline or observation day")
    if no_delivery:
        if source_release is not None or feed_status is not None:
            raise ValueError("No delivery cannot include a release or feed status")
        delivery = None
    else:
        if source_release is None or feed_status is None:
            raise ValueError("Supply a release and feed status or explicitly report no delivery")
        delivery = _delivery(
            root,
            source_id,
            source_release,
            _status(feed_status),
            expected_through,
            due_on,
            observed_on,
            observer,
        )
    return FreshnessReport(
        schema_version="source-freshness-v1",
        source_type="SYNTHETIC",
        source_id=source_id,
        expected_through=expected_through,
        due_on=due_on,
        observed_on=observed_on,
        state=_state(delivery, observed_on, due_on),
        delivery=delivery,
    )
