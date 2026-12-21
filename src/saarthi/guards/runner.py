import os
import shlex
import subprocess
from pathlib import Path

from saarthi.config import HarnessConfig
from saarthi.guards.git_utils import (
    StagedChange,
    get_changed_files,
    get_diff_stats,
    get_staged_changes,
    get_staged_diff_stats,
    matches_any,
)
from saarthi.guards.models import GateVerdict
from saarthi.guards.privacy_guard import check_privacy_and_logs
from saarthi.privacy import mask_text
from saarthi.specs import (
    ActiveSpec,
    get_active_spec,
    has_dirty_draft_bundle,
    validate_spec_target_files,
    validate_target_file_entries,
)

_GIT_HOOK_ENV_VARS = frozenset(
    {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_PREFIX",
    }
)


def _fail(files_count: int, lines_count: int, reason: str, spec_slug: str = "") -> GateVerdict:
    return GateVerdict(
        passed=False,
        files_changed=files_count,
        lines_changed=lines_count,
        spec_slug=spec_slug,
        reason=mask_text(reason),
    )


def _validate_active_spec_targets(cwd: Path, active_spec: ActiveSpec, config: HarnessConfig) -> str | None:
    spec_path = active_spec.spec_path
    try:
        if spec_path.is_symlink() and not spec_path.exists():
            return "[spec-gate] Unable to read active spec.md."
        if not spec_path.is_file() or not spec_path.resolve().is_relative_to(cwd.resolve()):
            return "[spec-gate] Unable to read active spec.md."
        spec_text = spec_path.read_text(encoding="utf-8")
    except OSError, RuntimeError, UnicodeDecodeError:
        return "[spec-gate] Unable to read active spec.md."

    blocked = config.security.blocked_paths
    protected = config.skills.minimal_diff.protected_paths
    result = validate_spec_target_files(
        spec_text,
        repo_root=cwd,
        blocked_paths=blocked,
        protected_paths=protected,
    )
    spec_targets = set(result.targets)
    extra_targets = [t for t in active_spec.target_files if t not in spec_targets]
    extra_violations = (
        validate_target_file_entries(
            extra_targets,
            repo_root=cwd,
            blocked_paths=blocked,
            protected_paths=protected,
        )
        if extra_targets
        else ()
    )
    violations = (*result.violations, *extra_violations)
    return "\n".join(violations) if violations else None


def run_all_guards(cwd: Path, config: HarnessConfig, *, staged: bool = False, stop_hook: bool = False) -> GateVerdict:
    """Execute spec-scope, diff-budget, privacy, and path-scoped language checks."""
    exempt = config.workflow.exempt_paths
    staged_changes: list[StagedChange] | None = None

    if staged:
        staged_changes = get_staged_changes(cwd)
        if not staged_changes:
            return GateVerdict(passed=True)
        changed = sorted({c.path for c in staged_changes})
        touched_paths = sorted({p for c in staged_changes for p in (c.path, c.old_path) if p})
        files_count, lines_count = get_staged_diff_stats(cwd, exclude_patterns=exempt)

        # 0. Hard-Block security.blocked_paths regardless of exempt_paths or spec Target Files
        blocked = [
            c.path for c in staged_changes if c.status != "D" and matches_any(c.path, config.security.blocked_paths)
        ]
        if blocked:
            return _fail(
                files_count,
                lines_count,
                f"[privacy-gate] Blocked sensitive paths cannot be staged: {', '.join(blocked)}",
            )
    else:
        changed = get_changed_files(cwd)
        if not changed:
            return GateVerdict(passed=True)
        touched_paths = changed
        files_count, lines_count = get_diff_stats(cwd, exclude_patterns=exempt)

    non_exempt_paths: set[str] = {f for f in changed if not f.startswith(".harness/") and not matches_any(f, exempt)}
    if staged_changes:
        for change in staged_changes:
            if (
                change.old_path
                and not change.old_path.startswith(".harness/")
                and not matches_any(change.old_path, exempt)
                and (change.path.startswith(".harness/") or matches_any(change.path, exempt))
            ):
                non_exempt_paths.add(change.old_path)
    non_exempt = sorted(non_exempt_paths)

    # 1. Spec & Scope Gate
    drafting = stop_hook and not staged and has_dirty_draft_bundle(cwd, config.workflow.specs_dir, changed)
    active_spec = None if drafting else get_active_spec(cwd / config.workflow.specs_dir)
    if non_exempt and config.workflow.require_approved_spec and active_spec is None and not drafting:
        return _fail(
            files_count,
            lines_count,
            "[spec-gate] No approved spec found. Create and approve a spec via `saarthi spec` first.",
        )

    spec_slug = active_spec.slug if active_spec else ""

    if active_spec is not None:
        spec_target_err = _validate_active_spec_targets(cwd, active_spec, config)
        if spec_target_err:
            return _fail(files_count, lines_count, spec_target_err, spec_slug=spec_slug)

    if non_exempt and active_spec and config.workflow.enforce_spec_file_scope:
        undeclared = [f for f in non_exempt if not matches_any(f, active_spec.target_files)]
        if undeclared:
            return _fail(
                files_count,
                lines_count,
                f"[spec-gate] Undeclared files modified: {', '.join(undeclared)}",
                spec_slug=spec_slug,
            )

    # 2. Minimal-Diff & Protected-Paths Gate
    protected = [f for f in touched_paths if matches_any(f, config.skills.minimal_diff.protected_paths)]
    if protected:
        return _fail(
            files_count,
            lines_count,
            f"[minimal-diff] Protected paths cannot be modified: {', '.join(protected)}",
            spec_slug=spec_slug,
        )

    if files_count > config.skills.minimal_diff.max_files:
        return _fail(
            files_count,
            lines_count,
            f"[minimal-diff] Modified {files_count} files (limit: {config.skills.minimal_diff.max_files}).",
            spec_slug=spec_slug,
        )

    if lines_count > config.skills.minimal_diff.max_lines:
        return _fail(
            files_count,
            lines_count,
            f"[minimal-diff] Changed {lines_count} lines (limit: {config.skills.minimal_diff.max_lines}).",
            spec_slug=spec_slug,
        )

    # 3. Zero-PII & Secrets Gate (AST + Regex + Log Scan)
    privacy_err = check_privacy_and_logs(
        cwd,
        changed,
        config.security,
        staged=staged,
        staged_changes=staged_changes,
    )
    if privacy_err:
        return _fail(files_count, lines_count, privacy_err, spec_slug=spec_slug)

    # 4. Path-Scoped Polyglot Language Lint & Test Gates
    run_lint = config.hooks.pre_commit.run_lint if staged else True
    run_tests = config.hooks.pre_commit.run_tests if staged else True
    cmd_env = {k: v for k, v in os.environ.items() if k not in _GIT_HOOK_ENV_VARS}

    for profile in config.commands:
        if not any(matches_any(f, profile.paths) for f in touched_paths):
            continue
        checks = (
            ("lint", profile.lint if run_lint else None),
            ("test", profile.test if run_tests else None),
        )
        for label, cmd_str in checks:
            if not cmd_str:
                continue
            try:
                argv = shlex.split(cmd_str)
                proc = subprocess.run(
                    argv,
                    cwd=cwd,
                    env=cmd_env,
                    capture_output=True,
                    text=True,
                )
            except (ValueError, OSError) as exc:
                return _fail(
                    files_count,
                    lines_count,
                    f"[{profile.name}:{label}] Failed to execute command: {exc}",
                    spec_slug=spec_slug,
                )
            if proc.returncode != 0:
                output = (proc.stdout + "\n" + proc.stderr).strip()
                snippet = output[-600:] if len(output) > 600 else output
                return _fail(
                    files_count,
                    lines_count,
                    f"[{profile.name}:{label}] Failed (exit {proc.returncode}):\n{snippet}",
                    spec_slug=spec_slug,
                )

    return GateVerdict(
        passed=True,
        files_changed=files_count,
        lines_changed=lines_count,
        spec_slug=spec_slug,
    )
