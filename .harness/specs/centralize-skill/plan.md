---
status: completed
spec: .harness/specs/centralize-skill/spec.md
---
# Implementation Plan: Centralize the Core Philosophy of Minimal Changes

## Execution Rules
- Every milestone follows **Red -> Green -> Refactor**.
- Every milestone modifies **at most 2 files** (`tests/test_centralize_skill.py` + 1 production/template file).
- All changes stay strictly within the 11 approved Target Files in `.harness/specs/centralize-skill/spec.md`.
- Never read, print, or log secrets, `.env*` files, keys, or unmasked PII in code or tests.

---

## Milestone 1: Create the Shared Core Partial (`minimal_change.md`)
**Files (2)**:
- `tests/test_centralize_skill.py` (create)
- `src/saarthi/core/partials/minimal_change.md` (create)

### Red
Write tests in `tests/test_centralize_skill.py` verifying:
- `importlib.resources.files("saarthi.core").joinpath("partials", "minimal_change.md")` exists and is readable UTF-8.
- Content includes the opening persona (`You are a lazy senior developer.`), `## Before you write`, `## The smallest complete change` (rules `1.`–`6.`, surgical-diff bullets, `shortcut: <the limit>, <when to upgrade>`), and `Never cut:` guardrails.
- **Format invariant**: No leading YAML frontmatter (`---`) and no Jinja2 delimiters (`{{`, `{%`, `{#`).
- **Non-discovery**: `load_core_markdown_map("agents")` and `load_core_markdown_map("workflows")` do not contain `"minimal_change"`.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "partial"
```

### Green
Create `src/saarthi/core/partials/minimal_change.md` containing the exact minimal-change philosophy from lines 5–32 of `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` as plain Markdown (no frontmatter, no Jinja delimiters).

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "partial"
```

### Refactor
Confirm line endings and trailing newline consistency in `src/saarthi/core/partials/minimal_change.md`; ensure test assertions do not duplicate large prose blocks unnecessarily.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py
```

---

## Milestone 2: Confined Jinja2 Partial Loader (`_CorePartialLoader`) & `render_template_string`
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/renderer.py` (modify)

### Red
Add tests in `tests/test_centralize_skill.py` verifying:
- `render_template_string('{% include "partials/minimal_change.md" %}', HarnessConfig())` renders the shared partial content.
- `StrictUndefined` remains enforced (`render_template_string("{{ missing_var }}", HarnessConfig())` raises `jinja2.UndefinedError`).
- `_CorePartialLoader` rejects unsafe or non-partial targets with `jinja2.TemplateNotFound`:
  - Empty string `""`, leading `/etc/passwd`, Windows drive `C:partials/minimal_change.md`, backslash `partials\\minimal_change.md`, ASCII control chars (`partials/min\x00.md`), hidden segments (`partials/.hidden.md`), `.` or `..` segments (`../.env`, `partials/../skills/tdd-feature/SKILL.md.j2`), and non-`partials` prefixes (`agents/spec-architect.md`).
  - Broken symlinks and symlinks inside `partials/` resolving outside `partials_root.resolve()` (tested against a temporary `partials_root` via `monkeypatch`).

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "loader or render_template_string"
```

### Green
In `src/saarthi/renderer.py`:
- Implement `_CorePartialLoader(jinja2.BaseLoader)` resolving exclusively against `files("saarthi.core").joinpath("partials")`.
- Validate template names (reject empty, `\`, control chars `< 32` or `127`, leading `/`, `^[A-Za-z]:`, `.`/`..`/hidden parts, require `parts[0] == "partials"` and `len(parts) >= 2`).
- When `partials_root` is a `Path`, validate every intermediate segment and final target against `partials_root.resolve()` (reject broken symlinks and symlink escapes).
- Convert `OSError` / `UnicodeDecodeError` to `jinja2.TemplateNotFound(template)`.
- Wire `_CorePartialLoader()` into `render_template_string()` while keeping `StrictUndefined`, `keep_trailing_newline=True`, and `autoescape=False` (`# noqa: S701`).

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "loader or render_template_string"
```

### Refactor
Extract a small, reusable safe-path/symlink helper in `src/saarthi/renderer.py` so Milestones 3 and 4 can reuse the exact same symlink containment logic without duplication; ensure full `mypy --strict` type annotations.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 3: `resolve_skills()` Name Validation, Symlink Safety & Masked `stderr` Fallbacks
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/renderer.py` (modify)

### Red
Add tests in `tests/test_centralize_skill.py` verifying:
- `_warn_stderr(message)` writes `mask_text(message) + "\n"` to `sys.stderr` (synthetic email/token in warning is masked as `[REDACTED]`).
- `resolve_skills()` validates skill names with `SAFE_NAME_PATTERN` (`^[A-Za-z0-9][A-Za-z0-9_-]*$`): invalid names (e.g., `../evil`, `bad/name`, `.hidden`, or names containing synthetic PII) emit a masked warning to `stderr` and are skipped without traceback.
- `resolve_skills()` skips broken symlinks and escaping symlinks in repo-local `.harness/skills/` and user-global `~/.harness/skills/` with a masked warning to `stderr`.
- Missing configured skill (`raw_template is None`) and skill templates triggering `TemplateNotFound` (e.g., missing/unsafe `{% include %}`) emit masked warnings to `stderr` and skip only that skill while remaining valid skills still render; `UndefinedError` still propagates.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "resolve_skills or warn_stderr"
```

### Green
In `src/saarthi/renderer.py`:
- Add `SAFE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")` and `_warn_stderr(message: str) -> None` using `saarthi.privacy.mask_text`.
- Update `resolve_skills()` to validate `skill_name`, verify repo-local/user-global candidate symlink safety via the shared helper, warn on missing templates (`raw_template is None`), and wrap `render_template_string()` in `try ... except TemplateNotFound` to warn and continue.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "resolve_skills or warn_stderr"
```

### Refactor
Keep `resolve_skills()` nesting shallow via a small candidate-resolution helper; verify no raw paths/secrets or tracebacks are emitted on `stderr`.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 4: Template Rendering in `load_core_markdown_map()` & `compose_root_instructions()`
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/renderer.py` (modify)

### Red
Add tests in `tests/test_centralize_skill.py` verifying:
- `load_core_markdown_map(subdir, config=...)` renders Jinja2 templates inside core markdown entries (backward-compatible when `config=None`), catches `TemplateNotFound` per entry, emits a masked warning to `stderr`, and keeps remaining valid entries.
- `compose_root_instructions(repo_root, config=...)` renders `base_instructions.md` with `config` (defaulting to `HarnessConfig()`).
- When `base_instructions.md` triggers `TemplateNotFound` (e.g., missing partial simulated via `monkeypatch`), `compose_root_instructions()` emits a masked warning to `stderr`, strips unresolved `{% include ... %}` directive(s), and still returns the remaining rendered governance text.
- `<repo_root>/.harness/instructions.md` containing `{{ literal_user_text }}` is appended verbatim without Jinja2 evaluation, while broken or escaping symlinks at `.harness/instructions.md` are rejected with a masked warning to `stderr`.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "load_core_markdown_map or compose_root_instructions"
```

### Green
In `src/saarthi/renderer.py`:
- Update `load_core_markdown_map(subdir: str, config: HarnessConfig | None = None) -> dict[str, str]` to render each `.md` resource with `render_template_string(..., config or HarnessConfig())` inside `try ... except TemplateNotFound`.
- Update `compose_root_instructions(repo_root: Path, config: HarnessConfig | None = None) -> str` to render `base_instructions.md` with fallback stripping of unresolved `{% include ... %}` directives on `TemplateNotFound`, and validate `.harness/instructions.md` via the safe-path helper before verbatim append.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "load_core_markdown_map or compose_root_instructions"
```

### Refactor
Ensure optional `config: HarnessConfig | None = None` preserves 100% backward compatibility with any two-arg/one-arg callers; check `mypy` strictness and Ruff compliance.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 5: Forward `HarnessConfig` in `sync_workspace()`
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/sync.py` (modify)

### Red
Add a test in `tests/test_centralize_skill.py` verifying that `sync_workspace(repo_root)` forwards the loaded `HarnessConfig` to `load_core_markdown_map("agents", config=config)`, `load_core_markdown_map("workflows", config=config)`, and `compose_root_instructions(repo_root, config=config)` (e.g., via `monkeypatch` spies or inspecting rendered outputs driven by custom `harness.toml` values), and preserves `.harness/.lock.json` SHA-256 digests.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "sync_workspace_forwards_config"
```

### Green
In `src/saarthi/sync.py`, pass `config=config` in `sync_workspace()`:
- `agents = load_core_markdown_map("agents", config=config)`
- `workflows = load_core_markdown_map("workflows", config=config)`
- `root_md = compose_root_instructions(repo_root, config=config)`

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "sync_workspace_forwards_config"
```

### Refactor
Verify adapter function signatures and `SyncResult` remain completely unchanged.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 6: Deduplicate `tdd-feature/SKILL.md.j2` via Partial Include
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` (modify)

### Red
Add tests in `tests/test_centralize_skill.py` verifying:
- `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` contains `{% include "partials/minimal_change.md" %}` and does not duplicate the inline minimal-change prose (`You are a lazy senior developer` / `Never cut:`).
- Running `sync_workspace()` renders `tdd-feature/SKILL.md` in `.claude/skills/`, `.gemini/skills/`, and `.agents/skills/` with:
  - Intact YAML frontmatter (`name: tdd-feature`, `description: Enforces strict Red-Green-Refactor test-driven development.`),
  - The full centralized minimal-change philosophy and `Never cut:` guardrails,
  - The Red-Green-Refactor and outside-in testing paragraphs,
  - No `minimal_change` standalone skill/agent/workflow emitted in `.claude/`, `.gemini/`, or `.agents/`.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "tdd_feature"
```

### Green
In `src/saarthi/core/skills/tdd-feature/SKILL.md.j2`, replace lines 5–32 with `{% include "partials/minimal_change.md" %}` while keeping YAML frontmatter (lines 1–4) and lines 34–36 intact.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "tdd_feature"
```

### Refactor
Confirm single blank-line spacing around the included partial matches the original rendered `tdd-feature/SKILL.md` layout cleanly.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 7: Include Shared Partial in `minimal-diff/SKILL.md.j2` & Verify Override Precedence
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/core/skills/minimal-diff/SKILL.md.j2` (modify)

### Red
Add tests in `tests/test_centralize_skill.py` verifying:
- `minimal-diff` renders across `.claude/skills/minimal-diff/SKILL.md`, `.gemini/skills/minimal-diff/SKILL.md`, and `.agents/skills/minimal-diff/SKILL.md` with configured `minimal_diff.max_files`, `minimal_diff.max_lines`, `minimal_diff.protected_paths`, valid frontmatter, and the centralized minimal-change philosophy.
- Repo-local `.harness/skills/minimal-diff/SKILL.md.j2` and user-global `~/.harness/skills/minimal-diff/SKILL.md` overrides replace `minimal-diff` cleanly (both with and without `{% include "partials/minimal_change.md" %}`), and custom `ponytail` skill continues resolving without collision.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "minimal_diff"
```

### Green
In `src/saarthi/core/skills/minimal-diff/SKILL.md.j2`, append a blank line and `{% include "partials/minimal_change.md" %}` after the `minimal_diff` constraints line.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "minimal_diff"
```

### Refactor
Confirm `minimal-diff/SKILL.md.j2` keeps its YAML frontmatter description and constraint line unmodified.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 8: Include Shared Partial in `base_instructions.md`
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/core/base_instructions.md` (modify)

### Red
Add tests in `tests/test_centralize_skill.py` verifying:
- `sync_workspace()` emits `CLAUDE.md`, `GEMINI.md`, and `AGENTS.md` containing both `# Saarthi Engineering Governance` (all 4 governance bullets) and the centralized minimal-change philosophy.
- Repository `.harness/instructions.md` containing `{{ unrendered_user_token }}` is appended verbatim below `# Saarthi Engineering Governance` + partial without raising `UndefinedError`.
- Even when a repo overrides a skill locally without the partial, `CLAUDE.md`, `GEMINI.md`, and `AGENTS.md` still include `partials/minimal_change.md`.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "base_instructions"
```

### Green
In `src/saarthi/core/base_instructions.md`, append a blank line and `{% include "partials/minimal_change.md" %}` after the four governance bullets.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "base_instructions"
```

### Refactor
Verify trailing newline and section spacing in rendered `CLAUDE.md`, `GEMINI.md`, and `AGENTS.md`.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 9: Include Shared Partial in `requirements-interviewer.md`
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/core/agents/requirements-interviewer.md` (modify)

### Red
Add a test in `tests/test_centralize_skill.py` verifying `sync_workspace()` renders `requirements-interviewer` across `.claude/agents/requirements-interviewer.md`, `.gemini/agents/requirements-interviewer.md`, and `.agents/skills/requirements-interviewer/SKILL.md` with its frontmatter, role-specific body, and centralized minimal-change text.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "requirements_interviewer"
```

### Green
In `src/saarthi/core/agents/requirements-interviewer.md`, append a blank line and `{% include "partials/minimal_change.md" %}` after the agent's existing body.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "requirements_interviewer"
```

### Refactor
Confirm `agy` `_normalize_skill_markdown()` produces clean `name: requirements-interviewer` and `description:` frontmatter.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 10: Include Shared Partial in `spec-architect.md`
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/core/agents/spec-architect.md` (modify)

### Red
Add a test in `tests/test_centralize_skill.py` verifying `sync_workspace()` renders `spec-architect` across `.claude/agents/spec-architect.md`, `.gemini/agents/spec-architect.md`, and `.agents/skills/spec-architect/SKILL.md` with its frontmatter, role-specific body, and centralized minimal-change text.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "spec_architect"
```

### Green
In `src/saarthi/core/agents/spec-architect.md`, append a blank line and `{% include "partials/minimal_change.md" %}` after the agent's existing body.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "spec_architect"
```

### Refactor
Keep agent test assertions parameterized in `tests/test_centralize_skill.py` where appropriate to avoid repeated boilerplate.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 11: Include Shared Partial in `implementation-planner.md`
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/core/agents/implementation-planner.md` (modify)

### Red
Add a test in `tests/test_centralize_skill.py` verifying `sync_workspace()` renders `implementation-planner` across `.claude/agents/implementation-planner.md`, `.gemini/agents/implementation-planner.md`, and `.agents/skills/implementation-planner/SKILL.md` with its frontmatter, role-specific body, and centralized minimal-change text.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "implementation_planner"
```

### Green
In `src/saarthi/core/agents/implementation-planner.md`, append a blank line and `{% include "partials/minimal_change.md" %}` after the agent's existing body.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py -k "implementation_planner"
```

### Refactor
Verify clean formatting and parameterization in `tests/test_centralize_skill.py`.

### Verification
```bash
uv run pytest tests/test_centralize_skill.py tests/test_adapters.py
```

---

## Milestone 12: Include Shared Partial in `diff-reviewer.md` & End-to-End Scope/Lockfile Check
**Files (2)**:
- `tests/test_centralize_skill.py` (modify)
- `src/saarthi/core/agents/diff-reviewer.md` (modify)

### Red
Add tests in `tests/test_centralize_skill.py` verifying:
- `sync_workspace()` renders `diff-reviewer` across `.claude/agents/diff-reviewer.md`, `.gemini/agents/diff-reviewer.md`, and `.agents/skills/diff-reviewer/SKILL.md` with its frontmatter, role-specific body, and centralized minimal-change text.
- `adversarial-breaker` and `workflows/*.md` (`gather-reqs`, `write-spec`, `plan-feature`, `red-team`) do **not** receive the minimal-change partial.
- `.harness/.lock.json` records exact matching SHA-256 digests for every rendered skill, agent, and root instruction file across all 3 adapters.

Run (expect failure):
```bash
uv run pytest tests/test_centralize_skill.py -k "diff_reviewer or untouched_artifacts"
```

### Green
In `src/saarthi/core/agents/diff-reviewer.md`, append a blank line and `{% include "partials/minimal_change.md" %}` after the agent's existing body.

Run (expect pass):
```bash
uv run pytest tests/test_centralize_skill.py
```

### Refactor
Review `tests/test_centralize_skill.py` and `src/saarthi/renderer.py` for duplicated assertions/helpers, concise docstrings, and zero-PII test fixtures (synthetic placeholders only).

### Verification
```bash
uv run pytest tests/test_centralize_skill.py
```

---

## Milestone Coverage Checklist
- `src/saarthi/core/partials/minimal_change.md` -> Milestone 1
- `src/saarthi/renderer.py` -> Milestones 2, 3, 4
- `src/saarthi/sync.py` -> Milestone 5
- `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` -> Milestone 6
- `src/saarthi/core/skills/minimal-diff/SKILL.md.j2` -> Milestone 7
- `src/saarthi/core/base_instructions.md` -> Milestone 8
- `src/saarthi/core/agents/requirements-interviewer.md` -> Milestone 9
- `src/saarthi/core/agents/spec-architect.md` -> Milestone 10
- `src/saarthi/core/agents/implementation-planner.md` -> Milestone 11
- `src/saarthi/core/agents/diff-reviewer.md` -> Milestone 12
- `tests/test_centralize_skill.py` -> Milestones 1–12

---

## Final Verification & Governance Gate
Run after Milestone 12 is complete:
```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run saarthi verify
```
