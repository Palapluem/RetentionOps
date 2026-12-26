"""Training only: exact interventional SHAP for the bounded five-input model."""

import json
import math

import numpy as np
from threadpoolctl import threadpool_limits

from .attribution import BACKGROUND_ROWS, METHOD, attribution_hash
from .data import FEATURES, Snapshot
from .training import matrix, temporal_split


def probability_shap(model, background: np.ndarray, observations: np.ndarray):
    """Average each coalition over the same training rows, not independent column draws."""
    n = len(FEATURES)
    if n != 5 or background.shape[1] != n or observations.shape[1] != n or not len(background):
        raise ValueError("Expected five approved inputs and a non-empty training reference")
    masks = (np.arange(1 << n)[:, None] & (1 << np.arange(n))) != 0
    weights = np.zeros((len(masks), n))
    for subset in range(len(masks)):
        for i in range(n):
            if not subset & (1 << i):
                weight = 1 / (n * math.comb(n - 1, subset.bit_count()))
                weights[subset, i] -= weight
                weights[subset | (1 << i), i] += weight
    contributions = np.empty_like(observations, dtype=float)
    with threadpool_limits(limits=1):
        base = float(model.predict_proba(background)[:, 1].mean())
        for start in range(0, len(observations), 128):
            x = observations[start : start + 128]
            # At most 128 x 32 x 8 synthetic rows per call. No holdout labels or IDs.
            hybrids = np.where(masks[:, None, :], x[:, None, None, :], background)
            probabilities = model.predict_proba(hybrids.reshape(-1, n))[:, 1]
            if not np.isfinite(probabilities).all() or np.any(
                (probabilities < 0) | (probabilities > 1)
            ):
                raise ValueError("Invalid probability during explanation")
            coalition = probabilities.reshape(len(x), len(masks), len(background)).mean(axis=2)
            contributions[start : start + len(x)] = coalition @ weights
    return base, contributions


def explain_scores(model, records: list[Snapshot], test: list[Snapshot], probabilities: np.ndarray):
    split = temporal_split(records)
    if test != split["test"]:
        raise ValueError("Mismatched explanation cohort")
    training, _ = matrix(split["train"])
    # Fixed positions in the canonical train order; no label-based background selection.
    positions = np.random.default_rng(31034).choice(
        len(training), min(BACKGROUND_ROWS, len(training)), replace=False
    )
    base, values = probability_shap(model, training[positions], matrix(test)[0])
    if not np.allclose(base + values.sum(axis=1), probabilities, atol=1e-10, rtol=0):
        raise ValueError("SHAP values do not sum to selected probabilities")
    rows = [
        (
            r.customer_id,
            str(r.as_of_date),
            json.dumps(v.tolist(), allow_nan=False, separators=(",", ":")),
        )
        for r, v in zip(test, values, strict=True)
    ]
    evidence = {
        "method": METHOD,
        "base_probability": base,
        "background_rows": len(positions),
        "rows_sha256": attribution_hash(rows),
    }
    return evidence, rows
