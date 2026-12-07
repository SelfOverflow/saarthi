---
status: approved
---
# Implementation Plan: Staged Pre-Commit Verification

Each milestone below follows strict Red-Green-Refactor TDD, modifies **at most 2 files** from the approved `spec.md` Target Files allowlist, and ends with an exact verification command.

---

## Milestone 1: `[hooks.pre_commit]` Configuration Models
- **Target Files (2)**:
  - `tests/test_config.py`
  - `src/saarthi/config.py`
- **Red**:
  - Add tests in `tests/test_config.py` verifying:
    - `HarnessConfig().hooks.pre_commit.run_lint is True` and `run_tests is True` by default.
    - TOML roundtrip via `save_config` / `load_config` with `[hooks.pre_commit]` (`run_lint = true`, `run_tests = false`) preserves values (**FR-6**, **CFG-1**).
    - Loading a TOML file that omits `[hooks]` succeeds cleanly with backwards-compatible defaults (**CFG-1**).
  - Run `uv run pytest tests/test_config.py` and confirm failure (`AttributeError` / missing `hooks` attribute).
- **Green**:
  - In `src/saarthi/config.py`, add `PreCommitHookConfig(BaseModel)` (`run_lint: bool = True`, `run_tests: bool = True`) and `HooksConfig(BaseModel)` (`pre_commit: PreCommitHookConfig = Field(default_factory=PreCommitHookConfig)`).
  - Add `hooks: HooksConfig = Field(default_factory=HooksConfig)` to `HarnessConfig`.
- **Refactor**:
  - Ensure model docstrings/field defaults match existing Pydantic models in `src/saarthi/config.py`.
- **Verify**:
  - `uv run pytest tests/test_config.py`

---

## Milestone 2: Staged Git Index Inspection & Shared Glob Matching
- **Target Files (2)**:
  - `tests/test_guards.py`
  - `src/saarthi/guards/git_utils.py`
- **Red**:
  - Add tests in `tests/test_guards.py` covering:
    - `ensure_git_repo` raises `GitRepoError` outside a Git repo (**FM-3**).
    - `matches_any` matches recursive `**/` globs (`**/*.pem`, `**/secrets/**`, `**/*.log`), root `.env*`, and trailing-slash directory prefixes (`docs/`).
    - `get_staged_changes` & `get_staged_files` list only staged changes (ignoring unstaged/untracked edits, **FR-4**), work on unborn `HEAD` (**EC-2**), preserve spaces/special characters via `-z`, handle staged deletions (`status == "D"`), and parse staged renames (`status == "R"`, `old_path`, destination `path`, **EC-3**).
    - `get_staged_diff_stats` computes `(files_changed, lines_changed)` from `git diff --cached --numstat -z`, works on unborn `HEAD` (**EC-2**), excludes `.harness/**` and `exclude_patterns`, handles rename records, and counts binary `-\t-\t` rows in `files_changed` without crashing (**EC-4**).
    - `read_staged_blob` returns exact index bytes (`git show :<path>`) independent of working-tree edits (**EC-1**), and returns `None` for deleted/missing blobs (**EC-3**).
  - Run `uv run pytest tests/test_guards.py` and confirm failure (`ImportError` for new symbols).
- **Green**:
  - In `src/saarthi/guards/git_utils.py`, implement `GitRepoError`, `StagedChange`, `matches_any` (using `PurePosixPath(path).full_match(pat)`, `fnmatch`, and trailing-slash prefix matching), `ensure_git_repo`, `get_staged_changes`, `get_staged_files`, `get_staged_diff_stats`, and `read_staged_blob`.
- **Refactor**:
  - Extract a shared NUL-delimited record parser / `_is_excluded` helper using `matches_any` so `get_diff_stats` and `get_staged_diff_stats` stay clean and concise.
- **Verify**:
  - `uv run pytest tests/test_guards.py`

---

## Milestone 3: Index-Only Privacy, Secret & Scoped Log Guard
- **Target Files (2)**:
  - `tests/test_guards.py`
  - `src/saarthi/guards/privacy_guard.py`
- **Red**:
  - Add tests in `tests/test_guards.py` for `check_privacy_and_logs(..., staged=True, staged_changes=...)`:
    - **Partial staging (EC-1)**: unstaged secret in working tree passes when staged blob is clean; staged secret in index is blocked via `read_staged_blob` even after working copy is cleaned.
    - **Blob secret & AST scan (SEC-2)**: staged Markdown/exempt file with `SECRET_DIFF_PATTERN` and staged `.py` file with `logger.info(..., patient_id)` leak are blocked.
    - **Deletions & binaries (EC-3, EC-4)**: staged deletion (`status == "D"`) and binary blob (`b"\x00"` / non-UTF-8 bytes) do not crash scanning.
    - **Scoped `scan_existing_logs` (SEC-3, SEC-4)**: unstaged `.harness/metrics.jsonl` or `.gemini/dev.log` containing mock PII does NOT fail staged scan, whereas a staged `.log` matching `security.log_globs` containing mock PII DOES fail; failure reason reports path/category only and never echoes raw secrets/PII.
  - Run `uv run pytest tests/test_guards.py` and confirm failure (`TypeError` on unexpected `staged`/`staged_changes` kwargs).
- **Green**:
  - Extend `check_privacy_and_logs` in `src/saarthi/guards/privacy_guard.py` with `*, staged: bool = False, staged_changes: list[StagedChange] | None = None`:
    - When `staged=True`, iterate non-deleted `staged_changes` (falling back to `get_staged_changes(cwd)` if `None`), read bytes via `read_staged_blob`, skip `None` or binary blobs (`b"\x00" in raw`), decode with `errors="ignore"`, and run `SECRET_DIFF_PATTERN` + `_find_python_log_leaks`.
    - When `staged=True` and `security.scan_existing_logs` is `True`, scan only non-deleted staged blobs whose path satisfies `matches_any(rel, security.log_globs)` against `TEXT_REDACTION_PATTERNS`.
- **Refactor**:
  - Extract shared `_scan_text_content` / `_has_redaction_leak` helpers in `src/saarthi/guards/privacy_guard.py` so working-tree and staged paths share regex/AST logic without duplication.
- **Verify**:
  - `uv run pytest tests/test_guards.py`

---

## Milestone 4: Staged Guard Runner (`run_all_guards(..., staged=True)`)
- **Target Files (2)**:
  - `tests/test_guards.py`
  - `src/saarthi/guards/runner.py`
- **Red**:
  - Add tests in `tests/test_guards.py` for `run_all_guards(cwd, cfg, staged=True)`:
    - Empty staged index returns `GateVerdict(passed=True)` even with dirty/untracked working tree (**EC-5**).
    - **Gate 0 hard-block (SEC-1)**: staged non-deleted `.env`, `secrets/key.txt`, or `cert.pem` fails with `[privacy-gate]` even when `require_approved_spec=False`, matched by `workflow.exempt_paths`, or declared in `Target Files`; staged deletion of a blocked path is not blocked by Gate 0.
    - **Gates 1–4 parity (FR-4, FR-5, EC-2, EC-3, EC-4)**: ignores unstaged/untracked violations, enforces approved spec & `Target Files` (including staged deletions and rename destination paths), enforces `protected_paths`, `max_files`, and `max_lines` via `get_staged_diff_stats`, runs `check_privacy_and_logs(..., staged=True, staged_changes=...)`, runs path-scoped `[[commands]]` respecting `config.hooks.pre_commit.run_lint` / `run_tests` (**FR-6**, **CFG-1**), and redacts sensitive substrings in `GateVerdict.reason` via `mask_text` (**SEC-4**).
  - Run `uv run pytest tests/test_guards.py` and confirm failure (`TypeError` on `staged=True`).
- **Green**:
  - Update `run_all_guards(cwd: Path, config: HarnessConfig, *, staged: bool = False) -> GateVerdict` in `src/saarthi/guards/runner.py`:
    - Replace local `_matches_any` with `matches_any` imported from `saarthi.guards.git_utils`.
    - In `staged=True` mode: fetch `staged_changes = get_staged_changes(cwd)` (short-circuit `GateVerdict(passed=True)` if empty), enforce Gate 0 `security.blocked_paths` on non-deleted staged files before Gate 1, compute `files_count, lines_count` via `get_staged_diff_stats`, evaluate Gates 1–3 using staged paths/changes, gate `profile.lint` / `profile.test` on `config.hooks.pre_commit.run_lint` / `run_tests`, and wrap failure `reason` with `mask_text(...)`.
- **Refactor**:
  - Keep shared Gate 1–4 flow parameterized by `changed`, `files_count`, `lines_count`, `staged_changes`, `run_lint`, and `run_tests` to avoid duplicating gate logic between working-tree and staged modes.
- **Verify**:
  - `uv run pytest tests/test_guards.py`

---

## Milestone 5: Git Pre-Commit Hook Management (`src/saarthi/hooks.py`)
- **Target Files (2)**:
  - `tests/test_hooks.py`
  - `src/saarthi/hooks.py`
- **Red**:
  - Create `tests/test_hooks.py` with tests for `resolve_pre_commit_hook_path`, `install_pre_commit_hook`, and `uninstall_pre_commit_hook`:
    - Resolves `.git/hooks/pre-commit`, Git worktree hook paths, and relative/absolute `core.hooksPath` (**FR-2**).
    - Raises `HookError` outside a Git repo or when `git` is unavailable (**FM-3**).
    - `install_pre_commit_hook` writes executable (`0o755`) script containing `SAARTHI_HOOK_MARKER` and `exec saarthi verify --staged`; raises `HookError` if a non-Saarthi hook/symlink exists without `force=True`, and overwrites when `force=True` (**FR-2**, **FM-2**).
    - `uninstall_pre_commit_hook` returns `None` if missing (**FR-3**), unlinks Saarthi-managed hook, raises `HookError` on foreign hook without `force=True`, and removes when `force=True` (**FM-2**).
  - Run `uv run pytest tests/test_hooks.py` and confirm failure (`ModuleNotFoundError: No module named 'saarthi.hooks'`).
- **Green**:
  - Create `src/saarthi/hooks.py` implementing `SAARTHI_HOOK_MARKER`, `PRE_COMMIT_HOOK_SCRIPT`, `HookError`, `resolve_pre_commit_hook_path`, `install_pre_commit_hook`, and `uninstall_pre_commit_hook` (calling `ensure_git_repo` and wrapping `GitRepoError` into `HookError`).
- **Refactor**:
  - Extract a small `_is_saarthi_managed_hook(hook_path: Path) -> bool` helper shared by install and uninstall.
- **Verify**:
  - `uv run pytest tests/test_hooks.py`

---

## Milestone 6: Telemetry `mode` Tagging — Local JSONL Sink
- **Target Files (2)**:
  - `tests/test_telemetry.py`
  - `src/saarthi/telemetry/local_sink.py`
- **Red**:
  - Add tests in `tests/test_telemetry.py` verifying:
    - `record_local_metric(..., mode="staged")` writes `"mode": "staged"` to `.harness/metrics.jsonl` (and defaults to `"working_tree"`), with sensitive fields/text masked via `mask_dict` (**TEL-1**, **SEC-4**).
    - `summarize_metrics` successfully aggregates mixed `.harness/metrics.jsonl` containing historical entries (without `"mode"`), `"working_tree"` entries, and `"staged"` entries (**TEL-1**).
  - Run `uv run pytest tests/test_telemetry.py` and confirm failure (`TypeError` on `mode` argument).
- **Green**:
  - Update `record_local_metric` in `src/saarthi/telemetry/local_sink.py` to accept `mode: str = "working_tree"` and include `"mode": mode` in `raw_event`.
- **Refactor**:
  - Confirm `summarize_metrics` uses `.get(...)` safely and docstrings accurately describe the new parameter.
- **Verify**:
  - `uv run pytest tests/test_telemetry.py`

---

## Milestone 7: Telemetry `mode` Routing & LangSmith Attribute Propagation
- **Target Files (2)**:
  - `tests/test_telemetry.py`
  - `src/saarthi/telemetry/router.py`
- **Red**:
  - Add tests in `tests/test_telemetry.py` calling `emit_verification_telemetry(..., mode="staged")` in local and LangSmith modes (mocking `urllib.request.urlopen`), asserting `"mode": "staged"` in `.harness/metrics.jsonl` and `saarthi.mode == "staged"` in OTLP span attributes with PII masked (**TEL-1**, **SEC-4**).
  - Run `uv run pytest tests/test_telemetry.py` and confirm failure (`TypeError` on `mode` argument).
- **Green**:
  - Update `emit_verification_telemetry` in `src/saarthi/telemetry/router.py` to accept `mode: str = "working_tree"`, rename the internal `mode = config.observability.mode` variable to `obs_mode` to avoid shadowing, and pass `mode=mode` to `record_local_metric`.
- **Refactor**:
  - Verify clean parameter/variable naming in `src/saarthi/telemetry/router.py`.
- **Verify**:
  - `uv run pytest tests/test_telemetry.py`

---

## Milestone 8: CLI Integration (`saarthi verify --staged` and `saarthi hook`)
- **Target Files (2)**:
  - `tests/test_hooks.py`
  - `src/saarthi/cli.py`
- **Red**:
  - Add CLI and live `git commit` integration tests in `tests/test_hooks.py` using `CliRunner` and `subprocess` covering:
    - `saarthi verify --staged` exits `0` when `.harness/harness.toml` is missing (**FM-1**).
    - `saarthi verify --staged` exits `1` with clear stderr message outside a Git repo when config exists (**FM-3**).
    - `saarthi verify --staged` ignores unstaged/untracked failures, exits `0` on clean/valid staged index (**EC-5**, **FR-1**, **FR-4**), exits `2` with `mask_text`-redacted stderr on staged violation or `blocked_paths` (**FM-4**, **SEC-1**, **SEC-4**), and logs `"mode": "staged"` while `saarthi verify` logs `"mode": "working_tree"` (**TEL-1**).
    - `saarthi stats` succeeds over mixed staged and working-tree `.harness/metrics.jsonl` records (**TEL-1**).
    - `saarthi hook install [--repo] [--force]` and `saarthi hook uninstall [--repo] [--force]` exit codes (`0`/`1`), foreign hook conflict/force handling (**FR-2**, **FR-3**, **FM-2**, **FM-3**), and `saarthi init` / `saarthi sync` non-interference with hooks (**FR-2**).
    - End-to-end `git commit` with installed hook (with `PATH` including `Path(sys.executable).parent`) aborts with exit `2` on staged failure and succeeds when valid (**FM-4**).
  - Run `uv run pytest tests/test_hooks.py` and confirm failure (missing `--staged` option and `hook` subcommand).
- **Green**:
  - In `src/saarthi/cli.py`:
    - Create `hook_app = typer.Typer(help="Manage Git pre-commit hooks.")` and mount via `app.add_typer(hook_app, name="hook")`.
    - Implement `hook install` and `hook uninstall` with `--repo` and `--force` options, catching `HookError` and exiting `1` on stderr.
    - Add `staged: Annotated[bool, typer.Option("--staged", help="Verify staged Git index changes only")] = False` to `verify`, catch `GitRepoError` with exit `1`, pass `staged=staged` to `run_all_guards`, pass `mode="staged" if staged else "working_tree"` to `emit_verification_telemetry`, echo `mask_text(verdict.reason)` to stderr on failure (exit `2`), and print `saarthi verify (staged) passed (...)` when `--staged` succeeds.
- **Refactor**:
  - Ensure `saarthi init` and `saarthi sync` remain completely untouched regarding Git hooks and imports stay clean.
- **Verify**:
  - `uv run pytest tests/test_hooks.py`

---

## Final Quality, Lint, Typecheck & Red-Team Verification
Run the full verification suite after all milestones are complete:
1. **Full Test Suite**: `uv run pytest`
2. **Linter**: `uv run ruff check .`
3. **Strict Typecheck**: `uv run mypy`
4. **Adversarial / Security Review**: Run `/red-team` (`adversarial-breaker`) against the staged pre-commit changes to probe bypasses (partial staging, symlinks/worktrees, `blocked_paths` overrides, renames/deletions, binary blobs, and PII leakage in stderr/telemetry).
