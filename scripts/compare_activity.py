"""ROP-032: paired synthetic event study. Run with python -m scripts.compare_activity."""

import argparse
import hashlib
import json
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from statistics import fmean

import numpy as np
import sklearn
from threadpoolctl import threadpool_limits

from retentionops.data import DEFAULT_AS_OF, FEATURES, Snapshot, sha256_file
from retentionops.events import (
    Event,
    build_features,
    generate_events,
    read_event_jsonl,
    visible_versions,
)
from retentionops.training import evaluate, matrix, temporal_split, train_selected
from scripts.compare_ensemble import WEIGHTS, interval, make_vote

PANELS = ((650, range(41000, 41100)), (2000, range(42000, 42020)))
DEPTHS = (5, 10, 20)
REFERENCES = ("v3", "lr30")
CHALLENGER = "lr90"
POLICIES = (*REFERENCES, CHALLENGER, "vote30", "vote90")


ACTIVITY_FEATURE = "active_day_share_90d_v1"


@dataclass(frozen=True)
class ActivityWindow:
    active_days: int
    exposed_days: int
    last_available: date
    revised_inputs: int

    @property
    def share(self) -> float:
        return self.active_days / self.exposed_days


def activity_window(history: list[Event], cutoff: date) -> ActivityWindow:
    """One validated customer history. Track even corrections that remove a date."""
    known = visible_versions(history, cutoff)
    plans = [
        e for e in known if e.kind == "subscription" and e.expiry_date == cutoff and not e.deleted
    ]
    if len(plans) != 1:
        raise ValueError("Expected one known subscription at the eligible cutoff")
    start = max(plans[0].started_at, cutoff - timedelta(days=90))
    relevant_ids = {
        e.event_id
        for e in history
        if e.kind == "activity" and e.available_at <= cutoff and start <= e.occurred_at < cutoff
    }
    inputs = [e for e in known if e.event_id in relevant_ids]
    days = {e.occurred_at for e in inputs if not e.deleted and start <= e.occurred_at < cutoff}
    inputs.append(plans[0])
    return ActivityWindow(
        active_days=len(days),
        exposed_days=(cutoff - start).days,
        last_available=max(e.available_at for e in inputs),
        revised_inputs=sum(e.revision > 1 for e in inputs),
    )


def activity_share(history: list[Event], cutoff: date) -> float:
    return activity_window(history, cutoff).share


def window_design(
    rows: list[Snapshot], histories: dict[str, list[Event]]
) -> tuple[np.ndarray, list[ActivityWindow]]:
    # Do not mutate the serving feature or put a fractional value in its count field.
    windows = [activity_window(histories[row.customer_id], row.as_of_date) for row in rows]
    x, _ = matrix(rows)
    x[:, FEATURES.index("active_days_30d")] = [w.share for w in windows]
    return x, windows


def window_matrix(rows: list[Snapshot], histories: dict[str, list[Event]]) -> np.ndarray:
    return window_design(rows, histories)[0]


def measure(labels: np.ndarray, scores: dict[str, np.ndarray]) -> dict:
    """Rows are in ascending customer ID order, including when probabilities tie."""
    capacity = {p: (len(labels) * p + 99) // 100 for p in DEPTHS}
    results = {}
    queues = {}
    for name, probabilities in scores.items():
        metrics = evaluate(labels, probabilities)
        order = np.argsort(-probabilities, kind="stable")
        queues[name] = {p: set(order[:k]) for p, k in capacity.items()}
        results[name] = {
            "ap": metrics["average_precision"],
            "brier": metrics["brier"],
            "captured": {p: int(labels[order[:k]].sum()) for p, k in capacity.items()},
            "score_sha256": hashlib.sha256(probabilities.astype("<f8").tobytes()).hexdigest(),
        }
    return {
        "positives": int(labels.sum()),
        "capacity": capacity,
        "results": results,
        "displaced": {
            ref: {p: len(queues[ref][p] - queues[CHALLENGER][p]) for p in DEPTHS}
            for ref in REFERENCES
        },
    }


def compare(events: list[Event], customers: int, seed: int) -> dict:
    records, _ = build_features(events, DEFAULT_AS_OF, DEFAULT_AS_OF)
    cohorts = temporal_split(records)
    if len(records) != customers * 4 or len(cohorts["test"]) != customers:
        raise ValueError("Expected four complete generated cohorts")
    histories = defaultdict(list)
    for event in events:
        if event.kind in ("subscription", "activity"):
            histories[event.customer_id].append(event)
    if len(histories) != customers:
        raise ValueError("Unexpected customer population")
    train = cohorts["train"]
    x, y = matrix(train)
    with threadpool_limits(limits=1, user_api="openmp"):
        short = make_vote(seed).fit(x, y)
        long = make_vote(seed).fit(window_matrix(train, histories), y)
        # Only v3 chooses on August. The other four arms are frozen before September.
        _, protocol, test, selected = train_selected(records, seed)
        if test != cohorts["test"]:
            raise ValueError("Reference and challenger test cohorts disagree")
        current, labels = matrix(test)
        extended = window_matrix(test, histories)
        scores = {
            "v3": selected,
            "lr30": short.named_estimators_["lr"].predict_proba(current)[:, 1],
            "lr90": long.named_estimators_["lr"].predict_proba(extended)[:, 1],
            "vote30": short.predict_proba(current)[:, 1],
            "vote90": long.predict_proba(extended)[:, 1],
        }
    return {
        "seed": seed,
        "v3_choice": protocol["selection"]["selected_candidate"],
        **measure(labels, scores),
    }


def trial(customers: int, seed: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="retentionops-window-") as directory:
        path = Path(directory) / "events.jsonl"
        generate_events(path, customers, seed)
        return {
            "source_sha256": sha256_file(path),
            **compare(read_event_jsonl(path), customers, seed),
        }


def comparison(rows: list[dict], ref: str, *, primary: bool) -> dict:
    pairs = [(r["results"][CHALLENGER], r["results"][ref]) for r in rows]
    ap = np.array([a["ap"] - b["ap"] for a, b in pairs])
    bounds = interval(ap)
    brier = fmean(a["brier"] - b["brier"] for a, b in pairs)
    checks = {
        "ap": bounds[0] > 0 if primary else fmean(ap) >= -0.005,
        "brier": brier <= 0.001,
    }
    queues = {}
    for p in DEPTHS:
        deltas = [a["captured"][p] - b["captured"][p] for a, b in pairs]
        baseline = sum(b["captured"][p] for _, b in pairs)
        floor = 100 if primary and p == 10 else 98
        checks[f"capture_{p}"] = 100 * (baseline + sum(deltas)) >= floor * baseline
        queues[p] = {
            "gain": sum(deltas),
            "wins": sum(d > 0 for d in deltas),
            "ties": deltas.count(0),
            "losses": sum(d < 0 for d in deltas),
            "worst_delta": min(deltas),
            "worst_seed": rows[deltas.index(min(deltas))]["seed"],
            "displaced": sum(r["displaced"][ref][p] for r in rows),
        }
    return {
        "ap_delta": fmean(ap),
        "ap_interval": bounds,
        "brier_delta": brier,
        "queues": queues,
        "checks": checks,
        "passes": all(checks.values()),
    }


def summarize(
    rows: list[dict], seeds: range, *, primary: bool, arms: tuple[str, ...] = POLICIES
) -> dict:
    if len(seeds) < 2 or [r["seed"] for r in rows] != list(seeds):
        raise ValueError("Missing, duplicated or reordered study seeds")
    policies = {}
    for name in arms:
        values = [r["results"][name] for r in rows]
        policies[name] = {
            "ap": fmean(v["ap"] for v in values),
            "brier": fmean(v["brier"] for v in values),
            "captured": {p: sum(v["captured"][p] for v in values) for p in DEPTHS},
        }
    return {
        "capacity": {p: sum(r["capacity"][p] for r in rows) for p in DEPTHS},
        "positives": sum(r["positives"] for r in rows),
        "v3_choices": Counter(r["v3_choice"] for r in rows),
        "policies": policies,
        "lr90_vs": {ref: comparison(rows, ref, primary=primary) for ref in REFERENCES},
    }


def run(*, full: bool, details: bool = False) -> dict:
    panels = []
    for index, (customers, seeds) in enumerate(PANELS if full else [(153, [98])]):
        rows = [trial(customers, seed) for seed in seeds]
        panel = {"customers": customers, "seeds": list(seeds)}
        if full:
            panel["summary"] = summarize(rows, seeds, primary=index == 0)
        if not full or details:
            panel["trials"] = rows
        panels.append(panel)
    return {
        "study": "rop-032" if full else "smoke",
        "sklearn": sklearn.__version__,
        "diagnostic_weights_lr_tree": WEIGHTS,
        "panels": panels,
        "meets_review_gate": all(
            d["passes"] for p in panels for d in p["summary"]["lr90_vs"].values()
        )
        if full
        else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="Run the 120 predeclared pairs")
    parser.add_argument("--details", action="store_true", help="Include per-seed diagnostics")
    print(json.dumps(run(**vars(parser.parse_args())), indent=2, allow_nan=False))
