---
status: completed
---
# Implementation Plan: LangSmith Observability Hardening

## Execution Strategy & Diff-Budget Batching

- **Strict TDD per milestone**: Every milestone follows **Red** (failing test first) -> **Green** (minimal implementation) -> **Refactor** (cleanup + `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`).
- **Per-milestone file cap**: Every milestone modifies **at most 2 files**, strictly within `## Target Files` of `.harness/specs/langsmith-hardening/spec.md`.
- **Two-commit batching for `skills.minimal_diff.max_files = 12`**: `spec.md` lists 15 non-exempt files (plus exempt `.harness/harness.toml`, `README.md`, and `.harness/specs/langsmith-hardening/*`). To stay within `max_files = 12` without altering `skills.minimal_diff.max_files`:
  - **Batch 1 (Milestones 1–6b)**: 6 non-exempt files (`langsmith_sink.py`, `router.py`, `config.py`, `cli.py`, `tests/test_telemetry.py`, `tests/test_config.py`) + exempt `.harness/harness.toml`. Verify with `uv run saarthi verify` and commit before Batch 2.
  - **Batch 2 (Milestones 7–16 + final sync/verify)**: 9 non-exempt files (`adapters/claude.py`, `adapters/gemini.py`, `adapters/agy.py`, `guards/privacy_guard.py`, `.gitignore`, `tests/test_adapters.py`, `tests/test_guards.py`, `tests/test_hooks.py`, `tests/test_evals.py`) + exempt `README.md` and `saarthi sync` adapter outputs. Verify with `uv run saarthi sync` and `uv run saarthi verify` and commit.
- **Ordering rationale**: `langsmith_sink.py` and `tests/test_telemetry.py` drop references to `project`/`endpoint`/`api_key_env` in Milestone 1 before `config.py` removes them in Milestone 2. Likewise, `check_gitignore_coverage` is added and fixture `.gitignore` files are rolled out across `test_adapters.py`, `test_hooks.py`, and `test_evals.py` before `check_privacy_and_logs` enforces `check_gitignore_coverage` in Milestone 15, keeping the suite green after every milestone.

---

## Batch 1: Core `.env` Resolution, Minimal Secret-Free Config, OTLP Spans & `saarthi trace`

### Milestone 1: In-memory `.env` resolver, precedence & shared `_post_otlp_span` helper
- **Files (2)**: `tests/test_telemetry.py`, `src/saarthi/telemetry/langsmith_sink.py`
- **Red**:
  - In `tests/test_telemetry.py`:
    - Add `test_resolve_langsmith_settings_precedence_and_no_env_mutation` covering `os.environ` > `<repo_root>/.env` > defaults (`"agent-harness"`, `"https://api.smith.langchain.com/otel"`), whitespace-only values treated as unset, `source` (`"env" | "dotenv" | "missing"`), `is_langsmith_enabled`, and verifying `os.environ` is never mutated.
    - Add `test_dotenv_malformed_and_broken_symlink_warn_safely` covering `#` comments, blank lines, `export KEY=VAL`, quoted values, inline `#` comments, malformed lines, invalid UTF-8, non-regular `.env`, and broken `.env` symlinks—asserting static PII-safe warnings without echoing raw line contents or key values.
    - Update `test_langsmith_mode_exports_redacted_otlp_payload` to stop setting `cfg.observability.langsmith.project` and pass `LANGSMITH_PROJECT="saarthi-prod"` via `monkeypatch.setenv`.
  - Run `uv run pytest tests/test_telemetry.py` and observe failure.
- **Green**:
  - In `src/saarthi/telemetry/langsmith_sink.py`, add `DEFAULT_LANGSMITH_PROJECT`, `DEFAULT_LANGSMITH_ENDPOINT`, `LANGSMITH_API_KEY_ENV`, `LANGSMITH_PROJECT_ENV`, `LANGSMITH_ENDPOINT_ENV`, `MISSING_LANGSMITH_KEY_WARNING`, `LangSmithSettings`, `is_langsmith_enabled`, `_read_dotenv_in_memory`, `resolve_langsmith_settings`, and `_post_otlp_span`.
  - Update `export_langsmith_otlp_span(config, event, duration_ms, repo_root=None)` to resolve settings via `resolve_langsmith_settings(repo_root)` and send spans via `_post_otlp_span`.
- **Refactor**: Keep `.env` parsing small and pure, verify zero raw secret/line logging, and run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 2: Minimal `LangSmithObservabilityConfig` & `HarnessConfig` secret guard
- **Files (2)**: `tests/test_config.py`, `src/saarthi/config.py`
- **Red**:
  - In `tests/test_config.py`:
    - Update `test_default_config_roundtrip` to assert `loaded.observability.langsmith.redact_payloads is True` and `set(LangSmithObservabilityConfig.model_fields) == {"enabled", "redact_payloads"}`.
    - Add `test_langsmith_config_rejects_removed_and_secret_fields` asserting `ValidationError` for `project`, `endpoint`, `api_key_env`, unknown keys on `observability` / `local` / `langsmith`, forbidden credential dict keys (`api_key`, `headers`, `otlp_headers`, `*_token`, `*_secret`, `*_password`, etc.), and secret string patterns (`TEXT_REDACTION_PATTERNS`, `lsv2_pt_...`, `lsv2_sk_...`, `Bearer ...`), while confirming default `security.sensitive_fields` passes and errors contain no raw secret values.
  - Run `uv run pytest tests/test_config.py` and observe failure.
- **Green**:
  - In `src/saarthi/config.py`:
    - Add `model_config = ConfigDict(extra="forbid")` to `LocalObservabilityConfig`, `LangSmithObservabilityConfig`, and `ObservabilityConfig`, and remove `project`, `endpoint`, and `api_key_env` from `LangSmithObservabilityConfig`.
    - Add `@model_validator(mode="before")` calling `_validate_no_secrets(data)` on `HarnessConfig` with a static secret-free `ValueError`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 3: Update `.harness/harness.toml` to minimal `[observability.langsmith]` schema
- **Files (2)**: `tests/test_config.py`, `.harness/harness.toml`
- **Red**:
  - In `tests/test_config.py`, add a test loading the repository's `.harness/harness.toml` via `load_config` and verifying `[observability.langsmith]` conforms to the minimal schema (`enabled`, `redact_payloads` only).
  - Run `uv run pytest tests/test_config.py` and observe failure because `.harness/harness.toml` still has `project`, `endpoint`, `api_key_env`.
- **Green**:
  - Remove `project`, `endpoint`, and `api_key_env` from `[observability.langsmith]` in `.harness/harness.toml`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 4: Pass `repo_root` through `router.py` for `.env`-backed `saarthi.verify` spans
- **Files (2)**: `tests/test_telemetry.py`, `src/saarthi/telemetry/router.py`
- **Red**:
  - In `tests/test_telemetry.py`, extend `test_langsmith_mode_exports_redacted_otlp_payload` (with `LANGSMITH_API_KEY` cleared from `os.environ` via `monkeypatch.delenv`) to read `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, and `LANGSMITH_ENDPOINT` from `tmp_path / ".env"` during `emit_verification_telemetry(tmp_path, cfg, verdict, duration_ms=95)`.
  - Run `uv run pytest tests/test_telemetry.py` and observe failure because `router.py` does not pass `repo_root`.
- **Green**:
  - In `src/saarthi/telemetry/router.py`, pass `repo_root=repo_root` to `export_langsmith_otlp_span` and use `is_langsmith_enabled(config)`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 5: Redacted agent lifecycle span builder & sender (`saarthi.agent.<event>`)
- **Files (2)**: `tests/test_telemetry.py`, `src/saarthi/telemetry/langsmith_sink.py`
- **Red**:
  - In `tests/test_telemetry.py`, add unit tests for `build_safe_agent_attributes` and `export_agent_trace_span`:
    - Event normalization (`hook_event_name` / `event` / `event_name` / fallback `event_name` -> `saarthi.agent.<safe_event>`).
    - Session anonymization (`session_id` / `conversation_id` hashed via 16-char SHA-256 hex digest `session_id_hash`; raw ID absent).
    - `redact_payloads=True` omits prompt text, `last_assistant_message`, `tool_input` values, `tool_output`/`tool_response` values, and `transcript_path`, emitting only `payload_keys`, `tool_input_keys`, and `prompt_chars`.
    - `redact_payloads=False` emits `mask_dict`-masked, `<=512`-char `prompt_preview` and `tool_input_summary`.
    - `export_agent_trace_span` resolves `.env` and invokes `_post_otlp_span(..., timeout=2.0)`.
  - Run `uv run pytest tests/test_telemetry.py` and observe failure.
- **Green**:
  - Implement `build_safe_agent_attributes` and `export_agent_trace_span` in `src/saarthi/telemetry/langsmith_sink.py`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 6a: Non-blocking missing-credential warnings in `saarthi sync` and `saarthi verify`
- **Files (2)**: `tests/test_telemetry.py`, `src/saarthi/cli.py`
- **Red**:
  - In `tests/test_telemetry.py`:
    - Add `test_sync_and_verify_warn_non_blocking_when_key_missing` verifying `saarthi sync --langsmith` and `saarthi verify` emit `MISSING_LANGSMITH_KEY_WARNING` (and `.env` warnings if applicable) to `stderr` without failing exit code due to missing credentials.
    - Add `test_verify_stop_hook_active_skips_without_dotenv_warning` verifying `saarthi verify --stop-hook` with `{"stop_hook_active": true}` when LangSmith is enabled and `.env` is missing/broken exits `0` with empty `stderr`.
  - Run `uv run pytest tests/test_telemetry.py` and observe failure.
- **Green**:
  - In `src/saarthi/cli.py`, add a helper to resolve `LangSmithSettings` and emit masked `.env` / `MISSING_LANGSMITH_KEY_WARNING` warnings to `stderr` (`typer.echo(mask_text(...), err=True)`) when `is_langsmith_enabled(cfg)` and `settings.source == "missing"` in `sync` and `verify` (after the `--stop-hook` active early-exit check).
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 6b: Non-blocking `saarthi trace` CLI command
- **Files (2)**: `tests/test_telemetry.py`, `src/saarthi/cli.py`
- **Red**:
  - In `tests/test_telemetry.py`:
    - Add `test_cli_trace_disabled_exits_zero_without_network` covering missing `.harness/harness.toml`, broken symlink, invalid config, and LangSmith disabled -> `exit_code == 0` with zero HTTP calls.
    - Add `test_cli_trace_resilience_and_gemini_json_stdout` covering interactive TTY stdin, empty stdin, `>64 KiB` stdin, invalid UTF-8, malformed JSON, duplicate JSON keys, `NaN`/`Infinity`, non-dict JSON, missing API key, HTTP 500 / `URLError` / timeout, and invalid endpoint scheme -> always `exit_code == 0`, static masked `stderr` warning, and `"{}\n"` on `stdout` when `--json-stdout` or `--host gemini`.
    - Add `test_cli_trace_emits_redacted_agent_span_from_dotenv` testing end-to-end `saarthi trace --repo ... --host claude` reading stdin JSON + `<repo>/.env` and emitting a redacted `saarthi.agent.<event>` span.
  - Run `uv run pytest tests/test_telemetry.py` and observe failure.
- **Green**:
  - In `src/saarthi/cli.py`, implement `@app.command() def trace(...)` with `try ... finally` guaranteeing exit `0` and Gemini `{}` stdout, bounded 64 KiB non-blocking stdin parsing (reusing existing JSON safety helpers), `resolve_langsmith_settings(root)` warnings, and `export_agent_trace_span(..., timeout=2.0)` exception handling.
- **Refactor & Batch 1 Gate**:
  - Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run saarthi verify` (verifying `<= 12` non-exempt files). Commit Batch 1 before starting Batch 2.

---

## Batch 2: Adapter Settings Rendering, `.gitignore` Privacy Gate & Documentation

### Milestone 7: Conditional Claude OTEL `"env"` & `saarthi trace` lifecycle hooks
- **Files (2)**: `tests/test_adapters.py`, `src/saarthi/adapters/claude.py`
- **Red**:
  - In `tests/test_adapters.py`:
    - Update `test_sync_renders_stop_hook_guard_in_claude_and_gemini_only` to assert `"env" not in claude_settings` when LangSmith is disabled.
    - Add `test_sync_renders_langsmith_otel_and_trace_hooks_when_enabled` (Claude assertions): when LangSmith is enabled (with `.env` custom endpoint + API key), `.claude/settings.json` renders non-secret OTEL `"env"` keys (`CLAUDE_CODE_ENABLE_TELEMETRY="1"`, `OTEL_*`, `OTEL_EXPORTER_OTLP_ENDPOINT=endpoint`), never writes `OTEL_EXPORTER_OTLP_HEADERS` or `LANGSMITH_API_KEY`, and configures `saarthi trace --host claude --event ...` on `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`, and `SubagentStop` (keeping `saarthi verify --stop-hook`).
  - Run `uv run pytest tests/test_adapters.py` and observe failure.
- **Green**:
  - Update `render_claude_adapter` in `src/saarthi/adapters/claude.py` using `is_langsmith_enabled(config)` and `resolve_langsmith_settings(repo_root).endpoint`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 8: Conditional Gemini `"telemetry"` & `saarthi trace --json-stdout` hooks
- **Files (2)**: `tests/test_adapters.py`, `src/saarthi/adapters/gemini.py`
- **Red**:
  - In `tests/test_adapters.py`:
    - Assert `"telemetry" not in gemini_settings` in `test_sync_renders_stop_hook_guard_in_claude_and_gemini_only`.
    - Extend `test_sync_renders_langsmith_otel_and_trace_hooks_when_enabled` with Gemini assertions for `redact_payloads=True` (`logPrompts=False`) and `redact_payloads=False` (`logPrompts=True`), `BeforeAgent`, `BeforeTool`, `AfterTool`, and `AfterAgent` hooks (`--json-stdout` + `saarthi verify --stop-hook`), and zero `otlpHeaders` or API keys.
  - Run `uv run pytest tests/test_adapters.py` and observe failure.
- **Green**:
  - Update `render_gemini_adapter` in `src/saarthi/adapters/gemini.py`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 9: Conditional Antigravity (`agy`) `saarthi trace` hooks without native OTEL keys
- **Files (2)**: `tests/test_adapters.py`, `src/saarthi/adapters/agy.py`
- **Red**:
  - In `tests/test_adapters.py`:
    - Assert `"telemetry" not in agy_settings and "env" not in agy_settings` in `test_sync_renders_stop_hook_guard_in_claude_and_gemini_only`.
    - Extend `test_sync_renders_langsmith_otel_and_trace_hooks_when_enabled` with `agy` assertions verifying `.agents/settings.json` renders `BeforeAgent`, `BeforeTool`, `AfterTool`, and `AfterAgent` (`saarthi trace --host agy --event ...` + `saarthi verify`) with zero `"telemetry"`, `"env"`, or secret keys.
  - Run `uv run pytest tests/test_adapters.py` and observe failure.
- **Green**:
  - Update `sync_antigravity_skills` in `src/saarthi/adapters/agy.py`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 10: Implement `check_gitignore_coverage` helper in `privacy_guard.py`
- **Files (2)**: `tests/test_guards.py`, `src/saarthi/guards/privacy_guard.py`
- **Red**:
  - In `tests/test_guards.py`, add `test_privacy_gate_enforces_gitignore_coverage` testing `check_gitignore_coverage(cwd)` directly for missing `.gitignore`, broken symlink, non-regular file, missing `.env` / `*.pem` / `*.key` / `secrets` categories, negated `!.env` / `!.env*`, and equivalent valid patterns (e.g., `.env*` vs `.env` + `.env.*`, `secrets/` vs `**/secrets/**`).
  - Run `uv run pytest tests/test_guards.py` and observe failure (`ImportError`).
- **Green**:
  - Implement `check_gitignore_coverage(cwd: Path) -> str | None` in `src/saarthi/guards/privacy_guard.py` (without wiring into `check_privacy_and_logs` yet, so existing tmp-repo tests remain green while fixtures are prepared).
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 11: Update repository `.gitignore` and verify coverage
- **Files (2)**: `tests/test_guards.py`, `.gitignore`
- **Red**:
  - In `tests/test_guards.py`, add an assertion in `test_privacy_gate_enforces_gitignore_coverage` (or dedicated test) that `check_gitignore_coverage(REPO_ROOT) is None`.
  - Run `uv run pytest tests/test_guards.py` and observe failure because repo `.gitignore` lacks `.env*`, `*.pem`, `*.key`, and `**/secrets/**`.
- **Green**:
  - Append `.env`, `.env*`, `**/.env*`, `*.pem`, `*.key`, and `**/secrets/**` to `.gitignore`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 12: Prepare `.gitignore` in `tests/test_adapters.py` integration flow
- **Files (1)**: `tests/test_adapters.py`
- **Red**:
  - In `tests/test_adapters.py::test_cli_init_spec_and_verify_flow`, assert `check_gitignore_coverage(tmp_path) is None` before `saarthi verify` -> fails because the tmp git repo has no `.gitignore`.
- **Green**:
  - Commit `.gitignore` (covering `.env*`, `*.pem`, `*.key`, `**/secrets/**`) in `test_cli_init_spec_and_verify_flow`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 13: Prepare `.gitignore` in `tests/test_hooks.py` fixture
- **Files (1)**: `tests/test_hooks.py`
- **Red**:
  - In `tests/test_hooks.py::test_cli_verify_staged_ignores_unstaged_blocks_staged_and_logs_mode`, assert `check_gitignore_coverage(tmp_path) is None` -> fails because `_init_git_repo` has no `.gitignore`.
- **Green**:
  - Commit `.gitignore` (covering `.env*`, `*.pem`, `*.key`, `**/secrets/**`) in `_init_git_repo` in `tests/test_hooks.py`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 14: Prepare `.gitignore` in `tests/test_evals.py` fixture
- **Files (1)**: `tests/test_evals.py`
- **Red**:
  - In `tests/test_evals.py::test_worktree_eval_runner_grades_pass_and_fail_and_cleans_up`, assert `check_gitignore_coverage(tmp_path) is None` -> fails because `_setup_eval_repo` has no `.gitignore`.
- **Green**:
  - Commit `.gitignore` (covering `.env*`, `*.pem`, `*.key`, `**/secrets/**`) in `_setup_eval_repo` in `tests/test_evals.py`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src`.

### Milestone 15: Enforce `check_gitignore_coverage` inside `check_privacy_and_logs` (`[privacy-gate]`)
- **Files (2)**: `tests/test_guards.py`, `src/saarthi/guards/privacy_guard.py`
- **Red**:
  - In `tests/test_guards.py`:
    - Update `_init_git_repo` to commit a valid `.gitignore`.
    - Extend `test_privacy_gate_enforces_gitignore_coverage` to run `check_privacy_and_logs` and `run_all_guards(..., staged=False)` & `run_all_guards(..., staged=True)` against missing/incomplete/broken-symlink `.gitignore` and assert `[privacy-gate]` failure.
  - Run `uv run pytest tests/test_guards.py` and observe failure because `check_privacy_and_logs` does not yet call `check_gitignore_coverage`.
- **Green**:
  - Call `check_gitignore_coverage(cwd)` inside `check_privacy_and_logs` in `src/saarthi/guards/privacy_guard.py` and append any finding to `violations`.
- **Refactor**: Run `uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run mypy src` (including `tests/test_hooks.py::test_cli_verify_staged_ignores_unstaged_blocks_staged_and_logs_mode` and `tests/test_evals.py::test_worktree_eval_runner_grades_pass_and_fail_and_cleans_up`).

### Milestone 16: Update `README.md` for `.env`, LangSmith config, `saarthi trace`, and adapters
- **Files (2)**: `tests/test_adapters.py`, `README.md`
- **Red**:
  - In `tests/test_adapters.py`, add a doc check verifying `README.md` documents `.env`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`, `GEMINI_TELEMETRY_OTLP_HEADERS`, `redact_payloads`, `saarthi trace`, `agy` lifecycle hooks without native OTEL schema, and `.gitignore` enforcement in `[privacy-gate]`.
  - Run `uv run pytest tests/test_adapters.py` and observe failure.
- **Green**:
  - Update `README.md` with `.env` setup instructions, environment variables, minimal `[observability.langsmith]` schema, `saarthi trace` CLI reference, per-adapter (`claude`, `gemini`, `agy`) telemetry & hook behavior, and `[privacy-gate]` `.gitignore` enforcement.
- **Refactor & Final Verification (Batch 2 Gate)**:
  - Run `uv run saarthi sync` to refresh adapter files and `.harness/.lock.json`.
  - Run full verification suite:
    - `uv run pytest -q`
    - `uv run ruff check .`
    - `uv run ruff format --check .`
    - `uv run mypy src`
    - `uv run saarthi verify`
