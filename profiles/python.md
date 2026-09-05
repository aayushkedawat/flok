# Profile: Python

**Detected via:** `requirements.txt`, `pyproject.toml`, or `Pipfile`

## Conventions

- Identify the framework (Django, Flask, FastAPI, plain library) from imports/config before assuming project layout.
- Follow PEP 8; match existing type-hint usage — if the codebase is typed, keep new code typed and don't introduce untyped functions in an otherwise-typed module.
- Respect the existing dependency/env tool already in use (pip + venv, Poetry, pipenv, uv) — check for `poetry.lock`, `Pipfile.lock`, or `uv.lock` before choosing how to add a dependency.

## Commands

- Install deps: match the lockfile present (`poetry install`, `pipenv install`, `uv sync`, or `pip install -r requirements.txt`).
- Lint: `ruff check .` or `flake8` if configured (check `pyproject.toml`/`setup.cfg`).
- Format: `black .` if configured.
- Type check: `mypy .` if a `mypy.ini`/`[tool.mypy]` config is present.
- Tests: `pytest` (default) — check for a `tox.ini`/`pytest.ini` for custom invocation.

## Testing

- Tests under `tests/` or co-located `test_*.py` — match what's already there.
- Use `pytest` fixtures already defined in `conftest.py` rather than duplicating setup.
