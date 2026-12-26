"""Check the serving wheel set and reject unreviewed changes to installed packages."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "inventory", ROOT / "scripts/check_python_inventory.py"
)
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)


def test_isolated_api_pins_include_bootstrap_and_match_training_lock():
    default = inventory.pins(ROOT / "requirements.lock")
    api = inventory.pins(ROOT / "requirements-api.lock")
    assert {"fastapi", "pydantic", "uvicorn", "pip", "setuptools"} <= api.keys()
    training = {"threadpoolctl", "scikit-learn", "joblib", "numpy", "scipy", "polars"}
    assert "lightgbm" not in default and "lightgbm" not in inventory.pins(
        ROOT / "requirements-cloud.lock"
    )
    assert training <= default.keys()
    assert not api.keys() & (training | {"pytest", "httpx2", "pip-audit"})
    assert api == {name: default[name] for name in api}


def test_shared_pins_extras_and_installed_project():
    versions = inventory.expected_versions(
        [ROOT / "requirements.lock", ROOT / "requirements-cloud.lock"], ROOT / "pyproject.toml"
    )
    assert "google-api-core" in versions and "retentionops" in versions
    installed = [
        SimpleNamespace(name=k.upper().replace("-", "_"), version=v) for k, v in versions.items()
    ]
    inventory.check_inventory(versions, installed)


@pytest.mark.parametrize(
    "entries,reason",
    [
        ([], "missing"),
        ([("item", "1"), ("another", "1")], "unexpected"),
        ([("item", "2")], "changed"),
        ([("item", "1"), ("ITEM", "1")], "Duplicate"),
        ([("item", "")], "Missing distribution"),
    ],
)
def test_inventory_drift_fails_closed(entries, reason):
    installed = [SimpleNamespace(name=name, version=v) for name, v in entries]
    with pytest.raises(ValueError, match=reason):
        inventory.check_inventory({"item": "1"}, installed)


@pytest.mark.parametrize("entry", ["", "-r other.lock", "pkg==1", "pkg==1 --hash=sha256:abc"])
def test_unknown_or_unhashed_lock_entries_are_not_ignored(tmp_path, entry):
    lock = tmp_path / "sample.lock"
    lock.write_text(entry)
    with pytest.raises(ValueError):
        inventory.pins(lock)


def test_disagreeing_versions_and_duplicate_normalized_names(tmp_path):
    a, b = tmp_path / "a.lock", tmp_path / "b.lock"
    digest = " --hash=sha256:" + "a" * 64 + "\n"
    a.write_text("example_pkg==1" + digest)
    b.write_text("example-pkg==2" + digest)
    with pytest.raises(ValueError, match="Conflicting pins"):
        inventory.expected_versions([a, b], None)
    a.write_text(a.read_text() + b.read_text())
    with pytest.raises(ValueError, match="Duplicate pin"):
        inventory.pins(a)
