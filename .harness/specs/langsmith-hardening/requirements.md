---
status: completed
---
# Requirements: LangSmith Observability Hardening

## Problem & Actors

### Problem
`saarthi` currently stores non-secret LangSmith routing metadata (`project`, `endpoint`, `api_key_env`) in `.harness/harness.toml`, reads `LANGSMITH_API_KEY` only from `os.environ`, and only emits a single `saarthi.verify` span at the end of a run. It does not:
1. Check `.env` or warn when LangSmith is enabled without credentials;
2. Send real-time telemetry events to LangSmith as AI agents run (relying solely on native Claude/Gemini OTEL settings fails out-of-the-box with `.env` because secret auth headers cannot be written to adapter settings and host CLIs do not automatically load `.env` for OTEL headers);
3. Enforce `.gitignore` coverage for `.env` and secret files during `saarthi verify`; or
4. Document `.env` and LangSmith configuration in `README.md`.

### Actors
- **Developer / Operator**: Stores secrets in `.env` (or shell environment), toggles LangSmith observability in `.harness/harness.toml` (or via `saarthi sync --langsmith` / `--local`), runs `saarthi sync` and `saarthi verify`, and monitors live agent execution and verification traces in LangSmith.
- **AI Coding Agents (`claude`, `gemini`, `agy`)**:
  - Emit real-time lifecycle events (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `BeforeAgent`, `BeforeTool`, `AfterTool`, `Stop`/`SubagentStop`/`AfterAgent`) via `saarthi trace` hook commands as the agent runs.
  - **Claude Code (`claude`)** & **Gemini CLI (`gemini`)** also receive non-secret native OTEL configuration in their adapter settings when shell OTEL headers are exported.
  - **Antigravity (`agy`)** has no native OTEL schema in `.agents/settings.json` and relies on lifecycle hooks (`saarthi trace` + `AfterAgent` `saarthi verify`).
- **LangSmith OTLP Endpoint**: Receives redacted OpenTelemetry spans from real-time agent lifecycle hooks (`saarthi.agent.<event>`) and verification (`saarthi.verify`) at `https://api.smith.langchain.com/otel` by default (or `LANGSMITH_ENDPOINT`).

## Functional Requirements

### 1. Minimal `.harness/harness.toml` Schema & Secret-Free Config
- `[observability.langsmith]` in `.harness/harness.toml` MUST contain only non-secret toggle and redaction settings:
  - `enabled` (`bool`, default `false`)
  - `redact_payloads` (`bool`, default `true`)
- Remove `project`, `endpoint`, and `api_key_env` from `LangSmithObservabilityConfig` and `.harness/harness.toml` (backwards compatibility with older `harness.toml` LangSmith fields is not required).
- `.harness/harness.toml` MUST NOT contain any sensitive info (API keys, auth headers, tokens, or `api_key_env` / secret fields); config loading/validation MUST reject or flag sensitive keys or secret patterns if present.
- `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` (default `"agent-harness"`), and `LANGSMITH_ENDPOINT` (default `"https://api.smith.langchain.com/otel"`) MUST be resolved from environment variables or `.env`, never from `harness.toml`.

### 2. `.env` Resolution & Missing-Credential Warning
- When LangSmith observability is enabled (`observability.langsmith.enabled == true` or `observability.mode in {"langsmith", "dual"}`), `saarthi` MUST resolve credentials using this precedence:
  1. Check `LANGSMITH_API_KEY` in `os.environ` (non-empty after stripping whitespace).
  2. If missing or empty in `os.environ`, inspect `<repo_root>/.env` in memory (without mutating global `os.environ` or exposing values) for `LANGSMITH_API_KEY` (and optional `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT`).
  3. If neither `os.environ` nor `<repo_root>/.env` provides `LANGSMITH_API_KEY` (including when `.env` does not exist), emit a concise, PII-safe warning to `stderr` stating that LangSmith telemetry is enabled but `.env` / `LANGSMITH_API_KEY` is missing so telemetry will not work.
- Missing `.env` / `LANGSMITH_API_KEY` MUST be **non-blocking** (warn only; never fail `saarthi sync`, `saarthi verify`, or `saarthi trace` with a non-zero exit code due to missing telemetry credentials).
- `saarthi sync`, `saarthi verify`, and `saarthi trace` MUST apply this resolution and warning behavior when LangSmith is enabled.

### 3. Real-Time Agent Lifecycle Telemetry (`saarthi trace`) & Adapter Hooks
- Provide a fast, non-blocking CLI command `saarthi trace` for real-time agent lifecycle telemetry:
  1. Check `.harness/harness.toml`; if missing or LangSmith is disabled, exit `0` immediately without network calls.
  2. Read bounded hook event JSON from `stdin` (capped at 64 KiB, handling interactive TTY/empty/malformed input gracefully without blocking).
  3. Resolve `LANGSMITH_API_KEY` (env first, then `<repo_root>/.env` in memory), `LANGSMITH_PROJECT`, and `LANGSMITH_ENDPOINT`.
  4. Extract safe event metadata (event name, adapter/host, tool name, hashed/masked session ID, and redacted summary/args respecting `redact_payloads` and `mask_dict`/`mask_text`) and emit a LangSmith OTLP span (`saarthi.agent.<event>`) in real time with a short HTTP timeout.
  5. **Never block the agent**: ALWAYS exit `0` even on missing `.env`, missing `LANGSMITH_API_KEY`, malformed `stdin`, or network/HTTP errors (emitting at most a masked `stderr` warning).
  6. For Gemini CLI hooks (e.g., via `--host gemini` / `--json-stdout` or equivalent flag), emit valid `{}` JSON on `stdout` as required by Gemini CLI hooks alongside exit code `0`.
- **Adapter Rendering (`saarthi sync`)**:
  - **When LangSmith is enabled**:
    - **Claude Code (`.claude/settings.json`)**: Render non-secret OTEL `"env"` keys (`CLAUDE_CODE_ENABLE_TELEMETRY="1"`, `OTEL_METRICS_EXPORTER="otlp"`, `OTEL_LOGS_EXPORTER="otlp"`, `OTEL_TRACES_EXPORTER="otlp"`, `OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf"`, `OTEL_EXPORTER_OTLP_ENDPOINT`) AND real-time `saarthi trace` hooks on `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse` (plus `Stop`/`SubagentStop` keeping `saarthi verify --stop-hook` and `saarthi trace`). Never write `OTEL_EXPORTER_OTLP_HEADERS` or `LANGSMITH_API_KEY`.
    - **Gemini CLI (`.gemini/settings.json`)**: Render non-secret `"telemetry"` settings (`enabled`, `traces`, `target`, `otlpEndpoint`, `otlpProtocol`, `logPrompts: false` when `redact_payloads` is `true`) AND real-time `saarthi trace` hooks on `BeforeAgent`, `BeforeTool`, `AfterTool`, and `AfterAgent` (alongside existing `saarthi verify --stop-hook`). Never write `otlpHeaders` or API keys.
    - **Antigravity (`agy`, `.agents/settings.json`)**: Do not emit unsupported native OTEL keys (no native OTEL schema); render real-time `saarthi trace` hooks on supported agent/tool lifecycle events alongside existing `AfterAgent` -> `saarthi verify`.
  - **When LangSmith is disabled**:
    - `saarthi sync` MUST NOT render `saarthi trace` hooks or OTEL `"env"` / `"telemetry"` entries into `.claude/settings.json`, `.gemini/settings.json`, or `.agents/settings.json`, keeping only the existing `Stop`/`SubagentStop`/`AfterAgent` verification hooks intact.
- **`saarthi verify` Span & Non-Agent Commands**:
  - Keep existing `saarthi verify` LangSmith OTLP span (`saarthi.verify`) working with `.env` / env-var resolution.
  - Do NOT add LangSmith spans to `init`, `sync`, `spec`, `hook`, or `eval`.

### 4. `.gitignore` Enforcement During `saarthi verify`
- During `saarthi verify` (privacy/security gate), verify that `<repo_root>/.gitignore` exists and ignores `.env` / `.env*` and secret file patterns (e.g., `*.pem`, `*.key`, `**/secrets/**` or equivalent `.gitignore` patterns).
- If `.gitignore` is missing or lacks `.env`/secret coverage, fail `[privacy-gate]` with an actionable, PII-safe error message (never reading or printing `.env*` contents).
- Update this repository's `.gitignore` to ignore `.env*` and secret patterns (`*.pem`, `*.key`, `**/secrets/**` or equivalent).

### 5. Documentation (`README.md`)
- Update `README.md` with:
  - `.env` setup instructions and LangSmith environment variables (`LANGSMITH_API_KEY`, optional `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT`, plus optional `OTEL_EXPORTER_OTLP_HEADERS` / `GEMINI_TELEMETRY_OTLP_HEADERS` for native host OTEL).
  - Updated `.harness/harness.toml` `[observability.langsmith]` schema (`enabled`, `redact_payloads` only; zero secrets).
  - Real-time agent lifecycle tracing (`saarthi trace`) and adapter behavior across `claude`, `gemini`, and `agy` (noting `agy` uses lifecycle hooks without a native OTEL schema).

## Edge Cases & Failure Modes
- **Env vs `.env` precedence**: `os.environ["LANGSMITH_API_KEY"]` takes precedence over `.env`; whitespace-only values are treated as unset.
- **Malformed or unreadable `.env`**: Comments (`#`), blank lines, `export KEY=VAL`, and quoted values are parsed safely in memory; malformed lines, invalid UTF-8, or broken symlinks warn cleanly without echoing raw line contents or secrets.
- **`saarthi trace` resilience**: Interactive TTY `stdin`, empty `stdin`, >64 KiB `stdin`, invalid JSON, network timeouts, HTTP 4xx/5xx responses, or invalid `LANGSMITH_ENDPOINT` schemes MUST NOT block the host agent or return non-zero exit codes (always exit `0`, emitting valid `{}` on `stdout` for Gemini hooks when configured).
- **Hook latency**: `saarthi trace` uses a short outbound HTTP timeout (e.g., `<= 2s`–`5s`) so LangSmith outages do not stall interactive agent tool calls.
- **`saarthi verify --stop-hook`**: When `stop_hook_active` is `true`, verification and telemetry remain skipped (`exit 0`) without triggering `.env` warnings.
- **`.gitignore` check edge cases**: Broken symlink or non-file `.gitignore` fails `[privacy-gate]`; equivalent `.gitignore` patterns (e.g., `.env*` vs `.env` + `.env.*`) are accepted.

## Security / PII Rules
- **Zero Secret Persistence**: Never write `LANGSMITH_API_KEY`, `OTEL_EXPORTER_OTLP_HEADERS`, `GEMINI_TELEMETRY_OTLP_HEADERS`, or any credential into `.harness/harness.toml`, `.claude/settings.json`, `.gemini/settings.json`, `.agents/settings.json`, `.harness/.lock.json`, or `.harness/metrics.jsonl`.
- **Zero `.env` Content Exposure**: Never read, log, print, or include `.env*` file contents or raw key values in CLI output, trace attributes, logs, or test assertions.
- **Mandatory Redaction & Prompt Safety**: All `saarthi.agent.*` and `saarthi.verify` spans and local JSONL metrics must mask PII and secret patterns via `mask_dict` / `mask_text` and hash/redact session identifiers. When `redact_payloads = true`, raw prompt bodies and unredacted tool arguments/outputs MUST NOT be exported (and Gemini CLI `logPrompts` MUST be `false`).
- **Defense-in-Depth**: `.env*` and secret patterns remain enforced in both `security.blocked_paths` (blocking `git add`/staging and agent file reads) and `.gitignore` (checked during `saarthi verify`).
