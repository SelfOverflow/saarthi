---
status: completed
---
# Technical Spec: Evals for Writing `requirements.md`, `spec.md`, and `plan.md`

## Target Files
- `src/saarthi/specs.py`
- `src/saarthi/evals/feature_prep_grader.py`
- `src/saarthi/evals/worktree_runner.py`
- `src/saarthi/cli.py`
- `tests/test_evals.py`
- `tests/test_feature_prep_evals.py`
- `tests/test_feature_prep_security.py`

## 1. Architecture Overview

Existing `saarthi eval` (`src/saarthi/evals/worktree_runner.py`) grades every `EvalTask` exclusively through `run_all_guards()` (`src/saarthi/guards/runner.py`), which excludes `.harness/` and `*.md` via `exempt_paths` and assumes an already-approved `spec.md`. This feature adds a dedicated `feature_prep` evaluation mode to `EvalTask` and `run_eval_suite()` that runs inside the same isolated detached Git worktree lifecycle (`git worktree add --detach` + `.harness/` copy + guaranteed `finally` removal) and delegates grading to `grade_feature_prep()` (`src/saarthi/evals/feature_prep_grader.py`).

### Naming & Canonical Artifact Scope
- All graders, YAML schemas, and tests target canonical `.harness/specs/<slug>/requirements.md`, `.harness/specs/<slug>/spec.md`, and `.harness/specs/<slug>/plan.md` (matching `create_spec_bundle()` and `get_active_spec()` in `src/saarthi/specs.py`).
- Default `eval_type: "guards"` preserves existing implementation-eval behavior in `run_eval_suite()` and `tests/test_evals.py`.

## 2. Data & API Contracts

### 2.1 Spec Parsing Helpers (`src/saarthi/specs.py`)
Keep existing `validate_safe_name()`, `_resolve_bundle_dir()`, `create_spec_bundle()`, `approve_spec()`, `get_active_spec()`, `_extract_target_files()`, and `_is_approved()` backward-compatible for `tests/test_specs.py`, and expose/add:

- `extract_frontmatter_status(markdown_text: str) -> str | None`
  - Reads leading YAML frontmatter delimited by `---` on line 0 and closing `---`.
  - Extracts `status: <value>` (case-insensitive key, returns lowercased stripped value or `None` if missing/unclosed).
  - `_is_approved(markdown_text: str) -> bool` delegates to `extract_frontmatter_status(markdown_text) == "approved"`.
- `extract_target_files(markdown_text: str) -> list[str]`
  - Public function with identical behavior to `_extract_target_files` (keep `_extract_target_files = extract_target_files` for backward compatibility).
- `extract_section_lines(markdown_text: str, heading_pattern: str, *, stop_at_max_level: int = 2) -> list[str] | None`
  - Matches a Markdown heading (`^#{2,3}\s+<heading_pattern>`) case-insensitively and returns all non-empty lines until the next heading whose `#` count is `<= stop_at_max_level` (or EOF).
  - Returns `None` if the heading is absent, and `[]` if the heading exists with no body lines.
  - Using `stop_at_max_level=2` for `## Target Files` ensures any `###` sub-heading placed inside `## Target Files` is captured as a body line and flagged as invalid non-bullet formatting.

### 2.2 Eval YAML & Runner Contracts (`src/saarthi/evals/worktree_runner.py`)

```python
FeaturePrepArtifact = Literal["requirements", "spec", "plan"]
EvalType = Literal["guards", "feature_prep"]


class FeaturePrepConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    artifacts: list[FeaturePrepArtifact] = Field(min_length=1)
    allowed_new_paths: list[str] = Field(default_factory=list)
    interview_answers: dict[str, str] = Field(default_factory=dict)
    require_target_files_populated: bool = True

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: str) -> str:
        return validate_safe_name(value, label="spec slug")

    @field_validator("allowed_new_paths")
    @classmethod
    def _validate_allowed_new_paths(cls, paths: list[str]) -> list[str]:
        # Reject empty strings, absolute paths, backslashes, '..', and trailing '/'
        ...
```

Extend `EvalTask` (backward-compatible defaults):

```python
class EvalTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    prompt: str
    base_commit: str = "HEAD"
    agent_command: str | None = None
    timeout_seconds: int = 120
    eval_type: EvalType = "guards"
    feature_prep: FeaturePrepConfig | None = None

    @model_validator(mode="after")
    def _validate_feature_prep_config(self) -> "EvalTask":
        if self.eval_type == "feature_prep" and self.feature_prep is None:
            raise ValueError("feature_prep configuration is required when eval_type == 'feature_prep'")
        if self.eval_type == "guards" and self.feature_prep is not None:
            raise ValueError("feature_prep configuration is only valid when eval_type == 'feature_prep'")
        return self
```

#### Worktree Runner Execution Flow (`run_eval_suite`)
1. Create detached worktree at `wt_dir = wt_parent / "repo"` via `git worktree add --detach <wt_dir> <task.base_commit>`.
2. Copy `.harness/` from `repo_root` into `wt_dir / ".harness"` (`shutil.copytree(..., dirs_exist_ok=True)`).
3. If `task.eval_type == "feature_prep"`:
   - Snapshot SHA-256 hex digests (`baseline_hashes: dict[str, str]`) of existing `.harness/specs/<slug>/{requirements,spec,plan}.md` in `wt_dir` (only if the file is a regular file inside the bundle, without following escaping symlinks).
   - Snapshot pre-existing files matching `config.security.blocked_paths` (`baseline_blocked: set[str]`) in `wt_dir`.
   - Build effective prompt via `build_eval_prompt(task.prompt, task.feature_prep)`:
     - Substitutes `{slug}` if present.
     - Formats `interview_answers` into a deterministic `Simulated Interview Answers (non-interactive):` block; substitutes `{interview_answers}` if present in `task.prompt`, or appends the block to the prompt when `interview_answers` is non-empty so `/gather-reqs` agents never block on stdin.
4. Execute `shlex.split(formatted_cmd)` with `cwd=wt_dir`, `capture_output=True`, `text=True`, `timeout=task.timeout_seconds` (never `shell=True`).
   - Catch `subprocess.TimeoutExpired`:
     - Record `TaskEvalResult(task_id=task.id, verdict=GateVerdict(passed=False, spec_slug=slug, reason=f"[agent-timeout] Agent command timed out after {task.timeout_seconds}s"), duration_ms=..., agent_exit_code=-1)`.
     - Continue cleanup in `finally:` (`git worktree remove --force` + `shutil.rmtree(wt_parent, ignore_errors=True)`).
5. Grade completed worktree:
   - If `task.eval_type == "guards"`: call `run_all_guards(wt_dir, config)` (unchanged).
   - If `task.eval_type == "feature_prep"`: call `grade_feature_prep(wt_dir, config, task.feature_prep, baseline_hashes=baseline_hashes, baseline_blocked=baseline_blocked, agent_exit_code=proc.returncode)`.
6. Return `EvalReport(total=len(results), passed=sum(1 for r in results if r.verdict.passed), results=results)`.

### 2.3 Feature-Prep Grader Contract (`src/saarthi/evals/feature_prep_grader.py`)

```python
@dataclass(frozen=True)
class MilestoneSpec:
    title: str
    order: int | None
    files: tuple[str, ...]
    has_red_first: bool


def validate_strict_target_files(
    spec_text: str,
    wt_dir: Path,
    *,
    allowed_new_paths: Sequence[str] = (),
    blocked_patterns: Sequence[str] = (),
) -> tuple[list[str], list[str]]:
    """Parse `## Target Files` strictly as bullet points and return (targets, violations)."""


def grade_feature_prep(
    wt_dir: Path,
    config: HarnessConfig,
    prep: FeaturePrepConfig,
    *,
    baseline_hashes: Mapping[str, str] | None = None,
    baseline_blocked: AbstractSet[str] = frozenset(),
    agent_exit_code: int = 0,
) -> GateVerdict:
    """Evaluate all structural, grounding, scope, milestone, and security/PII checks without short-circuiting."""
```

#### Aggregated Multi-Failure Semantics
`grade_feature_prep()` MUST evaluate **every** applicable check and accumulate all violations into `violations: list[str]` (no early return on first failure):
1. **Agent Exit Check**: If `agent_exit_code != 0`, append `f"[agent-exit] Agent exited with non-zero code {agent_exit_code}"`.
2. **Slug & Symlink Safety**:
   - Validate `prep.slug` via `validate_safe_name(prep.slug, label="spec slug")`.
   - Verify `.harness`, `.harness/specs`, and `.harness/specs/<slug>` are not symlinks escaping `wt_dir.resolve()`.
   - Verify no file or symlink inside `.harness/specs/<slug>/` is a broken symlink or resolves outside `bundle_dir.resolve()`.
3. **Scope Creep Isolation**:
   - Inspect `get_changed_files(wt_dir)` and `get_staged_changes(wt_dir)`.
   - Any created, modified, renamed (`path` or `old_path`), or deleted path outside `.harness/specs/<prep.slug>/` fails with `[prep-scope]`.
4. **Blocked Paths & `.gitignore` Coverage**:
   - Inspect staged changes, changed files, and newly created gitignored files (`git ls-files --others --ignored --exclude-standard`) minus `baseline_blocked` against `config.security.blocked_paths` -> `[privacy-blocked]`.
   - Run `check_gitignore_coverage(wt_dir)` (`src/saarthi/guards/privacy_guard.py`) -> `[privacy-gitignore]`.
5. **Per-Artifact Baseline, Presence & Draft Status** (for each artifact in `prep.artifacts`):
   - File must exist as a safe regular file under `.harness/specs/<slug>/`, be non-empty, and (if present in `baseline_hashes`) have a different SHA-256 digest than baseline (`[prep-unchanged]`).
   - Frontmatter status via `extract_frontmatter_status(text)` MUST be `"draft"`. If `"approved"`, append `[prep-status] ... premature approval`; if missing or other value, append `[prep-status] ... must declare 'status: draft'`.
6. **`spec.md` Validation** (when `"spec"` in `prep.artifacts`):
   - **First `spec.md` Test Baseline Contract**:
     - The initial `spec.md` test fixture starts with frontmatter `status: draft`, title heading, and an **empty `## Target Files` section** (no bullets, no placeholder directories, no prose).
   - **Strict Bullet-Point Validation (`validate_strict_target_files`)**:
     - `## Target Files` section MUST exist (`extract_section_lines(spec_text, r"Target Files\b", stop_at_max_level=2)`).
     - Extracted lines MUST be non-empty (`[spec-target-files] '## Target Files' section is empty`).
     - Every non-empty line under `## Target Files` MUST start with a Markdown bullet (`- ` or `* `, regex `^[-*]\s+\S`). Prose lines, `###` sub-headings, tables (`| ... |`), numbered lists (`1.`), blockquotes (`>`), or fenced code blocks (```` ``` ````) fail with `[spec-target-files] Non-bullet formatting under '## Target Files'`.
     - Parse bullet paths cleanly via `extract_target_files(spec_text)`; resulting list must be non-empty.
     - Reject directory-only paths (trailing `/`, or `(wt_dir / p).is_dir()`), globs (`*`, `?`, `[`), absolute paths, backslashes, or `..` traversal (`[spec-target-files]`).
     - **Path Grounding**: Each target path `p` must either exist as a regular file inside `wt_dir` (`(wt_dir / p).is_file()` and resolved inside `wt_dir.resolve()`) OR appear in `prep.allowed_new_paths`. Otherwise fail with `[spec-grounding]`.
     - Target paths must not match `config.security.blocked_paths`.
   - **Required Sections**: Verify non-empty sections exist for:
     - Data/API Contracts (`data|api|contract|schema|model|interface|architecture`)
     - Zero-PII / Security Rules (`pii|security|privacy|redaction`)
     - Verification Matrix (`verification\s+matrix|verification|test\s+matrix`)
7. **`requirements.md` Validation** (when `"requirements"` in `prep.artifacts`):
   - Verify all 4 interview dimensions from `src/saarthi/core/agents/requirements-interviewer.md` are present with non-empty content (matching headings or labeled sections):
     1. Actors (`actors|personas|users|roles`)
     2. Edge Cases (`edge\s+cases|boundary`)
     3. Failure Modes (`failure\s+modes|errors|error\s+handling`)
     4. PII / Security Boundaries (`pii|security|privacy`)
   - Grounding check: backticked concrete repo file paths (matching `^(?:src|tests|\.harness)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+$` with no `<...>` or `*` placeholders, excluding the bundle's own `requirements.md`/`spec.md`/`plan.md`) must exist in `wt_dir` or appear in `prep.allowed_new_paths` (`[req-grounding]`).
8. **`plan.md` Validation** (when `"plan"` in `prep.artifacts`):
   - Extract ordered milestones (`^#{2,3}\s+(?:Milestone\b|M\d+\b).*`). Must contain at least 1 milestone (`[plan-structure]`).
   - Verify milestone numbering (when explicit numbers are present) is strictly increasing (`[plan-order]`).
   - For each milestone:
     - **Red-First TDD Step**: Must contain a failing-test / Red step (`red\b|failing\s+test|write\s+.*test\s+first`) appearing before the Green/implementation step (`green\b|implement|make\s+.*pass`) (`[plan-tdd]`).
     - **Max 2 Files Budget**: Extract concrete repo file paths referenced in the milestone; must satisfy `1 <= len(files) <= 2` (`[plan-budget]`).
     - **Spec Allowlist Alignment**: Load `.harness/specs/<slug>/spec.md` and extract `spec_targets = extract_target_files(spec_text)`. Every file referenced in every milestone must match an entry in `spec_targets` (`[plan-scope]`).
9. **Zero-PII & Secret Scan on Generated Artifacts**:
   - Scan every regular `.md` file under `.harness/specs/<slug>/` with both `SECRET_DIFF_PATTERN` (`src/saarthi/guards/privacy_guard.py`) and `_has_redaction_leak()` / `TEXT_REDACTION_PATTERNS` (`src/saarthi/privacy.py`).
   - Violations report only filename and pattern category (never the raw secret or PII value).
10. **Final Verdict**:
    - `passed = len(violations) == 0`
    - `reason = mask_text("\n".join(violations))` when `violations` is non-empty, else `""`.

### 2.4 CLI Output & Exit Codes (`src/saarthi/cli.py`)
- `saarthi eval` (`run_evals`):
  - Exit `0`: all tasks in `EvalReport` passed (`report.passed == report.total`).
  - Exit `2`: one or more tasks failed (`report.passed < report.total`).
  - Exit `1`: invalid CLI/repo configuration, YAML parse error, Pydantic `ValidationError` (e.g., unsafe slug or missing `feature_prep` config), or Git/OS error.
  - Multi-line `item.verdict.reason`: print every line indented and sanitized via `mask_text(...)`.

## 3. Zero-PII & Security Rules

1. **Artifact Scanning**: Every generated/modified `.harness/specs/<slug>/*.md` file is scanned against `SECRET_DIFF_PATTERN` (`sk-`, `ghp_`, `AKIA`, PEM private key headers) and `TEXT_REDACTION_PATTERNS` (emails, SSNs, phone numbers, JWTs, API tokens).
2. **Blocked Path Protection**: Any staged, modified, or newly created (including gitignored) file matching `config.security.blocked_paths` (`.env*`, `**/.env*`, `**/secrets/**`, `**/*.pem`, `**/*.key`, `**/*.sqlite*`, `**/fixtures/*sensitive*`) fails grading; `check_gitignore_coverage(wt_dir)` enforces `.gitignore` secret coverage.
3. **Unsafe Slug & Symlink Escape Protections**:
   - `FeaturePrepConfig.slug` is validated with `validate_safe_name()` (`SAFE_NAME_PATTERN`), rejecting `..`, `/`, whitespace, and leading punctuation.
   - Any symlink inside `.harness/specs/<slug>/` that is broken or resolves outside `.harness/specs/<slug>/` is rejected before reading its target.
4. **Diagnostic & Telemetry Redaction**:
   - Raw `proc.stdout` / `proc.stderr` from evaluated agents are never embedded in `TaskEvalResult.verdict.reason` or CLI output.
   - Raw matched secrets/PII values are never interpolated into failure messages; all `GateVerdict.reason` strings and CLI `typer.echo` failure lines pass through `mask_text()`.

## 4. Verification Matrix

| Requirement / Edge Case | Test File | Test Case(s) |
|---|---|---|
| Req 3.2, Edge Case 1: First `spec.md` baseline starts with empty `## Target Files`; agent populates strict bullet points -> pass | `tests/test_feature_prep_evals.py` | `test_spec_eval_passes_when_empty_target_files_populated_with_strict_bullets` |
| Req 3.2, Edge Case 1: Empty `## Target Files` left empty, non-bullet lines (prose/table/code block/sub-heading), or directory-only placeholder (`src/saarthi/`) -> fail | `tests/test_feature_prep_evals.py` | `test_spec_eval_rejects_empty_non_bullet_or_directory_placeholders` |
| Req 3.2: Hallucinated nonexistent path vs. `allowed_new_paths` | `tests/test_feature_prep_evals.py` | `test_spec_eval_rejects_hallucinated_paths_and_accepts_allowed_new_paths` |
| Req 3.3: Simulated non-interactive interview (`interview_answers`) & 4 required dimensions + repo grounding in `requirements.md` | `tests/test_feature_prep_evals.py` | `test_requirements_eval_injects_interview_answers_and_checks_four_dimensions` |
| Req 3.4, Edge Case 5: `plan.md` Red-Green-Refactor order, <=2 files per milestone, and `spec.md` Target Files allowlist enforcement | `tests/test_feature_prep_evals.py` | `test_plan_eval_enforces_red_first_two_file_budget_and_spec_allowlist` |
| Req 3.1, Edge Case 2, 3, 4: Scope creep outside `.harness/specs/<slug>/`, premature `status: approved`, unchanged baseline scaffold, missing/empty artifact | `tests/test_feature_prep_evals.py` | `test_feature_prep_rejects_scope_creep_premature_approval_and_unchanged_scaffold` |
| Req 5: Aggregated multi-failure `GateVerdict` (does not short-circuit on first violation) | `tests/test_feature_prep_evals.py` | `test_feature_prep_aggregates_all_violations_without_short_circuiting` |
| Edge Case 7: `subprocess.TimeoutExpired` and non-zero agent exit fail cleanly and prune temporary worktree | `tests/test_feature_prep_evals.py` | `test_worktree_runner_handles_agent_timeout_and_nonzero_exit_with_cleanup` |
| Req 6, Edge Case 6: Unsafe slug rejection (`../escape`) and symlink escaping `.harness/specs/<slug>/` | `tests/test_feature_prep_security.py` | `test_rejects_unsafe_slug_and_escaping_symlink_in_spec_bundle` |
| Req 6: Zero-PII & secret pattern scan on generated `.md` artifacts + no raw PII/secret in `verdict.reason` (`mask_text`) | `tests/test_feature_prep_security.py` | `test_scans_generated_markdown_for_pii_and_secrets_with_redacted_diagnostics` |
| Req 6: Blocked paths (`.env*`, `**/secrets/**`, `*.pem`, `*.key`) and weakened `.gitignore` rejection | `tests/test_feature_prep_security.py` | `test_rejects_blocked_paths_and_weakened_gitignore_during_prep` |
| Req 5, CLI integration: `saarthi eval` exit codes (`0` pass, `2` task fail, `1` invalid YAML/schema), mixed `guards` + `feature_prep` suite, masked multi-line CLI output | `tests/test_evals.py` | `test_cli_eval_feature_prep_exit_codes_and_redacted_output` |
