---
status: completed
---
# Implementation Plan: Integrate ASD-STE100 language in core centralized skill

## Scope & Sync Propagation

- Edit only `src/saarthi/core/partials/minimal_change.md` and `tests/test_adapters.py` directly.
- Run `uv run saarthi sync` in Milestone 3 to regenerate all target root files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`), adapter files (`.agents/skills/*/SKILL.md`, `.claude/agents/*.md`, `.claude/skills/*/SKILL.md`, `.gemini/agents/*.md`, `.gemini/skills/*/SKILL.md` for the included skills and core agents), and `.harness/.lock.json`.
- Leave configuration and guard runners untouched.

## Milestone 1: Add core ASD-STE100 rules to shared partial and test template rendering

- **Files**: `tests/test_adapters.py`, `src/saarthi/core/partials/minimal_change.md`
- **Red**: Write a failing test in `tests/test_adapters.py` verifying that `compose_root_instructions`, `resolve_skills` (`minimal-diff`, `tdd-feature`, `pii-safe-logs`), and `load_core_markdown_map` (`diff-reviewer`, `implementation-planner`, `requirements-interviewer`, `spec-architect`) render cleanly under `StrictUndefined`, preserve existing governance (`## Before you write`, `## The smallest complete change`, `shortcut:`, `Never cut:`, zero-PII rules), and include `## Prose Style (ASD-STE100)` with active voice, imperative mood, short one-idea sentences, plain verbs and nouns, and noun-cluster avoidance. Run `uv run pytest tests/test_adapters.py -q` and confirm it fails.
- **Green**: Append `## Prose Style (ASD-STE100)`, the intro sentence, and the first four style bullets to `src/saarthi/core/partials/minimal_change.md`. Keep existing lines 1–28 unchanged and avoid any Jinja2 delimiters (`{{`, `}}`, `{%`, `%}`, `{#`, `#}`). Re-run `uv run pytest tests/test_adapters.py -q` and confirm the tests pass.
- **Refactor**: Loop over rendered skills and agents in `tests/test_adapters.py` to remove duplicate assertions. Run `uv run ruff check tests/test_adapters.py`.

## Milestone 2: Add verbatim exemptions and test multi-adapter sync propagation

- **Files**: `tests/test_adapters.py`, `src/saarthi/core/partials/minimal_change.md`
- **Red**: Write a failing test in `tests/test_adapters.py` verifying that `sync_workspace` propagates the full `## Prose Style (ASD-STE100)` section—including the verbatim-exemption rule for code blocks, inline code, symbol/API names, CLI flags, file paths, globs, YAML frontmatter (`status: draft`, `status: approved`), spec headings (`## Target Files`), Jinja2 tags, `shortcut:` comments, and gate/redaction markers (`[spec-gate]`, `[minimal-diff]`, `[privacy-gate]`, `[REDACTED]`)—into the rendered root instructions and Claude, Gemini, and Agy adapter outputs, preserves `name` and `description` frontmatter for Agy skills, writes updated lockfile SHA-256 digests, and produces zero unmasked PII or secret matches. Run `uv run pytest tests/test_adapters.py -q` and confirm it fails.
- **Green**: Append the verbatim-exemption bullet to `src/saarthi/core/partials/minimal_change.md` without modifying earlier lines or adding Jinja2 tags. Re-run `uv run pytest tests/test_adapters.py -q` and confirm all tests pass.
- **Refactor**: Keep helper assertions in `tests/test_adapters.py` concise and run `uv run ruff check tests/test_adapters.py` and `uv run ruff format --check tests/test_adapters.py`.

## Milestone 3: Sync workspace outputs and run full verification gates

- **Files**: `tests/test_adapters.py`, `.harness/.lock.json`
- **Red**: Write a failing test in `tests/test_adapters.py` asserting that the checked-in `.harness/.lock.json` digests match the synced root instructions and adapter files on disk and that those synced target files contain `## Prose Style (ASD-STE100)`. Run `uv run pytest tests/test_adapters.py -q` and confirm it fails because the repository outputs have not been synced yet.
- **Green**: Run `uv run saarthi sync` to regenerate the root instructions (AGENTS.md, CLAUDE.md, GEMINI.md) and all target Claude, Gemini, and Agy adapter files and update `.harness/.lock.json`. Re-run `uv run pytest tests/test_adapters.py -q` and confirm the sync verification test passes.
- **Refactor**: Run the full verification suite (`uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, and `uv run saarthi verify`) and inspect `git diff` to confirm all changes stay within the spec Target Files.
