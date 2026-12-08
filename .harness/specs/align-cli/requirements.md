---
status: completed
---
# Requirements: Align CLI interface to the help menu

## 1. Overview & Guiding Principle
Align the `saarthi` CLI interface (`src/saarthi/cli.py` and its help output, subcommand groups, options, error reporting, and exit codes) with the actual implemented commands and underlying module behaviors.

- **Direction of alignment**: Update the CLI interface (help text, subcommand group behavior, option definitions, output messages, and error handling) to accurately match what the commands do, rather than changing command capabilities to match stale/overstated interface text.
- **Backwards compatibility**: Not required; clean, consistent CLI contracts take precedence over preserving legacy quirks.
- **Scope boundary**: Improve only the existing CLI interface and error-handling behavior. No new PII/security boundary rules are introduced beyond preserving existing `mask_text()` / `PIIMaskingFilter` behavior on current outputs.

## 2. Actors
- **Developer (Terminal User)**: Invokes `saarthi` interactively (`--help`, `init`, `sync`, `spec`, `skill`, `hook`, `verify`, `stats`, `eval`, `version`) and expects accurate help menus, truthful status messages, and clean non-traceback error messages.
- **Git Hook / CI Runner**: Invokes `saarthi verify` / `saarthi verify --staged` and `saarthi eval` non-interactively and relies on deterministic exit codes (`0` pass, `1` operational/config/environment error, `2` verification gate or eval failure).
- **AI Coding Agent**: Invokes `saarthi` commands via configured adapter hooks (`.claude/settings.json`, `.gemini/settings.json`, `.agents/settings.json`) and reads `--help` output to discover valid commands and options.

## 3. Functional Requirements

### FR-1: Help Menu & Sub-App Consistency
1. All command groups (`app`, `spec_app`, `skill_app`, `hook_app`) must enable `no_args_is_help=True` so invoking `saarthi`, `saarthi spec`, `saarthi skill`, or `saarthi hook` without a subcommand renders that group's help menu cleanly instead of failing with `Missing command`.
2. Root `app` must provide `--version` / `-V` alongside (or consistent with) the `version` command, reporting the package version consistently with `pyproject.toml` / installed metadata.
3. All command and group help strings must accurately describe implemented behavior:
   - `skill` group help must reflect scaffolding custom skills (e.g., `"Scaffold custom skills."`) rather than claiming broader skill management that does not exist.
   - `sync` help/output must reflect the adapters actually rendered by `sync_workspace` (`claude`, `gemini`, `agy`), and clearly indicate or handle configured adapters that are not rendered (such as `codex`) without silently misleading the user.
   - `skill new` output message must reference the actual TOML structure in `.harness/harness.toml` (`enabled` list under `[skills]`, not `[skills.enabled]`).

### FR-2: Accurate Command State & Option Validation
1. **`sync` telemetry mode flags**: `--langsmith` and `--local` must be validated as mutually exclusive; passing both must fail cleanly with a non-traceback CLI error (exit code `1` or Typer usage error `2`) rather than silently ignoring `--local`.
2. **`spec approve <slug>`**: Must verify the spec bundle exists under `<specs_dir>/<slug>` (with at least `spec.md` or bundle files present) before claiming approval; if the slug does not exist, fail with a clear error message on `stderr` and exit code `1`.
3. **`spec new <slug>` & `skill new <name>`**:
   - Validate `slug` / `name` (non-empty, safe identifier without path separators or `..` traversal) and fail cleanly on invalid input.
   - Report accurately whether files were created or already existed, rather than unconditionally printing `"Created ..."`.

### FR-3: Non-Traceback Error Handling Across All Commands
Every CLI command (`version`, `init`, `sync`, `spec new`, `spec approve`, `skill new`, `hook install`, `hook uninstall`, `verify`, `stats`, `eval`) must catch expected operational, configuration, parsing, Git, and subprocess errors and emit a concise, human-readable error message to `stderr` without printing a Python traceback:
1. **Configuration & File Errors**: Missing `.harness/harness.toml` (for commands that require it: `sync`, `spec new`, `spec approve`, `stats`, `eval`), broken config symlinks, `tomllib.TOMLDecodeError`, `pydantic.ValidationError`, and `OSError` must be handled uniformly via a shared config-loading/error helper and exit with code `1`.
2. **`init` resilience**: If `.harness/harness.toml` already exists and is invalid (broken symlink, invalid TOML, or schema error), or if `sync_workspace` fails, `init` must fail with a clean `stderr` message and exit code `1` rather than a traceback.
3. **`verify` working-tree & telemetry resilience**:
   - `verify` without `--staged` must handle non-Git directories, missing `git` binary, and unborn `HEAD` cleanly (raising/converting to `GitRepoError` -> `stderr` message, exit code `1`) rather than letting `subprocess.CalledProcessError` or `FileNotFoundError` propagate.
   - Telemetry emission errors in `verify` (e.g., local metrics write `OSError` or LangSmith network/endpoint failure) must not produce an unhandled traceback.
4. **`stats` resilience**: Corrupted JSONL lines (`json.JSONDecodeError`), missing metrics schema fields (`ValueError`/`TypeError`), or unreadable metrics files (`OSError`) must fail cleanly with a `stderr` message and exit code `1`.
5. **`eval` resilience**: Missing evals file, invalid YAML (`yaml.YAMLError`), `ValidationError`, missing/invalid `.harness/harness.toml`, Git worktree errors (`CalledProcessError`), missing executables (`FileNotFoundError`), agent timeouts (`subprocess.TimeoutExpired`), and `OSError` must produce clean `stderr` messages without tracebacks.

### FR-4: Consistent Exit Code Contract
- `0`: Command succeeded (including `verify` when `.harness/harness.toml` is absent and `verify` skips verification, or `hook uninstall` when no hook is present).
- `1`: Operational, configuration, validation, filesystem, Git repository, or external command error.
- `2`: Verification gate failure (`verify`), benchmark failure (`eval` when `report.passed < report.total`), or Typer/Click CLI syntax/usage error.
  - Note: Missing `.harness/evals.yaml` / `--evals-file` in `eval` is an input/configuration error and must exit with code `1` (not `2`), reserving `2` for benchmark failures.

## 4. Non-Goals & Constraints
- Do not add new subcommands (such as `skill list`/`remove` or a new `codex` adapter implementation) unless explicitly scoped in a later spec.
- Preserve existing `saarthi.privacy.install_pii_masking()` and `mask_text()` sanitization on existing CLI error paths without adding new PII/security mechanisms.

## 5. Acceptance Criteria
1. Running `saarthi`, `saarthi spec`, `saarthi skill`, and `saarthi hook` with no arguments displays each group's help menu with exit code `0`.
2. `saarthi --version` / `saarthi -V` and `saarthi version` output the consistent version string and exit `0`.
3. Every command and option help string and status output in `src/saarthi/cli.py` accurately reflects the implemented behavior (including `skill` help text and `skill new` TOML instructions).
4. Passing conflicting flags (`saarthi sync --langsmith --local`), approving a missing spec (`saarthi spec approve missing`), passing invalid `slug`/`name`, or running any command against a missing/broken/malformed `.harness/harness.toml`, non-Git repo, malformed `metrics.jsonl`, or malformed `evals.yaml` produces a clean `stderr` error message with **no Python traceback** and the documented exit code.
5. `eval` returns exit code `1` for missing/invalid `evals.yaml` or config errors, and exit code `2` only when `report.passed < report.total`.
