---
status: completed
---
# Implementation Plan: Align CLI interface to the help menu

## Target Files
- `src/saarthi/specs.py`
- `src/saarthi/sync.py`
- `src/saarthi/guards/git_utils.py`
- `src/saarthi/telemetry/local_sink.py`
- `src/saarthi/cli.py`
- `tests/test_cli.py`

> **Execution Rules**:
> - Execute milestones strictly in order. Every milestone begins with a failing test (**Red**), adds the minimal code to pass (**Green**), and finishes with cleanup + full verification (**Refactor**: `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`).
> - Each milestone modifies **at most 2 files**, strictly within the `## Target Files` allowlist above.
> - Keep cumulative diff within `.harness/harness.toml` budget (`max_files = 6`, `max_lines = 250`).

---

## Milestone 1: Spec identifier validation, bundle file tracking, and `approve_spec` guardrails
**Files (2)**: `tests/test_cli.py`, `src/saarthi/specs.py`

- **Red**: Create `tests/test_cli.py` with failing unit tests for `saarthi.specs`:
  - `validate_safe_name()` rejects empty/whitespace strings, `.` / `..`, `/` / `\` separators, leading `.` or `-`, and characters outside `[A-Za-z0-9_-]` with `SpecError`.
  - `create_spec_bundle()` rejects unsafe/traversal slugs with `SpecError`, populates `created_files` on first creation, and populates `existing_files` without overwriting existing files on repeat calls.
  - `approve_spec()` raises `SpecError` for invalid slugs, missing bundle directories, or bundles missing `spec.md`.
- **Green**: Update `src/saarthi/specs.py`:
  - Add `SpecError(ValueError)`, `SAFE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")`, and `validate_safe_name(value: str, *, label: str = "identifier") -> str`.
  - Add `created_files: tuple[str, ...] = ()` and `existing_files: tuple[str, ...] = ()` to `SpecBundle`.
  - Enforce `validate_safe_name(slug, label="spec slug")` and `(specs_dir / slug).resolve().parent == specs_dir.resolve()` in `create_spec_bundle()` and `approve_spec()`.
  - Track created vs existing filenames in `create_spec_bundle()`, and verify `bundle_dir.is_dir()` and `(bundle_dir / "spec.md").is_file()` in `approve_spec()`.
- **Refactor**: Keep existing `tests/test_specs.py` passing; run `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`.

---

## Milestone 2: Adapter support reporting in `sync_workspace()`
**Files (2)**: `tests/test_cli.py`, `src/saarthi/sync.py`

- **Red**: Add failing unit tests in `tests/test_cli.py` asserting:
  - `SUPPORTED_ADAPTERS == ("claude", "gemini", "agy")`.
  - `sync_workspace()` returns `SyncResult(rendered=..., skipped=...)` distinguishing rendered adapters from unsupported configured adapters (e.g., `codex`), while still writing `.harness/.lock.json`.
- **Green**: Update `src/saarthi/sync.py`:
  - Define `SUPPORTED_ADAPTERS: tuple[str, ...] = ("claude", "gemini", "agy")` and frozen dataclass `SyncResult(rendered: tuple[str, ...], skipped: tuple[str, ...])`.
  - Update `sync_workspace()` to track `rendered`, compute `skipped = tuple(a for a in config.harness.adapters if a not in SUPPORTED_ADAPTERS)`, save `.harness/.lock.json` via `save_lockfile()`, and return `SyncResult`.
- **Refactor**: Run `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`.

---

## Milestone 3: Resilient Git working-tree checks in `git_utils.py`
**Files (2)**: `tests/test_cli.py`, `src/saarthi/guards/git_utils.py`

- **Red**: Add failing unit tests in `tests/test_cli.py` verifying `get_changed_files()` and `get_diff_stats()`:
  - Raise `GitRepoError` outside a Git working tree (`"Not a Git repository: ..."`).
  - Raise `GitRepoError` when `git` executable is missing (`"git executable not found."`).
  - Raise `GitRepoError` on an unborn `HEAD` instead of leaking `subprocess.CalledProcessError`.
  - Safely skip symlinked or unreadable untracked files in `get_diff_stats()`.
- **Green**: Update `src/saarthi/guards/git_utils.py`:
  - Add `_run_git_text(cwd: Path, args: list[str]) -> str` wrapping `_run_git_bytes(cwd, args).decode("utf-8", errors="surrogateescape")`.
  - Replace `subprocess.check_output(...)` calls in `get_changed_files()` and `get_diff_stats()` with `_run_git_text(...)`.
  - Guard untracked file line counting in `get_diff_stats()` with `if full_path.is_file() and not full_path.is_symlink():` and `OSError` handling.
- **Refactor**: Run `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`.

---

## Milestone 4: JSONL schema and path validation in `summarize_metrics()`
**Files (2)**: `tests/test_cli.py`, `src/saarthi/telemetry/local_sink.py`

- **Red**: Add failing unit tests in `tests/test_cli.py` for `summarize_metrics()` covering:
  - Broken symlink -> raises `OSError`.
  - Missing file -> returns zeroed `MetricsSummary(0, 0, 0.0, 0.0, 0.0)`.
  - Non-file path (e.g., directory) -> raises `OSError`.
  - Non-dict JSON line or missing `"passed"` / `"files_changed"` / `"lines_changed"` keys -> raises `ValueError`.
  - Non-bool `"passed"` or boolean/invalid values for `"files_changed"` / `"lines_changed"` -> raises `ValueError` / `TypeError`.
- **Green**: Update `summarize_metrics()` in `src/saarthi/telemetry/local_sink.py`:
  - Check broken symlink (`is_symlink() and not exists()`), missing path (`not exists()`), and non-file (`not is_file()`).
  - Validate each JSONL record is a `dict` with required keys, `isinstance(r["passed"], bool)`, and non-bool numeric `files_changed` and `lines_changed`.
- **Refactor**: Run `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`.

---

## Milestone 5: CLI group no-args help and `--version` / `-V` callback
**Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`

- **Red**: Add Verification Matrix tests in `tests/test_cli.py`:
  - `test_cli_groups_show_help_with_no_args` (FR-1.1, AC-1): invoking `saarthi`, `saarthi spec`, `saarthi skill`, and `saarthi hook` with no args exits `0` and displays help without `Missing command`.
  - `test_cli_version_command_and_flags` (FR-1.2, AC-2): invoking `saarthi --version`, `saarthi -V`, and `saarthi version` exits `0` with consistent `saarthi <version>` output (including `PackageNotFoundError` fallback to `"0.1.0"`).
- **Green**: Update `src/saarthi/cli.py`:
  - Set `no_args_is_help=True` on `spec_app`, `skill_app`, and `hook_app`.
  - Add `_get_version() -> str` using `importlib.metadata.version("saarthi")` with `PackageNotFoundError` fallback `"0.1.0"`.
  - Add eager `--version` / `-V` option in root `@app.callback()` and update `version()` to echo `f"saarthi {_get_version()}"`.
- **Refactor**: Run `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`.

---

## Milestone 6: Shared CLI helpers, help/output accuracy, `init` resilience, and `sync` flag validation
**Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`

- **Red**: Add Verification Matrix tests in `tests/test_cli.py`:
  - `test_cli_help_and_output_accuracy` (FR-1.3, AC-3): `skill --help` shows `"Scaffold custom skills."`; `sync --help` and `init`/`sync` outputs list supported adapters (`claude, gemini, agy`) and clearly report skipped adapters (e.g., `codex`).
  - `test_cli_sync_conflicting_flags_rejected` (FR-2.1, AC-4): `saarthi sync --langsmith --local` exits `2`, prints a non-traceback `stderr` error, and leaves `.harness/harness.toml` unmodified.
  - `test_cli_init_resilience` (FR-3.2, AC-4): `saarthi init` fails with exit `1` and no traceback on broken config symlink, invalid TOML, schema `ValidationError`, or `sync_workspace` failure (`TemplateError` / `OSError`).
- **Green**: Update `src/saarthi/cli.py`:
  - Add shared helpers `_fail(message: str, code: int = 1) -> NoReturn`, `_resolve_repo(repo: Path) -> Path`, `_check_config_path(config_path: Path) -> None`, and `_load_cli_config(config_path: Path) -> HarnessConfig`.
  - Update `skill_app` help string to `"Scaffold custom skills."`, and update `init` / `sync` help strings to document supported adapters (`claude, gemini, agy`).
  - Harden `init` to validate existing/symlinked config via `_load_cli_config()`, catch `(TemplateError, OSError, UnicodeDecodeError)` on setup/`sync_workspace()`, and report rendered/skipped adapters from `SyncResult`.
  - Harden `sync` to reject `langsmith and local` upfront with `_fail(..., code=2)`, load config via `_load_cli_config()`, catch `(TemplateError, OSError)` -> `_fail(..., code=1)`, and print rendered + skipped adapters.
- **Refactor**: Run `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`.

---

## Milestone 7: `spec` / `skill` validation & idempotency and `hook` error handling
**Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`

- **Red**: Add Verification Matrix tests in `tests/test_cli.py`:
  - `test_cli_spec_approve_missing_fails` (FR-2.2, AC-4): `saarthi spec approve missing` exits `1` with a clean `stderr` error and no traceback.
  - `test_cli_spec_and_skill_validation_and_idempotency` (FR-2.3, FR-1.3, AC-3, AC-4):
    - `spec new` and `skill new` reject invalid names (`../x`, `a/b`, `""`) with exit `1` and no traceback.
    - Repeating `spec new` or `skill new` with a valid name accurately reports already-existing files (and partial updates for `spec new`).
    - `skill new` output instructs adding the skill name to `enabled` under `[skills]` in `.harness/harness.toml` and running `saarthi sync`, and fails with exit `1` on broken symlink or non-file target.
    - `hook install` / `hook uninstall` fail cleanly with exit `1` on `(HookError, GitRepoError, OSError)`.
- **Green**: Update `src/saarthi/cli.py`:
  - Update `spec_new` and `spec_approve` to use `_resolve_repo()` / `_load_cli_config()`, catch `(SpecError, OSError)` -> `_fail(..., code=1)`, and report created vs existing vs partially updated files from `SpecBundle`.
  - Update `skill_new` to validate `name` via `validate_safe_name(name, label="skill name")` + `.resolve().parent` containment under `.harness/skills`, fail on broken symlink or non-file targets, report created vs existing, and reference `enabled` under `[skills]`.
  - Update `hook_install` and `hook_uninstall` to use `_resolve_repo()` and route `(HookError, GitRepoError, OSError)` through `_fail(..., code=1)`.
- **Refactor**: Run `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`.

---

## Milestone 8: `verify` and `stats` non-traceback resilience
**Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`

- **Red**: Add Verification Matrix tests in `tests/test_cli.py`:
  - `test_cli_verify_resilience_and_telemetry_errors` (FR-3.3, AC-4):
    - `verify` (unstaged) on non-Git dir, unborn `HEAD`, or missing `git` exits `1` with no traceback.
    - `verify` missing `.harness/harness.toml` skips cleanly with exit `0`; broken symlink / malformed TOML / schema error exits `1`.
    - Local telemetry `OSError` or LangSmith `URLError`/`HTTPException`/`TimeoutError`/`ValueError` emits a masked warning to `stderr` without overriding the `0` or `2` verdict exit code.
  - `test_cli_stats_resilience` (FR-3.4, AC-4): `stats` exits `1` with no traceback on corrupted JSONL, missing schema fields, non-dict JSON, broken metrics symlink, or unreadable metrics file.
- **Green**: Update `src/saarthi/cli.py`:
  - Update `verify` to use `_resolve_repo()`, `_check_config_path()`, and `_load_cli_config()` (preserving exit `0` when `harness.toml` is absent), catch `(GitRepoError, OSError)` around `run_all_guards()`, wrap `emit_verification_telemetry()` in `try/except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException, TimeoutError)` echoing `mask_text(...)` to `stderr`, and route gate failure through `_fail(verdict.reason, code=2)`.
  - Update `stats` to use `_resolve_repo()` and `_load_cli_config()`, and catch `(json.JSONDecodeError, ValueError, TypeError, OSError, UnicodeDecodeError)` around `summarize_metrics()` via `_fail(..., code=1)`.
- **Refactor**: Run `uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`.

---

## Milestone 9: `eval` resilience, unified config-error matrix, and Zero-PII output verification
**Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`

- **Red**: Add Verification Matrix tests in `tests/test_cli.py`:
  - `test_cli_eval_resilience_and_exit_codes` (FR-3.5, FR-4, AC-4, AC-5): `eval` exits `1` with no traceback on missing/broken-symlink/non-file `evals.yaml`, invalid YAML, schema `ValidationError`, missing/invalid `harness.toml`, `GitRepoError`/`CalledProcessError`, missing executable (`FileNotFoundError`), or `TimeoutExpired`; exits `2` only when `report.passed < report.total`.
  - `test_cli_config_errors_no_traceback` (FR-3.1, AC-4): missing, broken-symlink, malformed TOML, and invalid-schema `harness.toml` fail with exit `1` and no traceback across `sync`, `spec new`, `spec approve`, `stats`, `eval`, and `verify` (with missing config on `verify` exiting `0`).
  - `test_cli_masks_pii_in_errors_and_warnings` (Zero-PII): CLI `_fail` errors, `verify` telemetry warnings, and `eval` task failure reasons output `[REDACTED]` and never raw synthetic PII/tokens.
- **Green**: Update `run_evals` in `src/saarthi/cli.py`:
  - Resolve repo via `_resolve_repo()` and load `.harness/harness.toml` upfront via `_load_cli_config()`.
  - Fail with code `1` if `target_yaml` is a broken symlink or not an existing file (`not target_yaml.is_file()`).
  - Wrap `load_eval_suite()` and `run_eval_suite()` to catch `(yaml.YAMLError, ValidationError, tomllib.TOMLDecodeError, GitRepoError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, OSError, UnicodeDecodeError)` -> `_fail(..., code=1)`.
  - Mask task failure reasons with `mask_text(item.verdict.reason)`, and raise `typer.Exit(code=2)` when `report.passed < report.total`.
- **Refactor**: Run full verification suite (`uv run pytest -q`, `uv run ruff check .`, `uv run mypy src`), confirm zero tracebacks and `[REDACTED]` PII checks pass, and verify cumulative diff stays within `max_files = 6` and `max_lines = 250`.
