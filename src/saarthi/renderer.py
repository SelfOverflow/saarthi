import hashlib
import json
from importlib.resources import files
from pathlib import Path

from jinja2 import Environment, StrictUndefined

from saarthi.config import HarnessConfig


def _template_context(config: HarnessConfig) -> dict[str, object]:
    return {
        "harness": config.harness.model_dump(),
        "security": config.security.model_dump(),
        "workflow": config.workflow.model_dump(),
        "minimal_diff": config.skills.minimal_diff.model_dump(),
        "adversarial": config.adversarial.model_dump(),
        "custom": config.skills.custom,
    }


def render_template_string(template_text: str, config: HarnessConfig) -> str:
    env = Environment(undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)  # noqa: S701
    return env.from_string(template_text).render(**_template_context(config))


def resolve_skills(repo_root: Path, config: HarnessConfig, user_harness_dir: Path | None = None) -> dict[str, str]:
    """Resolve enabled skills with precedence: repo-local -> user-global -> core."""
    user_dir = user_harness_dir or (Path.home() / ".harness")
    core_skills = files("saarthi.core").joinpath("skills")
    rendered: dict[str, str] = {}

    for skill_name in config.skills.enabled:
        candidates = [
            repo_root / ".harness" / "skills" / skill_name / "SKILL.md.j2",
            repo_root / ".harness" / "skills" / skill_name / "SKILL.md",
            user_dir / "skills" / skill_name / "SKILL.md.j2",
            user_dir / "skills" / skill_name / "SKILL.md",
        ]
        raw_template: str | None = None
        for path in candidates:
            if path.is_file():
                raw_template = path.read_text(encoding="utf-8")
                break

        if raw_template is None:
            for suffix in ("SKILL.md.j2", "SKILL.md"):
                resource = core_skills.joinpath(skill_name, suffix)
                if resource.is_file():
                    raw_template = resource.read_text(encoding="utf-8")
                    break

        if raw_template is not None:
            rendered[skill_name] = render_template_string(raw_template, config)

    return rendered


def load_core_markdown_map(subdir: str) -> dict[str, str]:
    """Load all .md resources from `saarthi.core/<subdir>` keyed by stem."""
    root = files("saarthi.core").joinpath(subdir)
    items: dict[str, str] = {}
    for entry in root.iterdir():
        if entry.is_file() and entry.name.endswith(".md"):
            items[entry.name[:-3]] = entry.read_text(encoding="utf-8")
    return items


def compose_root_instructions(repo_root: Path) -> str:
    """Combine managed core rules with user-owned `.harness/instructions.md`."""
    base = files("saarthi.core").joinpath("base_instructions.md").read_text(encoding="utf-8").strip()
    local_path = repo_root / ".harness" / "instructions.md"
    local_text = local_path.read_text(encoding="utf-8").strip() if local_path.is_file() else ""
    if local_text:
        return f"{base}\n\n---\n\n## Repository-Specific Instructions\n\n{local_text}\n"
    return f"{base}\n"


def write_managed_file(repo_root: Path, rel_path: str, content: str, lock: dict[str, str]) -> None:
    """Write a generated adapter file and record its SHA-256 digest in `lock`."""
    target = repo_root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    lock[rel_path] = hashlib.sha256(content.encode("utf-8")).hexdigest()


def save_lockfile(repo_root: Path, lock: dict[str, str]) -> None:
    lock_path = repo_root / ".harness" / ".lock.json"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")
