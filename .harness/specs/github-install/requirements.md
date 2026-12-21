---
status: completed
---
# Requirements: GitHub-Only Installation Support

## 1. Overview
Prepare `saarthi` for public end-user installation directly from GitHub (`git+https://github.com/SelfOverflow/saarthi.git`) without setting up PyPI or a separate GitHub Release workflow.

## 2. Actors
- **End User (CLI Consumer)**: Installs `saarthi` globally via `uv tool install`, runs one-off via `uvx`, or installs via `pipx` directly from `https://github.com/SelfOverflow/saarthi.git`.
- **Contributor (Developer)**: Clones the repository and uses `uv sync` for local development and testing.
- **CI Runner**: Verifies on every push/PR that the built wheel contains `saarthi/core/` assets and `saarthi/py.typed`, and that the installed `saarthi` CLI works end-to-end (`version`, `init`, `verify`) in a clean repository.

## 3. Functional Requirements
1. **Package Metadata (`pyproject.toml`)**:
   - Replace placeholder `description` with `"Tool-agnostic AI coding governance, zero-PII enforcement, and 0-to-1 delivery harness."`.
   - Declare `license = "MIT"` and `license-files = ["LICENSE.md"]` matching `LICENSE.md`.
   - Keep `requires-python = ">=3.14"` (with `uv` documented as the recommended installer since it auto-provisions Python 3.14).
   - Add `keywords`, `classifiers`, and `[project.urls]` (`Homepage`, `Repository`, `Issues`) pointing to `https://github.com/SelfOverflow/saarthi`.
2. **End-User Installation Docs (`README.md`)**:
   - Document end-user GitHub installation via `uv tool install git+https://github.com/SelfOverflow/saarthi.git`, one-off `uvx --from git+https://github.com/SelfOverflow/saarthi.git saarthi --version`, tag/ref pinning (`@v0.1.0`), `pipx install git+https://github.com/SelfOverflow/saarthi.git`, and upgrade commands.
   - Keep contributor `uv sync` workflow clearly separated under local development setup.
3. **CI Wheel & Installed CLI Verification (`.github/workflows/ci.yml`)**:
   - Verify the built wheel includes `saarthi/py.typed` and bundled `saarthi/core/` resources (`base_instructions.md`, skills, agents, workflows).
   - Smoke-test the wheel-installed `saarthi` binary (`saarthi version`, `saarthi init`, `saarthi verify`) inside a temporary Git repository.

## 4. Non-Goals & Security Constraints
- Do not add a PyPI publishing workflow, GitHub Release upload workflow, or `curl | sh` installer script.
- Do not include secrets, tokens, or personal data beyond existing author metadata in `pyproject.toml`.

## 5. Acceptance Criteria
1. `pyproject.toml` has valid non-placeholder metadata, MIT license declaration, and `SelfOverflow/saarthi` URLs.
2. `uv build` produces a wheel and sdist containing `saarthi/py.typed` and all `src/saarthi/core/` assets.
3. `README.md` documents `uv tool install`, `uvx`, and `pipx` GitHub installation commands alongside local dev `uv sync`.
4. `.github/workflows/ci.yml` smoke-tests bundled `saarthi/core/` assets and runs `saarthi init` + `saarthi verify` from the installed wheel.
