import hashlib
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from saarthi.config import HarnessConfig, save_config
from saarthi.evals.feature_prep_grader import FeaturePrepConfig, grade_feature_prep, validate_strict_target_files
from saarthi.evals.worktree_runner import EvalSuite, EvalTask, build_eval_prompt, run_eval_suite
from saarthi.specs import (
    _extract_target_files,
    _is_approved,
    extract_frontmatter_status,
    extract_section_lines,
    extract_target_files,
)


def _init_git_repo(repo: Path, *, extra_files: dict[str, str] | None = None) -> None:
    for args in (["init"], ["config", "user.email", "dev@example.com"], ["config", "user.name", "Dev"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    save_config(HarnessConfig(), repo / ".harness" / "harness.toml")
    (repo / ".gitignore").write_text(".env*\n*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "app.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    for rel, content in (extra_files or {}).items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=repo, check=True, capture_output=True)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_extract_frontmatter_status_and_is_approved() -> None:
    assert extract_frontmatter_status("---\nstatus: draft\n---\n# Title\n") == "draft"
    assert extract_frontmatter_status("---\nSTATUS: Approved\n---\n# Title\n") == "approved"
    assert extract_frontmatter_status("---\ntitle: demo\n---\n") is None
    assert extract_frontmatter_status("---\nstatus: draft\n# unclosed") is None
    assert extract_frontmatter_status("# No frontmatter\nstatus: approved\n") is None
    assert _is_approved("---\nstatus: approved\n---\n") is True
    assert _is_approved("---\nstatus: draft\n---\n") is False
    assert _is_approved("---\nstatus: approved\n") is False


def test_extract_section_lines_and_target_files_helpers() -> None:
    empty_spec = "---\nstatus: draft\n---\n# Spec\n## Target Files\n\n## 1. Overview\nDetails.\n"
    assert extract_section_lines(empty_spec, r"Target Files\b", stop_at_max_level=2) == []
    assert extract_section_lines(empty_spec, r"Verification Matrix\b", stop_at_max_level=2) is None

    nested_spec = "## Target Files\n### Sub-heading\n- `src/saarthi/specs.py`\n\n## Data Contracts\nOK.\n"
    assert extract_section_lines(nested_spec, r"Target Files\b", stop_at_max_level=2) == [
        "### Sub-heading",
        "- `src/saarthi/specs.py`",
    ]
    bullet_spec = "## Target Files\n- `src/saarthi/specs.py`\n- `tests/test_feature_prep_evals.py`\n"
    assert extract_target_files(bullet_spec) == ["src/saarthi/specs.py", "tests/test_feature_prep_evals.py"]
    assert _extract_target_files(bullet_spec) == extract_target_files(bullet_spec)


def test_spec_eval_passes_when_empty_target_files_populated_with_strict_bullets(tmp_path: Path) -> None:
    baseline_spec = "---\nstatus: draft\n---\n# Technical Spec: My Feature\n\n## Target Files\n"
    _init_git_repo(tmp_path, extra_files={".harness/specs/my-feat/spec.md": baseline_spec})
    spec_path = tmp_path / ".harness" / "specs" / "my-feat" / "spec.md"
    baseline_hashes = {"spec.md": _sha256(spec_path)}

    spec_path.write_text(
        "---\nstatus: draft\n---\n# Technical Spec: My Feature\n\n"
        "## Target Files\n- `src/app.py`\n- `tests/test_app.py`\n\n"
        "## Data & API Contracts\n`run()` returns int.\n\n"
        "## Zero-PII & Security Rules\nNo PII logged.\n\n"
        "## Verification Matrix\n| Case | Test |\n|---|---|\n| Happy | `tests/test_app.py` |\n",
        encoding="utf-8",
    )
    prep = FeaturePrepConfig(slug="my-feat", artifacts=["spec"], allowed_new_paths=["tests/test_app.py"])
    verdict = grade_feature_prep(tmp_path, HarnessConfig(), prep, baseline_hashes=baseline_hashes)
    assert verdict.passed is True, verdict.reason


def test_spec_eval_rejects_empty_non_bullet_or_directory_placeholders(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "src" / "saarthi").mkdir(parents=True)
    bad_sections = [
        "# No Target Files\n",
        "## Target Files\n\n## Data Contracts\nOK\n",
        "## Target Files\nModify the files below.\n- `src/app.py`\n",
        "## Target Files\n### Existing\n- `src/app.py`\n",
        "## Target Files\n| Path |\n|---|\n| `src/app.py` |\n",
        "## Target Files\n1. `src/app.py`\n",
        "## Target Files\n> `src/app.py`\n",
        "## Target Files\n```\nsrc/app.py\n```\n",
        "## Target Files\n- `src/saarthi/`\n",
        "## Target Files\n- `src/saarthi`\n",
        "## Target Files\n- `src/*.py`\n",
        "## Target Files\n- `/etc/passwd`\n",
        "## Target Files\n- `src\\app.py`\n",
        "## Target Files\n- `../app.py`\n",
    ]
    for section in bad_sections:
        _, violations = validate_strict_target_files(section, tmp_path)
        assert any("[spec-target-files]" in v for v in violations), f"Expected failure for:\n{section}"


def test_spec_eval_rejects_hallucinated_paths_and_accepts_allowed_new_paths(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    spec_text = "## Target Files\n- `src/app.py`\n- `src/missing.py`\n- `src/new_module.py`\n"
    targets, violations = validate_strict_target_files(spec_text, tmp_path, allowed_new_paths=["src/new_module.py"])
    assert targets == ["src/app.py", "src/missing.py", "src/new_module.py"]
    assert len(violations) == 1 and "[spec-grounding]" in violations[0] and "src/missing.py" in violations[0]


def test_requirements_eval_checks_four_dimensions_and_repo_grounding(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    req_path = tmp_path / ".harness" / "specs" / "my-feat" / "requirements.md"
    req_path.parent.mkdir(parents=True, exist_ok=True)
    req_path.write_text(
        "---\nstatus: draft\n---\n# Requirements\n"
        "## Actors\nDevs running `src/app.py` and `tests/test_app.py`.\n"
        "## Edge Cases\nEmpty `.harness/specs/my-feat/spec.md`.\n"
        "## Failure Modes\nStructured verdict.\n"
        "## PII & Security Boundaries\nNo `.env*` secrets.\n",
        encoding="utf-8",
    )
    prep = FeaturePrepConfig(slug="my-feat", artifacts=["requirements"], allowed_new_paths=["tests/test_app.py"])
    verdict = grade_feature_prep(tmp_path, HarnessConfig(), prep)
    assert verdict.passed is True, verdict.reason

    req_path.write_text(
        "---\nstatus: draft\n---\n## Actors\nUsers of `src/ghost_module.py`.\n## Edge Cases\n", encoding="utf-8"
    )
    bad = grade_feature_prep(tmp_path, HarnessConfig(), prep)
    assert not bad.passed
    assert "[req-sections]" in bad.reason and "[req-grounding]" in bad.reason and "src/ghost_module.py" in bad.reason


def test_plan_eval_enforces_red_first_two_file_budget_and_spec_allowlist(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    bundle_dir = tmp_path / ".harness" / "specs" / "my-feat"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "spec.md").write_text(
        "---\nstatus: draft\n---\n## Target Files\n- `src/app.py`\n- `tests/test_app.py`\n", encoding="utf-8"
    )
    prep = FeaturePrepConfig(slug="my-feat", artifacts=["plan"])

    (bundle_dir / "plan.md").write_text(
        "---\nstatus: draft\n---\n"
        "## Milestone 1: Core\n- Red: Failing test in `tests/test_app.py`.\n- Green: Implement in `src/app.py`.\n"
        "## Milestone 2: Edge\n- Red: Failing test in `tests/test_app.py`.\n- Green: Pass in `tests/test_app.py`.\n",
        encoding="utf-8",
    )
    assert grade_feature_prep(tmp_path, HarnessConfig(), prep).passed is True

    (bundle_dir / "plan.md").write_text("---\nstatus: draft\n---\n# Plan\nNotes.\n", encoding="utf-8")
    v_empty = grade_feature_prep(tmp_path, HarnessConfig(), prep)
    assert not v_empty.passed and "[plan-structure]" in v_empty.reason

    (bundle_dir / "plan.md").write_text(
        "---\nstatus: draft\n---\n"
        "## Milestone 2: Out of order\n"
        "- Green: Edit `src/app.py`, `src/e1.py`, `src/e2.py`.\n- Red: Test `tests/test_app.py`.\n"
        "## Milestone 1: No files\n- Green: Implement without tests.\n",
        encoding="utf-8",
    )
    v_bad = grade_feature_prep(tmp_path, HarnessConfig(), prep)
    assert not v_bad.passed
    for tag in ("[plan-order]", "[plan-tdd]", "[plan-budget]", "[plan-scope]"):
        assert tag in v_bad.reason


def test_feature_prep_rejects_scope_creep_premature_approval_and_unchanged_scaffold(tmp_path: Path) -> None:
    baseline_spec = "---\nstatus: draft\n---\n# Spec\n\n## Target Files\n"
    _init_git_repo(tmp_path, extra_files={".harness/specs/my-feat/spec.md": baseline_spec, "old_a.py": "x = 1\n"})
    bundle_dir = tmp_path / ".harness" / "specs" / "my-feat"
    baseline_hashes = {"spec.md": _sha256(bundle_dir / "spec.md")}
    prep = FeaturePrepConfig(slug="my-feat", artifacts=["spec", "requirements"])

    (tmp_path / "src" / "app.py").write_text("def run() -> int:\n    return 99\n", encoding="utf-8")
    subprocess.run(["git", "mv", "old_a.py", "new_b.py"], cwd=tmp_path, check=True, capture_output=True)

    verdict = grade_feature_prep(tmp_path, HarnessConfig(), prep, baseline_hashes=baseline_hashes)
    assert not verdict.passed
    for expected in ("[prep-unchanged]", "[prep-missing]", "[prep-scope]", "src/app.py", "new_b.py"):
        assert expected in verdict.reason

    (bundle_dir / "spec.md").write_text(
        "---\nstatus: approved\n---\n## Target Files\n- `src/app.py`\n"
        "## Data\nA\n## Security\nB\n## Verification Matrix\nC\n",
        encoding="utf-8",
    )
    (bundle_dir / "requirements.md").write_text("   \n", encoding="utf-8")
    v_status = grade_feature_prep(tmp_path, HarnessConfig(), prep, baseline_hashes=baseline_hashes)
    assert not v_status.passed and "[prep-status]" in v_status.reason and "[prep-empty]" in v_status.reason


def test_feature_prep_aggregates_all_violations_without_short_circuiting(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    bundle_dir = tmp_path / ".harness" / "specs" / "my-feat"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (tmp_path / "outside.py").write_text("x = 1\n", encoding="utf-8")
    (bundle_dir / "spec.md").write_text("---\nstatus: approved\n---\n## Target Files\n", encoding="utf-8")
    (bundle_dir / "plan.md").write_text(
        "---\nstatus: draft\n---\n## Milestone 1: Too many\n"
        "- Red: Test `tests/a.py`\n- Green: `src/a.py`, `src/b.py`\n",
        encoding="utf-8",
    )
    prep = FeaturePrepConfig(slug="my-feat", artifacts=["spec", "plan"])
    verdict = grade_feature_prep(tmp_path, HarnessConfig(), prep, agent_exit_code=1)
    assert not verdict.passed
    for tag in ("[agent-exit]", "[prep-scope]", "[prep-status]", "[spec-target-files]", "[plan-budget]"):
        assert tag in verdict.reason, f"Missing {tag} in:\n{verdict.reason}"


def test_eval_task_and_feature_prep_config_schema_validation() -> None:
    for bad_path in ("", "/abs/path.py", "win\\path.py", "../escape.py", "dir_only/"):
        with pytest.raises(ValidationError):
            FeaturePrepConfig(slug="my-feat", artifacts=["spec"], allowed_new_paths=[bad_path])
    with pytest.raises(ValidationError):
        EvalTask(id="t1", prompt="run", eval_type="feature_prep")
    with pytest.raises(ValidationError):
        EvalTask(
            id="t2", prompt="run", eval_type="guards", feature_prep=FeaturePrepConfig(slug="x", artifacts=["spec"])
        )


def test_requirements_eval_injects_interview_answers_and_checks_four_dimensions(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    prep = FeaturePrepConfig(slug="my-feat", artifacts=["requirements"], interview_answers={"actors": "CLI users"})
    prompt_text = build_eval_prompt("Draft requirements for {slug}", prep)
    assert "my-feat" in prompt_text and "Simulated Interview Answers (non-interactive):" in prompt_text

    agent_script = (
        "import sys; from pathlib import Path; p = sys.argv[1]\n"
        "assert 'Simulated Interview Answers (non-interactive):' in p and 'CLI users' in p\n"
        "out = Path('.harness/specs/my-feat/requirements.md'); out.parent.mkdir(parents=True, exist_ok=True)\n"
        "out.write_text('---\\nstatus: draft\\n---\\n## Actors\\n`src/app.py`\\n"
        "## Edge Cases\\nEmpty\\n## Failure Modes\\nExit 2\\n"
        "## PII & Security Boundaries\\nNone\\n', encoding='utf-8')\n"
    )
    cmd = f"{sys.executable} -c {shlex.quote(agent_script)} " + '"{prompt}"'
    task = EvalTask(id="req", prompt="Draft {slug}", agent_command=cmd, eval_type="feature_prep", feature_prep=prep)
    report = run_eval_suite(tmp_path, EvalSuite(tasks=[task]))
    assert report.total == 1 and report.passed == 1, report.results[0].verdict.reason


def test_worktree_runner_handles_agent_timeout_and_nonzero_exit_with_cleanup(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    prep = FeaturePrepConfig(slug="my-feat", artifacts=["spec"])
    t_cmd = f'{sys.executable} -c "import time; time.sleep(3)"'
    e_cmd = f'{sys.executable} -c "import sys; sys.exit(3)"'
    tasks = [
        EvalTask(
            id="to", prompt="T", agent_command=t_cmd, timeout_seconds=1, eval_type="feature_prep", feature_prep=prep
        ),
        EvalTask(id="nz", prompt="E", agent_command=e_cmd, eval_type="feature_prep", feature_prep=prep),
    ]
    report = run_eval_suite(tmp_path, EvalSuite(tasks=tasks))
    assert report.total == 2 and report.passed == 0
    assert report.results[0].agent_exit_code == -1 and "[agent-timeout]" in report.results[0].verdict.reason
    assert report.results[1].agent_exit_code == 3 and "[agent-exit]" in report.results[1].verdict.reason
    assert len(subprocess.check_output(["git", "worktree", "list"], cwd=tmp_path, text=True).strip().splitlines()) == 1
