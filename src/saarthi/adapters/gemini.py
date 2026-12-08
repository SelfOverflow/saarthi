import json
from pathlib import Path
from typing import Any

from saarthi.config import HarnessConfig
from saarthi.renderer import write_managed_file
from saarthi.telemetry.langsmith_sink import is_langsmith_enabled, resolve_langsmith_settings


def _gemini_trace_hook(event: str) -> dict[str, str]:
    return {
        "name": f"saarthi-trace-{event.lower()}",
        "type": "command",
        "command": f"saarthi trace --host gemini --event {event} --json-stdout",
    }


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

    verify_hook = {"name": "saarthi-verify", "type": "command", "command": "saarthi verify --stop-hook"}
    hooks: dict[str, Any] = {"AfterAgent": [{"matcher": "*", "hooks": [verify_hook]}]}
    settings: dict[str, Any] = {"hooks": hooks}

    if is_langsmith_enabled(config):
        endpoint = resolve_langsmith_settings(repo_root).endpoint
        settings["telemetry"] = {
            "enabled": True,
            "traces": True,
            "target": "local",
            "otlpEndpoint": endpoint,
            "otlpProtocol": "http",
            "logPrompts": not config.observability.langsmith.redact_payloads,
        }
        hooks = {
            event: [{"matcher": "*", "hooks": [_gemini_trace_hook(event)]}]
            for event in ("BeforeAgent", "BeforeTool", "AfterTool")
        }
        hooks["AfterAgent"] = [{"matcher": "*", "hooks": [_gemini_trace_hook("AfterAgent"), verify_hook]}]
        settings["hooks"] = hooks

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
