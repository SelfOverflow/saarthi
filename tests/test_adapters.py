import hashlib
import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import HarnessConfig, save_config
from saarthi.guards.privacy_guard import SECRET_DIFF_PATTERN, check_gitignore_coverage
from saarthi.privacy import TEXT_REDACTION_PATTERNS
from saarthi.renderer import compose_root_instructions, load_core_markdown_map, resolve_skills
from saarthi.sync import sync_workspace

runner = CliRunner()


def test_sync_renders_adapters_and_respects_local_skill_override(tmp_path: Path) -> None:
    cfg = HarnessConfig()
    cfg.skills.minimal_diff.max_lines = 123
    cfg.skills.enabled.append("ponytail")
    save_config(cfg, tmp_path / ".harness" / "harness.toml")

    # Add a custom repo-local skill `ponytail`
    ponytail_dir = tmp_path / ".harness" / "skills" / "ponytail"
    ponytail_dir.mkdir(parents=True)
    (ponytail_dir / "SKILL.md.j2").write_text(
        "# Ponytail Custom Skill\nLimit lines to {{ minimal_diff.max_lines }}.\n",
        encoding="utf-8",
    )

    user_harness = tmp_path / "home_harness"
    sync_workspace(tmp_path, user_harness_dir=user_harness)

    # 1. Claude adapter checks
    claude_settings = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "Read(.env*)" in claude_settings["permissions"]["deny"]
    assert (tmp_path / ".claude" / "skills" / "ponytail" / "SKILL.md").exists()
    ponytail_rendered = (tmp_path / ".claude" / "skills" / "ponytail" / "SKILL.md").read_text(encoding="utf-8")
    assert "Limit lines to 123." in ponytail_rendered

    # 2. Gemini adapter checks
    gemini_policy = (tmp_path / ".gemini" / "policies" / "security.toml").read_text(encoding="utf-8")
    assert 'decision = "deny"' in gemini_policy
    assert (tmp_path / ".gemini" / "agents" / "adversarial-breaker.md").exists()

    # 3. Agy adapter checks (workflows, agents, and skills all render into `.agents/skills/*/SKILL.md`)
    assert not (tmp_path / ".agents" / "workflows").exists()
    assert (tmp_path / ".agents" / "skills" / "red-team" / "SKILL.md").exists()
    assert (tmp_path / ".agents" / "skills" / "adversarial-breaker" / "SKILL.md").exists()
    assert (tmp_path / ".agents" / "skills" / "ponytail" / "SKILL.md").exists()

    agy_ponytail = (tmp_path / ".agents" / "skills" / "ponytail" / "SKILL.md").read_text(encoding="utf-8")
    assert "name: ponytail" in agy_ponytail
    assert "Limit lines to 123." in agy_ponytail

    agy_settings = json.loads((tmp_path / ".agents" / "settings.json").read_text(encoding="utf-8"))
    assert "telemetry" not in agy_settings and "env" not in agy_settings
    assert agy_settings["hooks"]["AfterAgent"][0]["hooks"][0]["command"] == "saarthi verify"

    assert (tmp_path / "AGENTS.md").exists()
    assert (tmp_path / ".harness" / ".lock.json").exists()


def test_cli_init_spec_and_verify_flow(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text(".env*\n*.pem\n*.key\n**/secrets/**\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    res_init = runner.invoke(app, ["init", "--repo", str(tmp_path)])
    assert res_init.exit_code == 0

    res_spec = runner.invoke(app, ["spec", "new", "auth-flow", "--title", "Auth Flow", "--repo", str(tmp_path)])
    assert res_spec.exit_code == 0

    res_empty_approve = runner.invoke(app, ["spec", "approve", "auth-flow", "--repo", str(tmp_path)])
    assert res_empty_approve.exit_code == 1 and "Traceback" not in res_empty_approve.output

    spec_file = tmp_path / ".harness" / "specs" / "auth-flow" / "spec.md"
    spec_file.write_text(
        "---\nstatus: draft\n---\n# Technical Spec: Auth Flow\n\n## Target Files\n- `src/auth.py`\n",
        encoding="utf-8",
    )
    res_approve = runner.invoke(app, ["spec", "approve", "auth-flow", "--repo", str(tmp_path)])
    assert res_approve.exit_code == 0

    res_verify = runner.invoke(app, ["verify", "--repo", str(tmp_path)])
    assert check_gitignore_coverage(tmp_path) is None
    assert res_verify.exit_code == 0


def test_sync_renders_stop_hook_guard_in_claude_and_gemini_only(tmp_path: Path) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")

    expected_claude_hook = [{"hooks": [{"type": "command", "command": "saarthi verify --stop-hook"}]}]
    claude_settings = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "env" not in claude_settings
    assert claude_settings["hooks"]["Stop"] == expected_claude_hook
    assert claude_settings["hooks"]["SubagentStop"] == expected_claude_hook

    agy_settings = json.loads((tmp_path / ".agents" / "settings.json").read_text(encoding="utf-8"))
    assert "telemetry" not in agy_settings and "env" not in agy_settings
    assert agy_settings["hooks"]["AfterAgent"][0]["hooks"][0]["command"] == "saarthi verify"

    gemini_settings = json.loads((tmp_path / ".gemini" / "settings.json").read_text(encoding="utf-8"))
    assert "telemetry" not in gemini_settings
    assert gemini_settings["hooks"]["AfterAgent"] == [
        {
            "matcher": "*",
            "hooks": [{"name": "saarthi-verify", "type": "command", "command": "saarthi verify --stop-hook"}],
        }
    ]


def test_sync_renders_langsmith_otel_and_trace_hooks_when_enabled(tmp_path: Path, monkeypatch: object) -> None:
    monkeypatch.delenv("LANGSMITH_ENDPOINT", raising=False)  # type: ignore[attr-defined]
    cfg = HarnessConfig()
    cfg.observability.langsmith.enabled = True
    save_config(cfg, tmp_path / ".harness" / "harness.toml")
    (tmp_path / ".env").write_text(
        "LANGSMITH_API_KEY=dotenv-secret-key\nLANGSMITH_ENDPOINT=https://ls.example.com/otel\n",
        encoding="utf-8",
    )

    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")

    claude_raw = (tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8")
    assert "dotenv-secret-key" not in claude_raw and "OTEL_EXPORTER_OTLP_HEADERS" not in claude_raw
    claude_settings = json.loads(claude_raw)
    assert claude_settings["env"] == {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_TRACES_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "https://ls.example.com/otel",
    }
    for event in ("SessionStart", "UserPromptSubmit"):
        assert claude_settings["hooks"][event] == [
            {"hooks": [{"type": "command", "command": f"saarthi trace --host claude --event {event}"}]}
        ]
    for event in ("PreToolUse", "PostToolUse"):
        assert claude_settings["hooks"][event] == [
            {"matcher": "*", "hooks": [{"type": "command", "command": f"saarthi trace --host claude --event {event}"}]}
        ]
    for event in ("Stop", "SubagentStop"):
        assert claude_settings["hooks"][event] == [
            {
                "hooks": [
                    {"type": "command", "command": f"saarthi trace --host claude --event {event}"},
                    {"type": "command", "command": "saarthi verify --stop-hook"},
                ]
            }
        ]

    gemini_raw = (tmp_path / ".gemini" / "settings.json").read_text(encoding="utf-8")
    assert "dotenv-secret-key" not in gemini_raw and "otlpHeaders" not in gemini_raw
    gem_settings = json.loads(gemini_raw)
    assert gem_settings["telemetry"] == {
        "enabled": True,
        "traces": True,
        "target": "local",
        "otlpEndpoint": "https://ls.example.com/otel",
        "otlpProtocol": "http",
        "logPrompts": False,
    }
    for event in ("BeforeAgent", "BeforeTool", "AfterTool"):
        assert gem_settings["hooks"][event] == [
            {
                "matcher": "*",
                "hooks": [
                    {
                        "name": f"saarthi-trace-{event.lower()}",
                        "type": "command",
                        "command": f"saarthi trace --host gemini --event {event} --json-stdout",
                    }
                ],
            }
        ]
    assert gem_settings["hooks"]["AfterAgent"] == [
        {
            "matcher": "*",
            "hooks": [
                {
                    "name": "saarthi-trace-afteragent",
                    "type": "command",
                    "command": "saarthi trace --host gemini --event AfterAgent --json-stdout",
                },
                {"name": "saarthi-verify", "type": "command", "command": "saarthi verify --stop-hook"},
            ],
        }
    ]

    cfg.observability.langsmith.redact_payloads = False
    save_config(cfg, tmp_path / ".harness" / "harness.toml")
    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")
    gem_unredacted = json.loads((tmp_path / ".gemini" / "settings.json").read_text(encoding="utf-8"))
    assert gem_unredacted["telemetry"]["logPrompts"] is True

    agy_raw = (tmp_path / ".agents" / "settings.json").read_text(encoding="utf-8")
    assert "dotenv-secret-key" not in agy_raw
    agy_enabled = json.loads(agy_raw)
    assert "telemetry" not in agy_enabled and "env" not in agy_enabled
    for event in ("BeforeAgent", "BeforeTool", "AfterTool"):
        assert agy_enabled["hooks"][event] == [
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
    assert agy_enabled["hooks"]["AfterAgent"] == [
        {
            "matcher": "*",
            "hooks": [
                {
                    "name": "saarthi-trace-afteragent",
                    "type": "command",
                    "command": "saarthi trace --host agy --event AfterAgent",
                },
                {"name": "saarthi-verify", "type": "command", "command": "saarthi verify"},
            ],
        }
    ]


def test_readme_documents_langsmith_dotenv_trace_and_gitignore() -> None:
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    for token in (
        ".env",
        "LANGSMITH_API_KEY",
        "LANGSMITH_PROJECT",
        "LANGSMITH_ENDPOINT",
        "OTEL_EXPORTER_OTLP_HEADERS",
        "GEMINI_TELEMETRY_OTLP_HEADERS",
        "redact_payloads",
        "saarthi trace",
        ".gitignore",
        "privacy-gate",
    ):
        assert token in readme
    assert "no native otel" in readme.lower() or "without a native otel" in readme.lower()


def test_core_asd_ste100_renders_in_root_skills_and_agents(tmp_path: Path) -> None:
    cfg = HarnessConfig()
    root_text = compose_root_instructions(tmp_path, cfg)
    skills = resolve_skills(tmp_path, cfg, user_harness_dir=tmp_path / "home_harness")
    agents = load_core_markdown_map("agents", cfg)

    expected_ste_tokens = (
        "## Prose Style (ASD-STE100)",
        "active voice",
        "imperative mood",
        "one instruction or idea per sentence",
        "unambiguous verbs and nouns",
        "noun clusters",
    )
    preserved_tokens = (
        "## Before you write",
        "## The smallest complete change",
        "shortcut: <the limit>, <when to upgrade>",
        "Never cut:",
    )

    assert "Never read, grep, or print secrets" in root_text
    assert set(skills) == {"minimal-diff", "tdd-feature", "pii-safe-logs"}
    assert "Never pass sensitive fields" in skills["pii-safe-logs"]
    assert "## Prose Style (ASD-STE100)" not in skills["pii-safe-logs"]

    agent_names = ("diff-reviewer", "implementation-planner", "requirements-interviewer", "spec-architect")
    skill_targets = [skills[name] for name in ("minimal-diff", "tdd-feature")]
    targets = [root_text, *skill_targets, *(agents[name] for name in agent_names)]
    for rendered in targets:
        for token in (*preserved_tokens, *expected_ste_tokens):
            assert token in rendered


_STE_TARGET_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".agents/skills/diff-reviewer/SKILL.md",
    ".agents/skills/implementation-planner/SKILL.md",
    ".agents/skills/minimal-diff/SKILL.md",
    ".agents/skills/requirements-interviewer/SKILL.md",
    ".agents/skills/spec-architect/SKILL.md",
    ".agents/skills/tdd-feature/SKILL.md",
    ".claude/agents/diff-reviewer.md",
    ".claude/agents/implementation-planner.md",
    ".claude/agents/requirements-interviewer.md",
    ".claude/agents/spec-architect.md",
    ".claude/skills/minimal-diff/SKILL.md",
    ".claude/skills/tdd-feature/SKILL.md",
    ".gemini/agents/diff-reviewer.md",
    ".gemini/agents/implementation-planner.md",
    ".gemini/agents/requirements-interviewer.md",
    ".gemini/agents/spec-architect.md",
    ".gemini/skills/minimal-diff/SKILL.md",
    ".gemini/skills/tdd-feature/SKILL.md",
)


def test_sync_propagates_asd_ste100_exemptions_and_stays_pii_safe(tmp_path: Path) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")

    exemption_tokens = (
        "Keep verbatim without rewording:",
        "status: draft",
        "status: approved",
        "## Target Files",
        "Jinja2 tags",
        "shortcut:",
        "[spec-gate]",
        "[minimal-diff]",
        "[privacy-gate]",
        "[REDACTED]",
    )

    lock_data = json.loads((tmp_path / ".harness" / ".lock.json").read_text(encoding="utf-8"))
    for rel_path in _STE_TARGET_FILES:
        content = (tmp_path / rel_path).read_text(encoding="utf-8")
        assert "## Prose Style (ASD-STE100)" in content
        for token in exemption_tokens:
            assert token in content
        assert hashlib.sha256(content.encode("utf-8")).hexdigest() == lock_data[rel_path]
        assert not SECRET_DIFF_PATTERN.search(content)
        assert not any(rx.search(content) for rx in TEXT_REDACTION_PATTERNS)

        if rel_path.startswith(".agents/skills/"):
            assert content.startswith("---\nname: ") and "\ndescription: " in content


def test_repo_synced_outputs_match_lockfile_and_contain_asd_ste100() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    lock_data = json.loads((repo_root / ".harness" / ".lock.json").read_text(encoding="utf-8"))
    for rel_path in _STE_TARGET_FILES:
        content = (repo_root / rel_path).read_text(encoding="utf-8")
        assert "## Prose Style (ASD-STE100)" in content
        assert hashlib.sha256(content.encode("utf-8")).hexdigest() == lock_data[rel_path]
