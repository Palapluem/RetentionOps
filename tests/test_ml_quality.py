"""Check the boundaries between accepted bytes, training rows and scored outcomes."""

import hashlib

import numpy as np
import pytest

from retentionops import data
from retentionops.training import evaluate, temporal_split, train_selected


def test_snapshot_input_replaced_after_validation_cannot_change_release(
    csv_path, tmp_path, monkeypatch
):
    original = csv_path.read_bytes()
    read = data.read_snapshots

    def replace_after_read(path, as_of):
        rows = read(path, as_of)
        csv_path.write_bytes(b"replacement,not,validated\n")
        return rows

    monkeypatch.setattr(data, "read_snapshots", replace_after_read)
    rows, manifest = data.ingest_snapshots(csv_path, tmp_path, data.DEFAULT_AS_OF)
    saved = tmp_path / "data/raw" / manifest["source_release_id"] / "snapshots.csv"
    assert saved.read_bytes() == original
    assert manifest["dataset_sha256"] == hashlib.sha256(original).hexdigest()
    assert read(saved) == rows


def test_invalid_snapshot_leaves_no_release_or_staging_directory(tmp_path):
    source = tmp_path / "invalid.csv"
    source.write_text("unexpected,columns\n")
    with pytest.raises(ValueError, match="CSV schema"):
        data.ingest_snapshots(source, tmp_path, data.DEFAULT_AS_OF)
    assert not list((tmp_path / "data/raw").glob("*"))


@pytest.mark.parametrize("labels", [[0, 0], [1, 1], [0, 2]])
def test_invalid_evaluation_targets_are_rejected(labels):
    with pytest.raises(ValueError, match="Both target classes"):
        evaluate(np.array(labels), np.array([0.3, 0.7]))


@pytest.mark.parametrize("month,label", [(6, 0), (7, 1)])
def test_one_class_month_cannot_hide_inside_training_partition(csv_path, month, label):
    rows = [
        r.model_copy(update={"churn_30d": label}) if r.as_of_date.month == month else r
        for r in data.read_snapshots(csv_path)
    ]
    with pytest.raises(ValueError, match=f"Both target classes.*2026-{month:02}"):
        temporal_split(rows)


def test_duplicate_grain_does_not_reweight_training(csv_path):
    rows = data.read_snapshots(csv_path)
    with pytest.raises(ValueError, match="Duplicate"):
        temporal_split([*rows, rows[0]])


def test_input_order_cannot_change_selection_or_top_k_ties(csv_path):
    rows = data.read_snapshots(csv_path)
    _, first, test, scores = train_selected(rows, seed=342)
    _, second, reordered, other = train_selected(rows[::-1], seed=342)
    assert test == reordered
    assert first == second
    np.testing.assert_array_equal(scores, other)


@pytest.mark.parametrize("bad", [np.nan, np.inf, -0.01, 1.01])
def test_invalid_scores_rejected_before_ranking_or_calibration(bad):
    with pytest.raises(ValueError, match="finite probabilities"):
        evaluate(np.array([0, 1]), np.array([bad, 0.5]))


@pytest.mark.parametrize("scores", [[0.5], [[0.1], [0.9]]])
def test_probability_vector_must_align_with_labels(scores):
    with pytest.raises(ValueError, match="aligned"):
        evaluate(np.array([0, 1]), np.array(scores))
