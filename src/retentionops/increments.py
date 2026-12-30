"""One append-only availability chain per synthetic source, outside the serving store."""

from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import model_validator

from .batches import BatchReceipt, Source, batch_receipt, decode_receipt, measure_batch, read_proof
from .data import canonical_hash, parse_source_object
from .delivery import SOURCE_ID, Digest, Evidence, ReleaseId
from .events import Event, event_identity, ingest_event_source
from .source_delivery import Count

_SCHEMA = (
    """CREATE TABLE batches (
        seq INTEGER PRIMARY KEY, receipt TEXT NOT NULL CHECK(length(receipt) <= 4096)
    )""",
    """CREATE TABLE bronze (
        seq INTEGER NOT NULL REFERENCES batches(seq), line INTEGER NOT NULL, raw BLOB NOT NULL,
        PRIMARY KEY (seq, line)
    ) WITHOUT ROWID""",
    """CREATE TABLE silver (
        seq INTEGER NOT NULL, line INTEGER NOT NULL, event_id TEXT NOT NULL,
        revision INTEGER NOT NULL, customer_id TEXT NOT NULL, kind TEXT NOT NULL,
        occurred_at TEXT NOT NULL, available_at TEXT NOT NULL, deleted INTEGER NOT NULL,
        record TEXT NOT NULL, PRIMARY KEY (event_id, revision), UNIQUE (seq, line),
        FOREIGN KEY (seq, line) REFERENCES bronze(seq, line)
    )""",
    "CREATE INDEX by_customer ON silver(customer_id, event_id, revision)",
)


class IncrementError(ValueError):
    """A fixed operator message that never includes a path, token or event row."""


class SealedSource(Evidence):
    source_release_id: ReleaseId
    sha256: Digest
    receipt_sha256: Digest
    evaluation_freeze: date


Status = Literal["applied", "reused", "verified", "sealed"]


class IncrementReport(Evidence):
    schema_version: Literal["increment-report-v1"]
    status: Status
    source_id: Source
    checkpoint: Digest
    complete_through: date
    batches: Count
    revisions: Count
    logical_events: Count
    tombstones: Count
    appended_revisions: Count
    sealed: SealedSource | None

    @model_validator(mode="after")
    def reconcile(self):
        if (
            not self.batches
            or not 0 < self.logical_events <= self.revisions
            or self.tombstones > self.revisions
            or self.appended_revisions > self.revisions
            or (self.appended_revisions and self.status != "applied")
            or (self.status == "sealed") != (self.sealed is not None)
        ):
            raise ValueError("Invalid batch report")
        if self.sealed:
            identity = event_identity(self.source_id, self.sealed.sha256, self.complete_through)
            if (
                self.sealed.evaluation_freeze > self.complete_through
                or self.sealed.source_release_id != f"{self.source_id}-{canonical_hash(identity)}"
            ):
                raise ValueError("Invalid sealed export")
        return self


def _report(
    chain: list[BatchReceipt],
    status: Status,
    *,
    appended: int = 0,
    sealed: SealedSource | None = None,
) -> IncrementReport:
    head = chain[-1]
    return IncrementReport(
        schema_version="increment-report-v1",
        status=status,
        appended_revisions=appended,
        sealed=sealed,
        source_id=head.source_id,
        checkpoint=head.checkpoint,
        complete_through=head.complete_through,
        batches=len(chain),
        revisions=sum(b.revisions for b in chain),
        logical_events=sum(b.new_events for b in chain),
        tombstones=sum(b.tombstones for b in chain),
    )


def _store(root: Path, source_id: str) -> Path:
    if not SOURCE_ID.fullmatch(source_id) or root.is_symlink():
        raise ValueError("Invalid source or root")
    root = root.resolve()
    path = root / "data/increments" / f"{source_id}.sqlite"
    if path.parent.resolve() != path.parent:
        raise ValueError("Invalid store directory")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Invalid store")
    return path


@contextmanager
def _writer(path: Path, first: bool) -> Iterator[tuple[sqlite3.Connection, bool]]:
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as conn, conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")
            yield conn, False
        return
    if not first:
        raise IncrementError("Missing prior checkpoint. Recover the original batch chain.")
    # Do not expose an empty database or try to recreate missing tables on failure.
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        staged = Path(scratch) / "new.sqlite"
        staged.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(staged)) as conn, conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")
            for sql in _SCHEMA:
                conn.execute(sql)
            yield conn, True
        os.link(staged, path)


def _chain(conn: sqlite3.Connection, source_id: str) -> list[BatchReceipt]:
    # Read receipts, not historical events, during a normal append. Refuse schema
    # changes (including triggers) instead of silently migrating or repairing a store.
    schema = {row[0] for row in conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL")}
    if schema != set(_SCHEMA):
        raise ValueError("Unexpected increment schema")
    chain: list[BatchReceipt] = []
    for seq, data in conn.execute("SELECT seq, receipt FROM batches ORDER BY seq"):
        item = decode_receipt(data)
        if (
            seq != item.sequence
            or source_id != item.source_id
            or not item.follows(chain[-1] if chain else None)
        ):
            raise IncrementError("Broken intake checkpoint. Reconcile the original receipts.")
        chain.append(item)
    # INTEGER affinity alone permits 1.5. Probe both ends and the gaps between
    # receipts via the (seq, line) indexes, without scanning historical payloads.
    for table in ("bronze", "silver"):
        if conn.execute(
            f"""SELECT 1 FROM {table} WHERE seq < 1 OR seq > ?
                UNION ALL SELECT 1 FROM batches b WHERE EXISTS (
                    SELECT 1 FROM {table} t WHERE t.seq > b.seq AND t.seq < b.seq + 1
                ) LIMIT 1""",
            (len(chain),),
        ).fetchone():
            raise ValueError("Unlinked batch rows")
    return chain


def _silver(event: Event) -> tuple:
    # Common columns support indexed revision and temporal checks. The normalized
    # full record also preserves the feed-specific fields, nulls and defaults.
    return (
        event.event_id,
        event.revision,
        event.customer_id,
        event.kind,
        str(event.occurred_at),
        str(event.available_at),
        int(event.deleted),
        event.model_dump_json(),
    )


def _check_predecessors(conn: sqlite3.Connection, sequence: int) -> None:
    # Check after inserting the complete batch: a correction may precede its parent
    # physically. The primary key covers duplicate revisions within and across batches.
    invalid = conn.execute(
        """
        SELECT 1 FROM silver s LEFT JOIN silver p
          ON p.event_id = s.event_id AND p.revision = s.revision - 1
        WHERE s.seq = ? AND s.revision > 1 AND (
            p.event_id IS NULL OR p.customer_id != s.customer_id OR p.kind != s.kind
            OR p.available_at > s.available_at OR p.seq > s.seq
        ) LIMIT 1""",
        (sequence,),
    ).fetchone()
    if invalid:
        raise IncrementError("Invalid revision history. Check gaps, ownership and availability.")


def _audit_batch(
    conn: sqlite3.Connection, batch: BatchReceipt, previous: BatchReceipt | None
) -> None:
    params = (batch.sequence,)
    bronze = conn.execute("SELECT line, raw FROM bronze WHERE seq=? ORDER BY line", params)
    silver = conn.execute(
        """SELECT line, event_id, revision, customer_id, kind, occurred_at,
        available_at, deleted, record FROM silver WHERE seq=? ORDER BY line""",
        params,
    )

    def lines() -> Iterator[bytes]:
        for expected, (number, raw) in enumerate(bronze, start=1):
            if number != expected or not isinstance(raw, bytes):
                raise ValueError("Broken Bronze sequence")
            yield raw

    def compare(line: int, raw: bytes, event: Event) -> None:
        if next(silver, None) != (line, *_silver(event)):
            raise ValueError("Silver differs from Bronze")

    with closing(bronze), closing(silver):
        actual = measure_batch(lines(), batch.source_id, batch.complete_through, previous, compare)
        if actual != batch or next(silver, None) is not None:
            raise ValueError("Stored batch differs from its receipt")
    _check_predecessors(conn, batch.sequence)


@contextmanager
def _verified(
    root: Path, source_id: str, checkpoint: str
) -> Iterator[tuple[sqlite3.Connection, list[BatchReceipt]]]:
    store = _store(root, source_id)
    with closing(sqlite3.connect(store.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        chain = _chain(conn, source_id)
        if not chain or chain[-1].checkpoint != checkpoint:
            raise IncrementError("Missing or stale checkpoint. Check the latest accepted receipt.")
        previous = None
        for batch in chain:
            _audit_batch(conn, batch, previous)
            previous = batch
        yield conn, chain


def verify_chain(root: Path, source_id: str, checkpoint: str) -> IncrementReport:
    with _verified(root, source_id, checkpoint) as (_, chain):
        return _report(chain, "verified")


def seal_chain(
    root: Path, source_id: str, checkpoint: str, freeze: date, source_receipt: Path
) -> IncrementReport:
    """Produce a deterministic event release, never a feature release or publication."""
    proof = parse_source_object(read_proof(source_receipt).decode())
    with _verified(root, source_id, checkpoint) as (conn, chain):
        root = root.resolve()
        if (root / "data/events").is_symlink():
            raise ValueError("Invalid event release directory")
        with tempfile.TemporaryDirectory(dir=root / "data/increments") as scratch:
            path = Path(scratch) / "assembled.jsonl"
            with path.open("xb") as output:
                for (record,) in conn.execute(
                    "SELECT record FROM silver ORDER BY customer_id, event_id, revision"
                ):
                    output.write(record.encode() + b"\n")
            manifest = ingest_event_source(
                path, root, source_id, chain[-1].complete_through, full_check=(freeze, proof)
            )
        sealed = SealedSource(
            source_release_id=manifest["source_release_id"],
            sha256=manifest["sha256"],
            receipt_sha256=canonical_hash(proof),
            evaluation_freeze=freeze,
        )
        return _report(chain, "sealed", sealed=sealed)


def apply_batch(root: Path, source_id: str, path: Path, proof: Path) -> IncrementReport:
    supplied = decode_receipt(read_proof(proof))
    if supplied.source_id != source_id:
        raise ValueError("Receipt belongs to another source")
    store = _store(root, source_id)
    with _writer(store, supplied.sequence == 1) as (conn, creating):
        chain = _chain(conn, source_id)
        if not creating and not chain:
            raise ValueError("Missing batch history")
        previous = chain[-1] if chain else None
        retry = previous == supplied
        seq = supplied.sequence
        if retry:
            previous = chain[-2] if len(chain) > 1 else None
        elif not supplied.follows(previous):
            raise IncrementError(
                "Batch conflicts with the current checkpoint. Check source and sequence."
            )
        before = conn.total_changes
        if not retry:
            conn.execute("INSERT INTO batches VALUES (?,?)", (seq, supplied.model_dump_json()))

        def accept(line: int, raw: bytes, event: Event) -> None:
            conn.execute("INSERT INTO bronze VALUES (?,?,?)", (seq, line, raw))
            conn.execute(
                "INSERT INTO silver VALUES (?,?,?,?,?,?,?,?,?,?)", (seq, line, *_silver(event))
            )

        actual = batch_receipt(
            path, source_id, supplied.complete_through, previous, consume=None if retry else accept
        )
        if actual != supplied:
            raise IncrementError("Batch transfer mismatch. Recover the original bytes and receipt.")
        if retry:
            _audit_batch(conn, supplied, previous)
        else:
            _check_predecessors(conn, seq)
            chain.append(supplied)
        if conn.total_changes - before != (0 if retry else 1 + 2 * actual.revisions):
            raise ValueError("Unexpected incremental writes")
        return (
            _report(chain, "reused")
            if retry
            else _report(chain, "applied", appended=actual.revisions)
        )
