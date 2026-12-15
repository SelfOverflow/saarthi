import hashlib
import json
from importlib.resources import files
from pathlib import Path

import jinja2
import jinja2.exceptions
import pytest

from saarthi.config import HarnessConfig, save_config
from saarthi.renderer import (
    _warn_stderr,
    compose_root_instructions,
    load_core_markdown_map,
    render_template_string,
    resolve_skills,
)
from saarthi.sync import sync_workspace


def test_shared_minimal_change_partial_exists_and_is_not_discovered() -> None:
    partial_res = files("saarthi.core").joinpath("partials", "minimal_change.md")
    assert partial_res.is_file()

    content = partial_res.read_text(encoding="utf-8")
    assert "You are a lazy senior developer." in content
    assert "## Before you write" in content
    assert "## The smallest complete change" in content
    for step in ("1. ", "2. ", "3. ", "4. ", "5. ", "6. "):
        assert step in content
    assert "shortcut: <the limit>, <when to upgrade>" in content
    assert "Never cut:" in content

    # Format invariant: plain Markdown only, no YAML frontmatter or Jinja delimiters.
    assert not content.lstrip().startswith("---")
    for delim in ("{{", "{%", "{#"):
        assert delim not in content

    # Non-discovery: partials must not be exposed as agents or workflows.
    assert "minimal_change" not in load_core_markdown_map("agents")
    assert "minimal_change" not in load_core_markdown_map("workflows")


def test_render_template_string_includes_partial_and_keeps_strict_undefined() -> None:
    cfg = HarnessConfig()
    rendered = render_template_string('{% include "partials/minimal_change.md" %}', cfg)
    assert "You are a lazy senior developer." in rendered
    assert "Never cut:" in rendered

    with pytest.raises(jinja2.UndefinedError):
        render_template_string("{{ missing_var }}", cfg)


@pytest.mark.parametrize(
    "bad_target",
    [
        "",
        "/etc/passwd",
        "C:partials/minimal_change.md",
        "partials\\\\minimal_change.md",
        "partials/min\x00.md",
        "partials/.hidden.md",
        "partials/./minimal_change.md",
        "../.env",
        "partials/../skills/tdd-feature/SKILL.md.j2",
        "agents/spec-architect.md",
        "partials",
    ],
)
def test_core_partial_loader_rejects_unsafe_or_non_partial_targets(bad_target: str) -> None:
    with pytest.raises(jinja2.TemplateNotFound):
        render_template_string(f'{{% include "{bad_target}" %}}', HarnessConfig())


def test_core_partial_loader_rejects_broken_and_escaping_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    core_dir = tmp_path / "core"
    partials_dir = core_dir / "partials"
    partials_dir.mkdir(parents=True)
    outside = tmp_path / "secret_note.txt"
    outside.write_text("SECRET_SHOULD_NOT_LEAK", encoding="utf-8")

    (partials_dir / "escape.md").symlink_to(outside)
    (partials_dir / "broken.md").symlink_to(tmp_path / "does_not_exist.md")
    (partials_dir / "ok.md").write_text("Safe partial.", encoding="utf-8")

    monkeypatch.setattr("saarthi.renderer.files", lambda _pkg: core_dir)

    assert render_template_string('{% include "partials/ok.md" %}', HarnessConfig()) == "Safe partial."
    for bad in ("partials/escape.md", "partials/broken.md"):
        with pytest.raises(jinja2.TemplateNotFound):
            render_template_string(f'{{% include "{bad}" %}}', HarnessConfig())


def test_warn_stderr_masks_sensitive_data(capsys: pytest.CaptureFixture[str]) -> None:
    synthetic_mail = "user" + "@example.com"
    synthetic_tok = "sk-" + "AbCdEfGh1234567890"
    _warn_stderr(f"Failed for {synthetic_mail} with {synthetic_tok}")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert synthetic_mail not in captured.err
    assert synthetic_tok not in captured.err
    assert "[REDACTED]" in captured.err


def test_resolve_skills_validates_names_and_warns_on_missing_or_broken_skills(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = HarnessConfig()
    synthetic_mail = "dev" + "@example.com"
    cfg.skills.enabled = ["../evil", "bad/name", ".hidden", f"bad-{synthetic_mail}", "missing-skill", "minimal-diff"]

    skills = resolve_skills(tmp_path, cfg, user_harness_dir=tmp_path / "home_harness")
    assert list(skills.keys()) == ["minimal-diff"]

    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert synthetic_mail not in err
    assert "[REDACTED]" in err
    assert "missing-skill" in err


def test_resolve_skills_rejects_broken_and_escaping_symlinks_and_missing_includes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    local_skills = tmp_path / ".harness" / "skills"
    (local_skills / "broken-skill").mkdir(parents=True)
    (local_skills / "broken-skill" / "SKILL.md").symlink_to(tmp_path / "missing.md")

    outside = tmp_path / "outside.md"
    outside.write_text("OUTSIDE_SECRET", encoding="utf-8")
    (local_skills / "escape-skill").mkdir(parents=True)
    (local_skills / "escape-skill" / "SKILL.md").symlink_to(outside)

    (local_skills / "bad-include").mkdir(parents=True)
    (local_skills / "bad-include" / "SKILL.md.j2").write_text(
        '{% include "partials/does_not_exist.md" %}', encoding="utf-8"
    )

    (local_skills / "good-skill").mkdir(parents=True)
    (local_skills / "good-skill" / "SKILL.md").write_text("Good body.", encoding="utf-8")

    cfg = HarnessConfig()
    cfg.skills.enabled = ["broken-skill", "escape-skill", "bad-include", "good-skill"]
    skills = resolve_skills(tmp_path, cfg, user_harness_dir=tmp_path / "home_harness")

    assert skills == {"good-skill": "Good body."}
    err = capsys.readouterr().err
    assert "broken-skill" in err
    assert "escape-skill" in err
    assert "bad-include" in err
    assert "Traceback" not in err


def test_resolve_skills_still_raises_on_undefined_variable(tmp_path: Path) -> None:
    skill_dir = tmp_path / ".harness" / "skills" / "undef-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md.j2").write_text("{{ undefined_value }}", encoding="utf-8")

    cfg = HarnessConfig()
    cfg.skills.enabled = ["undef-skill"]
    with pytest.raises(jinja2.UndefinedError):
        resolve_skills(tmp_path, cfg, user_harness_dir=tmp_path / "home_harness")


def test_load_core_markdown_map_renders_templates_and_skips_missing_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    core_dir = tmp_path / "core"
    (core_dir / "partials").mkdir(parents=True)
    (core_dir / "partials" / "minimal_change.md").write_text("Shared rule.", encoding="utf-8")
    agents_dir = core_dir / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "good.md").write_text(
        'Max={{ minimal_diff.max_lines }}\n{% include "partials/minimal_change.md" %}',
        encoding="utf-8",
    )
    (agents_dir / "bad.md").write_text('{% include "partials/missing.md" %}', encoding="utf-8")

    monkeypatch.setattr("saarthi.renderer.files", lambda _pkg: core_dir)

    cfg = HarnessConfig()
    cfg.skills.minimal_diff.max_lines = 42
    rendered = load_core_markdown_map("agents", config=cfg)

    assert rendered == {"good": "Max=42\nShared rule."}
    assert load_core_markdown_map("agents")["good"].startswith("Max=250\n")
    err = capsys.readouterr().err
    assert "bad" in err
    assert "Traceback" not in err


def test_compose_root_instructions_handles_missing_partial_and_safe_user_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    core_dir = tmp_path / "core"
    core_dir.mkdir(parents=True)
    (core_dir / "partials").mkdir()
    (core_dir / "base_instructions.md").write_text(
        '# Core Header\nLimit={{ minimal_diff.max_files }}\n{% include "partials/missing.md" %}\n',
        encoding="utf-8",
    )

    repo = tmp_path / "repo"
    (repo / ".harness").mkdir(parents=True)
    (repo / ".harness" / "instructions.md").write_text("Keep {{ literal_user_text }} verbatim.", encoding="utf-8")

    monkeypatch.setattr("saarthi.renderer.files", lambda _pkg: core_dir)
    cfg = HarnessConfig()
    cfg.skills.minimal_diff.max_files = 7

    composed = compose_root_instructions(repo, config=cfg)
    assert "# Core Header" in composed
    assert "Limit=7" in composed
    assert "partials/missing.md" not in composed
    assert "Keep {{ literal_user_text }} verbatim." in composed

    err = capsys.readouterr().err
    assert "missing" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("symlink_mode", ["broken", "escape"])
def test_compose_root_instructions_rejects_unsafe_local_instructions_symlink(
    tmp_path: Path, symlink_mode: str, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    (repo / ".harness").mkdir(parents=True)
    outside = tmp_path / "outside_instructions.md"
    outside.write_text("OUTSIDE_SECRET_TEXT", encoding="utf-8")

    local_inst = repo / ".harness" / "instructions.md"
    local_inst.symlink_to(outside if symlink_mode == "escape" else tmp_path / "nonexistent.md")

    composed = compose_root_instructions(repo)
    assert "OUTSIDE_SECRET_TEXT" not in composed
    assert "Repository-Specific Instructions" not in composed
    assert "instructions.md" in capsys.readouterr().err


def test_sync_workspace_forwards_config_and_updates_lockfile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = HarnessConfig()
    cfg.skills.minimal_diff.max_lines = 333
    save_config(cfg, tmp_path / ".harness" / "harness.toml")

    seen: dict[str, object] = {}

    def spy_load_map(subdir: str, config: HarnessConfig | None = None) -> dict[str, str]:
        seen[f"map_{subdir}"] = config
        return load_core_markdown_map(subdir, config=config)

    def spy_compose(repo_root: Path, config: HarnessConfig | None = None) -> str:
        seen["compose"] = config
        return compose_root_instructions(repo_root, config=config)

    monkeypatch.setattr("saarthi.sync.load_core_markdown_map", spy_load_map)
    monkeypatch.setattr("saarthi.sync.compose_root_instructions", spy_compose)

    result = sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")
    assert result.rendered == ("claude", "gemini", "agy")
    assert isinstance(seen["map_agents"], HarnessConfig)
    assert seen["map_agents"].skills.minimal_diff.max_lines == 333
    assert isinstance(seen["map_workflows"], HarnessConfig)
    assert seen["map_workflows"].skills.minimal_diff.max_lines == 333
    assert isinstance(seen["compose"], HarnessConfig)
    assert seen["compose"].skills.minimal_diff.max_lines == 333

    lock = json.loads((tmp_path / ".harness" / ".lock.json").read_text(encoding="utf-8"))
    for rel_path, digest in lock.items():
        actual = hashlib.sha256((tmp_path / rel_path).read_bytes()).hexdigest()
        assert digest == actual


def test_tdd_feature_deduplicates_prose_and_renders_across_all_adapters(tmp_path: Path) -> None:
    tdd_template = files("saarthi.core").joinpath("skills", "tdd-feature", "SKILL.md.j2").read_text(encoding="utf-8")
    assert '{% include "partials/minimal_change.md" %}' in tdd_template
    assert "You are a lazy senior developer." not in tdd_template
    assert "Never cut:" not in tdd_template

    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")

    for adapter_skill in (
        tmp_path / ".claude" / "skills" / "tdd-feature" / "SKILL.md",
        tmp_path / ".gemini" / "skills" / "tdd-feature" / "SKILL.md",
        tmp_path / ".agents" / "skills" / "tdd-feature" / "SKILL.md",
    ):
        rendered = adapter_skill.read_text(encoding="utf-8")
        assert rendered.startswith("---\nname: tdd-feature\n")
        assert "description: Enforces strict Red-Green-Refactor test-driven development." in rendered
        assert "You are a lazy senior developer." in rendered
        assert "Never cut:" in rendered
        assert "Always write a failing test first" in rendered
        assert "outside-in" in rendered

    for unexpected in (
        tmp_path / ".claude" / "skills" / "minimal_change",
        tmp_path / ".gemini" / "skills" / "minimal_change",
        tmp_path / ".agents" / "skills" / "minimal_change",
        tmp_path / ".claude" / "agents" / "minimal_change.md",
        tmp_path / ".gemini" / "agents" / "minimal_change.md",
    ):
        assert not unexpected.exists()


def test_minimal_diff_includes_partial_and_respects_overrides(tmp_path: Path) -> None:
    cfg = HarnessConfig()
    cfg.skills.minimal_diff.max_files = 9
    cfg.skills.minimal_diff.max_lines = 456
    save_config(cfg, tmp_path / ".harness" / "harness.toml")
    user_harness = tmp_path / "home_harness"
    sync_workspace(tmp_path, user_harness_dir=user_harness)

    for adapter_skill in (
        tmp_path / ".claude" / "skills" / "minimal-diff" / "SKILL.md",
        tmp_path / ".gemini" / "skills" / "minimal-diff" / "SKILL.md",
        tmp_path / ".agents" / "skills" / "minimal-diff" / "SKILL.md",
    ):
        rendered = adapter_skill.read_text(encoding="utf-8")
        assert rendered.startswith("---\nname: minimal-diff\n")
        assert "Stay within 9 files and 456 changed lines." in rendered
        assert "You are a lazy senior developer." in rendered
        assert "Never cut:" in rendered

    # User-global override replaces core minimal-diff.
    user_skill = user_harness / "skills" / "minimal-diff"
    user_skill.mkdir(parents=True)
    (user_skill / "SKILL.md").write_text(
        "---\nname: minimal-diff\ndescription: User\n---\nUser override.",
        encoding="utf-8",
    )
    sync_workspace(tmp_path, user_harness_dir=user_harness)
    user_rendered = (tmp_path / ".claude" / "skills" / "minimal-diff" / "SKILL.md").read_text(encoding="utf-8")
    assert "User override." in user_rendered
    assert "You are a lazy senior developer." not in user_rendered

    # Repo-local override takes precedence over user-global and can include the partial.
    local_skill = tmp_path / ".harness" / "skills" / "minimal-diff"
    local_skill.mkdir(parents=True)
    (local_skill / "SKILL.md.j2").write_text(
        '---\nname: minimal-diff\ndescription: Local\n---\nLocal override.\n{% include "partials/minimal_change.md" %}',
        encoding="utf-8",
    )
    sync_workspace(tmp_path, user_harness_dir=user_harness)
    local_rendered = (tmp_path / ".claude" / "skills" / "minimal-diff" / "SKILL.md").read_text(encoding="utf-8")
    assert "Local override." in local_rendered
    assert "You are a lazy senior developer." in local_rendered


def test_base_instructions_includes_partial_and_preserves_local_instructions(tmp_path: Path) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    (tmp_path / ".harness" / "instructions.md").write_text(
        "Repo custom rule with {{ unrendered_user_token }}.", encoding="utf-8"
    )
    local_skill = tmp_path / ".harness" / "skills" / "minimal-diff"
    local_skill.mkdir(parents=True)
    (local_skill / "SKILL.md").write_text(
        "---\nname: minimal-diff\ndescription: Custom\n---\nNo partial.",
        encoding="utf-8",
    )

    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")

    for root_file in (tmp_path / "CLAUDE.md", tmp_path / "GEMINI.md", tmp_path / "AGENTS.md"):
        content = root_file.read_text(encoding="utf-8")
        assert "# Saarthi Engineering Governance" in content
        assert "Follow the 0-to-1 artifact lifecycle" in content
        assert "You are a lazy senior developer." in content
        assert "Never cut:" in content
        assert "Repo custom rule with {{ unrendered_user_token }}." in content


@pytest.mark.parametrize(
    ("agent_name", "expected_snippet"),
    [
        ("requirements-interviewer", "3-5 question interview"),
        ("spec-architect", "## Target Files"),
        ("implementation-planner", "plan.md"),
        ("diff-reviewer", "Inspect `git diff`"),
    ],
)
def test_core_agents_include_partial(tmp_path: Path, agent_name: str, expected_snippet: str) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")

    for target in (
        tmp_path / ".claude" / "agents" / f"{agent_name}.md",
        tmp_path / ".gemini" / "agents" / f"{agent_name}.md",
        tmp_path / ".agents" / "skills" / agent_name / "SKILL.md",
    ):
        content = target.read_text(encoding="utf-8")
        assert content.startswith(f"---\nname: {agent_name}\n")
        assert "description:" in content
        assert expected_snippet in content
        assert "You are a lazy senior developer." in content
        assert "Never cut:" in content


def test_untouched_artifacts_do_not_include_partial_and_lockfile_matches(tmp_path: Path) -> None:
    save_config(HarnessConfig(), tmp_path / ".harness" / "harness.toml")
    sync_workspace(tmp_path, user_harness_dir=tmp_path / "home_harness")

    untouched_paths = [
        tmp_path / ".claude" / "agents" / "adversarial-breaker.md",
        tmp_path / ".gemini" / "agents" / "adversarial-breaker.md",
        tmp_path / ".agents" / "skills" / "adversarial-breaker" / "SKILL.md",
        tmp_path / ".claude" / "skills" / "pii-safe-logs" / "SKILL.md",
        tmp_path / ".gemini" / "skills" / "pii-safe-logs" / "SKILL.md",
        tmp_path / ".agents" / "skills" / "pii-safe-logs" / "SKILL.md",
        tmp_path / ".agents" / "skills" / "gather-reqs" / "SKILL.md",
        tmp_path / ".agents" / "skills" / "write-spec" / "SKILL.md",
        tmp_path / ".agents" / "skills" / "plan-feature" / "SKILL.md",
        tmp_path / ".agents" / "skills" / "red-team" / "SKILL.md",
    ]
    for path in untouched_paths:
        assert "You are a lazy senior developer." not in path.read_text(encoding="utf-8")

    lock = json.loads((tmp_path / ".harness" / ".lock.json").read_text(encoding="utf-8"))
    for rel_path, digest in lock.items():
        assert hashlib.sha256((tmp_path / rel_path).read_bytes()).hexdigest() == digest


def test_resolve_skills_rejects_symlinked_skills_parent_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    (repo / ".harness").mkdir(parents=True)
    outside = tmp_path / "outside_skills"
    (outside / "minimal-diff").mkdir(parents=True)
    (outside / "minimal-diff" / "SKILL.md").write_text("OUTSIDE_SECRET", encoding="utf-8")
    (repo / ".harness" / "skills").symlink_to(outside)

    cfg = HarnessConfig()
    cfg.skills.enabled = ["minimal-diff"]
    skills = resolve_skills(repo, cfg, user_harness_dir=tmp_path / "home_harness")

    assert "minimal-diff" not in skills
    assert "minimal-diff" in capsys.readouterr().err


def test_render_template_string_blocks_ssti_dunder_access() -> None:
    with pytest.raises(jinja2.exceptions.SecurityError):
        render_template_string('{{ "".__class__.__mro__ }}', HarnessConfig())


def test_compose_root_instructions_handles_unreadable_local_and_percent_include(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    core_dir = tmp_path / "core"
    core_dir.mkdir(parents=True)
    (core_dir / "partials").mkdir()
    (core_dir / "base_instructions.md").write_text(
        '# Core\nVal={{ minimal_diff.max_files }}\n{% include "partials/100%missing.md" %}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("saarthi.renderer.files", lambda _pkg: core_dir)

    repo = tmp_path / "repo"
    (repo / ".harness").mkdir(parents=True)
    (repo / ".harness" / "instructions.md").write_bytes(b"\xff\xfe")

    composed = compose_root_instructions(repo, config=HarnessConfig())
    assert "# Core" in composed
    assert "Val=6" in composed
    assert "{% include" not in composed
    err = capsys.readouterr().err
    assert "100%missing.md" in err
    assert "instructions.md" in err
