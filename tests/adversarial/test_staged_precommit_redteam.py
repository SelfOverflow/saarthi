import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import CommandProfile, HarnessConfig, save_config
from saarthi.guards.git_utils import matches_any, read_staged_blob
from saarthi.guards.runner import run_all_guards
from saarthi.hooks import HookError, install_pre_commit_hook, uninstall_pre_commit_hook
from saarthi.specs import approve_spec, create_spec_bundle

runner = CliRunner()


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env*\n*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md", ".gitignore"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _approve_target_spec(repo: Path, targets: list[str], slug: str = "redteam") -> None:
    specs_dir = repo / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug=slug, title="Redteam")
    bullet_lines = "\n".join(f"- `{target}`" for target in targets)
    bundle.spec.write_text(f"---\nstatus: approved\n---\n## Target Files\n{bullet_lines}\n", encoding="utf-8")
    approve_spec(specs_dir, slug)


def test_nul_byte_smuggling_bypasses_staged_secret_and_log_scan(tmp_path: Path) -> None:
    """SEC-A: Embedding a NUL byte in staged text/log files must not disable secret or PII scanning."""
    _init_git_repo(tmp_path)
    cfg = HarnessConfig()
    cfg.workflow.require_approved_spec = False

    (tmp_path / "README.md").write_bytes(b"# Notes\x00\napi_key = '" + b"sk-" + b"1234567890abcdef123456'\n")
    (tmp_path / "app.log").write_bytes(b"\x00email=alice@example.com\n")
    subprocess.run(["git", "add", "README.md", "app.log"], cwd=tmp_path, check=True)

    verdict = run_all_guards(tmp_path, cfg, staged=True)
    assert verdict.passed is False
    assert "[privacy-gate]" in verdict.reason


def test_ast_pii_scan_catches_kwargs_attributes_and_self_logger(tmp_path: Path) -> None:
    """SEC-B: Python AST scanner must inspect keyword args, attribute accesses, and self.logger calls."""
    _init_git_repo(tmp_path)
    _approve_target_spec(tmp_path, ["app.py"])

    (tmp_path / "app.py").write_text(
        "import logging\n"
        "logger = logging.getLogger(__name__)\n"
        "class Service:\n"
        "    def __init__(self) -> None:\n"
        "        self.logger = logger\n"
        "    def handle(self, patient: object, patient_id: str, ssn: str) -> None:\n"
        "        logger.info('event', extra={'patient_id': patient_id})\n"
        "        logger.info('patient=%s', patient.ssn)\n"
        "        self.logger.info('id=%s', patient_id)\n"
        "        print(ssn=ssn)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)

    verdict = run_all_guards(tmp_path, HarnessConfig(), staged=True)
    assert verdict.passed is False
    assert "[privacy-gate]" in verdict.reason


def test_colon_stage_prefix_filename_does_not_bypass_staged_blob_scan(tmp_path: Path) -> None:
    """SEC-C: Files named like `0:notes.md` must not trigger Git stage-prefix ambiguity and return None."""
    _init_git_repo(tmp_path)
    cfg = HarnessConfig()
    cfg.workflow.require_approved_spec = False

    (tmp_path / "0:notes.md").write_text("token = '" + "sk-" + "1234567890abcdef123456'\n", encoding="utf-8")
    subprocess.run(["git", "add", "0:notes.md"], cwd=tmp_path, check=True)

    assert read_staged_blob(tmp_path, "0:notes.md") is not None
    verdict = run_all_guards(tmp_path, cfg, staged=True)
    assert verdict.passed is False
    assert "[privacy-gate]" in verdict.reason


def test_private_key_and_prefixed_token_are_redacted_in_cli_and_telemetry(tmp_path: Path) -> None:
    """SEC-D: PEM private key headers and underscore-prefixed tokens must be masked in stderr and metrics.jsonl."""
    _init_git_repo(tmp_path)
    _approve_target_spec(tmp_path, ["app.py"])
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)

    pem_header = "-----BEGIN RSA " + "PRIVATE KEY-----"
    prefixed_token = "my_sk-" + "1234567890abcdef123456"
    cfg = HarnessConfig(
        commands=[
            CommandProfile(
                name="python",
                paths=["**/*.py"],
                test=f"python3 -c \"import sys; print('{pem_header} {prefixed_token}'); sys.exit(1)\"",
            )
        ]
    )
    save_config(cfg, tmp_path / ".harness" / "harness.toml")

    res = runner.invoke(app, ["verify", "--staged", "--repo", str(tmp_path)])
    assert res.exit_code == 2
    assert pem_header not in res.output
    assert prefixed_token not in res.output

    metrics_text = (tmp_path / ".harness" / "metrics.jsonl").read_text(encoding="utf-8")
    assert pem_header not in metrics_text
    assert prefixed_token not in metrics_text


def test_matches_any_does_not_bypass_spec_scope_or_miss_sensitive_subdir(tmp_path: Path) -> None:
    """SEC-E: Single-star globs must not cross `/` in Target Files, and fixtures/sensitive/* must be blocked."""
    _init_git_repo(tmp_path)
    _approve_target_spec(tmp_path, ["src/*.py"])

    nested = tmp_path / "src" / "nested" / "deep" / "backdoor.py"
    nested.parent.mkdir(parents=True)
    nested.write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/nested/deep/backdoor.py"], cwd=tmp_path, check=True)

    verdict = run_all_guards(tmp_path, HarnessConfig(), staged=True)
    assert verdict.passed is False
    assert "[spec-gate]" in verdict.reason

    assert matches_any("fixtures/sensitive/creds.json", HarnessConfig().security.blocked_paths) is True


def test_foreign_hook_mentioning_marker_in_comment_is_not_overwritten(tmp_path: Path) -> None:
    """SEC-F: Marker detection must not rely on an unanchored substring match inside a foreign hook comment."""
    _init_git_repo(tmp_path)
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    hook_path.write_text(
        "#!/bin/sh\n# Custom hook; do not replace with # saarthi-managed: pre-commit\necho custom\n",
        encoding="utf-8",
    )

    with pytest.raises(HookError):
        install_pre_commit_hook(tmp_path)
    with pytest.raises(HookError):
        uninstall_pre_commit_hook(tmp_path)


def test_git_mv_from_protected_path_to_exempt_path_is_blocked(tmp_path: Path) -> None:
    """LOGIC-A: Renaming a protected file (`migrations/**`) into an exempt path must still be evaluated."""
    _init_git_repo(tmp_path)
    mig = tmp_path / "migrations" / "001_init.sql"
    mig.parent.mkdir()
    mig.write_text("CREATE TABLE demo (id INT);\n", encoding="utf-8")
    subprocess.run(["git", "add", "migrations/001_init.sql"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add migration"], cwd=tmp_path, check=True, capture_output=True)

    _approve_target_spec(tmp_path, ["docs/notes.md"])
    (tmp_path / "docs").mkdir()
    subprocess.run(["git", "mv", "migrations/001_init.sql", "docs/moved_migration.md"], cwd=tmp_path, check=True)

    verdict = run_all_guards(tmp_path, HarnessConfig(), staged=True)
    assert verdict.passed is False


def test_dangling_symlink_or_invalid_harness_toml_fails_cleanly(tmp_path: Path) -> None:
    """LOGIC-B: Broken harness.toml symlinks or invalid TOML must not silently skip verification or dump tracebacks."""
    _init_git_repo(tmp_path)
    (tmp_path / "undeclared.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "undeclared.py"], cwd=tmp_path, check=True)

    cfg_path = tmp_path / ".harness" / "harness.toml"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.symlink_to(tmp_path / "nonexistent.toml")

    res_symlink = runner.invoke(app, ["verify", "--staged", "--repo", str(tmp_path)])
    assert res_symlink.exit_code != 0

    cfg_path.unlink()
    cfg_path.write_text("[hooks.pre_commit\nbad toml", encoding="utf-8")
    res_invalid = runner.invoke(app, ["verify", "--staged", "--repo", str(tmp_path)])
    assert res_invalid.exit_code != 0
    assert res_invalid.exception is None or isinstance(res_invalid.exception, SystemExit)


def test_hook_directory_conflict_raises_hook_error(tmp_path: Path) -> None:
    """LOGIC-C: A directory at the pre-commit hook path must raise HookError even with force=True."""
    _init_git_repo(tmp_path)
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"
    hook_path.mkdir(parents=True, exist_ok=True)

    with pytest.raises(HookError):
        install_pre_commit_hook(tmp_path, force=True)
    with pytest.raises(HookError):
        uninstall_pre_commit_hook(tmp_path, force=True)


def test_missing_command_executable_in_gate4_returns_failed_verdict(tmp_path: Path) -> None:
    """LOGIC-D: Missing lint/test binaries must produce GateVerdict(passed=False), not unhandled FileNotFoundError."""
    _init_git_repo(tmp_path)
    _approve_target_spec(tmp_path, ["app.py"])
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)

    cfg = HarnessConfig(
        commands=[CommandProfile(name="broken", paths=["**/*.py"], lint="nonexistent_linter_bin_xyz_123")]
    )
    verdict = run_all_guards(tmp_path, cfg, staged=True)
    assert verdict.passed is False
    assert "[broken:lint]" in verdict.reason
