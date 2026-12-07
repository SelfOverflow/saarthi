import json
from pathlib import Path

from saarthi.config import HarnessConfig
from saarthi.renderer import write_managed_file


def render_claude_adapter(
    repo_root: Path,
    config: HarnessConfig,
    skills: dict[str, str],
    agents: dict[str, str],
    workflows: dict[str, str],
    root_md: str,
    lock: dict[str, str],
) -> None:
    write_managed_file(repo_root, "CLAUDE.md", root_md, lock)

    deny_rules: list[str] = []
    for pat in config.security.blocked_paths:
        deny_rules.extend([f"Read({pat})", f"Grep({pat})", f"Bash(cat *{pat}*)"])

    settings = {
        "permissions": {"deny": deny_rules},
        "hooks": {
            "Stop": [
                {
                    "hooks": [
                        {"type": "command", "command": "saarthi verify"},
                    ]
                }
            ]
        },
    }
    write_managed_file(repo_root, ".claude/settings.json", json.dumps(settings, indent=2) + "\n", lock)

    for name, content in skills.items():
        write_managed_file(repo_root, f".claude/skills/{name}/SKILL.md", content, lock)
    for name, content in agents.items():
        write_managed_file(repo_root, f".claude/agents/{name}.md", content, lock)
    for name, content in workflows.items():
        write_managed_file(repo_root, f".claude/commands/{name}.md", content, lock)
