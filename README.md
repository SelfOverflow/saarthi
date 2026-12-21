# saarthi

Tool-agnostic AI coding governance, zero-PII enforcement, and 0-to-1 delivery harness.

`saarthi` maintains a single `.harness/` control plane in your repository and renders consistent rules, skills, subagents, workflows, security deny-lists, and verification hooks across AI coding CLIs (**Claude Code**, **Gemini CLI**, and **Antigravity (`agy`)**), while enforcing deterministic verification gates on your working tree, staged Git index, and pre-commit hooks.

## Requirements

- Python `>= 3.14` (automatically provisioned by `uv` when using `uv tool install` or `uvx`)
- Git
- [`uv`](https://docs.astral.sh/uv/) (recommended) or [`pipx`](https://pipx.pypa.io/)

## Installation

### End-User Install (from GitHub)

Install globally with `uv` (recommended):

```bash
uv tool install git+https://github.com/SelfOverflow/saarthi.git
saarthi --version
```

Pin to a specific tag/release or upgrade later:

```bash
uv tool install git+https://github.com/SelfOverflow/saarthi.git@v0.1.0
uv tool upgrade saarthi
```

Run once without installing globally:

```bash
uvx --from git+https://github.com/SelfOverflow/saarthi.git saarthi --version
```

Or install with `pipx` (requires Python `>= 3.14` locally):

```bash
pipx install git+https://github.com/SelfOverflow/saarthi.git
pipx upgrade saarthi
```

### Local Development Setup

```bash
git clone https://github.com/SelfOverflow/saarthi.git
cd saarthi
uv sync
uv run saarthi --version
```

## Quickstart

1. **Initialize the `.harness/` control plane** in a Git repository (auto-detects Python, TypeScript, Kotlin, and Go profiles and renders supported adapters):

   ```bash
   saarthi init
   ```

2. **Create and approve a 0-to-1 spec bundle** under `.harness/specs/<slug>/`:

   ```bash
   saarthi spec new my-feature --title "My Feature"
   # Fill out requirements.md, spec.md (with ## Target Files), and plan.md
   saarthi spec approve my-feature
   ```

3. **Run verification gates** (working tree or staged index):

   ```bash
   saarthi verify
   saarthi verify --staged
   ```

4. **Install the Git pre-commit hook** (`saarthi verify --staged`):

   ```bash
   saarthi hook install
   ```

## 0-to-1 Delivery Lifecycle

`saarthi` renders workflows, subagents, and skills into each configured CLI adapter:

- **Workflows**: `/gather-reqs` -> `/write-spec` -> `/plan-feature` -> `/tdd-feature` -> `/red-team`
- **Subagents**: `requirements-interviewer`, `spec-architect`, `implementation-planner`, `diff-reviewer`, `adversarial-breaker`
- **Built-in Skills**:
  - `minimal-diff` — enforces `max_files`, `max_lines`, and `protected_paths`
  - `tdd-feature` — enforces Red-Green-Refactor test-driven development
  - `pii-safe-logs` — prevents logging raw PII or secrets

To scaffold a repo-local custom skill under `.harness/skills/<name>/SKILL.md.j2`:

```bash
saarthi skill new my-skill
# Add "my-skill" to `enabled` under `[skills]` in .harness/harness.toml
saarthi sync
```

## CLI Adapters & Stop-Hook Guard

`saarthi sync` renders managed files and tracks checksums in `.harness/.lock.json` for:

| Adapter | Generated Files | Hook Configured |
| --- | --- | --- |
| `claude` | `CLAUDE.md`, `.claude/settings.json`, `.claude/skills/`, `.claude/agents/`, `.claude/commands/` | `Stop` & `SubagentStop` -> `saarthi verify --stop-hook`; when LangSmith enabled, non-secret OTEL `env` + `saarthi trace` on lifecycle events |
| `gemini` | `GEMINI.md`, `.geminiignore`, `.gemini/policies/security.toml`, `.gemini/settings.json`, `.gemini/skills/`, `.gemini/agents/`, `.gemini/commands/` | `AfterAgent` -> `saarthi verify --stop-hook`; when LangSmith enabled, non-secret `telemetry` + `saarthi trace --json-stdout` on lifecycle events |
| `agy` | `AGENTS.md`, `.agents/settings.json`, `.agents/skills/` | `AfterAgent` -> `saarthi verify`; when LangSmith enabled, `saarthi trace` on lifecycle events (no native OTEL schema) |

*(Note: `codex` is accepted in `.harness/harness.toml` `adapters` configuration but is skipped by `sync_workspace` as unsupported.)*

### Preventing Infinite Stop-Hook Loops (`--stop-hook`)

When Claude Code (`Stop` / `SubagentStop`) or Gemini CLI (`AfterAgent`) invokes `saarthi verify --stop-hook`, `saarthi` reads up to 64 KiB of JSON from `stdin` (skipping `stdin` when attached to an interactive TTY):

- If `"stop_hook_active": true`, verification and telemetry are skipped and `saarthi` exits `0` with a brief status line so the host CLI can terminate cleanly.
- If `"stop_hook_active": false` or absent, normal verification runs (`0` pass, `2` gate failure).
- While a bundle under `workflow.specs_dir` has `spec.md` at `status: draft` and has uncommitted or untracked changes, `--stop-hook` skips only the `spec-gate`. All other gates still run. `saarthi verify` and `saarthi verify --staged` stay strict.
- If piped `stdin` is empty, exceeds 64 KiB, is invalid UTF-8/JSON, has duplicate keys or non-RFC 8259 constants (`NaN`/`Infinity`), is not a JSON object, or has a non-boolean `stop_hook_active`, `saarthi` exits with non-blocking code `1` and a static `stderr` error without echoing raw `stdin`.

## Verification Gates & Exit Codes

`saarthi verify` runs four deterministic gates configured in `.harness/harness.toml`:

1. **`spec-gate`**: Requires an approved spec (`status: approved`) under `workflow.specs_dir` and ensures all modified non-exempt files are declared in `## Target Files` of the active `spec.md`.
2. **`minimal-diff`**: Blocks edits to `protected_paths` and enforces `max_files` and `max_lines` budgets.
3. **`privacy-gate`**: Blocks staging/exposing `security.blocked_paths`, enforces that `.gitignore` exists and ignores `.env*`, `*.pem`, `*.key`, and `**/secrets/**`, scans diffs/working files for hardcoded secret patterns and Python AST `print`/`logger` leaks of `sensitive_fields`, and scans configured `log_globs`.
4. **Path-Scoped Language Checks**: Runs configured `lint` and `test` commands (`[[commands]]`) matching changed file globs.

### Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success (or `verify` skipped when `.harness/harness.toml` is absent; `hook uninstall` when no hook is installed; `--stop-hook` with `stop_hook_active: true`) |
| `1` | Operational, configuration, validation, filesystem, Git repository, or external command error (non-traceback, PII-masked `stderr`) |
| `2` | Verification gate failure (`verify`), benchmark failure (`eval` when `passed < total`), or CLI usage/flag conflict error |

## CLI Reference

| Command | Description |
| --- | --- |
| `saarthi --version` / `-V`, `saarthi version` | Print installed `saarthi` version |
| `saarthi init [--repo PATH]` | Initialize `.harness/harness.toml` & `instructions.md` and run `sync` |
| `saarthi sync [--repo PATH] [--langsmith \| --local]` | Re-render supported adapters (`claude`, `gemini`, `agy`) and optionally switch telemetry mode |
| `saarthi spec new SLUG --title TITLE [--repo PATH]` | Scaffold draft `requirements.md`, `spec.md`, and `plan.md` |
| `saarthi spec approve SLUG [--repo PATH]` | Mark a draft spec bundle `status: approved` |
| `saarthi skill new NAME [--repo PATH]` | Scaffold `.harness/skills/<name>/SKILL.md.j2` |
| `saarthi hook install [--repo PATH] [--force]` | Install `.git/hooks/pre-commit` (`saarthi verify --staged`) |
| `saarthi hook uninstall [--repo PATH] [--force]` | Remove Saarthi-managed pre-commit hook |
| `saarthi verify [--repo PATH] [--staged] [--stop-hook]` | Run spec, diff-budget, privacy, and language gates |
| `saarthi trace [--repo PATH] [--host HOST] [--event EVENT] [--json-stdout]` | Emit a non-blocking, redacted agent lifecycle span to LangSmith (`always exits 0`) |
| `saarthi stats [--repo PATH]` | Summarize local verification runs from `.harness/metrics.jsonl` |
| `saarthi eval [--repo PATH] [--evals-file PATH] [--agent-cmd CMD]` | Run golden benchmark tasks in isolated Git worktrees |

## Configuration (`.harness/harness.toml`)

Key sections managed in `.harness/harness.toml`:

- `[harness]` — `version`, `adapters` (`["claude", "gemini", "agy", "codex"]`)
- `[security]` — `blocked_paths`, `sensitive_fields`, `scan_existing_logs`, `log_globs`
- `[workflow]` — `specs_dir`, `require_approved_spec`, `enforce_spec_file_scope`, `exempt_paths`
- `[[commands]]` — path-scoped `format`, `lint`, and `test` commands
- `[skills]` & `[skills.minimal_diff]` — enabled skills, `max_files`, `max_lines`, `protected_paths`
- `[adversarial]` — `enabled`, `mode`, `attack_tracks`, `exploit_tests_dir`
- `[observability]` & `[observability.langsmith]` — `mode` (`"local"`, `"langsmith"`, `"dual"`), local `metrics_file` (`.harness/metrics.jsonl`), and non-secret LangSmith toggle (`enabled = false`, `redact_payloads = true`). `.harness/harness.toml` never stores API keys, headers, or LangSmith endpoints/projects.
- `[hooks.pre_commit]` — `run_lint`, `run_tests`

## LangSmith Observability & `.env` Setup

Secrets and routing configuration live in environment variables or `<repo_root>/.env` (never in `.harness/harness.toml` or adapter settings files):

1. Ensure `.gitignore` ignores `.env*`, `*.pem`, `*.key`, and `**/secrets/**` (enforced by `privacy-gate` during `saarthi verify`).
2. Create `.env` in your repository root (or export the variables in your shell environment; shell environment variables take precedence over `.env`):

   ```dotenv
   LANGSMITH_API_KEY=lsv2_pt_your_key_here
   # Optional overrides:
   # LANGSMITH_PROJECT=agent-harness
   # LANGSMITH_ENDPOINT=https://api.smith.langchain.com/otel
   # Optional native host OTEL headers (if enabling host CLI OTLP export directly):
   # OTEL_EXPORTER_OTLP_HEADERS="x-api-key=lsv2_pt_your_key_here"
   # GEMINI_TELEMETRY_OTLP_HEADERS='{"x-api-key":"lsv2_pt_your_key_here"}'
   ```

3. Enable LangSmith telemetry and re-render adapters:

   ```bash
   saarthi sync --langsmith
   ```

   If LangSmith is enabled in `.harness/harness.toml` and neither `LANGSMITH_API_KEY` in the environment nor `.env` provides a key, `saarthi sync`, `saarthi verify`, and `saarthi trace` emit a non-blocking warning to `stderr` that LangSmith telemetry will not work.

### How Real-Time Agent Tracing Works

- **Lifecycle hook tracing (`saarthi trace`)**: When LangSmith is enabled, `saarthi sync` wires `saarthi trace` into agent lifecycle hooks (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`, `SubagentStop` for `claude`; `BeforeAgent`, `BeforeTool`, `AfterTool`, `AfterAgent` for `gemini` and `agy`) so events stream to LangSmith as the agent runs. When `redact_payloads = true` (default), prompt contents and tool arguments/outputs are omitted and session IDs are SHA-256 hashed. `saarthi trace` always exits `0` so telemetry issues never block the agent.
- **Native OTEL settings**: `claude` receives non-secret `env` OTEL flags and `gemini` receives non-secret `telemetry` settings (`logPrompts: false` when `redact_payloads = true`), while auth headers stay in `.env` / shell env (`OTEL_EXPORTER_OTLP_HEADERS`, `GEMINI_TELEMETRY_OTLP_HEADERS`). `agy` has no native OTEL schema in `.agents/settings.json` and uses `saarthi trace` + `saarthi verify` lifecycle hooks.

## Development

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run saarthi verify
```
