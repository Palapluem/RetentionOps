"""Exercise the operator commands with generated day-grain synthetic batches."""

import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from retentionops import batches
from retentionops.cli import main
from retentionops.data import DEFAULT_AS_OF, LabelEmbargoError
from retentionops.events import (
    check_source_delivery,
    inspect_inputs,
    load_event_source,
    producer_receipt,
)
from retentionops.increments import IncrementReport


def activity(name="walk", day="2026-06-29", **values):
    return {
        "event_id": f"SYN-{name}",
        "customer_id": "SYN-00001",
        "kind": "activity",
        "occurred_at": day,
        "available_at": day,
        **values,
    }


def batch(path: Path, *rows: dict):
    path.write_bytes(b"".join(json.dumps(r).encode() + b"\r\n" for r in rows))
    return path


@pytest.fixture
def run(tmp_path, capsys, monkeypatch):
    def command(action, *options, code=0, source="exercise"):
        argv = ["retentionops", "increment", action, "--source-id", source]
        if action != "receipt":
            argv.extend(["--root", str(tmp_path / "demo")])
        monkeypatch.setattr(sys, "argv", [*argv, *map(str, options)])
        if code:
            with pytest.raises(SystemExit) as error:
                main()
            assert error.value.code == code
        else:
            main()
        out, err = capsys.readouterr()
        for token in ("private-sentinel", "SYN-", "Traceback", str(tmp_path)):
            assert token not in out + err
        if code:
            assert err and not out
            return err
        assert not err
        return json.loads(out)

    return command


def receipt(run, path, through="2026-06-30", previous=None):
    parent = ("--previous-receipt", previous) if previous else ("--first",)
    doc = run("receipt", "--input", path, "--complete-through", through, *parent)
    proof = path.with_suffix(".proof")
    proof.write_text(json.dumps(doc))
    return proof


def test_producer_binds_exact_bytes_and_next_interval_without_a_store(run, tmp_path):
    first = batch(tmp_path / "june", activity())
    proof = receipt(run, first)
    doc = json.loads(proof.read_text())
    assert doc["schema_version"] == "event-batch-v1"
    assert doc["source_type"] == "SYNTHETIC"
    assert doc["after"] is doc["previous_checkpoint"] is None
    assert doc["sha256"] == hashlib.sha256(first.read_bytes()).hexdigest()
    assert doc["raw_bytes"] == first.stat().st_size
    assert doc["sequence"] == doc["revisions"] == doc["new_events"] == 1
    key = doc.pop("checkpoint")
    assert key == hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()
    correction = activity(available_at="2026-07-01", revision=2, deleted=True)
    july = receipt(run, batch(tmp_path / "july", correction), "2026-07-31", proof)
    nxt = json.loads(july.read_text())
    assert (nxt["previous_checkpoint"], nxt["sequence"], nxt["after"]) == (key, 2, "2026-06-30")
    assert (nxt["revisions"], nxt["tombstones"], nxt["new_events"]) == (1, 1, 0)
    assert not (tmp_path / "demo").exists()


def apply(run, path, proof, **options):
    return run("apply", "--input", path, "--batch-receipt", proof, **options)


def test_append_out_of_order_corrections_then_proved_silence_without_a_job(run, tmp_path):
    june = batch(tmp_path / "june", activity())
    first = receipt(run, june)
    initial = apply(run, june, first)
    assert initial["status"] == "applied" and initial["appended_revisions"] == 1
    july = batch(
        tmp_path / "july",
        activity(available_at="2026-07-20", revision=3, deleted=True),
        activity("second", available_at="2026-07-31"),
        activity(available_at="2026-07-01", revision=2),
    )
    second = receipt(run, july, "2026-07-31", first)
    result = apply(run, july, second)
    assert result["checkpoint"] == json.loads(second.read_text())["checkpoint"]
    assert (result["revisions"], result["logical_events"], result["tombstones"]) == (4, 2, 1)
    assert result["appended_revisions"] == 3
    db = tmp_path / "demo/data/increments/exercise.sqlite"
    unchanged = db.read_bytes()
    assert apply(run, july, second) == dict(result, status="reused", appended_revisions=0)
    assert db.read_bytes() == unchanged
    quiet = batch(tmp_path / "quiet")
    third = receipt(run, quiet, "2026-08-31", second)
    silent = apply(run, quiet, third)
    assert silent["complete_through"] == "2026-08-31"
    assert silent["batches"] == 3 and silent["revisions"] == 4
    assert silent["checkpoint"] != result["checkpoint"] and silent["appended_revisions"] == 0
    assert not (tmp_path / "demo/artifacts").exists()
    assert not (tmp_path / "demo/data/events").exists()


@pytest.fixture
def landed(run, tmp_path):
    source = batch(tmp_path / "initial", activity())
    proof = receipt(run, source)
    report = apply(run, source, proof)
    return tmp_path / "demo/data/increments/exercise.sqlite", source, proof, report


def test_audit_pins_entire_chain_without_writing_and_rejects_altered_history(landed, run, tmp_path):
    db, _, first, initial = landed
    nxt = batch(tmp_path / "next", activity("more", available_at="2026-07-01"))
    report = apply(run, nxt, receipt(run, nxt, "2026-07-01", first))
    before = db.stat().st_mtime_ns, db.read_bytes()
    run("verify", "--checkpoint", initial["checkpoint"], code=1)
    verified = run("verify", "--checkpoint", report["checkpoint"])
    assert verified == dict(report, status="verified", appended_revisions=0)
    assert before == (db.stat().st_mtime_ns, db.read_bytes())
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE silver SET occurred_at='2026-06-20' WHERE seq=1")
    run("verify", "--checkpoint", report["checkpoint"], code=1)


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE bronze SET raw=x'00'",
        "DELETE FROM bronze",
        "DELETE FROM silver",
        "UPDATE silver SET record='{}'",
        "UPDATE silver SET revision=2",
        "UPDATE batches SET receipt='{}'",
        "DROP TABLE bronze",
        "INSERT INTO bronze VALUES (1,2,x'00')",
        "INSERT INTO bronze VALUES (99,1,x'00')",
        "UPDATE bronze SET raw=1",
        "UPDATE batches SET receipt=zeroblob(20)",
    ],
)
def test_corruption_is_not_a_successful_retry_or_verification(landed, run, damage):
    db, source, proof, report = landed
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(damage)
    before = db.read_bytes()
    apply(run, source, proof, code=1)
    run("verify", "--checkpoint", report["checkpoint"], code=1)
    assert db.read_bytes() == before


@pytest.mark.parametrize("layer", ["bronze", "silver"])
def test_full_audit_rejects_rows_between_valid_sequences(landed, run, tmp_path, layer):
    db, _, first, _ = landed
    source = batch(tmp_path / "next", activity("more", available_at="2026-07-01"))
    proof = receipt(run, source, "2026-07-01", first)
    report = apply(run, source, proof)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        if layer == "bronze":
            conn.execute("INSERT INTO bronze VALUES (1.5,1,x'00')")
        else:
            conn.execute("""INSERT INTO silver SELECT 1.5, line, 'SYN-extra', revision,
                customer_id, kind, occurred_at, available_at, deleted, record FROM silver WHERE seq=1""")
    run("verify", "--checkpoint", report["checkpoint"], code=1)
    apply(run, source, proof, code=1)


def test_do_not_resurrect_a_lost_chain_as_a_first_batch(landed, run):
    db, source, proof, _ = landed
    with closing(sqlite3.connect(db)) as conn, conn:
        for table in ("silver", "bronze", "batches"):
            conn.execute(f"DELETE FROM {table}")
    apply(run, source, proof, code=1)


def test_seal_is_full_proof_gated_deterministic_and_separate_from_publication(run, tmp_path):
    plan = activity(
        "plan",
        kind="subscription",
        expiry_date="2026-06-30",
        started_at="2026-06-01",
        monthly_fee=199,
        auto_renew=1,
    )
    original = batch(tmp_path / "original", activity(), plan)
    correct = tmp_path / "full"
    full = producer_receipt(original, "exercise", DEFAULT_AS_OF, DEFAULT_AS_OF, full_source=True)
    correct.write_text(json.dumps(full))
    altered = batch(tmp_path / "alternate", activity(), dict(plan, monthly_fee=200))
    wrong = tmp_path / "wrong"
    wrong.write_text(
        json.dumps(
            producer_receipt(altered, "exercise", DEFAULT_AS_OF, DEFAULT_AS_OF, full_source=True)
        )
    )
    source = batch(tmp_path / "received", plan, activity())
    accepted = apply(run, source, receipt(run, source, str(DEFAULT_AS_OF)))
    root = tmp_path / "demo"
    args = ("--checkpoint", accepted["checkpoint"], "--as-of", DEFAULT_AS_OF, "--source-receipt")
    assert "full producer receipt" in run("seal", *args, wrong, code=1)
    run("seal", *args, "private-sentinel", code=1)
    partial = tmp_path / "partial"
    partial.write_text(json.dumps(full["activity"]))
    run("seal", *args, partial, code=1)
    run("seal", *args, correct, "--activity-receipt", partial, code=2)
    for invalid in ["2026-10-29", "2026-11-02", "2026-11-04"]:
        run("seal", *args[:3], invalid, "--source-receipt", correct, code=1)
    run("seal", "--checkpoint", "a" * 64, *args[2:], correct, code=1)
    assert not list((root / "data/events").glob("*"))
    report = run("seal", *args, correct)
    assert report["status"] == "sealed" and report["appended_revisions"] == 0
    release = report["sealed"]["source_release_id"]
    events, manifest = load_event_source(root, release)
    assert [e.event_id for e in events] == ["SYN-plan", "SYN-walk"]
    assert manifest["sha256"] == report["sealed"]["sha256"]
    checked = check_source_delivery(root, release, DEFAULT_AS_OF, correct)
    assert checked["receipt_sha256"] == report["sealed"]["receipt_sha256"]
    assert IncrementReport.model_validate_json(json.dumps(report)).status == "sealed"
    for invalid in [
        {k: v for k, v in report.items() if k != "schema_version"},
        {k: v for k, v in accepted.items() if k != "sealed"},
        dict(report, sealed=None),
        dict(report, source_id="changed"),
        dict(report, complete_through="2026-09-30"),
        dict(report, sealed=dict(report["sealed"], sha256="b" * 64)),
        dict(report, logical_events=3),
        dict(report, appended_revisions=1),
    ]:
        with pytest.raises(ValueError):
            IncrementReport.model_validate_json(json.dumps(invalid))
    assert run("seal", *args, correct) == report
    assert not (root / "artifacts").exists()
    assert not (root / "data/features").exists()
    assert [p.name for p in (root / "data/events").iterdir()] == [release]
    stored = root / "data/events" / release / "events.jsonl"
    original_bytes = stored.read_bytes()
    stored.unlink()
    stored.symlink_to(source)
    run("seal", *args, correct, code=1)
    assert stored.is_symlink()
    stored.unlink()
    stored.write_bytes(original_bytes)
    os.link(stored, tmp_path / "alias")
    run("seal", *args, correct, code=1)
    (tmp_path / "alias").unlink()
    stored.write_bytes(b"private-sentinel")
    run("seal", *args, correct, code=1)
    assert stored.read_bytes() == b"private-sentinel"
    with closing(sqlite3.connect(root / "data/increments/exercise.sqlite")) as conn, conn:
        conn.execute("DELETE FROM silver")
    run("seal", *args, correct, code=1)


@pytest.mark.parametrize(
    "rows",
    [
        [activity(revision=3, available_at="2026-07-02")],
        [activity(revision=2, customer_id="SYN-00002", available_at="2026-07-02")],
        [activity(revision=2, kind="payment_failed", available_at="2026-07-02")],
        [
            activity(revision=2, available_at="2026-07-02"),
            activity(revision=3, available_at="2026-07-01"),
        ],
        [activity(available_at="2026-07-02")],
        [activity("other", available_at="2026-07-01")] * 2,
        [activity("other", revision=2, available_at="2026-07-01")],
    ],
)
def test_reject_bad_history_and_roll_back_the_entire_batch(landed, run, tmp_path, rows):
    db, _, previous, head = landed
    current = batch(tmp_path / "july", activity("valid", available_at="2026-07-01"), *rows)
    proof = receipt(run, current, "2026-07-31", previous)
    before = db.read_bytes()
    assert "revision" in apply(run, current, proof, code=1)
    assert db.read_bytes() == before
    assert run("verify", "--checkpoint", head["checkpoint"])["batches"] == 1
    batch(current, activity("valid", available_at="2026-07-01"))
    assert apply(run, current, receipt(run, current, "2026-07-31", previous))["revisions"] == 2


def test_transfer_damage_fork_and_stale_checks_do_not_rewind(landed, run, tmp_path):
    db, initial, first, _ = landed
    july = batch(tmp_path / "july", activity("more", available_at="2026-07-01"))
    proof = receipt(run, july, "2026-07-31", first)
    fork = batch(tmp_path / "fork", activity("else", available_at="2026-07-01"))
    other = receipt(run, fork, "2026-07-31", first)
    third = batch(tmp_path / "later", activity("late", available_at="2026-08-09"))
    skipped = receipt(run, third, "2026-08-31", proof)
    before = db.read_bytes()
    assert "checkpoint" in apply(run, third, skipped, code=1)
    apply(run, july, proof, source="different-source", code=1)
    assert "transfer" in apply(run, fork, proof, code=1)
    changed = tmp_path / "changed"
    changed.write_bytes(july.read_bytes().replace(b"\r\n", b"\n"))
    apply(run, changed, proof, code=1)
    assert db.read_bytes() == before
    apply(run, july, proof)
    before = db.read_bytes()
    assert "checkpoint" in apply(run, initial, first, code=1)
    assert "checkpoint" in apply(run, fork, other, code=1)
    assert db.read_bytes() == before
    assert apply(run, third, skipped)["batches"] == 3


@pytest.mark.parametrize(
    "flags",
    [
        ("--check", "a" * 64),
        ("--checkpoint", "private-sentinel"),
        ("--checkpoint", "b" * 64, "--checkpoint", "c" * 64),
        ("--checkpoint", "f" * 64, "--root", "private-sentinel"),
        ("--checkpoint", "a" * 64, "--source-id", "private-sentinel"),
        ("--checkpoint", "a" * 64, "--seed", "private-sentinel"),
        ("--checkpoint", "a" * 64, "--private-sentinel"),
        (),
    ],
)
def test_operator_scope_is_explicit_not_abbreviated_or_repeated(run, tmp_path, flags):
    run("verify", *flags, code=2)
    assert not (tmp_path / "demo").exists()


def test_empty_root_does_not_silently_target_the_working_directory(run, tmp_path, monkeypatch):
    original = batch(tmp_path / "first", activity())
    proof = receipt(run, original)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retentionops",
            "increment",
            "apply",
            "--source-id",
            "exercise",
            "--root",
            "",
            "--input",
            str(original),
            "--batch-receipt",
            str(proof),
        ],
    )
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2 and not (tmp_path / "data").exists()


def test_invalid_initial_batch_never_establishes_a_checkpoint(run, tmp_path):
    bad = batch(tmp_path / "first", activity(revision=2))
    apply(run, bad, receipt(run, bad), code=1)
    assert not list((tmp_path / "demo/data/increments").iterdir())
    run("verify", "--checkpoint", "b" * 64, code=1)
    valid = batch(tmp_path / "valid", activity())
    assert apply(run, valid, receipt(run, valid))["batches"] == 1


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"\xff",
        b"\n",
        b"[]",
        b"{}",
        b" " * 65536 + b"{}",
        b'{"kind":1,"k\\u0069nd":2}',
        json.dumps(activity(day="2026-07-01")).encode(),
        json.dumps(activity(source_type="OTHER")).encode(),
        json.dumps(activity(customer_id="private-sentinel")).encode(),
        json.dumps(activity(revision=True)).encode(),
    ],
)
def test_malformed_first_batch_has_no_receipt(payload, run, tmp_path):
    source = tmp_path / "in"
    source.write_bytes(payload)
    run("receipt", "--input", source, "--first", "--complete-through", "2026-06-30", code=1)
    assert not (tmp_path / "demo").exists()


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "rehashed_bool",
        "rehashed_float",
        "unknown",
        "oversize",
        "checksum",
        "garbage",
        "array",
        "missing",
        "alias",
        "hardlink",
    ],
)
def test_invalid_producer_controls_are_not_accepted(landed, run, tmp_path, change):
    db, source, proof, _ = landed
    before = db.read_bytes()
    content = proof.read_bytes()
    invalid = tmp_path / "private-sentinel"
    if change in ("rehashed_bool", "rehashed_float", "unknown"):
        doc = json.loads(content)
        doc.pop("checkpoint")
        if change == "unknown":
            doc["other"] = 1
        else:
            doc["sequence"] = True if change == "rehashed_bool" else 1.0
        doc["checkpoint"] = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()
        invalid.write_text(json.dumps(doc))
    elif change == "alias":
        invalid.symlink_to(proof)
    elif change == "hardlink":
        os.link(proof, invalid)
    elif change != "missing":
        invalid.write_bytes(
            {
                "duplicate": b'{"sourc\\u0065_id":"exercise",' + content[1:],
                "oversize": content + b" " * 4096,
                "checksum": content.replace(b"2026-06-30", b"2026-07-01"),
                "garbage": b"\xff",
                "array": b"[]",
            }[change]
        )
    apply(run, source, invalid, code=1)
    assert before == db.read_bytes()


def test_closed_days_cannot_be_reopened_and_silence_requires_a_new_day(landed, run, tmp_path):
    _, source, first, _ = landed
    for day in ["2026-06-29", "2026-06-30", "2026-07-01"]:
        run(
            "receipt",
            "--previous-receipt",
            first,
            "--input",
            source,
            "--complete-through",
            day,
            code=1,
        )
    run(
        "receipt",
        "--previous-receipt",
        first,
        "--input",
        batch(tmp_path / "silent"),
        "--complete-through",
        "2026-06-30",
        code=1,
    )
    run(
        "receipt",
        "--previous-receipt",
        first,
        "--first",
        "--input",
        source,
        "--complete-through",
        "2026-07-01",
        code=2,
    )
    for day in ["20260630", "2026-09-31", "2026-06-30T00:00:00", "private-sentinel"]:
        run("receipt", "--first", "--input", source, "--complete-through", day, code=2)


@pytest.mark.parametrize("link", ["store", "hardlink", "directory", "input"])
def test_store_and_input_aliases_are_not_used(landed, run, tmp_path, link):
    db, source, proof, report = landed
    path = {"input": source, "directory": db.parent}.get(link, db)
    moved = path.rename(tmp_path / "elsewhere")
    if link == "hardlink":
        os.link(moved, path)
    else:
        path.symlink_to(moved)
    apply(run, source, proof, code=1)
    if link != "input":
        run("verify", "--checkpoint", report["checkpoint"], code=1)


def test_batch_boundaries_do_not_change_the_export_or_excuse_a_late_label(run, tmp_path):
    plan = activity(
        "plan",
        kind="subscription",
        expiry_date="2026-06-30",
        started_at="2026-06-01",
        monthly_fee=199,
        auto_renew=1,
    )
    renewal = activity("paid", "2026-07-01", kind="renewal", expiry_date="2026-06-30")
    late = dict(renewal, revision=2, available_at="2026-08-01", deleted=True)
    original = batch(tmp_path / "producer", late, renewal, plan)
    proof = tmp_path / "full"
    proof.write_text(
        json.dumps(
            producer_receipt(original, "exercise", DEFAULT_AS_OF, DEFAULT_AS_OF, full_source=True)
        )
    )
    first = batch(tmp_path / "early", plan, renewal)
    july = receipt(run, first, "2026-07-31")
    final = batch(tmp_path / "final", late)
    end = receipt(run, final, str(DEFAULT_AS_OF), july)
    combined = receipt(run, original, str(DEFAULT_AS_OF))
    root = tmp_path / "demo"

    def seal(head):
        return run(
            "seal",
            "--checkpoint",
            head["checkpoint"],
            "--as-of",
            DEFAULT_AS_OF,
            "--source-receipt",
            proof,
        )["sealed"]

    single = apply(run, original, combined)
    expected = seal(single)
    # Simulate a second fresh root, preserving the original chain and release.
    root.rename(tmp_path / "one-batch")
    apply(run, first, july)
    multi = apply(run, final, end)
    assert multi["checkpoint"] != single["checkpoint"] and seal(multi) == expected
    release = expected["source_release_id"]
    assert check_source_delivery(root, release, DEFAULT_AS_OF, proof)["delivery"] == "matched"
    with pytest.raises(LabelEmbargoError, match="2026-07-31"):
        inspect_inputs(root, release, DEFAULT_AS_OF, source_receipt=proof)
    assert not (root / "data/features").exists() and not (root / "artifacts").exists()


def test_same_day_multiple_revisions_and_two_isolated_sources(run, tmp_path):
    rows = [
        activity(available_at="2026-06-30", revision=2, deleted=True),
        activity(available_at="2026-06-30"),
    ]
    raw = batch(tmp_path / "tied", *rows)
    raw.write_bytes(raw.read_bytes().rstrip(b"\r\n"))
    first = apply(run, raw, receipt(run, raw))
    doc = run(
        "receipt", "--input", raw, "--complete-through", "2026-06-30", "--first", source="separate"
    )
    proof = tmp_path / "separate"
    proof.write_text(json.dumps(doc))
    other = apply(run, raw, proof, source="separate")
    assert other["checkpoint"] != first["checkpoint"]
    run("verify", "--checkpoint", other["checkpoint"], code=1)
    assert run("verify", "--checkpoint", first["checkpoint"])["logical_events"] == 1
    assert run("verify", "--checkpoint", other["checkpoint"], source="separate")["tombstones"] == 1


def test_append_parses_only_the_delta_but_verify_rechecks_every_line(run, tmp_path, monkeypatch):
    raw = batch(tmp_path / "first", *(activity(str(i)) for i in range(100)))
    first = receipt(run, raw)
    apply(run, raw, first)
    delta = batch(tmp_path / "add", activity("4", revision=2, available_at="2026-07-01"))
    second = receipt(run, delta, "2026-07-01", first)
    calls = []
    parse = batches.parse_event

    def count(line, number):
        calls.append(number)
        return parse(line, number)

    monkeypatch.setattr(batches, "parse_event", count)
    result = apply(run, delta, second)
    assert calls == [1] and result["revisions"] == 101
    calls.clear()
    assert apply(run, delta, second)["status"] == "reused"
    assert calls == [1, 1]  # delivery, then persisted head
    calls.clear()
    run("verify", "--checkpoint", result["checkpoint"])
    assert len(calls) == 101


def test_precommit_interruption_leaves_no_partial_batch(landed, run, tmp_path, monkeypatch):
    db, _, first, report = landed
    source = batch(tmp_path / "new", activity("more", available_at="2026-07-01"))
    proof = receipt(run, source, "2026-07-02", first)
    before = db.read_bytes()
    parse = batches.parse_event

    def replace_input(line, number):
        source.rename(tmp_path / "old")
        source.write_text(line)
        return parse(line, number)

    with monkeypatch.context() as patch:
        patch.setattr(batches, "parse_event", replace_input)
        apply(run, source, proof, code=1)
    assert db.read_bytes() == before
    assert run("verify", "--checkpoint", report["checkpoint"])["revisions"] == 1
    assert apply(run, source, proof)["appended_revisions"] == 1


def test_reserved_output_does_not_enter_the_increment_store(tmp_path, monkeypatch, capsys):
    root = tmp_path / "demo"
    destination = root / "data/increments/new.sqlite"
    monkeypatch.setattr(
        sys,
        "argv",
        ["retentionops", "generate-events", "--root", str(root), "--output", str(destination)],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1 and "managed" in capsys.readouterr().err
    assert not destination.exists()
