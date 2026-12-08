import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.config import HarnessConfig, save_config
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
    assert agy_settings["hooks"]["AfterAgent"][0]["hooks"][0]["command"] == "saarthi verify"

    assert (tmp_path / "AGENTS.md").exists()
    assert (tmp_path / ".harness" / ".lock.json").exists()


def test_cli_init_spec_and_verify_flow(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    res_init = runner.invoke(app, ["init", "--repo", str(tmp_path)])
    assert res_init.exit_code == 0

    res_spec = runner.invoke(app, ["spec", "new", "auth-flow", "--title", "Auth Flow", "--repo", str(tmp_path)])
    assert res_spec.exit_code == 0

    res_approve = runner.invoke(app, ["spec", "approve", "auth-flow", "--repo", str(tmp_path)])
    assert res_approve.exit_code == 0

    res_verify = runner.invoke(app, ["verify", "--repo", str(tmp_path)])
    assert res_verify.exit_code == 0


def test_sync_renders_stop_hook_guard_in_claude_and_gemini_only(tmp_path: Path) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")

    expected_claude_hook = [{"hooks": [{"type": "command", "command": "saarthi verify --stop-hook"}]}]
    claude_settings = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert claude_settings["hooks"]["Stop"] == expected_claude_hook
    assert claude_settings["hooks"]["SubagentStop"] == expected_claude_hook

    agy_settings = json.loads((tmp_path / ".agents" / "settings.json").read_text(encoding="utf-8"))
    assert agy_settings["hooks"]["AfterAgent"][0]["hooks"][0]["command"] == "saarthi verify"

    gemini_settings = json.loads((tmp_path / ".gemini" / "settings.json").read_text(encoding="utf-8"))
    assert gemini_settings["hooks"]["AfterAgent"] == [
        {
            "matcher": "*",
            "hooks": [{"name": "saarthi-verify", "type": "command", "command": "saarthi verify --stop-hook"}],
        }
    ]
