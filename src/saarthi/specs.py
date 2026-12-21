import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from saarthi.config import MinimalDiffConfig, SecurityConfig
from saarthi.guards.git_utils import matches_any
from saarthi.privacy import mask_text

SAFE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_PLACEHOLDER_EXACT = frozenset({"...", "todo", "tbd", "placeholder", "none", "n/a"})
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class SpecError(ValueError):
    """Raised when a spec/skill identifier is invalid or a spec bundle is missing."""


def validate_safe_name(value: str, *, label: str = "identifier") -> str:
    """Validate that a spec or skill identifier is safe and non-traversing."""
    if not SAFE_NAME_PATTERN.fullmatch(value):
        raise SpecError(f"Invalid {label} '{value}': use letters, digits, '-' or '_' starting with a letter or digit.")
    return value


def _resolve_bundle_dir(specs_dir: Path, slug: str) -> Path:
    validate_safe_name(slug, label="spec slug")
    bundle_dir = specs_dir / slug
    if bundle_dir.resolve().parent != specs_dir.resolve():
        raise SpecError(f"Spec path escapes specs directory: {slug}")
    return bundle_dir


@dataclass(frozen=True)
class SpecBundle:
    slug: str
    requirements: Path
    spec: Path
    plan: Path
    created_files: tuple[str, ...] = ()
    existing_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActiveSpec:
    slug: str
    spec_path: Path
    target_files: list[str]
    status: str


@dataclass(frozen=True)
class TargetFilesValidationResult:
    """Result of validating a spec's `## Target Files` entries and policies."""

    targets: tuple[str, ...]
    violations: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.violations


def _is_placeholder(entry: str) -> bool:
    stripped = entry.strip()
    lowered = stripped.lower()
    return "<" in stripped or ">" in stripped or lowered in _PLACEHOLDER_EXACT or lowered.startswith("path/to/")


def _is_unsafe_posix_path(entry: str) -> bool:
    if not entry or not entry.strip():
        return True
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in entry):
        return True
    if "\\" in entry or entry.startswith("/") or PurePosixPath(entry).is_absolute() or _WINDOWS_DRIVE_RE.match(entry):
        return True
    return entry in {".", ".."} or ".." in entry.split("/") or ".." in PurePosixPath(entry).parts


def _check_symlink_safety(entry: str, repo_root: Path) -> str | None:
    try:
        root_resolved = repo_root.resolve()
        candidate = repo_root
        has_glob = False
        for part in entry.split("/"):
            if not part or part == ".":
                continue
            if any(ch in part for ch in "*?["):
                has_glob = True
                break
            candidate = candidate / part
            if candidate.is_symlink() and not candidate.exists():
                return f"[spec-gate] Target path references broken symlink in '## Target Files': '{entry}'"
            if (candidate.exists() or candidate.is_symlink()) and not candidate.resolve().is_relative_to(root_resolved):
                return f"[spec-gate] Target path escapes repository root via symlink: '{entry}'"
        if not has_glob and not (repo_root / entry).resolve().is_relative_to(root_resolved):
            return f"[spec-gate] Target path escapes repository root via symlink: '{entry}'"
    except OSError, RuntimeError:
        return f"[spec-gate] Invalid or unresolvable target path in '## Target Files': '{entry}'"
    return None


def _check_path_policy(
    entry: str,
    repo_root: Path | None,
    blocked_list: list[str],
    protected_list: list[str],
) -> str | None:
    probe_target = entry.rstrip("/")
    candidates = [probe_target] if probe_target else [entry]
    is_dir = entry.endswith("/")
    if not is_dir and repo_root is not None and probe_target:
        try:
            is_dir = (repo_root / probe_target).is_dir()
        except OSError, RuntimeError:
            return f"[spec-gate] Invalid or unresolvable target path in '## Target Files': '{entry}'"
    if is_dir and probe_target:
        candidates.append(f"{probe_target}/__probe__")

    if blocked_list and any(matches_any(cand, blocked_list) for cand in candidates):
        return f"[privacy-gate] Target path matches blocked security policy: '{entry}'"
    if protected_list and any(matches_any(cand, protected_list) for cand in candidates):
        return f"[spec-gate] Target path matches protected path policy: '{entry}'"
    return None


def validate_target_file_entries(
    targets: Sequence[str],
    *,
    repo_root: Path | None = None,
    blocked_paths: Sequence[str] | None = None,
    protected_paths: Sequence[str] | None = None,
) -> tuple[str, ...]:
    """Validate extracted target file entries and return masked gate-tagged violation strings."""
    blocked_list = list(SecurityConfig().blocked_paths if blocked_paths is None else blocked_paths)
    protected_list = list(MinimalDiffConfig().protected_paths if protected_paths is None else protected_paths)
    violations: list[str] = []
    for entry in targets:
        if _is_placeholder(entry):
            msg: str | None = f"[spec-gate] Unreplaced placeholder in '## Target Files': '{entry}'"
        elif _is_unsafe_posix_path(entry):
            msg = f"[spec-gate] Unsafe or invalid target path in '## Target Files': '{entry}'"
        else:
            msg = _check_symlink_safety(entry, repo_root) if repo_root is not None else None
            if msg is None:
                msg = _check_path_policy(entry, repo_root, blocked_list, protected_list)
        if msg is not None:
            violations.append(mask_text(msg))
    return tuple(violations)


def validate_spec_target_files(
    spec_text: str,
    *,
    repo_root: Path | None = None,
    blocked_paths: Sequence[str] | None = None,
    protected_paths: Sequence[str] | None = None,
) -> TargetFilesValidationResult:
    """Validate `## Target Files` presence, non-emptiness, placeholders, and path/security policies."""
    section_lines = extract_section_lines(spec_text, r"Target Files\b", stop_at_max_level=2)
    if section_lines is None:
        return TargetFilesValidationResult(
            targets=(),
            violations=("[spec-gate] Missing '## Target Files' section in spec.md.",),
        )
    targets = tuple(extract_target_files(spec_text))
    if not targets:
        return TargetFilesValidationResult(
            targets=(),
            violations=("[spec-gate] '## Target Files' section in spec.md must declare at least one target entry.",),
        )
    violations = validate_target_file_entries(
        targets,
        repo_root=repo_root,
        blocked_paths=blocked_paths,
        protected_paths=protected_paths,
    )
    return TargetFilesValidationResult(targets=targets, violations=violations)


def extract_target_files(markdown_text: str) -> list[str]:
    """Extract file paths from bullet lists or Markdown tables under `Target Files`."""
    targets: list[str] = []
    in_section = False

    for line in markdown_text.splitlines():
        stripped = line.strip()
        if re.match(r"^#{2,3}\s+Target Files\b", stripped, re.IGNORECASE):
            in_section = True
            continue
        if in_section and stripped.startswith("#"):
            break
        if not in_section or not stripped:
            continue

        # 1. Markdown table rows: e.g. "| 1 | `package.json` | modify | ... |"
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
                continue
            for cell in cells:
                if cell.lower() in {"#", "path", "file", "target", "action", "purpose"}:
                    break
                tick_match = re.search(r"`([^`]+)`", cell)
                if tick_match:
                    targets.append(tick_match.group(1).strip())
                    break
                if "/" in cell or re.fullmatch(r"[\w.-]+\.[a-zA-Z0-9]+", cell):
                    targets.append(cell.strip())
                    break
            continue

        # 2. Bullet list rows: e.g. "- `package.json` — description"
        if stripped.startswith(("-", "*")):
            item = stripped.lstrip("-* ").strip()
            path_part = re.split(r"\s+[—–-]\s+|\s+\(", item, maxsplit=1)[0].strip("` ")
            if path_part:
                targets.append(path_part)

    return targets


_extract_target_files = extract_target_files


def extract_frontmatter_status(markdown_text: str) -> str | None:
    """Extract lowercased `status` from closed leading YAML frontmatter, or None."""
    lines = [ln.strip() for ln in markdown_text.splitlines()]
    if not lines or lines[0] != "---":
        return None
    status_value: str | None = None
    for line in lines[1:]:
        if line == "---":
            return status_value
        match = re.match(r"^status:\s*(.+?)\s*$", line, re.IGNORECASE)
        if match:
            status_value = match.group(1).strip().strip("'\"").lower() or None
    return None


def extract_section_lines(
    markdown_text: str,
    heading_pattern: str,
    *,
    stop_at_max_level: int = 2,
) -> list[str] | None:
    """Return non-empty body lines under a matching heading, or None if the heading is absent."""
    heading_rx = re.compile(rf"^#{{2,3}}\s+{heading_pattern}", re.IGNORECASE)
    in_section = False
    in_fence = False
    collected: list[str] = []

    for raw_line in markdown_text.splitlines():
        stripped = raw_line.strip()
        if not in_section:
            if heading_rx.match(stripped):
                in_section = True
            continue
        if stripped.startswith("```"):
            in_fence = not in_fence
            collected.append(stripped)
            continue
        if not in_fence:
            heading_match = re.match(r"^(#{1,6})(?:\s|$)", stripped)
            if heading_match and len(heading_match.group(1)) <= stop_at_max_level:
                break
        if stripped:
            collected.append(stripped)

    return collected if in_section else None


def _is_approved(markdown_text: str) -> bool:
    return extract_frontmatter_status(markdown_text) == "approved"


def create_spec_bundle(specs_dir: Path, slug: str, title: str) -> SpecBundle:
    bundle_dir = _resolve_bundle_dir(specs_dir, slug)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    req, spec, plan = bundle_dir / "requirements.md", bundle_dir / "spec.md", bundle_dir / "plan.md"
    created: list[str] = []
    existing: list[str] = []
    for path, content in (
        (req, f"---\nstatus: draft\n---\n# Requirements: {title}\n"),
        (
            spec,
            f"---\nstatus: draft\n---\n# Technical Spec: {title}\n\n## Target Files\n",
        ),
        (plan, f"---\nstatus: draft\n---\n# Implementation Plan: {title}\n"),
    ):
        (existing if path.exists() else created).append(path.name)
        if not path.exists():
            path.write_text(content, encoding="utf-8")
    return SpecBundle(slug, req, spec, plan, tuple(created), tuple(existing))


def _is_safe_bundle_file(path: Path, bundle_dir: Path) -> bool:
    try:
        if path.is_symlink() and not path.exists():
            return False
        return path.is_file() and path.resolve().is_relative_to(bundle_dir.resolve())
    except OSError, RuntimeError:
        return False


def _read_safe_utf8(path: Path, bundle_dir: Path) -> str | None:
    if not _is_safe_bundle_file(path, bundle_dir):
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None


def _infer_repo_root(specs_dir: Path, repo_root: Path | None) -> Path:
    if repo_root is not None:
        return repo_root
    return specs_dir.parent.parent if specs_dir.parent.name == ".harness" else specs_dir.parent


def approve_spec(
    specs_dir: Path,
    slug: str,
    *,
    repo_root: Path | None = None,
    blocked_paths: Sequence[str] | None = None,
    protected_paths: Sequence[str] | None = None,
) -> None:
    bundle_dir = _resolve_bundle_dir(specs_dir, slug)
    spec_path = bundle_dir / "spec.md"
    if not bundle_dir.is_dir() or (not spec_path.exists() and not spec_path.is_symlink()):
        raise SpecError(mask_text(f"Spec bundle '{slug}' not found under {specs_dir}"))

    spec_text = _read_safe_utf8(spec_path, bundle_dir)
    if spec_text is None:
        raise SpecError(mask_text(f"Spec file '{slug}/spec.md' is missing, unreadable, or unsafe."))

    effective_root = _infer_repo_root(specs_dir, repo_root)
    result = validate_spec_target_files(
        spec_text,
        repo_root=effective_root,
        blocked_paths=blocked_paths,
        protected_paths=protected_paths,
    )
    if not result.passed:
        raise SpecError("\n".join(result.violations))

    pending_writes: list[tuple[Path, str]] = []
    for filename in ("requirements.md", "spec.md", "plan.md"):
        path = bundle_dir / filename
        if not path.exists() and not path.is_symlink():
            continue
        content = _read_safe_utf8(path, bundle_dir)
        if content is None:
            raise SpecError(mask_text(f"Spec bundle file '{slug}/{filename}' is unreadable or unsafe."))
        updated = re.sub(r"(?mi)^status:\s*([\"']?)draft\1\s*$", "status: approved", content)
        pending_writes.append((path, updated))

    for path, updated in pending_writes:
        path.write_text(updated, encoding="utf-8")


def get_active_spec(specs_dir: Path) -> ActiveSpec | None:
    if not specs_dir.is_dir():
        return None
    try:
        specs_root = specs_dir.resolve()
    except OSError, RuntimeError:
        return None

    for spec_dir in sorted(specs_dir.iterdir()):
        try:
            if not spec_dir.is_dir() or not spec_dir.resolve().is_relative_to(specs_root):
                continue
        except OSError, RuntimeError:
            continue
        spec_path = spec_dir / "spec.md"
        spec_text = _read_safe_utf8(spec_path, spec_dir)
        if spec_text is None or not _is_approved(spec_text):
            continue
        plan_text = _read_safe_utf8(spec_dir / "plan.md", spec_dir) or ""
        targets = sorted(set([*_extract_target_files(spec_text), *_extract_target_files(plan_text)]))
        return ActiveSpec(slug=spec_dir.name, spec_path=spec_path, target_files=targets, status="approved")
    return None


def has_dirty_draft_bundle(repo_root: Path, specs_dir_rel: str, changed: Sequence[str]) -> bool:
    """Return True if a changed path is inside a bundle whose spec.md is `status: draft`."""
    # shortcut: an absolute workflow.specs_dir always keeps the stop hook strict; add path normalization only if
    # a user sets an absolute specs_dir.
    if PurePosixPath(specs_dir_rel).is_absolute():
        return False
    prefix = f"{PurePosixPath(specs_dir_rel).as_posix().strip('/')}/"
    slugs = {rest.split("/", 1)[0] for f in changed if f.startswith(prefix) and "/" in (rest := f[len(prefix) :])}
    specs_dir = repo_root / specs_dir_rel
    try:
        specs_root = specs_dir.resolve()
    except OSError, RuntimeError:
        return False
    for slug in sorted(s for s in slugs if SAFE_NAME_PATTERN.fullmatch(s)):
        spec_dir = specs_dir / slug
        try:
            if not spec_dir.is_dir() or not spec_dir.resolve().is_relative_to(specs_root):
                continue
        except OSError, RuntimeError:
            continue
        spec_text = _read_safe_utf8(spec_dir / "spec.md", spec_dir)
        if spec_text is not None and extract_frontmatter_status(spec_text) == "draft":
            return True
    return False
