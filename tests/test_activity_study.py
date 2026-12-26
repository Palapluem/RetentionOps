"""Independent fixtures for the ROP-032 offline model comparison."""

import hashlib
import json
from collections import defaultdict
from datetime import date, timedelta

import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from retentionops.data import CUTOFFS, DEFAULT_AS_OF, FEATURES
from retentionops.events import Event, build_features, generate_events, read_event_jsonl
from retentionops.training import matrix
from scripts import compare_activity as study
from scripts.compare_ensemble import PANELS as OLD_PANELS

CUTOFF = date(2026, 6, 30)


def activity(name, day, **changes):
    return Event(
        event_id=f"SYN-{name}",
        customer_id="SYN-00001",
        kind="activity",
        occurred_at=date.fromisoformat(day),
        available_at=changes.pop("available_at", date.fromisoformat(day)),
        **changes,
    )


def plan(start):
    return Event(
        event_id="SYN-plan",
        customer_id="SYN-00001",
        kind="subscription",
        occurred_at=date(2026, 6, 25),
        available_at=CUTOFF,
        started_at=date.fromisoformat(start),
        expiry_date=CUTOFF,
        auto_renew=1,
        monthly_fee=149,
    )


def test_window_resolves_known_revisions_before_filtering_and_deduplicates_dates():
    tomorrow = CUTOFF + timedelta(days=1)
    history = [
        plan("2026-01-01"),
        activity("start", "2026-04-01"),
        activity("repeat", "2026-04-01"),
        activity("last", "2026-06-29", available_at=CUTOFF),
        activity("late", "2026-06-20", available_at=tomorrow),
        activity("today", "2026-06-30"),
        activity("moved", "2026-06-15"),
        activity("moved", "2026-03-31", revision=2, available_at=CUTOFF),
        activity("removed", "2026-06-10"),
        activity("removed", "2026-06-10", revision=2, deleted=True, available_at=CUTOFF),
        activity("last", "2026-06-29", revision=2, deleted=True, available_at=tomorrow),
    ]
    rows, _ = build_features(history, DEFAULT_AS_OF, DEFAULT_AS_OF, (CUTOFF,))
    assert study.activity_share(history[::-1], CUTOFF) == 2 / 90
    x = study.window_matrix(rows, {rows[0].customer_id: history})
    original, _ = matrix(rows)
    assert rows[0].active_days_30d == 1
    original[0, FEATURES.index("active_days_30d")] = 2 / 90
    np.testing.assert_array_equal(x, original)


def test_exposure_follows_the_known_plan_without_using_future_corrections():
    first = plan("2026-01-01")
    correction = plan("2026-06-20").model_copy(update={"revision": 2})
    history = [first, activity("before", "2026-06-19"), activity("on", "2026-06-20")]
    assert study.activity_share(history + [correction], CUTOFF) == 1 / 10
    late = correction.model_copy(update={"available_at": date(2026, 7, 1)})
    assert study.activity_share(history + [late], CUTOFF) == 2 / 90
    assert study.activity_share([first], CUTOFF) == 0
    with pytest.raises(ValueError, match="subscription"):
        study.activity_share(history[1:], CUTOFF)


def test_reversing_events_and_flipping_only_september_outcomes_cannot_change_scores(tmp_path):
    path = tmp_path / "events.jsonl"
    generate_events(path, 153, 98)
    events = read_event_jsonl(path)
    first = study.compare(events, 153, 98)
    assert study.compare(events[::-1], 153, 98) == first
    cutoff = CUTOFFS[-1]
    renewed = {e.customer_id for e in events if e.kind == "renewal" and e.expiry_date == cutoff}
    flipped = [e for e in events if not (e.kind == "renewal" and e.expiry_date == cutoff)]
    for customer in {e.customer_id for e in events} - renewed:
        flipped.append(
            Event(
                event_id=f"{customer}-flipped",
                customer_id=customer,
                kind="renewal",
                occurred_at=cutoff,
                available_at=cutoff,
                expiry_date=cutoff,
            )
        )
    second = study.compare(flipped, 153, 98)
    assert first["v3_choice"] == second["v3_choice"]
    assert first["positives"] + second["positives"] == 153
    for name in study.POLICIES:
        a, b = first["results"][name], second["results"][name]
        assert a["score_sha256"] == b["score_sha256"]
        for p, capacity in first["capacity"].items():
            assert a["captured"][p] + b["captured"][p] == capacity


def test_lr90_scores_match_independent_calendar_count_and_train_only_scaling(tmp_path):
    path = tmp_path / "generated.jsonl"
    generate_events(path, 153, 98)
    events = read_event_jsonl(path)
    # The generated source has one revision, with no reporting lag on activity.
    dates = defaultdict(set)
    starts = {}
    for event in events:
        assert event.revision == 1 and not event.deleted
        if event.kind == "activity":
            assert event.available_at == event.occurred_at
            dates[event.customer_id].add(event.occurred_at)
        if event.kind == "subscription":
            starts[event.customer_id, event.expiry_date] = event.started_at

    records, _ = build_features(events, DEFAULT_AS_OF, DEFAULT_AS_OF)
    records.sort(key=lambda row: (row.customer_id, row.as_of_date))

    def design(cutoffs):
        rows = [r for r in records if r.as_of_date in cutoffs]
        x, y = matrix(rows)
        for i, row in enumerate(rows):
            customer, end = row.customer_id, row.as_of_date
            calendar = {end - timedelta(days=d) for d in range(1, 91)}
            eligible = {day for day in calendar if day >= starts[customer, end]}
            x[i, FEATURES.index("active_days_30d")] = len(dates[customer] & eligible) / len(
                eligible
            )
        return x, y

    model = make_pipeline(StandardScaler(), LogisticRegression(C=1, max_iter=500, random_state=98))
    model.fit(*design(CUTOFFS[:2]))
    test, _ = design(CUTOFFS[-1:])
    expected = model.predict_proba(test)[:, 1]
    actual = study.compare(events, 153, 98)["results"]["lr90"]
    assert actual["score_sha256"] == hashlib.sha256(expected.astype("<f8").tobytes()).hexdigest()


def test_rounded_prefix_counts_ties_and_displacement_once():
    labels = np.array([1, 0, 1] + [0] * 17 + [1])
    fixed = np.full(21, 0.25)
    promoted = fixed.copy()
    promoted[-1] = 0.99
    row = study.measure(labels, {"v3": fixed, "lr30": promoted, "lr90": promoted})
    assert row["capacity"] == {5: 2, 10: 3, 20: 5}
    assert row["results"]["v3"]["captured"] == {5: 1, 10: 2, 20: 2}
    assert row["results"]["lr90"]["captured"] == {5: 2, 10: 2, 20: 3}
    assert row["displaced"] == {"v3": {5: 1, 10: 1, 20: 1}, "lr30": {5: 0, 10: 0, 20: 0}}


def paired(seed):
    return {
        "seed": seed,
        "capacity": {5: 100, 10: 200, 20: 400},
        "positives": 500,
        "v3_choice": "logistic_regression",
        "results": {
            name: {
                "ap": 0.5 if name == "lr90" else 0.25,
                "brier": 0.1,
                "captured": {5: 50, 10: 100, 20: 150},
            }
            for name in study.POLICIES
        },
        "displaced": {ref: {p: 10 for p in study.DEPTHS} for ref in study.REFERENCES},
    }


def test_paired_gates_protect_each_capacity_and_reject_missing_or_repeated_trials():
    rows = [paired(7), paired(8)]
    for bad in [rows[:1], rows[::-1], rows[:1] * 2]:
        with pytest.raises(ValueError, match="seeds"):
            study.summarize(bad, range(7, 9), primary=True)
    rows[0]["results"]["lr90"]["captured"][10] -= 4
    diff = study.comparison(rows, "v3", primary=True)
    assert not diff["passes"]
    assert diff["queues"][10] == {
        "gain": -4,
        "worst_delta": -4,
        "worst_seed": 7,
        "wins": 0,
        "ties": 1,
        "losses": 1,
        "displaced": 20,
    }
    assert study.comparison(rows, "v3", primary=False)["passes"]
    for p in (5, 20):
        rows[0]["results"]["lr90"]["captured"][p] -= 8
        assert not study.comparison(rows, "v3", primary=False)["checks"][f"capture_{p}"]
    rows[0]["results"]["lr90"]["brier"] = 0.11
    assert not study.comparison(rows, "lr30", primary=False)["checks"]["brier"]


def test_vote_cannot_rescue_an_inconclusive_result_against_lr(monkeypatch):
    def trial(customers, seed):
        row = paired(seed)
        row["results"]["vote90"]["ap"] = 1.0
        if customers == 650:
            row["results"]["lr30"]["ap"] = 0.5
        return row

    monkeypatch.setattr(study, "trial", trial)
    report = study.run(full=True)
    assert report["meets_review_gate"] is False
    primary, replication = report["panels"]
    assert primary["summary"]["lr90_vs"]["v3"]["passes"]
    assert not primary["summary"]["lr90_vs"]["lr30"]["checks"]["ap"]
    assert replication["summary"]["lr90_vs"]["lr30"]["passes"]


def test_fresh_panels_and_smoke_leave_the_serving_root_alone(tmp_path, monkeypatch):
    assert study.PANELS == ((650, range(41000, 41100)), (2000, range(42000, 42020)))
    seeds = [s for _, group in study.PANELS for s in group]
    assert len(seeds) == len(set(seeds)) == 120
    assert set(seeds).isdisjoint(s for _, _, group in OLD_PANELS for s in group)
    root = tmp_path / "untouched"
    monkeypatch.setenv("RETENTIONOPS_ROOT", str(root))
    result = study.run(full=False)
    assert result["meets_review_gate"] is None
    assert "SYN-" not in json.dumps(result, allow_nan=False)
    assert not root.exists()
