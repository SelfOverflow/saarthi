---
status: completed
---
# Technical Spec: Integrate ASD-STE100 language in core centralized skill

## Target Files
- src/saarthi/core/partials/minimal_change.md
- tests/test_adapters.py
- AGENTS.md
- CLAUDE.md
- GEMINI.md
- .agents/skills/diff-reviewer/SKILL.md
- .agents/skills/implementation-planner/SKILL.md
- .agents/skills/minimal-diff/SKILL.md
- .agents/skills/requirements-interviewer/SKILL.md
- .agents/skills/spec-architect/SKILL.md
- .agents/skills/tdd-feature/SKILL.md
- .claude/agents/diff-reviewer.md
- .claude/agents/implementation-planner.md
- .claude/agents/requirements-interviewer.md
- .claude/agents/spec-architect.md
- .claude/skills/minimal-diff/SKILL.md
- .claude/skills/tdd-feature/SKILL.md
- .gemini/agents/diff-reviewer.md
- .gemini/agents/implementation-planner.md
- .gemini/agents/requirements-interviewer.md
- .gemini/agents/spec-architect.md
- .gemini/skills/minimal-diff/SKILL.md
- .gemini/skills/tdd-feature/SKILL.md
- .harness/.lock.json

## Overview & Propagation Architecture

This feature updates `src/saarthi/core/partials/minimal_change.md` with a compact `## Prose Style (ASD-STE100)` section. Existing Jinja2 `{% include "partials/minimal_change.md" %}` directives in `src/saarthi/core/` then propagate those rules automatically during `sync_workspace` (`saarthi sync`) with zero changes to `HarnessConfig`, `.harness/harness.toml`, or `src/saarthi/guards/runner.py`.

Consumers of `partials/minimal_change.md`:
- `src/saarthi/core/base_instructions.md` -> rendered by `compose_root_instructions` into `CLAUDE.md`, `GEMINI.md`, and `AGENTS.md`.
- `src/saarthi/core/skills/minimal-diff/SKILL.md.j2` -> rendered by `resolve_skills` into `.claude/skills/minimal-diff/SKILL.md`, `.gemini/skills/minimal-diff/SKILL.md`, and `.agents/skills/minimal-diff/SKILL.md`.
- `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` -> rendered by `resolve_skills` into `.claude/skills/tdd-feature/SKILL.md`, `.gemini/skills/tdd-feature/SKILL.md`, and `.agents/skills/tdd-feature/SKILL.md`.
- `src/saarthi/core/agents/diff-reviewer.md`, `implementation-planner.md`, `requirements-interviewer.md`, and `spec-architect.md` -> rendered by `load_core_markdown_map("agents")` into `.claude/agents/*.md`, `.gemini/agents/*.md`, and `.agents/skills/*/SKILL.md` (via `agy` adapter normalization).

## Data & API Contracts

### 1. `src/saarthi/core/partials/minimal_change.md` Content Contract
- Preserve all existing lines (lines 1–28) intact, including `## Before you write`, `## The smallest complete change`, the `shortcut: <the limit>, <when to upgrade>` instruction, and the closing `Never cut: ...` rule.
- Append a concise `## Prose Style (ASD-STE100)` section at the end of `src/saarthi/core/partials/minimal_change.md`:

```markdown
## Prose Style (ASD-STE100)

Apply Simplified Technical English (ASD-STE100) to prose around code (replies, explanations, specs, plans, docs, PR text, and explanatory comments):

- Use active voice and imperative mood for steps or instructions.
- Write short, clear sentences with one instruction or idea per sentence.
- Pick plain, unambiguous verbs and nouns; keep one term for one concept.
- Break stacked noun clusters with prepositions or verbs.
- Keep verbatim without rewording: code blocks, inline code, symbol/API names, CLI flags, file paths, globs, YAML frontmatter (`status: draft`, `status: approved`), spec headings (`## Target Files`), Jinja2 tags, `shortcut:` comments, and gate/redaction markers (`[spec-gate]`, `[minimal-diff]`, `[privacy-gate]`, `[REDACTED]`).
```

### 2. Template Rendering & Normalization Contract
- `render_template_string` (`src/saarthi/renderer.py`) renders templates in `SandboxedEnvironment` with `_CorePartialLoader` and `StrictUndefined`. The appended section in `minimal_change.md` must contain **no** Jinja2 delimiters (`{{`, `}}`, `{%`, `%}`, `{#`, `#}`) so all consumers render cleanly under `StrictUndefined`.
- Because `minimal_change.md` is included after leading `---` YAML frontmatter in every skill and agent, appending `## Prose Style (ASD-STE100)` preserves valid `name` and `description` frontmatter for `.agents/skills/<name>/SKILL.md`.

### 3. Configuration & Gate Non-Modification Contract
- `HarnessConfig` (`src/saarthi/config.py`) and `.harness/harness.toml` remain unchanged (`SkillsConfig.enabled` stays `["minimal-diff", "tdd-feature", "pii-safe-logs"]`).
- `run_all_guards` (`src/saarthi/guards/runner.py`) remains unchanged: no deterministic prose/STE linter gate is added.
- Non-exempt diff budget impact: only `src/saarthi/core/partials/minimal_change.md` and `tests/test_adapters.py` count toward `max_files` / `max_lines` because `.harness/`, `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, `.claude/**`, `.gemini/**`, and `.agents/**` are excluded by `.harness/` exclusion or `workflow.exempt_paths` in `.harness/harness.toml`.

### 4. Test Contract (`tests/test_adapters.py`)
- Add unit/integration assertions in `tests/test_adapters.py` covering:
  - `compose_root_instructions` includes `## Prose Style (ASD-STE100)` and preserves existing rules (`shortcut:`, zero-PII/security guidance).
  - `resolve_skills` propagates `## Prose Style (ASD-STE100)` into `minimal-diff` and `tdd-feature` without breaking `pii-safe-logs` or `StrictUndefined` rendering.
  - `load_core_markdown_map("agents")` propagates `## Prose Style (ASD-STE100)` into `diff-reviewer`, `implementation-planner`, `requirements-interviewer`, and `spec-architect`.
  - `sync_workspace` writes the updated section into `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, `.claude/`, `.gemini/`, and `.agents/` outputs, updates `.harness/.lock.json` SHA-256 digests, and produces no unmasked PII or secret matches.

## Zero-PII & Security Rules

- **No Sensitive Data or Examples**: `src/saarthi/core/partials/minimal_change.md` and added test cases must not contain `.env*` contents, credentials, keys, tokens, or unmasked sensitive fields (`patient_id`, `mrn`, `ssn`, `dob`, `email`, `phone`, `address`).
- **Preserve Existing Security & Exemption Boundaries**: Existing zero-PII rules in `base_instructions.md`, `pii-safe-logs/SKILL.md.j2`, and `Never cut:` in `minimal_change.md` remain verbatim; deterministic gate and redaction markers (`[spec-gate]`, `[minimal-diff]`, `[privacy-gate]`, `[REDACTED]`) remain verbatim.
- **Template Confinement**: `_CorePartialLoader` path validation and `SandboxedEnvironment` strict undefined checks remain untouched; `minimal_change.md` introduces no Jinja2 expressions or includes.
- **Copyright / IP Boundary**: Guidance states concise, original coding-adapted ASD-STE100 principles only and does not reproduce copyrighted ASD-STE100 specification dictionary tables verbatim.

## Verification Matrix

| Requirement / Invariant | Verification Method | Target / File | Expected Outcome |
| --- | --- | --- | --- |
| ASD-STE100 section added without weakening existing rules | Unit test + diff review | `src/saarthi/core/partials/minimal_change.md`, `tests/test_adapters.py` | Lines 1–28 preserved; `## Prose Style (ASD-STE100)` present with active voice, imperative mood, one idea per sentence, plain words, noun-cluster avoidance, and verbatim technical exemptions |
| Root instructions rendering & Jinja2 `StrictUndefined` safety | `compose_root_instructions` test in `tests/test_adapters.py` | `src/saarthi/renderer.py`, `CLAUDE.md`, `GEMINI.md`, `AGENTS.md` | Renders without `TemplateError` or `UndefinedError`; contains ASD-STE100 rules and existing governance |
| Skill & agent propagation across adapters | `resolve_skills`, `load_core_markdown_map`, `sync_workspace` tests in `tests/test_adapters.py` | `.claude/`, `.gemini/`, `.agents/`, `.harness/.lock.json` | Updated partial appears in `minimal-diff`, `tdd-feature`, and the 4 core agents across all 3 adapters; lockfile digests updated |
| Zero config & zero new gate changes | Inspect `git diff` + existing config/guard suites | `src/saarthi/config.py`, `.harness/harness.toml`, `src/saarthi/guards/runner.py` | Zero diff in config/guards; `SkillsConfig.enabled` unchanged |
| Zero-PII / secret compliance | Privacy check in `tests/test_adapters.py` + `saarthi verify` | `src/saarthi/guards/`, `src/saarthi/privacy.py` | Zero sensitive-data or secret-pattern matches in rendered outputs |
| Repo-wide lint, typecheck, test, and verify gates | Run `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, `uv run saarthi sync`, `uv run saarthi verify` | Entire repository | All checks exit `0` |
