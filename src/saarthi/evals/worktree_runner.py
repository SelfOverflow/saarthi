import shlex
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from saarthi.config import load_config
from saarthi.guards.models import GateVerdict
from saarthi.guards.runner import run_all_guards


class EvalTask(BaseModel):
    id: str
    prompt: str
    base_commit: str = "HEAD"
    agent_command: str | None = None
    timeout_seconds: int = 120


class EvalSuite(BaseModel):
    default_agent_command: str = 'claude -p "{prompt}"'
    tasks: list[EvalTask] = Field(default_factory=list)


@dataclass(frozen=True)
class TaskEvalResult:
    task_id: str
    verdict: GateVerdict
    duration_ms: int
    agent_exit_code: int


@dataclass(frozen=True)
class EvalReport:
    total: int
    passed: int
    results: list[TaskEvalResult]


def load_eval_suite(evals_path: Path) -> EvalSuite:
    """Load golden benchmark tasks from `.harness/evals.yaml`."""
    raw = yaml.safe_load(evals_path.read_text(encoding="utf-8")) or {}
    return EvalSuite.model_validate(raw)


def run_eval_suite(
    repo_root: Path,
    suite: EvalSuite,
    agent_command_override: str | None = None,
) -> EvalReport:
    """Execute each task in an isolated detached git worktree and grade via `run_all_guards`."""
    config = load_config(repo_root / ".harness" / "harness.toml")
    results: list[TaskEvalResult] = []

    for task in suite.tasks:
        wt_parent = Path(tempfile.mkdtemp(prefix=f"saarthi-eval-{task.id}-"))
        wt_dir = wt_parent / "repo"
        start = time.perf_counter()
        try:
            subprocess.run(
                ["git", "worktree", "add", "--detach", str(wt_dir), task.base_commit],
                cwd=repo_root,
                check=True,
                capture_output=True,
                text=True,
            )

            # Copy uncommitted `.harness/` specs/config so in-progress specs can be benchmarked
            src_harness = repo_root / ".harness"
            dst_harness = wt_dir / ".harness"
            if src_harness.is_dir():
                shutil.copytree(src_harness, dst_harness, dirs_exist_ok=True)

            raw_cmd = agent_command_override or task.agent_command or suite.default_agent_command
            formatted_cmd = raw_cmd.replace("{prompt}", task.prompt)
            proc = subprocess.run(
                shlex.split(formatted_cmd),
                cwd=wt_dir,
                capture_output=True,
                text=True,
                timeout=task.timeout_seconds,
            )

            verdict = run_all_guards(wt_dir, config)
            duration_ms = int((time.perf_counter() - start) * 1000)
            results.append(
                TaskEvalResult(
                    task_id=task.id,
                    verdict=verdict,
                    duration_ms=duration_ms,
                    agent_exit_code=proc.returncode,
                )
            )
        finally:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(wt_dir)],
                cwd=repo_root,
                capture_output=True,
                text=True,
            )
            shutil.rmtree(wt_parent, ignore_errors=True)

    passed_count = sum(1 for r in results if r.verdict.passed)
    return EvalReport(total=len(results), passed=passed_count, results=results)
