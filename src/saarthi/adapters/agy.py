import hashlib
import json
import re
from pathlib import Path
from typing import Any

from saarthi.config import HarnessConfig
from saarthi.telemetry.langsmith_sink import is_langsmith_enabled


def _record_file(repo_root: Path, target: Path, content: str, lock: dict[str, str]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    rel = target.relative_to(repo_root).as_posix()
    lock[rel] = hashlib.sha256(content.encode("utf-8")).hexdigest()


def _normalize_skill_markdown(raw_text: str, fallback_name: str) -> tuple[str, str]:
    """Ensure YAML frontmatter has valid `name` and `description` fields for `agy`."""
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        first_heading = next(
            (ln.lstrip("# ").strip() for ln in lines if ln.strip().startswith("#")),
            f"Run {fallback_name}",
        )
        rendered = f"---\nname: {fallback_name}\ndescription: {first_heading}\n---\n\n{raw_text.strip()}\n"
        return fallback_name, rendered

    meta: dict[str, str] = {}
    end_idx = 0
    for idx in range(1, len(lines)):
        line = lines[idx].strip()
        if line == "---":
            end_idx = idx
            break
        if ":" in line:
            key, val = line.split(":", 1)
            meta[key.strip().lower()] = val.strip().strip("\"'")

    body = "\n".join(lines[end_idx + 1 :]).strip()
    name = meta.get("name") or fallback_name
    description = meta.get("description") or f"Run {name}"
    rendered = f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n"
    return name, rendered


def sync_antigravity_skills(
    repo_root: Path,
    config: HarnessConfig,
    skills: dict[str, str],
    agents: dict[str, str],
    workflows: dict[str, str],
    root_md: str,
    lock: dict[str, str],
) -> None:
    """Render AGENTS.md, `.agents/skills/*/SKILL.md`, and `.agents/settings.json` for `agy`."""
    # 1. Root instructions
    _record_file(repo_root, repo_root / "AGENTS.md", root_md, lock)

    # 2. Merge skills, agents, and workflows into `.agents/skills/<name>/SKILL.md`
    combined: dict[str, str] = {**skills, **agents, **workflows}
    skills_dir = repo_root / ".agents" / "skills"

    for raw_key, raw_md in combined.items():
        stem = re.sub(r"[^a-z0-9-]+", "-", Path(raw_key).stem.lower()).strip("-")
        skill_name, rendered_md = _normalize_skill_markdown(raw_md, fallback_name=stem)
        target = skills_dir / skill_name / "SKILL.md"
        _record_file(repo_root, target, rendered_md, lock)

    # 3. Lifecycle hook & permissions in `.agents/settings.json`
    verify_hook = {"name": "saarthi-verify", "type": "command", "command": "saarthi verify"}
    hooks: dict[str, Any] = {"AfterAgent": [{"matcher": "*", "hooks": [verify_hook]}]}
    if is_langsmith_enabled(config):
        hooks = {
            event: [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "name": f"saarthi-trace-{event.lower()}",
                            "type": "command",
                            "command": f"saarthi trace --host agy --event {event}",
                        }
                    ],
                }
            ]
            for event in ("BeforeAgent", "BeforeTool", "AfterTool")
        }
        hooks["AfterAgent"] = [
            {
                "matcher": "*",
                "hooks": [
                    {
                        "name": "saarthi-trace-afteragent",
                        "type": "command",
                        "command": "saarthi trace --host agy --event AfterAgent",
                    },
                    verify_hook,
                ],
            }
        ]
    settings = {
        "hooks": hooks,
        "permissions": {
            "deny": config.security.blocked_paths,
        },
    }
    _record_file(
        repo_root,
        repo_root / ".agents" / "settings.json",
        json.dumps(settings, indent=2) + "\n",
        lock,
    )
