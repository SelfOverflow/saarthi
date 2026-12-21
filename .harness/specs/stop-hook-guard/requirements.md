---
status: completed
---
# Requirements: Stop Hook Guard

## 1. Problem & Goal
When AI coding CLIs run `saarthi verify` from turn-completion lifecycle hooks (Claude Code `Stop` / `SubagentStop` and Gemini CLI `AfterAgent`), a failing gate exits with code `2`, which signals the host CLI to block completion and feed `stderr` back to the agent. If the agent triggers another stop/turn while already inside an active hook continuation (`stop_hook_active: true`), running `saarthi verify` unconditionally can trap the agent in an infinite loop.

This feature adds a `--stop-hook` mode to `saarthi verify` that reads the hook JSON payload from `stdin`, safely short-circuits with exit code `0` when `stop_hook_active` is `true`, fails fast with non-blocking exit code `1` on malformed/oversized/invalid hook payloads, and updates the Claude and Gemini adapters to invoke `saarthi verify --stop-hook`.

## 2. Actors & Scope

### In-Scope Actors
- **Claude Code (`claude` adapter — `src/saarthi/adapters/claude.py`, `.claude/settings.json`)**:
  - Invokes `saarthi verify --stop-hook` on `hooks.Stop` and `hooks.SubagentStop`, piping a JSON payload to `stdin`.
- **Gemini CLI (`gemini` adapter — `src/saarthi/adapters/gemini.py`, `.gemini/settings.json`)**:
  - Invokes `saarthi verify --stop-hook` on `hooks.AfterAgent` (`matcher: "*"`), piping a JSON payload to `stdin`.
- **Interactive CLI / Developer**:
  - Runs `saarthi verify` without `--stop-hook` (existing behavior unchanged), or runs `saarthi verify --stop-hook` from an interactive TTY or alongside `--staged` / `--repo`.

### Explicit Scope Clarification (`agy` Adapter)
- **Antigravity (`agy` adapter — `src/saarthi/adapters/agy.py`, `.agents/settings.json`)**:
  - `sync_antigravity_skills` renders the identical `hooks.AfterAgent` JSON structure (`matcher: "*"`, `name: "saarthi-verify"`, `type: "command"`, `command: "saarthi verify"`), and `tests/test_adapters.py` explicitly asserts `command == "saarthi verify"` for `.agents/settings.json`.
  - **Excluded** from `stop-hook-guard` scope unless explicitly added later; `agy.py` and `.agents/settings.json` remain unchanged by this feature.

## 3. Functional Requirements

### FR-1: `--stop-hook` Option on `saarthi verify`
- Add a boolean CLI option `--stop-hook` (default `False`) to `verify` in `src/saarthi/cli.py`.
- When `--stop-hook` is `False`, `saarthi verify` must NOT read `stdin` and must preserve all existing behavior.
- `--stop-hook` must compose cleanly with `--repo` and `--staged` (when verification executes, `--staged` applies as normal).

### FR-2: TTY `stdin` Behavior
- When `--stop-hook` is `True` and `sys.stdin` is an interactive TTY (`isatty()` returns `True`), `saarthi verify` must NOT block waiting for piped input and must proceed immediately with normal verification.

### FR-3: Piped `stdin` Parsing & Short-Circuit Bypass
- When `--stop-hook` is `True` and `sys.stdin` is not a TTY:
  - Read `stdin` with a strict bounded size limit (e.g., 64 KiB / 65,536 bytes max) and parse as JSON.
  - Check `"stop_hook_active"` in the parsed JSON object:
    - **If `stop_hook_active` is strictly boolean `True`** (`type(val) is bool and val is True`):
      - Do NOT run `run_all_guards`.
      - Do NOT emit verification telemetry (`emit_verification_telemetry` must be skipped since no guard run occurred).
      - Emit a brief, static status line to `stdout` (e.g., `"Stop hook already active; skipping verification."`).
      - Exit with code `0`.
    - **If `"stop_hook_active"` is absent or strictly boolean `False`**:
      - Proceed with normal `saarthi verify` execution (`.harness/harness.toml` check, `run_all_guards`, `emit_verification_telemetry`, and exit code `0` on pass or `2` on gate failure).

### FR-4: Failure Modes on Invalid Hook `stdin` (Non-Looping Exit Code `1`)
- When `--stop-hook` is `True` and `sys.stdin` is not a TTY, any invalid input must exit immediately with **exit code `1`** (operational/input error—non-blocking in Claude Code, unlike exit code `2` which triggers the stop-hook loop) and write a concise, static error reason to `stderr` via `_fail(..., code=1)`:
  1. **Empty or whitespace-only `stdin`**: fail with exit code `1` and an error reason stating the stop-hook payload was empty.
  2. **Oversized `stdin` payload** (exceeding the byte limit, detected by reading at most `limit + 1` bytes): stop reading and fail with exit code `1` stating the payload exceeded the size limit.
  3. **Invalid UTF-8 or malformed JSON**: fail with exit code `1` stating the stop-hook JSON could not be parsed.
  4. **Non-object JSON root** (e.g., `[]`, `"str"`, `123`, `true`, `null`): fail with exit code `1` stating the stop-hook payload must be a JSON object.
  5. **Non-boolean `stop_hook_active`** (key present with any value other than JSON `true` or `false`, such as `"true"`, `1`, `0`, `null`, `[]`, `{}`): fail with exit code `1` stating `stop_hook_active` must be a boolean.
- Validate `--stop-hook` `stdin` before running guards so malformed payloads never fall through into a blocking exit code `2`.

### FR-5: Adapter Updates (`claude` and `gemini`)
- **`src/saarthi/adapters/claude.py`**:
  - Update `hooks.Stop` command from `"saarthi verify"` to `"saarthi verify --stop-hook"`.
  - Add `hooks.SubagentStop` with the same hook entry structure invoking `"saarthi verify --stop-hook"`.
- **`src/saarthi/adapters/gemini.py`**:
  - Update `hooks.AfterAgent` command from `"saarthi verify"` to `"saarthi verify --stop-hook"`.
- Running `saarthi sync` in this repository updates `.claude/settings.json` and `.gemini/settings.json` accordingly.

## 4. Security, PII & Resource Boundaries
- **No Raw Payload Logging or Echoing**: Hook `stdin` payloads from Claude Code and Gemini CLI may contain session identifiers, local transcript paths, user prompts, or assistant responses (`last_assistant_message`) containing PII or secrets.
  - Inspect only the `stop_hook_active` boolean field in memory and discard the rest of the payload immediately.
  - **Never** log, echo, print, or include raw `stdin` content, other parsed JSON fields, or raw JSON parser error excerpts in `stdout`, `stderr`, raised exceptions, or telemetry (`metrics.jsonl` / LangSmith).
  - Error messages emitted on failure must be static strings (and routed through `_fail` / `mask_text`).
- **Bounded Memory / DoS Protection**: Enforce a hard read cap (e.g., 64 KiB) on `stdin` so an unexpectedly large stream cannot cause unbounded memory allocation.
- **No Telemetry Distortion**: Bypassed runs (`stop_hook_active: true`) must not write entries to `.harness/metrics.jsonl` or send spans to LangSmith.

## 5. Acceptance Criteria
1. `saarthi verify` (without `--stop-hook`) behaves identically to before and does not read `stdin`.
2. `saarthi verify --stop-hook` with TTY `stdin` runs normal verification without blocking.
3. `saarthi verify --stop-hook` with piped `{"stop_hook_active": true, ...}` skips `run_all_guards` and `emit_verification_telemetry`, prints a brief static status line to `stdout`, and exits `0`.
4. `saarthi verify --stop-hook` with piped `{"stop_hook_active": false}` or `{}` runs normal verification (respecting `--staged` and `--repo`).
5. `saarthi verify --stop-hook` with piped empty input, invalid JSON, oversized payload, non-object JSON, or non-boolean `stop_hook_active` (e.g., `"true"`, `1`) exits with code `1` (never `2`), prints a static error reason to `stderr`, and never echoes any raw `stdin` content or PII/secrets.
6. `render_claude_adapter` outputs `"saarthi verify --stop-hook"` under both `hooks.Stop` and `hooks.SubagentStop`; `render_gemini_adapter` outputs `"saarthi verify --stop-hook"` under `hooks.AfterAgent`; `sync_antigravity_skills` (`agy`) remains untouched.
