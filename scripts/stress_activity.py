"""ROP-033: compare two explanations for the same missing activity, without publishing."""

import argparse
import json
import random
import tempfile
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import fmean

import numpy as np
import sklearn
from threadpoolctl import threadpool_limits

from retentionops.data import CUTOFFS, DEFAULT_AS_OF, sha256_file
from retentionops.events import Event, build_features, generate_events, read_event_jsonl
from retentionops.training import matrix, temporal_split, train_selected
from scripts.compare_activity import (
    ACTIVITY_FEATURE,
    CHALLENGER,
    REFERENCES,
    measure,
    summarize,
    window_design,
    window_matrix,
)
from scripts.compare_ensemble import make_lr

SEEDS = range(51000, 51040)
SCENARIOS = ("control", "telemetry_loss", "disengagement")
ARMS = (*REFERENCES, CHALLENGER)
CUTOFF = CUTOFFS[-1]


def interventions(
    events: list[Event], seed: int, size: int
) -> tuple[set[str], list[Event], list[Event]]:
    """Return independent activity and label revisions for a pristine generated source."""
    customers = sorted({e.customer_id for e in events})
    affected = set(random.Random(f"sample:{seed}").sample(customers, size))
    hazard = random.Random(f"hazard:{seed}")
    at_risk = {c for c in sorted(affected) if hazard.random() < 0.35}
    masked, lost = [], []
    for e in events:
        if e.revision != 1 or e.deleted:
            raise ValueError("Expected uncorrected generated events")
        if e.customer_id not in affected:
            continue
        if e.kind == "activity" and CUTOFF - timedelta(days=30) <= e.occurred_at < CUTOFF:
            masked.append(_delete(e, CUTOFF))
        if e.kind == "renewal" and e.expiry_date == CUTOFF and e.customer_id in at_risk:
            lost.append(_delete(e, DEFAULT_AS_OF))
    return affected, masked, lost


def _delete(event, available_at):
    return Event(
        **{**event.model_dump(), "revision": 2, "available_at": available_at, "deleted": True}
    )


def _cohorts(events):
    records, _ = build_features(events, DEFAULT_AS_OF, DEFAULT_AS_OF)
    histories = defaultdict(list)
    for event in events:
        if event.kind in ("subscription", "activity"):
            histories[event.customer_id].append(event)
    return records, temporal_split(records), histories


def compare(events: list[Event], customers: int, seed: int) -> dict:
    affected, masked, lost = interventions(events, seed, customers // 5)
    records, original, histories = _cohorts(events)
    if len(histories) != customers or len(records) != customers * 4:
        raise ValueError("Expected four complete generated cohorts")
    x, y = matrix(original["train"])
    with threadpool_limits(limits=1, user_api="openmp"):
        lr30 = make_lr(seed).fit(x, y)
        lr90 = make_lr(seed).fit(window_matrix(original["train"], histories), y)
        v3, protocol, test, baseline = train_selected(records, seed)
        ids = [r.customer_id for r in test]
        group = np.array([c in affected for c in ids])
        results = {}
        changes_by_scenario = {
            "control": [],
            "telemetry_loss": masked,
            "disengagement": masked + lost,
        }
        for name, changes in changes_by_scenario.items():
            if changes:
                _, cohorts, history = _cohorts(events + changes)
            else:
                cohorts, history = original, histories
            if any(cohorts[key] != original[key] for key in ("train", "validation")):
                raise ValueError("Intervention changed a pre-test cohort")
            rows = cohorts["test"]
            if [r.customer_id for r in rows] != ids:
                raise ValueError("Intervention changed test membership")
            current, labels = matrix(rows)
            extended, windows = window_design(rows, history)
            scores = {
                "v3": v3.predict_proba(current)[:, 1],
                "lr30": lr30.predict_proba(current)[:, 1],
                "lr90": lr90.predict_proba(extended)[:, 1],
            }
            if name == "control" and not np.array_equal(scores["v3"], baseline):
                raise ValueError("Frozen v3 replay mismatch")
            if name == "telemetry_loss":
                if not np.array_equal(labels, matrix(test)[1]):
                    raise ValueError("Missing telemetry changed labels")
                if sum(w.revised_inputs for w in windows) != len(masked):
                    raise ValueError("Missing deletion evidence")
            result = measure(labels, scores)
            result.update(
                seed=seed,
                v3_choice=protocol["selection"]["selected_candidate"],
                affected_positives=int(labels[group].sum()),
                latest_window_input=str(max(w.last_available for w in windows)),
            )
            for arm, p in scores.items():
                result["results"][arm].update(
                    gap=float(p.mean() - labels.mean()),
                    affected_risk=float(p[group].mean()),
                )
            results[name] = result
    outage, drop = results["telemetry_loss"], results["disengagement"]
    if any(
        outage["results"][a]["score_sha256"] != drop["results"][a]["score_sha256"] for a in ARMS
    ):
        raise ValueError("Outcome-only revisions changed frozen scores")
    for key in ("positives", "affected_positives"):
        if drop[key] - outage[key] != len(lost):
            raise ValueError("Renewal revision count mismatch")
    return {"masked_days": len(masked), "lost_renewals": len(lost), "scenarios": results}


def trial(customers: int, seed: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="rop033-") as root:
        path = Path(root) / "events.jsonl"
        generate_events(path, customers, seed)
        return {
            "seed": seed,
            "source_sha256": sha256_file(path),
            **compare(read_event_jsonl(path), customers, seed),
        }


def report(trials: list[dict]) -> dict:
    summaries = {}
    for name in SCENARIOS:
        rows = [t["scenarios"][name] for t in trials]
        summary = summarize(rows, SEEDS, primary=name == "control", arms=ARMS)
        summary["affected_positives"] = sum(r["affected_positives"] for r in rows)
        for arm, policy in summary["policies"].items():
            for metric in ("gap", "affected_risk"):
                policy[metric] = fmean(r["results"][arm][metric] for r in rows)
        summaries[name] = summary
    return {
        "scenarios": summaries,
        "masked_days": sum(t["masked_days"] for t in trials),
        "lost_renewals": sum(t["lost_renewals"] for t in trials),
        "meets_review_gate": all(
            d["passes"] for s in summaries.values() for d in s["lr90_vs"].values()
        ),
    }


def run(*, full: bool, details: bool = False) -> dict:
    customers, seeds = (650, SEEDS) if full else (150, [98])
    trials = [trial(customers, seed) for seed in seeds]
    output = {
        "study": "rop-033" if full else "smoke",
        "feature": ACTIVITY_FEATURE,
        "sklearn": sklearn.__version__,
        "customers": customers,
        "affected_per_seed": customers // 5,
        "seeds": list(seeds),
        "meets_review_gate": None,
    }
    if full:
        output.update(report(trials))
    if details or not full:
        output["trials"] = trials
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="Run all 40 matched populations")
    parser.add_argument(
        "--details", action="store_true", help="Include per-seed metrics and digests"
    )
    print(json.dumps(run(**vars(parser.parse_args())), indent=2, allow_nan=False))
