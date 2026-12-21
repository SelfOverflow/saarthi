---
status: completed
---
# Implementation Plan: Correct list of Target files in spec.md

## Overview
Decompose `.harness/specs/spec-target-files-correction/spec.md` into 7 atomic Red-Green-Refactor TDD milestones. Every milestone starts with a failing test, modifies at most 2 files strictly from `spec.md`'s `## Target Files` allowlist, and collectively covers Verification Matrix items `V1`–`V12` without adding any backward-compatibility toggle.

## Allowed Target Files
- `src/saarthi/specs.py`
- `src/saarthi/cli.py`
- `src/saarthi/guards/runner.py`
- `tests/test_specs.py`
- `tests/test_guards.py`
- `tests/test_cli.py`
- `tests/test_adapters.py`

---

## Milestones

### Milestone 1: Clean `spec.md` Scaffold in `create_spec_bundle`
- **Files (2)**: `tests/test_specs.py`, `src/saarthi/specs.py`
- **Verification Matrix**: `V1`, `V2`
- **Red**:
  - In `tests/test_specs.py`, update `test_spec_lifecycle_creates_draft_and_transitions_to_approved` (which currently asserts `"src/saarthi/" in active.target_files` on an unedited scaffold) and add `test_create_spec_bundle_scaffolds_clean_target_files`:
    - Assert `bundle.spec.read_text(encoding="utf-8")` equals `"---\nstatus: draft\n---\n# Technical Spec: Prior Auth API\n\n## Target Files\n"`.
    - Assert `"src/saarthi/"` and `"tests/"` are absent from `bundle.spec`.
    - Assert `SpecBundle.created_files` / `existing_files` idempotency remains intact.
    - Populate `bundle.spec` with valid annotated bullets (`— modify`, `(create)`) and verify `approve_spec` transitions `requirements.md`, `spec.md`, and `plan.md` to `status: approved` and `get_active_spec` extracts the expected targets (alongside existing `test_extracts_target_files_from_markdown_table_and_bullets`).
  - Run `uv run pytest -q tests/test_specs.py` and confirm failure due to hardcoded `- \`src/saarthi/\`` and `- \`tests/\`` in `create_spec_bundle`.
- **Green**:
  - Update `create_spec_bundle` in `src/saarthi/specs.py` (`spec` template) to:
    `f"---\nstatus: draft\n---\n# Technical Spec: {title}\n\n## Target Files\n"`
  - Do not add any toggle in `WorkflowConfig` or `.harness/harness.toml`.
- **Refactor & Verify**:
  - Keep `create_spec_bundle` concise and verify no stale template strings remain in `src/saarthi/specs.py`.
  - Command: `uv run pytest -q tests/test_specs.py`

---

### Milestone 2: Shared Validation Contracts — Section Presence, Placeholders & Path Syntax
- **Files (2)**: `tests/test_specs.py`, `src/saarthi/specs.py`
- **Verification Matrix**: `V3`, `V4`, `V5`, `V6`
- **Red**:
  - Add failing unit tests in `tests/test_specs.py` importing `TargetFilesValidationResult`, `validate_spec_target_files`, and `validate_target_file_entries` from `saarthi.specs`:
    - `V4`: Missing `## Target Files` heading returns `passed=False` with `"[spec-gate] Missing '## Target Files' section in spec.md."`.
    - `V4`: Empty `## Target Files` (blank lines, prose/comments only, or header-only Markdown table) returns `"[spec-gate] '## Target Files' section in spec.md must declare at least one target entry."`.
    - `V5`: Unreplaced placeholders (`<path/to/file>`, `<slug>`, `...`, `TODO`, `tbd`, `placeholder`, `none`, `N/A`, `path/to/file.py`) fail with `"[spec-gate] Unreplaced placeholder in '## Target Files': '<entry>'"`.
    - `V6`: Unsafe path syntax & traversal (`""`, `"   "`, `"a\x00b"`, `"a\nb"`, `"/etc/passwd"`, `"C:foo.py"`, `"C:\\foo.py"`, `"src\\a.py"`, `"."`, `".."`, `"../x"`, `"a/../b"`) fail with `"[spec-gate] Unsafe or invalid target path in '## Target Files': '<entry>'"`.
    - `V3`: Non-existent new-file declarations (`src/new_module.py`), allowed globs (`src/**/*.py`), non-sensitive directories (`src/components/`), annotated bullets (`— modify`, `(create)`), and Markdown table rows return `passed=True` with `violations == ()`.
  - Run `uv run pytest -q tests/test_specs.py` and confirm failure (`ImportError` / missing contracts).
- **Green**:
  - In `src/saarthi/specs.py`, define `TargetFilesValidationResult`, `validate_target_file_entries(...)`, and `validate_spec_target_files(...)`:
    - Default `blocked_paths` to `SecurityConfig().blocked_paths` and `protected_paths` to `MinimalDiffConfig().protected_paths` (converted to `list[str]`).
    - Check section presence using `extract_section_lines(spec_text, r"Target Files\b", stop_at_max_level=2)` and extract entries via `extract_target_files(spec_text)`.
    - Implement placeholder checks (Rule 3) and relative POSIX path syntax & traversal checks (Rule 4).
- **Refactor & Verify**:
  - Extract small single-purpose helpers (e.g., `_is_placeholder`, `_is_unsafe_posix_path`) with shallow nesting and clear docstrings.
  - Command: `uv run pytest -q tests/test_specs.py`

---

### Milestone 3: Symlink-Escape, Policy Enforcement, PII Masking & Zero Secret Reads
- **Files (2)**: `tests/test_specs.py`, `src/saarthi/specs.py`
- **Verification Matrix**: `V7`, `V8`, `V9`, `V12`
- **Red**:
  - Add failing unit tests in `tests/test_specs.py`:
    - `V7`: When `repo_root` is provided, reject:
      - Symlinked file or parent directory escaping outside `repo_root` (including glob prefixes like `escape_dir/*.py`) with `"[spec-gate] Target path escapes repository root via symlink: '<entry>'"`.
      - Broken symlink target or prefix inside `repo_root` with `"[spec-gate] Target path references broken symlink in '## Target Files': '<entry>'"`.
      - Simulated `(OSError, RuntimeError)` during resolution converted to controlled `"[spec-gate] Invalid or unresolvable target path in '## Target Files': '<entry>'"` (no unhandled exception).
    - `V8`: Reject entries matching `blocked_paths` (`.env`, `.env.local`, `sub/.env`, `secrets/k.txt`, `a.pem`, `secrets/`, existing directory `secrets` on disk, and custom `blocked_paths`) with `"[privacy-gate] Target path matches blocked security policy: '<entry>'"`, and entries matching `protected_paths` (`migrations/001.sql`, `terraform/main.tf`, `migrations/`, `api/schema.graphql`, and custom `protected_paths`) with `"[spec-gate] Target path matches protected path policy: '<entry>'"`.
    - `V9`: Invalid target entry containing PII/secret token (e.g., `../user@example.com`, `../sk-1234567890abcdef1234`) is redacted to `[REDACTED]` in `violations`.
    - `V12`: Unreadable (`chmod 0o000`) or secret-containing `.env` / `.pem` target is rejected by path policy without ever calling `open` / `read_text` / `read_bytes` on the target file (verified via monkeypatch spy).
  - Run `uv run pytest -q tests/test_specs.py` and confirm failure.
- **Green**:
  - Extend `validate_target_file_entries` in `src/saarthi/specs.py`:
    - Implement Rule 5: non-glob literal prefix walk from `repo_root`, broken-symlink check (`is_symlink() and not exists()`), containment check against `repo_root.resolve()`, full-path resolve check when no glob segments exist, and `(OSError, RuntimeError)` guard.
    - Implement Rule 6: `probe_target = entry.rstrip("/")`; evaluate `matches_any()` on `probe_target` and (when `entry.endswith("/")` or `(repo_root / probe_target).is_dir()`) on `f"{probe_target}/__probe__"`.
    - Implement Rule 7: pass every violation string through `mask_text()` (`saarthi.privacy`).
- **Refactor & Verify**:
  - Extract `_check_symlink_safety(...)` and `_check_path_policy(...)` helpers; ensure zero target file contents are opened or read.
  - Command: `uv run pytest -q tests/test_specs.py`

---

### Milestone 4: Atomic `approve_spec` Enforcement & `get_active_spec` File Safety
- **Files (2)**: `tests/test_specs.py`, `src/saarthi/specs.py`
- **Verification Matrix**: `V2`, `V3`, `V4`, `V5`, `V6`, `V7`, `V8`, `V9`, `V10`, `V12`
- **Red**:
  - Add failing tests in `tests/test_specs.py`:
    - `V4`–`V10`: `approve_spec(specs_dir, slug, repo_root=..., blocked_paths=..., protected_paths=...)` raises `SpecError` on missing/empty `## Target Files`, placeholders, path traversal, symlink escape/broken symlink, blocked/protected paths (default & custom), or PII-laden invalid target (masked to `[REDACTED]` in `SpecError`), and atomically leaves `requirements.md`, `spec.md`, and `plan.md` in `status: draft`.
    - `approve_spec` infers `effective_root` (`repo_root` if given, else `specs_dir.parent.parent` when `specs_dir.parent.name == ".harness"`, else `specs_dir.parent`).
    - `approve_spec` rejects `spec.md` (or bundle files) that are broken symlinks, directories, or symlinks escaping `bundle_dir`, and converts `OSError` / `UnicodeDecodeError` into masked `SpecError`.
    - `V12`: `approve_spec` rejects a chmod-000 `.env` target without reading `.env` bytes.
    - `get_active_spec` safely handles broken symlinks, non-files, or escaping symlinks for `spec.md` / `plan.md` without crashing.
  - Run `uv run pytest -q tests/test_specs.py` and confirm failure.
- **Green**:
  - Update `approve_spec` signature and behavior (Spec Section 3 steps 1–7) and harden `get_active_spec` file checks/reads in `src/saarthi/specs.py`.
- **Refactor & Verify**:
  - Share a small internal helper (e.g., `_is_safe_bundle_file` / `_read_utf8_or_raise`) between `approve_spec` and `get_active_spec` to avoid duplicated symlink/containment checks.
  - Command: `uv run pytest -q tests/test_specs.py`

---

### Milestone 5: Wire `spec_approve` CLI to Repo Policy & Verify `spec approve` Errors
- **Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`
- **Verification Matrix**: `V8`, `V9`, `V10`, `V11`
- **Red**:
  - Add failing tests in `tests/test_cli.py` invoking `saarthi spec approve <slug> --repo <tmp_path>`:
    - Custom `blocked_paths` / `protected_paths` configured in `.harness/harness.toml` reject matching targets in `spec.md` with exit code `1`, no `"Traceback"` in output, and `requirements.md` / `spec.md` / `plan.md` still at `status: draft`.
    - Invalid target containing email/token (e.g., `../user@example.com`, `../sk-1234567890abcdef1234`) outputs `[REDACTED]` on `stderr` and never leaks raw PII/secrets.
    - Valid `spec.md` approves cleanly with exit code `0`.
  - Run `uv run pytest -q tests/test_cli.py` and confirm failure (`approve_spec` in `spec_approve` does not yet receive `repo_root`, `blocked_paths`, or `protected_paths`).
- **Green**:
  - Update `spec_approve` in `src/saarthi/cli.py` to call:
    `approve_spec(root / cfg.workflow.specs_dir, slug=slug, repo_root=root, blocked_paths=cfg.security.blocked_paths, protected_paths=cfg.skills.minimal_diff.protected_paths)`
- **Refactor & Verify**:
  - Confirm `SpecError` and `OSError` continue routing through `_fail(str(exc))` (exit code `1`, masked `stderr`).
  - Command: `uv run pytest -q tests/test_specs.py tests/test_cli.py`

---

### Milestone 6: Validate Active Spec Target Files in `run_all_guards`
- **Files (2)**: `tests/test_guards.py`, `src/saarthi/guards/runner.py`
- **Verification Matrix**: `V3`, `V4`, `V5`, `V6`, `V7`, `V8`, `V9`
- **Red**:
  - In `tests/test_guards.py`:
    - Update `test_run_all_guards_staged_empty_and_blocked_paths_hard_block` so it writes `status: approved` directly onto `bundle.spec` (instead of calling `approve_spec` with `- \`.env\``, which `approve_spec` now blocks) to preserve testing Step 0 hard-blocking of staged `.env` even when `exempt_paths` and a manually approved `spec.md` list `.env`.
    - Add failing tests for `run_all_guards` (`staged=False` and `staged=True`) when an active approved spec exists:
      - `V3`: New-file declarations, globs, and non-sensitive directories pass.
      - `V4`: Missing or empty `## Target Files` fails with `[spec-gate]`, even when only `.harness/` or `exempt_paths` (e.g., `README.md`) are modified.
      - `V5`: Unreplaced placeholders (`<file>`, `TODO`, `...`, `path/to/file.py`) fail with `[spec-gate]`.
      - `V6`: Path traversal (`../x`), absolute (`/etc/passwd`), backslash (`src\a.py`), and null byte fail in both working-tree and `--staged` modes.
      - `V7`: Symlink escape outside `repo_root` and broken symlink target/prefix fail cleanly as `GateVerdict(passed=False)` without `OSError` crash; unreadable/escaping `active_spec.spec_path` fails with `"[spec-gate] Unable to read active spec.md."`.
      - `V8`: `blocked_paths` (`.env`, `secrets/`, `a.pem`, custom pattern) fail with `[privacy-gate]`, and `protected_paths` (`migrations/001.sql`, `terraform/main.tf`, `migrations/`, custom pattern) fail with `[spec-gate]` (including an invalid entry declared only in `plan.md` via `active_spec.target_files`).
      - `V9`: PII/token in invalid active `spec.md` target is masked to `[REDACTED]` in `GateVerdict.reason`.
  - Run `uv run pytest -q tests/test_guards.py` and confirm failures.
- **Green**:
  - Update `run_all_guards` in `src/saarthi/guards/runner.py`:
    - Keep early return on empty `changed` / `staged_changes` and Step 0 unchanged.
    - When `active_spec is not None`:
      1. Verify `active_spec.spec_path` is a safe regular file resolving within `cwd.resolve()` (and not a broken symlink) and read UTF-8 text, catching `(OSError, UnicodeDecodeError)` -> `_fail(files_count, lines_count, "[spec-gate] Unable to read active spec.md.", spec_slug=active_spec.slug)`.
      2. Validate `spec_text` via `validate_spec_target_files(spec_text, repo_root=cwd, blocked_paths=config.security.blocked_paths, protected_paths=config.skills.minimal_diff.protected_paths)`.
      3. Validate any extra entries in `active_spec.target_files` not in `result.targets` via `validate_target_file_entries(...)`.
      4. If violations exist, return `_fail(files_count, lines_count, "\n".join(violations), spec_slug=active_spec.slug)`.
- **Refactor & Verify**:
  - Extract a concise helper `_validate_active_spec_targets(cwd: Path, active_spec: ActiveSpec, config: HarnessConfig) -> str | None` in `src/saarthi/guards/runner.py`.
  - Command: `uv run pytest -q tests/test_guards.py`

---

### Milestone 7: End-to-End Integration Flow & `saarthi verify` CLI Exit Codes
- **Files (2)**: `tests/test_adapters.py`, `tests/test_cli.py`
- **Verification Matrix**: `V11`
- **Red**:
  - Run `uv run pytest -q tests/test_adapters.py` to observe `test_cli_init_spec_and_verify_flow` failing (`res_approve.exit_code == 1`) because `saarthi spec new` now scaffolds an empty `## Target Files` section.
  - Add failing CLI integration tests in `tests/test_cli.py` exercising `saarthi verify`, `saarthi verify --staged`, and `saarthi verify --stop-hook` (without monkeypatching `run_all_guards`) against a real Git repo with an active approved spec whose `## Target Files` is invalid (e.g., empty, placeholder, or blocked path), asserting exit code `2` and masked `stderr`, versus exit code `0` when valid.
- **Green**:
  - Update `test_cli_init_spec_and_verify_flow` in `tests/test_adapters.py` to assert `saarthi spec approve` exits `1` on the unedited `spec.md` scaffold, then write a valid target (`- \`src/auth.py\``) to `.harness/specs/auth-flow/spec.md` before re-running `saarthi spec approve` (`exit_code == 0`) and `saarthi verify` (`exit_code == 0`).
  - Complete the `saarthi verify` (`--staged`, `--stop-hook`) real-guard exit-code tests in `tests/test_cli.py`.
- **Refactor & Verify**:
  - Keep test setup local to each test file and verify zero PII/secret leakage in any test assertions or fixtures.
  - Command: `uv run pytest -q tests/test_specs.py tests/test_guards.py tests/test_cli.py tests/test_adapters.py`

---

## Final Verification Checklist
Run all commands from `spec.md` after Milestone 7 and confirm every check passes cleanly:
- [ ] `uv run pytest -q tests/test_specs.py tests/test_guards.py tests/test_cli.py tests/test_adapters.py`
- [ ] `uv run pytest -q`
- [ ] `uv run ruff check .`
- [ ] `uv run ruff format --check .`
- [ ] `uv run mypy src`
- [ ] `uv run saarthi verify`
