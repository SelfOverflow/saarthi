---
status: completed
---
# Requirements: Centralize the core philosophy of minimal changes

## 1. Problem Statement & Objective

Currently, the "lazy senior developer / smallest complete change" philosophy is embedded directly inside `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` (lines 5–33), mixing minimal-change engineering principles with Red-Green-Refactor and outside-in TDD rules. Meanwhile, `src/saarthi/core/skills/minimal-diff/SKILL.md.j2`, `src/saarthi/core/base_instructions.md`, and core subagents (`src/saarthi/core/agents/*.md`) do not share a single source of truth for this philosophy.

The objective is to extract and centralize the minimal-changes philosophy into a single shared core partial/include under `saarthi.core`, and reference it across enabled skills (`minimal-diff`, `tdd-feature`), root instructions (`base_instructions.md`), and core subagents (`requirements-interviewer`, `spec-architect`, `implementation-planner`, `diff-reviewer`) while keeping `tdd-feature`'s own body focused on Red-Green-Refactor TDD and outside-in testing.

## 2. Actors & Consumers

1. **Saarthi Maintainers / Template Authors**: Maintain the single shared minimal-changes core partial and reference it in core templates (`saarthi.core`).
2. **Repository Developers / `saarthi` CLI Users**: Run `saarthi init` and `saarthi sync` with existing `.harness/harness.toml` files and optional repo-local (`.harness/skills/`) or user-global (`~/.harness/skills/`) skill overrides.
3. **AI Coding CLI Hosts & Adapters**:
   - `claude` (`.claude/skills/*/SKILL.md`, `.claude/agents/*.md`, `CLAUDE.md`)
   - `gemini` (`.gemini/skills/*/SKILL.md`, `.gemini/agents/*.md`, `GEMINI.md`)
   - `agy` (`.agents/skills/*/SKILL.md`, `AGENTS.md`)
4. **Core Subagents**: `requirements-interviewer`, `spec-architect`, `implementation-planner`, and `diff-reviewer` (and other core agents/skills rendered during `saarthi sync`).

## 3. Functional Requirements

### FR-1: Shared Core Partial Extraction
- Extract the "lazy senior developer / smallest complete change" philosophy (currently in `src/saarthi/core/skills/tdd-feature/SKILL.md.j2`, including "Before you write", "The smallest complete change", shortcut comment format, and "Never cut" guardrails) into a single shared core partial/include under `src/saarthi/core/` (e.g., a shared partial directory/file excluded from standalone skill/agent discovery).
- Update `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` to remove the duplicated inline minimal-change prose and reference/include the shared core partial alongside its Red-Green-Refactor TDD and outside-in testing rules.

### FR-2: Multi-Target Consumption (`skills`, `base_instructions.md`, `agents`)
- **Enabled Skills**: Reference/include the shared core partial in `minimal-diff/SKILL.md.j2` and `tdd-feature/SKILL.md.j2` so all three supported adapters (`claude`, `gemini`, `agy`) receive the centralized philosophy when `saarthi sync` / `saarthi init` runs.
- **Root Instructions**: Reference/include the shared core partial in `src/saarthi/core/base_instructions.md` so `compose_root_instructions()` renders the centralized philosophy (or a concise reference/inclusion of it) into `CLAUDE.md`, `GEMINI.md`, and `AGENTS.md` alongside `.harness/instructions.md`.
- **Core Subagents**: Reference/include the shared core partial in core subagents under `src/saarthi/core/agents/` (`requirements-interviewer.md`, `spec-architect.md`, `implementation-planner.md`, and `diff-reviewer.md`) and render them via `src/saarthi/renderer.py` and `src/saarthi/sync.py` across `claude`, `gemini`, and `agy`.

### FR-3: Template Rendering & Override Precedence
- Preserve existing `resolve_skills()` override precedence:
  1. Repo-local: `<repo_root>/.harness/skills/<name>/SKILL.md.j2` or `SKILL.md`
  2. User-global: `~/.harness/skills/<name>/SKILL.md.j2` or `SKILL.md`
  3. Built-in core: `saarthi.core/skills/<name>/SKILL.md.j2` or `SKILL.md`
- A repo-local or user-global override for a skill (e.g., `minimal-diff` or `tdd-feature`) must cleanly replace that skill's rendered output without requiring any changes to the core partial.
- Support Jinja2 template rendering (using the existing `StrictUndefined` context in `src/saarthi/renderer.py`) for core templates that include the shared partial, while ensuring `saarthi.core` partial files themselves are not emitted as standalone skills, agents, or workflows.
- Record all rendered output digests accurately in `.harness/.lock.json`.

### FR-4: Backward Compatibility with Existing Configurations
- Existing `.harness/harness.toml` files (including default `skills.enabled = ["minimal-diff", "tdd-feature", "pii-safe-logs"]`) must continue to work on `saarthi init` and `saarthi sync` with zero required configuration changes or schema breaking changes.

## 4. Edge Cases & Failure Modes

1. **Missing Shared Partial or Skill Reference**:
   - If a referenced shared partial or skill template cannot be resolved during `saarthi sync` / rendering, `saarthi` must emit a masked warning (e.g., to `stderr`) and continue syncing remaining valid artifacts rather than crashing or aborting the workspace sync.
2. **Override Without Partial Include**:
   - If a user overrides `minimal-diff` or `tdd-feature` locally under `.harness/skills/` or `~/.harness/skills/` without referencing the core partial, the override replaces the skill cleanly; `base_instructions.md` and core agents continue to render the shared core partial independently.
3. **Skill Normalization in `agy` Adapter**:
   - `sync_antigravity_skills` in `src/saarthi/adapters/agy.py` merges skills, agents, and workflows into `.agents/skills/<name>/SKILL.md` and normalizes YAML frontmatter (`name`, `description`). Shared partials must not collide with or be emitted as extra `.agents/skills/<partial>/SKILL.md` entries, and included content must preserve valid frontmatter parsing.
4. **Custom Repo-Local Skills (e.g., `ponytail`)**:
   - Repo-local custom skills such as `ponytail` (tested in `tests/test_adapters.py`) must continue to resolve and render without name collisions or regressions.
5. **User-Owned `.harness/instructions.md` Preservation**:
   - Updating `base_instructions.md` to include/reference the shared partial must preserve user-owned `.harness/instructions.md` composition behavior in `compose_root_instructions()`.

## 5. Security & Zero-PII Boundaries

- **Preserved Engineering Guardrails**: The centralized minimal-change text must preserve all existing "Never cut" rules (validation at trust boundaries, error handling that prevents data loss, security, accessibility, hardware calibration, and explicit user requirements).
- **Template & Path Safety**:
  - Partial/include resolution must remain strictly confined to safe paths (no `..` path traversal, no escaping `saarthi.core` or `.harness/` via symlinks, and safe handling of broken symlinks).
  - Jinja2 rendering must retain `StrictUndefined` (and avoid arbitrary filesystem reads outside the allowed template loader roots).
- **Zero-PII & Masked Diagnostics**:
  - Any warning emitted when a shared partial or skill reference is missing must pass through `saarthi.privacy.mask_text` (or contain no raw PII/secrets) and never emit raw tracebacks in CLI error/warning paths.
- **No Gate Relaxation**: Existing `saarthi verify` gates (`spec-gate`, `minimal-diff`, `privacy-gate`, and language checks) remain unchanged and authoritative; `centralize-skill` is a template/sync centralization change and must not bypass any verification gate.

## 6. Acceptance Criteria

- [ ] A single shared core partial under `src/saarthi/core/` contains the centralized minimal-change / "lazy senior developer" philosophy.
- [ ] `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` replaces the duplicated inline minimal-change prose with a reference/include to the shared core partial while keeping Red-Green-Refactor TDD and outside-in testing instructions.
- [ ] `minimal-diff/SKILL.md.j2`, `tdd-feature/SKILL.md.j2`, `base_instructions.md`, and core subagents (`requirements-interviewer`, `spec-architect`, `implementation-planner`, `diff-reviewer`) reference/include the centralized philosophy and render consistently across `claude`, `gemini`, and `agy` on `saarthi sync`.
- [ ] Existing `.harness/harness.toml` configs (with `["minimal-diff", "tdd-feature", "pii-safe-logs"]`) sync cleanly without modification, and local/user skill overrides replace the target skill cleanly.
- [ ] Missing partial or skill references produce a masked warning and allow `saarthi sync` to continue, while path-traversal/symlink/`StrictUndefined` safety checks remain intact.
