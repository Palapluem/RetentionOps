"""A declared watermark, feed heartbeat and receipt answer different questions."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

from retentionops import cli, events
from retentionops.data import sha256_file

FEEDS = ("subscription", "activity", "payment_failed", "renewal", "cancellation")
DAY = "2026-11-03"
DUE = "2026-11-04"
LATER = "2026-11-05"


def check(
    monkeypatch, capsys, root, *args, observed=DUE, code=0, expected=DAY, due=DUE, source="example"
):
    command = [
        "check-freshness",
        "--root",
        root,
        "--source-id",
        source,
        "--expected-through",
        expected,
        "--due-on",
        due,
        "--observed-on",
        observed,
        *args,
    ]
    monkeypatch.setattr(sys, "argv", ["retentionops", *map(str, command)])
    if code:
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == code
    else:
        cli.main()
    out, err = capsys.readouterr()
    assert "SYN-" not in out + err and "private-sentinel" not in out + err
    if code in (1, 2):
        assert not out and err
        return err
    assert not err
    return json.loads(out)


def inputs(root, observed=DUE, received=DAY, coverage=DAY):
    # No plan, no labels. A late correction advances activity's clock. Interleaving
    # must not double count the first block. Same-day payment attempts are distinct.
    activity = dict(
        event_id="SYN-a",
        customer_id="SYN-00001",
        kind="activity",
        occurred_at="2026-10-26",
        available_at="2026-10-27",
    )
    payment = dict(activity, customer_id="SYN-00002", kind="payment_failed", event_id="SYN-b")
    rows = [
        activity,
        payment,
        dict(payment, event_id="SYN-c"),
        dict(activity, revision=2, deleted=True, available_at=DAY),
    ]
    path = root / "original"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    release = events.ingest_event_source(path, root, "example", date.fromisoformat(coverage))
    key = release["source_release_id"]
    controls = dict(
        schema_version="synthetic-feed-status-v1",
        source_release_id=key,
        received_on=received,
        observed_on=observed,
        through=dict.fromkeys(FEEDS, DAY),
    )
    file = root / "private-sentinel"
    file.write_text(json.dumps(controls))
    return ["--source-release", key, "--feed-status", file], controls


def inventory(root):
    return {p: sha256_file(p) if p.is_file() else None for p in root.rglob("*")}


@pytest.mark.parametrize(
    "day,state,code", [(DAY, "pending", 3), (DUE, "overdue", 4), (LATER, "overdue", 4)]
)
def test_explicit_absence_is_not_a_success_or_a_job(
    tmp_path, monkeypatch, capsys, day, state, code
):
    root = tmp_path / "nonexistent"
    result = check(monkeypatch, capsys, root, "--no-delivery", observed=day, code=code)
    assert result["state"] == state and result["delivery"] is None
    assert result["expected_through"] == DAY and result["observed_on"] == day
    assert result["source_id"] == "example" and result["due_on"] == DUE
    assert result["schema_version"] == "source-freshness-v1"
    assert result["source_type"] == "SYNTHETIC" and not root.exists()


def test_recent_correction_does_not_clear_lag_and_a_quiet_feed_can_be_covered(
    tmp_path, monkeypatch, capsys
):
    args, data = inputs(tmp_path)
    data["through"].update(activity="2026-11-01", renewal=None)
    args[-1].write_text(json.dumps(data))
    before = inventory(tmp_path)
    report = check(monkeypatch, capsys, tmp_path, *args, code=4)
    assert report["state"] == "overdue"
    batch = report["delivery"]
    assert batch["source_release_id"] == args[1] and batch["export_gap_days"] == 0
    assert batch["received_late_days"] == 0
    assert [r["feed"] for r in batch["feeds"]] == list(FEEDS)
    _, activity, payments, renewal, cancellation = batch["feeds"]
    assert activity == dict(
        feed="activity",
        revisions=2,
        last_occurred_at="2026-10-26",
        last_available_at=DAY,
        through="2026-11-01",
        gap_days=2,
        state="behind",
    )
    assert payments["revisions"] == 2 and payments["last_available_at"] == "2026-10-27"
    assert renewal["through"] is renewal["gap_days"] is None and renewal["state"] == "unreported"
    assert cancellation["revisions"] == 0 and cancellation["last_available_at"] is None
    assert cancellation["last_occurred_at"] is None
    assert cancellation["gap_days"] == 0 and cancellation["state"] == "covered"
    assert inventory(tmp_path) == before and not (tmp_path / "artifacts").exists()


@pytest.mark.parametrize(
    "observed,received,expected,due,state,code",
    [
        (DAY, DAY, DAY, DUE, "covered", 0),
        (DUE, DUE, DAY, DUE, "covered", 0),
        (LATER, DUE, DAY, DUE, "covered", 0),
        (LATER, LATER, DAY, DUE, "late", 4),
        (DUE, DUE, DUE, LATER, "pending", 3),
        (LATER, DUE, DUE, LATER, "overdue", 4),
    ],
)
def test_export_gap_and_declared_receipt_time_are_independent(
    tmp_path, monkeypatch, capsys, observed, received, expected, due, state, code
):
    args, data = inputs(tmp_path, observed, received)
    data["through"] = dict.fromkeys(FEEDS, expected)
    args[-1].write_text(json.dumps(data))
    result = check(
        monkeypatch,
        capsys,
        tmp_path,
        *args,
        observed=observed,
        expected=expected,
        due=due,
        code=code,
    )
    assert result["state"] == state
    delivery = result["delivery"]
    assert delivery["received_on"] == received and delivery["complete_through"] == DAY
    assert delivery["received_late_days"] == int(received > due)
    assert delivery["export_gap_days"] == int(expected == DUE)
    assert all(r["state"] == "covered" for r in delivery["feeds"])


@pytest.mark.parametrize(
    "issue",
    [
        "scope",
        "observation",
        "early-receipt",
        "future-receipt",
        "future-feed",
        "missing",
        "unknown",
        "numeric",
        "datetime",
        "extra",
        "schema",
        "duplicate",
        "nested-duplicate",
        "invalid-utf8",
        "missing-release",
        "oversize",
        "missing-file",
        "source",
        "manifest",
        "bytes",
        "bad-id",
        "symlink",
    ],
)
def test_invalid_evidence_never_becomes_a_valid_observation(tmp_path, monkeypatch, capsys, issue):
    args, data = inputs(tmp_path)
    path = args[-1]
    release = tmp_path / "data/events" / args[1]
    if issue == "scope":
        data["source_release_id"] = "example-" + "f" * 64
    if issue == "observation":
        data["observed_on"] = LATER
    if issue == "early-receipt":
        data["received_on"] = "2026-11-02"
    if issue == "future-receipt":
        data["received_on"] = LATER
    if issue == "future-feed":
        data["through"]["activity"] = DUE
    if issue == "missing":
        del data["through"]["payment_failed"]
    if issue == "unknown":
        data["through"]["custom"] = DAY
    if issue == "numeric":
        data["through"]["payment_failed"] = 1793740800
    if issue == "datetime":
        data["through"]["subscription"] = DAY + "T00:00:00"
    if issue == "extra":
        data["subscriber"] = "private-sentinel"
    if issue == "schema":
        data["schema_version"] = "unknown"
    if issue == "missing-release":
        args[1] = data["source_release_id"] = "example-" + "0" * 64
    if issue == "bad-id":
        args[1] = data["source_release_id"] = "../private-sentinel"
    if issue == "manifest":
        manifest = release / "manifest.json"
        payload = json.loads(manifest.read_text())
        payload["quality"]["logical_events"] += 1
        manifest.write_text(json.dumps(payload))
    if issue == "bytes":
        (release / "events.jsonl").write_bytes(b"private-sentinel")
    path.write_text(json.dumps(data))
    if issue == "oversize":
        path.write_bytes(path.read_bytes().ljust(4097))
    if issue == "duplicate":
        path.write_text('{"received_on":"2026-11-03",' + path.read_text()[1:])
    if issue == "nested-duplicate":
        path.write_text(
            path.read_text().replace('"activity":', r'"activit\u0079":null,"activity":')
        )
    if issue == "invalid-utf8":
        path.write_bytes(b"\xffprivate-sentinel")
    if issue == "missing-file":
        path.unlink()
    if issue == "symlink":
        target = path.rename(tmp_path / "other")
        path.symlink_to(target)
    before = inventory(tmp_path)
    source = "different" if issue == "source" else "example"
    check(monkeypatch, capsys, tmp_path, *args, source=source, code=1)
    assert inventory(tmp_path) == before


@pytest.mark.parametrize(
    "flags",
    [
        (),
        ("--source-release", "example"),
        ("--feed-status", "controls"),
        ("--no-delivery", "--source-release", "example"),
        ("--no-delivery", "--feed-status", "controls"),
        ("--no-delivery", "--as-of", DAY),
        ("--no-delivery", "--complete-through", DAY),
        ("--no-delivery", "--source-receipt", "proof"),
        ("--no-delivery", "--activity-receipt", "proof"),
        ("--no-delivery", "--no-delivery"),
        ("--no-delivery", "--due-on", LATER),
        ("--no-delivery", "--observed-on", DAY),
        ("--no-delivery", "--source-id", "other"),
        ("--no-delivery", "--expected-through", DUE),
        ("--no-delivery", "--root", "other"),
        ("--source-release", "old", "--source-release", "new", "--feed-status", "file"),
        ("--source-release", "release", "--feed-status", "a", "--feed-status", "b"),
    ],
)
def test_unambiguous_invocation(tmp_path, monkeypatch, capsys, flags):
    check(monkeypatch, capsys, tmp_path, *flags, code=2)
    assert not any(tmp_path.iterdir())


def test_require_explicit_schedule_and_reject_flags_on_training(tmp_path, monkeypatch, capsys):
    for command in (
        ["check-freshness", "--no-delivery"],
        ["events", "--observed-on", DAY],
        ["run-events", "--source-release", "test", "--no-delivery"],
    ):
        monkeypatch.setattr(sys, "argv", ["retentionops", *command, "--root", str(tmp_path)])
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == 2
        assert not capsys.readouterr().out
    check(
        monkeypatch,
        capsys,
        tmp_path,
        "--no-delivery",
        expected=LATER,
        due=DAY,
        observed=LATER,
        code=1,
    )
    check(monkeypatch, capsys, tmp_path, "--no-delivery", expected=DUE, observed=DAY, code=1)
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize("watermark,state", [(None, "unreported"), ("2026-11-02", "behind")])
def test_one_missing_control_is_enough_to_withhold_coverage(
    tmp_path, monkeypatch, capsys, watermark, state
):
    args, data = inputs(tmp_path)
    data["through"]["cancellation"] = watermark
    args[-1].write_bytes(json.dumps(data).encode().ljust(4096))
    report = check(monkeypatch, capsys, tmp_path, *args, code=4)
    assert report["state"] == "overdue"
    assert report["delivery"]["feeds"][-1]["state"] == state
    assert check(monkeypatch, capsys, tmp_path, *args, due=LATER, code=3)["state"] == "pending"


def test_same_date_cannot_bind_different_release_of_the_same_source(tmp_path, monkeypatch, capsys):
    args, _ = inputs(tmp_path)
    source = tmp_path / "original"
    source.write_bytes(source.read_bytes().replace(b"\n", b"\r\n"))
    second = events.ingest_event_source(source, tmp_path, "example", date.fromisoformat(DAY))
    assert args[1] != second["source_release_id"]
    args[1] = second["source_release_id"]
    check(monkeypatch, capsys, tmp_path, *args, code=1)


@pytest.mark.parametrize("value", ["private-sentinel", "20261103", "2026-W45-2", "2026-11-31"])
def test_bad_schedule_dates_are_rejected_without_echo(tmp_path, monkeypatch, capsys, value):
    check(monkeypatch, capsys, tmp_path, "--no-delivery", expected=value, code=2)


def test_no_delivery_does_not_resolve_the_storage_root(tmp_path, monkeypatch, capsys):
    root = tmp_path / "private-sentinel"
    root.symlink_to(root)
    assert check(monkeypatch, capsys, root, "--no-delivery", code=4)["delivery"] is None


def test_failed_release_path_resolution_is_a_redacted_failure(tmp_path, monkeypatch, capsys):
    args, _ = inputs(tmp_path)
    root = tmp_path / "private-sentinel-loop"
    root.symlink_to(root)
    error = check(monkeypatch, capsys, root, *args, code=1)
    assert "Cannot verify" in error


def test_schemas_come_from_runtime():
    from retentionops.freshness import FeedStatus, FreshnessReport

    contracts = Path(__file__).parents[1] / "contracts"
    for name, model in (("feed_status", FeedStatus), ("source_freshness", FreshnessReport)):
        assert (
            json.loads((contracts / f"{name}.schema.json").read_text()) == model.model_json_schema()
        )
