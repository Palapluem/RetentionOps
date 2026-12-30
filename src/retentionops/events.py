"""Day-grain subscription events, bitemporal corrections and point-in-time aggregates."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import random
import re
import shutil
import stat
import tempfile
from array import array
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import closing
from datetime import date, timedelta
from itertools import groupby, pairwise
from operator import attrgetter
from pathlib import Path
from typing import Annotated, Literal, NamedTuple, Protocol

import polars as pl
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from . import activity
from .data import (
    CUTOFFS,
    LABEL_HORIZON_DAYS,
    SEED,
    Snapshot,
    canonical_hash,
    check_label_deadline,
    manifest_matches,
    parse_source_object,
    read_manifest,
    sha256_file,
)
from .delivery import SOURCE_ID
from .drift import InputDrift, InputInspection, InputMonitor
from .revisions import InputRevisions, RevisionScan
from .source_delivery import EVENT_SCHEMA, ExportScan, Feed, verify_export


class DuplicateRevisionError(ValueError):
    """A physical revision key was repeated, not merely a calendar date."""


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)

    event_id: Annotated[str, Field(pattern=r"^SYN-[A-Za-z0-9-]+$")]
    revision: Annotated[int, Field(ge=1)] = 1
    customer_id: Annotated[str, Field(pattern=r"^SYN-[0-9]{5,7}$")]
    kind: Feed
    occurred_at: date
    available_at: date
    deleted: bool = False
    expiry_date: date | None = None
    started_at: date | None = None
    monthly_fee: Annotated[float, Field(gt=0, le=10000)] | None = None
    auto_renew: Literal[0, 1] | None = None
    source_type: Literal["SYNTHETIC"] = "SYNTHETIC"

    @field_validator("auto_renew", mode="before")
    @classmethod
    def auto_renew_is_integer(cls, value):
        if value is not None and type(value) is not int:
            raise ValueError("auto_renew must be the integer 0 or 1")
        return value

    @model_validator(mode="after")
    def payload(self) -> Event:
        if self.occurred_at > self.available_at:
            raise ValueError("Event cannot be available before occurrence")
        if self.kind == "subscription":
            if None in (self.expiry_date, self.started_at, self.monthly_fee, self.auto_renew):
                raise ValueError("Subscription requires expiry/start/fee/renewal status")
            if not self.started_at <= self.occurred_at < self.expiry_date:
                raise ValueError("Invalid subscription date order")
        elif self.kind in ("renewal", "cancellation"):
            if self.expiry_date is None:
                raise ValueError("Outcome must identify its subscription expiry")
            if any(v is not None for v in (self.started_at, self.monthly_fee, self.auto_renew)):
                raise ValueError("Outcome cannot carry plan feature fields")
        elif any(
            v is not None
            for v in (self.expiry_date, self.started_at, self.monthly_fee, self.auto_renew)
        ):
            raise ValueError("Activity/payment event cannot carry subscription fields")
        return self


def parse_event(line: str, line_number: int) -> Event:
    """Validate one synthetic JSONL record for both full and incremental intake."""
    if not line.strip():
        raise ValueError(f"Blank JSONL row at line {line_number}")
    try:
        # JSON-mode validation parses dates strictly but otherwise keeps the last key.
        parse_source_object(line)
        return Event.model_validate_json(line)
    except ValidationError as exc:
        issues = "; ".join(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)
        )
        raise ValueError(f"Invalid event at JSONL line {line_number}: {issues}") from exc
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"Invalid or duplicate field at JSONL line {line_number}") from exc


def _parsed_lines(path: Path, digest=None) -> Iterator[tuple[Event, str]]:
    try:
        # Keep original line endings: the digest must cover exactly the bytes parsed.
        with path.open(encoding="utf-8", newline="") as handle:
            count = 0
            for count, line in enumerate(handle, start=1):
                if digest is not None:
                    digest.update(line.encode("utf-8"))
                yield parse_event(line, count), line
            if not count:
                raise ValueError("Empty event source")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"Cannot read UTF-8 event source: {exc}") from exc


def _iter_events(path: Path, digest=None) -> Iterator[Event]:
    for event, _ in _parsed_lines(path, digest):
        yield event


def _regrouped_events(path: Path, digest) -> Iterator[Event]:
    """Index validated rows in a private, automatically removed scratch file."""
    offsets = defaultdict(lambda: array("Q"))
    with tempfile.TemporaryFile() as spool:
        for event, line in _parsed_lines(path, digest):
            offsets[event.customer_id].append(spool.tell())
            # Only the private copy normalizes line terminators; never seek into a
            # producer-owned file or re-open the source after building the index.
            spool.write(line.rstrip("\r\n").encode("utf-8") + b"\n")
        for positions in offsets.values():
            for position in positions:
                spool.seek(position)
                yield Event.model_validate_json(spool.readline())


def read_event_jsonl(path: Path) -> list[Event]:
    """Explicit list interface for consumers that need every row in physical order."""
    return list(_iter_events(path))


def _validate_history(history: list[Event]) -> set[str]:
    # A generated history usually has no corrections. Avoid allocating a list per event.
    ids = {e.event_id for e in history}
    if len(ids) == len(history) and all(e.revision == 1 for e in history):
        return ids
    versions = defaultdict(list)
    for event in history:
        versions[event.event_id].append(event)
    for rows in versions.values():
        rows.sort(key=lambda e: e.revision)
        if len({e.revision for e in rows}) != len(rows):
            raise DuplicateRevisionError("Duplicate event revision")
        if any(e.revision != expected for expected, e in enumerate(rows, start=1)):
            raise ValueError("Complete event revision history starting at 1 is required")
        if len({(e.customer_id, e.kind) for e in rows}) != 1:
            raise ValueError("Logical event identity changed across revisions")
        if any(a.available_at > b.available_at for a, b in pairwise(rows)):
            raise ValueError("Revision availability must be monotonic")
    return ids


class _InterleavedCustomers(Exception):
    """A customer appears in more than one block; regroup before deriving anything."""


class HistoryObserver(Protocol):
    """Observe validated subscriber histories. Interleaving restarts the entire scan."""

    def add(self, customer: str, history: list[Event]) -> None: ...

    def clear(self) -> None: ...


def _scan_histories(
    events: Iterable[Event],
    complete_through: date,
    freeze: date | None = None,
    cutoffs: tuple[date, ...] = CUTOFFS,
    profiles: list[activity.Activity] | None = None,
    observer: HistoryObserver | None = None,
    revisions: RevisionScan | None = None,
) -> tuple[list[Snapshot], dict]:
    if freeze is not None:
        if freeze > complete_through:
            raise ValueError("Source completeness watermark must cover the evaluation freeze")
        if max(cutoffs) + timedelta(days=LABEL_HORIZON_DAYS) > freeze:
            raise ValueError("Immature label horizon or incomplete source coverage")
    customers: set[str] = set()
    logical_ids: set[str] = set()
    records = []
    rows = 0
    latest = date.min
    problem = None
    for customer, group in groupby(events, key=attrgetter("customer_id")):
        if customer in customers:
            raise _InterleavedCustomers
        customers.add(customer)
        if problem is not None:
            continue
        history = list(group)
        rows += len(history)
        latest = max(latest, max(e.available_at for e in history))
        if latest > complete_through:
            raise ValueError("Event availability exceeds source completeness watermark")
        try:
            ids = _validate_history(history)
            if not logical_ids.isdisjoint(ids):
                raise ValueError("Logical event identity changed across customers")
            logical_ids.update(ids)
            if observer is not None:
                observer.add(customer, history)
            if freeze is not None:
                records.extend(
                    _customer_features(customer, history, freeze, cutoffs, profiles, revisions)
                )
        except ValueError as exc:
            # A gap or ambiguous plan may be resolved by a later block of this customer.
            # Keep reading until we know whether regrouping is necessary.
            kind = DuplicateRevisionError if isinstance(exc, DuplicateRevisionError) else ValueError
            problem = kind(str(exc))
    if problem is not None:
        raise problem
    if not rows:
        raise ValueError("Empty event source")
    records.sort(key=attrgetter("customer_id"))  # Stable within the requested cutoff order.
    return records, {
        "rows": rows,
        "logical_events": len(logical_ids),
        "customers": len(customers),
        "max_available_at": str(latest),
        "revision_history": "contiguous-from-1",
        "duplicate_event_revisions": 0,
        "watermark_passed": True,
    }


def _scan_file(
    path: Path,
    complete_through: date,
    freeze: date | None = None,
    profiles: list[activity.Activity] | None = None,
    observer: HistoryObserver | None = None,
    revisions: RevisionScan | None = None,
) -> tuple[list[Snapshot], dict, str]:
    """Scan source rows once when grouped. Derive snapshots only when a freeze is given."""
    digest = hashlib.sha256()
    try:
        with closing(_iter_events(path, digest)) as events:
            records, quality = _scan_histories(
                events,
                complete_through,
                freeze,
                profiles=profiles,
                observer=observer,
                revisions=revisions,
            )
    except _InterleavedCustomers:
        # Discard partial observations before regrouping.
        if profiles is not None:
            profiles.clear()
        if observer is not None:
            observer.clear()
        if revisions is not None:
            revisions.clear()
    else:
        return records, quality, digest.hexdigest()

    digest = hashlib.sha256()
    with closing(_regrouped_events(path, digest)) as ordered:
        records, quality = _scan_histories(
            ordered,
            complete_through,
            freeze,
            profiles=profiles,
            observer=observer,
            revisions=revisions,
        )
    return records, quality, digest.hexdigest()


def event_quality_report(events: list[Event], complete_through: date) -> dict:
    """Validate a source and return deterministic reconciliation evidence."""
    return _scan_histories(sorted(events, key=attrgetter("customer_id")), complete_through)[1]


def validate_events(events: list[Event], complete_through: date) -> None:
    event_quality_report(events, complete_through)


def _publish_immutable_release(
    staged_release: Path,
    release: Path,
    manifest: dict,
    artifact_hashes: dict[str, str],
    release_name: str,
) -> None:
    (staged_release / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    if release.exists():
        try:
            artifacts_match = all(
                (release / name).is_file() and sha256_file(release / name) == checksum
                for name, checksum in artifact_hashes.items()
            )
        except OSError:
            artifacts_match = False
        if not artifacts_match or not manifest_matches(release / "manifest.json", manifest):
            raise ValueError(f"Corrupt immutable {release_name} release")
        return
    if any(
        sha256_file(staged_release / name) != expected for name, expected in artifact_hashes.items()
    ):
        raise ValueError(f"Staged {release_name} changed before publication")
    staged_release.rename(release)


_RELEASE_ID = re.compile(r"^(?P<source>[a-z][a-z0-9-]{0,39})-(?P<identity>[0-9a-f]{64})$")


def event_identity(source_id: str, checksum: str, complete_through: date) -> dict:
    return {
        "source_id": source_id,
        "sha256": checksum,
        "source_type": "SYNTHETIC",
        "schema_version": EVENT_SCHEMA,
        "complete_through": str(complete_through),
    }


def _event_manifest(identity: dict, quality: dict) -> dict:
    return {
        "source_release_id": f"{identity['source_id']}-{canonical_hash(identity)}",
        "identity": identity,
        **identity,
        "rows": quality["rows"],
        "quality": quality,
        "rights": "Synthetic-only local intake; real customer sources are not approved by this contract",
    }


def ingest_event_source(
    source_path: Path,
    root: Path,
    source_id: str,
    complete_through: date,
    *,
    full_check: tuple[date, dict] | None = None,
) -> dict:
    """Publish staged bytes only after validation and any required full-export check."""
    if not SOURCE_ID.fullmatch(source_id):
        raise ValueError(
            "source-id must start with a lowercase letter and contain only a-z, 0-9, or hyphen"
        )
    source_path = Path(source_path).expanduser()
    if not source_path.is_file():
        raise ValueError("Event source file does not exist")
    root = Path(root).resolve()
    event_root = root / "data" / "events"
    event_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=event_root, prefix=".staging-") as staging:
        staged_release = Path(staging) / "release"
        staged_release.mkdir()
        staged_source = staged_release / "events.jsonl"
        try:
            shutil.copyfile(source_path, staged_source)
        except OSError as exc:
            raise ValueError(f"Cannot stage event source: {exc}") from exc
        if full_check is None:
            _, quality, checksum = _scan_file(staged_source, complete_through)
        else:
            freeze, supplied = full_check
            observed, quality, checksum = _fingerprint_source(
                staged_source, source_id, complete_through, freeze, full_source=True
            )
        identity = event_identity(source_id, checksum, complete_through)
        manifest = _event_manifest(identity, quality)
        release = event_root / manifest["source_release_id"]
        if full_check is not None:
            verify_export(observed, supplied, manifest["source_release_id"])
            if release.is_symlink() or any(
                file.is_symlink()
                or (release.exists() and (not file.is_file() or file.stat().st_nlink != 1))
                for file in (release / "events.jsonl", release / "manifest.json")
            ):
                raise ValueError("Invalid sealed release path")
        _publish_immutable_release(
            staged_release, release, manifest, {"events.jsonl": checksum}, "event source"
        )
    return manifest


def _release_input(root: Path, source_release_id: str) -> tuple[Path, dict, date]:
    """Validate the release identity before processing any observations."""
    release_match = _RELEASE_ID.fullmatch(source_release_id)
    if not release_match:
        raise ValueError("Invalid source release ID")
    release = Path(root).resolve() / "data" / "events" / source_release_id
    manifest = read_manifest(release / "manifest.json")
    source = release / "events.jsonl"
    if not source.is_file() or sha256_file(source) != manifest.get("sha256"):
        raise ValueError("Event source release checksum does not match its manifest")
    source_id = manifest.get("source_id")
    if (
        manifest.get("source_release_id") != source_release_id
        or source_id != release_match.group("source")
        or manifest.get("source_type") != "SYNTHETIC"
        or manifest.get("schema_version") != EVENT_SCHEMA
    ):
        raise ValueError("Event source release identity or contract does not match its manifest")
    try:
        complete_through = date.fromisoformat(manifest["complete_through"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Event source manifest has an invalid completeness watermark") from exc
    identity = event_identity(source_id, manifest.get("sha256"), complete_through)
    if manifest.get("identity") != identity or canonical_hash(identity) != release_match.group(
        "identity"
    ):
        raise ValueError("Event source release identity or contract does not match its manifest")
    return source, manifest, complete_through


def _verify_scan(manifest: dict, quality: dict, checksum: str) -> None:
    if checksum != manifest["sha256"]:
        raise ValueError("Event source checksum changed during replay")
    expected_manifest = _event_manifest(manifest["identity"], quality)
    if canonical_hash(expected_manifest) != canonical_hash(manifest):
        raise ValueError("Event source release manifest does not match its content and quality")


def observe_event_source(root: Path, source_release_id: str, observer: HistoryObserver) -> dict:
    """Verify an entire intake without requiring a label freeze or deriving features."""
    source, manifest, complete_through = _release_input(root, source_release_id)
    _, quality, checksum = _scan_file(source, complete_through, observer=observer)
    _verify_scan(manifest, quality, checksum)
    return manifest


def load_event_source(root: Path, source_release_id: str) -> tuple[list[Event], dict]:
    """Materialize verified rows in file order for the optional cloud writer."""
    source, manifest, complete_through = _release_input(root, source_release_id)
    digest = hashlib.sha256()
    events = list(_iter_events(source, digest))
    _verify_scan(manifest, event_quality_report(events, complete_through), digest.hexdigest())
    return events, manifest


def visible_versions(events: list[Event], cutoff: date) -> list[Event]:
    latest = {}
    for event in events:
        prior = latest.get(event.event_id)
        if event.available_at <= cutoff and (prior is None or event.revision > prior.revision):
            latest[event.event_id] = event
    return list(latest.values())


def build_features(
    events: list[Event],
    freeze: date,
    complete_through: date,
    cutoffs: tuple[date, ...] = CUTOFFS,
    *,
    profiles: list[activity.Activity] | None = None,
) -> tuple[list[Snapshot], dict]:
    records, scanned = _scan_histories(
        sorted(events, key=attrgetter("customer_id")), complete_through, freeze, cutoffs, profiles
    )
    return records, _feature_quality(records, scanned, freeze, complete_through, cutoffs)


class _InputWindow:
    """The plan and exposure known at one prediction cutoff."""

    def __init__(self, plan: Event, cutoff: date):
        self.cutoff = cutoff
        self.activity_start = max(plan.started_at, cutoff - timedelta(days=30))
        self.payment_start = max(plan.started_at, cutoff - timedelta(days=90))

    def contains(self, event: Event) -> bool:
        if event.kind == "activity":
            return self.activity_start <= event.occurred_at < self.cutoff
        if event.kind == "payment_failed":
            return self.payment_start <= event.occurred_at < self.cutoff
        return False

    def latest_available(
        self, history: list[Event], known: list[Event], contributing: list[Event]
    ) -> date:
        latest = max(e.available_at for e in contributing)
        # A correction can explain an absence even when its new date no longer qualifies.
        # Only a later, already visible revision could advance the source clock.
        corrections = {
            e.event_id: e.available_at for e in known if e.revision > 1 and e.available_at > latest
        }
        if corrections:
            for e in history:
                if e.event_id not in corrections or e.deleted or e.available_at > self.cutoff:
                    continue
                if self.contains(e) or (e.kind == "subscription" and e.expiry_date == self.cutoff):
                    latest = max(latest, corrections[e.event_id])
        return latest


def _window_counts(events: Iterable[Event]) -> tuple[int, int]:
    days = set()
    failures = 0
    for event in events:
        if event.deleted:
            continue
        if event.kind == "activity":
            days.add(event.occurred_at)
        elif event.kind == "payment_failed":
            failures += 1
    return len(days), failures


def _customer_features(
    customer: str,
    history: list[Event],
    freeze: date,
    cutoffs: tuple[date, ...],
    profiles: list[activity.Activity] | None = None,
    revisions: RevisionScan | None = None,
) -> Iterator[Snapshot]:
    # Kind is invariant across revisions. Keep all renewal revisions for label maturity.
    renewals = [e for e in history if e.kind == "renewal" and e.available_at <= freeze]
    outcomes = visible_versions(renewals, freeze)
    # Resolve corrections before testing occurrence dates. Hindsight is diagnostic only.
    frozen = visible_versions(history, freeze) if revisions is not None else []
    for cutoff in cutoffs:
        known = visible_versions(history, cutoff)
        plans = [
            e
            for e in known
            if e.kind == "subscription"
            and e.expiry_date == cutoff
            and e.occurred_at < cutoff
            and not e.deleted
        ]
        if not plans:
            continue
        if len(plans) != 1:
            raise ValueError("Ambiguous subscription opportunity at cutoff")
        plan = plans[0]
        window = _InputWindow(plan, cutoff)
        if profiles is not None:
            profiles.append(activity.activity_at(history, known, plan, cutoff))
        contributing = [plan, *(e for e in known if window.contains(e))]
        counts = _window_counts(contributing)
        if revisions is not None:
            later = _window_counts(e for e in frozen if window.contains(e))
            revisions.add(cutoff, counts, later)
        horizon = cutoff + timedelta(days=LABEL_HORIZON_DAYS)
        # Include corrections that removed a previously qualifying renewal.
        relevant_ids = {
            e.event_id
            for e in renewals
            if e.expiry_date == cutoff and cutoff <= e.occurred_at <= horizon
        }
        label_revisions = [e for e in outcomes if e.event_id in relevant_ids]
        renewed = any(
            e.expiry_date == cutoff and cutoff <= e.occurred_at <= horizon and not e.deleted
            for e in label_revisions
        )
        yield Snapshot(
            customer_id=customer,
            as_of_date=cutoff,
            active_days_30d=counts[0],
            payment_failures_90d=counts[1],
            tenure_months=max(1, (cutoff - plan.started_at).days // 30),
            monthly_fee=plan.monthly_fee,
            auto_renew=plan.auto_renew,
            feature_max_event_at=max(e.occurred_at for e in contributing),
            source_max_available_at=window.latest_available(history, known, contributing),
            churn_30d=int(not renewed),
            label_available_at=max([horizon, *(e.available_at for e in label_revisions)]),
            source_type="SYNTHETIC",
        )


def _feature_quality(
    records: list[Snapshot],
    scanned: dict,
    freeze: date,
    complete_through: date,
    cutoffs: tuple[date, ...],
) -> dict:
    if not records:
        raise ValueError("No eligible known subscription opportunities")
    candidates = scanned["customers"] * len(cutoffs)
    return {
        "input_event_revisions": scanned["rows"],
        "logical_events": scanned["logical_events"],
        "customers": scanned["customers"],
        "candidate_opportunities": candidates,
        "eligible_rows": len(records),
        "excluded_no_known_subscription": candidates - len(records),
        "complete_through": str(complete_through),
        "freeze": str(freeze),
        "feature_windows": "[cutoff-lookback, cutoff); available_at <= cutoff",
        "label": "No renewal in [scheduled expiry, expiry+30d]; source complete and mature",
    }


def _generated_events(customers: int, seed: int) -> Iterator[Event]:
    rng = random.Random(seed)
    for n in range(customers):
        events = []
        customer = f"SYN-{n:05d}"
        auto = int(rng.random() < 0.65)
        fee = rng.choice([99, 149, 199, 249, 299])
        started = CUTOFFS[0] - timedelta(days=rng.randint(2, 48) * 30)
        engagement = rng.uniform(0.12, 0.95)
        payment_propensity = rng.uniform(0, 0.03)
        for day_offset in range((CUTOFFS[-1] - date(2026, 4, 1)).days):
            day = date(2026, 4, 1) + timedelta(days=day_offset)
            if day < started:
                continue
            if rng.random() < engagement:
                events.append(
                    Event(
                        event_id=f"{customer}-activity-{day}",
                        customer_id=customer,
                        kind="activity",
                        occurred_at=day,
                        available_at=day,
                    )
                )
            if rng.random() < payment_propensity:
                events.append(
                    Event(
                        event_id=f"{customer}-payment-{day}",
                        customer_id=customer,
                        kind="payment_failed",
                        occurred_at=day,
                        available_at=day,
                    )
                )
        for cutoff in CUTOFFS:
            events.append(
                Event(
                    event_id=f"{customer}-plan-{cutoff}",
                    customer_id=customer,
                    kind="subscription",
                    occurred_at=cutoff - timedelta(days=10),
                    available_at=cutoff - timedelta(days=9),
                    expiry_date=cutoff,
                    started_at=started,
                    monthly_fee=fee,
                    auto_renew=auto,
                )
            )
            logit = -0.5 - 2.8 * engagement + 35 * payment_propensity - 0.7 * auto
            if rng.random() >= 1 / (1 + math.exp(-logit)):
                renewed = cutoff + timedelta(days=rng.randint(1, 25))
                events.append(
                    Event(
                        event_id=f"{customer}-renewal-{cutoff}",
                        customer_id=customer,
                        kind="renewal",
                        occurred_at=renewed,
                        available_at=renewed + timedelta(days=1),
                        expiry_date=cutoff,
                    )
                )
        # Five-digit customer IDs are already in lexical order at the generator's limit.
        events.sort(key=attrgetter("occurred_at", "event_id"))
        yield from events


def generate_events(path: Path, customers: int = 650, seed: int = SEED) -> int:
    if not 50 <= customers <= 100000:
        raise ValueError("customers must be between 50 and 100000")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Stage beside the destination, then atomically link without replacing an owner file.
    # Exact replay is allowed only for regular files, never for symlinks.
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".events-staging-") as staging:
        staged = Path(staging) / "events.jsonl"
        with staged.open("w", encoding="utf-8") as handle:
            count = 0
            for event in _generated_events(customers, seed):
                handle.write(event.model_dump_json() + "\n")
                count += 1
        try:
            os.link(staged, path, follow_symlinks=False)
        except FileExistsError:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError as exc:
                raise ValueError("Output already exists or is a symlink") from exc
            with os.fdopen(fd, "rb") as existing, staged.open("rb") as expected:
                if not stat.S_ISREG(os.fstat(existing.fileno()).st_mode):
                    raise ValueError("Output must be a regular file") from None
                while True:
                    existing_chunk = existing.read(1024 * 1024)
                    if existing_chunk != expected.read(1024 * 1024):
                        raise ValueError(
                            "Refusing to overwrite a different existing output"
                        ) from None
                    if not existing_chunk:
                        break
    return count


def prepare_event_dataset(root: Path, customers: int, seed: int, freeze: date):
    """Generate a demo source, then use the same intake and derivation stages as file input."""
    from .data import DEFAULT_AS_OF

    if freeze > DEFAULT_AS_OF:
        raise ValueError("Synthetic source completeness ends on 2026-11-03")
    staging_root = root / "data/staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging_root) as staging:
        source = Path(staging) / "events.jsonl"
        generate_events(source, customers, seed)
        event_manifest = ingest_event_source(source, root, "synthetic-events", DEFAULT_AS_OF)
    return prepare_features_from_release(root, event_manifest["source_release_id"], freeze)


def producer_receipt(
    path: Path,
    source_id: str,
    complete_through: date,
    freeze: date,
    *,
    by_cutoff: bool = False,
    full_source: bool = False,
) -> dict:
    if not SOURCE_ID.fullmatch(source_id) or not path.is_file():
        raise ValueError("Expected a valid source ID and producer event file")
    return _fingerprint_source(
        path, source_id, complete_through, freeze, by_cutoff=by_cutoff, full_source=full_source
    )[0]


def _fingerprint_source(
    path: Path,
    source_id: str,
    complete_through: date,
    freeze: date,
    *,
    full_source: bool,
    by_cutoff: bool = False,
) -> tuple[dict, dict, str]:
    profiles = []
    export = ExportScan() if full_source else None
    rows, quality, checksum = _scan_file(path, complete_through, freeze, profiles, export)
    if not rows:
        raise ValueError("No eligible subscription opportunities for activity receipt")
    windows = activity.receipt(
        profiles, source_id, complete_through, freeze, by_cutoff=by_cutoff or full_source
    )
    return (export.receipt(windows) if export is not None else windows), quality, checksum


class _ReplayInputs(NamedTuple):
    manifest: dict
    snapshots: list[Snapshot]
    profiles: list[activity.Activity]
    quality: dict
    activity_summary: dict
    source_delivery: dict | None


def _read_receipt(path: Path, scope: str) -> dict:
    if not path.is_file():
        raise ValueError(f"Expected a producer {scope} receipt file")
    with path.open("rb") as handle:
        raw = handle.read(4097)
    if len(raw) > 4096:
        raise ValueError(f"Expected a producer {scope} receipt of at most 4096 bytes")
    try:
        return parse_source_object(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"Invalid producer {scope} receipt manifest") from exc


def _read_replay(
    root: Path,
    source_release_id: str,
    freeze: date,
    activity_receipt: Path | None,
    source_receipt: Path | None = None,
    *,
    revisions: RevisionScan | None = None,
) -> _ReplayInputs:
    """Reconcile immutable inputs for both inspection and publication, without writing a release."""
    if activity_receipt is not None and source_receipt is not None:
        raise ValueError("Provide one receipt only; a source receipt includes activity")
    export = ExportScan() if source_receipt is not None else None
    supplied = None
    if source_receipt is not None:
        supplied = _read_receipt(source_receipt, "source")
    elif activity_receipt is not None:
        supplied = _read_receipt(activity_receipt, "activity")
    source, event_manifest, complete_through = _release_input(root, source_release_id)
    profiles = []
    snapshots, scanned, checksum = _scan_file(
        source, complete_through, freeze, profiles, export, revisions
    )
    _verify_scan(event_manifest, scanned, checksum)
    profiles.sort(key=attrgetter("customer_id", "as_of_date"))
    if any(
        (p.customer_id, p.as_of_date, p.active_30d)
        != (s.customer_id, s.as_of_date, s.active_days_30d)
        for p, s in zip(profiles, snapshots, strict=True)
    ):
        raise ValueError("Activity profiles do not match snapshot keys and counts")
    expected = activity.receipt(
        profiles,
        event_manifest["source_id"],
        complete_through,
        freeze,
        by_cutoff=export is not None
        or (supplied is not None and supplied.get("schema") == activity.CUTOFF_SCHEMA),
    )
    delivery = None
    if export is not None:
        delivery = verify_export(export.receipt(expected), supplied, source_release_id)
        supplied = supplied["activity"]
    activity_summary = activity.summary(
        profiles, expected, supplied, source_release_id=source_release_id
    )
    # A valid nonempty source can lose every eligible plan. Compare before rejecting
    # an empty feature set so the affected cutoffs are still visible to the operator.
    quality = _feature_quality(snapshots, scanned, freeze, complete_through, CUTOFFS)
    return _ReplayInputs(event_manifest, snapshots, profiles, quality, activity_summary, delivery)


def check_activity_delivery(
    root: Path, source_release_id: str, freeze: date, activity_receipt: Path
) -> dict:
    """Compare a producer receipt without recording a run or publishing artifacts."""
    if activity_receipt is None:
        raise ValueError("Activity verification requires a producer receipt")
    inputs = _read_replay(root, source_release_id, freeze, activity_receipt)
    return _checked(inputs, source_release_id, freeze)


def check_source_delivery(
    root: Path, source_release_id: str, freeze: date, source_receipt: Path
) -> dict:
    """Check all revisions and the embedded cutoff receipt without a job or publication."""
    if source_receipt is None:
        raise ValueError("Source verification requires a producer receipt")
    inputs = _read_replay(root, source_release_id, freeze, None, source_receipt)
    return _checked(inputs, source_release_id, freeze)


def _checked(inputs: _ReplayInputs, source_release_id: str, freeze: date) -> dict:
    summary = inputs.source_delivery or {
        k: inputs.activity_summary[k] for k in ("schema_version", "delivery", "receipt_sha256")
    }
    return {
        "source_release_id": source_release_id,
        "source_type": inputs.manifest["source_type"],
        "complete_through": inputs.manifest["complete_through"],
        "freeze": str(freeze),
        "checked_rows": len(inputs.profiles),
        **summary,
        **(
            {"cutoffs": inputs.activity_summary["cutoffs"]}
            if "cutoffs" in inputs.activity_summary
            else {}
        ),
    }


def review_inputs(
    root: Path,
    source_release_id: str,
    freeze: date,
    activity_receipt: Path | None,
    source_receipt: Path | None,
) -> tuple[_ReplayInputs, InputDrift, InputRevisions]:
    revisions = RevisionScan()
    inputs = _read_replay(
        root, source_release_id, freeze, activity_receipt, source_receipt, revisions=revisions
    )
    monitor = InputMonitor()
    for row in inputs.snapshots:
        check_label_deadline(row.as_of_date, row.label_available_at, freeze)
        monitor.add(row)
    return inputs, monitor.report(), revisions.report(freeze)


def inspect_inputs(
    root: Path, source_release_id: str, freeze: date, *, source_receipt: Path | None = None
) -> dict:
    """Inspect an event release before staging. No job, model, or approval state."""
    inputs, drift, revisions = review_inputs(root, source_release_id, freeze, None, source_receipt)
    proof = inputs.source_delivery
    return InputInspection(
        source_release_id=source_release_id,
        source_type=inputs.manifest["source_type"],
        complete_through=inputs.manifest["complete_through"],
        freeze=str(freeze),
        delivery="matched" if proof else "not_checked",
        receipt_sha256=proof["receipt_sha256"] if proof else None,
        input_drift=drift,
        input_revisions=revisions,
    ).model_dump(mode="json")


def feature_manifest(inputs: _ReplayInputs, identity: dict, parquet_hash: str) -> dict:
    return {
        "feature_release_id": canonical_hash(identity),
        "identity": identity,
        "source_release_id": inputs.manifest["source_release_id"],
        "source_sha256": inputs.manifest["sha256"],
        "dataset_sha256": identity["dataset_sha256"],
        "feature_parquet_sha256": parquet_hash,
        "rows": len(inputs.snapshots),
        "quality": inputs.quality,
        "schema_version": "event-features-v1",
        "source_type": "SYNTHETIC",
    }


def publication_source(
    inputs: _ReplayInputs, drift: InputDrift, revisions: InputRevisions, raw: dict, features: dict
) -> dict:
    return {
        **raw,
        "events": inputs.manifest,
        "input_drift": drift.model_dump(mode="json"),
        "input_revisions": revisions.model_dump(mode="json"),
        "activity": inputs.activity_summary,
        **(
            {"source_delivery": inputs.source_delivery}
            if inputs.source_delivery is not None
            else {}
        ),
        "activity_parquet_sha256": features["identity"]["activity_parquet_sha256"],
        "quality": inputs.quality,
        "feature_release_id": features["feature_release_id"],
        "feature_parquet_sha256": features["feature_parquet_sha256"],
        "feature_origin": "Event-derived point-in-time subscription aggregates",
    }


def prepare_features_from_release(
    root: Path,
    source_release_id: str,
    freeze: date,
    *,
    activity_receipt: Path | None = None,
    source_receipt: Path | None = None,
):
    """Derive and atomically publish features from a previously ingested event release."""
    from .data import ingest_snapshots

    inputs, drift, revisions = review_inputs(
        root, source_release_id, freeze, activity_receipt, source_receipt
    )
    root = Path(root).resolve()
    staging_root = root / "data" / "staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging_root) as staging:
        staged = Path(staging)
        csv_path = staged / "snapshots.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(Snapshot.model_fields))
            writer.writeheader()
            writer.writerows(r.model_dump(mode="json") for r in inputs.snapshots)
        records, source_manifest = ingest_snapshots(csv_path, root, freeze)
        features_root = root / "data" / "features"
        features_root.mkdir(parents=True, exist_ok=True)
        parquet = staged / "features.parquet"
        pl.DataFrame([r.model_dump() for r in records]).write_parquet(parquet)
        parquet_hash = sha256_file(parquet)
        activity_file = staged / "activity.parquet"
        pl.DataFrame(
            [p.record() for p in inputs.profiles], schema_overrides={"recent_change": pl.Float64}
        ).write_parquet(activity_file)
        activity_hash = sha256_file(activity_file)
        feature_identity = {
            "activity_schema": activity.SCHEMA,
            "activity_implementation_sha256": sha256_file(Path(activity.__file__)),
            "activity_parquet_sha256": activity_hash,
            "source_release_id": inputs.manifest["source_release_id"],
            "dataset_sha256": source_manifest["dataset_sha256"],
            "freeze": str(freeze),
            "schema_version": "event-features-v1",
            "implementation_sha256": sha256_file(Path(__file__)),
            "polars_version": pl.__version__,
        }
        features = feature_manifest(inputs, feature_identity, parquet_hash)
        feature_release = features_root / features["feature_release_id"]
        staged_feature_release = staged / "feature-release"
        staged_feature_release.mkdir()
        parquet.rename(staged_feature_release / "features.parquet")
        activity_file.rename(staged_feature_release / "activity.parquet")
        _publish_immutable_release(
            staged_feature_release,
            feature_release,
            features,
            {"features.parquet": parquet_hash, "activity.parquet": activity_hash},
            "feature",
        )
    return records, publication_source(inputs, drift, revisions, source_manifest, features)
