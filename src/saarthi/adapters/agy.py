from pathlib import Path

from saarthi.config import HarnessConfig
from saarthi.renderer import write_managed_file


def render_agy_adapter(
    repo_root: Path,
    config: HarnessConfig,
    skills: dict[str, str],
    agents: dict[str, str],
    workflows: dict[str, str],
    root_md: str,
    lock: dict[str, str],
) -> None:
    write_managed_file(repo_root, "AGENTS.md", root_md, lock)

    blocked_list = "\n".join(f"- `{pat}`" for pat in config.security.blocked_paths)
    sec_rule = (
        "# Security & Zero-PII Isolation\n\n"
        "Never read, grep, or inspect any of these blocked paths:\n"
        f"{blocked_list}\n\n"
        "Before concluding any turn, run `saarthi verify`.\n"
    )
    write_managed_file(repo_root, ".agents/rules/security.md", sec_rule, lock)

    for name, content in skills.items():
        write_managed_file(repo_root, f".agents/skills/{name}/SKILL.md", content, lock)
    for name, content in agents.items():
        write_managed_file(repo_root, f".agents/agents/{name}.md", content, lock)
    for name, content in workflows.items():
        write_managed_file(repo_root, f".agents/workflows/{name}.md", content, lock)
