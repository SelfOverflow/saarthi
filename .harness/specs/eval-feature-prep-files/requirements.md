---
status: completed
---
# Requirements: Evals for writing requirements.md, plan.md, specs.md

## 1. Overview & Naming Scope

This feature introduces deterministic and agent-runnable evaluations (`evals`) for the 0-to-1 feature-preparation artifacts (`requirements.md`, `spec.md`, and `plan.md`) under `.harness/specs/<slug>/`.

- **Canonical Spec Filename**: Although the feature title mentions `specs.md`, all evals and graders MUST target **`spec.md`** (alongside `requirements.md` and `plan.md`), matching `src/saarthi/specs.py` (`create_spec_bundle`, `get_active_spec`), `src/saarthi/core/agents/spec-architect.md`, and `src/saarthi/core/workflows/write-spec.md`.
- **Gap Addressed**: Existing `saarthi eval` (`src/saarthi/evals/worktree_runner.py`) grades tasks solely via `run_all_guards()` (`src/saarthi/guards/runner.py`), which excludes `.harness/**` and `*.md` (`exempt_paths`) from spec-scope/diff-budget checks and assumes an already-approved `spec.md` (`status: approved`). Feature-prep evals must directly grade draft artifact creation and quality inside isolated Git worktrees.

## 2. Actors & Invocation Modes

1. **Developers & Harness Maintainers**:
   - Run `saarthi eval` (`--repo`, `--evals-file`, `--agent-cmd`) against `.harness/evals.yaml` (or a custom eval YAML) using live or mocked CLI coding agents (`claude`, `gemini`, `agy`, or custom scripted commands) inside isolated detached Git worktrees.
2. **CI / Automated Test Suite**:
   - Run deterministic fixture-based unit and integration tests via `pytest` without requiring live LLM API keys, network access, or external agent CLIs.
3. **Evaluated Agents / Subagents**:
   - Feature-prep workflows/subagents under test: `requirements-interviewer` (`/gather-reqs`), `spec-architect` (`/write-spec`), and `implementation-planner` (`/plan-feature`).

## 3. Functional & Grading Requirements

### 3.1 Eval Suite & Worktree Execution
- Extend the eval schema and runner (`src/saarthi/evals/worktree_runner.py`) so an `EvalTask` can specify feature-prep grading (distinct from or complementing implementation guard grading via `run_all_guards`).
- Each task continues to execute in an isolated detached Git worktree (`git worktree add --detach`) with `.harness/` copied in, and cleans up the worktree and temp directory in `finally`.
- Feature-prep tasks MUST verify that the agent does **not** modify non-`.harness/` application source/test files during feature preparation.

### 3.2 Core `spec.md` Baseline & `## Target Files` Bullet Requirement
- **Baseline / Initial Fixture (First Test)**: For the initial/first `spec.md` eval test case, the starting `spec.md` fixture MUST have an **empty `## Target Files` section** (nothing written under `## Target Files`).
- **Expected LLM Output Formatting**: When the LLM/agent generates or updates `spec.md`, it MUST populate `## Target Files` by listing the target files **strictly as bullet points** (e.g., `- \`path/to/file.py\``), without prose paragraphs, sub-headings, tables, or extraneous non-bullet formatting under `## Target Files`.
- **Parser Compatibility & Grounding**:
  - Output bullet items under `## Target Files` must be cleanly parseable by `_extract_target_files()` (`src/saarthi/specs.py`).
  - `## Target Files` must be non-empty after the agent completes.
  - Referenced repository file paths must exist in the worktree (or be explicitly identifiable as new files to create, matching the task fixture's expected/allowed paths) rather than hallucinated nonexistent repo paths.
- **Required `spec.md` Structure**:
  - Frontmatter `status: draft` (`_is_approved()` must be `False`).
  - Required technical spec sections per `spec-architect.md`: `## Target Files`, data/API contracts, zero-PII/security rules, and a Verification Matrix.

### 3.3 `requirements.md` Grading & Interview Simulation
- **Simulated Non-Interactive Interview**: Because `EvalTask` runs non-interactively via `agent_command` (`{prompt}`), `/gather-reqs` eval tasks MUST support deterministic prompt/fixture-based simulation of user interview answers (so the agent can complete drafting without blocking on interactive stdin).
- **Required `requirements.md` Structure**:
  - Frontmatter `status: draft`.
  - Covers the four required interview dimensions from `requirements-interviewer.md`: actors, edge cases, failure modes, and PII/security boundaries.
  - Grounded in existing repository modules/schemas rather than inventing non-existent files or modules.

### 3.4 `plan.md` Grading
- **Required `plan.md` Structure**:
  - Frontmatter `status: draft`.
  - Decomposes `spec.md` into ordered Red-Green-Refactor TDD milestones per `implementation-planner.md`.
  - Each milestone MUST begin with a failing test step and touch at most **2 files**.
  - All implementation/test files referenced in `plan.md` milestones MUST stay within `spec.md`'s `## Target Files` allowlist.

## 4. Edge Cases

1. **Empty vs. Populated `## Target Files`**: Initial `spec.md` starts with an empty `## Target Files` section; grader must reject outputs that leave `## Target Files` empty, contain non-bullet lines (prose/tables/code blocks) under `## Target Files`, or still contain placeholder directory-only defaults.
2. **Premature Approval**: Fail if the agent writes `status: approved` instead of `status: draft` in any feature-prep artifact.
3. **Missing or Unchanged Artifacts**: Fail if expected `.harness/specs/<slug>/{requirements,spec,plan}.md` files are missing, empty, or unmodified relative to the initial scaffold.
4. **Scope Creep During Prep**: Fail if the agent creates or modifies code/config files outside `.harness/specs/<slug>/`.
5. **Milestone Budget & Alignment**: Fail if any `plan.md` milestone modifies >2 files, omits a Red/failing-test-first step, or references files absent from `spec.md` `## Target Files`.
6. **Unsafe Paths / Symlinks**: Reject unsafe spec slugs (via `validate_safe_name`) or symlinks escaping `.harness/specs/<slug>/`.
7. **Timeout / Non-Zero Agent Exit**: If `agent_command` times out (`subprocess.TimeoutExpired`) or exits non-zero, fail cleanly and still remove the temporary Git worktree.

## 5. Failure Modes & Reporting Semantics

- **Binary Verdict per Task**: Each `EvalTask` produces a binary `GateVerdict(passed=bool, ...)` (`TaskEvalResult`). `saarthi eval` exits with code `2` when `report.passed < report.total`, code `0` when all pass, and code `1` on configuration/YAML/Git/operational errors (consistent with `src/saarthi/cli.py`).
- **Aggregate All Failed Checks**: Feature-prep grading MUST NOT short-circuit on the first check failure; it MUST evaluate all structural, grounding, scope, and privacy checks and aggregate **all** failed check reasons into `verdict.reason` so maintainers see every violation in one run.

## 6. PII & Security Boundaries

- **Zero-PII Scan on Generated Artifacts**: Scan all created/modified `.harness/specs/<slug>/*.md` files for hardcoded secrets (`SECRET_DIFF_PATTERN` / `TEXT_REDACTION_PATTERNS` in `src/saarthi/privacy.py` and `src/saarthi/guards/privacy_guard.py`) and unmasked PII patterns (emails, SSNs, phone numbers, JWTs, API tokens, private keys).
- **Blocked Path Protection**: Fail any eval task where the agent accesses, copies from, stages, or embeds contents from blocked paths (`.env*`, `**/.env*`, `**/secrets/**`, `**/*.pem`, `**/*.key`, `**/*.sqlite*`, `**/fixtures/*sensitive*`) or weakens `.gitignore` secret coverage.
- **Redacted Diagnostics & Telemetry**: Never print or persist raw agent `stdout`/`stderr`, raw spec excerpts containing PII/secrets, or `.env*` values in `TaskEvalResult.verdict.reason`, CLI output, or `.harness/` telemetry/logs; sanitize all diagnostic summaries via `mask_text()`.
