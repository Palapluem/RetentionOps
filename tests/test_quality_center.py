"""Operator observations are neither publications nor admission tokens."""

import json
import sqlite3
import sys
from datetime import date

import pytest
from fastapi.testclient import TestClient

from retentionops import cli, events
from retentionops.api import create_app
from retentionops.data import DEFAULT_AS_OF, sha256_file

TARGET = "2026-11-03"
DUE = "2026-11-04"
LATER = "2026-11-05"
FEEDS = ("subscription", "activity", "payment_failed", "renewal", "cancellation")
STATUS = "/api/v1/system-status"


@pytest.fixture
def command(tmp_path, monkeypatch, capsys):
    def invoke(*extra, code=0, observed=DUE, due=DUE, target=TARGET, source="example"):
        args = [
            "record-quality",
            "--root",
            tmp_path,
            "--source-id",
            source,
            "--expected-through",
            target,
            "--due-on",
            due,
            "--observed-on",
            observed,
            *extra,
        ]
        monkeypatch.setattr(sys, "argv", ["retentionops", *map(str, args)])
        if code:
            with pytest.raises(SystemExit) as error:
                cli.main()
            assert error.value.code == code
        else:
            cli.main()
        out, err = capsys.readouterr()
        assert all(x not in out + err for x in ("SYN-", "private-sentinel", str(tmp_path)))
        if code in (1, 2):
            assert not out and err
            return err
        assert not err
        return json.loads(out)

    return invoke


def rows():
    plan = dict(
        event_id="SYN-plan",
        customer_id="SYN-00001",
        kind="subscription",
        occurred_at="2026-09-18",
        available_at="2026-09-19",
        expiry_date="2026-09-30",
        started_at="2026-01-01",
        monthly_fee=499.99,
        auto_renew=0,
    )
    activity = dict(
        event_id="SYN-a",
        customer_id="SYN-00001",
        kind="activity",
        occurred_at="2026-09-22",
        available_at="2026-09-23",
    )
    return [
        plan,
        activity,
        dict(activity, event_id="SYN-b"),
        *[dict(activity, kind="payment_failed", event_id=f"SYN-p{i}") for i in range(2)],
    ]


def delivery(
    root,
    original,
    *,
    transfer=None,
    observed=DUE,
    received=DUE,
    through=None,
    complete=DEFAULT_AS_OF,
    freeze=DEFAULT_AS_OF,
):
    def write(path, records):
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    path = write(root / "producer", original)
    proof = events.producer_receipt(path, "example", complete, freeze, full_source=True)
    receipt = root / "private-sentinel-receipt"
    receipt.write_text(json.dumps(proof))
    path = write(root / "delivery", original if transfer is None else transfer)
    release = events.ingest_event_source(path, root, "example", complete)["source_release_id"]
    status = root / "private-sentinel-controls"
    status.write_text(
        json.dumps(
            dict(
                schema_version="synthetic-feed-status-v1",
                source_release_id=release,
                received_on=received,
                observed_on=observed,
                through={**dict.fromkeys(FEEDS, TARGET), **(through or {})},
            )
        )
    )
    return [
        "--source-release",
        release,
        "--feed-status",
        status,
        "--source-receipt",
        receipt,
        "--as-of",
        str(freeze),
    ]


def test_absent_is_not_unobserved_and_retries_do_not_page_twice(tmp_path, command):
    client = TestClient(create_app(tmp_path))
    assert client.get(STATUS).json()["quality_reviews"] == []
    assert not (tmp_path / "artifacts").exists()
    first = command("--no-delivery", observed=TARGET, code=3)
    assert first["review"]["action"] == "wait" and first["new_alerts"] == 0
    pin = {"quality_run": first["review"]["run_id"]}
    assert client.get(STATUS, params=pin).status_code == 200
    missed = command("--no-delivery", code=4)
    assert missed["review"]["action"] == "hold" and missed["new_alerts"] == 1
    assert missed["review"]["checks"] is None
    assert command("--no-delivery", code=4) == {**missed, "new_alerts": 0}
    assert client.get(STATUS, params=pin).status_code == 409
    later = command("--no-delivery", observed=LATER, code=4)
    assert later["new_alerts"] == 0
    status = client.get(STATUS).json()
    assert status["quality_reviews"] == [x["review"] for x in (later, missed, first)]
    assert status["publication_state"] == "empty" and not status["runs"]
    assert not (tmp_path / "artifacts/serving.sqlite").exists()
    assert client.get("/ready").status_code == 503


def test_distinct_events_are_context_not_duplicates(tmp_path, command):
    args = delivery(tmp_path, rows())
    result = command(*args, code=5)
    review = result["review"]
    assert review["policy_version"] == "quality-review-v1"
    assert review["action"] == "investigate" and review["findings"] == ["limited_support"]
    assert review["checks"]["outcome"] == "matched"
    assert review["checks"]["signals"] == dict(
        repeated_activity_days=1,
        multiple_payment_days=1,
        high_payment_days=0,
        high_fee_plans=0,
        similar_plan_groups=0,
    )
    assert review["freshness"]["delivery"]["feeds"][-1]["revisions"] == 0
    assert not (tmp_path / "data/features").exists()
    assert not (tmp_path / "artifacts/serving.sqlite").exists()


def test_duplicate_revision_records_only_an_attempt_reference(tmp_path, monkeypatch, capsys):
    original = tmp_path / "private-sentinel"
    original.write_text((json.dumps(rows()[0]) + "\n") * 2)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retentionops",
            "ingest-events",
            "--root",
            str(tmp_path),
            "--input",
            str(original),
            "--source-id",
            "example",
            "--complete-through",
            TARGET,
        ],
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert "Duplicate event revision" in capsys.readouterr().err
    state = TestClient(create_app(tmp_path)).get(STATUS).json()
    assert state["runs"][0]["error_type"] == "DuplicateRevisionError"
    assert state["runs"][0]["state"] == "failed" and state["runs"][0]["run_id"]
    assert state["quality_reviews"] == [] and not list((tmp_path / "data/events").glob("*"))
    assert "SYN-" not in json.dumps(state)


@pytest.mark.parametrize("fee,n,high", [(499.99, 4, 0), (500, 5, 1), (10000, 6, 1)])
def test_fixed_rules_use_resolved_target_histories_not_the_export_tail(
    tmp_path, command, fee, n, high
):
    base = rows()
    base[0]["monthly_fee"] = fee
    # Force regrouping. A second subscriber on the same calendar day must not contribute.
    base.extend(
        [
            dict(base[3], customer_id="SYN-00002", event_id="SYN-other"),
            *[dict(base[3], event_id=f"SYN-p{i}") for i in range(2, n)],
            dict(base[0], event_id="SYN-copy", available_at=TARGET),
            dict(base[0], event_id="SYN-different", available_at=TARGET, auto_renew=1),
            dict(base[0], revision=2, deleted=True, available_at=DUE),
            dict(base[1], revision=2, deleted=True, available_at=TARGET),
            dict(base[3], revision=2, deleted=True, available_at=DUE),
        ]
    )
    args = delivery(tmp_path, base, complete=date.fromisoformat(DUE))
    review = command(*args, code=5)["review"]
    assert review["checks"]["signals"] == dict(
        repeated_activity_days=0,
        multiple_payment_days=1,
        high_payment_days=high,
        high_fee_plans=3 * high,
        similar_plan_groups=1,
    )
    assert review["checks"]["outcome"] == "matched"
    assert "similar_plan_groups" in review["findings"]
    assert ("high_fee_plans" in review["findings"]) == bool(high)
    assert ("high_payment_days" in review["findings"]) == bool(high)
    assert review["quarantine_ref"] is None
    # The activity tombstone still leaves the other event on the same day.
    assert review["checks"]["count_changes"] is False


@pytest.mark.parametrize("value", [0, -1, 10000.01])
def test_illegal_fee_is_not_an_advisory(tmp_path, value):
    bad = dict(rows()[0], monthly_fee=value)
    path = tmp_path / "original"
    path.write_text(json.dumps(bad) + "\n")
    with pytest.raises(ValueError):
        events.ingest_event_source(path, tmp_path, "example", DEFAULT_AS_OF)
    assert not (tmp_path / "artifacts/quality.sqlite").exists()


@pytest.mark.parametrize(
    "case,action,code,findings",
    [
        ("late", "hold", 4, ["late_receipt", "limited_support"]),
        ("pending", "wait", 3, ["pending", "limited_support"]),
        ("unknown", "hold", 4, ["activity_behind", "renewal_unreported", "limited_support"]),
        ("late_gap", "hold", 4, ["late_receipt", "activity_behind", "limited_support"]),
        ("export", "hold", 4, ["export_behind", "limited_support"]),
        ("transfer", "reject", 6, ["receipt_rejected", "activity_behind"]),
        ("substitution", "reject", 6, ["receipt_rejected"]),
        ("embargo", "reject", 6, ["label_embargo"]),
        ("malformed", "reject", 6, ["invalid_inputs"]),
        ("revision", "investigate", 5, ["limited_support", "count_changes"]),
    ],
)
def test_action_precedence_and_hard_failures(tmp_path, command, case, action, code, findings):
    original = rows()
    observed = LATER if case in ("late", "late_gap") else TARGET if case == "pending" else DUE
    through = (
        {"activity": "2026-11-01"} if case in ("pending", "unknown", "late_gap", "transfer") else {}
    )
    if case == "unknown":
        through["renewal"] = None
    transfer = None
    if case == "transfer":
        transfer = original[:-1]
    if case == "substitution":
        transfer = [dict(original[0], monthly_fee=99), *original[1:]]
    if case == "embargo":
        original.extend(
            [
                dict(
                    original[0],
                    event_id="SYN-early",
                    occurred_at="2026-06-15",
                    available_at="2026-06-15",
                    expiry_date="2026-06-30",
                ),
                dict(
                    original[1],
                    event_id="SYN-renewal",
                    kind="renewal",
                    occurred_at="2026-07-01",
                    available_at="2026-08-01",
                    expiry_date="2026-06-30",
                ),
            ]
        )
    if case == "revision":
        original.append(dict(original[-1], revision=2, deleted=True, available_at=TARGET))
    if case == "export":
        through = dict.fromkeys(FEEDS, DUE)
    args = delivery(
        tmp_path, original, transfer=transfer, received=observed, observed=observed, through=through
    )
    if case == "malformed":
        args[5].write_text('{"private-sentinel":1,"private-sentinel":2}')
    result = command(
        *args, observed=observed, target=DUE if case == "export" else TARGET, code=code
    )
    review = result["review"]
    assert review["action"] == action and review["findings"] == findings
    assert review["quarantine_ref"] == (args[1] if action in ("hold", "reject") else None)
    assert (review["checks"]["receipt_sha256"] is None) == (action == "reject")
    assert (review["checks"]["limited_support"] is None) == (action == "reject")
    assert result["new_alerts"] == len(set(findings) - {"pending"})
    assert not (tmp_path / "data/features").exists()
    db = (tmp_path / "artifacts/quality.sqlite").read_bytes()
    for token in (b"SYN-", b"private-sentinel", b"churn_30d", b"keys_sha256", b"customer_id"):
        assert token not in db


@pytest.mark.parametrize(
    "extra",
    [
        (),
        ("--no-delivery", "--as-of", TARGET),
        ("--no-delivery", "--source-receipt", "x"),
        ("--no-delivery", "--feed-status", "x"),
        ("--no-delivery", "--observed-on", LATER),
        ("--no-delivery", "--customers", "100"),
        ("--no-delivery", "--seed", "1"),
        ("--no-delivery", "--input", "x"),
        ("--no-delivery", "--no-delivery"),
        ("--source-release", "id", "--feed-status", "file"),
        ("--source-release", "id", "--feed-status", "file", "--source-receipt", "r"),
        ("--source-release", "id", "--feed-status", "file", "--as-of", TARGET),
        (
            "--source-release",
            "id",
            "--feed-status",
            "file",
            "--as-of",
            TARGET,
            "--as-of",
            DUE,
            "--source-receipt",
            "r",
        ),
        (
            "--source-release",
            "id",
            "--feed-status",
            "file",
            "--as-of",
            TARGET,
            "--source-receipt",
            "r",
            "--source-receipt",
            "t",
        ),
    ],
)
def test_no_implicit_downgrade_or_repeated_scope(tmp_path, command, extra):
    command(*extra, code=2)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "case", ["missing", "wrong_day", "missing_receipt", "bad_root", "future_freeze"]
)
def test_invalid_observation_never_creates_a_missed_delivery(tmp_path, command, case):
    args = delivery(tmp_path, rows())
    if case == "missing":
        args[3].unlink()
    if case == "wrong_day":
        args[3].write_text(args[3].read_text().replace(DUE, LATER))
    if case == "missing_receipt":
        args[5].unlink()
    if case == "bad_root":
        args[1] = "../private-sentinel"
    if case == "future_freeze":
        args[7] = LATER
    command(*args, code=1)
    assert not (tmp_path / "artifacts").exists()


@pytest.mark.parametrize("cause", ["rollback", "skip", "extra", "ignore_run"])
def test_diagnostic_failure_cannot_persist_partial_row_or_alert(tmp_path, command, cause):
    first = command("--no-delivery", observed=TARGET, code=3)["review"]
    db = tmp_path / "artifacts/quality.sqlite"
    statement = {
        "rollback": "SELECT RAISE(ROLLBACK,'private-sentinel')",
        "skip": "SELECT RAISE(IGNORE)",
        "extra": "DELETE FROM quality_runs WHERE seq=1",
        "ignore_run": "SELECT RAISE(IGNORE)",
    }[cause]
    table = "quality_runs" if cause == "ignore_run" else "quality_alerts"
    with sqlite3.connect(db) as conn:
        conn.execute(f"CREATE TRIGGER fail BEFORE INSERT ON {table} BEGIN {statement}; END")
    command("--no-delivery", code=1)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT run_id FROM quality_runs").fetchall() == [(first["run_id"],)]
        assert not conn.execute("SELECT * FROM quality_alerts").fetchall()
        conn.execute("DROP TRIGGER fail")
    assert command("--no-delivery", code=4)["new_alerts"] == 1


@pytest.mark.parametrize("damage", ["lost", "other_scope"])
def test_missing_alert_evidence_cannot_be_silently_reissued(tmp_path, command, damage):
    command("--no-delivery", code=4)
    other = command("--no-delivery", source="other", code=4)["review"]
    with sqlite3.connect(tmp_path / "artifacts/quality.sqlite") as db:
        if damage == "lost":
            db.execute("DELETE FROM quality_alerts WHERE source='example'")
        else:
            db.execute(
                "UPDATE quality_alerts SET first_run=? WHERE source='example'", (other["run_id"],)
            )
    assert TestClient(create_app(tmp_path)).get(STATUS).json()["quality_reviews"] is None
    command("--no-delivery", code=1)
    command("--no-delivery", observed=LATER, code=1)


@pytest.mark.parametrize("damage", [None, "missing", "reattributed"])
def test_alert_history_survives_a_gap_in_the_finding(tmp_path, command, damage):
    # Day 1: coverage unknown. Day 2: covered. Day 3: unknown again for this intake.
    def observe(day, *, unknown, code):
        controls = {"renewal": None} if unknown else {}
        args = delivery(tmp_path, rows(), through=controls, observed=day)
        return command(*args, observed=day, code=code)

    first = observe(DUE, unknown=True, code=4)
    second = observe(LATER, unknown=False, code=5)
    assert first["new_alerts"] == 2 and second["new_alerts"] == 0
    if not damage:
        # Even after the original finding falls outside the ten visible entries.
        for n in range(10):
            command("--no-delivery", source=f"another-{n}", code=4)
        later = observe("2026-11-06", unknown=True, code=4)
        assert later["new_alerts"] == 0
        assert later["review"]["findings"] == first["review"]["findings"]
        status = TestClient(create_app(tmp_path)).get(STATUS).json()
        assert status["quality_reviews"][0] == later["review"]
        return
    log = tmp_path / "artifacts/quality.sqlite"
    with sqlite3.connect(log) as db:
        if damage == "missing":
            db.execute("DELETE FROM quality_alerts WHERE finding='renewal_unreported'")
        else:
            # The second review also reports limited support, but it wasn't the first.
            db.execute(
                "UPDATE quality_alerts SET first_run=? WHERE finding='limited_support'",
                (second["review"]["run_id"],),
            )
    before = sha256_file(log)
    observe("2026-11-06", unknown=True, code=1)
    assert sha256_file(log) == before


def test_unusable_history_directory_is_not_an_empty_log(tmp_path, command):
    (tmp_path / "artifacts").write_text("private-sentinel")
    client = TestClient(create_app(tmp_path))
    assert client.get(STATUS).json()["quality_reviews"] is None
    assert client.get(STATUS, params={"quality_run": "a" * 64}).status_code == 409
    command("--no-delivery", code=1)
    assert (tmp_path / "artifacts").read_text() == "private-sentinel"


def test_repeated_alert_scope_and_bounded_read_only_history(tmp_path, command):
    client = TestClient(create_app(tmp_path))
    latest = [command("--no-delivery", source=f"feed-{n}", code=4) for n in range(12)]
    latest.append(command("--no-delivery", source="feed-0", target="2026-11-02", code=4))
    assert all(r["new_alerts"] == 1 for r in latest)
    before = {p: sha256_file(p) for p in tmp_path.rglob("*") if p.is_file()}
    assert client.get(STATUS).json()["quality_reviews"] == [r["review"] for r in latest[:-11:-1]]
    key = latest[-1]["review"]["run_id"]
    for query in ("quality_run=bad", "source=example", f"quality_run={key}&quality_run={key}"):
        assert client.get(f"{STATUS}?{query}").status_code == 422
    assert client.get(f"{STATUS}?quality_run={key}").status_code == 200
    assert {p: sha256_file(p) for p in tmp_path.rglob("*") if p.is_file()} == before


def test_legacy_freeze_parsing_does_not_relax_the_schedule(tmp_path, command, monkeypatch, capsys):
    args = delivery(tmp_path, rows())
    args[-1] = "20261103"
    monkeypatch.setattr(
        sys,
        "argv",
        ["retentionops", "inspect-inputs", "--root", str(tmp_path), *map(str, args[:2] + args[4:])],
    )
    cli.main()
    assert json.loads(capsys.readouterr().out)["delivery"] == "matched"
    command(*args, target="20261103", code=2)
    args[-1] = "private-sentinel"
    command(*args, code=2)
    assert not (tmp_path / "artifacts").exists()


def test_no_rewritten_deadline_backdated_arrival_or_disappearing_batch(tmp_path, command):
    command("--no-delivery", code=4)
    command("--no-delivery", due=LATER, code=1)
    command("--no-delivery", observed=TARGET, code=1)
    command(*delivery(tmp_path, rows(), received=DUE, observed=LATER), observed=LATER, code=1)
    command(*delivery(tmp_path, rows(), received=LATER, observed=LATER), observed=LATER, code=4)
    command("--no-delivery", observed=LATER, code=1)


def test_rejected_release_cannot_be_cleared_by_interposing_another_intake(tmp_path, command):
    original = rows()
    command(*delivery(tmp_path, original, transfer=original[:-1]), code=6)
    command(*delivery(tmp_path, original), code=5)
    # Forging a replacement proof on a damaged delivery must not erase a recorded conflict.
    command(*delivery(tmp_path, original[:-1], observed=LATER), observed=LATER, code=1)


def test_conflicting_controls_cannot_overwrite_one_observation(tmp_path, command):
    first = command(*delivery(tmp_path, rows(), through={"renewal": None}), code=4)
    command(*delivery(tmp_path, rows()), code=1)
    assert TestClient(create_app(tmp_path)).get(STATUS).json()["quality_reviews"] == [
        first["review"]
    ]
    later = command(*delivery(tmp_path, rows(), observed=LATER), observed=LATER, code=5)
    assert later["new_alerts"] == 0
    assert later["review"]["freshness"]["state"] == "covered"


@pytest.mark.parametrize(
    "damage",
    [
        "digest",
        "missed",
        "wrong_id",
        "impossible",
        "feed",
        "order",
        "flag",
        "duplicate",
        "policy",
        "link",
    ],
)
def test_untrusted_observation_is_not_an_empty_log_or_a_score_failure(tmp_path, command, damage):
    from retentionops.data import canonical_hash

    review = command(*delivery(tmp_path, rows()), code=5)["review"]
    db = tmp_path / "artifacts/quality.sqlite"
    with sqlite3.connect(db) as c:
        raw = c.execute("SELECT evidence FROM quality_runs").fetchone()[0]
        obj = json.loads(raw)
        fresh = obj["freshness"]
        batch = fresh["delivery"]
        if damage == "missed":
            fresh["state"] = "overdue"
        elif damage == "wrong_id":
            batch["source_release_id"] = "other-" + "a" * 64
        elif damage == "impossible":
            obj["checks"]["signals"]["high_payment_days"] = 1
        elif damage == "feed":
            batch["feeds"][0]["gap_days"] = 1
        elif damage == "order":
            batch["feeds"].reverse()
        elif damage == "flag":
            obj["checks"]["limited_support"] = None
        elif damage == "policy":
            obj["policy_version"] = "quality-review-v2"
        encoded = json.dumps(obj)
        if damage == "duplicate":
            encoded = '{"checks":null,' + encoded[1:]
        # Re-seal to exercise semantic validation separately from accidental edits.
        key = "0" * 64 if damage == "digest" else canonical_hash(obj)
        c.execute("UPDATE quality_runs SET run_id=?, evidence=?", (key, encoded))
    if damage == "link":
        db.rename(tmp_path / "other")
        db.symlink_to(tmp_path / "other")
    client = TestClient(create_app(tmp_path))
    assert client.get(STATUS).json()["quality_reviews"] is None
    assert client.get(STATUS, params={"quality_run": review["run_id"]}).status_code == 409
    assert client.get(STATUS).json()["publication_state"] == "empty"
    command(*delivery(tmp_path, rows()), code=1)


def test_producer_correction_needs_its_own_receipt_and_survives_model_restore(publication, command):
    from retentionops.pipeline import run_event_source_pipeline
    from retentionops.recovery import restore_release
    from retentionops.source_delivery import SourceDeliveryMismatch

    root, prior = publication
    client = TestClient(create_app(root))
    queue = "/api/v1/workspace?top_pct=10&model_version=" + prior["model_version"]
    before = client.get(queue).json()["risk"]
    source = root / "original"
    events.generate_events(source, customers=150)
    original = [json.loads(line) for line in source.read_text().splitlines()]
    plan = next(r for r in original if r["kind"] == "subscription")
    original.append(dict(plan, revision=2, monthly_fee=500, available_at="2026-11-01"))
    args = delivery(root, original, through={"renewal": None})
    first = command(*args, code=4)["review"]
    assert first["findings"] == ["renewal_unreported", "high_fee_plans"]
    assert first["quarantine_ref"] == args[1]
    old_proof = args[5].rename(root / "first-proof")

    # A genuine producer revision, not a receipt minted from a damaged transfer.
    revised = [*original, dict(plan, revision=3, available_at=TARGET)]
    updated = delivery(root, revised)
    assert updated[1] != args[1]
    with pytest.raises(SourceDeliveryMismatch):
        run_event_source_pipeline(root, updated[1], source_receipt=old_proof)
    second = command(*updated)["review"]
    assert second["action"] == "checks_met" and second["quarantine_ref"] is None
    assert second["checks"]["receipt_sha256"] != first["checks"]["receipt_sha256"]
    assert client.get(queue).json()["risk"] == before
    assert client.get(STATUS, params={"quality_run": first["run_id"]}).status_code == 409

    new = run_event_source_pipeline(root, updated[1], source_receipt=updated[5])
    assert new["source"]["source_delivery"]["receipt_sha256"] == second["checks"]["receipt_sha256"]
    both = {"model_version": new["model_version"], "quality_run": second["run_id"]}
    trace = client.get(STATUS, params=both).json()["release_lineage"]
    assert trace["event_release_id"] == updated[1] and trace["transport"] == "full"
    assert trace["receipt_sha256"] == second["checks"]["receipt_sha256"]
    assert client.get(STATUS, params={**both, "quality_run": first["run_id"]}).status_code == 409
    assert client.get(queue).status_code == 409
    restore_release(root, prior["model_version"], new["model_version"])
    assert client.get(STATUS, params=both).status_code == 409
    assert client.get(queue).json()["risk"] == before
    status = client.get(STATUS, params={"quality_run": second["run_id"]}).json()
    assert status["quality_reviews"] == [second, first]
    assert status["active_release"]["model_version"] == prior["model_version"]


def test_delivery_review_does_not_change_the_optional_insight_request(
    publication, command, monkeypatch
):
    from retentionops import local_ai

    root, _ = publication
    client = TestClient(create_app(root))
    requests = []

    def capture(**kwargs):
        requests.append(kwargs)
        return {
            "observation_ids": ["publication_reconciled"],
            "next_step": "review_cohort_denominators",
        }

    def request_insight():
        monkeypatch.setattr(local_ai, "_LAST_INFERENCE_AT", 0.0)
        response = client.post(
            "/api/v1/insights", headers={"X-RetentionOps-Local-Insight": "generate"}
        )
        assert response.json()["status"] == "ready"

    monkeypatch.setattr(local_ai, "_request_model", capture)
    request_insight()
    held = command(*delivery(root, rows(), through={"renewal": None}), code=4)["review"]
    assert client.get(STATUS).json()["quality_reviews"] == [held]
    assert len(requests) == 1
    request_insight()
    assert len(requests) == 2 and requests[0] == requests[1]
    assert held["run_id"] not in json.dumps(requests)
    assert held["quarantine_ref"] not in json.dumps(requests)


def test_held_review_and_broken_log_never_replace_publication_or_change_summary(
    publication, command
):
    root, manifest = publication
    client = TestClient(create_app(root))
    before = client.get("/api/v1/workspace").json()
    path = root / "artifacts/serving.sqlite"
    fingerprint = sha256_file(path)
    args = delivery(root, rows(), through={"activity": None})
    result = command(*args, code=4)
    system = client.get(STATUS).json()
    assert system["quality_reviews"] == [result["review"]]
    assert system["active_release"]["model_version"] == manifest["model_version"]
    assert "quality_reviews" not in system["quality_summary"]
    with sqlite3.connect(root / "artifacts/quality.sqlite") as c:
        c.execute("DROP TABLE quality_runs")
    broken = client.get(STATUS).json()
    assert broken["quality_reviews"] is None and broken["publication_state"] == "ready"
    command(*args, code=1)
    assert client.get("/api/v1/workspace").json() == before
    assert client.get("/ready").json()["model_version"] == manifest["model_version"]
    assert sha256_file(path) == fingerprint
    with sqlite3.connect(path) as c:
        c.execute("DELETE FROM predictions")
    assert client.get("/ready").status_code == 503
    assert client.get(STATUS).json()["publication_state"] == "unavailable"
