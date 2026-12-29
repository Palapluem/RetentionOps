"""Reconcile the hand-maintained contracts with actual synthetic releases."""

import json
from pathlib import Path

import pytest

from retentionops.data import (
    CUTOFFS,
    DEFAULT_AS_OF,
    FEATURES,
    LABEL_HORIZON_DAYS,
    Snapshot,
    ingest_snapshots,
    read_manifest,
)
from retentionops.events import generate_events, ingest_event_source, load_event_source

CONTRACTS = Path(__file__).parents[1] / "contracts"


def test_external_decisions_remain_separate_and_unestablished():
    # A reviewed change to the register must not silently pass as today's boundary.
    policy = read_manifest(CONTRACTS / "source_policy.json")
    assert policy["version"] == 3
    assert policy["public_demo_mode"] == "SYNTHETIC"
    assert policy["external_data_accessed"] is False
    assert policy["kkbox"]["status"] == "BLOCKED_PENDING_RIGHTS_REVIEW"
    for flag in (
        "terms_read_and_accepted",
        "cloud_processing_approved",
        "raw_redistribution_approved",
    ):
        assert policy["kkbox"][flag] is False
    assert policy["external_review"] == {
        "access": "BLOCKED",
        "purposes": dict.fromkeys(
            (
                "local_analysis",
                "cloud_transfer",
                "training",
                "derived_artifacts",
                "aggregate_presentation",
                "shadow_scoring",
            ),
            "NOT_ESTABLISHED",
        ),
        "owner_checks": dict.fromkeys(
            (
                "source_contract",
                "retention_and_deletion",
                "key_separation",
                "availability_and_coverage",
                "eligibility_and_renewal",
                "hand_checked_examples",
            ),
            "PENDING",
        ),
    }


def test_feature_and_source_contracts_match_both_intake_paths(csv_path, tmp_path):
    feature = json.loads((CONTRACTS / "feature_contract.json").read_text())
    policy = json.loads((CONTRACTS / "source_policy.json").read_text())
    _, snapshot = ingest_snapshots(csv_path, tmp_path, DEFAULT_AS_OF)
    source = tmp_path / "events.jsonl"
    generate_events(source, 50)
    events = ingest_event_source(source, tmp_path, "test-feed", DEFAULT_AS_OF)
    assert feature["version"] == snapshot["schema_version"]
    assert feature["grain"] == ["customer_id", "as_of_date"]
    assert feature["label_horizon_days"] == LABEL_HORIZON_DAYS
    assert feature["next_cutoff_deadlines"] == {
        str(a): str(b) for a, b in zip(CUTOFFS[:-1], CUTOFFS[1:], strict=True)
    }
    assert tuple(feature["features"]) == FEATURES
    assert set(feature["forbidden_model_inputs"]) == Snapshot.model_fields.keys() - set(FEATURES)
    assert feature["source_type"] == snapshot["source_type"] == events["source_type"] == "SYNTHETIC"
    assert set(policy["source_release_required_fields"]) == snapshot.keys()
    assert set(policy["event_release_required_fields"]) == events.keys()
    assert "external_review" not in snapshot and "external_review" not in events


@pytest.mark.parametrize("change", ["duplicate", "number-type", "boolean-type"])
def test_event_manifest_requires_unambiguous_typed_values(tmp_path, change):
    source = tmp_path / "events.jsonl"
    generate_events(source, 50)
    release = ingest_event_source(source, tmp_path, "test-feed", DEFAULT_AS_OF)
    key = release["source_release_id"]
    path = tmp_path / "data/events" / key / "manifest.json"
    if change == "duplicate":
        path.write_text('{"rows":-1,' + path.read_text()[1:])
    else:
        if change == "number-type":
            release["rows"] = float(release["rows"])
        else:
            release["quality"]["watermark_passed"] = 1
        path.write_text(json.dumps(release))
    with pytest.raises(ValueError, match="manifest"):
        load_event_source(tmp_path, key)
    with pytest.raises(ValueError, match="Corrupt immutable"):
        ingest_event_source(source, tmp_path, "test-feed", DEFAULT_AS_OF)


def test_snapshot_duplicate_manifest_key_is_not_a_valid_replay(csv_path, tmp_path):
    _, snapshot = ingest_snapshots(csv_path, tmp_path, DEFAULT_AS_OF)
    path = tmp_path / "data/raw" / snapshot["source_release_id"] / "manifest.json"
    path.write_text('{"source_type":"INVALID",' + path.read_text()[1:])
    with pytest.raises(ValueError, match="Corrupt immutable"):
        ingest_snapshots(csv_path, tmp_path, DEFAULT_AS_OF)
