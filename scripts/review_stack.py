"""Read-only PR coverage report. Never fetch, rewrite, close, retarget or merge."""

import json
import re
import subprocess
from collections import defaultdict


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def coverage(pulls: list[dict], tip: str) -> dict:
    """Check commit ancestry, not equivalent content, CI success or approval."""
    ancestors = set(_git("rev-list", tip).splitlines())
    by_head = defaultdict(list)
    rows = []
    for pr in sorted(pulls, key=lambda p: p["number"]):
        oid = pr["headRefOid"]
        if not re.fullmatch(r"[0-9a-f]{40}", oid):
            raise ValueError("Expected a full PR head SHA")
        by_head[oid].append(pr["number"])
        rows.append({**pr, "in_history": oid in ancestors})
    return {
        "review_tip": tip,
        "shallow": _git("rev-parse", "--is-shallow-repository") == "true",
        "not_proven": [p["number"] for p in rows if not p["in_history"]],
        "shared_heads": [ids for ids in by_head.values() if len(ids) > 1],
        "pulls": rows,
    }


if __name__ == "__main__":
    fields = "number,headRefOid,headRefName,baseRefName,isDraft,mergeStateStatus"
    pulls = json.loads(
        subprocess.check_output(
            ["gh", "pr", "list", "--state", "open", "--limit", "1000", "--json", fields], text=True
        )
    )
    if len(pulls) >= 1000:
        raise SystemExit("Refusing a potentially truncated report")
    print(json.dumps(coverage(pulls, _git("rev-parse", "HEAD")), indent=2))
