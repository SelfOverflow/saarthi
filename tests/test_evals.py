import shlex
import subprocess
import sys
from pathlib import Path

import yaml
from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import HarnessConfig, save_config
from saarthi.evals.worktree_runner import EvalSuite, EvalTask, run_eval_suite
from saarthi.guards.privacy_guard import check_gitignore_coverage
from saarthi.specs import approve_spec, create_spec_bundle

runner = CliRunner()


def _setup_eval_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)

    cfg = HarnessConfig()
    save_config(cfg, repo / ".harness" / "harness.toml")
    specs_dir = repo / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="calc", title="Calculator")
    bundle.spec.write_text(
        "---\nstatus: approved\n---\n## Target Files\n- `calc.py`\n",
        encoding="utf-8",
    )
    approve_spec(specs_dir, "calc")

    (repo / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return 0\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env*\n*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=repo, check=True, capture_output=True)


def test_worktree_eval_runner_grades_pass_and_fail_and_cleans_up(tmp_path: Path) -> None:
    _setup_eval_repo(tmp_path)
    assert check_gitignore_coverage(tmp_path) is None

    # Simulated agent scripts executed inside the isolated worktree
    good_cmd = (
        f"{sys.executable} -c \"open('calc.py', 'w').write('def add(a: int, b: int) -> int:\\n    return a + b\\n')\""
    )
    bad_cmd = f"{sys.executable} -c \"open('undeclared.py', 'w').write('x = 1\\n')\""

    suite = EvalSuite(
        tasks=[
            EvalTask(id="fix-add", prompt="Fix add()", agent_command=good_cmd),
            EvalTask(id="scope-leak", prompt="Edit undeclared file", agent_command=bad_cmd),
        ]
    )

    report = run_eval_suite(tmp_path, suite)
    assert report.total == 2
    assert report.passed == 1
    assert report.results[0].task_id == "fix-add"
    assert report.results[0].verdict.passed is True
    assert report.results[1].task_id == "scope-leak"
    assert report.results[1].verdict.passed is False

    # Verify original working tree was untouched and temporary worktrees were pruned
    assert "return 0" in (tmp_path / "calc.py").read_text(encoding="utf-8")
    assert not (tmp_path / "undeclared.py").exists()
    worktrees = subprocess.check_output(["git", "worktree", "list"], cwd=tmp_path, text=True)
    assert len(worktrees.strip().splitlines()) == 1


def test_cli_eval_command_reads_yaml_and_reports_results(tmp_path: Path) -> None:
    _setup_eval_repo(tmp_path)
    good_cmd = (
        f"{sys.executable} -c \"open('calc.py', 'w').write('def add(a: int, b: int) -> int:\\n    return a + b\\n')\""
    )
    evals_yaml = tmp_path / ".harness" / "evals.yaml"
    payload = {
        "tasks": [
            {
                "id": "smoke-add",
                "prompt": "Implement add",
                "agent_command": good_cmd,
            }
        ]
    }
    evals_yaml.write_text(yaml.safe_dump(payload), encoding="utf-8")

    res = runner.invoke(app, ["eval", "--repo", str(tmp_path)])
    assert res.exit_code == 0
    assert "1/1 passed" in res.output


def test_cli_eval_feature_prep_exit_codes_and_redacted_output(tmp_path: Path) -> None:
    _setup_eval_repo(tmp_path)
    prep_spec = tmp_path / ".harness" / "specs" / "prep-demo" / "spec.md"
    prep_spec.parent.mkdir(parents=True, exist_ok=True)
    prep_spec.write_text("---\nstatus: draft\n---\n# Demo\n\n## Target Files\n", encoding="utf-8")

    good_guard = (
        f"{sys.executable} -c \"open('calc.py', 'w').write('def add(a: int, b: int) -> int:\\n    return a + b\\n')\""
    )
    good_prep_src = (
        "from pathlib import Path; Path('.harness/specs/prep-demo/spec.md').write_text("
        "'---\\nstatus: draft\\n---\\n# Demo\\n\\n## Target Files\\n- `calc.py`\\n"
        "## Data\\nOK\\n## Security\\nOK\\n## Verification Matrix\\nOK\\n', encoding='utf-8')"
    )
    evals_yaml = tmp_path / ".harness" / "evals.yaml"
    prep_cfg = {"slug": "prep-demo", "artifacts": ["spec"]}
    evals_yaml.write_text(
        yaml.safe_dump(
            {
                "tasks": [
                    {"id": "impl-guard", "prompt": "Fix add", "agent_command": good_guard},
                    {
                        "id": "prep-pass",
                        "prompt": "Spec",
                        "agent_command": f"{sys.executable} -c {shlex.quote(good_prep_src)}",
                        "eval_type": "feature_prep",
                        "feature_prep": prep_cfg,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    res_pass = runner.invoke(app, ["eval", "--repo", str(tmp_path)])
    assert res_pass.exit_code == 0 and "2/2 passed" in res_pass.output
    assert "[--------------------] 0/2 (0%) Running impl-guard..." in res_pass.output
    assert "[##########----------] 1/2 (50%)" in res_pass.output
    assert "[####################] 2/2 (100%)" in res_pass.output

    bad_email = "leak" + "@example.com"
    bad_prep_src = (
        f"from pathlib import Path; Path('.harness/specs/prep-demo/spec.md').write_text("
        f"'---\\nstatus: approved\\n---\\n# Demo\\n\\n## Target Files\\nContact {bad_email}\\n', encoding='utf-8')"
    )
    evals_yaml.write_text(
        yaml.safe_dump(
            {
                "tasks": [
                    {"id": "impl-guard", "prompt": "Fix add", "agent_command": good_guard},
                    {
                        "id": "prep-fail",
                        "prompt": "Bad spec",
                        "agent_command": f"{sys.executable} -c {shlex.quote(bad_prep_src)}",
                        "eval_type": "feature_prep",
                        "feature_prep": prep_cfg,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    res_fail = runner.invoke(app, ["eval", "--repo", str(tmp_path)])
    assert res_fail.exit_code == 2 and "1/2 passed" in res_fail.output
    assert bad_email not in res_fail.output
    assert len([ln for ln in res_fail.output.splitlines() if ln.startswith("       [")]) >= 3

    evals_yaml.write_text(
        yaml.safe_dump({"tasks": [{"id": "bad", "prompt": "x", "eval_type": "feature_prep"}]}), encoding="utf-8"
    )
    assert runner.invoke(app, ["eval", "--repo", str(tmp_path)]).exit_code == 1
    evals_yaml.write_text("tasks: [unclosed\n", encoding="utf-8")
    assert runner.invoke(app, ["eval", "--repo", str(tmp_path)]).exit_code == 1
