---
status: completed
---
# Technical Spec: Align CLI interface to the help menu

## 1. Overview
Align `saarthi` CLI help menus, sub-app behavior, option validation, status messages, non-traceback error handling, and exit codes in `src/saarthi/cli.py` with the actual implemented behaviors of `specs`, `sync`, `hooks`, `guards`, `telemetry`, and `evals`.

- **Constraints**: Respect the repo's `minimal_diff` limits (`max_files = 6`, `max_lines = 250` in `.harness/harness.toml`). Do not add new subcommands (e.g., `skill list`, `skill remove`) or unimplemented adapters (e.g., `codex` renderer).

## Target Files
- `src/saarthi/cli.py` — Update `spec_app`, `skill_app`, `hook_app` (`no_args_is_help=True`), add `--version`/`-V` callback via `importlib.metadata`, fix help/output strings, enforce `--langsmith`/`--local` mutual exclusion, add shared config/error-handling helpers across all 11 commands, mask error/reason outputs, and return exit code `1` for missing/invalid `evals.yaml`.
- `src/saarthi/specs.py` — Add `SpecError` and `validate_safe_name()`, track `created_files`/`existing_files` in `SpecBundle`, and require existing bundle + `spec.md` in `approve_spec()`.
- `src/saarthi/sync.py` — Define `SUPPORTED_ADAPTERS` and `SyncResult` so `sync_workspace()` reports rendered vs skipped adapters.
- `src/saarthi/guards/git_utils.py` — Route `get_changed_files()` and `get_diff_stats()` through `ensure_git_repo()` / `_run_git_text()` so non-Git directories, missing `git`, and unborn `HEAD` raise `GitRepoError`.
- `src/saarthi/telemetry/local_sink.py` — Validate JSONL record types and required schema fields (`passed`, `files_changed`, `lines_changed`) in `summarize_metrics()`.
- `tests/test_cli.py` — Add CLI unit/integration tests covering help menus, version flags, option/input validation, non-traceback error handling, PII masking, and exit codes.
- `pyproject.toml` — Exclude `*.md` files from Ruff checking/formatting via `extend-exclude = ["*.md"]`.

## 3. Data & API Contracts

### 3.1 `src/saarthi/specs.py`
```python
class SpecError(ValueError):
    """Raised when a spec/skill identifier is invalid or a spec bundle is missing."""

SAFE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

def validate_safe_name(value: str, *, label: str = "identifier") -> str: ...
```
- `validate_safe_name(value, label=...)`:
  - Rejects empty/whitespace strings, `.` / `..`, path separators (`/`, `\`), leading `.` or `-`, or characters outside `[A-Za-z0-9_-]`.
  - Raises `SpecError` with a concise message on invalid input.
- `SpecBundle`:
  ```python
  @dataclass(frozen=True)
  class SpecBundle:
      slug: str
      requirements: Path
      spec: Path
      plan: Path
      created_files: tuple[str, ...] = ()
      existing_files: tuple[str, ...] = ()
  ```
- `create_spec_bundle(specs_dir: Path, slug: str, title: str) -> SpecBundle`:
  - Validates `slug` via `validate_safe_name(slug, label="spec slug")` and verifies `(specs_dir / slug).resolve().parent == specs_dir.resolve()`.
  - Populates `created_files` and `existing_files` without overwriting existing bundle files.
- `approve_spec(specs_dir: Path, slug: str) -> None`:
  - Validates `slug` via `validate_safe_name(slug, label="spec slug")` and checks path containment.
  - Verifies `bundle_dir.is_dir()` and `(bundle_dir / "spec.md").is_file()` before updating `status: draft` -> `status: approved`; raises `SpecError` otherwise.

### 3.2 `src/saarthi/sync.py`
```python
SUPPORTED_ADAPTERS: tuple[str, ...] = ("claude", "gemini", "agy")

@dataclass(frozen=True)
class SyncResult:
    rendered: tuple[str, ...]
    skipped: tuple[str, ...]

def sync_workspace(repo_root: Path, user_harness_dir: Path | None = None) -> SyncResult: ...
```
- Renders `"claude"`, `"gemini"`, and `"agy"` when configured in `config.harness.adapters`, records `rendered`, and sets `skipped = tuple(a for a in config.harness.adapters if a not in SUPPORTED_ADAPTERS)`.
- Writes `.harness/.lock.json` via `save_lockfile(repo_root, lock)` and returns `SyncResult`.

### 3.3 `src/saarthi/guards/git_utils.py`
- Add `_run_git_text(cwd: Path, args: list[str]) -> str` wrapping `_run_git_bytes(cwd, args).decode("utf-8", errors="surrogateescape")`.
- Update `get_changed_files(cwd: Path)` and `get_diff_stats(cwd: Path, exclude_patterns: list[str] | None = None)` to use `_run_git_text(...)` instead of `subprocess.check_output(...)`.
  - Outside a Git working tree -> `GitRepoError("Not a Git repository: ...")`.
  - Missing `git` executable -> `GitRepoError("git executable not found.")`.
  - Unborn `HEAD` (non-zero `git diff ... HEAD`) -> `GitRepoError(...)`.
- In `get_diff_stats`, guard untracked file line counting (`if full_path.is_file() and not full_path.is_symlink():` with `OSError` safety).

### 3.4 `src/saarthi/telemetry/local_sink.py`
- In `summarize_metrics(metrics_path: Path) -> MetricsSummary`:
  - If `metrics_path.is_symlink() and not metrics_path.exists()`: raise `OSError(f"Broken metrics symlink at {metrics_path}")`.
  - If `not metrics_path.exists()`: return `MetricsSummary(0, 0, 0.0, 0.0, 0.0)`.
  - If `not metrics_path.is_file()`: raise `OSError(f"Metrics path is not a file: {metrics_path}")`.
  - For each parsed JSONL entry `r`:
    - Require `isinstance(r, dict)` (else raise `ValueError`).
    - Require keys `"passed"`, `"files_changed"`, `"lines_changed"` (else raise `ValueError`).
    - Require `isinstance(r["passed"], bool)` (else raise `ValueError`) and non-bool numeric values for `files_changed` and `lines_changed` (raising `TypeError`/`ValueError`).

## 4. CLI Behavior, Options & Error-Handling Contract (`src/saarthi/cli.py`)

### 4.1 Sub-App Configuration & Root Options
- `app`, `spec_app`, `skill_app`, and `hook_app` all set `no_args_is_help=True`.
- `skill_app` help string: `"Scaffold custom skills."`.
- `_get_version() -> str`: reads `importlib.metadata.version("saarthi")`, falling back to `"0.1.0"` on `importlib.metadata.PackageNotFoundError`.
- Root `@app.callback()` provides `--version` / `-V` (`is_eager=True`, callback prints `f"saarthi {_get_version()}"` and raises `typer.Exit(code=0)`).
- `version` command prints `f"saarthi {_get_version()}"` and exits `0`.

### 4.2 Shared CLI Helpers
- `_fail(message: str, code: int = 1) -> NoReturn`: echoes `mask_text(message)` to `stderr` (`err=True`) and raises `typer.Exit(code=code)`.
- `_resolve_repo(repo: Path) -> Path`: resolves `repo`; converts `OSError` via `_fail(..., code=1)`.
- `_check_config_path(config_path: Path) -> None`: fails with code `1` if `config_path` is a broken symlink (`is_symlink() and not exists()`) or exists as a non-file.
- `_load_cli_config(config_path: Path) -> HarnessConfig`: runs `_check_config_path(config_path)`, fails with code `1` if missing, and catches `(tomllib.TOMLDecodeError, ValidationError, OSError, UnicodeDecodeError)` -> `_fail(..., code=1)`.

### 4.3 Command Contracts
| Command | Arguments / Options | Output / Behavior | Error Handling (no tracebacks) |
|---|---|---|---|
| `version` | None | `saarthi <version>` | N/A |
| `init` | `--repo` | Help notes supported adapters (`claude, gemini, agy`). Validates existing config if present; otherwise writes detected config + `instructions.md`, runs `sync_workspace()`, reports initialized path + rendered/skipped adapters. | Broken config symlink, invalid TOML, `ValidationError`, `TemplateError`, `OSError`, `UnicodeDecodeError` -> `_fail(..., 1)` |
| `sync` | `--repo`, `--langsmith`, `--local` | Help notes supported adapters (`claude, gemini, agy`). Rejects `--langsmith` + `--local` together BEFORE mutating config. Prints rendered adapters and notes skipped adapters (e.g., `codex`). | `--langsmith` + `--local` -> `_fail(..., 2)`. Missing/invalid config, `TemplateError`, `OSError` -> `_fail(..., 1)` |
| `spec new` | `slug`, `--title/-t`, `--repo` | Validates `slug` via `validate_safe_name`. Reports whether files were created, already existed, or partially updated. | `SpecError`, missing/invalid config, `OSError` -> `_fail(..., 1)` |
| `spec approve` | `slug`, `--repo` | Validates `slug` and verifies bundle + `spec.md` exist before printing `Approved spec '<slug>'`. | `SpecError` (invalid slug or missing bundle), missing/invalid config, `OSError` -> `_fail(..., 1)` |
| `skill new` | `name`, `--repo` | Validates `name` via `validate_safe_name` + containment under `.harness/skills`. Reports created vs already existing and instructs user to add `name` to `enabled` under `[skills]` in `.harness/harness.toml` and run `saarthi sync`. | `SpecError`, broken symlink/non-file target, `OSError` -> `_fail(..., 1)` |
| `hook install` | `--repo`, `--force` | Installs `.harness`-compatible pre-commit hook via `install_pre_commit_hook`. | `(HookError, GitRepoError, OSError)` -> `_fail(..., 1)` |
| `hook uninstall` | `--repo`, `--force` | Removes Saarthi-managed hook (`0` even if absent). | `(HookError, GitRepoError, OSError)` -> `_fail(..., 1)` |
| `verify` | `--repo`, `--staged` | Broken config symlink -> `1`. Missing `.harness/harness.toml` -> skips with message and exits `0`. Runs `run_all_guards`; emits telemetry best-effort. Gate failure -> `_fail(verdict.reason, 2)`. | `(GitRepoError, OSError)` / config error -> `_fail(..., 1)`. Telemetry errors `(OSError, ValueError, urllib.error.URLError, http.client.HTTPException, TimeoutError)` warn to `stderr` via `mask_text()` without overriding verdict exit code (`0` or `2`). |
| `stats` | `--repo` | Prints summary from `summarize_metrics`. | Missing/invalid config, broken symlink, `(json.JSONDecodeError, ValueError, TypeError, OSError, UnicodeDecodeError)` -> `_fail(..., 1)` |
| `eval` | `--repo`, `--evals-file`, `--agent-cmd` | Loads `.harness/harness.toml` upfront; verifies `evals.yaml` exists and is a file; runs `load_eval_suite` + `run_eval_suite`; prints per-task status with `mask_text(item.verdict.reason)`. | Missing/invalid config or `evals.yaml`, `(yaml.YAMLError, ValidationError, tomllib.TOMLDecodeError, GitRepoError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, OSError, UnicodeDecodeError)` -> `_fail(..., 1)`. Benchmark failure (`passed < total`) -> exit `2`. |

### 4.4 Exit Code Contract
- `0`: Success; no-args help on `app`/`spec_app`/`skill_app`/`hook_app`; `verify` skipped when `.harness/harness.toml` is absent; `hook uninstall` when no hook exists.
- `1`: Operational, configuration, validation (`slug`/`name`, missing `evals.yaml`, invalid YAML/TOML/JSONL/Pydantic), filesystem (`OSError`, broken symlinks), Git repository (`GitRepoError`, `CalledProcessError`), missing executable (`FileNotFoundError`), or agent timeout (`TimeoutExpired`).
- `2`: Verification gate failure (`verify`), benchmark failure (`eval` when `report.passed < report.total`), conflicting `--langsmith --local` flags on `sync`, or Typer/Click CLI syntax/usage errors.

## 5. Zero-PII & Security Rules
1. Preserve `install_pii_masking()` at module initialization in `src/saarthi/cli.py`.
2. Route all CLI `stderr` error messages (`_fail`), telemetry warning messages in `verify`, and task failure reasons in `eval` through `mask_text()` so emails, SSNs, phone numbers, JWTs, private keys, and API tokens are redacted (`[REDACTED]`).
3. Enforce `validate_safe_name()` (`^[A-Za-z0-9][A-Za-z0-9_-]*$`) plus `.resolve().parent` containment checks on `spec new`, `spec approve`, and `skill new` to block path traversal (`..`, `/`, `\`) and hidden/flag-like names.
4. Detect and fail closed on broken symlinks for `.harness/harness.toml`, `metrics.jsonl`, `evals.yaml`, and custom skill templates.
5. Never read, grep, log, or echo `.env*`, keys, secrets, or raw PII in application code or tests.

## 6. Verification Matrix

| Requirement / AC | Scenario | Expected Result | Test Case (`tests/test_cli.py`) |
|---|---|---|---|
| FR-1.1, AC-1 | Invoke `saarthi`, `saarthi spec`, `saarthi skill`, `saarthi hook` with no args | Exit `0`, renders group help without `Missing command` | `test_cli_groups_show_help_with_no_args` |
| FR-1.2, AC-2 | Invoke `saarthi --version`, `saarthi -V`, `saarthi version` | Exit `0`, consistent `saarthi <version>` output | `test_cli_version_command_and_flags` |
| FR-1.3, AC-3 | Inspect `skill --help`, `skill new` output, `sync --help` & `sync` output | Accurate skill help; `[skills]` `enabled` hint; `claude, gemini, agy` & skipped `codex` notice | `test_cli_help_and_output_accuracy` |
| FR-2.1, AC-4 | Run `saarthi sync --langsmith --local` | Exit `2`, `stderr` error, no traceback, config unchanged | `test_cli_sync_conflicting_flags_rejected` |
| FR-2.2, AC-4 | Run `saarthi spec approve missing` | Exit `1`, `stderr` error, no traceback | `test_cli_spec_approve_missing_fails` |
| FR-2.3, AC-4 | Run `spec new`/`skill new` with invalid names (`../x`, `a/b`, `""`) and twice with valid name | Invalid -> exit `1`, no traceback; repeat -> reports already existed | `test_cli_spec_and_skill_validation_and_idempotency` |
| FR-3.1, AC-4 | Missing/broken-symlink/malformed/invalid-schema `harness.toml` on `sync`, `spec`, `stats`, `eval`, `verify` | Exit `1` (except missing config on `verify` -> `0`), `stderr` error, no traceback | `test_cli_config_errors_no_traceback` |
| FR-3.2, AC-4 | `saarthi init` with broken config symlink, invalid TOML, or `sync_workspace` failure | Exit `1`, `stderr` error, no traceback | `test_cli_init_resilience` |
| FR-3.3, AC-4 | `saarthi verify` (unstaged) on non-Git dir, unborn `HEAD`, missing `git`; telemetry write/network failure | Git/env errors -> exit `1` no traceback; telemetry error -> masked warning, preserves `0`/`2` verdict | `test_cli_verify_resilience_and_telemetry_errors` |
| FR-3.4, AC-4 | `saarthi stats` with corrupted JSONL, missing schema fields, non-dict JSON, unreadable file | Exit `1`, `stderr` error, no traceback | `test_cli_stats_resilience` |
| FR-3.5, FR-4, AC-4, AC-5 | `saarthi eval` with missing `evals.yaml`, invalid YAML, bad schema, missing executable, timeout, `CalledProcessError`, and failing task | Operational/input errors -> exit `1` no traceback; task fail (`0/1 passed`) -> exit `2` | `test_cli_eval_resilience_and_exit_codes` |
| Zero-PII | CLI error/warning/eval reason containing email or API token | Output contains `[REDACTED]`, never raw PII/token | `test_cli_masks_pii_in_errors_and_warnings` |
