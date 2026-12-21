---
status: completed
---
# Implementation Plan: Stop Hook Guard

## Execution Rules
- Follow strict **Red -> Green -> Refactor** TDD in the milestone order below.
- Each code milestone modifies **at most 2 files**, strictly within `## Target Files` in `.harness/specs/stop-hook-guard/spec.md`.
- Do not modify `src/saarthi/adapters/agy.py` or `.agents/settings.json`.
- Run the full verification suite at the end of every milestone's **Refactor** phase:
  - `uv run pytest -q`
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run mypy src`

---

## Milestone 1: `--stop-hook` CLI Option, Default No-Op, & TTY Bypass
- **Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`
- **Verification Matrix Coverage**: `FR-1, AC-1`, `FR-2, AC-2`

### Red
1. In `tests/test_cli.py`, add:
   - `test_cli_verify_without_stop_hook_does_not_read_stdin`: monkeypatches `sys.stdin` with a sentinel stream whose `read` and `isatty` raise `AssertionError`, mocks `run_all_guards` / `emit_verification_telemetry`, invokes `saarthi verify --repo <tmp_path>`, and asserts `run_all_guards` runs and exit code is `0`.
   - `test_cli_verify_stop_hook_tty_runs_verification`: monkeypatches `sys.stdin` with a stream where `isatty()` returns `True` and `read()` raises `AssertionError`, invokes `saarthi verify --stop-hook --repo <tmp_path>`, and asserts `run_all_guards` runs without reading `stdin` and returns `0`.
2. Run `uv run pytest tests/test_cli.py -k "without_stop_hook or stop_hook_tty"` and confirm failure (unknown `--stop-hook` option).

### Green
1. In `src/saarthi/cli.py`:
   - Define `_MAX_STOP_HOOK_STDIN_BYTES = 65_536`.
   - Add `stop_hook: Annotated[bool, typer.Option("--stop-hook", help="Read host stop-hook JSON from stdin and skip verification when stop_hook_active is true")] = False` to `verify`.
   - Add `_should_skip_stop_hook(stream: TextIO | None = None) -> bool` that inspects `target = stream if stream is not None else sys.stdin` and returns `False` immediately when `hasattr(target, "isatty") and target.isatty()`.
   - Call `_should_skip_stop_hook()` in `verify` only when `stop_hook` is `True`.
2. Run `uv run pytest tests/test_cli.py -k "without_stop_hook or stop_hook_tty"` and confirm pass.

### Refactor
1. Ensure imports (`sys`, `TextIO`) and type annotations in `src/saarthi/cli.py` are clean and minimal.
2. Run `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src`.

---

## Milestone 2: Bounded `stdin` Read, `stop_hook_active` Short-Circuit, & Pass-Through (`--staged` / `--repo`)
- **Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`
- **Verification Matrix Coverage**: `FR-3, AC-3`, `FR-1, FR-3, AC-4`, `FR-3, Security`

### Red
1. In `tests/test_cli.py`, add:
   - `test_cli_verify_stop_hook_active_true_skips_guards_and_telemetry`: pipes JSON with `{"stop_hook_active": true, "session_id": "s1", "transcript_path": "/tmp/user@example.com/t.jsonl", "last_assistant_message": "token=sk-secret1234567890abcdef"}`, mocks `run_all_guards` and `emit_verification_telemetry` to fail if called, invokes `saarthi verify --stop-hook --repo <tmp_path>`, and asserts exit code `0`, `stdout` contains `"Stop hook already active; skipping verification."`, `stderr` is empty, and no PII or extra fields appear in output.
   - `test_cli_verify_stop_hook_false_or_absent_runs_guards_and_staged`: tests both `{"stop_hook_active": false}` and `{}` with `--staged` and `--repo`, asserting `run_all_guards(resolved_repo, cfg, staged=True)` and `emit_verification_telemetry` are called, returning `0` on pass and `2` on gate failure.
   - `test_cli_verify_stop_hook_exact_limit_succeeds`: tests an exact `65,536`-byte valid JSON payload (`{"stop_hook_active": true, ...}`) across both a text `StringIO` stream (`CliRunner(..., input=...)`) and a binary-buffered `.buffer` stream, asserting exit code `0`.
2. Run `uv run pytest tests/test_cli.py -k stop_hook` and confirm failure.

### Green
1. In `src/saarthi/cli.py`:
   - Implement `_read_bounded_stdin(stream: TextIO, max_bytes: int = _MAX_STOP_HOOK_STDIN_BYTES) -> str` reading at most `max_bytes + 1` bytes via `stream.buffer` when present (non-`None`), or at most `max_bytes + 1` characters via `stream.read(max_bytes + 1)` as text fallback.
   - Update `_should_skip_stop_hook` to parse the JSON object and return `payload.get("stop_hook_active", False)` when `stop_hook_active` is absent or a `bool`.
   - In `verify`, when `stop_hook` is `True` and `_should_skip_stop_hook()` returns `True` (before `.harness/harness.toml` lookup, `run_all_guards`, or `emit_verification_telemetry`), echo `"Stop hook already active; skipping verification."` to `stdout` and `raise typer.Exit(code=0)`.
2. Run `uv run pytest tests/test_cli.py -k stop_hook` and confirm pass.

### Refactor
1. Confirm the decoded payload string and parsed `dict` are never stored beyond extracting `stop_hook_active` and never logged or echoed.
2. Run `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src`.

---

## Milestone 3: Non-Blocking Validation Failures (`exit 1`) & Zero-PII Error Handling
- **Files (2)**: `tests/test_cli.py`, `src/saarthi/cli.py`
- **Verification Matrix Coverage**: `FR-4, AC-5, Security`

### Red
1. In `tests/test_cli.py`, add:
   - `test_cli_verify_stop_hook_invalid_inputs_exit_1_without_pii`: exercises all invalid `stdin` cases (with `run_all_guards` and `emit_verification_telemetry` asserted uncalled, and with no `.harness/harness.toml` required):
     - Empty (`""`) and whitespace-only (`"  \n\t"`)
     - Oversized (`65_537` bytes) via binary `.buffer`, via `StringIO`, and via multi-byte UTF-8 whose `len(text) <= 65_536` but `len(text.encode("utf-8")) > 65_536`
     - Invalid UTF-8 bytes (`b"\xff\xfe\xfd"`) on `.buffer`
     - `OSError` / `ValueError` raised while reading `stdin`
     - Malformed JSON containing fake PII/secrets (e.g., `'{"email":"alice@example.com","token":"test-token"'`)
     - Non-object JSON roots (`[]`, `"str"`, `123`, `true`, `null`)
     - Non-boolean `stop_hook_active` values (`"true"`, `"false"`, `1`, `0`, `null`, `[]`, `{}`)
   - Assert every case exits with code `1` (never `2`), prints a static error message to `stderr` (and nothing to `stdout`), and leaks zero raw `stdin` content or PII/secrets (`alice@example.com`, `sk-secret`).
2. Run `uv run pytest tests/test_cli.py -k invalid_inputs` and confirm failure.

### Green
1. In `src/saarthi/cli.py`, enforce all `_fail(..., code=1)` guards in `_read_bounded_stdin` and `_should_skip_stop_hook`:
   - `OSError` / `ValueError` on stream read -> `_fail("Invalid stop-hook input: failed to read stdin.", code=1)`
   - `len(raw) > max_bytes`, `len(text) > max_bytes`, or `len(text.encode("utf-8")) > max_bytes` -> `_fail("Invalid stop-hook input: stdin payload exceeds 64 KiB limit.", code=1)`
   - `UnicodeDecodeError` -> `_fail("Invalid stop-hook input: payload is not valid UTF-8.", code=1)`
   - `not text.strip()` -> `_fail("Invalid stop-hook input: stdin payload is empty.", code=1)`
   - `json.JSONDecodeError` -> `_fail("Invalid stop-hook input: malformed JSON payload.", code=1)`
   - `not isinstance(payload, dict)` -> `_fail("Invalid stop-hook input: JSON root must be an object.", code=1)`
   - `"stop_hook_active" in payload` with `type(active) is not bool` -> `_fail("Invalid stop-hook input: 'stop_hook_active' must be a boolean.", code=1)`
2. Run `uv run pytest tests/test_cli.py -k invalid_inputs` and confirm pass.

### Refactor
1. Verify `_read_bounded_stdin` and `_should_skip_stop_hook` use concise early returns and strictly static error messages (no interpolated `exc` or payload content).
2. Run `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src`.

---

## Milestone 4: Claude Adapter `--stop-hook` (`Stop` & `SubagentStop`)
- **Files (2)**: `tests/test_adapters.py`, `src/saarthi/adapters/claude.py`
- **Verification Matrix Coverage**: `FR-5, AC-6` (Claude + untouched `agy` check)

### Red
1. In `tests/test_adapters.py`, add `test_sync_renders_stop_hook_guard_in_claude_and_gemini_only` initially asserting:
   - `.claude/settings.json` contains `hooks.Stop == [{"hooks": [{"type": "command", "command": "saarthi verify --stop-hook"}]}]` and `hooks.SubagentStop == [{"hooks": [{"type": "command", "command": "saarthi verify --stop-hook"}]}]`.
   - `.agents/settings.json` still has `hooks.AfterAgent[0].hooks[0].command == "saarthi verify"`.
2. Run `uv run pytest tests/test_adapters.py -k stop_hook_guard` and confirm failure.

### Green
1. In `src/saarthi/adapters/claude.py` (`render_claude_adapter`), update `hooks.Stop` command to `"saarthi verify --stop-hook"` and add `hooks.SubagentStop` with the identical hook entry structure.
2. Run `uv run pytest tests/test_adapters.py -k stop_hook_guard` and confirm pass.

### Refactor
1. Share a single local `stop_hook_entry` list/dict definition inside `render_claude_adapter` for `Stop` and `SubagentStop` so the hook structure is not duplicated.
2. Run `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src`.

---

## Milestone 5: Gemini Adapter `--stop-hook` (`AfterAgent`)
- **Files (2)**: `tests/test_adapters.py`, `src/saarthi/adapters/gemini.py`
- **Verification Matrix Coverage**: `FR-5, AC-6` (completes Claude, Gemini, and untouched `agy` assertions)

### Red
1. In `tests/test_adapters.py`, extend `test_sync_renders_stop_hook_guard_in_claude_and_gemini_only` to also assert:
   - `.gemini/settings.json` contains `hooks.AfterAgent == [{"matcher": "*", "hooks": [{"name": "saarthi-verify", "type": "command", "command": "saarthi verify --stop-hook"}]}]`.
2. Run `uv run pytest tests/test_adapters.py -k stop_hook_guard` and confirm failure.

### Green
1. In `src/saarthi/adapters/gemini.py` (`render_gemini_adapter`), update `hooks.AfterAgent[0]["hooks"][0]["command"]` from `"saarthi verify"` to `"saarthi verify --stop-hook"`.
2. Run `uv run pytest tests/test_adapters.py -k stop_hook_guard` and confirm pass.

### Refactor
1. Run `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src`.

---

## Milestone 6: Repository Sync & Final Verification
- **Regenerated Files**: `.claude/settings.json`, `.gemini/settings.json`, `.harness/.lock.json` (all within `spec.md` `## Target Files`; `.agents/settings.json` untouched)
- **Verification**:
  1. Run `uv run saarthi sync` at the repository root.
  2. Inspect `git status` and `git diff` to verify `.claude/settings.json` (`Stop` & `SubagentStop`) and `.gemini/settings.json` (`AfterAgent`) emit `"saarthi verify --stop-hook"`, `.agents/settings.json` is unchanged (`"saarthi verify"`), and all changes remain strictly inside `spec.md` `## Target Files`.
  3. Run `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, and `uv run saarthi verify`.
