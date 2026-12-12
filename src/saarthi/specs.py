import re
from dataclasses import dataclass
from pathlib import Path

SAFE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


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
            f"---\nstatus: draft\n---\n# Technical Spec: {title}\n\n## Target Files\n- `src/saarthi/`\n- `tests/`\n",
        ),
        (plan, f"---\nstatus: draft\n---\n# Implementation Plan: {title}\n"),
    ):
        (existing if path.exists() else created).append(path.name)
        if not path.exists():
            path.write_text(content, encoding="utf-8")
    return SpecBundle(slug, req, spec, plan, tuple(created), tuple(existing))


def approve_spec(specs_dir: Path, slug: str) -> None:
    bundle_dir = _resolve_bundle_dir(specs_dir, slug)
    if not bundle_dir.is_dir() or not (bundle_dir / "spec.md").is_file():
        raise SpecError(f"Spec bundle '{slug}' not found under {specs_dir}")
    for filename in ("requirements.md", "spec.md", "plan.md"):
        path = bundle_dir / filename
        if path.is_file():
            content = path.read_text(encoding="utf-8")
            updated = re.sub(
                r"(?m)^status:\s*draft\s*$",
                "status: approved",
                content,
            )
            path.write_text(updated, encoding="utf-8")


def get_active_spec(specs_dir: Path) -> ActiveSpec | None:
    if not specs_dir.is_dir():
        return None
    for spec_dir in sorted(specs_dir.iterdir()):
        if not spec_dir.is_dir():
            continue
        spec_path = spec_dir / "spec.md"
        if not spec_path.is_file():
            continue
        spec_text = spec_path.read_text(encoding="utf-8")
        if not _is_approved(spec_text):
            continue
        plan_path = spec_dir / "plan.md"
        plan_text = plan_path.read_text(encoding="utf-8") if plan_path.is_file() else ""
        targets = sorted(set([*_extract_target_files(spec_text), *_extract_target_files(plan_text)]))
        return ActiveSpec(slug=spec_dir.name, spec_path=spec_path, target_files=targets, status="approved")
    return None
