import subprocess
from pathlib import Path

from saarthi.config import HarnessConfig
from saarthi.guards.runner import run_all_guards
from saarthi.specs import approve_spec, create_spec_bundle


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_blocks_code_edits_without_approved_spec(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)

    cfg = HarnessConfig()
    verdict = run_all_guards(tmp_path, cfg)
    assert verdict.passed is False
    assert "approved spec" in verdict.reason.lower()


def test_blocks_undeclared_file_edits_and_pii_log_leaks(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="intake", title="Patient Intake")
    bundle.spec.write_text(
        "---\nstatus: approved\n---\n## Target Files\n- `allowed.py`\n",
        encoding="utf-8",
    )
    approve_spec(specs_dir, "intake")

    # 1. Touching an undeclared file fails spec scope
    (tmp_path / "forbidden.py").write_text("y = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "forbidden.py"], cwd=tmp_path, check=True)
    verdict = run_all_guards(tmp_path, HarnessConfig())
    assert verdict.passed is False
    assert "forbidden.py" in verdict.reason

    # 2. Touching declared file with raw PII in logger fails AST privacy guard
    subprocess.run(["git", "reset", "--hard"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "allowed.py").write_text(
        "import logging\nlogger = logging.getLogger(__name__)\n"
        "def f(patient_id: str) -> None:\n    logger.info('Handling %s', patient_id)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "allowed.py"], cwd=tmp_path, check=True)
    verdict_pii = run_all_guards(tmp_path, HarnessConfig())
    assert verdict_pii.passed is False
    assert "patient_id" in verdict_pii.reason
