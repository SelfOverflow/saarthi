import subprocess
from pathlib import Path


def get_changed_files(cwd: Path) -> list[str]:
    """Return all tracked modified/staged files plus untracked non-ignored files."""
    tracked = subprocess.check_output(
        ["git", "diff", "--name-only", "HEAD"], cwd=cwd, text=True
    ).splitlines()
    untracked = subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard"], cwd=cwd, text=True
    ).splitlines()
    return sorted({f.strip() for f in [*tracked, *untracked] if f.strip()})


def get_diff_stats(cwd: Path) -> tuple[int, int]:
    """Return (files_changed, added_plus_deleted_lines) against HEAD."""
    stat = subprocess.check_output(["git", "diff", "--numstat", "HEAD"], cwd=cwd, text=True).strip()
    if not stat:
        return 0, 0
    files = stat.splitlines()
    total_lines = 0
    for row in files:
        added, deleted, _ = row.split("\t")
        if added.isdigit() and deleted.isdigit():
            total_lines += int(added) + int(deleted)
    return len(files), total_lines
