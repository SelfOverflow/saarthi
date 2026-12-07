from pathlib import Path

from saarthi.adapters.agy import sync_antigravity_skills
from saarthi.adapters.claude import render_claude_adapter
from saarthi.adapters.gemini import render_gemini_adapter
from saarthi.config import load_config
from saarthi.renderer import (
    compose_root_instructions,
    load_core_markdown_map,
    resolve_skills,
    save_lockfile,
)


def sync_workspace(repo_root: Path, user_harness_dir: Path | None = None) -> None:
    """Render all configured CLI adapters from `.harness/harness.toml`."""
    config_path = repo_root / ".harness" / "harness.toml"
    config = load_config(config_path)

    skills = resolve_skills(repo_root, config, user_harness_dir=user_harness_dir)
    agents = load_core_markdown_map("agents")
    workflows = load_core_markdown_map("workflows")
    root_md = compose_root_instructions(repo_root)
    lock: dict[str, str] = {}

    if "claude" in config.harness.adapters:
        render_claude_adapter(repo_root, config, skills, agents, workflows, root_md, lock)
    if "gemini" in config.harness.adapters:
        render_gemini_adapter(repo_root, config, skills, agents, workflows, root_md, lock)
    if "agy" in config.harness.adapters:
        sync_antigravity_skills(repo_root, config, skills, agents, workflows, root_md, lock)

    save_lockfile(repo_root, lock)
