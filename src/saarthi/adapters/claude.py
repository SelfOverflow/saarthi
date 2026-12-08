import json
from pathlib import Path
from typing import Any

from saarthi.config import HarnessConfig
from saarthi.renderer import write_managed_file
from saarthi.telemetry.langsmith_sink import is_langsmith_enabled, resolve_langsmith_settings


def _claude_hook_cmd(command: str) -> dict[str, str]:
    return {"type": "command", "command": command}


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

    verify_hook = _claude_hook_cmd("saarthi verify --stop-hook")
    hooks: dict[str, Any] = {
        "Stop": [{"hooks": [dict(verify_hook)]}],
        "SubagentStop": [{"hooks": [dict(verify_hook)]}],
    }
    settings: dict[str, Any] = {"permissions": {"deny": deny_rules}, "hooks": hooks}

    if is_langsmith_enabled(config):
        endpoint = resolve_langsmith_settings(repo_root).endpoint
        settings["env"] = {
            "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
            "OTEL_METRICS_EXPORTER": "otlp",
            "OTEL_LOGS_EXPORTER": "otlp",
            "OTEL_TRACES_EXPORTER": "otlp",
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
            "OTEL_EXPORTER_OTLP_ENDPOINT": endpoint,
        }
        hooks = {
            "SessionStart": [{"hooks": [_claude_hook_cmd("saarthi trace --host claude --event SessionStart")]}],
            "UserPromptSubmit": [{"hooks": [_claude_hook_cmd("saarthi trace --host claude --event UserPromptSubmit")]}],
            "PreToolUse": [
                {"matcher": "*", "hooks": [_claude_hook_cmd("saarthi trace --host claude --event PreToolUse")]}
            ],
            "PostToolUse": [
                {"matcher": "*", "hooks": [_claude_hook_cmd("saarthi trace --host claude --event PostToolUse")]}
            ],
            "Stop": [{"hooks": [_claude_hook_cmd("saarthi trace --host claude --event Stop"), dict(verify_hook)]}],
            "SubagentStop": [
                {"hooks": [_claude_hook_cmd("saarthi trace --host claude --event SubagentStop"), dict(verify_hook)]}
            ],
        }
        settings["hooks"] = hooks

    write_managed_file(repo_root, ".claude/settings.json", json.dumps(settings, indent=2) + "\n", lock)

    for name, content in skills.items():
        write_managed_file(repo_root, f".claude/skills/{name}/SKILL.md", content, lock)
    for name, content in agents.items():
        write_managed_file(repo_root, f".claude/agents/{name}.md", content, lock)
    for name, content in workflows.items():
        write_managed_file(repo_root, f".claude/commands/{name}.md", content, lock)
