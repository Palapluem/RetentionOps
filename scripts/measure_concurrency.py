"""Exercise verified workspace reads on a disposable synthetic publication over loopback."""

import argparse
import json
import math
import multiprocessing
import resource
import socket
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from threading import Barrier, Thread
from time import perf_counter, process_time

from measure_scale import peak_mib


def load(address, root, version, customers, readers, rounds):
    """Separate client process: don't make JSON decoding compete for the server's GIL."""
    from retentionops.storage import read_connection

    capacity = (customers + 4) // 5
    with read_connection(root) as conn:
        expected = [
            tuple(row)
            for row in conn.execute(
                "SELECT customer_id, churn_probability FROM predictions WHERE model_version=? "
                "ORDER BY churn_probability DESC, customer_id LIMIT ?",
                (version, capacity),
            )
        ]
    if len(expected) != capacity:
        raise ValueError("Incomplete ranked prefix")
    path = f"/api/v1/workspace?top_pct=20&model_version={version}&limit=100"
    pages = math.ceil(capacity / 100)
    starts = []
    ready = Barrier(readers, action=lambda: starts.append(perf_counter()), timeout=60)

    def worker(index):
        client = HTTPConnection(*address, timeout=30)
        samples = []
        try:
            for step in range(-1, rounds):
                if step == 0:  # One checked warm-up on each connection before the timed run.
                    ready.wait()
                offset = ((max(step, 0) * readers + index) % pages) * 100
                start = perf_counter()
                client.request("GET", f"{path}&offset={offset}")
                response = client.getresponse()
                body = json.loads(response.read())
                elapsed = (perf_counter() - start) * 1000
                if response.status != 200:
                    raise ValueError(f"Workspace HTTP {response.status}")
                page = body["risk"]
                scores = [(r["customer_id"], r["churn_probability"]) for r in page["items"]]
                if (
                    any(
                        body[key]["model_version"] != version
                        for key in ("risk", "status", "overview")
                    )
                    or body["overview"]["customers"] != customers
                    or page["total"] != capacity
                    or page["offset"] != offset
                    or scores != expected[offset : offset + 100]
                ):
                    raise ValueError("Workspace disagrees with the pinned ranking")
                if step >= 0:
                    samples.append(elapsed)
            return samples
        finally:
            if not starts:
                ready.abort()
            client.close()

    with ThreadPoolExecutor(max_workers=readers) as pool:
        timings = sorted(t for samples in pool.map(worker, range(readers)) for t in samples)
        seconds = perf_counter() - starts[0]
    return {
        "verified_requests": len(timings),
        "seconds": round(seconds, 3),
        "requests_per_second": round(len(timings) / seconds, 2),
        "latency_ms": {
            f"p{p}": round(timings[math.ceil(len(timings) * p / 100) - 1], 2)
            for p in (50, 95, 99, 100)
        },
    }


def measure(root, version, customers, readers, rounds):
    import uvicorn

    from retentionops.api import create_app

    server = uvicorn.Server(uvicorn.Config(create_app(root), log_level="warning"))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        address = listener.getsockname()
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            start = process_time()
            with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
                result = pool.submit(
                    load, address, root, version, customers, readers, rounds
                ).result()
            result["server_cpu_seconds"] = round(process_time() - start, 3)
            result["server_peak_mib"] = peak_mib(resource.RUSAGE_SELF)
            return result
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                raise RuntimeError("Probe server did not stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--customers", type=int, default=650)
    parser.add_argument("--readers", type=int, default=4)
    parser.add_argument("--rounds", type=int, default=25, help="timed reads per client")
    args = parser.parse_args()
    if (
        not 50 <= args.customers <= 10000
        or not 1 <= args.readers <= 16
        or not 1 <= args.rounds <= 500
    ):
        parser.error("Use 50–10000 customers, 1–16 readers and 1–500 rounds")
    with tempfile.TemporaryDirectory(prefix="retentionops-reads-") as directory:
        output = subprocess.check_output(
            [
                sys.executable,
                "-m",
                "retentionops.cli",
                "events",
                "--root",
                directory,
                "--customers",
                str(args.customers),
            ]
        )
        manifest = json.loads(output)
        result = measure(Path(directory), manifest["model_version"], **vars(args))
        result["publication_sha256"] = manifest["identity"]["publication_sha256"]
        print(json.dumps({**vars(args), **result}, indent=2))


if __name__ == "__main__":
    main()
