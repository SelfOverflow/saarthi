import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


class GitRepoError(RuntimeError):
    """Raised when Git repository checks or index commands fail."""


@dataclass(frozen=True)
class StagedChange:
    """Represents a single staged entry in the Git index."""

    path: str
    status: str
    old_path: str | None = None


def matches_any(path: str, patterns: list[str]) -> bool:
    """Return True if a POSIX path matches any glob or trailing-slash prefix pattern."""
    posix = PurePosixPath(path)
    for pat in patterns:
        if pat.endswith("/") and path.startswith(pat):
            return True
        if posix.full_match(pat):
            return True
        pat_name = PurePosixPath(pat).name
        if "." not in pat_name.lstrip(".") and any(p.full_match(pat) for p in posix.parents if p.parts):
            return True
    return False


def _is_excluded(filepath: str, excludes: list[str]) -> bool:
    return filepath.startswith(".harness/") or matches_any(filepath, excludes)


def ensure_git_repo(cwd: Path) -> None:
    """Verify `cwd` is inside a Git working tree, raising `GitRepoError` otherwise."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitRepoError("git executable not found.") from exc
    if proc.returncode != 0 or proc.stdout.strip().lower() != "true":
        raise GitRepoError(f"Not a Git repository: {cwd}")


def _run_git_bytes(cwd: Path, args: list[str]) -> bytes:
    ensure_git_repo(cwd)
    try:
        proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=False)
    except FileNotFoundError as exc:
        raise GitRepoError("git executable not found.") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="ignore").strip()
        raise GitRepoError(err or f"git {' '.join(args)} failed with exit code {proc.returncode}")
    return proc.stdout


def _run_git_text(cwd: Path, args: list[str]) -> str:
    return _run_git_bytes(cwd, args).decode("utf-8", errors="surrogateescape")


def get_changed_files(cwd: Path) -> list[str]:
    """Return all tracked modified/staged files plus untracked non-ignored files."""
    # -z: raw (unquoted) names for non-ASCII paths; --no-renames: list a moved file's old path too.
    tracked = _run_git_text(cwd, ["diff", "--name-only", "-z", "--no-renames", "HEAD"]).split("\0")
    untracked = _run_git_text(cwd, ["ls-files", "-z", "--others", "--exclude-standard"]).split("\0")
    return sorted({f for f in [*tracked, *untracked] if f})


def get_diff_stats(cwd: Path, exclude_patterns: list[str] | None = None) -> tuple[int, int]:
    """Return (files_changed, added_plus_deleted_lines) against HEAD, excluding exempt/lock files."""
    excludes = exclude_patterns or []
    stat = _run_git_text(cwd, ["diff", "--numstat", "HEAD"]).strip()
    seen: set[str] = set()
    total_lines = 0
    for row in stat.splitlines():
        if not row.strip():
            continue
        added, deleted, filepath = row.split("\t", maxsplit=2)
        if _is_excluded(filepath, excludes):
            continue
        seen.add(filepath)
        if added.isdigit() and deleted.isdigit():
            total_lines += int(added) + int(deleted)

    untracked = _run_git_text(cwd, ["ls-files", "--others", "--exclude-standard"]).splitlines()
    for raw_path in untracked:
        filepath = raw_path.strip()
        if not filepath or filepath in seen or _is_excluded(filepath, excludes):
            continue
        seen.add(filepath)
        full_path = cwd / filepath
        if full_path.is_file() and not full_path.is_symlink():
            try:
                total_lines += len(full_path.read_text(encoding="utf-8", errors="ignore").splitlines())
            except OSError:
                continue

    return len(seen), total_lines


def get_staged_changes(cwd: Path) -> list[StagedChange]:
    """Return all changes currently staged in the Git index (supports unborn HEAD and renames)."""
    raw = _run_git_bytes(cwd, ["diff", "--cached", "--name-status", "-z"])
    tokens = [tok.decode("utf-8", errors="surrogateescape") for tok in raw.split(b"\x00")]
    changes: list[StagedChange] = []
    i = 0
    while i < len(tokens):
        status = tokens[i]
        if not status:
            i += 1
            continue
        kind = status[0]
        if kind in {"R", "C"}:
            if i + 2 >= len(tokens):
                break
            changes.append(StagedChange(path=tokens[i + 2], status=kind, old_path=tokens[i + 1]))
            i += 3
        else:
            if i + 1 >= len(tokens):
                break
            changes.append(StagedChange(path=tokens[i + 1], status=kind))
            i += 2
    return changes


def get_staged_files(cwd: Path) -> list[str]:
    """Return sorted staged destination paths currently in the Git index."""
    return sorted({change.path for change in get_staged_changes(cwd)})


def get_staged_diff_stats(cwd: Path, exclude_patterns: list[str] | None = None) -> tuple[int, int]:
    """Return (files_changed, added_plus_deleted_lines) for staged changes only."""
    excludes = exclude_patterns or []
    raw = _run_git_bytes(cwd, ["diff", "--cached", "--numstat", "-z"])
    tokens = [tok.decode("utf-8", errors="surrogateescape") for tok in raw.split(b"\x00")]
    seen: set[str] = set()
    total_lines = 0
    i = 0
    while i < len(tokens):
        row = tokens[i]
        if not row:
            i += 1
            continue
        added, deleted, rest = row.split("\t", maxsplit=2)
        if rest == "":
            if i + 2 >= len(tokens):
                break
            filepath = tokens[i + 2]
            i += 3
        else:
            filepath = rest
            i += 1
        if _is_excluded(filepath, excludes):
            continue
        seen.add(filepath)
        if added.isdigit() and deleted.isdigit():
            total_lines += int(added) + int(deleted)
    return len(seen), total_lines


def read_staged_blob(cwd: Path, rel_path: str) -> bytes | None:
    """Read raw staged blob bytes for `rel_path` from the Git index, or None if unavailable."""
    ensure_git_repo(cwd)
    try:
        proc = subprocess.run(["git", "show", f":0:{rel_path}"], cwd=cwd, capture_output=True, check=False)
    except FileNotFoundError as exc:
        raise GitRepoError("git executable not found.") from exc
    if proc.returncode != 0:
        return None
    return proc.stdout
