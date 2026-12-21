---
status: completed
---
# Technical Spec: LangSmith Observability Hardening

## Overview

Harden `saarthi`'s LangSmith observability, secret hygiene, and adapter lifecycle tracing so that:
1. `.harness/harness.toml` stores zero secrets or LangSmith routing metadata (`[observability.langsmith]` contains only `enabled` and `redact_payloads`), and config validation rejects removed or sensitive fields/patterns.
2. `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, and `LANGSMITH_ENDPOINT` are resolved at runtime with precedence `os.environ` -> `<repo_root>/.env` (parsed in memory without mutating `os.environ`) -> non-blocking `stderr` warning when enabled without credentials.
3. A fast, non-blocking `saarthi trace` CLI command emits redacted real-time `saarthi.agent.<event>` OTLP spans using a shared OTLP sender helper also used by `saarthi.verify`, always exiting `0` (and emitting `{}` on `stdout` when required by Gemini CLI hooks).
4. `saarthi sync` renders non-secret OTEL settings and `saarthi trace` lifecycle hooks in `.claude/settings.json` and `.gemini/settings.json`, and `saarthi trace` lifecycle hooks only in `.agents/settings.json` (`agy`, which has no native OTEL schema), only when LangSmith is enabled.
5. `saarthi verify` (`[privacy-gate]`) enforces that `<repo_root>/.gitignore` exists and covers `.env*` and secret file patterns (`*.pem`, `*.key`, `**/secrets/**`), and this repository's `.gitignore` and `README.md` are updated accordingly.

## Target Files

- `.gitignore` — Add `.env`, `.env*`, `**/.env*`, `*.pem`, `*.key`, and `**/secrets/**` ignore rules
- `src/saarthi/config.py` — Narrow `LangSmithObservabilityConfig` to `enabled` and `redact_payloads`; reject removed/extra fields and secret keys/patterns in `HarnessConfig`
- `src/saarthi/telemetry/langsmith_sink.py` — Add in-memory `.env` resolver, `resolve_langsmith_settings`, shared `_post_otlp_span` helper, `repo_root`-aware `export_langsmith_otlp_span`, and `export_agent_trace_span`
- `src/saarthi/telemetry/router.py` — Pass `repo_root` through `emit_verification_telemetry` to `export_langsmith_otlp_span`
- `src/saarthi/cli.py` — Add non-blocking `saarthi trace` command and emit non-blocking missing-credential warnings in `sync`, `verify`, and `trace`
- `src/saarthi/adapters/claude.py` — Conditionally render non-secret OTEL `"env"` keys and `saarthi trace` hooks when LangSmith is enabled
- `src/saarthi/adapters/gemini.py` — Conditionally render non-secret `"telemetry"` settings and `saarthi trace` hooks (`--json-stdout`) when LangSmith is enabled
- `src/saarthi/adapters/agy.py` — Conditionally render `saarthi trace` hooks (without unsupported OTEL keys) when LangSmith is enabled
- `src/saarthi/guards/privacy_guard.py` — Add `check_gitignore_coverage` and enforce it inside `check_privacy_and_logs`
- `tests/test_config.py` — Add tests for minimal `LangSmithObservabilityConfig` schema and rejection of removed/sensitive fields and secret patterns
- `tests/test_telemetry.py` — Update removed `.project` reference, add `.env` precedence/malformed/missing-key tests, and add `saarthi trace` and `saarthi.verify` OTLP tests
- `tests/test_adapters.py` — Add `.gitignore` to tmp repo in `test_cli_init_spec_and_verify_flow` and test LangSmith enabled vs disabled adapter rendering for `claude`, `gemini`, and `agy`
- `tests/test_guards.py` — Update existing tmp repo helpers to include `.gitignore` and add `[privacy-gate]` tests for missing/incomplete/broken-symlink `.gitignore`
- `tests/test_hooks.py` — Include `.gitignore` in `_init_git_repo` so staged verification and live pre-commit hook tests satisfy `[privacy-gate]`
- `tests/test_evals.py` — Include `.gitignore` in `_setup_eval_repo` so worktree evaluation tests satisfy `[privacy-gate]`
- `tests/adversarial/test_staged_precommit_redteam.py` — Include `.gitignore` in `_init_git_repo` so staged red-team gate tests satisfy `[privacy-gate]`
- `.harness/harness.toml` — Remove `project`, `endpoint`, `api_key_env` from `[observability.langsmith]` (exempt `.harness/` file)
- `README.md` — Document `.env` setup, LangSmith env vars, minimal `[observability.langsmith]` schema, `saarthi trace`, and adapter differences (`claude`, `gemini`, `agy`)
- `.harness/specs/langsmith-hardening/spec.md` — Technical specification (exempt `.harness/` file)
- `.harness/specs/langsmith-hardening/plan.md` — Implementation plan (exempt `.harness/` file)

> **Diff Budget Note**: The 15 non-exempt files above exceed `skills.minimal_diff.max_files = 12` in `.harness/harness.toml` if modified in a single commit; implement in two commits (core config/telemetry/privacy + tests first, then CLI/adapters/README) or update `max_files` with user approval.

## Data, Schema & API Contracts

### 1. Configuration Schema (`src/saarthi/config.py` & `.harness/harness.toml`)

```python
class LocalObservabilityConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metrics_file: str = ".harness/metrics.jsonl"
    otlp_endpoint: str = ""


class LangSmithObservabilityConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    redact_payloads: bool = True


class ObservabilityConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["local", "langsmith", "dual"] = "local"
    local: LocalObservabilityConfig = Field(default_factory=LocalObservabilityConfig)
    langsmith: LangSmithObservabilityConfig = Field(default_factory=LangSmithObservabilityConfig)
```

- **Removed fields**: `project`, `endpoint`, and `api_key_env` are removed from `LangSmithObservabilityConfig` and `.harness/harness.toml`. Because `extra="forbid"` is set, loading a `harness.toml` containing any of these keys raises `pydantic.ValidationError`.
- **Sensitive key & secret pattern guard on `HarnessConfig`**:
  - Add `@model_validator(mode="before")` on `HarnessConfig` calling `_validate_no_secrets(data)`.
  - Recursively walk `dict`/`list` inputs:
    - Reject any dictionary key whose lowercased name matches forbidden credential keys (`api_key`, `api_key_env`, `auth_header`, `auth_headers`, `authorization`, `bearer_token`, `client_secret`, `headers`, `langsmith_api_key`, `otlp_headers`, `password`, `private_key`, `secret`, `secret_key`, `token`) or ends with `_api_key`, `_secret`, `_token`, `_password`, `_headers`. (List elements inside `security.sensitive_fields` are string values, not dict keys, so defaults remain valid.)
    - Reject any string value matching `TEXT_REDACTION_PATTERNS`, `r"\blsv2_(?:pt|sk)_[A-Za-z0-9_-]{8,}\b"`, or `r"(?i)\bbearer\s+[A-Za-z0-9._-]{8,}"`.
  - Raise `ValueError` with a static, secret-free message (e.g., `"Configuration contains forbidden credential key or secret pattern"`), which Pydantic surfaces as `ValidationError` and `cli.py` exits with code `1` without tracebacks or raw values.
- **`.harness/harness.toml`**:
  ```toml
  [observability.langsmith]
  enabled = false
  redact_payloads = true
  ```

### 2. In-Memory `.env` Resolver & Precedence (`src/saarthi/telemetry/langsmith_sink.py`)

- **Constants**:
  - `DEFAULT_LANGSMITH_PROJECT = "agent-harness"`
  - `DEFAULT_LANGSMITH_ENDPOINT = "https://api.smith.langchain.com/otel"`
  - `LANGSMITH_API_KEY_ENV = "LANGSMITH_API_KEY"`
  - `LANGSMITH_PROJECT_ENV = "LANGSMITH_PROJECT"`
  - `LANGSMITH_ENDPOINT_ENV = "LANGSMITH_ENDPOINT"`
  - `MISSING_LANGSMITH_KEY_WARNING = "Warning: LangSmith telemetry is enabled, but .env / LANGSMITH_API_KEY is missing; telemetry will not be sent."`
- **Helpers & Data Contracts**:
  ```python
  @dataclass(frozen=True)
  class LangSmithSettings:
      api_key: str
      project: str
      endpoint: str
      source: Literal["env", "dotenv", "missing"]
      warnings: tuple[str, ...] = ()

  def is_langsmith_enabled(config: HarnessConfig) -> bool:
      return config.observability.langsmith.enabled or config.observability.mode in {"langsmith", "dual"}

  def resolve_langsmith_settings(repo_root: Path | None = None) -> LangSmithSettings: ...
  ```
- **`.env` Parsing Rules (`_read_dotenv_in_memory(env_path: Path)`)**:
  - Never mutate `os.environ`. Never log, raise with, or return raw line contents or secret values.
  - Check `env_path.is_symlink() and not env_path.exists()` -> return `({}, ("Warning: .env is a broken symlink; ignoring .env.",))`.
  - If not `env_path.exists()` -> return `({}, ())`.
  - If not `env_path.is_file()` -> return `({}, ("Warning: .env is not a regular file; ignoring .env.",))`.
  - Read UTF-8 text safely (`try ... except (OSError, UnicodeDecodeError)` -> generic warning without file content).
  - For each line:
    - Strip outer whitespace; ignore blank lines and `#` comments.
    - Strip optional `export ` prefix.
    - If `=` absent or key does not match `^[A-Za-z_][A-Za-z0-9_]*$`, record a generic warning (`"Warning: ignored malformed line in .env."`) without echoing the line.
    - Unquote matching `'...'` or `"..."` values; for unquoted values, strip inline `#` comments preceded by whitespace, then `.strip()`.
    - Retain in memory **only** `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, and `LANGSMITH_ENDPOINT`.
- **Precedence**:
  - For each of `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT`:
    1. `os.environ.get(name, "").strip()` (non-empty wins)
    2. `<repo_root>/.env` in-memory value (non-empty)
    3. Default (`""` for API key, `"agent-harness"` for project, `"https://api.smith.langchain.com/otel"` for endpoint)
  - `source` is `"env"` if `os.environ` provided `LANGSMITH_API_KEY`, `"dotenv"` if `.env` provided it, else `"missing"`.
- **Missing-Credential Warning Behavior**:
  - When `is_langsmith_enabled(cfg)` and `settings.source == "missing"`:
    - `saarthi sync`: emit `MISSING_LANGSMITH_KEY_WARNING` (plus any `.env` parse warnings) to `stderr` via `typer.echo(mask_text(...), err=True)`; still complete sync with exit code `0`.
    - `saarthi verify` (when not skipped by `--stop-hook` active): `export_langsmith_otlp_span` returns `False` and `router.py`/`cli.py` emits `MISSING_LANGSMITH_KEY_WARNING` to `stderr` without failing verification.
    - `saarthi trace`: emit `MISSING_LANGSMITH_KEY_WARNING` to `stderr` and exit `0` without making any HTTP request.

### 3. Shared OTLP Sender, `saarthi.verify` & `saarthi.agent.<event>` (`langsmith_sink.py` & `router.py`)

- **Shared Sender Helper**:
  ```python
  def _post_otlp_span(
      settings: LangSmithSettings,
      span_name: str,
      attributes: dict[str, Any],
      duration_ms: int,
      *,
      sensitive_fields: set[str],
      timeout: float = 5.0,
  ) -> bool:
  ```
  - Always runs `mask_dict(attributes, sensitive_fields=sensitive_fields)` before building OTLP `attributes` (`[{"key": f"saarthi.{k}", "value": {"stringValue": str(v)}} ...]`).
  - Validates `url = f"{settings.endpoint.rstrip('/')}/v1/traces"` starts with `("https://", "http://")`; raises `ValueError` otherwise.
  - Sends `POST` with `Content-Type: application/json`, `x-api-key: settings.api_key`, `Langsmith-Project: settings.project`, and `timeout=timeout`.
  - Returns `int(getattr(resp, "status", 200)) < 300`.
- **Verification Span (`export_langsmith_otlp_span`)**:
  ```python
  def export_langsmith_otlp_span(
      config: HarnessConfig,
      event: dict[str, Any],
      duration_ms: int,
      repo_root: Path | None = None,
  ) -> bool:
  ```
  - Resolves `settings = resolve_langsmith_settings(repo_root)`.
  - If `not settings.api_key`, logs warning (and returns `False`).
  - Calls `_post_otlp_span(settings, "saarthi.verify", event, duration_ms, sensitive_fields=set(config.security.sensitive_fields), timeout=5.0)`.
- **`src/saarthi/telemetry/router.py`**:
  - `emit_verification_telemetry` passes `repo_root=repo_root` to `export_langsmith_otlp_span`.
- **Agent Lifecycle Span (`export_agent_trace_span`)**:
  ```python
  def build_safe_agent_attributes(
      config: HarnessConfig,
      payload: dict[str, Any],
      *,
      host: str | None = None,
      event_name: str | None = None,
  ) -> tuple[str, dict[str, Any]]:
  ```
  - Extracts `raw_event = str(payload.get("hook_event_name") or payload.get("event") or payload.get("event_name") or event_name or "unknown")`.
  - Normalizes `safe_event = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_event).strip("_") or "unknown"`.
  - Span name: `f"saarthi.agent.{safe_event}"`.
  - Extracts safe metadata:
    - `event`: `safe_event`
    - `host`: `(host or str(payload.get("host") or "unknown")).strip().lower()`
    - `tool_name`: `mask_text(str(payload["tool_name"]))` if `"tool_name"` in `payload` (or `"tool"`), else omitted
    - `session_id_hash`: `hashlib.sha256(str(sid).encode("utf-8")).hexdigest()[:16]` if `sid := (payload.get("session_id") or payload.get("conversation_id"))` else omitted (raw session ID is never exported)
    - `redact_payloads`: `config.observability.langsmith.redact_payloads`
    - When `redact_payloads=True`: MUST NOT export raw prompt strings, `last_assistant_message`, `tool_input` values, `tool_output`/`tool_response` values, or `transcript_path`. Export only structural metadata: `payload_keys` (sorted comma-joined key names), `tool_input_keys` (if `tool_input` is a `dict`), and `prompt_chars` (integer length if `prompt`/`user_prompt` is a `str`).
    - When `redact_payloads=False`: include masked summary fields (`prompt_preview`, `tool_input_summary`, truncated to <=512 chars) passed through `mask_dict`.
  - `export_agent_trace_span(repo_root: Path, config: HarnessConfig, payload: dict[str, Any], *, host: str | None = None, event_name: str | None = None, timeout: float = 2.0) -> bool` resolves settings, checks `api_key`, and calls `_post_otlp_span(..., timeout=timeout)`.

### 4. `saarthi trace` CLI Contract (`src/saarthi/cli.py`)

```python
@app.command()
def trace(
    repo: RepoOption = Path("."),
    host: Annotated[str | None, typer.Option("--host", help="Host adapter name (claude, gemini, agy)")] = None,
    event: Annotated[str | None, typer.Option("--event", help="Fallback hook event name")] = None,
    json_stdout: Annotated[
        bool,
        typer.Option("--json-stdout", help="Emit {} JSON on stdout (required by Gemini CLI hooks)"),
    ] = False,
) -> None:
```

- **Execution & Resilience Guarantees**:
  - Uses `try ... finally` so **every execution path exits `0`** and, when `json_stdout or (host is not None and host.strip().lower() == "gemini")`, writes `"{}\n"` to `stdout`.
  - Loads `.harness/harness.toml` if present; if missing, broken/non-file, invalid config, or `not is_langsmith_enabled(cfg)`, exits `0` immediately with **zero** network calls.
  - Reads bounded `stdin` (capped at `65_536` bytes):
    - Interactive TTY (`isatty() == True`) or `None` -> uses `{}` without blocking.
    - Empty, `> 64 KiB`, invalid UTF-8, invalid JSON, duplicate JSON keys, non-RFC 8259 constants, or non-dict JSON -> emits a static, PII-safe warning to `stderr` (never echoing raw `stdin`) and falls back to `{}` without failing.
  - Resolves `settings = resolve_langsmith_settings(root)`. Emits any masked `.env` warnings or `MISSING_LANGSMITH_KEY_WARNING` to `stderr`; if `not settings.api_key`, skips HTTP and exits `0`.
  - Calls `export_agent_trace_span(root, cfg, payload, host=host, event_name=event, timeout=2.0)` inside `try ... except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException, TimeoutError)` -> on failure, logs masked warning to `stderr` and exits `0`.
- **Non-agent commands**: `init`, `sync`, `spec`, `hook`, `eval` do NOT emit LangSmith spans.

### 5. Adapter Settings Rendering (`claude.py`, `gemini.py`, `agy.py`)

Let `langsmith_on = is_langsmith_enabled(config)` and `endpoint = resolve_langsmith_settings(repo_root).endpoint` (non-secret URL only).

- **When `langsmith_on` is `False`**:
  - `claude.py`: `.claude/settings.json` has `"permissions"` and `"hooks"` (`Stop` and `SubagentStop` -> `saarthi verify --stop-hook` only). No `"env"`, no `saarthi trace`.
  - `gemini.py`: `.gemini/settings.json` has `"hooks"` (`AfterAgent` -> `saarthi verify --stop-hook` only). No `"telemetry"`, no `saarthi trace`.
  - `agy.py`: `.agents/settings.json` has `"permissions"` and `"hooks"` (`AfterAgent` -> `saarthi verify` only). No `"telemetry"`, no `"env"`, no `saarthi trace`.
- **When `langsmith_on` is `True`**:
  - `claude.py` (`.claude/settings.json`):
    - `"env"`: `CLAUDE_CODE_ENABLE_TELEMETRY="1"`, `OTEL_METRICS_EXPORTER="otlp"`, `OTEL_LOGS_EXPORTER="otlp"`, `OTEL_TRACES_EXPORTER="otlp"`, `OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf"`, `OTEL_EXPORTER_OTLP_ENDPOINT=endpoint`. (Never `OTEL_EXPORTER_OTLP_HEADERS` or `LANGSMITH_API_KEY`.)
    - `"hooks"`:
      - `SessionStart`: `saarthi trace --host claude --event SessionStart`
      - `UserPromptSubmit`: `saarthi trace --host claude --event UserPromptSubmit`
      - `PreToolUse` (`matcher: "*"`): `saarthi trace --host claude --event PreToolUse`
      - `PostToolUse` (`matcher: "*"`): `saarthi trace --host claude --event PostToolUse`
      - `Stop`: `saarthi trace --host claude --event Stop` + `saarthi verify --stop-hook`
      - `SubagentStop`: `saarthi trace --host claude --event SubagentStop` + `saarthi verify --stop-hook`
  - `gemini.py` (`.gemini/settings.json`):
    - `"telemetry"`: `{"enabled": True, "traces": True, "target": "local", "otlpEndpoint": endpoint, "otlpProtocol": "http", "logPrompts": not config.observability.langsmith.redact_payloads}`. (Never `otlpHeaders` or API keys.)
    - `"hooks"` (each with `matcher: "*"`):
      - `BeforeAgent`: `saarthi trace --host gemini --event BeforeAgent --json-stdout`
      - `BeforeTool`: `saarthi trace --host gemini --event BeforeTool --json-stdout`
      - `AfterTool`: `saarthi trace --host gemini --event AfterTool --json-stdout`
      - `AfterAgent`: `saarthi trace --host gemini --event AfterAgent --json-stdout` + `saarthi verify --stop-hook`
  - `agy.py` (`.agents/settings.json`):
    - No native OTEL `"env"` or `"telemetry"` keys.
    - `"hooks"` (each with `matcher: "*"`):
      - `BeforeAgent`: `saarthi trace --host agy --event BeforeAgent`
      - `BeforeTool`: `saarthi trace --host agy --event BeforeTool`
      - `AfterTool`: `saarthi trace --host agy --event AfterTool`
      - `AfterAgent`: `saarthi trace --host agy --event AfterAgent` + `saarthi verify`

### 6. `.gitignore` Enforcement (`src/saarthi/guards/privacy_guard.py` & `.gitignore`)

- **Repository `.gitignore`**: Append `.env`, `.env*`, `**/.env*`, `*.pem`, `*.key`, `**/secrets/**`.
- **`check_gitignore_coverage(cwd: Path) -> str | None`**:
  - Inspects `cwd / ".gitignore"` only (never reads `.env*`).
  - Rejects broken symlinks, missing `.gitignore`, or non-regular files.
  - Parses active positive ignore patterns (non-empty, non-`#`, non-`!`) and checks for negations (`!.env`, `!.env*`) that re-expose `.env`.
  - Verifies coverage of all four required categories (accepting equivalent patterns):
    1. `.env` / `.env*` (e.g., `.env*`, `**/.env*`, `/.env*`, or both `.env` and `.env.*`)
    2. `*.pem` (e.g., `*.pem`, `**/*.pem`)
    3. `*.key` (e.g., `*.key`, `**/*.key`)
    4. `secrets` directory (e.g., `**/secrets/**`, `secrets/**`, `secrets/`, `secrets`)
  - Returns an actionable violation string naming missing pattern categories if incomplete, or `None` when covered.
- Called from `check_privacy_and_logs` so any failure is returned under `[privacy-gate] Blocked sensitive exposure:`.

## Security & Zero-PII Rules

- **Zero Secret Persistence**: Never write `LANGSMITH_API_KEY`, `OTEL_EXPORTER_OTLP_HEADERS`, `GEMINI_TELEMETRY_OTLP_HEADERS`, or any credential into `.harness/harness.toml`, `.claude/settings.json`, `.gemini/settings.json`, `.agents/settings.json`, `.harness/.lock.json`, or `.harness/metrics.jsonl`.
- **Zero `.env` Exposure**: Never read `.env*` outside `_read_dotenv_in_memory`, never mutate `os.environ` from `.env`, and never print, log, or include `.env*` contents, raw keys, or malformed `.env` lines in warnings, errors, or test assertions.
- **Mandatory Redaction & Session Anonymization**: All OTLP span attributes and `stderr` warnings pass through `mask_dict` / `mask_text`; session identifiers are SHA-256 truncated hashes; `redact_payloads = true` suppresses prompt text and tool input/output values and forces Gemini `logPrompts = false`.
- **Defense-in-Depth**: `.env*`, `*.pem`, `*.key`, and `**/secrets/**` are blocked by `security.blocked_paths` (deny rules + `--staged` hard-block) and verified in `<repo_root>/.gitignore` during `saarthi verify`.

## Verification Matrix

| Requirement / AC | Verification Test(s) |
| --- | --- |
| Req 1: `LangSmithObservabilityConfig` has only `enabled` & `redact_payloads`; rejects `project`, `endpoint`, `api_key_env`, secret keys/patterns | `tests/test_config.py::test_default_config_roundtrip`, `tests/test_config.py::test_langsmith_config_rejects_removed_and_secret_fields` |
| Req 2: Precedence `os.environ` > `<repo>/.env` > defaults; whitespace-only treated as unset; `os.environ` not mutated | `tests/test_telemetry.py::test_resolve_langsmith_settings_precedence_and_no_env_mutation` |
| Req 2: Malformed `.env`, invalid UTF-8, broken symlink, and missing key warn safely without echoing secrets or failing exit code | `tests/test_telemetry.py::test_dotenv_malformed_and_broken_symlink_warn_safely`, `tests/test_telemetry.py::test_sync_and_verify_warn_non_blocking_when_key_missing` |
| Req 3: `saarthi trace` exits `0` when disabled, TTY/empty/oversized/malformed stdin, HTTP error, or invalid endpoint; emits `{}` for Gemini | `tests/test_telemetry.py::test_cli_trace_disabled_exits_zero_without_network`, `tests/test_telemetry.py::test_cli_trace_resilience_and_gemini_json_stdout` |
| Req 3: `saarthi trace` emits redacted `saarthi.agent.<event>` span with hashed session ID & `redact_payloads` enforcement; `saarthi.verify` uses `.env` | `tests/test_telemetry.py::test_cli_trace_emits_redacted_agent_span_from_dotenv`, `tests/test_telemetry.py::test_langsmith_mode_exports_redacted_otlp_payload` |
| Req 3: `claude`, `gemini`, `agy` adapter settings render OTEL/hooks when enabled and omit them when disabled (no secret headers) | `tests/test_adapters.py::test_sync_renders_stop_hook_guard_in_claude_and_gemini_only`, `tests/test_adapters.py::test_sync_renders_langsmith_otel_and_trace_hooks_when_enabled` |
| Req 4: `saarthi verify` `[privacy-gate]` fails on missing/incomplete/broken `.gitignore` and passes with valid `.gitignore` (staged & working tree) | `tests/test_guards.py::test_privacy_gate_enforces_gitignore_coverage`, `tests/test_hooks.py::test_cli_verify_staged_ignores_unstaged_blocks_staged_and_logs_mode`, `tests/test_evals.py::test_worktree_eval_runner_grades_pass_and_fail_and_cleans_up` |
| Edge Case: `verify --stop-hook` with `stop_hook_active: true` skips without `.env` warnings | `tests/test_telemetry.py::test_verify_stop_hook_active_skips_without_dotenv_warning` |
| Req 5: `README.md` & repo `.gitignore` updated; `ruff`, `mypy`, `pytest`, `saarthi verify` clean | Full suite (`uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, `uv run saarthi verify`) |
