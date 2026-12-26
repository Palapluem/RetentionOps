# Contributing

Use a feature branch linked to a scoped issue. Keep commits reviewable and use conventional
commit messages. A PR must describe the trigger, resulting behavior, actual validation,
data/operational impact and limitations. A human reviews and merges; no direct main work.

Install with the README's Python 3.11/hash-locked steps. Run local_smoke.sh, pip-audit and
tracked-file checks before pushing. Cloud changes require a separate reviewed resource
plan and explicit owner approval for billable/IAM/public-exposure actions.

The original Execution Kit is a local reference and must never be staged. Add actual reviewed
implementation to project paths instead. Do not commit generated raw sources, models,
databases, credentials or private cloud inventories.

To intentionally refresh the lock, use a dedicated tooling environment with uv 0.13.7:

```bash
uv pip compile pyproject.toml --extra dev --python-version 3.11 --generate-hashes --output-file requirements.lock
uv pip compile requirements-api.in -c requirements.lock --python-version 3.11 --generate-hashes --output-file requirements-api.lock
```

Rebuild the serving lock after changing the full lock. The serving build must not require
training wheels. Keep Python 3.11's bootstrap packages pinned as well. Test a fresh `.venv-api`
using the [serving setup](README.md#serve-an-existing-synthetic-publication-without-training-tools).
From the development environment audit both the files (README) and the installed environment:

```bash
.venv-api/bin/python -I scripts/check_python_inventory.py requirements-api.lock
packages=$(.venv-api/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
python -m pip_audit --path "$packages" --strict
python -m pytest -q tests/test_python_locks.py
```

With the project installed in a clean 3.11 development environment, run
`python -I scripts/check_python_inventory.py requirements.lock --project pyproject.toml`.
If you also installed the optional SDKs, pass `requirements-cloud.lock` after `requirements.lock`.
The check compares the complete set of installed distribution names and versions. It rejects
unlisted packages, including unrelated development tools. Use separate environments rather
than removing packages from a shared interpreter. It does not verify installed file contents.
Start from a fresh environment when changing trainers. Installing a smaller lock into an
old venv does not remove obsolete packages. To reproduce the CI third-party audit, install
`-r requirements.lock -r requirements-cloud.lock` together with `--require-hashes` in a
separate clean venv. Run `python -m pip check`, verify both locks with the inventory script
(without `--project`), then run `python -m pip_audit --local --strict` before installing the
unpublished project. Do not exempt an advisory to get a passing result.

Keep all hash checks, `pip check` and strict vulnerability audits. Passing the serving checks
does not clear the training or cloud audits.

Review changed package versions/hashes and rerun checks in a fresh environment. The lock
includes dev/build tools so both clean editable installs and container builds can avoid
unlocked build isolation. Only Python 3.11 is verified; other permitted Python versions need
their own compatibility run. Do not change model parameters to optimize the final holdout.
