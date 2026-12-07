import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SpecBundle:
    slug: str
    requirements: Path
    spec: Path
    plan: Path


@dataclass(frozen=True)
class ActiveSpec:
    slug: str
    spec_path: Path
    target_files: list[str]
    status: str


def _extract_target_files(markdown_text: str) -> list[str]:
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


def _is_approved(markdown_text: str) -> bool:
    lines = [ln.strip() for ln in markdown_text.splitlines()]
    if not lines or lines[0] != "---":
        return False
    for line in lines[1:]:
        if line == "---":
            break
        if re.match(r"^status:\s*approved\s*$", line, re.IGNORECASE):
            return True
    return False


def create_spec_bundle(specs_dir: Path, slug: str, title: str) -> SpecBundle:
    bundle_dir = specs_dir / slug
    bundle_dir.mkdir(parents=True, exist_ok=True)
    req = bundle_dir / "requirements.md"
    spec = bundle_dir / "spec.md"
    plan = bundle_dir / "plan.md"

    if not req.exists():
        req.write_text(f"---\nstatus: draft\n---\n# Requirements: {title}\n", encoding="utf-8")
    if not spec.exists():
        spec.write_text(
            f"---\nstatus: draft\n---\n# Technical Spec: {title}\n\n## Target Files\n"
            "## Target Files\n"
            "- `src/saarthi/`\n"
            "- `tests/`\n",
            encoding="utf-8",
        )
    if not plan.exists():
        plan.write_text(f"---\nstatus: draft\n---\n# Implementation Plan: {title}\n", encoding="utf-8")

    return SpecBundle(slug=slug, requirements=req, spec=spec, plan=plan)


def approve_spec(specs_dir: Path, slug: str) -> None:
    bundle_dir = specs_dir / slug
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
