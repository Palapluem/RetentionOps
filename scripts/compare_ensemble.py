"""Compare frozen policies on generated cohorts; never train into a serving root."""

import argparse
import hashlib
import json
import tempfile
from collections import Counter
from pathlib import Path
from statistics import fmean

import numpy as np
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier, VotingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from retentionops.data import DEFAULT_AS_OF, Snapshot, generate_snapshots, ingest_snapshots
from retentionops.events import prepare_event_dataset
from retentionops.training import HISTOGRAM_GRID, evaluate, matrix, temporal_split, train_selected

# Issue #54: the first panel is primary. Smoke seeds never enter the full study.
PANELS = (
    ("events", 650, range(31000, 31050)),
    ("snapshots", 650, range(32000, 32050)),
    ("events", 2000, range(33000, 33012)),
    ("snapshots", 2000, range(34000, 34012)),
)
SMOKE = (("events", 150, [342]), ("snapshots", 100, [2]))
WEIGHTS = (3, 1)


def make_lr(seed: int):
    return make_pipeline(StandardScaler(), LogisticRegression(C=1, max_iter=500, random_state=seed))


def make_vote(seed: int) -> VotingClassifier:
    lr = make_lr(seed)
    tree = HistGradientBoostingClassifier(
        **HISTOGRAM_GRID[0], loss="log_loss", early_stopping=False, random_state=seed
    )
    return VotingClassifier([("lr", lr), ("tree", tree)], voting="soft", weights=WEIGHTS, n_jobs=1)


def fit_vote(train: list[Snapshot], seed: int) -> VotingClassifier:
    return make_vote(seed).fit(*matrix(train))


def choose(lr_ap: float, vote_ap: float) -> str:
    return "vote" if vote_ap > lr_ap else "lr"


def compare_records(records: list[Snapshot], seed: int) -> dict:
    cohorts = temporal_split(records)
    with threadpool_limits(limits=1, user_api="openmp"):
        vote = fit_vote(cohorts["train"], seed)
        models = {"lr": vote.named_estimators_["lr"], "vote": vote}
        x_val, y_val = matrix(cohorts["validation"])
        validation = {
            name: evaluate(y_val, model.predict_proba(x_val)[:, 1])["average_precision"]
            for name, model in models.items()
        }
        choice = choose(validation["lr"], validation["vote"])
        # The comparison arms are fixed. V3 performs its own independent selection.
        _, protocol, test, scores = train_selected(records, seed)
        if (
            test != cohorts["test"]
            or validation["lr"]
            != protocol["metrics"]["validation"]["logistic_regression"]["average_precision"]
        ):
            raise ValueError("The v3 reference and challenger cohorts or baseline disagree")
        x_test, labels = matrix(test)
        predictions = {name: model.predict_proba(x_test)[:, 1] for name, model in models.items()}
        predictions["v3"] = scores

    results = {}
    queues = {}
    capacity = (len(test) + 9) // 10
    for name, probabilities in predictions.items():
        metrics = evaluate(labels, probabilities)
        # temporal_split already sorts the test cohort by customer ID for stable ties.
        top = np.argsort(-probabilities, kind="stable")[:capacity]
        queues[name] = set(top)
        results[name] = {
            "ap": metrics["average_precision"],
            "brier": metrics["brier"],
            "captured": int(labels[top].sum()),
            "score_sha256": hashlib.sha256(probabilities.astype("<f8").tobytes()).hexdigest(),
        }
    results["gated"] = results[choice]
    return {
        "seed": seed,
        "capacity": capacity,
        "positives": int(labels.sum()),
        "validation": validation,
        "v3_choice": protocol["selection"]["selected_candidate"],
        "gated_choice": choice,
        "results": results,
        "displaced": {key: len(queue - queues[choice]) for key, queue in queues.items()},
    }


def trial(mode: str, customers: int, seed: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="retentionops-ensemble-") as directory:
        root = Path(directory)
        if mode == "events":
            records, source = prepare_event_dataset(root, customers, seed, DEFAULT_AS_OF)
        elif mode == "snapshots":
            path = root / "input.csv"
            generate_snapshots(path, customers, seed)
            records, source = ingest_snapshots(path, root, DEFAULT_AS_OF)
        else:
            raise ValueError("Unknown synthetic source")
        if len(records) != 4 * customers:
            raise ValueError("Expected all four observations per generated customer")
        return {"dataset_sha256": source["dataset_sha256"], **compare_records(records, seed)}


def interval(deltas: np.ndarray) -> list[float]:
    """Percentile interval for paired mean differences, resampling whole seeds, not rows."""
    rng = np.random.default_rng(31031)
    means = rng.choice(deltas, size=(10_000, len(deltas))).mean(axis=1)
    return np.quantile(means, [0.025, 0.975]).tolist()


def passes(
    primary: bool, ap_delta: float, lower: float, brier_delta: float, captures: int, reference: int
) -> bool:
    if brier_delta > 0.001:
        return False
    if primary:
        return lower > 0 and captures >= reference
    return ap_delta >= -0.005 and 100 * captures >= 98 * reference


def summarize(rows: list[dict], *, primary: bool) -> dict:
    if len(rows) < 2 or len({r["seed"] for r in rows}) != len(rows):
        raise ValueError("Need distinct paired seeds")
    totals = {}
    for name in ("v3", "lr", "vote", "gated"):
        results = [r["results"][name] for r in rows]
        totals[name] = {
            "ap": fmean(r["ap"] for r in results),
            "brier": fmean(r["brier"] for r in results),
            "captured": sum(r["captured"] for r in results),
        }
    comparisons = {}
    for ref in ("v3", "lr"):
        deltas = np.array([r["results"]["gated"]["ap"] - r["results"][ref]["ap"] for r in rows])
        bounds = interval(deltas)
        ap_delta = fmean(deltas)
        brier_delta = totals["gated"]["brier"] - totals[ref]["brier"]
        comparisons[ref] = {
            "ap_delta": ap_delta,
            "ap_interval": bounds,
            "worst_ap_seed": rows[int(deltas.argmin())]["seed"],
            "worst_ap_delta": float(deltas.min()),
            "brier_delta": brier_delta,
            "displaced": sum(r["displaced"][ref] for r in rows),
            "passes": passes(
                primary,
                ap_delta,
                bounds[0],
                brier_delta,
                totals["gated"]["captured"],
                totals[ref]["captured"],
            ),
        }
    return {
        "seeds": len(rows),
        "capacity": sum(r["capacity"] for r in rows),
        "positives": sum(r["positives"] for r in rows),
        "v3_choices": Counter(r["v3_choice"] for r in rows),
        "gated_choices": Counter(r["gated_choice"] for r in rows),
        "policies": totals,
        "gated_vs": comparisons,
    }


def run(*, full: bool, details: bool = False) -> dict:
    panels = []
    for index, (mode, customers, seeds) in enumerate(PANELS if full else SMOKE):
        rows = [trial(mode, customers, seed) for seed in seeds]
        panel = {"mode": mode, "customers": customers, "seeds": list(seeds)}
        if full:
            panel["summary"] = summarize(rows, primary=index == 0)
        if details or not full:
            panel["trials"] = rows
        panels.append(panel)
    meets_gate = None
    if full:
        meets_gate = all(
            diff["passes"] for p in panels for diff in p["summary"]["gated_vs"].values()
        )
    return {
        "study": "rop-031" if full else "smoke",
        "sklearn": sklearn.__version__,
        "weights_lr_tree": WEIGHTS,
        "histogram": HISTOGRAM_GRID[0],
        "panels": panels,
        "meets_gate": meets_gate,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="Run all four predeclared panels")
    parser.add_argument("--details", action="store_true", help="Include per-seed diagnostics")
    print(json.dumps(run(**vars(parser.parse_args())), indent=2, allow_nan=False))
