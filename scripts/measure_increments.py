"""Time one synthetic correction and the distinct full-history operations on a fresh root."""

import argparse
import json
import platform
import resource
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from measure_scale import peak_mib


def measure(directory: Path, customers: int) -> dict:
    root = directory / "local"
    source = ("--source-id", "measure")
    first, delta, original = (directory / name for name in ("base", "late", "full"))
    proof = directory / "export.json"
    store = root / "data/increments/measure.sqlite"
    seconds = {}

    def run(stage, *args):
        cmd = [sys.executable, "-m", "retentionops.cli", *args]
        if args[:2] != ("increment", "receipt"):
            cmd.extend(["--root", root])
        start = perf_counter()
        output = subprocess.check_output(cmd, timeout=300)
        seconds[stage] = round(perf_counter() - start, 3)
        return json.loads(output)

    initial = run(
        "generate",
        "generate-events",
        "--customers",
        str(customers),
        "--seed",
        "342",
        "--output",
        first,
    )
    # Keep the full export customer-grouped: do not force an extra regrouping scan.
    last_key = f"SYN-{customers - 1:05d}"
    row = None
    with first.open("rb") as handle:
        for line in handle:
            if last_key.encode() in line:
                event = json.loads(line)
                if event["kind"] == "activity" and event["customer_id"] == last_key:
                    row = event
    if row is None:
        raise ValueError("Expected activity in the last generated history")
    row.update(available_at="2026-11-01", revision=2, deleted=True)
    delta.write_bytes(json.dumps(row).encode() + b"\n")
    shutil.copyfile(first, original)
    with original.open("ab") as handle:
        handle.write(delta.read_bytes())
    through = ("--complete-through", "2026-11-03")
    freeze = ("--as-of", "2026-11-03")
    full = ("--input", original, *source, *through)
    proof.write_text(json.dumps(run("full_proof", "source-receipt", *full, *freeze)))

    def batch(label, path, *scope):
        receipt = path.with_suffix(".json")
        args = (*source, "--input", path)
        doc = run(label + "_proof", "increment", "receipt", *args, *scope)
        receipt.write_text(json.dumps(doc))
        return ("increment", "apply", *args, "--batch-receipt", receipt)

    base_args = batch("base", first, "--first", "--complete-through", "2026-10-31")
    delta_args = batch("delta", delta, "--previous-receipt", first.with_suffix(".json"), *through)
    assert run("base_apply", *base_args)["appended_revisions"] == initial["rows"]
    applied = run("delta_apply", *delta_args)
    assert applied["appended_revisions"] == 1
    assert run("delta_retry", *delta_args) == dict(applied, status="reused", appended_revisions=0)
    pin = (*source, "--checkpoint", applied["checkpoint"])
    audit = run("verify", "increment", "verify", *pin)
    assert audit["revisions"] == initial["rows"] + 1 and audit["tombstones"] == 1
    sealed = run("seal", "increment", "seal", *pin, *freeze, "--source-receipt", proof)
    manifest = run("full_intake", "ingest-events", *full)
    assert sealed["revisions"] == manifest["rows"]
    release = manifest["source_release_id"]
    checked = run(
        "full_check",
        "check-source",
        "--source-release",
        release,
        "--source-receipt",
        proof,
        *freeze,
    )
    assert checked["receipt_sha256"] == sealed["sealed"]["receipt_sha256"]
    assert checked["checked_rows"] == customers * 4
    return dict(
        mode="SYNTHETIC_ONLY",
        platform=sys.platform,
        machine=platform.machine(),
        python=platform.python_version(),
        customers=customers,
        base_revisions=initial["rows"],
        delta_revisions=applied["appended_revisions"],
        full_revisions=manifest["rows"],
        delta_bytes=delta.stat().st_size,
        full_bytes=original.stat().st_size,
        store_bytes=store.stat().st_size,
        peak_child_mib=peak_mib(resource.RUSAGE_CHILDREN),
        cli_seconds=seconds,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enforce measurement assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--customers", type=int, default=650)
    options = parser.parse_args()
    if not 50 <= options.customers <= 5000 or sys.platform not in ("darwin", "linux"):
        parser.error("Use 50–5000 customers on macOS or Linux")
    with TemporaryDirectory() as scratch:
        report = measure(Path(scratch), options.customers)
    print(json.dumps(report, indent=2))
