import shlex
import subprocess
from fnmatch import fnmatch
from pathlib import Path

from saarthi.config import HarnessConfig
from saarthi.guards.git_utils import get_changed_files, get_diff_stats
from saarthi.guards.models import GateVerdict
from saarthi.guards.privacy_guard import check_privacy_and_logs
from saarthi.specs import get_active_spec

LOCKFILE_PATTERNS = [
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "uv.lock",
    "poetry.lock",
    "Cargo.lock",
    "go.sum",
]


def _matches_any(path: str, patterns: list[str]) -> bool:
    return any(fnmatch(path, pat) or path.startswith(pat.rstrip("/")) for pat in patterns)


def run_all_guards(cwd: Path, config: HarnessConfig) -> GateVerdict:
    """Execute spec-scope, diff-budget, privacy, and path-scoped language checks."""
    changed = get_changed_files(cwd)
    diff_excludes = [*config.workflow.exempt_paths, *LOCKFILE_PATTERNS]
    files_count, lines_count = get_diff_stats(cwd, exclude_patterns=diff_excludes)

    if not changed:
        return GateVerdict(passed=True)

    # Filter out harness metadata and exempt documentation paths
    non_exempt = [
        f for f in changed if not f.startswith(".harness/") and not _matches_any(f, config.workflow.exempt_paths)
    ]

    # 1. Spec & Scope Gate
    active_spec = get_active_spec(cwd / config.workflow.specs_dir)
    spec_slug = active_spec.slug if active_spec else ""

    if non_exempt and config.workflow.require_approved_spec:
        if active_spec is None:
            return GateVerdict(
                passed=False,
                files_changed=files_count,
                lines_changed=lines_count,
                reason="[spec-gate] No approved spec found. Run `saarthi spec new` and `approve` first.",
            )
        if config.workflow.enforce_spec_file_scope and active_spec.target_files:
            allowed = [*active_spec.target_files, f"{config.adversarial.exploit_tests_dir}/**"]
            out_of_scope = [f for f in non_exempt if not _matches_any(f, allowed)]
            if out_of_scope:
                return GateVerdict(
                    passed=False,
                    files_changed=files_count,
                    lines_changed=lines_count,
                    spec_slug=spec_slug,
                    reason=f"[spec-gate] Undeclared files modified: {', '.join(out_of_scope)}",
                )

    # 2. Diff Budget & Protected Paths Gate
    md_cfg = config.skills.minimal_diff
    if files_count > md_cfg.max_files or lines_count > md_cfg.max_lines:
        return GateVerdict(
            passed=False,
            files_changed=files_count,
            lines_changed=lines_count,
            spec_slug=spec_slug,
            reason=(
                f"[minimal-diff] Budget exceeded: {files_count}/{md_cfg.max_files} files, "
                f"{lines_count}/{md_cfg.max_lines} lines."
            ),
        )

    protected_hits = [f for f in changed if _matches_any(f, md_cfg.protected_paths)]
    if protected_hits:
        return GateVerdict(
            passed=False,
            files_changed=files_count,
            lines_changed=lines_count,
            spec_slug=spec_slug,
            reason=f"[minimal-diff] Protected paths modified: {', '.join(protected_hits)}",
        )

    # 3. Zero-PII & Secret Gate
    privacy_err = check_privacy_and_logs(cwd, changed, config.security)
    if privacy_err:
        return GateVerdict(
            passed=False,
            files_changed=files_count,
            lines_changed=lines_count,
            spec_slug=spec_slug,
            reason=privacy_err,
        )

    # 4. Path-Scoped Language Commands (lint & test)
    for profile in config.commands:
        if not any(_matches_any(f, profile.paths) for f in changed):
            continue
        for cmd in (profile.lint, profile.test):
            if not cmd:
                continue
            res = subprocess.run(shlex.split(cmd), cwd=cwd, capture_output=True, text=True)
            if res.returncode != 0:
                details = (res.stdout + "\n" + res.stderr).strip()
                return GateVerdict(
                    passed=False,
                    files_changed=files_count,
                    lines_changed=lines_count,
                    spec_slug=spec_slug,
                    reason=f"[{profile.name}] Command `{cmd}` failed:\n{details}",
                )

    return GateVerdict(
        passed=True,
        files_changed=files_count,
        lines_changed=lines_count,
        spec_slug=spec_slug,
    )
