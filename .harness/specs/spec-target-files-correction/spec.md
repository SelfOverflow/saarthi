---
status: completed
---
# Technical Spec: Correct list of Target files in spec.md

## Target Files
- `src/saarthi/specs.py`
- `src/saarthi/cli.py`
- `src/saarthi/guards/runner.py`
- `tests/test_specs.py`
- `tests/test_guards.py`
- `tests/test_cli.py`
- `tests/test_adapters.py`

## Data/API Contracts & Architecture

### 1. Clean `spec.md` Scaffold (`src/saarthi/specs.py`)
Update `create_spec_bundle(specs_dir: Path, slug: str, title: str) -> SpecBundle` so `spec.md` is initialized with an empty `## Target Files` heading and no hardcoded directory entries (`src/saarthi/`, `tests/`):

```python
f"---\nstatus: draft\n---\n# Technical Spec: {title}\n\n## Target Files\n"
```

- Existing `SpecBundle` fields, return behavior, and idempotent `created_files` / `existing_files` semantics remain unchanged.
- No backward-compatibility toggle is added to `WorkflowConfig` or `.harness/harness.toml`.

### 2. Shared Target-Files Validation Contracts (`src/saarthi/specs.py`)
Centralize all `## Target Files` parsing, placeholder detection, path-safety checks, symlink-escape checks, and blocked/protected policy enforcement in `src/saarthi/specs.py` so `approve_spec()` and `run_all_guards()` share a single implementation with zero duplicated validation logic.

```python
@dataclass(frozen=True)
class TargetFilesValidationResult:
    """Result of validating a spec's `## Target Files` entries and policies."""

    targets: tuple[str, ...]
    violations: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.violations
```

```python
def validate_target_file_entries(
    targets: Sequence[str],
    *,
    repo_root: Path | None = None,
    blocked_paths: Sequence[str] | None = None,
    protected_paths: Sequence[str] | None = None,
) -> tuple[str, ...]:
    """Validate extracted target file entries and return masked gate-tagged violation strings."""
```

```python
def validate_spec_target_files(
    spec_text: str,
    *,
    repo_root: Path | None = None,
    blocked_paths: Sequence[str] | None = None,
    protected_paths: Sequence[str] | None = None,
) -> TargetFilesValidationResult:
    """Validate `## Target Files` presence, non-emptiness, placeholders, and path/security policies."""
```

#### Validation Rules
1. **Default Policy Resolution**:
   - When `blocked_paths is None`, default to `SecurityConfig().blocked_paths` from `src/saarthi/config.py`.
   - When `protected_paths is None`, default to `MinimalDiffConfig().protected_paths` from `src/saarthi/config.py`.
   - Both sequences are converted to `list[str]` when passed to `matches_any()` (`src/saarthi/guards/git_utils.py`).
2. **Section Presence & Non-Emptiness**:
   - Check heading presence with `extract_section_lines(spec_text, r"Target Files\b", stop_at_max_level=2)`. If `None`, return violation `"[spec-gate] Missing '## Target Files' section in spec.md."`.
   - Extract entries via `extract_target_files(spec_text)` (preserving existing support for annotated bullets such as `- \`src/foo.py\` — modify` / `- \`src/foo.py\` (create)` and Markdown table rows).
   - If `targets` is empty (blank lines, prose/comments only, or empty table), return violation `"[spec-gate] '## Target Files' section in spec.md must declare at least one target entry."`.
3. **Unreplaced Placeholder Rejection**:
   Reject any extracted entry that matches placeholder tokens:
   - Contains `<` or `>` (e.g., `<path/to/file>`, `<slug>`).
   - Case-insensitive exact match in `{"...", "todo", "tbd", "placeholder", "none", "n/a"}`.
   - Starts with `path/to/` (case-insensitive, e.g., `path/to/file.py`).
   - Violation tag: `"[spec-gate] Unreplaced placeholder in '## Target Files': '<entry>'"`.
4. **Path Syntax & Traversal Rejection**:
   Reject any entry failing relative POSIX path safety:
   - Empty/whitespace-only, contains null byte (`\x00`), CR/LF, or control characters.
   - Absolute path (`entry.startswith("/")`, `PurePosixPath(entry).is_absolute()`, or Windows drive prefix matching `^[A-Za-z]:`).
   - Contains backslash (`"\\" in entry`).
   - Standalone `.` or `..`, or any `".."` segment in `entry.split("/")` or `PurePosixPath(entry).parts`.
   - Violation tag: `"[spec-gate] Unsafe or invalid target path in '## Target Files': '<entry>'"`.
5. **Symlink-Escape & Broken-Symlink Rejection** (when `repo_root is not None`):
   - Resolve `root_resolved = repo_root.resolve()`.
   - Determine the non-glob literal prefix components of `entry` (all leading path segments before any segment containing `*`, `?`, or `[`).
   - Walk each prefix path `candidate` from `repo_root` downward:
     - If `candidate.is_symlink()` and not `candidate.exists()`: reject as broken symlink (`"[spec-gate] Target path references broken symlink in '## Target Files': '<entry>'"`).
     - If `candidate.exists()` or `candidate.is_symlink()`: resolve `candidate.resolve()` and reject if `not resolved.is_relative_to(root_resolved)` (`"[spec-gate] Target path escapes repository root via symlink: '<entry>'"`).
   - If there are no glob segments, also check `(repo_root / entry).resolve().is_relative_to(root_resolved)`.
   - Catch `(OSError, RuntimeError)` during any filesystem/symlink check and convert into a controlled `"[spec-gate] Invalid or unresolvable target path in '## Target Files': '<entry>'"` violation (never an unhandled traceback).
6. **Blocked & Protected Policy Matching**:
   - Normalize `probe_target = entry.rstrip("/")` for matching; if `entry.endswith("/")` (or `repo_root is not None` and `(repo_root / probe_target).is_dir()`), also evaluate `f"{probe_target}/__probe__"` with `matches_any()` so trailing-slash directory entries like `secrets/` or `migrations/` cannot bypass glob rules such as `**/secrets/**` or `migrations/**`.
   - If `matches_any(...)` hits `blocked_paths`: record `"[privacy-gate] Target path matches blocked security policy: '<entry>'"`.
   - Else if `matches_any(...)` hits `protected_paths`: record `"[spec-gate] Target path matches protected path policy: '<entry>'"`.
7. **Diagnostic Masking**:
   - Pass every violation string through `mask_text()` (`src/saarthi/privacy.py`) before returning from `validate_target_file_entries()` / `validate_spec_target_files()`.

### 3. `approve_spec` & `cli.py` Contract
Update `approve_spec` in `src/saarthi/specs.py`:

```python
def approve_spec(
    specs_dir: Path,
    slug: str,
    *,
    repo_root: Path | None = None,
    blocked_paths: Sequence[str] | None = None,
    protected_paths: Sequence[str] | None = None,
) -> None:
```

- Behavior:
  1. Resolve `bundle_dir = _resolve_bundle_dir(specs_dir, slug)` and verify `bundle_dir.is_dir()`.
  2. Verify `spec_path = bundle_dir / "spec.md"` is a regular file (not a broken symlink, not a directory) whose resolved path stays within `bundle_dir.resolve()`; otherwise raise `SpecError` (masked via `mask_text()`).
  3. Determine `effective_root`: `repo_root` if provided, else `specs_dir.parent.parent` when `specs_dir.parent.name == ".harness"`, else `specs_dir.parent`.
  4. Read `spec_text = spec_path.read_text(encoding="utf-8")` (converting `OSError` / `UnicodeDecodeError` into `SpecError(mask_text(...))`).
  5. Run `result = validate_spec_target_files(spec_text, repo_root=effective_root, blocked_paths=blocked_paths, protected_paths=protected_paths)`.
  6. If `not result.passed`: raise `SpecError("\n".join(result.violations))` **before** modifying any file in `bundle_dir` (atomic failure — `requirements.md`, `spec.md`, and `plan.md` remain in `status: draft`).
  7. Only after validation passes, verify each existing bundle file (`requirements.md`, `spec.md`, `plan.md`) is a safe regular file inside `bundle_dir.resolve()` and rewrite `status: draft` -> `status: approved`.
- Update `spec_approve` in `src/saarthi/cli.py`:
  Pass `repo_root=root`, `blocked_paths=cfg.security.blocked_paths`, and `protected_paths=cfg.skills.minimal_diff.protected_paths` to `approve_spec(...)`. `SpecError` / `OSError` continue to route through `_fail(..., code=1)` (masked `stderr`, exit code `1`, no traceback).

### 4. `run_all_guards` & `get_active_spec` Contract
- Keep `get_active_spec(specs_dir: Path) -> ActiveSpec | None` signature unchanged; guard `spec_path` / `plan_path` reads against broken symlinks/non-files or escaping symlinks (converting unreadable/broken files safely without crashing).
- In `run_all_guards(cwd: Path, config: HarnessConfig, *, staged: bool = False) -> GateVerdict` (`src/saarthi/guards/runner.py`):
  - Existing early return when `changed` (or `staged_changes`) is empty remains unchanged (`GateVerdict(passed=True)`).
  - Existing Step 0 (`blocked_paths` staged check) remains unchanged.
  - When `active_spec is not None`:
    1. Verify `active_spec.spec_path` is a safe regular file resolving within `cwd.resolve()` (and not a broken symlink), and read `spec_text` catching `(OSError, UnicodeDecodeError)` -> `_fail(files_count, lines_count, "[spec-gate] Unable to read active spec.md.", spec_slug=active_spec.slug)`.
    2. Validate `spec_text` via `validate_spec_target_files(spec_text, repo_root=cwd, blocked_paths=config.security.blocked_paths, protected_paths=config.skills.minimal_diff.protected_paths)`.
    3. Also validate any additional entries in `active_spec.target_files` not already validated in `result.targets` (e.g., if `plan.md` declared extra targets) via `validate_target_file_entries(...)`.
    4. If any violations exist, return `_fail(files_count, lines_count, "\n".join(violations), spec_slug=active_spec.slug)` (causing `saarthi verify` / `saarthi verify --staged` / `saarthi verify --stop-hook` to exit with code `2`).
  - Note: Validation of `active_spec` runs whenever `active_spec is not None` (even if all changed files in the commit/working tree are `.harness/` or `exempt_paths`), preventing malformed active `spec.md` edits from slipping through verification.

### 5. Non-Goals (Out of Scope)
- Do not globally ban directory entries or globs in `## Target Files` of `spec.md`, do not ban Markdown table rows in `spec.md`, and do not require declared target files to already exist on disk in `approve_spec()` or `run_all_guards()` (new-file declarations remain valid).

## Zero-PII / Security Rules
- **Policy Enforcement**: Reject any `## Target Files` entry matching `config.security.blocked_paths` (`.env*`, `**/.env*`, `**/secrets/**`, `**/*.pem`, `**/*.key`, `**/*.sqlite*`, `**/fixtures/*sensitive*`, or custom config patterns) with `[privacy-gate]`, and any entry matching `config.skills.minimal_diff.protected_paths` (`migrations/**`, `terraform/**`, `**/schema.graphql`, or custom config patterns) with `[spec-gate]`, at both `saarthi spec approve` and `saarthi verify`.
- **Path-Traversal & Escape Prevention**: Reject absolute paths (`/` or drive-letter prefixes), `..` parent-traversal segments, backslash (`\`) escapes, null bytes/control characters, broken symlinks, and any symlink or resolved path escaping `repo_root`.
- **Redacted Diagnostics**: Pass all `validate_target_file_entries` / `validate_spec_target_files` / `SpecError` messages through `mask_text()` (`src/saarthi/privacy.py`), in addition to `_fail()` in `cli.py` and `runner.py`, so emails, SSNs, phone numbers, JWTs, or API tokens accidentally embedded in `spec.md` or paths are always replaced with `[REDACTED]`.
- **No Secret File Reads**: Validation inspects only `spec.md` text, declared target path strings, and `Path.is_symlink()` / `Path.exists()` / `Path.resolve()` metadata; never open or read `.env*`, private keys, SQLite databases, or other target file contents during target-file validation.

## Verification Matrix

| ID | Scenario | Category | Expected Outcome | Test Location |
|---|---|---|---|---|
| V1 | `create_spec_bundle` scaffolds clean `spec.md` | Positive | `spec.md` has `## Target Files` with no `src/saarthi/` or `tests/` entries | `tests/test_specs.py` |
| V2 | `approve_spec` succeeds on valid bullet annotations (`— modify`, `(create)`) & Markdown tables | Positive | Transitions `requirements.md`, `spec.md`, `plan.md` to `status: approved`; `get_active_spec` returns targets | `tests/test_specs.py` |
| V3 | `approve_spec` / `run_all_guards` allow new-file declarations, globs, and non-sensitive directories | Edge | Validation passes when targets do not yet exist on disk or use allowed globs/dirs | `tests/test_specs.py`, `tests/test_guards.py` |
| V4 | Missing `## Target Files` heading or empty section | Negative | `approve_spec` raises `SpecError` (all files stay `draft`); `run_all_guards` fails with `[spec-gate]` | `tests/test_specs.py`, `tests/test_guards.py` |
| V5 | Unreplaced placeholders (`<file>`, `TODO`, `TBD`, `...`, `path/to/file.py`) | Negative | `approve_spec` raises `SpecError` atomically; `run_all_guards` fails with `[spec-gate]` | `tests/test_specs.py`, `tests/test_guards.py` |
| V6 | Path traversal (`../x`, `a/../b`), absolute (`/etc/passwd`), backslash (`src\a.py`), null byte | Security | Rejected at both `approve_spec` and `run_all_guards` (working-tree and `--staged`) | `tests/test_specs.py`, `tests/test_guards.py` |
| V7 | Symlink escape outside `repo_root` & broken symlink target/prefix | Security | Rejected cleanly as `SpecError` / `GateVerdict(passed=False)` without `OSError` crash | `tests/test_specs.py`, `tests/test_guards.py` |
| V8 | `blocked_paths` (`.env`, `secrets/k.txt`, `a.pem`, `secrets/`) & `protected_paths` (`migrations/001.sql`, `terraform/main.tf`, `migrations/`) | Security | Rejected at both `approve_spec` (`SpecError`) and `run_all_guards` (`[privacy-gate]` / `[spec-gate]`), including custom config patterns from `.harness/harness.toml` | `tests/test_specs.py`, `tests/test_guards.py`, `tests/test_cli.py` |
| V9 | PII / token embedded in invalid `## Target Files` entry (e.g. `sk-...`, `user@example.com`) | Security/PII | Masked to `[REDACTED]` in `SpecError`, `GateVerdict.reason`, and CLI `stderr` | `tests/test_specs.py`, `tests/test_guards.py`, `tests/test_cli.py` |
| V10 | `approve_spec` atomicity on failure | Edge | `requirements.md`, `spec.md`, and `plan.md` all remain `status: draft` on validation failure | `tests/test_specs.py`, `tests/test_cli.py` |
| V11 | `saarthi spec approve` & `saarthi verify` (`--staged`, `--stop-hook`) CLI exit codes | Positive/Negative | `spec approve` exits `1` (no traceback) on invalid spec; `verify` exits `2` on invalid active spec, `0` when valid | `tests/test_cli.py`, `tests/test_adapters.py` |
| V12 | Target-file validation never reads `.env*` or secret target contents | Security/PII | Unreadable/chmod-000 or secret-containing `.env` / `.pem` target is rejected by path policy without reading file bytes | `tests/test_specs.py` |

### Exact Verification Commands
```bash
uv run pytest -q tests/test_specs.py tests/test_guards.py tests/test_cli.py tests/test_adapters.py
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run saarthi verify
```
