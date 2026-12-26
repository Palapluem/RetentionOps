"""Compare installed distribution metadata with RetentionOps' exact Python 3.11 locks."""

import argparse
import re
import tomllib
from importlib.metadata import distributions
from pathlib import Path


def normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(path: Path) -> dict[str, tuple[str, set[str]]]:
    # These generated files contain only exact pins and SHA-256 hashes. Do not silently
    # skip URL requirements, markers, includes or future formats this check cannot parse.
    result = {}
    for line in path.read_text(encoding="utf-8").replace("\\\n", " ").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        requirement, *hashes = line.split()
        match = re.fullmatch(r"([\w.-]+)(?:\[[\w.,-]+\])?==([\w.+!-]+)", requirement, re.ASCII)
        if (
            not match
            or not hashes
            or not all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", value) for value in hashes)
        ):
            raise ValueError(f"Unsupported or unhashed pin in {path.name}")
        name = normalized(match[1])
        if name in result:
            raise ValueError(f"Duplicate pin for {name} in {path.name}")
        result[name] = match[2], set(hashes)
    if not result:
        raise ValueError(f"Empty lock: {path.name}")
    return result


def expected_versions(locks: list[Path], project: Path | None) -> dict[str, str]:
    expected = {}
    for path in locks:
        for name, (version, _) in pins(path).items():
            if expected.setdefault(name, version) != version:
                raise ValueError(f"Conflicting pins for {name}")
    if project is not None:
        info = tomllib.loads(project.read_text(encoding="utf-8"))["project"]
        name = normalized(info["name"])
        if name in expected:
            raise ValueError("Local project must not replace a locked package")
        expected[name] = info["version"]
    return expected


def check_inventory(expected, installed):
    actual = {}
    for dist in installed:
        if not dist.name or not dist.version:
            raise ValueError("Missing distribution name or version")
        name = normalized(dist.name)
        if name in actual:
            raise ValueError(f"Duplicate distribution: {name}")
        actual[name] = dist.version
    if actual != expected:
        missing = sorted(expected.keys() - actual.keys())
        extra = sorted(actual.keys() - expected.keys())
        changed = sorted(k for k in expected.keys() & actual.keys() if actual[k] != expected[k])
        raise ValueError(
            f"Inventory mismatch: missing={missing} unexpected={extra} changed={changed}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("locks", type=Path, nargs="+")
    parser.add_argument("--project", type=Path, help="pyproject.toml when the project is installed")
    args = parser.parse_args()
    try:
        expected = expected_versions(args.locks, args.project)
        check_inventory(expected, distributions())
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
    print(f"Python inventory matches: {len(expected)} distributions")


if __name__ == "__main__":
    main()
