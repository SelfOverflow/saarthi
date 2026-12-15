from dataclasses import dataclass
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

SUPPORTED_ADAPTERS: tuple[str, ...] = ("claude", "gemini", "agy")


@dataclass(frozen=True)
class SyncResult:
    """Summary of rendered and unsupported adapters from a workspace sync."""

    rendered: tuple[str, ...]
    skipped: tuple[str, ...]


def sync_workspace(repo_root: Path, user_harness_dir: Path | None = None) -> SyncResult:
    """Render all configured CLI adapters from `.harness/harness.toml`."""
    config_path = repo_root / ".harness" / "harness.toml"
    config = load_config(config_path)

    skills = resolve_skills(repo_root, config, user_harness_dir=user_harness_dir)
    agents = load_core_markdown_map("agents", config=config)
    workflows = load_core_markdown_map("workflows", config=config)
    root_md = compose_root_instructions(repo_root, config=config)
    lock: dict[str, str] = {}

    renderers = {"claude": render_claude_adapter, "gemini": render_gemini_adapter, "agy": sync_antigravity_skills}
    rendered = [n for n in config.harness.adapters if n in renderers]
    for name in rendered:
        renderers[name](repo_root, config, skills, agents, workflows, root_md, lock)

    skipped = tuple(name for name in config.harness.adapters if name not in SUPPORTED_ADAPTERS)
    save_lockfile(repo_root, lock)
    return SyncResult(rendered=tuple(rendered), skipped=skipped)
