import http.client
import importlib.metadata
import json
import subprocess
import sys
import time
import tomllib
import urllib.error
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, NoReturn, TextIO

import typer
import yaml
from jinja2 import TemplateError
from pydantic import ValidationError

from saarthi.config import HarnessConfig, detect_language_profiles, load_config, save_config
from saarthi.evals.worktree_runner import EvalTask, TaskEvalResult, load_eval_suite, run_eval_suite
from saarthi.guards.git_utils import GitRepoError
from saarthi.guards.runner import run_all_guards
from saarthi.hooks import HookError, install_pre_commit_hook, uninstall_pre_commit_hook
from saarthi.privacy import install_pii_masking, mask_text
from saarthi.specs import SpecError, approve_spec, create_spec_bundle, validate_safe_name
from saarthi.sync import SyncResult, sync_workspace
from saarthi.telemetry.langsmith_sink import (
    MISSING_LANGSMITH_KEY_WARNING,
    LangSmithSettings,
    export_agent_trace_span,
    is_langsmith_enabled,
    resolve_langsmith_settings,
)
from saarthi.telemetry.router import emit_verification_telemetry, summarize_metrics

install_pii_masking()

app = typer.Typer(
    name="saarthi",
    help="Tool-agnostic AI coding governance, zero-PII enforcement, and 0-to-1 delivery harness.",
)
spec_app = typer.Typer(help="Manage 0-to-1 requirements, specs, and plans.")
skill_app = typer.Typer(help="Scaffold custom skills.")
hook_app = typer.Typer(help="Manage Git pre-commit hooks.")
app.add_typer(spec_app, name="spec")
app.add_typer(skill_app, name="skill")
app.add_typer(hook_app, name="hook")

RepoOption = Annotated[Path, typer.Option("--repo", help="Target repository path")]


def _get_version() -> str:
    try:
        return importlib.metadata.version("saarthi")
    except importlib.metadata.PackageNotFoundError:
        return "0.1.0"


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"saarthi {_get_version()}")
        raise typer.Exit(code=0)


def _group_help_callback(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())
        raise typer.Exit(code=0)


for _sub in (spec_app, skill_app, hook_app):
    _sub.callback(invoke_without_command=True)(_group_help_callback)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version_flag: Annotated[
        bool,
        typer.Option("--version", "-V", callback=_version_callback, is_eager=True, help="Show version and exit."),
    ] = False,
) -> None:
    """Root CLI callback for global options and default help."""
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())
        raise typer.Exit(code=0)


@app.command()
def version() -> None:
    """Print the installed saarthi version."""
    typer.echo(f"saarthi {_get_version()}")


def _fail(message: str, code: int = 1) -> NoReturn:
    typer.echo(mask_text(message), err=True)
    raise typer.Exit(code=code)


def _resolve_repo(repo: Path) -> Path:
    try:
        return repo.resolve()
    except OSError as exc:
        _fail(f"Invalid repository path '{repo}': {exc}")


def _check_file_path(path: Path, label: str, *, require_exists: bool = False) -> None:
    if path.is_symlink() and not path.exists():
        _fail(f"Invalid {label} symlink at {path}")
    if path.exists() and not path.is_file():
        _fail(f"{label.capitalize()} path is not a file: {path}")
    if require_exists and not path.is_file():
        _fail(f"Missing {label} at {path}")


def _load_cli_config(config_path: Path) -> HarnessConfig:
    _check_file_path(config_path, "configuration")
    if not config_path.exists():
        _fail(f"Missing configuration at {config_path}. Run `saarthi init` first.")
    try:
        return load_config(config_path)
    except (tomllib.TOMLDecodeError, ValidationError, OSError, UnicodeDecodeError) as exc:
        _fail(f"Invalid configuration at {config_path}: {exc}")


def _echo_sync_summary(prefix: str, result: SyncResult) -> None:
    rendered = ", ".join(result.rendered) or "none"
    typer.echo(f"{prefix} (rendered adapters: {rendered}).")
    if result.skipped:
        typer.echo(f"Skipped unsupported adapters (not rendered): {', '.join(result.skipped)}.")


def _resolve_and_warn_langsmith(root: Path, cfg: HarnessConfig) -> LangSmithSettings | None:
    if not is_langsmith_enabled(cfg):
        return None
    settings = resolve_langsmith_settings(root)
    for warning in settings.warnings:
        typer.echo(mask_text(warning), err=True)
    if settings.source == "missing":
        typer.echo(mask_text(MISSING_LANGSMITH_KEY_WARNING), err=True)
    return settings


@app.command()
def init(repo: RepoOption = Path(".")) -> None:
    """Initialize `.harness/` control plane and render CLI adapters (claude, gemini, agy)."""
    root = _resolve_repo(repo)
    config_path = root / ".harness" / "harness.toml"
    _check_file_path(config_path, "configuration")
    try:
        if config_path.exists():
            _load_cli_config(config_path)
        else:
            save_config(HarnessConfig(commands=detect_language_profiles(root)), config_path)
        instructions_path = root / ".harness" / "instructions.md"
        if not instructions_path.exists():
            instructions_path.parent.mkdir(parents=True, exist_ok=True)
            instructions_path.write_text(
                "# Repository Instructions\n\nAdd repo-specific conventions here.\n", encoding="utf-8"
            )
        result = sync_workspace(root)
    except (TemplateError, OSError, UnicodeDecodeError) as exc:
        _fail(f"Initialization failed: {exc}")
    _echo_sync_summary(f"Initialized saarthi control plane in {root / '.harness'}", result)


@app.command()
def sync(
    repo: RepoOption = Path("."),
    langsmith: Annotated[bool, typer.Option("--langsmith", help="Enable redacted LangSmith OTLP export")] = False,
    local: Annotated[bool, typer.Option("--local", help="Switch telemetry back to local-only mode")] = False,
) -> None:
    """Re-render supported CLI adapters (claude, gemini, agy) from `.harness/harness.toml`."""
    if langsmith and local:
        _fail("Cannot pass both --langsmith and --local.", code=2)
    root = _resolve_repo(repo)
    config_path = root / ".harness" / "harness.toml"
    cfg = _load_cli_config(config_path)
    try:
        if langsmith or local:
            cfg.observability.mode = "dual" if langsmith else "local"
            cfg.observability.langsmith.enabled = langsmith
            save_config(cfg, config_path)
        result = sync_workspace(root)
    except (TemplateError, OSError) as exc:
        _fail(f"Sync failed: {exc}")
    _echo_sync_summary("Synchronized CLI adapters and lockfile", result)
    _resolve_and_warn_langsmith(root, cfg)


@spec_app.command("new")
def spec_new(
    slug: Annotated[str, typer.Argument(help="Kebab-case feature slug")],
    title: Annotated[str, typer.Option("--title", "-t", help="Human-readable feature title")],
    repo: RepoOption = Path("."),
) -> None:
    """Scaffold a new draft requirements/spec/plan bundle."""
    root = _resolve_repo(repo)
    cfg = _load_cli_config(root / ".harness" / "harness.toml")
    try:
        bundle = create_spec_bundle(root / cfg.workflow.specs_dir, slug=slug, title=title)
    except (SpecError, OSError) as exc:
        _fail(str(exc))
    bundle_dir = bundle.spec.parent
    if not bundle.created_files:
        typer.echo(f"Spec bundle files already exist at {bundle_dir}")
    elif bundle.existing_files:
        typer.echo(
            f"Updated spec bundle at {bundle_dir} "
            f"(created: {', '.join(bundle.created_files)}; already existed: {', '.join(bundle.existing_files)})"
        )
    else:
        typer.echo(f"Created draft spec bundle at {bundle_dir}")


@spec_app.command("approve")
def spec_approve(
    slug: Annotated[str, typer.Argument(help="Feature slug to approve")],
    repo: RepoOption = Path("."),
) -> None:
    """Approve a draft spec bundle to unlock implementation."""
    root = _resolve_repo(repo)
    cfg = _load_cli_config(root / ".harness" / "harness.toml")
    try:
        approve_spec(
            root / cfg.workflow.specs_dir,
            slug=slug,
            repo_root=root,
            blocked_paths=cfg.security.blocked_paths,
            protected_paths=cfg.skills.minimal_diff.protected_paths,
        )
    except (SpecError, OSError) as exc:
        _fail(str(exc))
    typer.echo(f"Approved spec '{slug}'")


@skill_app.command("new")
def skill_new(
    name: Annotated[str, typer.Argument(help="Custom skill name (e.g. ponytail)")],
    repo: RepoOption = Path("."),
) -> None:
    """Scaffold a new repo-local custom skill under `.harness/skills/`."""
    root = _resolve_repo(repo)
    try:
        validate_safe_name(name, label="skill name")
        skills_root = root / ".harness" / "skills"
        skill_dir = skills_root / name
        if skill_dir.resolve().parent != skills_root.resolve():
            raise SpecError(f"Skill path escapes skills directory: {name}")
        template = skill_dir / "SKILL.md.j2"
        _check_file_path(template, "skill template")
        skill_dir.mkdir(parents=True, exist_ok=True)
        existed = template.exists()
        if not existed:
            template.write_text(
                f"---\nname: {name}\ndescription: Custom {name} skill.\n---\nAdd instructions for {name} here.\n",
                encoding="utf-8",
            )
    except (SpecError, OSError) as exc:
        _fail(str(exc))
    prefix = "Custom skill already exists" if existed else "Created custom skill"
    typer.echo(
        f"{prefix} at {template}. Add '{name}' to `enabled` under `[skills]` in "
        ".harness/harness.toml and run `saarthi sync`."
    )


@hook_app.command("install")
def hook_install(
    repo: RepoOption = Path("."),
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing non-Saarthi hook")] = False,
) -> None:
    """Install the Saarthi Git pre-commit hook (`saarthi verify --staged`)."""
    root = _resolve_repo(repo)
    try:
        hook_path = install_pre_commit_hook(root, force=force)
    except (HookError, GitRepoError, OSError) as exc:
        _fail(str(exc))
    typer.echo(f"Installed Saarthi pre-commit hook at {hook_path}")


@hook_app.command("uninstall")
def hook_uninstall(
    repo: RepoOption = Path("."),
    force: Annotated[
        bool, typer.Option("--force", help="Remove pre-commit hook even if not managed by Saarthi")
    ] = False,
) -> None:
    """Remove the Saarthi Git pre-commit hook."""
    root = _resolve_repo(repo)
    try:
        removed = uninstall_pre_commit_hook(root, force=force)
    except (HookError, GitRepoError, OSError) as exc:
        _fail(str(exc))
    if removed is None:
        typer.echo("No pre-commit hook installed.")
    else:
        typer.echo(f"Removed pre-commit hook at {removed}")


_MAX_STOP_HOOK_STDIN_BYTES = 65_536


class _HookInputError(ValueError):
    """Static, PII-safe hook stdin error message."""


def _read_chunks[T: (bytes, str)](read_fn: Callable[[int], T | None], max_bytes: int) -> list[T]:
    chunks: list[T] = []
    total = 0
    while True:
        piece = read_fn(max_bytes + 1 - total)
        if piece is None:
            raise _HookInputError("failed to read stdin.")
        if not piece:
            return chunks
        total += len(piece)
        if total > max_bytes:
            raise _HookInputError("stdin payload exceeds 64 KiB limit.")
        chunks.append(piece)


def _read_bounded_stdin(stream: TextIO, max_bytes: int = _MAX_STOP_HOOK_STDIN_BYTES) -> str:
    try:
        buffer = getattr(stream, "buffer", None)
        if buffer is not None:
            return b"".join(_read_chunks(buffer.read, max_bytes)).decode("utf-8")
        text = "".join(_read_chunks(stream.read, max_bytes))
        if len(text.encode("utf-8")) > max_bytes:
            raise _HookInputError("stdin payload exceeds 64 KiB limit.")
        return text
    except _HookInputError:
        raise
    except UnicodeDecodeError as exc:
        raise _HookInputError("payload is not valid UTF-8.") from exc
    except (OSError, ValueError, TypeError) as exc:
        raise _HookInputError("failed to read stdin.") from exc


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def _reject_json_constant(_value: str) -> NoReturn:
    raise ValueError("invalid JSON constant")


def _parse_hook_json(stream: TextIO | None = None) -> tuple[bool, dict[str, Any]]:
    target = stream if stream is not None else sys.stdin
    if target is None:
        raise _HookInputError("stdin is unavailable.")
    isatty = getattr(target, "isatty", None)
    if callable(isatty):
        try:
            if isatty():
                return True, {}
        except (OSError, ValueError) as exc:
            raise _HookInputError("failed to inspect stdin.") from exc
    elif isatty is not None:
        raise _HookInputError("failed to inspect stdin.")

    text = _read_bounded_stdin(target)
    if not text.strip():
        raise _HookInputError("stdin payload is empty.")
    try:
        payload = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_json_keys,
            parse_constant=_reject_json_constant,
        )
    except (json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise _HookInputError("malformed JSON payload.") from exc
    if not isinstance(payload, dict):
        raise _HookInputError("JSON root must be an object.")
    return False, payload


def _should_skip_stop_hook(stream: TextIO | None = None) -> bool:
    try:
        is_tty, payload = _parse_hook_json(stream)
    except _HookInputError as exc:
        _fail(f"Invalid stop-hook input: {exc}", code=1)
    if is_tty or "stop_hook_active" not in payload:
        return False
    active = payload["stop_hook_active"]
    if type(active) is not bool:
        _fail("Invalid stop-hook input: 'stop_hook_active' must be a boolean.", code=1)
    return active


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
    """Emit a real-time redacted agent lifecycle telemetry span to LangSmith (always exits 0)."""
    emit_json = json_stdout or (host is not None and host.strip().lower() == "gemini")
    try:
        try:
            root = repo.resolve()
        except OSError:
            return
        config_path = root / ".harness" / "harness.toml"
        if (config_path.is_symlink() and not config_path.exists()) or not config_path.is_file():
            return
        try:
            cfg = load_config(config_path)
        except tomllib.TOMLDecodeError, ValidationError, OSError, UnicodeDecodeError:
            return
        if not is_langsmith_enabled(cfg):
            return

        payload: dict[str, Any] = {}
        try:
            _is_tty, payload = _parse_hook_json()
        except _HookInputError as exc:
            typer.echo(mask_text(f"Warning: hook input ignored: {exc}"), err=True)

        settings = _resolve_and_warn_langsmith(root, cfg)
        if settings is None or not settings.api_key:
            return
        try:
            export_agent_trace_span(root, cfg, payload, host=host, event_name=event, timeout=2.0)
        except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException, TimeoutError) as exc:
            typer.echo(mask_text(f"Warning: agent trace emission failed: {exc}"), err=True)
    finally:
        if emit_json:
            typer.echo("{}")


@app.command()
def verify(
    repo: RepoOption = Path("."),
    staged: Annotated[bool, typer.Option("--staged", help="Verify staged Git index changes only")] = False,
    stop_hook: Annotated[
        bool,
        typer.Option(
            "--stop-hook",
            help=(
                "Read host stop-hook JSON from stdin; skip verification when stop_hook_active is true, "
                "and skip the spec gate while a draft spec bundle has uncommitted changes"
            ),
        ),
    ] = False,
) -> None:
    """Run deterministic spec, diff-budget, zero-PII, and language verification gates."""
    if stop_hook and _should_skip_stop_hook():
        typer.echo("Stop hook already active; skipping verification.")
        raise typer.Exit(code=0)
    root = _resolve_repo(repo)
    config_path = root / ".harness" / "harness.toml"
    _check_file_path(config_path, "configuration")
    if not config_path.exists():
        typer.echo("No .harness/harness.toml found; skipping verification.")
        raise typer.Exit(code=0)

    cfg = _load_cli_config(config_path)
    _resolve_and_warn_langsmith(root, cfg)
    start = time.perf_counter()
    try:
        verdict = run_all_guards(root, cfg, staged=staged, stop_hook=stop_hook)
    except (GitRepoError, OSError) as exc:
        _fail(str(exc))
    duration_ms = int((time.perf_counter() - start) * 1000)
    mode = "staged" if staged else "working_tree"
    try:
        emit_verification_telemetry(root, cfg, verdict, duration_ms=duration_ms, mode=mode)
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException, TimeoutError) as exc:
        typer.echo(mask_text(f"Warning: telemetry emission failed: {exc}"), err=True)

    if not verdict.passed:
        _fail(verdict.reason, code=2)
    prefix = "saarthi verify (staged)" if staged else "saarthi verify"
    typer.echo(f"{prefix} passed ({verdict.files_changed} files, {verdict.lines_changed} lines).")


@app.command()
def stats(repo: RepoOption = Path(".")) -> None:
    """Display local governance and verification metrics."""
    root = _resolve_repo(repo)
    cfg = _load_cli_config(root / ".harness" / "harness.toml")
    try:
        summary = summarize_metrics(root / cfg.observability.local.metrics_file)
    except (json.JSONDecodeError, ValueError, TypeError, OSError, UnicodeDecodeError) as exc:
        _fail(f"Failed to read metrics: {exc}")
    typer.echo(
        f"Total verify runs: {summary.total_runs} | "
        f"Pass rate: {summary.pass_rate}% | "
        f"Avg files: {summary.avg_files_changed} | "
        f"Avg lines: {summary.avg_lines_changed}"
    )


def _format_progress_bar(completed: int, total: int, width: int = 20) -> str:
    filled = int(width * completed / total) if total else width
    pct = int(100 * completed / total) if total else 100
    return f"[{'#' * filled}{'-' * (width - filled)}] {completed}/{total} ({pct}%)"


@app.command("eval")
def run_evals(
    repo: RepoOption = Path("."),
    evals_file: Annotated[
        Path | None,
        typer.Option("--evals-file", help="Path to evals.yaml (defaults to .harness/evals.yaml)"),
    ] = None,
    agent_cmd: Annotated[
        str | None,
        typer.Option("--agent-cmd", help="Override agent command template, e.g. 'gemini -p \"{prompt}\"'"),
    ] = None,
) -> None:
    """Run golden benchmark tasks in isolated git worktrees and grade with saarthi guards."""
    root = _resolve_repo(repo)
    _load_cli_config(root / ".harness" / "harness.toml")
    target_yaml = evals_file or (root / ".harness" / "evals.yaml")
    _check_file_path(target_yaml, "eval suite", require_exists=True)

    def _on_start(idx: int, total: int, task: EvalTask) -> None:
        typer.echo(f"{_format_progress_bar(idx - 1, total)} Running {task.id}...", err=True)

    def _on_complete(idx: int, total: int, result: TaskEvalResult) -> None:
        status = "PASS" if result.verdict.passed else "FAIL"
        bar = _format_progress_bar(idx, total)
        typer.echo(f"{bar} [{status}] {result.task_id} ({result.duration_ms}ms)", err=True)

    try:
        suite = load_eval_suite(target_yaml)
        report = run_eval_suite(
            root,
            suite,
            agent_command_override=agent_cmd,
            on_task_start=_on_start,
            on_task_complete=_on_complete,
        )
    except (
        yaml.YAMLError,
        ValidationError,
        tomllib.TOMLDecodeError,
        GitRepoError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
        ValueError,
        OSError,
        UnicodeDecodeError,
    ) as exc:
        _fail(f"Eval failed: {exc}")

    for item in report.results:
        status = "PASS" if item.verdict.passed else "FAIL"
        typer.echo(f"[{status}] {item.task_id} ({item.duration_ms}ms)")
        if not item.verdict.passed and item.verdict.reason:
            for line in item.verdict.reason.splitlines():
                typer.echo(f"       {mask_text(line)}")

    typer.echo(f"Eval summary: {report.passed}/{report.total} passed.")
    if report.passed < report.total:
        raise typer.Exit(code=2)
