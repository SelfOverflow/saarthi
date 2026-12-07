---
status: approved
---
# Requirements: Staged Pre-Commit Verification

## 1. Overview
Extend `saarthi` with a staged-only verification mode (`saarthi verify --staged`) and explicit Git hook management (`saarthi hook install` / `saarthi hook uninstall`) so developers and AI coding agents enforce spec scope, diff budgets, blocked-path rules, zero-PII/secret guards, and language checks on **staged Git index changes** prior to commit.

## 2. Actors & Workflows
- **Human Developer**: Stages changes via `git add` / `git add -p`, installs or removes the pre-commit hook explicitly via `saarthi hook install` / `saarthi hook uninstall`, runs `saarthi verify --staged` manually or automatically on `git commit`, and receives actionable, redacted feedback on failure.
- **AI Coding Agent**: Continues running `saarthi verify` (working-tree + staged) on lifecycle hooks (`Stop` / `AfterAgent`), or invokes `saarthi verify --staged` before creating commits when operating in a repo with pre-commit governance enabled.
- **CI / Repo Maintainer**: Configures pre-commit behavior in `.harness/harness.toml` under `[hooks.pre_commit]` and audits local verification telemetry in `.harness/metrics.jsonl`.

## 3. Functional Requirements

### 3.1 CLI Commands & Hook Management
- **FR-1 (`saarthi verify --staged`)**: Add a `--staged` boolean flag (default `False`) to `saarthi verify` (preserving existing `--repo` behavior). When `--staged` is set, verification evaluates only staged changes in the Git index rather than unstaged or untracked working-tree files.
- **FR-2 (`saarthi hook install`)**: Add `saarthi hook install` (with `--repo` and `--force` options) to write an executable `.git/hooks/pre-commit` (resolved via Git so worktrees and `core.hooksPath` are respected) that invokes `saarthi verify --staged`.
  - The generated hook MUST include an identifiable Saarthi-managed marker so `saarthi` can distinguish its own hook from user-authored or third-party hooks (e.g., `pre-commit`, Husky).
  - `saarthi init` and `saarthi sync` MUST NOT silently install or overwrite Git hooks.
- **FR-3 (`saarthi hook uninstall`)**: Add `saarthi hook uninstall` (with `--repo` and optional `--force` options) to remove the pre-commit hook only if it is Saarthi-managed (or `--force` is explicitly provided). If no hook exists, succeed cleanly with an informational message.

### 3.2 Staged Index Inspection & Gate Behavior
- **FR-4 (Staged-Only Diff & Stats)**: When `--staged` is active:
  - Changed file paths MUST come exclusively from the staged Git index (`git diff --cached`), ignoring unstaged modifications and untracked working-tree files.
  - Diff statistics (`files_changed`, `lines_changed`) MUST be computed from `git diff --cached --numstat`, excluding `.harness/` and `workflow.exempt_paths`.
- **FR-5 (Gate Parity)**: `saarthi verify --staged` MUST support all 4 existing guard stages from `run_all_guards`:
  1. **Spec & Scope Gate**: Require an approved spec (`workflow.require_approved_spec`) and enforce `Target Files` (`workflow.enforce_spec_file_scope`) for non-exempt staged files.
  2. **Minimal-Diff & Protected-Paths Gate**: Enforce `skills.minimal_diff.protected_paths`, `max_files`, and `max_lines` against staged changes.
  3. **Zero-PII, Secrets & Blocked-Paths Gate**: Scan staged content and block sensitive paths/leaks (see Section 5).
  4. **Path-Scoped Language Lint & Test Gates**: Match `[[commands]]` `paths` against staged files and execute configured checks against the working tree.
- **FR-6 (Configurable Test Execution)**: In staged/pre-commit mode, running `profile.test` commands MUST be configurable via `[hooks.pre_commit]` (allowing teams to skip slow test suites on commit while keeping spec, minimal-diff, privacy, and lint gates active).

## 4. Edge Cases & Failure Modes
- **EC-1 (Partial Staging / `git add -p`)**: When a file has both staged hunks and unstaged working-tree edits, spec/diff/privacy/AST checks MUST read the **staged index blob** (`git show :<path>`), never the working-tree copy on disk.
- **EC-2 (Unborn `HEAD`)**: In a freshly initialized Git repository with no commits yet (no `HEAD`), staged file listing, diff stats, and staged blob inspection MUST succeed without failing on `HEAD`.
- **EC-3 (Staged Deletions & Renames)**:
  - Staged deletions MUST be accounted for in scope/diff stats and MUST NOT fail trying to read deleted blob content for secret/AST scanning.
  - Staged renames MUST evaluate the destination path against `Target Files`, `protected_paths`, `blocked_paths`, and `[[commands]]` path globs, and scan the staged blob at the destination path.
- **EC-4 (Binary Files)**: Binary staged files MUST NOT crash UTF-8 decoding during secret/AST scanning (and must still be checked against `blocked_paths`, `protected_paths`, and `Target Files`).
- **EC-5 (Nothing Staged)**: If there are no staged changes, `saarthi verify --staged` MUST pass and exit `0`.
- **FM-1 (Missing `.harness/harness.toml`)**: Consistent with `saarthi verify`, if `.harness/harness.toml` does not exist in `--repo`, `saarthi verify --staged` MUST skip verification and exit `0`.
- **FM-2 (Foreign Hook Conflict)**: If a pre-commit hook already exists and lacks the Saarthi-managed marker, `saarthi hook install` MUST refuse to overwrite it and exit non-zero with a clear message unless `--force` is passed. `saarthi hook uninstall` MUST similarly refuse to delete a non-Saarthi hook unless `--force` is passed.
- **FM-3 (Non-Git Repository / Missing `git`)**: `saarthi hook install`, `saarthi hook uninstall`, and `saarthi verify --staged` MUST fail with a clear, non-zero exit error when invoked outside a Git repository or when Git hook resolution fails.
- **FM-4 (Verification Failure Exit Code)**: Failed staged verification MUST exit with code `2` (matching `saarthi verify`) so `git commit` aborts cleanly.

## 5. PII & Security Boundaries
- **SEC-1 (Hard-Block `security.blocked_paths`)**: In `--staged` mode, any staged file matching `security.blocked_paths` (e.g., `.env*`, `**/secrets/**`, `**/*.pem`, `**/*.key`, `**/*.sqlite*`, `**/fixtures/*sensitive*`) MUST be hard-blocked—even if matched by `workflow.exempt_paths` or declared in a spec's `Target Files`.
- **SEC-2 (Staged Blob Secret & AST PII Scan)**: `SECRET_DIFF_PATTERN` and Python AST `print()` / `logger.*` sensitive-identifier checks MUST scan the staged blob content (`git show :<path>`) of staged files (including staged exempt/Markdown files for secrets, consistent with existing guard behavior).
- **SEC-3 (Scoped `scan_existing_logs`)**: When `security.scan_existing_logs` is enabled in `--staged` mode, the guard MUST scan **only staged files** matching `security.log_globs` (using staged blob content), so unstaged local logs (e.g., `.harness/metrics.jsonl`, `.gemini/*.log`) do not block unrelated commits.
- **SEC-4 (Output & Telemetry Redaction)**: Failure messages printed to stderr, `GateVerdict.reason`, and emitted telemetry events MUST NOT echo raw matched secrets, tokens, or PII substrings; any sensitive values or matched patterns MUST be masked via `saarthi.privacy.mask_text` / `mask_dict`.

## 6. Configuration & Telemetry
- **CFG-1 (`[hooks.pre_commit]` in `HarnessConfig`)**: Add a `hooks` configuration model to `HarnessConfig` (`.harness/harness.toml`) with a `pre_commit` section supporting pre-commit/staged options (at minimum: controlling whether `test` and `lint` commands run in staged/pre-commit mode, with safe backwards-compatible defaults when `[hooks]` is omitted from existing `.harness/harness.toml` files).
- **TEL-1 (Telemetry Tagging)**: `record_local_metric` (`.harness/metrics.jsonl`) and `emit_verification_telemetry` MUST record a verification mode/trigger field (e.g., `"staged"` vs. `"working_tree"` / `"default"`) on each metric event, masked via `mask_dict` and backwards-compatible with existing `summarize_metrics` / `saarthi stats` reads on older JSONL entries.

## 7. Acceptance Criteria
1. Running `saarthi hook install` creates an executable pre-commit hook invoking `saarthi verify --staged` and refuses to overwrite an existing non-Saarthi hook unless `--force` is supplied.
2. Running `saarthi hook uninstall` removes a Saarthi-managed hook without deleting foreign hooks unless `--force` is supplied.
3. With both staged changes and unrelated unstaged/untracked changes (including partial `git add -p` edits), `saarthi verify --staged` evaluates only the staged index/blobs for spec scope, diff budget, `blocked_paths`, secret/AST PII leaks, and staged `log_globs`.
4. Staging a file matching `security.blocked_paths` is blocked by `saarthi verify --staged` (exit code `2`) even if `require_approved_spec` is false or the path is otherwise exempt.
5. Unborn `HEAD`, staged renames, staged deletions, binary staged files, empty staged index, and missing `.harness/harness.toml` are all handled cleanly without crashes.
6. `[hooks.pre_commit]` in `.harness/harness.toml` controls optional `test` execution in staged mode, and existing configs without `[hooks]` continue to validate cleanly.
7. `.harness/metrics.jsonl` tags staged runs distinctly, redacts all sensitive content in failure reasons and telemetry, and `saarthi stats` continues to summarize mixed historical + new JSONL records.
