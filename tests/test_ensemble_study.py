"""The offline challenger must not change training, publication or the holdout boundary."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from threadpoolctl import threadpool_limits

from retentionops.data import CUTOFFS, read_snapshots
from retentionops.training import matrix, temporal_split

spec = importlib.util.spec_from_file_location(
    "study", Path(__file__).resolve().parents[1] / "scripts/compare_ensemble.py"
)
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)


def test_soft_vote_uses_training_only_and_the_declared_probability_weights(csv_path):
    cohorts = temporal_split(read_snapshots(csv_path))
    x, y = matrix(cohorts["train"])
    validation, _ = matrix(cohorts["validation"])
    with threadpool_limits(limits=1, user_api="openmp"):
        vote = study.fit_vote(cohorts["train"], 342)
        lr = vote.named_estimators_["lr"]
        tree = vote.named_estimators_["tree"]
        np.testing.assert_allclose(lr[0].mean_, x.mean(axis=0))
        assert lr[0].n_samples_seen_ == len(y)
        assert tree.n_iter_ == 80 and not tree.do_early_stopping_
        expected = (3 * lr.predict_proba(validation) + tree.predict_proba(validation)) / 4
        np.testing.assert_array_equal(vote.predict_proba(validation), expected)


def test_validation_gate_is_strict_and_holdout_blind(csv_path):
    assert study.choose(0.3, 0.3) == "lr"
    assert study.choose(0.3, 0.29) == "lr"
    assert study.choose(0.3, 0.31) == "vote"
    rows = read_snapshots(csv_path)
    flipped = [
        row.model_copy(update={"churn_30d": 1 - row.churn_30d})
        if row.as_of_date == CUTOFFS[-1]
        else row
        for row in rows
    ]
    first = study.compare_records(rows, 342)
    other = study.compare_records(flipped[::-1], 342)
    assert first["validation"] == other["validation"]
    assert first["gated_choice"] == other["gated_choice"]
    assert first["v3_choice"] == other["v3_choice"]
    for name in ("lr", "vote", "v3", "gated"):
        a, b = first["results"][name], other["results"][name]
        assert a["score_sha256"] == b["score_sha256"]
        assert a["captured"] + b["captured"] == first["capacity"]
    assert first["results"]["gated"] == first["results"][first["gated_choice"]]
    assert first["displaced"][first["gated_choice"]] == 0
    assert study.compare_records(rows[::-1], 342) == first


def test_paired_intervals_and_operating_limits_do_not_reward_ties():
    assert study.interval(np.zeros(50)) == [0.0, 0.0]
    assert study.interval(np.repeat(0.125, 12)) == [0.125, 0.125]
    assert study.interval(np.arange(12)) == study.interval(np.arange(12))
    assert study.passes(True, 0.002, 0.001, 0.001, 100, 100)
    assert not study.passes(True, 0.002, 0, 0, 100, 100)
    assert not study.passes(True, 0.002, 0.001, 0, 99, 100)
    assert study.passes(False, -0.005, -0.03, 0.001, 98, 100)
    assert not study.passes(False, -0.0051, -0.03, 0, 98, 100)
    assert not study.passes(False, 0, 0, 0.0011, 100, 100)
    assert not study.passes(False, 0, 0, 0, 97, 100)


def test_paired_summary_uses_whole_seeds_and_reports_the_worst_case():
    rows = []
    for seed, change in [(10, 0.125), (11, -0.125)]:
        reference = {"ap": 0.375, "brier": 0.1, "captured": 4}
        vote = {"ap": 0.375 + change, "brier": 0.1, "captured": 4}
        rows.append(
            {
                "seed": seed,
                "capacity": 10,
                "positives": 20,
                "results": {"v3": reference, "lr": reference, "vote": vote, "gated": vote},
                "displaced": {"lr": 2, "v3": 2, "vote": 0},
                "gated_choice": "vote",
                "v3_choice": "logistic_regression",
            }
        )
    summary = study.summarize(rows, primary=True)
    diff = summary["gated_vs"]["v3"]
    assert diff["ap_interval"] == [-0.125, 0.125]
    assert diff["ap_delta"] == 0
    assert diff["worst_ap_seed"] == 11
    assert diff["displaced"] == 4
    assert not diff["passes"]
    with pytest.raises(ValueError, match="seed"):
        study.summarize([rows[0], rows[0]], primary=True)


@pytest.mark.parametrize("tied_with_lr", [True, False])
def test_full_decision_needs_both_primary_references(monkeypatch, tied_with_lr):
    # A good comparison with v3 cannot hide an inconclusive comparison with LR.
    def trial(mode, customers, seed):
        def result(ap):
            return {"ap": ap, "brier": 0.1, "captured": 4}

        return {
            "seed": seed,
            "capacity": customers // 10,
            "positives": 20,
            "results": {
                "v3": result(0.25),
                "lr": result(0.5 if tied_with_lr else 0.375),
                "vote": result(0.5),
                "gated": result(0.5),
            },
            "displaced": {"v3": 2, "lr": 1, "vote": 0},
            "gated_choice": "vote",
            "v3_choice": "hgb_001",
        }

    monkeypatch.setattr(study, "trial", trial)
    report = study.run(full=True)
    assert report["meets_gate"] is (not tied_with_lr)
    assert all("trials" not in p for p in report["panels"])
    assert report["panels"][0]["summary"]["gated_vs"]["v3"]["passes"]
    assert report["panels"][1]["summary"]["gated_vs"]["lr"]["passes"]


def test_panels_are_disjoint_and_smoke_never_claims_a_decision(tmp_path, monkeypatch):
    seeds = [seed for _, _, panel in study.PANELS for seed in panel]
    assert len(set(seeds)) == len(seeds) == 124
    monkeypatch.setenv("RETENTIONOPS_ROOT", str(tmp_path / "untouched"))
    result = study.run(full=False)
    assert result["meets_gate"] is None
    assert {p["mode"] for p in result["panels"]} == {"events", "snapshots"}
    assert all("summary" not in p for p in result["panels"])
    assert not (tmp_path / "untouched").exists()
    assert "SYN-" not in json.dumps(result, allow_nan=False)
