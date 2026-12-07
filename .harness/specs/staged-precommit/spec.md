---
status: approved
---
# Technical Spec: Staged Pre-Commit Verification

## Target Files
- `src/saarthi/config.py` — Add `PreCommitHookConfig` and `HooksConfig` Pydantic models and wire `hooks` into `HarnessConfig`.
- `src/saarthi/hooks.py` — Create Git pre-commit hook management module (`HookError`, `SAARTHI_HOOK_MARKER`, `resolve_pre_commit_hook_path`, `install_pre_commit_hook`, `uninstall_pre_commit_hook`).
- `src/saarthi/guards/git_utils.py` — Add `GitRepoError`, `StagedChange`, `matches_any`, `ensure_git_repo`, `get_staged_changes`, `get_staged_diff_stats`, and `read_staged_blob` for staged index inspection.
- `src/saarthi/guards/privacy_guard.py` — Extend `check_privacy_and_logs` with `staged` and `staged_changes` support to scan staged blobs, skip deletions/binaries, and scope `scan_existing_logs` to staged `log_globs` files.
- `src/saarthi/guards/runner.py` — Extend `run_all_guards` with `staged: bool = False`, hard-block `security.blocked_paths` in staged mode, enforce `[hooks.pre_commit]` lint/test toggles, and mask `GateVerdict.reason`.
- `src/saarthi/telemetry/local_sink.py` — Add `mode: str = "working_tree"` to `record_local_metric` and emit `"mode"` in `.harness/metrics.jsonl` while keeping `summarize_metrics` backwards-compatible.
- `src/saarthi/telemetry/router.py` — Pass `mode: str = "working_tree"` through `emit_verification_telemetry` to local JSONL and LangSmith OTLP sinks.
- `src/saarthi/cli.py` — Add `--staged` flag to `saarthi verify`, add `saarthi hook install` / `saarthi hook uninstall` commands, handle `HookError` / `GitRepoError` exit codes, and tag telemetry mode.
- `src/saarthi/privacy.py` — Redact PEM private key headers and non-word-boundary API tokens in `TEXT_REDACTION_PATTERNS`.
- `tests/test_config.py` — Add tests for `HooksConfig` / `PreCommitHookConfig` defaults, TOML roundtrip, and backwards compatibility when `[hooks]` is omitted.
- `tests/test_guards.py` — Add unit/integration tests for `--staged` guards, partial staging, unborn `HEAD`, renames, deletions, binary files, `blocked_paths` hard-blocking, scoped `scan_existing_logs`, and `[hooks.pre_commit]` toggles.
- `tests/test_telemetry.py` — Add tests for `mode` (`"staged"` vs `"working_tree"`) tagging, PII redaction in telemetry, and backwards-compatible `summarize_metrics` / `saarthi stats` over mixed JSONL records.
- `tests/test_hooks.py` — Create tests for `saarthi hook install`, `saarthi hook uninstall`, `core.hooksPath` / worktree resolution, foreign hook conflicts (`--force`), `init`/`sync` non-interference, and CLI `saarthi verify --staged` exit codes.
- `tests/adversarial/test_staged_precommit_redteam.py` — Adversarial regression suite covering security and logic edge cases.

## Architecture & Design

### 1. CLI Commands (`saarthi verify --staged` and `saarthi hook`)
- **`saarthi verify [--repo PATH] [--staged]`**:
  - Consistent with existing `saarthi verify`, checks `(root / ".harness" / "harness.toml").exists()` first; if missing, echoes `"No .harness/harness.toml found; skipping verification."` and exits `0` (**FM-1**).
  - Loads `HarnessConfig` and invokes `run_all_guards(root, cfg, staged=staged)`.
  - Catches `GitRepoError` (raised when `root` is outside a Git repository or `git` is unavailable) and echoes a clear message to stderr with exit code `1` (**FM-3**).
  - Emits telemetry via `emit_verification_telemetry(..., mode="staged" if staged else "working_tree")` (**TEL-1**).
  - On `verdict.passed is False`: prints `mask_text(verdict.reason)` to stderr and exits with code `2` (**FM-4**, **SEC-4**).
  - On `verdict.passed is True`: prints summary (`saarthi verify (staged) passed (...)` when `--staged` is set) and exits `0`.
- **`saarthi hook install [--repo PATH] [--force]`** & **`saarthi hook uninstall [--repo PATH] [--force]`**:
  - Implemented as a `hook_app` Typer sub-application mounted on `app` under `"hook"`.
  - Resolves the hook target via `git rev-parse --git-path hooks/pre-commit` inside `repo.resolve()`, respecting Git worktrees and `core.hooksPath` (**FR-2**).
  - `saarthi init` and `saarthi sync` remain unchanged and never install, modify, or overwrite Git hooks (**FR-2**).
  - `hook install` checks for an existing pre-commit file/symlink: if present without `SAARTHI_HOOK_MARKER` and `not force`, raises `HookError` and exits `1` (**FM-2**). Otherwise writes the hook script and sets `0o755` executable permissions.
  - `hook uninstall` exits `0` cleanly if no hook exists (**FR-3**); if a hook exists without `SAARTHI_HOOK_MARKER` and `not force`, raises `HookError` and exits `1` (**FM-2**); otherwise unlinks the hook file.

### 2. Staged Git Index Inspection (`src/saarthi/guards/git_utils.py`)
- **Repository Validation (`ensure_git_repo`)**:
  - Runs `git rev-parse --is-inside-work-tree` in `cwd`. Catches `FileNotFoundError` and non-zero exit codes, raising `GitRepoError` with a concise message (no raw environment/command secrets).
- **Staged File Listing (`get_staged_changes`)**:
  - Runs `git diff --cached --name-status -z` (omitting `HEAD` so unborn `HEAD` repositories succeed identically against the empty tree, **EC-2**).
  - Parses NUL-delimited records so filenames with spaces or special characters are preserved unescaped:
    - Standard entries (`A`, `M`, `D`, `T`, etc.): `<status>\0<path>\0` -> `StagedChange(path=path, status=status[0])`.
    - Rename/Copy entries (`R*`, `C*`): `<status>\0<old_path>\0<new_path>\0` -> `StagedChange(path=new_path, status=status[0], old_path=old_path)` (**EC-3**).
  - Ignores unstaged modifications and untracked working-tree files (**FR-4**).
- **Staged Diff Statistics (`get_staged_diff_stats`)**:
  - Runs `git diff --cached --numstat -z` (no `HEAD` argument, supporting unborn `HEAD`, **EC-2**).
  - Parses NUL-delimited records; for rename/copy records (`added\tdeleted\t\0old_path\0new_path\0`), uses `new_path`.
  - Excludes `.harness/**` and any path matching `exclude_patterns` (`workflow.exempt_paths`).
  - Counts unique non-excluded staged files (`files_changed`) and sums `int(added) + int(deleted)` for numeric entries (`lines_changed`), safely skipping `-\t-\t` binary rows while still counting the binary file in `files_changed` (**EC-4**).
- **Staged Blob Retrieval (`read_staged_blob`)**:
  - Runs `git show :{rel_path}` in binary mode (`text=False`) to read the exact staged index blob—never reading the working-tree file on disk—so partial `git add -p` hunks are isolated from unstaged edits (**EC-1**).
  - Returns `None` when the blob cannot be read (e.g., staged deletions or submodules).
- **Shared Glob Matching (`matches_any`)**:
  - Normalizes glob matching using `PurePosixPath(path).full_match(pat)` (with `fnmatch(path, pat)` compatibility and trailing-slash directory prefix matching `pat.endswith("/") and path.startswith(pat)`).
  - Using `PurePosixPath.full_match` fixes Python `fnmatch` limitations on recursive `**/` globs (so `**/*.pem`, `**/secrets/**`, and `**/*.log` match both root-level and nested paths uniformly).

### 3. Staged Guard Execution & Precedence (`src/saarthi/guards/runner.py`)
When `run_all_guards(cwd, config, staged=True)` runs:
1. **Empty Index Short-Circuit (EC-5)**: If `get_staged_changes(cwd)` is empty, returns `GateVerdict(passed=True)` immediately.
2. **Gate 0 — Hard-Block `security.blocked_paths` (SEC-1)**:
   - Evaluates all non-deleted staged changes (`change.status != "D"`) against `config.security.blocked_paths` via `matches_any`.
   - Runs **before** Spec & Scope Gate and regardless of `workflow.exempt_paths`, `workflow.require_approved_spec`, or `Target Files` declarations.
   - Any match immediately fails with `[privacy-gate] Blocked sensitive paths cannot be staged: ...`.
3. **Gate 1 — Spec & Scope Gate**:
   - Computes `non_exempt` staged destination paths (excluding `.harness/` and `config.workflow.exempt_paths`).
   - Enforces `require_approved_spec` and `enforce_spec_file_scope` against `active_spec.target_files` (staged deletions and destination paths of renames are both evaluated, **EC-3**).
4. **Gate 2 — Minimal-Diff & Protected-Paths Gate**:
   - Evaluates all staged destination paths against `config.skills.minimal_diff.protected_paths`, and checks `files_count > max_files` and `lines_count > max_lines` from `get_staged_diff_stats`.
5. **Gate 3 — Zero-PII, Secrets & Scoped Log Gate (`check_privacy_and_logs`)**:
   - Scans staged index blobs (`read_staged_blob`) for all non-deleted staged files (including staged exempt/Markdown files) for `SECRET_DIFF_PATTERN` and (for `.py` files) Python AST `print()` / `logger.*` sensitive-identifier leaks (**SEC-2**).
   - Skips deleted files (`status == "D"`) and binary blobs (`b"\x00" in raw`), and decodes text with `errors="ignore"` so binary/non-UTF-8 files never crash (**EC-3**, **EC-4**).
   - When `security.scan_existing_logs` is `True`, scans **only staged non-deleted files** matching `security.log_globs` using their staged blob content (`TEXT_REDACTION_PATTERNS`), never scanning unstaged log files on disk (**SEC-3**).
6. **Gate 4 — Path-Scoped Language Lint & Test Gates**:
   - Matches `[[commands]]` `paths` against staged destination paths.
   - Respects `config.hooks.pre_commit.run_lint` for `profile.lint` and `config.hooks.pre_commit.run_tests` for `profile.test` (**FR-6**, **CFG-1**).
   - Executes enabled commands against `cwd` (working tree, **FR-5**) and masks captured failure snippets via `mask_text` (**SEC-4**).

### 4. `[hooks.pre_commit]` Configuration (`src/saarthi/config.py`)
- Adds `PreCommitHookConfig` (`run_lint: bool = True`, `run_tests: bool = True`) nested under `HooksConfig.pre_commit` on `HarnessConfig.hooks`.
- Defaults preserve full 4-stage gate parity when `[hooks]` is omitted from existing `.harness/harness.toml` files (**CFG-1**); teams set `run_tests = false` under `[hooks.pre_commit]` to skip slow test suites at commit time (**FR-6**).

## Contracts & Data Models

### 1. Configuration Models (`src/saarthi/config.py`)
```python
class PreCommitHookConfig(BaseModel):
    run_lint: bool = True
    run_tests: bool = True


class HooksConfig(BaseModel):
    pre_commit: PreCommitHookConfig = Field(default_factory=PreCommitHookConfig)


class HarnessConfig(BaseModel):
    harness: HarnessMeta = Field(default_factory=HarnessMeta)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    workflow: WorkflowConfig = Field(default_factory=WorkflowConfig)
    commands: list[CommandProfile] = Field(default_factory=list)
    skills: SkillsConfig = Field(default_factory=SkillsConfig)
    adversarial: AdversarialConfig = Field(default_factory=AdversarialConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    hooks: HooksConfig = Field(default_factory=HooksConfig)
```
TOML example:
```toml
[hooks.pre_commit]
run_lint = true
run_tests = false
```

### 2. Hook Management (`src/saarthi/hooks.py`)
```python
SAARTHI_HOOK_MARKER = "# saarthi-managed: pre-commit"

PRE_COMMIT_HOOK_SCRIPT = (
    "#!/usr/bin/env sh\n"
    f"{SAARTHI_HOOK_MARKER}\n"
    "set -eu\n"
    "exec saarthi verify --staged\n"
)


class HookError(RuntimeError):
    """Raised when Git hook resolution or management fails."""


def resolve_pre_commit_hook_path(repo_root: Path) -> Path: ...
def install_pre_commit_hook(repo_root: Path, *, force: bool = False) -> Path: ...
def uninstall_pre_commit_hook(repo_root: Path, *, force: bool = False) -> Path | None: ...
```
- `resolve_pre_commit_hook_path(repo_root)`: validates Git repository via `ensure_git_repo(repo_root)` (wrapping `GitRepoError` into `HookError`), runs `git rev-parse --git-path hooks/pre-commit`, and resolves relative paths against `repo_root` while preserving absolute paths (e.g., absolute `core.hooksPath`).
- `install_pre_commit_hook`: creates parent directory if needed, checks existing file/symlink for `SAARTHI_HOOK_MARKER` (raising `HookError` unless `force=True`), writes `PRE_COMMIT_HOOK_SCRIPT`, sets mode `0o755`, returns `Path`.
- `uninstall_pre_commit_hook`: returns `None` if hook path does not exist (and is not a symlink); checks content for `SAARTHI_HOOK_MARKER` (raising `HookError` unless `force=True`), unlinks hook, returns removed `Path`.

### 3. Staged Git Utilities (`src/saarthi/guards/git_utils.py`)
```python
class GitRepoError(RuntimeError):
    """Raised when Git repository checks or index commands fail."""


@dataclass(frozen=True)
class StagedChange:
    path: str
    status: str
    old_path: str | None = None


def matches_any(path: str, patterns: list[str]) -> bool: ...
def ensure_git_repo(cwd: Path) -> None: ...
def get_staged_changes(cwd: Path) -> list[StagedChange]: ...
def get_staged_files(cwd: Path) -> list[str]: ...
def get_staged_diff_stats(cwd: Path, exclude_patterns: list[str] | None = None) -> tuple[int, int]: ...
def read_staged_blob(cwd: Path, rel_path: str) -> bytes | None: ...
```

### 4. Guards & Privacy (`src/saarthi/guards/privacy_guard.py`, `src/saarthi/guards/runner.py`)
```python
def check_privacy_and_logs(
    cwd: Path,
    changed_files: list[str],
    security: SecurityConfig,
    *,
    staged: bool = False,
    staged_changes: list[StagedChange] | None = None,
) -> str | None: ...


def run_all_guards(
    cwd: Path,
    config: HarnessConfig,
    *,
    staged: bool = False,
) -> GateVerdict: ...
```

### 5. CLI Options & Exit Codes (`src/saarthi/cli.py`)
- `saarthi verify [--repo PATH] [--staged]`:
  - Exit `0`: Missing `.harness/harness.toml` (skip), empty staged index, or all enabled gates pass.
  - Exit `1`: Outside a Git repository or `git` unavailable during staged verification (`GitRepoError`).
  - Exit `2`: Any guard gate fails (`verdict.passed is False`), aborting `git commit`.
- `saarthi hook install [--repo PATH] [--force]`:
  - Exit `0`: Saarthi hook installed (or updated).
  - Exit `1`: Outside a Git repository / `git` unavailable, or existing non-Saarthi hook without `--force`.
- `saarthi hook uninstall [--repo PATH] [--force]`:
  - Exit `0`: Saarthi hook removed, or no pre-commit hook present.
  - Exit `1`: Outside a Git repository / `git` unavailable, or existing non-Saarthi hook without `--force`.

### 6. Telemetry Schema (`src/saarthi/telemetry/local_sink.py`, `src/saarthi/telemetry/router.py`)
```python
def record_local_metric(
    repo_root: Path,
    config: HarnessConfig,
    verdict: GateVerdict,
    duration_ms: int,
    mode: str = "working_tree",
) -> dict[str, Any]: ...


def emit_verification_telemetry(
    repo_root: Path,
    config: HarnessConfig,
    verdict: GateVerdict,
    duration_ms: int,
    mode: str = "working_tree",
) -> None: ...
```
JSONL record schema (written to `.harness/metrics.jsonl` after `mask_dict`):
```json
{
  "duration_ms": 42,
  "files_changed": 1,
  "lines_changed": 12,
  "mode": "staged",
  "passed": true,
  "reason": "",
  "spec_slug": "staged-precommit",
  "timestamp": "2026-12-07T15:32:22+00:00"
}
```
- `mode` values emitted by CLI: `"staged"` when `--staged` is passed, `"working_tree"` otherwise.
- `summarize_metrics(metrics_path)` continues reading records via `.get(...)` without requiring `"mode"`, maintaining full backwards compatibility with historical JSONL entries.
- `export_langsmith_otlp_span` forwards all keys of `sanitized_event` as `saarthi.<key>` span attributes, automatically tagging `saarthi.mode`.

## Zero-PII & Security Rules
- **SEC-1 (`blocked_paths` Hard-Block)**: In `--staged` mode, any non-deleted staged file matching `config.security.blocked_paths` is blocked with exit code `2`, overriding `workflow.exempt_paths`, `Target Files`, and `workflow.require_approved_spec = false`.
- **SEC-2 (Index-Only Blob Scanning)**: Staged verification reads content exclusively from the Git index (`git show :<path>`), never from the working tree on disk, preventing partially staged secrets or PII from slipping past disk mismatches. All non-deleted staged files—including exempt/Markdown files—are scanned for `SECRET_DIFF_PATTERN`, and `.py` files are AST-scanned for `print()` / `logger.*` sensitive identifiers.
- **SEC-3 (Scoped `scan_existing_logs`)**: When `staged=True` and `security.scan_existing_logs` is `True`, only staged non-deleted files matching `security.log_globs` are scanned via staged blobs; unstaged workspace logs (e.g., `.harness/metrics.jsonl`, `.gemini/*.log`) are never inspected in `--staged` mode.
- **SEC-4 (Redacted Output & Telemetry)**:
  - `check_privacy_and_logs` reports only relative file path, line number, and category/identifier name—never raw matched secrets, tokens, or PII values.
  - `run_all_guards` applies `saarthi.privacy.mask_text` to `GateVerdict.reason` across all gates (including captured lint/test command output snippets).
  - `cli.py` applies `mask_text` to stderr output, and `record_local_metric` / `export_langsmith_otlp_span` mask payloads via `saarthi.privacy.mask_dict(..., sensitive_fields=set(config.security.sensitive_fields))`.
  - No `.env*`, private keys, or unmasked PII fixtures may be read directly outside sanitized test fixtures.

## Verification Matrix

| Req ID | Scenario / Test Case | Expected Outcome | Target Test File |
| :--- | :--- | :--- | :--- |
| FR-1, FR-4 | Staged change passes while unrelated unstaged & untracked files fail scope/secret checks | `saarthi verify --staged` ignores unstaged/untracked files and exits `0`; `saarthi verify` fails | `tests/test_hooks.py`, `tests/test_guards.py` |
| FR-2 | `saarthi hook install` in normal repo, worktree, and custom `core.hooksPath` | Writes executable (`0o755`) `pre-commit` containing `SAARTHI_HOOK_MARKER` and `saarthi verify --staged`; `init`/`sync` do not create/overwrite hooks | `tests/test_hooks.py` |
| FR-3 | `saarthi hook uninstall` on Saarthi hook and when no hook exists | Removes Saarthi-managed hook (exit `0`); exits `0` with info message if missing | `tests/test_hooks.py` |
| FR-5 | All 4 gates in `--staged` mode (spec/scope, minimal-diff/protected, privacy, lint+test) | Each gate blocks violating staged changes with exit `2` and expected gate prefix | `tests/test_guards.py`, `tests/test_hooks.py` |
| FR-6, CFG-1 | `[hooks.pre_commit]` with `run_tests = false`, `run_lint = true`, plus omitted `[hooks]` backwards compatibility | Omitted `[hooks]` defaults both to `True`; `run_tests = false` skips `profile.test` in staged mode while keeping `profile.lint` active | `tests/test_config.py`, `tests/test_guards.py` |
| EC-1 | Partial staging (`git add -p` / index differs from working tree): (a) secret unstaged only, (b) secret staged only | (a) `--staged` passes; (b) `--staged` blocks using `git show :path` even after working copy is cleaned | `tests/test_guards.py` |
| EC-2 | Unborn `HEAD` (fresh `git init`, zero commits, staged valid/invalid file) | `saarthi verify --staged` inspects index and stats without failing on missing `HEAD` | `tests/test_guards.py` |
| EC-3 | Staged deletion (`git rm`) and staged rename (`git mv`) to/from `Target Files` & `blocked_paths` | Deletion counted in diff stats and skipped by blob scanner without error; rename validates destination path and scans destination blob | `tests/test_guards.py` |
| EC-4 | Binary staged file (NUL bytes / invalid UTF-8) | Does not crash decoding; still enforced against `Target Files`, `protected_paths`, and `blocked_paths` | `tests/test_guards.py` |
| EC-5 | Clean staged index (nothing staged, even with dirty working tree) | `saarthi verify --staged` returns `GateVerdict(passed=True)` and exits `0` | `tests/test_guards.py`, `tests/test_hooks.py` |
| FM-1 | Repo missing `.harness/harness.toml` | `saarthi verify --staged` skips verification and exits `0` | `tests/test_hooks.py` |
| FM-2 | Existing non-Saarthi `pre-commit` hook during `install` / `uninstall` with and without `--force` | Refuses overwrite/delete with non-zero exit without `--force`; succeeds when `--force` is passed | `tests/test_hooks.py` |
| FM-3 | Outside Git repo or missing `git` for `hook install`, `hook uninstall`, and `verify --staged` (with config) | Fails cleanly with clear stderr error and non-zero exit (`1`) | `tests/test_hooks.py` |
| FM-4 | Guard failure on `saarthi verify --staged` and live `git commit` with installed hook | Exits `2` and aborts `git commit` | `tests/test_hooks.py` |
| SEC-1 | Staged `.env`, `secrets/key.txt`, `cert.pem` with `require_approved_spec=false`, in `exempt_paths`, or in `Target Files` | Hard-blocked by `[privacy-gate]` with exit code `2` | `tests/test_guards.py`, `tests/test_hooks.py` |
| SEC-2 | Hardcoded secret in staged Markdown/exempt file and AST PII `logger.info` leak in staged `.py` | Blocked via `git show :<path>` blob scan | `tests/test_guards.py` |
| SEC-3 | Unstaged `.harness/metrics.jsonl` or `.gemini/dev.log` containing mock PII vs staged `.log` with mock PII | Unstaged log does NOT block `--staged`; staged `.log` matching `log_globs` IS blocked | `tests/test_guards.py` |
| SEC-4 | Failing test/lint output or reason containing email/token/SSN | `GateVerdict.reason`, stderr output, and `.harness/metrics.jsonl` replace raw PII/secrets with `[REDACTED]` | `tests/test_guards.py`, `tests/test_telemetry.py` |
| TEL-1 | Mixed historical (no `mode`) + `"working_tree"` + `"staged"` records in `.harness/metrics.jsonl` | Records `"mode"` accurately, masks payloads, and `summarize_metrics` / `saarthi stats` succeed without error | `tests/test_telemetry.py` |
