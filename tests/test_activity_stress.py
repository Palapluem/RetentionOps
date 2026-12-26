"""ROP-033 synthetic stress cases; none can activate a release."""

import json
from datetime import date, timedelta

import pytest

from retentionops.data import CUTOFFS, DEFAULT_AS_OF
from retentionops.events import Event, build_features, generate_events, read_event_jsonl
from scripts import compare_activity, compare_ensemble
from scripts import stress_activity as stress


def test_window_evidence_keeps_the_revision_that_moved_a_day_out_of_range():
    cutoff = date(2026, 9, 30)
    customer = "SYN-00001"
    plan = Event(
        event_id="SYN-sub",
        customer_id=customer,
        kind="subscription",
        started_at=date(2026, 6, 1),
        occurred_at=date(2026, 9, 20),
        available_at=date(2026, 9, 21),
        expiry_date=cutoff,
        monthly_fee=149,
        auto_renew=1,
    )
    original = Event(
        event_id="SYN-day",
        customer_id=customer,
        kind="activity",
        occurred_at=date(2026, 8, 10),
        available_at=date(2026, 8, 10),
    )
    moved = original.model_copy(
        update={"revision": 2, "occurred_at": date(2026, 7, 1), "available_at": cutoff}
    )
    future = original.model_copy(update={"revision": 3, "available_at": date(2026, 10, 1)})
    events = [future, plan, moved, original]
    build_features(events, DEFAULT_AS_OF, DEFAULT_AS_OF, (cutoff,))
    assert compare_activity.activity_window(events, cutoff) == compare_activity.ActivityWindow(
        0, 90, cutoff, 1
    )
    before = compare_activity.activity_window([plan, original], cutoff)
    assert before.share == 1 / 90 and before.last_available == plan.available_at


def test_mask_boundary_and_membership_do_not_depend_on_renewals_or_input_order():
    cutoff = CUTOFFS[-1]
    events = [
        Event(
            customer_id=f"SYN-{n:05d}",
            event_id=f"SYN-{n}-{days}",
            kind="activity",
            occurred_at=cutoff - timedelta(days=days),
            available_at=cutoff - timedelta(days=days),
        )
        for n in range(30)
        for days in (0, 1, 30, 31)
    ]
    group, masked, lost = stress.interventions(events, 98, 10)
    assert len(group) == 10 and len(masked) == 20 and not lost
    assert {(m.customer_id, m.occurred_at) for m in masked} == {
        (c, day) for c in group for day in (date(2026, 8, 31), date(2026, 9, 29))
    }
    assert all(m.revision == 2 and m.deleted and m.available_at == cutoff for m in masked)
    renewals = [
        Event(
            customer_id=c,
            event_id=f"{c}-renewal",
            kind="renewal",
            expiry_date=cutoff,
            occurred_at=cutoff,
            available_at=cutoff,
        )
        for c in sorted(group)
    ]
    again, hidden, removed = stress.interventions(renewals + events[::-1], 98, 10)
    assert again == group and hidden == masked[::-1]
    assert removed and all(
        e.customer_id in group and e.available_at == DEFAULT_AS_OF and e.deleted for e in removed
    )
    with pytest.raises(ValueError, match="uncorrected"):
        stress.interventions(events + masked, 98, 10)


def test_control_matches_previous_study_and_label_shock_preserves_frozen_scores(
    tmp_path, monkeypatch
):
    root = tmp_path / "never-publish"
    monkeypatch.setenv("RETENTIONOPS_ROOT", str(root))
    path = tmp_path / "events.jsonl"
    generate_events(path, 150, 98)
    events = read_event_jsonl(path)
    prior = compare_activity.compare(events, 150, 98)
    output = stress.run(full=False)
    assert output["feature"] == "active_day_share_90d_v1"
    assert not root.exists() and output["meets_review_gate"] is None
    assert "SYN-" not in json.dumps(output, allow_nan=False)
    trial = output["trials"][0]
    repeat = stress.compare(events[::-1], 150, 98)
    assert repeat["scenarios"] == trial["scenarios"]
    control, outage, shock = (trial["scenarios"][key] for key in stress.SCENARIOS)
    assert control["positives"] == outage["positives"]
    assert shock["positives"] - outage["positives"] == trial["lost_renewals"] > 0
    assert shock["affected_positives"] - outage["affected_positives"] == trial["lost_renewals"]
    assert trial["masked_days"] > 0
    for arm in ("v3", "lr30", "lr90"):
        base, a, b = (s["results"][arm] for s in (control, outage, shock))
        assert base["score_sha256"] == prior["results"][arm]["score_sha256"]
        assert a["score_sha256"] == b["score_sha256"] != base["score_sha256"]
        assert a["affected_risk"] == b["affected_risk"]
        assert a["gap"] - b["gap"] == pytest.approx(trial["lost_renewals"] / 150)


def test_full_report_requires_all_scenarios_and_both_references(monkeypatch):
    assert stress.SEEDS == range(51000, 51040)
    for *_, old in (*compare_activity.PANELS, *compare_ensemble.PANELS):
        assert set(stress.SEEDS).isdisjoint(old)

    def trial(customers, seed, challenger):
        assert challenger == "lr90"
        assert customers == 650
        scenarios = {}
        for name in stress.SCENARIOS:
            scenarios[name] = {
                "seed": seed,
                "affected_positives": 20,
                "positives": 100,
                "v3_choice": "hgb_001",
                "capacity": {5: 33, 10: 65, 20: 130},
                "results": {
                    arm: {
                        "ap": 0.35 if arm == "lr90" else 0.3,
                        "brier": 0.1,
                        "gap": 0,
                        "affected_risk": 0.15,
                        "captured": {5: 12, 10: 20, 20: 35},
                    }
                    for arm in ("v3", "lr30", "lr90")
                },
                "displaced": {ref: {5: 2, 10: 5, 20: 10} for ref in stress.REFERENCES},
            }
        return {"masked_days": 10, "lost_renewals": 0, "scenarios": scenarios}

    monkeypatch.setattr(stress, "trial", trial)
    result = stress.run(full=True, details=True)
    assert result["meets_review_gate"] is True
    rows = result["trials"]
    for row in rows:
        row["scenarios"]["disengagement"]["results"]["lr30"]["captured"][10] = 21
    blocked = stress.report(rows)
    assert blocked["meets_review_gate"] is False
    checks = blocked["scenarios"]["disengagement"]["lr90_vs"]
    assert checks["v3"]["passes"] and not checks["lr30"]["checks"]["capture_10"]
    with pytest.raises(ValueError, match="seeds"):
        stress.report(rows[:-1])
