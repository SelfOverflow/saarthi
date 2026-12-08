import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import HarnessConfig, save_config
from saarthi.guards.privacy_guard import check_gitignore_coverage
from saarthi.hooks import (
    SAARTHI_HOOK_MARKER,
    HookError,
    install_pre_commit_hook,
    resolve_pre_commit_hook_path,
    uninstall_pre_commit_hook,
)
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


def test_resolve_hook_path_fails_outside_git_repo(tmp_path: Path) -> None:
    with pytest.raises(HookError):
        resolve_pre_commit_hook_path(tmp_path)


def test_install_and_uninstall_pre_commit_hook(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)

    hook_path = install_pre_commit_hook(tmp_path)
    assert hook_path == tmp_path / ".git" / "hooks" / "pre-commit"
    assert hook_path.is_file()
    content = hook_path.read_text(encoding="utf-8")
    assert SAARTHI_HOOK_MARKER in content
    assert "exec saarthi verify --staged" in content
    assert hook_path.stat().st_mode & stat.S_IXUSR

    # Re-installing Saarthi-managed hook succeeds idempotently
    assert install_pre_commit_hook(tmp_path) == hook_path

    # Uninstalling removes Saarthi hook; uninstalling again returns None
    assert uninstall_pre_commit_hook(tmp_path) == hook_path
    assert not hook_path.exists()
    assert uninstall_pre_commit_hook(tmp_path) is None


def test_foreign_hook_conflict_and_force(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    hook_path.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")

    with pytest.raises(HookError, match="Saarthi"):
        install_pre_commit_hook(tmp_path)
    with pytest.raises(HookError, match="Saarthi"):
        uninstall_pre_commit_hook(tmp_path)

    # --force overwrites foreign hook, and --force uninstall removes foreign hook
    install_pre_commit_hook(tmp_path, force=True)
    assert SAARTHI_HOOK_MARKER in hook_path.read_text(encoding="utf-8")

    hook_path.write_text("#!/bin/sh\necho custom-again\n", encoding="utf-8")
    removed = uninstall_pre_commit_hook(tmp_path, force=True)
    assert removed == hook_path
    assert not hook_path.exists()


def test_foreign_symlink_hook_conflict(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    hook_path.symlink_to(tmp_path / "nonexistent-target")

    with pytest.raises(HookError):
        install_pre_commit_hook(tmp_path)
    with pytest.raises(HookError):
        uninstall_pre_commit_hook(tmp_path)


def test_resolve_hook_path_respects_worktree_and_core_hooks_path(tmp_path: Path) -> None:
    repo = tmp_path / "main"
    repo.mkdir()
    _init_git_repo(repo)

    # Custom relative core.hooksPath
    subprocess.run(["git", "config", "core.hooksPath", ".githooks"], cwd=repo, check=True)
    assert resolve_pre_commit_hook_path(repo) == repo / ".githooks" / "pre-commit"

    # Custom absolute core.hooksPath
    abs_hooks = tmp_path / "shared-hooks"
    subprocess.run(["git", "config", "core.hooksPath", os.fspath(abs_hooks)], cwd=repo, check=True)
    assert resolve_pre_commit_hook_path(repo) == abs_hooks / "pre-commit"

    # Worktree resolution (unset custom hooksPath first)
    subprocess.run(["git", "config", "--unset", "core.hooksPath"], cwd=repo, check=True)
    wt = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", str(wt), "-b", "wt-branch"], cwd=repo, check=True, capture_output=True)
    installed = install_pre_commit_hook(wt)
    assert installed.exists()
    assert installed.parent.parent.name == "git" or "hooks" in installed.parts


def test_cli_verify_staged_missing_config_and_non_git_repo(tmp_path: Path) -> None:
    res_skip = runner.invoke(app, ["verify", "--staged", "--repo", str(tmp_path)])
    assert res_skip.exit_code == 0

    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    res_nongit = runner.invoke(app, ["verify", "--staged", "--repo", str(tmp_path)])
    assert res_nongit.exit_code == 1


def test_cli_verify_staged_ignores_unstaged_blocks_staged_and_logs_mode(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")

    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="feat", title="Feat")
    bundle.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- `app.py`\n", encoding="utf-8")
    approve_spec(specs_dir, "feat")

    # Stage valid app.py while leaving an undeclared/secret untracked file
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)
    (tmp_path / "unstaged_bad.py").write_text("y = 2\n", encoding="utf-8")

    res_ok = runner.invoke(app, ["verify", "--staged", "--repo", str(tmp_path)])
    assert res_ok.exit_code == 0
    assert "staged" in res_ok.output.lower()

    # Normal verify sees unstaged_bad.py and exits 2
    res_wt = runner.invoke(app, ["verify", "--repo", str(tmp_path)])
    assert res_wt.exit_code == 2

    # Stage a blocked .env path -> exits 2 with privacy-gate
    (tmp_path / ".env").write_text("API_KEY=demo-value\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=tmp_path, check=True)
    res_blocked = runner.invoke(app, ["verify", "--staged", "--repo", str(tmp_path)])
    assert res_blocked.exit_code == 2
    assert "privacy-gate" in res_blocked.output.lower()

    metrics_lines = (tmp_path / ".harness" / "metrics.jsonl").read_text(encoding="utf-8").splitlines()
    modes = [json.loads(ln)["mode"] for ln in metrics_lines]
    assert modes == ["staged", "working_tree", "staged"]

    res_stats = runner.invoke(app, ["stats", "--repo", str(tmp_path)])
    assert res_stats.exit_code == 0
    assert "Total verify runs: 3" in res_stats.output


def test_cli_hook_install_uninstall_and_init_sync_non_interference(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)

    # init and sync must not create or overwrite .git/hooks/pre-commit
    res_init = runner.invoke(app, ["init", "--repo", str(tmp_path)])
    assert res_init.exit_code == 0
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"
    assert not hook_path.exists()

    hook_path.write_text("#!/bin/sh\necho user-hook\n", encoding="utf-8")
    res_sync = runner.invoke(app, ["sync", "--repo", str(tmp_path)])
    assert res_sync.exit_code == 0
    assert "user-hook" in hook_path.read_text(encoding="utf-8")

    # Foreign hook conflict without --force fails (exit 1), succeeds with --force
    res_conflict = runner.invoke(app, ["hook", "install", "--repo", str(tmp_path)])
    assert res_conflict.exit_code == 1

    res_install = runner.invoke(app, ["hook", "install", "--repo", str(tmp_path), "--force"])
    assert res_install.exit_code == 0
    assert SAARTHI_HOOK_MARKER in hook_path.read_text(encoding="utf-8")

    res_uninstall = runner.invoke(app, ["hook", "uninstall", "--repo", str(tmp_path)])
    assert res_uninstall.exit_code == 0
    assert not hook_path.exists()

    # Uninstalling when absent succeeds cleanly
    res_missing = runner.invoke(app, ["hook", "uninstall", "--repo", str(tmp_path)])
    assert res_missing.exit_code == 0


def test_live_git_commit_with_installed_saarthi_hook(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    assert check_gitignore_coverage(tmp_path) is None
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="feat", title="Feat")
    bundle.spec.write_text("---\nstatus: approved\n---\n## Target Files\n- `allowed.py`\n", encoding="utf-8")
    approve_spec(specs_dir, "feat")

    res_install = runner.invoke(app, ["hook", "install", "--repo", str(tmp_path)])
    assert res_install.exit_code == 0

    env = os.environ.copy()
    env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"

    # Undeclared staged file aborts git commit
    (tmp_path / "bad.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "bad.py"], cwd=tmp_path, check=True)
    commit_fail = subprocess.run(
        ["git", "commit", "-m", "should fail"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert commit_fail.returncode != 0

    # Valid staged file commits cleanly even with dirty unstaged file present
    subprocess.run(["git", "reset", "HEAD", "bad.py"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "allowed.py").write_text("ok = True\n", encoding="utf-8")
    subprocess.run(["git", "add", "allowed.py"], cwd=tmp_path, check=True)
    commit_ok = subprocess.run(
        ["git", "commit", "-m", "valid staged"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert commit_ok.returncode == 0, commit_ok.stderr
