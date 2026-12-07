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
    status: str
    target_files: list[str]


def create_spec_bundle(specs_dir: Path, slug: str, title: str) -> SpecBundle:
    """Scaffold requirements.md, spec.md, and plan.md in draft status."""
    folder = specs_dir / slug
    folder.mkdir(parents=True, exist_ok=True)

    req_path = folder / "requirements.md"
    spec_path = folder / "spec.md"
    plan_path = folder / "plan.md"

    if not req_path.exists():
        req_path.write_text(
            f"---\nstatus: draft\n---\n# Requirements: {title}\n\n"
            "## Problem & Actors\n\n## Edge Cases & Failure Modes\n\n## Security / PII Rules\n",
            encoding="utf-8",
        )
    if not spec_path.exists():
        spec_path.write_text(
            f"---\nstatus: draft\n---\n# Technical Spec: {title}\n\n"
            "## Target Files\n- `src/saarthi/`\n- `tests/`\n\n"
            "## Contracts & Data Models\n\n## Verification Matrix\n",
            encoding="utf-8",
        )
    if not plan_path.exists():
        plan_path.write_text(
            f"---\nstatus: draft\n---\n# Implementation Plan: {title}\n\n"
            "- [ ] Milestone 1: Write failing tests\n- [ ] Milestone 2: Minimal implementation\n",
            encoding="utf-8",
        )
    return SpecBundle(slug=slug, requirements=req_path, spec=spec_path, plan=plan_path)


def approve_spec(specs_dir: Path, slug: str) -> None:
    """Transition a spec bundle from draft to approved."""
    folder = specs_dir / slug
    for name in ("requirements.md", "spec.md", "plan.md"):
        doc = folder / name
        if doc.exists():
            text = doc.read_text(encoding="utf-8")
            updated = re.sub(r"(?m)^status:\s*draft\s*$", "status: approved", text)
            doc.write_text(updated, encoding="utf-8")


def _parse_target_files(spec_text: str) -> list[str]:
    in_section = False
    targets: list[str] = []
    for line in spec_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            in_section = stripped.lower() == "## target files"
            continue
        if in_section and stripped.startswith("- "):
            item = stripped[2:].strip().strip("`")
            if item:
                targets.append(item)
    return targets


def get_active_spec(specs_dir: Path) -> ActiveSpec | None:
    """Return the most recently modified approved spec in `specs_dir`, if any."""
    if not specs_dir.exists():
        return None
    approved: list[tuple[float, ActiveSpec]] = []
    for spec_file in specs_dir.glob("*/spec.md"):
        content = spec_file.read_text(encoding="utf-8")
        if re.search(r"(?m)^status:\s*approved\s*$", content):
            targets = _parse_target_files(content)
            approved.append(
                (
                    spec_file.stat().st_mtime,
                    ActiveSpec(slug=spec_file.parent.name, status="approved", target_files=targets),
                )
            )
    if not approved:
        return None
    approved.sort(key=lambda pair: pair[0], reverse=True)
    return approved[0][1]
