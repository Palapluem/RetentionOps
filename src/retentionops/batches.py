"""Producer proof over one exact availability interval, independent of the consumer store."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, BinaryIO, Literal

from pydantic import Field, model_validator

from .data import canonical_hash, parse_source_object
from .delivery import SOURCE_ID, Digest, Evidence
from .events import Event, parse_event
from .source_delivery import EVENT_SCHEMA, Count

LINE_LIMIT = 65536
Source = Annotated[str, Field(pattern=SOURCE_ID.pattern)]


class BatchReceipt(Evidence):
    schema_version: Literal["event-batch-v1"]
    event_schema: Literal["subscription-events-v1"]
    source_type: Literal["SYNTHETIC"]
    source_id: Source
    sequence: Count
    previous_checkpoint: Digest | None
    after: date | None
    complete_through: date
    revisions: Count
    new_events: Count
    tombstones: Count
    raw_bytes: Count
    sha256: Digest
    checkpoint: Digest

    @model_validator(mode="after")
    def check(self):
        first = self.sequence == 1
        if (
            not self.sequence
            or first != (self.after is None)
            or first != (self.previous_checkpoint is None)
            or (self.after is not None and self.complete_through <= self.after)
            or (first and not self.revisions)
            or self.new_events > self.revisions
            or self.tombstones > self.revisions
            or not self.revisions <= self.raw_bytes <= LINE_LIMIT * self.revisions
            or (not self.revisions and self.sha256 != hashlib.sha256().hexdigest())
            or self.checkpoint
            != canonical_hash(self.model_dump(mode="json", exclude={"checkpoint"}))
        ):
            raise ValueError("Invalid availability batch")
        return self

    def follows(self, previous: BatchReceipt | None) -> bool:
        if previous is None:
            return self.sequence == 1
        return (
            self.source_id == previous.source_id
            and self.sequence == previous.sequence + 1
            and self.previous_checkpoint == previous.checkpoint
            and self.after == previous.complete_through
        )


def decode_receipt(data: bytes | str) -> BatchReceipt:
    if len(data) > 4096:
        raise ValueError("Oversized batch receipt")
    obj = parse_source_object(data.decode() if isinstance(data, bytes) else data)
    result = BatchReceipt.model_validate_json(data)
    if canonical_hash(obj) != canonical_hash(result.model_dump(mode="json")):
        raise ValueError("Noncanonical batch receipt values")
    return result


def _open(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


@contextmanager
def _input(path: Path) -> Iterator[BinaryIO]:
    with open(path, "rb", opener=_open) as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError("Expected a regular input file")
        yield handle
        now = path.lstat()
        if not os.path.samestat(before, now) or (
            before.st_size,
            before.st_ctime_ns,
            before.st_mtime_ns,
        ) != (now.st_size, now.st_ctime_ns, now.st_mtime_ns):
            raise ValueError("Input changed while reading")


def read_proof(path: Path) -> bytes:
    with _input(path) as handle:
        data = handle.read(4097)
    if len(data) > 4096:
        raise ValueError("Oversized proof")
    return data


def measure_batch(
    lines: Iterable[bytes],
    source_id: str,
    through: date,
    previous: BatchReceipt | None,
    consume: Callable[[int, bytes, Event], None] | None = None,
) -> BatchReceipt:
    """Measure exactly the records parsed, including line endings and a missing final LF."""
    if previous and (source_id != previous.source_id or through <= previous.complete_through):
        raise ValueError("Expected the next interval for this source")
    digest = hashlib.sha256()
    rows = size = created = deleted = 0
    terminated = True
    for rows, raw in enumerate(lines, start=1):
        if not terminated or not 0 < len(raw) <= LINE_LIMIT or b"\n" in raw[:-1]:
            raise ValueError("Invalid batch line")
        terminated = raw.endswith(b"\n")
        event = parse_event(raw.decode(), rows)
        if event.available_at > through or (
            previous and event.available_at <= previous.complete_through
        ):
            raise ValueError("Revision outside the availability interval")
        digest.update(raw)
        size += len(raw)
        created += event.revision == 1
        deleted += event.deleted
        if consume:
            consume(rows, raw, event)
    body = dict(
        schema_version="event-batch-v1",
        event_schema=EVENT_SCHEMA,
        source_type="SYNTHETIC",
        source_id=source_id,
        sequence=1 if previous is None else previous.sequence + 1,
        previous_checkpoint=previous.checkpoint if previous else None,
        after=str(previous.complete_through) if previous else None,
        complete_through=str(through),
        revisions=rows,
        new_events=created,
        tombstones=deleted,
        raw_bytes=size,
        sha256=digest.hexdigest(),
    )
    return BatchReceipt.model_validate_json(
        json.dumps({**body, "checkpoint": canonical_hash(body)})
    )


def batch_receipt(
    path: Path,
    source_id: str,
    through: date,
    previous: BatchReceipt | None,
    *,
    consume: Callable[[int, bytes, Event], None] | None = None,
) -> BatchReceipt:
    with _input(path) as handle:
        lines = iter(lambda: handle.readline(LINE_LIMIT + 1), b"")
        return measure_batch(lines, source_id, through, previous, consume)
