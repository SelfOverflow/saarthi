---
status: completed
---
# Implementation Plan: Evals for writing requirements.md, plan.md, specs.md

## Milestone 1: Spec Frontmatter, Section, and Target-Files Parsing Helpers

- **Files**: `tests/test_feature_prep_evals.py`, `src/saarthi/specs.py`
- **Red**:
  - Create `tests/test_feature_prep_evals.py` with failing unit tests for `extract_frontmatter_status()`, `extract_target_files()`, and `extract_section_lines(..., stop_at_max_level=2)`:
    - Verify `extract_frontmatter_status()` extracts case-insensitive `status` from closed leading `---` frontmatter and returns `None` when missing or unclosed.
    - Verify `extract_section_lines()` returns `None` when a heading is absent, `[]` when a heading has no body lines, and captures `###` sub-headings when `stop_at_max_level=2`.
    - Verify `extract_target_files()` matches `_extract_target_files()` and `_is_approved()` delegates to `extract_frontmatter_status(text) == "approved"`.
- **Green**:
  - Implement `extract_frontmatter_status()`, `extract_target_files()`, and `extract_section_lines()` in `src/saarthi/specs.py`.
  - Update `_is_approved()` to delegate to `extract_frontmatter_status()` and alias `_extract_target_files = extract_target_files` for backward compatibility.
- **Refactor**:
  - Keep frontmatter and heading-matching regexes concise and add docstrings matching existing helpers in `src/saarthi/specs.py`.

## Milestone 2: Strict `## Target Files` Bullet & Grounding Validation (`spec.md` Core Baseline)

- **Files**: `tests/test_feature_prep_evals.py`, `src/saarthi/evals/feature_prep_grader.py`
- **Red**:
  - Add failing tests in `tests/test_feature_prep_evals.py` for `validate_strict_target_files()` and `grade_feature_prep()` on `spec` artifacts:
    - `test_spec_eval_passes_when_empty_target_files_populated_with_strict_bullets`: starts from a `spec.md` baseline fixture with `status: draft`, title heading, and an empty `## Target Files` section, then verifies grading passes when populated strictly with bullet-pointed valid paths and required sections.
    - `test_spec_eval_rejects_empty_non_bullet_or_directory_placeholders`: asserts `[spec-target-files]` failures when `## Target Files` is missing, left empty, contains prose, `###` sub-headings, tables, numbered lists, blockquotes, fenced code blocks, directory-only placeholders (`src/saarthi/`), globs, absolute paths, backslashes, or `..` traversal.
    - `test_spec_eval_rejects_hallucinated_paths_and_accepts_allowed_new_paths`: asserts `[spec-grounding]` fails on nonexistent repo paths unless listed in `allowed_new_paths`.
- **Green**:
  - Create `src/saarthi/evals/feature_prep_grader.py` with `validate_strict_target_files()` and initial `grade_feature_prep()` handling `spec` artifacts: strict bullet validation via `extract_section_lines()` + `extract_target_files()`, worktree/`allowed_new_paths` grounding, `blocked_paths` rejection, and required sections (Data/API Contracts, Zero-PII/Security Rules, Verification Matrix).
- **Refactor**:
  - Extract small path-validation and required-section helpers in `src/saarthi/evals/feature_prep_grader.py` with shallow nesting.

## Milestone 3: `requirements.md` Four-Dimension & Grounding Validation

- **Files**: `tests/test_feature_prep_evals.py`, `src/saarthi/evals/feature_prep_grader.py`
- **Red**:
  - Add failing tests in `tests/test_feature_prep_evals.py` covering `requirements` artifact grading in `grade_feature_prep()`:
    - Verify all four required interview dimensions (Actors, Edge Cases, Failure Modes, PII/Security Boundaries) must have non-empty content.
    - Verify backticked concrete repo file paths in `requirements.md` (excluding the bundle's own markdown files and placeholder patterns) must exist in the worktree or `allowed_new_paths`, failing with `[req-grounding]` otherwise.
- **Green**:
  - Extend `grade_feature_prep()` in `src/saarthi/evals/feature_prep_grader.py` to validate `"requirements"` artifacts against the four interview dimensions and backticked repo-path grounding.
- **Refactor**:
  - Share the worktree/`allowed_new_paths` path-grounding helper across `spec` and `requirements` checks in `src/saarthi/evals/feature_prep_grader.py`.

## Milestone 4: `plan.md` TDD Milestone Order, 2-File Budget, and Spec Allowlist Validation

- **Files**: `tests/test_feature_prep_evals.py`, `src/saarthi/evals/feature_prep_grader.py`
- **Red**:
  - Add failing test `test_plan_eval_enforces_red_first_two_file_budget_and_spec_allowlist` in `tests/test_feature_prep_evals.py`:
    - Assert `[plan-structure]` when no milestones exist, `[plan-order]` when explicit milestone numbers are not strictly increasing, `[plan-tdd]` when a milestone lacks a failing-test/Red step before its Green/implementation step, `[plan-budget]` when a milestone references `0` or `> 2` files, and `[plan-scope]` when a milestone references any file absent from `spec.md` `## Target Files`.
- **Green**:
  - Define `MilestoneSpec` dataclass and implement `plan` milestone parsing and validation (`[plan-structure]`, `[plan-order]`, `[plan-tdd]`, `[plan-budget]`, `[plan-scope]`) inside `grade_feature_prep()` in `src/saarthi/evals/feature_prep_grader.py`.
- **Refactor**:
  - Extract milestone parsing and per-milestone rule checks into single-purpose helper functions in `src/saarthi/evals/feature_prep_grader.py`.

## Milestone 5: Scope Isolation, Baseline Diff/Status Checks, and Multi-Failure Aggregation

- **Files**: `tests/test_feature_prep_evals.py`, `src/saarthi/evals/feature_prep_grader.py`
- **Red**:
  - Add failing tests in `tests/test_feature_prep_evals.py`:
    - `test_feature_prep_rejects_scope_creep_premature_approval_and_unchanged_scaffold`: verify `[prep-scope]` on created/modified/renamed/deleted files outside the spec bundle (via `get_changed_files` and `get_staged_changes`), `[prep-status]` on `status: approved` or missing status, `[prep-unchanged]` when SHA-256 matches `baseline_hashes`, and failure on missing/empty artifacts.
    - `test_feature_prep_aggregates_all_violations_without_short_circuiting`: combine `[agent-exit]`, `[prep-scope]`, `[prep-status]`, `[spec-target-files]`, and `[plan-budget]` failures in one run and assert every violation appears in `GateVerdict.reason`.
- **Green**:
  - Implement non-short-circuiting violation accumulation across `agent_exit_code`, scope isolation, baseline digest comparison, and draft-status checks in `grade_feature_prep()` (`src/saarthi/evals/feature_prep_grader.py`).
- **Refactor**:
  - Unify per-artifact baseline/presence/status checks into a loop over `prep.artifacts` to avoid duplicated logic.

## Milestone 6: Security, Symlink Escape, Blocked Paths, and Zero-PII Artifact Scanning

- **Files**: `tests/test_feature_prep_security.py`, `src/saarthi/evals/feature_prep_grader.py`
- **Red**:
  - Create `tests/test_feature_prep_security.py` with failing security tests:
    - `test_rejects_unsafe_slug_and_escaping_symlink_in_spec_bundle`: reject unsafe slugs via `validate_safe_name` and reject broken or escaping symlinks in the specs directory or bundle.
    - `test_scans_generated_markdown_for_pii_and_secrets_with_redacted_diagnostics`: verify `SECRET_DIFF_PATTERN` and `_has_redaction_leak` / `TEXT_REDACTION_PATTERNS` catch secrets/PII in generated markdown while `GateVerdict.reason` reports only filename and category and passes through `mask_text()`.
    - `test_rejects_blocked_paths_and_weakened_gitignore_during_prep`: verify `[privacy-blocked]` on staged/modified/gitignored files matching `config.security.blocked_paths` (excluding `baseline_blocked`) and `[privacy-gitignore]` when `check_gitignore_coverage()` fails.
- **Green**:
  - Implement slug/symlink safety verification, blocked-path and gitignore checks, and markdown secret/PII scanning with `mask_text()`-redacted `GateVerdict.reason` in `src/saarthi/evals/feature_prep_grader.py`.
- **Refactor**:
  - Consolidate safe regular-file resolution and privacy scanning helpers in `src/saarthi/evals/feature_prep_grader.py` so no symlink target is read before boundary verification.

## Milestone 7: Worktree Runner Schema, Interview Prompt Injection, and Timeout/Cleanup Lifecycle

- **Files**: `tests/test_feature_prep_evals.py`, `src/saarthi/evals/worktree_runner.py`
- **Red**:
  - Add failing tests in `tests/test_feature_prep_evals.py` for `worktree_runner.py`:
    - Schema validation for `FeaturePrepConfig` (unsafe `slug`, invalid `allowed_new_paths` with empty strings, absolute paths, backslashes, `..`, or trailing `/`) and `EvalTask` (`eval_type` vs `feature_prep` pairing).
    - `test_requirements_eval_injects_interview_answers_and_checks_four_dimensions`: run `run_eval_suite()` end-to-end with `interview_answers` and assert `build_eval_prompt()` substitutes `{slug}` and injects/appends the deterministic `Simulated Interview Answers (non-interactive):` block so the simulated agent drafts a passing `requirements.md`.
    - `test_worktree_runner_handles_agent_timeout_and_nonzero_exit_with_cleanup`: trigger `subprocess.TimeoutExpired` and non-zero exit code, asserting `[agent-timeout]` with `agent_exit_code=-1`, non-zero `[agent-exit]`, and `git worktree list` pruned back to 1 worktree.
- **Green**:
  - Add `FeaturePrepArtifact`, `EvalType`, `FeaturePrepConfig`, extended `EvalTask`, and `build_eval_prompt()` to `src/saarthi/evals/worktree_runner.py`.
  - Update `run_eval_suite()` to snapshot `baseline_hashes` (without following escaping symlinks) and `baseline_blocked`, catch `subprocess.TimeoutExpired`, and dispatch `"feature_prep"` tasks to `grade_feature_prep()` while preserving `"guards"` default behavior.
- **Refactor**:
  - Extract baseline snapshotting and prompt-formatting helpers in `src/saarthi/evals/worktree_runner.py` to keep `run_eval_suite()` concise.

## Milestone 8: CLI `saarthi eval` Exit Codes, Mixed Suites, and Masked Multi-Line Output

- **Files**: `tests/test_evals.py`, `src/saarthi/cli.py`
- **Red**:
  - Add failing test `test_cli_eval_feature_prep_exit_codes_and_redacted_output` in `tests/test_evals.py`:
    - Verify exit code `0` when all tasks pass, exit code `2` when a mixed `guards` + `feature_prep` suite has a failing task, and exit code `1` on invalid YAML or Pydantic `ValidationError` (unsafe slug or missing `feature_prep` config).
    - Verify multi-line failure reasons print every line indented and sanitized via `mask_text()` with no raw PII/secrets leaked to stdout/stderr.
- **Green**:
  - Update `run_evals()` in `src/saarthi/cli.py` to emit each line of multi-line `item.verdict.reason` indented and masked via `mask_text()`, while preserving exit codes `0`, `1`, and `2`.
- **Refactor**:
  - Keep CLI failure rendering in `run_evals()` clean and verify existing `tests/test_evals.py` tests remain green.
