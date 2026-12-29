"""Append-only local observations, isolated from serving.sqlite and its release pointer."""

import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

from .data import parse_source_object
from .quality import Observation, QualityReview, RecordedReview, evaluate

_SCHEMA = """
CREATE TABLE IF NOT EXISTS quality_runs (
    seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL UNIQUE,
    policy TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
    evidence TEXT NOT NULL CHECK(length(CAST(evidence AS BLOB)) <= 8192)
);
CREATE INDEX IF NOT EXISTS quality_scope ON quality_runs(policy, source, target, seq);
CREATE TABLE IF NOT EXISTS quality_alerts (
    policy TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, finding TEXT NOT NULL,
    first_run TEXT NOT NULL REFERENCES quality_runs(run_id),
    PRIMARY KEY (policy, source, target, finding)
);
"""
_SELECT = """SELECT run_id, policy, source, target,
    CASE WHEN length(CAST(evidence AS BLOB)) <= 8192 THEN evidence END FROM quality_runs"""


def _store(root: Path) -> tuple[Path, bool]:
    path = root / "artifacts/quality.sqlite"
    if path.parent.is_symlink():
        raise ValueError("Invalid observation store")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path, False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Invalid observation store")
    return path, True


def _decode(row: tuple) -> QualityReview:
    run_id, policy, source, target, encoded = row
    parse_source_object(encoded)  # Reject duplicate JSON fields before strict date parsing.
    review = evaluate(Observation.model_validate_json(encoded))
    if review.run_id != run_id or review.scope() != (policy, source, target):
        raise ValueError("Invalid observation identity")
    return review


def _verified(conn: sqlite3.Connection, row: tuple) -> QualityReview:
    review = _decode(row)
    # Each alertable finding must still refer to an observation in the same scope
    # that actually reported it. Never repair a lost alert by issuing another one.
    for reason in review.findings:
        if reason == "pending":
            continue
        first = conn.execute(
            _SELECT + " WHERE run_id = (SELECT first_run FROM quality_alerts "
            "WHERE policy=? AND source=? AND target=? AND finding=?) "
            "AND seq <= (SELECT seq FROM quality_runs WHERE run_id=?)",
            (*review.scope(), reason, review.run_id),
        ).fetchone()
        if not first or first[1:4] != review.scope():
            raise ValueError("Missing or unrelated quality alert")
        if first[0] != review.run_id and reason not in _decode(first).findings:
            raise ValueError("Alert refers to a different finding")
    return review


def recent_reviews(root: Path) -> list[QualityReview] | None:
    """One read-only snapshot. None means unreadable, [] means nothing was recorded."""
    try:
        path, exists = _store(root)
        if not exists:
            return []
        uri = path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
            conn.execute("BEGIN")
            conn.execute("SELECT first_run FROM quality_alerts LIMIT 0")
            return [
                _verified(conn, row)
                for row in conn.execute(_SELECT + " ORDER BY seq DESC LIMIT 10")
            ]
    except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError):
        return None


def _check_next(prior: QualityReview, current: QualityReview, seen: set[str]) -> None:
    old, new = prior.freshness, current.freshness
    if new.due_on != old.due_on or new.observed_on < old.observed_on:
        raise ValueError("Conflicting schedule or older observation")
    if not old.delivery:
        if new.delivery and new.delivery.received_on <= old.observed_on:
            raise ValueError("Receipt contradicts confirmed end-of-day absence")
        return
    if (
        not new.delivery
        or current.checks.freeze != prior.checks.freeze
        or new.delivery.received_on < old.delivery.received_on
    ):
        raise ValueError("Cannot retract or backdate a delivery or change its freeze")
    if new.delivery.source_release_id == old.delivery.source_release_id:
        if (
            new.observed_on == old.observed_on
            or new.delivery.received_on != old.delivery.received_on
            or current.checks != prior.checks
        ):
            raise ValueError("Conflicting evidence for an existing intake")
    elif new.delivery.source_release_id in seen:
        raise ValueError("Cannot substitute a superseded delivery for a new intake")


def _check_scope(conn: sqlite3.Connection, current: QualityReview) -> bool:
    """Replay just this schedule under the writer lock. Return True for an exact retry."""
    where = " WHERE policy=? AND source=? AND target=?"
    scope = current.scope()
    prior = None
    seen = set()
    first = {}
    for row in conn.execute(_SELECT + where + " ORDER BY seq", scope):
        review = _decode(row)
        if prior:
            _check_next(prior, review, seen)
        if review.freshness.delivery:
            seen.add(review.freshness.delivery.source_release_id)
        for finding in review.findings:
            if finding != "pending":
                first.setdefault(finding, review.run_id)
        prior = review
    # A reason can disappear and recur. Checking only the last observation would
    # allow a lost alert to be reissued, or a later run to be called the first.
    alerts = conn.execute("SELECT finding, first_run FROM quality_alerts" + where, scope)
    if dict(alerts) != first:
        raise ValueError("Alert history does not match first observations")
    if prior == current:
        return True
    if prior:
        _check_next(prior, current, seen)
    return False


def append_review(root: Path, observation: Observation) -> RecordedReview:
    review = evaluate(observation)
    path, exists = _store(root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not exists:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    uri = path.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON")
        # Missing tables in an existing log are damage, not an empty history.
        if not exists:
            conn.executescript("BEGIN IMMEDIATE;" + _SCHEMA + "COMMIT;")
        conn.execute("BEGIN IMMEDIATE")
        if _check_scope(conn, review):
            return RecordedReview(review=review, new_alerts=0)
        before = conn.total_changes
        saved = conn.execute(
            "INSERT INTO quality_runs(run_id,policy,source,target,evidence) VALUES(?,?,?,?,?)",
            (review.run_id, *review.scope(), observation.model_dump_json()),
        )
        if saved.rowcount != 1:
            raise sqlite3.IntegrityError("Observation not recorded")
        new_alerts = 0
        for reason in review.findings:
            if reason == "pending":
                continue
            result = conn.execute(
                "INSERT INTO quality_alerts VALUES(?,?,?,?,?) "
                "ON CONFLICT(policy,source,target,finding) DO NOTHING",
                (*review.scope(), reason, review.run_id),
            )
            new_alerts += result.rowcount
        stored = conn.execute(_SELECT + " WHERE run_id=?", (review.run_id,)).fetchone()
        if not stored or _verified(conn, stored) != review:
            raise sqlite3.IntegrityError("Observation changed during recording")
        if conn.total_changes - before != 1 + new_alerts:
            raise sqlite3.IntegrityError("Unexpected quality writes")
        return RecordedReview(review=review, new_alerts=new_alerts)
