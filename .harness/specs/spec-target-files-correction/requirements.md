---
status: completed
---
# Requirements: Correct list of Target files in spec.md

## Overview / Problem Statement
`create_spec_bundle()` in `src/saarthi/specs.py` currently scaffolds new `spec.md` files with hardcoded Saarthi-specific directory placeholders (`- `src/saarthi/`` and `- `tests/``) under `## Target Files`. Furthermore, `approve_spec()` in `src/saarthi/specs.py` transitions `status: draft` to `status: approved` without validating `## Target Files`, and `run_all_guards()` in `src/saarthi/guards/runner.py` does not reject specs whose `## Target Files` section is empty, retains template placeholders, or declares disallowed/unsafe paths.

This feature removes the hardcoded directory placeholders from the `spec.md` template and enforces `## Target Files` validation at both `saarthi spec approve` and `saarthi verify` with zero-PII/security checks and no backward-compatibility flag.

## Actors
- **Spec Authors / AI Agents**: Run `saarthi spec new` (`create_spec_bundle`) and populate `.harness/specs/<slug>/spec.md`.
- **Developers / Reviewers**: Run `saarthi spec approve <slug>` (`src/saarthi/cli.py` -> `approve_spec`) to validate and promote a spec bundle from `draft` to `approved`.
- **Verification Harness / Git & Agent Hooks**: Run `saarthi verify` (working tree, `--staged`, or `--stop-hook`), invoking `run_all_guards()` in `src/saarthi/guards/runner.py`.

## Functional Requirements
1. **Clean `spec.md` Template (`create_spec_bundle`)**:
   - Remove the hardcoded `- `src/saarthi/`` and `- `tests/`` entries from the `spec.md` template in `src/saarthi/specs.py`.
   - Scaffold `## Target Files` cleanly without pre-populating permissive repository-wide directory wildcards.
2. **Validation on `saarthi spec approve` (`approve_spec`)**:
   - Validate `## Target Files` in `spec.md` before changing any bundle file's `status` from `draft` to `approved`.
   - Reject approval if `## Target Files` is missing, empty, contains unreplaced template placeholders, or contains invalid/disallowed security paths.
   - Validation must run atomically before writing `status: approved` to `requirements.md`, `spec.md`, or `plan.md`.
3. **Validation on `saarthi verify` (`run_all_guards`)**:
   - Validate the active approved spec's `## Target Files` during `saarthi verify` (`--staged` and working-tree modes, including `--stop-hook` when verification runs).
   - Fail verification if `## Target Files` is missing, empty, contains template placeholders, or contains invalid/disallowed security paths.
4. **No Backward-Compatibility Flag**:
   - Enforce the updated template and validation unconditionally without introducing a toggle in `WorkflowConfig` (`.harness/harness.toml`).
   - Update existing unit tests (e.g., `tests/test_specs.py`) and repo specs directly as needed.

## Edge Cases
- **Missing vs. Empty Section**: Both an absent `## Target Files` heading and an empty section (blank lines or non-entry placeholders only) fail validation.
- **Unedited Template Placeholders**: If `spec.md` still contains any placeholder text/entry from `create_spec_bundle`, both `spec approve` and `verify` reject it.
- **Annotated Bullet Entries**: Existing bullet annotations (e.g., `- `src/foo.py` — modify` or `- `src/foo.py` (create)`) continue to extract cleanly before path/security validation.
- **Broken or Escaping Symlinks**: Declared target paths (or parent directories inside the repo) that are broken symlinks or resolve outside the repository root are rejected cleanly without unhandled `OSError` crashes.
- **Non-Goals (Deferred per User)**:
  - Additional path-format or grounding restrictions (such as banning globs/directories globally, restricting Markdown table vs. bullet formatting, or requiring targets to exist on disk vs. new-file declarations) are explicitly out of scope per user input.

## Failure Modes
- **`saarthi spec approve <slug>` Failure (Exit Code `1`)**: Raises `SpecError` handled by `src/saarthi/cli.py` (`_fail(..., code=1)`), emitting a masked diagnostic message to `stderr` without a traceback and leaving all spec bundle files in `status: draft`.
- **`saarthi verify` Failure (Exit Code `2`)**: `run_all_guards()` returns `GateVerdict(passed=False, ...)` with a masked `[spec-gate]` / `[privacy-gate]` reason, causing `saarthi verify` to exit with code `2`.
- **Filesystem / Path Resolution Errors**: Invalid paths or broken symlinks surface as controlled `SpecError` (exit `1` on `approve`) or `GateVerdict` failures (exit `2` on `verify`), never uncaught tracebacks.

## PII & Security Boundaries
- **Blocked & Protected Paths**: Reject any entry in `## Target Files` that matches `config.security.blocked_paths` (e.g., `.env*`, `**/.env*`, `**/secrets/**`, `**/*.pem`, `**/*.key`, `**/*.sqlite*`, `**/fixtures/*sensitive*`) or `config.skills.minimal_diff.protected_paths` (e.g., `migrations/**`, `terraform/**`, `**/schema.graphql`) at both `spec approve` and `verify`.
- **Path Traversal & Symlink Escapes**: Reject absolute paths (starting with `/`), parent-traversal segments (`..`), backslash escapes, and any symlink/resolved path that escapes the repository root.
- **Masked Diagnostics**: Pass all validation error messages and CLI `stderr` output through `mask_text()` (`src/saarthi/privacy.py`) so sensitive tokens or PII accidentally embedded in `spec.md` or path strings are redacted (`[REDACTED]`).
- **No Secret File Reads**: Path and policy validation operates on declared path strings and safe path-resolution metadata only; never read `.env*`, key files, or secret contents.
