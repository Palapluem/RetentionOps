"""The independent API build must use the same pinned wheels as local verification."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pins(filename):
    # Both files are uv-generated exact pins. Compare complete artifact sets, not just versions.
    result = {}
    for line in (ROOT / filename).read_text().replace("\\\n", " ").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        requirement, *hashes = line.split()
        name, version = requirement.split("==")
        assert name not in result and hashes
        assert all(value.startswith("--hash=sha256:") for value in hashes)
        result[name] = version, set(hashes)
    return result


def test_isolated_api_pins_include_bootstrap_and_match_training_lock():
    default = pins("requirements.lock")
    api = pins("requirements-api.lock")
    assert {"fastapi", "pydantic", "uvicorn", "pip", "setuptools"} <= api.keys()
    assert {"lightgbm", "scikit-learn", "joblib", "numpy", "scipy", "polars"} <= default.keys()
    assert not api.keys() & {
        "lightgbm",
        "scikit-learn",
        "joblib",
        "numpy",
        "scipy",
        "polars",
        "pytest",
        "httpx2",
        "pip-audit",
    }
    assert api == {name: default[name] for name in api}
