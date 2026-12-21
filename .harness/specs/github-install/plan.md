---
status: completed
---
# Implementation Plan: GitHub-Only Installation Support

## Milestone 1: Packaging & Docs Tests (Red -> Green)
- Red: Create `tests/test_packaging.py` asserting `pyproject.toml` metadata (`description`, `license`, `license-files`, `requires-python`, `project.urls`, `project.scripts`), `README.md` GitHub install commands (`uv tool install`, `uvx`, `pipx`), and `src/saarthi/core/` assets. Run `uv run pytest tests/test_packaging.py -q` and confirm it fails.
- Green: Update `pyproject.toml` and `README.md` to satisfy the spec. Re-run `tests/test_packaging.py` and confirm pass.

## Milestone 2: CI Wheel & Installed CLI Smoke Test
- Update `.github/workflows/ci.yml` (`build-wheel-smoke`) to verify `saarthi/core/` assets in the wheel and run `saarthi init` + `saarthi verify` in a temporary Git repo.
- Run `uv build`, inspect wheel contents, and run full `pytest`, `ruff`, `mypy`, and `saarthi verify` checks.
