---
status: completed
---
# Requirements: Integrate ASD-STE100 language in core centralized skill

## Overview

Integrate concise, coding-adapted ASD-STE100 (Simplified Technical English) writing rules directly into the centralized core partial `src/saarthi/core/partials/minimal_change.md`. Because `src/saarthi/core/base_instructions.md`, core skills (`minimal-diff`, `tdd-feature`), and core agents (`requirements-interviewer`, `spec-architect`, `implementation-planner`, `diff-reviewer`) already include `partials/minimal_change.md` via `_CorePartialLoader`, updating this single partial propagates ASD-STE100 prose guidance across all supported adapters (`claude`, `gemini`, `agy`) during `saarthi sync` with zero config changes.

## Actors & Consumers

- **AI Coding Agents (`claude`, `gemini`, `agy`)**: Follow the rendered rules in root instructions (`CLAUDE.md`, `GEMINI.md`, `AGENTS.md`), skills (`minimal-diff`, `tdd-feature`), and agent prompts when writing prose around code.
- **Saarthi Maintainers / Users**: Run `saarthi sync` / `saarthi init` to render updated adapter artifacts and `.harness/.lock.json` checksums.
- **Template & Sync Pipeline (`src/saarthi/renderer.py`, `src/saarthi/sync.py`)**: Renders `src/saarthi/core/partials/minimal_change.md` into every consumer that uses `{% include "partials/minimal_change.md" %}`.

## Functional Requirements

1. **Centralized Partial Update (`src/saarthi/core/partials/minimal_change.md`)**
   - Add a concise ASD-STE100 section to `src/saarthi/core/partials/minimal_change.md` without removing or weakening existing minimal-change, testing, or `shortcut:` instructions.
   - Keep the new rules compact so root instructions and skill prompts remain short and readable.

2. **Prose Scope**
   - Apply ASD-STE100 principles to all prose *around* code authored by agents: explanations, replies, documentation, specs/plans, PR descriptions, and explanatory comments.
   - Emphasize core coding-adapted STE principles: active voice, imperative mood for instructions/steps, one instruction or idea per sentence, short clear sentences, plain unambiguous verbs/nouns, and avoiding stacked noun clusters.

3. **Prompt-Only Enforcement (No New Verification Gate)**
   - Enforce ASD-STE100 purely as instructional skill/rule guidance.
   - Do **not** add a deterministic prose/STE linter gate to `saarthi verify` (`src/saarthi/guards/runner.py`).

4. **Zero Configuration Changes**
   - Do **not** modify `HarnessConfig` (`src/saarthi/config.py`) or `.harness/harness.toml`.
   - Do **not** add a new standalone skill slug to `SkillsConfig.enabled` (retain `["minimal-diff", "tdd-feature", "pii-safe-logs"]`).

5. **Adapter Synchronization**
   - `saarthi sync` (`sync_workspace`) must propagate the updated `partials/minimal_change.md` into `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, and the `.claude/`, `.gemini/`, and `.agents/` skill and agent files that include `partials/minimal_change.md`.

## Edge Cases & Technical Exemptions

- **Code & Technical Identifiers**: Code blocks, inline code, symbol/type/API names, CLI commands/flags, file paths, and globs must remain verbatim and must not be altered for prose style.
- **Structured Harness & Template Syntax**: YAML frontmatter (`status: draft`, `status: approved`), Markdown spec headings (`## Target Files`), Jinja2 tags (`{% include ... %}`, `{{ ... }}`), and the `shortcut: <the limit>, <when to upgrade>` comment syntax must remain intact verbatim.
- **Gate & Redaction Markers**: Deterministic markers (`[spec-gate]`, `[minimal-diff]`, `[privacy-gate]`, `[REDACTED]`) must remain verbatim.
- **Existing Template Safety**: `_CorePartialLoader` confinement and `SandboxedEnvironment` strict undefined variable handling must remain intact (no unescaped Jinja2 variables introduced in `minimal_change.md`).

## Failure Modes

- Missing or unreadable partials/templates continue to follow existing non-blocking warning behavior in `src/saarthi/renderer.py` (`compose_root_instructions`, `resolve_skills`, `load_core_markdown_map`) with PII-masked `stderr` warnings.
- Existing tests covering adapter rendering, `minimal-diff` / `tdd-feature` content, and `saarthi sync` must continue to pass.

## PII, Security & Licensing Boundaries

- **Zero-PII & Security Parity**: Preserve all existing zero-PII and security boundaries verbatim (never read/grep/print `.env*`, keys, secrets, or unmasked sensitive fields; preserve `[REDACTED]` guarantees and non-negotiable trust-boundary/security rules).
- **No Sensitive Examples**: Do not include real or realistic PII, credentials, or tokens in any STE examples or guidance.
- **IP / Copyright Boundary**: Limit content to concise, coding-adapted ASD-STE100 principles; do not reproduce copyrighted ASD-STE100 specification dictionary tables verbatim.

## Out of Scope

- Creating a new standalone `src/saarthi/core/skills/asd-ste100/` skill directory.
- Adding configuration toggles or custom glossaries to `.harness/harness.toml`.
- Adding deterministic prose linting or blocking checks to `saarthi verify`.
