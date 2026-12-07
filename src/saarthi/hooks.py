import os
import stat
import subprocess
from pathlib import Path

from saarthi.guards.git_utils import GitRepoError, ensure_git_repo

SAARTHI_HOOK_MARKER = "# saarthi-managed: pre-commit"

PRE_COMMIT_HOOK_SCRIPT = (
    "#!/usr/bin/env sh\n"
    f"{SAARTHI_HOOK_MARKER}\n"
    "set -eu\n"
    "exec saarthi verify --staged\n"
)


class HookError(RuntimeError):
    """Raised when Git hook resolution or management fails."""


def _is_saarthi_managed_hook(hook_path: Path) -> bool:
    """Return True if `hook_path` is a regular Saarthi-managed hook file."""
    if hook_path.is_symlink() or not hook_path.is_file():
        return False
    try:
        lines = hook_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return False
    return any(line.strip() == SAARTHI_HOOK_MARKER for line in lines)


def resolve_pre_commit_hook_path(repo_root: Path) -> Path:
    """Resolve the pre-commit hook path via Git, respecting worktrees and core.hooksPath."""
    try:
        ensure_git_repo(repo_root)
        proc = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks/pre-commit"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except (GitRepoError, FileNotFoundError) as exc:
        raise HookError(str(exc)) from exc

    if proc.returncode != 0 or not proc.stdout.strip():
        err = proc.stderr.strip() or f"Failed to resolve Git pre-commit hook path in {repo_root}"
        raise HookError(err)

    candidate = Path(proc.stdout.strip())
    return candidate if candidate.is_absolute() else (repo_root / candidate)


def install_pre_commit_hook(repo_root: Path, *, force: bool = False) -> Path:
    """Install the Saarthi pre-commit hook, refusing to overwrite foreign hooks unless `force=True`."""
    hook_path = resolve_pre_commit_hook_path(repo_root)
    if hook_path.is_dir() and not hook_path.is_symlink():
        raise HookError(f"Cannot install hook: {hook_path} is a directory.")

    exists = hook_path.exists() or hook_path.is_symlink()
    if exists and not _is_saarthi_managed_hook(hook_path) and not force:
        raise HookError(
            f"Existing pre-commit hook at {hook_path} is not managed by Saarthi. Re-run with --force to overwrite."
        )
    try:
        if hook_path.is_symlink():
            hook_path.unlink()
        hook_path.parent.mkdir(parents=True, exist_ok=True)
        hook_path.write_text(PRE_COMMIT_HOOK_SCRIPT, encoding="utf-8")
        exec_bits = (
            stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH
        )
        hook_path.chmod(hook_path.stat().st_mode | exec_bits)
    except OSError as exc:
        raise HookError(f"Failed to install pre-commit hook at {hook_path}: {exc}") from exc
    return hook_path


def uninstall_pre_commit_hook(repo_root: Path, *, force: bool = False) -> Path | None:
    """Uninstall the Saarthi pre-commit hook if present; refuse foreign hooks unless `force=True`."""
    hook_path = resolve_pre_commit_hook_path(repo_root)
    if hook_path.is_dir() and not hook_path.is_symlink():
        raise HookError(f"Cannot uninstall hook: {hook_path} is a directory.")
    if not hook_path.exists() and not hook_path.is_symlink():
        return None
    if not _is_saarthi_managed_hook(hook_path) and not force:
        raise HookError(
            f"Pre-commit hook at {hook_path} is not managed by Saarthi. Re-run with --force to remove."
        )
    try:
        os.unlink(hook_path)
    except OSError as exc:
        raise HookError(f"Failed to remove pre-commit hook at {hook_path}: {exc}") from exc
    return hook_path
