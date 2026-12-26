"""Measure one synthetic CLI run and warm in-process API reads. Use a fresh process per size."""

import argparse
import json
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter


def peak_mib(who: int) -> float:
    # Darwin reports bytes, Linux KiB. RUSAGE_CHILDREN is a high-water mark, not a sum.
    units = 1024**2 if sys.platform == "darwin" else 1024
    return round(resource.getrusage(who).ru_maxrss / units, 1)


def measure_reads(root: Path, version: str, customers: int, samples: int) -> dict:
    # Do not import the training stack in the reader process.
    from fastapi.testclient import TestClient

    from retentionops.api import create_app
    from retentionops.storage import read_connection

    with read_connection(root) as conn:
        expected = [
            tuple(row)
            for row in conn.execute(
                "SELECT customer_id, churn_probability FROM predictions WHERE model_version=? "
                "ORDER BY churn_probability DESC, customer_id LIMIT 12",
                (version,),
            )
        ]
    queue = f"/api/v1/workspace?top_pct=20&model_version={version}&limit=12"
    capacity = (customers + 4) // 5
    timings = {}
    with TestClient(create_app(root)) as client:
        for name, path in (("system", "/api/v1/system-status"), ("workspace_top20", queue)):
            elapsed = []
            for iteration in range(samples + 1):
                start = perf_counter()
                response = client.get(path)
                duration = (perf_counter() - start) * 1000
                response.raise_for_status()
                body = response.json()
                if name == "system":
                    if (
                        body["publication_state"] != "ready"
                        or body["model_artifact_state"] != "verified"
                        or body["active_release"]["model_version"] != version
                        or body["scored_customers"] != customers
                    ):
                        raise ValueError("System did not verify the measured publication")
                else:
                    risk = body["risk"]
                    page = [(r["customer_id"], r["churn_probability"]) for r in risk["items"]]
                    if (
                        risk["model_version"] != version
                        or risk["total"] != capacity
                        or page != expected[:capacity]
                    ):
                        raise ValueError("Workspace disagrees with the published ranking")
                if iteration:  # One warm-up per endpoint, also checked.
                    elapsed.append(duration)
            timings[name] = {
                "median_ms": round(statistics.median(elapsed), 2),
                "max_ms": round(max(elapsed), 2),
            }
    return timings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--customers", type=int, default=650)
    parser.add_argument("--mode", choices=["events", "all"], default="events")
    parser.add_argument("--samples", type=int, default=7)
    args = parser.parse_args()
    if sys.platform not in ("darwin", "linux"):
        parser.error("RSS measurement requires macOS or Linux")
    if not 50 <= args.customers <= 10000 or not 1 <= args.samples <= 100:
        parser.error("Use 50–10000 customers and 1–100 samples")

    with tempfile.TemporaryDirectory(prefix="retentionops-scale-") as directory:
        root = Path(directory)
        command = [sys.executable, "-m", "retentionops.cli", args.mode, "--root", directory]
        start = perf_counter()
        # The only child of this process. Include interpreter startup and all pipeline stages.
        output = subprocess.check_output([*command, "--customers", str(args.customers)])
        elapsed = perf_counter() - start
        writer_peak = peak_mib(resource.RUSAGE_CHILDREN)
        manifest = json.loads(output)
        source = manifest["source"]
        version = manifest["model_version"]
        reads = measure_reads(root, version, args.customers, args.samples)
        report = {
            **vars(args),
            "platform": sys.platform,
            "python": platform.python_version(),
            "seed": manifest["identity"]["config"]["seed"],
            "model_version": version,
            "candidate": manifest["selection"]["selected_candidate"],
            "event_revisions": source.get("events", {}).get("rows"),
            "event_sha256": source.get("events", {}).get("sha256"),
            "feature_rows": source["rows"],
            "dataset_sha256": source["dataset_sha256"],
            "feature_parquet_sha256": source.get("feature_parquet_sha256"),
            "publication_sha256": manifest["identity"]["publication_sha256"],
            "evaluation_sha256": manifest["identity"]["evaluation_sha256"],
            "cli_seconds": round(elapsed, 3),
            "cli_peak_mib": writer_peak,
            "reader_peak_mib": peak_mib(resource.RUSAGE_SELF),
            "in_process_reads": reads,
        }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
