---
status: completed
---
# Technical Spec: GitHub-Only Installation Support

## 1. Overview
Complete packaging metadata in `pyproject.toml`, document GitHub-direct CLI installation in `README.md`, and strengthen `.github/workflows/ci.yml` (`build-wheel-smoke`) and `tests/test_packaging.py` so `saarthi` installs cleanly from `git+https://github.com/SelfOverflow/saarthi.git`.

## Target Files
- `pyproject.toml` — Set `description`, `license = "MIT"`, `license-files = ["LICENSE.md"]`, `keywords`, `classifiers`, and `[project.urls]` while keeping `requires-python = ">=3.14"` and `saarthi = "saarthi.cli:app"`.
- `README.md` — Update `## Requirements` and `## Installation` with end-user GitHub install (`uv tool install`, `uvx`, `pipx`), upgrade, and local development (`uv sync`) sections.
- `.github/workflows/ci.yml` — Extend `build-wheel-smoke` to assert `saarthi/core/` assets in the built wheel and run `saarthi init` + `saarthi verify` in a clean temp Git repo using the installed wheel binary.
- `tests/test_packaging.py` — Validate `pyproject.toml` metadata, `LICENSE.md` presence, and `src/saarthi/core/` asset completeness.
- `tests/test_config.py` — Align `test_repo_harness_toml_uses_minimal_langsmith_schema` with `.harness/harness.toml` after `saarthi sync --langsmith` enabled LangSmith (`enabled = true`).

## 3. Contracts & Details

### 3.1 `pyproject.toml`
- `description = "Tool-agnostic AI coding governance, zero-PII enforcement, and 0-to-1 delivery harness."`
- `license = "MIT"`
- `license-files = ["LICENSE.md"]`
- `requires-python = ">=3.14"`
- `[project.urls]`:
  - `Homepage = "https://github.com/SelfOverflow/saarthi"`
  - `Repository = "https://github.com/SelfOverflow/saarthi"`
  - `Issues = "https://github.com/SelfOverflow/saarthi/issues"`

### 3.2 `README.md`
- `## Requirements`: Python `>= 3.14` (automatically provisioned when using `uv`), Git, `uv` (recommended) or `pipx`.
- `## Installation`:
  - **Install globally with `uv` (recommended)**: `uv tool install git+https://github.com/SelfOverflow/saarthi.git` (plus optional tag pin `@v0.1.0` and `uv tool upgrade saarthi`).
  - **Run without installing (`uvx`)**: `uvx --from git+https://github.com/SelfOverflow/saarthi.git saarthi --version`.
  - **Install with `pipx`**: `pipx install git+https://github.com/SelfOverflow/saarthi.git` (and `pipx upgrade saarthi`).
  - **Local development**: `git clone https://github.com/SelfOverflow/saarthi.git`, `cd saarthi`, `uv sync`, `uv run saarthi --version`.

### 3.3 `.github/workflows/ci.yml`
- In `build-wheel-smoke`:
  - Check wheel zip contains `saarthi/py.typed`, `saarthi/core/base_instructions.md`, `saarthi/core/skills/minimal-diff/SKILL.md.j2`, `saarthi/core/agents/spec-architect.md`, and `saarthi/core/workflows/gather-reqs.md`.
  - After `uv tool install --from dist/*.whl saarthi`, create a temp Git repo (with `.gitignore` covering `.env*`, `*.pem`, `*.key`, `**/secrets/**`), run `saarthi init` and `saarthi verify` to confirm the installed CLI works end-to-end outside the source checkout.

### 3.4 Zero-PII & Security
- No secrets, tokens, or `.env*` references in packaging metadata or CI scripts.
- All GitHub URLs use public HTTPS `https://github.com/SelfOverflow/saarthi(.git)`.

## 4. Verification Matrix
| Check | Command | Expected |
| --- | --- | --- |
| Packaging & docs tests | `uv run pytest tests/test_packaging.py -q` | Pass |
| Full test suite | `uv run pytest -q` | All tests pass |
| Wheel & sdist build | `uv build` | Wheel + sdist build cleanly with `saarthi/core/` |
| Lint, format, typecheck | `uv run ruff check . && uv run ruff format --check . && uv run mypy src` | Exit 0 |
| Governance gate | `uv run saarthi verify` | Pass |
