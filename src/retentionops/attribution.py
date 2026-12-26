"""Integrity and read-side contract for materialized probability SHAP. No ML imports."""

import hashlib
import json
import math
from collections.abc import Iterable

from .data import FEATURES

METHOD = "interventional-probability-shap-v1"
BACKGROUND_ROWS = 8


def attribution_hash(rows: Iterable) -> str:
    digest = hashlib.sha256()
    for key, cutoff, encoded in rows:
        digest.update(json.dumps([key, cutoff, encoded], separators=(",", ":")).encode() + b"\n")
    return digest.hexdigest()


def verify_attributions(conn, manifest: dict, expected: int) -> dict[str, float] | None:
    config = manifest["identity"]["config"]
    if "explanation" not in config:
        return None  # Do not query or migrate old databases on a read.
    if (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='score_explanations'"
        ).fetchone()
        is None
    ):
        raise ValueError("Missing explanation table for this release")
    evidence = config["explanation"]
    base = evidence["base_probability"]
    if (
        evidence["method"] != METHOD
        or evidence["background_rows"] != min(BACKGROUND_ROWS, manifest["cohorts"]["train"]["rows"])
        or type(base) is not float
        or not 0 <= base <= 1
    ):
        raise ValueError("Invalid SHAP reference")
    rows = conn.execute(
        "SELECT e.customer_id,e.as_of_date,e.contributions,p.churn_probability "
        "FROM score_explanations e LEFT JOIN predictions p USING(model_version,customer_id,as_of_date) "
        "WHERE e.model_version=? ORDER BY e.customer_id,e.as_of_date",
        (manifest["model_version"],),
    )
    totals = [0.0] * len(FEATURES)
    count = 0

    def checked():
        nonlocal count
        for customer, cutoff, encoded, probability in rows:
            values = json.loads(encoded)
            if (
                probability is None
                or not isinstance(values, list)
                or len(values) != len(FEATURES)
                or any(type(v) is not float or not -1 <= v <= 1 for v in values)
                or not math.isclose(base + math.fsum(values), probability, abs_tol=1e-10, rel_tol=0)
            ):
                raise ValueError("Explanation does not reconcile with its score")
            for i, value in enumerate(values):
                totals[i] += abs(value)
            count += 1
            yield customer, cutoff, encoded

    if attribution_hash(checked()) != evidence["rows_sha256"] or count != expected:
        raise ValueError("Explanation content does not match the model identity")
    return {name: totals[i] / count for i, name in enumerate(FEATURES)}
