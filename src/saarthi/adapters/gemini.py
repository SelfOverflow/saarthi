import json
from pathlib import Path

from saarthi.config import HarnessConfig
from saarthi.renderer import write_managed_file


def render_gemini_adapter(
    repo_root: Path,
    config: HarnessConfig,
    skills: dict[str, str],
    agents: dict[str, str],
    workflows: dict[str, str],
    root_md: str,
    lock: dict[str, str],
) -> None:
    write_managed_file(repo_root, "GEMINI.md", root_md, lock)

    policy_lines: list[str] = []
    for pat in config.security.blocked_paths:
        policy_lines.append(
            '[[rule]]\ntoolName = ["read_file", "grep_search"]\n'
            f'argsPattern = "{pat}"\ndecision = "deny"\npriority = 100\n'
        )
    write_managed_file(repo_root, ".gemini/policies/security.toml", "\n".join(policy_lines), lock)
    write_managed_file(repo_root, ".geminiignore", "\n".join(config.security.blocked_paths) + "\n", lock)

    settings = {
        "hooks": {
            "AfterAgent": [
                {
                    "matcher": "*",
                    "hooks": [
                        {"name": "saarthi-verify", "type": "command", "command": "saarthi verify --stop-hook"},
                    ],
                }
            ]
        }
    }
    write_managed_file(repo_root, ".gemini/settings.json", json.dumps(settings, indent=2) + "\n", lock)

    for name, content in skills.items():
        write_managed_file(repo_root, f".gemini/skills/{name}/SKILL.md", content, lock)
    for name, content in agents.items():
        write_managed_file(repo_root, f".gemini/agents/{name}.md", content, lock)
    for name, content in workflows.items():
        write_managed_file(
            repo_root,
            f".gemini/commands/{name}.toml",
            f'prompt = """\n{content.strip()}\n"""\n',
            lock,
        )
