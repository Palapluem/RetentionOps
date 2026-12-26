"""Scale invariants without runner-dependent wall time or RSS thresholds."""

import hashlib
import json
import subprocess
import sys
import weakref
from datetime import date
from pathlib import Path

import pytest

from retentionops import events, serving
from retentionops.data import DEFAULT_AS_OF, canonical_hash, sha256_file
from retentionops.events import (
    Event,
    build_features,
    generate_events,
    ingest_event_source,
    load_event_source,
    prepare_features_from_release,
    read_event_jsonl,
)
from retentionops.storage import read_connection


def test_generation_flushes_one_history_at_a_time_and_preserves_original_bytes(
    tmp_path, monkeypatch
):
    output = tmp_path / "events.jsonl"
    first = []

    def track(**kwargs):
        row = Event(**kwargs)
        if row.customer_id == "SYN-00000":
            first.append(weakref.ref(row))
        if row.customer_id == "SYN-00003":
            assert first and not any(ref() is not None for ref in first)
        return row

    monkeypatch.setattr(events, "Event", track)
    assert generate_events(output, 50) == 5877
    # 3dfd9aa, default seed and locked serializer, on macOS/Linux.
    assert sha256_file(output) == "40db1acd23d682d16813020e556a61cb8a9f4c92fa7544eaaedb98cbf784b914"


@pytest.mark.parametrize("stage", ["intake", "features"])
def test_grouped_source_releases_parsed_histories_while_reading(tmp_path, monkeypatch, stage):
    source = tmp_path / "input.jsonl"
    generate_events(source, 50)
    if stage == "features":
        release = ingest_event_source(source, tmp_path, "demo", DEFAULT_AS_OF)
    parse = Event.model_validate_json
    first = []

    def track(*args, **kwargs):
        row = parse(*args, **kwargs)
        if row.customer_id == "SYN-00000":
            first.append(weakref.ref(row))
        if row.customer_id == "SYN-00003":
            assert first and not any(ref() is not None for ref in first)
        return row

    monkeypatch.setattr(Event, "model_validate_json", track)
    if stage == "intake":
        assert ingest_event_source(source, tmp_path, "demo", DEFAULT_AS_OF)["rows"] == 5877
    else:
        rows, _ = prepare_features_from_release(
            tmp_path, release["source_release_id"], DEFAULT_AS_OF
        )
        assert len(rows) == 200
    assert first


def test_large_file_hash_and_event_reader_do_not_copy_the_entire_file(tmp_path, monkeypatch):
    source = tmp_path / "input.jsonl"
    generate_events(source, 100)
    checksum = hashlib.sha256(source.read_bytes()).hexdigest()

    def forbid_copy(*args, **kwargs):
        pytest.fail("unexpected whole-file read")

    monkeypatch.setattr(Path, "read_bytes", forbid_copy)
    monkeypatch.setattr(Path, "read_text", forbid_copy)
    assert sha256_file(source) == checksum
    assert read_event_jsonl(source)[0].customer_id == "SYN-00000"


def test_regrouping_retains_offsets_not_the_whole_event_population(tmp_path, monkeypatch):
    source = tmp_path / "input.jsonl"
    generate_events(source, 50)
    lines = source.read_bytes().splitlines(keepends=True)
    # A single late row forces the regrouping path after a long grouped prefix.
    payload = b"".join([*lines[1:], lines[0]])
    source.write_bytes(payload)
    parse = Event.model_validate_json
    live = weakref.WeakValueDictionary()
    peak = 0

    def track(*args, **kwargs):
        nonlocal peak
        row = parse(*args, **kwargs)
        live[id(row)] = row
        peak = max(peak, len(live))
        return row

    monkeypatch.setattr(Event, "model_validate_json", track)
    release = ingest_event_source(source, tmp_path, "mixed", DEFAULT_AS_OF)
    assert release["sha256"] == hashlib.sha256(payload).hexdigest()
    snapshots, _ = prepare_features_from_release(
        tmp_path, release["source_release_id"], DEFAULT_AS_OF
    )
    assert len(snapshots) == 200
    # Each synthetic history has at most 2 events/day plus 4 plans and 4 renewals.
    assert 0 < peak < 1000, f"retained {peak} of {len(lines)} parsed events"


def test_interleaved_corrections_before_original_rows_match_complete_histories(tmp_path):
    source = tmp_path / "input.jsonl"
    generate_events(source, 50)
    rows = read_event_jsonl(source)
    renewal = next(e for e in rows if e.kind == "renewal" and e.expiry_date == date(2026, 9, 30))
    correction = renewal.model_copy(
        update={"revision": 2, "available_at": DEFAULT_AS_OF, "deleted": True}
    )
    # The first partial history has a revision gap. It must not be rejected in isolation.
    split = [
        correction,
        *[r for r in rows if r.customer_id != renewal.customer_id],
        *[r for r in rows if r.customer_id == renewal.customer_id],
    ]
    payload = b"\r\n".join(e.model_dump_json().encode() for e in split)
    source.write_bytes(payload)
    manifest = ingest_event_source(source, tmp_path, "mixed", DEFAULT_AS_OF)
    assert manifest["sha256"] == hashlib.sha256(payload).hexdigest()
    assert manifest["quality"]["logical_events"] == len(rows)
    key = manifest["source_release_id"]
    # The cloud adapter's explicit list interface preserves physical order.
    assert load_event_source(tmp_path, key) == (split, manifest)
    actual, derived = prepare_features_from_release(tmp_path, key, DEFAULT_AS_OF)
    expected, quality = build_features([*rows, correction], DEFAULT_AS_OF, DEFAULT_AS_OF)
    assert actual == expected and derived["quality"] == quality
    changed = next(
        r
        for r in actual
        if r.customer_id == renewal.customer_id and r.as_of_date == renewal.expiry_date
    )
    assert changed.churn_30d == 1 and changed.label_available_at == DEFAULT_AS_OF


@pytest.mark.parametrize("revision", [1, 2])
def test_an_event_id_cannot_cross_customer_groups(tmp_path, revision):
    source = tmp_path / "events.jsonl"
    generate_events(source, 50)
    first = read_event_jsonl(source)[0]
    with source.open("a") as handle:
        handle.write(
            first.model_copy(
                update={"customer_id": "SYN-99999", "revision": revision}
            ).model_dump_json()
            + "\n"
        )
    with pytest.raises(ValueError):
        ingest_event_source(source, tmp_path, "mixed", DEFAULT_AS_OF)
    assert not list((tmp_path / "data/events").iterdir())


def test_disk_failure_on_interleaved_intake_never_publishes_partial_rows(tmp_path, monkeypatch):
    source = tmp_path / "input.jsonl"
    generate_events(source, 50)
    lines = source.read_bytes().splitlines(keepends=True)
    source.write_bytes(b"".join([*lines[1:], lines[0]]))

    def unavailable():
        raise OSError("scratch space unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(events.tempfile, "TemporaryFile", unavailable)
        with pytest.raises(OSError, match="scratch space"):
            ingest_event_source(source, tmp_path, "feed", DEFAULT_AS_OF)
    assert not list((tmp_path / "data/events").iterdir())
    assert ingest_event_source(source, tmp_path, "feed", DEFAULT_AS_OF)["rows"] == len(lines)


def test_changed_staged_bytes_cannot_be_published_under_the_scan_digest(tmp_path, monkeypatch):
    source = tmp_path / "input.jsonl"
    generate_events(source, 50)
    scan = events._scan_file

    def change_after_scan(path, *args):
        result = scan(path, *args)
        with path.open("ab") as stream:
            stream.write(b"\n")
        return result

    monkeypatch.setattr(events, "_scan_file", change_after_scan)
    with pytest.raises(ValueError, match="changed"):
        ingest_event_source(source, tmp_path, "feed", DEFAULT_AS_OF)
    assert not list((tmp_path / "data/events").iterdir())


@pytest.mark.parametrize("consumer", ["features", "cloud_rows"])
def test_replay_checks_bytes_actually_parsed_after_preflight(tmp_path, monkeypatch, consumer):
    source = tmp_path / "events.jsonl"
    generate_events(source, 50)
    key = ingest_event_source(source, tmp_path, "feed", DEFAULT_AS_OF)["source_release_id"]
    raw = tmp_path / "data/events" / key / "events.jsonl"

    def swap_after_check(path):
        checksum = sha256_file(path)
        if path == raw:
            # JSON whitespace preserves every parsed value and all summary counts.
            raw.write_bytes(b" " + raw.read_bytes())
        return checksum

    monkeypatch.setattr(events, "sha256_file", swap_after_check)
    with pytest.raises(ValueError, match="checksum"):
        if consumer == "features":
            prepare_features_from_release(tmp_path, key, DEFAULT_AS_OF)
        else:
            load_event_source(tmp_path, key)
    assert not (tmp_path / "data/features").exists()
    assert not (tmp_path / "data/raw").exists()


def test_verified_workspace_reuses_one_ordered_feature_scan(publication):
    root, manifest = publication
    with read_connection(root) as conn:
        statements = []
        conn.set_trace_callback(statements.append)
        page = serving.workspace(conn, limit=1)
        assert page.risk.total == 150
        # Count release-wide scans, not the page or test-cohort joins from predictions.
        scans = [s for s in statements if "from feature_snapshots" in s.lower()]
        assert len(scans) == 1
        conn.set_trace_callback(None)
        # Independent reproduction of the existing row framing for old model identities.
        digest = hashlib.sha256()
        for section, table, field in (
            ("features", "feature_snapshots", "snapshot"),
            ("scores", "predictions", "churn_probability"),
        ):
            digest.update(section.encode() + b"\n")
            for row in conn.execute(
                f"SELECT customer_id, as_of_date, {field} FROM {table} ORDER BY 1,2"
            ):
                digest.update(
                    json.dumps(tuple(row), separators=(",", ":"), allow_nan=False).encode() + b"\n"
                )
        assert manifest["identity"]["publication_sha256"] == canonical_hash(
            {"model_sha256": manifest["model_sha256"], "rows_sha256": digest.hexdigest()}
        )


def test_scale_probe_uses_an_isolated_root_and_checks_both_reads(tmp_path):
    script = Path(__file__).parents[1] / "scripts/measure_scale.py"
    result = subprocess.run(
        [sys.executable, str(script), "--mode", "all", "--customers", "100", "--samples", "1"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(result.stdout)
    assert report["feature_rows"] == 400 and report["event_revisions"] is None
    assert report["cli_peak_mib"] > 0 and report["reader_peak_mib"] > 0
    assert set(report["in_process_reads"]) == {"workspace_top20", "system"}
    assert not list(tmp_path.iterdir())
