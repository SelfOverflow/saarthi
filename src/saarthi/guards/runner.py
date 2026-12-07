import shlex
import subprocess
from fnmatch import fnmatch
from pathlib import Path

from saarthi.config import HarnessConfig
from saarthi.guards.git_utils import get_changed_files, get_diff_stats
from saarthi.guards.models import GateVerdict
from saarthi.guards.privacy_guard import check_privacy_and_logs
from saarthi.specs import get_active_spec


def _matches_any(path: str, patterns: list[str]) -> bool:
    return any(
        fnmatch(path, pat) or path.startswith(pat.rstrip("/"))
        for pat in patterns
    )


def run_all_guards(cwd: Path, config: HarnessConfig) -> GateVerdict:
    """Execute spec-scope, diff-budget, privacy, and path-scoped language checks."""
    changed = get_changed_files(cwd)
    exempt = config.workflow.exempt_paths
    files_count, lines_count = get_diff_stats(cwd, exclude_patterns=exempt)

    if not changed:
        return GateVerdict(passed=True)

    non_exempt = [
        f
        for f in changed
        if not f.startswith(".harness/") and not _matches_any(f, exempt)
    ]

    # 1. Spec & Scope Gate
    active_spec = get_active_spec(cwd / config.workflow.specs_dir)
    if non_exempt and config.workflow.require_approved_spec and active_spec is None:
        return GateVerdict(
            passed=False,
            files_changed=files_count,
            lines_changed=lines_count,
            reason="[spec-gate] No approved spec found. Create and approve a spec via `saarthi spec` first.",
        )

    spec_slug = active_spec.slug if active_spec else ""

    if non_exempt and active_spec and config.workflow.enforce_spec_file_scope:
        undeclared = [
            f for f in non_exempt if not _matches_any(f, active_spec.target_files)
        ]
        if undeclared:
            return GateVerdict(
                passed=False,
                files_changed=files_count,
                lines_changed=lines_count,
                spec_slug=spec_slug if spec_slug else '',
                reason=f"[spec-gate] Undeclared files modified: {', '.join(undeclared)}",
            )

    # 2. Minimal-Diff & Protected-Paths Gate
    protected = [
        f for f in changed if _matches_any(f, config.skills.minimal_diff.protected_paths)
    ]
    if protected:
        return GateVerdict(
            passed=False,
            files_changed=files_count,
            lines_changed=lines_count,
            spec_slug=spec_slug,
            reason=f"[minimal-diff] Protected paths cannot be modified: {', '.join(protected)}",
        )

    if files_count > config.skills.minimal_diff.max_files:
        return GateVerdict(
            passed=False,
            files_changed=files_count,
            lines_changed=lines_count,
            spec_slug=spec_slug,
            reason=f"[minimal-diff] Modified {files_count} files (limit: {config.skills.minimal_diff.max_files}).",
        )

    if lines_count > config.skills.minimal_diff.max_lines:
        return GateVerdict(
            passed=False,
            files_changed=files_count,
            lines_changed=lines_count,
            spec_slug=spec_slug,
            reason=f"[minimal-diff] Changed {lines_count} lines (limit: {config.skills.minimal_diff.max_lines}).",
        )

    # 3. Zero-PII & Secrets Gate (AST + Regex + Log Scan)
    privacy_err = check_privacy_and_logs(cwd, changed, config.security)
    if privacy_err:
        return GateVerdict(
            passed=False,
            files_changed=files_count,
            lines_changed=lines_count,
            spec_slug=spec_slug,
            reason=f"[privacy-gate] {privacy_err}",
        )

    # 4. Path-Scoped Polyglot Language Lint & Test Gates
    for profile in config.commands:
        if not any(_matches_any(f, profile.paths) for f in changed):
            continue
        for label, cmd_str in (("lint", profile.lint), ("test", profile.test)):
            if not cmd_str:
                continue
            proc = subprocess.run(
                shlex.split(cmd_str),
                cwd=cwd,
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                output = (proc.stdout + "\n" + proc.stderr).strip()
                snippet = output[-600:] if len(output) > 600 else output
                return GateVerdict(
                    passed=False,
                    files_changed=files_count,
                    lines_changed=lines_count,
                    spec_slug=spec_slug,
                    reason=f"[{profile.name}:{label}] Failed (exit {proc.returncode}):\n{snippet}",
                )

    return GateVerdict(
        passed=True,
        files_changed=files_count,
        lines_changed=lines_count,
        spec_slug=spec_slug,
    )
