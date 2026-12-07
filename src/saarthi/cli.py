import time
from pathlib import Path
from typing import Annotated

import typer

from saarthi.config import HarnessConfig, detect_language_profiles, load_config, save_config
from saarthi.evals.worktree_runner import load_eval_suite, run_eval_suite
from saarthi.guards.runner import run_all_guards
from saarthi.privacy import install_pii_masking
from saarthi.specs import approve_spec, create_spec_bundle
from saarthi.sync import sync_workspace
from saarthi.telemetry.router import emit_verification_telemetry, summarize_metrics

install_pii_masking()

app = typer.Typer(
    name="saarthi",
    help="Tool-agnostic AI coding governance, zero-PII enforcement, and 0-to-1 delivery harness.",
    no_args_is_help=True,
)
spec_app = typer.Typer(help="Manage 0-to-1 requirements, specs, and plans.")
skill_app = typer.Typer(help="Scaffold and manage custom skills.")
app.add_typer(spec_app, name="spec")
app.add_typer(skill_app, name="skill")

RepoOption = Annotated[Path, typer.Option("--repo", help="Target repository path")]


@app.command()
def version() -> None:
    """Print the installed saarthi version."""
    typer.echo("saarthi 0.1.0")


@app.command()
def init(repo: RepoOption = Path(".")) -> None:
    """Initialize `.harness/` control plane and render CLI adapters."""
    root = repo.resolve()
    config_path = root / ".harness" / "harness.toml"
    if not config_path.exists():
        cfg = HarnessConfig(commands=detect_language_profiles(root))
        save_config(cfg, config_path)
    instructions_path = root / ".harness" / "instructions.md"
    if not instructions_path.exists():
        instructions_path.parent.mkdir(parents=True, exist_ok=True)
        instructions_path.write_text(
            "# Repository Instructions\n\nAdd repo-specific conventions here.\n",
            encoding="utf-8",
        )
    sync_workspace(root)
    typer.echo(f"Initialized saarthi control plane in {root / '.harness'}")


@app.command()
def sync(
    repo: RepoOption = Path("."),
    langsmith: Annotated[bool, typer.Option("--langsmith", help="Enable redacted LangSmith OTLP export")] = False,
    local: Annotated[bool, typer.Option("--local", help="Switch telemetry back to local-only mode")] = False,
) -> None:
    """Re-render CLI adapters from `.harness/harness.toml`."""
    root = repo.resolve()
    config_path = root / ".harness" / "harness.toml"
    if langsmith or local:
        cfg = load_config(config_path)
        if langsmith:
            cfg.observability.mode = "dual"
            cfg.observability.langsmith.enabled = True
        elif local:
            cfg.observability.mode = "local"
            cfg.observability.langsmith.enabled = False
        save_config(cfg, config_path)
    sync_workspace(root)
    typer.echo("Synchronized CLI adapters and lockfile.")


@spec_app.command("new")
def spec_new(
    slug: Annotated[str, typer.Argument(help="Kebab-case feature slug")],
    title: Annotated[str, typer.Option("--title", "-t", help="Human-readable feature title")],
    repo: RepoOption = Path("."),
) -> None:
    """Scaffold a new draft requirements/spec/plan bundle."""
    root = repo.resolve()
    cfg = load_config(root / ".harness" / "harness.toml")
    bundle = create_spec_bundle(root / cfg.workflow.specs_dir, slug=slug, title=title)
    typer.echo(f"Created draft spec bundle at {bundle.spec.parent}")


@spec_app.command("approve")
def spec_approve(
    slug: Annotated[str, typer.Argument(help="Feature slug to approve")],
    repo: RepoOption = Path("."),
) -> None:
    """Approve a draft spec bundle to unlock implementation."""
    root = repo.resolve()
    cfg = load_config(root / ".harness" / "harness.toml")
    approve_spec(root / cfg.workflow.specs_dir, slug=slug)
    typer.echo(f"Approved spec '{slug}'")


@skill_app.command("new")
def skill_new(
    name: Annotated[str, typer.Argument(help="Custom skill name (e.g. ponytail)")],
    repo: RepoOption = Path("."),
) -> None:
    """Scaffold a new repo-local custom skill under `.harness/skills/`."""
    root = repo.resolve()
    skill_dir = root / ".harness" / "skills" / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    template = skill_dir / "SKILL.md.j2"
    if not template.exists():
        template.write_text(
            f"---\nname: {name}\ndescription: Custom {name} skill.\n---\nAdd instructions for {name} here.\n",
            encoding="utf-8",
        )
    typer.echo(f"Created custom skill at {template}. Add '{name}' to [skills.enabled] and run `saarthi sync`.")


@app.command()
def verify(repo: RepoOption = Path(".")) -> None:
    """Run deterministic spec, diff-budget, zero-PII, and language verification gates."""
    root = repo.resolve()
    config_path = root / ".harness" / "harness.toml"
    if not config_path.exists():
        typer.echo("No .harness/harness.toml found; skipping verification.")
        raise typer.Exit(code=0)

    cfg = load_config(config_path)
    start = time.perf_counter()
    verdict = run_all_guards(root, cfg)
    duration_ms = int((time.perf_counter() - start) * 1000)
    emit_verification_telemetry(root, cfg, verdict, duration_ms=duration_ms)

    if not verdict.passed:
        typer.echo(verdict.reason, err=True)
        raise typer.Exit(code=2)
    typer.echo(f"saarthi verify passed ({verdict.files_changed} files, {verdict.lines_changed} lines).")


@app.command()
def stats(repo: RepoOption = Path(".")) -> None:
    """Display local governance and verification metrics."""
    root = repo.resolve()
    cfg = load_config(root / ".harness" / "harness.toml")
    summary = summarize_metrics(root / cfg.observability.local.metrics_file)
    typer.echo(
        f"Total verify runs: {summary.total_runs} | "
        f"Pass rate: {summary.pass_rate}% | "
        f"Avg files: {summary.avg_files_changed} | "
        f"Avg lines: {summary.avg_lines_changed}"
    )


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
    root = repo.resolve()
    target_yaml = evals_file or (root / ".harness" / "evals.yaml")
    if not target_yaml.is_file():
        typer.echo(f"No eval suite found at {target_yaml}", err=True)
        raise typer.Exit(code=2)

    suite = load_eval_suite(target_yaml)
    report = run_eval_suite(root, suite, agent_command_override=agent_cmd)
    for item in report.results:
        status = "PASS" if item.verdict.passed else "FAIL"
        typer.echo(f"[{status}] {item.task_id} ({item.duration_ms}ms)")
        if not item.verdict.passed and item.verdict.reason:
            typer.echo(f"       {item.verdict.reason}")

    typer.echo(f"Eval summary: {report.passed}/{report.total} passed.")
    if report.passed < report.total:
        raise typer.Exit(code=2)
