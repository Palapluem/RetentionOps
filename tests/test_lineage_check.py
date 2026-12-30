"""Exercise the explicit operator check, never the training or the restore path."""

import hashlib
import json
import os
import sqlite3
import sys

import polars as pl
import pytest
from fastapi.testclient import TestClient

from retentionops import cli, events, pipeline
from retentionops.api import create_app
from retentionops.data import DEFAULT_AS_OF
from retentionops.recovery import restore_release


@pytest.fixture
def command(monkeypatch, capsys, tmp_path):
    def invoke(*args, code=0):
        argv = ["retentionops", "check-lineage", "--root", str(tmp_path), *map(str, args)]
        monkeypatch.setattr(sys, "argv", argv)
        if code:
            with pytest.raises(SystemExit) as exc:
                cli.main()
            assert exc.value.code == code
        else:
            cli.main()
        out, err = capsys.readouterr()
        assert not any(
            v in out + err
            for v in (str(tmp_path), "private-sentinel", "SYN-", "joblib", "Traceback")
        )
        if code:
            assert not out and err
            return err
        assert not err
        return json.loads(out)

    return invoke


def inventory(root):
    return {
        p.relative_to(root): (
            p.stat().st_mtime_ns,
            hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None,
        )
        for p in root.rglob("*")
    }


@pytest.fixture
def intake(tmp_path):
    original = tmp_path / "private-sentinel"
    events.generate_events(original, 150)
    for name, opts in [("v1", {}), ("v2", {"by_cutoff": True}), ("full", {"full_source": True})]:
        proof = events.producer_receipt(original, "trace", DEFAULT_AS_OF, DEFAULT_AS_OF, **opts)
        (tmp_path / name).write_text(json.dumps(proof))
    copied = tmp_path / "copy"
    copied.write_bytes(original.read_bytes().replace(b"\n", b"\r\n"))
    return events.ingest_event_source(copied, tmp_path, "trace", DEFAULT_AS_OF)["source_release_id"]


def test_only_the_published_proof_scope_can_be_replayed(tmp_path, command, intake):
    client = TestClient(create_app(tmp_path))
    scopes = {
        "none": [],
        "full": ["--source-receipt", tmp_path / "full"],
        "v1": ["--activity-receipt", tmp_path / "v1"],
        "v2": ["--activity-receipt", tmp_path / "v2"],
    }
    versions = set()
    for name, args in scopes.items():
        files = {args[0][2:].replace("-", "_"): args[1]} if args else {}
        model = pipeline.run_event_source_pipeline(tmp_path, intake, **files)
        version = model["model_version"]
        versions.add(version)
        pin = ["--model-version", version]
        trace = client.get("/api/v1/system-status", params={"model_version": version}).json()[
            "release_lineage"
        ]
        assert trace["transport"] == {"full": "full", "none": "not_checked"}.get(
            name, "activity_only"
        )
        before = inventory(tmp_path)
        assert command(*pin, *args) == {
            "schema_version": "local-lineage-check-v1",
            "artifacts": "matched",
            "lineage": trace,
        }
        for other, wrong in scopes.items():
            if other != name:
                assert "receipt" in command(*pin, *wrong, code=1)
        assert inventory(tmp_path) == before
    assert len(versions) == 4
    assert "receipt" in command(*pin, "--activity-receipt", tmp_path / "private-sentinel", code=1)


def test_requires_exact_active_pin_and_rejects_unrelated_or_repeated_options(publication, command):
    root, prior = publication
    old = prior["model_version"]
    pin = ["--model-version", old]
    before = inventory(root)
    for invalid in (
        [],
        ["--model-version", "private-sentinel"],
        pin * 2,
        [*pin, "--root", root],
        [*pin, "--as-of", "2026-11-03"],
        [*pin, "--customers", 0],
        [*pin, "--input", "private-sentinel"],
        [*pin, "--no-delivery"],
        [*pin, "--source-release", "private-sentinel"],
        [*pin, "--expected-active", old],
        [*pin, "--by-cutoff"],
        [*pin, "--source-receipt", "a", "--activity-receipt", "b"],
        [*pin, *(["--activity-receipt", "a"] * 2)],
        [*pin, *(["--source-receipt", "a"] * 2)],
    ):
        command(*invalid, code=2)
    assert "event" in command(*pin, code=1)
    assert inventory(root) == before
    version = pipeline.run_event_pipeline(root, customers=150)["model_version"]
    assert "active" in command(*pin, code=1)
    restore_release(root, old, version)
    assert "active" in command("--model-version", version, code=1)


def test_file_damage_does_not_revoke_independent_score_verification(tmp_path, command):
    model = pipeline.run_event_pipeline(tmp_path, customers=150)
    v = model["model_version"]
    pin = ["--model-version", v]
    client = TestClient(create_app(tmp_path))
    summary = client.get("/api/v1/system-status").json()["release_lineage"]
    source = model["source"]
    data = tmp_path / "data"
    event = data / "events" / source["events"]["source_release_id"]
    raw = data / "raw" / source["source_release_id"]
    feature = data / "features" / source["feature_release_id"]
    release = tmp_path / "artifacts/models" / v
    for folder, names in (
        (event, ["events.jsonl"]),
        (raw, ["snapshots.csv"]),
        (feature, ["features.parquet", "activity.parquet"]),
        (release, ["model.joblib"]),
    ):
        for name in [*names, "manifest.json"]:
            file = folder / name
            original = file.read_bytes()
            file.unlink()
            command(*pin, code=1)
            file.write_bytes(b"private-sentinel")
            command(*pin, code=1)
            file.write_bytes(original)
            if name == "manifest.json":
                file.write_bytes(b'{"rows":0,' + original[1:])
                command(*pin, code=1)
                file.write_bytes(original)
            spare = tmp_path / "private-sentinel"
            file.rename(spare)
            file.symlink_to(spare)
            command(*pin, code=1)
            file.unlink()
            os.link(spare, file)
            command(*pin, code=1)
            file.unlink()
            spare.rename(file)
        other = folder.with_name("private-sentinel")
        folder.rename(other)
        folder.symlink_to(other, target_is_directory=True)
        command(*pin, code=1)
        folder.unlink()
        other.rename(folder)
    (feature / "activity.parquet").unlink()
    before = inventory(tmp_path)
    assert "activity" in command(*pin, code=1)
    assert client.get("/ready").json()["model_version"] == v
    assert client.get("/api/v1/system-status").json()["release_lineage"] == summary
    assert inventory(tmp_path) == before


@pytest.mark.parametrize("target", ["activity.parquet", "features.parquet"])
def test_even_hashed_parquet_must_match_the_actual_replay(tmp_path, command, monkeypatch, target):
    write = pl.DataFrame.write_parquet

    def wrong(self, path, *args, **kwargs):
        if path.name == target:
            self = self.reverse()
        return write(self, path, *args, **kwargs)

    monkeypatch.setattr(pl.DataFrame, "write_parquet", wrong)
    model = pipeline.run_event_pipeline(tmp_path, customers=150)
    assert "parquet" in command("--model-version", model["model_version"], code=1)


def test_persisted_rows_must_agree_even_with_a_valid_publication_digest(tmp_path, command):
    records, source = events.prepare_event_dataset(tmp_path, 150, 342, DEFAULT_AS_OF)
    records[0].tenure_months += 1
    m = pipeline.fit_and_publish(tmp_path, records, source, 342, DEFAULT_AS_OF)
    assert TestClient(create_app(tmp_path)).get("/ready").status_code == 200
    assert "feature rows" in command("--model-version", m["model_version"], code=1)
    with sqlite3.connect(tmp_path / "artifacts/serving.sqlite") as db:
        db.execute("DELETE FROM predictions WHERE rowid=1")
    assert "publication" in command("--model-version", m["model_version"], code=1)
    assert TestClient(create_app(tmp_path)).get("/ready").status_code == 503


@pytest.mark.parametrize("change", ["restore", "swap", "damaged_scores"])
def test_recheck_after_long_replay(publication, command, monkeypatch, change):
    root, prior = publication
    model = pipeline.run_event_pipeline(root, customers=150)
    current = model["model_version"]
    replay = events.review_inputs

    def interleaved(*args, **kwargs):
        result = replay(*args, **kwargs)
        if change == "restore":
            restore_release(root, prior["model_version"], current)
        elif change == "swap":
            f = root / "data/events" / result[0].manifest["source_release_id"] / "events.jsonl"
            f.rename(f.with_suffix(".prior"))
            f.write_bytes(b"private-sentinel")
        else:
            with sqlite3.connect(root / "artifacts/serving.sqlite") as db:
                db.execute("DELETE FROM predictions WHERE model_version=?", (current,))
        return result

    monkeypatch.setattr(events, "review_inputs", interleaved)
    error = command("--model-version", current, code=1)
    assert ("stable inputs" if change == "swap" else "active publication recheck") in error


@pytest.mark.parametrize(
    "bad",
    [
        ("--private-sentinel",),
        ("--complete-through", "private-sentinel"),
        ("--seed", "private-sentinel"),
        ("--model-v", "synthetic-hgb-" + "1" * 64),
    ],
)
def test_operator_usage_does_not_echo_values_or_accept_ambiguous_options(command, bad):
    command(*bad, code=2)


def test_missing_root_is_not_created(tmp_path, command):
    command("--model-version", "synthetic-hgb-" + "f" * 64, code=1)
    assert not list(tmp_path.iterdir())
