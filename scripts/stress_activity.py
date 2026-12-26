"""ROP-033/034: compare two explanations for missing activity, without publishing."""

import argparse
import json
import random
import tempfile
from datetime import timedelta
from pathlib import Path
from statistics import fmean

import numpy as np
import sklearn
from threadpoolctl import threadpool_limits

from retentionops.activity import SCHEMA
from retentionops.data import CUTOFFS, DEFAULT_AS_OF, FEATURES, sha256_file
from retentionops.events import Event, build_features, generate_events, read_event_jsonl
from retentionops.training import matrix, temporal_split, train_selected
from scripts.compare_activity import (
    ACTIVITY_FEATURE,
    CHALLENGER,
    REFERENCES,
    measure,
    summarize,
)
from scripts.compare_ensemble import make_lr

SEEDS = range(51000, 51040)
SCENARIOS = ("control", "telemetry_loss", "disengagement")
MULTI = "lr_windows"
MULTI_SEEDS = range(61000, 61020)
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
    profiles = []
    records, _ = build_features(events, DEFAULT_AS_OF, DEFAULT_AS_OF, profiles=profiles)
    by_key = {(p.customer_id, p.as_of_date): p for p in profiles}
    if len(by_key) != len(records):
        raise ValueError("Expected one profile per customer and cutoff")
    return records, temporal_split(records), by_key


def design(rows, profiles, challenger):
    windows = [profiles[r.customer_id, r.as_of_date] for r in rows]
    x, _ = matrix(rows)
    index = FEATURES.index("active_days_30d")
    if challenger == CHALLENGER:
        x[:, index] = [w.share_90d for w in windows]
    elif challenger == MULTI:
        if any(w.recent_change is None for w in windows):
            raise ValueError("Multi-window study requires exposure before the last seven days")
        history = np.array(
            [
                [w.share_7d, w.share_30d, w.share_90d, w.recent_change, w.inactive_days]
                for w in windows
            ]
        )
        x = np.column_stack((history, np.delete(x, index, axis=1)))
    else:
        raise ValueError("Unknown activity challenger")
    return x, windows


def compare(events: list[Event], customers: int, seed: int, challenger=CHALLENGER) -> dict:
    affected, masked, lost = interventions(events, seed, customers // 5)
    records, original, histories = _cohorts(events)
    if len(original["test"]) != customers or len(records) != customers * 4:
        raise ValueError("Expected four complete generated cohorts")
    x, y = matrix(original["train"])
    with threadpool_limits(limits=1, user_api="openmp"):
        lr30 = make_lr(seed).fit(x, y)
        candidate = make_lr(seed).fit(design(original["train"], histories, challenger)[0], y)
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
            if any(cohorts[key] != original[key] for key in ("train", "validation")) or any(
                history[k] != value for k, value in histories.items() if k[1] < CUTOFF
            ):
                raise ValueError("Intervention changed a pre-test cohort")
            rows = cohorts["test"]
            if [r.customer_id for r in rows] != ids:
                raise ValueError("Intervention changed test membership")
            current, labels = matrix(rows)
            extended, windows = design(rows, history, challenger)
            scores = {
                "v3": v3.predict_proba(current)[:, 1],
                "lr30": lr30.predict_proba(current)[:, 1],
                challenger: candidate.predict_proba(extended)[:, 1],
            }
            if name == "control" and not np.array_equal(scores["v3"], baseline):
                raise ValueError("Frozen v3 replay mismatch")
            if name == "telemetry_loss":
                if not np.array_equal(labels, matrix(test)[1]):
                    raise ValueError("Missing telemetry changed labels")
                if sum(w.revised_inputs for w in windows) != len(masked):
                    raise ValueError("Missing deletion evidence")
            result = measure(labels, scores, challenger=challenger)
            result.update(
                seed=seed,
                v3_choice=protocol["selection"]["selected_candidate"],
                affected_positives=int(labels[group].sum()),
                latest_window_input=str(max(w.latest_available for w in windows)),
            )
            for arm, p in scores.items():
                result["results"][arm].update(
                    gap=float(p.mean() - labels.mean()),
                    affected_risk=float(p[group].mean()),
                )
            results[name] = result
    outage, drop = results["telemetry_loss"], results["disengagement"]
    if any(
        outage["results"][a]["score_sha256"] != drop["results"][a]["score_sha256"]
        for a in (*REFERENCES, challenger)
    ):
        raise ValueError("Outcome-only revisions changed frozen scores")
    for key in ("positives", "affected_positives"):
        if drop[key] - outage[key] != len(lost):
            raise ValueError("Renewal revision count mismatch")
    return {"masked_days": len(masked), "lost_renewals": len(lost), "scenarios": results}


def trial(customers: int, seed: int, challenger=CHALLENGER) -> dict:
    with tempfile.TemporaryDirectory(prefix="rop033-") as root:
        path = Path(root) / "events.jsonl"
        generate_events(path, customers, seed)
        return {
            "seed": seed,
            "source_sha256": sha256_file(path),
            **compare(read_event_jsonl(path), customers, seed, challenger),
        }


def report(trials: list[dict], challenger=CHALLENGER) -> dict:
    seeds = MULTI_SEEDS if challenger == MULTI else SEEDS
    summaries = {}
    for name in SCENARIOS:
        rows = [t["scenarios"][name] for t in trials]
        summary = summarize(
            rows,
            seeds,
            primary=name == "control",
            arms=(*REFERENCES, challenger),
            challenger=challenger,
        )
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
            d["passes"] for s in summaries.values() for d in s[f"{challenger}_vs"].values()
        ),
    }


def run(*, full: bool, details: bool = False, multi_window: bool = False) -> dict:
    challenger = MULTI if multi_window else CHALLENGER
    panel = MULTI_SEEDS if multi_window else SEEDS
    customers, seeds = (650, panel) if full else (150, [98])
    trials = [trial(customers, seed, challenger) for seed in seeds]
    output = {
        "study": ("rop-034" if multi_window else "rop-033") if full else "smoke",
        "feature": SCHEMA if multi_window else ACTIVITY_FEATURE,
        "sklearn": sklearn.__version__,
        "customers": customers,
        "affected_per_seed": customers // 5,
        "seeds": list(seeds),
        "meets_review_gate": None,
    }
    if full:
        output.update(report(trials, challenger))
    if details or not full:
        output["trials"] = trials
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--multi-window", action="store_true", help="Run the separate ROP-034 design"
    )
    parser.add_argument(
        "--full", action="store_true", help="Run all predeclared matched populations"
    )
    parser.add_argument(
        "--details", action="store_true", help="Include per-seed metrics and digests"
    )
    print(json.dumps(run(**vars(parser.parse_args())), indent=2, allow_nan=False))
