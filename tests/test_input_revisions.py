"""A different view of the same historical windows must not rescore anyone."""

import json
import sqlite3
from copy import deepcopy
from datetime import date

import pytest
from fastapi.testclient import TestClient

from retentionops import events, pipeline
from retentionops.api import create_app
from retentionops.data import CUTOFFS, DEFAULT_AS_OF, FEATURES, sha256_file
from retentionops.recovery import list_releases, restore_release
from retentionops.revisions import InputRevisions

END = CUTOFFS[-1]


def event(customer, kind, key, day, known=None, **fields):
    return dict(
        customer_id=f"SYN-{customer:05d}",
        event_id=f"SYN-{key}",
        kind=kind,
        occurred_at=day,
        available_at=known or day,
        **fields,
    )


def plan(customer):
    return event(
        customer,
        "subscription",
        f"plan-{customer}",
        "2026-09-10",
        started_at="2026-07-01",
        expiry_date=str(END),
        monthly_fee=149,
        auto_renew=1,
    )


def transfer(root, rows, freeze=DEFAULT_AS_OF):
    original = root / "original.jsonl"
    original.write_text("".join(json.dumps(r) + "\n" for r in rows))
    proof = root / "receipt.json"
    proof.write_text(
        json.dumps(
            events.producer_receipt(original, "arrivals", DEFAULT_AS_OF, freeze, full_source=True)
        )
    )
    received = root / "delivery.jsonl"
    received.write_bytes(original.read_bytes())
    release = events.ingest_event_source(received, root, "arrivals", DEFAULT_AS_OF)
    return release["source_release_id"], proof


def difference(before, after, higher=0, lower=0, added=0, removed=0):
    return dict(
        at_cutoff=before,
        at_freeze=after,
        higher_rows=higher,
        lower_rows=lower,
        added=added,
        removed=removed,
    )


def balanced():
    active = event(1, "activity", "day", "2026-08-31", str(END))
    pay = event(1, "payment_failed", "pay", "2026-07-02")
    return [
        plan(1),
        active,
        pay,
        dict(pay, event_id="SYN-same-day"),
        plan(2),
        event(2, "activity", "new", "2026-09-29", "2026-10-01"),
        event(2, "activity", "duplicate", "2026-09-29", "2026-10-01"),
        event(2, "payment_failed", "add", "2026-07-02", "2026-10-01"),
        event(2, "payment_failed", "another", "2026-07-02", "2026-10-01"),
        # Returning to customer 1 after 2 forces a restart and regroup of the scan.
        dict(active, revision=2, available_at="2026-10-01", deleted=True),
        dict(pay, revision=2, occurred_at="2026-07-01", available_at="2026-10-01"),
        dict(pay, event_id="SYN-same-day", revision=2, available_at="2026-10-01", deleted=True),
    ]


def inventory(root):
    return {p: sha256_file(p) if p.is_file() else None for p in root.rglob("*")}


def test_equal_totals_cannot_hide_changes_on_the_same_two_rows(tmp_path):
    for rows in (balanced(), balanced()[::-1], sorted(balanced(), key=lambda r: r["customer_id"])):
        key, proof = transfer(tmp_path, rows)
        before = inventory(tmp_path)
        checked = events.check_source_delivery(tmp_path, key, DEFAULT_AS_OF, proof)
        assert checked["delivery"] == "matched" and "input_revisions" not in checked
        preview = events.inspect_inputs(tmp_path, key, DEFAULT_AS_OF, source_receipt=proof)
        assert preview["delivery"] == "matched" and inventory(tmp_path) == before
        revisions = preview["input_revisions"]
        assert revisions == events.inspect_inputs(tmp_path, key, DEFAULT_AS_OF)["input_revisions"]
        assert revisions["schema_version"] == "event-input-revisions-v1"
        assert revisions["freeze"] == str(DEFAULT_AS_OF)
        months = revisions["cutoffs"]
        assert [m["cutoff"] for m in months] == list(map(str, CUTOFFS))
        for month in months[:-1]:
            assert month["eligible"] == month["changed_rows"] == 0
            assert month["active_days_30d"] == month["payment_failures_90d"] == difference(0, 0)
        last = months[-1]
        assert last["eligible"] == last["changed_rows"] == 2
        assert last["active_days_30d"] == difference(1, 1, 1, 1, 1, 1)
        assert last["payment_failures_90d"] == difference(2, 2, 1, 1, 2, 2)
        assert all(
            k not in json.dumps(revisions)
            for k in ("SYN-", "customer", "label", "churn", "probability")
        )
    assert not (tmp_path / "artifacts").exists() and not (tmp_path / "data/features").exists()


def test_freeze_inclusive_but_eligibility_plan_and_exposure_are_locked(tmp_path):
    original = dict(plan(1), started_at="2026-09-10")
    rows = [
        original,
        dict(
            original, revision=2, started_at="2026-07-01", deleted=True, available_at="2026-10-01"
        ),
        dict(plan(2), available_at="2026-10-01"),
        event(2, "activity", "unknown-plan", "2026-09-20", "2026-10-02"),
        event(1, "activity", "prior", "2026-09-09", "2026-10-01"),
        event(1, "payment_failed", "early", "2026-09-09", "2026-10-01"),
        event(1, "activity", "at", str(END), "2026-10-01"),
        event(1, "activity", "backdated", "2026-09-10", "2026-10-30"),
        event(1, "activity", "backdated", "2026-09-10", "2026-10-31", revision=2, deleted=True),
        event(1, "payment_failed", "move-in", str(END)),
        event(1, "payment_failed", "move-in", "2026-09-10", "2026-10-30", revision=2),
        event(1, "payment_failed", "not-yet", "2026-09-10", "2026-11-03"),
    ]
    previews = []
    for day in (date(2026, 10, 30), date(2026, 10, 31), DEFAULT_AS_OF):
        key, proof = transfer(tmp_path, rows, day)
        previews.append(events.inspect_inputs(tmp_path, key, day, source_receipt=proof))
    assert all(x["input_drift"] == previews[0]["input_drift"] for x in previews)
    first, second, third = [x["input_revisions"]["cutoffs"][-1] for x in previews]
    assert all(x["eligible"] == x["changed_rows"] == 1 for x in (first, second, third))
    assert first["active_days_30d"] == difference(0, 1, higher=1, added=1)
    assert second["active_days_30d"] == third["active_days_30d"] == difference(0, 0)
    assert (
        first["payment_failures_90d"]
        == second["payment_failures_90d"]
        == difference(0, 1, higher=1, added=1)
    )
    assert third["payment_failures_90d"] == difference(0, 2, higher=1, added=2)


def test_corrections_can_net_to_zero_within_a_row_and_never_replace_plan_or_outcomes(tmp_path):
    initial = event(1, "activity", "first", "2026-09-01")
    changed = dict(initial, revision=2, occurred_at="2026-09-04", available_at="2026-10-01")
    payment = event(1, "payment_failed", "due", "2026-09-01")
    removed = dict(payment, revision=2, occurred_at="2026-10-01", available_at="2026-10-01")
    rows = [
        plan(1),
        initial,
        payment,
        changed,
        removed,
        event(1, "payment_failed", "replacement", "2026-09-02", "2026-10-03"),
        dict(plan(1), revision=2, monthly_fee=900, available_at="2026-10-02"),
        event(1, "renewal", "renewal", "2026-10-01", expiry_date=str(END)),
    ]
    key, receipt = transfer(tmp_path, rows)
    report = events.inspect_inputs(tmp_path, key, DEFAULT_AS_OF, source_receipt=receipt)[
        "input_revisions"
    ]
    last = report["cutoffs"][-1]
    assert last["active_days_30d"] == last["payment_failures_90d"] == difference(1, 1)
    assert last["changed_rows"] == 0
    # Moving a visible failure beyond cutoff removes it; resolve before filtering dates.
    key, receipt = transfer(tmp_path, rows[:5])
    last = events.inspect_inputs(tmp_path, key, DEFAULT_AS_OF, source_receipt=receipt)[
        "input_revisions"
    ]["cutoffs"][-1]
    assert last["payment_failures_90d"] == difference(1, 0, lower=1, removed=1)


def generated(root):
    source = root / "generated.jsonl"
    events.generate_events(source, 150)
    return [json.loads(line) for line in source.read_text().splitlines()]


def test_after_cutoff_changes_do_not_enter_fit_or_scores_and_survive_restore(tmp_path):
    rows = generated(tmp_path)
    key, proof = transfer(tmp_path, rows)
    old = pipeline.run_event_source_pipeline(tmp_path, key, source_receipt=proof)
    client = TestClient(create_app(tmp_path))
    queue = client.get("/api/v1/workspace?top_pct=10&model_version=" + old["model_version"]).json()[
        "risk"
    ]["items"]
    assert not any(c["changed_rows"] for c in old["source"]["input_revisions"]["cutoffs"])
    earlier = next(r for r in rows if r["kind"] == "activity" and r["occurred_at"] >= "2026-09-01")
    other = next(r["customer_id"] for r in rows if r["customer_id"] != earlier["customer_id"])
    rows.append(dict(earlier, revision=2, deleted=True, available_at="2026-10-01"))
    for i in range(101):
        rows.append(
            event(int(other[4:]), "payment_failed", f"later-{i}", "2026-09-01", "2026-10-02")
        )
    key, proof = transfer(tmp_path, rows)
    inspected = events.inspect_inputs(tmp_path, key, DEFAULT_AS_OF, source_receipt=proof)
    after = pipeline.run_event_source_pipeline(tmp_path, key, source_receipt=proof)
    report = after["source"]["input_revisions"]
    assert inspected["input_revisions"] == report
    assert after["source"]["input_drift"] == old["source"]["input_drift"]
    assert after["features"] == list(FEATURES)
    for key in ("publication_sha256", "dataset_sha256", "config", "evaluation_sha256"):
        assert after["identity"][key] == old["identity"][key]
    assert after["model_version"] != old["model_version"]
    first, second, third, last = report["cutoffs"]
    assert first["changed_rows"] == second["changed_rows"] == third["changed_rows"] == 0
    assert last["changed_rows"] == 2
    assert last["active_days_30d"]["removed"] == 1
    assert last["payment_failures_90d"]["added"] == 101
    assert client.get("/api/v1/workspace?model_version=" + old["model_version"]).status_code == 409
    status = client.get("/api/v1/system-status").json()
    assert status["active_release"]["input_revisions"] == report
    assert "input_revisions" not in status["quality_summary"]
    assert client.get("/api/v1/model-status").json()["input_revisions"] == report
    active = client.get(
        "/api/v1/workspace?top_pct=10&model_version=" + after["model_version"]
    ).json()
    assert active["status"]["input_revisions"] == report and active["risk"]["items"] == queue
    snapshot = pipeline.run_pipeline(tmp_path, 150)
    assert client.get("/api/v1/model-status").json()["input_revisions"] is None
    restore_release(tmp_path, after["model_version"], snapshot["model_version"])
    assert client.get("/api/v1/model-status").json()["input_revisions"] == report


@pytest.mark.parametrize(
    "change",
    [
        {"at_freeze": 4},
        {"higher_rows": True},
        {"removed": -1},
        {"lower_rows": 2},
        {"added": 0},
        {"higher_rows": 0},
        {"removed": 2, "at_freeze": 0},
        {"added": 31, "at_freeze": 31},
        {"added": 2**53, "at_freeze": 2**53},
        {"extra": 1},
    ],
)
def test_strict_directional_bounds(tmp_path, change):
    key, _ = transfer(tmp_path, balanced())
    report = events.inspect_inputs(tmp_path, key, DEFAULT_AS_OF)["input_revisions"]
    report["cutoffs"][-1]["active_days_30d"].update(change)
    with pytest.raises(ValueError):
        InputRevisions.model_validate(report)


def test_removing_every_count_at_freeze_is_within_the_exact_cutoff_capacity(tmp_path):
    rows = generated(tmp_path)
    # Even 101 distinct payments on one day can disappear from the retrospective view.
    rows.extend(event(1, "payment_failed", f"retry-{i}", "2026-09-29") for i in range(101))
    rows += [
        dict(r, revision=2, deleted=True, available_at=str(DEFAULT_AS_OF))
        for r in rows
        if r["kind"] in {"activity", "payment_failed"}
    ]
    key, proof = transfer(tmp_path, rows)
    result = pipeline.run_event_source_pipeline(tmp_path, key, source_receipt=proof)
    months = result["source"]["input_revisions"]["cutoffs"]
    assert months[-1]["payment_failures_90d"]["removed"] >= 101
    for month in months:
        for name in ("active_days_30d", "payment_failures_90d"):
            change = month[name]
            assert change["removed"] == change["at_cutoff"] > 0
            assert change["at_freeze"] == 0
    assert TestClient(create_app(tmp_path)).get("/ready").status_code == 200


@pytest.mark.parametrize(
    "feature,rows,delta",
    [
        ("active_days_30d", 1, 30),  # No September row starts at zero.
        ("active_days_30d", 3, -90),  # Only two rows have all 30 days.
        ("payment_failures_90d", 1, -9),  # No single row has nine failures.
        ("payment_failures_90d", 100, -211),  # One positive row must remain.
    ],
)
def test_activation_rejects_changes_that_cannot_fit_the_stored_rows(tmp_path, feature, rows, delta):
    key, proof = transfer(tmp_path, generated(tmp_path))
    records, source = events.prepare_features_from_release(
        tmp_path, key, DEFAULT_AS_OF, source_receipt=proof
    )
    values = sorted(getattr(r, feature) for r in records if r.as_of_date == END)
    capacity = 30 * rows - sum(values[:rows]) if delta > 0 else sum(values[-rows:])
    assert capacity < abs(delta) <= (30 * rows if delta > 0 else sum(values))
    month = source["input_revisions"]["cutoffs"][-1]
    change = month[feature]
    change["at_freeze"] += delta
    change["higher_rows" if delta > 0 else "lower_rows"] = month["changed_rows"] = rows
    change["added" if delta > 0 else "removed"] = abs(delta)
    InputRevisions.model_validate(source["input_revisions"])  # Totals alone look consistent.
    with pytest.raises(ValueError, match="Input revisions do not reconcile"):
        pipeline.fit_and_publish(tmp_path, records, source, 342, DEFAULT_AS_OF)
    assert TestClient(create_app(tmp_path)).get("/ready").status_code == 503


def test_activation_rechecks_stored_cutoff_totals_and_evidence_integrity(publication):
    root, prior = publication
    key, proof = transfer(root, generated(root))
    records, source = events.prepare_features_from_release(
        root, key, DEFAULT_AS_OF, source_receipt=proof
    )
    client = TestClient(create_app(root))
    for fault in (
        "missing",
        "freeze",
        "order",
        "union",
        "feed",
        "eligible",
        "active_days_30d",
        "payment_failures_90d",
    ):
        changed = deepcopy(source)
        report = changed["input_revisions"]
        month = report["cutoffs"][-1]
        if fault == "missing":
            del changed["input_revisions"]
        elif fault == "freeze":
            report["freeze"] = "2026-10-31"
        elif fault == "order":
            report["cutoffs"].reverse()
        elif fault == "union":
            month["changed_rows"] = 1
        elif fault == "feed":
            # Valid arithmetic, but more events than the entire checked payment feed.
            n = source["source_delivery"]["feeds"][2]["logical_events"]
            payments = month["payment_failures_90d"]
            payments.update(higher_rows=1, added=n, at_freeze=payments["at_cutoff"] + n)
            month["changed_rows"] = 1
        elif fault == "eligible":
            month["eligible"] -= 1
        else:
            month[fault]["at_cutoff"] += 1
            month[fault]["at_freeze"] += 1
        # Even a newly calculated source hash is insufficient to activate a contradiction.
        with pytest.raises(ValueError, match="[Ii]nput (revision|changes)"):
            pipeline.fit_and_publish(root, records, changed, 342, DEFAULT_AS_OF)
        assert client.get("/ready").json()["model_version"] == prior["model_version"]
    active = pipeline.run_event_source_pipeline(root, key, source_receipt=proof)["model_version"]
    with sqlite3.connect(root / "artifacts/serving.sqlite") as conn:
        assert conn.execute("SELECT count(*) FROM releases").fetchone()[0] == 2
        conn.execute(
            "UPDATE releases SET manifest=json_remove(manifest, '$.source.input_revisions') WHERE model_version=?",
            (active,),
        )
    for route in ("/ready", "/api/v1/workspace", "/api/v1/model-status", "/api/v1/risk"):
        assert client.get(route).status_code == 503
    assert client.get("/api/v1/system-status").json()["publication_state"] == "unavailable"
    assert list_releases(root)["releases"][0]["state"] == "invalid_publication"
    restore_release(root, prior["model_version"], active)
    with pytest.raises(ValueError, match="invalid_publication"):
        restore_release(root, active, prior["model_version"])
    assert client.get("/ready").json()["model_version"] == prior["model_version"]
