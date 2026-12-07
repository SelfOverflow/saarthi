import subprocess
from fnmatch import fnmatch
from pathlib import Path


def get_changed_files(cwd: Path) -> list[str]:
    """Return all tracked modified/staged files plus untracked non-ignored files."""
    tracked = subprocess.check_output(["git", "diff", "--name-only", "HEAD"], cwd=cwd, text=True).splitlines()
    untracked = subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard"], cwd=cwd, text=True
    ).splitlines()
    return sorted({f.strip() for f in [*tracked, *untracked] if f.strip()})


def get_diff_stats(cwd: Path, exclude_patterns: list[str] | None = None) -> tuple[int, int]:
    """Return (files_changed, added_plus_deleted_lines) against HEAD, excluding exempt/lock files."""
    excludes = exclude_patterns or []

    def _is_excluded(filepath: str) -> bool:
        return filepath.startswith(".harness/") or any(
            fnmatch(filepath, pat) or filepath.startswith(pat.rstrip("/")) for pat in excludes
        )

    stat = subprocess.check_output(["git", "diff", "--numstat", "HEAD"], cwd=cwd, text=True).strip()
    seen: set[str] = set()
    total_lines = 0
    for row in stat.splitlines():
        if not row.strip():
            continue
        added, deleted, filepath = row.split("\t", maxsplit=2)
        if _is_excluded(filepath):
            continue
        seen.add(filepath)
        if added.isdigit() and deleted.isdigit():
            total_lines += int(added) + int(deleted)

    untracked = subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard"], cwd=cwd, text=True
    ).splitlines()
    for raw_path in untracked:
        filepath = raw_path.strip()
        if not filepath or filepath in seen or _is_excluded(filepath):
            continue
        seen.add(filepath)
        full_path = cwd / filepath
        if full_path.is_file():
            total_lines += len(full_path.read_text(encoding="utf-8", errors="ignore").splitlines())

    return len(seen), total_lines


