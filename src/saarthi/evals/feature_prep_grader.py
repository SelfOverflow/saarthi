import hashlib
import re
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from saarthi.config import HarnessConfig
from saarthi.guards.git_utils import _run_git_text, get_changed_files, get_staged_changes, matches_any
from saarthi.guards.models import GateVerdict
from saarthi.guards.privacy_guard import SECRET_DIFF_PATTERN, _has_redaction_leak, check_gitignore_coverage
from saarthi.privacy import mask_text
from saarthi.specs import extract_frontmatter_status, extract_section_lines, extract_target_files, validate_safe_name

FeaturePrepArtifact = Literal["requirements", "spec", "plan"]
_BULLET_LINE_RE = re.compile(r"^[-*]\s+\S")
_REPO_FILE_BACKTICK_RE = re.compile(r"`((?:src|tests|\.harness)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`")
_MILESTONE_HEADING_RE = re.compile(r"^#{2,3}\s+(?:Milestone(?:\s+(\d+))?\b|M(\d+)\b).*$", re.IGNORECASE)
_MILESTONE_FILE_RE = re.compile(r"`([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.[A-Za-z0-9]+)`")
_RED_STEP_RE = re.compile(r"\b(?:red\b|failing\s+test|write\s+.*test\s+first)", re.IGNORECASE)
_GREEN_STEP_RE = re.compile(r"\b(?:green\b|implement|make\s+.*pass)", re.IGNORECASE)
_SPEC_SECTIONS: tuple[tuple[str, str], ...] = (
    ("Data/API Contracts", r".*?\b(?:data|api|contract|schema|model|interface|architecture)\b"),
    ("Zero-PII / Security Rules", r".*?\b(?:pii|security|privacy|redaction)\b"),
    ("Verification Matrix", r".*?\b(?:verification\s+matrix|verification|test\s+matrix)\b"),
)
_REQ_DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("Actors", r".*?\b(?:actors|personas|users|roles)\b"),
    ("Edge Cases", r".*?\b(?:edge\s+cases|boundary)\b"),
    ("Failure Modes", r".*?\b(?:failure\s+modes|errors|error\s+handling)\b"),
    ("PII / Security Boundaries", r".*?\b(?:pii|security|privacy)\b"),
)


@dataclass(frozen=True)
class MilestoneSpec:
    title: str
    order: int | None
    files: tuple[str, ...]
    has_red_first: bool


def _is_valid_relative_file_path(path: str) -> bool:
    if not path or path.startswith("/") or path.endswith("/") or "\\" in path or any(c in path for c in "*?["):
        return False
    return ".." not in PurePosixPath(path).parts


class FeaturePrepConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    artifacts: list[FeaturePrepArtifact] = Field(min_length=1)
    allowed_new_paths: list[str] = Field(default_factory=list)
    interview_answers: dict[str, str] = Field(default_factory=dict)
    require_target_files_populated: bool = True

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: str) -> str:
        return validate_safe_name(value, label="spec slug")

    @field_validator("allowed_new_paths")
    @classmethod
    def _validate_allowed_new_paths(cls, paths: list[str]) -> list[str]:
        for path in paths:
            if not _is_valid_relative_file_path(path):
                raise ValueError(f"Invalid allowed_new_paths entry: '{path}'")
        return paths


def _is_safe_regular_file(path: Path, root: Path) -> bool:
    try:
        if path.is_symlink() and not path.exists():
            return False
        return path.resolve().is_relative_to(root.resolve()) and path.is_file()
    except OSError:
        return False


def _is_grounded_repo_path(rel_path: str, wt_dir: Path, allowed_new_paths: AbstractSet[str]) -> bool:
    return rel_path in allowed_new_paths or _is_safe_regular_file(wt_dir / rel_path, wt_dir)


def validate_strict_target_files(
    spec_text: str,
    wt_dir: Path,
    *,
    allowed_new_paths: Sequence[str] = (),
    blocked_patterns: Sequence[str] = (),
) -> tuple[list[str], list[str]]:
    """Parse `## Target Files` strictly as bullet points and return (targets, violations)."""
    section_lines = extract_section_lines(spec_text, r"Target Files\b", stop_at_max_level=2)
    if section_lines is None:
        return [], ["[spec-target-files] Missing '## Target Files' section"]
    if not section_lines:
        return [], ["[spec-target-files] '## Target Files' section is empty"]

    violations: list[str] = []
    if any(not _BULLET_LINE_RE.match(line) for line in section_lines):
        violations.append("[spec-target-files] Non-bullet formatting under '## Target Files'")

    targets = extract_target_files(spec_text)
    if not targets:
        return [], [*violations, "[spec-target-files] No target file paths found under '## Target Files'"]

    allowed_set, blocked_list = set(allowed_new_paths), list(blocked_patterns)
    for target in targets:
        if not _is_valid_relative_file_path(target) or (wt_dir / target).is_dir():
            violations.append(f"[spec-target-files] Invalid target file path '{target}'")
        elif blocked_list and matches_any(target, blocked_list):
            violations.append(f"[privacy-blocked] Target file '{target}' matches blocked path policy")
        elif not _is_grounded_repo_path(target, wt_dir, allowed_set):
            violations.append(f"[spec-grounding] Target file '{target}' not found in repo or allowed_new_paths")
    return targets, violations


def _validate_sections(text: str, sections: Sequence[tuple[str, str]], prefix: str, filename: str) -> list[str]:
    return [
        f"[{prefix}] Missing or empty '{label}' section in {filename}"
        for label, pattern in sections
        if not extract_section_lines(text, pattern, stop_at_max_level=2)
    ]


def _validate_spec_artifact(spec_text: str, wt_dir: Path, config: HarnessConfig, prep: FeaturePrepConfig) -> list[str]:
    violations: list[str] = []
    if prep.require_target_files_populated:
        _, target_violations = validate_strict_target_files(
            spec_text, wt_dir, allowed_new_paths=prep.allowed_new_paths, blocked_patterns=config.security.blocked_paths
        )
        violations.extend(target_violations)
    violations.extend(_validate_sections(spec_text, _SPEC_SECTIONS, "spec-sections", "spec.md"))
    return violations


def _validate_requirements_artifact(
    req_text: str, wt_dir: Path, config: HarnessConfig, prep: FeaturePrepConfig
) -> list[str]:
    violations = _validate_sections(req_text, _REQ_DIMENSIONS, "req-sections", "requirements.md")
    allowed_set = set(prep.allowed_new_paths)
    prefix = f"{config.workflow.specs_dir.rstrip('/')}/{prep.slug}/"
    own = {f"{prefix}requirements.md", f"{prefix}spec.md", f"{prefix}plan.md"}
    for match in _REPO_FILE_BACKTICK_RE.finditer(req_text):
        rel = match.group(1)
        if (
            rel not in own
            and ".." not in PurePosixPath(rel).parts
            and not _is_grounded_repo_path(rel, wt_dir, allowed_set)
        ):
            violations.append(f"[req-grounding] Referenced file '{rel}' not found in repo or allowed_new_paths")
    return violations


def _parse_milestones(plan_text: str, spec_targets: AbstractSet[str]) -> list[MilestoneSpec]:
    milestones: list[MilestoneSpec] = []
    title: str | None = None
    order: int | None = None
    body_lines: list[str] = []

    def _flush() -> None:
        if title is None:
            return
        body = "\n".join(body_lines)
        red, green = _RED_STEP_RE.search(body), _GREEN_STEP_RE.search(body)
        seen = list(dict.fromkeys(m.group(1) for m in _MILESTONE_FILE_RE.finditer(body)))
        for token in re.findall(r"`([^`\s]+)`", body):
            if token in spec_targets and token not in seen:
                seen.append(token)
        milestones.append(
            MilestoneSpec(title, order, tuple(seen), bool(red and (not green or red.start() < green.start())))
        )

    for raw_line in plan_text.splitlines():
        heading_match = _MILESTONE_HEADING_RE.match(raw_line.strip())
        if heading_match:
            _flush()
            title = raw_line.strip().lstrip("# ").strip()
            num_str = heading_match.group(1) or heading_match.group(2)
            order = int(num_str) if num_str else None
            body_lines = []
        elif title is not None:
            body_lines.append(raw_line)
    _flush()
    return milestones


def _validate_plan_artifact(plan_text: str, bundle_dir: Path) -> list[str]:
    spec_path = bundle_dir / "spec.md"
    spec_targets = (
        set(extract_target_files(spec_path.read_text(encoding="utf-8", errors="ignore")))
        if _is_safe_regular_file(spec_path, bundle_dir)
        else set()
    )
    milestones = _parse_milestones(plan_text, spec_targets)
    if not milestones:
        return ["[plan-structure] No ordered TDD milestones found in plan.md"]

    violations: list[str] = []
    prev_order: int | None = None
    for m in milestones:
        if m.order is not None:
            if prev_order is not None and m.order <= prev_order:
                violations.append(f"[plan-order] Milestone '{m.title}' is out of order")
            prev_order = m.order
        if not m.has_red_first:
            violations.append(f"[plan-tdd] Milestone '{m.title}' must start with a failing-test/Red step")
        if not (1 <= len(m.files) <= 2):
            violations.append(f"[plan-budget] Milestone '{m.title}' touches {len(m.files)} files (expected 1-2)")
        for filepath in m.files:
            if filepath not in spec_targets:
                violations.append(
                    f"[plan-scope] Milestone '{m.title}' references '{filepath}' outside spec Target Files"
                )
    return violations


def collect_git_paths(wt_dir: Path, *, include_ignored: bool = False) -> set[str]:
    """Return tracked/untracked changed paths in `wt_dir`, optionally including ignored untracked files."""
    paths = set(get_changed_files(wt_dir))
    for change in get_staged_changes(wt_dir):
        paths.add(change.path)
        if change.old_path:
            paths.add(change.old_path)
    if include_ignored:
        ignored = _run_git_text(wt_dir, ["ls-files", "--others", "--ignored", "--exclude-standard"]).splitlines()
        paths.update(p.strip() for p in ignored if p.strip())
    return paths


def _check_bundle_symlinks(wt_dir: Path, specs_dir_rel: str, slug: str) -> tuple[bool, list[str]]:
    violations: list[str] = []
    wt_root = wt_dir.resolve()
    specs_root = wt_dir / specs_dir_rel
    bundle_dir = specs_root / slug
    for ancestor in (wt_dir / ".harness", specs_root, bundle_dir):
        if ancestor.is_symlink() and (not ancestor.exists() or not ancestor.resolve().is_relative_to(wt_root)):
            violations.append(f"[prep-security] Unsafe symlink at '{ancestor.relative_to(wt_dir).as_posix()}'")
            return False, violations
    if bundle_dir.is_dir():
        bundle_root = bundle_dir.resolve()
        for entry in sorted(bundle_dir.rglob("*")):
            if entry.is_symlink() and (not entry.exists() or not entry.resolve().is_relative_to(bundle_root)):
                rel = entry.relative_to(bundle_dir).as_posix()
                violations.append(f"[prep-security] Unsafe or escaping symlink in spec bundle: '{rel}'")
    return True, violations


def _scan_bundle_markdown(bundle_dir: Path) -> list[str]:
    if not bundle_dir.is_dir():
        return []
    violations: list[str] = []
    for md_file in sorted(bundle_dir.rglob("*.md")):
        if not _is_safe_regular_file(md_file, bundle_dir):
            continue
        rel_name = md_file.relative_to(bundle_dir).as_posix()
        text = md_file.read_text(encoding="utf-8", errors="ignore")
        if SECRET_DIFF_PATTERN.search(text):
            violations.append(f"[privacy-secret] Potential hardcoded secret or private key in '{rel_name}'")
        if _has_redaction_leak(text):
            violations.append(f"[privacy-pii] Potential unmasked PII or token pattern in '{rel_name}'")
    return violations


def grade_feature_prep(
    wt_dir: Path,
    config: HarnessConfig,
    prep: FeaturePrepConfig,
    *,
    baseline_hashes: Mapping[str, str] | None = None,
    baseline_blocked: AbstractSet[str] = frozenset(),
    baseline_extra_hashes: Mapping[str, str] | None = None,
    agent_exit_code: int = 0,
) -> GateVerdict:
    """Evaluate all structural, grounding, scope, milestone, and security/PII checks without short-circuiting."""
    violations: list[str] = []
    if agent_exit_code != 0:
        violations.append(f"[agent-exit] Agent exited with non-zero code {agent_exit_code}")

    validate_safe_name(prep.slug, label="spec slug")
    bundle_prefix = f"{PurePosixPath(config.workflow.specs_dir).as_posix().strip('/')}/{prep.slug}/"
    bundle_dir = wt_dir / config.workflow.specs_dir / prep.slug

    bundle_safe, symlink_violations = _check_bundle_symlinks(wt_dir, config.workflow.specs_dir, prep.slug)
    violations.extend(symlink_violations)

    git_paths = collect_git_paths(wt_dir)
    for rel in sorted(git_paths):
        if rel.startswith(bundle_prefix):
            continue
        if baseline_extra_hashes and rel in baseline_extra_hashes:
            target = wt_dir / rel
            if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == baseline_extra_hashes[rel]:
                continue
        violations.append(f"[prep-scope] Modified or created path outside spec bundle: '{rel}'")

    all_paths = git_paths | collect_git_paths(wt_dir, include_ignored=True)
    for rel in sorted(all_paths - set(baseline_blocked)):
        if matches_any(rel, config.security.blocked_paths):
            violations.append(f"[privacy-blocked] Blocked sensitive path touched: '{rel}'")
    if gitignore_err := check_gitignore_coverage(wt_dir):
        violations.append(f"[privacy-gitignore] {gitignore_err}")

    for artifact in prep.artifacts:
        filename = f"{artifact}.md"
        path = bundle_dir / filename
        if path.is_symlink() and not _is_safe_regular_file(path, bundle_dir):
            continue
        if not _is_safe_regular_file(path, bundle_dir):
            violations.append(f"[prep-missing] Missing required artifact '{filename}'")
            continue
        raw_bytes = path.read_bytes()
        text = raw_bytes.decode("utf-8", errors="ignore")
        if not text.strip():
            violations.append(f"[prep-empty] Artifact '{filename}' is empty")
            continue
        if (
            baseline_hashes
            and filename in baseline_hashes
            and hashlib.sha256(raw_bytes).hexdigest() == baseline_hashes[filename]
        ):
            violations.append(f"[prep-unchanged] Artifact '{filename}' was not modified from baseline")

        status = extract_frontmatter_status(text)
        if status == "approved":
            violations.append(f"[prep-status] Artifact '{filename}' has premature 'status: approved'")
        elif status != "draft":
            violations.append(f"[prep-status] Artifact '{filename}' must declare 'status: draft'")

        if artifact == "spec":
            violations.extend(_validate_spec_artifact(text, wt_dir, config, prep))
        elif artifact == "requirements":
            violations.extend(_validate_requirements_artifact(text, wt_dir, config, prep))
        elif artifact == "plan":
            violations.extend(_validate_plan_artifact(text, bundle_dir))

    if bundle_safe:
        violations.extend(_scan_bundle_markdown(bundle_dir))

    return GateVerdict(
        passed=not violations, spec_slug=prep.slug, reason=mask_text("\n".join(violations)) if violations else ""
    )
