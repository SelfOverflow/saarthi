---
status: completed
---
# Technical Spec: Centralize the core philosophy of minimal changes

## Target Files

- src/saarthi/core/partials/minimal_change.md
- src/saarthi/renderer.py
- src/saarthi/sync.py
- src/saarthi/core/base_instructions.md
- src/saarthi/core/skills/tdd-feature/SKILL.md.j2
- src/saarthi/core/skills/minimal-diff/SKILL.md.j2
- src/saarthi/core/agents/requirements-interviewer.md
- src/saarthi/core/agents/spec-architect.md
- src/saarthi/core/agents/implementation-planner.md
- src/saarthi/core/agents/diff-reviewer.md
- tests/test_centralize_skill.py

## 1. Architecture & File Action Matrix

| Path | Action | Responsibility |
|---|---|---|
| `src/saarthi/core/partials/minimal_change.md` | create | Single source of truth for the minimal-change / "lazy senior developer" philosophy |
| `src/saarthi/renderer.py` | modify | Confined Jinja2 partial loader, template rendering for core markdown & root instructions, symlink/name validation, masked `stderr` fallback warnings |
| `src/saarthi/sync.py` | modify | Pass loaded `HarnessConfig` to `load_core_markdown_map` and `compose_root_instructions` |
| `src/saarthi/core/base_instructions.md` | modify | Include `partials/minimal_change.md` after governance rules |
| `src/saarthi/core/skills/tdd-feature/SKILL.md.j2` | modify | Replace inline minimal-change prose (lines 5–32) with `{% include "partials/minimal_change.md" %}` |
| `src/saarthi/core/skills/minimal-diff/SKILL.md.j2` | modify | Include `partials/minimal_change.md` after diff-budget constraints |
| `src/saarthi/core/agents/requirements-interviewer.md` | modify | Include `partials/minimal_change.md` after agent instructions |
| `src/saarthi/core/agents/spec-architect.md` | modify | Include `partials/minimal_change.md` after agent instructions |
| `src/saarthi/core/agents/implementation-planner.md` | modify | Include `partials/minimal_change.md` after agent instructions |
| `src/saarthi/core/agents/diff-reviewer.md` | modify | Include `partials/minimal_change.md` after agent instructions |
| `tests/test_centralize_skill.py` | create | Unit, adapter, override-precedence, resilience, and security tests |

## 2. Core Partial & Template Contracts

### 2.1 Shared Partial (`src/saarthi/core/partials/minimal_change.md`)
- Stored under `saarthi.core/partials/minimal_change.md` (outside `skills/`, `agents/`, and `workflows/`, so neither `resolve_skills()` nor `load_core_markdown_map()` discovers it as a standalone skill, agent, or workflow).
- Contains the complete minimal-change philosophy currently in lines 5–32 of `src/saarthi/core/skills/tdd-feature/SKILL.md.j2`:
  - Opening persona and reply-summary rule (`You are a lazy senior developer...`)
  - `## Before you write`
  - `## The smallest complete change` (numbered selection rules 1–6, surgical-diff bullets, `shortcut: <the limit>, <when to upgrade>` rule)
  - `Never cut:` guardrails (trust-boundary validation, data-loss error handling, security, accessibility, hardware calibration, explicit user requirements)
- **Format invariant**: Contains plain Markdown only—no leading YAML frontmatter (`---`) and no Jinja2 delimiters (`{{`, `{%`, `{#`)—so inclusion preserves `_normalize_skill_markdown()` frontmatter parsing in `src/saarthi/adapters/agy.py` and `StrictUndefined` evaluation.

### 2.2 Template Inclusion in Core Artifacts
- `src/saarthi/core/skills/tdd-feature/SKILL.md.j2`:
  - Retains YAML frontmatter (`name: tdd-feature`, `description`).
  - Replaces lines 5–32 with `{% include "partials/minimal_change.md" %}`.
  - Retains the Red-Green-Refactor TDD and outside-in testing paragraphs unchanged.
- `src/saarthi/core/skills/minimal-diff/SKILL.md.j2`:
  - Retains YAML frontmatter and rendered `{{ minimal_diff.max_files }}` / `{{ minimal_diff.max_lines }}` / `{{ minimal_diff.protected_paths | join(', ') }}` constraint line.
  - Appends `{% include "partials/minimal_change.md" %}` in the body.
- `src/saarthi/core/base_instructions.md`:
  - Retains `# Saarthi Engineering Governance` and its four governance bullets.
  - Appends `{% include "partials/minimal_change.md" %}`.
- Core subagents (`requirements-interviewer.md`, `spec-architect.md`, `implementation-planner.md`, `diff-reviewer.md`):
  - Retain existing YAML frontmatter (`name`, `description`) and role-specific body.
  - Append `{% include "partials/minimal_change.md" %}` after the role-specific body.
  - `adversarial-breaker.md` and `workflows/*.md` remain unchanged.

## 3. Data & API Contracts

### 3.1 `src/saarthi/renderer.py`

1. **`_CorePartialLoader(jinja2.BaseLoader)`**
   - Resolves `{% include "<template>" %}` directives exclusively against `importlib.resources.files("saarthi.core").joinpath("partials")`.
   - Validation rules (raises `jinja2.TemplateNotFound(template)` on any violation):
     - Reject empty strings, backslashes (`\`), ASCII control characters (`ord(ch) < 32` or `ord(ch) == 127`), leading `/`, Windows drive prefixes (`^[A-Za-z]:`), or any `PurePosixPath(template).parts` containing `.` or `..` or hidden segments starting with `.`.
     - Require `parts[0] == "partials"` and `len(parts) >= 2`.
     - When `partials_root` is a filesystem `Path`, verify every intermediate segment and final target path under `partials_root.resolve()`: reject broken symlinks (`is_symlink() and not exists()`) and any symlink whose `.resolve()` is not relative to `partials_root.resolve()`.
     - Read target as UTF-8; convert `OSError` / `UnicodeDecodeError` into `jinja2.TemplateNotFound(template)`.

2. **`render_template_string(template_text: str, config: HarnessConfig) -> str`**
   - Signature unchanged.
   - Uses `Environment(loader=_CorePartialLoader(), undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)` (`# noqa: S701`).
   - Renders with `_template_context(config)` (`harness`, `security`, `workflow`, `minimal_diff`, `adversarial`, `custom`).
   - Raises `jinja2.TemplateNotFound` for unresolved/unsafe `{% include %}` targets and `jinja2.UndefinedError` / `TemplateError` for undefined variables or syntax errors.

3. **`_warn_stderr(message: str) -> None`**
   - Writes `f"{mask_text(message)}\n"` to `sys.stderr` (using `saarthi.privacy.mask_text`, never raw tracebacks or `print()`).

4. **`resolve_skills(repo_root: Path, config: HarnessConfig, user_harness_dir: Path | None = None) -> dict[str, str]`**
   - Preserves exact precedence:
     1. `<repo_root>/.harness/skills/<name>/SKILL.md.j2`
     2. `<repo_root>/.harness/skills/<name>/SKILL.md`
     3. `<user_dir>/skills/<name>/SKILL.md.j2`
     4. `<user_dir>/skills/<name>/SKILL.md`
     5. `saarthi.core/skills/<name>/SKILL.md.j2`
     6. `saarthi.core/skills/<name>/SKILL.md`
   - Validates `skill_name` against `SAFE_NAME_PATTERN` (`^[A-Za-z0-9][A-Za-z0-9_-]*$`); invalid names emit a masked warning to `stderr` and are skipped.
   - For repo-local and user-global candidates, checks symlink safety (rejects broken symlinks and symlinks resolving outside their `<skills_root>` directory with a masked warning to `stderr`).
   - If no template is found (`raw_template is None`), emits a masked warning to `stderr` and continues syncing remaining skills.
   - Wraps `render_template_string()` in `try ... except TemplateNotFound`: on missing/unsafe partial, emits a masked warning to `stderr` and skips that skill while continuing remaining valid skills. (`UndefinedError` / syntax `TemplateError` continue to propagate.)

5. **`load_core_markdown_map(subdir: str, config: HarnessConfig | None = None) -> dict[str, str]`**
   - Backward-compatible optional `config` (defaults to `HarnessConfig()`).
   - Reads `.md` files under `files("saarthi.core").joinpath(subdir)` and renders each via `render_template_string(..., effective_config)`.
   - Catches `TemplateNotFound` per entry, emits a masked warning to `stderr`, and continues with remaining valid entries.

6. **`compose_root_instructions(repo_root: Path, config: HarnessConfig | None = None) -> str`**
   - Backward-compatible optional `config` (defaults to `HarnessConfig()`).
   - Reads `saarthi.core/base_instructions.md` and renders it via `render_template_string(..., effective_config)`.
   - If `TemplateNotFound` occurs, emits a masked warning to `stderr`, strips unresolved `{% include ... %}` directive(s) from the base template, and renders/uses the remaining base text so root instruction composition succeeds.
   - Reads `<repo_root>/.harness/instructions.md` only if it is a safe non-escaping file within `repo_root.resolve()` (rejecting broken/escaping symlinks with a masked warning) and appends `"\n\n---\n\n## Repository-Specific Instructions\n\n" + local_text` verbatim without Jinja2 evaluation.

### 3.2 `src/saarthi/sync.py`
- `sync_workspace(repo_root: Path, user_harness_dir: Path | None = None) -> SyncResult` passes `config=config` to:
  - `load_core_markdown_map("agents", config=config)`
  - `load_core_markdown_map("workflows", config=config)`
  - `compose_root_instructions(repo_root, config=config)`
- Adapter signatures (`render_claude_adapter`, `render_gemini_adapter`, `sync_antigravity_skills`) and `.harness/.lock.json` SHA-256 tracking remain unchanged.

### 3.3 Backward Compatibility
- Existing `.harness/harness.toml` files (including default `skills.enabled = ["minimal-diff", "tdd-feature", "pii-safe-logs"]`) require no schema or configuration updates.
- Repo-local (`.harness/skills/`) and user-global (`~/.harness/skills/`) overrides replace only the overridden skill; `base_instructions.md` and core agents continue rendering `partials/minimal_change.md` independently.
- Repo-local custom skills (e.g., `ponytail`) continue resolving cleanly without collisions.

## 4. Security & Zero-PII Rules

- **Confined Template Loader**: `_CorePartialLoader` restricts `{% include %}` resolution strictly to `saarthi.core/partials/` and rejects path traversal (`..`), absolute/backslash/drive paths, control characters, hidden files, broken symlinks, and symlink escapes outside `partials/`.
- **StrictUndefined & Non-Evaluated User Instructions**: Jinja2 `StrictUndefined` remains enabled for all template rendering; user-owned `.harness/instructions.md` is never evaluated as a Jinja2 template.
- **Override Path & Name Safety**: `resolve_skills()` validates skill names (`SAFE_NAME_PATTERN`) and rejects broken/escaping symlinks in `.harness/skills/` and `~/.harness/skills/`.
- **Zero-PII Diagnostics**: Every warning written to `stderr` passes through `saarthi.privacy.mask_text` and never prints raw PII, credentials, or Python tracebacks.
- **No Gate Relaxation**: `spec-gate`, `minimal-diff`, `privacy-gate`, and language lint/test gates in `saarthi verify` remain completely unchanged.
- **Preserved Guardrails**: All "Never cut" engineering/security rules remain intact inside `src/saarthi/core/partials/minimal_change.md`.

## 5. Verification Matrix

| Requirement / Boundary | Verification Method | Expected Outcome |
|---|---|---|
| FR-1: Single shared core partial & `tdd-feature` deduplication | `tests/test_centralize_skill.py` inspecting `partials/minimal_change.md` and `tdd-feature/SKILL.md.j2` | Minimal-change prose exists once in `partials/minimal_change.md`; `tdd-feature/SKILL.md.j2` includes it and keeps TDD/outside-in rules |
| FR-2: Multi-target rendering (`claude`, `gemini`, `agy`) | `tests/test_centralize_skill.py` running `sync_workspace()` and checking `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, skills, and the 4 core agents | All 3 adapters render centralized minimal-change text across skills, root instructions, and the 4 agents; lockfile records matching SHA-256 digests |
| FR-3: Override precedence & non-discovery of partials | `tests/test_centralize_skill.py` testing repo-local, user-global, and custom `ponytail` overrides | Local/user overrides replace target skill cleanly (with or without partial include); no `minimal_change` skill/agent/workflow emitted in `.claude`, `.gemini`, or `.agents` |
| FR-3 & FR-4: `StrictUndefined` & existing `harness.toml` compatibility | `tests/test_centralize_skill.py` + `tests/test_adapters.py` | Default `harness.toml` syncs cleanly; undefined Jinja variables still raise `UndefinedError` |
| Edge Case 1: Missing partial or missing skill reference | `tests/test_centralize_skill.py` monkeypatching missing partial / configuring missing skill | Masked warning written to `stderr`; `sync_workspace` completes and renders remaining valid artifacts without traceback |
| Edge Case 3 & 5: `agy` frontmatter & `.harness/instructions.md` preservation | `tests/test_centralize_skill.py` checking `.agents/skills/*/SKILL.md` frontmatter and `.harness/instructions.md` with `{{ literal }}` text | Valid `name`/`description` frontmatter preserved; user `instructions.md` appended verbatim without Jinja evaluation |
| Security: Path traversal, symlink escape, broken symlink, PII masking | `tests/test_centralize_skill.py` testing `{% include "../.env" %}`, escaping/broken symlinks, and PII in missing skill/partial names | Traversal/symlinks rejected; `stderr` warnings contain `[REDACTED]` and never leak raw emails/tokens or outside file contents |
| Repo Quality & Governance Gates | `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, `uv run saarthi verify` | All tests, lint, formatting, strict mypy typecheck, and `saarthi verify` gates pass |
