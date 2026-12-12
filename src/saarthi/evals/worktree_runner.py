import hashlib
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from saarthi.config import HarnessConfig, load_config
from saarthi.evals.feature_prep_grader import (
    FeaturePrepArtifact,
    FeaturePrepConfig,
    _is_safe_regular_file,
    collect_git_paths,
    grade_feature_prep,
)
from saarthi.guards.git_utils import matches_any
from saarthi.guards.models import GateVerdict
from saarthi.guards.runner import run_all_guards

EvalType = Literal["guards", "feature_prep"]

__all__ = [
    "EvalReport",
    "EvalSuite",
    "EvalTask",
    "EvalType",
    "FeaturePrepArtifact",
    "FeaturePrepConfig",
    "TaskEvalResult",
    "build_eval_prompt",
    "load_eval_suite",
    "run_eval_suite",
]


class EvalTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    prompt: str
    base_commit: str = "HEAD"
    agent_command: str | None = None
    timeout_seconds: int = 120
    eval_type: EvalType = "guards"
    feature_prep: FeaturePrepConfig | None = None

    @model_validator(mode="after")
    def _validate_feature_prep_config(self) -> EvalTask:
        if self.eval_type == "feature_prep" and self.feature_prep is None:
            raise ValueError("feature_prep configuration is required when eval_type == 'feature_prep'")
        if self.eval_type == "guards" and self.feature_prep is not None:
            raise ValueError("feature_prep configuration is only valid when eval_type == 'feature_prep'")
        return self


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


def build_eval_prompt(prompt: str, feature_prep: FeaturePrepConfig | None) -> str:
    """Substitute `{slug}` and inject simulated non-interactive interview answers when present."""
    if feature_prep is None:
        return prompt
    rendered = prompt.replace("{slug}", feature_prep.slug)
    if feature_prep.interview_answers:
        lines = ["Simulated Interview Answers (non-interactive):"]
        lines.extend(f"- {key}: {val}" for key, val in feature_prep.interview_answers.items())
        block = "\n".join(lines)
        if "{interview_answers}" in rendered:
            return rendered.replace("{interview_answers}", block)
        return f"{rendered}\n\n{block}"
    return rendered.replace("{interview_answers}", "")


def _snapshot_feature_prep_baseline(
    wt_dir: Path,
    config: HarnessConfig,
    prep: FeaturePrepConfig,
) -> tuple[dict[str, str], set[str], dict[str, str]]:
    specs_rel = PurePosixPath(config.workflow.specs_dir).as_posix().strip("/")
    bundle_prefix = f"{specs_rel}/{prep.slug}/"
    bundle_dir = wt_dir / config.workflow.specs_dir / prep.slug

    baseline_hashes: dict[str, str] = {}
    if bundle_dir.is_dir():
        for filename in ("requirements.md", "spec.md", "plan.md"):
            path = bundle_dir / filename
            if _is_safe_regular_file(path, bundle_dir):
                baseline_hashes[filename] = hashlib.sha256(path.read_bytes()).hexdigest()

    changed = collect_git_paths(wt_dir)
    all_paths = collect_git_paths(wt_dir, include_ignored=True)
    baseline_blocked = {p for p in all_paths if matches_any(p, config.security.blocked_paths)}

    baseline_extra_hashes = {
        rel: hashlib.sha256((wt_dir / rel).read_bytes()).hexdigest()
        for rel in changed
        if not rel.startswith(bundle_prefix) and _is_safe_regular_file(wt_dir / rel, wt_dir)
    }

    return baseline_hashes, baseline_blocked, baseline_extra_hashes


def run_eval_suite(
    repo_root: Path,
    suite: EvalSuite,
    agent_command_override: str | None = None,
    *,
    on_task_start: Callable[[int, int, EvalTask], None] | None = None,
    on_task_complete: Callable[[int, int, TaskEvalResult], None] | None = None,
) -> EvalReport:
    """Execute each task in an isolated detached git worktree and grade via guards or feature_prep."""
    config = load_config(repo_root / ".harness" / "harness.toml")
    results: list[TaskEvalResult] = []
    total_tasks = len(suite.tasks)

    for idx, task in enumerate(suite.tasks, start=1):
        if on_task_start is not None:
            on_task_start(idx, total_tasks, task)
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

            baseline_hashes: dict[str, str] = {}
            baseline_blocked: set[str] = set()
            baseline_extra_hashes: dict[str, str] = {}
            if task.eval_type == "feature_prep" and task.feature_prep is not None:
                baseline_hashes, baseline_blocked, baseline_extra_hashes = _snapshot_feature_prep_baseline(
                    wt_dir, config, task.feature_prep
                )

            effective_prompt = build_eval_prompt(task.prompt, task.feature_prep)
            raw_cmd = agent_command_override or task.agent_command or suite.default_agent_command
            cmd_tokens = [tok.replace("{prompt}", effective_prompt) for tok in shlex.split(raw_cmd)]

            try:
                proc = subprocess.run(
                    cmd_tokens,
                    cwd=wt_dir,
                    capture_output=True,
                    text=True,
                    timeout=task.timeout_seconds,
                )
            except subprocess.TimeoutExpired:
                slug = task.feature_prep.slug if task.feature_prep is not None else ""
                task_result = TaskEvalResult(
                    task_id=task.id,
                    verdict=GateVerdict(
                        passed=False,
                        spec_slug=slug,
                        reason=f"[agent-timeout] Agent command timed out after {task.timeout_seconds}s",
                    ),
                    duration_ms=int((time.perf_counter() - start) * 1000),
                    agent_exit_code=-1,
                )
            else:
                if task.eval_type == "feature_prep" and task.feature_prep is not None:
                    verdict = grade_feature_prep(
                        wt_dir,
                        config,
                        task.feature_prep,
                        baseline_hashes=baseline_hashes,
                        baseline_blocked=baseline_blocked,
                        baseline_extra_hashes=baseline_extra_hashes,
                        agent_exit_code=proc.returncode,
                    )
                else:
                    verdict = run_all_guards(wt_dir, config)

                task_result = TaskEvalResult(
                    task_id=task.id,
                    verdict=verdict,
                    duration_ms=int((time.perf_counter() - start) * 1000),
                    agent_exit_code=proc.returncode,
                )

            results.append(task_result)
            if on_task_complete is not None:
                on_task_complete(idx, total_tasks, task_result)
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
